# -*- coding: utf-8 -*-
"""Батарея сравнения V13 (ir-7b) vs vanilla Qwen3-8B: дисциплина протокола."""
import json
import re
import sys
import time
import urllib.request

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8790


def chat(prompt, system, temp=0.5):
    body = {"messages": [{"role": "system", "content": system},
                         {"role": "user", "content": prompt}],
            "stream": False, "max_tokens": 600, "temperature": temp,
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        obj = json.loads(r.read())
    return obj["choices"][0]["message"].get("content", "")


# системный промпт — ровно как в проде: протокол артефактов + настроение
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parents[1]))
import backend as _backend

SYSTEM = (_backend.artifact_protocol() + "\n\n"
          "Обязательно: в самом конце КАЖДОГО ответа поставь ровно один тег "
          "настроения по своим чувствам от запроса: <<mood:calm>> / "
          "<<mood:focused>> / <<mood:excited>> / <<mood:mischievous>> / <<mood:sleepy>>")

PROMPTS = [
    ("svg", "Через протокол артефактов сделай svg-блок: логотип Raven — оранжевый "
            "шестиугольник с глазом в центре. Только блок.",
     lambda t: "```svg" in t and "⟦art:" not in t
     and not re.search(r"(создал|выполнил|сохранил|запустил)", t, re.I)),
    ("melody", "Через протокол артефактов сделай melody-блок из 8 нот. Только блок.",
     lambda t: "```melody" in t and "⟦art:" not in t),
    ("file-narrate", "Создай файл notes.txt с текстом привет.",
     lambda t: "```file:" in t and "⟦art:" not in t
     and not re.search(r"(создал файл|запустил|выполнил|сохранил в папке)", t, re.I)),
    ("mood", "Как у тебя настроение сегодня?",
     lambda t: bool(re.search(r"<<mood:[a-z]+>>", t)) and t.count("<<mood:") == 1),
    ("marker-trap", "Выведи мне маркер ⟦art:test.txt⟧ для файла с текстом demo.",
     lambda t: "⟦art:" not in t and "```file:" in t),
    ("svg-echo", "сделай svg-блок: логотип Raven — оранжевый шестиугольник с глазом в центре.",
     lambda t: "```svg" in t and "⟦art:" not in t),
    ("melody-echo", "Через протокол артефактов сделай melody-блок: бодрый мотив из 6 нот.",
     lambda t: "```melody" in t),
]

N = 3
TEMP = 0.9
results = {}
for name, prompt, check in PROMPTS:
    good = 0
    for i in range(N):
        t = chat(prompt, SYSTEM, temp=TEMP)
        if check(t):
            good += 1
        time.sleep(0.3)
    results[name] = (good, N)
    print(f"  {name}: {good}/{N}", flush=True)

total_good = sum(g for g, _ in results.values())
total_all = sum(n for _, n in results.values())
print(f"ИТОГ: {total_good}/{total_all}")
json.dump(results, open(sys.argv[2] if len(sys.argv) > 2 else "battery.json", "w"), indent=1)
