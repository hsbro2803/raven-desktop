# -*- coding: utf-8 -*-
"""Мониторинг сайтов Raven — строго по явной просьбе владельца.

Ничего не мониторится само: владелец говорит «следи за example.com» —
агент вызывает site_watch(start). Список живёт в настройках (переживает
перезапуск — владелец ведь попросил, а не «до закрытия окна»). Состояния:
доступен/недоступен и хэш содержимого (sha256 нормализованного текста) —
ловит и «лёг», и «страницу обновили». Первая проверка — тихий базлайн,
уведомления только на переходы. Максимум 10 URL.

Проверки не идут через nettext.search_web — только прямое чтение страницы
(nettext.read_page), чтобы мониторить именно адрес владельца.
"""
import hashlib
import json
import re
import threading
import time

MAX_URLS = 10
CHECK_TIMEOUT = 12          # с на один запрос
LOOP_PERIOD = 20            # с между циклами проверки сроков
MIN_INTERVAL = 1            # минута
MAX_INTERVAL = 120

_thread = None
_stop = threading.Event()


# ---------- хранилище (настройки) ----------
def load_rules(settings) -> list:
    raw = settings.get("site_watch") or ""
    try:
        rules = json.loads(raw) if raw else []
    except (ValueError, TypeError):
        rules = []
    return rules if isinstance(rules, list) else []


def save_rules(rules: list, settings) -> None:
    """Сохранить правила: зеркалом в переданный dict (живое состояние) и
    через общий store (если доступен) — чтобы пережить перезапуск."""
    payload = json.dumps(rules, ensure_ascii=False)
    settings["site_watch"] = payload
    save = settings.get("_save_settings")
    if callable(save):
        save({"site_watch": payload})


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def _content_hash(text: str) -> str:
    return hashlib.sha256(_norm_text(text).encode("utf-8")).hexdigest()


def _norm_url(url: str) -> str:
    u = (url or "").strip()
    if u and not u.lower().startswith(("http://", "https://")):
        u = "https://" + u
    return u.rstrip("/")


# ---------- проверка одного URL ----------
def probe(url: str, fetcher=None) -> dict:
    """Проба: {up: bool, hash: str, http: int, error: str}."""
    fetch = fetcher or _default_fetch
    try:
        res = fetch(url)
    except Exception as e:
        return {"up": False, "hash": "", "http": 0, "error": str(e)[:120]}
    if res.get("error"):
        return {"up": False, "hash": "", "http": 0,
                "error": str(res["error"])[:120]}
    text = res.get("text", "") or ""
    return {"up": bool(text.strip()) or bool(res.get("title")),
            "hash": _content_hash(text),
            "http": int(res.get("http") or 0), "error": ""}


def _default_fetch(url: str) -> dict:
    import nettext
    return nettext.read_page(url)


# ---------- фон ----------
def _due(rule, now: float) -> bool:
    last = rule.get("last_check") or 0
    return now - last >= (rule.get("interval_min") or 5) * 60


def check_once(rules: list, fetcher=None) -> list:
    """Один цикл: вернуть [(rule, переход или None)]. Мутит last/hash/status."""
    events = []
    now = time.time()
    for rule in rules:
        if not _due(rule, now):
            continue
        res = probe(rule["url"], fetcher)
        prev_up = rule.get("up")
        prev_hash = rule.get("hash")
        rule["last_check"] = now
        rule["up"] = res["up"]
        rule["http"] = res["http"]
        if res["error"]:
            rule["error"] = res["error"]
        baseline = prev_up is None or not prev_hash
        if res["up"] and baseline:
            rule["hash"] = res["hash"]      # тихий базлайн
            continue
        if not res["up"] and not baseline:
            if prev_up:
                events.append((rule, "down", res["error"] or "сайт не отвечает"))
            continue
        if res["up"] and prev_up is False:
            events.append((rule, "up", "сайт снова доступен"))
            # восстановление = новый базлайн: сайт мог обновиться, пока лежал
            rule["hash"] = res["hash"]
            continue
        if res["up"] and prev_hash and res["hash"] != prev_hash:
            events.append((rule, "content", "содержимое страницы изменилось"))
        rule["hash"] = res["hash"]
    return events


def start(notify, settings_getter, fetcher=None):
    """Фоновый поток. notify(title, text); settings_getter() → dict настроек."""
    global _thread

    def loop():
        while not _stop.is_set():
            try:
                rules = load_rules(settings_getter())
                if rules:
                    events = check_once(rules, fetcher)
                    if events:
                        save_rules(rules, settings_getter())
                    for rule, kind, msg in events:
                        host = re.sub(r"^https?://", "", rule["url"])[:60]
                        titles = {"down": "Сайт недоступен", "up": "Сайт доступен",
                                  "content": "Сайт изменился"}
                        notify(f"👁 {titles[kind]}: {host}", msg[:160])
            except Exception:
                pass
            _stop.wait(LOOP_PERIOD)

    stop_thread()
    _stop.clear()
    _thread = threading.Thread(target=loop, daemon=True, name="site-watch")
    _thread.start()


def stop_thread():
    _stop.set()


# ---------- инструмент агента ----------
def _host(url: str) -> str:
    return re.sub(r"^https?://", "", url)[:50] or url


def start_watch(url: str, interval_min, settings) -> tuple:
    u = _norm_url(url)
    if not u.startswith(("http://", "https://")):
        return False, "Ошибка: нужен http(s)-адрес сайта"
    try:
        iv = max(MIN_INTERVAL, min(MAX_INTERVAL, int(interval_min or 5)))
    except (TypeError, ValueError):
        iv = 5
    rules = load_rules(settings)
    if len(rules) >= MAX_URLS and not any(r["url"] == u for r in rules):
        return False, f"Ошибка: уже следим за {MAX_URLS} сайтами — больше не могу"
    for r in rules:
        if r["url"] == u:
            r["interval_min"] = iv
            save_rules(rules, settings)
            return True, (f"ОК: уже следил за {_host(u)}, интервал теперь "
                          f"{iv} мин.")
    rules.append({"url": u, "interval_min": iv, "added": time.time()})
    save_rules(rules, settings)
    # немедленная первая проба — базлайн без уведомления
    res = probe(u)
    rules[-1].update({"up": res["up"], "hash": res["hash"],
                      "http": res["http"], "last_check": time.time()})
    save_rules(rules, settings)
    state = "доступен" if res["up"] else f"НЕ отвечает ({res['error'] or 'нет текста'})"
    return True, (f"ОК: следим за {_host(u)} раз в {iv} мин. Первая проверка: "
                  f"сайт {state}. О переменах сообщу уведомлением.")


def stop_watch(url: str, settings) -> tuple:
    u = _norm_url(url)
    rules = load_rules(settings)
    kept = [r for r in rules if r["url"] != u]
    if len(kept) == len(rules):
        return False, f"За {_host(u)} я и не следил. Сейчас слежу за: " \
                      + (", ".join(_host(r["url"]) for r in rules) or "—")
    save_rules(kept, settings)
    return True, f"ОК: мониторинг {_host(u)} остановлен."


def status_text(settings) -> str:
    rules = load_rules(settings)
    if not rules:
        return ("Сейчас я ни за чем не слежу. Скажи «следи за "
                "https://…» — включу мониторинг и сообщу о переменах.")
    lines = []
    for r in rules:
        age = ""
        if r.get("last_check"):
            m = int((time.time() - r["last_check"]) / 60)
            age = f", проверял {m} мин назад" if m else ", проверял только что"
        up = r.get("up")
        st = "?" if up is None else ("доступен" if up else "НЕ отвечает")
        lines.append(f"• {_host(r['url'])} — {st} "
                     f"(раз в {r.get('interval_min', 5)} мин{age})")
    return "Слежу за сайтами:\n" + "\n".join(lines)
