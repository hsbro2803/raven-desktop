# -*- coding: utf-8 -*-
"""Прямой репродукс TripoSR с ПОЛНЫМ трейсбеком (без воркера/сокета)."""
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app" / "triposr"))

import numpy as np
import rembg
import torch
from PIL import Image
from tsr.system import TSR

img = Image.open(str(ROOT / "_build" / "test_chair.png")).convert("RGB")
session = rembg.new_session()
img = rembg.remove(img, session=session, force_remove=True)
from tsr.utils import resize_foreground
img = resize_foreground(img, 0.85).convert("RGB")   # rembg отдаёт RGBA!
print("после foreground:", img.size)
img = img.resize((512, 512), Image.LANCZOS)
arr = np.array(img).astype(np.float32) / 255.0
arr = arr[None]   # system.py ждёт "B Nv H W C" и сам rearrange'ит
print("тензор:", arr.shape)

model = TSR.from_pretrained(str(ROOT / "app" / "triposr" / "weights"),
                            config_name="config.yaml",
                            weight_name="model.ckpt")
model.renderer.set_chunk_size(8192)
model.to("cpu")
print("модель загружена, forward…")
try:
    with torch.no_grad():
        codes = model(arr, device="cpu")
        meshes = model.extract_mesh(codes, resolution=128)
    meshes[0].export(str(ROOT / "_build" / "repro.glb"), file_type="glb")
    print("=== РЕПРОДУКС УСПЕШЕН ===")
except Exception:
    traceback.print_exc()
