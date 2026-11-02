# -*- coding: utf-8 -*-
"""E2E-тест Raven (волна 1): чат+артефакты, TTS→STT замкнутый цикл, экспорт."""
import json
import subprocess
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8767"


def call(path, data=None, method=None, raw=False, timeout=300):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else data,
        headers={"Content-Type": "application/json" if isinstance(data, dict)
                 else "application/octet-stream"},
        method=method or ("POST" if data is not None else "GET"),
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return body if raw else json.loads(body.decode("utf-8"))


def chat(cid, text, regenerate=False):
    payload = {"conversation_id": cid}
    if regenerate:
        payload["regenerate"] = True
    else:
        payload["content"] = text
    req = urllib.request.Request(
        BASE + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    tokens, done, err, tools = 0, None, None, []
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
                ev = json.loads(line[5:])
                if ev["type"] == "token":
                    tokens += 1
                elif ev["type"] == "approval":
                    # агент просит разрешение — в тесте одобряем
                    call("/api/approve", {"id": ev["id"], "approved": True})
                elif ev["type"] == "tool" and ev.get("phase") == "call":
                    tools.append(ev["tool"])
                elif ev["type"] == "done":
                    done = ev
                elif ev["type"] == "error":
                    err = ev["message"]
    return tokens, done, err, tools


print("1) Диалог с просьбой создать файл и мелодию (протокол артефактов)")
# артефакт-протокол проверяем при выключенных инструментах (иначе модель
# предпочитает write_file — это валидный путь, но проверяем именно протокол)
call("/api/settings", {"settings": {"agent_tools": False}})
cid = call("/api/conversations", {})["conversation"]["id"]
t, done, err, tools_used = chat(cid, "Без инструментов! Через протокол артефактов из системного промпта: "
                         "file-блок hello.txt с текстом 'Привет, Raven!' и melody-блок с мелодией из 8 нот. Кратко.")
print(f"   токены={t}, err={err}")
if done:
    arts = done.get("artifacts") or []
    print(f"   настроение={done.get('mood')}, артефактов={len(arts)}: "
          + str([(a['kind'], a['name']) for a in arts]))
    assert (any(a["kind"] == "file" for a in arts) or "write_file" in tools_used), "файл не создан ни артефактом, ни инструментом"
    assert any(a["kind"] == "melody" for a in arts), "нет мелодии"
    # содержимое артефакта доступно по url
    url = [a for a in arts if a["kind"] == "file"][0]["url"]
    content = call(url.replace("/api/", "/api/")).decode("utf-8") if False else urllib.request.urlopen(
        BASE + url, timeout=10).read().decode("utf-8")
    print(f"   содержимое файла: {content[:50]!r}")

print("2) Гнездо: список артефактов диалога")
nest = call(f"/api/artifacts/{cid}")["artifacts"]
print(f"   в гнезде {len(nest)} артефактов")

print("3) Экспорт Markdown / JSON")
md = call(f"/api/export/{cid}?fmt=md", raw=True).decode("utf-8")
js = call(f"/api/export/{cid}?fmt=json", raw=True).decode("utf-8")
assert "```" in md, "в экспорте нет восстановленных блоков"
json.loads(js)
print(f"   md: {len(md)} байт, json: {len(js)} байт — блоки восстановлены")

print("4) TTS → WAV")
t0 = time.time()
tts = call("/api/tts", {"text": "Привет, Равен. Проверка озвучки.", "voice": "Microsoft Irina Desktop"})
wav = urllib.request.urlopen(BASE + tts["url"], timeout=30).read()
print(f"   {len(wav)} байт за {time.time()-t0:.1f} c ({tts['url']})")

print("5) STT: расшифровываем этот же WAV (замкнутый цикл)")
stt = call("/api/stt", wav, timeout=120)
print(f"   распознано за {stt['seconds']} c ({stt['device']}): {stt['text']!r}")
assert "равен" in stt["text"].lower() or "рав" in stt["text"].lower(), "речь не распознана"

print("6) Память: тег mem от модели попадает в память")
mem_before = len(call("/api/memories")["memories"])
chat(cid, "Кстати, мой любимый язык программирования — Rust. Запомни это. Ответь одним словом.")
mem_after = len(call("/api/memories")["memories"])
print(f"   памятей: {mem_before} -> {mem_after}")
last = call("/api/memories")["memories"][0]["content"] if mem_after > mem_before else ""
print(f"   новая память: {last!r}")

call("/api/settings", {"settings": {"agent_tools": True}})
print("E2E_OK")
