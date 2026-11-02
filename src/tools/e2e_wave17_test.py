# -*- coding: utf-8 -*-
"""E2E волны 17 «файлы и проекты»: прикрепление, drag&drop-путь, папка проекта."""
import json
import time
import urllib.request

BASE = "http://127.0.0.1:8767"


def api(path, data=None, method=None, timeout=900, raw=False, headers=None):
    h = {"Content-Type": "application/json"} if isinstance(data, dict) else {}
    h.update(headers or {})
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode("utf-8") if isinstance(data, dict) else data,
        headers=h, method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
        return b if raw else json.loads(b)


def chat(cid, text, timeout=600):
    req = urllib.request.Request(
        BASE + "/api/chat",
        data=json.dumps({"conversation_id": cid, "content": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    tools, done = [], None
    with urllib.request.urlopen(req, timeout=timeout) as r:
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
                elif ev["type"] == "done":
                    done = ev
    names = [t["tool"] for t in tools if t["phase"] == "call"]
    answer = (done["message"] or {}).get("content", "") if done else ""
    return names, answer, tools


print("1) Прикрепление файла байтами → модель читает")
cid = api("/api/conversations", {})["conversation"]["id"]
content = "Секретная фраза для волны 17: фиолетовый слон танцует вальс."
meta = api("/api/attach", content.encode("utf-8"), method="POST", raw=False,
           headers={"Content-Type": "application/octet-stream",
                    "X-Filename": urllib.parse.quote("wave17-заметка.txt")})
print("   attach:", meta.get("name"), "|", meta.get("size"), "байт")
assert meta.get("path"), "нет пути вложения"
assert meta.get("text_path"), "текстовая выжимка не создана"

names, answer, _ = chat(cid, "Пользователь прикрепил файл: "
                        + meta["path"] + " — прочитай его инструментом "
                        "read_file и процитируй точную фразу.")
print("   ответ:", answer[:120])
assert "фиолетовый слон танцует вальс" in answer.lower() or \
       "фиолетовый слон" in answer.lower(), "модель не прочитала вложение"
print("   прочитано ✓")

print("2) Прикрепление по пути (/api/attach_path)")
meta2 = api("/api/attach_path", {"path": r"L:\проекты\Raven\Raven Desktop\src\tools\e2e_wave17_test.py"})
assert meta2.get("path"), "attach_path не сработал"
print("   attach:", meta2.get("name"), "|", meta2.get("size"), "байт")
assert meta2["size"] > 1000

print("3) Папка проекта: set → list_dir → clear")
res = api("/api/project", {"path": r"L:\проекты\Raven\Raven Desktop\src\tools"})
print("   проект:", res.get("path"), "| файлов в топе:", len(res.get("top", [])))
assert res.get("ok") and res.get("top"), "проект не открылся"
names, answer, _ = chat(cid, "Открой список файлов активного проекта "
                        "инструментом list_dir и назови любой файл "
                        "с расширением .json, если он там есть.")
print("   ответ:", answer[:120])
res = api("/api/project", {"path": ""})
print("   очистка:", res.get("cleared"))

print("E2E_W17_OK")
