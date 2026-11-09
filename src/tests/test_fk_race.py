# -*- coding: utf-8 -*-
"""Гонка: диалог удалён, пока I.R. отвечает → финальное сохранение
падало FOREIGN KEY constraint failed (тост ⚠ у владельца)."""
import json
import threading
import urllib.request


def test_удаление_диалога_во_время_генерации(env, api, gate):
    cid = env.store.create_conversation("гонка")["id"]
    env.llama.gate = gate
    env.llama.gate_timeout = 3

    def chat():
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{env.port}/api/chat", method="POST",
                data=json.dumps({"conversation_id": cid,
                                 "content": "длинный ответ"}).encode(),
                headers={"Content-Type": "application/json",
                         "Origin": f"http://127.0.0.1:{env.port}"})
            urllib.request.urlopen(req, timeout=25).read()
        except Exception:
            pass

    t = threading.Thread(target=chat, daemon=True)
    t.start()
    import time
    time.sleep(0.8)                     # чат стартовал, модель «думает»
    api("/api/conversations/" + cid, method="DELETE")   # удаляем диалог
    gate.set()                          # отпускаем генерацию
    t.join(timeout=20)
    # диалог удалён — ошибки FK быть не должно, ответ просто не сохраняется
    assert env.store.get_messages(cid) == []
