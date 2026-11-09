# -*- coding: utf-8 -*-
"""Воркер 3D Raven: TripoSR (stabilityai/TripoSR) — картинка → GLB-меш.

Запускается СИСТЕМНЫМ питоном (torch/transformers не в бандле бэкенда —
паттерн raven_music_worker). tsr-пакет вендорен в src/vendor/triposr и
копируется в чистый каталог рядом со скриптом. torchmcubes заменён на
skimage (см. tsr/models/isosurface.py).

Устройство: CUDA при свободных ≥4.5 ГБ, иначе CPU (медленнее, но честно).
Первый запуск скачивает веса ~500 МБ из HF.

Запуск: python raven_tripo_worker.py <port_file>
"""
import json
import struct
import sys
import threading
import time
from pathlib import Path

# tsr-пакет лежит рядом со скриптом (чистый каталог)
sys.path.insert(0, str(Path(__file__).resolve().parent))


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


def main():
    port_file = Path(sys.argv[1])
    log("воркер 3D стартует")

    import torch
    from tsr.system import TSR

    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    if device != "cpu":
        free, total = torch.cuda.mem_get_info()
        log(f"CUDA: свободно {free / 2**30:.1f} из {total / 2**30:.1f} ГБ")
        if free < 4.5 * 2**30:
            log("VRAM < 4.5 ГБ — на CPU")
            device = "cpu"
    log("устройство:", device)

    # веса: локальный каталог с ремапнутым чекпойнтом (weights/model.ckpt —
    # ключи ViT переведены под transformers 5.x, см. tools/remap_triposr.py);
    # отсутствует — качаем оригинал с HF. load_state_dict разворачивает
    # обёртку {"state_dict": …} сам: старый from_pretrained этого не умеет
    weights_dir = Path(__file__).resolve().parent / "weights"
    if (weights_dir / "model.ckpt").exists():
        log("веса: локальные (ремап под transformers 5.x)")
        model = TSR.from_pretrained(str(weights_dir),
                                    config_name="config.yaml",
                                    weight_name="model.ckpt")
    else:
        log("веса: качаю stabilityai/TripoSR (~1.6 ГБ)")
        model = TSR.from_pretrained("stabilityai/TripoSR",
                                    config_name="config.yaml",
                                    weight_name="model.ckpt")
    model.renderer.set_chunk_size(8192)
    model.to(device)
    log("модель готова")

    import rembg
    from tsr.utils import remove_background, resize_foreground

    def image_to_glb(req):
        import numpy as np
        from PIL import Image
        img = Image.open(req["image"]).convert("RGB")
        resolution = min(320, max(64, int(req.get("resolution", 256))))
        log("фон убирается, разрешение сетки:", resolution)
        t0 = time.time()
        rembg_session = rembg.new_session()
        try:
            img = remove_background(img, rembg_session, force_remove=True)
            img = resize_foreground(img, 0.85).convert("RGB")  # rembg отдаёт RGBA!
        except Exception as e:
            log("rembg не удался, беру как есть:", str(e)[:80])
        # cond_image_size = 512: кормим ровно тем, под что учились
        if img.size != (512, 512):
            img = img.resize((512, 512), Image.LANCZOS)
        img = np.array(img).astype(np.float32) / 255.0
        # system.py ждёт "B Nv H W C" (каналы ПОСЛЕДНИЕ) и сам rearrange'ит
        # в "B Nv C H W" — CHW-транспонирование здесь ЛОМАЕТ раскладку
        img = img[None]
        with torch.no_grad():
            scene_codes = model(img, device=device)
            meshes = model.extract_mesh(scene_codes, resolution=resolution)
        mesh = meshes[0]
        out_path = req["out"]
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        mesh.export(out_path, file_type="glb")
        tris = len(mesh.faces)
        dt = round(time.time() - t0, 1)
        log(f"готово: {out_path} ({tris} треугольников, {dt} с)")
        return {"ok": True, "path": out_path, "triangles": tris,
                "seconds": dt, "device": device}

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
            try:
                res = image_to_glb(req)
            except Exception as e:
                log("ошибка генерации:", e)
                res = {"ok": False, "error": str(e)[:300]}
            payload = json.dumps(res, ensure_ascii=False).encode("utf-8")
            conn.sendall(struct.pack("<I", len(payload)) + payload)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            break
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
