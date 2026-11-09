# -*- coding: utf-8 -*-
"""
Статические контракты. Каждый тест здесь ловит ЦЕЛЫЙ класс багов, а не один
случай — именно так в Raven потерялись брифинг, «Размышления» и активный
проект: код ссылался на ключи/колонки/элементы, которых не существовало.
"""
import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import db  # noqa: E402

MODULE_ROOT = Path(__file__).resolve().parent.parent


def test_в_классе_нет_тенимых_методов():
    """
    В db.py два поколения кода объявляли add_feedback/reminders_list/
    reminders_add дважды. Python молча оставляет последнее определение,
    поэтому первый вариант выглядел живым, но не исполнялся никогда.
    """
    offenders = []
    for path in sorted(MODULE_ROOT.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                seen = {}
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if item.name in seen:
                            offenders.append(
                                f"{path.name}:{item.name} объявлен также на "
                                f"строке {seen[item.name]}")
                        seen[item.name] = item.lineno
    assert not offenders, "мёртвые дубли:\n" + "\n".join(offenders)


def _settings_literals(tree):
    """(written, read) — ключи настроек из AST backend.py.

    written: литеральные ключи словарей, переданных в save_settings({...}).
    read:    settings.get("…"), load_settings().get("…"), settings["…"].
    """
    written, read = set(), set()

    def literal_keys(node):
        return {k.value for k in node.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)}

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if (isinstance(fn, ast.Attribute) and fn.attr == "save_settings"
                    and node.args and isinstance(node.args[0], ast.Dict)):
                written |= literal_keys(node.args[0])
            if isinstance(fn, ast.Attribute) and fn.attr == "get" and node.args:
                base = fn.value
                named = (isinstance(base, ast.Name)
                         and (base.id.startswith("settings")
                              or base.id in ("cfg", "s", "s2", "settings_")))
                chained = (isinstance(base, ast.Call)
                           and isinstance(base.func, ast.Attribute)
                           and base.func.attr == "load_settings")
                key = node.args[0]
                if ((named or chained)
                        and isinstance(key, ast.Constant)
                        and isinstance(key.value, str)):
                    read.add(key.value)
        if (isinstance(node, ast.Subscript)
                and isinstance(node.value, ast.Name)
                and node.value.id.startswith("settings")
                and isinstance(node.slice, ast.Constant)
                and isinstance(node.slice.value, str)):
            read.add(node.slice.value)
    return written, read


def test_каждый_ключ_настроек_имеет_писателя_и_читателя():
    """
    save_settings() пишет только ключи из DEFAULT_SETTINGS. Ключ, которого
    там нет, теряется МОЛЧА: /api/project сохранял project_dir, который
    исчезал при следующем запуске Raven. Зеркальный случай — читать ключ,
    который никто не пишет (_style_verb).

    Обзор глазами тут не годится (комментарий с названием ключа даёт ложное
    срабатывание), поэтому разбираем AST.
    """
    declared = set(db.DEFAULT_SETTINGS)
    runtime_only = db.RUNTIME_ONLY_SETTINGS
    written, read = set(), set()
    for path in sorted(MODULE_ROOT.glob("*.py")):
        if path.name == "db.py":
            continue
        w, r = _settings_literals(ast.parse(path.read_text(encoding="utf-8")))
        written |= w
        read |= r

    lost = written - declared - runtime_only
    assert not lost, f"сохраняется, но не объявлено → теряется: {sorted(lost)}"
    ghost = read - declared - runtime_only
    assert not ghost, f"читается из настроек, но неоткуда: {sorted(ghost)}"

    # и наоборот: объявили ключ, а его не читает и не пишет больше никто.
    # Python трогает настройки только через "ключ" (словарь), а UI — через
    # cfg.ключ и ключ: в теле /api/settings, поэтому паттерны разные.
    elsewhere = set()
    scan = [(p, p.suffix) for p in sorted(MODULE_ROOT.glob("*.py"))]
    scan += [(p, p.suffix) for p in sorted((MODULE_ROOT / "ui").glob("*.js"))]
    for path, suffix in scan:
        if path.name == "db.py":
            continue
        text = path.read_text(encoding="utf-8")
        for key in declared:
            quoted = f'"{key}"' in text or f"'{key}'" in text
            js_style = (suffix == ".js"
                        and (re.search(r"\.\s*" + re.escape(key) + r"\b", text)
                             or re.search(r"^\s*" + re.escape(key) + r"\s*:", text,
                                          re.MULTILINE)))
            if quoted or js_style:
                elsewhere.add(key)
    orphan = declared - runtime_only - elsewhere - read
    assert not orphan, f"объявлено в настройках, но нигде не живёт: {sorted(orphan)}"


def test_настроечный_ui_не_берёт_checked_у_select():
    """
    app.js читал .checked у <select id="stThinking">. У HTMLSelectElement
    нет свойства checked → undefined → JSON.stringify выбрасывал ключ →
    настройка «Размышления» не сохранялась никогда.
    """
    html = (MODULE_ROOT / "ui" / "index.html").read_text(encoding="utf-8")
    selects = set(re.findall(r'<select[^>]*id="([^"]+)"', html))
    checks = (set(re.findall(r'<input[^>]*type="checkbox"[^>]*id="([^"]+)"', html))
              | set(re.findall(r'<input[^>]*id="([^"]+)"[^>]*type="checkbox"', html)))

    js = (MODULE_ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    bad = set(re.findall(r'\$\("([A-Za-z0-9_]+)"\)\.checked', js)) & selects
    assert not bad, f".checked у <select> (всегда undefined): {sorted(bad)}"

    # обратная сторона: чекбоксы не должны читаться как select .value
    wrong = set(re.findall(r'\$\("([A-Za-z0-9_]+)"\)\.value', js)) & checks
    assert not wrong, f".value у чекбокса (всегда ''): {sorted(wrong)}"


def test_у_каждого_инструмента_есть_уровень_разрешения():
    """
    Неизвестный инструмент по умолчанию confirm — это правильно. Но если
    автор добавил схему и забыл PERMISSIONS, инструмент «тихо» станет
    требовать подтверждения всегда или, наоборот, выпадет из реестра.
    """
    import tools_def
    schema_names = {t["function"]["name"] for t in tools_def.TOOLS_SCHEMA}
    perms = set(tools_def.PERMISSIONS)
    missing = schema_names - perms
    extra = perms - schema_names
    assert not missing, f"инструменты без уровня доступа: {sorted(missing)}"
    assert not extra, f"PERMISSIONS ссылается на несуществующие: {sorted(extra)}"


def test_опасные_инструменты_не_съезжают_v_auto():
    """Записывающие и исполняющие инструменты обязаны быть под подтверждением."""
    import tools_def
    dangerous = {"write_file", "run_command", "screen_click", "screen_type",
                 "screen_key", "screen_drag"}
    for name in sorted(dangerous):
        level = tools_def.PERMISSIONS.get(name)
        assert level == "confirm", f"{name} съехал с confirm на {level!r}"


def test_в_коде_не_осталось_колонок_прошлой_схемы():
    """
    Напоминания мигрировали с (due_at, repeat_min, done) на (at, every,
    fired). Код брифинга остался на старой схеме и потому никогда не
    показывал даты. Тест не даёт старым именам вернуться в backend.py.
    """
    text = (MODULE_ROOT / "backend.py").read_text(encoding="utf-8")
    for dead in ('r["due_at"]', 'r.get("due_at")', 'r.get("done")',
                 'r["repeat_min"]', 'r.get("repeat_min")'):
        assert dead not in text, f"мёртвое поле снова в ходу: {dead}"


def test_живая_схема_напоминаний_используется():
    """
    Обратная сторона предыдущего теста: новые колонки должны реально читаться,
    иначе брифинг молча вернётся к пустым датам. Брифинг живёт в raven_utils
    (после выделения модулей) — сканируем весь код проекта.
    """
    modules = ["backend.py", "raven_utils.py", "prompts.py", "gen_slot.py"]
    text = chr(10).join(
        (MODULE_ROOT / m).read_text(encoding="utf-8") for m in modules)
    for live in ('r["at"]', 'r.get("every")', 'r.get("fired")'):
        assert live in text, f"живая колонка пропала из брифинга: {live}"


def test_стиль_общения_собирается_в_одном_месте():
    """
    Три поколения кода строили директиву стиля независимо и расходились в
    порогах; одна из копий читала settings["_style_verb"], которой не
    существует. Держим единственную реализацию.
    """
    modules = ["backend.py", "raven_utils.py", "prompts.py", "gen_slot.py"]
    text = chr(10).join(
        (MODULE_ROOT / m).read_text(encoding="utf-8") for m in modules)
    definitions = re.findall(r"def _style_directive\(", text)
    assert len(definitions) == 1, f"реализаций стиля: {len(definitions)}"
    calls = re.findall(r"_style_directive\(", text)
    assert len(calls) >= 2, "директива стиля не подключена ко всем промптам"
    assert 'settings.get("_style_verb"' not in text
