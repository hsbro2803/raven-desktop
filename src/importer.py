# -*- coding: utf-8 -*-
"""Импорт переписок (волна 8): ChatGPT и Claude экспорты + знания RAVEN OS.

Форматы:
  ChatGPT: conversations.json — список {title, mapping:{id:{message, parent}}, current_node}
  Claude:  conversations.json — список {name, chat_messages:[{sender, text, content}]}
  RAVEN OS: raven_knowledge.json — {"facts":[{text, kind, conf, hits}]}
Автоопределение по структуре.
"""
import time


def _chatgpt_walk(conv):
    """Извлекает цепочку сообщений из дерева mapping (снизу вверх по parent)."""
    mapping = conv.get("mapping") or {}
    cur = conv.get("current_node")
    chain = []
    seen = set()
    while cur and cur in mapping and cur not in seen:
        seen.add(cur)
        node = mapping[cur]
        msg = node.get("message")
        if msg:
            role = (msg.get("author") or {}).get("role")
            if role in ("user", "assistant"):
                content = msg.get("content") or {}
                parts = content.get("parts") or []
                text = "\n".join(str(x) for x in parts
                                 if isinstance(x, str)).strip()
                if text and content.get("content_type", "text") == "text":
                    chain.append({"role": role, "text": text,
                                  "ts": msg.get("create_time")})
        cur = node.get("parent")
    chain.reverse()
    return chain


def parse_any(data):
    """Определяет источник и возвращает (source, conversations, facts)."""
    if isinstance(data, dict) and isinstance(data.get("facts"), list):
        facts = []
        for f in data["facts"]:
            if isinstance(f, dict) and f.get("text"):
                facts.append({"text": f["text"], "kind": f.get("kind", "fact"),
                              "conf": float(f.get("conf") or 0.8),
                              "hits": int(f.get("hits") or 1)})
        return "ravenos", [], facts

    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict) and "mapping" in first:
            convs = []
            for conv in data:
                title = (conv.get("title") or "ChatGPT диалог")[:80]
                msgs = [{"role": m["role"], "content": m["text"]}
                        for m in _chatgpt_walk(conv)]
                convs.append({"title": title, "messages": msgs})
            return "chatgpt", convs, []
        if isinstance(first, dict) and "chat_messages" in first:
            convs = []
            for conv in data:
                title = (conv.get("name") or "Claude диалог")[:80]
                msgs = []
                for m in conv.get("chat_messages") or []:
                    role = "user" if m.get("sender") == "human" else "assistant"
                    text = (m.get("text") or "").strip()
                    if not text:
                        text = "\n".join(
                            c.get("text", "") for c in (m.get("content") or [])
                            if isinstance(c, dict) and c.get("type") == "text").strip()
                    if text:
                        msgs.append({"role": role, "content": text})
                convs.append({"title": title, "messages": msgs})
            return "claude", convs, []

    return "unknown", [], []


def import_conversations(store, source, convs, limit=500):
    """Создаёт диалоги с пометкой источника. Возвращает (диалогов, сообщений)."""
    n_conv = n_msg = 0
    for conv in convs[:limit]:
        if len(conv["messages"]) < 1:
            continue
        title = f"[{source}] {conv['title']}"
        c = store.create_conversation(title[:70])
        c_created = time.time()
        for i, m in enumerate(conv["messages"]):
            store.add_message(c["id"], m["role"], m["content"])
            n_msg += 1
        store.touch_conversation(c["id"])
        n_conv += 1
    return n_conv, n_msg
