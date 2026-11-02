# -*- coding: utf-8 -*-
"""Патч гигиены: ротация лога, LRU кэшей, колбэк сторожа, client-gone."""
from pathlib import Path
import re

# ── raven.py: ротация лога ──
p = Path(__file__).resolve().parents[1] / "raven.py"
s = p.read_text("utf-8")
if "RotatingFileHandler" not in s:
    s = s.replace("import logging\n", "import logging\nfrom logging.handlers import RotatingFileHandler\n", 1)
    old = 'handlers = [logging.FileHandler(data_dir / "raven.log", encoding="utf-8")]'
    new = ('handlers = [RotatingFileHandler(data_dir / "raven.log", maxBytes=2_000_000, '
           'backupCount=2, encoding="utf-8")]')
    assert old in s, "log anchor"
    s = s.replace(old, new, 1)
p.write_text(s, "utf-8")
print("LOG_ROTATE_OK")

# ── backend.py ──
p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

# 1) колбэк сторожа -> уведомления + hygiene-поток в serve()
if "llama.on_event" not in s:
    old = '''    handler = make_handler(ui_dir, store, llama, state, services)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    return httpd, knowledge, vision'''
    new = '''    def on_brain_event(text):
        state["notifications"].append(
            {"id": "b" + str(time.time()), "title": "Мозг", "text": text,
             "ts": time.time()})

    llama.on_event = on_brain_event

    def hygiene_loop():
        """Гигиена данных: LRU кэша TTS, чистка скриншотов — раз в час."""
        def clean_once():
            try:
                tts_dir = Path(data_dir) / "tts_cache"
                if tts_dir.exists():
                    files = sorted(tts_dir.glob("*.wav"), key=lambda f: f.stat().st_mtime,
                                   reverse=True)
                    total = 0
                    for f in files:
                        total += f.stat().st_size
                        if total > 100_000_000:
                            f.unlink(missing_ok=True)
                shots = Path(data_dir) / "screenshots"
                if shots.exists():
                    shots_f = sorted(shots.glob("screenshot_*.png"),
                                     key=lambda f: f.stat().st_mtime, reverse=True)
                    for f in shots_f[50:]:
                        f.unlink(missing_ok=True)
            except Exception:
                pass
        clean_once()
        while True:
            time.sleep(3600)
            clean_once()

    threading.Thread(target=hygiene_loop, daemon=True).start()

    handler = make_handler(ui_dir, store, llama, state, services)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    return httpd, knowledge, vision'''
    assert old in s, "serve anchor"
    s = s.replace(old, new, 1)

# 2) генерация переживает закрытие окна: не отменять, а помечать client_gone
if "client_gone" not in s:
    old = '''            def on_token(delta, kind):
                nonlocal ntok
                if kind == "content":
                    ntok += 1
                    chunks.append(delta)
                try:
                    self._sse({"type": "token" if kind == "content" else "reasoning",
                               "text": delta})
                except Exception:
                    cancel_event.set()'''
    new = '''            client_gone = threading.Event()

            def on_token(delta, kind):
                nonlocal ntok
                if kind == "content":
                    ntok += 1
                    chunks.append(delta)
                if client_gone.is_set():
                    return
                try:
                    self._sse({"type": "token" if kind == "content" else "reasoning",
                               "text": delta})
                except Exception:
                    # окно закрылось — ДОписываем в базу молча, не отменяем
                    client_gone.set()'''
    assert old in s, "on_token anchor"
    s = s.replace(old, new, 1)

# после done: уведомление, если клиент отключился
if "дописал в" not in s:
    old = '''            self._sse({
                "type": "done",
                "message": msg,
                "stopped": stopped,
                "tokens": ntok,
                "seconds": round(elapsed, 1),
                "tps": round(ntok / elapsed, 1),
                "mood": mood,
                "artifacts": art_urls,
                "memories_added": memories_added,
                "brain": brain,
                "cloud_model": cloud_model or "",
                "knowledge_used": knowledge_used,
                "sources": knowledge_sources,
                "rounds": _round + 1 if text.strip() else 0,
            })'''
    new = '''            self._sse({
                "type": "done",
                "message": msg,
                "stopped": stopped,
                "tokens": ntok,
                "seconds": round(elapsed, 1),
                "tps": round(ntok / elapsed, 1),
                "mood": mood,
                "artifacts": art_urls,
                "memories_added": memories_added,
                "brain": brain,
                "cloud_model": cloud_model or "",
                "knowledge_used": knowledge_used,
                "sources": knowledge_sources,
                "rounds": _round + 1 if text.strip() else 0,
            })
            if client_gone.is_set() and msg:
                conv_title = next((c["title"] for c in store.list_conversations()
                                   if c["id"] == cid), cid)
                state["notifications"].append({
                    "id": "g" + str(time.time()), "title": "I.R. дописал ответ",
                    "text": "Ответ появился в диалоге «" + conv_title + "»",
                    "ts": time.time()})'''
    assert old in s, "done anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("HYGIENE_OK")
