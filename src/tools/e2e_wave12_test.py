# -*- coding: utf-8 -*-
"""E2E волны 12 «рутины»: диктофон (TTS→STT→саммари→память) и брифинг."""
import json
import time
import urllib.request

BASE = "http://127.0.0.1:8767"


def api(path, data=None, method=None, raw=False, headers=None, timeout=300):
    h = {"Content-Type": "application/json"} if isinstance(data, dict) else {}
    h.update(headers or {})
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else data,
        headers=h, method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return body if raw else json.loads(body.decode("utf-8"))


print("1) Диктофон: TTS озвучивает заметку → /api/voice_memo")
cid = api("/api/conversations", {})["conversation"]["id"]
tts = api("/api/tts", {"text": "Голосовая заметка. Завтра в три часа дня "
                              "встреча с Алексеем, обсудить новый проект."})
wav_url = tts.get("url") or ""
assert wav_url, f"TTS не дал файл: {tts}"
wav = api(wav_url, raw=True)
print("   wav:", len(wav) // 1024, "КБ")

mem_before = len(api("/api/memories")["memories"])
res = api("/api/voice_memo", wav, method="POST", raw=False,
          headers={"Content-Type": "application/octet-stream",
                   "X-Cid": cid}, timeout=600)
print("   услышано:", (res.get("text") or "")[:100])
print("   саммари:", (res.get("summary") or "")[:150])
print("   факты:", res.get("facts"))
assert (res.get("summary") or "").strip(), "пустое саммари"
assert "алекс" in (res.get("text") or "").lower() or \
       "алекс" in (res.get("summary") or "").lower(), \
       f"STT потерял суть: {res.get('text')}"

mem_after = len(api("/api/memories")["memories"])
print("   память:", mem_before, "→", mem_after)
assert mem_after > mem_before, "заметка не попала в память"

msgs = api(f"/api/conversations/{cid}")["messages"]
last_assist = [m for m in msgs if m["role"] == "assistant"]
assert last_assist and "📝" in last_assist[-1]["content"], \
    "заметка не сохранена в диалог"
print("   сообщение в диалоге: OK")

print("2) Брифинг: /api/briefing")
res = api("/api/briefing", {"cid": cid}, timeout=600)
text = res.get("text") or ""
print("   брифинг:", text[:180].replace("\n", " | "))
assert text.startswith("☀"), "нет заголовка брифинга"
# V15 пишет брифинг живым текстом (блоки могут перефразироваться)
assert len(text) > 80, "брифинг подозрительно короткий"
msgs = api(f"/api/conversations/{cid}")["messages"]
assert msgs and msgs[-1]["role"] == "assistant" and "Брифинг" in msgs[-1]["content"], \
    "брифинг не сохранён в диалог"
print("   сообщение в диалоге: OK")

print("3) Настройка города: briefing_city сохраняется")
api("/api/settings", {"settings": {"briefing_city": "Москва"}})
got = api("/api/settings")["settings"]["briefing_city"]
api("/api/settings", {"settings": {"briefing_city": ""}})
print("   город:", got)
assert got == "Москва"

print("E2E_W12_OK")
