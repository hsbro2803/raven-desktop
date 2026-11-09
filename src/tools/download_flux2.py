# -*- coding: utf-8 -*-
"""Добрать clip_l и ae (VAE) для Flux из живых зеркал (с фолбэками)."""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from db import Store  # noqa: E402
from huggingface_hub import hf_hub_download  # noqa: E402

store = Store(ROOT / "app" / "data")
token = (store.load_settings().get("openrouter_key") or "").strip() or None
DEST = ROOT / "app" / "sd" / "models" / "flux"
DEST.mkdir(parents=True, exist_ok=True)

WANTED = {
    "clip_l.safetensors": [
        ("Comfy-Org/flux1-schnell", "split_files/text_encoders/clip_l.safetensors"),
        ("Comfy-Org/flux1-schnell", "clip_l.safetensors"),
        ("comfyanonymous/flux_text_encoders", "clip_l.safetensors"),
    ],
    "ae.safetensors": [
        ("Comfy-Org/flux1-schnell", "split_files/vae/ae.safetensors"),
        ("Comfy-Org/flux1-schnell", "ae.safetensors"),
    ],
}

for local, candidates in WANTED.items():
    out = DEST / local
    if out.exists() and out.stat().st_size > 1_000_000:
        print("есть:", local, flush=True)
        continue
    for repo, fn in candidates:
        try:
            print("пробую:", repo, fn, flush=True)
            got = hf_hub_download(repo_id=repo, filename=fn, token=token)
            shutil.copy2(got, out)
            print("ГОТОВО:", local, f"{out.stat().st_size/1e6:.0f} МБ", flush=True)
            break
        except Exception as e:
            print("  мимо:", str(e)[:90], flush=True)
    else:
        print("!!! не нашёл", local, flush=True)
print("=== DONE ===")
