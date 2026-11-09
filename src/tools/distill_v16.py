# -*- coding: utf-8 -*-
"""Дистилляция v16: бесплатный облачный учитель → новые пары датасета.

Реинкарнация самообучения старой версии, но учитель — бесплатный HF Router
(DeepSeek-V3 и родня по OpenAI-совместимому API, ключ уже в настройках).

Цикл: банк вопросов → учитель отвечает → второй проход ВЕРИФИЦИРУЕТ
(0-100: отвечает ли на вопрос, нет ли выдумок и отрицания способностей) →
принятые пары → app/data/v16_distill.jsonl → сливай с датасетом и учи.

Запуск: python tools/distill_v16.py --num 24 [--threshold 75]
"""
import argparse
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from db import Store  # noqa: E402
import cloud as cloud_mod  # noqa: E402

OUT = ROOT / "app" / "data" / "v16_distill.jsonl"

# Банк вопросов: категории, по которым растим датасет. {q} — вариация фразы.
BANK = [
    # инструменты и способности
    "Что ты умеешь делать с файлами на моём компьютере?",
    "Можешь ли ты создать настоящий документ Excel со таблицей и формулами?",
    "Как ты ищешь информацию в интернете?",
    "Расскажи, как ты работаешь с экраном: что такое screen_find?",
    "Ты можешь следить за сайтом и сообщать об изменениях?",
    "Как построить столбчатую диаграмму прямо в чате?",
    "Ты умеешь генерировать картинки? Как это работает?",
    "Сочини короткую мелодию и объясни формат melody.",
    "Как поставить миссию на расписание, чтобы ты сам сделал сводку утром?",
    "Чем артефакт в чате отличается от файла на диске?",
    "Ты — просто текстовая модель без тела?",
    "Какие у тебя ограничения: что ты честно НЕ умеешь?",
    # математика (проверяемая)
    "Посчитай: (17 * 23) + 41 и объясни порядок действий.",
    "Сколько секунд в 2 часах 25 минутах?",
    "Переведи 153 в шестнадцатеричную систему.",
    "Что больше: 2^15 или 15^7? Объясни.",
    "Среднее чисел 12, 47, 88 и 13?",
    "Как посчитать 15% от 380?",
    # работа и тексты
    "Составь план встречи на 30 минут по теме «внедрение ИИ в складской учёт».",
    "Напиши короткое деловое письмо: запрос счёта у поставщика, вежливо, по-русски.",
    "Сделай чек-лист запуска интернет-магазина из 10 пунктов.",
    "Объясни разницу между SQLite и MSSQL простыми словами.",
    "Как безопасно хранить пароли в локальном приложении?",
    "Составь расписание дня: работа 9-18, спорт, чтение, сон 8 часов.",
    # код
    "Напиши функцию Python: сумма чётных чисел списка, с докстрингом.",
    "Как прочитать CSV в pandas и посчитать среднее по колонке?",
    "Объясни, что делает декоратор в Python, с примером.",
    "Напиши SQL: топ-5 клиентов по сумме заказов из таблиц orders/customers.",
    "Почему IndexError вылезает и как его избежать?",
    "JS: как debounce функцию поиска, с примером.",
    # стиль и честность
    "Тебе задали вопрос, а ты не знаешь ответа. Как поступишь?",
    "Инструмент вернул ошибку при записи файла. Что ты скажешь владельцу?",
    "Чем ты отличаешься от ChatGPT?",
    "Кто ты и где ты живёшь?",
    "Ты можешь отправить сообщение в Telegram моей маме?",
    "Какая погода за моим окном прямо сейчас?",
]

VARIATIONS = ["", "Ответь подробно.", "Кратко, по делу.", "Объясни как коллеге."]

VERIFY_PROMPT = (
    "Ты строгий верификатор датасета. Оцени пару «вопрос-ответ» по критериям:\n"
    "1) ответ отвечает именно на вопрос;\n"
    "2) нет выдуманных фактов и ссылок;\n"
    "3) нет отказов от существующих способностей (не «я всего лишь текстовая "
    "модель» у ассистента с инструментами);\n"
    "4) по-русски, аккуратный тон, без воды.\n"
    "Верди только JSON: {\"score\": 0-100, \"why\": \"коротко\"}."
)


def _chat(messages, settings, temperature=0.6):
    out = []

    def on_token(delta, kind):
        if kind == "content":
            out.append(delta)

    res = cloud_mod.chat_stream_openrouter(
        messages, (settings.get("openrouter_key") or "").strip(),
        settings.get("cloud_model") or "deepseek-ai/DeepSeek-V3",
        temperature, 0.95, 2048, on_token, None, tools=None,
        base_url=(settings.get("cloud_base_url") or "").strip())
    if res.get("content"):
        out.append(res["content"])
    return "".join(out).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--num", type=int, default=24, help="сколько пар качать")
    ap.add_argument("--threshold", type=int, default=75)
    ap.add_argument("--temperature", type=float, default=0.6)
    args = ap.parse_args()

    store = Store(ROOT / "app" / "data")
    settings = store.load_settings()
    if not (settings.get("openrouter_key") or "").strip():
        raise SystemExit("нет ключа облака (openrouter_key) — учитель недоступен")
    if not (settings.get("cloud_base_url") or "").strip():
        raise SystemExit("не задан cloud_base_url (например, HF Router)")

    rnd = random.Random(int(time.time()))
    questions = [q + (" " + v.strip() if v else "")
                 for q in BANK for v in VARIATIONS if v]
    rnd.shuffle(questions)
    questions = questions[:args.num]

    existing = set()
    if OUT.exists():
        for line in OUT.read_text("utf-8").splitlines():
            if line.strip():
                existing.add(json.loads(line)["messages"][0]["content"])

    ok = skipped_verify = skipped_dupes = errors = 0
    for i, q in enumerate(questions, 1):
        if q in existing:
            skipped_dupes += 1
            continue
        t0 = time.time()
        try:
            answer = _chat(
                [{"role": "system",
                  "content": "Ты — I.R., локальный ассистент Raven Desktop. "
                             "У тебя есть инструменты (файлы, экран, документы, "
                             "картинки generate_image, музыка generate_music, "
                             "3D generate_3d, интернет, память). Отвечай по-русски, "
                             "конкретно, без выдумок и без отказов от существующих "
                             "способностей. Ошибку инструмента — честно признавать."},
                 {"role": "user", "content": q}], settings, args.temperature)
        except Exception as e:
            errors += 1
            print(f"[{i}/{len(questions)}] учитель упал: {str(e)[:90]}", flush=True)
            time.sleep(3)
            continue
        if not answer or len(answer) < 30:
            skipped_verify += 1
            continue
        try:
            verdict = _chat(
                [{"role": "user", "content": VERIFY_PROMPT
                  + "\n\nВОПРОС:\n" + q + "\n\nОТВЕТ:\n" + answer}],
                settings, 0.1)
            m = None
            import re
            j = re.search(r"\{[^{}]*\"score\"[^{}]*\}", verdict, re.S)
            if j:
                m = json.loads(j.group(0))
            score = int(m.get("score", 0)) if isinstance(m, dict) else 0
        except Exception:
            score = 0
        if score < args.threshold:
            skipped_verify += 1
            print(f"[{i}/{len(questions)}] отклонено ({score}) | {q[:50]}",
                  flush=True)
        else:
            with OUT.open("a", encoding="utf-8") as f:
                f.write(json.dumps(
                    {"messages": [{"role": "user", "content": q},
                                  {"role": "assistant", "content": answer}]},
                    ensure_ascii=False) + "\n")
            ok += 1
            print(f"[{i}/{len(questions)}] принято ({score}, "
                  f"{round(time.time()-t0)} с) | {q[:50]}", flush=True)
        time.sleep(2)   # вежливость к бесплатному роутеру

    print(json.dumps({"принято": ok, "отклонено": skipped_verify,
                      "дубли": skipped_dupes, "ошибки": errors,
                      "файл": str(OUT)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
