# -*- coding: utf-8 -*-
"""
Индексация проекта (ingest_folder / map_project) и «мы это обсуждали».
"""
import json


class RecKnowledge:
    """Записывающая база знаний: что add_document, то и хранит."""

    semantic = False

    def __init__(self):
        self.docs = {}
        self.deleted = []

    def add_document(self, name, text):
        self.docs[name] = text
        return {"id": len(self.docs), "name": name, "chunks": 1}

    def find_document(self, name):
        return 1 if name in self.docs else None

    def delete_document(self, doc_id):
        self.deleted.append(doc_id)

    def search(self, query, top_k=5):
        return []

    def doc_count(self):
        return {"docs": len(self.docs), "chunks": 0}

    def list_documents(self):
        return []


def _ctx(tmp_path, knowledge):
    return {"settings": {"agent_roots": str(tmp_path)},
            "knowledge": knowledge}


def _make_tree(tmp_path):
    proj = tmp_path / "proj"
    (proj / "notes").mkdir(parents=True)
    (proj / "main.py").write_text(
        "def hello(world):\n    return world\n\n\nclass Alpha:\n"
        "    def run(self):\n        pass\n", "utf-8")
    (proj / "app.js").write_text(
        "function boot() {}\n\nclass Widget {}\n", "utf-8")
    (proj / "notes" / "obsidian.md").write_text(
        "# Заметка\n\nТекст про вращение гироскопа.\n", "utf-8")
    (proj / "node_modules" / "lib.js").mkdir(parents=True)
    (proj / "node_modules" / "lib.js" / "x.js").write_text(
        "function evil() {}", "utf-8")
    (proj / "picture.png").write_bytes(b"\x89PNG fake")
    return proj


def test_ingest_folder_кладёт_тексты_и_не_ходит_в_node_modules(tmp_path):
    import tools_def
    proj = _make_tree(tmp_path)
    k = RecKnowledge()
    out = tools_def.execute_tool("ingest_folder", {"path": str(proj)},
                                 _ctx(tmp_path, k))
    assert out.startswith("ОК: в знания добавлено 3 файлов"), out
    assert "[proj] main.py" in k.docs
    assert "[proj] notes/obsidian.md" in k.docs
    assert "[proj] app.js" in k.docs
    assert not any("node_modules" in n for n in k.docs), k.docs.keys()
    assert not any(n.endswith(".png") for n in k.docs)


def test_ingest_folder_повторный_вызов_не_дублирует(tmp_path):
    import tools_def
    proj = _make_tree(tmp_path)
    k = RecKnowledge()
    tools_def.execute_tool("ingest_folder", {"path": str(proj)},
                           _ctx(tmp_path, k))
    out = tools_def.execute_tool("ingest_folder", {"path": str(proj)},
                                 _ctx(tmp_path, k))
    assert "уже были в базе: 3" in out
    assert len(k.docs) == 3


def test_map_project_строит_карту_с_символами(tmp_path):
    import tools_def
    proj = _make_tree(tmp_path)
    k = RecKnowledge()
    out = tools_def.execute_tool("map_project", {"path": str(proj)},
                                 _ctx(tmp_path, k))
    assert "Карта сохранена в знания" in out
    assert "def hello(world)" in out
    assert "class Alpha(run)" in out
    assert "function boot" in out and "class Widget" in out
    map_doc = k.docs["project-map [proj]"]
    assert "- main.py (" in map_doc
    assert "node_modules" not in map_doc


# ---------- «мы это обсуждали» ----------
def _chat(env, cid, text):
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/chat", method="POST",
        data=json.dumps({"conversation_id": cid, "content": text}).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()
    return env.llama.last("stream")


def test_recall_подсказывает_прошлый_диалог(env, llama):
    cid_a = env.store.create_conversation("Про магниты")["id"]
    env.store.add_message(cid_a, "user",
                          "объясни, как работает квантовая запутанность")
    env.store.add_message(cid_a, "assistant", "Запутанность — это…")

    cid_b = env.store.create_conversation("новый вопрос")["id"]
    llama.script = [{"content": "готово", "tool_calls": [], "stopped": False}]
    last = _chat(env, cid_b, "расскажи снова про квантовую запутанность")
    msgs = [m["content"] for m in last["messages"] if m["role"] == "system"]
    assert any("прошлых диалогах" in m and "Про магниты" in m for m in msgs), msgs


def test_recall_system_сообщение_только_в_начале(env, llama):
    """Шаблон Qwen3: system после user/assistant → 500 от llama-server.

    Регрессия: recall-подсказка добавлялась ПОСЛЕ истории диалога, и llama
    отвечал "System message must be at the beginning" (жалоба владельца).
    """
    cid_a = env.store.create_conversation("Про магниты")["id"]
    env.store.add_message(cid_a, "user",
                          "объясни, как работает квантовая запутанность")
    cid_b = env.store.create_conversation("новый вопрос")["id"]
    llama.script = [{"content": "готово", "tool_calls": [], "stopped": False}]
    _chat(env, cid_b, "расскажи снова про квантовую запутанность")
    msgs = llama.last("stream")["messages"]
    # строго: РОВНО ОДИН system на позиции 0 — шаблон Qwen3 отвергает
    # любой system на позиции ≥ 1 ("System message must be at the beginning")
    system_count = sum(1 for m in msgs if m["role"] == "system")
    assert system_count == 1, f"system-сообщений: {system_count}, ожидался 1"
    assert msgs[0]["role"] == "system", "system не на позиции 0"


def test_сводка_и_recall_склеиваются_в_один_system(env, llama):
    """Компакция (сводка) + recall вместе → единый system на позиции 0."""
    cid_a = env.store.create_conversation("Про магниты")["id"]
    env.store.add_message(cid_a, "user",
                          "объясни, как работает квантовая запутанность")
    cid_b = env.store.create_conversation("длинный диалог")["id"]
    # длинная история: суммарно больше бюджета → компакция включится
    env.store.add_message(cid_b, "user", "история диалога " + "х" * 20000)
    env.store.add_message(cid_b, "assistant", "ответ " + "y" * 20000)
    import time as _t
    env.store.set_conv_summary(cid_b, "Обсуждали физику частиц", _t.time() + 1000)
    llama.script = [{"content": "готово", "tool_calls": [], "stopped": False}]
    _chat(env, cid_b, "расскажи снова про квантовую запутанность")
    msgs = llama.last("stream")["messages"]
    sys_msgs = [m for m in msgs if m["role"] == "system"]
    assert len(sys_msgs) == 1, f"system-сообщений: {len(sys_msgs)}"
    content = sys_msgs[0]["content"]
    assert "Сводка ранней части" in content, "сводка не влита в system"
    assert "прошлых диалогах" in content, "recall не влит в system"


def test_recall_выключается_настройкой(env, llama):
    env.store.save_settings({"recall_similar": False})
    cid_a = env.store.create_conversation("Про магниты")["id"]
    env.store.add_message(cid_a, "user",
                          "объясни, как работает квантовая запутанность")
    cid_b = env.store.create_conversation("новый вопрос")["id"]
    llama.script = [{"content": "готово", "tool_calls": [], "stopped": False}]
    last = _chat(env, cid_b, "расскажи снова про квантовую запутанность")
    msgs = [m["content"] for m in last["messages"] if m["role"] == "system"]
    assert not any("прошлых диалогах" in m for m in msgs), msgs


def test_recall_не_ссылается_на_текущий_диалог(env, llama):
    cid = env.store.create_conversation("один диалог")["id"]
    env.store.add_message(cid, "user", "повторяю слово гиротрон")
    llama.script = [{"content": "готово", "tool_calls": [], "stopped": False}]
    last = _chat(env, cid, "что такое гиротрон и как он работает")
    msgs = [m["content"] for m in last["messages"] if m["role"] == "system"]
    assert not any("прошлых диалогах" in m for m in msgs), msgs
