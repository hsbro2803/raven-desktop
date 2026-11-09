# -*- coding: utf-8 -*-
"""
Единый экземпляр: лок-файл с PID не даёт второму запуску плодить
дубликат мозга (во время загрузки модели сокет ещё не поднят и HTTP-проба
слепа — лок видит живой процесс).
"""
import json


def test_pid_живой_и_мёртвый(tmp_path):
    import os
    from raven import _pid_alive
    # без имени — просто «жив»; с именем Raven.exe — python не Raven
    # (защита от переиспользования PID другим процессом)
    assert _pid_alive(os.getpid()) is True
    assert _pid_alive(os.getpid(), expect_name="Raven.exe") is False
    # несуществующий огромный pid — мёртвый; System (4) не открывается
    # без привилегий, поэтому в тест не годится
    assert _pid_alive(4_000_000) is False
    # завершённый процесс с висящим хэндлом: GetExitCodeProcess != STILL_ACTIVE
    import subprocess, time
    proc = subprocess.Popen(["cmd", "/c", "exit 0"])
    proc.wait()
    time.sleep(0.3)
    assert _pid_alive(proc.pid) is False, "мёртвый pid не должен считаться живым"
    assert _pid_alive(None) is False
    assert _pid_alive("") is False


def test_лок_живой_pid_распознаётся(tmp_path):
    import os
    lock = tmp_path / "raven.lock"
    lock.write_text(json.dumps({"pid": os.getpid(), "port": 8767}), "utf-8")
    raw = json.loads(lock.read_text("utf-8"))
    from raven import _pid_alive
    assert _pid_alive(raw.get("pid")) is True


def test_лок_битый_не_роняет_чтение(tmp_path):
    lock = tmp_path / "raven.lock"
    lock.write_text("{битый json", "utf-8")
    try:
        json.loads(lock.read_text("utf-8"))
        raised = False
    except Exception:
        raised = True
    assert raised, "битый лок должен бросать — стартовая обвязка это глотает"
