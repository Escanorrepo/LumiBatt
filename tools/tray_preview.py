"""托盘图标候选方案对比图：16px 真实尺寸 + 8 倍放大，深浅两种底。

只生成预览，不动线上图标。跑完看 docs\\tray_variants.png。
"""
from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

GLYPHS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "001", "001", "001"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
}

# 手绘 16x16 像素鼠标（1=实心），比几何圆角更像系统图标
MOUSE_ART = [
    "................",
    "......####......",
    "....########....",
    "...##########...",
    "...####..####...",
    "...####..####...",
    "...##########...",
    "...##########...",
    "...##########...",
    "...##########...",
    "...##########...",
    "....########....",
    ".....######.....",
    "................",
    "................",
    "................",
]


def art_layer(color):
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for y, row in enumerate(MOUSE_ART):
        for x, ch in enumerate(row):
            if ch == "#":
                d.point((x, y), fill=color)
    return img


def digits(img, text, color, top, scale=1):
    d = ImageDraw.Draw(img)
    total = len(text) * 3 * scale + (len(text) - 1) * scale
    x = (16 - total) // 2
    for ch in text:
        rows = GLYPHS.get(ch)
        if rows:
            for ry, row in enumerate(rows):
                for rx, bit in enumerate(row):
                    if bit == "1":
                        px, py = x + rx * scale, top + ry * scale
                        d.rectangle([px, py, px + scale - 1, py + scale - 1],
                                    fill=color)
        x += 4 * scale


def variant(name, color, pct=100):
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if name == "A":            # 鼠标在上 + 数字在下
        img.alpha_composite(art_layer(color))
        digits(img, "100", color, top=11)
    elif name == "B":          # 左鼠标 + 右环形（当前线上版）
        g = art_layer(color).crop((1, 1, 7, 15)).resize((6, 14))
        img.alpha_composite(g, (0, 1))
        box = [8, 3, 15, 15]
        d.ellipse(box, outline=color, width=2)
        d.arc(box, -90, 90, fill=color, width=2)
    elif name == "C":          # 只有环形 + 数字
        box = [1, 1, 14, 14]
        d.ellipse(box, outline=color, width=2)
        digits(img, "100", color, top=6)
    else:                      # 纯鼠标，圆润像素画
        img.alpha_composite(art_layer(color))
    return img


def main():
    names = [("A", "鼠标+数字"), ("B", "鼠标+环形"), ("C", "环形+数字"),
             ("D", "纯鼠标")]
    cell = 130
    sheet = Image.new("RGB", (cell * 4 + 30, 230), (32, 32, 34))
    d = ImageDraw.Draw(sheet)
    for i, (key, label) in enumerate(names):
        icon = variant(key, (255, 255, 255, 255))
        zoom = icon.resize((16 * 6, 16 * 6), Image.NEAREST)
        sheet.paste(zoom, (15 + i * cell, 15), zoom)
        d.text((15 + i * cell, 125), "%s %s" % (key, ["mouse+num","mouse+ring","ring+num","mouse only"][i]),
               fill=(220, 220, 220))
        # 真实尺寸那一格
        sheet.paste(icon, (15 + i * cell + 50, 160), icon)
    out = os.path.join(ROOT, "docs", "tray_variants.png")
    sheet.save(out)
    print("保存:", out)


if __name__ == "__main__":
    main()
