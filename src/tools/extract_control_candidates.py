# -*- coding: utf-8 -*-
"""Кандидаты вопросов для контрольного набора v16 — из РЕАЛЬНЫХ диалогов.

Урок ТЕХДОК §3.2: контрольный набор писал тот же автор, что и промпт —
композит 95,6 «метрика самого себя». Здесь достаём из базы настоящие
вопросы владельца: после кураторства (30–50 штук) их прогоняют через
v15 и чистый Qwen3-8B и пересчитывают композит честно.

База открывается ТОЛЬКО НА ЧТЕНИЕ (sqlite mode=ro): Raven может работать
параллельно (WAL позволяет читателей), владелец ничего не меняет.
Файл кандидатов лежит в app/data (игнорится git) — вопросы личные,
в репозиторий не попадают.

Запуск: python tools/extract_control_candidates.py [--db путь] [--limit 150]
Выход:  app/data/control_candidates_v16.json
"""
import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "app" / "data" / "raven.db"
DEFAULT_OUT = ROOT / "app" / "data" / "control_candidates_v16.json"

# «служебные» реплики, не имеющие ценности для контрольного набора
NOISE_RE = re.compile(
    r"^(привет|здравствуй|спасибо|благодарю|ок|окей|да|нет|ага|угу|понял"
    r"|понятно|хорошо|ладно|как дела|что нового|доброе утро|добрый день"
    r"|добрый вечер|спокойной ночи|до свидания|пока|ну|продолжи|дальше"
    r"|хочу|нужно|сейчас|тест|проверка)\b.*$",
    re.I)

# императив — вопрос-задание (самый ценный класс для метрики)
IMPERATIVE_RE = re.compile(
    r"^(посчитай|переведи|сколько|найди|покажи|сделай|напиши|объясни"
    r"|расскажи|проверь|сгенерируй|создай|удали|сохрани|поставь|запусти"
    r"|составь|сравни|загрузи|импортируй|переименуй|собери|проанализируй"
    r"|открой|запомни|смоделируй|сводк|анализ|добавь|поменяй|измени|выключи"
    r"|включи|установи|отформатируй|как\s+сделать)"
    r"\b", re.I)

# слова-подсказки инструментов: такие вопросы проверяют ВЫБОР инструмента
TOOL_HINT_RE = re.compile(
    r"картинк|музык|\b3\s?d\b|модель|мисси|хук|напомин|напомни|файл|таблиц"
    r"|csv|xlsx|excel|диаграмм|график|сайт|знани|память|бэкап|скриншот"
    r"|экран|буфер|телеграм|плагин|проект|папк|почт|документ|pdf", re.I)

QUESTION_RE = re.compile(r"\?")
QWORD_RE = re.compile(
    r"\b(как|что|почему|зачем|когда|где|кто|какой|какая|какие|сколько|чем)\b",
    re.I)


def norm(text: str) -> str:
    """Нормализация для дедупликации: регистр, ё, пробелы, крайняя пунктуация."""
    t = text.lower().replace("ё", "е")
    t = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"^[^\wа-я]+|[^\wа-я]+$", "", t)


def score(text: str) -> int:
    s = 1
    if QUESTION_RE.search(text):
        s += 3
    if IMPERATIVE_RE.match(text):
        s += 3
    if TOOL_HINT_RE.search(text):
        s += 2
    if QWORD_RE.search(text):
        s += 1
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--limit", type=int, default=150)
    ap.add_argument("--min-score", type=int, default=3)
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        sys.exit(f"базы нет: {db_path}")

    # mode=ro: читаем параллельно с живым Raven, ничего не меняем
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    rows = conn.execute(
        "SELECT content, conversation_id FROM messages WHERE role='user'"
    ).fetchall()
    conn.close()

    seen: dict[str, dict] = {}
    total_user = 0
    for content, conv_id in rows:
        text = (content or "").strip()
        total_user += 1
        if not (12 <= len(text) <= 400):
            continue
        if text.startswith("/") or NOISE_RE.match(text):
            continue
        key = norm(text)
        if len(key) < 10:
            continue
        s = score(text)
        if key not in seen:
            seen[key] = {"question": text, "score": s, "seen": 1,
                         "conv_id": conv_id}
        else:
            seen[key]["seen"] += 1
            seen[key]["score"] += 1          # повтор = вопрос важный
            if len(text) > len(seen[key]["question"]):
                seen[key]["question"] = text

    ranked = [v for v in seen.values() if v["score"] >= args.min_score]
    ranked.sort(key=lambda v: (-v["score"], v["question"]))
    ranked = ranked[:args.limit]

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"generated": out.name, "total_user_messages": total_user,
                   "unique": len(seen), "candidates": ranked},
                  f, ensure_ascii=False, indent=1)

    print(f"сообщений владельца: {total_user} | уникальных: {len(seen)} "
          f"| кандидатов (score>={args.min_score}): {len(ranked)}")
    print(f"файл: {out}")
    print("\nТоп-15 для взгляда (кураторство вручную):")
    for i, c in enumerate(ranked[:15], 1):
        q = c["question"][:90] + ("…" if len(c["question"]) > 90 else "")
        print(f"{i:3}. [{c['score']}] {q}")
    print("\nДальше (план волны 21): вычеркнуть лишнее в файле кандидатов,")
    print("отобрать 30–50 штук → control_set_v16.py (формат как v15),")
    print("прогон: benchmark_v15.py --fresh на v15 и чистом Qwen3-8B.")


if __name__ == "__main__":
    main()
