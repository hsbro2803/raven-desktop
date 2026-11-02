# -*- coding: utf-8 -*-
"""Патч волны 8 (бэкенд): Telegram/MCP сервисы, /api/import, статусы."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

# ── 1) импорты ──
if "import importer" not in s:
    s = s.replace("import nettext\n", "import importer\nimport nettext\n")

# ── 2) сервисы TG/MCP в serve() + колбэк сообщения ──
if "class TGService" not in s:
    old = '''    cfg = store.load_settings()
    if not (cfg.get("platform_key") or "").strip():
        store.save_settings({"platform_key": secrets.token_urlsafe(24)})'''
    new = '''    cfg = store.load_settings()
    if not (cfg.get("platform_key") or "").strip():
        store.save_settings({"platform_key": secrets.token_urlsafe(24)})

    # ---- Telegram-бот (волна 8) ----
    import telegram as tg_mod

    class TGService:
        def __init__(self):
            self.bot = None

        def apply(self):
            cfg2 = store.load_settings()
            token = (cfg2.get("tg_token") or "").strip()
            enabled = bool(cfg2.get("tg_enabled")) and bool(token)
            if enabled and (self.bot is None or not self.bot.running):
                def on_message(chat_id, text):
                    return tg_reply(store, llama, knowledge, chat_id, text)
                self.bot = tg_mod.TelegramBot(
                    token, on_message,
                    api_base=(cfg2.get("tg_api_base") or "").strip(),
                    allowed_users=cfg2.get("tg_allowed_users", ""))
                self.bot.start()
            elif not enabled and self.bot:
                self.bot.stop()
                self.bot = None

        def stop(self):
            if self.bot:
                self.bot.stop()
                self.bot = None

        def status(self):
            return self.bot.status() if self.bot else {"running": False}

    tg_service = TGService()

    # ---- MCP-менеджер (волна 8) ----
    import mcp_client as mcp_mod
    mcp = mcp_mod.MCPManager()

    def apply_mcp():
        try:
            servers = json.loads(store.load_settings().get("mcp_servers", "[]") or "[]")
        except Exception:
            servers = []
        if isinstance(servers, list) and servers:
            res = mcp.apply_config(servers)
            on_brain_event(f"MCP: серверов {res['servers']}, инструментов {res['tools']}"
                           + (", ошибки: " + "; ".join(res["errors"]) if res["errors"] else ""))
        else:
            mcp.stop_all()'''
    assert old in s, "serve tg anchor"
    s = s.replace(old, new, 1)

# ── 3) tg_reply: ответ через мозг с платформенным промптом ──
if "def tg_reply" not in s:
    old = '''    def on_brain_event(text):'''
    new = '''    def tg_reply(store_, llama_, knowledge_, chat_id, text):
        """Ответ Telegram-сообщения через мозг (платформенный промпт)."""
        settings_ = store_.load_settings()
        conv_title = f"Telegram · {chat_id}"
        conv = next((c for c in store_.list_conversations()
                     if c["title"] == conv_title), None)
        if not conv:
            conv = store_.create_conversation(conv_title)
        store_.add_message(conv["id"], "user", text)
        history = store_.get_messages(conv["id"])
        budget = int(settings_.get("n_ctx", 8192)) * 2
        picked = []
        total = 0
        for m in reversed(history):
            total += len(m["content"])
            picked.append(m)
            if total > budget:
                break
        picked.reverse()
        sys_text = build_platform_prompt(settings_, store_, text, knowledge_)
        messages = [{"role": "system", "content": sys_text}]
        messages += [{"role": m["role"], "content": m["content"]} for m in picked
                     if m["role"] in ("user", "assistant")]
        if llama_.state != "ready":
            return "Мозг ещё просыпается — попробуй через минуту."
        try:
            res = llama_.chat_stream(
                messages, settings_.get("temperature", 0.5),
                settings_.get("top_p", 0.95),
                settings_.get("n_predict", 2048),
                settings_.get("thinking", False),
                lambda d, k: None, threading.Event(), tools=None)
            reply = res["content"]
        except Exception as e:
            reply = f"Ошибка мозга: {e}"
        if reply.strip():
            store_.add_message(conv["id"], "assistant", reply)
        return reply or "(пусто)"

    def on_brain_event(text):'''
    assert old in s, "tg_reply anchor"
    s = s.replace(old, new, 1)

# ── 4) serve: применить tg/mcp при старте + вернуть ссылки ──
if "hygiene_loop()" in s and "tg_service.apply()" not in s:
    old = '''    threading.Thread(target=hygiene_loop, daemon=True).start()'''
    new = '''    threading.Thread(target=hygiene_loop, daemon=True).start()
    tg_service.apply()
    apply_mcp()'''
    assert old in s, "apply anchor"
    s = s.replace(old, new, 1)
s = s.replace('''    return httpd, knowledge, vision''',
              '''    return httpd, knowledge, vision, tg_service, mcp''')

# ── 5) роуты статусов и импорта ──
if 'path == "/api/tg/status"' not in s:
    old = '''                if path == "/api/hygiene":'''
    new = '''                if path == "/api/tg/status":
                    return self._json(tg_service.status())
                if path == "/api/mcp/status":
                    return self._json({"servers": list(mcp.clients.keys()),
                                       "tools": sorted(mcp.tool_map.keys())})
                if path == "/api/import":
                    return self.route_import()
                if path == "/api/hygiene":'''
    assert old in s, "w8 routes anchor"
    s = s.replace(old, new, 1)

# ── 6) route_import ──
if "def route_import" not in s:
    old = '''        def route_truncate(self, cid, after_id):'''
    new = '''        def route_import(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 30_000_000:
                return self._json({"error": "нет файла или слишком большой"}, 400)
            raw = self.rfile.read(n)
            try:
                data = json.loads(raw.decode("utf-8", "replace"))
            except Exception as e:
                return self._json({"error": f"не JSON: {e}"}, 400)
            source, convs, facts = importer.parse_any(data)
            if source == "unknown":
                return self._json({"error": "формат не распознан (жду ChatGPT/Claude/RAVEN OS)"}, 400)
            if source == "ravenos":
                added = 0
                existing = {m["content"] for m in store.list_memories(200)}
                for f in facts:
                    if f["text"] not in existing:
                        store.add_memory(f["text"], source="import",
                                         kind=f.get("kind", "fact"), conf=f["conf"])
                        existing.add(f["text"])
                        added += 1
                return self._json({"source": source, "memories": added})
            n_conv, n_msg = importer.import_conversations(store, source, convs)
            return self._json({"source": source, "conversations": n_conv,
                               "messages": n_msg})

        def route_truncate(self, cid, after_id):'''
    assert old in s, "import anchor"
    s = s.replace(old, new, 1)

# ── 7) MCP-инструменты в агенте ──
if "mcp.get_tools_schema()" not in s:
    old = '''            tools = tools_def.TOOLS_SCHEMA if settings.get("agent_tools", True) else None'''
    new = '''            tools = None
            if settings.get("agent_tools", True):
                tools = list(tools_def.TOOLS_SCHEMA) + mcp.get_tools_schema()'''
    assert old in s, "tools merge anchor"
    s = s.replace(old, new, 1)

if "mcp.call(" not in s:
    old = '''                                out = tools_def.execute_tool(name, args, tool_ctx)'''
    new = '''                                if name.startswith("mcp_"):
                                    out = mcp.call(name, args)
                                else:
                                    out = tools_def.execute_tool(name, args, tool_ctx)'''
    assert old in s, "mcp exec anchor"
    s = s.replace(old, new, 1)

# ── 8) настройки: tg/mcp применяются при сохранении ──
if "tg_service.apply()" in s and "need_restart and llama.state" in s:
    old = '''            if need_restart and llama.state != "starting":'''
    new = '''            tg_service.apply()
            apply_mcp()
            if need_restart and llama.state != "starting":'''
    assert old in s, "save apply anchor"
    s = s.replace(old, new, 1)

# ── 9) статус: tg/mcp ──
if '"tg_status"' not in s:
    old = '''                "disk_free_gb": disk_free,'''
    new = '''                "disk_free_gb": disk_free,
                "tg_status": tg_service.status(),
                "mcp_tools": len(mcp.tool_map),'''
    assert old in s, "status tg anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("W8_BACKEND_OK")
