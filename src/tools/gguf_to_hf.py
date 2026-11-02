# -*- coding: utf-8 -*-
"""GGUF -> fp16 safetensors (для QLoRA с низким пиком RAM)."""
import sys
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

gguf_path = Path(sys.argv[1]).resolve()
out_dir = Path(sys.argv[2]).resolve()
model_dir = str(gguf_path.parent)

print("Загружаю GGUF…", flush=True)
model = AutoModelForCausalLM.from_pretrained(
    model_dir, gguf_file=gguf_path.name, torch_dtype=torch.float16)
tok = AutoTokenizer.from_pretrained(model_dir, gguf_file=gguf_path.name)
print("Де квантование в fp16 (пик RAM ~16 ГБ)…", flush=True)
if hasattr(model, "dequantize"):
    model.dequantize()
model = model.to(torch.float16)
print("Сохраняю safetensors…", flush=True)
model.save_pretrained(out_dir, safe_serialization=True)
tok.save_pretrained(out_dir)
print("ГОТОВО:", out_dir)
