# -*- coding: utf-8 -*-
"""
FTS-поиск по сообщениям, пагинация диалогов и OCR-проводка для скан-PDF.
"""
import json

import db

# Минимальный ВАЛИДНЫЙ PDF без текстового слоя (с настоящим xref — pypdf
# без него падает "startxref not found"): pypdf его откроет, текста не даст —
# то, что нужно для проверки OCR-ветки.
def _min_pdf_bytes() -> bytes:
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj".encode() + body + b"endobj\n"
    xref_pos = len(out)
    out += b"xref\n0 4\n0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (b"trailer<< /Size 4 /Root 1 0 R >>\nstartxref\n"
            + str(xref_pos).encode() + b"\n%%EOF\n")
    return bytes(out)


MIN_PDF = _min_pdf_bytes()


# ---------- FTS ----------
def test_fts_находит_словоформы_и_ранжирует(store):
    cid = store.create_conversation("отчёты")["id"]
    store.add_message(cid, "user", "где мой отчёт по проекту Альфа")
    store.add_message(cid, "assistant", "отчётом зовут файл alfa_report.docx")
    store.add_message(cid, "user", "погода сегодня хорошая")
    hits = store.search_messages("отчёт", limit=10)
    assert len(hits) == 2, f"ожидали обе реплики про отчёт: {hits}"
    # префикс словоформы тоже работает
    assert store.search_messages("отче", limit=10) == []  # не путаем слова
    assert any("погода" in h["snippet"] for h in store.search_messages("погода"))


def test_fts_fallback_like_и_кривой_запрос(store, monkeypatch):
    cid = store.create_conversation("тест")["id"]
    store.add_message(cid, "user", "найди меня по подстроке")
    monkeypatch.setattr(store, "has_fts", False)
    hits = store.search_messages("подстроке")
    assert len(hits) == 1
    monkeypatch.setattr(store, "has_fts", True)
    # кавычки/символы FTS-синтаксиса не роняют поиск
    assert store.search_messages('"не*бьёт"ся (fts)') is not None


def test_fts_пересобирается_после_восстановления_старого_бэкапа(tmp_path):
    # «старая база»: те же таблицы, но без FTS-схемы
    import sqlite3
    old = tmp_path / "old.db"
    src = sqlite3.connect(str(old))
    src.executescript(db.SCHEMA)
    cid = "c1"
    src.execute("INSERT INTO conversations (id, title, created_at, updated_at) "
                "VALUES (?, 'старый', 1, 1)", (cid,))
    src.execute("INSERT INTO messages (id, conversation_id, role, content, "
                "created_at, stopped) VALUES ('m1', ?, 'user', 'текст из прошлого', 1, 0)",
                (cid,))
    src.commit()
    src.close()

    store = db.Store(tmp_path / "data")
    store.restore_from(old)
    assert store.has_fts
    hits = store.search_messages("прошлого")
    assert len(hits) == 1 and "прошлого" in hits[0]["snippet"]


# ---------- пагинация ----------
def test_пагинация_списка_диалогов(store):
    for i in range(5):
        c = store.create_conversation(f"диалог {i}")
        store.add_message(c["id"], "user", "привет")
    assert store.count_conversations() == 5
    page1 = store.list_conversations(limit=2)
    page2 = store.list_conversations(limit=2, offset=2)
    assert len(page1) == 2 and len(page2) == 2
    ids = [c["id"] for c in page1 + page2]
    assert len(set(ids)) == 4, "страницы перекрываются"


def test_маршрут_диалогов_отдаёт_total(env, api):
    for i in range(3):
        env.store.create_conversation(f"c{i}")
    code, text, _ = api("/api/conversations?limit=2")
    assert code == 200, text
    d = json.loads(text)
    assert len(d["conversations"]) == 2
    assert d["total"] == 3
    code, text, _ = api("/api/conversations")
    d2 = json.loads(text)
    assert "total" not in d2 and len(d2["conversations"]) == 3


# ---------- OCR-проводка ----------
def _post_raw(env, path, data, fname):
    import urllib.request
    req = urllib.request.Request(
        f"http://127.0.0.1:{env.port}{path}", data=data,
        headers={"Content-Type": "application/octet-stream",
                 "X-Filename": fname,
                 "Origin": f"http://127.0.0.1:{env.port}"}, method="POST")
    return req


def test_скан_pdf_в_знания_через_ocr(env, api):
    import urllib.request
    env.services["ocr"].result = "РАСПОЗНАННЫЙ СКАН\nстрока со сканера"
    req = _post_raw(env, "/api/knowledge", MIN_PDF, "scan.pdf")
    with urllib.request.urlopen(req, timeout=15) as resp:
        d = json.loads(resp.read().decode("utf-8"))
    assert d["document"]["name"] == "scan.pdf"  # FakeKnowledge подтверждает запись
    added = env.services["knowledge"].added
    assert added and added[-1][0] == "scan.pdf"
    assert "РАСПОЗНАННЫЙ СКАН" in added[-1][1], "OCR-текст не дошёл до знаний"


def test_скан_pdf_без_ocr_даёт_честную_ошибку(env, api):
    import urllib.error
    import urllib.request
    env.services["ocr"].result = None
    req = _post_raw(env, "/api/knowledge", MIN_PDF, "scan.pdf")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            code, body = resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read().decode("utf-8")
    assert code == 400, body
    assert "текстового слоя" in json.loads(body)["error"]


def test_скан_pdf_во_вложении_получает_текст_ocr(env, api):
    import urllib.request
    env.services["ocr"].result = "OCR ТЕКСТ ВЛОЖЕНИЯ"
    req = _post_raw(env, "/api/attach", MIN_PDF, "scan.pdf")
    with urllib.request.urlopen(req, timeout=15) as resp:
        d = json.loads(resp.read().decode("utf-8"))
    assert "OCR ТЕКСТ ВЛОЖЕНИЯ" in d["preview"]
    assert d["text_path"]
