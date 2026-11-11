# -*- coding: utf-8 -*-
"""MCP-smoke: полный цикл клиента против живого Raven.

Диагностика владельца: «Raven отвечает по MCP?» — одна команда. Проходит
настоящий рукопожатие initialize, уведомление initialized, tools/list и
tools/call (калькулятор) — то же, что сделает Claude Desktop при
подключении.

Использование:
  python tools/mcp_smoke.py                     # 127.0.0.1:8767, ключ из app/data/settings.json
  python tools/mcp_smoke.py --url http://192.168.1.5:8767 --key K     # чужая машина
  python tools/mcp_smoke.py --url http://127.0.0.1:8767 --no-call     # без tools/call

Код выхода 0 = все шаги прошли. 404 значит, что Raven запущен старой
сборкой без /mcp; 401 — ключ не подошёл.
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = ROOT / "app" / "data" / "settings.json"
if not SETTINGS.is_file() and (ROOT / "data" / "settings.json").is_file():
    # В бандле script лежит в app/_internal/tools, поэтому корень — сам app.
    SETTINGS = ROOT / "data" / "settings.json"
CALC = {"name": "calculate", "arguments": {"expression": "2+2*20"}}


def _post(url, payload, key, timeout):
    req = urllib.request.Request(url, method="POST",
                                 data=json.dumps(payload).encode("utf-8"))
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    if key:
        req.add_header("Authorization", "Bearer " + key)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def key_from_settings(path):
    """Платформенный ключ из settings.json Raven (секреты за DPAPI)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError:
        return ""
    key = data.get("platform_key") or ""
    if isinstance(key, str) and key.startswith("dpapi:"):
        try:
            src = str(Path(__file__).resolve().parents[1])
            if src not in sys.path:
                sys.path.insert(0, src)
            import secretbox
            key = secretbox.unprotect_value(key)
        except Exception as e:
            print(f"  не удалось расшифровать ключ из {path}: {e}",
                  file=sys.stderr)
            return ""
    return key.strip()


def main():
    # Windows CI использует charmap: русская диагностика не должна ронять smoke.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="MCP-проверка живого Raven")
    ap.add_argument("--url", default="http://127.0.0.1:8767")
    ap.add_argument("--key", default="")
    ap.add_argument("--settings", default=str(SETTINGS),
                    help="settings.json, откуда взять platform_key")
    ap.add_argument("--no-call", action="store_true",
                    help="не запускать tools/call")
    ap.add_argument("--timeout", type=int, default=15)
    args = ap.parse_args()

    url = args.url.rstrip("/") + "/mcp"
    key = args.key or key_from_settings(args.settings)
    if not key:
        print(f"нет ключа: передай --key или проверь {args.settings} "
              "(ключ platform_key)", file=sys.stderr)
        return 2

    fails = []

    # 1. рукопожатие
    try:
        st, raw = _post(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                              "params": {"protocolVersion": "2025-06-18",
                                         "capabilities": {},
                                         "clientInfo": {"name": "mcp_smoke"}}},
                        key, args.timeout)
        res = json.loads(raw.decode("utf-8")).get("result", {})
        print(f"1. initialize: {st}, сервер {res.get('serverInfo', {}).get('name', '?')} "
              f"v{res.get('serverInfo', {}).get('version', '?')}, "
              f"протокол {res.get('protocolVersion', '?')}")
        if st != 200 or res.get("serverInfo", {}).get("name") != "raven":
            fails.append("initialize")
    except urllib.error.HTTPError as e:
        print(f"1. initialize: HTTP {e.code} — "
              + ("нет /mcp: Raven старой сборки?" if e.code == 404
                 else "ключ не подошёл" if e.code == 401 else "ошибка"))
        return 1
    except Exception as e:
        print(f"1. initialize: сервер не отвечает: {e}")
        return 1

    # 2. уведомление initialized — 202 без тела
    try:
        st, raw = _post(url, {"jsonrpc": "2.0",
                              "method": "notifications/initialized"},
                        key, args.timeout)
        print(f"2. initialized: {st} (ожидался 202, тело пустое: {raw == b''})")
        if st != 202 or raw:
            fails.append("initialized")
    except Exception as e:
        fails.append("initialized")
        print(f"2. initialized: ошибка: {e}")

    # 3. список инструментов
    try:
        st, raw = _post(url, {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                        key, args.timeout)
        tools = json.loads(raw.decode("utf-8")).get("result", {}).get("tools", [])
        names = [t["name"] for t in tools]
        leaked = [n for n in ("run_command", "write_file", "delete_file")
                  if n in names]
        print(f"3. tools/list: {st}, инструментов {len(names)}: "
              + ", ".join(names[:6]) + ("…" if len(names) > 6 else ""))
        if leaked:
            fails.append("tools/list: утекли confirm-инструменты " + str(leaked))
        if not names:
            fails.append("tools/list пуст")
    except Exception as e:
        fails.append("tools/list")
        print(f"3. tools/list: ошибка: {e}")

    # 4. вызов инструмента — до настоящего диспетчера Raven
    if not args.no_call:
        try:
            st, raw = _post(url, {"jsonrpc": "2.0", "id": 4,
                                  "method": "tools/call", "params": CALC},
                            key, args.timeout)
            res = json.loads(raw.decode("utf-8")).get("result", {})
            text = (res.get("content") or [{}])[0].get("text", "")
            ok = res.get("isError") is False and "42" in text
            print(f"4. tools/call calculate 2+2*20: {st}, ответ «{text}» "
                  f"(ожидался 42)")
            if not ok:
                fails.append("tools/call")
        except Exception as e:
            fails.append("tools/call")
            print(f"4. tools/call: ошибка: {e}")

    if fails:
        print("MCP FAIL: " + "; ".join(fails), file=sys.stderr)
        return 1
    print("MCP OK: рукопожатие, список и вызов инструмента прошли")
    return 0


if __name__ == "__main__":
    sys.exit(main())
