# -*- coding: utf-8 -*-
"""Голос Raven: TTS (Windows SAPI, голос Irina) и STT (faster-whisper, GPU/CPU)."""
import base64
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import sysconfig
import threading
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

CREATE_TTS_PS = r"""
param($B64, $Voice, $Rate, $Out)
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
if ($Voice -and $Voice -ne '') { try { $s.SelectVoice($Voice) } catch {} }
if ($Rate -ne 0) { $s.Rate = [int]$Rate }
$s.SetOutputToWaveFile($Out)
$s.Speak([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($B64)))
$s.Dispose()
"""

VOICES_PS = r"""
Add-Type -AssemblyName System.Speech
(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() |
  ForEach-Object { $_.VoiceInfo.Name + '|' + $_.VoiceInfo.Culture.Name + '|' + $_.VoiceInfo.Gender }
"""


def list_sapi_voices():
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", VOICES_PS],
            capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW,
        )
        voices = []
        for line in out.stdout.decode("utf-8", "ignore").splitlines():
            parts = line.strip().split("|")
            if len(parts) == 3 and parts[0]:
                voices.append({"name": parts[0], "culture": parts[1], "gender": parts[2]})
        return voices
    except Exception:
        return []


class TTS:
    def __init__(self, cache_dir: Path):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        # скрипт синтеза отдельным файлом: powershell -File корректно
        # биндит param(), в отличие от -Command
        self.script = self.cache_dir / "_sapi_tts.ps1"
        self.script.write_text(CREATE_TTS_PS, "utf-8-sig")
        self._lock = threading.Lock()

    def synth_to_file(self, text: str, voice: str = "", rate: int = 0) -> Path:
        h = hashlib.sha1(f"{voice}|{rate}|{text}".encode("utf-8")).hexdigest()[:20]
        wav = self.cache_dir / f"{h}.wav"
        if wav.exists() and wav.stat().st_size > 1000:
            return wav
        with self._lock:
            if wav.exists() and wav.stat().st_size > 1000:
                return wav
            b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
            tmp = wav.with_suffix(".tmp")
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(self.script),
                 "-B64", b64, "-Voice", voice or "", "-Rate", str(int(rate)),
                 "-Out", str(tmp)],
                check=True, timeout=120, creationflags=CREATE_NO_WINDOW,
            )
            tmp.replace(wav)
        return wav


class STT:
    """faster-whisper: сначала пробуем CUDA, при неудаче — CPU int8.

    Режим worker_mode: faster-whisper живёт в ОТДЕЛЬНОМ процессе
    (Raven.exe --stt-worker) — нужен, когда в основном процессе загружен
    .NET-рантайм pywebview (ctranslate2 + CLR валит процесс молча).
    В воркере CLR нет, поэтому CUDA работает на полную скорость.
    """

    worker_mode = False

    def __init__(self, models_dir: Path):
        self.models_dir = Path(models_dir)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self._model = None
        self._device = ""
        self._lock = threading.Lock()
        self._worker_sock = None

    def _setup_dlls(self):
        """cuDNN/cuBLAS: pip-пакеты nvidia-*-cu12 и/или бандл (_internal/nvidia)."""
        dirs = []
        bases = []
        try:
            bases.append(sysconfig.get_paths()["purelib"])
        except Exception:
            pass
        bases.append(str(Path(getattr(sys, "_MEIPASS",
                     Path(sys.executable).resolve().parent))))
        for base in bases:
            for sub in ("nvidia/cudnn/bin", "nvidia/cublas/bin",
                        "nvidia/cudnn", "nvidia/cublas",
                        "nvidia.cudnn", "nvidia.cublas"):
                p = os.path.join(base, *sub.split("/"))
                if os.path.isdir(p) and p not in dirs:
                    dirs.append(p)
                    try:
                        os.add_dll_directory(p)
                    except Exception:
                        pass
        if dirs:
            os.environ["PATH"] = ";".join(dirs + [os.environ.get("PATH", "")])
        return bool(dirs)

    def _load(self, size: str):
        from faster_whisper import WhisperModel
        errors = []
        have_dlls = self._setup_dlls()
        # CUDA-whisper не уживается в одном процессе с .NET-рантаймом
        # (pywebview/pythonnet): cuDNN валит процесс молча. Если CLR загружен —
        # сразу CPU int8 (чуть медленнее, зато стабильно).
        if any(m in sys.modules for m in ("clr", "clr_loader", "pythonnet")):
            have_dlls = False  # CLR в процессе: CUDA-whisper не выживет
        if have_dlls:
            try:
                self._model = WhisperModel(
                    size, device="cuda", compute_type="float16",
                    download_root=str(self.models_dir),
                )
                self._device = "cuda"
                return
            except Exception as e:
                errors.append(f"cuda: {e}")
                self._model = None
        self._model = WhisperModel(
            size, device="cpu", compute_type="int8",
            download_root=str(self.models_dir),
        )
        self._device = "cpu"
        if errors:
            logging.getLogger("raven.speech").warning(
                "STT на GPU не поднялся (%s) — ухожу на CPU", "; ".join(errors))

    # ---------- воркер ----------
    def _ensure_worker(self):
        import socket as _socket
        if self._worker_sock is not None:
            return
        import struct  # noqa: F401
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--stt-worker"]
        else:
            cmd = [sys.executable, str(Path(__file__).resolve().parent
                                       / "raven.py"), "--stt-worker"]
        port_file = self.models_dir.parent / "stt_worker.port"
        port_file.unlink(missing_ok=True)
        subprocess.Popen(
            cmd + [str(port_file)],
            stdout=open(self.models_dir.parent / "stt_worker_stdout.log", "ab"),
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW)
        # ждём файл с портом (воркер грузит модель до 2-3 минут на CPU)
        t0 = time.time()
        while time.time() - t0 < 180:
            if port_file.exists():
                try:
                    port = int(port_file.read_text("ascii").strip())
                    sock = _socket.create_connection(("127.0.0.1", port),
                                                     timeout=5)
                    self._worker_sock = sock
                    return
                except Exception:
                    pass
            time.sleep(0.5)
        raise RuntimeError("STT-воркер не поднялся")

    def _worker_call(self, wav_path: Path, language: str, size: str) -> dict:
        import struct
        self._ensure_worker()
        for attempt in (0, 1):
            try:
                req = json.dumps({"tmp": str(wav_path), "lang": language,
                                  "size": size}, ensure_ascii=False)
                payload = req.encode("utf-8")
                sock = self._worker_sock
                sock.sendall(struct.pack("<I", len(payload)) + payload)
                header = self._recv_all(sock, 4)
                (n,) = struct.unpack("<I", header)
                body = json.loads(self._recv_all(sock, n).decode("utf-8"))
                if body.get("error"):
                    raise RuntimeError(body["error"])
                return body["res"]
            except Exception:
                try:
                    self._worker_sock.close()
                except Exception:
                    pass
                self._worker_sock = None
                if attempt == 0:
                    self._ensure_worker()
                    continue
                raise

    @staticmethod
    def _recv_all(sock, n):
        import socket as _socket
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise BrokenPipeError("STT-воркер закрыл соединение")
            buf += chunk
        return buf

    def transcribe(self, wav_path: Path, language: str = "ru", size: str = "small") -> dict:
        if self.worker_mode:
            with self._lock:
                return self._worker_call(wav_path, language, size)
        return self._transcribe_local(wav_path, language, size)

    def _transcribe_local(self, wav_path: Path, language: str = "ru",
                          size: str = "small") -> dict:
        with self._lock:
            if self._model is None or self._current_size != size:
                self._load(size)
                self._current_size = size
            audio = self._read_wav(wav_path)
            t0 = time.time()
            segments, info = self._model.transcribe(
                audio, language=language or None, beam_size=1,
                condition_on_previous_text=False,
            )
            text = " ".join(s.text.strip() for s in segments).strip()
            return {
                "text": text,
                "language": info.language,
                "device": self._device,
                "seconds": round(time.time() - t0, 1),
            }

    @staticmethod
    def _read_wav(path: Path):
        """PCM WAV → float32 моно 16 кГц (stdlib wave, без зависимости от av)."""
        import wave
        try:
            import numpy as np
        except ImportError:
            raise RuntimeError("numpy недоступен")
        with wave.open(str(path), "rb") as w:
            rate = w.getframerate()
            n = w.getnframes()
            raw = w.readframes(n)
            width = w.getsampwidth()
            channels = w.getnchannels()
        if width == 2:
            a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif width == 4:
            a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            a = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
            a = (a - 128.0) / 128.0
        if channels > 1:
            a = a.reshape(-1, channels).mean(axis=1)
        if rate != 16000 and len(a) > 0:
            # линейная ресемпляция — для речи достаточно
            new_len = int(round(len(a) * 16000.0 / rate))
            idx = np.clip((np.arange(new_len) * rate / 16000.0).astype(np.int64),
                          0, len(a) - 1)
            a = a[idx]
        return a

    _current_size = ""


class AsrWorker:
    """GigaAM-v3 (sherpa-onnx) в процессе venv-питона.

    В замороженном exe sherpa/onnxruntime не бандлится — поэтому воркер
    запускается питоном venv (Raven Desktop/.venv-train) как
    `raven.py --asr-worker <portfile>`, протокол — как у STT-воркера.
    """

    def __init__(self, venv_python: Path, asr_dir: Path):
        self.venv_python = Path(venv_python)
        self.asr_dir = Path(asr_dir)
        self.sock = None
        self.ok = (self.venv_python.exists()
                   and (self.asr_dir / "gigaam_v3_e2e_ctc_int8.onnx").exists())

    def _ensure(self):
        import socket as _socket
        if self.sock is not None:
            return
        port_file = self.asr_dir.parent / "asr_worker.port"
        port_file.unlink(missing_ok=True)
        # воркер — ВСЕГДА venv-питон + автономный скрипт: в замороженном exe
        # нет sherpa_onnx, а модули бандла из-под venv-питона не импортируются
        # (python314.dll конфликт). Скрипт копируем в asr-каталог (чистый).
        # stdout/stderr — в файлы: без них нативные библиотеки абортятся
        if getattr(sys, "frozen", False):
            worker_src = Path(sys._MEIPASS) / "raven_asr_worker.py"
        else:
            worker_src = Path(__file__).resolve().parent / "raven_asr_worker.py"
        worker_py = self.asr_dir / "raven_asr_worker.py"
        try:
            import shutil as _sh
            _sh.copy2(worker_src, worker_py)
        except Exception:
            pass
        self._worker_proc = subprocess.Popen(
            [str(self.venv_python), str(worker_py), str(port_file)],
            stdin=subprocess.DEVNULL,
            stdout=open(self.asr_dir / "asr_worker_stdout.log", "ab"),
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
            cwd=str(self.asr_dir))
        t0 = time.time()
        while time.time() - t0 < 60:
            if port_file.exists():
                try:
                    port = int(port_file.read_text("ascii").strip())
                    self.sock = _socket.create_connection(
                        ("127.0.0.1", port), timeout=5)
                    return
                except Exception:
                    pass
            time.sleep(0.5)
        raise RuntimeError("ASR-воркер не поднялся")

    def transcribe(self, wav_path: Path, language: str = "ru") -> dict:
        import socket as _socket
        import struct
        if not self.ok:
            raise RuntimeError("GigaAM недоступен")
        self._ensure()
        for attempt in (0, 1):
            try:
                req = json.dumps({"tmp": str(wav_path), "lang": language},
                                 ensure_ascii=False).encode("utf-8")
                self.sock.sendall(struct.pack("<I", len(req)) + req)
                header = b""
                while len(header) < 4:
                    c = self.sock.recv(4 - len(header))
                    if not c:
                        raise BrokenPipeError("воркер закрыл соединение")
                    header += c
                (n,) = struct.unpack("<I", header)
                body = b""
                while len(body) < n:
                    body += self.sock.recv(n - len(body))
                out = json.loads(body.decode("utf-8"))
                if out.get("error"):
                    raise RuntimeError(out["error"])
                return out["res"]
            except Exception:
                try:
                    self.sock.close()
                except Exception:
                    pass
                self.sock = None
                if attempt == 0:
                    self._ensure()
                    continue
                raise


class PiperTTS:
    """piper.exe с голосом ru_RU-irina — естественная озвучка.

    piper на Windows падает на кириллице в путях (espeak-ng-data ищет
    узким API), поэтому рантайм (exe + espeak-ng-data) и голос копируются
    рантайм-копия — в ASCII-пути на диске проекта (см. _runtime_dir).
    Голос берётся из app/piper/voices/*.onnx.
    """

    def _runtime_dir(self) -> Path:
        """ASCII-путь для рантайма piper: espeak-ng внутри piper не читает
        кириллицу в путях. Если путь проекта уже ASCII — работаем на месте;
        иначе рантайм-копия в <диск проекта>/RavenRuntime/piper (тот же
        диск, что и проект)."""
        src = str(self.src)
        if all(ord(c) < 128 for c in src):
            return self.src
        return Path(src[:3]) / "RavenRuntime" / "piper"

    def __init__(self, piper_dir: Path, cache_dir: Path = None):
        self.src = Path(piper_dir)
        # wav-кэш — общий с SAPI (data/tts_cache): раздаётся тем же роутом
        # и чистится той же LRU-гигиеной
        self.cache_dir = Path(cache_dir) if cache_dir else (
            Path(os.environ.get("LOCALAPPDATA") or str(self.src))
            / "Raven" / "piper")
        self.runtime = self._runtime_dir()
        self._lock = threading.Lock()
        self.ok = False
        self.exe = None
        self.voice = None
        try:
            self._ensure()
        except Exception:
            self.ok = False

    def _ensure(self):
        exe_src = self.src / "bin" / "piper"
        if not exe_src.exists():
            return
        self.runtime.mkdir(parents=True, exist_ok=True)
        if self.cache_dir != self.runtime:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        exe = self.runtime / "piper.exe"
        src_exe = exe_src / "piper.exe"
        if (not exe.exists()
                or exe.stat().st_size != src_exe.stat().st_size):
            for f in exe_src.iterdir():
                if f.is_file():
                    shutil.copy2(f, self.runtime / f.name)
            edst = self.runtime / "espeak-ng-data"
            if edst.exists():
                shutil.rmtree(edst, ignore_errors=True)
            if (exe_src / "espeak-ng-data").exists():
                shutil.copytree(exe_src / "espeak-ng-data", edst)
        for vf in sorted((self.src / "voices").glob("*.onnx")):
            dst = self.runtime / vf.name
            if not dst.exists() or dst.stat().st_size != vf.stat().st_size:
                shutil.copy2(vf, dst)
            if self.voice is None:
                self.voice = str(dst)
        self.exe = exe
        self.ok = bool(exe.exists() and self.voice)

    def synth_to_file(self, text: str, voice: str = "", rate: int = 0) -> Path:
        if not self.ok:
            raise RuntimeError("Piper не установлен (нужен app/piper)")
        text = " ".join(str(text).split()) or "..."
        h = hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]
        wav = self.cache_dir / f"{h}.wav"
        if wav.exists() and wav.stat().st_size > 1000:
            return wav
        # SAPI rate -10..10 → piper length_scale 1.4..0.6
        ls = max(0.6, min(1.4, 1.0 - int(rate) * 0.04))
        with self._lock:
            if wav.exists() and wav.stat().st_size > 1000:
                return wav
            tmp = wav.with_suffix(".tmp.wav")
            subprocess.run(
                [str(self.exe), "--model", self.voice,
                 "--length-scale", str(ls), "--output_file", str(tmp)],
                input=text.encode("utf-8"), check=True, timeout=180,
                creationflags=CREATE_NO_WINDOW, cwd=str(self.runtime),
            )
            tmp.replace(wav)
        return wav


def stt_worker_main(models_dir: Path, port_file: Path):
    """Рабочий процесс STT (Raven.exe --stt-worker): локальный сокет,
    протокол — 4 байта little-endian длины + JSON. Грузит модель сразу,
    уходит после 10 минут простоя."""
    import socket as _socket
    import struct
    import traceback

    log_f = open(Path(models_dir).parent / "stt_worker.log", "ab")
    try:
        worker = STT(Path(models_dir))
        srv = _socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        Path(port_file).write_text(str(srv.getsockname()[1]), "ascii")
        srv.settimeout(600)
        while True:
            try:
                conn, _ = srv.accept()
            except _socket.timeout:
                break  # 10 минут без обращений — уходим
            try:
                conn.settimeout(600)
                header = b""
                while len(header) < 4:
                    chunk = conn.recv(4 - len(header))
                    if not chunk:
                        raise ConnectionError("клиент закрыл соединение")
                    header += chunk
                (n,) = struct.unpack("<I", header)
                body = b""
                while len(body) < n:
                    chunk = conn.recv(n - len(body))
                    if not chunk:
                        raise ConnectionError("клиент закрыл соединение")
                    body += chunk
                req = json.loads(body.decode("utf-8"))
                res, err = None, None
                try:
                    res = worker.transcribe(Path(req["tmp"]),
                                            language=req.get("lang", "ru"),
                                            size=req.get("size", "small"))
                except Exception as e:
                    err = str(e)
                out = json.dumps({"res": res, "error": err},
                                 ensure_ascii=False).encode("utf-8")
                conn.sendall(struct.pack("<I", len(out)) + out)
            except Exception:
                log_f.write(("handler: " + traceback.format_exc())
                            .encode("utf-8"))
                log_f.flush()
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        srv.close()
    except Exception:
        log_f.write(("worker fatal: " + traceback.format_exc())
                    .encode("utf-8"))
        log_f.flush()


def gigaam_worker_main(asr_dir: Path, port_file: Path):
    """Процесс GigaAM-ASR (raven.py --asr-worker из venv-питона):
    локальный сокет, протокол — 4 байта длины + JSON {tmp, lang}."""
    import socket as _socket
    import struct
    import traceback

    log_f = open(Path(asr_dir).parent / "asr_worker.log", "ab")
    try:
        import sherpa_onnx
        rec = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
            model=str(Path(asr_dir) / "gigaam_v3_e2e_ctc_int8.onnx"),
            tokens=str(Path(asr_dir) / "gigaam_v3_e2e_ctc_tokens.txt"),
            num_threads=2)
        srv = _socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        Path(port_file).write_text(str(srv.getsockname()[1]), "ascii")
        srv.settimeout(600)
        while True:
            try:
                conn, _ = srv.accept()
            except _socket.timeout:
                break
            try:
                conn.settimeout(600)
                header = b""
                while len(header) < 4:
                    c = conn.recv(4 - len(header))
                    if not c:
                        raise ConnectionError("клиент закрыл соединение")
                    header += c
                (n,) = struct.unpack("<I", header)
                body = b""
                while len(body) < n:
                    body += conn.recv(n - len(body))
                req = json.loads(body.decode("utf-8"))
                res, err = None, None
                try:
                    samples = STT._read_wav(Path(req["tmp"]))
                    t0 = time.time()
                    stream = rec.create_stream()
                    stream.accept_waveform(16000, samples)
                    rec.decode_stream(stream)
                    text = stream.result.text.strip()
                    res = {"text": text, "device": "gigaam-cpu",
                           "seconds": round(time.time() - t0, 2)}
                except Exception as e:
                    err = str(e)
                out = json.dumps({"res": res, "error": err},
                                 ensure_ascii=False).encode("utf-8")
                conn.sendall(struct.pack("<I", len(out)) + out)
            except Exception:
                log_f.write(("handler: " + traceback.format_exc())
                            .encode("utf-8"))
                log_f.flush()
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
        srv.close()
    except Exception:
        log_f.write(("worker fatal: " + traceback.format_exc())
                    .encode("utf-8"))
        log_f.flush()
