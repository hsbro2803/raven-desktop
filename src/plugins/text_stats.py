# -*- coding: utf-8 -*-
"""
Пример плагина: statistics по текстовому файлу.

Как это работает: любой .py в папке plugins/ становится инструментом агента.
Имя, описание, схема аргументов и уровень разрешения подтягиваются сами;
файлы с ошибкой не ломают Raven — их видно в Настройках и в GET /api/plugins.

Хотите свой инструмент — скопируйте этот файл, поменяйте TOOL и run().
Кнопка «Обновить» в Настройках перечитает папку без перезапуска.

Важная деталь: path проверяется через tools_def.check_path, то есть живёт в
тех же разрешённых папках (agent_roots), что и встроенный read_file. Плагин
не получает доступ «ко всему дому» просто потому, что он плагин.
"""
import re

import tools_def

TOOL = {
    "name": "text_stats",
    "description": (
        "Посчитать статистику текстового файла: размер, строки, слова, "
        "средняя длина слова, самые частые слова. Аргумент — путь к файлу. "
        "Полезно для «сколько тут слов», «оцени объём», «найди повторяющиеся слова»."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Путь к текстовому файлу"},
            "top": {"type": "integer", "description": "Сколько частотных слов показать (по умолчанию 8)"},
        },
        "required": ["path"],
    },
    "permission": "auto",       # только чтение внутри разрешённых папок
    "summary": lambda args: f"считаю статистику: {args.get('path', '')}",
}


def run(args, ctx):
    path = str(args.get("path", ""))
    if not path:
        return "Ошибка: не задан путь до файла"
    try:
        p = tools_def.check_path(ctx["settings"], path)
    except Exception as e:
        return f"Ошибка: {e}"
    if not p.is_file():
        return f"Ошибка: файл не найден: {p}"
    try:
        raw = p.read_bytes()[: tools_def.MAX_FILE_BYTES].decode("utf-8", "replace")
    except OSError as e:
        return f"Ошибка: не удалось прочитать — {e}"

    words = re.findall(r"[\w\u0400-\u04FF]+", raw.lower())
    top_n = max(1, min(30, int(args.get("top") or 8)))
    freq = {}
    for w in words:
        if len(w) > 2:
            freq[w] = freq.get(w, 0) + 1
    top = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
    lines = raw.count("\n") + (1 if raw and not raw.endswith("\n") else 0)
    avg = round(sum(len(w) for w in words) / len(words), 2) if words else 0

    return "\n".join([
        f"файл: {p.name}",
        f"символов: {len(raw)}, строк: {lines}",
        f"слов: {len(words)}, уникальных: {len(freq)}",
        f"средняя длина слова: {avg}",
        "частые слова: " + (", ".join(f"{w}×{c}" for w, c in top) or "—"),
    ])
