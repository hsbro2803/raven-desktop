# -*- coding: utf-8 -*-
"""Патч «Raven как локальный API»: OpenAI-совместимые роуты /v1/*."""
from pathlib import Path
import secrets

p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

# ── 1) платформенный системный промпт (БЕЗ артефакт-протокола и тегов) ──
if "def build_platform_prompt" not in s:
    anchor = "def build_system_prompt"
    add = '''def build_platform_prompt(settings, store, query, knowledge):
    """Системный промпт для внешних клиентов: персона + стиль + память +
    знания. Без артефакт-протокола и mood/mem-тегов — наружу чистый текст."""
    parts = [settings.get("system_prompt", "")]
    try:
        verb = float(store.get_meta("style_verb", "0"))
        warm = float(store.get_meta("style_warm", "0"))
        style = []
        if verb <= -0.2:
            style.append("Отвечай кратко и по существу")
        elif verb >= 0.2:
            style.append("Отвечай развёрнуто и подробно")
        if warm >= 0.2:
            style.append("держи тёплый дружелюбный тон")
        elif warm <= -0.2:
            style.append("держи сухой деловой тон")
        if style:
            parts.append("Стиль общения: " + "; ".join(style) + ".")
        lessons = store.list_memories(kind="lesson", limit=5)
        if lessons:
            parts.append("Уроки от владельца (следуй им):" + chr(10)
                         + chr(10).join("- " + l["content"] for l in lessons))
        memories = store.list_memories()
        if memories:
            if knowledge is not None and len(memories) > 12 and query:
                memories = knowledge.rank_memories(query, memories, top_k=12)
            parts.append("Память о пользователе:" + chr(10)
                         + chr(10).join("- " + m["content"] for m in memories[:20]))
        if knowledge is not None and query:
            hits = knowledge.search(query, top_k=3)
            if hits:
                parts.append("Фрагменты из базы знаний (используй, если уместно):"
                             + chr(10) + chr(10).join(
                                 f"[{h['doc']}]\\n{h['text'][:900]}" for h in hits))
    except Exception:
        pass
    parts.append(f"Текущая дата: {time.strftime('%d.%m.%Y')}.")
    return "\\n".join(parts)


'''
    s = s.replace(anchor, add + anchor, 1)

# ── 2) ключ платформы: генерация при старте, если пуст ──
if "platform_key" not in s:
    old = '''    services = {
        "artifacts": Path(data_dir) / "artifacts",'''
    new = '''    cfg = store.load_settings()
    if not (cfg.get("platform_key") or "").strip():
        store.save_settings({"platform_key": secrets.token_urlsafe(24)})
    services = {
        "artifacts": Path(data_dir) / "artifacts",'''
    assert old in s, "keygen anchor"
    s = s.replace(old, new, 1)

p.write_text(s, "utf-8")
print("PLATFORM_P1_OK")
