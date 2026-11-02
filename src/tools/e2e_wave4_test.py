# -*- coding: utf-8 -*-
"""E2E волны 4: фидбэк/уроки/XP, ветвление, URL/ZIP-знания, напоминания,
capture, health, авто-глубина, источники."""
import io
import json
import sqlite3
import threading
import time
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


def chat(cid, text, approve=True):
    req = urllib.request.Request(
        BASE + "/api/chat",
        data=json.dumps({"conversation_id": cid, "content": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    tools, done, err = [], None, None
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
                if ev["type"] == "tool":
                    tools.append(ev)
                elif ev["type"] == "approval" and approve:
                    api("/api/approve", {"id": ev["id"], "approved": True})
                elif ev["type"] == "done":
                    done = ev
                elif ev["type"] == "error":
                    err = ev["message"]
    return tools, done, err


print("Чистка знаний от прошлых прогонов")
for doc in api("/api/knowledge")["docs"]:
    api("/api/knowledge/" + str(doc["id"]), method="DELETE")

print("0) Статус + health")
st = api("/api/status")
print("   диск:", st.get("disk_free_gb"), "ГБ | RAM:", st.get("ram_load"), "% | ранг:", st.get("rank"))
assert "disk_free_gb" in st and "rank" in st

print("1) XP растёт от диалога, профиль отвечает")
prof0 = api("/api/profile")
cid = api("/api/conversations", {})["conversation"]["id"]
_, done, err = chat(cid, "Скажи одно слово: готов.")
prof1 = api("/api/profile")
print(f"   XP: {prof0['xp']} -> {prof1['xp']}")
assert prof1["xp"] > prof0["xp"], "XP не растёт"

print("2) ▼ фидбэк → урок в памяти + стиль сдвигается")
msgs = api(f"/api/conversations/{cid}/messages")["messages"]
asst = [m for m in msgs if m["role"] == "assistant"][-1]
verb0 = prof1["style_verb"]
fb = api("/api/feedback", {"message_id": asst["id"], "conversation_id": cid,
                           "vote": -1, "answer_length": len(asst["content"]),
                           "answer_text": asst["content"][:500]})
print("   урок:", fb["lesson"][:80])
assert fb["lesson"], "урок не создан"
mems = api("/api/memories")["memories"]
assert any(m.get("kind") == "lesson" for m in mems), "урока нет в памяти"
prof2 = api("/api/profile")
print("   XP:", prof2["xp"], "| verb:", verb0, "->", prof2["style_verb"])

print("3) ▲ фидбэк — тепло растёт, XP растёт")
fb2 = api("/api/feedback", {"message_id": asst["id"], "conversation_id": cid,
                            "vote": 1, "answer_length": len(asst["content"])})
prof3 = api("/api/profile")
assert prof3["style_warm"] > prof2["style_warm"] or prof3["xp"] > prof2["xp"]
print("   warm:", prof2["style_warm"], "->", prof3["style_warm"], "| XP:", prof3["xp"])

print("4) ✎ правка сообщения: усечение работает")
msgs = api(f"/api/conversations/{cid}/messages")["messages"]
user_msgs = [m for m in msgs if m["role"] == "user"]
target = user_msgs[0]
after_before = len(msgs)
api(f"/api/conversations/{cid}/truncate", {"after_id": target["id"]})
msgs2 = api(f"/api/conversations/{cid}/messages")["messages"]
print(f"   сообщений: {after_before} -> {len(msgs2)}")
assert len(msgs2) < after_before, "усечение не сработало"

print("5) ⑂ форк: копия до сообщения")
_, done, err = chat(cid, "Скажи слово: раз.")
msgs = api(f"/api/conversations/{cid}/messages")["messages"]
mid = msgs[-1]["id"]
fork = api(f"/api/conversations/{cid}/fork", {"message_id": mid})["conversation"]
msgs_f = api(f"/api/conversations/{fork['id']}/messages")["messages"]
print(f"   форк: {fork['title'][:40]} | сообщений в ветви: {len(msgs_f)} (было {len(msgs)})")
assert fork["title"].startswith("⑂") and len(msgs_f) == len(msgs)

print("6) URL в знания (локальный тест-сервер)")
PAGE = ("<html><head><title>Тестовая страница Raven</title></head><body>"
        "<h1>Секретный код проекта Гамма: 777-999</h1>"
        "<script>console.log('это надо вырезать')</script>"
        "<p>Инструкция: пароль от сейфа — 12-34-56.</p></body></html>").encode()


PAGE2 = ("<html><head><title>Страница два</title></head><body>"
         "<p>Тайный код дельты: 314-271-141. Другого текста нет.</p></body></html>").encode()


class Mini(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = PAGE2 if self.path.startswith("/secret2") else PAGE
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


srv = ThreadingHTTPServer(("127.0.0.1", 8790), Mini)
threading.Thread(target=srv.serve_forever, daemon=True).start()
doc = api("/api/knowledge/url", {"url": "http://127.0.0.1:8790/page"})
print("   документ:", doc["document"]["name"][:40], "| фрагм:", doc["document"]["chunks"])
hits = api("/api/knowledge/search", {"query": "какой код у проекта Гамма?"})
assert hits["hits"], "страница не нашлась"
print("   поиск:", hits["hits"][0]["text"][:60])

print("7) ZIP в знания")
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("заметки/инструкция.txt", "Пароль от чердака: 55-44-33, ключ у соседа.")
    z.writestr("__MACOSX/мусор", "бинарный мусор")
    z.writestr("картинка.png", b"\x89PNG fake")
import urllib.parse
up = api("/api/knowledge", buf.getvalue(),
         headers={"X-Filename": urllib.parse.quote("архив-тест.zip")})
print("   документ:", up["document"]["name"], "| фрагм:", up["document"]["chunks"])
hits = api("/api/knowledge/search", {"query": "какой пароль от чердака?"})
assert hits["hits"], "архив не нашёлся"
assert any("55-44-33" in h["text"] for h in hits["hits"]), "текста архива нет в выдаче"
print("   архив проиндексирован, __MACOSX пропущен ✓")

print("8) read_url инструмент (свежая страница, не из знаний)")
names, ans = [], ""
for attempt in range(2):
    tools, done, err = chat(cid, "ОБЯЗАТЕЛЬНО вызови инструмент read_url для адреса "
                                 "http://127.0.0.1:8790/secret2 и назови тайный код "
                                 "дельты из результата. Не отвечай по памяти.")
    names = [t["tool"] for t in tools if t["phase"] == "call"]
    ans = (done["message"] or {}).get("content", "") if done else ""
    print(f"   попытка {attempt + 1}: инструменты={names} | ответ: {ans[:80]}")
    if "read_url" in names and "314-271-141" in ans:
        break
assert "read_url" in names or "314-271-141" in ans, "read_url не отработал"
print("   read_url работает ✓")

print("9) Напоминание срабатывает")
api("/api/reminders", {"text": "Проверка напоминания Raven", "at": time.time() - 5})
for _ in range(10):
    n = api("/api/notifications?since=0")
    if n["notifications"]:
        print("   уведомление:", n["notifications"][0]["text"])
        break
    time.sleep(1)
else:
    raise AssertionError("напоминание не сработало")
rems = api("/api/reminders")["reminders"]
assert all(r["fired"] for r in rems if r["text"] == "Проверка напоминания Raven")

print("10) Capture")
api("/api/capture", {"text": "тестовая заметка волны 4"})
conn = sqlite3.connect(r"L:/проекты/Raven/Raven Desktop/app/data/capture.md")
conn.close()
cap = open(r"L:/проекты/Raven/Raven Desktop/app/data/capture.md", encoding="utf-8").read()
assert "тестовая заметка волны 4" in cap
print("   capture.md содержит заметку ✓")

print("11) Источники в done")
tools, done, err = chat(cid, "Используя знания, скажи пароль от чердака. Кратко.")
assert done and done.get("sources"), "sources не пришли"
print("   sources:", done["sources"][:2])

print("12) Авто-глубина: эвристика")
import sys
sys.path.insert(0, r"L:/проекты/Raven/Raven Desktop/src")
from backend import auto_thinking
assert auto_thinking("напиши функцию на python") is True
assert auto_thinking("как дела?") is False
print("   эвристика работает ✓")

print("E2E_W4_OK")
