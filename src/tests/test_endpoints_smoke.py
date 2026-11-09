# -*- coding: utf-8 -*-
"""
Smoke-обход всех эндпоинтов локального сервера.

Смысл не в бизнес-логике (её проверяют остальные файлы), а в целом классе
поломок: маршрут переименовали или удалили, а UI зовёт его дальше; обработчик
падает в 500 на правильных аргументах; фронт и бэк разошлись в именах. Каждый
тест стучится в живой HTTP-сервер с правильным Origin и минимально валидным
телом и требует ответа не 404 и не 500.
"""
import json
import re
import urllib.parse
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parent.parent
SHOT = "screenshot_test.png"


# ---------- контракт имён: UI и бэкенд говорят об одних маршрутах ----------
def test_каждая_ссылка_ui_существует_в_бэкенде():
    """
    app.js зовёт /api/restart-brain. В прошлом поколении кода бэкенд отдавал
    /api/restart — и кнопка «Перезапустить мозг» работала бы на 404. Такой
    разрыв не виден ни в одном юнит-тесте: обе стороны по отдельности валидны.
    """
    backend_src = (MODULE_ROOT / "backend.py").read_text(encoding="utf-8")
    served = set(re.findall(r"""[('"](/(?:api|v1)/[A-Za-z0-9_/-]*)""", backend_src))
    assert served, "не смог разобрать маршруты backend.py"

    called = set()
    for js in sorted((MODULE_ROOT / "ui").glob("*.js")):
        text = js.read_text(encoding="utf-8")
        called |= set(re.findall(r"""[`'"](/(?:api|v1)/[A-Za-z0-9_/-]*)""", text))
    assert called, "не нашёл ни одного вызова API в UI"

    def exists(p):
        return p in served or any(s.endswith("/") and p.startswith(s)
                                  for s in served)

    dead = sorted(p for p in called if not exists(p))
    assert not dead, f"UI зовёт маршруты, которых бэкенд не знает: {dead}"


# ---------- живой обход ----------
GET_OK = [
    "/api/status",
    "/api/conversations",
    "/api/tts/voices",
    "/api/memories",
    "/api/reminders",
    "/api/v14/pairs",
    "/api/tg/status",
    "/api/mcp/status",
    "/api/plugins",
    "/api/notifications?since=0",
    "/api/search?q=test",
    "/api/stats",
    "/api/profile",
    "/api/knowledge",
    "/api/settings",
    "/api/heartbeat",
    "/api/memory_graph",
    "/api/backup",
    "/api/fs/list",
    "/api/models",
]

POST_OK = [
    ("/api/conversations", {"title": "smoke"}),
    ("/api/memories", {"content": "любит tests"}),
    ("/api/reminders", {"text": "smoke", "at": "2030-01-01T09:00"}),
    ("/api/notifications", {}),
    ("/api/feedback", {"vote": 1, "message_id": "m1",
                       "conversation_id": "c1", "answer_length": 100}),
    ("/api/stats", {}),
    ("/api/search", {}),
    ("/api/capture", {"text": "заметка"}),
    ("/api/profile", {}),
    ("/api/knowledge/search", {"query": "раз"}),
    ("/api/project", {"path": str(MODULE_ROOT)}),
    ("/api/settings", {"settings": {"temperature": 0.4}}),
    ("/api/hygiene", {}),
    ("/api/memory_consolidate", {}),
    ("/api/v14/build", {}),
    ("/api/v14/save", {}),
    ("/api/tg/status", {}),
    ("/api/mcp/status", {}),
    ("/api/plugins", {}),
    ("/api/import", {"memories": [{"content": "импорт"}]}),
    ("/api/tts", {"text": "привет", "rate": 0}),
    ("/api/stop", {}),
    ("/api/restart-brain", {}),
    ("/api/wake_state", {"on": False}),
    ("/api/perspectives", {"content": "smoke вопрос"}),
    ("/api/srs/enroll", {}),
    ("/api/srs/quiz", {}),
    ("/api/pick-folder", {"dry": True}),
    ("/api/messages/delete", {"id": "нет-такого"}),
    ("/api/skills/import", {"path": "L:" + chr(92) + "нет-такой"}),
    ("/api/db_check", {}),
    # неизвестный источник → 400 (не трогаем реальные артефакты)
    ("/api/save-file", {"url": "/api/нет-такого/x", "dir": "L:" + chr(92) + "нет-такой"}),
    ("/api/missions", {"text": "smoke-миссия", "time": "99:99"}),   # 400 по времени
    ("/api/missions/delete", {"id": "нет-такого"}),                  # 400
    ("/api/missions/toggle", {"id": "нет-такого"}),                  # 400
    # без токена — честный 400 «OAuth-токен не задан», до сети не доходит
    # (бизнес-логика с подставным облаком — в test_webdav)
    ("/api/webdav/test", {}),                                        # 400
    ("/api/webdav/backup_now", {}),                                  # 400
]

# маршруты, которые smoke осознанно не трогает, — и почему
SKIPPED = {
    "/api/chat": "SSE-стрим; проверен в test_regressions_wave0",
    "/v1/models": "под ключом; проверен в test_origin_gate",
    "/v1/chat/completions": "OpenAI-совместимый вход; проверен в test_origin_gate",
    "/api/approve": "нужен живой висящий approval; проверен в test_origin_gate",
    "/api/briefing": "нужна настройка города; проверен в test_regressions_wave0",
    "/api/ab": "гоняет модель дважды; проверен руками в волне 5",
    "/api/stt": "принимает raw-wav, а не JSON",
    "/api/voice_memo": "принимает raw-wav, а не JSON",
    "/api/attach": "multipart-загрузка файла",
    "/api/attach_path": "требует файл на диске; проверен в test_origin_gate",
    "/api/knowledge": "route_knowledge_upload читает raw-тело с X-Filename",
    "/api/knowledge/url": "ходит в интернет — тест не должен",
    "/api/restore": "raw-zip + X-Confirm; проверен в test_backup_restore",
    "/api/shutdown": "выключает приложение",
    "/api/artifact/": "отдаёт файл артефакта по имени",
    "/api/srs/answer": "нужна живая карточка SRS; проверен в test_srs_telegram",
}

# префиксные маршруты — их проверяют тесты с id в пути и цепочка озвучки
PREFIX_OK = {"/api/conversations/", "/api/artifacts/", "/api/export/",
             "/api/screenshots/", "/api/v14/pairs/", "/api/memories/",
             "/api/reminders/", "/api/knowledge/", "/api/tts_file/"}


def _seed(env):
    """Свежие данные для маршрутов с параметром в пути."""
    from types import SimpleNamespace
    env.store.save_settings({"platform_key": "test-key"})
    cid = env.store.create_conversation("smoke")["id"]
    env.store.add_message(cid, "user", "привет")
    last = env.store.add_message(cid, "assistant", "здравствуй")
    mid = env.store.add_memory("Пользователь любит кофе")["id"]
    rid = env.store.reminders_add("позвонить", at="2030-01-01T09:00")["id"]
    shots = Path(env.services["shots_dir"])
    shots.mkdir(parents=True, exist_ok=True)
    (shots / SHOT).write_bytes(b"\x89PNG\r\n\x1a\n")
    return SimpleNamespace(cid=cid, mid=mid, rid=rid, msg=last["id"])


def test_каждый_get_эндпоинт_отвечает(env, api):
    _seed(env)
    bad = []
    for path in GET_OK:
        code, body, _ = api(path)
        if code in (404, 500):
            bad.append((path, code, body[:200]))
    assert not bad, f"мёртвые или падающие GET: {bad}"


def test_каждый_post_эндпоинт_отвечает(env, api):
    _seed(env)
    bad = []
    for path, body in POST_OK:
        code, text, _ = api(path, method="POST", body=body)
        if code in (404, 500):
            bad.append((path, code, text[:200]))
    assert not bad, f"мёртвые или падающие POST: {bad}"


def test_каждый_маршрут_с_id_в_пути_отвечает(env, api):
    d = _seed(env)
    env.state["v14_pairs"] = [{"messages": [{"role": "user", "content": "а"},
                                            {"role": "assistant", "content": "б"}]}]
    cases = [
        ("GET", f"/api/conversations/{d.cid}", None),
        ("GET", f"/api/artifacts/{d.cid}", None),
        ("GET", f"/api/export/{d.cid}", None),
        ("GET", f"/api/screenshots/{SHOT}", None),
        # вычёркивание пары датасета — мутация: раньше жила в GET, и чужая
        # вкладка (запрос без Origin) могла удалить её простым <img>
        ("DELETE", "/api/v14/pairs/0", None),
        ("POST", f"/api/conversations/{d.cid}/fork", {"message_id": d.msg}),
        ("POST", f"/api/conversations/{d.cid}/folder", {"folder": "x"}),
        ("POST", f"/api/conversations/{d.cid}/truncate", {"after_id": d.msg}),
        ("DELETE", f"/api/memories/{d.mid}", None),
        ("DELETE", f"/api/reminders/{d.rid}", None),
        ("DELETE", "/api/knowledge/1", None),
        ("DELETE", f"/api/conversations/{d.cid}", None),
    ]
    bad = []
    for method, path, body in cases:
        code, text, _ = api(path, method=method, body=body)
        if code in (404, 500):
            bad.append((method, path, code, text[:200]))
    assert not bad, f"мёртвые или падающие маршруты с id: {bad}"


def test_озвучка_отдаёт_файл(env, api):
    """Цепочка /api/tts → /api/tts_file/<name>: url из одного места должен
    открываться в другом, иначе озвучка молчит, а ошибок никто не видит."""
    code, text, _ = api("/api/tts", method="POST", body={"text": "привет"})
    assert code == 200, f"/api/tts → {code}: {text[:200]}"
    url = json.loads(text)["url"]
    code2, _, _ = api(url)
    assert code2 == 200, f"{url} → {code2}"


def test_несуществующий_эндпоинт_отдаёт_404_а_не_500(env, api):
    for method in ("GET", "POST", "DELETE"):
        code, _, _ = api("/api/no_such_route", method=method,
                         body={} if method == "POST" else None)
        assert code == 404, f"{method} → {code}"
    # пустой хвост у /api/conversations/ — тоже 404, а не «диалог с id=""»
    code, _, _ = api("/api/conversations/")
    assert code == 404, f"/api/conversations/ → {code}"


def test_мусорный_параметр_в_пути_не_роняет_сервер(env, api):
    """
    DELETE /api/knowledge/abc делал int("abc") → ValueError → 500. Падение от
    кривой ссылки — не внутренняя ошибка сервера, а плохой запрос клиента.
    """
    for method, path in (("DELETE", "/api/knowledge/abc"),
                         ("DELETE", "/api/reminders/abc"),
                         ("GET", "/api/screenshots/not-a-screenshot.txt"),
                         ("GET", "/api/tts_file/zzzz.wav")):
        code, text, _ = api(path, method=method)
        assert code in (400, 404), f"{method} {path} → {code}: {text[:120]}"


def test_статика_ui_раздаётся(env, api):
    for path in ("/", "/app.js", "/vendor.js", "/i18n.js", "/style.css"):
        code, _, _ = api(path)
        assert code == 200, f"{path} → {code}"


def test_smoke_не_забывает_новые_маршруты():
    """
    Таблицы выше устаревают молча: эндпоинт добавили, а тест о нём не знает.
    Сверяем литералы маршрутов (точные и с префиксом) с покрытием:
    проверенные здесь + осознанно пропущенные с причиной.
    """
    backend_src = (MODULE_ROOT / "backend.py").read_text(encoding="utf-8")
    literals = set(re.findall(r'path == "(/(?:api|v1)/[A-Za-z0-9_/-]*)"', backend_src))
    prefixes = set(re.findall(r'path\.startswith\("(/(?:api|v1)/[A-Za-z0-9_/-]*)"\)',
                              backend_src))
    covered = {urllib.parse.urlparse(p).path for p in GET_OK}
    covered |= {p for p, _ in POST_OK}
    covered |= set(SKIPPED) | PREFIX_OK
    # "/api/" — префикс привратника в _api_gate, а не маршрут
    missed = sorted((literals | prefixes) - covered - {"/api/"})
    assert not missed, f"эндпоинты без smoke-проверки: {missed}"

    # пропуск «на всякий случай» хуже пропуска с причиной: если маршрута больше
    # нет, запись в SKIPPED должна быть убрана, а не вечно врать о покрытии
    stale = sorted(p for p in SKIPPED
                   if p not in literals
                   and not any(p == s or (s.endswith("/") and p.startswith(s))
                               for s in (literals | prefixes)))
    assert not stale, f"в SKIPPED висят маршруты, которых в бэкенде нет: {stale}"
