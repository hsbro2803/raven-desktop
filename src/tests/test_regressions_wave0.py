# -*- coding: utf-8 -*-
"""
Регрессии на четыре бага волны 0 + то, что они чинят. Каждый тест падал на
коде ДО правок — это и есть доказательство, что фикшн не «для галочки».
"""
import json
import time
from pathlib import Path

import backend
import db
import llama_mgr


# ---------- 1. размышления ----------
def test_resolve_thinking_не_считает_строку_истиной():
    assert backend.resolve_thinking(False) is False
    assert backend.resolve_thinking(True) is True
    # «auto» без промпта не должен означать «всегда думаем вслух»
    assert backend.resolve_thinking("auto", "привет?") is False
    assert backend.resolve_thinking("auto", "напиши функцию сортировки и объясни") is True


def test_llama_normulizует_thinking_на_дне():
    """Даже если «auto» протечёт вниз, llama-server не обязан его расшифровывать."""
    assert llama_mgr.normalize_thinking("auto") is False
    assert llama_mgr.normalize_thinking(True) is True
    assert llama_mgr.normalize_thinking("on") is True
    assert llama_mgr.normalize_thinking(None) is False


def test_ui_otdavayet_razmysleniya_kod(code):
    js = code["ui/app.js"]
    assert '$("stThinking").checked' not in js, "селект снова читают через .checked"
    assert 'stThinking").value' in js, "значение селекта должно браться через .value"


def test_auto_мышление_не_роняет_чат(api, store, llama, server):
    """
    backend читал history[-1] ДО присваивания history → UnboundLocalError на
    любом запросе при thinking="auto". Проверяем сквозным запросом.
    """
    store.save_settings({"thinking": "auto"})
    llama.script = [{"content": "ок", "tool_calls": [], "stopped": False}]
    conv = json.loads(api("/api/conversations", method="POST",
                          body={"title": "regress"})[1])["conversation"]
    code, body, _ = api("/api/chat", method="POST", origin=None, body={
        "conversation_id": conv["id"], "content": "сколько будет 2+2"}, timeout=30)
    assert code == 200, body
    assert "UnboundLocalError" not in body


# ---------- 2. активный проект ----------
def test_project_dir_переживает_перезапуск(api, store, tmp_path):
    """Раньше save_settings молча выбрасывал ключ — проект терялся."""
    project = tmp_path / "мой_проект"
    project.mkdir()
    code, body, _ = api("/api/project", method="POST",
                        body={"path": str(project)}, origin=None)
    assert code == 200, body
    # «перезапуск» = новый Store на тех же данных
    again = db.Store(store.data_dir)
    assert again.load_settings().get("project_dir"), "project_dir не сохранился"


# ---------- 3. напоминания и брифинг ----------
def test_shape_napominaniy_sovpadaet_s_hraneniem(store):
    """briefing читал due_at/done, живая строка отдаёт at/every/fired."""
    store.reminders_add("позвонить в банк", at=time.time() + 3600, every="")
    row = store.reminders_list()[0]
    assert {"at", "every", "fired"} <= set(row), sorted(row)
    assert "due_at" not in row and "done" not in row


def test_briefing_pokazyvaet_datu(api, store, llama, env):
    due = time.time() + 7200
    store.reminders_add("относить часы в сервис", at=due, every="")
    llama.script = [{"content": "Сводка готова.", "tool_calls": [],
                     "stopped": False}]
    conv = json.loads(api("/api/conversations", method="POST",
                          body={"title": "brief"})[1])["conversation"]
    code, body, _ = api("/api/briefing", method="POST", origin=None,
                        body={"cid": conv["id"]}, timeout=40)
    assert code == 200, body
    # брифинг собирает сводку и отправляет её мозгу; проверка на том, ЧТО
    # дошло до модели (в ответе только её пересказ). Ищем по всем вызовам:
    # [-1] — лотерея, потому что пул параллельно дописывает свои обращения
    sent = json.dumps(env.llama.calls, ensure_ascii=False)
    assert "относить часы" in sent, sent[:600]
    day = time.strftime("%d.%m", time.localtime(due))
    assert day in sent, f"дата напоминания потерялась: {sent[-600:]}"


# ---------- 4. выученный стиль ----------
def test_otsenki_vliyayut_na_sistemnyy_prompt(store):
    """
    feedback писал шкалу в usermeta, а промпт читал settings['_style_verb'] —
    училось в одну трубу, применялось из другой.
    """
    store.set_meta("style_verb", -0.5)
    text = backend.build_system_prompt(store.load_settings(), store, "тест")
    assert "ОЧЕНЬ кратко" in text, text[-600:]
    store.set_meta("style_verb", 0.5)
    store.set_meta("style_warm", 0.7)
    text = backend.build_system_prompt(store.load_settings(), store, "тест")
    assert "развёрнуто" in text and "тёплый" in text


def test_feedback_двигает_шкалу(api, store, llama, server):
    before = float(store.get_meta("style_verb", "0"))
    code, body, _ = api("/api/feedback", method="POST", origin=None, body={
        "message_id": "m1", "conversation_id": "c1", "vote": -1,
        "answer_length": 5000, "answer_text": "длинно и скучно"}, timeout=30)
    assert code == 200, body
    after = float(db.Store(store.data_dir).get_meta("style_verb", "0"))
    assert after < before, f" downsvote на длинный ответ не сдвинул краткость: {after}"


# ---------- 5. границы ----------
def test_prompt_сообщает_модели_её_папки(store, tmp_path):
    project = tmp_path / "проект"
    project.mkdir()
    settings = dict(store.load_settings())
    settings["project_dir"] = str(project)
    text = backend.build_system_prompt(settings, store, "тест")
    assert "Разрешённых папок" in text or str(project) in text


def test_store_конфигурация_ключей():
    assert "project_dir" in db.DEFAULT_SETTINGS
    assert db.DEFAULT_SETTINGS["project_dir"] == ""
    assert "_extra_roots" in db.RUNTIME_ONLY_SETTINGS
