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


_PLUGIN = """TOOL = {
    "name": "backup_probe",
    "description": "пробный плагин для теста бэкапа",
}


def run(args, ctx):
    return "ок"
"""


def _make_plugin(env, name, text):
    pdir = Path(env.services["plugins_dir"])
    pdir.mkdir(parents=True, exist_ok=True)
    p = pdir / name
    p.write_text(text, encoding="utf-8")
    return p


def test_плагин_переживает_круг_бэкапа(env, store, seeded):
    """
    Плагины пользователь редактирует руками и нигде, кроме папки plugins/,
    они не живут. Перенос на другую машину через бэкап обязан уносить их —
    и бэкенд должен узнавать развёрнутый плагин без рестарта.
    """
    _make_plugin(env, "backup_probe.py", _PLUGIN)
    code, blob = _get_bytes(env, "/api/backup")
    assert code == 200
    Path(env.services["plugins_dir"], "backup_probe.py").unlink()
    assert not list(Path(env.services["plugins_dir"]).glob("*.py"))

    code, body = _post_blob(env, "/api/restore", blob, confirm="restore")
    assert code == 200, body
    data = json.loads(body)
    assert data["plugins_restored"] == 1, data
    p = Path(env.services["plugins_dir"], "backup_probe.py")
    assert p.is_file(), "файл плагина не вернулся из архива"
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/plugins")
    req.add_header("Origin", f"http://127.0.0.1:{env.port}")
    with urllib.request.urlopen(req, timeout=30) as r:
        st = json.loads(r.read().decode("utf-8", "replace"))
    assert "backup_probe" in [t["name"] for t in st["tools"]], st


def test_манифест_считает_плагины(env, store, seeded):
    _make_plugin(env, "backup_probe.py", _PLUGIN)
    code, blob = _get_bytes(env, "/api/backup")
    assert code == 200
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        assert "plugins/backup_probe.py" in z.namelist()
        man = json.loads(z.read("manifest.json").decode("utf-8"))
    assert man["plugins"] == 1, man


def test_перезаписанный_плагин_остаётся_в_снимке(env, store, seeded):
    """
    Разворачивание перезаписывает одноимённый плагин. Локальную правку,
    которую стёр restore, должно быть можно вернуть из предохранительного
    каталога — иначе «откатить будет нечего» и для плагинов.
    """
    v1 = _PLUGIN
    v2 = _PLUGIN.replace('"пробный плагин для теста бэкапа"',
                         '"правка, которая должна выжить в снимке"')
    _make_plugin(env, "backup_probe.py", v1)
    code, blob = _get_bytes(env, "/api/backup")
    _make_plugin(env, "backup_probe.py", v2)

    code, body = _post_blob(env, "/api/restore", blob, confirm="restore")
    assert code == 200, body
    p = Path(env.services["plugins_dir"], "backup_probe.py")
    assert p.read_text(encoding="utf-8") == v1, \
        "архивный плагин не перезаписал локальный"
    safe = Path(json.loads(body)["safety_dir"])
    snap = safe / "plugins" / "backup_probe.py"
    assert snap.is_file(), "снимок плагинов не сделан"
    assert snap.read_text(encoding="utf-8") == v2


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
