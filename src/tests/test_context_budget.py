# -*- coding: utf-8 -*-
"""
Контекст: бюджет в токенах, порядок блоков системного промпта, уроки в один
источник, гигиена вложений.

Пункты волны 0 из разбора: модель платит за перечтайку префикса в каждом
раунде агентного цикла, а символьная оценка бюджета для кириллицы была
оптимистичной вдвое — начало диалога обрезалось молча.
"""
import logging
import os
import time

import pytest

import backend
import db


def _settings(**over):
    s = dict(db.DEFAULT_SETTINGS)
    s["agent_tools"] = False
    s["knowledge_inject"] = False
    s.update(over)
    return s


class RankByQuery:
    """Эмбеддинги ранжируют память по-разному на разных вопросах — ровно тот
    случай, который обязан оставаться в ХВОСТЕ промпта."""

    semantic = True

    def rank_memories(self, query, memories, top_k=10):
        if "код" in query:
            return [m for m in memories if "python" in m["content"]][:top_k]
        return [m for m in memories if "кофе" in m["content"]][:top_k]

    def search(self, query, limit=6, top_k=6):
        return []


@pytest.fixture()
def fresh_store(tmp_path):
    return db.Store(tmp_path / "data")


# ---------- порядок блоков ради KV-кэша ----------
def test_стабильные_блоки_стоят_перед_памятью(fresh_store):
    for i in range(20):
        fresh_store.add_memory(
            f"Факт {i}: любит кофе {i}" if i % 2 else f"python-урок {i}")
    p = backend.build_system_prompt(_settings(), fresh_store,
                                    query="кофе", knowledge=RankByQuery())
    assert "<<mood:" in p
    assert p.index("<<mood:") < p.index("Долговременная память"), \
        "зависимая от вопроса память встала в начало — префикс рвётся"


def test_префикс_промпта_идентичен_при_разных_вопросах(fresh_store):
    """
    Смысл порядка блоков один: всё, что не зависит от запроса, обязано быть
    байт-в-байт общим, иначе переиспользования KV-кэша не будет никогда.
    """
    for i in range(20):
        fresh_store.add_memory(f"кофе {i}" if i % 2 else f"python {i}")
    kn = RankByQuery()
    a = backend.build_system_prompt(_settings(), fresh_store, query="кофе",
                                    knowledge=kn)
    b = backend.build_system_prompt(_settings(), fresh_store, query="код",
                                    knowledge=kn)
    head = a.index("Долговременная память")
    assert b.startswith(a[:head]), "префикс до памяти разошёлся — кэш обнуляется"
    assert a != b, "память не различается по запросу — заглушка сломалась"


# ---------- уроки: один источник, один блок ----------
def test_уроки_видны_обеими_схемами_записи(fresh_store):
    """
    Автоизвлечение писало source="lesson" (kind оставался "fact"), а оценка
    ответа — kind="lesson" (source "model"). Каждый читатель находил только
    свою половину, и половина уроков никогда не доходила до модели.
    """
    fresh_store.add_memory("Урок: не выдумывать пути", source="lesson", kind="fact")
    fresh_store.add_memory("Не выдумывать координаты", source="model", kind="lesson")
    got = [m["content"] for m in fresh_store.list_lessons(limit=10)]
    assert len(got) == 2, f"list_lessons вернул {got}"
    p = backend.build_system_prompt(_settings(), fresh_store, query="x")
    assert "не выдумывать пути" in p and "Не выдумывать координаты" in p


def test_уроки_не_дублируются_в_промпте(fresh_store):
    """Блок «уроки» был написан дважды двумя читателями — дубль жрёт токены."""
    fresh_store.add_memory("Урок: меньше воды", source="lesson", kind="lesson")
    p = backend.build_system_prompt(_settings(), fresh_store, query="x")
    assert p.count("УРОКИ") == 1, "урок вставляется в промпт больше одного раза"
    assert p.count("Урок: меньше воды") == 1


def test_память_не_вытесняет_уроки(fresh_store):
    fresh_store.add_memory("Урок: проверять даты", source="lesson", kind="lesson")
    for i in range(5):
        fresh_store.add_memory(f"факт {i}")
    p = backend.build_system_prompt(_settings(), fresh_store, query="x")
    assert "проверять даты" in p
    for i in range(5):
        assert f"факт {i}" in p


# ---------- бюджет контекста ----------
def _fill(store, cid, n=24, words=60):
    for i in range(n):
        store.add_message(cid, "user" if i % 2 else "assistant",
                          ("текст " * words) + str(i))


@pytest.mark.parametrize("chars_per_token,should_cut", [
    (12.0, False),   # /tokenize говорит, что история дешёвая — режем только по факту
    (1.5, True),     # дорогая — обязана ужаться
])
def test_объём_истории_определяют_токены(env, api, chars_per_token, should_cut):
    env.llama.chars_per_token = chars_per_token
    env.store.save_settings({"n_ctx": 4000, "n_predict": 300,
                             "agent_tools": False, "knowledge_inject": False,
                             "auto_memory": False})
    conv = env.store.create_conversation("бюджет")
    _fill(env.store, conv["id"])
    code, body, _ = api("/api/chat", method="POST", origin=None,
                        body={"conversation_id": conv["id"],
                              "content": "привет"}, timeout=40)
    assert code == 200, body
    # не calls[-1]: пока тест читает список, пул успевает дёрнуть модель за
    # заголовком диалога, и «последний вызов» превращается в лотерею
    sent = env.llama.last("stream")["messages"]
    assert sent, "модель вообще не вызывалась как генератор ответа"
    hist = [m for m in sent if m["role"] != "system"]
    assert hist, "модели не отправили ни одного сообщения диалога"
    # в базе после ответа лежит и реплика модели — в промпт она не входила
    whole = len(env.store.get_messages(conv["id"])) - 1
    if should_cut:
        assert len(hist) < whole, "при дорогом токене история не ужимается"
    else:
        assert len(hist) == whole, "при дешёвом токене историю порезала оценка"
    assert hist[-1]["content"] == "привет", \
        "текущий вопрос не дошёл до модели — обрезается последнее, а не начало"


def test_без_tokenize_бюджет_не_ломается(env, api):
    """Старый llama-server без /tokenize — не причина падать на каждом чате."""
    env.llama.tokenize = False
    env.store.save_settings({"n_ctx": 1200, "n_predict": 300,
                             "agent_tools": False, "auto_memory": False})
    conv = env.store.create_conversation("без токенизатора")
    _fill(env.store, conv["id"], n=8)
    code, body, _ = api("/api/chat", method="POST", origin=None,
                        body={"conversation_id": conv["id"], "content": "привет"},
                        timeout=40)
    assert code == 200, body
    assert env.llama.calls, "чат вообще не дошёл до модели"


def test_система_и_инструменты_вычтены_до_обрезки():
    """
    Инструменты и фрагменты знаний приклеивались к промпту ПОСЛЕ расчёта
    бюджета: «влезало» ровно на размер системного промпта больше, чем
    позволял контекст, и начало диалога резал уже сервер.
    """
    text = open(backend.__file__, encoding="utf-8").read()
    i_sys = text.index("sys_tokens = count(system_text)")
    i_tools = text.index("tools_tokens = count(")
    i_budget = text.index("budget = max(512, n_ctx - sys_tokens - tools_tokens")
    assert i_sys < i_budget and i_tools < i_budget, \
        "бюджет считается до того, как учтены система и инструменты"
    assert text.index("Фрагменты из базы знаний пользователя") < i_sys, \
        "знания добавляются после расчёта бюджета"


# ---------- гигиена ----------
def test_гигиена_удаляет_протухшие_вложения(tmp_path):
    """
    Путь к вложению живёт только в рабочей копии настроек запроса, поэтому
    после перезапуска файл недостижим — он просто занимает диск.
    """
    data = tmp_path / "data"
    att = data / "attachments"
    att.mkdir(parents=True)
    old = att / "старое.txt"
    old.write_text("x", encoding="utf-8")
    stale = time.time() - 30 * 86400
    os.utime(old, (stale, stale))
    fresh = att / "свежее.txt"
    fresh.write_text("y", encoding="utf-8")
    removed = backend.hygiene_clean(data)
    assert not old.exists(), "протухшее вложение осталось на диске"
    assert fresh.exists(), "гигиена съедает свежее вложение"
    assert removed["attachments"] == 1


def test_гигиена_не_молчит_при_ошибке(tmp_path, monkeypatch, caplog):
    """
    Раньше весь метод был обёрнут в except: pass — каталог мог не чиститься
    месяцами без единой строчки в логе.
    """
    from pathlib import Path
    data = tmp_path / "data"
    (data / "attachments").mkdir(parents=True)

    def boom(self):
        raise OSError("диск отвалился")

    monkeypatch.setattr(Path, "iterdir", boom)
    with caplog.at_level(logging.WARNING, logger="raven.backend"):
        removed = backend.hygiene_clean(data)
    assert removed["attachments"] == 0
    assert any("гигиена" in r.getMessage() for r in caplog.records), \
        "сбой гигиены снова проглочен молча"
