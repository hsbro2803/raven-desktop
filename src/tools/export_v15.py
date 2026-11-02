# -*- coding: utf-8 -*-
"""Экспорт V14: слить адаптер с базой → GGUF F16 → Q4_K_M."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
Q = ROOT / "_build" / "quantize"

print("1) слияние адаптера с базой (unsloth)…", flush=True)
from unsloth import FastLanguageModel  # noqa: E402

model, tok = FastLanguageModel.from_pretrained(
    model_name=str(ROOT / "ir_v15_lora"),
    max_seq_length=2048,
    load_in_4bit=True,
    offload_layers="auto",
)
model.save_pretrained_merged(str(ROOT / "ir_v15_lora-gguf"), tok,
                             save_method="merged_16bit")
print("слияние готово", flush=True)

print("2) convert_hf_to_gguf → F16…", flush=True)
r = subprocess.run(
    [sys.executable, str(Q / "llama.cpp-b12018" / "convert_hf_to_gguf.py"),
     str(ROOT / "ir_v15_lora-gguf"),
     "--outfile", str(Q / "ir-v15-f16.gguf"), "--outtype", "f16"],
    cwd=str(Q))
assert r.returncode == 0, "конвертация не удалась"
print("F16 готов", flush=True)

print("3) квантование Q4_K_M…", flush=True)
r = subprocess.run(
    [str(Q / "bin" / "llama-quantize.exe"),
     str(Q / "ir-v15-f16.gguf"), str(Q / "ir-v15-q4_k_m.gguf"), "Q4_K_M"],
    cwd=str(Q / "bin"))
assert r.returncode == 0, "квантование не удалось"
print("Q4_K_M готов:", Q / "ir-v15-q4_k_m.gguf", flush=True)
