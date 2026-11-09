# -*- coding: utf-8 -*-
"""
Интеграционный прогон цикла планировщика: тик реально ходит по всем
фазам (напоминания → брифинг → мониторинг → забота/затухание) и не падает.
TICK_S замокан на доли секунды — тест не ждёт 20 секунд.
"""
import threading
import time

import scheduler
from db import Store


def test_цикл_планировщика_тикает_и_не_падает(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, "TICK_S", 0.05)
    store = Store(tmp_path / "data")
    store.save_settings({"watch_paths": ""})  # мониторинг выключен

    fire_count = {"n": 0}

    def fire_due():
        fire_count["n"] += 1
        return []

    notified = []
    stop = threading.Event()
    try:
        scheduler.start(
            store, llama=None,
            fire_due=fire_due,
            compose_briefing=lambda s, l, st, cid: (_ for _ in ()).throw(
                AssertionError("брифинг выключен и не должен зваться")),
            notify=lambda t, x: notified.append((t, x)),
            data_dir=tmp_path,
            compose_day_summary=None,
            stop=stop)
        time.sleep(0.5)
        assert fire_count["n"] >= 3,             f"планировщик тикает слишком редко: {fire_count}"
        assert notified == [], "без папок слежки и проблем — тишина"
    finally:
        stop.set()  # живой поток иначе чистил бы состояние следующего теста


def test_цикл_мониторит_папки_и_уведомляет(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, "TICK_S", 0.05)
    store = Store(tmp_path / "data")
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    store.save_settings({"watch_paths": str(inbox)})
    scheduler.watch_pass(store, lambda t, x: None)  # тихий снимок вне цикла
    (inbox / "новость.txt").write_text("x", "utf-8")

    notified = []
    stop = threading.Event()
    try:
        scheduler.start(
            store, llama=None,
            fire_due=lambda: [],
            compose_briefing=lambda s, l, st, cid: None,
            notify=lambda t, x: notified.append((t, x)),
            data_dir=tmp_path,
            stop=stop)
        time.sleep(0.4)
        assert any(t == "Мониторинг папок" and "новость.txt" in x
                   for t, x in notified), notified
    finally:
        stop.set()
