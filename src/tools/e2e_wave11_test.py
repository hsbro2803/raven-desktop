# -*- coding: utf-8 -*-
"""E2E волны 11 «руки»: screen_find (VL-координаты), screen_move, отказ в одобрении.

Безопасный профиль: реальный клик не выполняется ни разу — подтверждение
отклоняется, курсор двигается только в углы экрана.
"""
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8767"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # src/


def api(path, data=None, method=None, raw=False, timeout=300):
    h = {"Content-Type": "application/json"} if isinstance(data, dict) else {}
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else data,
        headers=h, method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return body if raw else json.loads(body.decode("utf-8"))


def chat(cid, text, approve_tools=()):
    """approve_tools — какие confirm-инструменты автоодобрять.

    По умолчанию всё отклоняется: реальные клики/печать в тестах не выполняются.
    """
    req = urllib.request.Request(
        BASE + "/api/chat",
        data=json.dumps({"conversation_id": cid, "content": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    tools, approvals, done, err = [], [], None, None
    with urllib.request.urlopen(req, timeout=900) as r:
        buf = b""
        while True:
            chunk = r.read1(1024)
            if not chunk:
                break
            buf += chunk
            while b"\n\n" in buf:
                raw, buf = buf.split(b"\n\n", 1)
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                ev = json.loads(line[5:])
                if ev["type"] == "tool":
                    tools.append(ev)
                elif ev["type"] == "approval":
                    approvals.append(ev)
                    api("/api/approve",
                        {"id": ev["id"],
                         "approved": ev["tool"] in approve_tools})
                elif ev["type"] == "done":
                    done = ev
                elif ev["type"] == "error":
                    err = ev["message"]
    return tools, approvals, done, err


print("1) hands.py: чистые функции")
import hands
b = hands.screen_size()
print("   экран:", b)
assert b["w"] >= 800 and b["h"] >= 600
mods, keys = hands.parse_combo("ctrl+s")
assert mods == [0x11] and keys == [(0x53, False)], "ctrl+s"
assert hands.parse_combo("alt+f4") == ([0x12], [(0x73, False)]), "alt+f4"
assert hands.parse_combo("!") == ([], [(0x31, True)]), "!"  # shift+1 по раскладке
assert hands.parse_combo("й") == ([], [(0x51, False)]), "кириллица по раскладке"
assert hands.parse_grounding(
    '[{"bbox_2d": [100, 200, 300, 400]}]', 1920, 1080)[4] == "", "bbox абсолютные"
assert hands.parse_grounding("[]", 1920, 1080) is None, "пусто"
print("   парсер клавиш и grounding — ок")

print("2) Статус: зрение доступно")
st = api("/api/status")
print("   vision:", st.get("vision"))
assert (st.get("vision") or {}).get("available"), "нет VL-модели"

print("3) Настройки: hands_enabled есть и переключается")
cur = api("/api/settings")["settings"]["hands_enabled"]
api("/api/settings", {"settings": {"hands_enabled": not cur}})
flipped = api("/api/settings")["settings"]["hands_enabled"]
api("/api/settings", {"settings": {"hands_enabled": cur}})
restored = api("/api/settings")["settings"]["hands_enabled"]
print("   было:", cur, "→ перевернулось:", flipped, "→ вернули:", restored)
assert flipped == (not cur) and restored == cur

print("4) screen_move (auto, без одобрения): курсор в угол")
cid = api("/api/conversations", {})["conversation"]["id"]
tools, approvals, done, err = chat(
    cid, "Вызови инструмент screen_move с x=15 и y=15. Других инструментов "
         "не вызывай, потом ответь одним словом.")
names = [t["tool"] for t in tools if t["phase"] == "call"]
print("   инструменты:", names, "| одобрений:", len(approvals), "| err:", err)
assert "screen_move" in names, "screen_move не вызван"
assert not approvals, "screen_move не должен требовать одобрения"
mv = [t for t in tools if t["tool"] == "screen_move" and t["phase"] == "result"][0]
print("   результат:", mv["result"][:120])
assert mv.get("ok") and "ОК" in mv["result"]

print("5) screen_find (auto): VL находит поле Поиска на панели задач")
tools, approvals, done, err = chat(
    cid, "Вызови инструмент screen_find с target='поле Поиск на панели "
         "задач' и назови координаты из его результата. Других инструментов "
         "не вызывай.")
names = [t["tool"] for t in tools if t["phase"] == "call"]
print("   инструменты:", names, "| err:", err)
assert "screen_find" in names, "screen_find не вызван"
sf = [t for t in tools if t["tool"] == "screen_find" and t["phase"] == "result"][0]
print("   результат:", (sf.get("result") or "")[:200])
assert sf.get("ok"), f"screen_find упал: {sf.get('result')}"
assert "Координаты центра" in (sf.get("result") or ""), "VL не нашёл цель"
m = re.search(r"Координаты центра: (\d+), (\d+)", sf["result"])
x, y = int(m.group(1)), int(m.group(2))
assert 0 <= y < b["h"] and y > b["h"] * 0.7, f"Поиск должен быть внизу экрана, а не ({x}, {y})"
assert x < 600, f"Поле Поиска у левого края панели, а центр ({x}, {y})"
print(f"   Поиск найден: ({x}, {y}) — внизу слева, как и должно быть")

print("6) Отказ в одобрении: screen_click отклоняют — курсор не трогаем")
cid2 = api("/api/conversations", {})["conversation"]["id"]
tools, approvals, done, err = chat(
    cid2, "Выполни строго один инструмент: screen_click с x=960 и y=540. "
          "Вызови его прямо сейчас, не спрашивая.")
names = [t["tool"] for t in tools if t["phase"] == "call"]
appr = [a for a in approvals if a["tool"] == "screen_click"]
dec = [t for t in tools if t["tool"] == "screen_click" and t["phase"] == "result"]
print("   инструменты:", names, "| карточек одобрения:", len(appr), "| err:", err)
assert len(appr) == 1, "одобрение screen_click не запросили"
assert dec and "отклонил" in (dec[0].get("result") or ""), \
    f"клик должен быть отклонён, а результат: {dec and dec[0].get('result')}"
print("   результат:", dec[0]["result"][:120])

print("E2E_W11_OK")
