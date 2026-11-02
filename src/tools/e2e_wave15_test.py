# -*- coding: utf-8 -*-
"""E2E волны 15 «картинки»: generate_image (SD-Turbo локально)."""
import json
import os
import time
import urllib.request

BASE = "http://127.0.0.1:8767"


def api(path, data=None, method=None, timeout=900, raw=False):
    h = {"Content-Type": "application/json"} if isinstance(data, dict) else {}
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else data,
        headers=h, method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
        return b if raw else json.loads(b)


print("1) generate_image через чат")
cid = api("/api/conversations", {})["conversation"]["id"]
req = urllib.request.Request(
    BASE + "/api/chat",
    data=json.dumps({"conversation_id": cid,
                     "content": "Нарисуй картинку инструментом generate_image: "
                                "a cute raven mascot with orange accents, "
                                "digital art. Других инструментов не вызывай."}).encode("utf-8"),
    headers={"Content-Type": "application/json"}, method="POST")
res_path, tools = None, []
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
                if ev["tool"] == "generate_image" and ev["phase"] == "result":
                    res_path = ev.get("result") or ""

names = [t["tool"] for t in tools if t["phase"] == "call"]
print("   инструменты:", names)
assert "generate_image" in names, "generate_image не вызван"

import re
m = re.search(r"image_\d{8}_\d{6}[^\s:]*\.png", res_path or "")
assert m, f"путь к картинке не найден в результате: {res_path[:120]}"
fname = m.group(0)
p = "app/data/screenshots/" + fname
print("   файл:", p, "|", os.path.getsize(p) // 1024, "КБ")
assert os.path.getsize(p) > 20000, "картинка слишком маленькая"

img = api(f"/api/screenshots/{fname}", raw=True)
print("   раздаётся по HTTP:", len(img) // 1024, "КБ, PNG:", img[:4] == b"\x89PNG")
assert img[:4] == b"\x89PNG"

print("E2E_W15_OK")
