# -*- coding: utf-8 -*-
"""
Плагины-инструменты: plugins/*.py превращаются в умения агента.

Зачем: после 27 встроенных инструментов рост набора дальше должен идти не
через правку tools_def.py и новую «волну», а через пользователя. Один файл —
один инструмент; список схем, уровень разрешения и подпись для UI подтягиваются
автоматически.

Молчаливое правило по умолчанию — confirm. Плагин выполняет произвольный код
от имени пользователя, поэтому «auto» обязан быть заявлен явно в самом файле,
а не доставаться по умолчанию.

Файл плагина:

    TOOL = {
        "name": "text_stats",                 # обязателен, латиницей и без пробелов
        "description": "…для модели…",        # обязательно
        "parameters": {…JSON schema…},        # необязательно (пустой объект — без аргументов)
        "permission": "auto",                 # необязательно; по умолчанию confirm
    }

    def run(args, ctx) -> str:
        ...                                   # текст ответа модели; ошибки — строкой "Ошибка: …"
"""
import importlib.util
import json
import logging
import re
import threading
import time

import tools_def

log = logging.getLogger("raven.plugins")

PLUGIN_TIMEOUT = 120          # зависший плагин не должен вешать весь раунд агента
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
BANNED = {t["function"]["name"] for t in tools_def.TOOLS_SCHEMA}


class Plugins:
    def __init__(self, plugins_dir, max_per_scan=40):
        self.dir = plugins_dir
        self.max_per_scan = max_per_scan
        self.tools = {}          # name -> {"meta":…, "run":…, "file":…}
        self.errors = {}         # имя файла -> текст ошибки
        self.scanned_at = 0.0
        self._lock = threading.Lock()
        self._stamp = None

    # ---------- сканирование ----------
    def _dir_stamp(self):
        try:
            files = sorted(self.dir.glob("*.py"))
        except OSError:
            return None
        return tuple((f.name, f.stat().st_mtime_ns, f.stat().st_size)
                     for f in files)

    def scan(self, force=False):
        """
        Пересобрать реестр. Возвращает статистику. Ошибка одного файла не
        должна ронять ни загрузку, ни остальные плагины.
        """
        stamp = self._dir_stamp()
        if not force and stamp == self._stamp:
            return self.status()
        found, errors = {}, {}
        try:
            files = sorted(self.dir.glob("*.py"))[: self.max_per_scan]
        except OSError as e:
            files = []
            errors["_папка"] = str(e)
        for f in files:
            if f.name.startswith("_"):
                continue
            try:
                meta, run = self._load(f)
            except Exception as e:
                errors[f.name] = f"{type(e).__name__}: {e}"
                log.warning("плагин %s не загрузился: %s", f.name, e)
                continue
            name = meta["name"]
            if name in BANNED:
                errors[f.name] = f"имя «{name}» занято встроенным инструментом"
                continue
            if name in found:
                errors[f.name] = f"имя «{name}» уже заявлено другим плагином"
                continue
            if name in self.tools and self.tools[name]["file"] == f:
                meta["loaded_at"] = self.tools[name]["meta"].get("loaded_at")
            found[name] = {"meta": meta, "run": run, "file": f}
        with self._lock:
            self.tools = found
            self.errors = errors
            self.scanned_at = time.time()
            self._stamp = self._dir_stamp()
        if errors:
            log.warning("плагины: %s загружено, %s с ошибками", len(found), len(errors))
        return self.status()

    def _load(self, path):
        mod_name = f"raven_plugin_{path.stem}"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec is None or spec.loader is None:
            raise RuntimeError("не удалось открыть модуль")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        raw = getattr(module, "TOOL", None) or {}
        name = str(raw.get("name") or getattr(module, "NAME", "") or path.stem)
        name = name.strip().lower().replace("-", "_")
        if not NAME_RE.match(name):
            raise RuntimeError(f"неподходящее имя инструмента: {name!r}")
        description = str(raw.get("description")
                          or getattr(module, "DESCRIPTION", "") or "").strip()
        if not description:
            raise RuntimeError("пустое описание: модель не поймёт, когда звать инструмент")
        run = getattr(module, "run", None)
        if not callable(run):
            raise RuntimeError("нет функции run(args, ctx)")
        permission = str(raw.get("permission")
                         or getattr(module, "PERMISSION", "confirm"))
        if permission not in ("auto", "confirm"):
            permission = "confirm"
        params = raw.get("parameters") or getattr(module, "PARAMETERS", None) \
            or {"type": "object", "properties": {}, "required": []}
        summary = raw.get("summary") or getattr(module, "SUMMARY", None)
        return ({"name": name, "description": description,
                 "parameters": params, "permission": permission,
                 "summary": summary, "file": path.name}, run)

    # ---------- наружу ----------
    def knows(self, name):
        with self._lock:
            return name in self.tools

    def schemas(self):
        with self._lock:
            items = list(self.tools.values())
        out = []
        for item in items:
            meta = item["meta"]
            out.append({
                "type": "function",
                "function": {
                    "name": meta["name"],
                    "description": meta["description"][:1000],
                    "parameters": meta["parameters"],
                },
            })
        return out

    def permission(self, name):
        with self._lock:
            item = self.tools.get(name)
        return item["meta"]["permission"] if item else None

    def summary(self, name, args):
        with self._lock:
            item = self.tools.get(name)
        if not item:
            return None
        custom = item["meta"].get("summary")
        if callable(custom):
            try:
                return str(custom(args))[:120]
            except Exception as e:
                return f"плагин {name}: подпись упала ({e})"
        if custom:
            return str(custom)[:120]
        return f"плагин {name}: " + json.dumps(
            args, ensure_ascii=False)[:80]

    def call(self, name, args, ctx):
        """
        Запуск с таймаутом. Нить-работник остаётся висеть (убивать чужой код
        посередине опаснее, чем дождаться), но раунд агента не блокируется.
        """
        with self._lock:
            item = self.tools.get(name)
        if not item:
            return f"Ошибка: плагин {name} не загружен"
        box = {"text": None, "error": None}

        def work():
            try:
                box["text"] = item["run"](args or {}, ctx)
            except Exception as e:
                box["error"] = f"{type(e).__name__}: {e}"

        t = threading.Thread(target=work, name=f"plugin-{name}", daemon=True)
        t.start()
        t.join(PLUGIN_TIMEOUT)
        if t.is_alive():
            return (f"Ошибка: плагин {name} не ответил за "
                    f"{PLUGIN_TIMEOUT} секунд и брошен")
        if box["error"]:
            log.warning("плагин %s упал: %s", name, box["error"])
            return f"Ошибка: плагин {name}: {box['error']}"
        text = box["text"]
        if text is None:
            return "Ошибка: плагин ничего не вернул (run обязан вернуть строку)"
        return text if isinstance(text, str) else json.dumps(
            text, ensure_ascii=False)

    def status(self):
        with self._lock:
            return {
                "dir": str(self.dir),
                "count": len(self.tools),
                "tools": [
                    {"name": i["meta"]["name"],
                     "permission": i["meta"]["permission"],
                     "file": i["meta"]["file"],
                     "description": i["meta"]["description"][:160]}
                    for i in self.tools.values()
                ],
                "errors": dict(self.errors),
                "scanned_at": self.scanned_at,
            }
