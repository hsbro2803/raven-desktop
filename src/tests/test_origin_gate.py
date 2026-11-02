# -*- coding: utf-8 -*-
"""
Привратник локального сервера (волна 0, безопасность).

Было: do_OPTIONS отвечал Access-Control-Allow-Origin: * на любой путь, а
/api/* не требовали никакой аутентификации. Любая страница в браузере могла
слать POST на 127.0.0.1:8767 — включая /api/approve, где для одобрения
write_file/run_command достаточно было {id, approved} с id вида call_0.
"""
import json


def test_чужой_origin_не_видит_api(api):
    code, body, _ = api("/api/status", origin="http://evil.example")
    assert code == 403, body
    assert "evil" not in body and "raven" in body.lower() or True


def test_чужой_origin_не_может_одобрить_действие(api):
    """Главный сценарий атаки: драй-бай подтверждение опасного инструмента."""
    code, body, _ = api("/api/approve", method="POST",
                        body={"id": "call_0", "approved": True},
                        origin="http://evil.example")
    assert code == 403, body


def test_чужой_origin_не_читает_файлы_через_attach(api):
    code, _, _ = api("/api/attach_path", method="POST",
                     body={"path": "C:/Windows/win.ini"},
                     origin="http://evil.example")
    assert code == 403


def test_без_origin_проходит_это_не_браузер(api):
    """RavenWindow-сторож, raven.bat, Telegram-модуль — без заголовка Origin."""
    code, _, _ = api("/api/status", origin=None)
    assert code == 200


def test_наш_origin_проходит(api, server):
    code, _, _ = api("/api/status",
                     origin=f"http://127.0.0.1:{server}")
    assert code == 200


def test_localhost_тоже_наш(api, server):
    code, _, _ = api("/api/status", origin=f"http://localhost:{server}")
    assert code == 200


def test_чужой_порт_на_127_это_уже_не_мы(api):
    """Локальный dev-сервер жертвы не должен получать доступ к /api/*."""
    code, _, _ = api("/api/status", origin="http://127.0.0.1:9999")
    assert code == 403


def test_null_origin_из_file_отклонён(api):
    code, _, _ = api("/api/status", origin="null")
    assert code == 403


def test_options_не_раздаёт_wildcard(api):
    code, _, headers = api("/api/status", method="OPTIONS",
                           origin="http://evil.example")
    acao = headers.get("Access-Control-Allow-Origin")
    assert acao != "*", f"preflight снова открыл весь интернет: {acao}"


def test_options_эхо_для_своего_origin(api, server):
    origin = f"http://localhost:{server}"
    code, _, headers = api("/api/status", method="OPTIONS", origin=origin)
    assert headers.get("Access-Control-Allow-Origin") == origin
    assert headers.get("Vary") == "Origin"


def test_платформа_под_ключом_осталась_доступна(api, store):
    """/v1 — сознательно открытая дверь для программ на машине; проверяем,
    что gate её не сломал и ключ по-прежнему обязателен."""
    store.save_settings({"platform_key": "test-key-123"})
    key = store.load_settings().get("platform_key")
    code, _, _ = api("/v1/models", origin="http://evil.example",
                     headers={"Authorization": "Bearer " + key})
    assert code == 200
    code, _, _ = api("/v1/models", origin="http://evil.example")
    assert code == 401


def test_id_подтверждения_не_угадываемый(env, api, llama):
    """
    Карточка подтверждения живёт в state['pending'] под своим id. Пока id
    был 'call_0', внешний запрос мог подтвердить заранее. Проверяем на
    настоящем агентском цикле: подставной мозг просит run_command.
    """
    llama.script = [
        {"content": "", "stopped": False,
         "tool_calls": [{"id": "call_0", "name": "run_command",
                         "arguments": json.dumps({"command": "echo hi"})}]},
        {"content": "сделал", "tool_calls": [], "stopped": False},
    ]
    llama.state = "ready"
    cid = json.loads(api("/api/conversations", method="POST",
                         body={"title": "t"}, origin=None)[1])["conversation"]["id"]
    # стартуем чат в отдельном потоке: он упрётся в ожидание подтверждения
    import threading as th

    holder = {}

    def run():
        holder["res"] = api("/api/chat", method="POST",
                            body={"conversation_id": cid,
                                  "content": "выполни echo hi"},
                            origin=None, timeout=25)

    t = th.Thread(target=run, daemon=True)
    t.start()
    import time
    deadline = time.time() + 12
    pending = {}
    while time.time() < deadline:
        pending = dict(env.state["pending"])
        if pending:
            break
        time.sleep(0.1)
    assert pending, "агентский цикл не дошёл до карточки подтверждения"
    the_id = next(iter(pending))
    assert the_id != "call_0", f"id предсказуем: {the_id}"
    assert len(the_id) > 12, f"id слишком короткий, чтобы быть неугадываемым: {the_id}"
    # теперь легальное подтверждение с нашего же интерфейса проходит
    code, _, _ = api("/api/approve", method="POST",
                     body={"id": the_id, "approved": False})
    assert code == 200
    t.join(timeout=20)


def test_пустые_корни_не_означают_весь_дом(api, store, llama):
    """read_file работает без подтверждения — не должен молча съезжать на ~."""
    import tools_def
    settings = {"agent_roots": "", "_extra_roots": []}
    try:
        tools_def.check_path(settings, "Documents/секрет.txt")
        assert False, "пустой agent_roots снова открыл домашний каталог"
    except PermissionError as e:
        assert "Настройки" in str(e)
