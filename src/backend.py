# -*- coding: utf-8 -*-
"""HTTP-бэкенд Raven: раздаёт UI и REST/SSE API для окна приложения."""
import json
import sqlite3
import logging
import os
import shutil
import sys
import re
import secrets
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import importer
import mcp_server
import nettext
import plugins_mgr
import speech as speech_mod
import tasks
import tools_def
import vram as vram_mod
import webdav as webdav_mod
import cloud as cloud_mod
from raven_protocol import parse_raven_reply
from gen_slot import (MAX_QUEUE, PLATFORM_WAIT_S, SLOT_WAIT_S,
                      AUX_WAIT_S, gen_queue_info, gen_state_fill,  # noqa: F401
                      slot_acquire, slot_call, slot_cancel_queue,
                      slot_release)  # noqa: F401 — реэкспорт
from prompts import (_ctx_counter, build_platform_prompt,
                      build_system_prompt, rank_of, resolve_thinking,
                      auto_thinking)  # noqa: F401 — реэкспорт
from raven_utils import (_content_disposition, audit_tool,
                         auto_extract_memory, bump_stat,
                         collect_due_reminders, compose_briefing,
                         compose_day_summary, find_free_port,  # noqa: F401
                         generate_title_async, hygiene_clean, local_ips,
                         make_lesson, memory_consolidate,
                         memory_graph_data, windows_autostart)  # noqa: F401 — реэкспорт

APP_NAME = "Raven"
START_TS = time.time()
BRAIN_NAME = "I.R."

# print() в собранном Raven.exe (--windowed, без консоли) уходит в никуда:
# всё важное, что писал бэкенд, не попадало ни в raven.log, ни пользователю.
# Логгер настраивает raven.setup_logging() — общий файл с ротацией.
log = logging.getLogger("raven.backend")


MAX_RESTORE_BYTES = 2_000_000_000   # бэкап с артефактами весит сотни мегабайт


def build_backup_bytes(store, artifacts_root, state, plugins=None):
    """ZIP-бэкап (база + настройки + артефакты + журнал + плагины) — общий
    для маршрута /api/backup и расписания бэкапов в планировщике."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        tmp_db = artifacts_root.parent / "backup_tmp.db"
        store.backup_to(tmp_db)
        z.write(tmp_db, "raven.db")
        tmp_db.unlink(missing_ok=True)
        if store.settings_path.exists():
            z.write(store.settings_path, "settings.json")
        n_art = 0
        for p in artifacts_root.rglob("*"):
            if p.is_file():
                z.write(p, "artifacts/" + str(p.relative_to(artifacts_root)))
                n_art += 1
        n_plug = 0
        if plugins is not None:
            # плагины пользователь редактирует руками — терять их при
            # переносе на другую машину нельзя; layout плоский, как
            # ожидает plugins_mgr.scan (только *.py в корне папки)
            for p in plugins.dir.glob("*.py"):
                z.write(p, "plugins/" + p.name)
                n_plug += 1
        for extra in ("tools_audit.jsonl", "capture.md"):
            p = artifacts_root.parent / extra
            if p.is_file():
                z.write(p, extra)
        z.writestr("manifest.json", json.dumps({
            "app": APP_NAME,
            "version": state.get("version", "?"),
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "counts": store.counts(),
            "artifacts": n_art,
            "plugins": n_plug,
        }, ensure_ascii=False))
    return buf.getvalue()


def make_handler(ui_dir: Path, store, llama, state, services):
    """services: {"artifacts": Path, "tts": TTS, "stt": STT, "knowledge": Knowledge}"""
    ui_dir = Path(ui_dir)
    artifacts_root = Path(services["artifacts"])
    tts = services["tts"]
    piper_tts = services.get("piper")
    stt = services["stt"]
    knowledge = services["knowledge"]
    vision = services.get("vision")
    shots_dir = Path(services.get("shots_dir") or artifacts_root.parent / "screenshots")
    sd = services.get("sd")
    attachments_dir = Path(services.get("attachments") or
                           artifacts_root.parent / "attachments")
    asr_worker = services.get("asr")
    tg_service = services.get("tg")
    mcp = services.get("mcp")
    apply_mcp = services.get("apply_mcp")
    ocr = services.get("ocr")  # Windows.Media.Ocr: скан-PDF без текстового слоя
    # папка plugins/ лежит рядом с данными приложения, а не внутри src/:
    # её правит пользователь, и она должна переживать сборку exe и обновление
    plugins = services.get("plugins") or plugins_mgr.Plugins(
        Path(services.get("plugins_dir")
             or artifacts_root.parent.parent / "plugins"))
    plugins.scan()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        # Таймаут сокета: SSE-запись в МЁРТВВОГО клиента (закрыли окно,
        # обрыв сети) без него блокирует поток обработчика НАВЕЧНО —
        # генеративный слот зависает, все следующие чаты встают в очередь,
        # а процесс течёт. 30 с достаточно: мёртвый клиент отпускает поток
        # (генерация продолжается без SSE, ответ сохраняется), живой —
        # не успевает истечь между токенами.
        timeout = 30

        # ---------- утилиты ----------
        def _client_gone_now(self):
            """True, если клиент закрыл соединение (FIN/RST уже в сокете)."""
            try:
                import select
                r, _, _ = select.select([self.connection], [], [], 0)
                if r:
                    data = self.connection.recv(1, 0x40)  # MSG_PEEK
                    if data == b"":
                        return True
            except (ConnectionResetError, OSError):
                return True
            return False

        def log_message(self, fmt, *args):
            pass

        # ---------- привратник ----------
        # До этого do_OPTIONS отвечал Access-Control-Allow-Origin: * на ЛЮБОЙ
        # путь, поэтому preflight проходил у любой страницы, а все /api/* были
        # без аутентификации. Итог: страница в браузере могла сама одобрить
        # карточку «Разрешить выполнить команду» (POST /api/approve с id вида
        # call_0) и получить run_command/write_file от имени пользователя.
        # Браузер не умеет подделать Origin — проверяем его и принимаем только
        # наш же интерфейс (127.0.0.1/localhost на нашем порту) или его
        # отсутствие (не-браузерные клиенты: RavenWindow-сторож, raven.bat,
        # Telegram-модуль, тесты).
        def _is_own_origin(self):
            origin = (self.headers.get("Origin") or "").strip()
            if not origin or origin == "null":
                return origin == ""
            try:
                parsed = urllib.parse.urlparse(origin)
            except ValueError:
                return False
            if parsed.scheme not in ("http", "https"):
                return False
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            return (parsed.hostname in ("127.0.0.1", "localhost", "::1")
                    and port == self.server.server_address[1])

        def _is_own_host(self):
            """
            Host-заголовок должен указывать на наш же порт. Origin-проверка
            не спасает от GET без Origin (img/script со чужой страницы), а
            DNS-rebinding подсовывает чужой Host при честном отсутствии
            Origin. HTTP/1.1 требует Host всегда — его отсутствие само по
            себе подозрительно. В LAN-режиме своими считаются и адреса
            машины в локальной сети (телефон открывает http://<ip>:порт).
            """
            host = (self.headers.get("Host") or "").strip().lower()
            if not host:
                return False
            if host.startswith("["):  # IPv6-литерал [::1]:8767
                close = host.find("]")
                if close < 0:
                    return False
                hostname, _, port_s = host[1:close], "", host[close + 1:]
                port = int(port_s[1:]) if port_s.startswith(":") else 80
            else:
                hostname, _, port_s = host.partition(":")
                port = int(port_s) if port_s else 80
            if hostname in ("127.0.0.1", "localhost", "::1") \
                    and port == self.server.server_address[1]:
                return True
            lan_ips = state.get("lan_ips") or set()
            return bool(lan_ips) and hostname in lan_ips \
                and port == self.server.server_address[1]

        def _lan_key_ok(self):
            """
            Ключ доступа с чужих устройств: заголовок X-Raven-Key (fetch из
            UI) или ?key= в адресе (его умеют <audio>/<img> и закладка,
            которым заголовки не передать). Только адрес в сети — не пропуск:
            иначе Raven отвечал бы всей Wi-Fi.
            """
            s = store.load_settings()
            expected = (s.get("lan_key") or "").strip()
            if not s.get("lan_enabled") or not expected:
                return False
            got = (self.headers.get("X-Raven-Key") or "").strip()
            if not got:
                qs = urllib.parse.parse_qs(
                    urllib.parse.urlparse(self.path).query)
                got = (qs.get("key", [""])[0] or "").strip()
            import hmac as _hmac
            return bool(got) and _hmac.compare_digest(got, expected)

        def _api_gate(self, path):
            """True — запрос отвергнут и ответ уже отправлен."""
            if not path.startswith("/api/"):
                return False
            if not self._is_own_host():
                log.warning("отклонён запрос к %s с чужим Host: %r",
                            path, self.headers.get("Host"))
                self._json({"error": "чужой источник запроса отклонён"}, 403)
                return True
            if self._is_own_origin():
                return False
            # чужой источник: с других устройств пускаем только с ключом
            if self._lan_key_ok():
                return False
            log.warning("отклонён запрос к %s от чужого Origin: %r",
                        path, self.headers.get("Origin"))
            self._json({"error": "чужой источник запроса отклонён"}, 403)
            return True

        def _method_not_allowed(self):
            """GET/DELETE /mcp: server-initiated потоков и сессий нет —
            спецификация Streamable HTTP разрешает честный 405."""
            self._send(405, b"", extra={"Allow": "POST"})

        def _send(self, code, body: bytes, ctype="application/json; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code=200, extra=None):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       extra=extra)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception:
                return {}

        def _sse_start(self, cors=False):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            if cors:
                self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

        def _platform_ok(self):
            key = (store.load_settings().get("platform_key") or "").strip()
            auth = (self.headers.get("Authorization", "") or "").strip()
            import hmac as _hmac
            return bool(key) and _hmac.compare_digest(auth, f"Bearer {key}")

        def _sse(self, obj):
            self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        def _file(self, rel, ctype):
            p = (ui_dir / rel).resolve()
            try:
                p.relative_to(ui_dir.resolve())
            except ValueError:
                return self._json({"error": "forbidden"}, 403)
            if not p.is_file():
                return self._json({"error": "not found"}, 404)
            self._send(200, p.read_bytes(), ctype, {"Cache-Control": "no-cache"})

        def do_OPTIONS(self):
            path = urllib.parse.urlparse(self.path).path
            self.send_response(204)
            # Раньше здесь стоял wildcard "*" на любой путь: preflight проходил
            # у любой страницы в интернете, и /api/* (без ключа) становились
            # доступными чужому JS. Preflight теперь только там, где он
            # задуман: платформа /v1 (она под ключом) и наш собственный UI.
            if path.startswith("/v1") or self._is_own_origin():
                origin = (self.headers.get("Origin") or "").strip()
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods",
                                 "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers",
                                 "Authorization, Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        # ---------- роутинг ----------
        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/mcp":
                return self._method_not_allowed()
            if self._api_gate(path):
                return
            if path == "/" or path == "/index.html":
                return self._file("index.html", "text/html; charset=utf-8")
            static = {
                "/style.css": "text/css; charset=utf-8",
                "/app.js": "application/javascript; charset=utf-8",
                "/vendor.js": "application/javascript; charset=utf-8",
                "/i18n.js": "application/javascript; charset=utf-8",
                "/artifacts.js": "application/javascript; charset=utf-8",
                "/voice.js": "application/javascript; charset=utf-8",
                "/w4.js": "application/javascript; charset=utf-8",
                "/browser.js": "application/javascript; charset=utf-8",
                "/blob.js": "application/javascript; charset=utf-8",
                "/vendor/marked.min.js": "application/javascript; charset=utf-8",
                "/vendor/dompurify.min.js": "application/javascript; charset=utf-8",
                "/vendor/highlight.min.js": "application/javascript; charset=utf-8",
                "/vendor/highlight-theme.css": "text/css; charset=utf-8",
                "/vendor/three.min.js": "application/javascript; charset=utf-8",
                "/vendor/OrbitControls.js": "application/javascript; charset=utf-8",
                "/vendor/jszip.min.js": "application/javascript; charset=utf-8",
                "/vendor/mermaid.min.js": "application/javascript; charset=utf-8",
                "/vendor/chart.umd.js": "application/javascript; charset=utf-8",
                "/vendor/katex.min.js": "application/javascript; charset=utf-8",
                "/vendor/katex.min.css": "text/css; charset=utf-8",
                "/vendor/auto-render.min.js": "application/javascript; charset=utf-8",
                "/favicon.ico": "image/x-icon",
                "/logo.png": "image/png",
            }
            if path in static:
                return self._file(path.lstrip("/"), static[path])
            try:
                if path == "/api/status":
                    return self.route_status()
                if path == "/api/fs/list":
                    return self.route_fs_list()
                if path == "/api/conversations":
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    try:
                        limit = int(qs.get("limit", [""])[0] or 0) or None
                    except ValueError:
                        limit = None
                    try:
                        offset = max(0, int(qs.get("offset", ["0"])[0] or 0))
                    except ValueError:
                        offset = 0
                    convs = store.list_conversations(limit=limit, offset=offset)
                    out = {"conversations": convs}
                    if limit is not None:
                        # total нужен UI, чтобы показать «показать ещё»
                        out["total"] = store.count_conversations()
                    return self._json(out)
                if path == "/api/conversations/":
                    return self._json({"error": "not found"}, 404)
                if path.startswith("/api/artifacts/"):
                    # список артефактов диалога
                    cid = path.split("/")[3]
                    return self.route_artifact_list(cid)
                if path.startswith("/api/artifact/"):
                    parts = path.split("/")  # /api/artifact/<cid>/<name>
                    # имя может быть кириллическим (документы document_create)
                    return self.route_artifact_file(
                        parts[3], urllib.parse.unquote("/".join(parts[4:])))
                if path.startswith("/api/tts_file/"):
                    return self.route_tts_file(path.split("/")[3])
                if path.startswith("/api/export/"):
                    parts = path.split("/")
                    fmt = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("fmt", ["md"])[0]
                    return self.route_export(parts[3], fmt)
                if path.startswith("/api/conversations/"):
                    cid = path.split("/")[3]
                    msgs = store.get_messages(cid)
                    if msgs is None:
                        return self._json({"error": "not found"}, 404)
                    return self._json({"messages": msgs})
                if path == "/api/tts/voices":
                    return self._json({"voices": speech_mod.list_sapi_voices()})
                if path == "/api/memories":
                    return self._json({"memories": store.list_memories()})
                if path == "/api/reminders":
                    return self._json({"reminders": store.reminders_list()})
                if path == "/api/v14/pairs":
                    return self._json({"pairs": state.get("v14_pairs", [])})
                if path.startswith("/api/v14/pairs/"):
                    # вычёркивание пары — мутация, ей место в DELETE
                    # (GET со чужой страницы не несёт Origin, и раньше
                    # чужая вкладка могла вычеркнуть пару простым <img>)
                    return self._json({"error": "используйте DELETE"}, 405)
                if path == "/api/tg/status":
                    return self._json(tg_service.status())
                if path == "/api/mcp/status":
                    return self._json({"servers": list(mcp.clients.keys()),
                                       "tools": sorted(mcp.tool_map.keys())})
                if path == "/api/plugins":
                    return self._json(plugins.status())
                if path == "/api/missions":
                    return self._json({"missions": store.missions_list()})
                if path == "/api/notifications":
                    since = float(urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get("since", ["0"])[0])
                    collect_due_reminders(store, state)
                    kept = [n for n in state["notifications"] if n["ts"] > since]
                    # очередь не чистилась никогда — за месяцы работы росла;
                    # UI давно всё показал, хвост не нужен
                    del state["notifications"][:-200]
                    return self._json({"notifications": kept})
                if path == "/api/search":
                    q = urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get("q", [""])[0].strip()
                    if len(q) < 3:
                        return self._json({"results": []})
                    rows = store.search_messages(q, limit=25)
                    return self._json({"results": rows})
                if path == "/api/stats":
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
                if path == "/api/profile":
                    xp = int(store.get_meta("xp", "0"))
                    return self._json({"xp": xp, "rank": rank_of(xp),
                                       "style_verb": float(store.get_meta("style_verb", "0")),
                                       "style_warm": float(store.get_meta("style_warm", "0")),
                                       "feedback": store.feedback_stats(),
                                       "memories": len(store.list_memories(200))})
                if path == "/api/knowledge":
                    counts = knowledge.doc_count()
                    return self._json({"docs": knowledge.list_documents(),
                                       "docs_count": counts["docs"],
                                       "chunks_count": counts["chunks"],
                                       "semantic": knowledge.semantic})
                if path == "/api/settings":
                    s = store.load_settings()
                    key = (s.get("openrouter_key") or "").strip()
                    s["openrouter_key"] = ("••••" + key[-4:]) if key else ""
                    s["has_cloud_key"] = bool(key)
                    pkey = (s.get("platform_key") or "").strip()
                    s["platform_key"] = ("••••" + pkey[-4:]) if pkey else ""
                    # токен бота — такой же секрет: наружу только хвост
                    tkey = (s.get("tg_token") or "").strip()
                    s["tg_token"] = ("••••" + tkey[-4:]) if tkey else ""
                    s["has_tg_token"] = bool(tkey)
                    # ключ LAN-доступа — тоже секрет (даёт полный доступ)
                    lkey = (s.get("lan_key") or "").strip()
                    s["lan_key"] = ("••••" + lkey[-4:]) if lkey else ""
                    s["has_lan_key"] = bool(lkey)
                    # OAuth-токен WebDAV-облака — секрет как остальные
                    wkey = (s.get("webdav_token") or "").strip()
                    s["webdav_token"] = ("••••" + wkey[-4:]) if wkey else ""
                    s["has_webdav_token"] = bool(wkey)
                    return self._json({"settings": s})
                if path == "/v1/models":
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
                if path == "/api/heartbeat":
                    state["heartbeat"] = time.time()
                    return self._json({"ok": True})
                if path == "/api/backup":
                    return self.route_backup()
                if path == "/api/models":
                    models_dir = artifacts_root.parent / "models"
                    out = []
                    if models_dir.is_dir():
                        for p_ in sorted(models_dir.glob("*.gguf")):
                            out.append({"name": p_.name,
                                        "size_gb": round(
                                            p_.stat().st_size / 2**30, 1)})
                    return self._json({"models": out})
                if path.startswith("/api/screenshots/"):
                    name = path.split("/")[3]
                    if not re.fullmatch(r"(screenshot_|image_)[\w]+\.png", name or ""):
                        return self._json({"error": "bad name"}, 400)
                    p = shots_dir / name
                    if not p.is_file():
                        return self._json({"error": "not found"}, 404)
                    return self._send(200, p.read_bytes(), "image/png")
                if path == "/api/memory_graph":
                    return self._json(memory_graph_data(store))
            except BrokenPipeError:
                pass
            except Exception as e:
                return self._json({"error": str(e)}, 500)
            return self._json({"error": "not found"}, 404)

        def do_HEAD(self):
            self.do_GET()

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if self._api_gate(path):
                return
            try:
                if path == "/api/chat":
                    return self.route_chat()
                if path == "/api/stop":
                    state["cancel"].set()
                    # очередь снимаем тоже: пользователь сказал «стоп» всему,
                    # что он набрал, а не только текущему ответу
                    cleared = slot_cancel_queue(state)
                    # фоновые задачи (заголовок, память, урок) — та же модель;
                    # пусть ждут, пока пользователь разберётся с главным
                    dropped = tasks.cancel_all()
                    return self._json({"ok": True, "queue_cleared": cleared,
                                       "tasks_cancelled": dropped})
                if path == "/api/voice_memo":
                    # диктофон: wav → STT → саммари мозгом → память + диалог
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0:
                        return self._json({"error": "нет аудио"}, 400)
                    cid = (self.headers.get("X-Cid") or "").strip()
                    if not cid:
                        return self._json({"error": "нет conversation_id"}, 400)
                    wav_bytes = self.rfile.read(n)
                    s = store.load_settings()
                    tmp = artifacts_root.parent / "memo_tmp.wav"
                    tmp.write_bytes(wav_bytes)
                    try:
                        heard = stt.transcribe(
                            tmp, language=s.get("stt_lang", "ru"),
                            size=s.get("stt_model", "small"))["text"].strip()
                    except Exception as e:
                        return self._json({"error": f"STT: {e}"}, 500)
                    finally:
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
                    if len(heard) < 3:
                        return self._json({"error": "речь не разобрана"}, 400)
                    summary, facts = "", []
                    if llama.state == "ready":
                        try:
                            raw = slot_call(state, "заметка", lambda: llama.chat_once([
                                {"role": "system", "content":
                                    "Сжимай голосовые заметки владельца в "
                                    "короткую записку: 1-2 предложения по сути. "
                                    "Затем той же строкой через теги — факты для "
                                    "памяти: <<mem:fact|...>> или "
                                    "<<mem:preference|...>> (0-3 тега). Без "
                                    "вступлений и рассуждений."},
                                {"role": "user", "content": heard},
                            ], max_tokens=300, temperature=0.3),
                            wait_s=SLOT_WAIT_S, fallback="")
                            parsed = parse_raven_reply(raw or "")
                            summary = parsed.text.strip()
                            facts = parsed.memories
                        except Exception:
                            summary = ""
                    if not summary:
                        summary = heard[:400]
                    msg = store.add_message(
                        cid, "assistant", "📝 " + summary)
                    store.touch_conversation(cid)
                    store.add_memory(summary, source="memo", kind="note",
                                     conf=0.8)
                    for f in facts:
                        if not store.find_memory_by_text(f):
                            store.add_memory(f, source="memo", conf=0.7)
                    return self._json({"text": heard, "summary": summary,
                                       "facts": facts, "cid": cid,
                                       "message_id": msg})
                if path == "/api/briefing":
                    body = self._body()
                    cid = str(body.get("cid") or "")
                    if not cid:
                        return self._json({"error": "нет conversation_id"}, 400)
                    final = compose_briefing(store, llama,
                                             store.load_settings(), cid)
                    return self._json({"text": final, "cid": cid})
                if path == "/api/approve":
                    body = self._body()
                    pid = str(body.get("id", ""))
                    # id подтверждения — теперь секрет, в лог только префикс
                    log.debug("approve: запрос %s… (ожидает %d)",
                              (pid or "")[:8], len(state["pending"]))
                    if pid in state["pending"]:
                        state["pending"][pid]["approved"] = bool(body.get("approved"))
                        state["pending"][pid]["event"].set()
                        return self._json({"ok": True})
                    return self._json({"error": "нет такого запроса"}, 404)
                if path == "/api/knowledge":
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
                if path == "/api/attach":
                    # прикрепление файла: байты + X-Filename → вложение
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0:
                        return self._json({"error": "нет файла"}, 400)
                    if n > 50 * 1024 * 1024:
                        return self._json({"error": "файл больше 50 МБ"}, 400)
                    raw = self.rfile.read(n)
                    name = urllib.parse.unquote(
                        self.headers.get("X-Filename") or "файл")
                    name = re.sub(r'[\\/:*?"<>|]+', "-", name)[:80]
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    attachments_dir.mkdir(parents=True, exist_ok=True)
                    safe_name = f"{stamp}_{name}"
                    dest = attachments_dir / safe_name
                    dest.write_bytes(raw)
                    meta = {"name": name, "path": str(dest),
                            "size": len(raw), "text_path": None,
                            "preview": ""}
                    ext = name.rsplit(".", 1)[-1].lower() \
                        if "." in name else ""
                    if ext == "pdf":
                        try:
                            from io import BytesIO
                            from pypdf import PdfReader
                            reader = PdfReader(BytesIO(raw))
                            text = chr(10).join(
                                (pg.extract_text() or "")
                                for pg in reader.pages)
                            if ocr is not None and len(text.strip()) < 200:
                                scanned = ocr.pdf_text_from_bytes(raw)
                                if scanned:
                                    text = (text + "\n\n" if text.strip() else "") + scanned
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                        except Exception as e:
                            meta["preview"] = f"(PDF не прочитался: {e})"
                    elif ext == "docx":
                        try:
                            text = nettext.extract_docx(raw)
                            if text:
                                tp = dest.with_suffix(".extract.txt")
                                tp.write_text(text, "utf-8")
                                meta["text_path"] = str(tp)
                                meta["preview"] = text[:300]
                        except Exception as e:
                            meta["preview"] = f"(DOCX не прочитался: {e})"
                    elif ext in ("txt", "md", "py", "js", "json", "html",
                                 "css", "csv", "log", "ini", "cfg", "toml",
                                 "yaml", "yml", "xml", "sql", "sh", "bat"):
                        try:
                            text = raw.decode("utf-8")
                        except UnicodeDecodeError:
                            try:
                                text = raw.decode("cp1251")
                            except Exception:
                                text = ""
                        if text:
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                    return self._json(meta)

                if path == "/api/attach_path":
                    # прикрепление по локальному пути (файл уже на диске)
                    body = self._body()
                    src = Path(str(body.get("path") or "")).expanduser()
                    if not src.is_file():
                        return self._json({"error": "файл не найден"}, 400)
                    if src.stat().st_size > 50 * 1024 * 1024:
                        return self._json({"error": "файл больше 50 МБ"}, 400)
                    name = src.name
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    attachments_dir.mkdir(parents=True, exist_ok=True)
                    dest = attachments_dir / f"{stamp}_{name}"
                    shutil.copy2(src, dest)
                    meta = {"name": name, "path": str(dest),
                            "size": dest.stat().st_size, "text_path": None,
                            "preview": ""}
                    ext = name.rsplit(".", 1)[-1].lower() \
                        if "." in name else ""
                    if ext in ("txt", "md", "py", "js", "json", "html",
                               "css", "csv", "log", "ini", "cfg", "toml",
                               "yaml", "yml", "xml", "sql", "sh", "bat"):
                        try:
                            text = dest.read_text("utf-8")
                        except UnicodeDecodeError:
                            try:
                                text = dest.read_text("cp1251")
                            except Exception:
                                text = ""
                        if text:
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                    elif ext == "pdf":
                        try:
                            from pypdf import PdfReader
                            reader = PdfReader(str(dest))
                            text = chr(10).join(
                                (pg.extract_text() or "")
                                for pg in reader.pages)
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                        except Exception as e:
                            meta["preview"] = f"(PDF не прочитался: {e})"
                    elif ext == "docx":
                        try:
                            text = nettext.extract_docx(dest.read_bytes())
                            if text:
                                tp = dest.with_suffix(".extract.txt")
                                tp.write_text(text, "utf-8")
                                meta["text_path"] = str(tp)
                                meta["preview"] = text[:300]
                        except Exception as e:
                            meta["preview"] = f"(DOCX не прочитался: {e})"
                    return self._json(meta)

                if path == "/api/pick-folder":
                    # нативный диалог «Выбор папки» (владелец — окно Raven)
                    body = self._body()
                    if body.get("dry"):
                        return self._json({"ok": True, "dry": True})
                    try:
                        from folderpick import pick_folder
                        picked = pick_folder()
                    except Exception as e:
                        return self._json(
                            {"ok": False, "error": str(e)[:120]}, 500)
                    if picked:
                        return self._json({"ok": True, "path": picked})
                    return self._json({"ok": False, "cancelled": True})

                if path == "/api/db_check":
                    res = store.db_check()
                    return self._json(res)

                if path == "/api/missions":
                    body = self._body()
                    try:
                        m = store.missions_add(str(body.get("text", "")),
                                               str(body.get("time", "")),
                                               str(body.get("days", "daily")))
                    except ValueError as e:
                        return self._json({"error": str(e)}, 400)
                    return self._json({"mission": m})

                if path == "/api/missions/delete":
                    body = self._body()
                    try:
                        store.missions_delete(int(body.get("id")))
                    except (TypeError, ValueError):
                        return self._json({"error": "нужен числовой id"}, 400)
                    return self._json({"ok": True})

                if path == "/api/missions/toggle":
                    body = self._body()
                    try:
                        store.missions_set_enabled(int(body.get("id")),
                                                   bool(body.get("enabled")))
                    except (TypeError, ValueError):
                        return self._json({"error": "нужен числовой id"}, 400)
                    return self._json({"ok": True})

                if path == "/api/save-file":
                    # «Сохранить как…» для сгенерированного: источник только
                    # из наших каталогов (артефакты/скриншоты/вложения),
                    # назначение выбирает владелец нативным диалогом
                    body = self._body()
                    src_url = str(body.get("url") or "")
                    dest = Path(str(body.get("dir") or "")).expanduser()
                    name = body.get("name") or ""
                    roots = [artifacts_root.resolve(),
                             (artifacts_root.parent / "screenshots").resolve(),
                             Path(services["attachments"]).resolve()]
                    # разбор по типу URL: artifact/<cid>/<name>, screenshots/<name>
                    if src_url.startswith("/api/artifact/"):
                        parts = src_url.split("/")
                        p = (artifacts_root / parts[3]
                             / urllib.parse.unquote("/".join(parts[4:]))).resolve()
                    elif src_url.startswith("/api/screenshots/"):
                        p = (artifacts_root.parent / "screenshots"
                             / urllib.parse.unquote(
                                 src_url.rsplit("/", 1)[1])).resolve()
                    else:
                        return self._json({"error": "неизвестный источник"}, 400)
                    if not p.exists() or not p.is_file():
                        return self._json({"error": "файл не найден"}, 404)
                    allowed = False
                    for root in roots:
                        try:
                            if os.path.commonpath([str(p), str(root)]) == str(root):
                                allowed = True
                                break
                        except ValueError:
                            continue
                    if not allowed:
                        return self._json({"error": "forbidden"}, 403)
                    if not dest.is_dir():
                        return self._json({"error": "папка не найдена"}, 400)
                    base = re.sub(r'[\\/:*?"<>|]+', " ",
                                  (name or p.name)).strip() or p.name
                    if not base.lower().endswith(p.suffix.lower()):
                        base += p.suffix
                    out = dest / base
                    n = 2
                    while out.exists():
                        out = dest / (out.stem + f" ({n})" + out.suffix)
                        n += 1
                    import shutil as _shutil
                    _shutil.copy2(p, out)
                    bump_stat(store, "saves")
                    return self._json({"ok": True, "path": str(out)})

                if path == "/api/skills/import":
                    # импорт скиллов ZCode: папка с плагинами, внутри каждой —
                    # SKILL.md (frontmatter name/description + инструкция)
                    body = self._body()
                    root_p = Path(str(body.get("path") or "")).expanduser()
                    if not root_p.is_dir():
                        return self._json({"error": "папка не найдена"}, 400)
                    added, skipped = 0, 0
                    for sk in root_p.rglob("SKILL.md"):
                        try:
                            raw = sk.read_text("utf-8", "ignore")
                        except OSError:
                            continue
                        name, desc = sk.parent.name, ""
                        m_name = re.search(r"^name:\s*(.+)$", raw, re.M)
                        m_desc = re.search(r"^description:\s*(.+)$", raw, re.M)
                        if m_name:
                            name = m_name.group(1).strip()
                        if m_desc:
                            desc = m_desc.group(1).strip()
                        body_md = re.sub(
                            r"^---[\s\S]*?---" + chr(10) + "?", "", raw).strip()
                        nl = chr(10)
                        doc = ("# Скилл: " + name + nl + nl + desc
                               + nl + nl + body_md[:20_000])
                        if knowledge.add_document("скилл: " + name[:60], doc):
                            added += 1
                        else:
                            skipped += 1
                    return self._json({"ok": True, "added": added,
                                       "skipped": skipped})

                if path == "/api/messages/delete":
                    # удаление одиночного сообщения (ПКМ в ленте)
                    n = store.delete_message(
                        str(self._body().get("id") or ""))
                    return self._json({"ok": True, "deleted": n})

                if path == "/api/project":
                    body = self._body()
                    path_p = str(body.get("path") or "").strip()
                    if not path_p:
                        store.save_settings({"project_dir": ""})
                        return self._json({"ok": True, "cleared": True})
                    pp = Path(path_p).expanduser()
                    if not pp.is_dir():
                        return self._json({"error": "папка не найдена"}, 400)
                    pp = Path(os.path.realpath(str(pp)))
                    store.save_settings({"project_dir": str(pp)})
                    items = []
                    try:
                        for it in sorted(pp.iterdir(),
                                         key=lambda x: x.name.lower())[:40]:
                            kind = "dir" if it.is_dir() else "file"
                            size = ("" if kind == "dir"
                                    else f" {it.stat().st_size} байт")
                            items.append(f"[{kind}] {it.name}{size}")
                    except Exception as e:
                        items.append(f"(не читается: {e})")
                    return self._json({"ok": True, "path": str(pp),
                                       "top": items})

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
                        # общий слот + одна запись урока (см. make_lesson):
                        # голосовой ответ модели не должен стартовать, пока
                        # модель печатает ответ в окне
                        lesson = make_lesson(store, llama, state,
                                             str(body.get("question") or ""),
                                             str(body.get("answer_text") or ""),
                                             answer_len)
                    xp = int(store.get_meta("xp", "0")) + 2
                    store.set_meta("xp", xp)
                    return self._json({"ok": True, "lesson": lesson, "xp": xp,
                                       "rank": rank_of(xp)})
                if path == "/api/tg/status":
                    return self._json(tg_service.status())
                if path == "/api/mcp/status":
                    return self._json({"servers": list(mcp.clients.keys()),
                                       "tools": sorted(mcp.tool_map.keys())})
                if path == "/api/plugins":
                    # плагины правятся на лету: пользователь поправил файл —
                    # кнопка в настройках просит пересобрать реестр
                    return self._json(plugins.scan(force=True))
                if path == "/api/import":
                    return self.route_import()
                if path == "/api/restore":
                    return self.route_restore()
                if path == "/api/v14/build":
                    state["v14_pairs"] = store.export_dialogue_pairs()
                    return self._json({"pairs": len(state["v14_pairs"])})
                if path == "/api/v14/save":
                    out = Path(artifacts_root.parent) / "v14_dataset.jsonl"
                    with out.open("w", encoding="utf-8") as f:
                        for r in state["v14_pairs"]:
                            f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    return self._json({"saved": len(state["v14_pairs"]),
                                       "path": str(out)})
                if path == "/api/hygiene":
                    tasks.spawn("гигиена", hygiene_clean, artifacts_root.parent)
                    return self._json({"ok": True})
                if path == "/api/stats":
                    return self._json({
                        "requests": int(store.get_meta("stat_requests", "0")),
                        "tokens": int(store.get_meta("stat_tokens", "0")),
                        "tools": int(store.get_meta("stat_tools", "0")),
                        "uptime_s": int(time.time() - START_TS),
                        "mcp_servers": len(mcp.clients),
                        "knowledge_docs": knowledge.doc_count()["docs"],
                        "memories": len(store.list_memories(200)),
                    })
                if path == "/api/ab":
                    body = self._body()
                    content = (body.get("content") or "").strip()
                    if not content:
                        return self._json({"error": "пусто"}, 400)
                    settings = store.load_settings()
                    if llama.state != "ready":
                        return self._json({"error": "мозг не готов"}, 503)
                    sys_local = build_system_prompt(settings, store, content, knowledge)
                    res_local = llama.chat_stream(
                        [{"role": "system", "content": sys_local},
                         {"role": "user", "content": content}],
                        settings.get("temperature", 0.5), settings.get("top_p", 0.95),
                        settings.get("n_predict", 2048), False,
                        lambda d, k: None, threading.Event(), tools=None)
                    cloud_text = ""
                    key = (settings.get("openrouter_key") or "").strip()
                    if key:
                        try:
                            res_c = cloud_mod.chat_stream_openrouter(
                                [{"role": "user", "content": content}],
                                key, settings.get("cloud_model") or "anthropic/claude-3.5-haiku",
                                settings.get("temperature", 0.7), settings.get("top_p", 0.95),
                                settings.get("n_predict", 2048),
                                lambda d, k: None, threading.Event(), tools=None,
                                base_url=(settings.get("cloud_base_url") or "").strip())
                            cloud_text = res_c["content"]
                        except Exception as e:
                            cloud_text = f"ошибка облака: {e}"
                    return self._json({"local": res_local["content"],
                                       "cloud": cloud_text,
                                       "cloud_model": settings.get("cloud_model", "")})
                if path == "/api/search":
                    q = urllib.parse.parse_qs(
                        urllib.parse.urlparse(self.path).query).get("q", [""])[0].strip()
                    if len(q) < 3:
                        return self._json({"results": []})
                    return self._json({"results": store.search_messages(q, limit=25)})
                if path == "/api/srs/quiz":
                    """SRS-повторения: вопрос по документу, срок которого подошёл."""
                    if knowledge is None:
                        return self._json({"error": "знания недоступны"}, 503)
                    stats = store.srs_stats()
                    due = store.srs_due(limit=1)
                    if not due:
                        return self._json({"done": True, **stats})
                    card = due[0]
                    doc_id = card["doc_id"]
                    doc_text = knowledge.doc_text(doc_id)[:3000]
                    if not doc_text.strip():
                        # документ удалён/пуст — карточка самоочищается,
                        # показываем следующую (или «всё повторено»)
                        store.srs_delete(card["id"])
                        return self._json({"done": True, **store.srs_stats()})
                    question = ""
                    if llama.state == "ready":
                        try:
                            question = (llama.chat_once([
                                {"role": "system", "content":
                                    "По тексту документа придумай ОДИН короткий "
                                    "вопрос для повторения (проверяет понимание "
                                    "главного в этом документе). Только вопрос, "
                                    "без ответа и вступлений, на русском."},
                                {"role": "user", "content": doc_text},
                            ], max_tokens=80, temperature=0.5) or "").strip()
                        except Exception:
                            question = ""
                    if not question:
                        question = "Что вы запомнили из документа «" + card["doc_name"] + "»?"
                    return self._json({"done": False, **stats, "card": card,
                                       "question": question})

                if path == "/api/srs/answer":
                    body = self._body()
                    good = body.get("quality") == "good"
                    res = store.srs_grade(int(body.get("card_id") or 0), good)
                    if res is None:
                        return self._json({"error": "нет такой карточки"}, 404)
                    stats = store.srs_stats()
                    return self._json({"ok": True, **res, **stats})

                if path == "/api/srs/enroll":
                    """Создать карточки повторения для всех документов знаний."""
                    enrolled = 0
                    for doc in knowledge.list_documents():
                        store.srs_upsert(doc["id"], doc["name"])
                        enrolled += 1
                    return self._json({"enrolled": enrolled,
                                       **store.srs_stats()})

                if path == "/api/perspectives":
                    # «спор персонажей» (ИДЕИ_СВЕЖИЕ п.7): как A/B — действие из
                    # меню, не режим генерации; латентность не мешает чату
                    body = self._body()
                    content = (body.get("content") or "").strip()
                    if not content:
                        return self._json({"error": "пусто"}, 400)
                    if llama.state != "ready":
                        return self._json({"error": "мозг не готов"}, 503)
                    views = [
                        ("Оптимист",
                         "Ты — оптимист в споре трёх точек зрения. Выпиши самые "
                         "сильные возможности и аргументы «за» по вопросу "
                         "владельца. Конкретно, 4-6 предложений."),
                        ("Скептик",
                         "Ты — скептик в споре трёх точек зрения. Выпиши главные "
                         "риски, скрытые издержки и слабые места. Без воды, "
                         "4-6 предложений."),
                        ("Прагматик",
                         "Ты — прагматик в споре трёх точек зрения. Дай "
                         "практический план: что делать по шагам, с чего начать "
                         "сегодня. 4-6 предложений."),
                    ]
                    self._slot_owner = threading.get_ident()
                    got, why = slot_acquire(state, "perspectives", lambda ev: None,
                                            owner=self._slot_owner,
                                            wait_s=PLATFORM_WAIT_S)
                    if not got:
                        return self._json({"error": "Raven занят: " + why}, 503)
                    gathered = []
                    try:
                        for name, persona in views:
                            try:
                                text = llama.chat_once([
                                    {"role": "system", "content": persona},
                                    {"role": "user", "content": content[:2000]},
                                ], max_tokens=400, temperature=0.6)
                            except Exception:
                                text = ""
                            gathered.append((name, (text or "").strip()))
                        synthesis_input = chr(10) * 2 + chr(10).join(
                            f"{n}: {t}" for n, t in gathered if t)
                        try:
                            final = llama.chat_once([
                                {"role": "system", "content":
                                    "Ты — синтезатор спора трёх точек зрения "
                                    "(оптимист, скептик, прагматик). Сведи их в "
                                    "сбалансированный ответ владельцу: что учесть "
                                    "и как решить. 6-10 предложений."},
                                {"role": "user", "content":
                                    content[:2000] + chr(10) * 2
                                    + "Точки зрения:" + chr(10) + synthesis_input},
                            ], max_tokens=600, temperature=0.4)
                        except Exception:
                            final = ""
                    finally:
                        slot_release(state, getattr(self, "_slot_owner", None))
                    final = (final or "").strip() or "(синтез не удался)"
                    md = chr(10) * 2 + chr(10).join(
                        f"**{n}:** {t or '(без ответа)'}" for n, t in gathered)
                    md = "⚖ **Три точки зрения**" + md + chr(10) * 2 + "---" + chr(10) * 2 + final
                    return self._json({"text": md})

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
                    collect_due_reminders(store, state)
                    kept = [n for n in state["notifications"] if n["ts"] > since]
                    # очередь не чистилась никогда — за месяцы работы росла;
                    # UI давно всё показал, хвост не нужен
                    del state["notifications"][:-200]
                    return self._json({"notifications": kept})
                if path == "/api/profile":
                    xp = int(store.get_meta("xp", "0"))
                    return self._json({"xp": xp, "rank": rank_of(xp),
                                       "style_verb": float(store.get_meta("style_verb", "0")),
                                       "style_warm": float(store.get_meta("style_warm", "0")),
                                       "feedback": store.feedback_stats(),
                                       "memories": len(store.list_memories(200))})
                if path == "/api/knowledge/search":
                    body = self._body()
                    q = (body.get("query") or "").strip()
                    if not q:
                        return self._json({"error": "пусто"}, 400)
                    return self._json({"hits": knowledge.search(q, top_k=6)})
                if path == "/api/tts":
                    body = self._body()
                    text = (body.get("text") or "").strip()
                    if not text:
                        return self._json({"error": "пусто"}, 400)
                    try:
                        eng = (store.load_settings().get("tts_engine")
                               or "auto")
                        use_piper = (eng == "piper" or (
                            eng == "auto" and piper_tts
                            and getattr(piper_tts, "ok", False)))
                        if use_piper:
                            wav = piper_tts.synth_to_file(
                                text, rate=int(body.get("rate") or 0))
                            used = "piper"
                        else:
                            wav = tts.synth_to_file(
                                text,
                                body.get("voice") or "",
                                int(body.get("rate") or 0),
                            )
                            used = "sapi"
                        return self._json({"url": f"/api/tts_file/{wav.name}",
                                           "engine": used})
                    except Exception as e:
                        return self._json({"error": f"TTS: {e}"}, 500)
                if path == "/api/stt":
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0:
                        return self._json({"error": "нет аудио"}, 400)
                    wav_bytes = self.rfile.read(n)
                    s = store.load_settings()
                    lang = s.get("stt_lang", "ru")
                    size = s.get("stt_model", "small")
                    engine = s.get("stt_engine", "auto")
                    tmp = artifacts_root.parent / "stt_tmp.wav"
                    tmp.write_bytes(wav_bytes)
                    try:
                        if engine == "gigaam" and asr_worker and \
                                getattr(asr_worker, "ok", False):
                            result = asr_worker.transcribe(tmp, language=lang)
                            result["engine"] = "gigaam"
                        else:
                            result = stt.transcribe(tmp, language=lang,
                                                    size=size)
                            result["engine"] = "whisper"
                        return self._json(result)
                    except Exception as e:
                        return self._json({"error": f"STT: {e}"}, 500)
                    finally:
                        try:
                            tmp.unlink()
                        except OSError:
                            pass
                if path.startswith("/api/conversations/") and path.endswith("/fork"):
                    cid_f = path.split("/")[3]
                    return self.route_fork(cid_f, self._body().get("message_id"))
                if path.startswith("/api/conversations/") and path.endswith("/folder"):
                    store.set_conv_folder(path.split("/")[3],
                                          self._body().get("folder") or "general")
                    return self._json({"ok": True})
                if path.startswith("/api/conversations/") and path.endswith("/rename"):
                    cid_r = path.split("/")[3]
                    title = str(self._body().get("title") or "").strip()[:120]
                    if not title:
                        return self._json({"error": "пустое название"}, 400)
                    store.rename_conversation(cid_r, title)
                    return self._json({"ok": True, "title": title})
                if path.startswith("/api/conversations/") and path.endswith("/truncate"):
                    cid_f = path.split("/")[3]
                    return self.route_truncate(cid_f, self._body().get("after_id"))
                if path == "/api/conversations":
                    conv = store.create_conversation(self._body().get("title") or "Новый диалог")
                    return self._json({"conversation": conv})
                if path == "/api/memories":
                    text = (self._body().get("content") or "").strip()
                    if not text:
                        return self._json({"error": "пусто"}, 400)
                    return self._json({"memory": store.add_memory(text)})
                if path == "/api/settings":
                    return self.route_save_settings()
                if path == "/api/webdav/test":
                    return self.route_webdav_test()
                if path == "/api/webdav/backup_now":
                    return self.route_webdav_backup_now()
                if path == "/api/wake_state":
                    body = self._body()
                    on = bool(body.get("on"))
                    state["wake_listening"] = on
                    cb = state.get("wake_tray_cb")
                    if cb:
                        try:
                            cb(on)
                        except Exception:
                            pass
                    return self._json({"ok": True})
                if path == "/api/memory_consolidate":
                    body = self._body()
                    res = memory_consolidate(
                        store, preview=bool(body.get("preview")))
                    return self._json(res)
                if path == "/api/restart-brain":
                    tasks.spawn("перезапуск мозга", llama.restart_async,
                                store.load_settings())
                    return self._json({"ok": True})
                if path == "/v1/chat/completions":
                    return self.route_openai_chat()
                if path == "/mcp":
                    return self.route_mcp()
                if path == "/api/shutdown":
                    state["shutdown"] = True
                    return self._json({"ok": True})
            except BrokenPipeError:
                pass
            except Exception as e:
                return self._json({"error": str(e)}, 500)
            finally:
                # Страховка для очереди: если маршрут упал между взятием слота
                # и его освобождением, мозг не должен навечно остаться
                # «занятым». slot_release знает своего владельца, чужой слот
                # не тронет, а повторный вызов после нормального освобождения
                # просто ничего не делает.
                owner = getattr(self, "_slot_owner", None)
                if owner is not None:
                    slot_release(state, owner)
            return self._json({"error": "not found"}, 404)

        def do_DELETE(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/mcp":
                return self._method_not_allowed()
            if self._api_gate(path):
                return

            def num_id(prefix):
                """id из пути как int или None: раньше int("abc") давало 500
                вместо честного 400 — кривая ссылка это плохой запрос, а не
                авария сервера."""
                raw = path[len(prefix):]
                try:
                    return int(raw)
                except ValueError:
                    return None

            try:
                if path.startswith("/api/conversations/"):
                    store.delete_conversation(path.split("/")[3])
                    return self._json({"ok": True})
                if path.startswith("/api/memories/"):
                    store.delete_memory(path.split("/")[3])
                    return self._json({"ok": True})
                if path.startswith("/api/knowledge/"):
                    did = num_id("/api/knowledge/")
                    if did is None:
                        return self._json({"error": "id должен быть числом"}, 400)
                    knowledge.delete_document(did)
                    return self._json({"ok": True})
                if path.startswith("/api/reminders/"):
                    rid = num_id("/api/reminders/")
                    if rid is None:
                        return self._json({"error": "id должен быть числом"}, 400)
                    store.reminders_delete(rid)
                    return self._json({"ok": True})
                if path.startswith("/api/v14/pairs/"):
                    raw = path.rsplit("/", 1)[1]
                    try:
                        idx = int(raw)
                    except ValueError:
                        return self._json({"error": "id должен быть числом"}, 400)
                    pairs = state.get("v14_pairs", [])
                    if not (0 <= idx < len(pairs)):
                        return self._json({"error": "нет такой пары"}, 404)
                    removed = pairs.pop(idx)
                    return self._json({"ok": True,
                                       "removed": removed["messages"][1]["content"][:60]})
            except BrokenPipeError:
                pass
            except Exception as e:
                log.warning("DELETE %s упал: %s", path, e)
                return self._json({"error": str(e)}, 500)
            return self._json({"error": "not found"}, 404)

        # ---------- выбор папки ----------
        def route_fs_list(self):
            """Встроенный браузер папок: список под-папок + быстрые ссылки."""
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            raw = (qs.get("path") or [""])[0].strip()
            if not raw:
                from folderpick import drive_roots, shell_folders
                sf = shell_folders()
                quick = []
                for key, name in (("desktop", "Рабочий стол"),
                                  ("docs", "Документы"),
                                  ("downloads", "Загрузки")):
                    p = sf.get(key)
                    if p and os.path.isdir(p):
                        quick.append({"name": name, "path": p})
                home = str(Path.home())
                if os.path.isdir(home):
                    quick.append({"name": "Домой", "path": home})
                return self._json({
                    "path": "", "parent": None, "quick": quick,
                    "dirs": [{"name": d, "path": d} for d in drive_roots()]})
            pp = Path(raw).expanduser()
            if not pp.is_dir():
                return self._json({"error": "папка не найдена"}, 400)
            pp = Path(os.path.realpath(str(pp)))
            dirs = []
            try:
                for it in sorted(pp.iterdir(), key=lambda x: x.name.lower()):
                    try:
                        if it.is_dir():
                            dirs.append({"name": it.name, "path": str(it)})
                    except OSError:
                        continue
                    if len(dirs) >= 300:
                        break
            except OSError as e:
                return self._json({"error": f"не читается: {e}"}, 400)
            parent = str(pp.parent) if pp.parent != pp else None
            return self._json({"path": str(pp), "parent": parent,
                               "dirs": dirs, "quick": []})

        # ---------- знания ----------
        def route_knowledge_upload(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return self._json({"error": "нет файла"}, 400)
            if n > 60_000_000:
                return self._json({"error": "файл больше 60 МБ"}, 400)
            raw = self.rfile.read(n)
            name = urllib.parse.unquote(self.headers.get("X-Filename") or "документ.txt")
            name = re.sub(r'[\\/:*?"<>|]+', "-", name)[:80] or "документ.txt"
            if knowledge.doc_count()["docs"] >= 500:
                return self._json({"error": "достигнут лимит документов (500)"}, 400)
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            text = ""
            try:
                if ext == "pdf":
                    from io import BytesIO
                    from pypdf import PdfReader
                    reader = PdfReader(BytesIO(raw))
                    text = chr(10).join((pg.extract_text() or "") for pg in reader.pages)
                    if ocr is not None and len(text.strip()) < 200:
                        # скан: текстового слоя нет — глаза вместо pypdf
                        tmp_pdf = artifacts_root.parent / "ocr_tmp.pdf"
                        tmp_pdf.write_bytes(raw)
                        try:
                            ocr_text = ocr.pdf_text(tmp_pdf)
                        finally:
                            try:
                                tmp_pdf.unlink(missing_ok=True)
                            except OSError:
                                pass
                        if ocr_text:
                            text = (text + "\n\n" if text.strip() else "") + ocr_text
                    if not text.strip():
                        return self._json(
                            {"error": "в PDF нет текстового слоя (скан), а OCR "
                                      "Windows недоступен — добавьте языковой "
                                      "пакет в системе"}, 400)
                elif ext == "docx":
                    text = nettext.extract_docx(raw)
                elif ext == "zip":
                    import io as _io
                    import zipfile
                    parts = []
                    with zipfile.ZipFile(_io.BytesIO(raw)) as z:
                        for info in z.infolist()[:60]:
                            if info.is_dir() or info.filename.startswith("__MACOSX") \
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
                    text = (chr(10) + chr(10)).join(parts[:40])
                else:
                    text = raw.decode("utf-8", "replace")
            except Exception as e:
                return self._json({"error": f"не смог прочитать: {e}"}, 400)
            text = text.strip()
            if len(text) < 20:
                return self._json({"error": "в файле нет текста"}, 400)
            doc = knowledge.add_document(name, text)
            return self._json({"document": doc})

        # ---------- handlers ----------
        # ---------- артефакты / tts / экспорт ----------
        def route_artifact_list(self, cid):
            d = artifacts_root / cid
            items = []
            if d.is_dir():
                for p in sorted(d.iterdir()):
                    if p.is_file():
                        ext = p.suffix.lower()
                        if ext == ".svg":
                            kind = "svg"
                        elif ext == ".html":
                            kind = "html"
                        elif ext == ".mmd":
                            kind = "mermaid"
                        elif ext in (".wav", ".mp3", ".ogg", ".flac"):
                            kind = "audio"
                        elif ext in (".glb", ".gltf"):
                            kind = "glb"
                        elif ext == ".json" and p.stem.startswith("chart"):
                            kind = "chart"
                        elif ext == ".js" and p.stem.startswith("scene"):
                            kind = "scene3d"
                        elif ext == ".json" and p.stem.startswith("melody"):
                            kind = "melody"
                        else:
                            kind = "file"
                        items.append({
                            "name": p.name, "kind": kind, "size": p.stat().st_size,
                            "url": f"/api/artifact/{cid}/{p.name}",
                        })
            return self._json({"artifacts": items})

        def route_artifact_file(self, cid, name):
            if not name or "/" in name or ".." in name or "\\" in name:
                return self._json({"error": "bad name"}, 400)
            p = (artifacts_root / cid / name).resolve()
            try:
                p.relative_to(artifacts_root.resolve())
            except ValueError:
                return self._json({"error": "forbidden"}, 403)
            if not p.is_file():
                return self._json({"error": "not found"}, 404)
            ctype = "text/plain; charset=utf-8"
            n = name.lower()
            if n.endswith(".json"):
                ctype = "application/json; charset=utf-8"
            elif n.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
                ctype = "image/" + n.rsplit(".", 1)[1].replace("jpg", "jpeg")
            elif n.endswith(".html"):
                ctype = "text/html; charset=utf-8"
            elif n.endswith(".wav"):
                ctype = "audio/wav"
            elif n.endswith((".glb", ".gltf")):
                ctype = "model/gltf-binary"
            elif n.endswith(".mp3"):
                ctype = "audio/mpeg"
            elif n.endswith(".ogg"):
                ctype = "audio/ogg"
            extra = {"Content-Disposition": _content_disposition(name.encode("ascii", "ignore").decode() or "artifact" + (p.suffix or ""), name)} \
                if n.endswith((".html", ".svg", ".css")) else {}
            return self._send(200, p.read_bytes(), ctype, extra)

        def route_tts_file(self, name):
            if not re.fullmatch(r"[0-9a-f]{20}\.wav", name or ""):
                return self._json({"error": "bad name"}, 400)
            p = (artifacts_root.parent / "tts_cache" / name)
            if not p.is_file():
                return self._json({"error": "not found"}, 404)
            return self._send(200, p.read_bytes(), "audio/wav",
                              {"Accept-Ranges": "none"})

        def route_export(self, cid, fmt):
            msgs = store.get_messages(cid)
            convs = {c["id"]: c for c in store.list_conversations()}
            title = convs.get(cid, {}).get("title", "Диалог")
            # карты артефактов: name → (kind, content)
            art_map = {}
            d = artifacts_root / cid
            if d.is_dir():
                for p in sorted(d.iterdir()):
                    if p.is_file():
                        kind = ("melody" if p.suffix == ".json"
                                else "scene3d" if p.suffix == ".js" else "file")
                        try:
                            art_map[p.name] = (kind, p.read_text("utf-8", "ignore"))
                        except Exception:
                            pass

            def expand(text):
                def _sub(m):
                    name = m.group(1)
                    if name in art_map:
                        kind, body = art_map[name]
                        return f"```{kind if kind != 'file' else 'file:' + name}\n{body}\n```"
                    return "`[артефакт: " + name + "]`"
                return re.sub(r"⟦art:([^\]⟧]+)⟧", _sub, text)

            stamp = time.strftime("%d.%m.%Y %H:%M")
            if fmt == "html":
                import base64
                import html as _h
                # IMAGE-строки → base64-встраивание: экспорт самодостаточен
                def _render(text):
                    tokens = []
                    def _stash(mm):
                        tokens.append(mm.group(1))
                        return "\uE000IMG" + str(len(tokens) - 1) + "\uE000"
                    text = re.sub(r"IMAGE: (/api/screenshots/[\w.]+\.png)",
                                  _stash, text)
                    text = _h.escape(text)
                    for i, name in enumerate(tokens):
                        p_ = shots_dir / name
                        if p_.is_file():
                            b64 = base64.b64encode(p_.read_bytes()).decode()
                            text = text.replace(
                                "\uE000IMG" + str(i) + "\uE000",
                                '<img src="data:image/png;base64,' + b64 + '">')
                        else:
                            text = text.replace("\uE000IMG" + str(i) + "\uE000",
                                                _h.escape(name))
                    return text
                parts = ["<!doctype html><html><head><meta charset=\"utf-8\">",
                         "<title>" + _h.escape(title) + "</title><style>",
                         "body{background:#0f1216;color:#e9e6df;"
                         "font:15px/1.55 'Segoe UI',sans-serif;max-width:820px;"
                         "margin:24px auto;padding:0 16px}",
                         ".who{color:#ff7a1c;font-weight:600;margin:18px 0 4px}",
                         "pre{white-space:pre-wrap;background:#14181f;"
                         "border:1px solid #262d38;border-radius:8px;padding:10px}",
                         "code{background:#14181f;border-radius:4px;padding:1px 5px}",
                         "img{max-width:100%;border-radius:10px}",
                         ".meta{color:#8b93a1;font-size:12px}</style></head><body>",
                         "<h1>" + _h.escape(title) + "</h1>",
                         "<p class=meta>Экспорт из Raven · " + stamp + "</p>"]
                for m in msgs:
                    who = "Я" if m["role"] == "user" else "I.R."
                    parts.append("<div class=who>" + who + "</div>")
                    parts.append("<div>" + _render(expand(m["content"]))
                                 + "</div>")
                parts.append("</body></html>")
                body = chr(10).join(parts).encode("utf-8")
                ctype = "text/html; charset=utf-8"
            elif fmt == "json":
                payload = {
                    "title": title, "exported": stamp,
                    "messages": [{**m, "content": expand(m["content"])} for m in msgs],
                }
                body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
                ctype = "application/json; charset=utf-8"
            else:
                lines = [f"# {title}", f"*Экспорт из Raven · {stamp}*", ""]
                for m in msgs:
                    who = "Я (пользователь)" if m["role"] == "user" else "I.R."
                    lines += [f"**{who}:**", "", expand(m["content"]), ""]
                body = "\n".join(lines).encode("utf-8")
                ctype = "text/markdown; charset=utf-8"
            safe = re.sub(r'[\\/:*?"<>|]+', "-", title)[:40] or cid
            ext = {".json": ".json", ".html": ".html"}.get(
                fmt, ".md") if False else (
                ".json" if fmt == "json" else
                ".html" if fmt == "html" else ".md")
            return self._send(200, body, ctype, {
                "Content-Disposition": _content_disposition(
                    f"raven-{cid[:8]}{ext}", f"{safe}{ext}"),
            })

        # ---------- бэкап всего ----------
        def route_backup(self):
            body = build_backup_bytes(store, artifacts_root, state,
                                      plugins=plugins)
            stamp = time.strftime("%Y%m%d_%H%M")
            return self._send(200, body, "application/zip", {
                "Content-Disposition": _content_disposition(
                    f"raven-backup-{stamp}.zip", f"Бэкап Raven {stamp}.zip"),
            })

        def route_restore(self):
            """
            Развернуть бэкап ZIP (raven.db + settings.json + artifacts/).

            Дырка, которую нельзя сделать молча: восстановление заменяет всю
            жизнь Raven. Поэтому три привала — явный confirm в заголовке,
            проверка базы ДО прикосновения к живой, и снимок текущего состояния
            в data/pre_restore_<метка>/ перед применением.
            """
            import shutil
            import sqlite3
            import zipfile

            if (self.headers.get("X-Confirm") or "").strip() != "restore":
                return self._json({"error": "нужно подтверждение: "
                                            "заголовок X-Confirm: restore"}, 409)
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return self._json({"error": "нет файла"}, 400)
            if n > MAX_RESTORE_BYTES:
                return self._json({"error": f"слишком большой ({n} байт, "
                                            f"лимит {MAX_RESTORE_BYTES})"}, 400)

            work = artifacts_root.parent / "restore_tmp"
            shutil.rmtree(work, ignore_errors=True)
            stage = work / "stage"
            stage.mkdir(parents=True, exist_ok=True)
            tmp_zip = work / "upload.zip"
            try:
                remaining = n
                with open(tmp_zip, "wb") as f:
                    while remaining > 0:
                        chunk = self.rfile.read(min(1 << 20, remaining))
                        if not chunk:
                            break
                        f.write(chunk)
                        remaining -= len(chunk)
                if remaining:
                    return self._json({"error": "файл долетел не целиком"}, 400)

                with zipfile.ZipFile(tmp_zip) as z:
                    names = z.namelist()
                    for name in names:
                        # zipfile чистит ../ в именах сам, но принимать это как
                        # должное нельзя: архив с обходом папок — это запись
                        # в любое место диска от имени пользователя
                        if name.startswith(("/", "\\")) or ".." in name \
                                or re.match(r"^[A-Za-z]:", name):
                            return self._json({"error": f"подозрный путь в zip: {name}"}, 400)
                    if "raven.db" not in names:
                        return self._json({"error": "в архиве нет raven.db — "
                                                    "это не бэкап Raven"}, 400)
                    z.extractall(stage)

                new_db = stage / "raven.db"
                # проверка до прикосновения к живой базе: битый или чужой
                # файл должен быть отвергнут, а не отрендерен в data/
                src = sqlite3.connect(str(new_db))
                try:
                    check = (src.execute("PRAGMA integrity_check").fetchone() or [None])[0]
                    if check != "ok":
                        return self._json({"error": f"база в архиве повреждена: {check}"}, 400)
                    tables = {r[0] for r in src.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'")}
                    missing = {"conversations", "messages", "memories"} - tables
                    if missing:
                        return self._json({"error": "это не база Raven: нет таблиц "
                                                    + ", ".join(sorted(missing))}, 400)
                finally:
                    src.close()

                stamp = time.strftime("%Y%m%d_%H%M%S")
                safe = artifacts_root.parent / f"pre_restore_{stamp}"
                safe.mkdir(parents=True, exist_ok=True)
                store.backup_to(safe / "raven.db")
                if store.settings_path.exists():
                    shutil.copy2(store.settings_path, safe / "settings.json")

                manifest = {}
                if (stage / "manifest.json").is_file():
                    try:
                        manifest = json.loads((stage / "manifest.json")
                                              .read_text(encoding="utf-8"))
                    except Exception:
                        manifest = {}

                store.restore_from(new_db)
                if (stage / "settings.json").is_file():
                    shutil.copy2(stage / "settings.json", store.settings_path)
                arts = 0
                src_art = stage / "artifacts"
                if src_art.is_dir():
                    for p in src_art.rglob("*"):
                        if not p.is_file():
                            continue
                        dst = artifacts_root / p.relative_to(src_art)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(p, dst)
                        arts += 1
                for extra in ("tools_audit.jsonl", "capture.md"):
                    src_extra = stage / extra
                    if src_extra.is_file():
                        shutil.copy2(src_extra, artifacts_root.parent / extra)

                plug = 0
                src_plug = stage / "plugins"
                if src_plug.is_dir():
                    # мердж перезапишет текущие плагины — снимем их в
                    # предохранительный каталог, как базу и настройки
                    if plugins.dir.is_dir():
                        (safe / "plugins").mkdir(parents=True, exist_ok=True)
                        for p in plugins.dir.glob("*.py"):
                            shutil.copy2(p, safe / "plugins" / p.name)
                    plugins.dir.mkdir(parents=True, exist_ok=True)
                    for p in src_plug.iterdir():
                        if not p.is_file():
                            continue
                        shutil.copy2(p, plugins.dir / p.name)
                        plug += 1
                    if plug:
                        plugins.scan(force=True)

                log.info("восстановление из бэкапа готово: снимок в %s, "
                         "артефактов %s, плагинов %s", safe.name, arts, plug)
                return self._json({
                    "ok": True,
                    "manifest": manifest,
                    "counts": store.counts(),
                    "artifacts_restored": arts,
                    "plugins_restored": plug,
                    "safety_dir": str(safe),
                })
            except zipfile.BadZipFile:
                return self._json({"error": "это не ZIP-файл"}, 400)
            except Exception as e:
                log.warning("восстановление из бэкапа упало: %s", e)
                return self._json({"error": f"восстановление не удалось: {e}"}, 500)
            finally:
                shutil.rmtree(work, ignore_errors=True)

        def route_import(self):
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
                tg = importer.parse_telegram(data)
                if tg:
                    source, convs = "telegram", tg
                    facts = []
            if source == "unknown":
                docs = importer.parse_bookmarks(data)
                if docs:
                    # формат распознан: даже 0 новых документов — честный ответ,
                    # а не «формат не распознан» (повторный импорт — норма)
                    added = 0
                    for d in docs:
                        if knowledge.find_document(d["name"]) is None:
                            knowledge.add_document(d["name"], d["markdown"])
                            added += 1
                    return self._json({"source": "bookmarks",
                                       "documents": added})
                return self._json({"error": "формат не распознан (жду ChatGPT/Claude/RAVEN OS/закладки Chrome)"}, 400)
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

        def route_truncate(self, cid, after_id):
            msgs = store.get_messages(cid)
            target = next((m for m in msgs if m["id"] == after_id), None)
            if not target:
                return self._json({"error": "сообщение не найдено"}, 404)
            store.delete_messages_from(cid, target["id"], inclusive=False)
            return self._json({"ok": True})

        def route_fork(self, cid, message_id):
            msgs = store.get_messages(cid)
            target = next((m for m in msgs if m["id"] == message_id), None)
            if not target:
                return self._json({"error": "сообщение не найдено"}, 404)
            title = next((c["title"] for c in store.list_conversations()
                          if c["id"] == cid), "Диалог")
            conv = store.create_conversation("⑂ " + title[:40])
            store.set_conv_parent(conv["id"], cid)
            # сравнение timestamp'ов с поправкой в 0.0001 теряло соседа с тем же
            # created_at: ветвь обрывалась на середине пары вопрос-ответ
            for m in store.messages_upto(cid, message_id):
                store.add_message(conv["id"], m["role"], m["content"],
                                  stopped=m["stopped"])
            return self._json({"conversation": conv})

        # ---------- платформа: OpenAI-совместимый API ----------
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
            # thinking-чип в композере: override настроек на это сообщение
            if body.get("thinking") is not None:
                settings["thinking"] = bool(body["thinking"])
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

            # Одна модель — один слот: внешний OpenAI-вход стоит в той же
            # очереди, что и чат, иначе у чужого инструмента больше прав на
            # мозг, чем у самого Raven. Освобождает слот finally диспетчера:
            # у этого маршрута четыре разных выхода, и ловить их по одному —
            # способ один из них забыть.
            self._slot_owner = threading.get_ident()
            got, why = slot_acquire(state, "platform", lambda ev: None,
                                    owner=self._slot_owner,
                                    wait_s=PLATFORM_WAIT_S)
            if not got:
                return self._json({"error": {"message":
                            "Raven занят: " + why, "type": "server_error"}}, 503,
                                  extra={"Access-Control-Allow-Origin": "*"})

            omsg = {"id": "chatcmpl-raven-" + uuid.uuid4().hex[:8],
                    "created": int(time.time()),
                    "model": body.get("model") or "raven-ir"}
            # prompt_tokens считаем честно (системный промпт входит): раньше
            # отдавали ноль, и любой учёт у клиентов платформы врал
            count = _ctx_counter(llama)
            prompt_tokens = 0
            for m in messages:
                content_str = m.get("content") or ""
                if isinstance(content_str, str) and content_str:
                    c = count(content_str)
                    prompt_tokens += c if c is not None                         else max(1, len(content_str) // 2)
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
                    resolve_thinking(settings.get("thinking", False), last_user),
                    on_token, cancel, tools=None)
            except Exception as e:
                if stream:
                    try:
                        self._sse({"error": {"message": str(e)}})
                        self.wfile.write(b"data: [DONE]\n\n")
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
                    self.wfile.write(b"data: [DONE]\n\n")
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
                "usage": {"prompt_tokens": prompt_tokens,
                          "completion_tokens": ntok,
                          "total_tokens": prompt_tokens + ntok},
            }, extra={"Access-Control-Allow-Origin": "*"})

        def route_mcp(self):
            """
            Model Context Protocol: tools/list + tools/call для внешних
            MCP-клиентов (Claude Desktop, редакторы). Транспорт Streamable
            HTTP (mcp_server.py), авторизация — платформенный ключ, как у
            /v1/*. Наружу только auto-инструменты: у confirm headless
            подтверждать некому. Слот мозга не нужен — вызовы инструментов
            модель не трогают.
            """
            if not self._platform_ok():
                return self._json({"error": {"message": "invalid api key",
                                             "type": "auth_error"}}, 401,
                                  extra={"Access-Control-Allow-Origin": "*"})
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n > 0 else b""

            def run_tool(name, args):
                settings = store.load_settings()
                settings["_extra_roots"] = [str(attachments_dir)]
                if settings.get("project_dir"):
                    settings["_extra_roots"].append(settings["project_dir"])
                ctx = {
                    "settings": settings, "knowledge": knowledge,
                    "vision": vision, "shots_dir": shots_dir, "sd": sd,
                    "conv_art": artifacts_root / "mcp",
                    "_save_settings": store.save_settings,
                    "musicgen": services.get("musicgen"),
                    "triposr": services.get("triposr"),
                    "store": store,
                    "spawn_task": lambda nm, fn: tasks.spawn(nm, fn),
                    "notify": services.get("notify"),
                    "set_browser_open": lambda url: state.update(
                        browser_open_url=str(url)[:2000]),
                }
                if plugins.knows(name):
                    out = plugins.call(name, args, ctx)
                else:
                    out = tools_def.execute_tool(name, args, ctx)
                bump_stat(store, "tools")
                audit_tool(artifacts_root.parent / "tools_audit.jsonl",
                           "mcp", name, args, "auto", True, out)
                return out

            status, payload = mcp_server.handle_body(
                raw, plugins=plugins, run_tool=run_tool,
                version=state.get("version", "?"))
            if payload is None:
                return self._send(status, b"")
            return self._send(status, json.dumps(
                payload, ensure_ascii=False).encode("utf-8"),
                extra={"Access-Control-Allow-Origin": "*"})

        def route_status(self):
            s = store.load_settings()
            model = llama.find_model(s.get("model_path", ""))
            try:
                vision_info = vision.status()
            except Exception:
                vision_info = {"available": False, "state": "off"}
            try:
                vram_info = vram_mod.snapshot()
            except Exception:
                vram_info = {"available": False,
                             "error": "сбой опроса VRAM"}
            import shutil as _sh
            try:
                disk_free = round(_sh.disk_usage(str(artifacts_root.anchor)).free / 1e9, 1)
            except Exception:
                disk_free = -1
            try:
                import ctypes

                class _MEM(ctypes.Structure):
                    _fields_ = [("dwLength", ctypes.c_ulong),
                                ("dwMemoryLoad", ctypes.c_ulong),
                                ("ullTotalPhys", ctypes.c_ulonglong),
                                ("ullAvailPhys", ctypes.c_ulonglong),
                                ("ullTotalPageFile", ctypes.c_ulonglong),
                                ("ullAvailPageFile", ctypes.c_ulonglong),
                                ("ullTotalVirtual", ctypes.c_ulonglong),
                                ("ullAvailVirtual", ctypes.c_ulonglong),
                                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
                m = _MEM()
                m.dwLength = ctypes.sizeof(_MEM)
                ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
                ram_load = m.dwMemoryLoad
            except Exception:
                ram_load = -1
            xp = int(store.get_meta("xp", "0"))
            # ссылки для телефона: только при включённом режиме и с ключом;
            # /api/status отдаётся и на удалённые запросы (они и так с ключом)
            s_lan = store.load_settings()
            lkey = (s_lan.get("lan_key") or "").strip()
            lan_urls = []
            if s_lan.get("lan_enabled") and lkey:
                lan_port = self.server.server_address[1]
                for ip in sorted(state.get("lan_ips") or []):
                    lan_urls.append(f"http://{ip}:{lan_port}/?key={lkey}")
            return self._json({
                "app": APP_NAME,
                "brain": BRAIN_NAME,
                "version": state["version"],
                "backend_ok": True,
                "vision": vision_info,
                "vram": vram_info,
                "browser_open_url": state.get("browser_open_url", ""),
                "disk_free_gb": disk_free,
                "tg_status": tg_service.status(),
                "mcp_tools": len(mcp.tool_map),
                "plugins": len(plugins.schemas()),
                "ram_load": ram_load,
                "xp": xp,
                "rank": rank_of(xp),
                "model_state": llama.state,
                "model_detail": llama.detail,
                "model_file": model.name if model else None,
                "model_path": str(model) if model else None,
                "backend_kind": llama.backend_kind,
                "gpu_used": llama.gpu_used,
                "n_ctx": s.get("n_ctx"),
                "generating": state["generating"],
                "queue": gen_queue_info(state),
                "tasks": tasks.snapshot(),
                "lan": {"enabled": bool(s_lan.get("lan_enabled")),
                        "urls": lan_urls},
            })

        def route_save_settings(self):
            body = self._body().get("settings", {})
            old = store.load_settings()
            if body.get("regenerate_platform_key"):
                body = dict(body)
                body["platform_key"] = secrets.token_urlsafe(24)
            if body.get("regenerate_lan_key"):
                body = dict(body)
                body["lan_key"] = secrets.token_urlsafe(16)
            # при включении LAN без ключа — сгенерировать сразу: без него
            # режим бессмыслен (чужие адреса всё равно отвергнутся)
            if body.get("lan_enabled") and not (old.get("lan_key") or "").strip() \
                    and not (body.get("lan_key") or "").strip():
                body = dict(body)
                body["lan_key"] = secrets.token_urlsafe(16)
            # секретные ключи приходят с UI замаскированными («••••1234»):
            # такое значение — «оставить как есть», а не новый ключ, иначе
            # сохранение настроек затирало бы реальный секрет маской
            body = {k: v for k, v in body.items()
                    if not (k in ("openrouter_key", "platform_key", "tg_token",
                                  "lan_key", "webdav_token")
                            and isinstance(v, str) and "••••" in v)}
            new = store.save_settings(body)
            need_restart = (
                old.get("n_ctx") != new.get("n_ctx")
                or old.get("gpu_mode") != new.get("gpu_mode")
                or old.get("model_path") != new.get("model_path")
            )
            tg_service.apply()
            # MCP: переприменяем только при реальном изменении конфига и в
            # фоне — спавн серверов занимает секунды и вешал каждый POST
            # /api/settings (добавление папки в сайдбаре ждало 25-75 с)
            if (old.get("mcp_servers") or "") != (new.get("mcp_servers") or ""):
                tasks.spawn("перезапуск MCP-серверов", apply_mcp)
            if need_restart and llama.state != "starting":
                tasks.spawn("перезапуск мозга", llama.restart_async, new)
            # LAN-режим меняет адрес слушателя: сокет перепривязывается
            # на лету, Raven не нужно перезапускать
            lan_applied = bool(old.get("lan_enabled")) != bool(new.get("lan_enabled"))
            if lan_applied and callable(state.get("rebind_http")):
                tasks.spawn("привязка к сети", state["rebind_http"])
            # автозапуск с Windows
            if "autostart" in body:
                exe = Path(sys.executable) if getattr(sys, "frozen", False) \
                    else Path(new.get("_exe_hint") or "")
                if str(exe) and exe.exists():
                    windows_autostart(bool(body["autostart"]), str(exe))
                else:
                    exe_guess = Path(__file__).resolve().parents[1] / "app" / "Raven.exe"
                    if exe_guess.exists():
                        windows_autostart(bool(body["autostart"]), str(exe_guess))
            out = dict(new)
            key = (out.get("openrouter_key") or "").strip()
            out["openrouter_key"] = ("••••" + key[-4:]) if key else ""
            out["has_cloud_key"] = bool(key)
            pkey = (out.get("platform_key") or "").strip()
            out["platform_key"] = ("••••" + pkey[-4:]) if pkey else ""
            tkey = (out.get("tg_token") or "").strip()
            out["tg_token"] = ("••••" + tkey[-4:]) if tkey else ""
            out["has_tg_token"] = bool(tkey)
            lkey = (out.get("lan_key") or "").strip()
            out["lan_key"] = ("••••" + lkey[-4:]) if lkey else ""
            out["has_lan_key"] = bool(lkey)
            wkey = (out.get("webdav_token") or "").strip()
            out["webdav_token"] = ("••••" + wkey[-4:]) if wkey else ""
            out["has_webdav_token"] = bool(wkey)
            return self._json({"settings": out, "restarting": need_restart,
                               "lan_applied": lan_applied})

        def _webdav_from_settings(self):
            """Клиент WebDAV из сохранённых настроек (токен уже расшифрован
            store.load_settings — secretbox на чтении)."""
            s = store.load_settings()
            return webdav_mod.WebDav(s.get("webdav_url"),
                                     s.get("webdav_token") or "",
                                     s.get("webdav_folder")), \
                s, max(1, int(s.get("webdav_keep", 10) or 10))

        def route_webdav_test(self):
            try:
                dav, s, _keep = self._webdav_from_settings()
                dav.ensure_folder()
                names = dav.list_names()
            except webdav_mod.WebDavError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "error": str(e)}, 500)
            return self._json({"ok": True, "zips": len(names)})

        def route_webdav_backup_now(self):
            """«Сделать сейчас»: собрать ZIP (тот же, что «Бэкап всего»)
            и выгрузить в облако с ротацией. День успешной выгрузки
            фиксируется — ночной проход до конца суток не повторяется."""
            name = "raven-backup-" + time.strftime("%Y%m%d_%H%M") + ".zip"
            try:
                dav, _s, keep = self._webdav_from_settings()
                done, removed = dav.upload_backup(
                    name, build_backup_bytes(store, artifacts_root, state,
                                             plugins=plugins),
                    keep)
            except webdav_mod.WebDavError as e:
                return self._json({"ok": False, "error": str(e)}, 400)
            except Exception as e:
                return self._json({"ok": False, "error": str(e)}, 500)
            store.set_meta("last_webdav_backup_day",
                           time.strftime("%Y-%m-%d"))
            store.set_meta("last_webdav_fail_ts", "0")
            log.info("облачный бэкап (вручную): %s, убрано старых: %d",
                     done, removed)
            return self._json({"ok": True, "name": done, "removed": removed})

        def _register_approval(self, call_id):
            ev = threading.Event()
            state["pending"][call_id] = {"event": ev, "approved": False}
            log.debug("approve: карточка для %s… (в очереди %d)",
                      call_id[:8], len(state["pending"]))
            return ev

        def _wait_approval(self, call_id, cancel_event):
            """Ждёт решения пользователя по инструменту (до 10 минут)."""
            try:
                ev = state["pending"].get(call_id, {}).get("event")
                if ev is None:
                    return False
                while not ev.wait(0.5):
                    if cancel_event.is_set():
                        return False
                    if time.time() - state.get("approval_t0", time.time()) > 600:
                        return False
                return state["pending"].get(call_id, {}).get("approved", False)
            finally:
                state["pending"].pop(call_id, None)

        def _run_brain(self, messages, settings, tools, brain, cloud_model,
                       on_token, cancel_event):
            """Один проход через локальный или облачный мозг."""
            if brain == "cloud":
                key = (settings.get("openrouter_key") or "").strip()
                return cloud_mod.chat_stream_openrouter(
                    messages, key, cloud_model,
                    settings.get("temperature", 0.7), settings.get("top_p", 0.95),
                    settings.get("n_predict", 2048), on_token, cancel_event,
                    tools=tools,
                    base_url=(settings.get("cloud_base_url") or "").strip(),
                )
            if llama.state != "ready":
                raise RuntimeError(f"Модель не готова ({llama.state}): {llama.detail}")
            return llama.chat_stream(
                messages,
                settings.get("temperature", 0.7),
                settings.get("top_p", 0.95),
                settings.get("n_predict", 2048),
                settings.get("thinking", False),
                on_token, cancel_event, tools=tools,
            )

        def route_chat(self):
            body = self._body()
            cid = body.get("conversation_id")
            content = (body.get("content") or "").strip()
            regenerate = bool(body.get("regenerate"))
            if not cid:
                return self._json({"error": "нет conversation_id"}, 400)
            if not content and not regenerate:
                return self._json({"error": "пустое сообщение"}, 400)
            gen_state_fill(state)
            if state["gen_busy"] and len(state["gen_queue"]) >= MAX_QUEUE:
                # слот занят, а очередь забита — это единственный случай,
                # когда мы отказываем; раньше отказывали всегда
                return self._json({"error": "очередь к мозгу заполнена, "
                                            "дождитесь ответа"}, 409)

            settings = store.load_settings()
            # thinking-чип в композере: override настроек/«auto» на это
            # сообщение (true/false сильнее)
            if body.get("thinking") is not None:
                settings["thinking"] = bool(body["thinking"])
            # история нужна ДО решения о глубине мышления: до правки ниже
            # строки читались на line-1, где history ещё не была присвоена
            history = store.get_messages(cid)
            # авто-глубина мышления
            think_cfg = settings.get("thinking", False)
            if think_cfg == "auto":
                settings = dict(settings)
                probe = content or (history[-1]["content"] if history else "")
                settings["thinking"] = resolve_thinking("auto", probe)
            private_turn = bool(body.get("private")) or \
                bool(settings.get("private_mode"))
            if regenerate:
                while history and history[-1]["role"] == "assistant":
                    store.delete_messages_from(cid, history[-1]["id"])
                    history = store.get_messages(cid)
                if not history or history[-1]["role"] != "user":
                    return self._json({"error": "нечего перегенерировать"}, 400)
                user_msg = history[-1]
            else:
                if private_turn:
                    user_msg = {"id": "", "role": "user", "content": content,
                                "created_at": time.time()}
                    history = history + [user_msg]
                else:
                    try:
                        user_msg = store.add_message(cid, "user", content)
                    except sqlite3.IntegrityError:
                        # диалог удалили между запросом и записью —
                        # честно отдаём 410 вместо ⚠ FK-тоста
                        return self._json({"error": "диалог был удалён"}, 410)
                    history = store.get_messages(cid)
                    if len([m for m in history if m["role"] == "user"]) == 1:
                        title = content.replace("\n", " ")[:48].strip() or "Новый диалог"
                        store.rename_conversation(cid, title)
            store.touch_conversation(cid)

            # Очередь вместо отказа. SSE открываем ДО ожидания слота: позиция
            # в очереди должна уходить в UI, иначе минута ожидания выглядит
            # зависшим чатом, и пользователь отправляет вопрос повторно —
            # вдвое больше работы у той же одной модели.
            self._sse_start()
            cancel_event = state["cancel"]
            self._slot_owner = threading.get_ident()
            got, why = slot_acquire(state, cid, self._sse,
                                    owner=self._slot_owner)
            if not got:
                self._sse({"type": "error", "queued_out": True,
                           "message": {
                               "queue_full": "мозг занят, а очередь из %s "
                                             "вопросов заполнена — "
                                             "дождитесь ответа" % MAX_QUEUE,
                               "cancelled": "вопрос снят с очереди",
                               "timeout": "пока дошла очередь, прошло %s "
                                          "минут — вопрос снят"
                                          % (SLOT_WAIT_S // 60),
                           }.get(why, why)})
                return

            # гибридный мозг: локально или облако
            brain, cloud_model = cloud_mod.decide_brain(
                settings, llama, store, content or (history[-1]["content"] if history else ""))

            # ---------- контекст: бюджет в токенах, а не «на глаз» ----------
            # Порядок здесь принципиален: знания и определения инструментов
            # тоже занимают место, поэтому их считаем ДО решения, сколько
            # истории оставить. Раньше и то, и другое приклеивалось после
            # подсчёта — расчёт был оптимистичным, и первым обрезалось начало
            # диалога, причём молча.
            count = _ctx_counter(llama)
            sections = {}
            system_text = build_system_prompt(settings, store,
                                              query=content, knowledge=knowledge,
                                              bump=True, sections=sections)
            sec_tokens = {k: count(v) for k, v in sections.items()}

            # знания: подмешиваем релевантные фрагменты к вопросу
            knowledge_used = 0
            knowledge_sources = []
            if settings.get("knowledge_inject", True) and content and knowledge is not None:
                try:
                    hits = knowledge.search(content, top_k=3)
                    if hits:
                        knowledge_used = len(hits)
                        knowledge_sources = [{"doc": h["doc"], "score": h["score"]}
                                             for h in hits]
                        system_text += "\n\nФрагменты из базы знаний пользователя " \
                                       "(используй, если уместно):\n" + "\n\n---\n\n".join(
                                           f"[{h['doc']}]\n{h['text'][:900]}" for h in hits)
                except Exception:
                    pass

            # «мы это обсуждали»: похожие вопросы из ДРУГИХ диалогов —
            # мягкая подсказка модели (полный текст ей не нужен, только
            # указание, где лежит тема)
            recall_note = ""
            if settings.get("recall_similar", True) and content                     and len(content.strip()) >= 8:
                try:
                    seen_convs = set()
                    recall_rows = []
                    for h in store.search_messages(content, limit=6):
                        if h["conversation_id"] == cid or h["role"] != "user":
                            continue
                        if h["conversation_id"] in seen_convs:
                            continue
                        seen_convs.add(h["conversation_id"])
                        recall_rows.append(
                            "- «" + h["snippet"][:120] + "» — диалог «"
                            + h["title"] + "»")
                        if len(recall_rows) >= 3:
                            break
                    if recall_rows:
                        recall_note = ("Похожие вопросы уже звучали в прошлых "
                                       "диалогах (владелец может спросить «мы это "
                                       "обсуждали?» — тогда загляни туда):\n" + "\n".join(recall_rows))
                except Exception:
                    recall_note = ""

            tools = None
            if settings.get("agent_tools", True):
                tools = (list(tools_def.TOOLS_SCHEMA) + mcp.get_tools_schema()
                         + plugins.schemas())
                if not settings.get("hands_enabled", True):
                    tools = [t for t in tools
                             if not t["function"]["name"].startswith("screen_")]
                if sd is None or not getattr(sd, "ok", False):
                    # нет генератора — нет инструмента: иначе модель зовёт его,
                    # получает ошибку и всё равно рапортует «картинка готова»
                    tools = [t for t in tools
                             if t["function"]["name"] != "generate_image"]

            n_ctx = int(settings.get("n_ctx", 8192))
            reserve = int(settings.get("n_predict", 2048)) + 512
            sys_tokens = count(system_text)
            tools_tokens = count(json.dumps(tools, ensure_ascii=False)) if tools else 0
            # компакция вместо грубой обрезки (референс deepseek-harness)
            budget = max(512, n_ctx - sys_tokens - tools_tokens - reserve)
            total = sum(count(m["content"]) for m in history)
            picked = list(history)
            summary_note = ""
            if total > budget:
                # свежие: с конца, пока влезает; последнее сообщение — всегда
                recent = []
                acc = 0
                for m in reversed(history):
                    t = count(m["content"])
                    if recent and acc + t > budget // 2:
                        break
                    recent.append(m)
                    acc += t
                recent.reverse()
                cut = max(0, len(history) - len(recent))
                old_msgs = history[:cut]
                prev_summary = store.get_conv_field(cid, "summary") or ""
                until = store.get_conv_field(cid, "summarized_until") or 0
                if old_msgs and prev_summary and until \
                        and old_msgs[-1]["created_at"] <= until:
                    summary_note = prev_summary
                elif old_msgs:
                    try:
                        convo = "\n".join(
                            ("> " if m["role"] == "user" else "< ") + m["content"][:600]
                            for m in old_msgs[-30:])
                        summary_note = llama.chat_once([
                            {"role": "system", "content":
                                "Сожми фрагмент диалога с ассистентом в выжимку: тема, "
                                "ключевые факты, решения, договорённости, имена. До 150 "
                                "слов, только суть, без вступлений."},
                            {"role": "user", "content": convo[:8000]},
                        ], max_tokens=300, temperature=0.2)
                        store.set_conv_summary(cid, summary_note,
                                               old_msgs[-1]["created_at"])
                    except Exception:
                        summary_note = ""
                # слишком длинное отдельное сообщение оставляем хвостом; длину
                # хвоста берём из пропорции символов к токенам этого же текста,
                # а не из универсального делителя
                limit = max(64, budget // 2)
                picked = []
                for m in recent:
                    t = count(m["content"])
                    if t > limit:
                        keep = max(1, int(len(m["content"]) * limit / t))
                        picked.append({**m, "content": "…начало обрезано…"
                                       + chr(10) + m["content"][-keep:]})
                    else:
                        picked.append(m)
                if not picked:
                    picked = history[-2:]

            if os.environ.get("RAVEN_DEBUG_CTX"):
                log.debug(
                    "[ctx] tokens: total=%s budget=%s hist=%s picked=%s sys=%s "
                    "tools=%s summary_chars=%s", total, budget, len(history),
                    len(picked), sys_tokens, tools_tokens, len(summary_note))
            # Шаблон Qwen3 допускает РОВНО ОДИН system-промпт на позиции 0:
            # любой system после первого user/assistant даёт 500 "System
            # message must be at the beginning". Все дополнения (сводка
            # компакции, recall-подсказка) склеиваются в единый system.
            # Служебный перенос строки (chr(10) — защита от автозамен)
            _NL = chr(10)
            # Шаблон Qwen3 допускает РОВНО ОДИН system-промпт на позиции 0:
            # любой system после первого user/assistant даёт 500 "System
            # message must be at the beginning". Все дополнения (сводка
            # компакции, recall-подсказка) склеиваются в единый system.
            sys_extra = []
            if summary_note:
                sys_extra.append(
                    "Сводка ранней части этого диалога (свежие сообщения "
                    "идут ниже дословно): " + _NL + summary_note)
            if recall_note:
                sys_extra.append(recall_note)
            head_content = system_text
            if sys_extra:
                head_content = system_text + _NL + _NL + _NL.join(sys_extra)
            messages = [{"role": "system", "content": head_content}]
            messages += [{"role": m["role"], "content": m["content"]} for m in picked
                         if m["role"] in ("user", "assistant")]

            self._sse({"type": "meta", "conversation_id": cid,
                       "user_message": user_msg, "brain": brain,
                       "cloud_model": cloud_model or ""})

            # слот уже взят (и SSE открыт) выше; сбрасывать флаг отмены можно
            # только теперь: иначе висящий в очереди запрос стёр бы отмену
            # генерации, которая идёт прямо сейчас
            cancel_event.clear()
            state["approval_t0"] = time.time()
            t0 = time.time()
            ntok = 0
            chunks = []
            reason_chunks = []  # мысли I.R. — сохраняются в сообщение
            t_reason0 = None    # когда пришли первые мысли
            t_reason1 = None    # когда закончились

            client_gone = threading.Event()

            def on_token(delta, kind):
                nonlocal ntok, t_reason0, t_reason1
                if kind == "content":
                    ntok += 1
                    chunks.append(delta)
                else:
                    if t_reason0 is None:
                        t_reason0 = time.time()
                    t_reason1 = time.time()
                    reason_chunks.append(delta)
                if client_gone.is_set():
                    return
                try:
                    self._sse({"type": "token" if kind == "content" else "reasoning",
                               "text": delta})
                except Exception:
                    # окно закрылось — ДОписываем в базу молча, не отменяем
                    client_gone.set()

            err = None
            text = ""
            stopped = False
            trace = []  # след действий инструментов — живёт в сообщении
            reflected = False  # флаг самопроверки (LLM-судья); живёт и при err
            try:
                for _round in range(tools_def.MAX_ROUNDS):
                    try:
                        res = self._run_brain(messages, settings, tools,
                                              brain, cloud_model, on_token,
                                              cancel_event)
                    except Exception:
                        # «Облачная — авто»: облако недоступно (регион/сеть/
                        # ключ) — тихо отвечает локальный I.R., если готов
                        if brain == "cloud" and llama.state == "ready":
                            self._sse({"type": "status",
                                       "text": "облако недоступно — "
                                               "отвечает локальный I.R."})
                            res = self._run_brain(messages, settings, tools,
                                                  "local", "", on_token,
                                                  cancel_event)
                        else:
                            raise
                    if res["stopped"]:
                        stopped = True
                        text = res["content"]
                        break
                    if res["tool_calls"]:
                        # id вызова — ключ к решению о подтверждении, значит он
                        # не должен быть угадываемым. Раньше это был "call_0",
                        # и внешний запрос мог подтвердить действие заранее,
                        # ещё до того, как пользователь увидел карточку.
                        call_ids = [(tc["id"] or f"call{idx}") + "-"
                                    + secrets.token_urlsafe(10)
                                    for idx, tc in enumerate(res["tool_calls"])]
                        messages.append({
                            "role": "assistant",
                            "content": res["content"] or None,
                            "tool_calls": [
                                {"id": call_ids[i],
                                 "type": "function",
                                 "function": {"name": tc["name"],
                                              "arguments": tc["arguments"]}}
                                for i, tc in enumerate(res["tool_calls"])
                            ],
                        })
                        for i, tc in enumerate(res["tool_calls"]):
                            call_id = call_ids[i]
                            try:
                                args = json.loads(tc["arguments"] or "{}")
                            except Exception:
                                args = {}
                            name = tc["name"]
                            # резолв уровня разрешения — в одном месте: свои,
                            # MCP- и plugin-инструменты. Неизвестное имя = confirm
                            if plugins.knows(name):
                                perm = plugins.permission(name)
                                summary = plugins.summary(name, args)
                            else:
                                perm = tools_def.PERMISSIONS.get(name, "confirm")
                                summary = tools_def.tool_summary(name, args)
                            self._sse({"type": "tool", "phase": "call", "id": call_id,
                                       "tool": name, "summary": summary})
                            allowed = True
                            if perm == "confirm":
                                # регистрируем ДО отправки события — иначе гонка
                                self._register_approval(call_id)
                                self._sse({"type": "approval", "id": call_id,
                                           "tool": name, "summary": summary, "args": args})
                                allowed = self._wait_approval(call_id, cancel_event)
                                self._sse({"type": "approval_done", "id": call_id,
                                           "allowed": allowed})
                            _t_tool = time.time()
                            if allowed:
                                settings["_extra_roots"] = [
                                    str(attachments_dir)]
                                if settings.get("project_dir"):
                                    settings["_extra_roots"].append(
                                        settings["project_dir"])
                                tool_ctx = {
                                    "settings": settings, "knowledge": knowledge,
                                    "vision": vision, "shots_dir": shots_dir,
                                    "sd": sd,
                                    # создание документов кладёт файлы в
                                    # артефакты беседы; site_watch сохраняет
                                    # правила через общий store
                                    "conv_art": artifacts_root / cid,
                                    "_save_settings": store.save_settings,
                                    "musicgen": services.get("musicgen"),
                                    "triposr": services.get("triposr"),
                                    "store": store,
                                    "spawn_task": lambda name, fn: tasks.spawn(name, fn),
                                    "notify": services.get("notify"),
                                    # волна 24: агент открывает ссылки в
                                    # панели 🌐 (UI забирает из /api/status)
                                    "set_browser_open":
                                        lambda url: state.update(
                                            browser_open_url=str(url)[:2000]),
                                }
                                if name.startswith("mcp_"):
                                    out = mcp.call(name, args)
                                elif plugins.knows(name):
                                    out = plugins.call(name, args, tool_ctx)
                                else:
                                    out = tools_def.execute_tool(name, args, tool_ctx)
                                bump_stat(store, "tools")
                            else:
                                out = "Пользователь отклонил это действие."
                            audit_tool(artifacts_root.parent / "tools_audit.jsonl",
                                       cid, name, args, perm, allowed, out)
                            if out.startswith("Ошибка") and allowed:
                                _fh = services.get("fire_hooks")
                                if _fh:
                                    try:
                                        _fh("tool_error", name + ": "
                                            + out[:120])
                                    except Exception:
                                        pass
                            trace.append({"tool": name, "summary": summary,
                                          "ok": not out.startswith("Ошибка"),
                                          "sec": round(time.time() - _t_tool, 1)})
                            self._sse({"type": "tool", "phase": "result", "id": call_id,
                                       "tool": name, "summary": summary,
                                       "ok": not out.startswith("Ошибка"),
                                       "result": out[:800]})
                            messages.append({"role": "tool", "tool_call_id": call_id,
                                             "content": out[:tools_def.MAX_OUTPUT_CHARS]})
                        text = "".join(chunks)  # уже отстрименный текст между раундами
                        chunks.clear()
                        continue
                    text = res["content"]
                    break
                # модель ушла в вызовы и не дала текста (раунды кончились на
                # analyze_table и т.п.) — пустая реплика хуже явного итога:
                # один финальный проход БЕЗ инструментов, только вывод
                if not text.strip() and not stopped:
                    try:
                        self._sse({"type": "status", "text": "собираю итог…"})
                        fin = self._run_brain(
                            messages + [{"role": "system", "content":
                                "Инструменты отработали. Дай пользователю "
                                "финальный ответ по их результатам: коротко, "
                                "текстом, БЕЗ новых вызовов инструментов. Если "
                                "нужен артефакт (график/файл) — сырой блок ``` "
                                "по протоколу артефактов."}],
                            settings, None, brain, cloud_model,
                            on_token, cancel_event)
                        if (fin.get("content") or "").strip():
                            text = fin["content"]
                    except Exception:
                        pass
                if not text.strip() and not stopped:
                    text = ("Инструменты отработали, но итог не собрался — "
                            "нажми «Заново», и я пересоберу ответ.")
                # «готово!» без блока — модель обещает несуществующий артефакт
                # (скрин владельца: «картинка готова, уже появилась в чате»,
                # а в чате ничего). Один исправительный проход в том же слоте:
                # либо сырой блок по протоколу, либо честный отказ.
                if (not err and not stopped and brain != "cloud"
                        and llama.state == "ready"
                        and re.search(r"вот\s+(твой|ваша|ваши|твоя)|"
                                      r"готов[аоы]\b|появил|вставл|создал|держи",
                                      text, re.IGNORECASE)
                        and "```" not in text and "⟦art:" not in text):
                    try:
                        fixed = (llama.chat_once([
                            {"role": "system", "content":
                                "Твой предыдущий ответ ОБЕЩАЕТ результат "
                                "(«готово», «появилась в чате»), но не содержит "
                                "артефакта. Верни ИСПРАВЛЕННЫЙ ответ целиком: "
                                "либо сырой блок ``` по протоколу артефактов "
                                "(chart/melody/scene3d/svg:/file:), либо честное "
                                "«не могу, потому что …». Без обещаний."},
                            {"role": "user", "content":
                                "Исправь свой ответ:\n" + text[:4000]},
                        ], max_tokens=int(settings.get("n_predict", 2048)),
                           temperature=0.4) or "").strip()
                        # применяем либо блок, либо честный отказ без обещаний
                        if fixed and fixed != text and (
                                "```" in fixed
                                or (len(fixed) > 40 and not re.search(
                                    r"готов[аоы]\b|появил|вставл", fixed,
                                    re.IGNORECASE))):
                            text = fixed
                    except Exception:
                        pass
                # LLM-судья (ИДЕИ_СВЕЖИЕ п.7): черновик уже показан стримом, здесь
                # второй проход переписывает его целиком. Внутри try: слот ещё
                # наш. Только локальный мозг (chat_once умеет только его),
                # только без артефактов — протокол блоков судья легко ломает,
                # и только для больших ответов.
                reflected = False
                if (settings.get("self_reflection") and not stopped and not err
                        and brain != "cloud" and llama.state == "ready"
                        and len(text.strip()) > 400 and chr(96) * 3 not in text):
                    try:
                        self._sse({"type": "status",
                                   "text": "проверяю и переписываю ответ…"})
                        revised = (llama.chat_once([
                            {"role": "system", "content":
                                "Ты — строгий редактор этого же ассистента. Ниже вопрос "
                                "владельца и черновик ответа. Проверь факты, логику и "
                                "полноту, убери воду. Верни УЛУЧШЕННЫЙ ответ ЦЕЛИКОМ, "
                                "тем же языком и форматированием, без объяснений правок. "
                                "Если черновик хорош — верни его почти без изменений."},
                            {"role": "user", "content":
                                "Вопрос: " + (content or "")[:2000]
                                + chr(10) * 2 + "Черновик ответа:" + chr(10)
                                + text[:6000]},
                        ], max_tokens=int(settings.get("n_predict", 2048)),
                           temperature=0.4) or "").strip()
                        # пересокращённый вдвое «финал» — судья отмалчался: оставляем черновик
                        if len(revised) > max(200, len(text) // 3):
                            text = revised
                            reflected = True
                    except Exception:
                        pass  # судья упал — показываем черновик как есть
            except Exception as e:
                err = str(e)
            finally:
                slot_release(state, getattr(self, "_slot_owner", None))

            if err:
                if text.strip() and not private_turn:
                    store.add_message(cid, "assistant", text, stopped=True,
                                      reasoning="".join(reason_chunks),
                                      trace=json.dumps(trace, ensure_ascii=False))
                self._sse({"type": "error", "message": err})
                return
            elapsed = max(time.time() - t0, 0.001)
            if text.strip() and not private_turn:
                parsed = parse_raven_reply(text)
                if not parsed.text.strip():
                    # модель ответила только протокольными блоками (mem/mood) —
                    # пустой пузырь в чате хуже короткого подтверждения
                    parsed.text = "Запомнил." if parsed.memories else "Готово."
                    text = parsed.text
                art_urls = []
                if parsed.artifacts:
                    from raven_protocol import save_artifacts
                    saved = save_artifacts(parsed.artifacts, artifacts_root / cid)
                    for a, s in zip(parsed.artifacts, saved):
                        s["url"] = f"/api/artifact/{cid}/{a.name}"
                        s["content"] = a.content
                        art_urls.append(s)
                memories_added = []
                existing = {m["content"] for m in store.list_memories()}
                for fact in parsed.memories:
                    if fact not in existing:
                        store.add_memory(fact, source="model")
                        memories_added.append(fact)
                        existing.add(fact)
                # картинки из generate_image → строки IMAGE: с HTTP-маршрутом:
                # без этого модель обещает «появилась в чате», а показать её
                # некому (фронт рисует только IMAGE:/YOUTUBE:/URL: строки)
                seen_imgs = []
                for m_ in messages:
                    if m_.get("role") != "tool":
                        continue
                    for mt in re.findall(
                            r"Картинка готова за [\d.,]+с: (.+?image_[\w]+\.png)",
                            m_.get("content") or ""):
                        name = mt.replace(chr(92), "/").rsplit("/", 1)[-1]
                        url = f"/api/screenshots/{name}"
                        if url not in seen_imgs:
                            seen_imgs.append(url)
                if seen_imgs and "IMAGE:" not in parsed.text:
                    parsed.text += chr(10) + chr(10) + chr(10).join(
                        f"IMAGE: {u}" for u in seen_imgs)
                # документы document_create → ссылки в ответе (файлы уже в
                # артефактах беседы, панель их видит сама)
                seen_docs = []
                for m_ in messages:
                    if m_.get("role") != "tool":
                        continue
                    for mt in re.findall(
                            r"Документ готов: (.+?) \(", m_.get("content") or ""):
                        if mt not in seen_docs:
                            seen_docs.append(mt)
                if seen_docs and "/api/artifact/" not in parsed.text:
                    parsed.text += chr(10) + chr(10) + chr(10).join(
                        f"[📄 {d}](/api/artifact/{cid}/"
                        f"{urllib.parse.quote(d)})" for d in seen_docs)

                _reason_sec = (t_reason1 - t_reason0) if t_reason0 else 0.0
                sec_txt = " · ".join(
                    f"{k} {v}" for k, v in sec_tokens.items())
                trace.insert(0, {
                    "tool": "_meta",
                    "summary": ("генерация {} с · мысли {} с ({} симв.) · "
                                "инструментов {} · промпт: {} · всего {} т").format(
                        round(time.time() - t0, 1), round(_reason_sec, 1),
                        len("".join(reason_chunks)), max(0, len(trace) - 1),
                        sec_txt or "-", sys_tokens),
                    "ok": True,
                })
                try:
                    msg = store.add_message(cid, "assistant", parsed.text,
                                            stopped=stopped,
                                            reasoning="".join(reason_chunks),
                                            trace=json.dumps(
                                                trace, ensure_ascii=False))
                    store.touch_conversation(cid)
                except sqlite3.IntegrityError:
                    # диалог удалили, пока I.R. отвечал — терять нечего,
                    # пользователю ошибку тоже не показываем
                    msg = {"id": "deleted", "role": "assistant",
                           "content": parsed.text}
                mood = parsed.mood
                bump_stat(store, "requests")
                bump_stat(store, "tokens", ntok)
                xp = int(store.get_meta("xp", "0")) + 1
                store.set_meta("xp", xp)
                # авто-заголовок диалога силами I.R.
                tasks.spawn("заголовок", generate_title_async,
                            store, llama, cid, state)
                # авто-извлечение фактов (память 2.0)
                if settings.get("auto_memory", True) and not stopped:
                    tasks.spawn("память", auto_extract_memory,
                                store, llama, cid, brain, cloud_model,
                                settings, state)
            elif private_turn:
                msg = {"id": "", "role": "assistant", "content": text,
                       "stopped": stopped}
                art_urls, memories_added, mood = [], [], parsed.mood if text.strip() else "calm"
            else:
                msg, art_urls, memories_added, mood = None, [], [], "calm"
            if (client_gone.is_set() or self._client_gone_now()) and msg:
                try:
                    conv_title = next((c["title"] for c in store.list_conversations()
                                       if c["id"] == cid), cid)
                    state["notifications"].append({
                        "id": "g" + str(time.time()), "title": "I.R. дописал ответ",
                        "text": "Ответ появился в диалоге «" + conv_title + "»",
                        "ts": time.time()})
                except Exception:
                    pass
            try:
                self._sse({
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
                    "reflected": reflected,
                    "ctx": {"used": sys_tokens + tools_tokens + total,
                            "limit": n_ctx},
                    "knowledge_used": knowledge_used,
                    "sources": knowledge_sources,
                    "rounds": _round + 1 if text.strip() else 0,
                })
            except Exception:
                pass  # клиент ушёл — результат уже в базе

    return Handler


def serve(ui_dir: Path, store, llama, state, data_dir: Path, base_dir: Path,
          port=8767):
    from speech import STT, TTS, PiperTTS
    import sd_gen
    asr_worker = speech_mod.AsrWorker(
        Path(base_dir).parent / ".venv-train" / "Scripts" / "python.exe",
        Path(base_dir) / "asr")
    from knowledge import Knowledge
    knowledge = Knowledge(
        db_path=Path(data_dir) / "raven.db",
        llama_dir=Path(base_dir) / "llama",
        embed_dir=Path(base_dir) / "embedding-models",
    )
    from vision import VisionServer
    vision = VisionServer(Path(base_dir) / "llama", Path(base_dir) / "vision-models")
    cfg = store.load_settings()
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
            mcp.stop_all()
    def tg_reply(store_, llama_, knowledge_, chat_id, text):
        """Ответ Telegram-сообщения через мозг (платформенный промпт)."""
        settings_ = store_.load_settings()
        conv_title = f"Telegram · {chat_id}"
        conv = next((c for c in store_.list_conversations()
                     if c["title"] == conv_title), None)
        if not conv:
            conv = store_.create_conversation(conv_title)
        store_.add_message(conv["id"], "user", text)
        history = store_.get_messages(conv["id"])
        sys_text = build_platform_prompt(settings_, store_, text, knowledge_)
        # тот же честный бюджет, что и в диалоге: токены, а не «_symbols * 2»,
        # и системный промпт вычтен до решения, сколько истории оставить
        count = _ctx_counter(llama_)
        budget = max(512, int(settings_.get("n_ctx", 8192))
                     - count(sys_text) - int(settings_.get("n_predict", 2048)))
        picked = []
        total = 0
        for m in reversed(history):
            total += count(m["content"])
            picked.append(m)
            if total > budget:
                break
        picked.reverse()
        messages = [{"role": "system", "content": sys_text}]
        messages += [{"role": m["role"], "content": m["content"]} for m in picked
                     if m["role"] in ("user", "assistant")]
        if llama_.state != "ready":
            return "Мозг ещё просыпается — попробуй через минуту."
        # Один генеративный слот на все входы: иначе сообщение из Telegram
        # стартует параллельно с ответом в окне, и два клиента делят одну
        # модель как повезёт. Очередь здесь короткая: чат в мессенджере
        # переживёт «занято», но не зависший на минуты ответ.
        try:
            res = slot_call(state, conv["id"], lambda: llama_.chat_stream(
                messages, settings_.get("temperature", 0.5),
                settings_.get("top_p", 0.95),
                settings_.get("n_predict", 2048),
                resolve_thinking(settings_.get("thinking", False), text),
                lambda d, k: None, threading.Event(), tools=None),
                wait_s=PLATFORM_WAIT_S)
            if res is None:
                return ("Raven сейчас занят другим запросом — напиши ещё "
                        "раз через минуту.")
            reply = res["content"]
        except Exception as e:
            reply = f"Ошибка мозга: {e}"
        if reply.strip():
            store_.add_message(conv["id"], "assistant", reply)
        return reply or "(пусто)"

    def on_brain_event(text):
        state["notifications"].append(
            {"id": "b" + str(time.time()), "title": "Мозг", "text": text,
             "ts": time.time()})

    llama.on_event = on_brain_event

    def hygiene_loop():
        """Гигиена данных раз в час (первый проход сразу)."""
        hygiene_clean(data_dir)
        while True:
            time.sleep(3600)
            hygiene_clean(data_dir)

    threading.Thread(target=hygiene_loop, daemon=True).start()
    tg_service.apply()
    apply_mcp()

    # ---- планировщик: напоминания, брифинг по расписанию, затухание памяти,
    #      забота о машине, мониторинг папок ----
    import scheduler as scheduler_mod

    def alert_owner(title, text):
        """Уведомить владельца: очередь UI + тост (если не выключены)."""
        state["notifications"].append(
            {"id": "a" + str(time.time()), "title": title, "text": text,
             "ts": time.time()})
        if len(state["notifications"]) > 300:
            del state["notifications"][:-200]
        if store.load_settings().get("os_toasts", True):
            scheduler_mod.windows_toast(title, text)

    artifacts_root_serve = Path(data_dir) / "artifacts"
    # единый реестр плагинов: его же получают планировщик (бэкап) и
    # make_handler (маршруты) — пересканирование видно всем
    plugins_serve = plugins_mgr.Plugins(Path(data_dir).parent / "plugins")


    # ---- миссии: полноценный агентный ход по расписанию ----
    def run_mission(mission):
        """Миссия = ход с инструментами в беседе «Миссии».

        Запускается через собственный /api/chat — вся агентная обвязка
        (инструменты, секции, артефакты, очередь) работает как для
        владельца, дублировать цикл не нужно.
        """
        try:
            conv = next((c for c in store.list_conversations()
                         if c["title"] == "Миссии"), None)
            if not conv:
                conv = store.create_conversation("Миссии")
            cid = conv["id"]
            store.add_message(cid, "user", "🎭 " + mission["text"])
            base = f"http://127.0.0.1:{port}"
            req = urllib.request.Request(
                base + "/api/chat", method="POST",
                data=json.dumps({"conversation_id": cid,
                                 "content": mission["text"]}).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "Origin": base})
            reply = []
            with urllib.request.urlopen(req, timeout=3600) as r:
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    ev = json.loads(line[5:].strip())
                    if ev.get("type") == "token":
                        reply.append(ev.get("text", ""))
                    elif ev.get("type") == "done":
                        break
            head = "".join(reply).strip()[:160]
            alert_owner("🎭 Миссия выполнена",
                        mission["text"][:80] + (" — результат в беседе "
                                                "«Миссии»: " + head
                                                if head else
                                                " — результат в беседе «Миссии»"))
        except Exception as e:
            alert_owner("🎭 Миссия не удалась",
                        mission["text"][:80] + ": " + str(e)[:120])

    def check_missions():
        import calendar
        due = store.missions_due(time.strftime("%H:%M"),
                                 calendar.weekday(*time.localtime()[:3]))
        for m in due:
            store.missions_set_last_run(m["id"])
            tasks.spawn(f"миссия: {m['text'][:40]}", run_mission, m)
        return len(due)

    # ---- хуки «когда… — сделай…»: события → действия ----
    def fire_hooks(event, detail=""):
        """Выполнить хуки события. mission — фоном как полноценный ход."""
        try:
            hooks = store.hooks_for_event(event, detail)
        except Exception:
            return 0
        for h in hooks:
            try:
                if h["action"] == "notify":
                    alert_owner("🪝 Хук: " + h["event"],
                                h["action_text"][:160])
                elif h["action"] == "memory":
                    store.add_memory(h["action_text"], source="hook")
                    alert_owner("🪝 Хук: запомнил", h["action_text"][:160])
                elif h["action"] == "mission":
                    tasks.spawn(f"хук-миссия: {h['action_text'][:40]}",
                                run_mission, {"text": h["action_text"]})
                    alert_owner("🪝 Хук: миссия запущена",
                                h["action_text"][:160])
            except Exception:
                pass
        return len(hooks)

    scheduler_mod.start(
        store, llama,
        fire_due=lambda: collect_due_reminders(store, state),
        compose_briefing=compose_briefing,
        notify=alert_owner,
        data_dir=Path(data_dir),
        backup_build=lambda: build_backup_bytes(store, artifacts_root_serve,
                                                state, plugins=plugins_serve),
        compose_day_summary=compose_day_summary,
        check_missions=check_missions)

    # хук «когда Raven стартует — …» (кулдаун решает, что не каждый старт)
    try:
        fire_hooks("startup")
    except Exception:
        pass

    # ---- мониторинг сайтов: запускается только если владелец просил ----
    # (правила в настройках; пусто = поток просто спит)
    import site_watch as site_watch_mod
    site_watch_mod.start(alert_owner, store.load_settings)

    import musicgen as musicgen_mod
    import triposr as triposr_mod



    services = {
        "artifacts": Path(data_dir) / "artifacts",
        "tts": TTS(Path(data_dir) / "tts_cache"),
        "piper": PiperTTS(Path(data_dir).parent / "piper",
                          Path(data_dir) / "tts_cache"),
        "asr": asr_worker,
        "sd": sd_gen.SD(Path(data_dir).parent / "sd",
                        Path(data_dir) / "screenshots"),
        "musicgen": musicgen_mod.MusicGen(Path(data_dir).parent / "musicgen"),
        "triposr": triposr_mod.TripoSR(Path(data_dir).parent / "triposr"),
        "attachments": Path(data_dir) / "attachments",
        "plugins": plugins_serve,
        "stt": STT(Path(data_dir).parent / "whisper-models"),
        "knowledge": knowledge,
        "vision": vision,
        "shots_dir": Path(data_dir) / "screenshots",
        "tg": tg_service,
        "mcp": mcp,
        "tg_reply": tg_reply,
        "apply_mcp": apply_mcp,
        "notify": alert_owner,
        "fire_hooks": fire_hooks,
    }
    # OCR ленивый и необязательный: сбой инициализации не должен ронять старт
    try:
        import ocr as ocr_mod
        services["ocr"] = ocr_mod.WindowsOCR(Path(data_dir))
    except Exception as e:
        log.warning("OCR недоступен: %s", e)
    handler = make_handler(ui_dir, store, llama, state, services)

    def bind_server(bind_port):
        """Сокет на 127.0.0.1 или (LAN-режим) на всех интерфейсах."""
        cfg = store.load_settings()
        if cfg.get("lan_enabled"):
            state["lan_ips"] = local_ips()
            host = "0.0.0.0"
            log.info("LAN-доступ включён: адреса %s, порт %s",
                     ", ".join(sorted(state["lan_ips"])) or "?", bind_port)
        else:
            state["lan_ips"] = set()
            host = "127.0.0.1"
        srv = ThreadingHTTPServer((host, bind_port), handler)
        srv.daemon_threads = True
        return srv

    def start_serving(srv):
        threading.Thread(target=srv.serve_forever, daemon=True,
                         name="raven-http").start()

    httpd = bind_server(port)
    start_serving(httpd)
    state["httpd"] = httpd

    def rebind_http():
        """
        Перепривязать сокет после включения/выключения LAN — Raven
        перезапускать не нужно. Уже идущие ответы дочитываются в своих
        (daemon-)потоках старого сервера: закрытие слушающего сокета живые
        соединения не рвёт.
        """
        nonlocal httpd
        old = httpd
        old.shutdown()
        old.server_close()
        httpd = bind_server(port)
        start_serving(httpd)
        state["httpd"] = httpd

    state["rebind_http"] = rebind_http
    return httpd, knowledge, vision, tg_service, mcp
