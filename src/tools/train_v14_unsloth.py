# -*- coding: utf-8 -*-
"""QLoRA-дообучение I.R. V14 через Unsloth — вариант под 8 ГБ VRAM.

Отличия от train_v14_qlora.py (vanilla transformers):
  * unsloth/Qwen3-8B-bnb-4bit — предквантованная база, грузится быстро и
    без распаковки safetensors в RAM (та самая нехватка памяти);
  * патченные ядра unsloth: x2-3 скорость, меньше VRAM;
  * bf16 (RTX 5060 умеет), use_gradient_checkpointing="unsloth";
  * модели грузится ОДИН раз (в старом скрипте был двойной from_pretrained).

Окружение: .venv-train (python 3.12) с torch cu128 + unsloth — см. отчёт.
Остановите Raven перед запуском: мозг занимает ~5 ГБ VRAM.

Запуск:
    .venv-train/Scripts/python.exe train_v14_unsloth.py --dataset ir_v14_full.jsonl
    # smoke (2 минуты): ... --max-steps 3
    # с экспортом GGUF: ... --gguf
"""
import argparse
import json
import os
from pathlib import Path

# кэш HuggingFace — на диске проекта (L:), не на C:
os.environ.setdefault(
    "HF_HOME",
    str(Path(__file__).resolve().parents[2] / "_build" / "hf_cache"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--base", default="unsloth/Qwen3-8B-bnb-4bit")
    ap.add_argument("--out", default="ir_v14_lora")
    ap.add_argument("--epochs", type=float, default=3.0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--seq", type=int, default=1024)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--max-steps", type=int, default=0,
                    help="smoke-режим: столько шагов вместо полных эпох")
    ap.add_argument("--gguf", action="store_true",
                    help="слить с базой и экспортировать GGUF q4_k_m")
    ap.add_argument("--offload-layers", default=None,
                    help="offload_layers для from_pretrained (auto — стриминг "
                         "слоёв из RAM, если модель не влезает в VRAM)")
    args = ap.parse_args()

    from unsloth import FastLanguageModel
    import torch
    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer

    rows = [json.loads(l) for l in
            Path(args.dataset).read_text("utf-8").splitlines() if l.strip()]
    print(f"Примеров в датасете: {len(rows)}")
    if len(rows) < 20:
        print("Внимание: мало примеров — продолжаю.")

    kwargs = {}
    if args.offload_layers:
        kwargs["offload_layers"] = args.offload_layers
    model, tok = FastLanguageModel.from_pretrained(
        model_name=args.base,
        max_seq_length=args.seq,
        load_in_4bit=True,
        dtype=None,  # auto: bf16 на RTX 5060
        **kwargs,
    )
    model = FastLanguageModel.get_peft_model(
        model,
        r=args.lora_r,
        lora_alpha=args.lora_r * 2,
        lora_dropout=0.0,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
        bias="none",
        use_gradient_checkpointing="unsloth",
        random_state=42,
    )
    model.print_trainable_parameters()

    def fmt(ex):
        return {"text": tok.apply_chat_template(ex["messages"], tokenize=False)}

    ds = Dataset.from_list(rows).map(fmt, remove_columns=["messages"])

    trainer = SFTTrainer(
        model=model,
        tokenizer=tok,
        train_dataset=ds,
        args=SFTConfig(
            dataset_text_field="text",
            output_dir=args.out,
            per_device_train_batch_size=1,
            gradient_accumulation_steps=8,
            num_train_epochs=args.epochs,
            max_steps=args.max_steps or -1,
            learning_rate=args.lr,
            lr_scheduler_type="cosine",
            warmup_ratio=0.03,
            logging_steps=5,
            save_strategy="no",
            bf16=torch.cuda.is_bf16_supported(),
            fp16=not torch.cuda.is_bf16_supported(),
            max_seq_length=args.seq,
            packing=False,
            report_to=[],
            optim="adamw_torch",  # bnb 8-bit оптимизатор падает на Celeron (0xc000001d)
            seed=42,
        ),
    )
    trainer.train()

    model.save_pretrained(args.out)
    tok.save_pretrained(args.out)
    print(f"\nАдаптер сохранён: {args.out}/")

    if args.gguf:
        print("Слияние с базой и экспорт GGUF (занимает несколько минут)…")
        model.save_pretrained_gguf(
            args.out + "-gguf", tok, quantization_method="q4_k_m")
        gg = Path(args.out + "-gguf")
        files = sorted(gg.glob("*.gguf"))
        print("GGUF:", files[0].name if files else "не найден",
              "→ скопируйте в Raven Desktop\\app\\models\\")


if __name__ == "__main__":
    main()
