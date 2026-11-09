# -*- coding: utf-8 -*-
"""Сервис 3D Raven (TripoSR через системный питон-воркер).

Паттерн — musicgen.py/speech.py: torch не в бандле, воркер запускается
системным питоном с socket-JSON протоколом и файлом-портом. Вместе со
скриптом воркера копируется вендоренный tsr-пакет (src/vendor/triposr/tsr).

Первый запуск скачивает веса stabilityai/TripoSR (~500 МБ) в кэш HF.
"""
import json
import shutil
import struct
import subprocess
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

WORKER = "raven_tripo_worker.py"


def _find_python(settings) -> str:
    p = (settings.get("music_python") or "").strip()  # тот же питон с torch
    if p and Path(p).exists():
        return p
    import sys
    if not getattr(sys, "frozen", False):
        return sys.executable
    import os
    for c in (
        os.path.expandvars(r"%LocalAppData%\Programs\Python\Python314\python.exe"),
        os.path.expandvars(r"%LocalAppData%\Programs\Python\Python313\python.exe"),
        os.path.expandvars(r"%LocalAppData%\Programs\Python\Python312\python.exe"),
    ):
        if Path(c).exists():
            return c
    return ""


class TripoSR:
    def __init__(self, work_dir: Path):
        self.dir = Path(work_dir).resolve()   # app/triposr (чистый каталог)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.sock = None
        self.ok = False

    def _stage(self):
        """Копировать воркер и tsr-пакет в чистый каталог (идемпотентно)."""
        src_root = Path(__file__).resolve().parent
        if getattr(__import__("sys"), "frozen", False):
            src_root = Path(__import__("sys")._MEIPASS)
        shutil.copy2(src_root / WORKER, self.dir / WORKER)
        src_tsr = src_root / "vendor" / "triposr" / "tsr"
        dst_tsr = self.dir / "tsr"
        if dst_tsr.exists():
            shutil.rmtree(dst_tsr)
        shutil.copytree(src_tsr, dst_tsr)
        shutil.copy2(src_root / "vendor" / "triposr" / "LICENSE.txt",
                     self.dir / "TripoSR-LICENSE.txt")

    def _ensure(self, settings):
        import socket as _socket
        if self.sock is not None:
            return
        py = _find_python(settings)
        if not py:
            raise RuntimeError("не найден системный Python с torch для 3D "
                               "(настройка music_python)")
        self._stage()
        port_file = self.dir / "tripo_worker.port"
        port_file.unlink(missing_ok=True)
        worker_py = (self.dir / WORKER).resolve()
        self._proc = subprocess.Popen(
            [py, str(worker_py), str(port_file)],
            stdin=subprocess.DEVNULL,
            stdout=open(self.dir / "tripo_worker_stdout.log", "ab"),
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
            cwd=str(self.dir))
        t0 = time.time()
        while time.time() - t0 < 1200:    # первый старт качает ~500 МБ весов
            if port_file.exists():
                try:
                    port = int(port_file.read_text("ascii").strip())
                    # генерация занимает минуты — recv ждёт долго
                    self.sock = _socket.create_connection(
                        ("127.0.0.1", port), timeout=1200)
                    self.ok = True
                    return
                except Exception:
                    pass
            time.sleep(1.0)
        raise RuntimeError("воркер 3D не поднялся за 20 мин "
                           "(смотри app/triposr/tripo_worker_stdout.log)")

    def image_to_glb(self, image_path: str, out_path: Path,
                     resolution: int = 256, settings=None) -> dict:
        """Картинка → GLB-меш. Блокирует (десятки секунд на GPU, минуты на CPU)."""
        self._ensure(settings or {})
        # воркер работает с cwd=app/triposr — пути только абсолютные
        req = json.dumps({"image": str(Path(image_path).resolve()),
                          "out": str(Path(out_path).resolve()),
                          "resolution": resolution}, ensure_ascii=False).encode()
        for attempt in (0, 1):
            try:
                self.sock.sendall(struct.pack("<I", len(req)) + req)
                header = b""
                while len(header) < 4:
                    c = self.sock.recv(4 - len(header))
                    if not c:
                        raise BrokenPipeError("воркер закрылся")
                    header += c
                (n,) = struct.unpack("<I", header)
                body = b""
                while len(body) < n:
                    body += self.sock.recv(n - len(body))
                out = json.loads(body.decode("utf-8"))
                if not out.get("ok"):
                    raise RuntimeError(out.get("error", "воркер не смог"))
                return out
            except Exception:
                try:
                    self.sock.close()
                except Exception:
                    pass
                self.sock = None
                if attempt == 0:
                    self._ensure(settings or {})
                    continue
                raise
        raise RuntimeError("генерация 3D не удалась")
