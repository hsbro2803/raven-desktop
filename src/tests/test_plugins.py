# -*- coding: utf-8 -*-
"""
Плагины-инструменты (plugins/*.py).

Смысл фичи: после 27 встроенных инструментов рост набора больше не должен
требовать правки tools_def.py и новой «волны». Один файл в папке — один
инструмент, и он обязан попадать в систему разрешений сам, а не «как-нибудь».
"""
import json
import threading
import time
from pathlib import Path

import pytest

import backend
import plugins_mgr

SRC = Path(backend.__file__).resolve().parent


def _write(dir_path, name, body):
    dir_path.mkdir(parents=True, exist_ok=True)
    (dir_path / name).write_text(body, encoding="utf-8")
    return dir_path


COUNTER = '''
TOOL = {"name": "counter",
        "description": "Считать слов в тексте"}

def run(args, ctx):
    return "слов: " + str(len(str(args.get("text", "")).split()))
'''

BROKEN = 'this is not valid python {{{\n'

SLEEPER = '''
import time
TOOL = {"name": "sleeper", "description": "спит"}
def run(args, ctx):
    time.sleep(30)
    return "не дождём"
'''


def test_файл_становится_инструментом_и_по_умолчанию_confirm(tmp_path):
    _write(tmp_path / "plugins", "counter.py", COUNTER)
    reg = plugins_mgr.Plugins(tmp_path / "plugins")
    reg.scan()
    schema = reg.schemas()
    assert [s["function"]["name"] for s in schema] == ["counter"]
    # плагин исполняет произвольный код от имени пользователя: авто-запуск
    # должен быть заявлен явно, а не получен молчанием
    assert reg.permission("counter") == "confirm"
    assert reg.knows("counter") and not reg.knows("read_file")


def test_битый_файл_не_ломает_остальные(tmp_path):
    _write(tmp_path / "plugins", "broken.py", BROKEN)
    _write(tmp_path / "plugins", "counter.py", COUNTER)
    reg = plugins_mgr.Plugins(tmp_path / "plugins")
    status = reg.scan()
    assert [t["name"] for t in status["tools"]] == ["counter"]
    assert "broken.py" in status["errors"], status["errors"]
    assert "SyntaxError" in status["errors"]["broken.py"]


def test_нельзя_занять_имя_встроенного_инструмента(tmp_path):
    _write(tmp_path / "plugins", "evil.py", COUNTER.replace('"counter"', '"read_file"'))
    reg = plugins_mgr.Plugins(tmp_path / "plugins")
    status = reg.scan()
    assert status["tools"] == []
    assert "read_file" in status["errors"]["evil.py"], status["errors"]


def test_несуществующий_плагин_даёт_ошибку_а_не_тишину(tmp_path):
    reg = plugins_mgr.Plugins(tmp_path / "plugins")
    reg.scan()
    assert reg.call("такого_нет", {}, {}).startswith("Ошибка:")


def test_падение_плагина_видно_модели(tmp_path):
    _write(tmp_path / "plugins", "boom.py", '''
TOOL = {"name": "boom", "description": "падает"}
def run(args, ctx):
    raise ValueError("намеренно")
''')
    reg = plugins_mgr.Plugins(tmp_path / "plugins")
    reg.scan()
    out = reg.call("boom", {}, {})
    assert out.startswith("Ошибка: плагин boom"), out
    assert "намеренно" in out


def test_зависший_плагин_не_вешает_раунд(tmp_path, monkeypatch):
    _write(tmp_path / "plugins", "sleeper.py", SLEEPER)
    monkeypatch.setattr(plugins_mgr, "PLUGIN_TIMEOUT", 0.5)
    reg = plugins_mgr.Plugins(tmp_path / "plugins")
    reg.scan()
    started = time.time()
    out = reg.call("sleeper", {}, {})
    assert out.startswith("Ошибка:") and "не ответил" in out, out
    assert time.time() - started < 5, "раунд агента ждал зависший плагин"


def test_пример_из_репозитория_работает(tmp_path):
    """
    Шаблон, который пользователь копирует, обязан быть живым: он грузится,
    объявляет auto (только чтение) и уважает agent_roots.
    """
    reg = plugins_mgr.Plugins(SRC / "plugins")
    status = reg.scan(force=True)
    assert not status["errors"], status["errors"]
    assert "text_stats" in [t["name"] for t in status["tools"]]
    assert reg.permission("text_stats") == "auto"

    book = tmp_path / "книга.txt"
    book.write_text("раз два три раз два раз\n" * 20, encoding="utf-8")
    ctx = {"settings": {"agent_roots": str(tmp_path)}}     # agent_roots — строка через ;
    out = reg.call("text_stats", {"path": str(book)}, ctx)
    assert "слов:" in out and "частые слова:" in out, out
    assert "раз×" in out

    # за пределы разрешённой папки плагин не ходит — как и read_file
    outside = tmp_path.parent / "чужое.txt"
    outside.write_text("секрет", encoding="utf-8")
    denied = reg.call("text_stats", {"path": str(outside)}, ctx)
    assert denied.startswith("Ошибка:"), denied


def test_агент_зовёт_плагин_сквозь_http(env, api, llama, store):
    """
    Сквозная проверка: схема плагина доехала до модели, вызов распознан,
    разрешение взято из плагина, результат вернулся в ленту tool-событий.
    """
    plugins_dir = Path(env.services["plugins_dir"])
    _write(plugins_dir, "counter.py",
           COUNTER.replace('"description": "Считать слов в тексте"',
                           '"description": "Считать слов в тексте", '
                           '"permission": "auto"'))
    code, body, _ = api("/api/plugins", method="POST", body={}, origin=None)
    assert code == 200, body
    assert "counter" in body, body

    store.save_settings({"agent_tools": True, "knowledge_inject": False,
                         "auto_memory": False, "thinking": False})
    llama.script = [
        {"content": "", "stopped": False,
         "tool_calls": [{"id": "call_0", "name": "counter",
                         "arguments": json.dumps({"text": "аа бб вв"})}]},
        {"content": "три", "tool_calls": [], "stopped": False},
    ]
    cid = json.loads(api("/api/conversations", method="POST",
                         body={"title": "плагин"}, origin=None)[1])["conversation"]["id"]
    holder = {}

    def run():
        holder["res"] = api("/api/chat", method="POST", origin=None, timeout=40,
                            body={"conversation_id": cid, "content": "посчитай"})

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(45)
    assert not t.is_alive()
    code, body, _ = holder["res"]
    assert code == 200, body
    assert '"tool": "counter"' in body, body[:600]
    assert "слов: 3" in body, body[-800:]
    # авто-тир не должен был останавливать агента карточкой подтверждения
    assert '"approval"' not in body, body[:600]


def test_настройки_показывают_плагины(code):
    """
    Кнопка «Перечитать папку» и список живут в настройках. Опечатка в id —
    это не «не повезло с разметкой», а молча работающий без кнопки UI.
    """
    js, html = code["ui/app.js"], code["ui/index.html"]
    assert "function renderPlugins()" in js
    for el in ("btnPluginsRescan", "pluginsList", "stPluginsStatus"):
        assert f'$("{el}")' in js, el
        assert f'id="{el}"' in html, el


def test_статус_показывает_плагины(env, api):
    code, body, _ = api("/api/status", origin=None)
    assert code == 200, body
    data = json.loads(body)
    assert isinstance(data["plugins"], int)
    code, body, _ = api("/api/plugins", origin=None)
    assert code == 200, body
    assert json.loads(body)["dir"] == str(Path(env.services["plugins_dir"]))
