# -*- coding: utf-8 -*-
"""Облачный мозг: OpenRouter (OpenAI-совместимый API) + роутинг сложности.

Примеры API — из openrouter-examples-main; идея роутинга — abacusai-bot
(RouteLLM) и raven_chat v1.5. Ключ хранится локально в settings.json.
"""
import json
import urllib.request

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

PRESET_MODELS = [
    ("anthropic/claude-3.5-haiku", "Claude 3.5 Haiku — быстрый и умный"),
    ("openai/gpt-4o-mini", "GPT-4o mini — дешёвый универсальный"),
    ("google/gemini-2.0-flash-001", "Gemini 2.0 Flash — быстрый"),
    ("meta-llama/llama-3.3-70b-instruct", "Llama 3.3 70B — открытая"),
    ("deepseek/deepseek-chat", "DeepSeek V3 — сильная открытая"),
]

CLASSIFIER_SYSTEM = (
    "Оцени, насколько запрос пользователя сложен для локальной модели 8B. "
    "Учитывай: длину, многошаговость, объём рассуждений, необходимость "
    "специализированных знаний. Ответь ОДНИМ числом от 0 до 10 без пояснений."
)


def chat_stream_openrouter(messages, api_key, model, temperature, top_p, n_predict,
                           on_token, cancel_event, tools=None, base_url=""):
    """Стриминг через облачного провайдера (OpenAI-совместимый API).

    base_url — адрес /v1/chat/completions. Пусто = OpenRouter. Любой другой
    провайдер (DeepSeek, локальный шлюз) подставляет свой адрес: у них тот
    же контракт, меняются только домен и имя модели."""
    endpoint = (base_url or OPENROUTER_URL).rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint = endpoint + "/chat/completions"
    body = {
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": float(temperature),
        "top_p": float(top_p),
        "max_tokens": int(n_predict),
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": "http://localhost/raven",
            "X-Title": "Raven",
        },
        method="POST",
    )
    chunks = []
    tool_calls = {}
    stopped = False
    err_text = ""
    try:
        resp = urllib.request.urlopen(req, timeout=300)
    except urllib.error.HTTPError as e:
        err_text = e.read().decode("utf-8", "ignore")[:300]
        raise RuntimeError(f"OpenRouter {e.code}: {err_text}")
    try:
        for raw in resp:
            if cancel_event.is_set():
                stopped = True
                break
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
                delta = (obj.get("choices") or [{}])[0].get("delta") or {}
                content = delta.get("content") or ""
                if content:
                    chunks.append(content)
                    on_token(content, "content")
                for tc in delta.get("tool_calls") or []:
                    idx = tc.get("index", 0)
                    slot = tool_calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["arguments"] += fn["arguments"]
            except Exception:
                continue
    finally:
        resp.close()
    if cancel_event.is_set():
        stopped = True
    return {
        "content": "".join(chunks),
        "tool_calls": [tool_calls[i] for i in sorted(tool_calls)],
        "stopped": stopped,
    }


def classify_complexity(llama, settings, store, user_text):
    """Быстрая локальная оценка сложности 0..10. При любой ошибке — 3."""
    try:
        text = llama.chat_once([
            {"role": "system", "content": CLASSIFIER_SYSTEM},
            {"role": "user", "content": user_text[:1500]},
        ], max_tokens=8, temperature=0.0).strip()
        digits = "".join(ch for ch in text if ch.isdigit())
        return min(10, max(0, int(digits[:2] or 3)))
    except Exception:
        return 3


def decide_brain(settings, llama, store, user_text):
    """Возвращает ("local", None) или ("cloud", model_name)."""
    mode = (settings.get("router_mode") or "local").strip()
    key = (settings.get("openrouter_key") or "").strip()
    model = (settings.get("cloud_model") or PRESET_MODELS[0][0]).strip()
    if mode == "cloud":
        if key:
            return "cloud", model
        return "local", None
    if mode == "auto":
        if not key:
            return "local", None
        if llama.state != "ready":
            return "cloud", model
        score = classify_complexity(llama, settings, store, user_text)
        return ("cloud", model) if score >= 6 else ("local", None)
    return "local", None
