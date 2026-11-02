# -*- coding: utf-8 -*-
"""E2E волны 2: инструменты агента (в т.ч. одобрение), база знаний, роутер."""
import json
import time
import urllib.request

BASE = "http://127.0.0.1:8767"


def api(path, data=None, method=None, raw=False, headers=None, timeout=300):
    h = {"Content-Type": "application/json" if isinstance(data, dict)
         else "application/octet-stream"}
    h.update(headers or {})
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else data,
        headers=h,
        method=method or ("POST" if data is not None else "GET"),
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return body if raw else json.loads(body.decode("utf-8"))


def chat(cid, text):
    req = urllib.request.Request(
        BASE + "/api/chat",
        data=json.dumps({"conversation_id": cid, "content": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    tools, approvals, done, err = [], [], None, None
    with urllib.request.urlopen(req, timeout=600) as r:
        buf = b""
        while True:
            chunk = r.read1(1024)  # read1: отдаёт что есть, не ждёт 1024 байт
            if not chunk:
                break
            buf += chunk
            while b"\n\n" in buf:
                raw, buf = buf.split(b"\n\n", 1)
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                ev = json.loads(line[5:])
                t = ev["type"]
                if t == "tool":
                    tools.append(ev)
                elif t == "approval":
                    approvals.append(ev)
                    time.sleep(0.2)  # даём бэкенду встать в ожидание
                    api("/api/approve", {"id": ev["id"], "approved": True})
                elif t == "done":
                    done = ev
                elif t == "error":
                    err = ev["message"]
    return tools, approvals, done, err


print("0) Статус")
st = api("/api/status")
print("   модель:", st["model_state"], st["backend_kind"])

print("1) Калькулятор через инструмент (tool-calling)")
cid = api("/api/conversations", {})["conversation"]["id"]
tools, approvals, done_calc, err = chat(cid, "Посчитай 123456*7890 точно, калькулятором. Ответь только результатом.")
names = [(t["tool"], t["phase"]) for t in tools]
print("   инструменты:", names, "| err:", err)
if done_calc:
    print("   ответ:", (done_calc["message"] or {}).get("content", "")[:120])
    print(f"   раундов: {done_calc.get('rounds')}")
assert any(t["tool"] == "calculate" and t["phase"] == "call" for t in tools), "калькулятор не вызван"

print("2) Запись файла с одобрением (confirm)")
tools, approvals, done, err = chat(cid, "Создай файл raven_agent_test.txt с текстом 'агент работает'. Используй инструмент write_file. Путь: raven_agent_test.txt")
assert any(t["tool"] == "write_file" for t in tools), "write_file не вызван"
print("   одобрений:", len(approvals))
# файл должен появиться в разрешённом корне (профиль пользователя)
from pathlib import Path
p = Path.home() / "raven_agent_test.txt"
print("   файл создан:", p.exists())
if p.exists():
    print("   содержимое:", p.read_text("utf-8"))
    p.unlink()
assert p.exists() or approvals, "файл не создан и одобрений не было"

print("3) База знаний: загрузка → поиск")
doc_bytes = ("Инструкция Raven: любимый цвет владельца — бирюзовый. "
             "Код доступа к сараю: 4-8-15-16-23-42. ").encode("utf-8") * 5
up = api("/api/knowledge", doc_bytes, headers={"X-Filename": "test_znaniya.txt"})
print("   загружено:", up)
docs = api("/api/knowledge")
print("   всего документов:", docs["docs_count"], "| семантика:", docs["semantic"])
hits = api("/api/knowledge/search", {"query": "какой код доступа к сараю?"})
print("   поиск: hits =", len(hits["hits"]),
      "| топ:", (hits["hits"][0]["text"][:60] if hits["hits"] else "-"))
assert hits["hits"], "поиск по знаниям пуст"

print("4) Знания в ответе (knowledge_search инструментом)")
tools, approvals, done, err = chat(cid, "Какой код доступа к сараю? Проверь в базе знаний инструментом knowledge_search.")
assert any(t["tool"] == "knowledge_search" for t in tools), "knowledge_search не вызван"
ans = (done["message"] or {}).get("content", "") if done else ""
print("   ответ:", ans[:150])
assert "4-8-15-16-23-42" in ans, "код из базы знаний не попал в ответ"

print("5) Роутер: локальный режим без ключа")
s = api("/api/settings")["settings"]
print("   router_mode:", s["router_mode"], "| has_key:", s["has_cloud_key"])
# auto без ключа ведёт себя как локальный — валидное состояние
assert s["router_mode"] in ("local", "auto") and not s["has_cloud_key"]

print("6) Калькулятор ответ содержит верное число")
assert done_calc and "974067840" in (done_calc["message"] or {}).get("content", ""), \
    "123456*7890 = 974067840 не в ответе калькулятора"

print("E2E_W2_OK")
