# -*- coding: utf-8 -*-
"""Наблюдаемость VRAM (волна 23, шаг 1 — арбитраж придёт следующим шагом).

Источники и честные границы:
- nvidia-smi query-gpu — общий объём/занято/свободно: уровень УСТРОЙСТВА,
  виден и vulkan-мозгу, и CUDA-воркерам — главный сигнал для наблюдения
  и будущего арбитража;
- nvidia-smi query-compute-apps — по-процессные потребители. Ограничение
  драйвера: в списке оказываются и графические приложения (WDDM) с «[N/A]»
  вместо памяти — их пропускаем; vulkan-процессы (мозг по умолчанию)
  реальную память не отдают — attribut per-process считаем по CUDA
  (воркеры torch: VL/картинки/3D/музыка);
- psutil (если есть) — командные строки, чтобы различать python-воркеров,
  а не сводить их в «python.exe».

Кэш на 5 секунд: /api/status дёргается часто, а nvidia-smi — подпроцесс.

Только стандартная библиотека + опциональный psutil (в бандле уже есть
транзитивно; без psutil воркеры просто обезличены, ничего не ломается).
"""
import logging
import os
import shutil
import subprocess
import threading
import time

log = logging.getLogger("raven.vram")

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
TTL_S = 5.0

# типовые места nvidia-smi, если его нет в PATH
_SMIDI_FALLBACKS = (
    r"C:\Windows\System32\nvidia-smi.exe",
    r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
)

_cache = {"ts": 0.0, "snap": None}
_lock = threading.Lock()
_smidi_path: str | None = None


def _find_nvidia_smi() -> str | None:
    global _smidi_path
    if _smidi_path is not None:
        return _smidi_path or None
    found = shutil.which("nvidia-smi")
    if not found:
        for cand in _SMIDI_FALLBACKS:
            if os.path.isfile(cand):
                found = cand
                break
    _smidi_path = found or ""   # «не найден» тоже кэшируем
    return found


def _run(args, timeout=8):
    exe = _find_nvidia_smi()
    if not exe:
        return None
    try:
        p = subprocess.run([exe] + args, capture_output=True, timeout=timeout,
                           creationflags=CREATE_NO_WINDOW)
        if p.returncode != 0:
            return None
        return p.stdout.decode("utf-8", "replace")
    except Exception as e:
        log.debug("nvidia-smi %s не удался: %s", args[0], e)
        return None


def label_for(name: str, cmdline: str = "") -> str:
    """Человекочитаемая метка потребителя VRAM."""
    n = (name or "").replace("\\", "/").lower()
    base = n.rsplit("/", 1)[-1]
    if "llama-server" in base:
        return "мозг (llama-server)"
    if base.startswith("raven"):
        return "Raven (оболочка/бэкенд)"
    if base.startswith("python"):
        c = (cmdline or "").lower()
        if "music" in c:
            return "воркер музыки"
        if "tripo" in c or "3d" in c:
            return "воркер 3D"
        if "asr" in c or "stt" in c or "whisper" in c:
            return "воркер речи"
        if "sd" in c or "flux" in c or "diffus" in c:
            return "воркер картинок"
        if "vision" in c or "vl" in c:
            return "воркер зрения"
        return "python-воркер"
    return base or "неизвестно"


def _parse_gpu_totals(text):
    """«total, used, free» в MiB — первая строка данных (или None)."""
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            return (int(float(parts[0])), int(float(parts[1])),
                    int(float(parts[2])))
        except ValueError:
            continue
    return None


def _parse_compute_apps(text):
    """pid, process_name, used_memory → [{pid, name, mb}]; «[N/A]» и мусор
    (графические приложения без per-process памяти драйвера) пропускаем."""
    apps = []
    for line in (text or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
            mb = int(float(parts[-1]))
        except ValueError:
            continue
        if pid <= 0 or mb < 0:
            continue
        apps.append({"pid": pid, "name": parts[1], "mb": mb})
    return apps


def _cmdlines():
    """pid → командная строка (psutil опционален)."""
    try:
        import psutil
        return {p.info["pid"]: " ".join(p.info["cmdline"] or [])
                for p in psutil.process_iter(["pid", "cmdline"])}
    except Exception:
        return {}


# аппетиты потребителей (МБ, потолки на 8 ГБ — 3D по факту из CHANGELOG)
NEEDS_MB = {
    "картинка (SD-Turbo)": 1500,
    "3D (TripoSR)": 4500,
    "музыка (MusicGen)": 2500,
    "зрение (VL)": 3500,
}


def ensure_budget(need_mb: int, what: str, notify=None) -> dict:
    """Предиктивная проверка ПЕРЕД стартом тяжёлой задачи (волна 23 ш.2).

    Не запрещает: потребители сами умеют CPU-fallback. Задача арбитра —
    чтобы владелец узнал о впритык-памяти заранее (тостом), а не обнаружил
    тормоза после. Возвращает {ok, free_mb?, advice?}; не бросает исключений.
    """
    try:
        snap = snapshot()
    except Exception:
        return {"ok": True, "note": "VRAM н/д"}
    if not snap.get("available"):
        return {"ok": True, "note": "VRAM н/д"}
    free = snap.get("free_mb", 0)
    if free >= need_mb:
        return {"ok": True, "free_mb": free}
    advice = (f"свободно {free / 1024:.1f} из "
              f"{snap.get('total_mb', 0) / 1024:.1f} ГБ, нужно ~"
              f"{need_mb / 1024:.1f} ГБ под «{what}» — воркер уйдёт на CPU "
              f"(медленнее) или упадёт. Поможет освободить память, например "
              f"перезапуск мозга после генераций.")
    if notify:
        try:
            notify("VRAM: впритык", advice[:180])
        except Exception:
            pass
    return {"ok": False, "free_mb": free, "advice": advice}


def snapshot(force=False):
    """Снимок VRAM: {available, total_mb, used_mb, free_mb, apps[], note}.
    Не бросает исключений — для /api/status сбой источника = honest «н/д»."""
    with _lock:
        if not force and _cache["snap"] is not None \
                and time.time() - _cache["ts"] < TTL_S:
            return _cache["snap"]

        snap = {"available": False, "source": "nvidia-smi"}
        totals = _parse_gpu_totals(_run(
            ["--query-gpu=memory.total,memory.used,memory.free",
             "--format=csv,noheader,nounits"]))
        if totals is None:
            snap["error"] = "nvidia-smi не найден или не отвечает"
            _cache.update(ts=time.time(), snap=snap)
            return snap

        total, used, free = totals
        snap.update(available=True, total_mb=total, used_mb=used,
                    free_mb=free)
        cmds = _cmdlines()
        apps = [{"pid": a["pid"],
                 "label": label_for(a["name"], cmds.get(a["pid"], "")),
                 "mb": a["mb"]}
                for a in _parse_compute_apps(_run(
                    ["--query-compute-apps=pid,process_name,used_memory",
                     "--format=csv,noheader,nounits"]))]
        snap["apps"] = sorted(apps, key=lambda x: -x["mb"])
        snap["note"] = ("per-process — только CUDA; vulkan-мозг считается "
                        "на уровне устройства")
        _cache.update(ts=time.time(), snap=snap)
        return snap
