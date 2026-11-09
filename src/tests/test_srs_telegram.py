# -*- coding: utf-8 -*-
"""
Импорт Telegram-экспорта и SRS-повторения знаний.
"""
import json

TELEGRAM_EXPORT = {
    "name": "Чат с И.Р.",
    "type": "personal_chat",
    "messages": [
        {"type": "service", "date": "2026-01-01T10:00:00"},
        {"type": "message", "date": "2026-01-01T10:01:00", "out": True,
         "from": "Я", "text": "Напомни, что за проект Альфа"},
        {"type": "message", "date": "2026-01-01T10:02:00", "out": False,
         "from": "И.Р.", "text": ["Проект Альфа — ", {"type": "plain",
                                                      "text": "это стаж"}]},
        {"type": "message", "date": "2026-01-01T10:03:00", "out": True,
         "from": "Я", "text": "Понял, спасибо"},
    ],
}


# ---------- Telegram ----------
def test_telegram_экспорт_распознаётся_и_импортируется(env):
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/import", method="POST",
        data=json.dumps(TELEGRAM_EXPORT).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise AssertionError("BODY: " + e.read().decode()[:400])
    assert d["source"] == "telegram"
    assert d["conversations"] == 1 and d["messages"] == 3

    conv = next(c for c in env.store.list_conversations()
                if c["title"] == "[telegram] Чат с И.Р.")
    msgs = env.store.get_messages(conv["id"])
    roles = [(m["role"], m["content"]) for m in msgs]
    assert roles[0] == ("user", "Напомни, что за проект Альфа")
    assert roles[1] == ("assistant", "Проект Альфа — это стаж")
    assert roles[2][0] == "user"


def test_telegram_не_тот_формат_даёт_400(env, api):
    code, text, _ = api("/api/import", method="POST",
                        body={"messages": [{"foo": "bar"}]})
    assert code == 400, text


# ---------- SRS ----------
def test_srs_полный_цикл(env, llama):
    env.services["knowledge"].add_document("заметки/проект.txt",
                                           "текст про проект")
    import urllib.request

    def post(path, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{env.port}{path}", method="POST",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "Origin": f"http://127.0.0.1:{env.port}"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))

    st = post("/api/srs/enroll", {})
    assert st["total"] == 1 and st["due"] == 1

    llama.script = [{"content": "Какая цель у проекта?", "tool_calls": [],
                     "stopped": False}]
    quiz = post("/api/srs/quiz", {})
    assert quiz["done"] is False
    assert "проект" in quiz["question"].lower()
    assert quiz["card"]["doc_name"] == "заметки/проект.txt"

    ans = post("/api/srs/answer", {"card_id": quiz["card"]["id"],
                                   "quality": "good"})
    assert ans["ok"] and ans["streak"] == 1 and ans["interval_days"] == 2.2

    quiz2 = post("/api/srs/quiz", {})
    assert quiz2["done"] is True, "после ответа срок не подошёл"


def test_srs_забыл_сбрасывает_интервал(tmp_path):
    import time
    from db import Store
    store = Store(tmp_path / "data")
    cid = store.srs_upsert(1, "d")
    store.srs_grade(cid, good=True)
    store.srs_grade(cid, good=True)
    row = store._conn.execute(
        "SELECT interval_days, streak FROM srs_cards WHERE id=?", (cid,)).fetchone()
    assert row[0] > 2.2 and row[1] == 2
    store.srs_grade(cid, good=False)
    row = store._conn.execute(
        "SELECT interval_days, streak, due_at FROM srs_cards WHERE id=?",
        (cid,)).fetchone()
    assert row[0] == 1.0 and row[1] == 0
    assert row[2] > time.time()


def test_srs_удаление_карточки(tmp_path):
    from db import Store
    store = Store(tmp_path / "data")
    store.srs_upsert(7, "d")
    assert store.srs_stats()["total"] == 1
    store.srs_delete(store.srs_due(5)[0]["id"])
    assert store.srs_stats()["total"] == 0
