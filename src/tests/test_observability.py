# -*- coding: utf-8 -*-
"""
Наблюдаемость: контекст-бюджет в done, честный usage платформы,
бэкап с журналом агента и заметками.
"""
import io
import json
import zipfile


def _chat_read_events(env, cid, text, script):
    """POST /api/chat и разобрать SSE-события."""
    import urllib.request
    env.llama.script = script
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/chat", method="POST",
        data=json.dumps({"conversation_id": cid, "content": text}).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        body = r.read().decode("utf-8")
    events = []
    for line in body.split(chr(10)):
        if line.startswith("data:"):
            events.append(json.loads(line[5:].strip()))
    return events


def test_done_несёт_контекст_бюджет(env):
    env.store.save_settings({"agent_tools": False, "knowledge_inject": False,
                             "auto_memory": False, "recall_similar": False,
                             "thinking": False})
    cid = env.store.create_conversation("контекст")["id"]
    events = _chat_read_events(env, cid, "привет", [
        {"content": "готово", "tool_calls": [], "stopped": False}])
    done = next(e for e in events if e.get("type") == "done")
    assert done["ctx"]["limit"] == 8192
    assert done["ctx"]["used"] > 0, "системный промпт не посчитался"


def test_v1_usage_честный(env):
    env.store.save_settings({"platform_key": "test-key"})
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/v1/chat/completions", method="POST",
        data=json.dumps({"model": "raven-ir", "stream": False,
                         "messages": [{"role": "user",
                                       "content": "привет платформа"}]}).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer test-key"})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.loads(r.read().decode("utf-8"))
    usage = d["usage"]
    assert usage["prompt_tokens"] > 0, "prompt_tokens не должен быть нулём"
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]


def test_бэкап_несёт_аудит_и_заметки(env):
    (env.services["artifacts"].parent / "tools_audit.jsonl").write_text(
        '{"tool": "run_command"}' + chr(10), "utf-8")
    (env.services["artifacts"].parent / "capture.md").write_text(
        "## заметка" + chr(10) + "мысль", "utf-8")
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/backup",
        headers={"Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        zf = zipfile.ZipFile(io.BytesIO(r.read()))
    names = zf.namelist()
    assert "tools_audit.jsonl" in names, names
    assert "capture.md" in names
    assert "raven.db" in names

    # и restore возвращает их на место
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read()
    import urllib.error
    req2 = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/restore", method="POST", data=data,
        headers={"X-Confirm": "restore",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req2, timeout=30) as r:
        res = json.loads(r.read().decode("utf-8"))
    assert res["ok"] is True
    assert (env.services["artifacts"].parent / "tools_audit.jsonl").is_file()
    assert (env.services["artifacts"].parent / "capture.md").read_text(
        "utf-8").startswith("## заметка")
