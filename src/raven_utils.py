# -*- coding: utf-8 -*-
"""Хелперы Raven, не зависящие от маршрутов: сеть, память, рутины, гигиена.

Выделено из backend.py. Функции принимают store/llama/state явно —
циклических импортов нет.
"""
import json
import logging
import os
import re
import subprocess
import time
import urllib.request
from pathlib import Path

from gen_slot import AUX_WAIT_S, slot_call
from raven_protocol import parse_raven_reply

log = logging.getLogger("raven.utils")

def find_free_port(start: int, tries: int = 30) -> int:
    import socket
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return start


def local_ips() -> set:
    """
    IPv4-адреса этого компьютера в локальной сети. UDP-connect до внешнего
    адреса пакетов не отправляет — ОС просто выбирает маршрут; работает и
    без интернета (важен интерфейс по умолчанию).
    Нужно для Host-проверки чужих устройств и построения ссылок доступа.
    """
    import socket
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            ip = info[4][0]
            if ip and ":" not in ip and not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.add(ip)
        finally:
            s.close()
    except OSError:
        pass
    return ips


def bump_stat(store, key, n=1):
    store.set_meta("stat_" + key, int(store.get_meta("stat_" + key, "0")) + n)


def audit_tool(audit_path: Path, cid, name, args, perm, allowed, result):
    """
    Журнал действий агента (data/tools_audit.jsonl): инструмент, аргументы,
    уровень разрешения, чем кончилось. Агент выполняет команды на машине
    владельца — без такого журнала «что произошло» восстанавливается только
    по чату. Ошибки записи журнала не должны ломать сам инструмент.
    """
    try:
        entry = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "cid": cid,
            "tool": name,
            "args": {k: str(v)[:300] for k, v in (args or {}).items()},
            "permission": perm,
            "allowed": bool(allowed),
            "ok": not str(result).startswith("Ошибка"),
            "result_head": str(result)[:300],
        }
        Path(audit_path).parent.mkdir(parents=True, exist_ok=True)
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def collect_due_reminders(store, state):
    """
    Срок напоминания подошёл: отметить сработавшим (ежедневные — на завтра),
    положить в очередь уведомлений UI. Единая реализация для /api/notifications
    и планировщика: раньше логика жила в двух копиях и планировщика не было
    вовсе — без окна напоминания просто копились.
    """
    fired = []
    for r in store.reminders_due():
        store.reminders_mark_fired(
            r["id"],
            next_at=time.time() + 86400 if r["every"] == "daily" else None)
        state["notifications"].append(
            {"id": "n" + str(time.time()), "title": "Напоминание",
             "text": r["text"], "ts": time.time()})
        fired.append(r)
    return fired


def auto_extract_memory(store, llama, cid, brain, cloud_model, settings, state):
    """Память 2.0: тихо извлекаем 1-2 устойчивых факта из последнего обмена."""
    try:
        msgs = store.get_messages(cid)
        user_text = next((m["content"] for m in reversed(msgs) if m["role"] == "user"), "")
        if len(user_text) < 20:
            return
        existing = {m["content"] for m in store.list_memories(60)}
        raw = slot_call(state, cid, lambda: llama.chat_once([
            {"role": "system", "content":
                "Извлеки из СООБЩЕНИЯ ПОЛЬЗОВАТЕЛЯ до 2 устойчивых фактов о нём "
                "лично (имя, профессия, проекты, предпочтения, цели, окружение). "
                "НИКОГДА не извлекай факты об ассистенте, программе Raven или "
                "модели I.R. — только о пользователе. Только явные и полезные "
                "для персонализации. Верни строго JSON "
                '{"facts": ["...", "..."]} или {"facts": []} без markdown.'},
            {"role": "user", "content": user_text[:2000]},
        ], max_tokens=150, temperature=0.2), wait_s=AUX_WAIT_S, fallback="")
        if not raw:
            return
        m = re.search(r"\{[\s\S]*\}", raw)
        if not m:
            return
        facts = json.loads(m.group(0)).get("facts") or []
        for fact in facts[:2]:
            if isinstance(fact, str) and len(fact.strip()) > 3 and fact.strip() not in existing:
                store.add_memory(fact.strip(), source="auto")
                existing.add(fact.strip())
    except Exception:
        pass


def make_lesson(store, llama, state, user_text, answer_text, answer_len=0):
    """
    ▼-фидбэк: I.R. сам формулирует урок, который войдёт в промпт.

    Раньше урок писали в двух местах и по-разному («Урок: …» с source=lesson
    здесь и голая строка с source=model в маршруте фидбэка), поэтому каждый
    читатель видел только половину уроков. Теперь запись одна.
    """
    try:
        lesson = slot_call(state, "урок", lambda: llama.chat_once([
            {"role": "system", "content":
                "Владелец оценил ответ ассистента как неудачный. Сформулируй ОДИН "
                "короткий урок для ассистента (1 предложение, что делать иначе). "
                "Опирайся на причину: длинно/коротко/не по делу/неполно/неверно. "
                "Верни только текст урока без кавычек."},
            {"role": "user", "content":
                "Запрос: " + user_text[:400] + chr(10) + chr(10) +
                "Ответ (был неудачным): " + answer_text[:600] +
                (chr(10) + "Длина ответа: " + str(answer_len) + " символов."
                 if answer_len else "")},
        ], max_tokens=80, temperature=0.3), wait_s=AUX_WAIT_S, fallback="")
        lesson = (lesson or "").strip().strip(chr(34)).strip()
        if not (10 <= len(lesson) <= 200):
            return ""
        full = "Урок: " + lesson
        # kind="lesson" обязательно: без него урок находился только фильтром
        # по source, а читатель вида list_memories(kind="lesson") его не видел
        if store.find_memory_by_text(full):
            return lesson
        store.add_memory(full, source="lesson", kind="lesson")
        return lesson
    except Exception:
        return ""


def generate_title_async(store, llama, cid, state):
    """Авто-заголовок диалога силами I.R. (короткий, осмысленный)."""
    try:
        if store.get_conv_field(cid, "titled"):
            return
        first_user = next((m["content"] for m in store.get_messages(cid)
                           if m["role"] == "user"), "")
        if not first_user:
            return
        title = slot_call(state, cid, lambda: llama.chat_once([
            {"role": "system", "content":
                "Придумай очень короткий заголовок диалога (3-5 слов, на языке "
                "пользователя). Без кавычек и точки в конце. Верни только заголовок."},
            {"role": "user", "content": first_user[:500]},
        ], max_tokens=24, temperature=0.3), wait_s=AUX_WAIT_S, fallback="")
        if not title:
            return
        for ch in ('"', "'", "«", "»", "\n", "\r", "."):
            title = title.replace(ch, " ")
        title = title.strip()[:60]
        if title and len(title) >= 3:
            store.rename_conversation(cid, title)
        store.mark_titled(cid)
    except Exception:
        pass


def windows_autostart(enabled: bool, exe_path: str):
    """Ярлык в автозагрузке Windows."""
    startup = Path(os.path.expandvars(
        r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"))
    lnk = startup / "Raven.lnk"
    try:
        if enabled:
            ps = ("$ws = New-Object -ComObject WScript.Shell;"
                  "$lnk = $ws.CreateShortcut('" + str(lnk).replace("\\", "/") + "');"
                  "$lnk.TargetPath = '" + exe_path.replace("\\", "/") + "';"
                  "$lnk.WorkingDirectory = '" + str(Path(exe_path).parent).replace("\\", "/") + "';"
                  "$lnk.Save()")
            subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           check=True, timeout=30, creationflags=0x08000000)
        elif lnk.exists():
            lnk.unlink()
        return True
    except Exception:
        return False


def _fetch_weather(city: str) -> str:
    """Открытый open-meteo (без ключей): текущая погода + прогноз на день."""
    try:
        import urllib.parse as _up
        g = urllib.request.urlopen(
            "https://geocoding-api.open-meteo.com/v1/search?name="
            + _up.quote(city) + "&count=1&language=ru", timeout=8)
        gl = json.loads(g.read()).get("results") or []
        if not gl:
            return "город не найден"
        lat, lon = gl[0]["latitude"], gl[0]["longitude"]
        f = urllib.request.urlopen(
            "https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
            "&current=temperature_2m,weather_code,wind_speed_10m"
            "&daily=temperature_2m_max,temperature_2m_min,"
            "precipitation_probability_max&timezone=auto&forecast_days=1"
            % (lat, lon), timeout=8)
        w = json.loads(f.read())
        cur, day = w["current"], w["daily"]
        codes = {0: "ясно", 1: "почти ясно", 2: "переменная облачность",
                 3: "облачно", 45: "туман", 48: "изморозь", 51: "морось",
                 53: "морось", 55: "морось", 61: "дождь", 63: "дождь",
                 65: "ливень", 66: "ледяной дождь", 67: "ледяной дождь",
                 71: "снег", 73: "снег", 75: "снегопад", 77: "снежные зёрна",
                 80: "ливни", 81: "ливни", 82: "сильные ливни",
                 85: "снегопад", 86: "снегопад", 95: "гроза",
                 96: "гроза с градом", 99: "гроза с градом"}
        desc = codes.get(int(cur.get("weather_code") or 0), "нет данных")
        out = (f"сейчас {cur['temperature_2m']:+.0f}°, {desc}, "
               f"ветер {(cur.get('wind_speed_10m') or 0):.0f} км/ч")
        tmax = (day.get("temperature_2m_max") or [None])[0]
        tmin = (day.get("temperature_2m_min") or [None])[0]
        if tmax is not None and tmin is not None:
            out += f"; днём {tmax:+.0f}°…{tmin:+.0f}°"
        pmax = (day.get("precipitation_probability_max") or [None])[0]
        if pmax is not None:
            out += f", вероятность осадков {pmax}%"
        return out
    except Exception as e:
        return "не удалось получить (" + str(e) + ")"


def compose_briefing(store, llama, settings, cid):
    """
    Собрать утренний брифинг (погода + дела + память) и дописать его в
    диалог cid. Одна реализация для меню «☀ Утренний брифинг» и
    планировщика (ручной запуск и расписание не должны расходиться).
    """
    city = (settings.get("briefing_city") or "").strip()
    blocks = []
    blocks.append("Погода: " + (_fetch_weather(city) if city
                   else "город не задан (Настройки)"))
    # живая схема напоминаний: at / every / fired
    # (раньше читались due_at и done — колонок нет, поэтому
    # даты в брифинге не показывались никогда, а fired не
    # фильтровался: «выполненное» лезло в утреннюю сводку)
    live = [r for r in store.reminders_list()
            if not r.get("fired")]
    live.sort(key=lambda r: (r["at"] is None,
                             r["at"] or time.time()))
    if live:
        rows = []
        for r in live[:5]:
            when = (" (на " + time.strftime(
                "%d.%m %H:%M", time.localtime(r["at"]))
                + ")") if r.get("at") else ""
            again = (" · каждые " + r["every"]) \
                if r.get("every") else ""
            rows.append("- " + r["text"] + when + again)
        blocks.append("Дела и напоминания:\n" + "\n".join(rows))
    else:
        blocks.append("Дела: напоминаний нет.")
    mems = store.list_memories(limit=8)
    if mems:
        blocks.append("Свежее из памяти:\n" + "\n".join(
            "- " + m["content"][:120] for m in mems[:8]))
    blocks.append("Сейчас: "
                  + time.strftime("%d.%m.%Y %H:%M, %A"))
    data = "\n\n".join(blocks)
    text = ""
    if llama.state == "ready":
        try:
            text = llama.chat_once([
                {"role": "system", "content":
                    "Собери из данных утренний брифинг "
                    "владельца: погода, дела, заметки из "
                    "памяти. 4-6 коротких строк, по-русски, "
                    "без воды. В конце — один тег настроения."},
                {"role": "user", "content": data},
            ], max_tokens=300, temperature=0.5)
        except Exception:
            text = ""
    parsed = parse_raven_reply(text or "")
    body = parsed.text.strip() if parsed.text.strip() else data
    final = "☀ **Брифинг**\n\n" + body
    store.add_message(cid, "assistant", final)
    store.touch_conversation(cid)
    return final


def compose_day_summary(store, llama, settings, cid):
    """
    «Итоги дня» — вечерний аналог брифинга: чем владелец занимался
    (диалоги за сегодня) и что новое осело в памяти. Вызывается
    планировщиком (day_summary_enabled / day_summary_time).
    """
    day_start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    convs = [c for c in store.list_conversations()
             if c["updated_at"] >= day_start]
    blocks = []
    if convs:
        rows = [f"- «{c['title'][:60]}» — {c['message_count']} сообщ."
                for c in convs[:8]]
        blocks.append("Диалоги за день:" + chr(10) + chr(10).join(rows))
    else:
        blocks.append("Сегодня диалогов не было.")
    mems = [m for m in store.list_memories(limit=40)
            if m.get("created_at", 0) >= day_start]
    if mems:
        blocks.append("Новое в памяти:" + chr(10) + chr(10).join(
            "- " + m["content"][:120] for m in mems[:8]))
    else:
        blocks.append("Сегодня память не пополнялась.")
    blocks.append("Сейчас: " + time.strftime("%d.%m.%Y %H:%M"))
    data = chr(10).join(blocks)
    text = ""
    if llama.state == "ready":
        try:
            text = llama.chat_once([
                {"role": "system", "content":
                    "Собери из данных «итоги дня» владельца: чем занимались, "
                    "что запомнилось. 3-5 коротких строк, по-русски, тепло, "
                    "без воды. В конце — один тег настроения."},
                {"role": "user", "content": data},
            ], max_tokens=250, temperature=0.5)
        except Exception:
            text = ""
    parsed = parse_raven_reply(text or "")
    body = parsed.text.strip() if parsed.text.strip() else data
    final = "🌙 **Итоги дня**" + chr(10) * 2 + body
    store.add_message(cid, "assistant", final)
    store.touch_conversation(cid)
    return final


def memory_graph_data(store, limit=80):
    """Граф памяти: узлы — воспоминания, связи — общие редкие слова.
    Lite-версия Graphiti: тот же принцип (сущности+связи), но на SQLite
    без внешней графоразы."""
    mems = store.list_memories(limit=limit)
    stop = {"который", "которая", "которое", "потому", "чтобы", "тогда",
            "сейчас", "время", "пользователь", "владелец", "наприм"}
    bags = []
    for m in mems:
        words = {w for w in re.findall(r"[а-яёa-z]{5,}", m["content"].lower())
                 if w not in stop}
        bags.append((m, words))
    nodes = [{"id": m["id"], "label": m["content"][:70],
              "kind": m.get("kind", "fact"),
              "ts": m.get("created_at")} for m, _ in bags]
    links = []
    for i in range(len(bags)):
        for j in range(i + 1, len(bags)):
            shared = bags[i][1] & bags[j][1]
            if len(shared) >= 2:
                links.append({"source": bags[i][0]["id"],
                              "target": bags[j][0]["id"],
                              "w": len(shared)})
    links.sort(key=lambda l: -l["w"])
    return {"nodes": nodes, "links": links[:150]}


def memory_consolidate(store, threshold=0.62, preview=False):
    """Слияние почти-дублей памяти: остаётся самая полная формулировка.
    preview=True — вернуть пары, ничего не удаляя."""
    mems = store.list_memories(limit=400)
    bags = []
    for m in mems:
        words = {w for w in re.findall(r"[а-яёa-z]{4,}", m["content"].lower())}
        bags.append((m, words))

    pairs = []
    for i in range(len(bags)):
        for j in range(i + 1, len(bags)):
            wi, wj = bags[i][1], bags[j][1]
            if not wi or not wj:
                continue
            inter = len(wi & wj)
            jac = inter / len(wi | wj)
            if jac >= threshold and bags[i][0]["id"] != bags[j][0]["id"]:
                keep, drop = ((bags[i], bags[j])
                              if len(bags[i][0]["content"]) >=
                              len(bags[j][0]["content"]) else (bags[j], bags[i]))
                pairs.append({"keep": keep[0]["content"],
                              "keep_id": keep[0]["id"],
                              "drop": drop[0]["content"],
                              "drop_id": drop[0]["id"]})

    if preview:
        return {"pairs": [{"keep": p["keep"], "drop": p["drop"]}
                          for p in pairs], "merged": 0}

    # удаляем drop-версии, кроме тех, что кто-то оставил как keep
    keeps = {p["keep_id"] for p in pairs}
    removed = 0
    for p in pairs:
        if p["drop_id"] in keeps:
            continue
        store.delete_memory(p["drop_id"])
        removed += 1
    return {"merged": removed, "pairs": len(pairs)}


def _content_disposition(fname_ascii: str, fname_utf: str) -> str:
    """RFC 6266: ASCII-фолбэк + filename* в UTF-8 (заголовки не терпят кириллицу)."""
    quoted = urllib.parse.quote(fname_utf)
    return f'attachment; filename="{fname_ascii}"; filename*=UTF-8\'\'{quoted}'


ATTACH_TTL_DAYS = 3


def hygiene_clean(data_dir: Path):
    """
    Гигиена данных: LRU кэша TTS (100 МБ), скриншоты (последние 50) и
    вложения.

    Вложения чистятся по возрасту особенно охотно: путь к ним живёт только в
    рабочей копии настроек запроса (_extra_roots в RUNTIME_ONLY_SETTINGS),
    то есть после перезапуска Raven файл уже недостижим ни для модели, ни для
    UI — он просто занимает диск.
    """
    removed = {"tts": 0, "shots": 0, "attachments": 0}
    try:
        tts_dir = Path(data_dir) / "tts_cache"
        if tts_dir.exists():
            files = sorted(tts_dir.glob("*.wav"), key=lambda f: f.stat().st_mtime,
                           reverse=True)
            total = 0
            for f in files:
                total += f.stat().st_size
                if total > 100_000_000:
                    f.unlink(missing_ok=True)
                    removed["tts"] += 1
        shots = Path(data_dir) / "screenshots"
        if shots.exists():
            sf = sorted(shots.glob("screenshot_*.png"),
                        key=lambda f: f.stat().st_mtime, reverse=True)
            for f in sf[50:]:
                f.unlink(missing_ok=True)
                removed["shots"] += 1
        att = Path(data_dir) / "attachments"
        if att.exists():
            cutoff = time.time() - ATTACH_TTL_DAYS * 86400
            for f in att.iterdir():
                try:
                    if f.is_file() and f.stat().st_mtime < cutoff:
                        f.unlink(missing_ok=True)
                        removed["attachments"] += 1
                except OSError:
                    continue
        if any(removed.values()):
            log.info("гигиена: удалено %s", removed)
    except Exception as e:
        # раньше молча проглатывалось всё — каталог мог не чиститься месяцами
        log.warning("гигиена %s упала: %s", data_dir, e)
    return removed
