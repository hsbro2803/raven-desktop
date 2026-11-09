# -*- coding: utf-8 -*-
"""Создание документов Raven (xlsx/docx/pptx/pdf) — руки для «сделай файл».

Реинкарнация document_create из старой версии: агент умеет не только читать,
но и выдавать готовые файлы с кириллицей. Файлы кладутся в артефакты беседы
(их видно в панели артефактов и они уезжают в бэкап). Перезапись чужих
файлов не допускается: при коллизии имени добавляется « (2)», « (3)»…

Ограничения объёма защищают поток от гигантских ответов модели.
"""
import re
import time
from pathlib import Path

MAX_ROWS = 500
MAX_PARAGRAPHS = 300
MAX_SLIDES = 40
MAX_SECTIONS = 200
MAX_CELL_CHARS = 2000

CYR_FONTS = (
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\times.ttf",
    r"C:\Windows\Fonts\calibri.ttf",
)


def safe_name(name: str, kind: str) -> str:
    """Имя файла без путей и мусора, с правильным расширением."""
    ext = {"xlsx": ".xlsx", "docx": ".docx", "pptx": ".pptx", "pdf": ".pdf"}[
        kind]
    base = re.sub(r'[\\/:*?"<>|]+', " ", (name or "документ")).strip()
    base = re.sub(r"\s+", " ", base)[:80].rstrip(". ")
    if not base:
        base = "документ"
    if not base.lower().endswith(ext):
        base += ext
    return base


def unique_path(directory: Path, name: str) -> Path:
    """Каталог/имя без перезаписи: коллизия → « (2)», « (3)»…"""
    p = directory / name
    if not p.exists():
        return p
    stem, suffix = p.stem, p.suffix
    for i in range(2, 200):
        cand = directory / f"{stem} ({i}){suffix}"
        if not cand.exists():
            return cand
    stamp = time.strftime("%H%M%S")
    return directory / f"{stem} ({stamp}){suffix}"


def _cell(v):
    """Ячейка таблицы: числа остаются числами, прочее — строкой с кэпом."""
    if v is None:
        return ""
    if isinstance(v, (int, float, bool)):
        return v
    return str(v)[:MAX_CELL_CHARS]


def make_xlsx(path: Path, title: str, rows) -> str:
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = (title or "Лист1")[:31]
    rows = rows[:MAX_ROWS]
    for r, row in enumerate(rows, 1):
        if not isinstance(row, list):
            row = [row]
        for c, val in enumerate(row, 1):
            cell = ws.cell(row=r, column=c, value=_cell(val))
            if r == 1:
                cell.font = Font(bold=True)
                cell.fill = PatternFill("solid", fgColor="DDE6F0")
    # ширины колонок по максимуму длины (с разумным кэпом)
    for col in ws.columns:
        width = max((len(str(c.value or "")) for c in col), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(60, max(8, width + 2))
    ws.freeze_panes = "A2"
    wb.save(path)
    return f"{len(rows)} строк, {max((len(r) for r in rows if isinstance(r, list)), default=1)} колонок"


def make_docx(path: Path, title: str, paragraphs) -> str:
    import docx
    d = docx.Document()
    if title:
        d.add_heading(title, level=0)
    paragraphs = paragraphs[:MAX_PARAGRAPHS]
    for p in paragraphs:
        if isinstance(p, dict):
            text = _cell(p.get("text", ""))
            if p.get("heading"):
                d.add_heading(text, level=min(3, max(1, int(p.get("level", 1) or 1))))
            elif p.get("bullet"):
                d.add_paragraph(text, style="List Bullet")
            elif p.get("numbered"):
                d.add_paragraph(text, style="List Number")
            else:
                d.add_paragraph(text)
        else:
            d.add_paragraph(_cell(p))
    d.save(path)
    return f"{len(paragraphs)} абзацев"


def make_pptx(path: Path, title: str, slides) -> str:
    import pptx
    prs = pptx.Presentation()
    slides = slides[:MAX_SLIDES]
    first = True
    for sl in slides:
        sl = sl if isinstance(sl, dict) else {"title": str(sl)}
        layout = prs.slide_layouts[0 if first else 1]
        slide = prs.slides.add_slide(layout)
        if first:
            slide.shapes.title.text = _cell(sl.get("title") or title)
            body = slide.placeholders[1]
            body.text = _cell(sl.get("subtitle", ""))
            first = False
            continue
        slide.shapes.title.text = _cell(sl.get("title", ""))
        body = slide.placeholders[1].text_frame
        bullets = (sl.get("bullets") or [])[:12]
        for i, b in enumerate(bullets):
            para = body.paragraphs[0] if i == 0 else body.add_paragraph()
            para.text = _cell(b)
    prs.save(path)
    return f"{len(slides)} слайдов"


def _pdf_font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for f in CYR_FONTS:
        p = Path(f)
        if p.exists():
            pdfmetrics.registerFont(TTFont("RavenCyr", str(p)))
            pdfmetrics.registerFont(
                TTFont("RavenCyr-Bold",
                       str(p.with_name(p.stem + "bd" + p.suffix))
                       if p.with_name(p.stem + "bd" + p.suffix).exists()
                       else str(p)))
            return True
    return False


def make_pdf(path: Path, title: str, sections) -> str:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer)

    has_cyr = _pdf_font()
    font = "RavenCyr" if has_cyr else "Helvetica"
    bold = "RavenCyr-Bold" if has_cyr else "Helvetica-Bold"
    st_title = ParagraphStyle("t", fontName=bold, fontSize=18, leading=24,
                              spaceAfter=8)
    st_h = ParagraphStyle("h", fontName=bold, fontSize=13, leading=18,
                          spaceBefore=10, spaceAfter=4)
    st_body = ParagraphStyle("b", fontName=font, fontSize=10.5, leading=15)
    doc = SimpleDocTemplate(str(path), pagesize=A4,
                            leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm)
    story = []
    if title:
        story.append(Paragraph(_esc(title), st_title))
    sections = sections[:MAX_SECTIONS]
    n_par = 0
    for sec in sections:
        if isinstance(sec, dict):
            head = _cell(sec.get("heading", ""))
            if head:
                story.append(Paragraph(_esc(head), st_h))
            body = sec.get("text", "")
        else:
            body = _cell(sec)
        for para in str(body).split("\n"):
            para = para.strip()
            if para:
                story.append(Paragraph(_esc(para), st_body))
                n_par += 1
        story.append(Spacer(1, 4))
    doc.build(story)
    return f"{len(sections)} разделов, {n_par} абзацев"


def _esc(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def create(kind: str, directory: Path, name: str, title: str, content: dict):
    """Создать документ. Возвращает (путь, описание). Бросает ValueError."""
    kind = (kind or "").lower()
    fn = {"xlsx": make_xlsx, "docx": make_docx,
          "pptx": make_pptx, "pdf": make_pdf}.get(kind)
    if fn is None:
        raise ValueError(f"неизвестный тип документа: {kind!r} "
                         "(жду xlsx, docx, pptx или pdf)")
    if not isinstance(content, (dict, list)):
        raise ValueError("content должен быть объектом/списком")
    if isinstance(content, dict):
        rows = content.get("rows") or []
        paras = content.get("paragraphs") or []
        slides = content.get("slides") or []
        sections = content.get("sections") or []
    else:
        rows = paras = slides = sections = content
    need = {"xlsx": (rows, "content.rows — список строк"),
            "docx": (paras, "content.paragraphs — список абзацев"),
            "pptx": (slides, "content.slides — список слайдов"),
            "pdf": (sections, "content.sections — список разделов")}
    data, hint = need[kind]
    if not data:
        raise ValueError(f"для {kind} нужен {hint}")
    directory.mkdir(parents=True, exist_ok=True)
    path = unique_path(directory, safe_name(name or title or "документ", kind))
    if kind == "xlsx":
        desc = fn(path, title, rows)
    elif kind == "docx":
        desc = fn(path, title, paras)
    elif kind == "pptx":
        desc = fn(path, title, slides)
    else:
        desc = fn(path, title, sections)
    return path, desc
