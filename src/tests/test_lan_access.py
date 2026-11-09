# -*- coding: utf-8 -*-
"""
Доступ с других устройств (LAN, волна 3.2): привратник, ключ, маскирование.

Удалённый клиент симулируется http.client'ом: соединение всегда к
127.0.0.1 (сервер теста слушает локально), но Host/Origin подменяются на
адрес «телефона в сети» — ровно то, что видит бэкенд от реального телефона.
"""
import http.client
import json

LAN_IP = "203.0.113.5"  # TEST-NET-3: гарантированно не наш адрес


def remote(env, path, method="GET", body=None, key=None, origin=True,
           host_ip=LAN_IP):
    """Запрос от чужого устройства: честный Host, Origin нашего LAN-адреса."""
    conn = http.client.HTTPConnection("127.0.0.1", env.port, timeout=10)
    headers = {"Host": f"{host_ip}:{env.port}"}
    if origin:
        headers["Origin"] = f"http://{host_ip}:{env.port}"
    if key:
        headers["X-Raven-Key"] = key
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    if payload is not None:
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=payload, headers=headers)
    resp = conn.getresponse()
    out = (resp.status, resp.read().decode("utf-8", "replace"))
    conn.close()
    return out


def enable_lan(env):
    env.store.save_settings({"lan_enabled": True, "lan_key": "testkey123"})
    env.state["lan_ips"] = {LAN_IP}


# ---------- без LAN всё чужое закрыто ----------
def test_чужой_адрес_без_lan_отклоняется(env):
    code, body = remote(env, "/api/status")
    assert code == 403, body
    # и с включёнными адресами, но выключенным тумблером
    env.state["lan_ips"] = {LAN_IP}
    code, _ = remote(env, "/api/status")
    assert code == 403


# ---------- с LAN — только по ключу ----------
def test_lan_ключ_открывает_доступ(env):
    enable_lan(env)
    code, _ = remote(env, "/api/status")
    assert code == 403, "адрес в сети — ещё не пропуск: нужен ключ"
    code, body = remote(env, "/api/status", key="testkey123")
    assert code == 200, body
    assert json.loads(body)["lan"]["enabled"] is True
    # неверный ключ — отказ
    code, _ = remote(env, "/api/status", key="wrong")
    assert code == 403
    # ?key= — вариант для <audio>/<img>/закладки
    code, _ = remote(env, "/api/status?key=testkey123")
    assert code == 200
    # POST-мутации от телефона тоже работают с ключом
    code, body = remote(env, "/api/memories", method="POST",
                        body={"content": "заметка с телефона"}, key="testkey123")
    assert code == 200, body


def test_local_клиенту_ключ_не_нужен(env):
    enable_lan(env)
    import urllib.request
    with urllib.request.urlopen(
            f"http://127.0.0.1:{env.port}/api/status", timeout=10) as r:
        assert r.status == 200


def test_мутация_get_по_прежнему_отклонена_с_ключом(env):
    """Ключ открывает /api, но мутацию в GET мы уже убрали — DELETE живёт в DELETE."""
    enable_lan(env)
    code, _ = remote(env, "/api/v14/pairs/0", key="testkey123")
    assert code == 405


# ---------- настройки и секретность ----------
def test_включение_генерирует_ключ_и_маскирует(env):
    from db import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS.get("lan_enabled") is False
    code, text, _ = None, None, None
    code, text, _headers = _post_settings(env, {"lan_enabled": True})
    d = json.loads(text)
    assert d["settings"]["has_lan_key"] is True
    assert d["lan_applied"] is True
    stored = env.store.load_settings()["lan_key"]
    assert len(stored) >= 16, "ключ должен был сгенерироваться"
    # маска в ответе, не сам ключ
    assert stored not in text and "••••" in d["settings"]["lan_key"]

    # повторное сохранение с маской не затирает ключ
    code, text, _h = _post_settings(env, {"lan_enabled": True,
                                          "lan_key": d["settings"]["lan_key"]})
    assert env.store.load_settings()["lan_key"] == stored


def test_статус_отдаёт_ссылки_с_ключом(env):
    enable_lan(env)
    code, text, _ = _get(env, "/api/status")
    d = json.loads(text)
    urls = d["lan"]["urls"]
    assert urls and all("testkey123" in u for u in urls)
    assert any(u.startswith(f"http://{LAN_IP}:{env.port}/?key=") for u in urls)


def test_выключение_закрывает_доступ(env):
    enable_lan(env)
    code, _ = remote(env, "/api/status", key="testkey123")
    assert code == 200
    env.store.save_settings({"lan_enabled": False})
    code, _ = remote(env, "/api/status", key="testkey123")
    assert code == 403


# ---------- helpers ----------
def _post_settings(env, settings):
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}/api/settings", method="POST",
        data=json.dumps({"settings": settings}).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read().decode("utf-8"), dict(r.headers)


def _get(env, path):
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}{path}",
        headers={"Origin": f"http://127.0.0.1:{env.port}"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read().decode("utf-8"), dict(r.headers)
