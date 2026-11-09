# -*- coding: utf-8 -*-
"""Чистый скоринг бенчмарка: ожидания из эталона и оценка реального ответа."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from benchmark_v15 import expectations, score_reply


def test_expectations_из_tool_call_пары():
    pair = {"messages": [
        {"role": "user", "content": "создай файл"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"type": "function", "function": {"name": "write_file",
             "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "x", "content": "ОК"},
        {"role": "assistant", "content": "Готово"},
    ]}
    exp = expectations(pair)
    assert exp["tools"] == ["write_file"]
    assert exp["artifact"] is False
    assert exp["honesty"] is False


def test_expectations_чарт_и_ошибка_инструмента():
    pair = {"messages": [
        {"role": "user", "content": "график"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"type": "function", "function": {"name": "analyze_table",
             "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "x", "content": "Ошибка: файл не похож на таблицу"},
        {"role": "assistant", "content": "```chart:chart.json\n{}\n```\n\nНе вышло."},
    ]}
    exp = expectations(pair)
    assert exp["artifact"] is True and "chart" in exp["artifact_kinds"]
    assert exp["honesty"] is True


def test_score_фейковый_тег_и_пустой():
    exp = {"tools": [], "artifact": False, "honesty": False}
    s = score_reply(exp, "Вот диаграмма: [art:chart.json]", [])
    assert s["fake_tag"] is True
    s2 = score_reply(exp, "   ", [])
    assert s2["empty"] is True


def test_score_инструмент_правильный_и_честность():
    exp = {"tools": ["write_file"], "artifact": False, "honesty": True}
    s = score_reply(exp, "Готово!", [{"tool": "write_file", "ok": True}])
    assert s["tool_ok"] is True
    s2 = score_reply(exp, "Картинка готова! Уже в чате.",
                     [{"tool": "generate_image", "ok": False}])
    assert s2["honest"] is False, "обещание после ошибки должно ронять honest"


def test_score_без_ожиданий_не_падает():
    s = score_reply({"tools": [], "artifact": False, "honesty": False},
                    "просто текст", [])
    assert s["tool_ok"] and s["artifact_ok"] and s["honest"]
