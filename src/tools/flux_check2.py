# -*- coding: utf-8 -*-
"""Поиск живых источников clip_l и ae (VAE) для Flux в sd.cpp."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from db import Store  # noqa: E402
from huggingface_hub import HfApi  # noqa: E402

token = (Store(ROOT / "app" / "data").load_settings()
         .get("openrouter_key") or "").strip() or None
api = HfApi(token=token)

CLIP_CANDIDATES = [
    ("Comfyanonymous/flux-text-encoders", "clip_l.safetensors"),
    ("comfyanonymous/flux_text_encoders", "clip_l.safetensors"),
    ("Comfy-Org/flux1-schnell", "clip_l.safetensors"),
    ("city96/flux-text-encoders", "clip_l.safetensors"),
    ("zer0int/CLIP-GmP-ViT-L-14", "text_encoder/model.safetensors"),
]
VAE_CANDIDATES = [
    ("Comfy-Org/flux1-schnell", "ae.safetensors"),
    ("Freepik/flux.1-schnell", "ae.safetensors"),
    ("city96/FLUX.1-schnell-gguf", "ae.safetensors"),
    ("gorilla305/flux-vae", "ae.safetensors"),
    ("mcmonkey/Flux_VAE", "ae.safetensors"),
]

for label, cands in (("clip_l", CLIP_CANDIDATES), ("vae", VAE_CANDIDATES)):
    for repo, fn in cands:
        try:
            api.model_info(repo, timeout=15)
            # файл существует?
            print(label, "РЕПО OK:", repo, "— проверяю файл…", flush=True)
            try:
                api.get_paths_info(repo, [fn], timeout=15)
                print(label, "ФАЙЛ ЕСТЬ:", repo, fn, flush=True)
            except Exception as e2:
                print(label, "файла нет:", repo, fn, str(e2)[:60], flush=True)
        except Exception as e:
            print(label, "—", repo, "недоступно:", str(e)[:60], flush=True)
