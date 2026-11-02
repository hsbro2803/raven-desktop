# -*- coding: utf-8 -*-
"""Telegram-бот Raven (волна 8): long polling на чистом stdlib.

Без python-telegram-bot — Bot API вызывается через urllib. Мок-режим для
тестов: api_base можно указать на локальный сервер.
"""
import json
import threading
import time
import urllib.request

CREATE_NO_WINDOW = 0x08000000 if hasattr(threading, "CREATE_NO_WINDOW") else 0


class TelegramBot:
    def __init__(self, token: str, on_message, api_base: str = "",
                 allowed_users: str = ""):
        self.token = token
        self.on_message = on_message  # callback(chat_id, text) -> str (ответ)
        self.api_base = (api_base or f"https://api.telegram.org/bot{token}/").rstrip("/")
        self.allowed = {u.strip().lstrip("@").lower()
                        for u in (allowed_users or "").split(",") if u.strip()}
        self.owner = None       # id первого написавшего (если allowed пуст)
        self.offset = 0
        self.running = False
        self.last_error = ""
        self.updates_ok = 0
        self._thread = None

    # ---------- API ----------
    def _call(self, method: str, payload: dict = None, timeout: int = 35):
        url = f"{self.api_base}/{method}"
        data = json.dumps(payload or {}).encode("utf-8") if payload is not None else b"{}"
        req = urllib.request.Request(
            url, data=data if method != "getUpdates" else None,
            headers={"Content-Type": "application/json"}, method="POST")
        # getUpdates длинный пул: тоже POST с timeout в payload
        if method == "getUpdates":
            req = urllib.request.Request(
                url, data=json.dumps(payload or {}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            obj = json.loads(r.read().decode("utf-8", "ignore"))
        if not obj.get("ok"):
            raise RuntimeError(obj.get("description", "telegram error"))
        return obj["result"]

    def send(self, chat_id, text: str):
        text = text or "(пусто)"
        for i in range(0, len(text), 4096):
            self._call("sendMessage",
                       {"chat_id": chat_id, "text": text[i:i + 4096]}, timeout=30)

    def status(self):
        return {"running": self.running, "owner": self.owner,
                "updates_ok": self.updates_ok, "error": self.last_error}

    # ---------- lifecycle ----------
    def start(self):
        if self.running:
            return
        self.running = True
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self.running = False

    # ---------- цикл ----------
    def _poll_loop(self):
        while self.running:
            try:
                updates = self._call("getUpdates", {
                    "offset": self.offset, "timeout": 25,
                    "allowed_updates": ["message"]}, timeout=40)
                self.last_error = ""
                self.updates_ok += 1
                for upd in updates:
                    self.offset = max(self.offset, upd.get("update_id", 0)) + 1
                    try:
                        self._handle(upd)
                    except Exception as e:
                        self.last_error = str(e)
            except Exception as e:
                self.last_error = str(e)
                time.sleep(5)

    def _allowed(self, msg) -> bool:
        frm = msg.get("from") or {}
        uid = str(frm.get("id", ""))
        uname = (frm.get("username") or "").lower()
        if self.allowed:
            return uid in self.allowed or uname in self.allowed
        # без списка: первый написавший становится владельцем
        if self.owner is None:
            self.owner = uid or uname
            return True
        return uid == self.owner or uname == self.owner

    def _handle(self, upd):
        msg = upd.get("message") or upd.get("edited_message")
        if not msg:
            return
        chat_id = (msg.get("chat") or {}).get("id")
        text = (msg.get("text") or "").strip()
        if not chat_id or not text:
            return
        if not self._allowed(msg):
            self.send(chat_id, "Это личный бот владельца. Доступ закрыт.")
            return
        reply = self.on_message(chat_id, text)
        self.send(chat_id, reply)
