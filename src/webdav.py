# -*- coding: utf-8 -*-
"""Минимальный WebDAV-клиент для облачного бэкапа Raven (Яндекс.Диск и
любой совместимый сервер: Nextcloud, Mail.ru и т.п.).

Только то, что нужно бэкапу: MKCOL (создать папку), PUT (положить ZIP),
PROPFIND (список ZIP'ов для ротации), DELETE (счистить старые).
Яндекс авторизуется заголовком «Authorization: OAuth <токен>»; папки с
кириллицей едут в URL в percent-encoding. Только стандартная библиотека —
новых зависимостей в бандл не появляется.
"""
import logging
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

log = logging.getLogger("raven.webdav")

DAV_NS = "{DAV:}"
DEFAULT_URL = "https://webdav.yandex.ru"


class WebDavError(Exception):
    pass


class WebDav:
    def __init__(self, url, token, folder="/Raven-бэкап/"):
        self.base = (url or DEFAULT_URL).strip().rstrip("/")
        self.token = (token or "").strip()
        self.folder = "/" + (folder or "/Raven-бэкап/").strip().strip("/") \
            + "/"

    def _url(self, path):
        return self.base + urllib.parse.quote(path, safe="/")

    def _req(self, method, path, data=None, headers=None, timeout=60):
        if not self.token:
            raise WebDavError("OAuth-токен не задан")
        req = urllib.request.Request(self._url(path), data=data,
                                     method=method)
        req.add_header("Authorization", "OAuth " + self.token)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            # HTTPError — нормальный ответ сервера: 405 = папка уже есть,
            # 404 = списка пока нет. Код вернём, разбор наверху.
            return e.code, e.read()
        except (urllib.error.URLError, OSError) as e:
            raise WebDavError("нет связи с WebDAV: "
                              + str(getattr(e, "reason", None) or e))

    def ensure_folder(self):
        """Создать папку по сегментам пути. 405 = уже существует — успех."""
        segs = [s for s in self.folder.split("/") if s]
        cur = ""
        for s in segs:
            cur += "/" + s
            code, body = self._req("MKCOL", cur)
            if code not in (200, 201, 405):
                raise WebDavError(f"создание папки {cur}: HTTP {code} "
                                  f"— {body[:200].decode('utf-8', 'replace')}")

    def put(self, name, data):
        code, body = self._req("PUT", self.folder + name, data=data,
                               headers={"Content-Type": "application/zip"},
                               timeout=600)
        if code not in (200, 201, 204):
            raise WebDavError(f"загрузка {name}: HTTP {code} — "
                              f"{body[:200].decode('utf-8', 'replace')}")
        return True

    def list_names(self):
        """Имена *.zip в папке (ротация и «последний бэкап»). 404 — пусто."""
        code, body = self._req("PROPFIND", self.folder,
                               headers={"Depth": "1"}, timeout=30)
        if code == 404:
            return []
        if code != 207:
            raise WebDavError(f"PROPFIND: HTTP {code} — "
                              f"{body[:200].decode('utf-8', 'replace')}")
        try:
            root = ET.fromstring(body)
        except ET.ParseError as e:
            raise WebDavError("кривой ответ PROPFIND: " + str(e))
        out = []
        for href in root.iter(DAV_NS + "href"):
            raw = urllib.parse.unquote((href.text or "").strip())
            name = raw.rstrip("/").rsplit("/", 1)[-1]
            if name and name.endswith(".zip"):
                out.append(name)
        # имя содержит дату-время — сортировка по алфавиту = по времени
        return sorted(out)

    def delete(self, name):
        code, _ = self._req("DELETE", self.folder + name, timeout=30)
        return code in (200, 204)

    def upload_backup(self, name, data, keep=10):
        """Полный ход бэкапа: папка → ZIP → ротация (хранить keep последних).
        Возвращает (имя, сколько старых удалено)."""
        self.ensure_folder()
        self.put(name, data)
        removed = 0
        if keep and keep > 0:
            zips = self.list_names()
            extra = max(0, len(zips) - keep)
            for old in zips[:extra]:
                if self.delete(old):
                    removed += 1
        return name, removed
