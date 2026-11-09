# -*- coding: utf-8 -*-
"""
Контракт настроек: всё, что объявлено в db.DEFAULT_SETTINGS, должно
сохраняться roundtrip'ом и не теряться, а секреты — не уезжать наружу
открытым текстом.

Отдельная боль этого класса багов: UI собирал payload настроек вручную, и
половина ключей (персона, Telegram, MCP, автозапуск) молча не сохранялась —
пользователь включал бота, а после перезапуска его не было. Поэтому здесь же
мета-тест, который сверяет payload app.js с полным списком редактируемых
настроек.
"""
import json
import re

import db
import backend


def test_get_отдаёт_все_ключи_настроек(env, api):
    code, text, _ = api("/api/settings")
    assert code == 200, text
    got = json.loads(text)["settings"]
    missing = set(db.DEFAULT_SETTINGS) - set(got)
    assert not missing, f"GET /api/settings потерял ключи: {sorted(missing)}"


def test_post_сохраняет_все_обычные_ключи(env, api):
    # секреты проверяются отдельно (masked-roundtrip), служебные — не трогаем
    skip = {"openrouter_key", "platform_key", "tg_token", "lan_key",
            "webdav_token", "_exe_hint"}
    probe = {
        "system_prompt": "тестовый промпт",
        "temperature": 0.77,
        "top_p": 0.9,
        "n_ctx": 16384,
        "n_predict": 1024,
        "gpu_mode": "cpu",
        "thinking": "auto",
        "model_path": "",
        "auto_tts": True,
        "tts_voice": "Test Voice",
        "tts_engine": "piper",
        "tts_rate": 2,
        "background": "off",
        "tray": False,
        "stt_lang": "en",
        "stt_model": "small",
        "agent_tools": False,
        "agent_roots": r"C:\tmp",
        "auto_memory": False,
        "knowledge_inject": False,
        "cloud_model": "test/model",
        "router_mode": "cloud",
        "autostart": True,
        "wake_filter": True,
        "persona": "coder",
        "private_mode": True,
        "tg_enabled": True,
        "tg_allowed_users": "@tester",
        "tg_api_base": "http://127.0.0.1:9/",
        "mcp_servers": '[{"name":"t","command":"echo"}]',
        "hands_enabled": False,
        "briefing_city": "Тест-сити",
        "briefing_enabled": True,
        "briefing_time": "07:30",
        "os_toasts": False,
        "native_window": False,
        "language": "en",
        "lan_enabled": True,
        "machine_care": False,
        "watch_paths": "C:" + chr(92) + "tmp",
        "recall_similar": False,
        "self_reflection": True,
        "sound_ready": False,
        "day_summary_enabled": True,
        "day_summary_time": "22:30",
        "stt_engine": "gigaam",
        "project_dir": "",
        "webdav_enabled": True,
        "webdav_url": "https://webdav.example.ru",
        "webdav_folder": "/тест-бэкап/",
        "webdav_keep": 3,
    }
    payload = {k: v for k, v in probe.items() if k not in skip}
    code, text, _ = api("/api/settings", method="POST",
                        body={"settings": payload})
    assert code == 200, text
    code, text, _ = api("/api/settings")
    got = json.loads(text)["settings"]
    lost = {k: (payload[k], got.get(k)) for k in payload
            if got.get(k) != payload[k]}
    assert not lost, f"настройки не пережили roundtrip: {lost}"


def test_секреты_маскируются_и_не_затираются_маской(env, api):
    real_key = "sk-or-v1-abcdef123456"
    real_tg = "123456:AAreal-token"
    real_lan = "lan-secret-token-1234"
    code, text, _ = api("/api/settings", method="POST", body={"settings": {
        "openrouter_key": real_key, "tg_token": real_tg, "lan_key": real_lan}})
    assert code == 200, text
    code, text, _ = api("/api/settings")
    s = json.loads(text)["settings"]
    assert real_key not in text and real_tg not in text \
        and real_lan not in text, \
        "секреты уехали наружу открытым текстом"
    assert s["openrouter_key"].endswith("3456") and "••••" in s["openrouter_key"]
    assert s["tg_token"].endswith("oken") and "••••" in s["tg_token"]
    assert s["has_tg_token"] is True
    assert s["lan_key"].endswith("1234") and "••••" in s["lan_key"]
    assert s["has_lan_key"] is True

    # повторное сохранение с замаскированным значением — «оставить как есть»,
    # а не «записать маску в секрет»
    code, text, _ = api("/api/settings", method="POST", body={"settings": {
        "temperature": 0.5,
        "openrouter_key": s["openrouter_key"],
        "tg_token": s["tg_token"],
        "lan_key": s["lan_key"],
    }})
    assert code == 200, text
    code, text, _ = api("/api/settings")
    s2 = json.loads(text)["settings"]
    assert s2["openrouter_key"] == s["openrouter_key"], "ключ затёрла маска"
    assert s2["tg_token"] == s["tg_token"], "токен затёрла маска"
    assert s2["lan_key"] == s["lan_key"], "LAN-ключ затёрла маска"


def test_ui_payload_настроек_содержит_все_редактируемые_ключи():
    """
    app.js собирает payload руками: добавили поле в index.html — забыли
    внести в payload, и настройка молча не сохраняется (так потерялись
    персона, Telegram, MCP и автозапуск). Сверяем payload с тем, что UI
    реально показывает.
    """
    src = (backend.SRC / "ui" / "app.js").read_text(encoding="utf-8") \
        if hasattr(backend, "SRC") else None
    if src is None:
        from pathlib import Path
        src = (Path(__file__).resolve().parent.parent / "ui" / "app.js") \
            .read_text(encoding="utf-8")
    m = re.search(r'\$\("btnSaveSettings"\)\.onclick = async \(\) => \{([\s\S]*?)\n\};', src)
    assert m, "не нашёл обработчик btnSaveSettings"
    region = m.group(1)
    # ключи внутри payload-объекта И условные присвоения вроде
    # payload.settings.tg_token = ... (секреты уходят отдельной веткой)
    payload_keys = set(re.findall(r"(\w+):", region))
    payload_keys |= set(re.findall(r"payload\.settings\.(\w+)\s*=", region))
    # всё, что openSettings кладёт в элементы настроек, обязано попадать
    # в payload — иначе значение показывается, но не сохраняется
    editable = {
        "system_prompt", "temperature", "n_predict", "n_ctx", "gpu_mode",
        "thinking", "auto_tts", "tts_voice", "tts_engine", "tts_rate",
        "background", "tray", "agent_tools", "hands_enabled", "agent_roots",
        "briefing_city", "stt_engine", "auto_memory", "knowledge_inject",
        "router_mode", "cloud_model",
        # потерянное поколение — именно они не сохранялись:
        "persona", "wake_filter", "autostart",
        "tg_token", "tg_allowed_users", "tg_enabled", "mcp_servers",
        "language", "lan_enabled", "watch_paths", "machine_care",
        "recall_similar", "self_reflection", "briefing_enabled",
        "briefing_time", "day_summary_enabled", "day_summary_time",
        "stt_model", "sound_ready",
        # волна 20: облачный бэкап (токен идёт отдельной секретной веткой)
        "webdav_enabled", "webdav_url", "webdav_folder", "webdav_keep",
        "webdav_token",
    }
    missing = sorted(editable - payload_keys)
    assert not missing, \
        f"app.js не сохраняет настройки (нет в payload): {missing}"
