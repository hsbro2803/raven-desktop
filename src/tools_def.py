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
import subprocess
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
            "description": "Прочитать текстовый файл с диска пользователя. Вернёт содержимое (первые 200 КБ).",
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
                },
                "required": ["prompt"],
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
    "datetime": "auto",
    "knowledge_search": "auto",
    "screen_find": "auto",    # только смотрит: скриншот + вопрос VL
    "generate_image": "auto", # локальная генерация картинок
    "screen_move": "auto",    # просто наведение курсора
    "screen_click": "confirm",
    "screen_type": "confirm",
    "screen_key": "confirm",
    "screen_scroll": "confirm",
    "screen_drag": "confirm",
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
_ALLOWED_FUNCS = {name: getattr(math, name) for name in (
    "sqrt", "pow", "sin", "cos", "tan", "asin", "acos", "atan", "log", "log2",
    "log10", "exp", "floor", "ceil", "fabs", "factorial", "gcd",
)}
_ALLOWED_FUNCS.update({"pi": math.pi, "e": math.e, "abs": abs, "round": round, "min": min, "max": max})


def _safe_calc(expr: str):
    node = ast.parse(expr, mode="eval")

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult,
                ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Add): return a + b
            if isinstance(n.op, ast.Sub): return a - b
            if isinstance(n.op, ast.Mult): return a * b
            if isinstance(n.op, ast.Div): return a / b
            if isinstance(n.op, ast.FloorDiv): return a // b
            if isinstance(n.op, ast.Mod): return a % b
            if isinstance(n.op, ast.Pow): return a ** b
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            return v if isinstance(n.op, ast.UAdd) else -v
        if isinstance(n, ast.Name) and n.id in _ALLOWED_FUNCS:
            return _ALLOWED_FUNCS[n.id]
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _ALLOWED_FUNCS:
            return _ALLOWED_FUNCS[n.func.id](*[ev(a) for a in n.args])
        raise ValueError(f"недопустимый элемент: {type(n).__name__}")

    return ev(node)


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

        # ---------- волна 11: руки ----------
        if name == "generate_image":
            sd = ctx.get("sd")
            if sd is None or not getattr(sd, "ok", False):
                return "Ошибка: генерация картинок недоступна (нет app/sd)"
            prompt = str(args.get("prompt", "")).strip()
            if not prompt:
                return "Ошибка: пустой промпт"
            res = sd.generate(prompt)
            return (f"Картинка готова за {res['seconds']}с: {res['path']}\n"
                    "Картинка уже появилась в чате — не вставляй её текстом.")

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
    return name
