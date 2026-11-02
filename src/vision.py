# -*- coding: utf-8 -*-
"""Зрение Raven (волна «новенькое»): Qwen2.5-VL по требованию.

VL-сервер (llama-server с mmproj) поднимается при первом обращении к
инструментам describe_image/screenshot и засыпает после 3 минут простоя —
8 ГБ VRAM не держим зря. Если GPU не потянул рядом с 8B-мозгом — VL уходит
на CPU (медленнее, но работает).
"""
import base64
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import secrets

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
IDLE_TIMEOUT = 180


def find_free_port(start: int, tries: int = 30) -> int:
    import socket
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return start


class VisionServer:
    def __init__(self, llama_dir: Path, models_dir: Path):
        self.llama_dir = Path(llama_dir)
        self.models_dir = Path(models_dir)
        self.port = None
        self.api_key = secrets.token_urlsafe(24)
        self.proc = None
        self.state = "off"  # off | starting | ready | error
        self.detail = ""
        self.on_gpu = False
        self._lock = threading.Lock()
        self._last_use = 0.0
        # модель может отдавать координаты grounding'а в 0–1000 (Qwen3-VL)
        # вместо абсолютных пикселей (Qwen2.5-VL) — помечается маркер-файлом
        self.grounding_normalized = (
            self.models_dir / "coords-normalized-0-1000").exists()
        self._watchdog = threading.Thread(target=self._idle_loop, daemon=True)
        self._watchdog.start()

    # ---------- lifecycle ----------
    def _find_files(self):
        # модель может отдавать координаты grounding'а в 0–1000 (Qwen3-VL)
        # вместо абсолютных пикселей (Qwen2.5-VL) — помечается маркер-файлом
        self.grounding_normalized = (
            self.models_dir / "coords-normalized-0-1000").exists()
        if not self.models_dir.exists():
            return None, None
        mm = None
        main = None
        for p in sorted(self.models_dir.glob("*.gguf")):
            if "mmproj" in p.name.lower():
                mm = p.resolve()
            else:
                main = p.resolve()
        return main, mm

    def _spawn(self, ngl):
        main, mm = self._find_files()
        if not main or not mm:
            self.detail = "Нужны файлы: vl-модель *.gguf и mmproj-*.gguf в vision-models"
            return False
        exe = self.llama_dir / "vulkan" / "llama-server.exe"
        if not exe.exists():
            exe = self.llama_dir / "cuda" / "llama-server.exe"
        if not exe.exists():
            self.detail = "llama-server не найден"
            return False
        self.port = find_free_port(8807)
        cmd = [str(exe), "-m", str(main), "--mmproj", str(mm),
               "--host", "127.0.0.1", "--port", str(self.port),
               "-c", "4096", "-ngl", str(ngl), "--threads", "2",
               "--no-webui", "--api-key", self.api_key]
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW, cwd=str(exe.parent))
        deadline = time.time() + 300
        while time.time() < deadline:
            if self.proc.poll() is not None:
                return False
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{self.port}/health", timeout=2) as r:
                    if r.status == 200:
                        return True
            except Exception:
                time.sleep(0.5)
        return False

    def ensure(self) -> bool:
        with self._lock:
            self._last_use = time.time()
            if self.state == "ready":
                return True
            if self.state == "starting":
                return False
            self.state = "starting"
            self.detail = "Поднимаю зрение…"
        # GPU-попытка, затем CPU
        for ngl, gpu in ((99, True), (0, False)):
            if self._spawn(ngl):
                with self._lock:
                    self.state = "ready"
                    self.on_gpu = gpu
                    self.detail = ""
                return True
            self.stop_proc()
        with self._lock:
            self.state = "error"
            if not self.detail:
                self.detail = "VL-сервер не поднялся"
        return False

    def _idle_loop(self):
        while True:
            time.sleep(15)
            if (self.state == "ready"
                    and time.time() - self._last_use > IDLE_TIMEOUT):
                self.stop_proc()
                self.state = "off"

    def stop_proc(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            except Exception:
                pass
        self.proc = None
        self.state = "off"

    def status(self):
        return {"state": self.state, "on_gpu": self.on_gpu,
                "detail": self.detail,
                "available": bool(self._find_files()[0] and self._find_files()[1])}

    # ---------- инференс ----------
    def describe(self, image_path: Path, question: str, temp: float = 0.3) -> str:
        if not self.ensure():
            raise RuntimeError(self.detail or "Зрение недоступно")
        try:
            return self._call(image_path, question, temp)
        except urllib.error.HTTPError as e:
            # VL поднялся на GPU и health прошёл, но VRAM кончилась на первом
            # кадре (8B-мозг рядом) — перезапускаем на CPU и пробуем ещё раз
            if not self.on_gpu:
                raise
            with self._lock:
                self.state = "starting"
                self.detail = "VRAM не хватило — зрение уходит на CPU…"
            self.stop_proc()
            if not self._spawn(0):
                with self._lock:
                    self.state = "error"
                    self.detail = "VL-сервер не поднялся на CPU"
                raise
            with self._lock:
                self.state = "ready"
                self.on_gpu = False
                self.detail = ""
            return self._call(image_path, question, temp)

    def _call(self, image_path: Path, question: str, temp: float = 0.3) -> str:
        self._last_use = time.time()
        b64 = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
        ext = Path(image_path).suffix.lstrip(".").lower() or "png"
        body = {
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/{ext};base64,{b64}"}},
                    {"type": "text", "text": question or "Опиши, что на изображении."},
                ],
            }],
            "stream": False,
            "max_tokens": 500,
            "temperature": temp,
        }
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.api_key}"},
            method="POST")
        with urllib.request.urlopen(req, timeout=300) as r:
            obj = json.loads(r.read())
        return (obj["choices"][0]["message"].get("content") or "").strip()
