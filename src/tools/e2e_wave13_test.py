# -*- coding: utf-8 -*-
"""E2E волны 13 «Piper»: синтез естественного голоса irina."""
import json
import time
import urllib.request
import wave

BASE = "http://127.0.0.1:8767"


def api(path, data=None, method=None, raw=False, timeout=300):
    h = {"Content-Type": "application/json"} if isinstance(data, dict) else {}
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else data,
        headers=h, method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return body if raw else json.loads(body.decode("utf-8"))


print("1) Движок piper: /api/tts с настройкой tts_engine=piper")
api("/api/settings", {"settings": {"tts_engine": "piper"}})
t0 = time.time()
tts = api("/api/tts", {"text": "Привет! Теперь я говорю голосом Ирины "
                              "из Пайпера — совсем не робот."}, timeout=300)
dt = time.time() - t0
url = tts.get("url") or ""
print("   движок:", tts.get("engine"), "| url:", url, f"| {dt:.1f}с")
assert tts.get("engine") == "piper", "озвучка ушла не в piper"
wav = api(url, raw=True)
print("   wav:", len(wav) // 1024, "КБ, сигнатура RIFF:", wav[:4] == b"RIFF")
assert wav[:4] == b"RIFF" and len(wav) > 20000

p = "app/data/tts_cache/" + url.split("/")[-1]
w = wave.open(p, "rb")
print("   формат:", w.getframerate(), "Гц,", round(w.getnframes() / w.getframerate(), 1), "сек")
assert w.getframerate() == 22050, "piper должен давать 22 кГц"

print("2) Кэш: повторный вызов быстрый")
t0 = time.time()
api("/api/tts", {"text": "Привет! Теперь я говорю голосом Ирины "
                         "из Пайпера — совсем не робот."})
print(f"   из кэша: {time.time()-t0:.2f}с")

print("3) Возврат на auto и sapi-фолбэк")
api("/api/settings", {"settings": {"tts_engine": "auto"}})
tts = api("/api/tts", {"text": "Проверка авто-режима."})
print("   движок auto выбрал:", tts.get("engine"))
assert tts.get("engine") in ("piper", "sapi")
api("/api/settings", {"settings": {"tts_engine": "sapi"}})
tts = api("/api/tts", {"text": "Проверка системного голоса."})
assert tts.get("engine") == "sapi"
api("/api/settings", {"settings": {"tts_engine": "auto"}})
print("   sapi-фолбэк: OK")

print("E2E_W13_OK")
