# -*- coding: utf-8 -*-
"""Патч backend.py (волна 4): URL/ZIP-знания, фидбэк, профиль, ветвление,
напоминания, capture, health, источники, авто-глубина."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

# ── 1) импорт nettext ──
if "import nettext" not in s:
    s = s.replace("import raven_protocol\nimport speech as speech_mod",
                  "import nettext\nimport raven_protocol\nimport speech as speech_mod")

# ── 2) rank_of + data_dir_cap ──
if "def rank_of" not in s:
    anchor = "def build_system_prompt"
    add = '''RANKS = [(110, "ЕДИНЕНИЕ"), (60, "СИМБИОЗ"), (30, "ДОВЕРИЕ"),
         (12, "ПРИСМОТР"), (0, "ЗНАКОМСТВО")]


def rank_of(xp: int) -> str:
    for need, name in RANKS:
        if xp >= need:
            return name
    return "ЗНАКОМСТВО"


'''
    s = s.replace(anchor, add + anchor, 1)

# ── 3) стиль + уроки в системном промпте ──
if "Уроки от владельца" not in s:
    old = '''    parts = [artifact_protocol(), settings.get("system_prompt", "")]
    lines = []'''
    new = '''    parts = [artifact_protocol(), settings.get("system_prompt", "")]
    try:
        verb = float(store.get_meta("style_verb", "0"))
        warm = float(store.get_meta("style_warm", "0"))
        style = []
        if verb <= -0.2:
            style.append("Отвечай кратко и по существу")
        elif verb >= 0.2:
            style.append("Отвечай развёрнуто и подробно")
        if warm >= 0.2:
            style.append("держи тёплый дружелюбный тон")
        elif warm <= -0.2:
            style.append("держи сухой деловой тон")
        if style:
            parts.append("Стиль общения (выучен из ваших оценок): "
                         + "; ".join(style) + ".")
        lessons = store.list_memories(kind="lesson", limit=5)
        if lessons:
            parts.append("Уроки от владельца (обязательно следуй им):" + chr(10)
                         + chr(10).join("- " + l["content"] for l in lessons))
    except Exception:
        pass
    lines = []'''
    assert old in s, "sysprompt anchor"
    s = s.replace(old, new, 1)

# ── 4) ZIP в upload ──
if "архив " not in s or "=== архив" not in s:
    old = '''                if ext == "pdf":
                    from io import BytesIO
                    from pypdf import PdfReader
                    reader = PdfReader(BytesIO(raw))
                    text = "\\n\\n".join((p.extract_text() or "") for p in reader.pages)'''
    new = '''                if ext == "pdf":
                    from io import BytesIO
                    from pypdf import PdfReader
                    reader = PdfReader(BytesIO(raw))
                    text = chr(10).join((pg.extract_text() or "") for pg in reader.pages)
                elif ext == "zip":
                    import io as _io
                    import zipfile
                    parts = []
                    with zipfile.ZipFile(_io.BytesIO(raw)) as z:
                        for info in z.infolist()[:60]:
                            if info.is_dir() or info.filename.startswith("__MACOSX") \\
                                    or "/." in info.filename:
                                continue
                            base = info.filename.rsplit("/", 1)[-1]
                            if "." not in base or info.file_size > 1_500_000:
                                continue
                            if base.rsplit(".", 1)[-1].lower() not in (
                                    "txt", "md", "json", "csv", "py", "js", "ts", "html",
                                    "css", "log", "xml", "yaml", "yml", "ini", "cfg"):
                                continue
                            data = z.read(info).decode("utf-8", "replace")
                            parts.append("=== архив " + name + " :: " + info.filename
                                         + " ===" + chr(10) + data)
                    text = (chr(10) + chr(10)).join(parts[:40])'''
    assert old in s, "zip anchor"
    s = s.replace(old, new, 1)

# ── 5) новые роуты до /api/tts ──
if '"/api/knowledge/url"' not in s:
    old = '''                if path == "/api/knowledge":
                    return self.route_knowledge_upload()'''
    new = '''                if path == "/api/knowledge":
                    return self.route_knowledge_upload()
                if path == "/api/knowledge/url":
                    body = self._body()
                    url = (body.get("url") or "").strip()
                    if not url:
                        return self._json({"error": "нет ссылки"}, 400)
                    res = nettext.fetch_url_text(url)
                    if "error" in res:
                        return self._json({"error": res["error"]}, 400)
                    name_u = (res.get("title") or url)[:80]
                    return self._json({"document": knowledge.add_document(
                        name_u, res.get("text", ""))})
                if path == "/api/feedback":
                    body = self._body()
                    vote = 1 if body.get("vote") == 1 else -1
                    store.add_feedback(str(body.get("message_id") or ""),
                                       str(body.get("conversation_id") or ""), vote)
                    answer_len = int(body.get("answer_length") or 0)
                    verb = float(store.get_meta("style_verb", "0"))
                    warm = float(store.get_meta("style_warm", "0"))
                    if vote == -1:
                        verb += -0.12 if answer_len > 600 else 0.12
                    else:
                        warm = min(1.0, warm + 0.05)
                    verb = max(-1.0, min(1.0, verb))
                    store.set_meta("style_verb", round(verb, 2))
                    store.set_meta("style_warm", round(warm, 2))
                    lesson = ""
                    if vote == -1 and llama.state == "ready":
                        try:
                            lesson = llama.chat_once([
                                {"role": "system", "content":
                                    "Владелец недоволен ответом ассистента. Сформулируй "
                                    "ОДИН короткий урок для ассистента (до 20 слов, от "
                                    "первого лица: 'Отвечать...', 'Не...'). Без пояснений."},
                                {"role": "user", "content":
                                    "Длина ответа: " + str(answer_len) + " символов. Ответ: "
                                    + (body.get("answer_text") or "")[:500]},
                            ], max_tokens=60, temperature=0.3).strip()
                        except Exception:
                            lesson = ""
                    if lesson and len(lesson) > 5 and not store.find_memory_by_text(lesson):
                        store.add_memory(lesson, source="model", kind="lesson", conf=0.55)
                    xp = int(store.get_meta("xp", "0")) + 2
                    store.set_meta("xp", xp)
                    return self._json({"ok": True, "lesson": lesson, "xp": xp,
                                       "rank": rank_of(xp)})
                if path == "/api/capture":
                    body = self._body()
                    text = (body.get("text") or "").strip()
                    if not text:
                        return self._json({"error": "пусто"}, 400)
                    cap = artifacts_root.parent / "capture.md"
                    with cap.open("a", encoding="utf-8") as f:
                        f.write(chr(10) + "## " + time.strftime("%Y-%m-%d %H:%M")
                                + chr(10) + text + chr(10))
                    return self._json({"ok": True})
                if path == "/api/reminders":
                    body = self._body()
                    text = (body.get("text") or "").strip()
                    if not text:
                        return self._json({"error": "пусто"}, 400)
                    return self._json({"reminder": store.reminders_add(
                        text, body.get("at"), body.get("every") or "")})
                if path == "/api/notifications":
                    since = float(urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get("since", ["0"])[0])
                    for r in store.reminders_due():
                        store.reminders_mark_fired(
                            r["id"],
                            next_at=time.time() + 86400 if r["every"] == "daily" else None)
                        state["notifications"].append(
                            {"id": "n" + str(time.time()), "title": "Напоминание",
                             "text": r["text"], "ts": time.time()})
                    return self._json({"notifications": [
                        n for n in state["notifications"] if n["ts"] > since]})
                if path == "/api/profile":
                    xp = int(store.get_meta("xp", "0"))
                    return self._json({"xp": xp, "rank": rank_of(xp),
                                       "style_verb": float(store.get_meta("style_verb", "0")),
                                       "style_warm": float(store.get_meta("style_warm", "0")),
                                       "feedback": store.feedback_stats(),
                                       "memories": len(store.list_memories(200))})'''
    assert old in s, "routes anchor"
    s = s.replace(old, new, 1)

# ── 6) fork/truncate маршруты в do_POST (по суффиксам пути) ──
if "def route_fork" not in s:
    old = '''        def route_status(self):'''
    new = '''        def route_truncate(self, cid, after_id):
            msgs = store.get_messages(cid)
            target = next((m for m in msgs if m["id"] == after_id), None)
            if not target:
                return self._json({"error": "сообщение не найдено"}, 404)
            store.delete_messages_after(cid, target["created_at"] - 0.001)
            return self._json({"ok": True})

        def route_fork(self, cid, message_id):
            msgs = store.get_messages(cid)
            target = next((m for m in msgs if m["id"] == message_id), None)
            if not target:
                return self._json({"error": "сообщение не найдено"}, 404)
            title = next((c["title"] for c in store.list_conversations()
                          if c["id"] == cid), "Диалог")
            conv = store.create_conversation("⑂ " + title[:40])
            for m in store.get_messages(cid):
                if m["created_at"] > target["created_at"] + 0.0001:
                    break
                store.add_message(conv["id"], m["role"], m["content"],
                                  stopped=m["stopped"])
            return self._json({"conversation": conv})

        def route_status(self):'''
    assert old in s, "route_status anchor"
    s = s.replace(old, new, 1)

# ── 7) DELETE-маршруты для fork/truncate (там POST, но путь с суффиксом — ok)
# ── 8) do_POST: разрешить fork/truncate до существующих разговорных роутов
s = s.replace('''                if path.startswith("/api/conversations"):
                    conv = store.create_conversation(self._body().get("title") or "Новый диалог")
                    return self._json({"conversation": conv})''',
'''                if path.startswith("/api/conversations/") and path.endswith("/fork"):
                    cid_f = path.split("/")[3]
                    return self.route_fork(cid_f, self._body().get("message_id"))
                if path.startswith("/api/conversations/") and path.endswith("/truncate"):
                    cid_f = path.split("/")[3]
                    return self.route_truncate(cid_f, self._body().get("after_id"))
                if path.startswith("/api/conversations"):
                    conv = store.create_conversation(self._body().get("title") or "Новый диалог")
                    return self._json({"conversation": conv})''')

# ── 9) авто-глубина thinking ──
if "def auto_thinking" not in s:
    anchor = "def auto_extract_memory"
    add = '''AUTO_ON = ("код", "скрипт", "баг", "ошибк", "функци", "api", "sql", "regex",
           "python", "напиши", "напиши", "реализуй", "отлад", "исправ")
AUTO_ANALYZE = ("проанализир", "сравни", "почему", "объясни", "стратег",
                "архитектур", "разбери", "подробно")


def auto_thinking(text: str):
    """Эвристика авто-глубины: True/False/None (None — дефолт настроек)."""
    t = (text or "").lower()
    if any(k in t for k in AUTO_ON):
        return True
    if any(k in t for k in AUTO_ANALYZE):
        return True
    if len(text) < 60 and t.rstrip().endswith(("?", "!", ".")):
        return False
    return None


'''
    s = s.replace(anchor, add + anchor, 1)

# ── 10) thinking="auto" в route_chat + источники + XP за обмен ──
if 'eff_think' not in s:
    old = '''            settings = store.load_settings()
            history = store.get_messages(cid)'''
    new = '''            settings = store.load_settings()
            # авто-глубина мышления
            think_cfg = settings.get("thinking", False)
            if think_cfg == "auto":
                settings = dict(settings)
                probe = content or (history[-1]["content"] if history else "")
                settings["thinking"] = auto_thinking(probe)
                if settings["thinking"] is None:
                    settings["thinking"] = False
            history = store.get_messages(cid)'''
    assert old in s, "settings anchor"
    s = s.replace(old, new, 1)

# источники в done
if '"knowledge_used"' in s and '"sources"' not in s:
    s = s.replace('''            knowledge_used = 0
            if settings.get("knowledge_inject", True) and content and knowledge is not None:
                try:
                    hits = knowledge.search(content, top_k=3)
                    if hits:
                        knowledge_used = len(hits)''',
'''            knowledge_used = 0
            knowledge_sources = []
            if settings.get("knowledge_inject", True) and content and knowledge is not None:
                try:
                    hits = knowledge.search(content, top_k=3)
                    if hits:
                        knowledge_used = len(hits)
                        knowledge_sources = [{"doc": h["doc"], "score": h["score"]}
                                             for h in hits]''')
    s = s.replace('''                "brain": brain,
                "cloud_model": cloud_model or "",
                "knowledge_used": knowledge_used,''',
'''                "brain": brain,
                "cloud_model": cloud_model or "",
                "knowledge_used": knowledge_used,
                "sources": knowledge_sources,''')

# XP за обмен
if 'xp = int(store.get_meta("xp", "0")) + 1' not in s:
    old = '''                msg = store.add_message(cid, "assistant", parsed.text, stopped=stopped)
                store.touch_conversation(cid)
                mood = parsed.mood'''
    new = '''                msg = store.add_message(cid, "assistant", parsed.text, stopped=stopped)
                store.touch_conversation(cid)
                mood = parsed.mood
                xp = int(store.get_meta("xp", "0")) + 1
                store.set_meta("xp", xp)'''
    assert old in s, "xp anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("BACKEND_W4_PATCHED")
