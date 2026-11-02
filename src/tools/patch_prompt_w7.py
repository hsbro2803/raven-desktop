# -*- coding: utf-8 -*-
"""Патч волны 7: новые секции в artifact_protocol + типы в route_artifact_list."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "backend.py"
s = p.read_text("utf-8")

# ── 1) новые секции протокола (перед "## Настроение") ──
if "## Векторная картинка" not in s:
    old = "## Настроение"
    new = """## Векторная картинка (SVG)
```svg:figure.svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">...</svg>
```
- Чистый SVG БЕЗ скриптов: логотипы, иконки, схемы, простые иллюстрации.

## HTML-страница
```html:page.html
<!DOCTYPE html><html>...стили и скрипты внутри...</html>
```
- Самодостаточная страница; покажется во встроенной песочнице.

## Диаграмма (Mermaid)
```mermaid:diagram
flowchart TD; A-->B;
```
- Обычный Mermaid-синтаксис: flowchart, sequenceDiagram, mindmap и т.д.

## График (Chart.js)
```chart:chart.json
{"type": "bar", "data": {"labels": ["Янв", "Фев"], "datasets": [{"label": "Продажи", "data": [12, 19]}]}}
```
- Конфиг Chart.js: type (bar|line|pie|doughnut|radar), data с labels/datasets.

## Настроение"""
    assert old in s, "protocol anchor"
    s = s.replace(old, new, 1)

# ── 2) route_artifact_list: распознавание новых типов по расширению ──
if 'p.suffix == ".svg"' not in s:
    old = '''                for p in sorted(d.iterdir()):
                    if p.is_file():
                        kind = "scene3d" if p.suffix == ".js" and p.stem.startswith("scene") \\
                            else ("melody" if p.suffix == ".json" and p.stem.startswith("melody") else "file")
                        items.append({'''
    new = '''                for p in sorted(d.iterdir()):
                    if p.is_file():
                        ext = p.suffix.lower()
                        if ext == ".svg":
                            kind = "svg"
                        elif ext == ".html":
                            kind = "html"
                        elif ext == ".mmd":
                            kind = "mermaid"
                        elif ext == ".json" and p.stem.startswith("chart"):
                            kind = "chart"
                        elif ext == ".js" and p.stem.startswith("scene"):
                            kind = "scene3d"
                        elif ext == ".json" and p.stem.startswith("melody"):
                            kind = "melody"
                        else:
                            kind = "file"
                        items.append({'''
    assert old in s, "list anchor"
    s = s.replace(old, new, 1)

# ── 3) route_export: те же типы ──
old2 = '''                    kind = ("melody" if p.suffix == ".json"
                            else "scene3d" if p.suffix == ".js" else "file")'''
new2 = '''                    ext2 = p.suffix.lower()
                    if ext2 == ".mmd":
                        kind = "mermaid"
                    elif ext2 == ".svg":
                        kind = "svg"
                    elif ext2 == ".html":
                        kind = "html"
                    elif ext2 == ".json" and p.stem.startswith("chart"):
                        kind = "chart"
                    elif ext2 == ".json" and p.stem.startswith("melody"):
                        kind = "melody"
                    elif ext2 == ".js" and p.stem.startswith("scene"):
                        kind = "scene3d"
                    else:
                        kind = "file"'''
if old2 in s:
    s = s.replace(old2, new2, 1)

p.write_text(s, "utf-8")
print("PROMPT_W7_OK")
