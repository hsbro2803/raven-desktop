# -*- coding: utf-8 -*-
"""
Протокол артефактов: настоящий ```блок``` превращается в ⟦art:name⟧ и
файл на диске; выдуманный моделью тег [art:имя] без блока вычищается из
текста (интерфейс его не умеет рисовать — на скрине владельца он и остался
сырым «[art:chart.json]»).
"""
from pathlib import Path

import raven_protocol


def test_chart_блок_становится_маркером_и_файлом(tmp_path):
    reply = "Вот диаграмма:\n```chart:chart.json\n" \
            '{"type":"bar","data":{"labels":["Янв"],"datasets":' \
            '[{"label":"Выручка","data":[12]}]}}\n```\nГотово.'
    parsed = raven_protocol.parse_raven_reply(reply)
    assert "⟦art:chart.json⟧" in parsed.text, parsed.text
    assert "[art:" not in parsed.text
    assert len(parsed.artifacts) == 1
    assert parsed.artifacts[0].kind == "chart"
    saved = raven_protocol.save_artifacts(parsed.artifacts, tmp_path)
    assert (Path(tmp_path) / "chart.json").is_file()
    assert saved[0]["name"] == "chart.json"


def test_выдуманный_тег_без_блока_вычищается():
    reply = ("Вот диаграмма выручки по месяцам: [art:chart.json]\n"
             "Если нужны детали — скажи.")
    parsed = raven_protocol.parse_raven_reply(reply)
    assert "[art:" not in parsed.text, parsed.text
    assert "выручки по месяцам" in parsed.text, "сам текст ответа жив"
    assert parsed.artifacts == [], "артефакт из воздуха не создаётся"


def test_файловый_блок_и_фейк_рядом():
    reply = ("```file:report.md\n# Отчёт\n~~~~\nкод внутри\n~~~~\n```\n"
             "Подробности: [art:report.md]")
    parsed = raven_protocol.parse_raven_reply(reply)
    assert "⟦art:report.md⟧" in parsed.text
    assert "[art:" not in parsed.text
    assert len(parsed.artifacts) == 1


def test_языковые_алиасы_блоков_не_теряются():
    """Модель пишет ```css:style.css вместо ```file:style.css — артефакт
    должен родиться (реальный кейс: пиксельная игра с css/js блоками)."""
    reply = ("```css:style.css\nbody { margin: 0; }\n```\n"
             "```javascript:script.js\nconst c = 1;\n```\n"
             "Готово.")
    parsed = raven_protocol.parse_raven_reply(reply)
    names = [a.name for a in parsed.artifacts]
    assert names == ["style.css", "script.js"], names
    kinds = {a.kind for a in parsed.artifacts}
    assert kinds == {"file"}, kinds
    # и фейковый тег по-прежнему чистится
    assert "[art:" not in parsed.text
