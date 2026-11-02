# -*- coding: utf-8 -*-
"""Лёгкий процесс нативного окна Raven (pywebview/WebView2).

Собирается отдельным RavenWindow.exe без ML-библиотек: в одном _internal
с ctranslate2 CLR-библиотеки pythonnet валят faster-whisper нативным
крашем. Сторожит бэкенд; бэкенд умер — окно закрывается.

js_api: wake_show() — вызывается из UI (wake-word «Рэйвен, …») чтобы
поднять скрытое окно из трея.
"""
import sys
import threading
import time
import urllib.request

import webview


class WindowApi:
    """Мост JS → окно (window.pywebview.api.*)."""

    def __init__(self):
        self.win = None

    def bind(self, w):
        self.win = w

    def show_window(self):
        if self.win:
            try:
                self.win.show()
                self.win.restore()
                self.win.set_focus()
            except Exception:
                pass
        return "ok"

    def hide_window(self):
        if self.win:
            try:
                self.win.hide()
            except Exception:
                pass
        return "ok"

    def pick_file(self):
        # нативный диалог выбора файлов (можно несколько)
        try:
            res = self.win.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=True)
            return list(res or [])
        except Exception:
            return []

    def pick_folder(self):
        try:
            res = self.win.create_file_dialog(webview.FOLDER_DIALOG)
            return (res[0] if res else "")
        except Exception:
            return ""


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8767/"
    base = url.rstrip("/")

    api = WindowApi()
    w = webview.create_window(
        "Raven", url, width=1280, height=860,
        background_color="#0A0A0B", js_api=api)
    api.bind(w)

    def _on_closing():
        # ✕ → прячем окно (приложение живёт в трее основного процесса)
        try:
            w.hide()
        except Exception:
            pass
        return False

    try:
        w.events.closing += _on_closing
    except Exception:
        pass

    def _watch():
        # бэкенд умер — окну здесь больше не место
        fails = 0
        while True:
            time.sleep(5)
            try:
                urllib.request.urlopen(base + "/api/status", timeout=4)
                fails = 0
            except Exception:
                fails += 1
                if fails >= 5:
                    break
        try:
            w.destroy()
        except Exception:
            pass

    threading.Thread(target=_watch, daemon=True).start()
    webview.start()


if __name__ == "__main__":
    main()
