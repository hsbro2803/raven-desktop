# -*- coding: utf-8 -*-
"""
Действия с чатом из интерфейса: переименование (инлайн в сайдбаре ходит
через POST /rename), перемещение в проект строкой-путём.
"""
import json


def test_rename_меняет_название(env, api):
    cid = api("/api/conversations", method="POST",
              body={"title": "старое"})[1]
    cid = json.loads(cid)["conversation"]["id"]
    code, text, _ = api(f"/api/conversations/{cid}/rename", method="POST",
                        body={"title": "Новое имя чата"})
    assert code == 200, text
    assert json.loads(text)["title"] == "Новое имя чата"
    convs = json.loads(api("/api/conversations")[1])
    items = convs.get("conversations") or convs.get("items") or []
    assert any(c["title"] == "Новое имя чата" and c["id"] == cid
               for c in items), items[:3]


def test_rename_пустое_название_400(env, api):
    cid = json.loads(api("/api/conversations", method="POST",
                         body={"title": "x"})[1])["conversation"]["id"]
    code, text, _ = api(f"/api/conversations/{cid}/rename", method="POST",
                        body={"title": "   "})
    assert code == 400, text


def test_rename_обрезается_до_120(env, api):
    cid = json.loads(api("/api/conversations", method="POST",
                         body={"title": "x"})[1])["conversation"]["id"]
    code, text, _ = api(f"/api/conversations/{cid}/rename", method="POST",
                        body={"title": "Д" * 500})
    assert code == 200 and len(json.loads(text)["title"]) == 120


def test_folder_принимает_путь_проекта(env, api, tmp_path):
    """Перемещение чата в проект = folder со строкой-путём."""
    cid = json.loads(api("/api/conversations", method="POST",
                         body={"title": "мобильный"})[1])["conversation"]["id"]
    proj = str(tmp_path / "проект-папка")
    code, text, _ = api(f"/api/conversations/{cid}/folder", method="POST",
                        body={"folder": proj})
    assert code == 200, text
    # и обратно в общие
    code, _, _ = api(f"/api/conversations/{cid}/folder", method="POST",
                     body={"folder": "general"})
    assert code == 200


def _chat_events(env, cid, text, extra=None):
    import urllib.request
    body = {"conversation_id": cid, "content": text}
    if extra:
        body.update(extra)
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/chat", method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()


def test_thinking_чип_override(env, api):
    """Чип в композере шлёт thinking per-message: true/false сильнее настроек."""
    env.store.save_settings({"thinking": True, "agent_tools": False,
                             "auto_memory": False, "recall_similar": False})
    cid = json.loads(api("/api/conversations", method="POST",
                         body={"title": "thinking"})[1])["conversation"]["id"]
    _chat_events(env, cid, "раз", {"thinking": False})
    assert env.llama.last_thinking is False
    _chat_events(env, cid, "два", {"thinking": True})
    assert env.llama.last_thinking is True
    _chat_events(env, cid, "три")
    assert env.llama.last_thinking is True, "без чипа — как в настройках"


def test_delete_одного_сообщения(env, api):
    """ПКМ → «Удалить сообщение»: уходит одно, FTS-индекс чистится."""
    cid = json.loads(api("/api/conversations", method="POST",
                         body={"title": "del"})[1])["conversation"]["id"]
    env.store.add_message(cid, "user", "первое-уникальное-слово")
    env.store.add_message(cid, "assistant", "второе-другое-слово")
    msgs = env.store.get_messages(cid)
    assert len(msgs) == 2
    code, text, _ = api("/api/messages/delete", method="POST",
                        body={"id": msgs[0]["id"]})
    assert code == 200 and json.loads(text)["deleted"] == 1
    left = env.store.get_messages(cid)
    assert [m["content"] for m in left] == ["второе-другое-слово"]
    # FTS: удалённое не ищется, оставшееся находится
    hits = env.store.search_messages("первое-уникальное")
    assert all(h["id"] != msgs[0]["id"] for h in hits)
    # несуществующий id — тихое ok с нулём
    code, text, _ = api("/api/messages/delete", method="POST",
                        body={"id": "нет-такого"})
    assert code == 200 and json.loads(text)["deleted"] == 0


def test_fork_помнит_оригинала(env, api):
    """Форк хранит parent_id: баннер «Ветка от…» знает, куда возвращать."""
    cid = json.loads(api("/api/conversations", method="POST",
                         body={"title": "оригинал"})[1])["conversation"]["id"]
    env.store.add_message(cid, "user", "вопрос-корень")
    mid = env.store.get_messages(cid)[0]["id"]
    code, text, _ = api(f"/api/conversations/{cid}/fork", method="POST",
                        body={"message_id": mid})
    assert code == 200, text
    fid = json.loads(text)["conversation"]["id"]
    convs = json.loads(api("/api/conversations")[1]).get("conversations", [])
    fmap = {c["id"]: c for c in convs}
    assert fmap[fid]["parent_id"] == cid, fmap[fid]
    assert fmap[cid]["parent_id"] == "", "у оригинала родителя нет"
    # прямой setter: сброс связи
    env.store.set_conv_parent(fid, "")
    convs = json.loads(api("/api/conversations")[1]).get("conversations", [])
    fmap = {c["id"]: c for c in convs}
    assert fmap[fid]["parent_id"] == ""
