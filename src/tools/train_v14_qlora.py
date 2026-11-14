# -*- coding: utf-8 -*-
r"""QLoRA-дообучение I.R. V14 поверх Qwen3-8B (адаптация пайплайна
«Модель ИИ I.R. (оригинал)» → train_lora.py).

ВАЖНО (8 ГБ VRAM — впритык):
  * Остановите Raven (займёт GPU) перед запуском: Raven.exe → Выход.
  * 4-bit QLoRA, seq 1024, batch 1 + grad accum — должно влезть в 8 ГБ.
    Если OOM — уменьшите --seq до 768 или возьмите базу 4B (Qwen3-4B).
  * Требуется: pip install torch (cu128 для RTX 5060) transformers peft
    bitsandbytes datasets accelerate

Запуск:
    python train_v14_qlora.py --dataset ir_v14_dataset.jsonl
    # итог: ir_v14_lora/ (адаптер) → слить и конвертировать в GGUF:
    #   см. export в конце вывода и «Модель ИИ I.R. (оригинал)\export_gguf.py»
"""
import argparse
import json
from pathlib import Path

BASE_MODEL = "Qwen/Qwen3-8B"   # база ir-7b (Ir_Merged_7B_V13 = Qwen3-8B)
OUT_DIR = "ir_v14_lora"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--base", default=BASE_MODEL)
    ap.add_argument("--epochs", type=float, default=3.0)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--seq", type=int, default=1024)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--max-steps", type=int, default=0,
                    help="smoke-режим: столько шагов вместо полных эпох")
    ap.add_argument("--gguf", default="",
                    help="путь к локальному GGUF базы (загрузится через transformers)")
    args = ap.parse_args()

    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import (AutoModelForCausalLM, AutoTokenizer,
                              BitsAndBytesConfig, DataCollatorForSeq2Seq,
                              Trainer, TrainingArguments)

    rows = [json.loads(l) for l in Path(args.dataset).read_text("utf-8").splitlines() if l.strip()]
    if len(rows) < 20:
        print(f"Внимание: всего {len(rows)} примеров — для устойчивого эффекта "
              f"желательно 200+. Продолжаю.")
    # плоские пары {conversation, instruction, output} → chat-формат;
    # строки с готовыми messages (tool_calls и т.п.) проходят как есть
    chat_rows = []
    for r in rows:
        if "messages" in r:
            chat_rows.append({"messages": r["messages"]})
            continue
        msgs = []
        conv = (r.get("conversation") or "").strip()
        if conv:
            msgs.append({"role": "system", "content": conv})
        msgs.append({"role": "user", "content": r.get("instruction", "")})
        out = r.get("output", "")
        if out:
            msgs.append({"role": "assistant", "content": out})
        if len(msgs) >= 2:
            chat_rows.append({"messages": msgs})
    ds = Dataset.from_list(chat_rows)

    # волна 24 (14.11): bnb 0.50.2 (cp314) падал на этом CPU illegal
    # instruction — откат к 0.49.0; torchao-вариант не подошёл (peft-матрица:
    # int4-тренировка не поддержана). Комбо GGUF+квантизация в transformers
    # 5.x запрещено — база с HuggingFace (--base).
    bnb = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
    )
    if args.gguf:
        from pathlib import Path as _P
        gguf_path = _P(args.gguf).resolve()
        model_dir = str(gguf_path.parent)
        gguf_name = gguf_path.name
        print(f"База из локального GGUF: {gguf_name} (в {model_dir})")
        tok = AutoTokenizer.from_pretrained(model_dir, gguf_file=gguf_name)
        model = AutoModelForCausalLM.from_pretrained(
            model_dir, gguf_file=gguf_name, quantization_config=quant,
            device_map="auto", torch_dtype=torch.float16,
            trust_remote_code=True,
        )
    else:
        tok = AutoTokenizer.from_pretrained(args.base)
        model = AutoModelForCausalLM.from_pretrained(
            args.base, quantization_config=bnb, device_map="auto",
            dtype=torch.bfloat16, trust_remote_code=True,
        )
    model = prepare_model_for_kbit_training(model)
    model = get_peft_model(model, LoraConfig(
        r=args.lora_r, lora_alpha=args.lora_r * 2, lora_dropout=0.05,
        bias="none", task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
    ))
    model.print_trainable_parameters()

    def fmt(ex):
        text = tok.apply_chat_template(ex["messages"], tokenize=False,
                                       add_generation_prompt=False)
        enc = tok(text, truncation=True, max_length=args.seq)
        enc["labels"] = list(enc["input_ids"])
        return enc

    ds = ds.map(fmt, remove_columns=ds.column_names)

    trainer = Trainer(
        model=model,
        train_dataset=ds,
        args=TrainingArguments(
            output_dir=OUT_DIR,
            per_device_train_batch_size=1,
            gradient_accumulation_steps=8,
            num_train_epochs=args.epochs,
            max_steps=args.max_steps or -1,
            learning_rate=args.lr,
            lr_scheduler_type="cosine",
            logging_steps=5,
            save_strategy="epoch",
            bf16=False, fp16=True,
            report_to=[],
        ),
        data_collator=DataCollatorForSeq2Seq(tok, model=model),
        processing_class=tok,
    )
    trainer.train()
    trainer.save_model(OUT_DIR)
    tok.save_pretrained(OUT_DIR)
    print(f"\nГотово: адаптер в {OUT_DIR}/")
    print("Далее — слить с базой и экспортировать в GGUF:")
    print("  1) pip install gguf; python -m peft merge (см. «Модель ИИ I.R.")
    print("     (оригинал)/export_gguf.py» — там готовая конвертация)")
    print("  2) положите ir_v14.gguf в Raven Desktop\\app\\models\\")
    print("  3) Настройки → Перезапустить мозг")


if __name__ == "__main__":
    main()
