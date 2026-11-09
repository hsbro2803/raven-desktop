# -*- coding: utf-8 -*-
"""Искать строку в UI-файлах: прямо и в виде \\uXXXX-эскейпов."""
import pathlib
import sys

needle = sys.argv[1]
esc = "".join("\\u%04x" % ord(c) for c in needle)
for p in pathlib.Path("src/ui").rglob("*"):
    if p.is_file():
        t = p.read_text("utf-8", errors="ignore")
        if needle in t or esc in t:
            print("НАЙДЕНО:", p)
print("обход закончен; esc =", esc)
