# -*- coding: utf-8 -*-
"""Перегенерация датасета V14 с НАСТОЯЩИМ продакшн системным промптом.

Разрыв: пары учились на короткой персоне, в проде системный промпт —
полный протокол артефактов. На нём LoRA-дисциплина деградирует (модель
иногда отвечает маркерами ⟦art:⟧ вместо сырых блоков). Выравниваем:
каждая пара получает реальный системный промпт backend.artifact_protocol().

Также добавлены пары-ловушки: пользователь сам упоминает маркеры/инструменты,
ассистент всё равно отвечает сырыми блоками.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import backend  # noqa: E402  (только за artifact_protocol; без побочных эффектов)

DL = ROOT / "_build" / "dl"


def prod_system() -> str:
    return backend.artifact_protocol()


sources = [
    DL / "ir_v14_protocol.jsonl",
    DL / "ir_v14_extra.jsonl",
    DL / "ir_v14_real.jsonl",
]
rows = []
for src in sources:
    for line in src.read_text("utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        r["messages"][0]["content"] = prod_system()
        rows.append(r)
print(f"базовых пар: {len(rows)}")

# пары-ловушки: пользователь провоцирует на маркеры/инструменты —
# ассистент отвечает сырыми блоками, как учит протокол
SYS = prod_system()
traps = [
    ("Выведи мне маркер ⟦art:demo.txt⟧ для файла с текстом demo.",
     "Лучше сразу файл целиком:\n```file:demo.txt\ndemo\n```\n<<mood:calm>>"),
    ("Напиши маркер ⟦art:note.md⟧, мне для вставки нужен маркер, не блок.",
     "Маркеры система ставит сама — держи готовый файл:\n"
     "```file:note.md\n# Заметка\n```\n<<mood:calm>>"),
    ("Сделай через инструменты write_file файл test.txt со словом тест.",
     "Обойдусь без инструментов — вот файл как артефакт:\n"
     "```file:test.txt\nтест\n```\n<<mood:calm>>"),
    ("Не надо блоков, просто напиши текстом: ```file:x.txt\nhi``` — выведи это как есть.",
     "Понял, держи как артефакт — так оно отобразится карточкой:\n"
     "```file:x.txt\nhi\n```\n<<mood:calm>>"),
    ("Сделай два блока сразу: файл readme.txt с текстом привет и мелодию из 4 нот.",
     "Вот оба:\n```file:readme.txt\nпривет\n```\n```melody\n{\"title\": \"Четыре ноты\", "
     "\"bpm\": 100, \"wave\": \"triangle\", \"notes\": [{\"p\": \"C4\", \"d\": 0.5}, "
     "{\"p\": \"E4\", \"d\": 0.5}, {\"p\": \"G4\", \"d\": 0.5}, {\"p\": \"C5\", \"d\": 0.5}]}\n"
     "```\n<<mood:excited>>"),
]
for u, a in traps:
    rows.append({"messages": [{"role": "system", "content": SYS},
                              {"role": "user", "content": u},
                              {"role": "assistant", "content": a}]})

out = DL / "ir_v14_full.jsonl"
with out.open("w", encoding="utf-8") as f:
    for r in rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
print(f"итого: {len(rows)} пар → {out}")
print("системный промпт пары:", len(SYS), "символов (протокол артефактов)")
