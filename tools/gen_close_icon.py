# -*- coding: utf-8 -*-
"""构建期工具：用 qtawesome（MIT）把关闭键字形渲染成 PNG，存进 icons/ui/。

为什么要预渲染：qtawesome 光 import 就要 20MB，第一次出图标再涨 26MB，
为一个 15px 的叉常驻 46MB 不划算。这里画一次存盘，运行时只读 PNG，
库本身只在构建时用。

用法：py -3 tools\gen_close_icon.py
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_libs = os.environ.get("LUMIBATT_LIBS")
for _base in (_libs, os.path.join(ROOT, "libs")):
    if _base and os.path.isdir(_base):
        sys.path.insert(0, _base)
        sys.path.insert(0, os.path.join(_base, "PySide6"))

from PySide6.QtCore import QSize, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
import qtawesome as qta  # noqa: E402

OUT_DIR = os.path.join(ROOT, "icons", "ui")
SIZE = 15          # CSS 像素；存 2 倍图，缩放屏上也不糊
VARIANTS = (("close.png", "#1D1D1F"),        # 浅色卡片用深色叉
            ("close_dark.png", "#F2F2F7"))   # 深色卡片用白叉
CANDIDATES = ("msc.close", "mdi6.close")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    app = QApplication.instance() or QApplication([])   # noqa: F841
    for name in CANDIDATES:
        try:
            pm = qta.icon(name, color=VARIANTS[0][1]).pixmap(
                QSize(SIZE * 2, SIZE * 2))
        except Exception as exc:
            print(f"  {name} 不可用：{exc}")
            continue
        if pm.isNull():
            continue
        for fname, color in VARIANTS:
            icon = qta.icon(name, color=color).pixmap(QSize(SIZE * 2, SIZE * 2))
            img = QImage(SIZE * 2, SIZE * 2, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(0, 0, icon)
            p.end()
            path = os.path.join(OUT_DIR, fname)
            img.save(path)
            print(f"已写入 {path}（字形 {name}，颜色 {color}）")
        return 0
    print("没有任何候选字形可用，保持自绘的 Lucide 叉")
    return 1


if __name__ == "__main__":
    sys.exit(main())
