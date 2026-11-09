# -*- coding: utf-8 -*-
"""
Выбор рабочего пространства: /api/fs/list (браузер папок) и
/api/pick-folder (нативный диалог; в тестах — только dry, живой
диалог заблокировал бы тестовую нить).
"""
import json
import os
import urllib.parse


def test_fs_корень_диски_и_быстрые(env, api):
    code, text, _ = api("/api/fs/list")
    assert code == 200, text
    d = json.loads(text)
    assert any(x["name"].endswith(":\\") for x in d["dirs"]), d["dirs"]
    names = {q["name"] for q in d["quick"]}
    assert {"Рабочий стол", "Документы", "Загрузки"} <= names, names
    for q in d["quick"]:
        assert os.path.isdir(q["path"]), q


def test_fs_подпапки_только_папки_и_родитель(env, api, tmp_path):
    root = tmp_path / "ws_корень"
    (root / "альфа").mkdir(parents=True)
    (root / "глубже" / "ещё").mkdir(parents=True)
    (root / "файл.txt").write_text("не папка", "utf-8")
    q = urllib.parse.quote(str(root))
    code, text, _ = api(f"/api/fs/list?path={q}")
    assert code == 200, text
    d = json.loads(text)
    names = [x["name"] for x in d["dirs"]]
    assert "альфа" in names and "глубже" in names, names
    assert all(not n.endswith(".txt") for n in names), names
    assert d["path"].lower().endswith("ws_корень")
    assert d["parent"], "у корня tmp должен быть родитель"
    assert os.path.isdir(d["parent"])


def test_fs_несуществующая_папка_400(env, api):
    q = urllib.parse.quote(r"L:\нет-такой-папки-вообще")
    code, text, _ = api(f"/api/fs/list?path={q}")
    assert code == 400, text


def test_fs_путь_к_файлу_не_папка_400(env, api, tmp_path):
    f = tmp_path / "обычный.txt"
    f.write_text("x", "utf-8")
    q = urllib.parse.quote(str(f))
    code, _, _ = api(f"/api/fs/list?path={q}")
    assert code == 400


def test_pick_folder_dry_не_открывает_диалог(env, api):
    code, text, _ = api("/api/pick-folder", method="POST", body={"dry": True})
    assert code == 200, text
    assert json.loads(text) == {"ok": True, "dry": True}


def test_pick_folder_чужой_origin_режется(env, api):
    code, _, _ = api("/api/pick-folder", method="POST", body={"dry": True},
                     origin="http://evil.example")
    assert code in (400, 403), code


def test_agent_roots_цикл_через_настройки(env, api, tmp_path):
    """Полный фронтовый сценарий: добавили папку в agent_roots — она
    пережила сохранение/чтение настроек."""
    p = tmp_path / "проект"
    p.mkdir()

    def roots():
        code, text, _ = api("/api/settings")
        assert code == 200, text
        return json.loads(text)["settings"].get("agent_roots") or ""

    joined = ";".join(filter(None, [roots(), str(p)]))
    code, text, _ = api("/api/settings", method="POST",
                        body={"settings": {"agent_roots": joined}})
    assert code == 200, text
    assert str(p) in roots()
