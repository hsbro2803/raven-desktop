# -*- coding: utf-8 -*-
"""
DPAPI-секреты (secretbox) и проактивные проходы планировщика:
«забота о машине» и «мониторинг папок».
"""
import json
import time

import scheduler
import secretbox
from db import Store


# ---------- secretbox ----------
def test_dpapi_roundtrip():
    secret = "sk-or-v1-тест-секрет-123"
    enc = secretbox.protect_value(secret)
    assert enc.startswith(secretbox.PREFIX)
    assert secret not in enc, "шифротекст не должен содержать секрет"
    assert secretbox.unprotect_value(enc) == secret


def test_store_не_пишет_секреты_открытым_текстом(tmp_path):
    store = Store(tmp_path / "data")
    store.save_settings({"openrouter_key": "sk-очень-секретный",
                         "tg_token": "123:ABC",
                         "temperature": 0.4})
    raw = (tmp_path / "data" / "settings.json").read_text("utf-8")
    assert "sk-очень-секретный" not in raw, "ключ лежит в settings.json открытым текстом"
    assert "123:ABC" not in raw
    assert '"dpapi:' in raw
    # а приложение видит plaintext как раньше
    assert store.load_settings()["openrouter_key"] == "sk-очень-секретный"
    assert store.load_settings()["temperature"] == 0.4


def test_старый_открытый_текст_читается_и_мигрирует(tmp_path):
    store = Store(tmp_path / "data")
    store.save_settings({"platform_key": "plain-key"})  # уйдёт зашифрованным
    # сымитируем легаси-файл с открытым секретом
    raw = json.loads((tmp_path / "data" / "settings.json").read_text("utf-8"))
    raw["platform_key"] = "legacy-plain"
    (tmp_path / "data" / "settings.json").write_text(
        json.dumps(raw, ensure_ascii=False), "utf-8")
    assert store.load_settings()["platform_key"] == "legacy-plain"
    # следующее сохранение мигрирует его за DPAPI
    store.save_settings({"temperature": 0.5})
    raw2 = (tmp_path / "data" / "settings.json").read_text("utf-8")
    assert "legacy-plain" not in raw2


def test_битый_шифротекст_даёт_пусто_а_не_падение(tmp_path):
    store = Store(tmp_path / "data")
    store.save_settings({"lan_key": "ok"})
    raw = json.loads((tmp_path / "data" / "settings.json").read_text("utf-8"))
    raw["lan_key"] = secretbox.PREFIX + "не-base64-и-не-наш-шифр!!!"
    (tmp_path / "data" / "settings.json").write_text(
        json.dumps(raw, ensure_ascii=False), "utf-8")
    # чужой/битый блок — честная пустота (например, бэкап с другой машины)
    assert store.load_settings()["lan_key"] == ""


# ---------- забота о машине ----------
def test_забота_о_машине_один_раз_в_сутки_и_по_порогам(tmp_path, monkeypatch):
    store = Store(tmp_path / "data")
    alerts = []
    notify = lambda title, text: alerts.append((title, text))  # noqa: E731

    #healthy-машина: только отметка дня, без шума
    monkeypatch.setattr(scheduler, "_disk_free_gb", lambda p: 120.0)
    monkeypatch.setattr(scheduler, "_ram_load", lambda: 40)
    scheduler.machine_care_pass(store, notify, tmp_path)
    scheduler.machine_care_pass(store, notify, tmp_path)
    assert alerts == []
    assert store.get_meta("last_machine_care_day") == time.strftime("%Y-%m-%d")

    # диск и ОЗУ за порогами — одно уведомление, повтор в тот же день молчит
    store.set_meta("last_machine_care_day", "")
    monkeypatch.setattr(scheduler, "_disk_free_gb", lambda p: 2.0)
    monkeypatch.setattr(scheduler, "_ram_load", lambda: 95)
    scheduler.machine_care_pass(store, notify, tmp_path)
    scheduler.machine_care_pass(store, notify, tmp_path)
    assert len(alerts) == 1
    assert "2.0 ГБ" in alerts[0][1] and "95%" in alerts[0][1]

    # выключено настройкой — тишина
    alerts.clear()
    store.save_settings({"machine_care": False})
    store.set_meta("last_machine_care_day", "")
    monkeypatch.setattr(scheduler, "_disk_free_gb", lambda p: 1.0)
    scheduler.machine_care_pass(store, notify, tmp_path)
    assert alerts == []


# ---------- мониторинг папок ----------
def test_мониторинг_папок_снимок_потом_новые_файлы(tmp_path, monkeypatch):
    store = Store(tmp_path / "data")
    folder = tmp_path / "inbox"
    folder.mkdir()
    (folder / "старый.txt").write_text("x", "utf-8")
    store.save_settings({"watch_paths": str(folder)})
    alerts = []
    notify = lambda title, text: alerts.append((title, text))  # noqa: E731

    # первый проход — тихий снимок
    scheduler.watch_pass(store, notify)
    assert alerts == []

    # появились новые файлы — одно уведомление с именами
    (folder / "новый1.pdf").write_text("x", "utf-8")
    (folder / "новый2.png").write_text("x", "utf-8")
    scheduler.watch_pass(store, notify)
    assert len(alerts) == 1
    assert "новый1.pdf" in alerts[0][1] and "новый2.png" in alerts[0][1]

    # повторный проход без изменений — тишина; удаление — тоже не шумит
    scheduler.watch_pass(store, notify)
    (folder / "новый1.pdf").unlink()
    scheduler.watch_pass(store, notify)
    assert len(alerts) == 1

    # папка исчезла — состояние чистится, падений нет
    store.save_settings({"watch_paths": str(tmp_path / "нет-такой")})
    scheduler.watch_pass(store, notify)
    assert len(alerts) == 1

    # пустая настройка выключает слежку
    scheduler._watch_state.clear()
    store.save_settings({"watch_paths": ""})
    scheduler.watch_pass(store, notify)
    assert not scheduler._watch_state


def test_мониторинг_ограничивает_лавину_имен(tmp_path, monkeypatch):
    store = Store(tmp_path / "data")
    folder = tmp_path / "many"
    folder.mkdir()
    store.save_settings({"watch_paths": str(folder)})
    notify_results = []
    scheduler.watch_pass(store, lambda t, x: notify_results.append(x))
    for i in range(10):
        (folder / f"f{i}.txt").write_text("x", "utf-8")
    scheduler.watch_pass(store, lambda t, x: notify_results.append(x))
    assert len(notify_results) == 1
    assert "и ещё 7" in notify_results[0]
