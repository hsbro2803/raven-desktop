# -*- coding: utf-8 -*-
"""E2E волна 7: артефакты 2.0 — svg/html/mermaid/chart через живую модель."""
import json
import urllib.request

BASE = "http://127.0.0.1:8767"


def api(path, data=None, method=None, raw=False, headers=None, timeout=300):
    h = {"Content-Type": "application/json" if isinstance(data, dict)
         else "application/octet-stream"}
    h.update(headers or {})
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else data,
        headers=h,
        method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return body if raw else json.loads(body.decode("utf-8"))


def chat(cid, text):
    req = urllib.request.Request(
        BASE + "/api/chat",
        data=json.dumps({"conversation_id": cid, "content": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    tools, done, err = [], None, None
    with urllib.request.urlopen(req, timeout=600) as r:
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
                if ev["type"] == "approval":
                    api("/api/approve", {"id": ev["id"], "approved": True})
                elif ev["type"] == "done":
                    done = ev
                elif ev["type"] == "error":
                    err = ev["message"]
    arts = (done or {}).get("artifacts") or []
    return arts, done, err


print("0) Vendor-статика")
for pth in ("/vendor/mermaid.min.js", "/vendor/chart.umd.js"):
    code = urllib.request.urlopen(BASE + pth, timeout=10).getcode()
    print("  ", pth, "->", code)
    assert code == 200

print("0b) Инструменты выключены на время проверки артефактов")
api("/api/settings", {"settings": {"agent_tools": False}})

print("1) SVG-логотип")
cid = api("/api/conversations", {})["conversation"]["id"]
cid = api("/api/conversations", {})["conversation"]["id"]
arts, done, err = chat(cid, "Через протокол артефактов сделай svg-блок: логотип "
                               "Raven — оранжевый шестиугольник с глазом в центре. "
                               "Только блок, без лишних слов.")
kinds = [a["kind"] for a in arts]
print("   артефакты:", kinds, "| err:", err)
assert "svg" in kinds, "svg-артефакта нет"
svg = [a for a in arts if a["kind"] == "svg"][0]
assert "<svg" in svg["content"], "в svg-артефакте нет <svg>"
print("   контент:", svg["content"][:80])

print("2) Mermaid-диаграмма")
cid = api("/api/conversations", {})["conversation"]["id"]
arts, done, err = chat(cid, "Через протокол артефактов сделай mermaid-блок: "
                            "flowchart из трёх шагов приготовления кофе. Только блок.")
kinds = [a["kind"] for a in arts]
assert "mermaid" in kinds, "mermaid-артефакта нет"
mm = [a for a in arts if a["kind"] == "mermaid"][0]
print("   mermaid:", mm["content"][:60].replace("\n", " "))
assert "graph" in mm["content"] or "flowchart" in mm["content"]

print("3) Chart.js-график")
cid = api("/api/conversations", {})["conversation"]["id"]
arts, done, err = chat(cid, "Через протокол артефактов сделай chart-блок: bar-график "
                            "продаж по кварталам (12, 19, 15, 25). Только блок.")
kinds = [a["kind"] for a in arts]
assert "chart" in kinds, "chart-артефакта нет"
ch = [a for a in arts if a["kind"] == "chart"][0]
cfg = json.loads(ch["content"])
assert cfg["type"] == "bar" and cfg["data"]["datasets"], "chart-конфиг не разобрался"
print("   chart: type=bar, datasets =", len(cfg["data"]["datasets"]))

print("4) HTML-страница")
cid = api("/api/conversations", {})["conversation"]["id"]
arts, done, err = chat(cid, "Через протокол артефактов сделай html-блок: мини-страница "
                            "'Привет от Raven' с оранжевым заголовком. Только блок.")
kinds = [a["kind"] for a in arts]
assert "html" in kinds, "html-артефакта нет"
page = [a for a in arts if a["kind"] == "html"][0]
assert "Raven" in page["content"], "в html нет текста"
print("   html:", len(page["content"]), "символов")

print("5) Гнёзда: у каждого диалога свой артефакт верного типа")
all_kinds = set()
for c in api("/api/conversations")["conversations"]:
    for a in api(f"/api/artifacts/{c['id']}")["artifacts"]:
        all_kinds.add(a["kind"])
nkinds = sorted(all_kinds)
print("   типы в гнёздах:", nkinds)
assert set(["svg", "mermaid", "chart", "html"]) <= set(nkinds), "типов в гнёздах меньше"
# файлы доступны по url
svg_url = None
for c in api("/api/conversations")["conversations"]:
    for a in api(f"/api/artifacts/{c['id']}")["artifacts"]:
        if a["kind"] == "svg":
            svg_url = a["url"]
assert svg_url, "svg не найден в гнёздах"
body = urllib.request.urlopen(BASE + svg_url, timeout=10).read()
assert b"<svg" in body
print("   svg-файл скачивается ✓")

print("6) Экспорт: новые типы восстанавливаются в Markdown")
md = api(f"/api/export/{cid}?fmt=md", raw=True).decode("utf-8")
assert "```" in md
print("   экспорт ок,", len(md), "байт")

api("/api/settings", {"settings": {"agent_tools": True}})
print("E2E_W7_OK")
