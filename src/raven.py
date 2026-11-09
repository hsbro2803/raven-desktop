# -*- coding: utf-8 -*-
"""Raven — личный ИИ-ассистент. Точка входа: бэкенд + окно приложения (Edge --app).

Приложение: Raven (оболочка-ворон), мозг: I.R. — локальная модель ir-7b (Qwen3-8B),
инференс через llama-server (CUDA, запасной Vulkan/CPU).
"""
import argparse
import json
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
VERSION = "1.39.0"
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


def _find_raven_windows():
    """Все окна с заголовком 'Raven', отсортированы по площади (убыв.).

    FindWindowW возвращает ПЕРВОЕ попавшееся окно — у Raven их несколько
    (главное + невидимые помощники WebView2/трея 136×39), и показывалось
    вспомогательное, а главное оставалось скрытым («не запускается»).
    """
    import ctypes

    user32 = ctypes.windll.user32
    out = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        if buf.value == "Raven":
            import ctypes.wintypes as wt
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            area = max(0, (rect.right - rect.left) * (rect.bottom - rect.top))
            out.append((area, hwnd))
        return 1

    user32.EnumWindows(EnumProc(_cb), None)
    out.sort(reverse=True)
    return [hwnd for _area, hwnd in out]


def _show_native_or_find() -> bool:
    """Показать окно Raven: своё pywebview-окно или главное по заголовку."""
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
        for hwnd in _find_raven_windows():
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE (показывает и скрытые)
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


class _WindowApi:
    """Мост window.pywebview.api — функции оконного процесса (нативные
    диалоги с владельцем-окном). Объект окна ставит create_native_window."""

    win = None

    def pick_folder(self):
        """Нативный диалог «Выбор папки»; владелец — окно Raven."""
        try:
            from folderpick import pick_folder
            hwnd = None
            try:
                hwnd = int(_WindowApi.win.native.Handle)
            except Exception:
                pass
            return pick_folder(hwnd) or ""
        except Exception:
            return ""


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
        background_color="#0A0A0B", js_api=_WindowApi())
    _WindowApi.win = w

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


def _pid_alive(pid, expect_name=None):
    """Жив ли НАШ процесс: OpenProcess + STILL_ACTIVE + имя образа.

    Три грабли, на которые наступали: (1) после taskkill процесс-объект
    держится, пока не закрыты чужие хэндлы; (2) STILL_ACTIVE (259) — только
    пока процесс реально не завершился; (3) PID переиспользуется Windows —
    под локом мог оказаться чужой процесс. Поэтому для лока проверяем ещё
    и имя образа (expect_name='Raven.exe')."""
    if not pid:
        return False
    try:
        import ctypes
        from ctypes import wintypes as wt
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED
        if not h:
            return False
        try:
            code = wt.DWORD()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            if code.value != 259:  # STILL_ACTIVE
                return False
            if expect_name:
                size = wt.DWORD(512)
                buf = ctypes.create_unicode_buffer(512)
                if not k.QueryFullProcessImageNameW(h, 0, buf,
                                                    ctypes.byref(size)):
                    return False
                return buf.value.lower().endswith(expect_name.lower())
            return True
        finally:
            k.CloseHandle(h)
    except Exception:
        return False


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
    llama = LlamaManager(root / "llama", root / "models", port=LLAMA_PORT,
                         log_dir=data_dir)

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

    # единый экземпляр — два барьера:
    # 1) лок-файл с PID: ловит и «ещё грузится» (сокет не поднят, а мозг
    #    уже жрёт память — второй инстанс плодил бы дубликат), и
    #    «висит, но не отвечает» (занятый слот держал HTTP-пробу).
    # 2) HTTP-проба портов — страховка при утерянном/битом локе.
    import urllib.request

    lock_path = data_dir / "raven.lock"
    try:
        if lock_path.is_file():
            raw = json.loads(lock_path.read_text("utf-8"))
            if _pid_alive(raw.get("pid"), expect_name="Raven.exe"):
                log.info("экземпляр уже жив (pid %s, порт %s) — "
                         "показываю окно вместо дубля",
                         raw.get("pid"), raw.get("port"))
                if not args.no_window and not _show_native_or_find():
                    port0 = int(raw.get("port") or 8767)
                    open_window(f"http://127.0.0.1:{port0}/",
                                data_dir / "edge-profile")
                return
    except Exception as e:
        log.debug("лок-файл не прочитался (%s) — считаю инстанс свободным", e)
    for probe_port in range(8767, 8777):
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{probe_port}/api/status", timeout=1) as r:
                if r.status == 200:
                    log.info("экземпляр уже запущен на %s%s",
                                             probe_port,
                                             "" if args.no_window else " — открываю окно")
                    if not args.no_window:
                        if not _show_native_or_find():
                            open_window(f"http://127.0.0.1:{probe_port}/",
                                        data_dir / "edge-profile")
                    return
        except Exception:
            continue

    args.port = backend.find_free_port(8767)
    try:
        lock_path.write_text(json.dumps({"pid": os.getpid(),
                                         "port": args.port}), "utf-8")
    except Exception as e:
        log.debug("лок-файл не записался: %s", e)
    ui_dir = Path(__file__).resolve().parent / "ui"
    # serve() сам поднимает поток serve_forever и умеет перепривязывать
    # сокет на лету (LAN-режим) — raven.py только держит жизненный цикл
    httpd, knowledge, vision, tg_service, mcp = backend.serve(
        ui_dir, store, llama, state, data_dir, root, port=args.port)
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
                        if not _show_native_or_find():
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
        # при live-rebind актуальный сервер живёт в state["httpd"]
        srv = state.get("httpd") or httpd
        try:
            srv.shutdown()
        except Exception:
            pass
        try:
            srv.server_close()
        except Exception:
            pass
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
