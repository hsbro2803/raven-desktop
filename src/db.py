# -*- coding: utf-8 -*-
"""Хранилище Raven: разговоры, сообщения, долговременная память, настройки."""
import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'Новый диалог',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL,
    stopped INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (conversation_id) REFERENCES conversations (id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages (conversation_id, created_at);
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT,
    conversation_id TEXT,
    vote INTEGER NOT NULL,
    note TEXT DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    at REAL,
    every TEXT DEFAULT '',
    fired INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS usermeta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS srs_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL,
    doc_name TEXT NOT NULL DEFAULT '',
    due_at REAL NOT NULL,
    interval_days REAL NOT NULL DEFAULT 1,
    streak INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
"""

# Полнотекстовый индекс сообщений (FTS5, внешне-содержимый): LIKE %q% по
# сотням сообщений сканировал всю таблицу на каждый нажатый символ поиска.
# Сообщения никогда не UPDATE-ятся (regenerate = DELETE + INSERT), поэтому
# триггеров два — вставка и удаление.
FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content, content='messages', content_rowid='rowid'
);
CREATE TRIGGER IF NOT EXISTS messages_fts_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_fts_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content)
    VALUES ('delete', old.rowid, old.content);
END;
"""

# миграция: колонка source у памяти (manual | auto | model)
SCHEMA2 = """
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    up INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    due_at REAL NOT NULL,
    repeat_min INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS missions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    time TEXT NOT NULL,                 -- «HH:MM»
    days TEXT NOT NULL DEFAULT 'daily', -- daily | «пн,ср,вс»
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run TEXT NOT NULL DEFAULT '',  -- «YYYY-MM-DD» — не переигрывать день
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS hooks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event TEXT NOT NULL,                -- startup | tool_error | folder_change
    match TEXT NOT NULL DEFAULT '',     -- фильтр события (подстрока/путь)
    action TEXT NOT NULL,               -- notify | memory | mission
    action_text TEXT NOT NULL,
    cooldown_min INTEGER NOT NULL DEFAULT 10,
    last_fired REAL NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created REAL NOT NULL
);
"""
_MIGRATIONS = [
    "ALTER TABLE memories ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'",
    "ALTER TABLE conversations ADD COLUMN summary TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE conversations ADD COLUMN summarized_until REAL NOT NULL DEFAULT 0",
    "ALTER TABLE conversations ADD COLUMN titled INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE memories ADD COLUMN kind TEXT NOT NULL DEFAULT 'fact'",
    "ALTER TABLE memories ADD COLUMN conf REAL NOT NULL DEFAULT 0.8",
    "ALTER TABLE memories ADD COLUMN hits INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE memories ADD COLUMN last_used REAL NOT NULL DEFAULT 0",
    "ALTER TABLE conversations ADD COLUMN folder TEXT NOT NULL DEFAULT 'general'",
    "ALTER TABLE conversations ADD COLUMN parent_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE messages ADD COLUMN reasoning TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE messages ADD COLUMN trace TEXT NOT NULL DEFAULT ''",
]

DEFAULT_SETTINGS = {
    "system_prompt": (
        "Ты — I.R. (Intelligent Resource), интеллект личного ассистента Raven. "
        "Ты работаешь полностью локально на компьютере пользователя. "
        "Отвечай на языке пользователя (по умолчанию — русский), по делу и дружелюбно, без воды. "
        "Форматируй ответы в Markdown, код оформляй в блоки с указанием языка."
    ),
    "temperature": 0.5,
    "top_p": 0.95,
    "n_ctx": 8192,
    "n_predict": 2048,
    "gpu_mode": "auto",  # auto | gpu | cpu
    "thinking": False,   # размышления Qwen3 (дольше, но глубже)
    "model_path": "",    # пусто — авто-поиск в models/
    "cloud_base_url": "",  # пусто = OpenRouter; иной — любой OpenAI-совместимый API
    # ---- волна 1 ----
    "auto_tts": False,                       # озвучивать ответы автоматически
    "tts_voice": "Microsoft Irina Desktop",  # голос SAPI
    "tts_engine": "auto",                    # авто | sapi | piper
    "tts_rate": 0,                           # скорость речи (-10..10)
    "background": "blob",                    # blob | particles | off
    "tray": True,                            # жить в трее при закрытии окна
    "stt_lang": "ru",                        # язык распознавания речи
    "stt_model": "base",                     # tiny | base | small (точнее, но медленнее)
    # ---- волна 2: мозг ----
    "agent_tools": True,                     # инструменты агента (tool-calling)
    "recall_similar": True,                  # «мы это обсуждали»: подсказывать прошлые диалоги
    "self_reflection": False,                # LLM-судья: перепроверять большие ответы вторым проходом
    "day_summary_enabled": False,            # «итоги дня» вечером по расписанию
    "day_summary_time": "21:00",             # во сколько собирать итоги дня
    "agent_roots": "",                       # разрешённые корни для файлов, через ;
    "auto_memory": True,                     # авто-извлечение фактов из диалогов
    "knowledge_inject": True,                # подмешивать знания к вопросу
    # "cloud_enabled" удалён: переключатель мозга живёт в router_mode
    # (local | cloud | auto) и в наличии openrouter_key. Ключ, который никто
    # не читает и не пишет, — это вранье в настройках, а не настройка.
    "openrouter_key": "",                    # ключ OpenRouter (локально)
    "cloud_model": "anthropic/claude-3.5-haiku",
    "router_mode": "local",                  # local | cloud | auto
    # ---- волна 4: живость ----
    "autostart": False,                      # запускать Raven вместе с Windows
    "wake_filter": False,                    # в голосовом режиме ждать слово «Рэйвен»
    # ---- волна 6: платформа ----
    "platform_key": "",                      # ключ локального OpenAI-совместимого API
    "language": "ru",                        # язык интерфейса (ru | en)
    "sound_ready": True,                     # мягкий сигнал, когда мозг готов
    # ---- волна 3.2: доступ с других устройств (LAN) ----
    "lan_enabled": False,                    # слушать 0.0.0.0: тот же UI с телефона
    "lan_key": "",                           # ключ доступа для чужих адресов (генерится при включении)
    # ---- волна 10: мелочи ----
    "persona": "ir",                         # ir | coder | writer | operator
    "private_mode": False,                   # сессия без следа (переключается в шапке)
    # ---- волна 8: двери наружу ----
    "tg_token": "",                          # токен Telegram-бота (@BotFather)
    "tg_enabled": False,                     # включён ли бот
    "tg_allowed_users": "",                  # доп. username/id через запятую (пусто = только первый)
    "mcp_servers": "[]",                     # [{"name":"...","command":"..."}]
    "tg_api_base": "",                       # переопределение Bot API (для тестов)
    # ---- мониторинг сайтов (строго по просьбе владельца) ----
    "site_watch": "[]",                      # [{"url","interval_min","up","hash",...}]
    # ---- музыка (MusicGen-воркер) ----
    "music_python": "",                      # путь к системному питону с torch
    # ---- волна 11: руки ----
    "hands_enabled": True,                   # управление мышью/клавиатурой (с подтверждением)
    # ---- волна 12: рутины ----
    "briefing_city": "",                     # город для утреннего брифинга (open-meteo)
    "briefing_enabled": False,               # собирать брифинг автоматически по расписанию
    "briefing_time": "09:00",                # во сколько собирать брифинг
    "os_toasts": True,                       # показывать напоминания тостами Windows
    "machine_care": True,                    # забота о машине: диск < 5 ГБ / ОЗУ >= 92% — сказать
    "watch_paths": "",
    "backup_enabled": False,
    "backup_days": 7,
    "backup_dir": "",                       # следить за папками (через ;); новый файл — тост
    # ---- волна 20: облачный бэкап (WebDAV: Яндекс.Диск, Nextcloud…) ----
    "webdav_enabled": False,                # раз в сутки загружать ZIP в облако
    "webdav_url": "https://webdav.yandex.ru",
    "webdav_folder": "/Raven-бэкап/",       # папка на сервере
    "webdav_token": "",                     # OAuth-токен (секрет — DPAPI)
    "webdav_keep": 10,                      # сколько последних ZIP хранить
    # ---- волна 14: нативное окно (RavenWindow.exe) ----
    "native_window": True,
    # ---- волна 16: русская речь ----
    "stt_engine": "auto",                    # auto | whisper | gigaam
    # ---- волна 17: вложения и проект ----
    # ОБЯЗАТЕЛЬНО быть здесь: save_settings() пишет только ключи из
    # DEFAULT_SETTINGS. project_dir туда не попадал, поэтому выбранный
    # проект молча терялся при перезапуске Raven.
    "project_dir": "",                       # активная папка проекта
}

# Ключи, которые живут ТОЛЬКО в рабочей копии settings внутри запроса
# и специально не сохраняются (протухшие пути к вложениям никому не нужны).
RUNTIME_ONLY_SETTINGS = {"_extra_roots", "_save_settings"}


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "raven.db"
        self.settings_path = self.data_dir / "settings.json"
        self._lock = threading.Lock()
        self._conn = self._open()

    def _open(self):
        """Соединение + схема + миграции. Один раз при старте и при reopen()."""
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        try:
            conn.executescript(SCHEMA2)
        except Exception:
            pass
        for sql in _MIGRATIONS:
            try:
                conn.execute(sql)
            except sqlite3.OperationalError:
                pass  # уже есть
        conn.commit()
        self._conn = conn
        self.has_fts = True
        self._ensure_fts()
        return conn

    def _ensure_fts(self, force_rebuild=False):
        """
        Поднять FTS-индекс. Rebuild нужен один раз для старых баз (meta-флаг
        fts_built) и после восстановления из бэкапа, снятого до появления
        индекса, — иначе поиск молча ничего не находит.
        """
        conn = self._conn
        try:
            conn.executescript(FTS_SCHEMA)
            self.has_fts = True
        except sqlite3.OperationalError:
            # сборка sqlite без fts5 — работаем старым LIKE-путём
            self.has_fts = False
            return
        row = conn.execute(
            "SELECT value FROM usermeta WHERE key='fts_built'").fetchone()
        if not force_rebuild and row and row[0] == "1":
            return
        try:
            conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
            conn.execute(
                "INSERT INTO usermeta (key, value) VALUES ('fts_built', '1') "
                "ON CONFLICT(key) DO UPDATE SET value='1'")
            conn.commit()
        except sqlite3.OperationalError:
            self.has_fts = False

    def close(self):
        """Закрыть соединение, не трогая файлы (нужно перед подменой raven.db)."""
        with self._lock:
            try:
                self._conn.commit()
            except Exception:
                pass
            try:
                self._conn.close()
            except Exception:
                pass

    # ---------- разговоры ----------
    def list_conversations(self, limit=None, offset=0):
        # пагинация: у давнего пользователя сотни диалогов, и рендер всего
        # списка тормозил открытие окна; UI запрашивает страницу за страницей
        sql = ("SELECT c.id, c.title, c.updated_at, COUNT(m.id), "
               "COALESCE(c.folder, 'general'), COALESCE(c.parent_id, '') "
               "FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id "
               "GROUP BY c.id ORDER BY c.updated_at DESC")
        params = []
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params = [int(limit), int(offset)]
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            {"id": r[0], "title": r[1], "updated_at": r[2], "message_count": r[3],
             "folder": r[4], "parent_id": r[5]}
            for r in rows
        ]

    def count_conversations(self):
        with self._lock:
            return self._conn.execute(
                "SELECT COUNT(*) FROM conversations").fetchone()[0]

    # ---------- SRS-повторения знаний ----------
    def srs_upsert(self, doc_id, doc_name):
        """Карточка повторения для документа (или ничего, если уже есть)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM srs_cards WHERE doc_id=?", (doc_id,)).fetchone()
            if row:
                return row[0]
            cur = self._conn.execute(
                "INSERT INTO srs_cards (doc_id, doc_name, due_at, "
                "interval_days, streak, created_at) VALUES (?, ?, ?, 1, 0, ?)",
                (doc_id, doc_name, time.time(), time.time()))
            self._conn.commit()
            return cur.lastrowid

    def srs_due(self, limit=5):
        """Карточки, срок которых подошёл (порядок: старейший streak первым)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, doc_id, doc_name, interval_days, streak "
                "FROM srs_cards WHERE due_at <= ? "
                "ORDER BY streak, due_at LIMIT ?", (time.time(), limit)).fetchall()
        return [{"id": r[0], "doc_id": r[1], "doc_name": r[2],
                 "interval_days": r[3], "streak": r[4]} for r in rows]

    def srs_delete(self, card_id):
        """Убрать карточку (документ удалён из знаний)."""
        with self._lock:
            self._conn.execute("DELETE FROM srs_cards WHERE id=?", (card_id,))
            self._conn.commit()

    def srs_grade(self, card_id, good):
        """SM-2-lite: «помню» — интервал ×2.2, «забыл» — сутки и сброс."""
        with self._lock:
            row = self._conn.execute(
                "SELECT interval_days, streak FROM srs_cards WHERE id=?",
                (card_id,)).fetchone()
            if not row:
                return None
            interval, streak = row
            if good:
                interval = max(1.0, interval * 2.2)
                streak += 1
            else:
                interval, streak = 1.0, 0
            due = time.time() + interval * 86400
            self._conn.execute(
                "UPDATE srs_cards SET due_at=?, interval_days=?, streak=? "
                "WHERE id=?", (due, interval, streak, card_id))
            self._conn.commit()
            return {"interval_days": round(interval, 1), "streak": streak,
                    "due_in_days": round(interval, 1)}

    def srs_stats(self):
        """Сколько карточек ждёт повторения и сколько всего."""
        now = time.time()
        with self._lock:
            due = self._conn.execute(
                "SELECT COUNT(*) FROM srs_cards WHERE due_at <= ?",
                (now,)).fetchone()[0]
            total = self._conn.execute(
                "SELECT COUNT(*) FROM srs_cards").fetchone()[0]
        return {"due": due, "total": total}

    def create_conversation(self, title="Новый диалог"):
        cid = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO conversations (id, title, created_at, updated_at, titled) "
                "VALUES (?,?,?,?,0)",
                (cid, title, now, now),
            )
            self._conn.commit()
        return {"id": cid, "title": title, "updated_at": now, "message_count": 0}

    def set_conv_parent(self, cid, parent_id):
        """Запомнить связь форка с оригиналом (banner «Ветка от …»)."""
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET parent_id=? WHERE id=?",
                (parent_id or "", cid))
            self._conn.commit()

    def rename_conversation(self, cid, title):
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET title=?, updated_at=? WHERE id=?",
                (title, time.time(), cid),
            )
            self._conn.commit()

    def delete_conversation(self, cid):
        with self._lock:
            self._conn.execute("DELETE FROM messages WHERE conversation_id=?", (cid,))
            self._conn.execute("DELETE FROM conversations WHERE id=?", (cid,))
            self._conn.commit()

    def get_conv_field(self, cid, field):
        with self._lock:
            row = self._conn.execute(
                f"SELECT {field} FROM conversations WHERE id=?", (cid,)).fetchone()
        return row[0] if row else None

    def set_conv_summary(self, cid, summary, until_ts):
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET summary=?, summarized_until=? WHERE id=?",
                (summary, until_ts, cid))
            self._conn.commit()

    def mark_titled(self, cid):
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET titled=1 WHERE id=?", (cid,))
            self._conn.commit()

    def touch_conversation(self, cid):
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET updated_at=? WHERE id=?", (time.time(), cid)
            )
            self._conn.commit()

    # ---------- сообщения ----------
    def add_message(self, cid, role, content, stopped=False, reasoning="",
                    trace=""):
        mid = uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO messages (id, conversation_id, role, content, created_at, "
                "stopped, reasoning, trace) VALUES (?,?,?,?,?,?,?,?)",
                (mid, cid, role, content, now, int(stopped), reasoning or "",
                 trace or ""),
            )
            self._conn.commit()
        return {"id": mid, "conversation_id": cid, "role": role,
                "content": content, "created_at": now, "stopped": stopped}

    def get_messages(self, cid):
        # created_at на Windows тикает пачками (~15 мс), поэтому у подряд
        # идущих сообщений timestamp совпадает. Без rowid порядок таких пар
        # выбирает SQLite — и реплики диалога переставляются, а «последний
        # вопрос» перестаёт быть последним.
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, role, content, created_at, stopped, "
                "COALESCE(reasoning, ''), COALESCE(trace, '') FROM messages "
                "WHERE conversation_id=? ORDER BY created_at, rowid", (cid,)
            ).fetchall()
        return [{"id": r[0], "role": r[1], "content": r[2],
                 "created_at": r[3], "stopped": bool(r[4]),
                 "reasoning": r[5], "trace": r[6]} for r in rows]

    def db_check(self):
        """Целостность базы + счётчики (кнопка «Проверить базу»)."""
        with self._lock:
            row = self._conn.execute("PRAGMA integrity_check").fetchone()
            integrity = row[0] if row else "unknown"
            msgs = self._conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            convs = self._conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            fts = self._conn.execute(
                "SELECT COUNT(*) FROM messages_fts").fetchone()[0]
        return {"integrity": integrity, "messages": msgs,
                "conversations": convs, "fts_rows": fts,
                "fts_ok": fts == msgs,
                "checked": time.strftime("%Y-%m-%d %H:%M:%S")}

    def message_seq(self, msg_id):
        """Позиция сообщения в порядке вставки (rowid) — опора для срезов ниже."""
        with self._lock:
            row = self._conn.execute(
                "SELECT rowid FROM messages WHERE id=?", (msg_id,)).fetchone()
        return row[0] if row else None

    def delete_messages_from(self, cid, msg_id, inclusive=True):
        """
        Удалить сообщения от указанного и до конца диалога.

        Раньше для этого сравнивали created_at с поправкой в минус миллисекунда:
        при одинаковых timestamp у соседних реплик срезал либо лишнее (вопрос
        вместе с ответом), либо ничего — отсюда «нечего перегенерировать» на
        быстром железе. rowid уникален и растёт вместе с вставкой, поэтому
        спора о порядке нет.
        """
        seq = self.message_seq(msg_id)
        if seq is None:
            return 0
        op = ">=" if inclusive else ">"
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM messages WHERE conversation_id=? AND rowid" + op + "?",
                (cid, seq))
            self._conn.commit()
            return cur.rowcount

    def delete_message(self, msg_id):
        """Удалить одно сообщение по id (триггеры FTS почистят индекс)."""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM messages WHERE id=?", (msg_id,))
            self._conn.commit()
            return cur.rowcount

    def messages_upto(self, cid, msg_id, inclusive=True):
        """Сообщения диалога до msg_id включительно — в порядке вставки."""
        seq = self.message_seq(msg_id)
        if seq is None:
            return []
        op = "<=" if inclusive else "<"
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, role, content, created_at, stopped FROM messages "
                "WHERE conversation_id=? AND rowid" + op + "? ORDER BY rowid",
                (cid, seq)).fetchall()
        return [{"id": r[0], "role": r[1], "content": r[2],
                 "created_at": r[3], "stopped": bool(r[4])} for r in rows]

    # ---------- память ----------
    def list_memories(self, limit=40, kind=None):
        with self._lock:
            if kind:
                rows = self._conn.execute(
                    "SELECT id, content, created_at, source, kind, conf, hits FROM memories "
                    "WHERE kind=? ORDER BY created_at DESC LIMIT ?", (kind, limit)
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, content, created_at, source, kind, conf, hits FROM memories "
                    "ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
        return [{"id": r[0], "content": r[1], "created_at": r[2],
                 "source": r[3] if len(r) > 3 else "manual",
                 "kind": r[4] if len(r) > 4 else "fact",
                 "conf": r[5] if len(r) > 5 else 0.8,
                 "hits": r[6] if len(r) > 6 else 1} for r in rows]

    def add_memory(self, content, source="manual", kind="fact", conf=0.8):
        mid = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO memories (id, content, created_at, source, kind, conf, hits) "
                "VALUES (?,?,?,?,?,?,1)",
                (mid, content, time.time(), source, kind, conf),
            )
            self._conn.commit()
        return {"id": mid, "content": content, "source": source, "kind": kind}

    def list_lessons(self, limit=10):
        """
        Уроки — то, что владелец явно просил учесть.

        Здесь был рассинхрон двух поколений кода: автоизвлечение писало урок
        как source="lesson" (kind остался "fact"), а /api/feedback — как
        kind="lesson" (source "model"). Читатели искали каждый по своему
        признаку, поэтому в системный промпт попадала только половина уроков,
        и ни один из них не терялся громко. Берём оба признака.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, content, created_at, source, kind, conf, hits FROM memories "
                "WHERE kind='lesson' OR source='lesson' "
                "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = [{"id": r[0], "content": r[1], "created_at": r[2], "source": r[3],
                "kind": r[4], "conf": r[5], "hits": r[6]} for r in rows]
        out.reverse()          # старые первыми: модель читает их как нарастающий опыт
        return out

    def bump_memory(self, mid):
        with self._lock:
            self._conn.execute(
                "UPDATE memories SET hits=hits+1, last_used=?, conf=MIN(0.99, conf+0.02) "
                "WHERE id=?", (time.time(), mid))
            self._conn.commit()

    def find_memory_by_text(self, text):
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM memories WHERE content=?", (text,)).fetchone()
        return row[0] if row else None

    def memory_decay_pass(self, days_unused=45, floor=0.3, step=0.05):
        """
        Затухание памяти: факты, которыми давно не пользовались, медленно
        теряют уверенность (до floor). Ничего не удаляет — только conf;
        вычеркивать решает владелец или консолидация.
        """
        cutoff = time.time() - days_unused * 86400
        with self._lock:
            cur = self._conn.execute(
                "UPDATE memories SET conf = MAX(?, conf - ?) "
                "WHERE last_used < ? AND created_at < ? AND conf > ?",
                (floor, step, cutoff, cutoff, floor))
            self._conn.commit()
            return cur.rowcount

    def export_dialogue_pairs(self):
        """Пары (вопрос, ответ) из всех диалогов — сырьё для датасета I.R. V14."""
        with self._lock:
            convs = self._conn.execute(
                "SELECT id, title FROM conversations ORDER BY created_at"
            ).fetchall()
            pairs = []
            for cid, title in convs:
                msgs = self._conn.execute(
                    "SELECT role, content FROM messages WHERE conversation_id=? "
                    "ORDER BY created_at, rowid", (cid,),
                ).fetchall()
                question = None
                for role, content in msgs:
                    if role == "user":
                        question = content
                    elif role == "assistant" and question:
                        if len(question.strip()) > 3 and len(content.strip()) > 3:
                            pairs.append({"conversation": title,
                                          "instruction": question, "output": content})
                        question = None
        return pairs

    def delete_memory(self, mid):
        with self._lock:
            self._conn.execute("DELETE FROM memories WHERE id=?", (mid,))
            self._conn.commit()

    def search_messages(self, query, limit=25):
        """
        Полнотекстовый поиск по сообщениям (FTS5, префиксы словоформ) с
        ранжированием bm25 и подсветкой вхождения. Fallback — прежний LIKE,
        если в этой сборке sqlite нет fts5 или запрос не разобрался.
        """
        q = (query or "").strip()
        if not q:
            return []
        if self.has_fts:
            tokens = re.findall(r"\w{2,}", q.lower())[:8]
            if tokens:
                match = " OR ".join(
                    '"%s"*' % t.replace('"', '""') for t in tokens)
                try:
                    rows = self._conn.execute(
                        "SELECT m.conversation_id, c.title, m.role, m.id, "
                        "snippet(messages_fts, 0, '«', '»', ' … ', 14) "
                        "FROM messages_fts f "
                        "JOIN messages m ON m.rowid = f.rowid "
                        "JOIN conversations c ON c.id = m.conversation_id "
                        "WHERE messages_fts MATCH ? "
                        "ORDER BY bm25(messages_fts) LIMIT ?",
                        (match, limit)).fetchall()
                    return [{"conversation_id": r[0], "title": r[1],
                             "role": r[2], "message_id": r[3],
                             "snippet": r[4]} for r in rows]
                except sqlite3.OperationalError:
                    pass  # кривой запрос — честный LIKE ниже
        like = f"%{q}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT m.conversation_id, c.title, m.role, m.id, m.content "
                "FROM messages m JOIN conversations c ON c.id = m.conversation_id "
                "WHERE m.content LIKE ? ORDER BY m.created_at DESC LIMIT ?",
                (like, limit)).fetchall()
        return [{"conversation_id": r[0], "title": r[1], "role": r[2],
                 "message_id": r[3], "snippet": r[4][:160]} for r in rows]

    def set_conv_folder(self, cid, folder):
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET folder=? WHERE id=?", (folder, cid))
            self._conn.commit()

    def backup_to(self, dest_path):
        """Безопасная копия базы (SQLite backup API) — для полного бэкапа."""
        import sqlite3
        dest = sqlite3.connect(str(dest_path))
        try:
            self._conn.backup(dest)
        finally:
            dest.close()

    def restore_from(self, src_path):
        """
        Заменить содержимое живой базы копией из файла бэкапа.

        Именно backup API, а не подмена raven.db на диске: файл одновременно
        открыт вторым соединением (база знаний) и на Windows его нечем
        перезаписать, а WAL- и lock-файлы переживают такую подмену как мусор от
        чужой базы. backup() кладёт страницы на месте, соединения не ломаются.
        Откат — тот же метод на файле pre_restore_*.db, который делаем перед
        восстановлением.
        """
        import sqlite3
        src = sqlite3.connect(str(src_path))
        try:
            with self._lock:
                src.backup(self._conn)
                self._conn.commit()
        finally:
            src.close()
        # backup API заменяет и схему: бэкап, снятый до FTS-индекса, оставляет
        # живое соединение без messages_fts — поднимаем и перестраиваем
        self._ensure_fts(force_rebuild=True)

    def counts(self):
        """Короткая сводка по таблицам — для манифеста бэкапа и ответа о восстановлении."""
        out = {}
        with self._lock:
            for table in ("conversations", "messages", "memories", "reminders"):
                try:
                    out[table] = self._conn.execute(
                        "SELECT COUNT(*) FROM " + table).fetchone()[0]
                except sqlite3.Error:
                    out[table] = 0
        return out

    # ---------- фидбэк ▲▼ ----------
    # ВАЖНО: раньше здесь лежали дубли add_feedback/reminders_* под ПРЕДЫДУЩУЮ
    # схему (колонки up, due_at, repeat_min, done). Их перекрывали определения
    # живой генерации ниже по файлу, поэтому они никогда не исполнялись, но
    # любой вызов упал бы на OperationalError. Удалены как мёртвый код.
    # XP живёт в usermeta ("xp"), см. backend /api/lesson — не здесь.
    def has_feedback(self, mid):
        with self._lock:
            r = self._conn.execute(
                "SELECT COUNT(*) FROM feedback WHERE message_id=?", (mid,)).fetchone()
        return bool(r[0])

    # ---------- meta / XP ----------
    def get_meta(self, key, default=""):
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM usermeta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        with self._lock:
            self._conn.execute(
                "INSERT INTO usermeta (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)))
            self._conn.commit()

    # ---------- обратная связь ----------
    def add_feedback(self, message_id, cid, vote, note=""):
        with self._lock:
            self._conn.execute(
                "INSERT INTO feedback (message_id, conversation_id, vote, note, created_at) "
                "VALUES (?,?,?,?,?)",
                (message_id, cid, vote, note, time.time()))
            self._conn.commit()

    def feedback_stats(self):
        with self._lock:
            up = self._conn.execute("SELECT COUNT(*) FROM feedback WHERE vote=1").fetchone()[0]
            dn = self._conn.execute("SELECT COUNT(*) FROM feedback WHERE vote=-1").fetchone()[0]
        return {"up": up, "down": dn}

    # ---------- напоминания ----------
    def reminders_list(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, at, every, fired FROM reminders "
                "ORDER BY COALESCE(at, created_at) DESC").fetchall()
        return [{"id": r[0], "text": r[1], "at": r[2], "every": r[3],
                 "fired": bool(r[4])} for r in rows]

    def reminders_add(self, text, at=None, every=""):
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO reminders (text, at, every, created_at) VALUES (?,?,?,?)",
                (text, at, every, time.time()))
            self._conn.commit()
        return {"id": cur.lastrowid, "text": text, "at": at, "every": every}

    def reminders_delete(self, rid):
        with self._lock:
            self._conn.execute("DELETE FROM reminders WHERE id=?", (rid,))
            self._conn.commit()

    # ---------- миссии (агентные ходы по расписанию) ----------
    _WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")

    def missions_add(self, text, time_hm, days="daily"):
        text = (text or "").strip()
        time_hm = (time_hm or "").strip()
        if not text or not re.match(r"^\d{1,2}:\d{2}$", time_hm):
            raise ValueError("миссии нужны text и time «ЧЧ:ММ»")
        hh, mm = (int(x) for x in time_hm.split(":"))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError("время вне 00:00..23:59")
        days = (days or "daily").strip().lower() or "daily"
        if days != "daily":
            allowed = {d.strip() for d in days.split(",") if d.strip()}
            bad = allowed - set(self._WEEKDAYS)
            if bad:
                raise ValueError("дни: daily или " + ",".join(self._WEEKDAYS)
                                 + f" (не понял: {', '.join(sorted(bad))})")
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO missions (text, time, days, created) "
                "VALUES (?,?,?,?)",
                (text, f"{hh:02d}:{mm:02d}", days, time.time()))
            self._conn.commit()
        return {"id": cur.lastrowid, "text": text,
                "time": f"{hh:02d}:{mm:02d}", "days": days}

    def missions_list(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, time, days, enabled, last_run FROM missions "
                "ORDER BY time").fetchall()
        return [{"id": r[0], "text": r[1], "time": r[2], "days": r[3],
                 "enabled": bool(r[4]), "last_run": r[5]} for r in rows]

    def missions_delete(self, mid):
        with self._lock:
            self._conn.execute("DELETE FROM missions WHERE id=?", (mid,))
            self._conn.commit()

    def missions_set_enabled(self, mid, enabled: bool):
        with self._lock:
            self._conn.execute("UPDATE missions SET enabled=? WHERE id=?",
                               (1 if enabled else 0, mid))
            self._conn.commit()

    def missions_due(self, now_hm, weekday_idx, today=None):
        """Миссии, чей срок подошёл и которые ещё не играли сегодня."""
        today = today or time.strftime("%Y-%m-%d")
        out = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, time, days FROM missions "
                "WHERE enabled=1 AND last_run <> ? AND time <= ?",
                (today, now_hm)).fetchall()
        for r in rows:
            days = (r[3] or "daily").lower()
            if days != "daily":
                allowed = {d.strip() for d in days.split(",") if d.strip()}
                if self._WEEKDAYS[weekday_idx % 7] not in allowed:
                    continue
            out.append({"id": r[0], "text": r[1], "time": r[2], "days": r[3]})
        return out

    def missions_set_last_run(self, mid, today=None):
        today = today or time.strftime("%Y-%m-%d")
        with self._lock:
            self._conn.execute("UPDATE missions SET last_run=? WHERE id=?",
                               (today, mid))
            self._conn.commit()

    # ---------- хуки «когда… — сделай…» ----------
    _HOOK_EVENTS = ("startup", "tool_error", "folder_change")
    _HOOK_ACTIONS = ("notify", "memory", "mission")

    def hooks_add(self, event, action, action_text, match="",
                  cooldown_min=10):
        event = (event or "").strip().lower()
        action = (action or "").strip().lower()
        if event not in self._HOOK_EVENTS:
            raise ValueError("события: " + ", ".join(self._HOOK_EVENTS))
        if action not in self._HOOK_ACTIONS:
            raise ValueError("действия: " + ", ".join(self._HOOK_ACTIONS))
        if not (action_text or "").strip():
            raise ValueError("пустой action_text")
        try:
            cd = max(0, min(1440, int(cooldown_min)))
        except (TypeError, ValueError):
            cd = 10
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO hooks (event, match, action, action_text, "
                "cooldown_min, created) VALUES (?,?,?,?,?,?)",
                (event, (match or "").strip(), action, action_text.strip(),
                 cd, time.time()))
            self._conn.commit()
        return {"id": cur.lastrowid, "event": event, "match": match or "",
                "action": action, "action_text": action_text.strip(),
                "cooldown_min": cd}

    def hooks_list(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, event, match, action, action_text, cooldown_min, "
                "last_fired, enabled FROM hooks ORDER BY id").fetchall()
        return [{"id": r[0], "event": r[1], "match": r[2], "action": r[3],
                 "action_text": r[4], "cooldown_min": r[5],
                 "last_fired": r[6], "enabled": bool(r[7])} for r in rows]

    def hooks_delete(self, hid):
        with self._lock:
            self._conn.execute("DELETE FROM hooks WHERE id=?", (hid,))
            self._conn.commit()

    def hooks_for_event(self, event, detail="", now=None):
        """Живые хуки события, прошедшие фильтр match и кулдаун."""
        now = now or time.time()
        out = []
        for h in self.hooks_list():
            if not h["enabled"] or h["event"] != event:
                continue
            match = h["match"]
            if match and match.lower() not in (detail or "").lower():
                continue
            if now - (h["last_fired"] or 0) < h["cooldown_min"] * 60:
                continue
            out.append(h)
        if out:
            with self._lock:
                for h in out:
                    self._conn.execute(
                        "UPDATE hooks SET last_fired=? WHERE id=?",
                        (now, h["id"]))
                self._conn.commit()
        return out

    def reminders_due(self, now=None):
        now = now or time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text, at, every, fired FROM reminders "
                "WHERE fired=0 AND at IS NOT NULL AND at<=?", (now,)).fetchall()
        return [{"id": r[0], "text": r[1], "at": r[2], "every": r[3]} for r in rows]

    def reminders_mark_fired(self, rid, next_at=None):
        with self._lock:
            if next_at:
                self._conn.execute(
                    "UPDATE reminders SET at=?, fired=0 WHERE id=?", (next_at, rid))
            else:
                self._conn.execute(
                    "UPDATE reminders SET fired=1 WHERE id=?", (rid,))
            self._conn.commit()

    # ---------- настройки ----------
    def load_settings(self):
        import secretbox
        data = dict(DEFAULT_SETTINGS)
        if self.settings_path.exists():
            try:
                data.update(json.loads(self.settings_path.read_text("utf-8")))
            except Exception:
                pass
        # секреты могут лежать за DPAPI (см. secretbox): открытый текст и
        # шифрованный вид взаимозаменяемы, миграция бесшовная
        return secretbox.unprotect_settings(data)

    def save_settings(self, updates):
        import secretbox
        data = self.load_settings()
        for key in DEFAULT_SETTINGS:
            if key in updates:
                data[key] = updates[key]
        # на диск секреты уходят только зашифрованными (DPAPI, учётка Windows)
        self.settings_path.write_text(
            json.dumps(secretbox.protect_settings(data),
                       ensure_ascii=False, indent=2), "utf-8"
        )
        return data
