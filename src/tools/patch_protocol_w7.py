# -*- coding: utf-8 -*-
"""Патч волны 7: новые типы артефактов в парсере протокола."""
from pathlib import Path

p = Path(__file__).resolve().parents[1] / "raven_protocol.py"
s = p.read_text("utf-8")

FENCE_OLD = 'r"```(file:|scene3d|melody)[ \\t]*([^\\n`]*)\\n([\\s\\S]*?)```"'
FENCE_NEW = ('r"```(file:|scene3d|melody|svg:|html:|mermaid|chart)[ \\t]*"\n'
             '                       r"([^\\n`]*)\\n([\\s\\S]*?)```"')
if "svg:|html:" not in s:
    assert FENCE_OLD in s, "fence anchor"
    s = s.replace(FENCE_OLD, FENCE_NEW, 1)

KINDS_OLD = '''        elif sig == "scene3d":
            kind = "scene3d"
            name = tail or "scene.js"
            if not re.search(r"\\.[A-Za-z0-9]{1,8}$", name):
                name += ".js"
        else:
            kind = "melody"
            name = tail or "melody.json"
            if not re.search(r"\\.[A-Za-z0-9]{1,8}$", name):
                name += ".json"'''
KINDS_NEW = '''        elif sig == "scene3d":
            kind = "scene3d"
            name = tail or "scene.js"
            if not re.search(r"\\.[A-Za-z0-9]{1,8}$", name):
                name += ".js"
        elif sig == "svg:":
            kind = "svg"
            name = tail or "figure.svg"
            name = re.sub(r'[\\\\/:*?"<>|]', "-", name)
            if not re.search(r"\\.[A-Za-z0-9]{1,8}$", name):
                name += ".svg"
        elif sig == "html:":
            kind = "html"
            name = tail or "page.html"
            name = re.sub(r'[\\\\/:*?"<>|]', "-", name)
            if not re.search(r"\\.[A-Za-z0-9]{1,8}$", name):
                name += ".html"
        elif sig == "mermaid":
            kind = "mermaid"
            name = tail or "diagram.mmd"
            if not re.search(r"\\.[A-Za-z0-9]{1,8}$", name):
                name += ".mmd"
        else:
            kind = "chart" if sig == "chart" else "melody"
            dflt = "chart.json" if sig == "chart" else "melody.json"
            name = tail or dflt
            if not re.search(r"\\.[A-Za-z0-9]{1,8}$", name):
                name += ".json"'''
if 'sig == "svg:"' not in s:
    assert KINDS_OLD in s, "kinds anchor"
    s = s.replace(KINDS_OLD, KINDS_NEW, 1)

p.write_text(s, "utf-8")
print("PROTOCOL_W7_PATCHED")
