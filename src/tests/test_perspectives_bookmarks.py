# -*- coding: utf-8 -*-
"""
«Три точки зрения», импорт закладок Chrome и message_id в поиске.
"""
import json


def test_perspectives_собирает_три_взгляда_и_синтез(env, llama):
    llama.script = [
        {"content": "Возможности большие.", "tool_calls": [], "stopped": False},
        {"content": "Риски серьёзные.", "tool_calls": [], "stopped": False},
        {"content": "План: начать с малого.", "tool_calls": [], "stopped": False},
        {"content": "Итог: баланс.", "tool_calls": [], "stopped": False},
    ]
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/perspectives", method="POST",
        data=json.dumps({"content": "переходить ли на новый фреймворк"}).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read().decode("utf-8"))
    assert "Три точки зрения" in d["text"]
    assert "**Оптимист:**" in d["text"] and "**Скептик:**" in d["text"] \
        and "**Прагматик:**" in d["text"]
    assert "Итог: баланс." in d["text"], "синтез должен быть в конце"
    # четыре вызова: три взгляда + синтез, все с одним вопросом
    assert len(llama.calls) == 4


def test_perspectives_пустой_вопрос(env):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/perspectives", method="POST",
        data=json.dumps({"content": "  "}).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            code, body = r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read().decode("utf-8")
    assert code == 400, body


CHROME_BOOKMARKS = {
    "roots": {
        "bookmark_bar": {
            "type": "folder", "name": "Закладки",
            "children": [
                {"type": "url", "name": "Raven",
                 "url": "https://example.com/raven"},
                {"type": "folder", "name": "Работа", "children": [
                    {"type": "url", "name": "Docs",
                     "url": "https://docs.example.com"},
                ]},
            ],
        },
        "other": {"type": "folder", "name": "Другое", "children": []},
    },
    "version": 1,
}


def test_закладки_chrome_в_знания(env):
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/import", method="POST",
        data=json.dumps(CHROME_BOOKMARKS).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.loads(r.read().decode("utf-8"))
    assert d["source"] == "bookmarks" and d["documents"] >= 1
    added = env.services["knowledge"].added
    assert any(n.startswith("[bookmarks]") for n, _t in added)
    doc = next(t for n, t in added if n.startswith("[bookmarks] Закладки"))
    assert "[Raven](https://example.com/raven)" in doc
    assert "**Работа**" in doc
    # повторный импорт — дедупликация, ничего нового
    with urllib.request.urlopen(req, timeout=15) as r:
        d2 = json.loads(r.read().decode("utf-8"))
    assert d2["documents"] == 0


def test_поиск_возвращает_message_id(env):
    cid = env.store.create_conversation("поиск id")["id"]
    m = env.store.add_message(cid, "user", "уникальный квантопомехоотвод")
    hits = env.store.search_messages("квантопомехоотвод")
    assert hits and hits[0]["message_id"] == m["id"]
    assert hits[0]["conversation_id"] == cid
