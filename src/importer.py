# -*- coding: utf-8 -*-
"""Импорт переписок (волна 8): ChatGPT и Claude экспорты + знания RAVEN OS.

Форматы:
  ChatGPT: conversations.json — список {title, mapping:{id:{message, parent}}, current_node}
  Claude:  conversations.json — список {name, chat_messages:[{sender, text, content}]}
  RAVEN OS: raven_knowledge.json — {"facts":[{text, kind, conf, hits}]}
Автоопределение по структуре.
"""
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

    if isinstance(data, dict) and isinstance(data.get("messages"), list)             and data.get("messages")             and all(isinstance(m, dict) and "date" in m
                    for m in data["messages"][:3]):
        tg = parse_telegram(data)
        if tg:
            return "telegram", tg, []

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


def _tg_text(text) -> str:
    """text в Telegram-экспорте — строка ИЛИ массив строк/сущностей."""
    if isinstance(text, str):
        return text.strip()
    if isinstance(text, list):
        parts = []
        for item in text:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(item.get("text", ""))
        return "".join(parts).strip()
    return ""


def parse_telegram(data):
    """
    Telegram Desktop export (result.json): {"name": ..., "messages":
    [{"type": "message", "date": ..., "from"/"actor": ..., "text": ...}]}.
    Свои сообщения ("out": true) → user, чужие → assistant: Raven сможет
    продолжать переписку от лица владельца. Возвращает список диалогов
    или [] (формат не тот).
    """
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list) or not messages:
        return []
    if not all(isinstance(m, dict) and ("date" in m) for m in messages[:5]):
        return []
    convs = []
    chat_name = str(data.get("name") or "Telegram чат")[:70]
    chain = []
    for m in messages:
        if m.get("type") != "message":
            continue
        text = _tg_text(m.get("text"))
        if not text:
            continue
        role = "user" if m.get("out") else "assistant"
        author = str(m.get("from") or m.get("actor") or "")
        chain.append({"role": role, "content": text, "author": author,
                      "date": m.get("date", "")})
    if len(chain) >= 2:
        convs.append({"title": chat_name, "messages": chain})
    return convs


def _bookmark_tree(node, lines, depth):
    t = node.get("type")
    name = (node.get("name") or "").strip()
    if t == "url":
        lines.append("  " * depth + f"- [{name or 'ссылка'}]({node.get('url', '')})")
    for ch in node.get("children") or []:
        if ch.get("type") == "folder":
            lines.append("  " * depth + "- **" + (ch.get("name") or "папка") + "**")
            _bookmark_tree(ch, lines, depth + 1)
        else:
            _bookmark_tree(ch, lines, depth)


def parse_bookmarks(data):
    """
    Chrome/Edge bookmarks JSON ({"roots": {...}}) → документы для знаний:
    по одному markdown-обзору на корневую папку. Firefox экспортирует HTML —
    тот формат не поддержан (честно не распознаём).
    """
    docs = []
    roots = data.get("roots") if isinstance(data, dict) else None
    if not isinstance(roots, dict):
        return docs
    for root_name, node in roots.items():
        if not isinstance(node, dict):
            continue
        lines = ["# Закладки: " + (node.get("name") or root_name), ""]
        _bookmark_tree(node, lines, 0)
        text = chr(10).join(lines).strip()
        if len(text) > 40:
            docs.append({"name": ("[bookmarks] " + (node.get("name") or root_name))[:120],
                         "markdown": text})
    return docs


def import_conversations(store, source, convs, limit=500):
    """Создаёт диалоги с пометкой источника. Возвращает (диалогов, сообщений)."""
    n_conv = n_msg = 0
    for conv in convs[:limit]:
        if len(conv["messages"]) < 1:
            continue
        title = f"[{source}] {conv['title']}"
        c = store.create_conversation(title[:70])
        for i, m in enumerate(conv["messages"]):
            store.add_message(c["id"], m["role"], m["content"])
            n_msg += 1
        store.touch_conversation(c["id"])
        n_conv += 1
    return n_conv, n_msg
