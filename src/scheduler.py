# -*- coding: utf-8 -*-
"""Планировщик Raven: напоминания, брифинг по расписанию, затухание памяти.

Раньше напоминание превращалось в уведомление только когда окно само
опросило /api/notifications: приложение в трее молчало, а без окна напоминания
копились до следующего запуска. Теперь фоновый поток сам проверяет сроки,
кладёт уведомление в очередь UI и (по настройке) показывает тост Windows.
Здесь же — утренний брифинг по расписанию (briefing_enabled/briefing_time)
и суточное затухание уверенности памяти.

Поток не держит ссылок на backend: снаружи приходят колбэки fire_due и
compose_briefing, поэтому циклического импорта нет и тесты могут поднимать
планировщик с подставными функциями.
"""
import logging
import os
import subprocess
import threading
import time
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0

log = logging.getLogger("raven.scheduler")

TICK_S = 20          # период проверки сроков
TOAST_MAX_CHARS = 180

MACHINE_CARE_DISK_GB = 5.0    # меньше — Raven скоро некуда писать базу
MACHINE_CARE_RAM_PCT = 92     # выше — модель выдавит в подкачку
WATCH_MAX_NOTIFY = 3          # не превращать появление 50 файлов в 50 тостов

# снимки папок мониторинга: папка -> set(имён файлов); живёт в процессе
_watch_state = {}

_TOAST_PS = (
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications,"
    " ContentType = WindowsRuntime] | Out-Null;"
    "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
    "$t = $x.GetElementsByTagName('text');"
    "$t.Item(0).AppendChild($x.CreateTextNode($env:RAVEN_TOAST_TITLE)) | Out-Null;"
    "$t.Item(1).AppendChild($x.CreateTextNode($env:RAVEN_TOAST_TEXT)) | Out-Null;"
    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
    "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'"
    ").Show([Windows.UI.Notifications.ToastNotification]::new($x));"
)


def windows_toast(title: str, text: str) -> bool:
    """
    Тост Windows. Своего AUMID у неподписанного exe нет, поэтому используем
    AUMID PowerShell — тост уходит с «именем» PowerShell, но доходит. Текст
    передаётся через переменные окружения: в аргументах командной строки
    кавычки и кириллица экранируются ненадёжно.
    """
    try:
        env = os.environ.copy()
        env["RAVEN_TOAST_TITLE"] = (title or "Raven")[:120]
        env["RAVEN_TOAST_TEXT"] = (text or "")[:TOAST_MAX_CHARS]
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", _TOAST_PS],
            timeout=20, creationflags=CREATE_NO_WINDOW, env=env,
        )
        return True
    except Exception as e:
        log.warning("тост не удался: %s", e)
        return False


def _ram_load() -> int:
    """Процент загрузки ОЗУ (GlobalMemoryStatusEx) или -1, если не удалось."""
    try:
        import ctypes

        class _MEM(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        m = _MEM()
        m.dwLength = ctypes.sizeof(_MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return int(m.dwMemoryLoad)
    except Exception:
        return -1


def _disk_free_gb(path) -> float:
    try:
        import shutil
        return round(shutil.disk_usage(str(path)).free / 1e9, 1)
    except Exception:
        return -1.0


def machine_care_pass(store, notify, data_dir):
    """
    «Забота о машине» (из ИДЕИ_СВЕЖИЕ.md): диск почти кончился или ОЗУ
    забита — Raven сам скажет, а не молча начнёт глючить. Раз в сутки
    максимум: уведомление не должно превращаться в спам каждые 20 секунд.
    """
    if not store.load_settings().get("machine_care", True):
        return
    today = time.strftime("%Y-%m-%d")
    if store.get_meta("last_machine_care_day", "") == today:
        return
    problems = []
    free = _disk_free_gb(data_dir)
    if 0 <= free < MACHINE_CARE_DISK_GB:
        problems.append(f"на диске осталось {free} ГБ — базе и артефактам "
                        "скоро некуда писать")
    ram = _ram_load()
    if 0 <= ram and ram >= MACHINE_CARE_RAM_PCT:
        problems.append(f"ОЗУ загружено на {ram}% — модель выдавит в подкачку")
    store.set_meta("last_machine_care_day", today)
    if problems:
        notify("Забота о машине", "; ".join(problems) + ".")
        log.info("забота о машине: %s", "; ".join(problems))


def watch_pass(store, notify):
    """
    «Мониторинг папок»: в выбранных папках появился новый файл — тост
    «глянуть?». Без рекурсии, только верхний уровень; первый проход делает
    тихий снимок (иначе после каждого запуска Raven рапортует обо ВСЕХ
    старых файлах). Пропавшие файлы отмечаются молча.
    """
    raw = (store.load_settings().get("watch_paths") or "").strip()
    if not raw:
        _watch_state.clear()
        return
    folders = [p.strip() for p in raw.split(";") if p.strip()]
    for folder in folders:
        try:
            names = {e.name for e in os.scandir(folder) if e.is_file()}
        except OSError:
            _watch_state.pop(folder, None)
            continue
        known = _watch_state.get(folder)
        if known is None:
            _watch_state[folder] = names
            continue
        fresh = names - known
        if fresh:
            listed = sorted(fresh)[:WATCH_MAX_NOTIFY]
            tail = f" … и ещё {len(fresh) - len(listed)}" \
                if len(fresh) > len(listed) else ""
            label = os.path.basename(folder.rstrip("\\/")) or folder
            notify("Мониторинг папок",
                   f"В «{label}» появилось: " + ", ".join(listed) + tail)
            log.info("мониторинг: в %s новые файлы: %s", folder,
                     ", ".join(sorted(fresh)[:10]))
            # хуки «когда в папке появляются файлы — сделать…»
            try:
                for h in (store.hooks_for_event("folder_change", folder)
                          or []):
                    if h["action"] == "notify":
                        notify("🪝 Хук: папка " + label,
                               h["action_text"][:160])
                    elif h["action"] == "memory":
                        store.add_memory(h["action_text"], source="hook")
                        notify("🪝 Хук: запомнил", h["action_text"][:160])
            except Exception as e:
                log.warning("хук folder_change упал: %s", e)
        _watch_state[folder] = names


def _scheduled_once(store, settings, meta_key, hhmm, conv_title, compose,
                    llama, what):
    """Однократно в сутки после hhmm — собрать композитом в диалог conv_title."""
    try:
        h, m = (int(x) for x in hhmm.split(":")[:2])
    except Exception:
        log.warning("кривое время %r для %s — пропущено", hhmm, what)
        return
    now = time.localtime()
    target = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, h, m, 0, 0, 0, -1))
    if time.time() < target:
        return
    today = time.strftime("%Y-%m-%d", now)
    if store.get_meta(meta_key, "") == today:
        return
    conv = next((c for c in store.list_conversations()
                 if c["title"] == conv_title), None)
    if not conv:
        conv = store.create_conversation(conv_title)
    try:
        compose(store, llama, settings, conv["id"])
    finally:
        # день ставим даже при ошибке мозга: иначе неудавшаяся рутина
        # пересобиралась бы каждые TICK_S до конца дня
        store.set_meta(meta_key, today)
    log.info("%s собран в диалог «%s»", what, conv_title)


def _maybe_briefing(store, llama, compose_briefing):
    """Один раз в сутки после briefing_time — брифинг в диалог «☀ Брифинги»."""
    settings = store.load_settings()
    if not settings.get("briefing_enabled"):
        return
    _scheduled_once(store, settings, "last_briefing_day",
                    str(settings.get("briefing_time") or "09:00"),
                    "☀ Брифинги", compose_briefing, llama, "утренний брифинг")


def _maybe_day_summary(store, llama, compose_day_summary):
    """Один раз в сутки вечером — «итоги дня» в диалог «🌙 Итоги дня»."""
    settings = store.load_settings()
    if not settings.get("day_summary_enabled"):
        return
    _scheduled_once(store, settings, "last_day_summary_day",
                    str(settings.get("day_summary_time") or "21:00"),
                    "🌙 Итоги дня", compose_day_summary, llama, "итоги дня")


def backup_pass(store, settings, build_zip, notify=None):
    """Расписание бэкапов: раз в N дней — ZIP в указанную папку.

    build_zip() — колбэк, собирающий бэкап-байты (build_backup_bytes из
    backend; в тестах подменяется). Возвращает имя файла или None."""
    if not settings.get("backup_enabled"):
        return None
    dest = Path(str(settings.get("backup_dir") or ""))
    if not dest.is_dir():
        return None
    try:
        days = max(1, int(settings.get("backup_days", 7)))
    except (TypeError, ValueError):
        days = 7
    last = 0.0
    try:
        last = float(store.get_meta("last_backup_ts", "0") or 0)
    except Exception:
        last = 0.0
    if time.time() - last < days * 86400:
        return None
    import time as _t
    name = "raven-backup-" + _t.strftime("%Y%m%d_%H%M") + ".zip"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / name).write_bytes(build_zip())
    try:
        store.set_meta("last_backup_ts", str(time.time()))
    except Exception:
        pass
    if notify:
        notify("Бэкап", "Скопирован в " + str(dest / name))
    return name


def webdav_pass(store, settings, build_zip, notify=None):
    """Облачный бэкап (WebDAV): раз в сутки — ZIP от build_zip() в облако,
    на сервере хранятся последние webdav_keep штук (ротация там же).

    Успех ставит last_webdav_backup_day; ошибка сети не портит сутки,
    но и не молотит каждые 20 с: повтор не раньше чем через полчаса,
    тост о неудаче — один раз в день. Возвращает имя файла или None."""
    if not settings.get("webdav_enabled"):
        return None
    if not (settings.get("webdav_token") or "").strip():
        return None
    today = time.strftime("%Y-%m-%d")
    if store.get_meta("last_webdav_backup_day", "") == today:
        return None
    try:
        last_fail = float(store.get_meta("last_webdav_fail_ts", "0") or 0)
    except Exception:
        last_fail = 0.0
    if time.time() - last_fail < 1800:
        return None
    try:
        keep = max(1, int(settings.get("webdav_keep", 10)))
    except (TypeError, ValueError):
        keep = 10
    import time as _t
    name = "raven-backup-" + _t.strftime("%Y%m%d_%H%M") + ".zip"
    try:
        from webdav import WebDav
        dav = WebDav(settings.get("webdav_url"),
                     settings.get("webdav_token"),
                     settings.get("webdav_folder"))
        done, removed = dav.upload_backup(name, build_zip(), keep)
    except Exception as e:
        store.set_meta("last_webdav_fail_ts", str(time.time()))
        log.warning("облачный бэкап не удался: %s", e)
        if notify and store.get_meta("last_webdav_fail_day", "") != today:
            store.set_meta("last_webdav_fail_day", today)
            notify("Облачный бэкап", "не удался: " + str(e)[:140])
        return None
    store.set_meta("last_webdav_backup_day", today)
    store.set_meta("last_webdav_fail_ts", "0")
    tail = f", убрано старых: {removed}" if removed else ""
    if notify:
        notify("Облачный бэкап", f"Выгружен {done} в облако{tail}.")
    log.info("облачный бэкап: %s выгружен%s", done, tail)
    return done


def start(store, llama, fire_due, compose_briefing, notify=None, data_dir=None,
          compose_day_summary=None, stop=None, backup_build=None,
          check_missions=None):
    """
    Запустить фоновый цикл. fire_due() — отметить подошедшие напоминания и
    вернуть их список; compose_briefing / compose_day_summary — рутины
    брифинга и «итогов дня»; notify(title, text) — уведомить владельца
    (очередь UI + тост); data_dir — чей диск проверять в «заботе о машине»;
    stop — Event для аккуратной остановки (для тестов);
    check_missions() — запустить подошедшие миссии (полноценные агентные
    ходы, сами себя запускают через spawn). Возвращает поток.
    """
    stop = stop or threading.Event()

    def loop():
        last_decay_day = None
        while not stop.is_set():
            if stop.wait(TICK_S):
                break
            if check_missions:
                try:
                    check_missions()
                except Exception as e:
                    log.warning("тик миссий упал: %s", e)
            try:
                settings = store.load_settings()
                fired = fire_due() or []
                for r in fired:
                    log.info("напоминание сработало: %s", r.get("text", ""))
                    if settings.get("os_toasts", True):
                        windows_toast("Напоминание", r.get("text", ""))
            except Exception as e:
                log.warning("тик напоминаний упал: %s", e)
            try:
                _maybe_briefing(store, llama, compose_briefing)
            except Exception as e:
                log.warning("тик брифинга упал: %s", e)
            try:
                if compose_day_summary is not None:
                    _maybe_day_summary(store, llama, compose_day_summary)
            except Exception as e:
                log.warning("тик итогов дня упал: %s", e)
            try:
                if notify is not None:
                    watch_pass(store, notify)
            except Exception as e:
                log.warning("тик мониторинга папок упал: %s", e)
            try:
                if backup_build is not None:
                    backup_pass(store, settings, backup_build, notify)
            except Exception as e:
                log.warning("тик бэкапа упал: %s", e)
            try:
                if backup_build is not None:
                    webdav_pass(store, settings, backup_build, notify)
            except Exception as e:
                log.warning("тик облачного бэкапа упал: %s", e)
            try:
                today = time.strftime("%Y-%m-%d")
                if last_decay_day != today:
                    last_decay_day = today
                    if notify is not None:
                        machine_care_pass(store, notify, data_dir or ".")
                    n = store.memory_decay_pass()
                    if n:
                        log.info("затухание памяти: %d фактов", n)
            except Exception as e:
                log.warning("тик затухания памяти упал: %s", e)

    t = threading.Thread(target=loop, daemon=True, name="raven-scheduler")
    t.start()
    return t
