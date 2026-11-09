# -*- coding: utf-8 -*-
"""Проверка доступности HF-репозиториев Flux-компонентов."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from db import Store  # noqa: E402
from huggingface_hub import HfApi  # noqa: E402

token = (Store(ROOT / "app" / "data").load_settings()
         .get("openrouter_key") or "").strip() or None
api = HfApi(token=token)
for repo in ("comfyanonymous/flux-text-encoders",
             "black-forest-labs/FLUX.1-schnell",
             "city96/FLUX.1-schnell-gguf"):
    try:
        info = api.model_info(repo, timeout=20)
        print(repo, "OK, gated:", getattr(info, "gated", "?"))
    except Exception as e:
        print(repo, "ОШИБКА:", str(e)[:110])
