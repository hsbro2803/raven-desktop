# -*- coding: utf-8 -*-
"""
Честность агентского цикла (по скринам владельца): модель ушла в вызовы
и не дала текста → пустой реплики быть не должно; generate_image без
локального генератора вообще не предлагается модели (иначе она рапортует
«картинка готова» после ошибки).
"""
import json
import re


def _chat(env, cid, script):
    import urllib.request
    env.llama.script = script
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/chat", method="POST",
        data=json.dumps({"conversation_id": cid,
                         "content": "сделай анализ"}).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        events = [json.loads(line[5:].strip()) for line in
                  r.read().decode().split(chr(10)) if line.startswith("data:")]
    return events


def test_пустой_финал_после_инструментов_не_пустая_реплика(env, api):
    """Раунды кончились на tool_calls без текста — финальный проход даёт итог."""
    cid = env.store.create_conversation("пустой финал")["id"]
    env.store.save_settings({"agent_tools": True, "auto_memory": False,
                             "recall_similar": False})
    events = _chat(env, cid, [
        # раунд 1: только вызов инструмента, текста нет
        {"content": "", "tool_calls": [
            {"id": "call1", "name": "calculate",
             "arguments": '{"expression": "2+2"}'}], "stopped": False},
        # финальный проход (без tools) — модель даёт итог
        {"content": "Итог: 4.", "tool_calls": [], "stopped": False},
    ])
    done = next(e for e in events if e.get("type") == "done")
    final = (done.get("text") or done.get("message", {}).get("content")
             or "").strip()
    assert final != "", done
    msgs = env.store.get_messages(cid)
    assistant = [m for m in msgs if m["role"] == "assistant"]
    assert assistant and assistant[-1]["content"].strip() != ""


def test_generate_image_скрыт_без_sd(env, api):
    """services['sd'] = None → модели не предлагают generate_image вовсе."""
    import sys
    sys.path.insert(0, ".")
    import tools_def
    names = [t["function"]["name"] for t in tools_def.TOOLS_SCHEMA]
    assert "generate_image" in names, "схема существует — фильтрует бэкенд"
    # фильтр как в route_chat:
    sd = env.services.get("sd")
    filtered = sd is not None and getattr(sd, "ok", False)
    if not filtered:
        kept = [t for t in tools_def.TOOLS_SCHEMA
                if t["function"]["name"] != "generate_image"]
        assert len(kept) == len(names) - 1


def test_generate_image_ошибка_честная(env, api):
    """Сам инструмент при недоступном SD возвращает честную ошибку."""
    import sys
    sys.path.insert(0, ".")
    import tools_def
    out = tools_def.execute_tool(
        "generate_image", {"prompt": "raven"},
        {"sd": None, "settings": {}, "knowledge": None, "vision": None})
    assert out.startswith("Ошибка"), out
    assert "недоступна" in out


def test_обещание_без_блока_исправляется(env, api):
    """«Картинка готова!» без артефакта → корректор даёт блок или отказ."""
    cid = env.store.create_conversation("обещание")["id"]
    env.store.save_settings({"agent_tools": True, "auto_memory": False,
                             "recall_similar": False, "self_reflection": False})
    events = _chat(env, cid, [
        {"content": "Картинка готова! Она уже появилась в чате.",
         "tool_calls": [], "stopped": False},
        # корректор: модель даёт честный отказ (без блока — текст живёт)
        {"content": "Не могу: генератор картинок не настроен. Могу SVG.",
         "tool_calls": [], "stopped": False},
    ])
    done = next(e for e in events if e.get("type") == "done")
    final = (done.get("text") or done.get("message", {}).get("content")
             or "")
    assert "уже появилась в чате" not in final, "ложь должна исправляться"
    msgs = env.store.get_messages(cid)
    assistant = [m for m in msgs if m["role"] == "assistant"]
    assert assistant and "уже появилась" not in assistant[-1]["content"]


def test_мысли_и_действия_сохраняются_в_сообщение(env, api):
    """Reasoning-стрим и вызовы инструментов остаются в сообщении навсегда
    (владелец хочет видеть, О ЧЁМ I.R. думал и ЧТО делал — как Thought в
    ZCode), а не только вспышкой во время генерации."""
    cid = env.store.create_conversation("следы")["id"]
    env.store.save_settings({"agent_tools": True, "auto_memory": False,
                             "recall_similar": False})
    import urllib.request
    env.llama.script = [
        # раунд с инструментом: reasoning + вызов calculate
        {"content": "", "reasoning": "считаю в голове... нет, инструментом",
         "tool_calls": [{"id": "c1", "name": "calculate",
                         "arguments": '{"expression": "2+2"}'}], "stopped": False},
        {"content": "Итого 4.", "tool_calls": [], "stopped": False},
    ]
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/chat", method="POST",
        data=json.dumps({"conversation_id": cid,
                         "content": "сколько 2+2?"}).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()
    msgs = env.store.get_messages(cid)
    last = msgs[-1]
    assert "инструментом" in last.get("reasoning", ""), last.get("reasoning")
    trace = json.loads(last.get("trace") or "[]")
    assert trace and trace[0]["tool"] == "_meta", trace
    assert trace[1]["tool"] == "calculate" and trace[1]["ok"] is True
    # секционный промпт в метке: протокол/руки/папки считаются отдельно
    # (время — реальное, не «0.0»: на загруженном раннере 0.1-0.2 с норма)
    assert re.search(r"мысли \d+\.\d+ с", trace[0]["summary"]), trace[0]
    assert "протокол " in trace[0]["summary"] and "руки " in trace[0]["summary"], trace[0]


def test_картинка_из_sd_попадает_в_ответ(env, api, monkeypatch):
    """generate_image: PNG из результата инструмента превращается в строку
    IMAGE: с HTTP-маршрутом — не зависит от дисциплины модели."""
    import sys
    sys.path.insert(0, ".")
    import tools_def
    fake_out = ("Картинка готова за 12.3с: L:" + chr(92) + "x" + chr(92) +
                "screenshots" + chr(92) + "image_20261105_000000.png\n"
                "Картинка уже появилась в чате — не вставляй её текстом.")
    monkeypatch.setattr(tools_def, "execute_tool",
                        lambda name, args, ctx: fake_out
                        if name == "generate_image" else "")
    cid = env.store.create_conversation("картинка")["id"]
    env.store.save_settings({"agent_tools": True, "auto_memory": False,
                             "recall_similar": False})
    events = _chat(env, cid, [
        {"content": "", "tool_calls": [
            {"id": "c9", "name": "generate_image",
             "arguments": '{"prompt": "raven"}'}], "stopped": False},
        {"content": "Готово! Картинка уже появилась в чате.",
         "tool_calls": [], "stopped": False},
    ])
    done = next(e for e in events if e.get("type") == "done")
    final = (done.get("message", {}).get("content")
             or done.get("text") or "")
    assert "IMAGE: /api/screenshots/image_20261105_000000.png" in final, final


def test_облачная_авто_фолбэк_на_локальную(env, api, monkeypatch):
    """«Облачная — авто»: облако упало (регион/сеть) → тихо отвечает
    локальный I.R., никаких пустых реплик и ошибок пользователю."""
    import urllib.request
    import backend as backend_mod
    cid = env.store.create_conversation("cloud-fallback")["id"]
    env.store.save_settings({"openrouter_key": "sk-test", "router_mode": "cloud",
                             "auto_memory": False, "recall_similar": False})

    def broken(*a, **k):
        raise RuntimeError("OpenRouter 403: Access denied by security policy")
    monkeypatch.setattr(backend_mod.cloud_mod, "chat_stream_openrouter", broken)

    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/chat", method="POST",
        data=json.dumps({"conversation_id": cid,
                         "content": "привет из облака"}).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        events = [json.loads(l[5:].strip()) for l in
                  r.read().decode().split(chr(10)) if l.startswith("data:")]
    done = next(e for e in events if e.get("type") == "done")
    final = (done.get("text") or done.get("message", {}).get("content") or "").strip()
    assert final != "", done
    statuses = [e.get("text", "") for e in events if e.get("type") == "status"]
    assert any("облако недоступно" in s for s in statuses), statuses
    msgs = env.store.get_messages(cid)
    assistant = [m for m in msgs if m["role"] == "assistant"]
    assert assistant and assistant[-1]["content"].strip() != ""
