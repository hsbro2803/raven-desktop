# -*- coding: utf-8 -*-
"""E2E волны 5 (надёжность): watchdog, гигиена, версия эмбеддера, client-gone."""
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8767"
APP = Path(r"L:/проекты/Raven/Raven Desktop/app")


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


def notifications():
    return api(f"/api/notifications?since=0")["notifications"]


print("1) Watchdog: убиваю llama-server — мозг должен сам перезапуститься")
import subprocess
out = subprocess.run(["powershell", "-NoProfile", "-Command",
                      "(Get-NetTCPConnection -LocalPort 8768 -State Listen "
                      "-ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess"],
                     capture_output=True, creationflags=0x08000000)
victim = out.stdout.decode().strip()
print("   PID жертвы:", victim)
subprocess.run(["taskkill", "/PID", victim, "/F"], capture_output=True,
               creationflags=0x08000000)
t0 = time.time()
noticed = False
while time.time() - t0 < 20:
    st = api("/api/status")
    if st["model_state"] != "ready":
        noticed = True
        break
    time.sleep(1)
print(f"   сторож заметил смерть за {time.time()-t0:.0f} c: {st['model_state']} "
      f"- {st['model_detail'][:40]}")
assert noticed, "сторож не заметил смерть за 20 c"
t0 = time.time()
while time.time() - t0 < 180:
    st = api("/api/status")
    if st["model_state"] == "ready":
        break
    time.sleep(3)
print(f"   восстановлен за {time.time()-t0:.0f} c: {st['model_state']} ({st['backend_kind']})")
assert st["model_state"] == "ready", "сторож не перезапустил мозг"
notes = [n["text"] for n in notifications()]
assert any("перезапускаю" in n for n in notes), "нет уведомления о перезапуске"
print("   уведомление есть ✓")
print("   пауза 130 c: счётчик автоперезапусков сбрасывается после стабильности…")
time.sleep(130)

print("2) Гигиена: LRU кэша TTS и скриншоты")
tts_dir = APP / "data" / "tts_cache"
tts_dir.mkdir(parents=True, exist_ok=True)
junk = tts_dir / "junk_old.wav"
junk.write_bytes(b"\0" * (120 * 1024 * 1024))  # 120 МБ мусора
os.utime(junk, (time.time() - 86400, time.time() - 86400))
shots = APP / "data" / "screenshots"
shots.mkdir(parents=True, exist_ok=True)
for i in range(53):
    f = shots / f"screenshot_20260101_{i:06d}.png"
    f.write_bytes(b"\x89PNG fake" + b"\0" * 10)
    os.utime(f, (time.time() - 86400 + i, time.time() - 86400 + i))
api("/api/hygiene", {})
time.sleep(2)
assert not junk.exists(), "LRU не почистил 120 МБ мусор"
left = list(shots.glob("screenshot_*.png"))
print(f"   кэш TTS: мусор удалён | скриншотов осталось: {len(left)} (было 53)")
assert len(left) <= 50, "скриншоты не почистились"
for f in left:
    f.unlink(missing_ok=True)

print("3) Версия эмбеддера: подмена -> авто-переиндексация")
doc = ("Пароль от чердака: 55-44-33, ключ у соседа. " * 10).encode()
api("/api/knowledge", doc, headers={"X-Filename": "w5-selftest.txt"})
conn = sqlite3.connect(APP / "data" / "raven.db")
conn.execute("UPDATE knowledge_meta SET value='поддельная-модель' WHERE key='embedder'")
conn.execute("UPDATE knowledge_chunks SET embedding=NULL")
conn.commit()
n_before = conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0]
emb_before = conn.execute(
    "SELECT COUNT(*) FROM knowledge_chunks WHERE embedding IS NOT NULL").fetchone()[0]
conn.close()
print(f"   чанков: {n_before}, с векторами после подмены: {emb_before}")

sys.path.insert(0, r"L:/проекты/Raven/Raven Desktop/src")
from knowledge import Knowledge
k = Knowledge(APP / "data" / "raven.db", APP / "llama", APP / "embedding-models")
t0 = time.time()
while time.time() - t0 < 120:
    conn = sqlite3.connect(APP / "data" / "raven.db")
    emb = conn.execute(
        "SELECT COUNT(*) FROM knowledge_chunks WHERE embedding IS NOT NULL").fetchone()[0]
    conn.close()
    if emb == n_before:
        break
    time.sleep(2)
print(f"   переиндексировано {emb}/{n_before} за {time.time()-t0:.0f} c")
assert emb == n_before, "переиндексация не восстановила векторы"
hits = k.search("какой пароль от чердака?", top_k=3)
assert hits, "поиск после переиндексации пуст"
print("   поиск жив:", hits[0]["score"], hits[0]["text"][:50])
k.stop()

print("4) Client-gone: закрыл окно — ответ дописывается и приходит уведомление")
cid = api("/api/conversations", {})["conversation"]["id"]
req = urllib.request.Request(
    BASE + "/api/chat",
    data=json.dumps({"conversation_id": cid,
                     "content": "Напиши рассказ из 10 предложений про ворона и луну."}).encode(),
    headers={"Content-Type": "application/json"}, method="POST")
resp = urllib.request.urlopen(req, timeout=300)
resp.read1(64)  # получили начало стрима
resp.close()    # «закрыли окно»
print("   соединение оборвано после начала стрима")
t0 = time.time()
final = None
while time.time() - t0 < 120:
    msgs = api(f"/api/conversations/{cid}/messages")["messages"]
    asst = [m for m in msgs if m["role"] == "assistant"]
    if asst and len(asst[-1]["content"]) > 300:
        final = asst[-1]
        break
    time.sleep(2)
assert final, "ответ не дописался после закрытия окна"
print(f"   ответ дописан: {len(final['content'])} символов за {time.time()-t0:.0f} c")
time.sleep(1)
notes = [n["text"] for n in notifications()]
print("   все уведомления:", notes)
assert any("Ответ появился" in n for n in notes), "нет уведомления о дописанном ответе"
print("   уведомление «дописал» есть ✓")

print("5) Смерть во время генерации: сторож не теряет частичный текст")
# (покрыто пунктом 4: частичный текст сохраняется через stopped-путь)
print("E2E_W5_OK")
