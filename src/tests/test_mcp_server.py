# -*- coding: utf-8 -*-
"""
MCP-сервер Raven: настоящий HTTP против живого бэкенда.

Проверяется контракт наружу: авторизация платформенным ключом,
рукопожатие initialize, tools/list только из auto-инструментов (без
run_command/write_file и mcp_*-прокси) и с auto-плагином, tools/call до
настоящего диспетчера бэкенда с записью в аудит, JSON-RPC-ошибки и 405
на GET (server-initiated потоков у Raven нет).
"""
import json
import urllib.error
import urllib.request
from pathlib import Path

import tools_def

PLUGIN = '''TOOL = {
    "name": "probe_tool",
    "description": "пробный auto-плагин для MCP",
    "permission": "auto",
}


def run(args, ctx):
    return "плагин ответил"
'''

CONFIRM = {n for n, p in tools_def.PERMISSIONS.items() if p == "confirm"}


def _post(env, path, body, key="test-key-123", timeout=30):
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{env.port}{path}",
                                 data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    if key:
        req.add_header("Authorization", "Bearer " + key)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _rpc_call(env, method, params=None, id_=1):
    msg = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        msg["params"] = params
    code, raw = _post(env, "/mcp", msg)
    return code, (json.loads(raw.decode("utf-8")) if raw else None)


def test_без_ключа_и_с_чужим_ключом_401(env, store):
    store.save_settings({"platform_key": "test-key-123"})
    code, _ = _post(env, "/mcp", {"jsonrpc": "2.0", "id": 1,
                                  "method": "tools/list"}, key=None)
    assert code == 401, code
    code, _ = _post(env, "/mcp", {"jsonrpc": "2.0", "id": 1,
                                  "method": "tools/list"}, key="wrong-key")
    assert code == 401, code


def test_initialize_рукопожатие(env, store):
    store.save_settings({"platform_key": "test-key-123"})
    code, body = _rpc_call(env, "initialize",
                           {"protocolVersion": "2025-06-18",
                            "capabilities": {}, "clientInfo": {}})
    assert code == 200, body
    r = body["result"]
    assert r["protocolVersion"] == "2025-06-18", r
    assert "tools" in r["capabilities"], r
    assert r["serverInfo"]["name"] == "raven", r
    # незнакомая версия протокола -> наш максимум, не откат в неизвестность
    _, body2 = _rpc_call(env, "initialize",
                         {"protocolVersion": "1999-01-01"}, id_=2)
    assert body2["result"]["protocolVersion"] == "2025-06-18", body2


def test_уведомление_initialized_202_без_тела(env, store):
    store.save_settings({"platform_key": "test-key-123"})
    code, raw = _post(env, "/mcp", {"jsonrpc": "2.0",
                                    "method": "notifications/initialized"})
    assert code == 202 and raw == b"", (code, raw[:80])


def test_tools_list_только_auto_и_с_плагином(env, store):
    store.save_settings({"platform_key": "test-key-123"})
    pdir = Path(env.services["plugins_dir"])
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "probe_tool.py").write_text(PLUGIN, encoding="utf-8")
    code, _ = _post(env, "/api/plugins", {}, key=None)
    assert code == 200, "пересканирование плагинов не прошло"

    code, body = _rpc_call(env, "tools/list", id_=2)
    assert code == 200, body
    tools = {t["name"]: t for t in body["result"]["tools"]}
    assert "read_file" in tools and "knowledge_search" in tools, tools.keys()
    assert "calculate" in tools
    leaked = CONFIRM & set(tools)
    assert not leaked, f"confirm-инструменты утекли в MCP: {sorted(leaked)}"
    assert not [n for n in tools if n.startswith("mcp_")], \
        "прокси чужих MCP-серверов не должны отдаваться наружу"
    assert "probe_tool" in tools, "auto-плагин не вошёл в список"
    assert tools["read_file"]["inputSchema"]["type"] == "object", \
        tools["read_file"]
    assert tools["probe_tool"]["inputSchema"]["type"] == "object"


def test_tools_call_до_диспетчера_и_аудита(env, store):
    store.save_settings({"platform_key": "test-key-123"})
    code, body = _rpc_call(env, "tools/call",
                           {"name": "calculate",
                            "arguments": {"expression": "2+2*20"}}, id_=3)
    assert code == 200, body
    res = body["result"]
    assert res["isError"] is False, res
    assert "42" in res["content"][0]["text"], res
    assert res["content"][0]["type"] == "text"
    audit = Path(env.services["artifacts"]).parent / "tools_audit.jsonl"
    assert '"cid": "mcp"' in audit.read_text(encoding="utf-8"), \
        "вызов через MCP не попал в журнал действий"


def test_неизвестные_инструмент_и_метод(env, store):
    store.save_settings({"platform_key": "test-key-123"})
    # confirm-инструмент в tools/list не входит, поэтому и вызов — как
    # вызов неизвестного имени: -32602, никакой команды не исполнено
    code, body = _rpc_call(env, "tools/call",
                           {"name": "run_command",
                            "arguments": {"command": "echo pwn"}}, id_=4)
    assert code == 200 and body["error"]["code"] == -32602, body
    code, body = _rpc_call(env, "совсем/не/метод", id_=5)
    assert body["error"]["code"] == -32601, body


def test_битое_тело_и_get_405(env, store):
    store.save_settings({"platform_key": "test-key-123"})
    code, raw = _post(env, "/mcp", "{это не json".encode("utf-8"))
    assert code == 400 and json.loads(raw)["error"]["code"] == -32700, (code, raw)
    req = urllib.request.Request(f"http://127.0.0.1:{env.port}/mcp")
    req.add_header("Authorization", "Bearer test-key-123")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    assert code == 405, code


def test_смоук_скрипт_проходит_против_живого_бэкенда(env, store):
    """
    mcp_smoke.py — то, чем владелец проверяет Raven «одной командой».
    Прогоняем его как настоящий subprocess (не импортом): путь и код
    выхода — часть контракта, сломанный скрипт должен падать в CI.
    """
    import os
    import subprocess
    import sys

    store.save_settings({"platform_key": "test-key-123"})
    script = Path(__file__).resolve().parents[1] / "tools" / "mcp_smoke.py"
    child_env = dict(os.environ, PYTHONIOENCODING="cp1252")
    r = subprocess.run(
        [sys.executable, str(script),
         "--url", f"http://127.0.0.1:{env.port}",
         "--key", "test-key-123"],
        capture_output=True, timeout=60, env=child_env)
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0, (r.returncode, out, r.stderr.decode("utf-8", "replace"))
    assert "MCP OK" in out, out
    assert "42" in out, "tools/call в смоуке не дошёл до калькулятора"


def test_смоук_из_layout_сборки_находит_настройки_и_dpapi(env, store, tmp_path):
    """_internal/tools + _internal/secretbox.py — самодостаточный smoke в exe."""
    import os
    import shutil
    import subprocess
    import sys

    import secretbox

    store.save_settings({"platform_key": "test-key-123"})
    src = Path(__file__).resolve().parents[1]
    bundle = tmp_path / "app"
    tools_dir = bundle / "_internal" / "tools"
    tools_dir.mkdir(parents=True)
    shutil.copy2(src / "tools" / "mcp_smoke.py", tools_dir / "mcp_smoke.py")
    shutil.copy2(src / "secretbox.py", bundle / "_internal" / "secretbox.py")
    (bundle / "data").mkdir()
    protected = secretbox.protect_value("test-key-123")
    (bundle / "data" / "settings.json").write_text(
        json.dumps({"platform_key": protected}), encoding="utf-8")

    r = subprocess.run(
        [sys.executable, str(tools_dir / "mcp_smoke.py"),
         "--url", f"http://127.0.0.1:{env.port}"],
        capture_output=True, timeout=60,
        env=dict(os.environ, PYTHONIOENCODING="cp1252"))
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0, (r.returncode, out, r.stderr.decode("utf-8", "replace"))
    assert "MCP OK" in out and "42" in out, out
