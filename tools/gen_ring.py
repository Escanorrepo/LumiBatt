# -*- coding: utf-8 -*-
"""托盘图标：极简电量环（不带鼠标/电池造型）。

一个细环 + 按电量走的弧，中间留空；低电为实心点，充电时中间加一个小圆。
用 4 倍超采样再缩到目标尺寸，16px 也不糊。
"""
from __future__ import annotations

import os
import struct

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIZES = (16, 20, 24, 32, 40, 48, 64)
SS = 8                     # 超采样倍数


def ring(size, pct, color, track_alpha=45):
    big = size * SS
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = big * 0.09
    box = [pad, pad, big - pad, big - pad]
    w = max(2, int(big * 0.115))          # 环宽，约 16px 下的 1.4px

    # 底环（淡）
    d.arc(box, 0, 360, fill=(color[0], color[1], color[2], track_alpha), width=w)
    # 电量弧：12 点方向顺时针
    if pct and pct > 0:
        end = -90 + 360.0 * min(100, pct) / 100.0
        d.arc(box, -90, end, fill=color + (255,), width=w)
    return img.resize((size, size), Image.LANCZOS)


def save_ico(path, pct, color):
    imgs = [ring(s, pct, color) for s in SIZES]
    base = imgs[-1]
    base.save(path, format="ICO",
              sizes=[(s, s) for s in SIZES],
              append_images=imgs[:-1])


def main():
    themes = {"light": (0, 0, 0), "dark": (255, 255, 255)}
    total = 0
    for theme, color in themes.items():
        out = os.path.join(ROOT, "icons", theme)
        os.makedirs(out, exist_ok=True)
        for pct in range(0, 101):
            save_ico(os.path.join(out, f"ring_{pct:03d}.ico"), pct, color)
            total += 1
    print(f"生成 {total} 个电量环图标 -> {os.path.join(ROOT, 'icons')}")


if __name__ == "__main__":
    main()
