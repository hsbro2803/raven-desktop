# -*- coding: utf-8 -*-
"""
Облачный бэкап (WebDAV): клиент, планировщик-проход, маршруты бэкенда.

Настоящее облако не нужно: поднимаем подставной WebDAV-сервер на локальном
HTTP (MKCOL/PUT/PROPFIND/DELETE в памяти). Заодно проверяем контракт
секретов: токен не уезжает наружу открытым текстом и не затирается маской.
"""
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

import scheduler
import webdav as webdav_mod

TOKEN = "tok-test-1234"  # ASCII: заголовки HTTP передаются в latin-1


class FakeDav:
    """Состояние «облака»: папки и файлы в памяти процесса."""

    def __init__(self):
        self.dirs = set()
        self.files = {}          # полный путь → bytes
        self.deleted = []

    def handler(self):
        dav = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _authed(self):
                return self.headers.get("Authorization") == "OAuth " + TOKEN

            def _key(self):
                return "/" + "/".join(
                    urllib.parse.unquote(s)
                    for s in self.path.split("?")[0].split("/") if s)

            def _code(self, n):
                self.send_response(n)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_MKCOL(self):
                if not self._authed():
                    return self._code(401)
                dav.dirs.add(self._key())
                self._code(201)

            def do_PUT(self):
                if not self._authed():
                    return self._code(401)
                n = int(self.headers.get("Content-Length") or 0)
                dav.files[self._key()] = self.rfile.read(n)
                self._code(201)

            def do_PROPFIND(self):
                if not self._authed():
                    return self._code(401)
                key = self._key().rstrip("/") or "/"
                if key not in dav.dirs:
                    return self._code(404)
                rows = []
                for path in dav.files:
                    if path.startswith(key + "/"):
                        name = path[len(key) + 1:].split("/")[0]
                        rows.append(
                            "<D:response><D:href>" + urllib.parse.quote(
                                key + "/" + name, safe="/")
                            + "</D:href></D:response>")
                body = ("<?xml version='1.0' encoding='UTF-8'?>"
                        "<D:multistatus xmlns:D='DAV:'>"
                        + "".join(rows) + "</D:multistatus>").encode("utf-8")
                self.send_response(207)
                self.send_header("Content-Type", "application/xml")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_DELETE(self):
                if not self._authed():
                    return self._code(401)
                key = self._key()
                dav.files.pop(key, None)
                dav.deleted.append(key)
                self._code(204)

        return H


@pytest.fixture()
def fake_dav(tmp_path):
    dav = FakeDav()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), dav.handler())
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        yield SimpleNamespace(url=f"http://127.0.0.1:{httpd.server_address[1]}",
                              dav=dav)
    finally:
        httpd.shutdown()
        httpd.server_close()
        t.join(timeout=3)


# ---------- клиент ---------------------------------------------------------

def test_клиент_загрузка_список_ротация(fake_dav):
    dav = webdav_mod.WebDav(fake_dav.url, TOKEN, "/Тест-бэкап/")
    name, removed = dav.upload_backup(
        "raven-backup-20260101_0900.zip",
        "zip-один".encode("utf-8"), keep=5)
    assert name == "raven-backup-20260101_0900.zip" and removed == 0
    dav.upload_backup("raven-backup-20260102_0900.zip",
                      "zip-два".encode("utf-8"), keep=1)
    names = dav.list_names()
    assert names == ["raven-backup-20260102_0900.zip"], names
    assert fake_dav.dav.deleted, "старый ZIP не удалён при ротации"
    body = fake_dav.dav.files["/Тест-бэкап/raven-backup-20260102_0900.zip"]
    assert body == "zip-два".encode("utf-8")


def test_клиент_кириллица_в_папке_и_без_токена(fake_dav):
    dav = webdav_mod.WebDav(fake_dav.url, TOKEN, "/Папка И.Р./вложенная/")
    dav.upload_backup("бэкап.zip", b"x", keep=3)
    assert "/Папка И.Р." in fake_dav.dav.dirs
    assert "/Папка И.Р./вложенная/бэкап.zip" in fake_dav.dav.files
    assert dav.list_names() == ["бэкап.zip"]
    # без токена — честный отказ, а не загадочный 401
    empty = webdav_mod.WebDav(fake_dav.url, "  ", "/Тест-бэкап/")
    with pytest.raises(webdav_mod.WebDavError):
        empty.ensure_folder()


# ---------- планировщик ----------------------------------------------------

def _st(fake_dav, **over):
    return dict({"webdav_enabled": True, "webdav_url": fake_dav.url,
                 "webdav_folder": "/П/", "webdav_token": TOKEN,
                 "webdav_keep": 2}, **over)


def test_планировщик_один_раз_в_сутки(fake_dav, store):
    notes = []
    out = scheduler.webdav_pass(store, _st(fake_dav), lambda: b"ZIPDATA",
                                notify=lambda t, x: notes.append((t, x)))
    assert out and out.startswith("raven-backup-")
    assert list(fake_dav.dav.files.values()) == [b"ZIPDATA"]
    assert notes and "Выгружен" in notes[0][1]
    # второй раз в те же сутки — тишина
    assert scheduler.webdav_pass(store, _st(fake_dav), lambda: b"Z") is None
    assert len(notes) == 1
    # выключен — не ходит в облако вовсе
    store.set_meta("last_webdav_backup_day", "")
    store.set_meta("last_webdav_fail_ts", "0")
    assert scheduler.webdav_pass(store, _st(fake_dav, webdav_enabled=False),
                                 lambda: b"Z") is None
    assert len(fake_dav.dav.files) == 1


def test_планировщик_ошибка_не_молотит_и_не_спамит(fake_dav, store):
    notes = []
    bad = _st(fake_dav, webdav_token="не-тот-токен")
    assert scheduler.webdav_pass(store, bad, lambda: b"Z",
                                 notify=lambda t, x: notes.append(x)) is None
    assert notes, "о неудаче владелец должен узнать (раз в сутки)"
    # полчаса повтор не нужен: ни файла, ни второго тоста
    assert scheduler.webdav_pass(store, bad, lambda: b"Z",
                                 notify=lambda t, x: notes.append(x)) is None
    assert len(notes) == 1
    assert float(store.get_meta("last_webdav_fail_ts", "0")) > 0


# ---------- маршруты бэкенда -----------------------------------------------

def test_эндпоинты_и_контракт_секрета(env, api, fake_dav):
    code, text, _ = api("/api/settings", method="POST", body={"settings": {
        "webdav_enabled": True, "webdav_url": fake_dav.url,
        "webdav_folder": "/Э2Э/", "webdav_token": TOKEN, "webdav_keep": 3}})
    assert code == 200, text
    # токен не уезжает наружу открытым текстом
    code, text, _ = api("/api/settings")
    assert code == 200 and TOKEN not in text
    masked = json.loads(text)["settings"]["webdav_token"]
    assert masked.startswith("••••") and masked.endswith("1234")

    # проверка связи: папка создается, список пуст
    code, text, _ = api("/api/webdav/test", method="POST", body={})
    assert code == 200 and json.loads(text)["ok"] is True, text
    assert json.loads(text)["zips"] == 0

    # «сделать сейчас»: настоящий ZIP (тот же сборщик, что «Бэкап всего»)
    code, text, _ = api("/api/webdav/backup_now", method="POST", body={})
    body = json.loads(text)
    assert code == 200 and body["ok"] is True, text
    assert body["name"].startswith("raven-backup-")
    uploaded = fake_dav.dav.files[f"/Э2Э/{body['name']}"]
    assert uploaded[:2] == b"PK", "в облаке должен лежать настоящий ZIP"
    # повторный вход в те же сутки уже не нужен ночному проходу
    assert env.store.get_meta("last_webdav_backup_day", "") != ""

    # маска при сохранении — «оставить как есть», не затирает токен
    code, text, _ = api("/api/settings", method="POST", body={"settings": {
        "temperature": 0.5, "webdav_token": masked}})
    assert code == 200
    code, text, _ = api("/api/settings")
    assert json.loads(text)["settings"]["webdav_token"] == masked


def test_эндпоинт_честно_отказывает_без_токена(env, api, fake_dav):
    code, text, _ = api("/api/settings", method="POST", body={"settings": {
        "webdav_url": fake_dav.url, "webdav_folder": "/X/",
        "webdav_token": ""}})
    assert code == 200
    code, text, _ = api("/api/webdav/test", method="POST", body={})
    assert code == 400 and json.loads(text)["ok"] is False
    code, text, _ = api("/api/webdav/backup_now", method="POST", body={})
    assert code == 400 and json.loads(text)["ok"] is False
