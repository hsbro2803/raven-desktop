# -*- coding: utf-8 -*-
"""
Наблюдаемость VRAM (волна 23, шаг 1): парсеры nvidia-smi, метки процессов,
честный отказ без GPU, кэш, наличие секции в /api/status.

Настоящий nvidia-smi не нужен: выводы подставляются фикстурой; живой
снимок (если карта есть на машине) проверяется только на ФОРМУ ответа.
"""
import json

import pytest

import vram


@pytest.fixture(autouse=True)
def _clean_cache():
    vram._cache.update(ts=0.0, snap=None)
    yield


GPU_TOTALS = "8151, 6867, 1030\n"            # одна карта
GPU_TOTALS_JUNK = "Driver Version: 566.36\n\n8151, 6867, 1030\n"
APPS = (
    "6336, C:\\Windows\\explorer.exe, [N/A]\n"          # WDDM-графика — мимо
    "9056, SearchApp.exe, [N/A]\n"
    "1234, llama-server.exe, 5120\n"
    "2345, python.exe, 1800\n"
    "мусорная-строка-без-цифр\n"
    "0, ???, 100\n"                                      # pid 0 — мимо
)


def test_парсер_итогов():
    assert vram._parse_gpu_totals(GPU_TOTALS) == (8151, 6867, 1030)
    assert vram._parse_gpu_totals(GPU_TOTALS_JUNK) == (8151, 6867, 1030)
    assert vram._parse_gpu_totals("") is None
    assert vram._parse_gpu_totals("нет чисел") is None


def test_парсер_приложений_пропускает_NA():
    apps = vram._parse_compute_apps(APPS)
    # explorer/SearchApp/[N/A] и «мусор» и pid 0 — отфильтрованы
    assert [a["pid"] for a in apps] == [1234, 2345]
    assert apps[0]["mb"] == 5120


def test_метки_процессов():
    assert vram.label_for("llama-server.exe") == "мозг (llama-server)"
    assert vram.label_for(
        r"C:\bin\llama-server.exe") == "мозг (llama-server)"
    assert vram.label_for("python.exe", "python music_worker.py") \
        == "воркер музыки"
    assert vram.label_for("python.exe", "python raven_tripo_worker.py") \
        == "воркер 3D"
    assert vram.label_for("python.exe", "python sd_gen.py --flux") \
        == "воркер картинок"
    assert vram.label_for("python.exe", "python raven_asr_worker.py") \
        == "воркер речи"
    assert vram.label_for("python.exe", "") == "python-воркер"
    assert vram.label_for("Raven.exe") == "Raven (оболочка/бэкенд)"
    assert vram.label_for(r"C:\apps\Raven.exe") == "Raven (оболочка/бэкенд)"
    assert vram.label_for("chrome.exe") == "chrome.exe"
    assert vram.label_for("") == "неизвестно"


def test_snapshot_без_gpu_честный_отказ(monkeypatch):
    monkeypatch.setattr(vram, "_run", lambda *a, **k: None)
    s = vram.snapshot(force=True)
    assert s["available"] is False and "error" in s
    # кэш: второй вызов возвращает ТОТ ЖЕ объект (TTL ещё не истёк)
    assert vram.snapshot() is s


def test_snapshot_успех_с_воркерами(monkeypatch):
    def fake_run(args, timeout=8):
        if "query-gpu" in args[0]:
            return GPU_TOTALS
        return APPS
    monkeypatch.setattr(vram, "_run", fake_run)
    monkeypatch.setattr(vram, "_cmdlines",
                        lambda: {2345: "python music_worker.py"})
    s = vram.snapshot(force=True)
    assert s["available"] is True
    assert (s["total_mb"], s["used_mb"], s["free_mb"]) == (8151, 6867, 1030)
    assert [a["label"] for a in s["apps"]] == \
        ["мозг (llama-server)", "воркер музыки"]
    assert s["apps"][0]["mb"] == 5120
    assert "vulkan" in s["note"]


def test_status_отдаёт_секцию_vram(env, api):
    code, text, _ = api("/api/status")
    assert code == 200, text
    st = json.loads(text)
    assert "vram" in st and isinstance(st["vram"], dict)
    assert "available" in st["vram"]
    if st["vram"]["available"]:
        assert {"total_mb", "used_mb", "free_mb"} <= set(st["vram"])
