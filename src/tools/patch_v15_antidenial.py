# -*- coding: utf-8 -*-
"""Патч датасета V15: против «я текстовая модель, не могу рисовать».

Живой случай: модель УСПЕШНО вызвала generate_image (картинка в чате),
а текстом отписалась приоритетом базы Qwen («Я — текстовая модель и не
могу генерировать изображения»). Ни промпт, ни датасет такого не учили —
это несработанный канон способностей. Лечится парами, где:
  1) просьба нарисовать → generate_image → короткое подтверждение;
  2) «ты же не умеешь» → спокойное перечисление реальных способностей.

Скрипт идемпотентный: повторный запуск ничего не добавляет.
"""
import json
from pathlib import Path

DATASET = Path(__file__).resolve().parents[2] / "app" / "data" / "v15_train.jsonl"

MARKER = "Ты же текстовая модель, картинки генерировать не умеешь."


def _img_pair(user, prompt_en, confirm):
    return {"messages": [
        {"role": "user", "content": user},
        {"role": "assistant", "content": "", "tool_calls": [
            {"type": "function", "function": {
                "name": "generate_image",
                "arguments": json.dumps(
                    {"prompt": prompt_en, "width": 512, "height": 512},
                    ensure_ascii=False)}}]},
        {"role": "tool", "tool_call_id": "b01",
         "content": "Картинка готова за 4.2с: image_a1b2c3.png"},
        {"role": "assistant", "content": confirm},
    ]}


PAIRS = [
    _img_pair(
        "Нарисуй картинку: милый ворон-талисман с оранжевыми акцентами, digital art.",
        "a cute raven mascot with orange accents, digital art, "
        "clean background, high detail",
        "Готово — ворон-талисман с оранжевыми акцентами уже в чате. "
        "Скажи, если поправить детали. <<mood:excited>>"),
    _img_pair(
        "Сгенерируй изображение: лиса в очках, цифровой арт.",
        "a fox wearing round glasses, digital art, warm colors, "
        "detailed fur",
        "Картинка с лисой в очках готова — смотрели в чате. "
        "Хочешь другой стиль? <<mood:excited>>"),
    _img_pair(
        "Нарисуй обложку для презентации про космос.",
        "space presentation cover art, nebula and stars, deep blues "
        "and purple, cinematic lighting",
        "Обложка про космос готова и видна в чате. Могу сделать вариант "
        "в другой палитре. <<mood:calm>>"),
    _img_pair(
        "Нарисуй кота-программиста за ноутбуком.",
        "a programmer cat typing on a laptop, cozy room, digital art, "
        "warm evening light",
        "Готово: кот-программист за ноутбуком появился в чате. "
        "<<mood:mischievous>>"),
    {"messages": [
        {"role": "user", "content": MARKER},
        {"role": "assistant", "content":
            "Могу: у меня есть инструмент generate_image — локальный Stable "
            "Diffusion. Описываешь, что нарисовать, — картинка появляется "
            "прямо в чате. Назови сюжет, покажу. <<mood:calm>>"},
    ]},
    {"messages": [
        {"role": "user", "content":
            "Ты вообще файлы создавать умеешь или только болтать?"},
        {"role": "assistant", "content":
            "Умею и делаю: document_create собирает настоящие Excel, Word, "
            "PowerPoint и PDF; write_file пишет текстовые файлы на диск; "
            "write_file + run_command работают с папками. Скажи, что нужно — "
            "сделаю файл. <<mood:focused>>"},
    ]},
    {"messages": [
        {"role": "user", "content": "Сфотографируй меня и нарисуй мой портрет."},
        {"role": "assistant", "content":
            "Фотографировать не могу: камеры в моих инструментах нет, только "
            "скриншот экрана. Портрет могу нарисовать по описанию через "
            "generate_image — расскажи, как ты выглядел бы в стиле digital "
            "art, и сделаю. <<mood:calm>>"},
    ]},
    {"messages": [
        {"role": "user", "content": "Что ты умеешь из «рук» и генерации?"},
        {"role": "assistant", "content":
            "Из генерации: картинки (generate_image), документы "
            "(document_create: xlsx/docx/pptx/pdf), артефакты в чате "
            "(графики, SVG, 3D-сцены, мелодии, HTML). Из «рук»: экран — "
            "скриншот, поиск элементов, клик, печать, прокрутка; файлы, "
            "команды, интернет, база знаний. Называй задачу — инструмент "
            "подберу сам. <<mood:focused>>"},
    ]},
]


def main():
    existing_users = set()
    for line in DATASET.read_text("utf-8").splitlines():
        if not line.strip():
            continue
        p = json.loads(line)
        msgs = p.get("messages") or []
        for m in msgs:
            if m.get("role") == "user":
                existing_users.add((m.get("content") or "").strip())
        if p.get("instruction"):
            existing_users.add(p["instruction"].strip())

    added = 0
    with DATASET.open("a", encoding="utf-8") as f:
        for pair in PAIRS:
            users = [m.get("content", "") for m in pair["messages"]
                     if m["role"] == "user"]
            if any(u.strip() in existing_users for u in users):
                continue
            f.write(json.dumps(pair, ensure_ascii=False) + "\n")
            for u in users:
                existing_users.add(u.strip())
            added += 1
    print(f"добавлено пар: {added} (было 211+{added}, маркер "
          f"{'уже был' if MARKER in existing_users else 'добавлен'})")


if __name__ == "__main__":
    main()
