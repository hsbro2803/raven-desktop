# -*- coding: utf-8 -*-
"""Экспорт V15 без unsloth: ручное слияние адаптера на CPU → GGUF."""
import os
import sys
import time
from pathlib import Path

# кэш HuggingFace — на диске проекта (L:), не на C:
os.environ.setdefault(
    "HF_HOME",
    str(Path(__file__).resolve().parents[2] / "_build" / "hf_cache"))

ROOT = Path(__file__).resolve().parents[2]
Q = ROOT / "_build" / "quantize"
OUT = ROOT / "ir_v15_lora-gguf"

print("1) база bf16 на CPU + адаптер…", flush=True)
import torch  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: E402
from peft import PeftModel  # noqa: E402

tok = AutoTokenizer.from_pretrained(str(ROOT / "ir_v15_lora"))
model = AutoModelForCausalLM.from_pretrained(
    "Qwen/Qwen3.5-9B", torch_dtype=torch.bfloat16, device_map="cpu",
    low_cpu_mem_usage=True)
model = PeftModel.from_pretrained(model, str(ROOT / "ir_v15_lora"))
print("   слияние…", flush=True)
model = model.merge_and_unload()

OUT.mkdir(parents=True, exist_ok=True)
print("2) сохранение слитой модели…", flush=True)
model.save_pretrained(OUT, safe_serialization=True)
tok.save_pretrained(OUT)
print("   готово", flush=True)

print("3) convert_hf_to_gguf → F16…", flush=True)
import subprocess  # noqa: E402
r = subprocess.run(
    [sys.executable, str(Q / "llama.cpp-b12018" / "convert_hf_to_gguf.py"),
     str(OUT), "--outfile", str(Q / "ir-v15-f16.gguf"), "--outtype", "f16"],
    cwd=str(Q))
assert r.returncode == 0, "конвертация не удалась"

print("4) квантование Q4_K_M…", flush=True)
r = subprocess.run(
    [str(Q / "bin" / "llama-quantize.exe"),
     str(Q / "ir-v15-f16.gguf"), str(Q / "ir-v15-q4_k_m.gguf"), "Q4_K_M"],
    cwd=str(Q / "bin"))
assert r.returncode == 0, "квантование не удалось"
print("Q4_K_M готов:", Q / "ir-v15-q4_k_m.gguf", flush=True)
