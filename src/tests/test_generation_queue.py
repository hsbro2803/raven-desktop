# -*- coding: utf-8 -*-
"""
Очередь к модели.

Раньше второй вопрос ловил 409 «мозг уже отвечает», хотя модель была свободна
через пару секунд, а UI молча терял сообщение. Теперь запрос становится в
FIFO-очередь и получает позицию; отказ остаётся только когда очередь забита.
Эти тесты держат «мозг» занятым заглушкой (FakeLlama.gate) и смотрят, что
происходит со вторым запросом.
"""
import json
import threading
import time
import urllib.error
import urllib.request

import pytest

import backend


def _wait(cond, timeout=10.0, what="условие"):
    """Ждём, пока в state не появится нужная картина; иначе гонки решаем сном."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return False


def _chat_events(env, cid, content, timeout=25.0):
    """
    POST /api/chat с чтением SSE по мере появления событий.

    Обычный api() ждал бы ответа целиком, а нам важно увидеть «queued» ДО
    того, как слот освободят.
    """
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/chat",
        data=json.dumps({"conversation_id": cid, "content": content})
        .encode("utf-8"),
        method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Origin", f"http://127.0.0.1:{env.port}")
    events = []
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            events.append(ev)
            if ev.get("type") in ("done", "error"):
                break
    return events


def _quiet(env):
    """Никаких фоновых вызовов модели: в тесте должен быть занят ровно один слот."""
    env.store.save_settings({"agent_tools": False, "knowledge_inject": False,
                             "auto_memory": False, "thinking": False})
    conv = env.store.create_conversation("очередь")
    return conv["id"]


@pytest.fixture()
def gate():
    ev = threading.Event()
    ev.set()
    return ev


def test_второй_вопрос_встаёт_в_очередь_а_не_получает_отказ(env, llama, gate):
    cid = _quiet(env)
    llama.script = [{"content": "первый", "tool_calls": [], "stopped": False},
                    {"content": "второй", "tool_calls": [], "stopped": False}]
    llama.gate = gate
    gate.clear()                      # модель «занята» до конца теста

    first = {}

    def run(name):
        try:
            first[name] = _chat_events(env, cid, name)
        except Exception as e:        # поток не должен унести за собой весь тест
            first[name] = {"error": str(e)}

    a = threading.Thread(target=run, args=("вопрос A",))
    a.start()
    assert _wait(lambda: env.state["gen_busy"]), "A не занял слот"

    b = threading.Thread(target=run, args=("вопрос B",))
    b.start()
    assert _wait(lambda: len(env.state["gen_queue"]) == 1), \
        "B не встал в очередь — вернулись старые времена?"

    gate.set()                        # освобождаем модель
    a.join(timeout=25)
    b.join(timeout=25)

    ev_a, ev_b = first["вопрос A"], first["вопрос B"]
    assert ev_a and ev_a[-1]["type"] == "done", ev_a
    assert not [e for e in ev_a if e["type"] == "queued"], \
        "первый запрос не должен стоять в очереди"
    assert ev_b and ev_b[-1]["type"] == "done", ev_b
    assert ev_b[0]["type"] == "queued" and ev_b[0]["position"] == 1, ev_b
    assert any(e["type"] == "queue_start" for e in ev_b), \
        "B так и не узнал, что дошёл до слота"

    msgs = [m["content"] for m in env.store.get_messages(cid)
            if m["role"] == "assistant"]
    assert msgs == ["первый", "второй"], "очередь перепутала порядок ответов"
    assert not env.state["gen_busy"] and not env.state["gen_queue"], \
        "слот или очередь остались занятыми после ответа"


def test_очередь_видна_в_статусе(env, llama, gate):
    """UI и отладка должны видеть глубину очереди, а не только «генерируем»."""
    cid = _quiet(env)
    llama.gate = gate
    gate.clear()
    done = {}

    def run():
        try:
            done["a"] = _chat_events(env, cid, "A")
        except Exception as e:
            done["a"] = str(e)

    a = threading.Thread(target=run)
    a.start()
    assert _wait(lambda: env.state["gen_busy"])
    try:
        body = json.loads(env_api(env, "/api/status")[1])
        assert body["generating"] is True
        assert body["queue"]["busy"] is True
        assert body["queue"]["running"] == cid
        assert body["queue"]["queue"] == 0
    finally:
        gate.set()
        a.join(timeout=25)
    body = json.loads(env_api(env, "/api/status")[1])
    assert body["queue"]["busy"] is False, "статус не увидел освобождённый слот"


def env_api(env, path):
    """GET без шифрования SSE — обычный json-эндпоинт."""
    req = urllib.request.Request(f"http://127.0.0.1:{env.port}{path}")
    req.add_header("Origin", f"http://127.0.0.1:{env.port}")
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read().decode("utf-8")


def test_забитая_очередь_это_единственный_отказ():
    """
    409 обязан остаться, но только когда ждать действительно нечего:
    слот занят и все MAX_QUEUE мест разобраны.
    """
    st = backend.gen_state_fill({"generating": False})
    noop = lambda ev: None
    assert backend.slot_acquire(st, "0", noop, owner="владелец") == (True, "")

    inside = []
    released = threading.Event()

    def hold(i):
        ok, why = backend.slot_acquire(st, str(i), noop, owner=f"t{i}")
        inside.append(i if ok else why)
        released.wait(15)
        if ok:
            backend.slot_release(st, f"t{i}")

    threads = [threading.Thread(target=hold, args=(i + 1,))
               for i in range(backend.MAX_QUEUE)]
    for t in threads:
        t.start()
    assert _wait(lambda: len(st["gen_queue"]) == backend.MAX_QUEUE, 10,
                 "билеты не встали в очередь")

    ok, why = backend.slot_acquire(st, "переполнение", noop, owner="лишний")
    assert ok is False and why == "queue_full"
    assert len(st["gen_queue"]) == backend.MAX_QUEUE

    backend.slot_release(st, "владелец")
    released.set()
    for t in threads:
        t.join(timeout=25)
    assert _wait(lambda: not st["gen_busy"] and not st["gen_queue"], 20,
                 "очередь не разошлась")
    assert sorted(inside) == [1, 2, 3, 4], inside


def test_слот_освобождает_только_хозяин(env):
    """
    Повторный release и release от чужого потока не должны ломать чужую
    генерацию — на этом держится страховка в finally диспетчера.
    """
    st = backend.gen_state_fill({"generating": False})
    noop = lambda ev: None
    assert backend.slot_acquire(st, "1", noop, owner="a")[0] is True
    assert backend.slot_release(st, "b") is False, "чужой слот освобождён"
    assert st["gen_busy"] is True
    assert backend.slot_release(st, "a") is True
    assert st["gen_busy"] is False and st["generating"] is False
    assert backend.slot_release(st, "a") is False, "слот освобождался дважды"


def test_стоп_снимает_очередь(env, llama, gate):
    """
    «Стоп» — это «останови всё, что я набрал». Билет в очереди не бесконечен:
    после стопа он честно отваливается с объяснением, а не молчит 15 минут.
    """
    cid = _quiet(env)
    llama.gate = gate
    gate.clear()
    out = {}

    def run(name):
        try:
            out[name] = _chat_events(env, cid, name)
        except Exception as e:
            out[name] = str(e)

    a = threading.Thread(target=run, args=("a",))
    a.start()
    assert _wait(lambda: env.state["gen_busy"])
    b = threading.Thread(target=run, args=("b",))
    b.start()
    assert _wait(lambda: len(env.state["gen_queue"]) == 1)

    req = urllib.request.Request(f"http://127.0.0.1:{env.port}/api/stop",
                                 data=b"{}", method="POST")
    req.add_header("Origin", f"http://127.0.0.1:{env.port}")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=10) as r:
        body = json.loads(r.read().decode("utf-8"))
    assert body["ok"] and body["queue_cleared"] == 1

    gate.set()
    a.join(timeout=25)
    b.join(timeout=25)
    assert out["b"] and out["b"][-1]["type"] == "error", out["b"]
    assert out["b"][-1].get("queued_out") is True, \
        "снятие с очереди должно отличаться от сбоя генерации"
    assert _wait(lambda: not env.state["gen_busy"] and not env.state["gen_queue"],
                 20, "после стопа очередь не распалась")


def test_ui_показывает_позицию_в_очереди(code):
    """Без позиции в UI очередь неотличима от зависшего чата."""
    js = code["ui/app.js"]
    assert 'ev.type === "queued"' in js
    assert 'ev.type === "queue_start"' in js
    assert "queue-notice" in js
    assert "queue-notice" in code["ui/style.css"]
    assert '"waiting"' in js and "waiting-dim" in code["ui/style.css"]
