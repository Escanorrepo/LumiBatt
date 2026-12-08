"""构建期图标生成：托盘图标 = 上面设备线条 + 下面电量数字，纯黑/纯白，无虚线。

版式照用户指定：设备在上、数字在下，竖排；线条是实线，不用虚线也不用填充色块。
为以后接键盘留了 kb_* 一套（键盘线条 + 数字），配置里 icon 写 "kb" 就会用它。

用法：python tools\\gen_icons.py
"""
from __future__ import annotations

import io
import os
import struct

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "icons")
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]

# light = 浅色任务栏用纯黑；dark = 深色任务栏用纯白
THEMES = {
    "light": (0, 0, 0, 255),
    "dark": (255, 255, 255, 255),
}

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
    "-": ("100", "000", "111", "000", "001"),
}


def stroke_for(size):
    if size <= 20:
        return 1
    if size <= 32:
        return 2
    if size <= 64:
        return 3
    return max(4, size // 28)


def draw_mouse(d, size, s, color):
    """竖着的鼠标轮廓 + 中间滚轮缝。小尺寸也要把整格 16px 撑满，不然显得小气。"""
    if size <= 24:
        w = size - 1
        h = int(size * 0.50)
        x0 = 0
        y0 = 0
        r = int(h * 0.95)
        d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=r, outline=color,
                            width=s)
        cx = size // 2
        d.line([cx, y0 + 1, cx, y0 + max(2, int(h * 0.42))], fill=color, width=s)
        return
    w = int(size * 0.66)
    h = int(size * 0.44)
    x0 = (size - w) // 2
    y0 = max(1, int(size * 0.04))
    r = int(h * 0.9)
    d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=r, outline=color,
                        width=s)
    cx = size // 2
    d.line([cx, y0 + s, cx, y0 + int(h * 0.45)], fill=color, width=s)


def draw_kb(d, size, s, color):
    """键盘轮廓 + 中间几条键位线，实线。"""
    w = int(size * 0.86)
    h = int(size * 0.40)
    x0 = (size - w) // 2
    y0 = max(1, int(size * 0.05))
    d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=max(2, s * 2),
                        outline=color, width=s)
    inner_y = y0 + h // 2
    for i in range(1, 3):
        y = y0 + h * i // 3
        d.line([x0 + s * 2, y, x0 + w - s * 2, y], fill=color, width=max(1, s // 2))
    d.line([x0 + w // 3, inner_y + h // 4, x0 + w * 2 // 3,
            inner_y + h // 4], fill=color, width=max(1, s // 2))


def draw_number(d, size, text, color, top):
    """3x5 像素字，按可用空间自动选放大倍数。"""
    avail_w = size - 2
    avail_h = size - top - 1
    g = 3
    while g > 1:
        if len(text) * 3 * g + (len(text) - 1) * g <= avail_w and 5 * g <= avail_h:
            break
        g -= 1
    total_w = len(text) * 3 * g + (len(text) - 1) * g
    x = (size - total_w) // 2
    y = top
    for ch in text:
        rows = GLYPHS.get(ch)
        if rows:
            for ry, row in enumerate(rows):
                for rx, bit in enumerate(row):
                    if bit == "1":
                        px, py = x + rx * g, y + ry * g
                        d.rectangle([px, py, px + g - 1, py + g - 1], fill=color)
        x += 4 * g


def draw_icon(size, pct, color, shape):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = stroke_for(size)

    if size <= 20:
        # 16px：左设备图形 + 右环形电量（这个尺寸塞不下数字，数字在悬停提示里）
        glyph_w = max(6, int(size * 0.44))
        if shape == "kb":
            d.rounded_rectangle([0, 3, glyph_w - 1, size - 4],
                                radius=1, outline=color, width=1)
            d.line([1, size // 2, glyph_w - 2, size // 2], fill=color, width=1)
        else:
            d.rounded_rectangle([0, 0, glyph_w - 1, size - 2],
                                radius=max(3, glyph_w // 2), outline=color,
                                width=1)
            d.line([glyph_w // 2, 0, glyph_w // 2, max(3, size // 3)],
                   fill=color, width=1)
        r = int(size * 0.30)
        cx = size - r - 1
        cy = size // 2
        box = [cx - r, cy - r, cx + r, cy + r]
        d.ellipse(box, outline=color, width=2)
        if pct:
            end = -90 + 360.0 * min(100, pct) / 100.0
            if pct < 100:
                d.arc(box, -90, end, fill=color, width=2)
            else:
                d.ellipse([box[0] + 1, box[1] + 1, box[2] - 1, box[3] - 1],
                          outline=color, width=2)
        return img

    # 大尺寸：设备在上、数字在下（悬停提示/其他场景用）
    (draw_kb if shape == "kb" else draw_mouse)(d, size, s, color)
    label = "--" if pct is None else ("100" if pct >= 100 else str(pct))
    draw_number(d, size, label, color, top=int(size * 0.57))
    return img


def write_ico(path, images):
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    entries = b""
    blobs = b""
    offset = 6 + 16 * count
    for size, img in images:
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        blob = buf.getvalue()
        entries += struct.pack("<BBBBHHII",
                               0 if size >= 256 else size,
                               0 if size >= 256 else size,
                               0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
        blobs += blob
    with open(path, "wb") as fp:
        fp.write(header + entries + blobs)


def main():
    for theme, color in THEMES.items():
        out_dir = os.path.join(OUT, theme)
        os.makedirs(out_dir, exist_ok=True)
        for shape in ("mouse", "kb"):
            for pct in range(0, 101):
                imgs = [(s, draw_icon(s, pct, color, shape)) for s in SIZES]
                write_ico(os.path.join(out_dir, f"{shape}_{pct:03d}.ico"), imgs)
            imgs = [(s, draw_icon(s, None, color, shape)) for s in SIZES]
            write_ico(os.path.join(out_dir, f"{shape}_unknown.ico"), imgs)
    print(f"已生成 2 色 x 2 形状 x 102 个图标 -> {OUT}")


if __name__ == "__main__":
    main()
