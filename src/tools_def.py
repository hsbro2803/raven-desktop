# -*- coding: utf-8 -*-
"""Инструменты агента Raven (волна 2).

Модель разрешений (по мотивам abacusai-bot):
  auto    — выполняется сразу (только чтение / безопасные вычисления)
  confirm — требует явного одобрения пользователя в чате

Файловые инструменты ограничены разрешёнными корнями (настройка agent_roots).
"""
import ast
import math
import os
import re
import vram
import subprocess
import shutil
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

MAX_FILE_BYTES = 200_000
MAX_OUTPUT_CHARS = 4_000
MAX_ROUNDS = 12

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Прочитать текстовый файл с диска пользователя. "
                           "В контекст модели попадает только начало файла "
                           "(до 4000 символов); большие файлы читайте по частям "
                           "через несколько вызовов, сместить окно нельзя.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Полный или относительный путь к файлу"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "Список файлов и папок в каталоге (имя, тип, размер, дата).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Путь к каталогу"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Найти файлы по маске (например *.txt) в каталоге и подкаталогах.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Каталог, с которого начать"},
                    "pattern": {"type": "string", "description": "Маска, напр. *.pdf или отчёт*"},
                },
                "required": ["path", "pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Создать или перезаписать текстовый файл. Требует одобрения пользователя.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Выполнить команду Windows (cmd). Требует одобрения пользователя. Используй только когда это действительно нужно.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "Точный калькулятор: арифметика, скобки, sqrt/pow/sin/cos/log и т.п. Пример: (2+3)*4/ sqrt(16).",
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {"type": "string"},
                },
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "datetime",
            "description": "Текущие дата и время на компьютере пользователя.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sys_info",
            "description": "Состояние компьютера: ОЗУ, диски, батарея, аптайм. Когда владелец спрашивает про загрузку/здоровье машины.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screenshot",
            "description": "Сделать скриншот экрана пользователя. Вернёт путь к PNG, который можно описать инструментом describe_image.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_image",
            "description": "Посмотреть на изображение глазами (VL-модель): опиши скриншот, фото или картинку по пути. Путь может быть результатом screenshot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Путь к png/jpg"},
                    "question": {"type": "string", "description": "Что узнать об изображении"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_clipboard",
            "description": "Прочитать текущий текст из буфера обмена пользователя.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_clipboard",
            "description": "Положить текст в буфер обмена пользователя.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_url",
            "description": "Прочитать веб-страницу по ссылке (или описание YouTube-видео). Вернёт заголовок и текст.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_image",
            "description": "Сгенерировать КАРТИНКУ по описанию (локальный Stable Diffusion, 512x512). Вернёт путь к PNG — картинка сама появится в чате. Промпт пиши на английском, детально.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Описание картинки на английском, напр. 'a cute raven mascot, orange accents, digital art'"},
                    "width": {"type": "integer", "description": "Ширина 256-1024, по умолчанию 512"},
                    "height": {"type": "integer", "description": "Высота 256-1024, по умолчанию 512"},
                    "steps": {"type": "integer", "description": "Шаги 1-8: больше — детальнее, дольше (по умолчанию 2)"},
                },
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Поиск в интернете (актуальные данные: курсы, доки, новости, цены). Вернёт список {название, адрес, фрагмент}. Короткий запрос на русском или английском.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Поисковый запрос"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_read",
            "description": "Прочитать текст страницы по адресу (после web_search — открыть найденное и процитировать). Вернёт {title, text}.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "http(s)-адрес страницы"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "knowledge_search",
            "description": "Поиск по базе знаний пользователя (загруженные документы). Вернёт релевантные фрагменты.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ingest_folder",
            "description": "Залить текстовые файлы из папки (заметки Obsidian, документация, папка проекта) в базу знаний — по одному документу на файл. Повторный вызов той же папки пропускает уже добавленное. Вернёт сводку. Используй для «добавь мои заметки в знания», «проиндексируй эту папку».",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Папка с файлами (рекурсивно)"},
                    "limit": {"type": "integer", "description": "Максимум файлов за вызов (по умолчанию 120)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "map_project",
            "description": "Построить карту папки-проекта: дерево файлов с размерами, классы и функции для Python, функции и классы для JS/TS (верхний уровень). Карта сохраняется в базу знаний и возвращается в ответе — используй перед «объясни, как устроен этот проект», «где что лежит в репозитории».",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Корень проекта"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screen_find",
            "description": "Найти элемент на ЭКРАНЕ по описанию: сделает скриншот, посмотрит VL-моделью и вернёт координаты центра (x, y) в пикселях экрана. Вызывай ПЕРЕД кликом — не придумывай координаты сам.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Что искать, напр. 'кнопка Пуск' или 'поле поиска'"},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screen_move",
            "description": "Переместить курсор мыши в точку (x, y), не нажимая кнопок.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                },
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screen_click",
            "description": "Кликнуть мышью в точке (x, y) экрана. button: left/right/middle; double=true для двойного клика. Требует одобрения пользователя.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "double": {"type": "boolean"},
                },
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screen_type",
            "description": "Напечатать текст как с клавиатуры в активное окно (кириллица работает). Сначала кликом или клавишами выбери поле ввода. Требует одобрения.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screen_key",
            "description": "Нажать клавишу или сочетание: 'enter', 'tab', 'esc', 'ctrl+s', 'alt+f4', 'win', 'ctrl+shift+esc', 'f5'. Требует одобрения.",
            "parameters": {
                "type": "object",
                "properties": {
                    "combo": {"type": "string"},
                },
                "required": ["combo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screen_scroll",
            "description": "Прокрутить колёсиком мыши: dy>0 — вверх, dy<0 — вниз (в щелчках); dx — вбок. Можно в точке (x, y). Требует одобрения.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dy": {"type": "integer"},
                    "dx": {"type": "integer"},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                },
                "required": ["dy"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "screen_drag",
            "description": "Перетащить: зажать кнопку мыши в (x1, y1), плавно тащить в (x2, y2), отпустить. Требует одобрения.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x1": {"type": "integer"},
                    "y1": {"type": "integer"},
                    "x2": {"type": "integer"},
                    "y2": {"type": "integer"},
                },
                "required": ["x1", "y1", "x2", "y2"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "document_create",
            "description": "Создать настоящий документ: Excel (xlsx), Word (docx), PowerPoint (pptx) или PDF — с кириллицей. Файл появится в чате и в панели артефактов. content зависит от типа: xlsx — {rows: [[заголовки],[данные]]}; docx — {paragraphs: [{text, heading?, bullet?} или строки]}; pptx — {slides: [{title, bullets: []}, первый слайд может иметь subtitle]}; pdf — {sections: [{heading, text}]}.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["xlsx", "docx", "pptx", "pdf"],
                             "description": "Тип документа"},
                    "name": {"type": "string", "description": "Имя файла, напр. 'Сводка продаж'"},
                    "title": {"type": "string", "description": "Заголовок внутри документа"},
                    "content": {"type": "object",
                                "description": "Данные: rows/paragraphs/slides/sections по типу"},
                },
                "required": ["kind", "name", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "site_watch",
            "description": "Мониторинг сайта ВКЛЮЧАЕТСЯ ТОЛЬКО по явной просьбе владельца. action=start — следить за URL (проверка раз в interval_min минут: доступность + хэш содержимого; о изменении придёт уведомление). action=stop — прекратить. action=status — список того, за чем следим и последние результаты.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["start", "stop", "status"]},
                    "url": {"type": "string", "description": "http(s)-адрес (для start/stop)"},
                    "interval_min": {"type": "integer",
                                     "description": "Интервал проверки в минутах, 1-120 (по умолчанию 5)"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_open",
            "description": "Открыть ссылку во ВСТРОЕННОМ браузере Raven (панель 🌐 рядом с чатом) — покажи владельцу страницу: статью, документацию, результат поиска. URL обязателен.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string",
                            "description": "Полный адрес https://…"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_music",
            "description": "Сгенерировать НАСТОЯЩУЮ музыку по описанию (локальная MusicGen, как Suno но офлайн): бит, жанр, инструменты, настроение. Генерация фоновая (1-5 мин), файл появится в панели артефактов и придёт уведомление. Промпт пиши на английском: стиль + инструменты + темп, напр. 'lo-fi hip hop beat, warm piano, 85 bpm'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Описание музыки на английском"},
                    "seconds": {"type": "integer", "description": "Длительность 3-30 с (по умолчанию 10)"},
                },
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_3d",
            "description": "Создать НАСТОЯЩУЮ 3D-МОДЕЛЬ (.glb, TripoSR): из картинки (image_path) или с нуля — сначала сгенерируется картинка по prompt, потом из неё меш. Готовая модель появится в чате с вращающимся 3D-просмотром и в артефактах. Генерация фоновая (десятки секунд, первый раз — докачка весов).",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string",
                               "description": "Что смоделировать, на английском, НА ЧИСТОМ ФОНЕ: напр. 'a wooden chair, plain background, product shot'. Промпт обязателен, если нет image_path"},
                    "image_path": {"type": "string",
                                   "description": "Путь к png/jpg (результат screenshot или generate_image) — тогда промпт не нужен"},
                    "resolution": {"type": "integer",
                                   "description": "Детальность сетки 64-320 (по умолчанию 256; больше — дольше)"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mission_schedule",
            "description": "Поставить МИССИЮ по расписанию: в указанное время Raven выполнит текст как ПОЛНОЦЕННЫЙ агентный ход (с инструментами: файлы, поиск, документы, экран) в беседе «Миссии» и уведомит владельца. days: daily или дни через запятую (пн,вт,ср,чт,пт,сб,вс).",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string",
                             "description": "Что делать, напр. «собери сводку новостей по llama.cpp и запиши в файл»"},
                    "time": {"type": "string", "description": "«ЧЧ:ММ»"},
                    "days": {"type": "string", "description": "daily или «пн,ср» (по умолчанию daily)"},
                },
                "required": ["text", "time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mission_list",
            "description": "Список поставленных миссий.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mission_delete",
            "description": "Удалить миссию по id.",
            "parameters": {
                "type": "object",
                "properties": {"id": {"type": "integer"}},
                "required": ["id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "hook_set",
            "description": "Поставить ХУК «когда событие — сделать действие». События: startup (запуск Raven), tool_error (инструмент вернул ошибку; match — подстрока), folder_change (новые файлы в папке; match — путь папки). Действия: notify (текст — уведомление), memory (текст — факт в память), mission (текст — немедленно выполнить как агентный ход).",
            "parameters": {
                "type": "object",
                "properties": {
                    "event": {"type": "string", "enum": ["startup", "tool_error", "folder_change"]},
                    "action": {"type": "string", "enum": ["notify", "memory", "mission"]},
                    "action_text": {"type": "string",
                                    "description": "Что сделать: текст уведомления / факт / задание для агентного хода"},
                    "match": {"type": "string",
                              "description": "Фильтр: подстрока ошибки или путь папки (для startup оставь пустым)"},
                    "cooldown_min": {"type": "integer",
                                     "description": "Минимум минут между срабатываниями (по умолчанию 10)"},
                },
                "required": ["event", "action", "action_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "hook_list",
            "description": "Список поставленных хуков.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "hook_delete",
            "description": "Удалить хук по id.",
            "parameters": {
                "type": "object",
                "properties": {"id": {"type": "integer"}},
                "required": ["id"],
            },
        },
    },
]

PERMISSIONS = {
    "read_file": "auto",
    "read_url": "auto",
    "screenshot": "auto",
    "describe_image": "auto",
    "read_clipboard": "auto",
    "write_clipboard": "auto",
    "list_dir": "auto",
    "search_files": "auto",
    "calculate": "auto",
    "sys_info": "auto",        # только чтение состояния машины
    "datetime": "auto",
    "knowledge_search": "auto",
    "web_search": "auto",      # только чтение публичного интернета
    "web_read": "auto",        # читает страницу по адресу
    "ingest_folder": "auto",   # читает файлы и пополняет знания, ничего не меняет на диске
    "map_project": "auto",     # только чтение + документ в знания
    "screen_find": "auto",    # только смотрит: скриншот + вопрос VL
    "browser_open": "auto",     # панель открывается у владельца на глазах
    "generate_image": "auto", # локальная генерация картинок
    "screen_move": "auto",    # просто наведение курсора
    "screen_click": "confirm",
    "screen_type": "confirm",
    "screen_key": "confirm",
    "screen_scroll": "confirm",
    "screen_drag": "confirm",
    "document_create": "auto",  # создаёт НОВЫЙ файл в артефактах, чужие не трогает
    "site_watch": "auto",       # читает URL по явной просьбе владельца
    "generate_music": "auto",   # локальная генерация в артефакты
    "generate_3d": "auto",      # локальная генерация в артефакты
    "mission_schedule": "auto", # расписание ставит только владелец/агент явно
    "mission_list": "auto",
    "mission_delete": "auto",
    "hook_set": "auto",         # хуки ставит владелец/агент явно
    "hook_list": "auto",
    "hook_delete": "auto",
    "write_file": "confirm",
    "run_command": "confirm",
}


# ---------- безопасность путей ----------
NO_ROOTS_HINT = ("для инструментов не выбрано ни одной папки. Открой "
                 "Настройки → «Разрешённые папки» и укажи их через ; — "
                 "без этого я не читаю и не пишу файлы.")


def _allowed_roots(settings) -> list:
    """
    Разрешённые корни. Пустой agent_roots РАНЬШЕ молча расширялся до всего
    домашнего каталога (~), а read_file/list_dir/search_files работают без
    подтверждения — то есть одна удачная prompt-инъекция давала обзор всей
    папки пользователя. Теперь пусто = правда пусто: доступ открыт только к
    явным корням, вложениям (_extra_roots) и активному проекту.
    """
    roots = []
    raw = (settings.get("agent_roots") or "").strip()
    if raw:
        for part in raw.split(";"):
            p = part.strip()
            if p and os.path.isdir(p):
                roots.append(os.path.realpath(p))
    # вложения и активный проект всегда доступны инструментам
    for extra in settings.get("_extra_roots") or []:
        p = str(extra)
        if p and os.path.isdir(p):
            rp = os.path.realpath(p)
            if rp not in roots:
                roots.append(rp)
    return roots


def check_path(settings, path: str) -> Path:
    roots = _allowed_roots(settings)
    if not roots:
        raise PermissionError(NO_ROOTS_HINT)
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path(roots[0]) / p
    rp = os.path.realpath(str(p))
    ok = False
    for root in roots:
        try:
            if os.path.commonpath([rp, root]) == root:
                ok = True
                break
        except ValueError:
            continue
    if not ok:
        raise PermissionError(
            f"Путь {rp} вне разрешённых папок: {', '.join(roots)}"
        )
    return Path(rp)


# ---------- безопасный калькулятор ----------
# Границы, чтобы выражение от модели не повесило поток: 2**10**10 или
# factorial(10**7) считаются «успешно» — часами и гигабайтами.
_MAX_CONST = 10 ** 400
_MAX_POW_EXP = 10_000
_MAX_FACT_N = 20_000
_MAX_EXPR_CHARS = 1000

_ALLOWED_FUNCS = {name: getattr(math, name) for name in (
    "sqrt", "pow", "sin", "cos", "tan", "asin", "acos", "atan", "log", "log2",
    "log10", "exp", "floor", "ceil", "fabs", "factorial", "gcd",
)}
_ALLOWED_FUNCS.update({"pi": math.pi, "e": math.e, "abs": abs, "round": round, "min": min, "max": max})


def _safe_calc(expr: str):
    expr = (expr or "").strip()
    if not expr:
        raise ValueError("пустое выражение")
    if len(expr) > _MAX_EXPR_CHARS:
        raise ValueError(f"выражение длиннее {_MAX_EXPR_CHARS} символов")
    node = ast.parse(expr, mode="eval")

    def _pow(a, b):
        # границу проверяем ДО возведения: даже вычисление самого показателя
        # (9**9**9) — это уже гигантское целое
        if isinstance(b, (int, float)) and abs(b) > _MAX_POW_EXP:
            raise ValueError(f"показатель степени слишком велик: {b}")
        if isinstance(a, int) and isinstance(b, int) and abs(a) > 1 \
                and abs(b) * a.bit_length() > 100_000:
            raise ValueError("результат возведения в степень слишком велик")
        return a ** b

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            if isinstance(n.value, int) and abs(n.value) > _MAX_CONST:
                raise ValueError("слишком большой литерал")
            return n.value
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult,
                ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Add): return a + b
            if isinstance(n.op, ast.Sub): return a - b
            if isinstance(n.op, ast.Mult):
                if isinstance(a, int) and isinstance(b, int) \
                        and max(a.bit_length(), b.bit_length()) > 100_000:
                    raise ValueError("результат умножения слишком велик")
                return a * b
            if isinstance(n.op, ast.Div): return a / b
            if isinstance(n.op, ast.FloorDiv): return a // b
            if isinstance(n.op, ast.Mod): return a % b
            if isinstance(n.op, ast.Pow): return _pow(a, b)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            return v if isinstance(n.op, ast.UAdd) else -v
        if isinstance(n, ast.Name) and n.id in _ALLOWED_FUNCS:
            return _ALLOWED_FUNCS[n.id]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _ALLOWED_FUNCS:
            args = [ev(a) for a in n.args]
            if n.func.id == "factorial":
                v = args[0] if args else 0
                if isinstance(v, int) and abs(v) > _MAX_FACT_N:
                    raise ValueError("factorial только для чисел до "
                                     f"{_MAX_FACT_N}")
            return _ALLOWED_FUNCS[n.func.id](*args)
        raise ValueError(f"недопустимый элемент: {type(n).__name__}")

    return ev(node)


# ---------- индексация: заливка папки в знания и карта проекта ----------
INGEST_EXTS = (".txt", ".md", ".rst", ".py", ".js", ".ts", ".mjs", ".json",
               ".csv", ".html", ".css", ".yaml", ".yml", ".xml", ".log",
               ".ini", ".cfg", ".toml", ".sql", ".sh", ".bat")
MAX_INGEST_FILES = 120
MAX_INGEST_FILE_BYTES = 300_000
SKIP_DIR_PARTS = (".", "__", "node_modules", ".venv", "venv")


def _skip_path(rel_parts) -> bool:
    return any(part.startswith(SKIP_DIR_PARTS) for part in rel_parts[:-1])


def _py_symbols(text: str, limit=60):
    """Верхний уровень модуля: классы с методами и функции с аргументами."""
    import ast as _ast
    out = []
    try:
        tree = _ast.parse(text)
    except (SyntaxError, ValueError):
        return out
    for node in tree.body:
        try:
            if isinstance(node, _ast.ClassDef):
                methods = ", ".join(
                    n.name for n in node.body
                    if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef)))
                out.append(f"class {node.name}({methods[:180]})")
            elif isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                args = ", ".join(a.arg for a in node.args.args)[:120]
                prefix = "async def" if isinstance(node, _ast.AsyncFunctionDef) else "def"
                out.append(f"{prefix} {node.name}({args})")
        except Exception:
            continue
        if len(out) >= limit:
            break
    return out


_JS_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:function\s*\*?\s*([A-Za-z_$][\w$]*)|class\s+([A-Za-z_$][\w$]*))", re.M)


def _js_symbols(text: str, limit=60):
    out = []
    for m in _JS_SYMBOL_RE.finditer(text):
        out.append(("function " if m.group(1) else "class ")
                   + (m.group(1) or m.group(2)))
        if len(out) >= limit:
            break
    return out


# ---------- исполнение ----------
def execute_tool(name: str, args: dict, ctx: dict) -> str:
    settings = ctx["settings"]
    knowledge = ctx.get("knowledge")
    vision = ctx.get("vision")
    try:
        if name == "read_file":
            p = check_path(settings, str(args.get("path", "")))
            if not p.is_file():
                return f"Ошибка: файл не найден: {p}"
            data = p.read_bytes()[:MAX_FILE_BYTES]
            try:
                return data.decode("utf-8")
            except UnicodeDecodeError:
                return data.decode("utf-8", "replace")

        if name == "list_dir":
            p = check_path(settings, str(args.get("path", "")))
            if not p.is_dir():
                return f"Ошибка: каталог не найден: {p}"
            items = []
            for it in sorted(p.iterdir(), key=lambda x: x.name.lower())[:200]:
                try:
                    st = it.stat()
                    items.append(f"{'DIR ' if it.is_dir() else 'FILE'} {it.name} "
                                 f"{'' if it.is_dir() else f'{st.st_size} байт'} "
                                 f"{time.strftime('%d.%m.%Y', time.localtime(st.st_mtime))}")
                except OSError:
                    continue
            return "\n".join(items) or "(каталог пуст)"

        if name == "search_files":
            p = check_path(settings, str(args.get("path", "")))
            pattern = str(args.get("pattern", "*")) or "*"
            hits = []
            for it in p.rglob(pattern):
                if it.is_file():
                    hits.append(str(it))
                if len(hits) >= 100:
                    break
            return "\n".join(hits) or "(ничего не найдено)"

        if name == "write_file":
            p = check_path(settings, str(args.get("path", "")))
            content = str(args.get("content", ""))
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, "utf-8")
            return f"ОК: записано {len(content)} символов в {p}"

        if name == "run_command":
            cmd = str(args.get("command", "")).strip()
            if not cmd:
                return "Ошибка: пустая команда"
            out = subprocess.run(
                cmd, shell=True, capture_output=True, timeout=60,
                creationflags=CREATE_NO_WINDOW,
            )
            text = (out.stdout.decode("utf-8", "replace") + "\n"
                    + out.stderr.decode("utf-8", "replace")).strip()
            return f"код {out.returncode}\n{text[:MAX_OUTPUT_CHARS]}"

        if name == "calculate":
            val = _safe_calc(str(args.get("expression", "")))
            return str(val)

        if name == "datetime":
            return time.strftime("%d.%m.%Y %H:%M:%S (%A)")

        if name == "sys_info":
            import ctypes
            from ctypes import wintypes as wt
            class _MSC(ctypes.Structure):
                _fields_ = [("dwLength", wt.DWORD),
                            ("dwMemoryLoad", wt.DWORD),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            mstat = _MSC()
            mstat.dwLength = ctypes.sizeof(_MSC)
            k32 = ctypes.windll.kernel32
            k32.GlobalMemoryStatusEx(ctypes.byref(mstat))
            ram_total = mstat.ullTotalPhys / 2**30
            ram_free = mstat.ullAvailPhys / 2**30
            up_s = k32.GetTickCount64() / 1000
            up = "%d ч %02d мин" % (up_s // 3600, up_s % 3600 // 60)
            lines = ["ОЗУ: занято {}% (свободно {:.1f} из {:.1f} ГБ)".format(
                mstat.dwMemoryLoad, ram_free, ram_total),
                "Аптайм: " + up]
            for drive in ("C:\\", "L:\\"):
                try:
                    free, total = shutil.disk_usage(drive)[1:3] if False else (
                        shutil.disk_usage(drive).free,
                        shutil.disk_usage(drive).total)
                    lines.append("Диск {}: свободно {:.0f} из {:.0f} ГБ".format(
                        drive[0], free / 2**30, total / 2**30))
                except OSError:
                    pass
            class _PWR(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_ubyte),
                            ("BatteryFlag", ctypes.c_ubyte),
                            ("BatteryLifePercent", ctypes.c_ubyte),
                            ("Reserved", ctypes.c_ubyte),
                            ("BatteryLifeTime", wt.DWORD),
                            ("BatteryFullLifeTime", wt.DWORD)]
            pwr = _PWR()
            if ctypes.windll.kernel32.GetSystemPowerStatus(
                    ctypes.byref(pwr)) and pwr.BatteryFlag in (1, 2):
                batt = ("{}% (от сети)" if pwr.ACLineStatus == 1 else "{}% (от батареи)"
                        ).format(pwr.BatteryLifePercent)
                lines.append("Батарея: " + batt)
            return chr(10).join(lines)

        if name == "read_url":
            import nettext
            res = nettext.fetch_url_text(str(args.get("url", "")), limit=4000)
            if "error" in res:
                return f"Ошибка: {res['error']}"
            return "[" + res.get("title", "") + "]\n" + res.get("text", "")[:4000]

        if name == "knowledge_search":
            if knowledge is None:
                return "Ошибка: база знаний недоступна"
            query = str(args.get("query", "")).strip()
            hits = knowledge.search(query, top_k=5)
            if not hits:
                return "Ничего не найдено в базе знаний."
            return "\n\n---\n\n".join(
                f"[{h['doc']} · релевантность {h['score']}]\n{h['text'][:1200]}"
                for h in hits
            )

        if name == "ingest_folder":
            if knowledge is None:
                return "Ошибка: база знаний недоступна"
            p = check_path(settings, str(args.get("path", "")))
            if not p.is_dir():
                return f"Ошибка: каталог не найден: {p}"
            try:
                limit = max(1, min(int(args.get("limit") or MAX_INGEST_FILES), 300))
            except (TypeError, ValueError):
                limit = MAX_INGEST_FILES
            added = skipped = exists = 0
            folder_label = p.name or str(p)
            for it in sorted(p.rglob("*"), key=lambda x: str(x).lower()):
                if added >= limit:
                    break
                try:
                    if not it.is_file() or it.suffix.lower() not in INGEST_EXTS:
                        continue
                    rel = it.relative_to(p)
                    if _skip_path(rel.parts):
                        continue
                    if it.stat().st_size > MAX_INGEST_FILE_BYTES:
                        skipped += 1
                        continue
                    text = it.read_text(encoding="utf-8", errors="replace")
                    if len(text.strip()) < 20:
                        skipped += 1
                        continue
                    doc_name = f"[{folder_label}] {rel.as_posix()}"[:120]
                    if knowledge.find_document(doc_name) is not None:
                        exists += 1
                        continue
                    knowledge.add_document(doc_name, text)
                    added += 1
                except OSError:
                    skipped += 1
            return (f"ОК: в знания добавлено {added} файлов из {p}"
                    + (f", уже были в базе: {exists}" if exists else "")
                    + (f", пропущено (бинарные/крупные/пустые): {skipped}" if skipped else "")
                    + ". Теперь по ним работает knowledge_search и авто-подмешивание.")

        if name == "map_project":
            if knowledge is None:
                return "Ошибка: база знаний недоступна"
            p = check_path(settings, str(args.get("path", "")))
            if not p.is_dir():
                return f"Ошибка: каталог не найден: {p}"
            lines = [f"# Карта проекта {p.name or p}", ""]
            files_seen = 0
            for it in sorted(p.rglob("*"), key=lambda x: str(x).lower()):
                if files_seen >= 400:
                    lines.append("… (показаны первые 400 файлов)")
                    break
                try:
                    if not it.is_file():
                        continue
                    rel = it.relative_to(p)
                    if _skip_path(rel.parts):
                        continue
                    files_seen += 1
                    lines.append(f"- {rel.as_posix()} ({it.stat().st_size} байт)")
                    text = it.read_text(encoding="utf-8", errors="replace")[:200_000]
                    if it.suffix.lower() == ".py":
                        for sym in _py_symbols(text):
                            lines.append(f"    {sym}")
                    elif it.suffix.lower() in (".js", ".ts", ".mjs"):
                        for sym in _js_symbols(text):
                            lines.append(f"    {sym}")
                except OSError:
                    continue
            map_text = "\n".join(lines)
            doc_name = f"project-map [{p.name or p}]"[:120]
            if knowledge.find_document(doc_name) is not None:
                knowledge.delete_document(knowledge.find_document(doc_name))
            knowledge.add_document(doc_name, map_text)
            head = "\n".join(lines[:80])[:3500]
            return ("Карта сохранена в знания как «" + doc_name + "» "
                    f"({files_seen} файлов). Начало карты:\n\n" + head)

        if name == "screenshot":
            import hands
            out = hands.capture_screen(ctx["shots_dir"])
            return (f"Скриншот сохранён: {out}\n"
                    "Теперь вызови describe_image с этим путём, чтобы посмотреть на него, "
                    "или screen_find, чтобы найти элемент по описанию.")

        if name == "describe_image":
            if vision is None:
                return "Ошибка: зрение недоступно (нет VL-модели в vision-models)"
            raw = str(args.get("path", ""))
            try:
                p = check_path(settings, raw)
            except PermissionError:
                p = Path(ctx["shots_dir"]) / Path(raw).name
            if not p.is_file():
                cand = Path(ctx["shots_dir"]) / Path(raw).name
                if cand.is_file():
                    p = cand
                else:
                    return f"Ошибка: файл не найден: {raw}"
            if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
                return "Ошибка: жду изображение (png/jpg/webp/bmp)"
            answer = vision.describe(p, str(args.get("question", "")))
            return "Смотрю на " + p.name + ":\n" + answer

        if name == "read_clipboard":
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
                capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
            text = out.stdout.decode("utf-8", "replace").strip()
            return text[:MAX_OUTPUT_CHARS] if text else "(буфер обмена пуст)"

        if name == "write_clipboard":
            text = str(args.get("text", ""))
            import tempfile
            tmp = Path(tempfile.gettempdir()) / "raven_clip.txt"
            tmp.write_text(text, "utf-8")
            subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-Content -Raw -Encoding UTF8 '" + str(tmp).replace("\\", "/")
                 + "' | Set-Clipboard"],
                check=True, timeout=15, creationflags=CREATE_NO_WINDOW)
            tmp.unlink(missing_ok=True)
            return f"ОК: в буфере обмена {len(text)} символов"

        # ---------- интернет ----------
        if name == "web_search":
            import nettext
            d = nettext.search_web(str(args.get("query", "")))
            if "error" in d:
                return "Ошибка: " + d["error"]
            rows = []
            nl = chr(10)
            for i, r in enumerate(d["results"], 1):
                rows.append(f"{i}. {r['title']}{nl}   {r['url']}{nl}   {r['snippet']}")
            return ("Найдено:" + nl + nl.join(rows)
                    + nl + nl + "Подробности — инструментом web_read по адресу.")

        if name == "web_read":
            import nettext
            d = nettext.read_page(str(args.get("url", "")))
            if "error" in d:
                return "Ошибка: " + d["error"]
            return (f"{d.get('title', '')}" + chr(10) + f"{d.get('url', '')}"
                    + chr(10) * 2 + f"{d.get('text', '')}")

        # ---------- волна 11: руки ----------
        if name == "browser_open":
            open_url = str(args.get("url", "")).strip()
            if not re.match(r"^https?://", open_url, re.I):
                return ("Ошибка: нужен полный адрес https://… — "
                        "получено: " + open_url[:100])
            opener = ctx.get("set_browser_open")
            if not callable(opener):
                return "Ошибка: браузер-панель недоступна в этой сборке"
            opener(open_url)
            return ("Открыл в панели 🌐 встроенного браузера: " + open_url
                    + " — панель видна владельцу прямо сейчас; "
                    "описывай, что там, только если он попросит.")

        if name == "generate_image":
            sd = ctx.get("sd")
            if sd is None or not getattr(sd, "ok", False):
                return "Ошибка: генерация картинок недоступна (нет app/sd)"
            prompt = str(args.get("prompt", "")).strip()
            if not prompt:
                return "Ошибка: пустой промпт"
            try:
                width = min(1024, max(256, int(args.get("width", 512))))
                height = min(1024, max(256, int(args.get("height", 512))))
                steps = min(8, max(1, int(args.get("steps", 2))))
            except (TypeError, ValueError):
                width, height, steps = 512, 512, 2
            vram_note = vram.ensure_budget(
                vram.NEEDS_MB["картинка (SD-Turbo)"], "картинка (SD-Turbo)",
                ctx.get("notify"))
            res = sd.generate(prompt, width=width, height=height, steps=steps)
            tail = "" if vram_note.get("ok") else (
                "\n(Внимание: VRAM впритык — " + vram_note.get("advice", "")
                + "; не обещай владельцу скорость.)")
            return (f"Картинка готова за {res['seconds']}с: {res['path']}\n"
                    "Картинка уже появилась в чате — не вставляй её текстом."
                    + tail)

        if name == "screen_find":
            import hands
            res = hands.find_target(str(args.get("target", "")), vision,
                                    ctx["shots_dir"])
            if res["found"]:
                note = f" ({res['note']})" if res["note"] else ""
                return (f"Цель найдена. Скриншот: {res['shot']}\n"
                        f"Координаты центра: {res['center'][0]}, {res['center'][1]} "
                        f"(bbox {res['bbox']}, экран "
                        f"{res['screen']['w']}x{res['screen']['h']}){note}\n"
                        f"VL добавил: {res['raw'][:300]}")
            return (f"Цель не найдена на экране. Скриншот: {res['shot']}\n"
                    f"Что видит VL: {res['raw'][:500]}\n"
                    "Попробуй переформулировать цель или опиши экран инструментом describe_image.")

        if name == "screen_move":
            import hands
            x, y = hands.move_to(int(args.get("x", 0)), int(args.get("y", 0)))
            return f"ОК: курсор в ({x}, {y}), активное окно: {hands.active_window_title()!r}"

        if name == "screen_click":
            import hands
            x, y = hands.click(
                int(args.get("x", 0)), int(args.get("y", 0)),
                str(args.get("button", "left")), bool(args.get("double")))
            return (f"ОК: {'двойной ' if args.get('double') else ''}клик "
                    f"({x}, {y}), активное окно: {hands.active_window_title()!r}")

        if name == "screen_type":
            import hands
            n = hands.type_text(str(args.get("text", "")))
            return f"ОК: напечатано {n} символов в окно {hands.active_window_title()!r}"

        if name == "screen_key":
            import hands
            hands.press_keys(str(args.get("combo", "")))
            return f"ОК: нажато {args.get('combo')}, активное окно: {hands.active_window_title()!r}"

        if name == "screen_scroll":
            import hands
            hands.scroll(int(args.get("dx", 0)), int(args.get("dy", 0)),
                         args.get("x"), args.get("y"))
            return f"ОК: прокручено dy={args.get('dy')}, dx={args.get('dx', 0)}"

        if name == "screen_drag":
            import hands
            (a, b) = hands.drag(int(args.get("x1", 0)), int(args.get("y1", 0)),
                                int(args.get("x2", 0)), int(args.get("y2", 0)))
            return f"ОК: перетащено {a} → {b}"

        if name == "document_create":
            import docmaker
            conv_art = ctx.get("conv_art")
            if conv_art is None:
                return "Ошибка: каталог артефактов беседы недоступен"
            path, desc = docmaker.create(
                str(args.get("kind", "")), Path(conv_art),
                str(args.get("name", "")), str(args.get("title", "")),
                args.get("content") or {})
            return (f"Документ готов: {path.name} ({desc})\n"
                    f"Путь: {path}")

        if name == "site_watch":
            import site_watch
            action = str(args.get("action", "status"))
            if action == "start":
                ok, msg = site_watch.start_watch(
                    str(args.get("url", "")),
                    args.get("interval_min") or 5, ctx["settings"])
                return msg
            if action == "stop":
                ok, msg = site_watch.stop_watch(str(args.get("url", "")),
                                                ctx["settings"])
                return msg
            return site_watch.status_text(ctx["settings"])

        if name == "generate_music":
            import uuid
            musicgen = ctx.get("musicgen")
            conv_art = ctx.get("conv_art")
            if musicgen is None or conv_art is None:
                return "Ошибка: генерация музыки недоступна (нет app/musicgen)"
            prompt = " ".join(str(args.get("prompt", "")).split())[:500]
            if not prompt:
                return "Ошибка: пустой промпт"
            try:
                seconds = min(30, max(3, int(args.get("seconds", 10))))
            except (TypeError, ValueError):
                seconds = 10
            out = Path(conv_art) / f"music_{uuid.uuid4().hex[:8]}.wav"
            spawn = ctx.get("spawn_task")
            notify = ctx.get("notify")
            settings = ctx["settings"]

            def _job():
                res = musicgen.generate(prompt, seconds, out, settings)
                if notify:
                    notify("🎵 Музыка готова",
                           f"{prompt[:80]} — файл в панели артефактов "
                           f"({out.name}, {res.get('device', '?')}, "
                           f"{res.get('seconds', '?')} с)")

            vram_note = vram.ensure_budget(
                vram.NEEDS_MB["музыка (MusicGen)"], "музыка (MusicGen)",
                notify)
            if callable(spawn):
                spawn("генерация музыки", _job)
                if not vram_note.get("ok"):
                    return (f"Запустил генерацию музыки ({seconds} с) в фоне, "
                            f"НО VRAM впритык ({vram_note.get('advice', '')}) "
                            f"— воркер, вероятно, уйдёт на CPU и будет "
                            f"медленнее. Не обещай скорость до уведомления.")
                return (f"Запустил генерацию музыки ({seconds} с) в фоне — "
                        f"файл появится в панели артефактов этой беседы, "
                        f"сообщу уведомлением. Не обещай владельцу точный "
                        f"результат до уведомления.")
            res = musicgen.generate(prompt, seconds, out, settings)
            return f"Готово за {res['seconds']}с: {out}"

        if name == "generate_3d":
            import uuid
            triposr = ctx.get("triposr")
            conv_art = ctx.get("conv_art")
            if triposr is None or conv_art is None:
                return "Ошибка: 3D-генерация недоступна (нет app/triposr)"
            image_path = str(args.get("image_path") or "")
            prompt = " ".join(str(args.get("prompt") or "").split())[:500]
            if not image_path and not prompt:
                return "Ошибка: нужен prompt или image_path"
            try:
                resolution = min(320, max(64, int(args.get("resolution", 256))))
            except (TypeError, ValueError):
                resolution = 256
            settings = ctx["settings"]
            spawn = ctx.get("spawn_task")
            notify = ctx.get("notify")

            def _job():
                src_img = image_path
                if not src_img:
                    sd = ctx.get("sd")
                    if sd is None or not getattr(sd, "ok", False):
                        raise RuntimeError("SD не установлен — без картинки "
                                           "3D не построить")
                    res_img = sd.generate(prompt + ", plain background, "
                                          "single object, product shot")
                    src_img = res_img["path"]
                res = triposr.image_to_glb(
                    src_img, Path(conv_art) / f"model_{uuid.uuid4().hex[:8]}.glb",
                    resolution=resolution, settings=settings)
                if notify:
                    notify("⬢ 3D-модель готова",
                           f"{(prompt or src_img)[:80]} — {res.get('triangles')} "
                           f"треугольников, в артефактах ({res.get('device')}, "
                           f"{res.get('seconds')} с)")

            vram_note = vram.ensure_budget(
                vram.NEEDS_MB["3D (TripoSR)"], "3D (TripoSR)", notify)
            if callable(spawn):
                spawn("генерация 3D", _job)
                if not vram_note.get("ok"):
                    return (f"Запустил создание 3D-модели в фоне, НО VRAM "
                            f"впритык ({vram_note.get('advice', '')}) — "
                            f"воркер, вероятно, уйдёт на CPU и будет заметно "
                            f"медленнее. Не обещай скорость до уведомления.")
                return ("Запустил создание 3D-модели в фоне (десятки секунд, "
                        "первый раз дольше — докачиваются веса). GLB появится "
                        "в панели артефактов этой беседы, сообщу "
                        "уведомлением. Не обещай владельцу результат до "
                        "уведомления.")
            _job()
            return "Готово: модель в артефактах беседы."

        if name in ("mission_schedule", "mission_list", "mission_delete"):
            store_ = ctx.get("store")
            if store_ is None:
                return "Ошибка: база недоступна"
            if name == "mission_schedule":
                try:
                    m = store_.missions_add(str(args.get("text", "")),
                                            str(args.get("time", "")),
                                            str(args.get("days", "daily")))
                except ValueError as e:
                    return f"Ошибка: {e}"
                return (f"ОК: миссия №{m['id']} поставлена на "
                        f"{m['time']} ({m['days']}) — «{m['text'][:80]}». "
                        "Выполнится агентным ходом в беседе «Миссии».")
            if name == "mission_list":
                rows = store_.missions_list()
                if not rows:
                    return ("Миссий нет. Поставь миссию: «каждое утро в 9:00 "
                            "сделай …» или mission_schedule.")
                return "\n".join(
                    f"• №{r['id']} · {r['time']} · {r['days']}"
                    + (" · ВЫКЛ" if not r["enabled"] else "")
                    + f" · {r['text'][:70]}" for r in rows)
            try:
                mid = int(args.get("id"))
            except (TypeError, ValueError):
                return "Ошибка: нужен числовой id"
            store_.missions_delete(mid)
            return f"ОК: миссия №{mid} удалена."

        if name in ("hook_set", "hook_list", "hook_delete"):
            store_ = ctx.get("store")
            if store_ is None:
                return "Ошибка: база недоступна"
            if name == "hook_set":
                try:
                    h = store_.hooks_add(str(args.get("event", "")),
                                         str(args.get("action", "")),
                                         str(args.get("action_text", "")),
                                         str(args.get("match", "")),
                                         args.get("cooldown_min") or 10)
                except ValueError as e:
                    return f"Ошибка: {e}"
                return (f"ОК: хук №{h['id']} — когда {h['event']}"
                        + (f" (match: {h['match'][:40]})" if h["match"] else "")
                        + f" → {h['action']}: «{h['action_text'][:60]}», "
                        f"кулдаун {h['cooldown_min']} мин.")
            if name == "hook_list":
                rows = store_.hooks_list()
                if not rows:
                    return ("Хуков нет. Поставь: «когда Raven стартует — "
                            "напомни мне …» или hook_set.")
                return "\n".join(
                    f"• №{r['id']} · {r['event']}"
                    + (f" (match: {r['match'][:30]})" if r["match"] else "")
                    + f" → {r['action']}: {r['action_text'][:50]}"
                    + ("" if r["enabled"] else " · ВЫКЛ")
                    for r in rows)
            try:
                hid = int(args.get("id"))
            except (TypeError, ValueError):
                return "Ошибка: нужен числовой id"
            store_.hooks_delete(hid)
            return f"ОК: хук №{hid} удалён."

        return f"Ошибка: неизвестный инструмент {name}"
    except Exception as e:
        return f"Ошибка: {e}"


def tool_summary(name: str, args: dict) -> str:
    """Короткая подпись для ленты UI."""
    if name == "read_file":
        return f"читаю {args.get('path', '')}"
    if name == "list_dir":
        return f"смотрю {args.get('path', '')}"
    if name == "search_files":
        return f"ищу {args.get('pattern', '')} в {args.get('path', '')}"
    if name == "write_file":
        return f"запись {args.get('path', '')} ({len(str(args.get('content', '')))} символов)"
    if name == "run_command":
        return str(args.get("command", ""))[:80]
    if name == "calculate":
        return str(args.get("expression", ""))
    if name == "knowledge_search":
        return f"поиск в знаниях: {args.get('query', '')}"
    if name == "ingest_folder":
        return f"индексирую папку в знания: {args.get('path', '')}"
    if name == "map_project":
        return f"строю карту проекта: {args.get('path', '')}"
    if name == "screenshot":
        return "делаю скриншот экрана"
    if name == "describe_image":
        return f"смотрю на {args.get('path', '')}"
    if name == "read_clipboard":
        return "читаю буфер обмена"
    if name == "write_clipboard":
        return f"кладу в буфер {len(str(args.get('text', '')))} символов"
    if name == "screen_find":
        return f"ищу на экране: {args.get('target', '')}"
    if name == "generate_image":
        return f"рисую: {str(args.get('prompt', ''))[:60]}"
    if name == "web_search":
        return f"ищу в интернете: {str(args.get('query', ''))[:60]}"
    if name == "sys_info":
        return "смотрю состояние компьютера"
    if name == "web_read":
        return f"читаю страницу: {str(args.get('url', ''))[:60]}"
    if name == "screen_move":
        return f"курсор → ({args.get('x')}, {args.get('y')})"
    if name == "screen_click":
        btn = str(args.get("button", "left"))
        dbl = " двойной" if args.get("double") else ""
        extra = f", {btn}" if btn != "left" else ""
        return f"{dbl}клик ({args.get('x')}, {args.get('y')}){extra}"
    if name == "screen_type":
        return f"печатаю {len(str(args.get('text', '')))} символов"
    if name == "screen_key":
        return f"клавиши {args.get('combo', '')}"
    if name == "screen_scroll":
        return f"прокрутка dy={args.get('dy')}"
    if name == "screen_drag":
        return (f"перетаскивание ({args.get('x1')}, {args.get('y1')}) → "
                f"({args.get('x2')}, {args.get('y2')})")
    if name == "document_create":
        return f"создаю {args.get('kind', '')}: {args.get('name', '')}"
    if name == "site_watch":
        a = str(args.get("action", "status"))
        u = str(args.get("url", ""))[:50]
        return {"start": f"следить за {u}", "stop": f"перестал следить за {u}",
                "status": "статус мониторинга сайтов"}.get(a, a)
    if name == "generate_music":
        return f"пишу музыку: {str(args.get('prompt', ''))[:50]}"
    if name == "generate_3d":
        return (f"моделирую 3D: {str(args.get('prompt', ''))[:40]}"
                if args.get("prompt") else
                f"3D из {str(args.get('image_path', ''))[-40:]}")
    if name == "mission_schedule":
        return f"ставлю миссию на {args.get('time', '')}"
    if name == "mission_list":
        return "смотрю миссии"
    if name == "mission_delete":
        return f"удаляю миссию №{args.get('id', '')}"
    if name == "hook_set":
        return f"хук: {args.get('event', '')} → {args.get('action', '')}"
    if name == "hook_list":
        return "смотрю хуки"
    if name == "hook_delete":
        return f"удаляю хук №{args.get('id', '')}"
    return name
