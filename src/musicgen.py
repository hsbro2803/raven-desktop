# -*- coding: utf-8 -*-
"""Сервис музыки Raven (MusicGen-small через системный питон-воркер).

Паттерн — из speech.py (GigaAM-воркер): torch/transformers НЕ входят в
бандл бэкенда (исключены при сборке), поэтому воркер запускается
системным питоном как отдельный процесс с socket-JSON протоколом и
файлом-портом. Скрипт копируется в чистый каталог — из-под замороженного
exe модули бандла системным питоном не импортируются.

Первый запуск скачивает facebook/musicgen-small (~2.2 ГБ) в кэш HF.
"""
import json
import struct
import subprocess
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def find_python(settings) -> str:
    """Питон с torch: настройка music_python, иначе живой системный."""
    p = (settings.get("music_python") or "").strip()
    if p and Path(p).exists():
        return p
    import sys
    if not getattr(sys, "frozen", False):
        return sys.executable
    # заморожены: base_executable в onedir указывает на бандл — не годится.
    # ищем установленный питон в стандартных местах
    import os
    cand = [
        os.path.expandvars(r"%LocalAppData%\Programs\Python\Python314\python.exe"),
        os.path.expandvars(r"%LocalAppData%\Programs\Python\Python313\python.exe"),
        os.path.expandvars(r"%LocalAppData%\Programs\Python\Python312\python.exe"),
        r"C:\Python314\python.exe", r"C:\Python313\python.exe",
    ]
    for c in cand:
        if Path(c).exists():
            return c
    return ""


class MusicGen:
    def __init__(self, work_dir: Path):
        # resolve(): воркер спавнится с cwd=self.dir — относительные пути
        # в subprocess+cwd разыменовываются дважды (app\app\musicgen)
        self.dir = Path(work_dir).resolve()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.sock = None
        self.ok = False                    # станет True после первой пробы

    def _python(self, settings) -> str:
        return find_python(settings)

    def _ensure(self, settings):
        import socket as _socket
        if self.sock is not None:
            return
        py = self._python(settings)
        if not py:
            raise RuntimeError(
                "не найден системный Python с torch для генерации музыки "
                "(можно указать путь в настройке music_python)")
        port_file = self.dir / "music_worker.port"
        port_file.unlink(missing_ok=True)
        src = (Path(__file__).resolve().parent / "raven_music_worker.py")
        worker_py = (self.dir / "raven_music_worker.py").resolve()
        try:
            import shutil as _sh
            _sh.copy2(src, worker_py)
        except Exception:
            pass
        self._proc = subprocess.Popen(
            [py, str(worker_py), str(port_file)],
            stdin=subprocess.DEVNULL,
            stdout=open(self.dir / "music_worker_stdout.log", "ab"),
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
            cwd=str(self.dir))
        t0 = time.time()
        while time.time() - t0 < 900:      # первый старт качает модель ~2 ГБ
            if port_file.exists():
                try:
                    port = int(port_file.read_text("ascii").strip())
                    # генерация музыки занимает минуты — recv ждёт долго
                    self.sock = _socket.create_connection(
                        ("127.0.0.1", port), timeout=900)
                    self.ok = True
                    return
                except Exception:
                    pass
            time.sleep(1.0)
        raise RuntimeError("воркер музыки не поднялся за 15 мин "
                           "(смотри app/musicgen/music_worker_stdout.log)")

    def generate(self, prompt: str, seconds: float, out_path: Path,
                 settings) -> dict:
        """Сгенерировать музыку → {"path","seconds","device"}. Блокирует."""
        self._ensure(settings)
        req = json.dumps({"prompt": prompt, "seconds": seconds,
                          "out": str(out_path)}, ensure_ascii=False).encode()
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
                    self._ensure(settings)   # воркер умер — перезапуск
                    continue
                raise
        raise RuntimeError("генерация музыки не удалась")
