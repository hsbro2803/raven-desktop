# -*- coding: utf-8 -*-
"""
Порядок сообщений внутри диалога.

Windows-часы тикают пачками ~15 мс, поэтому вопрос, ответ и следующий вопрос
могут лечь в базу с ОДНИМ created_at. Пока сортировка шла только по
created_at, такие пары SQLite выстраивал как хотел: «последняя реплика»
переставала быть последней, regenerate срезал вопрос вместе с ответом, а
форк обрывался на середине пары вопрос-ответ.
"""
import json
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from time import sleep as _real_sleep

import db
import tasks


class _FrozenTime:
    """Подмена модуля time внутри db: все вставки получают одну метку."""

    def __init__(self, ts):
        self.ts = ts

    def time(self):
        return self.ts

    def sleep(self, s):
        _real_sleep(s)


@contextmanager
def frozen_db_clock(monkeypatch, ts=None):
    """Замораживаем часы ровно на вставках — как настоящий Windows-тик."""
    monkeypatch.setattr(db, "time", _FrozenTime(time.time() if ts is None else ts))
    yield


def _fill_same_timestamp(store, monkeypatch, n=6):
    conv = store.create_conversation("галоп")
    with frozen_db_clock(monkeypatch):
        for i in range(n):
            store.add_message(conv["id"], "user" if i % 2 == 0 else "assistant",
                              f"реплика {i}")
    return conv["id"]


def test_порядок_задаёт_не_только_timestamp(store):
    """
    Контракт, а не воспроизведение бага: при равных created_at SQLite сейчас
    отдаёт вставку по порядку индекса, и тест прошёл бы без rowid. Ровно этим
    он и опасен — стоит planner'у сменить план (VACUUM, новый индекс), и
    перестановка реплик вернётся без какого-нибудь предупреждения.
    """
    cid = store.create_conversation("порядок")["id"]
    for i, role in enumerate(["user", "assistant", "user", "assistant"]):
        store.add_message(cid, role, f"реплика {i}")
    msgs = store.get_messages(cid)
    assert [m["content"] for m in msgs] == \
        ["реплика 0", "реплика 1", "реплика 2", "реплика 3"]
    assert msgs == sorted(msgs, key=lambda m: m["created_at"]), \
        "метки перестали расти — в базе появился хаос порядка"


def test_одинаковый_timestamp_сохраняет_порядок_вставки(store, monkeypatch):
    cid = _fill_same_timestamp(store, monkeypatch)
    with frozen_db_clock(monkeypatch, ts=time.time() + 3600):
        store.add_message(cid, "user", "последний вопрос")
    msgs = store.get_messages(cid)
    assert [m["content"] for m in msgs] == \
        ["реплика 0", "реплика 1", "реплика 2", "реплика 3",
         "реплика 4", "реплика 5", "последний вопрос"], \
        "история переставлена — сортировка снова только по timestamp"
    assert msgs[-1]["content"] == "последний вопрос"


def test_срез_по_id_не_трогает_соседа_с_тем_же_временем(store, monkeypatch):
    cid = _fill_same_timestamp(store, monkeypatch, n=4)
    msgs = store.get_messages(cid)
    third = msgs[2]
    assert third["created_at"] == msgs[3]["created_at"], \
        "тест потерял смысл: метки разошлись"
    removed = store.delete_messages_from(cid, third["id"], inclusive=False)
    assert removed == 1, "из «хвоста» ушло не то количество сообщений"
    assert [m["content"] for m in store.get_messages(cid)] == \
        ["реплика 0", "реплика 1", "реплика 2"]


def test_копия_до_сообщения_берёт_и_его_само(store, monkeypatch):
    cid = _fill_same_timestamp(store, monkeypatch, n=4)
    msgs = store.get_messages(cid)
    upto = store.messages_upto(cid, msgs[1]["id"])
    assert [m["content"] for m in upto] == ["реплика 0", "реплика 1"], \
        "форк с timestamp-сравнением терял второй элемент пары"


def test_regenerate_не_съедает_вопрос(env, llama, monkeypatch):
    """
    «Перегенерировать» на быстрых часах: у вопроса и ответа одна метка,
    старый срез по created_at-минус-миллисекунда убирал и вопрос тоже, после
    чего route возвращал 400 «нечего перегенерировать».
    """
    env.store.save_settings({"agent_tools": False, "knowledge_inject": False,
                             "auto_memory": False, "thinking": False})
    cid = env.store.create_conversation("перегенерация")["id"]
    llama.script = [{"content": "ответ 1", "tool_calls": [], "stopped": False}]
    with frozen_db_clock(monkeypatch):          # вопрос и ответ — одна метка
        code, body, _ = api_chat(env, cid, "сколько будет 2+2")
    assert code == 200, body
    # фоновая задача автозаголовка из этого же ответа живёт в пуле: если не
    # дождаться её, она заберёт следующий скриптовый ответ модели, и тест
    # начнёт проверять не regenerate, а гонку за слот (флакало под нагрузкой)
    tasks.drain(5.0)
    before = env.store.get_messages(cid)
    assert [m["role"] for m in before] == ["user", "assistant"], before
    assert before[0]["created_at"] == before[1]["created_at"], \
        "нет общего timestamp — тест ничего не проверяет"

    llama.script = [{"content": "ответ 2", "tool_calls": [], "stopped": False}]
    code, body, _ = api_chat(env, cid, None, regenerate=True)
    assert code == 200, body
    assert "нечего перегенерировать" not in body
    msgs = env.store.get_messages(cid)
    roles = [m["role"] for m in msgs]
    assert roles.count("user") == 1, f"вопрос пропал: {roles}"
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["content"] == "ответ 2"
    assert msgs[-2]["role"] == "user"
    assert msgs[-2]["content"] == "сколько будет 2+2"


def api_chat(env, cid, content, regenerate=False, timeout=25):
    payload = {"conversation_id": cid}
    if content is not None:
        payload["content"] = content
    if regenerate:
        payload["regenerate"] = True
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/chat",
        data=json.dumps(payload).encode("utf-8"), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Origin", f"http://127.0.0.1:{env.port}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), {}
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)


def test_в_бэкенде_не_осталось_срезов_по_timestamp(code):
    """
    compare-by-created_at — тот же класс ошибки, что породил flaky-тесты:
    метка не идентифицирует порядок, если вставки идут подряд.
    """
    src = code["backend.py"]
    assert "delete_messages_after" not in src, "старый срез снова в деле"
    assert 'm["created_at"] > target["created_at"]' not in src
