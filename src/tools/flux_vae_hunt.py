# -*- coding: utf-8 -*-
"""Найти не гейтнутый ae.safetensors (VAE Flux) через поиск HF и скачать."""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from db import Store  # noqa: E402
from huggingface_hub import HfApi, hf_hub_download  # noqa: E402

token = (Store(ROOT / "app" / "data").load_settings()
         .get("openrouter_key") or "").strip() or None
api = HfApi(token=token)

out = ROOT / "app" / "sd" / "models" / "flux" / "ae.safetensors"
if out.exists() and out.stat().st_size > 1_000_000:
    print("уже есть")
    raise SystemExit

seen = []
for query in ("flux vae ae", "FLUX ae.safetensors", "flux1 vae"):
    try:
        for m in api.list_models(search=query, limit=15):
            seen.append(m.id)
    except Exception as e:
        print("поиск мимо:", str(e)[:60], flush=True)
seen = list(dict.fromkeys(seen))[:20]
print("кандидаты:", seen, flush=True)

for repo in seen:
    if out.exists() and out.stat().st_size > 1_000_000:
        break
    for fn in ("ae.safetensors", "vae/ae.safetensors",
               "split_files/vae/ae.safetensors"):
        try:
            print("пробую:", repo, fn, flush=True)
            got = hf_hub_download(repo_id=repo, filename=fn, token=token)
            shutil.copy2(got, out)
            print("ГОТОВО:", repo, fn,
                  f"{out.stat().st_size/1e6:.0f} МБ", flush=True)
            break
        except Exception as e:
            print("  мимо:", str(e)[:80], flush=True)

print("=== VAE HUNT DONE ===" if out.exists() else "=== VAE НЕ НАЙДЕН ===")
