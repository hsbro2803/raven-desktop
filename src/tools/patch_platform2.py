# -*- coding: utf-8 -*-
"""Патч платформы 2: роуты /v1/*, авторизация, CORS, маскирование ключа."""
from pathlib import Path
import secrets

p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

# ── 1) импорт secrets и uuid ──
if "import secrets" not in s:
    s = s.replace("import re\n", "import re\nimport secrets\n", 1)
if "import uuid" not in s:
    s = s.replace("import urllib.parse\n", "import urllib.parse\nimport uuid\n", 1)

# ── 2) CORS в _sse_start и хелпер платформы в Handler ──
if "Access-Control-Allow-Origin" not in s:
    old = '''        def _sse_start(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()'''
    new = '''        def _sse_start(self, cors=False):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            if cors:
                self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

        def _platform_ok(self):
            key = (store.load_settings().get("platform_key") or "").strip()
            auth = self.headers.get("Authorization", "")
            return bool(key) and auth == f"Bearer {key}"'''
    assert old in s, "sse anchor"
    s = s.replace(old, new, 1)

# ── 3) do_OPTIONS ──
if "def do_OPTIONS" not in s:
    old = '''        # ---------- роутинг ----------
        def do_GET(self):'''
    new = '''        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Authorization, Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        # ---------- роутинг ----------
        def do_GET(self):'''
    assert old in s, "options anchor"
    s = s.replace(old, new, 1)

# ── 4) GET /v1/models + платформенный ключ в GET /api/settings ──
if '"/v1/models"' not in s:
    old = '''                if path == "/api/heartbeat":'''
    new = '''                if path == "/v1/models":
                    if not self._platform_ok():
                        return self._json({"error": {"message": "invalid api key",
                                                     "type": "auth_error"}}, 401)
                    s2 = store.load_settings()
                    models = [{"id": "raven-ir", "object": "model",
                               "owned_by": "raven"}]
                    if (s2.get("openrouter_key") or "").strip():
                        models.append({"id": s2.get("cloud_model") or "cloud",
                                       "object": "model", "owned_by": "openrouter"})
                    return self._json({"object": "list", "data": models},
                                      extra={"Access-Control-Allow-Origin": "*"})
                if path == "/api/heartbeat":'''
    assert old in s, "models anchor"
    s = s.replace(old, new, 1)

# маскирование platform_key в GET /api/settings
old = '''                    key = (s.get("openrouter_key") or "").strip()
                    s["openrouter_key"] = ("••••" + key[-4:]) if key else ""
                    s["has_cloud_key"] = bool(key)
                    return self._json({"settings": s})'''
new = '''                    key = (s.get("openrouter_key") or "").strip()
                    s["openrouter_key"] = ("••••" + key[-4:]) if key else ""
                    s["has_cloud_key"] = bool(key)
                    pkey = (s.get("platform_key") or "").strip()
                    s["platform_key"] = ("••••" + pkey[-4:]) if pkey else ""
                    return self._json({"settings": s})'''
assert old in s, "mask anchor"
s = s.replace(old, new, 1)

# ── 5) POST /v1/chat/completions ──
if '"/v1/chat/completions"' not in s:
    old = '''                if path == "/api/shutdown":'''
    new = '''                if path == "/v1/chat/completions":
                    return self.route_openai_chat()
                if path == "/api/shutdown":'''
    assert old in s, "v1 post anchor"
    s = s.replace(old, new, 1)

# ── 6) обработчик route_openai_chat ──
if "def route_openai_chat" not in s:
    old = '''        def route_status(self):'''
    new = '''        # ---------- платформа: OpenAI-совместимый API ----------
        def route_openai_chat(self):
            if not self._platform_ok():
                return self._json({"error": {"message": "invalid api key",
                                             "type": "auth_error"}}, 401,
                                  extra={"Access-Control-Allow-Origin": "*"})
            body = self._body()
            msgs = body.get("messages") or []
            if not msgs:
                return self._json({"error": {"message": "messages required",
                                             "type": "invalid_request_error"}}, 400)
            if llama.state != "ready":
                return self._json({"error": {"message":
                    f"мозг не готов ({llama.state}): {llama.detail}",
                    "type": "server_error"}}, 503)

            settings = store.load_settings()
            last_user = ""
            for m in reversed(msgs):
                if m.get("role") == "user":
                    c = m.get("content")
                    if isinstance(c, list):
                        c = " ".join(pp.get("text", "") for pp in c
                                     if isinstance(pp, dict))
                    last_user = c or ""
                    break
            sys_text = build_platform_prompt(settings, store, last_user, knowledge)
            clean = [{"role": m.get("role"), "content": m.get("content")}
                     for m in msgs if m.get("role") in ("user", "assistant", "system")]
            messages = [{"role": "system", "content": sys_text}] + clean

            omsg = {"id": "chatcmpl-raven-" + uuid.uuid4().hex[:8],
                    "created": int(time.time()),
                    "model": body.get("model") or "raven-ir"}
            stream = bool(body.get("stream"))
            cancel = threading.Event()
            ntok = 0
            if stream:
                self._sse_start(cors=True)

            def on_token(delta, kind):
                nonlocal ntok
                if kind != "content":
                    return
                ntok += 1
                if stream:
                    try:
                        chunk = dict(omsg)
                        chunk["object"] = "chat.completion.chunk"
                        chunk["choices"] = [{"index": 0,
                                             "delta": {"content": delta}}]
                        self._sse(chunk)
                    except Exception:
                        cancel.set()

            try:
                res = llama.chat_stream(
                    messages,
                    settings.get("temperature", 0.5),
                    settings.get("top_p", 0.95),
                    int(body.get("max_tokens") or settings.get("n_predict", 2048)),
                    settings.get("thinking", False),
                    on_token, cancel, tools=None)
            except Exception as e:
                if stream:
                    try:
                        self._sse({"error": {"message": str(e)}})
                        self.wfile.write(b"data: [DONE]\\n\\n")
                    except Exception:
                        pass
                    return
                return self._json({"error": {"message": str(e),
                                             "type": "server_error"}}, 500)

            text = res["content"]
            if stream:
                try:
                    chunk = dict(omsg)
                    chunk["object"] = "chat.completion.chunk"
                    chunk["choices"] = [{"index": 0, "delta": {},
                                         "finish_reason": "stop"}]
                    self._sse(chunk)
                    self.wfile.write(b"data: [DONE]\\n\\n")
                    self.wfile.flush()
                except Exception:
                    pass
                return
            return self._json({
                **omsg,
                "object": "chat.completion",
                "choices": [{"index": 0,
                             "message": {"role": "assistant", "content": text},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0,
                          "completion_tokens": ntok,
                          "total_tokens": ntok},
            }, extra={"Access-Control-Allow-Origin": "*"})

        def route_status(self):'''
    assert old in s, "route status anchor"
    s = s.replace(old, new, 1)

# ── 7) POST /api/settings: регенерация ключа + маска в ответе ──
if "regenerate_platform_key" not in s:
    old = '''            new = store.save_settings(body)'''
    new = '''            if body.get("regenerate_platform_key"):
                body = dict(body)
                body["platform_key"] = secrets.token_urlsafe(24)
            new = store.save_settings(body)'''
    assert old in s, "save anchor"
    s = s.replace(old, new, 1)
p.write_text(s, "utf-8")
print("PLATFORM_P2_OK")
