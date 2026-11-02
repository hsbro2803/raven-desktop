# -*- coding: utf-8 -*-
"""E2E волна 6: Raven как локальный OpenAI-совместимый API."""
import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8767"


def ui_api(path, data=None, method=None, headers=None, raw=False):
    h = {"Content-Type": "application/json" if isinstance(data, (dict, list))
         else "application/octet-stream"}
    h.update(headers or {})
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, (dict, list)) else data,
        headers=h,
        method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=300) as r:
        body = r.read()
        return body if raw else json.loads(body.decode("utf-8"))


def bearer():
    raw = json.load(open(r"L:/проекты/Raven/Raven Desktop/app/data/settings.json",
                         encoding="utf-8"))
    return (raw.get("platform_key") or "").strip()


def v1(path, data=None, key="", method=None, raw=False):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else None,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {key}"},
        method=method or ("POST" if data is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            body = r.read()
            hdrs = dict(r.headers)
            return (body if raw else json.loads(body.decode("utf-8"))), hdrs
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return json.loads(body.decode("utf-8")), {}
        except Exception:
            return {"raw": body.decode("utf-8", "ignore")}, {}


print("0) Мозг готов, ключ платформы есть")
st = ui_api("/api/status")
print("   мозг:", st["model_state"], st["backend_kind"])
KEY = bearer()
assert KEY, "ключ платформы не сгенерирован"
print("   ключ:", KEY[:6] + "…")

print("1) Авторизация: без ключа -> 401, с неверным -> 401")
r, _ = v1("/v1/models", key="")
assert r.get("error", {}).get("type") == "auth_error", r
r, _ = v1("/v1/models", key="wrong")
assert r.get("error", {}).get("type") == "auth_error", r
r, _ = v1("/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}]},
          key="wrong")
assert r.get("error", {}).get("type") == "auth_error", r
print("   чат без ключа тоже 401 ✓")
print("   401 отрабатывает ✓")

print("2) GET /v1/models с ключом")
r, _ = v1("/v1/models", key=KEY)
ids = [m["id"] for m in r["data"]]
print("   модели:", ids)
assert "raven-ir" in ids

print("3) Память подмешивается (не-стриминг)")
for m in ui_api("/api/memories")["memories"]:
    if "Феофан" in m["content"]:
        ui_api("/api/memories/" + m["id"], method="DELETE")
ui_api("/api/memories", {"content": "Имя владельца — Феофан Компостерский",
                         "kind": "fact"})
r, _ = v1("/v1/chat/completions", {
    "model": "raven-ir",
    "messages": [{"role": "user", "content": "Как меня зовут? Ответь только именем."}],
}, key=KEY)
text = r["choices"][0]["message"]["content"]
print("   ответ:", text[:80])
assert "Феофан" in text, "память не подмешалась"
assert r["object"] == "chat.completion"
print("   инъекция памяти ✓")

print("3b) Знания подмешиваются")
doc = ("Инструкция дежурного: код активации платформы Равен — 8-8-8-Альфа. " * 6).encode()
ui_api("/api/knowledge", doc, headers={"X-Filename": "platform-test.txt"})
r, _ = v1("/v1/chat/completions", {
    "model": "raven-ir",
    "messages": [{"role": "user",
                  "content": "Какой код активации платформы? Только код."}],
}, key=KEY)
text = r["choices"][0]["message"]["content"]
print("   ответ:", text[:80])
assert "8-8-8" in text or "Альфа" in text, "знания не подмешались"
print("   инъекция знаний ✓")

print("4) Стриминг: чанки OpenAI-формата + [DONE]")
req = urllib.request.Request(
    BASE + "/v1/chat/completions",
    data=json.dumps({"model": "raven-ir", "stream": True,
                     "messages": [{"role": "user",
                                   "content": "Посчитай 2+2 калькулятором мышления и ответь числом."}]}).encode(),
    headers={"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"},
    method="POST")
chunks, done_mark = 0, False
with urllib.request.urlopen(req, timeout=300) as r:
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
            payload = line[5:].strip()
            if payload == "[DONE]":
                done_mark = True
                continue
            obj = json.loads(payload)
            if obj.get("object") == "chat.completion.chunk":
                chunks += 1
print(f"   чанков: {chunks}, [DONE]: {done_mark}")
assert chunks > 0 and done_mark, "стриминг не в формате OpenAI"

print("5) CORS: OPTIONS без ключа -> 204 с Allow-Origin")
req = urllib.request.Request(BASE + "/v1/chat/completions", method="OPTIONS")
with urllib.request.urlopen(req, timeout=10) as r:
    hdrs = dict(r.headers)
    print("   статус:", r.status, "| ACAO:", hdrs.get("Access-Control-Allow-Origin"))
    assert r.status == 204 and hdrs.get("Access-Control-Allow-Origin") == "*"

print("6) Обрыв клиента не ломает следующую попытку")
req = urllib.request.Request(
    BASE + "/v1/chat/completions",
    data=json.dumps({"model": "raven-ir", "stream": True,
                     "messages": [{"role": "user",
                                   "content": "Расскажи длинную историю на 300 слов."}]}).encode(),
    headers={"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"},
    method="POST")
resp = urllib.request.urlopen(req, timeout=300)
resp.read1(64)
resp.close()
time.sleep(3)
r, _ = v1("/v1/chat/completions", {
    "messages": [{"role": "user", "content": "Скажи одно слово: жив."}]}, key=KEY)
print("   повторный запрос:", r["choices"][0]["message"]["content"][:60])
assert "жив" in r["choices"][0]["message"]["content"].lower()

print("E2E_W6_OK")
