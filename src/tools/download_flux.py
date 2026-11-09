# -*- coding: utf-8 -*-
"""Скачать компоненты Flux Schnell для sd.cpp (~9 ГБ, один раз).

Файлы → app/sd/models/flux/:
  flux1-schnell-Q4_K_S.gguf      — диффузия (city96/FLUX.1-schnell-gguf)
  t5xxl-Q4_K_S.gguf              — текстовый кодировщик (city96/t5-v1_1-xxl-encoder-gguf)
  clip_l.safetensors             — CLIP-L (comfyanonymous/flux-text-encoders)
  ae.safetensors                 — VAE (black-forest-labs/FLUX.1-schnell, apache-2.0)

HF-токен берётся из настроек Raven (DPAPI). Догружает частичные файлы.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from db import Store  # noqa: E402

FILES = [
    ("city96/FLUX.1-schnell-gguf", "flux1-schnell-Q4_K_S.gguf", "flux1-schnell-Q4_K_S.gguf"),
    ("city96/t5-v1_1-xxl-encoder-gguf", "t5-v1_1-xxl-encoder-Q4_K_S.gguf", "t5xxl-Q4_K_S.gguf"),
    ("comfyanonymous/flux-text-encoders", "clip_l.safetensors", "clip_l.safetensors"),
    ("black-forest-labs/FLUX.1-schnell", "ae.safetensors", "ae.safetensors"),
]


def main():
    from huggingface_hub import hf_hub_download
    store = Store(ROOT / "app" / "data")
    settings = store.load_settings()
    token = (settings.get("openrouter_key") or "").strip() or None
    dest = ROOT / "app" / "sd" / "models" / "flux"
    dest.mkdir(parents=True, exist_ok=True)
    for repo, fname, local in FILES:
        out = dest / local
        if out.exists() and out.stat().st_size > 1_000_000:
            print("есть:", local, flush=True)
            continue
        print("качаю:", repo, fname, flush=True)
        got = hf_hub_download(repo_id=repo, filename=fname, token=token)
        import shutil
        shutil.copy2(got, out)
        print("готово:", local, f"{out.stat().st_size / 1e9:.2f} ГБ", flush=True)
    print("=== FLUX READY ===")


if __name__ == "__main__":
    main()
