# -*- coding: utf-8 -*-
"""
Фикстуры регрессионных тестов Raven.

Идея: поднимать НАСТОЯЩИЙ HTTP-бэкенд на эфемерном порту с подставным
«мозгом», а не вызывать обработчики в вакууме. Половина найденных в волне 0
багов (чужой Origin, теряющиеся настройки, кривые ключи брифинга) видна
только когда запрос идёт через реальный сокет и реальный JSON.
"""
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

SRC = Path(__file__).resolve().parent.parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import backend           # noqa: E402
import db                # noqa: E402
import tasks             # noqa: E402


class FakeLlama:
    """
    Заглушка LlamaManager. Отдаёт заранее заготовленные ответы, чтобы можно
    было пройти агентский цикл (tool_calls → подтверждение → результат) без
    настоящей модели.
    """

    def __init__(self):
        self.state = "ready"
        self.detail = ""
        self.backend_kind = "vulkan"
        self.gpu_used = True
        self.on_event = None
        self.script = []          # список ответов по одному на вызов
        self.calls = []           # чем они были вызваны (для ассертов)
        self.tokenize = True      # /tokenize доступен
        self.chars_per_token = 3.0  # «токенизация» заглушки
        self.gate = None          # Event: держать «мозг» занятым для тестов очереди
        self.gate_timeout = 20

    def count_tokens(self, text):
        if not self.tokenize or not text:
            return None
        return max(1, int(len(text) / self.chars_per_token))

    def find_model(self, preferred=""):
        return Path(preferred) if preferred else Path("ir-test.gguf")

    def _next(self, messages, tools, kind="stream"):
        # kind обязателен: за один чат модель дёргают несколько мест — ответ,
        # сводка истории, заголовок, память. Без метки calls[-1] — лотерея,
        # какой из них увидит тест (и она регулярно выпадала по-разному)
        self.calls.append({"messages": messages, "tools": tools, "kind": kind})
        if self.script:
            return self.script.pop(0)
        return {"content": "готово", "tool_calls": [], "stopped": False,
                "thinking": ""}

    def last(self, kind="stream"):
        """Последний вызов модели нужного вида (или пустой dict)."""
        for call in reversed(self.calls):
            if call.get("kind") == kind:
                return call
        return {}

    def _hold(self):
        """Тест держит модель занятой: без поднятого gate отвечаем вечно."""
        if self.gate is not None and not self.gate.wait(self.gate_timeout):
            raise TimeoutError("gate не поднят — тест оставил модель занятой")

    def chat_stream(self, messages, temperature, top_p, n_predict, thinking,
                    on_token, cancel_event, tools=None):
        self._hold()
        self.last_thinking = thinking  # thinking-чип: override на сообщение
        res = self._next(messages, tools)
        if res.get("reasoning") and on_token:
            on_token(res["reasoning"], "reasoning")
        text = res.get("content") or ""
        if text and on_token:
            on_token(text, "")
        return {**{"stopped": False, "tool_calls": [], "thinking": ""}, **res}

    def chat_once(self, messages, max_tokens=256, temperature=0.5):
        self._hold()
        return self._next(messages, None, kind="once").get("content", "")

    def restart_async(self, settings):
        self.calls.append({"restart": True})



class FakeKnowledge:
    semantic = False

    def __init__(self):
        self.docs = []
        self.names = set()
        self.added = []  # (name, text) — для проверки OCR-проводки

    def search(self, query, limit=6, top_k=6):
        return []

    def doc_count(self):
        # настоящая Knowledge возвращает словарь {"docs": …, "chunks": …}
        return {"docs": len(self.docs), "chunks": 0}

    def add_document(self, name, text):
        self.added.append((name, text))
        self.names.add(name)
        if not hasattr(self, "_id_seq"):
            self._id_seq = 0
            self._id_map = {}
        self._id_seq += 1
        self._id_map[name] = self._id_seq
        return {"id": self._id_seq, "name": name, "chunks": 1}

    def find_document(self, name):
        # docs — список для doc_count; имена дублируем отдельно
        return 1 if name in self.names else None

    def doc_text(self, doc_id):
        return next((t for n, t in self.added
                     if self._id_map.get(n) == doc_id), "")

    def list_documents(self):
        return [{"id": self._id_map.get(n, i + 1), "name": n, "size": len(t),
                 "chunks": 1, "added_at": 0}
                for i, (n, t) in enumerate(self.added)]

    def delete_document(self, doc_id):
        return {"ok": True}

    def rank_memories(self, query, memories, top_k=10):
        return list(memories)[:top_k]


class FakeMCP:
    def __init__(self):
        self.clients = {}
        self.tool_map = {}

    def get_tools_schema(self):
        return []

    def apply_config(self, raw):
        return {"servers": 0, "tools": 0, "errors": []}

    def call(self, *a, **k):
        return "пусто"

    def stop_all(self):
        return None


class FakeTG:
    def status(self):
        return {"running": False, "username": ""}

    def apply(self):
        return None


class FakeTTS:
    """Пишет настоящий wav-файл в tts_cache, чтобы /api/tts_file/ тоже работал."""

    def __init__(self, cache_dir=None):
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.ok = False

    def synth_to_file(self, text, voice="", rate=0):
        if self.cache_dir is None:
            return None
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        name = "%020x.wav" % (abs(hash((text, voice, rate))) & (16 ** 20 - 1))
        out = self.cache_dir / name
        out.write_bytes(b"RIFF....WAVEfmt ")
        return out


class FakeSTT:
    def transcribe(self, *a, **k):
        return {"text": "", "error": "заглушка"}


class FakeOCR:
    """ocr.WindowsOCR: тест решает, что «распознал» скан."""

    def __init__(self):
        self.result = None

    def pdf_text(self, *a, **k):
        return self.result

    def pdf_text_from_bytes(self, *a, **k):
        return self.result


@pytest.fixture()
def store(tmp_path):
    return db.Store(tmp_path / "data")


@pytest.fixture()
def llama():
    return FakeLlama()


@pytest.fixture()
def services(tmp_path):
    art = tmp_path / "data" / "artifacts"
    art.mkdir(parents=True, exist_ok=True)
    cache = tmp_path / "data" / "tts_cache"
    return {
        "artifacts": art,
        "plugins_dir": tmp_path / "plugins",
        "tts": FakeTTS(cache),
        "piper": FakeTTS(cache),
        "stt": FakeSTT(),
        "knowledge": FakeKnowledge(),
        "vision": type("V", (), {"status": lambda self: {"ready": False}})(),
        "shots_dir": tmp_path / "data" / "screenshots",
        "sd": None,
        "attachments": tmp_path / "data" / "attachments",
        "asr": None,
        "ocr": FakeOCR(),
        "tg": FakeTG(),
        "mcp": FakeMCP(),
        "tg_reply": lambda s, l, k, cid, text: "",
        "apply_mcp": lambda: None,
    }


@pytest.fixture()
def gate():
    """Поднимаемая «модель занята»: тест держит слот столько, сколько надо."""
    ev = threading.Event()
    ev.set()
    return ev


@pytest.fixture()
def env(tmp_path, store, llama, services):
    """Живой бэкенд на эфемерном порту; отдаёт реальный ui/."""
    state = {
        "version": "test",
        "heartbeat": 0.0,
        "generating": False,
        "cancel": threading.Event(),
        "shutdown": False,
        "pending": {},
        "notifications": [],
        "v14_pairs": [],
    }
    backend.gen_state_fill(state)   # очередь к модели живёт в том же state
    handler = backend.make_handler(SRC / "ui", store, llama, state, services)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        yield SimpleNamespace(port=httpd.server_address[1], state=state,
                              httpd=httpd, llama=llama, store=store,
                              services=services)
    finally:
        state["pending"].clear()
        # недочитанные фоновые задачи этого теста не должны доезжать до
        # следующего: база к этому моменту уже закрыта
        tasks.cancel_all()
        httpd.shutdown()
        httpd.server_close()
        t.join(timeout=3)


@pytest.fixture()
def server(env):
    return env.port


@pytest.fixture()
def api(env):
    """Хендер HTTP-клиента с управляемым Origin — суть проверок привратника."""

    def call(path, method="GET", body=None, origin="same", headers=None,
             timeout=15):
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{env.port}{path}", data=data, method=method)
        if origin == "same":
            req.add_header("Origin", f"http://127.0.0.1:{env.port}")
        elif origin is not None:
            req.add_header("Origin", origin)
        req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                # часть эндпоинтов отдаёт бинарь (zip бэкапа, png, wav)
                return (resp.status, resp.read().decode("utf-8", "replace"),
                        dict(resp.headers))
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)

    return call



@pytest.fixture()
def code():
    """Исходники модулей бэкенда — для статических контрактов."""
    out = {}
    for f in sorted(SRC.glob("*.py")):
        out[f.name] = f.read_text(encoding="utf-8")
    for f in sorted((SRC / "ui").glob("*.js")):
        out["ui/" + f.name] = f.read_text(encoding="utf-8")
    out["ui/index.html"] = (SRC / "ui" / "index.html").read_text(encoding="utf-8")
    # css — часть контракта: класс, которого нет в стидах, это невидимка
    out["ui/style.css"] = (SRC / "ui" / "style.css").read_text(encoding="utf-8")
    return out
