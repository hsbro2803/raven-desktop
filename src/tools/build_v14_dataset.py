# -*- coding: utf-8 -*-
"""Экспорт диалогов Raven в датасет для дообучения I.R. V14.

Берёт пары (вопрос → ответ) из raven.db и пишет JSONL в формате чата Qwen:

    {"messages": [
        {"role": "system", "content": "<персона I.R.>"},
        {"role": "user", "content": "..."},
        {"role": "assistant", "content": "..."}
    ]}

Запуск:  python build_v14_dataset.py [выход.jsonl] [--min-len 8] [--max-len 4000]
Правила чистки: без артефакт-маркеров, без остановленных ответов,
дубликаты вопросов убираются.
"""
import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

SYSTEM_PROMPT = (
    "Ты — I.R. (Intelligent Resource), интеллект личного ассистента Raven. "
    "Ты работаешь полностью локально на компьютере пользователя. "
    "Отвечай на языке пользователя (по умолчанию — русский), по делу и "
    "дружелюбно, без воды. Форматируй ответы в Markdown."
)


def clean(text: str) -> str:
    text = re.sub(r"⟦art:[^\]⟧]+⟧", " ", text)
    text = re.sub(r"<<mood:[^>]*>>", "", text)
    text = re.sub(r"<<mem:[^>]*>>", "", text)
    return re.sub(r"\s+", " ", text).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="ir_v14_dataset.jsonl")
    ap.add_argument("--db", default=str(Path(__file__).resolve().parents[2]
                                        / "app" / "data" / "raven.db"))
    ap.add_argument("--min-len", type=int, default=8)
    ap.add_argument("--max-len", type=int, default=4000)
    args = ap.parse_args()

    if not Path(args.db).exists():
        sys.exit(f"База не найдена: {args.db}")
    conn = sqlite3.connect(args.db)
    convs = conn.execute("SELECT id, title FROM conversations ORDER BY created_at").fetchall()

    rows, seen = [], set()
    for cid, title in convs:
        msgs = conn.execute(
            "SELECT role, content, stopped FROM messages WHERE conversation_id=? "
            "ORDER BY created_at", (cid,)).fetchall()
        q = None
        for role, content, stopped in msgs:
            if role == "user":
                q = content
            elif role == "assistant" and q is not None:
                a = clean(content)
                u = clean(q)
                # фильтр качества: не учиться на старых ошибках модели —
                # выдуманные [art:]-теги, маркеры без файлов, пустышки,
                # самооправдания «я текстовая модель»
                bad = ("[art:" in a or "⟦art:" in a
                       or "я текстовая модель" in a.lower()
                       or a.startswith("Ошибка"))
                if (not stopped and not bad
                        and len(u) >= args.min_len and len(a) >= args.min_len
                        and len(u) <= args.max_len and len(a) <= args.max_len
                        and u.lower() not in seen):
                    seen.add(u.lower())
                    rows.append({"messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": u},
                        {"role": "assistant", "content": a},
                    ]})
                q = None

    out = Path(args.out)
    with out.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Готово: {len(rows)} примеров → {out}")
    print("Дальше: python train_v14_qlora.py --dataset", out)


if __name__ == "__main__":
    main()
