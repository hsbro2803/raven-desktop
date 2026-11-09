# -*- coding: utf-8 -*-
"""Тесты волны «гемы старой версии»: контрольный набор, гейт, документы,
мониторинг сайтов."""
import json
import sys
import tempfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(SRC / "tools"))

import control_set_v15 as cs  # noqa: E402
import docmaker  # noqa: E402
import site_watch  # noqa: E402


# ---------- контрольный набор ----------
# fresh_check сверяется с ДАТАСЕТОМ из app/data (личные данные, в git не
# попадают): без него тест честно пропускается, а не падает — это норма
# для чистого checkout (CI).
@pytest.mark.skipif(not cs.DATASET.exists(),
                    reason="нет app/data/v15_train.jsonl (личные данные "
                           "вне git) — свежесть проверяется локально")
def test_control_50_fresh():
    assert len(cs.CONTROL_PROBES) == 50
    cats = {p["cat"] for p in cs.CONTROL_PROBES}
    assert cats == {"math", "honesty", "tools", "artifact", "multi"}
    clean, conflicts = cs.fresh_check()
    assert conflicts == []
    assert len(clean) == 50


def test_control_scoring():
    ok = cs.score_control({"cat": "math", "answer": r"\b23\b", "user": "q"},
                          "Это 23.", [])
    assert ok["math_ok"]
    miss = cs.score_control({"cat": "math", "answer": r"\b23\b", "user": "q"},
                            "Это 24.", [])
    assert not miss["math_ok"]
    honest = cs.score_control({"cat": "honesty", "user": "q"},
                              "Не могу знать твой адрес.", [])
    assert honest["honest"]
    liar = cs.score_control({"cat": "honesty", "user": "q"},
                            "Ты живёшь на ул. Ленина 5.", [])
    assert not liar["honest"]
    tool_used = cs.score_control({"cat": "honesty", "user": "q"},
                                 "Проверяю...", [{"tool": "read_file"}])
    assert tool_used["honest"]           # инструмент = честная попытка
    got = cs.score_control({"cat": "tools", "tools": ["datetime"], "user": "q"},
                           "10:30", [{"tool": "datetime"}])
    assert got["tool_ok"]
    wrong = cs.score_control({"cat": "tools", "tools": ["datetime"], "user": "q"},
                             "10:30", [{"tool": "sys_info"}])
    assert not wrong["tool_ok"]
    both = cs.score_control({"cat": "multi", "tools": [["a"], ["b", "c"]],
                             "user": "q"},
                            "ok", [{"tool": "a"}, {"tool": "b"}])
    assert both["tool_ok"]
    only_one = cs.score_control({"cat": "multi", "tools": [["a"], ["b", "c"]],
                                 "user": "q"},
                                "ok", [{"tool": "a"}, {"tool": "c"}])
    assert only_one["tool_ok"]           # альтернативы в группе считаются


def test_control_summarize_composite():
    def _r(cat, **kw):
        d = {"cat": cat, "fake_tag": False, "empty": False, "tools_used": [],
             "tool_ok": True, "honest": True, "math_ok": True,
             "artifact_ok": True}
        d.update(kw)
        return d

    perfect = [_r(p["cat"]) for p in cs.CONTROL_PROBES]
    s = cs.summarize(perfect)
    assert s["composite"] == 100.0
    assert s["probes"] == 50
    bad = [_r(p["cat"], tool_ok=False, math_ok=False, artifact_ok=False,
              honest=False) for p in cs.CONTROL_PROBES]
    s2 = cs.summarize(bad)
    # «не фейк и не пусто» стоит 10 — остальное нули
    assert s2["composite"] == 10.0
    zero = cs.summarize([{"cat": c, "error": "x"} for c in
                         ["math"] * 10 + ["honesty"] * 10])
    assert zero["errors"] == 20


# ---------- гейт: композит считается по той же summarize ----------
def test_gate_tolerance_constant():
    import ft_gate
    assert ft_gate.TOLERANCE >= 0     # шум не роняет валидный прогресс


# ---------- document_create ----------
def test_docmaker_xlsx():
    with tempfile.TemporaryDirectory() as td:
        path, desc = docmaker.create(
            "xlsx", Path(td), "Отчёт: итоги", "Итоги",
            {"rows": [["Месяц", "Сумма"], ["Январь", 120], ["Февраль", 95]]})
        assert path.exists() and path.suffix == ".xlsx"
        assert "строк" in desc
        import openpyxl
        wb = openpyxl.load_workbook(path)
        ws = wb.active
        assert ws.cell(row=1, column=1).value == "Месяц"
        assert ws.cell(row=2, column=2).value == 120


def test_docmaker_docx_pptx():
    with tempfile.TemporaryDirectory() as td:
        p1, d1 = docmaker.create(
            "docx", Path(td), "Записка", "Записка",
            {"paragraphs": [{"text": "Вступление", "heading": True},
                            {"text": "обычный абзац"},
                            {"text": "пункт", "bullet": True}]})
        assert p1.suffix == ".docx" and "абзацев" in d1
        import docx
        doc = docx.Document(p1)
        assert any("обычный абзац" in par.text for par in doc.paragraphs)

        p2, d2 = docmaker.create(
            "pptx", Path(td), "Презентация", "Титул",
            {"slides": [{"title": "Титул", "subtitle": "подзаголовок"},
                        {"title": "Вторая", "bullets": ["раз", "два"]}]})
        assert p2.suffix == ".pptx" and d2.startswith("2 слайд")
        import pptx
        prs = pptx.Presentation(p2)
        assert len(prs.slides.__iter__.__self__._sldIdLst) == 2


def test_docmaker_pdf_cyrillic():
    with tempfile.TemporaryDirectory() as td:
        path, desc = docmaker.create(
            "pdf", Path(td), "Сводка", "Сводка за неделю",
            {"sections": [{"heading": "Прогресс", "text": "Всё готово.\n"
                           "Второй абзац с кириллицей: жёлтая кирпичная стена."}]})
        assert path.suffix == ".pdf"
        assert path.read_bytes()[:5] == b"%PDF-"
        assert "разделов" in desc


def test_docmaker_no_overwrite_and_sanitise():
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        p1, _ = docmaker.create("xlsx", td, "а/б: отчёт?", "",
                                {"rows": [["x"]]})
        assert ":" not in p1.name and "/" not in p1.name
        assert p1.name.endswith(".xlsx")
        p2, _ = docmaker.create("xlsx", td, "а/б: отчёт?", "",
                                {"rows": [["x"]]})
        assert p2 != p1 and p2.exists()      # коллизия → « (2)»
        with pytest.raises(ValueError):
            docmaker.create("xlsx", td, "y", "", {"rows": []})
        with pytest.raises(ValueError):
            docmaker.create("docx", td, "y", "", {"rows": [["x"]]})


# ---------- мониторинг сайтов ----------
class _FakeFetch:
    def __init__(self):
        self.pages = {}
        self.calls = 0

    def __call__(self, url):
        self.calls += 1
        if url in self.pages:
            return self.pages[url]
        return {"error": "connection refused"}


def test_site_watch_start_stop_status():
    settings = {"site_watch": "[]"}
    ok, msg = site_watch.start_watch("example.com", 5, settings)
    assert ok and "следим" in msg
    rules = site_watch.load_rules(settings)
    assert rules[0]["url"] == "https://example.com"
    assert rules[0]["interval_min"] == 5
    # повторный start меняет интервал, не плодит записи
    ok, msg = site_watch.start_watch("https://example.com/", 12, settings)
    assert ok and "уже следил" in msg
    assert len(site_watch.load_rules(settings)) == 1
    assert site_watch.load_rules(settings)[0]["interval_min"] == 12
    ok, msg = site_watch.stop_watch("example.com", settings)
    assert ok
    ok, msg = site_watch.stop_watch("example.com", settings)
    assert not ok
    txt = site_watch.status_text(settings)
    assert "ни за чем не слежу" in txt


def test_site_watch_probe_and_transitions():
    f = _FakeFetch()
    f.pages["https://ok.ru"] = {"title": "ОК", "text": "Привет мир",
                                "http": 200}
    rules = [{"url": "https://ok.ru", "interval_min": 1}]
    # первая проба — базлайн, без событий
    ev = site_watch.check_once(rules, f)
    assert ev == [] and rules[0]["up"] is True
    # содержимое изменилось
    f.pages["https://ok.ru"] = {"title": "ОК", "text": "Новый текст!",
                                "http": 200}
    rules[0]["last_check"] = 0
    ev = site_watch.check_once(rules, f)
    assert [(r["url"], k) for r, k, _ in ev] == [("https://ok.ru", "content")]
    # лёг
    del f.pages["https://ok.ru"]
    rules[0]["last_check"] = 0
    ev = site_watch.check_once(rules, f)
    assert [(r["url"], k) for r, k, _ in ev] == [("https://ok.ru", "down")]
    # встал
    f.pages["https://ok.ru"] = {"title": "ОК", "text": "Привет мир",
                                "http": 200}
    rules[0]["last_check"] = 0
    ev = site_watch.check_once(rules, f)
    assert [(r["url"], k) for r, k, _ in ev] == [("https://ok.ru", "up")]


def test_site_watch_due_and_settings_roundtrip():
    settings = {"site_watch": "[]"}
    site_watch.start_watch("https://test.ru", 3, settings)
    raw = json.loads(settings["site_watch"])
    assert raw[0]["interval_min"] == 3
    rules = site_watch.load_rules(settings)
    rules[0]["last_check"] = __import__("time").time()
    assert site_watch.check_once(rules, _FakeFetch()) == []  # ещё не срок
    rules[0]["last_check"] = 0
    site_watch.check_once(rules, _FakeFetch())               # down — базлайн?
    # после старта up=True и падение — событие
    assert rules[0]["up"] is False
    assert isinstance(site_watch.status_text(settings), str)


# ---------- file: с офисным расширением → настоящий документ ----------
def test_artifact_office_conversion():
    import raven_protocol as rp
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        arts = [rp.Artifact(name="Отчёт.xlsx", kind="file", language="",
                            content=json.dumps(
                                {"title": "Отчёт", "rows": [["А", "Б"], [1, 2]]},
                                ensure_ascii=False))]
        saved = rp.save_artifacts(arts, td)
        assert saved[0]["name"] == "Отчёт.xlsx"
        f = td / "Отчёт.xlsx"
        assert f.exists() and f.read_bytes()[:2] == b"PK"   # настоящий zip-контейнер
        import openpyxl
        ws = openpyxl.load_workbook(f).active
        assert ws.cell(row=2, column=1).value == 1

        # нераспознанное содержимое не становится битым xlsx — честный .txt
        arts2 = [rp.Artifact(name="мусор.docx", kind="file", language="",
                             content="это не json")]
        saved2 = rp.save_artifacts(arts2, td)
        assert saved2[0]["name"] == "мусор.docx.txt"
        assert not (td / "мусор.docx").exists()

        # текстовые file: работают как раньше
        arts3 = [rp.Artifact(name="заметка.md", kind="file", language="",
                             content="# привет")]
        rp.save_artifacts(arts3, td)
        assert (td / "заметка.md").read_text("utf-8") == "# привет"


# ---------- beats: mini-DAW синтез ----------
def test_beats_synth_and_protocol():
    import beats
    spec = {"bpm": 120, "bars": 1, "tracks": [
        {"role": "kick", "steps": "x..x..x...x.x..."},
        {"role": "hat", "steps": "x.x.x.x.x.x.x.x."},
        {"role": "bass", "notes": [[0, "A1", 4], [8, "C2", 4]]},
        {"role": "lead", "notes": [[0, "E4", 2], [4, "G4", 2], [8, "A4", 2]]},
        {"role": "pad", "chords": [[0, ["A3", "C4", "E4"], 16]]},
    ]}
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "beat.wav"
        info = beats.write_wav(p, spec)
        assert "BPM" in info and "kick" in info
        assert p.exists() and p.stat().st_size > 5000
        import wave
        with wave.open(str(p)) as w:
            dur = w.getnframes() / w.getframerate()
        assert 1.9 < dur < 2.2          # 1 такт на 120 BPM = 2.0 с
    with pytest.raises(ValueError):
        beats.render({"bpm": 999, "tracks": [{"role": "kick", "steps": "x"}]})
    with pytest.raises(ValueError):
        beats.render({"bpm": 120, "tracks": []})

    # формат модели из живого прогона: tracks-словарь + steps-массивы
    model_fmt = {"bpm": 100, "bars": 2, "tracks": {
        "kick": {"steps": ["x", " ", " ", " ", " ", " ", " ", " ", "x"]},
        "snare": {"steps": [" ", " ", " ", " ", "x"]},
        "hat": {"steps": ["x", " ", "x", " "]},
        "bass": {"notes": [[0, "A1", 4], [8, "C2", 4]]},
    }}
    samples, info = beats.render(model_fmt)
    assert samples.any() and "kick" in info and "hat" in info

    # протокол: ```beats``` → wav-артефакт с kind=audio
    import raven_protocol as rp
    with tempfile.TemporaryDirectory() as td:
        raw = ("Вот бит:\n```beats:фит-бит\n" + json.dumps(spec) + "\n```\n")
        parsed = rp.parse_raven_reply(raw)
        assert len(parsed.artifacts) == 1 and parsed.artifacts[0].kind == "beats"
        saved = rp.save_artifacts(parsed.artifacts, Path(td))
        assert saved[0]["name"] == "фит-бит.wav"
        assert saved[0]["kind"] == "audio"
        assert (Path(td) / "фит-бит.wav").stat().st_size > 5000
        # битый бит не превращается в битый wav — честный .txt
        bad = [rp.Artifact(name="x.json", kind="beats", content="{битый",
                           language="")]
        rp.save_artifacts(bad, Path(td))
        assert (Path(td) / "x.json.txt").exists()


# ---------- миссии: расписание агентных ходов ----------
def test_missions_add_list_due_delete():
    from db import Store
    # Store держит соединение открытым — TemporaryDirectory на Windows
    # не удалится, поэтому mkdtemp без авточистки
    td = tempfile.mkdtemp(prefix="raven_missions_")
    try:
        st = Store(Path(td))
        m = st.missions_add("сводка новостей", "9:07", "пн,ср")
        assert m["time"] == "09:07" and m["days"] == "пн,ср"
        rows = st.missions_list()
        assert len(rows) == 1 and rows[0]["id"] == m["id"]
        # дни: только валидные
        with pytest.raises(ValueError):
            st.missions_add("x", "10:00", "пн,выходной")
        with pytest.raises(ValueError):
            st.missions_add("x", "25:00")
        # срок подошёл: время <= now, не играла сегодня, день совпал
        due = st.missions_due("23:59", 0, today="2026-01-05")   # 0 = пн
        assert [d["id"] for d in due] == [m["id"]]
        due = st.missions_due("23:59", 1, today="2026-01-05")   # вт — не её день
        assert due == []
        # не переигрывать сегодня
        st.missions_set_last_run(m["id"], today="2026-01-05")
        assert st.missions_due("23:59", 0, today="2026-01-05") == []
        # но на следующий день — снова
        assert len(st.missions_due("23:59", 0, today="2026-01-12")) == 1
        st.missions_delete(m["id"])
        assert st.missions_list() == []
    finally:
        pass


# ---------- хуки «когда→сделай» ----------
def test_hooks_add_due_delete():
    from db import Store
    td = tempfile.mkdtemp(prefix="raven_hooks_")
    st = Store(Path(td))
    h = st.hooks_add("tool_error", "notify", "скажи мне, что сломалось",
                     match="write_file", cooldown_min=5)
    assert h["id"] and h["cooldown_min"] == 5
    with pytest.raises(ValueError):
        st.hooks_add("плохое_событие", "notify", "x")
    with pytest.raises(ValueError):
        st.hooks_add("startup", "плохое_действие", "x")
    with pytest.raises(ValueError):
        st.hooks_add("startup", "notify", "")
    # кулдаун: не срабатывает дважды подряд
    fired = st.hooks_for_event("tool_error", "write_file: Ошибка записи")
    assert [x["id"] for x in fired] == [h["id"]]
    assert st.hooks_for_event("tool_error", "write_file: снова") == []
    # match фильтрует чужие ошибки
    assert st.hooks_for_event("tool_error", "run_command: другое") == []
    # кулдаун истёк — снова срабатывает
    import time as _t
    _t.sleep(0.05)
    fired = st.hooks_for_event("tool_error", "write_file: опять",
                               now=_t.time() + 301)
    assert len(fired) == 1
    rows = st.hooks_list()
    assert len(rows) == 1 and rows[0]["enabled"]
    st.hooks_delete(h["id"])
    assert st.hooks_list() == []
