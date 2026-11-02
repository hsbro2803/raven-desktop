# -*- coding: utf-8 -*-
"""
Фоновые задачи и общий слот модели.

Заголовок диалога, извлечение памяти, урок за «палец вниз» — всё это I.R.
делает сам, без просьбы пользователя. Раньше каждая такая работа уходила в
свою нить и била в модель параллельно с ответом на экране: одна llama-server,
два запроса, и третий-четвёртый поверх. Теперь у фоновой работы есть пул с
лимитом, отмена и тот же генеративный слот, что у чата.
"""
import json
import threading
import time
import urllib.request

import pytest

import backend
import tasks


@pytest.fixture()
def pool():
    """Пул после теста обязан остановиться: иначе воркеры уедут в следующий тест."""
    yield tasks
    tasks.cancel_all()
    tasks.shutdown()


def test_пул_не_плодит_нити_без_лимита(pool):
    barrier = threading.Event()
    started = []

    def slow(i):
        started.append(i)
        barrier.wait(10)

    before = threading.active_count()
    for i in range(pool.MAX_WORKERS + 6):
        assert tasks.spawn("тест " + str(i), slow, i)
    deadline = time.time() + 5
    while time.time() < deadline and len(started) < pool.MAX_WORKERS:
        time.sleep(0.02)
    snap = tasks.snapshot()
    assert snap["queued"], "задачи, которые не начались, должны быть видны"
    assert threading.active_count() - before <= pool.MAX_WORKERS, \
        "пул открыл больше нитей, чем ему разрешили"
    barrier.set()
    assert tasks.drain(10), "пул не разобрал очередь"


def test_забитая_очередь_пула_видна_а_не_теряется_молча(monkeypatch):
    """
    Потерянная фоновая задача — это тихо испарившийся заголовок диалога.
    Если мест нет, отказ обязан быть посчитан.
    """
    tasks.shutdown()
    monkeypatch.setattr(tasks, "MAX_WORKERS", 1)
    monkeypatch.setattr(tasks, "QUEUE_MAX", 2)
    ev = threading.Event()
    results = [tasks.spawn("мелочь %d" % i, lambda: ev.wait(5)) for i in range(6)]
    assert results.count(False) >= 1, "пул принял больше работы, чем может"
    assert tasks.snapshot()["dropped"] >= 1, "отказ не попал в статистику"
    ev.set()
    tasks.shutdown()


def test_фон_не_трогает_модель_пока_идёт_ответ(env, llama, store, pool):
    """
    Главный смысл: фоновая задача ждёт генеративный слот, а не разговаривает
    с моделью одновременно с ответом пользователю.
    """
    cid = store.create_conversation("заголовок")["id"]
    store.add_message(cid, "user", "расскажи про вулканы")
    taken, _why = backend.slot_acquire(env.state, "чужой-ответ",
                                       lambda ev: None, owner="генерация")
    assert taken

    tasks.spawn("заголовок", backend.generate_title_async, store, llama, cid,
                env.state)
    time.sleep(0.4)                       # задача успела встать в очередь
    assert llama.calls == [], \
        "фон дёрнул модель, пока модель отвечала пользователю"
    assert env.state["gen_queue"], "заголовок не встал в очередь к модели"

    backend.slot_release(env.state, "генерация")
    assert tasks.drain(20), "пул не дождался фоновых задач"
    assert len(llama.calls) == 1, "заголовок так и не был сгенерирован"
    assert store.get_conv_field(cid, "titled"), "диалог не помечен озаглавленным"


def test_урок_после_пальца_вниз_пишется_одной_конвенцией(env, llama, store):
    """
    Урок читается из памяти двумя способами (kind='lesson' и source='lesson'),
    а писался двумя разными — каждый читатель видел половину. Контракт на
    запись держит это в одном месте.
    """
    llama.script = [{"content": "Отвечать короче по делу", "tool_calls": [],
                     "stopped": False}]
    conv = store.create_conversation("урок")
    store.add_message(conv["id"], "assistant", "длинный невнятный текст")
    code, body, _ = _api(env, "/api/feedback", {
        "vote": -1, "message_id": "m1", "conversation_id": conv["id"],
        "answer_length": 900, "answer_text": "длинный невнятный текст",
        "question": "сколько будет 2+2"})
    assert code == 200, body
    data = json.loads(body)
    assert data["lesson"] == "Отвечать короче по делу", data
    stored = [m["content"] for m in store.list_memories(20)]
    assert "Урок: Отвечать короче по делу" in stored, stored
    lessons = store.list_lessons(10)
    assert any(l["content"] == "Урок: Отвечать короче по делу" for l in lessons), \
        "list_lessons не видит то, что записал фидбэк"


def test_стоп_снимает_недождавшиеся_задачи(env, api, pool):
    ev = threading.Event()
    started = []
    for i in range(pool.MAX_WORKERS + 3):
        tasks.spawn("долгая %d" % i,
                    lambda i=i: (started.append(i), ev.wait(5)))
    code, body, _ = api("/api/stop", method="POST", body={}, origin=None)
    assert code == 200, body
    data = json.loads(body)
    assert data["ok"] and data["tasks_cancelled"] >= 1, data
    assert len(started) <= pool.MAX_WORKERS, "снятые со стопа задачи всё-таки стартовали"
    ev.set()


def test_в_бэкенде_не_осталось_самопальных_нитей(code):
    """
    threading.Thread(...).start() остаётся только там, где нить и должна быть
    вечной: приёмник сокетов, часовой цикл гигиены, окно событий. Всё, что
    делается обязано идти через пул.
    """
    src = code["backend.py"]
    assert src.count("threading.Thread(") <= 2, \
        "в бэкенде снова разводится самопальное потокообразование"
    assert "tasks.spawn(" in src


def _api(env, path, payload):
    req = urllib.request.Request(f"http://127.0.0.1:{env.port}{path}",
                                 data=json.dumps(payload).encode("utf-8"),
                                 method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Origin", f"http://127.0.0.1:{env.port}")
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
