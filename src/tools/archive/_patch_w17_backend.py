# -*- coding: utf-8 -*-
"""Волна 17: файлы (прикрепление) и папки проектов."""
import io

p = "backend.py"
s = io.open(p, encoding="utf-8").read()

# ---------- 1) services: каталог вложений ----------
old = '''        "sd": sd_gen.SD(Path(data_dir).parent / "sd",
                        Path(data_dir) / "screenshots"),'''
new = '''        "sd": sd_gen.SD(Path(data_dir).parent / "sd",
                        Path(data_dir) / "screenshots"),
        "attachments": Path(data_dir) / "attachments",'''
assert s.count(old) == 1, "services sd"
s = s.replace(old, new)

old = '''    sd = services.get("sd")'''
new = '''    sd = services.get("sd")
    attachments_dir = Path(services.get("attachments") or
                           artifacts_root.parent / "attachments")'''
assert s.count(old) == 1, "unpack attachments"
s = s.replace(old, new)

# ---------- 2) маршруты /api/attach, /api/attach_path, /api/project ----------
anchor = '''                if path == "/api/feedback":'''
routes = '''                if path == "/api/attach":
                    # прикрепление файла: байты + X-Filename → вложение
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0:
                        return self._json({"error": "нет файла"}, 400)
                    if n > 50 * 1024 * 1024:
                        return self._json({"error": "файл больше 50 МБ"}, 400)
                    raw = self.rfile.read(n)
                    name = urllib.parse.unquote(
                        self.headers.get("X-Filename") or "файл")
                    name = re.sub(r'[\\\\/:*?"<>|]+', "-", name)[:80]
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    attachments_dir.mkdir(parents=True, exist_ok=True)
                    safe_name = f"{stamp}_{name}"
                    dest = attachments_dir / safe_name
                    dest.write_bytes(raw)
                    meta = {"name": name, "path": str(dest),
                            "size": len(raw), "text_path": None,
                            "preview": ""}
                    ext = name.rsplit(".", 1)[-1].lower() \\
                        if "." in name else ""
                    if ext == "pdf":
                        try:
                            from io import BytesIO
                            from pypdf import PdfReader
                            reader = PdfReader(BytesIO(raw))
                            text = chr(10).join(
                                (pg.extract_text() or "")
                                for pg in reader.pages)
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                        except Exception as e:
                            meta["preview"] = f"(PDF не прочитался: {e})"
                    elif ext in ("txt", "md", "py", "js", "json", "html",
                                 "css", "csv", "log", "ini", "cfg", "toml",
                                 "yaml", "yml", "xml", "sql", "sh", "bat"):
                        try:
                            text = raw.decode("utf-8")
                        except UnicodeDecodeError:
                            try:
                                text = raw.decode("cp1251")
                            except Exception:
                                text = ""
                        if text:
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                    return self._json(meta)

                if path == "/api/attach_path":
                    # прикрепление по локальному пути (файл уже на диске)
                    body = self._body()
                    src = Path(str(body.get("path") or "")).expanduser()
                    if not src.is_file():
                        return self._json({"error": "файл не найден"}, 400)
                    if src.stat().st_size > 50 * 1024 * 1024:
                        return self._json({"error": "файл больше 50 МБ"}, 400)
                    name = src.name
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    attachments_dir.mkdir(parents=True, exist_ok=True)
                    dest = attachments_dir / f"{stamp}_{name}"
                    shutil.copy2(src, dest)
                    meta = {"name": name, "path": str(dest),
                            "size": dest.stat().st_size, "text_path": None,
                            "preview": ""}
                    ext = name.rsplit(".", 1)[-1].lower() \\
                        if "." in name else ""
                    if ext in ("txt", "md", "py", "js", "json", "html",
                               "css", "csv", "log", "ini", "cfg", "toml",
                               "yaml", "yml", "xml", "sql", "sh", "bat"):
                        try:
                            text = dest.read_text("utf-8")
                        except UnicodeDecodeError:
                            try:
                                text = dest.read_text("cp1251")
                            except Exception:
                                text = ""
                        if text:
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                    elif ext == "pdf":
                        try:
                            from pypdf import PdfReader
                            reader = PdfReader(str(dest))
                            text = chr(10).join(
                                (pg.extract_text() or "")
                                for pg in reader.pages)
                            tp = dest.with_suffix(".extract.txt")
                            tp.write_text(text, "utf-8")
                            meta["text_path"] = str(tp)
                            meta["preview"] = text[:300]
                        except Exception as e:
                            meta["preview"] = f"(PDF не прочитался: {e})"
                    return self._json(meta)

                if path == "/api/project":
                    body = self._body()
                    path_p = str(body.get("path") or "").strip()
                    if not path_p:
                        store.save_settings({"project_dir": ""})
                        return self._json({"ok": True, "cleared": True})
                    pp = Path(path_p).expanduser()
                    if not pp.is_dir():
                        return self._json({"error": "папка не найдена"}, 400)
                    pp = Path(os.path.realpath(str(pp)))
                    store.save_settings({"project_dir": str(pp)})
                    items = []
                    try:
                        for it in sorted(pp.iterdir(),
                                         key=lambda x: x.name.lower())[:40]:
                            kind = "dir" if it.is_dir() else "file"
                            size = ("" if kind == "dir"
                                    else f" {it.stat().st_size} байт")
                            items.append(f"[{kind}] {it.name}{size}")
                    except Exception as e:
                        items.append(f"(не читается: {e})")
                    return self._json({"ok": True, "path": str(pp),
                                       "top": items})

                if path == "/api/feedback":'''
assert s.count(anchor) == 1, "feedback anchor"
s = s.replace(anchor, routes)

# ---------- 3) tool_ctx: _extra_roots ----------
old = '''                                tool_ctx = {
                                    "settings": settings, "knowledge": knowledge,
                                    "vision": vision, "shots_dir": shots_dir,
                                    "sd": sd,
                                }'''
new = '''                                settings["_extra_roots"] = [
                                    str(attachments_dir)]
                                if settings.get("project_dir"):
                                    settings["_extra_roots"].append(
                                        settings["project_dir"])
                                tool_ctx = {
                                    "settings": settings, "knowledge": knowledge,
                                    "vision": vision, "shots_dir": shots_dir,
                                    "sd": sd,
                                }'''
assert s.count(old) == 1, "tool_ctx"
s = s.replace(old, new)

# ---------- 4) системный промпт: активный проект ----------
old = '''    persona = PERSONAS.get(settings.get("persona", "ir"), "")
    if persona:
        lines.append(persona)'''
new = '''    persona = PERSONAS.get(settings.get("persona", "ir"), "")
    if persona:
        lines.append(persona)
    if settings.get("project_dir"):
        lines.append("Активный проект пользователя: "
                     + settings["project_dir"]
                     + " — файлы этой папки можно читать инструментами "
                       "read_file/list_dir/search_files.")
    if settings.get("_extra_roots"):
        lines.append("Прикреплённые файлы лежат в: "
                     + ", ".join(settings["_extra_roots"]))'''
assert s.count(old) == 1, "persona anchor"
s = s.replace(old, new)

io.open(p, "w", encoding="utf-8", newline="\n").write(s)
print("backend.py: волна 17 бэкенд")

# ---------- tools_def.py: _extra_roots ----------
p = "tools_def.py"
s = io.open(p, encoding="utf-8").read()
old = '''def _allowed_roots(settings) -> list:
    roots = []
    raw = (settings.get("agent_roots") or "").strip()
    if raw:
        for part in raw.split(";"):
            p = part.strip()
            if p and os.path.isdir(p):
                roots.append(os.path.realpath(p))
    if not roots:
        roots.append(os.path.realpath(os.path.expanduser("~")))
    return roots'''
new = '''def _allowed_roots(settings) -> list:
    roots = []
    raw = (settings.get("agent_roots") or "").strip()
    if raw:
        for part in raw.split(";"):
            p = part.strip()
            if p and os.path.isdir(p):
                roots.append(os.path.realpath(p))
    if not roots:
        roots.append(os.path.realpath(os.path.expanduser("~")))
    # вложения и активный проект всегда доступны инструментам
    for extra in settings.get("_extra_roots") or []:
        p = str(extra)
        if p and os.path.isdir(p):
            rp = os.path.realpath(p)
            if rp not in roots:
                roots.append(rp)
    return roots'''
assert s.count(old) == 1
io.open(p, "w", encoding="utf-8", newline="\n").write(s.replace(old, new))
print("tools_def.py: _extra_roots")
