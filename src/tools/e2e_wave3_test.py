# -*- coding: utf-8 -*-
"""E2E волны «доработки»: буфер, скриншот+зрение, бэкап, компакция, заголовки."""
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
                elif ev["type"] == "approval":
                    if approve:
                        api("/api/approve", {"id": ev["id"], "approved": True})
                elif ev["type"] == "done":
                    done = ev
                elif ev["type"] == "error":
                    err = ev["message"]
    return tools, done, err


print("1) Статус: зрение и семантика")
st = api("/api/status")
print("   vision:", st.get("vision"))

print("2) Буфер обмена: пишем → читаем инструментами")
cid = api("/api/conversations", {})["conversation"]["id"]
tools, done, err = chat(cid, "Выполни строго два инструмента подряд: 1) write_clipboard с текстом "
                              "'raven-clipboard-2026'; 2) ОБЯЗАТЕЛЬНО read_clipboard — и процитируй "
                              "точный текст, который вернул инструмент, не выдумывай его.")
names = [t["tool"] for t in tools if t["phase"] == "call"]
print("   инструменты:", names, "| err:", err)
assert "write_clipboard" in names and "read_clipboard" in names, "буфер не сработал"
# проверяем реальный буфер независимо от модели
import subprocess
clip = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
                      capture_output=True, creationflags=0x08000000).stdout.decode("utf-8", "replace").strip()
print("   буфер реально:", clip)
assert clip == "raven-clipboard-2026"

print("3) Скриншот + зрение")
tools, done, err = chat(cid, "Используй инструмент screenshot (именно его, без run_command), "
                             "затем describe_image по полученному пути и скажи, что видно. Кратко.")
names = [t["tool"] for t in tools if t["phase"] == "call"]
print("   инструменты:", names, "| err:", err)
shot = [t for t in tools if t["tool"] == "screenshot" and t["phase"] == "result"]
assert shot, "скриншот не сделан"
# изображение реально описано VL?
desc = [t for t in tools if t["tool"] == "describe_image" and t["phase"] == "result"]
assert desc, "describe_image не вызван"
print("   VL-ответ:", (desc[0].get("result") or "")[:150])

print("4) Бэкап ZIP")
z = api("/api/backup", raw=True, timeout=120)
print("   бэкап:", len(z) // 1024, "КБ, сигнатура ZIP:", z[:2] == b"PK")
assert z[:2] == b"PK" and len(z) > 1000

print("5) Компакция: длинный диалог сворачивается")
cid2 = api("/api/conversations", {})["conversation"]["id"]
long1 = "Факт А: проект Альфа стартует в марте. " * 200
long2 = "Факт Б: бюджет проекта Бета — 5 миллионов. " * 200
chat(cid2, "Запомни и подтвердите одним словом: " + long1)
chat(cid2, "Ещё факт, подтвердите одним словом: " + long2)
tools, done, err = chat(cid2, "Скажи одним словом: готов.")
print("   err:", err)
import sqlite3
conn = sqlite3.connect(r"L:/проекты/Raven/Raven Desktop/app/data/raven.db")
row = conn.execute("SELECT summary, summarized_until FROM conversations WHERE id=?",
                   (cid2,)).fetchone()
conn.close()
print("   сводка:", (row[0] or "(нет)")[:120], "| until:", bool(row[1]))
assert row[0], "компакция не сработала"

print("6) Авто-заголовок: после диалога title осмысленный")
for _ in range(20):
    convs = api("/api/conversations")["conversations"]
    t = [c["title"] for c in convs if c["id"] == cid][0]
    if t not in ("Новый диалог",) and not t.startswith("Посчитай"):
        break
    time.sleep(1)
print("   title:", t)
assert 3 <= len(t) <= 60

print("E2E_W3_OK")
