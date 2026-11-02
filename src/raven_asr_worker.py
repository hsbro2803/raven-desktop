# -*- coding: utf-8 -*-
"""Автономный ASR-воркер Raven: GigaAM-v3 (sherpa-onnx) без зависимостей
от бандла. Запускается venv-питоном: raven_asr_worker.py <port_file>.

Протокол: 4 байта little-endian длины + JSON {tmp, lang} → ответ {res|error}.
"""
import json
import socket
import struct
import sys
import time
import traceback
import wave
from pathlib import Path

import sherpa_onnx


def read_wav(path: Path):
    """PCM WAV → float32 моно 16 кГц (как STT._read_wav в speech.py)."""
    import numpy as np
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
        new_len = int(round(len(a) * 16000.0 / rate))
        idx = np.clip((np.arange(new_len) * rate / 16000.0).astype(np.int64),
                      0, len(a) - 1)
        a = a[idx]
    return a


def main():
    asr_dir = Path(__file__).resolve().parent
    port_file = Path(sys.argv[1]) if len(sys.argv) > 1 else asr_dir / "asr_worker.port"
    log_f = open(asr_dir / "asr_worker.log", "ab")
    try:
        import sherpa_onnx as _sx
        rec = _sx.OfflineRecognizer.from_nemo_ctc(
            model=str(asr_dir / "gigaam_v3_e2e_ctc_int8.onnx"),
            tokens=str(asr_dir / "gigaam_v3_e2e_ctc_tokens.txt"),
            num_threads=2)
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port_file.write_text(str(srv.getsockname()[1]), "ascii")
        srv.settimeout(600)
        while True:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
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
                    samples = read_wav(Path(req["tmp"]))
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


if __name__ == "__main__":
    main()
