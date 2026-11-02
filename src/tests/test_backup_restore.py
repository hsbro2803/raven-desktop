# -*- coding: utf-8 -*-
"""
Бэкап → восстановление: круг, а не половина круга.

Кнопка «Бэкап всего (ZIP)» жила одна. Архив, который нечем развернуть, — это
не бэкап, а файл, который приятно удалить: проверить его содержимое можно
только восстановлением. Заодно это единственный путь перенести Raven на другую
машину целиком — диалоги, память, настройки и артефакты.
"""
import io
import json
import sqlite3
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest


def _get_bytes(env, path):
    req = urllib.request.Request(f"http://127.0.0.1:{env.port}{path}")
    req.add_header("Origin", f"http://127.0.0.1:{env.port}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, r.read()


def _post_blob(env, path, blob, confirm=None, timeout=60):
    req = urllib.request.Request(f"http://127.0.0.1:{env.port}{path}",
                                 data=blob, method="POST")
    req.add_header("Content-Type", "application/octet-stream")
    req.add_header("Origin", f"http://127.0.0.1:{env.port}")
    if confirm:
        req.add_header("X-Confirm", confirm)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


@pytest.fixture()
def seeded(env, store):
    """Живой Raven с диалогом, памятью и одним артефактом на диске."""
    store.save_settings({"temperature": 0.42})
    conv = store.create_conversation("важный диалог")
    store.add_message(conv["id"], "user", "как дела?")
    store.add_message(conv["id"], "assistant", "нормально")
    store.add_memory("любит вулканы")
    art = Path(env.services["artifacts"]) / conv["id"] / "заметка.md"
    art.parent.mkdir(parents=True, exist_ok=True)
    art.write_text("текст артефакта", encoding="utf-8")
    return {"conv": conv, "art": art}


def _wipe(store, env):
    for c in store.list_conversations():
        store.delete_conversation(c["id"])
    for m in store.list_memories(200):
        store.delete_memory(m["id"])
    for p in Path(env.services["artifacts"]).rglob("*"):
        if p.is_file():
            p.unlink()


def test_бэкап_разворачивается_обратно(env, store, seeded):
    code, blob = _get_bytes(env, "/api/backup")
    assert code == 200 and blob[:2] == b"PK", code
    _wipe(store, env)
    assert store.list_conversations() == []

    code, body = _post_blob(env, "/api/restore", blob, confirm="restore")
    assert code == 200, body
    data = json.loads(body)
    assert data["counts"]["conversations"] >= 1, data
    titles = [c["title"] for c in store.list_conversations()]
    assert "важный диалог" in titles, titles
    msgs = store.get_messages(seeded["conv"]["id"])
    assert [m["content"] for m in msgs] == ["как дела?", "нормально"]
    assert any("вулканы" in m["content"] for m in store.list_memories(50))
    assert seeded["art"].read_text(encoding="utf-8") == "текст артефакта"


def test_восстановление_делает_снимок_перед_заменой(env, store, seeded):
    code, blob = _get_bytes(env, "/api/backup")
    _wipe(store, env)
    code, body = _post_blob(env, "/api/restore", blob, confirm="restore")
    assert code == 200, body
    safe = Path(json.loads(body)["safety_dir"])
    assert safe.is_dir(), safe
    conn = sqlite3.connect(safe / "raven.db")
    try:
        # снимок — это состояние ДО восстановления: пустой Raven
        n = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
    finally:
        conn.close()
    assert n == 0, "в снимке уже восстановленные данные — откатить будет нечего"


def test_без_подтверждения_не_трогает_ничего(env, store, seeded):
    code, blob = _get_bytes(env, "/api/backup")
    before = [c["id"] for c in store.list_conversations()]
    code, body = _post_blob(env, "/api/restore", blob)      # без X-Confirm
    assert code == 409, body
    assert [c["id"] for c in store.list_conversations()] == before


def test_не_архив_и_не_наша_база_отвергаются(env, store, seeded):
    code, body = _post_blob(env, "/api/restore", b"not a zip at all",
                            confirm="restore")
    assert code == 400, body
    assert "ZIP" in body or "zip" in body, body

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("readme.txt", "привет")
    code, body = _post_blob(env, "/api/restore", buf.getvalue(), confirm="restore")
    assert code == 400 and "raven.db" in body, body

    # настоящая SQLite, но чужая: ни conversations, ни messages
    other = Path(seeded["art"].parent) / "other.db"
    conn = sqlite3.connect(other)
    conn.execute("CREATE TABLE if_exists_no (id INTEGER)")
    conn.commit()
    conn.close()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(other, "raven.db")
    code, body = _post_blob(env, "/api/restore", buf.getvalue(), confirm="restore")
    assert code == 400, body
    assert "не база Raven" in body, body


def test_архив_с_обходом_папок_отвергнут(env, seeded):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../escape.txt", "мимо")
        z.writestr("raven.db", "пусто")
    code, body = _post_blob(env, "/api/restore", buf.getvalue(), confirm="restore")
    assert code == 400, body
    assert "подозрный путь" in body, body
    assert not (Path(env.services["artifacts"]).parent.parent / "escape.txt").exists()


def test_манифест_в_архиве_описывает_содержимое(env, store, seeded):
    code, blob = _get_bytes(env, "/api/backup")
    assert code == 200
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        man = json.loads(z.read("manifest.json").decode("utf-8"))
    assert man["app"] == "Raven"
    assert man["counts"]["messages"] >= 2, man
    assert man["artifacts"] >= 1, man


def test_настройки_не_теряются_при_переносе(env, store, seeded):
    """
    Перенос на другую машину: temperature и прочие настройки живут в
    settings.json, а не в базе — их тоже надо уносить и приносить.
    """
    code, blob = _get_bytes(env, "/api/backup")
    store.save_settings({"temperature": 0.9})
    code, body = _post_blob(env, "/api/restore", blob, confirm="restore")
    assert code == 200, body
    assert abs(store.load_settings()["temperature"] - 0.42) < 1e-9, body


def test_в_меню_есть_парная_кнопка(code):
    html, js = code["ui/index.html"], code["ui/app.js"]
    assert 'id="miRestore"' in html and 'id="restoreFile"' in html
    assert '$("miRestore").onclick' in js
    assert '"X-Confirm": "restore"' in js
    assert '"/api/restore"' in js


def test_база_меняется_через_backup_api_а_не_подменой_файла(code):
    """
    Контракт на сам подход: базу меняют backup API, а не подменой файла —
    иначе на Windows второй открытый handle (база знаний) превращает
    восстановление в «не удалось».
    """
    assert "restore_from" in code["db.py"]
    assert "src.backup(self._conn)" in code["db.py"]
