# -*- coding: utf-8 -*-
"""Патч волны 10 (бэкенд): персоны, статистика, поиск, приватный режим,
A/B, папки диалогов."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

# ── 1) ПЕРСОНЫ ──
if "PERSONAS" not in s:
    anchor = "def build_platform_prompt"
    add = '''PERSONAS = {
    "ir": "",
    "coder": "Отвечай как опытный senior-разработчик: код первым, краткие пояснения, "
             "указывай подводные камни и edge-кейсы.",
    "writer": "Отвечай как литературный редактор: живой язык, точные слова, "
              "избегай канцелярита и штампов.",
    "operator": "Отвечай как системный оператор: только команды, пути и "
                "последовательности действий. Максимум конкретики, минимум прозы.",
}


'''
    s = s.replace(anchor, add + anchor, 1)

# персона в системный промпт (основной)
if 'PERSONAS.get(settings.get("persona"' not in s:
    old = '''    lines.append("Обязательно: в самом конце КАЖДОГО ответа ставь ровно один тег "'''
    new = '''    persona = PERSONAS.get(settings.get("persona", "ir"), "")
    if persona:
        lines.append(persona)
    lines.append("Обязательно: в самом конце КАЖДОГО ответа ставь ровно один тег "'''
    assert old in s, "persona prompt anchor"
    s = s.replace(old, new, 1)

# персона в платформенный промпт
if 'PERSONAS.get(settings.get("persona", "ir"), "")' not in s.split("def route_openai_chat")[0].split("def build_platform_prompt")[1][:2000]:
    old2 = '''    parts.append(f"Текущая дата: {time.strftime('%d.%m.%Y')}.")
    return "\\n".join(parts)'''
    new2 = '''    persona = PERSONAS.get(settings.get("persona", "ir"), "")
    if persona:
        parts.append(persona)
    parts.append(f"Текущая дата: {time.strftime('%d.%m.%Y')}.")
    return "\\n".join(parts)'''
    if old2 in s:
        s = s.replace(old2, new2, 1)

# ── 2) статистика ──
if "def bump_stat" not in s:
    anchor = "def auto_thinking"
    add = '''def bump_stat(store, key, n=1):
    store.set_meta("stat_" + key, int(store.get_meta("stat_" + key, "0")) + n)


'''
    s = s.replace(anchor, add + anchor, 1)

# бамп в route_chat после done
if 'bump_stat(store, "requests")' not in s:
    old = '''            if client_gone.is_set() or self._client_gone_now():'''
    if old in s:
        pass
    # бампим после persist
    old2 = '''                msg = store.add_message(cid, "assistant", parsed.text, stopped=stopped)
                store.touch_conversation(cid)
                mood = parsed.mood'''
    new2 = '''                msg = store.add_message(cid, "assistant", parsed.text, stopped=stopped)
                store.touch_conversation(cid)
                mood = parsed.mood
                bump_stat(store, "requests")
                bump_stat(store, "tokens", ntok)'''
    assert old2 in s, "stat bump anchor"
    s = s.replace(old2, new2, 1)
    old3 = '''                            if name.startswith("mcp_"):
                                out = mcp.call(name, args)'''
    new3 = '''                            if name.startswith("mcp_"):
                                out = mcp.call(name, args)
                            bump_stat(store, "tools")'''
    assert old3 in s, "stat tools anchor"
    s = s.replace(old3, new3, 1)

# /api/stats
if 'path == "/api/stats"' not in s:
    old = '''                if path == "/api/profile":'''
    new = '''                if path == "/api/stats":
                    import time as _t
                    return self._json({
                        "requests": int(store.get_meta("stat_requests", "0")),
                        "tokens": int(store.get_meta("stat_tokens", "0")),
                        "tools": int(store.get_meta("stat_tools", "0")),
                        "uptime_s": int(_t.time() - START_TS),
                        "mcp_servers": len(mcp.clients),
                        "knowledge_docs": knowledge.doc_count()["docs"],
                        "memories": len(store.list_memories(200)),
                    })
                if path == "/api/profile":'''
    assert old in s, "stats route anchor"
    s = s.replace(old, new, 1)

# START_TS
if "START_TS" not in s:
    s = s.replace("APP_NAME = \"Raven\"", "APP_NAME = \"Raven\"\nSTART_TS = time.time()", 1)

# ── 3) поиск по сообщениям ──
if 'path == "/api/search"' not in s:
    old = '''                if path == "/api/stats":'''
    new = '''                if path == "/api/search":
                    q = urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get("q", [""])[0].strip()
                    if len(q) < 3:
                        return self._json({"results": []})
                    like = f"%{q}%"
                    with self._lock if False else threading.Lock():
                        pass
                    rows = store.search_messages(like, limit=25)
                    return self._json({"results": rows})
                if path == "/api/stats":'''
    assert old in s, "search route anchor"
    s = s.replace(old, new, 1)

# store.search_messages
p2 = Path(__file__).resolve().parents[1] / "db.py"
s2 = p2.read_text("utf-8")
if "def search_messages" not in s2:
    old4 = '''    def backup_to(self, dest_path):'''
    new4 = '''    def search_messages(self, like, limit=25):
        with self._lock:
            rows = self._conn.execute(
                "SELECT m.conversation_id, c.title, m.role, m.content "
                "FROM messages m JOIN conversations c ON c.id = m.conversation_id "
                "WHERE m.content LIKE ? ORDER BY m.created_at DESC LIMIT ?",
                (like, limit)).fetchall()
        return [{"conversation_id": r[0], "title": r[1], "role": r[2],
                 "snippet": r[3][:160]} for r in rows]

    def backup_to(self, dest_path):'''
    assert old4 in s2, "search db anchor"
    s2 = s2.replace(old4, new4, 1)
p2.write_text(s2, "utf-8")
print("SEARCH_OK")

# ── 4) приватный режим + папки + A/B в route_chat ──
# приватный: body.private -> не persist
if "private_turn" not in s:
    old = '''            if regenerate:'''
    new = '''            private_turn = bool(body.get("private")) or \\
                bool(settings.get("private_mode"))
            if regenerate:'''
    assert old in s, "private flag anchor"
    s = s.replace(old, new, 1)
    old2 = '''                user_msg = store.add_message(cid, "user", content)
                history = store.get_messages(cid)
                if len([m for m in history if m["role"] == "user"]) == 1:
                    title = content.replace("\\n", " ")[:48].strip() or "Новый диалог"
                    store.rename_conversation(cid, title)'''
    new2 = '''                if private_turn:
                    user_msg = {"id": "", "role": "user", "content": content,
                                "created_at": time.time()}
                    history = store.get_messages(cid) + [user_msg]
                else:
                    user_msg = store.add_message(cid, "user", content)
                    history = store.get_messages(cid)
                    if len([m for m in history if m["role"] == "user"]) == 1:
                        title = content.replace("\\n", " ")[:48].strip() or "Новый диалог"
                        store.rename_conversation(cid, title)'''
    assert old2 in s, "private user anchor"
    s = s.replace(old2, new2, 1)
    old3 = '''            if text.strip():
                parsed = parse_raven_reply(text)'''
    new3 = '''            if text.strip() and not private_turn:
                parsed = parse_raven_reply(text)'''
    assert old3 in s, "private persist anchor"
    s = s.replace(old3, new3, 1)
    old4 = '''            else:
                msg, art_urls, memories_added, mood = None, [], [], "calm"'''
    new4 = '''            elif private_turn:
                msg = {"id": "", "role": "assistant", "content": text,
                       "stopped": stopped}
                art_urls, memories_added, mood = [], [], "calm"
            else:
                msg, art_urls, memories_added, mood = None, [], [], "calm"'''
    assert old4 in s, "private else anchor"
    s = s.replace(old4, new4, 1)

# приватный: авто-память не трогаем (уже под if not stopped; добавим and not private_turn)
if "and not stopped):" in s and "private_turn" in s:
    s = s.replace('''                if settings.get("auto_memory", True) and not stopped:''',
                  '''                if settings.get("auto_memory", True) and not stopped and not private_turn:''', 1)

# ── 5) папки ──
if "set_conv_folder" not in s2:
    old5 = '''    def mark_titled(self, cid):'''
    new5 = '''    def set_conv_folder(self, cid, folder):
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET folder=? WHERE id=?", (folder, cid))
            self._conn.commit()

    def mark_titled(self, cid):'''
    assert old5 in s2, "folder db anchor"
    s2 = s2.replace(old5, new5, 1)
p2.write_text(s2, "utf-8")

if 'path.endswith("/folder")' not in s:
    old6 = '''                if path.startswith("/api/conversations/") and path.endswith("/truncate"):'''
    new6 = '''                if path.startswith("/api/conversations/") and path.endswith("/folder"):
                    cid_f = path.split("/")[3]
                    folder = self._body().get("folder") or "general"
                    store.set_conv_folder(cid_f, folder)
                    return self._json({"ok": True})
                if path.startswith("/api/conversations/") and path.endswith("/truncate"):'''
    assert old6 in s, "folder route anchor"
    s = s.replace(old6, new6, 1)
# list_conversations отдать folder
s3 = p.read_text("utf-8")
if '"folder"' not in s3.split("def list_conversations")[1][:800]:
    old7 = '''            rows = self._conn.execute(
                "SELECT c.id, c.title, c.updated_at, COUNT(m.id) "
                "FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id "
                "GROUP BY c.id ORDER BY c.updated_at DESC"
            ).fetchall()
        return [
            {"id": r[0], "title": r[1], "updated_at": r[2], "message_count": r[3]}
            for r in rows
        ]'''
    new7 = '''            rows = self._conn.execute(
                "SELECT c.id, c.title, c.updated_at, COUNT(m.id), "
                "COALESCE(c.folder, 'general') "
                "FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id "
                "GROUP BY c.id ORDER BY c.updated_at DESC"
            ).fetchall()
        return [
            {"id": r[0], "title": r[1], "updated_at": r[2], "message_count": r[3],
             "folder": r[4] if len(r) > 4 else "general"}
            for r in rows
        ]'''
    p3 = Path(__file__).resolve().parents[1] / "db.py"
    s3 = p3.read_text("utf-8")
    assert old7 in s3, "list conv anchor"
    s3 = s3.replace(old7, new7, 1)
    p3.write_text(s3, "utf-8")

p.write_text(s, "utf-8")
print("W10_BACKEND_P1_OK")
