# -*- coding: utf-8 -*-
"""
UI E2E на ГОНКИ РЕНДЕРА: Playwright + Edge против ИЗОЛИРОВАННОГО бэкенда.

Отличие от ui_e2e.py: бэкенд поднимается В ЭТОМ ПРОЦЕССЕ (FakeLlama,
временный каталог данных, эфемерный порт) — живой Raven не нужен,
VRAM не занимается, база владельца не трогается. Медленные ответы,
из-за которых гонки видны, изображает САМ СЕРВЕР (подкласс хендлера
спит в потоке запроса) — перехват на стороне браузера не годится:
в sync-режиме Playwright он блокирует клики и не даёт настоящей
параллельности.

Покрывает (роадмап п. 9, ТЕХДОК §14):
  1. подсветка проекта гаснет при выборе общего чата — регресс 1.36.1
     (класс active застывал с прошлого рендера, пока летел /api/project);
  2. перекрытие лент при быстрой смене чатов (защита convSeq в
     selectConversation);
  3. перекрытие /api/project при быстрой смене чатов — просроченный ответ
     не должен выставлять project_dir чужого чата.

Запуск:
    pip install playwright   (браузер не нужен — channel="msedge")
    python src/tools/ui_e2e_races.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

SRC = Path(__file__).resolve().parent.parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import backend           # noqa: E402
import db                # noqa: E402
import tasks             # noqa: E402
from tests.conftest import (   # noqa: E402
    FakeLlama, FakeKnowledge, FakeMCP, FakeOCR, FakeSTT, FakeTG, FakeTTS,
)

from playwright.sync_api import sync_playwright   # noqa: E402


# ---------- «медленный сервер»: имитация занятого диска/сети --------------

class SlowServer:
    """Сценарий управляет: arm(подстрока пути, секунд) — следующий запрос,
    чей путь содержит подстроку, спит в СВОЁМ потоке перед обработкой."""

    def __init__(self):
        self.rules = {}

    def arm(self, pattern, seconds):
        self.rules[pattern] = seconds

    def reset(self):
        self.rules.clear()

    def delay_for(self, path):
        return max((sec for pat, sec in self.rules.items() if pat in path),
                   default=0.0)


# ---------- изолированный бэкенд (та же сборка, что в тестах pytest) ------

def boot_backend():
    tmp = Path(tempfile.mkdtemp(prefix="raven-ui-races-"))
    proj = tmp / "проект-races"
    proj.mkdir()
    (proj / "заметка.md").write_text("тестовая папка", encoding="utf-8")

    slow = SlowServer()
    store = db.Store(tmp / "data")
    (tmp / "data" / "artifacts").mkdir(parents=True, exist_ok=True)
    cache = tmp / "data" / "tts_cache"
    services = {
        "artifacts": tmp / "data" / "artifacts",
        "plugins_dir": tmp / "plugins",
        "tts": FakeTTS(cache),
        "piper": FakeTTS(cache),
        "stt": FakeSTT(),
        "knowledge": FakeKnowledge(),
        "vision": type("V", (), {"status": lambda self: {"ready": False}})(),
        "shots_dir": tmp / "data" / "screenshots",
        "sd": None,
        "attachments": tmp / "data" / "attachments",
        "asr": None,
        "ocr": FakeOCR(),
        "tg": FakeTG(),
        "mcp": FakeMCP(),
        "tg_reply": lambda s, l, k, cid, text: "",
        "apply_mcp": lambda: None,
    }
    state = {
        "version": "1.36.1-races", "heartbeat": 0.0, "generating": False,
        "cancel": threading.Event(), "shutdown": False,
        "pending": {}, "notifications": [], "v14_pairs": [],
    }
    backend.gen_state_fill(state)
    handler = backend.make_handler(SRC / "ui", store, FakeLlama(),
                                   state, services)

    class SlowHandler(handler):
        slow_server = slow

        def _maybe_delay(self):
            sec = self.slow_server.delay_for(self.path)
            if sec:
                time.sleep(sec)

        def do_GET(self):
            self._maybe_delay()
            return super().do_GET()

        def do_POST(self):
            self._maybe_delay()
            return super().do_POST()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    env = SimpleNamespace(port=httpd.server_address[1], state=state,
                          httpd=httpd, thread=t, tmp=tmp, proj=str(proj),
                          slow=slow)
    # агентские папки: только наша временная «проект-races»
    call(env, "/api/settings", method="POST",
         body={"settings": {"agent_roots": str(proj)}})
    return env


def call(env, path, method="GET", body=None):
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}{path}", data=data, method=method)
    req.add_header("Origin", f"http://127.0.0.1:{env.port}")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode("utf-8", "replace")


# ---------- расстановка данных ДО открытия браузера -----------------------

def seed_conversations(env):
    """Два чата с сообщениями (перекрытие лент) + чат проекта и общий."""
    for name, q, a in (("e2e-race-А", "вопрос-А", "маркер-ответ-А"),
                       ("e2e-race-Б", "вопрос-Б", "маркер-ответ-Б")):
        call(env, "/api/import", method="POST", body={
            "name": name, "type": "personal_chat",
            "messages": [
                {"type": "message", "date": "2026-01-01T10:00:00",
                 "out": True, "text": q},
                {"type": "message", "date": "2026-01-01T10:01:00",
                 "out": False, "text": a},
            ]})
    call(env, "/api/conversations", method="POST",
         body={"title": "e2e-проект-чат"})
    call(env, "/api/conversations", method="POST",
         body={"title": "e2e-общий-чат"})
    lst = json.loads(call(env, "/api/conversations"))["conversations"]
    ids = {}
    for c in lst:
        tt = c.get("title") or ""
        for key, frag in (("A", "e2e-race-А"), ("B", "e2e-race-Б"),
                          ("P", "e2e-проект-чат"),
                          ("G", "e2e-общий-чат")):
            if frag in tt:
                ids[key] = c["id"]
        if "e2e-проект-чат" in tt:
            call(env, f"/api/conversations/{c['id']}/folder",
                 method="POST", body={"folder": env.proj})
    missing = {"A", "B", "P", "G"} - set(ids)
    if missing:
        raise RuntimeError("не создались чаты: " + ", ".join(sorted(missing)))
    return ids


# ---------- сценарии -------------------------------------------------------

def main():
    # CI-консоль Windows — charmap: кириллические проверки рвут вывод
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    env = boot_backend()
    ids = seed_conversations(env)
    base = f"http://127.0.0.1:{env.port}"
    ok = []

    def check(name, cond):
        ok.append((name, bool(cond)))
        print(("OK  " if cond else "FAIL") + " " + name, flush=True)

    try:
        with sync_playwright() as pw:
            # локально — системный Edge (по умолчанию); на CI — бандл
            # Chromium (RAVEN_RACES_BROWSER=""): детерминированная версия
            browser = pw.chromium.launch(
                channel=os.environ.get("RAVEN_RACES_BROWSER", "msedge")
                or None, headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 860})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)[:150]))
            page.goto(base + "/", wait_until="domcontentloaded",
                      timeout=30000)
            page.wait_for_selector("#loadingOverlay.hidden",
                                   state="attached", timeout=60000)
            page.wait_for_timeout(800)

            row = lambda cid: page.locator(f'.conv[data-cid="{cid}"]').first
            settle = lambda expr: page.wait_for_function(expr, timeout=12000)

            def click_wait_request(cid, url_frag, tries=3):
                """Клик по чату до УСПЕШНОГО старта запроса. На медленном
                раннере клик иногда уходит в отвязанный узел (DOM пересобрал
                сайдбар) — событие теряется, запрос не стартует. Слушатель
                вешается ДО клика; клик ретраится до 3 раз."""
                for attempt in range(tries):
                    flag = {"got": False}

                    def _catch(r, _frag=url_frag, _f=flag):
                        if _frag in r.url:
                            _f["got"] = True
                    page.on("request", _catch)
                    try:
                        row(cid).click(timeout=8000)
                    except Exception:
                        pass
                    for _ in range(20):
                        if flag["got"]:
                            break
                        page.wait_for_timeout(250)
                    page.remove_listener("request", _catch)
                    if flag["got"]:
                        return
                dump_state(f"запрос {url_frag} не стартовал после "
                           f"{tries} кликов")
                raise RuntimeError("клик не породил запрос: " + url_frag)

            def dump_state(when):
                d = page.evaluate("""() => ({
                    currentId: state.currentId,
                    project_dir: state.settings.project_dir,
                    agent_roots: state.settings.agent_roots,
                    convs: state.conversations.map(
                        (c) => [c.id.slice(0, 6), c.folder]),
                    errors,
                })""")
                print(f"ДИАГНОСТИКА {when}:\n"
                      + json.dumps(d, ensure_ascii=False, indent=1),
                      flush=True)

            api_seen = []
            page.on("response", lambda r: api_seen.append(
                f"{r.status} {r.request.method} "
                f"{r.url.split('/api/')[-1][:40]}")
                if "/api/" in r.url else None)

            # диагностика холодного старта на раннере: если строки чатов
            # не отрисовались — показать ПОЧЕМУ, а не молча таймаутить
            try:
                page.wait_for_function(
                    "state.conversations.length >= 4", timeout=15000)
            except Exception:
                dump = page.evaluate("""() => ({
                    convs: state.conversations.length,
                    rows: document.querySelectorAll('#convList .conv').length,
                    welcome: document.getElementById('welcome').style.display,
                    errors, url: location.href,
                    body: document.body.innerText.slice(0, 400),
                })""")
                print("ДИАГНОСТИКА: чаты не отрисовались:\n"
                      + json.dumps(dump, ensure_ascii=False, indent=1),
                      flush=True)
                raise

            # --- 1. регресс 1.36.1: подсветка проекта при выборе чата ------
            row(ids["P"]).click()
            try:
                settle("state.currentId === '%s' && "
                       "state.settings.project_dir !== ''" % ids["P"])
            except Exception:
                dump_state("после клика по чату проекта")
                print("API-запросы:\n" + "\n".join(api_seen[-12:]),
                      flush=True)
                raise
            page.wait_for_timeout(600)
            check("чат проекта активирует подсветку", page.evaluate(
                "state.settings.project_dir !== '' && "
                "!!document.querySelector('.ws-item.active') && "
                "!document.getElementById('projBar')"
                ".classList.contains('hidden')"))

            # сервер «задумался» на смену проекта; дерево ещё не перерисовано
            env.slow.arm("/api/project", 2.0)
            row(ids["G"]).click()
            settle("state.currentId === '%s' && "
                   "state.settings.project_dir === ''" % ids["G"])
            page.wait_for_timeout(1200)     # просроченный ответ доехал точно
            check("общий чат гасит подсветку проекта (регресс 1.36.1)",
                  page.evaluate(
                      "state.settings.project_dir === '' && "
                      "document.querySelectorAll('.ws-item.active')"
                      ".length === 0 && document.getElementById"
                      "('projBar').classList.contains('hidden')"))
            env.slow.reset()

            row(ids["P"]).click()
            settle("state.currentId === '%s' && "
                   "state.settings.project_dir !== ''" % ids["P"])
            page.wait_for_timeout(400)
            check("обратно в чат проекта — подсветка вернулась", page.evaluate(
                "state.settings.project_dir !== '' && "
                "!!document.querySelector('.ws-item.active')"))

            # --- 2. перекрытие лент: быстрый клик А→Б ----------------------
            env.slow.arm("/api/conversations/%s/messages" % ids["A"], 3.0)
            # детерминированный полёт: кликаем Б сразу после СТАРТА запроса
            # А (ответ сервер задержал на 3с) — не по настенным часам
            click_wait_request(ids["A"],
                               f"/api/conversations/{ids['A']}/messages")
            # полёт доказан: ответ А ещё не отрисован
            # только ЛЕНТА (#messages): сайдбар показывает превью последнего
            # сообщения чата — маркер живёт там сразу после импорта
            check("лента А ещё в полёте перед кликом Б", not page.evaluate(
                "document.getElementById('messages').innerText"
                ".includes('маркер-ответ-А')"))
            row(ids["B"]).click()           # Б отвечает мгновенно
            page.wait_for_timeout(3500)     # просроченная лента А доехала
            check("быстрая смена чатов: лента Б победила", page.evaluate(
                "(ids) => state.currentId === ids.B && "
                "document.getElementById('messages').innerText"
                ".includes('маркер-ответ-Б') && "
                "!document.getElementById('messages').innerText"
                ".includes('маркер-ответ-А')", ids))
            env.slow.reset()

            # --- 3. перекрытие /api/project: смена чата, пока летит проект -
            row(ids["G"]).click()
            settle("state.currentId === '%s' && "
                   "state.settings.project_dir === ''" % ids["G"])
            env.slow.arm("/api/project", 2.5)
            click_wait_request(ids["P"], "/api/project")
            check("проект ещё в полёте перед обратным кликом", page.evaluate(
                "state.settings.project_dir === '' && "
                "document.querySelectorAll('.ws-item.active').length === 0"))
            row(ids["G"]).click()           # cur ещё старый: POST не уходит
            page.wait_for_timeout(7000)     # просроченный ответ доехал
            check("просроченный /api/project не выставляет чужой проект",
                  page.evaluate(
                      "(ids) => state.currentId === ids.G && "
                      "state.settings.project_dir === '' && "
                      "document.querySelectorAll('.ws-item.active')"
                      ".length === 0", ids))
            env.slow.reset()

            check("нет JS-ошибок страницы за всю сессию", not errors)
            if errors:
                print("   ошибки:", errors[:3])
            browser.close()
    finally:
        env.state["pending"].clear()
        tasks.cancel_all()
        env.httpd.shutdown()
        env.httpd.server_close()
        env.thread.join(timeout=3)
        shutil.rmtree(env.tmp, ignore_errors=True)

    failed = [n for n, c in ok if not c]
    print()
    print(f"ИТОГ: {len(ok) - len(failed)}/{len(ok)} проверок пройдено")
    if failed:
        print("Провалены:", failed)
        sys.exit(1)


if __name__ == "__main__":
    main()
