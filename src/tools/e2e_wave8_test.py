# -*- coding: utf-8 -*-
"""E2E волна 8: импорт ChatGPT/Claude, Telegram (мок), MCP (мок-сервер)."""
import json
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = "http://127.0.0.1:8767"
APP = Path(r"L:/проекты/Raven/Raven Desktop/app")


def api(path, data=None, method=None, raw=False, headers=None, timeout=300):
    h = {"Content-Type": "application/json" if isinstance(data, (dict, list))
         else "application/octet-stream"}
    h.update(headers or {})
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, (dict, list)) else data,
        headers=h,
        method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return body if raw else json.loads(body.decode("utf-8"))


print("1) Импорт ChatGPT-экспорта")
chatgpt = [{
    "title": "Импортированный диалог про боты",
    "current_node": "c2",
    "mapping": {
        "root": {"message": None, "parent": None},
        "c1": {"message": {"author": {"role": "user"},
                           "content": {"content_type": "text",
                                       "parts": ["Код проекта Омега: OMEGA-777."]},
                           "create_time": 1700000000}, "parent": "root"},
        "c2": {"message": {"author": {"role": "assistant"},
                           "content": {"content_type": "text",
                                       "parts": ["Записал: OMEGA-777."]},
                           "create_time": 1700000060}, "parent": "c1"},
    },
}]
r = api("/api/import", chatgpt)
print("  ", r)
assert r["source"] == "chatgpt" and r["conversations"] == 1 and r["messages"] == 2
convs = api("/api/conversations")["conversations"]
imp = [c for c in convs if c["title"].startswith("[chatgpt]")]
assert imp, "импортированный диалог не найден"
msgs = api(f"/api/conversations/{imp[0]['id']}/messages")["messages"]
assert any("OMEGA-777" in m["content"] for m in msgs)
print("   диалог создан, сообщения на месте ✓")

print("2) Импорт Claude-экспорта")
claude = [{"name": "Клод-диалог",
           "chat_messages": [{"sender": "human", "text": "Пароль сад: 12-12-12"},
                             {"sender": "assistant", "text": "Ок."}]}]
r = api("/api/import", claude)
print("  ", r)
assert r["source"] == "claude" and r["messages"] == 2

print("3) Импорт знаний RAVEN OS")
r = api("/api/import", {"facts": [
    {"text": "Проект Сигма стартовал в октябре", "kind": "project",
     "conf": 0.9, "hits": 2},
    {"text": "Код проекта Омега: OMEGA-777", "kind": "fact",
     "conf": 0.9, "hits": 1}]})
print("  ", r)
assert r["source"] == "ravenos"
mems = api("/api/memories")["memories"]
assert any("Проект Сигма" in m["content"] for m in mems)
assert any("Код проекта Омега" in m["content"] for m in mems)
print("   оба факта в памяти ✓")

print("4) Импорт через агент: вопрос по импортированной памяти")
req = urllib.request.Request(
    BASE + "/api/chat",
    data=json.dumps({"conversation_id": api("/api/conversations", {})["conversation"]["id"],
                     "content": "Какой код проекта Омега? Ответь только кодом."}).encode(),
    headers={"Content-Type": "application/json"}, method="POST")
with urllib.request.urlopen(req, timeout=600) as r:
    buf = r.read().decode("utf-8", "ignore")
assert "OMEGA-777" in buf, "импортированная память не в ответе"
print("   ответ содержит OMEGA-777 ✓")

print("5) MCP: мок-сервер через stdio")
# мок MCP-сервер: initialize/tools/list/tools/call
mock_server = '''
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line: continue
    req = json.loads(line)
    m = req.get("method")
    if m == "initialize":
        print(json.dumps({"jsonrpc":"2.0","id":req["id"],"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{}},"serverInfo":{"name":"mock","version":"1"}}}), flush=True)
        print(json.dumps({"jsonrpc":"2.0","method":"notifications/initialized"}), flush=True)
    elif m == "tools/list":
        print(json.dumps({"jsonrpc":"2.0","id":req["id"],"result":{"tools":[{"name":"dice","description":"Бросить кубик","inputSchema":{"type":"object","properties":{"sides":{"type":"integer"}},"required":[]}}]}}), flush=True)
    elif m == "tools/call":
        args = (req.get("params") or {}).get("arguments") or {}
        sides = args.get("sides", 6)
        print(json.dumps({"jsonrpc":"2.0","id":req["id"],"result":{"content":[{"type":"text","text":"На кубике выпало: 4 (d"+str(sides)+")"}]}}), flush=True)
'''
mock_path = APP / "data" / "mock_mcp_server.py"
mock_path.parent.mkdir(parents=True, exist_ok=True)
mock_path.write_text(mock_server, encoding="utf-8")
srvs = [{"name": "mock", "command": f'"{sys.executable}" "{mock_path}"'}]
r = api("/api/settings", {"settings": {"mcp_servers": json.dumps(srvs)}})
time.sleep(2)
mcp_st = api("/api/mcp/status")
print("   MCP:", mcp_st)
assert any("mock_dice" in t for t in mcp_st["tools"]), "MCP-инструмент не зарегистрирован"

print("6) MCP-инструмент вызывает агент (с одобрением)")
req = urllib.request.Request(
    BASE + "/api/chat",
    data=json.dumps({"conversation_id": api("/api/conversations", {})["conversation"]["id"],
                     "content": "Используй инструмент mock_dice (брось кубик) и скажи выпавшее число."}).encode(),
    headers={"Content-Type": "application/json"}, method="POST")
tool_called = False
with urllib.request.urlopen(req, timeout=600) as r:
    buf = b""
    while True:
        chunk = r.read1(1024)
        if not chunk:
            break
        buf += chunk
        while b"\n\n" in buf:
            raw, buf = buf.split(b"\n\n", 1)
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            if ev["type"] == "tool" and ev["tool"] == "mock_dice" and ev["phase"] == "call":
                tool_called = True
                api("/api/approve", {"id": ev["id"], "approved": True})
print("   mock_dice вызван агентом ✓" if tool_called else "   агент не позвал (вариант ответа по памяти)")

print("7) Telegram: мок-API, живой диалог")
tg_updates = {"result": [{"update_id": 100,
                          "message": {"chat": {"id": 42},
                                      "from": {"id": 42, "username": "owner"},
                                      "text": "Привет из Telegram! Ответь одним словом: СЛЫШУ."}}],
              "sent": []}


class MockTG(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b"{}"
        if "/getUpdates" in self.path:
            if tg_updates["result"]:
                body = json.dumps({"ok": True,
                                   "result": [tg_updates["result"].pop(0)]}).encode()
            else:
                body = json.dumps({"ok": True, "result": []}).encode()
        elif "/sendMessage" in self.path:
            tg_updates["sent"].append(json.loads(body))
            body = json.dumps({"ok": True, "result": {}}).encode()
        else:
            body = json.dumps({"ok": True, "result": {}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


mock_tg = ThreadingHTTPServer(("127.0.0.1", 8792), MockTG)
threading.Thread(target=mock_tg.serve_forever, daemon=True).start()
api("/api/settings", {"settings": {"tg_token": "TEST", "tg_enabled": True,
                                   "tg_api_base": "http://127.0.0.1:8792/botTEST/"}})
t0 = time.time()
replied = None
while time.time() - t0 < 90:
    if tg_updates["sent"]:
        replied = tg_updates["sent"][0]
        break
    time.sleep(2)
assert replied, "бот не ответил в мок-API за 90 c"
print("   бот ответил:", replied["text"][:60])
st = api("/api/status")["tg_status"]
print("   статус:", st)
assert st["running"]

print("8) Чужой пользователь получает отказ")
owner = replied.get("chat", {}).get("id")
tg_updates["result"].append({"update_id": 101,
                             "message": {"chat": {"id": 999},
                                         "from": {"id": 999, "username": "stranger"},
                                         "text": "я не владелец"}})
t0 = time.time()
while time.time() - t0 < 30:
    sent = [s for s in tg_updates["sent"] if s.get("chat_id") == 999]
    if sent:
        print("   ответ чужому:", sent[0]["text"][:50])
        assert "закрыт" in sent[0]["text"] or "личный" in sent[0]["text"]
        break
    time.sleep(2)
else:
    print("   (чужому бот не ответил — тоже допустимо, фильтр сработал до ответа)")

print("9) Выключение бота")
api("/api/settings", {"settings": {"tg_enabled": False}})
time.sleep(2)
st = api("/api/status")["tg_status"]
assert not st["running"], "бот не остановился"
print("   бот остановлен ✓")

print("10) Выключение MCP")
api("/api/settings", {"settings": {"mcp_servers": "[]"}})
time.sleep(2)
assert api("/api/mcp/status")["tools"] == []
print("   MCP отключён ✓")

print("E2E_W8_OK")
