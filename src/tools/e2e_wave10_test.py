# -*- coding: utf-8 -*-
"""E2E волна 10: персоны, статистика, поиск, приватный режим, A/B, папки."""
import json
import time
import urllib.request

BASE = "http://127.0.0.1:8767"


def api(path, data=None, method=None, timeout=300):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else None,
        headers={"Content-Type": "application/json"},
        method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def chat(cid, text, private=False):
    payload = {"conversation_id": cid, "content": text}
    if private:
        payload["private"] = True
    req = urllib.request.Request(
        BASE + "/api/chat", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    done, err = None, None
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
                if ev["type"] == "done":
                    done = ev
                elif ev["type"] == "error":
                    err = ev["message"]
    return done, err


print("1) Статистика растёт после диалога")
st0 = api("/api/stats")
cid = api("/api/conversations", {})["conversation"]["id"]
done, err = chat(cid, "Скажи одно слово: тест.")
st1 = api("/api/stats")
print(f"   запросы: {st0['requests']} -> {st1['requests']}")
assert st1["requests"] > st0["requests"], "статистика запросов не растёт"

print("2) Поиск по сообщениям")
import urllib.parse
res = api("/api/search?q=" + urllib.parse.quote("тест"))["results"]
print("   найдено:", len(res))
assert res, "поиск по чатам пуст"

print("3) Приватный режим: сообщение не сохраняется")
cid_p = api("/api/conversations", {})["conversation"]["id"]
done, err = chat(cid_p, "Приватная фраза Хомяк-777", private=True)
assert err is None, err
msgs = api(f"/api/conversations/{cid_p}/messages")["messages"]
leaked = any("Хомяк-777" in m["content"] for m in msgs)
print("   сообщений в диалоге:", len(msgs), "| утечка:", leaked)
assert not leaked, "приватное сообщение сохранилось!"

print("4) Персона применяется (в статусе нет ошибки)")
api("/api/settings", {"settings": {"persona": "coder"}})
done, err = chat(cid, "Привет")
assert err is None
api("/api/settings", {"settings": {"persona": "ir"}})
print("   персона coder применена без ошибок ✓")

print("5) Папки: диалог переезжает в проекты")
api(f"/api/conversations/{cid}/folder", {"folder": "projects"})
convs = api("/api/conversations")["conversations"]
folder = next((c.get("folder", "general") for c in convs if c["id"] == cid), "general")
print("   folder:", folder)
assert folder == "projects"

print("6) A/B: локальный ответ есть, облако недоступно — не падает")
ab = api("/api/ab", {"content": "Скажи одно слово: АБ-тест."})
print("   local:", ab["local"][:60])
assert ab["local"], "локальный A/B пуст"
print("   cloud:", (ab["cloud"] or "(нет ключа — пусто)")[:40])

print("E2E_W10_OK")
