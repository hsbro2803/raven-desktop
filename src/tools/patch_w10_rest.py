# -*- coding: utf-8 -*-
"""Волна 10: глобальный хоткей (raven.py), персоны/поиск/A-B/папки (UI), raven-ask."""
from pathlib import Path

# ── raven.py: глобальный хоткей Ctrl+Alt+R ──
p = Path(__file__).resolve().parents[1] / "raven.py"
s = p.read_text("utf-8")
if "_hotkey_loop" not in s:
    old = '''    # ---- жизненный цикл ----'''
    new = '''    # ---- глобальный хоткей Ctrl+Alt+R: показать/развернуть Raven ----
    def _hotkey_loop():
        try:
            import ctypes
            import win32con
        except Exception:
            try:
                import ctypes
                import ctypes.wintypes as wt
            except Exception:
                return
        try:
            user32 = ctypes.windll.user32
            MOD_CONTROL, MOD_ALT = 0x0002, 0x0001
            VK_R = 0x52
            HOTKEY_ID = 0xRAVEN if False else 0xB00B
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

    # ---- жизненный цикл ----'''
    assert old in s, "hotkey anchor"
    s = s.replace(old, new, 1)
p.write_text(s, "utf-8")
print("HOTKEY_OK")

# ── app/raven-ask.py: терминальный клиент ──
app = Path(__file__).resolve().parents[1] / "app"
ask = app / "raven-ask.py"
ask.write_text('''# -*- coding: utf-8 -*-
"""raven-ask: спросить Raven из консоли/скрипта.
Использует платформенный API запущенного Raven.
"""
import json
import sys
import urllib.request
from pathlib import Path

def main():
    q = " ".join(sys.argv[1:]).strip()
    if not q:
        print("usage: raven-ask \\"вопрос\\""); return
    key = ""
    try:
        key = json.loads((Path(__file__).parent / "data" / "settings.json")
                         .read_text("utf-8")).get("platform_key", "")
    except Exception: pass
    req = urllib.request.Request(
        "http://127.0.0.1:8767/v1/chat/completions",
        data=json.dumps({"model": "raven-ir", "stream": False,
                         "messages": [{"role": "user", "content": q}]}).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            obj = json.loads(r.read())
        print(obj["choices"][0]["message"]["content"])
    except Exception as e:
        print(f"Raven не отвечает ({e}) — запусти приложение")

if __name__ == "__main__":
    main()
''', encoding="utf-8")
print("ASK_OK")

# raven.bat
bat = app / "raven.bat"
bat.write_text('@echo off\npython "%~dp0raven-ask.py" %*\n', encoding="utf-8")
print("BAT_OK")
