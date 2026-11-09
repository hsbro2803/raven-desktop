# -*- coding: utf-8 -*-
"""
LLM-судья (самопроверка ответов) и «итоги дня».
"""
import json
import time

import pytest

import scheduler

DRAFT = ("Черновик ответа. " * 60).strip()   # > 400 символов
REVISION = ("Улучшенный финальный ответ. " * 20).strip()


@pytest.fixture()
def fake_clock(monkeypatch):
    """Фиксированные «полдень 15.06.2026»: срок «00:01» больше не зависит
    от реальных часов (окно 00:00–00:01 реальных суток делало тест флейком)."""
    ts = time.mktime((2026, 6, 15, 12, 0, 0, 0, 0, -1))

    class FakeTime:
        @staticmethod
        def time():
            return ts

        @staticmethod
        def localtime(secs=None):
            return time.localtime(ts if secs is None else secs)

        @staticmethod
        def mktime(t):
            return time.mktime(t)

        @staticmethod
        def strftime(fmt, t=None):
            return time.strftime(fmt, t) if t is not None \
                else time.strftime(fmt)

    monkeypatch.setattr(scheduler, "time", FakeTime)
    return ts


def _chat(env, cid, text):
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/chat", method="POST",
        data=json.dumps({"conversation_id": cid, "content": text}).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()


def test_reflection_переписывает_большой_ответ(env, llama):
    env.store.save_settings({"self_reflection": True, "agent_tools": False,
                             "knowledge_inject": False, "auto_memory": False,
                             "recall_similar": False, "thinking": False})
    cid = env.store.create_conversation("рефлексия")["id"]
    # первый вызов — стрим черновика (>400), второй — судья
    llama.script = [{"content": DRAFT, "tool_calls": [], "stopped": False},
                    {"content": REVISION, "tool_calls": [], "stopped": False}]
    _chat(env, cid, "объясни тему подробно")
    msgs = env.store.get_messages(cid)
    assert msgs[-1]["role"] == "assistant"
    assert msgs[-1]["content"] == REVISION, "судья не переписал ответ"
    # судья видел черновик и вопрос; ищем среди ВСЕХ once-вызовов:
    # после судьи автозаголовок тоже дёргает chat_once (last("once") — уже он)
    judge_calls = [c for c in llama.calls if c.get("kind") == "once"
                   and any("Черновик ответа" in (m.get("content") or "")
                           for m in c["messages"])]
    assert judge_calls, "судья не получил черновик на проверку"


def test_reflection_короткая_правка_отвергается(env, llama):
    env.store.save_settings({"self_reflection": True, "agent_tools": False,
                             "knowledge_inject": False, "auto_memory": False,
                             "recall_similar": False, "thinking": False})
    cid = env.store.create_conversation("рефлексия-нет")["id"]
    llama.script = [{"content": DRAFT, "tool_calls": [], "stopped": False},
                    {"content": "ок"}]  # судья отмалчался
    _chat(env, cid, "объясни тему подробно")
    msgs = env.store.get_messages(cid)
    assert msgs[-1]["content"] == DRAFT, "пересокращённый «финал» не должен побеждать"


def test_reflection_выключенная_не_зовёт_судью(env, llama):
    env.store.save_settings({"self_reflection": False, "agent_tools": False,
                             "knowledge_inject": False, "auto_memory": False,
                             "recall_similar": False, "thinking": False})
    cid = env.store.create_conversation("без судьи")["id"]
    llama.script = [{"content": DRAFT, "tool_calls": [], "stopped": False}]
    _chat(env, cid, "объясни тему подробно")
    # судью опознаём по его промпту (once-вызовы бывают и от автозаголовка)
    judge_calls = [c for c in llama.calls if c.get("kind") == "once"
                   and any("Черновик ответа" in (m.get("content") or "")
                           for m in c["messages"])]
    assert not judge_calls, "судья не должен вызываться при выключенной настройке"


def test_итоги_дня_один_раз_в_сутки(tmp_path, fake_clock):
    import db
    store = db.Store(tmp_path / "data")
    # срок «00:01» проверяется на фиктивных часах (полдень): наступил всегда
    store.save_settings({"day_summary_enabled": True, "day_summary_time": "00:01"})

    class FakeLlama:
        state = "ready"

        def chat_once(self, messages, max_tokens=8, temperature=0.0):
            return "Итоги собраны <<mood:calm>>"

    cid_seen = []
    scheduler._maybe_day_summary(store, FakeLlama(),
                                 lambda s, l, st, cid: cid_seen.append(cid))
    scheduler._maybe_day_summary(store, FakeLlama(),
                                 lambda s, l, st, cid: cid_seen.append(cid))
    assert len(cid_seen) == 1, "итоги дня собрались больше одного раза за день"
    convs = store.list_conversations()
    assert len(convs) == 1 and convs[0]["title"] == "🌙 Итоги дня"
    # выключено — не собирается
    store.save_settings({"day_summary_enabled": False})
    store.set_meta("last_day_summary_day", "")
    scheduler._maybe_day_summary(store, FakeLlama(),
                                 lambda s, l, st, cid: cid_seen.append(cid))
    assert len(cid_seen) == 1
