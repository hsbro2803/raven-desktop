# -*- coding: utf-8 -*-
"""Raven — личный ИИ-ассистент. Точка входа: бэкенд + окно приложения (Edge --app).

Приложение: Raven (оболочка-ворон), мозг: I.R. — локальная модель ir-7b (Qwen3-8B),
инференс через llama-server (CUDA, запасной Vulkan/CPU).
"""
import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import backend
import tasks
from db import Store
from llama_mgr import LlamaManager, CREATE_NO_WINDOW

APP_NAME = "Raven"
VERSION = "1.0.0"
BACKEND_PORT = 8767
LLAMA_PORT = 8768

log = logging.getLogger("raven")

START_T = time.time()


def base_dir() -> Path:
    """Папка приложения: рядом с exe (сборка) либо Raven Desktop/app (запуск из исходников)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent / "app"


def setup_logging(data_dir: Path, debug: bool):
    data_dir.mkdir(parents=True, exist_ok=True)
    handlers = [RotatingFileHandler(data_dir / "raven.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")]
    if debug:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers)


def find_edge():
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for c in candidates:
        if Path(c).exists():
            return c
    return None


def open_window(url: str, profile_dir: Path):
    """Открывает окно приложения (Edge --app). Возвращает процесс или None."""
    edge = find_edge()
    profile_dir.mkdir(parents=True, exist_ok=True)
    if edge:
        cmd = [
            edge,
            f"--app={url}",
            f"--user-data-dir={profile_dir}",
            "--window-size=1280,860",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=msSmartScreen",
        ]
        try:
            return subprocess.Popen(cmd, creationflags=CREATE_NO_WINDOW)
        except Exception as e:
            log.warning("Edge не открылся: %s", e)
    # запасной путь — обычный браузер
    webbrowser.open(url)
    return None


# ---- нативное окно (pywebview / WebView2) ----
_native = {"win": None, "started": False}


def _show_native_or_find() -> bool:
    """Показать окно Raven: своё pywebview-окно или чужое по заголовку."""
    w = _native.get("win")
    if w is not None:
        try:
            w.show()
            return True
        except Exception:
            _native["win"] = None
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, "Raven")
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


def create_native_window(url: str):
    """Создать нативное окно (WebView2). Вернёт объект окна или None.

    Вызывать ДО webview.start(); GUI-цикл стартует на главном потоке.
    Закрытие окна (✕) отменяется и прячет его — приложение живёт в трее.
    """
    try:
        import webview
    except Exception as e:
        log.warning("pywebview недоступен: %s — использую Edge --app", e)
        return None

    w = webview.create_window(
        "Raven", url, width=1280, height=860,
        background_color="#0A0A0B")

    def _on_closing():
        # ✕ → прячем окно (приложение живёт в трее)
        try:
            w.hide()
        except Exception:
            pass
        return False  # отменяем закрытие

    try:
        w.events.closing += _on_closing
    except Exception:
        pass
    _native["win"] = w
    _native["started"] = True
    return w


def main():
    ap = argparse.ArgumentParser(description=f"{APP_NAME} — личный ИИ-ассистент")
    ap.add_argument("--no-window", action="store_true", help="только бэкенд, без окна")
    ap.add_argument("--debug", action="store_true", help="лог в консоль")
    ap.add_argument("--port", type=int, default=BACKEND_PORT)
    ap.add_argument("--stt-worker", nargs="?", const="", default=None,
                    metavar="PORT_FILE",
                    help="внутренний режим: процесс распознавания речи")
    ap.add_argument("--window", metavar="URL",
                    help="внутренний режим: процесс нативного окна")
    ap.add_argument("--asr-worker", nargs="?", const="", default=None,
                    metavar="PORT_FILE",
                    help="внутренний режим: процесс GigaAM-распознавания")
    args = ap.parse_args()

    if args.asr_worker is not None:
        root = base_dir()
        from speech import gigaam_worker_main
        port_file = Path(args.asr_worker) if args.asr_worker else (
            root / "data" / "asr_worker.port")
        gigaam_worker_main(root / "asr", port_file)
        return

    if args.stt_worker is not None:
        # режим воркера: молча распознаём, никаких окон и логов
        root = base_dir()
        from speech import stt_worker_main
        port_file = Path(args.stt_worker) if args.stt_worker else (
            root / "data" / "stt_worker.port")
        stt_worker_main(root / "whisper-models", port_file)
        return

    if args.window:
        # процесс-окно: здесь .NET (pywebview), поэтому окно вынесено из
        # основного процесса — ctranslate2/CUDA с ним не уживаются
        import urllib.parse as _up
        base = args.window.rstrip("/")
        try:
            import webview
        except Exception as e:
            print(f"[window] pywebview недоступен: {e}", flush=True)
            return
        w = create_native_window(args.window)
        if w is None:
            return

        def _watch():
            # бэкенд умер — окно больше не нужно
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
        webview.start()  # главный поток процесса-окна
        return

    root = base_dir()
    data_dir = root / "data"
    setup_logging(data_dir, args.debug)
    log.info("%s v%s запуск, база: %s", APP_NAME, VERSION, root)

    store = Store(data_dir)
    llama = LlamaManager(root / "llama", root / "models", port=LLAMA_PORT)

    state = {
        "version": VERSION,
        "heartbeat": 0.0,
        "generating": False,
        "cancel": threading.Event(),
        "shutdown": False,
        "pending": {},   # одобрения инструментов: id -> {event, approved}
        "notifications": [],  # очередь напоминаний для UI
    }
    # очередь к модели (ген-слот) живёт в том же state; поля навешивает
    # backend, поэтому определяем их здесь, а не по setdefault в трёх местах
    backend.gen_state_fill(state)

    # единый экземпляр: если Raven уже жив на одном из портов — открываем окно
    import urllib.request
    for probe_port in range(8767, 8777):
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{probe_port}/api/status", timeout=1) as r:
                if r.status == 200:
                    log.info("экземпляр уже запущен на %s — открываю окно", probe_port)
                    if not args.no_window:
                        if not _show_native_or_find():
                            open_window(f"http://127.0.0.1:{probe_port}/",
                                        data_dir / "edge-profile")
                    return
        except Exception:
            continue

    args.port = backend.find_free_port(8767)
    ui_dir = Path(__file__).resolve().parent / "ui"
    httpd, knowledge, vision, tg_service, mcp = backend.serve(
        ui_dir, store, llama, state, data_dir, root, port=args.port)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    log.info("бэкенд: http://127.0.0.1:%s", args.port)

    url = f"http://127.0.0.1:{args.port}/"
    llama.start_async(store.load_settings())

    win_proc = None
    if not args.no_window:
        time.sleep(0.6)  # даём бэкенду подняться
        native_wanted = store.load_settings().get("native_window")
        rw = (Path(sys.executable).parent / "RavenWindow"
              / "RavenWindow.exe")
        if native_wanted and getattr(sys, "frozen", False) and rw.exists():
            # ЭКСПЕРИМЕНТ: нативное окно в отдельном процессе. Известный
            # дефект: ctranslate2 (STT) в основном процессе падает нативным
            # крашем, пока живо окно — расследование не окончено.
            try:
                win_proc = subprocess.Popen(
                    [str(rw), url], creationflags=CREATE_NO_WINDOW)
                log.info("нативное окно: RavenWindow.exe")
            except Exception as e:
                log.warning("RavenWindow не запустился: %s — Edge", e)
                win_proc = open_window(url, data_dir / "edge-profile")
        else:
            win_proc = open_window(url, data_dir / "edge-profile")

    # ---- трей (pystray) ----
    tray_icon = None
    try:
        import pystray
        from PIL import Image

        def _tray_open(icon, item):
            if not _show_native_or_find():
                open_window(url, data_dir / "edge-profile")

        def _tray_autostart(icon, item):
            new_val = not bool(store.load_settings().get("autostart"))
            store.save_settings({"autostart": new_val})
            exe = Path(sys.executable) if getattr(sys, "frozen", False) else None
            if not exe or not exe.exists():
                exe = root / "Raven.exe"
            try:
                backend.windows_autostart(new_val, str(exe))
            except Exception as e:
                log.warning("автозапуск: %s", e)

        def _tray_autostart_text(icon, item):
            return ("Автозапуск ✓" if store.load_settings().get("autostart")
                    else "Автозапуск ✗")

        def _tray_exit(icon, item):
            state["shutdown"] = True

        icon_img = Image.open(Path(__file__).resolve().parent / "assets" / "icon.png")
        tray_icon = pystray.Icon(
            "Raven", icon_img, "Raven — личный ИИ-ассистент",
            menu=pystray.Menu(
                pystray.MenuItem("Открыть Raven", _tray_open, default=True),
                pystray.MenuItem(_tray_autostart_text, _tray_autostart),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Выход", _tray_exit),
            ),
        )
        tray_icon.run_detached()

        # индикатор wake-режима: оранжевая точка на иконке, пока микрофон
        # слушает «Рэйвен» из трея
        def _make_wake_icon():
            try:
                img2 = icon_img.copy()
                from PIL import ImageDraw
                d = ImageDraw.Draw(img2)
                w, h = img2.size
                r = max(3, w // 6)
                d.ellipse([w - r * 2 - 2, 2, w - 2, r * 2 + 2],
                          fill=(255, 107, 44))
                return img2
            except Exception:
                return icon_img

        wake_icon = _make_wake_icon()

        def _set_wake_tray(on):
            try:
                tray_icon.icon = wake_icon if on else icon_img
                tray_icon.tooltip = ("Raven — слушаю «Рэйвен» 🎤"
                                     if on else "Raven — личный ИИ-ассистент")
            except Exception as e:
                log.warning("трей wake: %s", e)

        state["wake_tray_cb"] = _set_wake_tray
        log.info("трей активен")
    except Exception as e:
        log.warning("трей недоступен: %s", e)
        tray_icon = None

    # ---- глобальный хоткей Ctrl+Alt+R: показать/развернуть Raven ----
    def _hotkey_loop():
        try:
            import ctypes
            import ctypes.wintypes as wt
        except Exception:
            return
        try:
            user32 = ctypes.windll.user32
            MOD_CONTROL, MOD_ALT = 0x0002, 0x0001
            VK_R = 0x52
            HOTKEY_ID = 0xB00B
            if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_ALT, VK_R):
                return
            msg = ctypes.wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    try:
                        hwnd = user32.FindWindowW(None, "Raven")
                        if hwnd:
                            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                            user32.SetForegroundWindow(hwnd)
                        else:
                            open_window(f"http://127.0.0.1:{args.port}/",
                                        data_dir / "edge-profile")
                    except Exception:
                        pass
            ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)
        except Exception as e:
            log.warning("хоткей недоступен: %s", e)

    threading.Thread(target=_hotkey_loop, daemon=True).start()

    # ---- жизненный цикл ----
    try:
        while True:
            time.sleep(2)
            if state["shutdown"]:
                log.info("выход по запросу из приложения")
                break
            window_closed = win_proc is not None and win_proc.poll() is not None
            heartbeating = state["heartbeat"] > 0 and time.time() - state["heartbeat"] < 45
            use_tray = bool(store.load_settings().get("tray", True)) and tray_icon is not None
            if use_tray:
                # в трее живём, пока не скажут «Выход»; окно можно закрыть
                if window_closed and not heartbeating and state["heartbeat"] > 0:
                    win_proc = None  # окно закрыто — ждём команды из трея
                continue
            if window_closed:
                if state["heartbeat"] > 0 and time.time() - state["heartbeat"] > 20:
                    log.info("окно закрыто — выход")
                    break
                if state["heartbeat"] == 0 and time.time() - START_T > 30:
                    log.warning("окно не открылось и UI не подключался — выход")
                    break
            elif win_proc is None and args.no_window:
                pass  # headless-режим: живём, пока не остановят
            if (state["heartbeat"] > 0
                    and time.time() - state["heartbeat"] > 45
                    and not state["generating"]):
                log.info("нет связи с окном — выход")
                break
    except KeyboardInterrupt:
        log.info("остановка с клавиатуры")
    finally:
        log.info("останавливаю llama-server…")
        # фоновые задачи (заголовок, память, гигиена) дописывают базу —
        # даём им секунду, потом закрываем пул
        tasks.drain(1.0)
        tasks.shutdown()
        llama.stop()
        try:
            knowledge.stop()
        except Exception:
            pass
        try:
            vision.stop_proc()
        except Exception:
            pass
        try:
            tg_service.stop()
        except Exception:
            pass
        try:
            mcp.stop_all()
        except Exception:
            pass
        httpd.shutdown()
        try:
            store.close()
        except Exception:
            pass
        if tray_icon:
            try:
                tray_icon.stop()
            except Exception:
                pass
        log.info("Raven остановлен")


if __name__ == "__main__":
    main()
