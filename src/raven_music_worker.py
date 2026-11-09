# -*- coding: utf-8 -*-
"""Воркер музыки Raven: MusicGen-small (facebook/musicgen-small, ~300M).

Запускается СИСТЕМНЫМ питоном (torch/transformers есть там, в бандл
бэкенда они не входят — как raven_asr_worker). Протокол: socket JSON,
порт в файле. Генерация: prompt → WAV 32 кГц моно.

Запуск: python raven_music_worker.py <port_file>
"""
import json
import struct
import sys
import threading
import time
from pathlib import Path


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


def main():
    port_file = Path(sys.argv[1])
    log("воркер музыки стартует")

    import torch
    from transformers import MusicgenForConditionalGeneration, AutoProcessor

    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda":
        free, total = torch.cuda.mem_get_info()
        log(f"CUDA: свободно {free / 2**30:.1f} из {total / 2**30:.1f} ГБ")
        if free < 3.0 * 2**30:
            log("VRAM < 3 ГБ — ухожу на CPU (медленнее, но честно)")
            device = "cpu"
    log("устройство:", device)

    model = MusicgenForConditionalGeneration.from_pretrained(
        "facebook/musicgen-small").to(device)
    processor = AutoProcessor.from_pretrained("facebook/musicgen-small")
    log("модель готова")

    import socket as _socket
    srv = _socket.socket()
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(2)
    port_file.write_text(str(port), "ascii")
    log("порт:", port)

    def handle(conn):
        try:
            header = b""
            while len(header) < 4:
                c = conn.recv(4 - len(header))
                if not c:
                    return
                header += c
            (n,) = struct.unpack("<I", header)
            body = b""
            while len(body) < n:
                body += conn.recv(n - len(body))
            req = json.loads(body.decode("utf-8"))
            prompt = str(req.get("prompt", ""))[:500]
            seconds = min(30, max(3, float(req.get("seconds", 10))))
            log("генерация:", prompt[:60], f"({seconds}с)")
            t0 = time.time()
            inputs = processor(text=[prompt], padding=True,
                               return_tensors="pt").to(device)
            audio = model.generate(**inputs,
                                   max_new_tokens=int(seconds * 50),
                                   do_sample=True,
                                   guidance_scale=3.0)
            sr = model.config.audio_encoder.sampling_rate
            arr = audio[0, 0].float().cpu().numpy()
            peak = float(abs(arr).max() or 0.0)
            if peak > 0.99:
                arr *= 0.99 / peak
            # WAV stdlib'ом: scipy в системе может отсутствовать
            import wave
            out_path = req.get("out") or "music_gen.wav"
            pcm = (arr * 32767).astype("<i2")
            with wave.open(out_path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(pcm.tobytes())
            res = {"ok": True, "path": out_path, "sr": sr,
                   "seconds": round(time.time() - t0, 1),
                   "device": device}
            log("готово за", res["seconds"], "с →", out_path)
        except Exception as e:
            log("ошибка генерации:", e)
            res = {"ok": False, "error": str(e)[:300]}
        try:
            payload = json.dumps(res, ensure_ascii=False).encode("utf-8")
            conn.sendall(struct.pack("<I", len(payload)) + payload)
        except Exception:
            pass
        finally:
            conn.close()

    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            break
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
