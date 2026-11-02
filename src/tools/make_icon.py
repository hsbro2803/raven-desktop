# -*- coding: utf-8 -*-
"""Генерация иконки Raven: оранжевый гексагон (рамка + ядро) на тёмном скруглённом квадрате."""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

SRC = Path(r"L:\проекты\Raven\Raven Desktop\src")
SIZE = 512


def hex_points(cx, cy, r):
    return [(cx + r * math.cos(math.radians(60 * i - 90)),
             cy + r * math.sin(math.radians(60 * i - 90))) for i in range(6)]


def draw(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 512.0
    d.rounded_rectangle([10 * s, 10 * s, 502 * s, 502 * s], radius=110 * s,
                        fill=(13, 16, 20, 255))
    pts = [(x * s, y * s) for x, y in hex_points(256, 256, 190)]
    d.line(pts + [pts[0]], fill=(255, 122, 28, 255), width=int(26 * s), joint="curve")
    core = [(x * s, y * s) for x, y in hex_points(256, 256, 108)]
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(glow).polygon(core, fill=(255, 122, 28, 90))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(18 * s)))
    d.polygon(core, fill=(255, 122, 28, 255))
    return img


big = draw(SIZE)
big.save(SRC / "assets" / "icon.png")
big.save(SRC / "ui" / "logo.png")
big.resize((128, 128), Image.LANCZOS).save(
    SRC / "ui" / "favicon.ico",
    sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
)
print("ICON_OK")
