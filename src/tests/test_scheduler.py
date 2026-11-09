# -*- coding: utf-8 -*-
"""
Планировщик: брифинг по расписанию и затухание памяти. Напоминания
проверены через collect_due_reminders в smoke-тестах; здесь — то, что
раньше не существовало вовсе.
"""
import time

import scheduler
from db import Store


def test_брифинг_по_расписанию_один_раз_в_сутки(tmp_path):
    store = Store(tmp_path / "data")

    class FakeLlama:
        state = "ready"

        def chat_once(self, messages, max_tokens=8, temperature=0.0):
            return "Брифинг готов <<mood:calm>>"

    calls = []

    def compose(store_, llama_, settings_, cid_):
        calls.append(cid_)
        return "текст"

    # время в прошлом — срок наступил; брифинг собирается ровно один раз
    store.save_settings({"briefing_enabled": True, "briefing_time": "00:01"})
    scheduler._maybe_briefing(store, FakeLlama(), compose)
    scheduler._maybe_briefing(store, FakeLlama(), compose)
    scheduler._maybe_briefing(store, FakeLlama(), compose)
    assert len(calls) == 1, f"брифинг собран {len(calls)} раз за один день"
    convs = store.list_conversations()
    assert len(convs) == 1 and convs[0]["title"] == "☀ Брифинги"

    # выключен — не собирается даже в срок
    store.save_settings({"briefing_enabled": False, "briefing_time": "00:01"})
    store.set_meta("last_briefing_day", "")
    scheduler._maybe_briefing(store, FakeLlama(), compose)
    assert len(calls) == 1


def test_затухание_памяти_не_удаляет_и_не_трогает_свежее(tmp_path):
    store = Store(tmp_path / "data")
    fresh = store.add_memory("свежий факт")
    old = store.add_memory("древний факт", conf=0.8)
    with store._lock:
        store._conn.execute(
            "UPDATE memories SET created_at=?, last_used=0 WHERE id=?",
            (time.time() - 100 * 86400, old["id"]))
        store._conn.commit()

    removed = store.memory_decay_pass(days_unused=45, floor=0.3, step=0.05)
    mems = {m["id"]: m for m in store.list_memories(10)}
    assert old["id"] in mems and fresh["id"] in mems, \
        "затухание не должно ничего удалять"
    assert removed == 1
    assert mems[old["id"]]["conf"] == 0.75  # 0.8 - 0.05
    assert mems[fresh["id"]]["conf"] == 0.8  # свежее не тронуто


def test_подкрепление_памяти_двигает_last_used(tmp_path):
    store = Store(tmp_path / "data")
    m = store.add_memory("люблю кофе")
    assert m["id"]
    store.bump_memory(m["id"])
    row = store._conn.execute(
        "SELECT hits, last_used, conf FROM memories WHERE id=?", (m["id"],)).fetchone()
    assert row[0] == 2 and row[1] > 0 and row[2] > 0.8
