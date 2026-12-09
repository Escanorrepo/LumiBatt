# -*- coding: utf-8 -*-
"""Qt 版界面：托盘 + 弹窗。界面全部交给 Qt 画（抗锯齿圆角/阴影/动画），
设备读数和配置仍走 app.core 里那套逻辑。
"""
from __future__ import annotations

import ctypes
import math
import os
import sys
import threading
import time
import weakref

if getattr(sys, "frozen", False):
    # PyInstaller onedir：__file__ 在 _internal/app/qt/ui.py，往上三层是
    # _internal，不是 exe 所在目录；图标/模型实际在 exe 旁边。
    _ROOT_UI = os.path.dirname(os.path.abspath(sys.executable))
else:
    _ROOT_UI = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
# PySide6 可能装在项目 libs、LUMIBATT_LIBS 或系统 site-packages 任一处
_bases = []
_env_libs = os.environ.get("LUMIBATT_LIBS")
if _env_libs:
    _bases.append(_env_libs)
_bases.append(os.path.join(_ROOT_UI, "libs"))
for _base in _bases:
    if not os.path.isdir(_base):
        continue
    for _sub in (os.path.join(_base, "PySide6"), _base):
        if os.path.isdir(_sub) and _sub not in sys.path:
            sys.path.insert(0, _sub)

from PySide6.QtCore import (QEasingCurve, QByteArray, QEvent, QPoint,  # noqa: E402
                            QPointF, QPropertyAnimation, Property, QRectF, QSize,
                            Qt, QTimer, QVariantAnimation, QThread, Signal)
from PySide6.QtGui import (QColor, QConicalGradient, QCursor, QFont,  # noqa: E402
                           QFontMetrics, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QPixmap, QPolygonF)
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame,  # noqa: E402
                               QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget, QDialog, QCheckBox,
                               QProgressBar, QTextBrowser)

from app.core import diag  # noqa: E402
from app.core import updater  # noqa: E402
from app.core.i18n import T, Tf, device_label  # noqa: E402

# 关闭键的字形来自第三方图标库 qtawesome（MIT），但库本身只在构建期用：
# tools/gen_close_icon.py 把字形渲染成 icons/ui/close.png，运行时只读这张图。
# 原因是实测光 import 库就 +20MB、再画一次 +26MB，为一个 15px 的叉不值。
_UI_ICON_DIR = os.path.join(_ROOT_UI, "icons", "ui")

INK = "#1D1D1F"
INK2 = "#8E8E93"
TRACK = "#E5E5EA"
SEG = "#F2F2F7"
CARD = "#FFFFFF"
GREEN = "#34C759"
YELLOW = "#FF9F0A"
RED = "#FF3B30"
HOVER = "#ECECF2"        # 设置行悬停底
ARROW = "#C7C7CC"        # 右箭头、翻页圆点、滚动条
FOCUS = "#0A84FF"        # 键盘焦点环
DARK = False             # 当前是不是深色（App 换主题时会重建面板，见 set_theme）

# ---------------------------------------------------------------- 动效参数
# 照 Windows 官方 Motion 规范（learn.microsoft.com/windows/apps/design/motion）：
#   标准时长 250ms、快速 167ms、最小淡入淡出 83ms；
#   进场/退场 cubic-bezier(0,0,0,1)，元素间位移 cubic-bezier(0.55,0.55,0,1)。
# 以前这里用了 OutBack 过冲（胶囊/圆点/翻页会“荡”一下），那是 iOS 的手感，
# 和 WinUI 不是一套语言，统一改成上面的曲线。
MS_FAST, MS_NORMAL, MS_SLOW, MS_FADE = 167, 250, 333, 83


def _curve(kind="enter"):
    """WinUI 的三条标准缓动，直接用 Qt 的贝塞尔样条实现。"""
    c = QEasingCurve(QEasingCurve.BezierSpline)
    if kind == "point":        # cubic-bezier(0.55,0.55,0,1)：元素从 A 挪到 B
        c.addCubicBezierSegment(QPointF(0.55, 0.55), QPointF(0.0, 1.0),
                                QPointF(1.0, 1.0))
    elif kind == "linear":     # 纯透明度变化
        return QEasingCurve(QEasingCurve.Linear)
    else:                      # enter / exit：cubic-bezier(0,0,0,1)
        c.addCubicBezierSegment(QPointF(0.0, 0.0), QPointF(0.0, 1.0),
                                QPointF(1.0, 1.0))
    return c


def set_theme(dark):
    """切换浅/深配色。

    做法参照 Qt 官方建议（Don't use QApplication::setStyleSheet at runtime；
    改颜色 token，再对已建的控件重新套一次样式 + unpolish/polish + update）：
    画笔类控件每帧读这边的全局色，改完 update 就变；样式表类控件由
    apply_theme() 统一重贴模板。全程不重建控件。
    """
    global INK, INK2, TRACK, SEG, CARD, HOVER, ARROW, DARK
    DARK = bool(dark)
    if DARK:
        INK, INK2 = "#F2F2F7", "#98989D"
        TRACK, SEG, CARD = "#3A3A3C", "#2C2C2E", "#1C1C1E"
        HOVER, ARROW = "#3A3A3C", "#5A5A60"
    else:
        INK, INK2 = "#1D1D1F", "#8E8E93"
        TRACK, SEG, CARD = "#E5E5EA", "#F2F2F7", "#FFFFFF"
        HOVER, ARROW = "#ECECF2", "#C7C7CC"
    apply_theme()


# 样式表模板登记表：控件 -> 含 {TOKEN} 占位符的 QSS。
# 只记弱引用，控件销毁了自己掉出去，不会因为换主题攒一堆僵尸。
_THEMED = []


def palette():
    return {"INK": INK, "INK2": INK2, "TRACK": TRACK, "SEG": SEG,
            "CARD": CARD, "HOVER": HOVER, "ARROW": ARROW, "FOCUS": FOCUS,
            "GLASS_R": GLASS_R, "GREEN": GREEN, "YELLOW": YELLOW, "RED": RED}


def themed(widget, tpl):
    """给控件贴一条随主题走的样式表；换主题时由 apply_theme 重贴。

    同一个控件重复调用只更新模板，不会在登记表里堆一串重复项。
    """
    widget._qss_tpl = tpl
    if not getattr(widget, "_qss_reg", False):
        widget._qss_reg = True
        _THEMED.append(weakref.ref(widget))
    widget.setStyleSheet(tpl.format(**palette()))
    return widget


def apply_theme():
    """把所有登记过的样式表按当前 token 重贴一遍，并让控件重画。"""
    alive = []
    for ref in _THEMED:
        w = ref()
        if w is None:
            continue
        alive.append(ref)
        tpl = getattr(w, "_qss_tpl", None)
        if tpl is None:
            continue
        w.setStyleSheet(tpl.format(**palette()))
        w.style().unpolish(w)       # 让 Qt 丢掉旧的样式缓存再算一遍
        w.style().polish(w)
        w.update()
    _THEMED[:] = alive
    # 画笔类控件（卡片、圆点、开关、进度条）不吃样式表，靠全局色重画
    for w in QApplication.topLevelWidgets():
        w.update()
        for c in w.findChildren(QWidget):
            c.update()
W, H = 360, 240      # 360 宽：设置行的数字框放大后，标题和说明也能整句放下
TILE_H = 118          # 设备大卡高度，给 62px 的电量圆环留足
PODS_H = 138          # 耳机大卡：环下要放大百分比，比普通卡高一截
PIPS_H = 22           # 翻页圆点那一行的高度
PAGE_GAP = 8          # 左右两张设备卡之间的间隙
PIPS_EXTRA = PIPS_H + 10   # 出现圆点时窗口要多出来的高度
SET_VIEW_H = 208      # 设置列表可视高度：首页四个入口一屏放完（46×4 + 8×3）
SET_ROW = 54          # 一行 + 行距，滚轮按这个整数倍走，停在行边界上
SET_H = 326           # 设置页窗口高：四行菜单 + 标题 + 边距，不再有滚动条
HIST_H = 326          # 历史页窗口高：标题 + 范围页签 + 曲线 + 统计；和设置页同高
GLASS_R = 18          # 现在是白卡自己的圆角，窗口和卡片一样大


def level_color(pct, charging=False):
    """绿 / 黄 / 红三档，一眼看出“还够 / 该准备充 / 该充了”。

    45% 和 20% 两条线：低于 20% 是红，20–45 是琥珀黄，其余绿。
    分档只看电量本身；充电状态由“充电中”那行绿字表示，不覆盖分档——
    12% 插着线也该提醒你还很低。
    """
    if pct is None:
        return INK
    if pct <= 20:
        return RED
    if pct <= 45:
        return YELLOW
    return GREEN


# 图标全部取自开源图标集（Lucide / Tabler，MIT/ISC），24×24 视框，描边可调
SVG_TMPL = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="{c}" stroke-width="{w}" stroke-linecap="round" '
    'stroke-linejoin="round">{body}</svg>'
)
SVG_BODY = {
    "mouse": ('<rect x="5" y="2" width="14" height="20" rx="7"/>'
              '<path d="M12 6v4"/>'),
    "kb": ('<rect x="2" y="4" width="20" height="16" rx="2"/>'
           '<path d="M6 8h.01M10 8h.01M14 8h.01M18 8h.01M8 12h.01M12 12h.01'
           'M16 12h.01M7 16h10"/>'),
    "hs": ('<path d="M3 14h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2'
           'v-5a9 9 0 0 1 18 0v5a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1'
           '2-2h3"/>'),
    # 手柄：Lucide 的 gamepad-2，带握把的轮廓，和 mouse/kb/hs 同一套线宽
    "pad": ('<line x1="6" x2="10" y1="11" y2="11"/>'
            '<line x1="8" x2="8" y1="9" y2="13"/>'
            '<line x1="15" x2="15.01" y1="12" y2="12"/>'
            '<line x1="18" x2="18.01" y1="10" y2="10"/>'
            '<path d="M17.32 5H6.68a4 4 0 0 0-3.978 3.59c-.006.052-.01.101'
            '-.017.152C2.604 9.416 2 14.456 2 16a3 3 0 0 0 3 3c1 0 1.5-.5 '
            '2-1l1.414-1.414A2 2 0 0 1 9.828 16h4.344a2 2 0 0 1 1.414.586'
            'L17 18c.5.5 1 1 2 1a3 3 0 0 0 3-3c0-1.545-.604-6.584-.685'
            '-7.258-.007-.05-.011-.1-.017-.151A4 4 0 0 0 17.32 5z"/>'),
    # Tabler 的 settings（齿轮）：齿少而大，16px 下不会糊成一团
    # 比 Lucide 那版 12 齿的细齿好认，这是它被 WinUI/Fluent 系项目常用的原因
    "gear": ('<path d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 '
             '0 0 2.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 0 0 '
             '1.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 0 0-1.066 '
             '2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 0 0-2.572 '
             '1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 0 0-2.573-1.066'
             'c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 0 0-1.065-2.572c'
             '-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 0 0 1.066-2.573c'
             '-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"/>'
             '<circle cx="12" cy="12" r="3"/>'),
    # 提醒气泡用：低电电池 / 充满闪电 / 接入插头 / 断开拔掉
    "battery-low": ('<rect x="2" y="7" width="16" height="10" rx="2"/>'
                    '<line x1="22" x2="22" y1="11" y2="13"/>'
                    '<line x1="6" x2="6" y1="11" y2="13"/>'),
    "bolt": ('<path d="M13 2 4.09 12.69a1 1 0 0 0 .77 1.64H11l-1 7.67'
             ' 8.91-10.69a1 1 0 0 0-.77-1.64H13z"/>'),
    "plug": ('<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/>'
             '<path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/>'),
    "moon": '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    "sun": ('<circle cx="12" cy="12" r="4"/>'
            '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41'
            'M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>'),
    "unplug": ('<path d="m19 5 3-3"/><path d="m2 22 3-3"/>'
               '<path d="M6.3 20.3a2.4 2.4 0 0 0 3.4 0L12 18l-6-6-2.3 2.3a2.4 '
               '2.4 0 0 0 0 3.4Z"/><path d="M7.5 13.5 10 11"/>'
               '<path d="M10.5 16.5 13 14"/><path d="m12 6 6 6 2.3-2.3a2.4 2.4 '
               '0 0 0 0-3.4l-2.6-2.6a2.4 2.4 0 0 0-3.4 0Z"/>'),
    "close": '<path d="M18 6 6 18M6 6l12 12"/>',
    "left": '<path d="m15 18-6-6 6-6"/>',
    "right": '<path d="m9 18 6-6-6-6"/>',
    "plus": '<path d="M12 6v12M6 12h12"/>',
    "minus": '<path d="M6 12h12"/>',
}


class Glyph(QWidget):
    """设备图标：直接渲染 Lucide 的 SVG，抗锯齿、线宽统一，不像手搓的呆板。"""

    def __init__(self, kind="mouse", color=INK, size=44, parent=None,
                 stroke=2.0):
        super().__init__(parent)
        self.kind, self.color, self.stroke = kind, color, stroke
        self.setFixedSize(size, size)
        self._renderer = None
        self._build()

    def _build(self):
        body = SVG_BODY.get(self.kind, SVG_BODY["mouse"])
        svg = SVG_TMPL.format(c=self.color, w=self.stroke,
                              body=body).encode("utf-8")
        self._renderer = QSvgRenderer(QByteArray(svg))
        self.update()

    def set_kind(self, kind):
        if kind != self.kind:
            self.kind = kind
            self._build()

    def set_color(self, color):
        if color != self.color:
            self.color = color
            self._build()

    def paintEvent(self, _ev):
        if not self._renderer or not self._renderer.isValid():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # 24 视框缩到控件大小，留一点内边距让线条不贴边
        pad = self.width() * 0.06
        box = QRectF(pad, pad, self.width() - pad * 2,
                     self.height() - pad * 2)
        self._renderer.render(p, box)


class Bar(QWidget):
    def __init__(self, pct=None, color=INK, parent=None):
        super().__init__(parent)
        self.pct, self.color = pct, color
        self.setFixedHeight(6)

    def set_value(self, pct, color):
        self.pct, self.color = pct, color
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.height() / 2.0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(TRACK))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), r, r)
        if self.pct:
            p.setBrush(QColor(self.color))
            p.drawRoundedRect(
                QRectF(0, 0, max(self.height(),
                                 self.width() * self.pct / 100.0),
                       self.height()), r, r)


class Seg(QFrame):
    """分段控件：底槽 + 一枚会滑动的白胶囊。

    参考开源里做得最顺的那种“弹性 tab 指示器”（Radix Tabs 的共享指示器、
    Framer Motion 的 layoutId）：胶囊不是跳过去，而是 260ms 滑过去，
    途中被拉长一点（sin 曲线，走到一半最宽、到头复原），像被手指拽着走。
    文字颜色同时按距离插值，选中项在临近时才变黑变粗。
    """

    def __init__(self, names, on_change=None, parent=None):
        super().__init__(parent)
        self.names = tuple(T(n) for n in names)
        self.idx = 0
        self.on_change = on_change
        self.setFixedHeight(30)
        self.setCursor(Qt.PointingHandCursor)
        self._p = 0.0
        self.anim = QPropertyAnimation(self, b"p", self)
        # WinUI 分段控件是 250ms、point-to-point 曲线，不过冲；
        # 早先用 OutBack 荡一下是 iOS 的手感，跟这套界面语言不一致
        self.anim.setDuration(MS_NORMAL)
        self.anim.setEasingCurve(_curve("point"))

    def get_p(self):
        return self._p

    def set_p(self, v):
        self._p = float(v)
        self.update()

    p = Property(float, get_p, set_p)

    def set_names(self, names):
        """换语言时就地换页签文字，不重建控件、不打断动画。"""
        self.names = tuple(T(n) for n in names)
        self.idx = max(0, min(len(self.names) - 1, self.idx))
        self.update()

    def set_index(self, i, animate=False):
        i = max(0, min(len(self.names) - 1, i))
        self.idx = i
        self.anim.stop()
        if not animate:
            self._p = float(i)
            self.update()
            return
        self.anim.setStartValue(self._p)
        self.anim.setEndValue(float(i))
        self.anim.start()

    def mousePressEvent(self, ev):
        part = self.width() / len(self.names)
        i = int(ev.position().x() // part)
        if i != self.idx:
            self.idx = i
            self.set_index(i, animate=True)
            if self.on_change:
                self.on_change(i)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(SEG))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 9, 9)

        n = len(self.names)
        part = self.width() / n
        frac = self._p - math.floor(self._p)
        # 走路途中拉长：一半路程时最宽 22%，两头回复原宽。
        # 22% 是配着过冲调的——拉得再狠就像弹簧玩具，显得轻浮
        stretch = 0.22 * math.sin(math.pi * frac) if 0 < frac < 1 else 0.0
        w = part * (1 + stretch) - 4
        w = min(w, self.width() - 4)
        x = (self._p + 0.5) * part - w / 2
        x = max(2.0, min(x, self.width() - w - 2))
        p.setBrush(QColor(CARD))
        p.drawRoundedRect(QRectF(x, 2, w, self.height() - 4), 7, 7)

        for i, name in enumerate(self.names):
            near = max(0.0, 1.0 - abs(i - self._p))
            f = QFont()
            f.setPixelSize(12)
            f.setWeight(QFont.DemiBold if near > 0.55 else QFont.Medium)
            p.setFont(f)
            grey, ink = QColor(INK2), QColor(INK)
            p.setPen(QColor(int(grey.red() + (ink.red() - grey.red()) * near),
                            int(grey.green() + (ink.green() - grey.green())
                                * near),
                            int(grey.blue() + (ink.blue() - grey.blue())
                                * near)))
            p.drawText(QRectF(i * part, 0, part, self.height()),
                       Qt.AlignCenter, name)


class MoreDot(QWidget):
    """卡片右上角的 ⋯：悬停时才浮出来，点一下出设备菜单（隐藏/移除）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self._hot = False
        self.click_cb = None

    def enterEvent(self, _ev):
        self._hot = True
        self.update()

    def leaveEvent(self, _ev):
        self._hot = False
        self.update()

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.rect().contains(
                ev.position().toPoint()) and self.click_cb:
            self.click_cb(self.mapToGlobal(self.rect().bottomRight()))
            return
        super().mouseReleaseEvent(ev)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if self._hot:
            p.setBrush(QColor(0, 0, 0, 18))
            p.drawEllipse(self.rect().adjusted(0, 0, -1, -1))
        p.setBrush(QColor(INK2))
        cy, r = self.height() / 2.0, 1.4
        for dx in (-5, 0, 5):
            p.drawEllipse(QRectF(self.width() / 2.0 + dx - r, cy - r, r * 2, r * 2))


class Tile(QFrame):
    """一张设备卡：左图标、中名字状态、右大电量 + 细进度条。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(TILE_H)
        themed(self, "Tile{{background:{SEG};border-radius:18px;}}")
        self.dev_id = None
        self.order_key = None
        self.kind = None
        self.menu_cb = None
        self._pods_mode = False
        self._sub_text = ""
        self._charging = False
        self._full = False
        self.more = MoreDot(self)
        self.more.click_cb = self._open_menu
        self.more.hide()

        # 就地改名：双击卡片，名字原地变成输入框（不再弹独立小窗）。
        # 交互照 Windows 资源管理器 / macOS Finder 的惯例：
        # 进入即全选，回车或点别处保存，Esc 放弃。
        self.rename_cb = None        # (dev_id, text) → App 写配置
        self.on_edit_end = None      # 编辑结束回调（Popup 用来把 NOACTIVATE 挂回去）
        self._editing = False
        self._rename_old = ""
        self.edit = QLineEdit(self)
        self.edit.setMaxLength(20)
        self.edit.hide()
        self.edit.installEventFilter(self)
        self.edit.editingFinished.connect(self._commit_rename)
        self.edit.textChanged.connect(self._fit_edit)
        themed(self.edit, "QLineEdit{{background:{CARD};border:1px solid {FOCUS};"
                          "border-radius:6px;padding:0 4px;color:{INK};"
                          "font-size:15px;font-weight:600;}}")

        self.body = QWidget(self)
        lay = QHBoxLayout(self.body)
        lay.setContentsMargins(16, 18, 22, 18)   # 右侧多留 6px，数字不贴边
        lay.setSpacing(14)

        self.chip = QFrame()
        self.chip.setFixedSize(68, 68)
        themed(self.chip, "QFrame{{background:{CARD};border-radius:18px;}}")
        cl = QVBoxLayout(self.chip)
        cl.setContentsMargins(12, 12, 12, 12)
        self.glyph = Glyph("mouse", INK, 44)
        cl.addWidget(self.glyph)

        mid = QVBoxLayout()
        mid.setSpacing(1)
        self.name = QLabel("—")
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        themed(self.name, "color:{INK};font-size:15px;font-weight:600;")
        self.model = QLabel("")
        self.model.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        themed(self.model, "color:{INK2};font-size:10px;font-weight:500;")
        self.sub = QLabel("")
        self.sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        themed(self.sub, "color:{INK2};font-size:11px;")
        mid.addWidget(self.name)
        mid.addWidget(self.model)
        mid.addWidget(self.sub)
        mid.addStretch()

        # 右侧整块（数值 / 说明 / 进度条）包一层：整块垂直居中，
        # 也省得隐藏进度条时中间空出一大截
        self.right = QFrame()
        right = QVBoxLayout(self.right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(4)
        self.val = QLabel("--")
        self.val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._set_val("--", INK)
        self.bar = Bar()
        self.note = QLabel("")
        self.note.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        themed(self.note, "color:{INK2};font-size:10px;")
        self.note.hide()
        right.addWidget(self.val)
        # 有电量就走圆环（环内百分比、环下剩余时间），没有才退回上面那行文字
        self.ring = Ring(self.right)
        self.ring.hide()
        right.addWidget(self.ring, 0, Qt.AlignRight)
        right.addWidget(self.note)
        right.addWidget(self.bar)
        self.est = QLabel("")
        self.est.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        themed(self.est, "color:{INK2};font-size:9px;")
        self.est.hide()
        right.addWidget(self.est)

        lay.addWidget(self.chip)
        lay.addLayout(mid, 1)
        lay.addWidget(self.right, 0, Qt.AlignRight | Qt.AlignVCenter)

        # A2 视图：名字在左上、三个环居中、环下大百分比（AirPods 那类耳机专供）。
        # 和上面那张“图标 + 名字 + 右侧数字”的普通卡互斥，切的时候整块换。
        self.pods_view = QWidget(self)
        pv = QVBoxLayout(self.pods_view)
        pv.setContentsMargins(18, 14, 18, 10)
        pv.setSpacing(2)
        self.p_name = QLabel("—")
        self.p_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        themed(self.p_name, "color:{INK};font-size:15px;font-weight:600;")
        self.p_sub = QLabel("")
        self.p_sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        themed(self.p_sub, "color:{INK2};font-size:10px;")
        pv.addWidget(self.p_name)
        pv.addWidget(self.p_sub)
        pv.addStretch()
        self.pods = PodsRow(self.pods_view)
        pv.addWidget(self.pods, 0, Qt.AlignHCenter)
        pv.addStretch()
        self.pods_view.hide()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.body)
        outer.addWidget(self.pods_view)

    def _set_val(self, text, ink, size=None):
        """三位数（100%）放不进 38px，按位数收字号，并按字宽锁最小宽度防裁切。"""
        if size is None:
            size = 38 if len(text) <= 3 else 33
        font = self.val.font()
        font.setPixelSize(size)
        font.setWeight(QFont.DemiBold)
        self.val.setFont(font)
        self.val.setStyleSheet(f"color:{ink};")
        self.val.setText(text)
        self.val.setMinimumWidth(
            QFontMetrics(font).horizontalAdvance(text) + 2)

    def set_pods(self, data):
        """耳机卡切到三维电量（左耳 / 右耳 / 盒子）。

        update_row 先把普通卡摆好；这里在有三维数据时整张卡换成 A2 版
        （名字在上、三个环居中、环下百分比），没有就退回普通卡。
        """
        self.pods.set_data(data)
        self.body.setVisible(not data)
        self.pods_view.setVisible(bool(data))
        self.setFixedHeight(PODS_H if data else TILE_H)
        self._pods_mode = bool(data)
        if data:
            self._fill_pods_head()

    def _fill_pods_head(self):
        """A2 卡顶部的名字 / 型号 · 状态，放不下就省略。"""
        avail = max(40, self.width() - 36)
        f = QFont()
        f.setPixelSize(15)
        f.setWeight(QFont.DemiBold)
        self.p_name.setFont(f)
        self.p_name.setStyleSheet(
            f"color:{INK};font-size:15px;font-weight:600;")
        self.p_name.setText(QFontMetrics(f).elidedText(
            self._raw_name or "", Qt.ElideRight, avail))
        small = " · ".join(x for x in (self._raw_model,
                                       self._sub_text) if x)
        f2 = QFont()
        f2.setPixelSize(10)
        f2.setWeight(QFont.Medium)
        self.p_sub.setFont(f2)
        # 和普通卡同一条规则：正在充电时这行变绿
        self.p_sub.setStyleSheet(
            f"color:{GREEN if self._charging else INK2};font-size:10px;")
        self.p_sub.setText(QFontMetrics(f2).elidedText(
            small, Qt.ElideRight, avail))

    def update_row(self, label, model, pct, online, charging, kind,
                   transport=None, age=0, estimate="", dev_id=None,
                   stub=False, sleeping=False, full=False, last_pct=None,
                   unresponsive=False, order_key=None):
        ink = INK if (online or stub or sleeping) else INK2
        # 休眠时保留本来该有的颜色（由圆环自己压半透明），灰成一片反而看不出电量
        color = level_color(pct, charging) if (online or sleeping) else INK2
        self._full = bool(online and full)
        self._charging = bool(online and charging and not self._full)
        # 空态用一张虚线框的卡，和真设备区分开：真设备是灰底实心
        themed(self,
               "Tile{{background:{CARD};border:1px dashed {TRACK};"
               "border-radius:18px;}}"
               if stub else "Tile{{background:{SEG};border-radius:18px;}}")
        self.dev_id = dev_id
        self.order_key = order_key or dev_id
        self.kind = kind
        self.more.setVisible(bool(self.order_key) and not stub)
        self._raw_name = label
        self._raw_model = model or ""
        self._ink = ink
        self._set_name(label, ink)
        self._set_model(self._raw_model)
        sub = T("等待接入") if stub else (
            T("未响应") if unresponsive else (
                T("休眠中") if sleeping else (
                    T("已充满") if self._full else (
                        T("充电中") if (online and charging) else (
                            T("已连接") if online else (
                                T("已断开 · 上次读数") if pct is not None else T("未接入")))))))
        # 数值是“沿用上次”的时候要标出来，别让人把旧值当实时；
        # 断开时就别再说“上次读数”四个字了，直接给时间，省得挤到数字上
        if unresponsive and pct is not None and age >= 60:
            mins = int(age // 60)
            tail = (Tf("{n} 分钟前", n=mins) if mins < 60
                    else Tf("{n} 小时前", n=mins // 60))
            sub = Tf("未响应 · 上次 {ago}", ago=tail)
        elif age >= 60 and pct is not None and (sleeping or not online):
            mins = int(age // 60)
            tail = (Tf("{n} 分钟前", n=mins) if mins < 60
                    else Tf("{n} 小时前", n=mins // 60))
            if sleeping:
                sub = Tf("休眠中 · 上次 {ago}", ago=tail)
            elif not online:
                sub = Tf("已断开 · {ago}", ago=tail)
            else:
                sub = f"{sub} · {tail}"
        f = self.sub.font()
        f.setPixelSize(11)
        self.sub.setFont(f)
        self.sub.setText(QFontMetrics(f).elidedText(
            sub, Qt.ElideRight, max(30, self.name.width() - 2)))
        self.sub.setToolTip(sub)
        self._sub_text = sub
        self.sub.setStyleSheet(
            f"color:{'%s' % GREEN if (online and (charging or self._full)) else INK2};"
            "font-size:11px;")
        if stub:
            self._set_val("--", INK2)
            self.val.show()
            self.ring.hide()
            self.note.hide()
            self.bar.hide()
            self.est.hide()
        # 没有电量通道的设备（纯 HID 键盘）：右边写“怎么连的”，不摆假数字
        elif online and charging and pct is None:
            # 协议在充电时不给可信百分比（或插线瞬间跳升被扣住）：
            # 只报状态，不拿旧值/假满电冒充当前电量。
            self._set_val("--", ink)
            self.val.show()
            self.ring.hide()
            if last_pct is not None:
                self.note.setText(Tf("上次可信 {pct}%", pct=last_pct))
            else:
                self.note.setText(T("电量待稳定"))
            self.note.show()
            self.bar.hide()
            self.est.hide()
        elif online and pct is None and transport:
            self._set_val(T(transport), ink, 24)
            self.val.show()
            self.ring.hide()
            self.note.setText(T("无电量上报"))
            self.note.show()
            self.bar.hide()
            self.est.hide()
        elif pct is None:
            # 这台压根没读数（刚接入 / 未接入）：别硬画个空环，还它大破折号
            self._set_val("--", ink)
            self.val.show()
            self.ring.hide()
            self.note.hide()
            self.bar.hide()
            self.est.hide()
        else:
            # 有电量：右边换成圆环，环内百分比、环下剩余时间；大数字和横条退场
            self.val.hide()
            self.bar.set_value(pct, color)
            self.bar.hide()
            self.note.hide()
            self.est.hide()
            self.ring.set_state(
                pct, self._charging,
                estimate if (online and not sleeping) else "",
                color, dim=sleeping)
            self.ring.show()
        self.glyph.set_kind(kind)
        self.glyph.set_color(ink)

    def wants_anim(self):
        """这张卡上有没有需要动的环（充电扫光）。"""
        if self.ring.isVisible() and self.ring.charging:
            return True
        return bool(self.pods_view.isVisible() and self.pods.any_charging())

    def step_anim(self, step=0.045):
        """推进一帧：只重画环，不碰布局。没东西可动返回 False。"""
        moved = False
        if self.ring.isVisible() and self.ring.charging:
            self.ring.phase = (self.ring.phase + step) % 1.0
            self.ring.update()
            moved = True
        if self.pods_view.isVisible() and self.pods.any_charging():
            self.pods.phase = (self.pods.phase + step) % 1.0
            self.pods.update()
            moved = True
        return moved

    def _set_name(self, label, ink):
        """名字固定 15px，放不下就打省略号。

        可用宽度按整卡扣掉固定件算：左边距 16、图标 68、两处间距 28、
        右侧那一块的宽（三维电量时是三个环，比大数字宽一倍）。单独读
        self.name.width() 会拿到布局还没算完的旧值，名字就被切早了。
        """
        rw = self.right.sizeHint().width()
        if self.right.width() > 0:
            rw = max(rw, self.right.width())
        avail = max(26, self.width() - 16 - 68 - 28 - rw - 4)
        if self.name.width() > 8:
            avail = min(avail, self.name.width())
        f = QFont()
        f.setPixelSize(15)
        f.setWeight(QFont.DemiBold)
        self.name.setFont(f)
        self.name.setStyleSheet(f"color:{ink};font-size:15px;font-weight:600;")
        self.name.setText(QFontMetrics(f).elidedText(
            device_label(label), Qt.ElideRight, avail))

    def _set_model(self, text):
        """型号行：比名字小一号（10px），放不下同样打省略号。"""
        rw = self.right.sizeHint().width()
        if self.right.width() > 0:
            rw = max(rw, self.right.width())
        avail = max(20, self.width() - 16 - 68 - 28 - rw - 4)
        f = QFont()
        f.setPixelSize(10)
        f.setWeight(QFont.Medium)
        self.model.setFont(f)
        self.model.setVisible(bool(text))
        self.model.setText(QFontMetrics(f).elidedText(
            text, Qt.ElideRight, avail))

    def _open_menu(self, global_pos):
        if self.menu_cb and self.order_key:
            self.menu_cb(self.dev_id, global_pos, self.order_key, self.kind)

    # ---------------------------------------------------------- 就地改名
    def begin_rename(self):
        """名字原地进入编辑。返回是否真的开始了（空状态提示卡没有 dev_id）。"""
        if self._editing or not self.dev_id:
            return False
        self._editing = True
        self._rename_old = self._raw_name or ""
        self.edit.setText(self._rename_old)
        self.edit.setFont(self.name.font())
        # 改名时先把型号、状态两行收起来：输入框只占名字这一行，
        # 不压字、也不改名字的位置（name 是布局第一行）
        self.model.hide()
        self.sub.hide()
        p = self.name.mapTo(self, QPoint(0, 0))
        # 输入框贴着名字那一行：宽度按文字收（像资源管理器就地改名），
        # 上限是名字这一列的宽，别盖到右边圆环。
        fm = QFontMetrics(self.edit.font())
        w = min(self.name.width() + 8,
                max(70, fm.horizontalAdvance(self._rename_old) + 20))
        self.edit.setGeometry(p.x() - 4, p.y() - 1, w,
                              max(24, self.name.height() + 5))
        self._fit_edit()
        self.edit.show()
        self.edit.raise_()
        self.name.hide()
        # 布局算完再抢焦点，否则 activateWindow 之后焦点又被打回面板
        QTimer.singleShot(0, self._focus_edit)
        return True

    def _fit_edit(self):
        """边打边把输入框撑到文字宽（上限还是名字那一列），
        不然改了长名字，前几个字会被横向滚出框外。"""
        if not self._editing:
            return
        fm = QFontMetrics(self.edit.font())
        w = min(self.name.width() + 8,
                max(70, fm.horizontalAdvance(self.edit.text()) + 20))
        self.edit.resize(w, self.edit.height())

    def _focus_edit(self):
        if not self._editing:
            return
        self.edit.setFocus(Qt.MouseFocusReason)
        self.edit.selectAll()

    def _end_rename(self):
        """收起输入框、把名字标签放回来；不碰配置。"""
        if not self._editing:
            return
        self._editing = False
        self.edit.hide()
        self.name.show()
        self.model.setVisible(bool(getattr(self, "_raw_model", "")))
        self.sub.show()
        if self.on_edit_end is not None:
            self.on_edit_end()

    def _commit_rename(self):
        if not self._editing:
            return
        text = self.edit.text().strip()
        self._end_rename()
        if text and text != self._rename_old and self.rename_cb is not None:
            self.rename_cb(self.dev_id, text)

    def cancel_rename(self):
        if self._editing:
            self._end_rename()

    def eventFilter(self, obj, ev):
        if obj is self.edit and ev.type() == QEvent.KeyPress \
                and ev.key() == Qt.Key_Escape:
            self.cancel_rename()
            return True
        return super().eventFilter(obj, ev)

    def mouseDoubleClickEvent(self, ev):
        """双击卡片就地改名：和 Qt 列表的 DoubleClicked 编辑触发一致。
        单击仍然让给 Swiper 翻页，只有双击这一下被吃掉。

        必须走 Popup.begin_rename：它会先摘掉窗口的 WS_EX_NOACTIVATE
        再抢焦点（否则键盘根本进不来），同时把提交回调接上。
        直接调 self.begin_rename() 只有输入框，打不了字也退不出去。
        """
        if self.dev_id and not self._editing \
                and ev.button() == Qt.LeftButton:
            win = self.window()
            starter = getattr(win, "begin_rename", None)
            if callable(starter):
                starter(self.dev_id)
            else:
                self.begin_rename()
            ev.accept()
            return
        super().mouseDoubleClickEvent(ev)

    def contextMenuEvent(self, ev):
        """右键卡片也出同一个菜单：⋯ 藏在悬停里，右键是兜底入口。"""
        if self.menu_cb and self.order_key:
            self.menu_cb(self.dev_id, ev.globalPos(), self.order_key, self.kind)
            ev.accept()
            return
        super().contextMenuEvent(ev)

    def enterEvent(self, ev):
        super().enterEvent(ev)
        if self.order_key:
            self.more.raise_()
            self.more.show()

    def leaveEvent(self, ev):
        super().leaveEvent(ev)
        if not self.more._hot:
            self.more.hide()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.more.move(self.width() - 30, 8)
        if getattr(self, "_raw_name", None):
            self._set_name(self._raw_name, getattr(self, "_ink", INK))
        if getattr(self, "_raw_model", None):
            self._set_model(self._raw_model)


class Toggle(QWidget):
    """iOS / WinUI ToggleSwitch：轨道灰→绿，圆点滑过去，180ms OutCubic。
    自己画而不是用 QCheckBox：QCheckBox 的指示器在 200% 缩放下会糊。"""

    def __init__(self, on=False, on_change=None, parent=None):
        super().__init__(parent)
        self.setFixedSize(38, 22)
        self.setCursor(Qt.PointingHandCursor)
        self._v = 1.0 if on else 0.0
        self.on_change = on_change
        self.anim = QPropertyAnimation(self, b"v", self)
        self.anim.setDuration(MS_FAST)          # WinUI 开关 167ms，快速档
        self.anim.setEasingCurve(_curve("point"))

    def get_v(self):
        return self._v

    def set_v(self, v):
        self._v = float(v)
        self.update()

    v = Property(float, get_v, set_v)

    def is_on(self):
        return self._v > 0.5

    def set_on(self, on, animate=True):
        target = 1.0 if on else 0.0
        if abs(self._v - target) < 0.01:
            self._v = target
            self.update()
            return
        self.anim.stop()
        if not animate:
            self._v = target
            self.update()
            return
        self.anim.setStartValue(self._v)
        self.anim.setEndValue(target)
        self.anim.start()

    def mouseReleaseEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            return
        if not self.rect().contains(ev.position().toPoint()):
            return
        # 先把目标值算出来再动画：set_on 是 167ms 动画，动画中途 is_on()
        # 读到的还是起始值，回调里用它就会把"开"写成"关"（开关自己弹回去）
        target = not self.is_on()
        self.set_on(target)
        if self.on_change:
            self.on_change(target)
        ev.accept()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        v = self._v
        off, on = QColor(TRACK), QColor(GREEN)
        track = QColor(int(off.red() + (on.red() - off.red()) * v),
                       int(off.green() + (on.green() - off.green()) * v),
                       int(off.blue() + (on.blue() - off.blue()) * v))
        w, h = self.width(), self.height()
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2.0, h / 2.0)
        d = h - 4
        p.setBrush(QColor(255, 255, 255, 245))
        p.drawEllipse(QRectF(2 + v * (w - d - 4), 2, d, d))


class Stepper(QFrame):
    """− 数字 单位 +：数字框可以直接点进去敲，回车或点别处生效。

    参考 WinUI NumberBox：按钮负责微调，中间是可输入的 SpinButton 区域，
    超范围自动夹回（秒 1–60、百分比 5–50），敲错什么都不做，不会写脏配置。
    """

    def __init__(self, value, unit, step, lo, hi, on_step, parent=None,
                 fmt=None):
        super().__init__(parent)
        self.step = step
        self.lo, self.hi = lo, hi
        self.on_step = on_step
        self._value = int(value)
        self._flash_on = False
        self.fmt = fmt             # "clock"：值存分钟，显示 HH:MM
        self.setFixedSize(118, 28)
        themed(self, "Stepper{{background:{CARD};border-radius:10px;}}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 0, 6, 0)
        lay.setSpacing(2)
        self.minus = IconButton("minus", 12, 26, INK2,
                                lambda: self._nudge(-1), self, stroke=2.2)
        self.val = QLineEdit(self._text(self._value))
        self.val.setFixedWidth(52 if fmt == "clock" else 40)
        self.val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.val.setFrame(False)
        self.val.setMaxLength(5 if fmt == "clock" else 3)
        self.val.setCursor(Qt.IBeamCursor)
        themed(self.val, "QLineEdit{{background:transparent;border:none;"
                         "color:{INK};font-size:13px;font-weight:600;}}")
        self.val.editingFinished.connect(self._commit)
        self.val.installEventFilter(self)
        self.unit = QLabel(T(unit))
        themed(self.unit, "color:{INK2};font-size:10px;background:transparent;")
        self.plus = IconButton("plus", 12, 26, INK2,
                               lambda: self._nudge(1), self, stroke=2.2)
        lay.addWidget(self.minus)
        lay.addWidget(self.val)
        lay.addWidget(self.unit)
        lay.addWidget(self.plus)

    # -------------------------------------------------- 内部
    def _find_popup(self):
        w = self.parent()
        while w is not None:
            if hasattr(w, "begin_edit"):
                return w
            w = w.parent()
        return None

    def eventFilter(self, obj, ev):
        if obj is self.val:
            if ev.type() == QEvent.MouseButtonPress:
                # 先把窗口提到前台，否则键盘事件根本到不了这里（窗口是 NOACTIVATE）
                pop = self._find_popup()
                if pop is not None:
                    pop.begin_edit()
                self.val.setFocus(Qt.MouseFocusReason)
                QTimer.singleShot(0, self.val.selectAll)
            elif ev.type() == QEvent.FocusIn:
                pop = self._find_popup()
                if pop is not None:
                    pop.begin_edit()
                # 点进数字框就整段选中：直接敲数字就是替换，不用先删
                QTimer.singleShot(0, self.val.selectAll)
            elif ev.type() == QEvent.KeyPress and ev.key() == Qt.Key_Escape:
                self.val.setText(str(self._value))
                self.val.clearFocus()
                return True
        return super().eventFilter(obj, ev)

    def _text(self, v):
        """要不要按 HH:MM 显示：值存的是"当天第几分钟"，显示成人话。"""
        if self.fmt == "clock":
            v = max(0, min(1439, int(v)))
            return f"{v // 60:02d}:{v % 60:02d}"
        return str(int(v))

    def _parse(self, text):
        """把用户敲的东西变回分钟/整数。HH:MM、2230、22、8:5 都认。"""
        digits = "".join(ch for ch in text if ch.isdigit())
        if self.fmt != "clock":
            return int(digits) if digits else None
        if not digits:
            return None
        if len(digits) <= 2:                 # 只敲了小时
            return int(digits) * 60
        if len(digits) == 3:                 # 8:05 → 805
            return int(digits[0]) * 60 + int(digits[1:])
        return int(digits[:-2]) * 60 + int(digits[-2:])

    def _nudge(self, n):
        raw = self._value + n * self.step
        v = max(self.lo, min(self.hi, raw))
        if v == self._value:
            # 到顶/到底了：给个回执，别让人以为按钮坏了
            if raw != self._value:
                self.flash()
            return
        d = v - self._value
        self._value = v
        self.val.setText(self._text(v))
        if self.on_step:
            self.on_step(d)

    def flash(self):
        """边界回执：边框闪一下琥珀色再还原（250ms，不打断操作）。"""
        if self._flash_on:
            return
        self._flash_on = True
        themed(self, "Stepper{{background:{CARD};border:1.5px solid "
                     "{YELLOW};border-radius:10px;}}")

        def restore():
            self._flash_on = False
            themed(self, "Stepper{{background:{CARD};border-radius:10px;}}")

        QTimer.singleShot(MS_NORMAL, restore)

    def _commit(self):
        v = self._parse(self.val.text())
        if v is None:
            v = self._value
        if v != max(self.lo, min(self.hi, v)):     # 敲超范围：夹回并给回执
            self.flash()
        v = max(self.lo, min(self.hi, v))
        self.val.setText(self._text(v))
        if v != self._value:
            d = v - self._value
            self._value = v
            if self.on_step:
                self.on_step(d)
        pop = self._find_popup()
        if pop is not None:
            pop.end_edit()

    def set_value(self, v):
        """外部刷新：正在输入时别把用户敲的字顶掉。"""
        try:
            v = int(v)
        except (TypeError, ValueError):
            return
        if v == self._value and self.val.text() == self._text(v):
            return
        self._value = v
        if not self.val.hasFocus():
            self.val.setText(self._text(v))


class SettingRow(QFrame):
    """设置页的一行：左边标题 + 说明，右边步进器 / 开关 / 箭头。

    kind="group" 是分组小标题（22 高、无底、不点）；
    kind="info" 只显示一个右对齐的值（版本号那种），也不点。
    可点的行支持键盘：Tab 进来，左右改步进/开关，空格或回车触发。
    """

    H = 46

    def __init__(self, item, on_click, parent=None):
        super().__init__(parent)
        self.key = item.get("key")
        self.kind = item.get("kind", "action")
        self.on_click = on_click
        self.setStyleSheet("background:transparent;")
        self.setAttribute(Qt.WA_Hover, True)
        self._hover = False
        self.stepper = None
        self.toggle = None
        self.title = None
        self.value_lbl = None

        self.setFixedHeight(self.H)
        if self.kind in ("action", "switch", "step", "choice"):
            self.setCursor(Qt.PointingHandCursor)
            self.setFocusPolicy(Qt.StrongFocus)      # 键盘 Tab 能进来
        self.setAccessibleName(item.get("label", ""))
        if item.get("sub"):
            self.setAccessibleDescription(item["sub"])

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 10, 0)
        lay.setSpacing(8)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        self.title = QLabel(T(item.get("label", "")))
        self.title.setStyleSheet(
            f"color:{INK};font-size:12px;font-weight:600;"
            "background:transparent;")
        col.addWidget(self.title)
        if item.get("sub"):
            sub = QLabel(T(item["sub"]))
            themed(sub, "color:{INK2};font-size:10px;background:transparent;")
            # 说明文字再长也不能撑宽整行：否则右边的开关会被挤出面板
            # （IgnoreHint 允许被压缩，超出的部分裁掉，全文挂在 tooltip 上）
            sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            sub.setToolTip(T(item["sub"]))
            col.addWidget(sub)
        lay.addLayout(col, 1)

        self.stepper = None
        self.toggle = None
        self.step_size = int(item.get("step") or 1)   # 键盘调值走同一档位
        if self.kind == "step":
            self.stepper = Stepper(
                int(item.get("value") or 0), item.get("unit", ""),
                int(item.get("step") or 1), int(item.get("min", 1)),
                int(item.get("max", 60)), self._step,
                fmt=item.get("fmt"))
            lay.addWidget(self.stepper)
        elif self.kind == "switch":
            self.toggle = Toggle(bool(item.get("on")), self._switched)
            lay.addWidget(self.toggle)
        elif self.kind == "info":              # 只显示一个值，不点
            self.value_lbl = QLabel(T(str(item.get("value", ""))))
            themed(self.value_lbl, "color:{INK2};font-size:11px;background:transparent;")
            lay.addWidget(self.value_lbl)
        elif self.kind == "choice":            # 点一下循环切换，右边显示当前值 + ›
            self.value_lbl = QLabel(T(str(item.get("value", ""))))
            themed(self.value_lbl,
                   "color:{INK2};font-size:12px;background:transparent;")
            arw = QLabel("›")
            themed(arw, "color:{ARROW};font-size:14px;background:transparent;")
            lay.addWidget(self.value_lbl)
            lay.addWidget(arw)
        else:
            arw = QLabel("›")
            arw.setStyleSheet(f"color:{ARROW};font-size:14px;"
                              "background:transparent;")
            lay.addWidget(arw)

    # -------------------------------------------------- 交互
    def _step(self, d):
        # 键盘左右和鼠标点 ± 走同一条路：到边界先给回执，别静默不动
        if self.stepper is not None:
            cur = self.stepper._value
            if cur + d < self.stepper.lo or cur + d > self.stepper.hi:
                self.stepper.flash()
                return
        if self.on_click:
            self.on_click(self.key, d)

    def _switched(self, on):
        if self.on_click:
            self.on_click(self.key, 1 if on else 0)

    def _find_popup(self):
        w = self.parent()
        while w is not None:
            if hasattr(w, "begin_edit"):
                return w
            w = w.parent()
        return None

    def mousePressEvent(self, ev):
        # 窗口是 NOACTIVATE 的，不先激活就拿不到键盘焦点
        if self.kind in ("step", "switch", "action", "choice"):
            pop = self._find_popup()
            if pop is not None:
                pop.begin_edit()
            self.setFocus(Qt.MouseFocusReason)
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev):
        if not self.rect().contains(ev.position().toPoint()):
            return
        if self.kind == "switch":
            target = not self.toggle.is_on()
            self.toggle.set_on(target)
            self._switched(target)
        elif self.kind == "choice" and self.on_click:
            self.on_click(self.key, 1)          # 循环到下一个
        elif self.kind == "action" and self.on_click:
            self.on_click(self.key, 0)

    def keyPressEvent(self, ev):
        """键盘：步进行 ←→ 调值，开关行空格/回车切，动作行回车执行。"""
        k = ev.key()
        if self.kind == "step" and k in (Qt.Key_Left, Qt.Key_Right):
            # 跟鼠标点 −/+ 一样按整档走（阈值 5%、间隔 1 秒），
            # 不能一个键就 1%，否则和步进器的语义对不上
            self._step(-self.step_size if k == Qt.Key_Left else self.step_size)
            ev.accept()
            return
        if self.kind == "choice" and k in (Qt.Key_Left, Qt.Key_Right):
            if self.on_click:
                self.on_click(self.key, -1 if k == Qt.Key_Left else 1)
            ev.accept()
            return
        if self.kind == "switch" and k in (Qt.Key_Space, Qt.Key_Return,
                                           Qt.Key_Enter):
            target = not self.toggle.is_on()
            self.toggle.set_on(target)
            self._switched(target)
            ev.accept()
            return
        if self.kind == "action" and k in (Qt.Key_Return, Qt.Key_Enter,
                                           Qt.Key_Space):
            if self.on_click:
                self.on_click(self.key, 0)
            ev.accept()
            return
        super().keyPressEvent(ev)

    def enterEvent(self, _ev):
        self._hover = True
        self.update()

    def leaveEvent(self, _ev):
        self._hover = False
        self.update()

    def focusInEvent(self, ev):
        super().focusInEvent(ev)
        self.update()

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        self.update()

    # -------------------------------------------------- 状态更新（不重建控件）
    def update_item(self, item):
        if self.stepper is not None:
            self.stepper.set_value(item.get("value"))
        if self.toggle is not None:
            self.toggle.set_on(bool(item.get("on")), animate=False)
        if self.kind in ("choice", "info") and self.value_lbl is not None:
            self.value_lbl.setText(T(str(item.get("value", ""))))

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(HOVER if self._hover and self.kind != "step"
                          else SEG))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 12, 12)
        if self.hasFocus():            # 键盘焦点环，不给鼠标点出来
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(FOCUS), 1.6))
            p.drawRoundedRect(QRectF(0.8, 0.8, self.width() - 1.6,
                                     self.height() - 1.6), 12, 12)


class _Elided(QLabel):
    """放不下就在尾巴上省略，绝不把右边的读数挤出去。"""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._full = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def set_text(self, text):
        self._full = text or ""
        self._apply()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._apply()

    def _apply(self):
        fm = QFontMetrics(self.font())
        self.setText(fm.elidedText(self._full, Qt.ElideRight,
                                   max(24, self.width())))


class InfoRow(QWidget):
    """扫描结果的一行：左名字 + 说明，右读数。

    默认只读；带 pick 的就变成可点的一行（校准向导里选设备 / 选字节用），
    悬停有底色、右边补一个 ›。
    """

    H = 42

    def __init__(self, row, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.H)
        self.setStyleSheet("background:transparent;")
        self.pick = row.get("pick")
        self._hover = False
        if self.pick:
            self.setCursor(Qt.PointingHandCursor)
            self.setAttribute(Qt.WA_Hover, True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 12, 0)
        lay.setSpacing(8)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        self.title = _Elided(T(row.get("left", "")))
        themed(self.title, "color:{INK};font-size:12px;font-weight:600;"
                           "background:transparent;")
        col.addWidget(self.title)
        self.sub = _Elided(T(row.get("sub", "")))
        themed(self.sub, "color:{INK2};font-size:10px;background:transparent;")
        col.addWidget(self.sub)
        lay.addLayout(col, 1)

        self.value = QLabel(T(row.get("right", "")))
        pct = row.get("pct")
        if row.get("danger"):                 # 设备管理页的「移除」：红字，一眼知道会删东西
            color = RED
        else:
            color = level_color(pct) if pct is not None else (
                INK if row.get("ok") else INK2)
        themed(self.value, "color:" + color + ";font-size:12px;"
                           "font-weight:600;background:transparent;")
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.value)
        if self.pick and not row.get("danger"):   # 「移除」是动作，不用再挂个 › 引导
            arw = QLabel("›")
            themed(arw, "color:{ARROW};font-size:14px;background:transparent;")
            lay.addWidget(arw)

    def enterEvent(self, _ev):
        if self.pick:
            self._hover = True
            self.update()

    def leaveEvent(self, _ev):
        if self.pick:
            self._hover = False
            self.update()

    def mouseReleaseEvent(self, ev):
        if (self.pick and ev.button() == Qt.LeftButton
                and self.rect().contains(ev.position().toPoint())):
            self.pick()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(HOVER if self._hover else SEG))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 12, 12)


class IconButton(QWidget):
    """图标按钮：24×24 点击区，悬停给一层浅灰底，不做下划线不做边框。"""

    def __init__(self, kind, size=16, box=26, color=INK, on_click=None,
                 parent=None, stroke=2.0):
        super().__init__(parent)
        self.on_click = on_click
        self.kind, self.box = kind, box
        self.setFixedSize(box, box)
        self.setCursor(Qt.PointingHandCursor)
        self.glyph = Glyph(kind, color, size, self, stroke)
        self.glyph.move((box - size) // 2, (box - size) // 2)
        self._hover = False

    def enterEvent(self, _ev):
        self._hover = True
        self.update()

    def leaveEvent(self, _ev):
        self._hover = False
        self.update()

    def set_kind(self, kind, color=INK):
        self.kind = kind
        self.glyph.set_kind(kind)
        self.glyph.set_color(color)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.rect().contains(
                ev.position().toPoint()) and self.on_click:
            self.on_click()

    def paintEvent(self, _ev):
        if not self._hover:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 14))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 8, 8)


class CloseButton(QWidget):
    """关闭键：形状和手感照 Win11 的标题栏按钮来——圆形悬停底、按下压深，
    字形是第三方图标库（qtawesome，MIT）里的 Codicons 叉，构建期渲染成
    icons/ui/close.png 后随程序走，运行时不再加载那个库。

    图没了就现场用库画一次（库在的话），再不行退回自绘的 Lucide 叉。"""

    def __init__(self, on_click=None, box=26, icon=15, color=INK, parent=None):
        super().__init__(parent)
        self.on_click = on_click
        self.box, self.color = box, color
        self._icon = icon
        self.setFixedSize(box, box)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = 0.0            # 0..1，跟着鼠标渐变，不是硬切
        self._down = False
        self._pix = self._load_pix(icon, color)
        self._glyph = None
        if self._pix is None:        # 兜底：还是原来那枚自绘叉
            self._glyph = Glyph("close", color, icon, self)
            self._glyph.move((box - icon) // 2, (box - icon) // 2)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(MS_FADE)
        self._anim.valueChanged.connect(self._set_hover)

    @staticmethod
    def _load_pix(icon, color):
        """先读预渲染的 PNG（0 额外内存）；没有才动用图标库。
        深色主题用白色叉那张，否则黑叉压在深色卡上等于消失。"""
        fname = "close_dark.png" if DARK else "close.png"
        path = os.path.join(_UI_ICON_DIR, fname)
        if os.path.exists(path):
            pm = QPixmap(path)
            if not pm.isNull():
                pm.setDevicePixelRatio(2.0)     # 存的是 2 倍图
                return pm
        try:
            libs = os.environ.get("LUMIBATT_LIBS")
            if libs and libs not in sys.path:
                sys.path.insert(0, libs)
            import qtawesome as qta
            for name in ("msc.close", "mdi6.close"):
                try:
                    pm = qta.icon(name, color=color).pixmap(
                        QSize(icon * 2, icon * 2))
                except Exception:
                    continue
                pm.setDevicePixelRatio(2.0)
                return pm
        except Exception as exc:
            diag.note("ui.glyph", "图标库取字形失败", exc)
        return None

    def _set_hover(self, v):
        self._hover = float(v)
        self.update()

    def retint(self, color=INK):
        """换配色后重取字形：深色读白叉那张，浅色读黑叉那张。"""
        self.color = color
        pix = self._load_pix(self._icon, color)
        if pix is not None:
            self._pix = pix
            if self._glyph is not None:
                self._glyph.deleteLater()
                self._glyph = None
        elif self._glyph is not None:
            self._glyph.set_color(color)
        self.update()

    def _run(self, to):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(to)
        self._anim.start()

    def enterEvent(self, _ev):
        self._run(1.0)

    def leaveEvent(self, _ev):
        self._down = False
        self._run(0.0)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._down = True
            self.update()

    def mouseReleaseEvent(self, ev):
        was = self._down
        self._down = False
        self.update()
        if was and self.rect().contains(ev.position().toPoint()) and self.on_click:
            self.on_click()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # 只有悬停/按下才铺底，叉本身任何时候都画（第一版手滑写成整块早退，
        # 结果不悬停时按钮整枚消失）
        if self._hover > 0.001 or self._down:
            p.setPen(Qt.NoPen)
            alpha = int(15 * self._hover) + (14 if self._down else 0)
            # 深色卡上用白雾，浅色卡上用黑雾，否则一层黑底看不出来
            tint = QColor(255, 255, 255, min(alpha, 34)) if DARK else \
                QColor(0, 0, 0, min(alpha, 34))
            p.setBrush(tint)
            p.drawEllipse(QRectF(0, 0, self.width(), self.height()))
        if self._pix is not None:
            px = self._pix
            w = px.width() / px.devicePixelRatio()
            h = px.height() / px.devicePixelRatio()
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(QRectF((self.width() - w) / 2,
                                (self.height() - h) / 2, w, h),
                         px, QRectF(0, 0, px.width(), px.height()))


class Pips(QWidget):
    """翻页指示器：未选中是圆点，选中拉成横线（WinUI PipsPager 的形态）。
    用浮点位置 p 插值，胶囊是在两个点之间“长出来”的，不是闪跳。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._count = 0
        self._p = 0.0
        self.setFixedHeight(PIPS_H)
        self.anim = QPropertyAnimation(self, b"p", self)
        # WinUI 的 PipsPager 也是 250ms 位移、不过冲
        self.anim.setDuration(MS_NORMAL)
        self.anim.setEasingCurve(_curve("point"))

    def get_p(self):
        return self._p

    def set_p(self, v):
        self._p = float(v)
        self.update()

    p = Property(float, get_p, set_p)

    def set_state(self, count, idx):
        self._count = int(count)
        self.anim.stop()
        # 卡片从两张变一张时，记着的页码会越界：不夹住的话
        # 选中位落在不存在的卡上，paintEvent 把唯一的点画成灰点
        self._p = float(max(0, min(int(idx), self._count - 1)))
        self.update()

    def move_to(self, idx):
        if self._count <= 1:
            return
        self.anim.stop()
        self.anim.setStartValue(self._p)
        self.anim.setEndValue(float(idx))
        self.anim.start()

    def paintEvent(self, _e):
        if self._count <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        dot, pill, gap, h = 6.0, 16.0, 8.0, 6.0
        widths = [dot + (pill - dot) * max(0.0, 1.0 - abs(i - self._p))
                  for i in range(self._count)]
        total = sum(widths) + gap * (self._count - 1)
        x = (self.width() - total) / 2.0
        for i, w in enumerate(widths):
            near = max(0.0, 1.0 - abs(i - self._p))
            c = QColor(INK)
            g = QColor(ARROW)
            c = QColor(int(g.red() + (c.red() - g.red()) * near),
                       int(g.green() + (c.green() - g.green()) * near),
                       int(g.blue() + (c.blue() - g.blue()) * near))
            p.setBrush(c)
            p.drawRoundedRect(QRectF(x, (self.height() - h) / 2.0, w, h),
                              h / 2.0, h / 2.0)
            x += w + gap


class Veil(QWidget):
    """切换内容时盖在上面的一层白纱：200ms 淡出，替代“啪”地换一张卡。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._a = 0.0
        self.hide()

    def get_a(self):
        return self._a

    def set_a(self, v):
        self._a = float(v)
        self.setVisible(self._a > 0.01)
        self.update()

    a = Property(float, get_a, set_a)

    def paintEvent(self, _ev):
        p = QPainter(self)
        c = QColor(CARD)
        c.setAlphaF(min(1.0, self._a))
        p.fillRect(self.rect(), c)


class Swiper(QWidget):
    """设备卡横向翻页：拖动跟手、松手回弹、到头的下一张是循环的。

    做法是最朴素的“一条带子 + 改 x”，不用 QStackedWidget：
    切页时只动 box 的 x，Qt 自己按父控件矩形裁切，不会整页重绘。
    """

    def __init__(self, on_page, parent=None, on_menu=None):
        super().__init__(parent)
        self.on_page = on_page
        self.menu_cb = on_menu
        self.cards = []
        self.idx = 0
        self.setFixedHeight(TILE_H)
        self.setCursor(Qt.OpenHandCursor)
        self.box = QWidget(self)
        self.box.setStyleSheet("background:transparent;")
        self.anim = QPropertyAnimation(self.box, b"pos", self)
        self.anim.setDuration(MS_NORMAL)        # 翻卡：250ms，位移用 point 曲线
        self.anim.setEasingCurve(_curve("point"))
        self._clone = None
        self._edge_l = None
        self._edge_r = None
        self._rows = []
        self._drag = None               # 拖动中的状态字典，松手即清
        self._tile_h = TILE_H
        self.pips = None                # Popup 建好后回填
        self._wheel_lock = 0.0
        self._pending = None            # 动画结束后要执行的收尾动作
        self.anim.finished.connect(self._on_anim_done)

        # 切页签时的白纱：内容换掉的一刹那盖住，再 200ms 淡出
        self.veil = Veil(self)
        self.veil.resize(self.size())
        self.veil.raise_()
        self._veil_anim = QPropertyAnimation(self.veil, b"a", self)
        self._veil_anim.setDuration(MS_NORMAL)   # 白纱和胶囊同时收住
        self._veil_anim.setEasingCurve(_curve("enter"))

    def flash(self, alpha=0.92):
        """页签切换：盖一层白纱再淡出，切换瞬间不闪。"""
        self.veil.set_a(alpha)
        self._veil_anim.stop()
        self._veil_anim.setStartValue(alpha)
        self._veil_anim.setEndValue(0.0)
        self._veil_anim.start()

    def _on_anim_done(self):
        cb, self._pending = self._pending, None
        if cb is not None:
            cb()

    # ---------------------------------------------------------- 布局
    def _step(self):
        return self.width() + PAGE_GAP

    def set_rows(self, rows):
        rows = list(rows)
        self._rows = rows
        rebuilt = len(rows) != len(self.cards)
        if rebuilt:
            for c in self.cards:
                if getattr(c, "_editing", False):
                    c.cancel_rename()       # 别把输入框一起 deleteLater
                c.setParent(None)
                c.deleteLater()
            self.cards = []
            for _ in rows:
                t = Tile(self.box)
                t.setFixedWidth(self.width())
                t.menu_cb = self.menu_cb
                # 弹窗已经显示时新建的子控件默认是隐藏的，必须显式 show，
                # 否则换一页（行数变了、卡重建）就整片空白
                t.show()
                self.cards.append(t)
        for t, r in zip(self.cards, rows):
            if getattr(t, "_editing", False):
                if t.dev_id != r[9]:
                    # 卡片会被复用来显示别的设备（切页签时常见）：先退出改名
                    t.cancel_rename()
                else:
                    # 同一台设备的刷新：别用 5 秒一次的刷新把输入框顶掉
                    continue
            t.update_row(*r)
            cb = getattr(self, "pods_cb", None)
            if cb is not None:
                try:
                    t.set_pods(cb(r[9]))
                except Exception as exc:
                    diag.note("ui.pods", "三维电量查询失败", exc)
                    t.set_pods(None)
            else:
                t.set_pods(None)
        self.idx = min(self.idx, max(0, len(rows) - 1))
        if rebuilt:
            # 卡片数变了，条子必须立刻重排；顺带把正在跑的翻页/副本收掉，
            # 否则动画会飞向一个已经不存在的页码
            self.anim.stop()
            self._pending = None
            self._drop_clone()
            self._drop_edges()
        # 耳机页卡片更高（三环 + 环下大数字），整条跟着长高，别把卡切了
        want = PODS_H if any(getattr(t, "_pods_mode", False)
                             for t in self.cards) else TILE_H
        self.fit_height(want)
        self._relayout()

    def fit_height(self, h):
        """整条换高：卡片、条子、白纱一起改，窗口高度由 Popup 那边重算。"""
        if h == self._tile_h:
            return
        self._tile_h = h
        self.setFixedHeight(h)
        for t in self.cards:
            t.setFixedHeight(h)
        self.veil.resize(self.size())
        self._relayout()

    def _x(self, slot):
        """卡片 slot 对齐到视口时，条子应有的 x。条子左侧常留一页空白，
        这样端头往外拖时左边仍有地方画副本（子控件画不出父控件矩形之外）。"""
        return -(slot + 1) * self._step()

    def set_index(self, i, animate=False):
        n = len(self.cards)
        if not n:
            return
        i = max(0, min(n - 1, int(i)))
        self.idx = i
        self._slide_to(self._x(i), animate)

    def _relayout(self):
        step = self._step()
        self.box.resize((max(1, len(self.cards)) + 2) * step, self._tile_h)
        for i, t in enumerate(self.cards):
            t.setFixedWidth(self.width())
            t.move((i + 1) * step, 0)
        # 正在拖动或翻页时别改条子位置：每 5 秒一次的刷新会把卡片拽回去，
        # 手感上就是“拖着拖着被弹一下”
        if self.anim.state() == QPropertyAnimation.Running or \
                (self._drag and self._drag["moved"]):
            return
        self.box.move(self._x(self.idx), 0)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._relayout()
        self.veil.resize(self.size())
        self.veil.raise_()

    # ---------------------------------------------------------- 翻页
    SLOP = 4            # 4px 以内算手抖，不算拖动（触摸/触控板的通用做法）
    FLICK = 0.35        # px/ms：超过就按“甩”翻页，不再看拖了多远
    PAGE_DUR = 280      # 一整页的滑行时长。OutCubic 起步不像 Quart/Quint 那样
                        # 一帧就崩出 20% 距离，末段也没有“几乎不动”的长尾巴
    SNAP_DUR = 200      # 不够一页、弹回原位

    def _make_card(self, src, slot):
        c = Tile(self.box)
        c.setFixedWidth(self.width())
        c.menu_cb = self.menu_cb
        c.update_row(*src)
        c.move(int((slot + 1) * self._step()), 0)
        c.show()
        return c

    def _ensure_edges(self):
        """两侧各摆一张副本：端头往里拖时立刻有内容跟着走，没有死区。"""
        n = len(self.cards)
        if n <= 1:
            return
        if self.idx == 0 and self._edge_l is None:
            self._edge_l = self._make_card(self._current_row(n - 1), -1)
            self._edge_l.lower()
        if self.idx == n - 1 and self._edge_r is None:
            self._edge_r = self._make_card(self._current_row(0), n)
            self._edge_r.lower()

    def _drop_edges(self):
        for name in ("_edge_l", "_edge_r"):
            card = getattr(self, name)
            if card is not None:
                card.hide()             # 先藏再脱离父控件，避免短暂顶成独立窗口
                card.setParent(None)
                card.deleteLater()
                setattr(self, name, None)

    def _slide_to(self, x, animate, duration=None):
        self.anim.stop()
        if animate:
            self.anim.setDuration(duration or self.PAGE_DUR)
            self.anim.setStartValue(self.box.pos())
            self.anim.setEndValue(QPoint(int(x), 0))
            self.anim.start()
        else:
            self.box.move(int(x), 0)

    def _clone_card(self, src, slot):
        c = self._make_card(src, slot)
        c.lower()
        self._clone = c
        return c

    def _drop_clone(self):
        if self._clone is not None:
            self._clone.hide()
            self._clone.setParent(None)
            self._clone.deleteLater()
            self._clone = None

    def go(self, i, animate=True):
        n = len(self.cards)
        if n <= 1:
            return
        i = int(i)
        if i == self.idx:
            self._slide_to(self._x(self.idx), animate)
            return
        # 循环：往左滑过头 → 先在右侧摆一张第 0 张的副本，滑过去后瞬移回来
        if i >= n:
            self._clone_card(self._current_row(0), n)
            self._finish_to(0, self._x(n), animate)
            self.idx = 0
            self.on_page(0)
            return
        if i < 0:
            self._clone_card(self._current_row(n - 1), -1)
            self._finish_to(n - 1, self._x(-1), animate)
            self.idx = n - 1
            self.on_page(n - 1)
            return
        self.idx = i
        self._slide_to(self._x(i), animate)
        self.on_page(i)

    def _current_row(self, i):
        rows = getattr(self, "_rows", [])
        if 0 <= i < len(rows):
            return rows[i]
        t = self.cards[i]
        return (t.name.text(), t.model.text(), None, False, False, "mouse",
                None, 0, "", t.dev_id)

    def _finish_to(self, idx, end_x, animate):
        """滑到克隆卡后再瞬间归位到真实卡，视觉上无缝。"""
        def done():
            # 先归位再删副本：反过来的话中间会漏出一帧空白
            self.box.move(self._x(idx), 0)
            self._drop_clone()
            self._drop_edges()

        self._pending = None
        self._slide_to(end_x, animate)
        if animate:
            self._pending = done
        else:
            done()

    # ---------------------------------------------------------- 交互
    def mousePressEvent(self, ev):
        if len(self.cards) <= 1:
            return
        self.anim.stop()
        # 若刚才正停在“滑到副本再瞬移”的半路，先把这步补完，别让收尾动作丢掉
        if self._pending is not None:
            cb, self._pending = self._pending, None
            cb()
        self._drop_clone()
        self._drop_edges()
        self._ensure_edges()
        self._drag = {"x": ev.position().x(), "base": self.box.x(),
                      "moved": False,
                      "pts": [(time.monotonic(), ev.position().x())]}
        self.setCursor(Qt.ClosedHandCursor)

    def _velocity(self, drag):
        """最近 100ms 的速度，px/ms；点太少就当作没速度。"""
        now = time.monotonic()
        recent = [p for p in drag["pts"] if now - p[0] < 0.1][-6:]
        if len(recent) < 2:
            return 0.0
        (t0, x0), (t1, x1) = recent[0], recent[-1]
        dt = (t1 - t0) * 1000.0
        return (x1 - x0) / dt if dt > 4 else 0.0

    def mouseMoveEvent(self, ev):
        drag = self._drag
        if not drag:
            return
        step = self._step()
        dx = ev.position().x() - drag["x"]
        if not drag["moved"]:
            if abs(dx) < self.SLOP:
                return              # 抖动不算拖动，免得一按就滑一下
            drag["moved"] = True
            drag["x"] += self.SLOP if dx > 0 else -self.SLOP
            dx = ev.position().x() - drag["x"]
        raw = drag["base"] + dx
        lo, hi = self._x(len(self.cards) - 1), self._x(0)
        if raw > hi:                 # 端头再往外：0.35 阻尼，松手弹回
            raw = hi + (raw - hi) * 0.35
        elif raw < lo:               # 同样阻尼，副本只兜一页
            raw = lo + (raw - lo) * 0.35
        drag["pts"].append((time.monotonic(), ev.position().x()))
        if len(drag["pts"]) > 12:
            del drag["pts"][:-12]
        self.box.move(int(round(raw)), 0)
        # 圆点跟着插值：拖动过程中页码是连续的，不是翻完才跳
        if self.pips is not None:
            offset = (raw - self._x(self.idx)) / step
            self.pips.set_p(max(-0.35, min(len(self.cards) - 1 + 0.35,
                                           self.idx - offset)))

    def mouseReleaseEvent(self, _ev):
        drag, self._drag = self._drag, None
        self.setCursor(Qt.OpenHandCursor)
        if not drag:
            return
        if not drag["moved"]:
            self._settle(0)
            return
        step = self._step()
        dx = self.box.x() - drag["base"]
        v = self._velocity(drag)
        if abs(v) >= self.FLICK:            # 甩：看方向不看距离
            direction = 1 if v < 0 else -1
        elif abs(dx) >= step * 0.22:
            direction = 1 if dx < 0 else -1
        else:
            direction = 0
        self._settle(direction)

    def _settle(self, direction):
        """松手收尾：翻一页（端头走副本），或者弹回原位。"""
        n = len(self.cards)
        if n <= 1 or direction == 0:
            if self.pips is not None:
                self.pips.move_to(self.idx)
            self._slide_to(self._x(self.idx), True, self.SNAP_DUR)
            self._pending = self._drop_edges
            return
        target = self.idx + direction
        if self.pips is not None:
            self.pips.move_to(target % n)
        if target < 0 or target >= n:
            self._finish_to(target % n, self._x(target), True)
            self.idx = target % n
            self.on_page(target % n)
            return
        self.idx = target
        self._slide_to(self._x(target), True, self.PAGE_DUR)
        self._pending = self._drop_edges
        self.on_page(target)

    def wheelEvent(self, ev):
        if len(self.cards) <= 1:
            return
        # 触控板上的“两指左右滑”发的是水平滚轮（angleDelta().x()），
        # 只认竖直方向的话在笔记本上等于划不动
        ax, ay = ev.angleDelta().x(), ev.angleDelta().y()
        d = ax if abs(ax) > abs(ay) else ay
        if abs(d) < 40:
            return
        if self._wheel_lock and time.monotonic() - self._wheel_lock < 0.16:
            return
        if self.anim.state() == QPropertyAnimation.Running:
            return                        # 上一页没滑完就不再叠一页
        self._wheel_lock = time.monotonic()
        self.go(self.idx + (1 if d < 0 else -1))


def _scroll_qss():
    """设置页/扫描页共用的滚动区样式：透明底、3px 细滚动条。"""
    return ("QScrollArea{background:transparent;border:none;}"
            "QScrollArea>QWidget>QWidget{background:transparent;}"
            "QScrollBar:vertical{width:3px;background:transparent;margin:0;}"
            f"QScrollBar::handle:vertical{{background:{ARROW};"
            "border-radius:1.5px;min-height:26px;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical"
            "{height:0;}"
            "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical"
            "{background:transparent;}")


class SmoothScroll(QScrollArea):
    """滚轮平滑滚动。给了 step 就按整行吸附：一格滚轮走一行，
    停下来永远停在行边界上，不会出现半行被切。"""

    def __init__(self, step=0, parent=None):
        super().__init__(parent)
        self.step = step
        self._acc = 0
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        bar = self.verticalScrollBar()
        self._anim = QPropertyAnimation(bar, b"value", self)
        self._anim.setDuration(MS_NORMAL)       # 滚轮吸附：250ms，point 曲线
        self._anim.setEasingCurve(_curve("point"))

    def _to(self, bar, target):
        target = max(bar.minimum(), min(bar.maximum(), target))
        if target == bar.value():
            return
        self._anim.stop()
        self._anim.setStartValue(bar.value())
        self._anim.setEndValue(target)
        self._anim.start()

    def wheelEvent(self, ev):
        bar = self.verticalScrollBar()
        if bar.maximum() <= bar.minimum():
            ev.ignore()
            return
        dy = ev.angleDelta().y()
        if not self.step:                       # 自由滚动
            delta = dy * 0.5 if dy else ev.pixelDelta().y()
            if not delta:
                return
            self._to(bar, bar.value() - int(delta))
            ev.accept()
            return
        rows = round(bar.maximum() / self.step)
        top = rows * self.step
        if dy:
            n = 1 if dy < 0 else -1             # 往下滚 = 往后的行
            self._acc = 0
            self._to(bar, min(top, int(round(bar.value() / self.step) + n)
                              * self.step))
        else:                                   # 触控板：像素攒够了才走一行
            self._acc += ev.pixelDelta().y()
            if abs(self._acc) < self.step / 2:
                ev.accept()
                return
            n = 1 if self._acc > 0 else -1
            self._acc = 0
            self._to(bar, min(top, int(round(bar.value() / self.step) + n)
                              * self.step))
        ev.accept()


class HistoryChart(QWidget):
    """电量历史折线：横轴时间、纵轴 0–100%，只用主题色画。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pts = []            # [(t, pct)]
        self.span = (0, 0)
        self.setMinimumHeight(150)

    def set_points(self, pts, span):
        self.pts = list(pts)
        self.span = span
        self.update()

    def _plot(self):
        return QRectF(30, 10, max(1, self.width() - 40),
                      max(1, self.height() - 34))

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        area = self._plot()
        # 网格：0/25/50/75/100 五条横线，右侧标 100/50/0
        f = self.font()
        f.setPixelSize(9)
        p.setFont(f)
        for v in (100, 75, 50, 25, 0):
            y = area.top() + area.height() * (1 - v / 100.0)
            p.setPen(QPen(QColor(TRACK), 1))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            if v in (100, 50, 0):
                p.setPen(QColor(INK2))
                p.drawText(QRectF(0, y - 7, 26, 14),
                           Qt.AlignRight | Qt.AlignVCenter, f"{v}")
        if len(self.pts) < 2:
            p.setPen(QColor(INK2))
            f.setPixelSize(10)
            p.setFont(f)
            p.drawText(area, Qt.AlignCenter, T("记录还不够，让它跑一会儿"))
            p.end()
            return
        t0, t1 = self.span
        if t1 <= t0:
            t0, t1 = self.pts[0][0], self.pts[-1][0] + 1
        poly = QPainterPath()
        for i, (t, pct) in enumerate(self.pts):
            x = area.left() + area.width() * (t - t0) / (t1 - t0)
            y = area.top() + area.height() * (1 - pct / 100.0)
            if i == 0:
                poly.moveTo(x, y)
            else:
                poly.lineTo(x, y)
        # 折线下面铺一层淡蓝，曲线不至于悬空
        fill = QPainterPath(poly)
        fill.lineTo(area.right(), area.bottom())
        fill.lineTo(area.left(), area.bottom())
        p.fillPath(fill, QColor(10, 132, 255, 26))
        p.setPen(QPen(QColor(FOCUS), 2))
        p.drawPath(poly)
        p.setBrush(QColor(FOCUS))
        p.setPen(Qt.NoPen)
        for t, pct in self.pts:
            x = area.left() + area.width() * (t - t0) / (t1 - t0)
            y = area.top() + area.height() * (1 - pct / 100.0)
            p.drawEllipse(QPointF(x, y), 2.6, 2.6)
        # 横轴两头的时间
        f.setPixelSize(9)
        p.setFont(f)
        p.setPen(QColor(INK2))
        p.drawText(QRectF(area.left(), area.bottom() + 4, 80, 14),
                   Qt.AlignLeft, time.strftime("%m-%d %H:%M",
                                               time.localtime(t0)))
        p.drawText(QRectF(area.right() - 80, area.bottom() + 4, 80, 14),
                   Qt.AlignRight, time.strftime("%m-%d %H:%M",
                                                time.localtime(t1)))
        p.end()


class Popup(QWidget):
    """贴托盘图标的原生卡片：进入 250ms 上浮淡入，退出 167ms 下沉淡出。"""

    def __init__(self, rows_provider, settings_provider, settings_cb,
                 on_pick=None, last_pick=None, on_menu=None, on_context=None,
                 on_rename=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool |
                         Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self._no_activate_done = False
        self.rows_provider = rows_provider
        self.settings_provider = settings_provider
        self.settings_cb = settings_cb
        self.on_pick = on_pick           # 记住每类设备看到第几只
        self.on_menu = on_menu           # 单台设备的菜单（隐藏/移除）
        self.on_context = on_context     # 空白处右键（恢复已隐藏的设备）
        self.on_rename = on_rename       # 就地改名：提交后写配置
        self._editing_card = None        # 正在原地改名的卡
        self.tab_idx = list(last_pick or [0, 0, 0, 0])[:4]
        while len(self.tab_idx) < 4:
            self.tab_idx.append(0)
        self.mode = "device"
        self.on_open = None          # 打开弹窗前的回调（App 里挂实时轮询）
        self.on_settings_back = None # 设置子页返回：App 清掉当前页并返回 True
        self.on_history = None       # 点「电量历史」：App 传设备名和 id
        self.on_history_range = None # 换时间范围：App 重新取点
        self.on_hide = None          # 收起后的回调（App 里切回省电间隔）
        self.on_scan = None          # 点「设备扫描」后去后台跑扫描（App 里挂）
        self.on_calib = None         # 校准向导里选中某个字节后的落地回调
        self.on_visible = None       # 面板停在谁身上（App 拿去换托盘图标）
        # 窗口是 NOACTIVATE，永远收不到“失活”，点外面不会自己走。
        # 拿 GetAsyncKeyState 每 120ms 看一眼左键：只认“按下沿 + 光标在面板外”，
        # 按住拖拽、滚轮、右键都不算，开销就是一次系统调用。
        self._away_armed = 0.0
        self._hold = False          # 重命名/排序小窗开着时，先别点外收起
        self.last_hide = 0.0        # 上次收起的时间：点托盘那一下要靠它去重
        self._away = QTimer(self)
        self._away.setInterval(120)
        self._away.timeout.connect(self._check_away)
        # 充电扫光：20fps 够顺，只在有设备充电且面板开着时才跑
        self._anim = QTimer(self)
        self._anim.setInterval(50)
        self._anim.timeout.connect(self._anim_tick)
        self._h = H
        self.resize(W, H)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)      # 窗口就是这张卡，不再留磨砂边
        card = QFrame()
        card.setObjectName("card")      # 少了这句，#card 选择器根本不生效
        themed(card, "#card{{background:{CARD};border-radius:{GLASS_R}px;}}")
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 14, 18, 16)
        lay.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("LumiBatt")
        themed(title, "color:{INK};font-size:13px;font-weight:600;")
        self.gear = IconButton("gear", 16, 26, INK, self.toggle_mode)
        # 关闭键走第三方图标库（qtawesome）+ Win11 圆形悬停底
        self.close_btn = CloseButton(self.hide_anim)
        head.addWidget(title)
        head.addStretch()
        head.addWidget(self.gear)
        head.addWidget(self.close_btn)
        lay.addLayout(head)

        self.seg = Seg(("鼠标", "键盘", "耳机", "手柄"), self.on_device)
        lay.addWidget(self.seg)

        self.swiper = Swiper(self.on_page, on_menu=self._device_menu)
        lay.addWidget(self.swiper)

        self.pips = Pips()
        lay.addWidget(self.pips)
        self.pips.hide()
        self.swiper.pips = self.pips       # 拖动时圆点跟着手指插值

        self.settings_box = QWidget()
        self.settings_box.setStyleSheet("background:transparent;")
        sl = QVBoxLayout(self.settings_box)
        # 右边 4px 给滚动条；底部留 12px，滚到底时最后一行不会贴着窗口边被切掉
        sl.setContentsMargins(0, 0, 4, 12)
        sl.setSpacing(8)
        self._sl = sl
        self._rows = []          # 已建好的 SettingRow，刷新时只改值不重建
        self._keys = None

        self.settings_view = SmoothScroll(SET_ROW)
        self.settings_view.setWidget(self.settings_box)
        # 只给最小高：设置页剩下的高度全给列表（固定 154 会在底部白留 40px）
        self.settings_view.setMinimumHeight(SET_VIEW_H)
        self.settings_view.setStyleSheet(_scroll_qss())

        # 设置页：和主界面同高的一整块——顶部「返回 + 设置」，下面才是列表。
        # 这样点齿轮是“翻到第二页”，不是把下面一截换成别的东西。
        self.settings_page = QWidget()
        self.settings_page.setStyleSheet("background:transparent;")
        sv = QVBoxLayout(self.settings_page)
        sv.setContentsMargins(0, 0, 0, 8)     # 底部留 8px，最后一行不贴窗口边
        sv.setSpacing(8)
        sh = QHBoxLayout()
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(2)
        back = IconButton("left", 15, 24, INK, self._settings_back)
        st = QLabel(T("设置"))
        themed(st, "color:{INK};font-size:13px;font-weight:600;")
        self.settings_title = st
        sh.addWidget(back)
        sh.addWidget(st)
        sh.addStretch()
        sv.addLayout(sh)
        sv.addWidget(self.settings_view, 1)
        lay.addWidget(self.settings_page, 1)
        self.settings_page.hide()

        # 历史页：卡片 ⋯ 里点「电量历史」翻过来，一张曲线 + 三个时间范围
        self.history_page = QWidget()
        self.history_page.setStyleSheet("background:transparent;")
        hv = QVBoxLayout(self.history_page)
        hv.setContentsMargins(0, 0, 0, 8)
        hv.setSpacing(8)
        hh = QHBoxLayout()
        hh.setContentsMargins(0, 0, 0, 0)
        hh.setSpacing(2)
        hh.addWidget(IconButton("left", 15, 24, INK, self.close_history))
        self.hist_title = QLabel(T("电量历史"))
        themed(self.hist_title, "color:{INK};font-size:13px;font-weight:600;")
        hh.addWidget(self.hist_title)
        hh.addStretch()
        hv.addLayout(hh)
        self.hist_seg = Seg(("24 小时", "7 天", "30 天"), self._hist_range)
        hv.addWidget(self.hist_seg)
        self.hist_chart = HistoryChart()
        hv.addWidget(self.hist_chart, 1)
        self.hist_stat = QLabel("")
        themed(self.hist_stat, "color:{INK2};font-size:10px;")
        hv.addWidget(self.hist_stat)
        self.hist_extra = QLabel("")
        themed(self.hist_extra, "color:{INK2};font-size:9px;")
        self.hist_extra.hide()
        hv.addWidget(self.hist_extra)
        lay.addWidget(self.history_page, 1)
        self.history_page.hide()

        # 扫描页：从设置里点「设备扫描」翻过来，一块只读列表。
        # 结构跟设置页一样（顶部「返回 + 标题」），点返回回到设置，不回到设备页。
        self.scan_box = QWidget()
        self.scan_box.setStyleSheet("background:transparent;")
        scl = QVBoxLayout(self.scan_box)
        scl.setContentsMargins(0, 0, 4, 0)
        scl.setSpacing(8)
        self._scan_l = scl
        self._scan_rows = []
        self._scan_sections = []          # 最近一次扫描的原始数据（复制用）

        self.scan_view = SmoothScroll(0)          # 段高不一，自由滚更顺
        self.scan_view.setWidget(self.scan_box)
        self.scan_view.setMinimumHeight(SET_VIEW_H)
        self.scan_view.setStyleSheet(_scroll_qss())

        self.scan_page = QWidget()
        self.scan_page.setStyleSheet("background:transparent;")
        scv = QVBoxLayout(self.scan_page)
        scv.setContentsMargins(0, 0, 0, 8)
        scv.setSpacing(8)
        sch = QHBoxLayout()
        sch.setContentsMargins(0, 0, 0, 0)
        sch.setSpacing(2)
        sback = IconButton("left", 15, 24, INK, self.close_scan)
        self.scan_title = QLabel(T("设备扫描"))
        themed(self.scan_title, "color:{INK};font-size:13px;font-weight:600;")
        self.scan_copy = QPushButton(T("复制"))
        self.scan_copy.setCursor(Qt.PointingHandCursor)
        self.scan_copy.setFixedHeight(22)
        # iOS 那种「着色文字按钮」：平时只有蓝字，按下才浮一层淡蓝底
        themed(self.scan_copy,
               "QPushButton{{color:{FOCUS};background:transparent;border:none;"
               "font-size:11px;font-weight:600;padding:0 8px;border-radius:8px;}}"
               "QPushButton:hover{{background:rgba(10,132,255,0.12);}}"
               "QPushButton:pressed{{background:rgba(10,132,255,0.22);}}")
        self.scan_copy.clicked.connect(self.copy_scan)
        sch.addWidget(sback)
        sch.addWidget(self.scan_title)
        sch.addStretch()
        sch.addWidget(self.scan_copy)
        scv.addLayout(sch)
        scv.addWidget(self.scan_view, 1)
        lay.addWidget(self.scan_page, 1)
        self.scan_page.hide()
        lay.addStretch()
        # 基准高度按普通卡算一次存着；耳机页卡片更高，_apply_height 按差值补
        self._base0 = max(H, self.sizeHint().height())
        self._base_h = self._base0
        self._h = self._base_h
        self.setFixedSize(W, self._h)
        self._make_noactivate()          # 建窗就挂上 NOACTIVATE，别等显示那几毫秒

        self.anim = QPropertyAnimation(self, b"pos", self)
        self.fade = QPropertyAnimation(self, b"windowOpacity", self)

    # ---------------------------------------------------------- 行为
    def _settings_back(self):
        """设置页左上角返回：子页回首页，首页退到设备页。"""
        if self.on_settings_back is not None and self.on_settings_back():
            return
        self.toggle_mode()

    HIST_DAYS = (1, 7, 30)

    def open_history(self, name, dev_id, days=1):
        """卡片 ⋯ 里点「电量历史」：翻到曲线页，数据向 App 要。"""
        self.mode = "history"
        self._hist_dev = dev_id
        self.hist_title.setText(name or T("电量历史"))
        self.hist_seg.set_index(0, animate=False)
        self.hist_chart.set_points([], (0, 0))
        self.hist_stat.setText(T("正在读取…"))
        self.hist_extra.clear()
        self.hist_extra.hide()
        self._sync_views()
        self._apply_height()
        if self.on_history is not None:
            self.on_history(dev_id, days)

    def _hist_range(self, i):
        days = self.HIST_DAYS[i] if i < len(self.HIST_DAYS) else 1
        if self.on_history_range is not None:
            self.on_history_range(getattr(self, "_hist_dev", None), days)

    def set_history(self, pts, days, rate=None, sessions=None):
        now = time.time()
        self.hist_chart.set_points(pts, (now - days * 86400, now))
        if pts:
            lo = min(v for _, v in pts)
            hi = max(v for _, v in pts)
            self.hist_stat.setText(Tf(
                "当前 {pct}% · 最低 {low}% · 最高 {high}% · {n} 个采样",
                pct=pts[-1][1], low=lo, high=hi, n=len(pts)))
            extra = []
            if rate is not None:
                extra.append(Tf("耗电约 {rate}%/小时", rate=rate))
            n = len(sessions or [])
            if n:
                extra.append(Tf("充电 {n} 次", n=n))
            if extra:
                self.hist_extra.setText(" · ".join(extra))
                self.hist_extra.show()
            else:
                self.hist_extra.clear()
                self.hist_extra.hide()
        else:
            self.hist_stat.setText(T("还没有记录：电量变化超过 1% 才记一个点"))
            self.hist_extra.clear()
            self.hist_extra.hide()

    def close_history(self):
        self.mode = "device"
        self._sync_views()
        self._apply_height()

    def set_settings_page(self, name):
        """进/出子页：标题跟着换，行由 load_settings 重建。"""
        self.settings_title.setText(T(name) if name else T("设置"))
        self.refresh()

    def apply_language(self):
        """不重建面板：页签、标题、按钮就地换文字。"""
        self.seg.set_names(("鼠标", "键盘", "耳机", "手柄"))
        self.hist_seg.set_names(("24 小时", "7 天", "30 天"))
        self.settings_title.setText(T("设置"))
        self.hist_title.setText(T("电量历史"))
        self.scan_title.setText(T("设备扫描"))
        self.scan_copy.setText(T("复制"))

    def toggle_mode(self):
        """齿轮：设备页 ↔ 设置页；从扫描页点齿轮先回设备页。"""
        self.mode = "settings" if self.mode == "device" else "device"
        self._sync_views()
        self._apply_height()
        self._sync_anim()          # 换页就停/开扫光计时器

    def _sync_views(self):
        """三块视图 + 页签的显隐照 mode 一次对齐，别到处各写一遍。"""
        dev = self.mode == "device"
        st = self.mode == "settings"
        self.settings_page.setVisible(st)
        self.history_page.setVisible(self.mode == "history")
        self.scan_page.setVisible(self.mode == "scan")
        self.seg.setVisible(dev)
        self.swiper.setVisible(dev)
        self.pips.setVisible(dev and len(self.swiper.cards) >= 1)
        if st:
            self.load_settings()
            # 每次进设置都从第一行开始，别停在上次的位置
            self.settings_view._anim.stop()
            self.settings_view.verticalScrollBar().setValue(0)

    # ------------------------------------------------------- 设备扫描页
    def open_calib(self, rows, title="校准：选一台设备"):
        """校准向导第一屏：列出还没人认领的设备，点一台就开始试读。"""
        self.mode = "scan"
        self.scan_copy.setVisible(False)     # 校准页没有"扫描结果"可复制
        self.scan_title.setText(T(title))
        self._fill_scan([{"title": "", "rows": rows}])
        self._sync_views()
        self._apply_height()
        self.scan_view._anim.stop()
        self.scan_view.verticalScrollBar().setValue(0)

    def show_calib_candidates(self, dev, cands, auto=None):
        """第二屏：不说报文，只让用户确认「现在多少电」。

        普通用户不该被要求读十六进制偏移量。自动认出就让他确认一个百分数；
        认不出就请他说个大概，程序自己去比对，找不到就直说这设备不报电量。
        """
        def readable(c):
            vals = c.get("values") or []
            return vals[-1] if vals else None

        rows = []
        pct = readable(auto) if auto is not None else None
        if pct is not None:
            rows.append({
                "left": Tf("认出来了：现在 {pct}%", pct=pct),
                "sub": T("和设备上显示的一样吗？一样就点这一行"),
                "right": "", "pct": pct, "ok": True,
                "pick": (lambda d=dev, c=auto: self._calib_pick(d, c))})
            rows.append({
                "left": T("对不上，我报实际电量"),
                "sub": T("你填现在真实的百分比，我按你的数重新找"),
                "right": "", "pct": None, "ok": True,
                "pick": (lambda d=dev, cs=cands: self.ask_calib_percent(d, cs))})
        else:
            rows.append({
                "left": T("没自动认出来"),
                "sub": T("告诉我现在大概多少电（品牌驱动或手机上一般能看到），我来对"),
                "right": "", "pct": None, "ok": True,
                "pick": (lambda d=dev, cs=cands: self.ask_calib_percent(d, cs))})
            rows.append({
                "left": T("这设备可能根本不报电量"),
                "sub": T("2.4G 键盘、有线设备通常没有电量通道，不用再折腾"),
                "right": "", "pct": None, "ok": False})
        self.open_calib(rows, title=Tf(
            "校准：{name}", name=dev.get('label') or T("设备")))

    def ask_calib_percent(self, dev, cands):
        """让用户点一个当前电量，不出现任何字节/报文。"""
        rows = []
        for p in range(100, 0, -10):
            rows.append({
                "left": Tf("现在大约 {pct}%", pct=p),
                "sub": "", "right": "", "pct": p, "ok": True,
                "pick": (lambda d=dev, cs=cands, v=p:
                         self._calib_by_percent(d, cs, v))})
        rows.append({"left": T("选不准就先不弄"),
                     "sub": T("点左上角返回；设备照样能被识别，只是不显示电量"),
                     "right": "", "pct": None, "ok": False})
        self.open_calib(rows, title=T("校准：现在多少电？"))

    def _calib_by_percent(self, dev, cands, want):
        """按用户报的电量挑最接近的那一条候选；差太多就如实说对不上。"""
        best = None
        for c in cands:
            vals = c.get("values") or []
            if not vals:
                continue
            diff = abs(int(vals[-1]) - int(want))
            if best is None or diff < best[0]:
                best = (diff, c)
        if best is not None and best[0] <= 6:
            self._calib_pick(dev, best[1])
            return
        self.open_calib(
            [{"left": T("对不上"), "sub": T("这台设备读出来的数和你报的差太多，"
                                       "多半是它不报电量，或者要用厂商自己的软件看"),
              "right": "", "pct": None, "ok": False},
             {"left": T("换个电量再试一次"),
              "sub": T("刚插上/刚唤醒时数字会飘，等 10 秒再点"),
              "right": "", "pct": None, "ok": True,
              "pick": (lambda d=dev, cs=cands: self.ask_calib_percent(d, cs))}],
            title=T("校准：没对上"))

    def _calib_pick(self, dev, cand):
        if self.on_calib is not None:
            self.on_calib(dev, cand)
    def open_devs(self, sections):
        """设置里点「已认设备」：列出配置里认下来的设备，右边红字「移除」。
        复用扫描页那块列表（只读视图 + 返回键），省一套控件。"""
        self.mode = "scan"                   # 和扫描页同一块视图，返回键回设置
        self.scan_copy.setVisible(False)     # 设备清单不需要复制
        self.scan_title.setText(T("已认设备"))
        self._fill_scan(sections)
        self._sync_views()
        self._apply_height()
        self.scan_view._anim.stop()
        self.scan_view.verticalScrollBar().setValue(0)

    def open_scan(self):
        """设置里点「设备扫描」：先摆出「正在扫描」，再叫 App 去后台跑。"""
        self.mode = "scan"
        self.scan_copy.setVisible(True)      # 扫描页可以复制结果，回到这里要还原
        self.scan_title.setText(T("设备扫描"))
        self._fill_scan([{"title": "", "rows": [
            {"left": T("正在扫描…"), "sub": T("枚举外接设备，逐台试读一次电量"),
             "right": "", "pct": None, "ok": True}]}])
        self._sync_views()
        self._apply_height()
        self.scan_view._anim.stop()
        self.scan_view.verticalScrollBar().setValue(0)
        if self.on_scan is not None:
            self.on_scan()

    def close_scan(self):
        """扫描页左上角返回：回设置页，不直接收起整个面板。"""
        self.mode = "settings"
        self._sync_views()
        self._apply_height()

    def set_scan(self, sections, error=None):
        """后台扫完回填。error 有值就是失败，只显示一句原因。"""
        if error:
            sections = [{"title": "", "rows": [
                {"left": T("扫描失败"), "sub": error, "right": "",
                 "pct": None, "ok": False}]}]
        self._fill_scan(sections or [])

    def scan_text(self):
        """把当前扫描结果拼成纯文本，供「复制」粘贴到聊天/工单里。"""
        lines = []
        for sec in self._scan_sections:
            if sec.get("title"):
                lines.append(f"[{T(sec['title'])}]")
            for row in sec.get("rows") or []:
                parts = [T(row.get("left") or "")]
                if row.get("right"):
                    parts.append(T(str(row["right"])))
                if row.get("sub"):
                    parts.append(f"({T(row['sub'])})")
                lines.append("  " + "  ".join(p for p in parts if p))
        return "\n".join(lines)

    def copy_scan(self):
        text = self.scan_text().strip()
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.scan_copy.setText(T("已复制"))
        QTimer.singleShot(1200, lambda: self.scan_copy.setText(T("复制")))

    def _fill_scan(self, sections):
        self._scan_sections = list(sections or [])
        while self._scan_l.count():
            it = self._scan_l.takeAt(0)
            w = it.widget()
            if w is not None:
                # 先摘掉父子关系再 deleteLater：否则抓图/下一帧里还能看到旧行
                w.setParent(None)
                w.deleteLater()
        self._scan_rows = []
        for sec in sections:
            if sec.get("title"):
                cap = QLabel(T(sec["title"]))
                cap.setStyleSheet(
                    f"color:{INK2};font-size:10px;font-weight:600;"
                    "background:transparent;padding-left:2px;")
                self._scan_l.addWidget(cap)
            for row in sec.get("rows") or []:
                w = InfoRow(row)
                self._scan_l.addWidget(w)
                self._scan_rows.append(w)
        self._scan_l.addStretch()

    def on_device(self, idx):
        """切页签：胶囊滑过去，下面的内容用白纱淡入，不硬切。"""
        self.seg.idx = idx
        self.seg.set_index(idx, animate=True)
        self.swiper.flash()
        self.refresh()

    def on_page(self, page):
        """某一类设备翻到了第几只：更新圆点，并让 App 记进配置。"""
        if self._editing_card is not None:
            cur = next((i for i, t in enumerate(self.swiper.cards)
                        if t is self._editing_card), None)
            if cur is not None and cur != page:
                # 翻到别的设备了：先把改名收掉，别让输入框跟着条子留在屏上
                self._editing_card.cancel_rename()
        self.tab_idx[self.seg.idx] = page
        self.pips.move_to(page)
        if self.on_pick is not None:
            self.on_pick(list(self.tab_idx))
        self._emit_visible()

    def _visible_id(self):
        """当前停在的那张卡对应哪台设备；空状态提示卡返回 None。"""
        pages = self.rows_provider() or []
        tab = self.seg.idx
        rows = list(pages[tab]) if tab < len(pages) else []
        if not rows:
            return None
        i = max(0, min(self.swiper.idx, len(rows) - 1))
        row = rows[i]
        if isinstance(row, (tuple, list)) and len(row) > 9:
            return row[9]
        return None

    def _emit_visible(self):
        """把“现在看的是哪台”告诉 App，托盘图标跟着它走。"""
        if self.on_visible is None:
            return
        try:
            self.on_visible(self._visible_id())
        except Exception as exc:
            diag.note("ui.visible", "同步托盘图标失败", exc)

    def load_settings(self):
        """首次按条目结构建行，之后只更新值——重建会让开关动画跳帧。"""
        items = list(self.settings_provider() or [])
        # 分组标题没有 key、版本行没有变化，结构判定得把它们算进去，
        # 否则“恢复默认”这类只改 label 的提示不会重建
        keys = [(it.get("key"), it.get("kind", "action"),
                 it.get("label") if it.get("kind") == "group" else None,
                 it.get("value") if it.get("kind") == "info" else None)
                for it in items]
        if keys != self._keys:
            self._keys = keys
            while self._sl.count():
                it = self._sl.takeAt(0)
                w = it.widget()
                if w is not None:
                    w.setParent(None)      # 先摘下来，别等事件循环回收时还挡着
                    w.deleteLater()
            self._rows = []
            for item in items:
                row = SettingRow(item, self.settings_cb)
                self._sl.addWidget(row)
                self._rows.append(row)
            self._sl.addStretch()          # 不满屏时把行压在顶部
        else:
            for row, item in zip(self._rows, items):
                row.update_item(item)

    def retint(self):
        """换配色后的就地换肤：图标按新色重渲染、关闭键换字形，
        样式表由 ui.apply_theme() 统一重贴。控件一个都不重建。"""
        for btn, kind in ((getattr(self, "gear", None), "gear"),
                          (getattr(self, "back", None), "left")):
            if btn is not None:
                btn.set_kind(kind, INK)
        cb = getattr(self, "close_btn", None)
        if cb is not None:
            cb.retint(INK)
        self.refresh()          # 卡片里的图标、电量配色跟着新 token 走一遍

    def set_pods_cb(self, cb):
        """耳机卡的三维电量回调：传 dev_id，返回 {left,right,case,...} 或 None。

        存到 Swiper 上（卡片是它管的），下次重排卡片就会带上。这里不主动
        refresh：App 构造到一半时 pages() 还没准备好，调用会踩空。
        """
        self.swiper.pods_cb = cb

    def refresh(self):
        pages = self.rows_provider() or []
        tab = self.seg.idx
        rows = list(pages[tab]) if tab < len(pages) else []
        if not rows:
            rows = [self._empty_row(tab)]     # 这一类一台都没接：一张提示卡，不占位
        # 记着的页码可能比现在卡还多（两张变一张、设备被隐藏），先夹回有效范围，
        # 否则圆点的选中位落在不存在的卡上，整行只剩一个灰点
        idx = max(0, min(self.tab_idx[tab], len(rows) - 1))
        self.tab_idx[tab] = idx
        dragging = self.swiper._drag is not None
        self.swiper.set_rows(rows)
        settled = not dragging and \
            self.swiper.anim.state() != QPropertyAnimation.Running
        if settled:
            self.swiper.set_index(idx)
        # 圆点行常驻：只有一张卡时它就是一枚居中的短横线（1/1）
        has_cards = len(rows) > 0
        self.pips.setVisible(has_cards and self.mode == "device")
        if has_cards and settled:      # 拖动/翻页中不抢圆点
            self.pips.set_state(len(rows), idx)
        # 卡片这一页是耳机（更高）还是普通，窗口高度跟着算
        self._base_h = self._base0 + (self.swiper.height() - TILE_H)
        self._apply_height()
        if self.mode == "settings":
            self.load_settings()
        self._sync_anim()
        self._emit_visible()

    def hold_away(self, on):
        """开/关小窗时喊一声：开着就别判“点外面”。"""
        self._hold = bool(on)
        if on:
            self._away.stop()
        elif self.isVisible():
            self._away_armed = time.time() + 0.25
            self._away.start()

    def _sync_anim(self):
        """有充电的卡就开表，没有就停：不为静态界面白烧 CPU。"""
        busy = self.swiper.isVisible() and any(
            t.wants_anim() for t in self.swiper.cards)
        if busy and self.isVisible():
            if not self._anim.isActive():
                self._anim.start()
        elif self._anim.isActive():
            self._anim.stop()

    def _anim_tick(self):
        if not self.isVisible() or not self.swiper.isVisible():
            self._anim.stop()
            return
        moved = False
        for t in self.swiper.cards:
            if t.step_anim():
                moved = True
        if not moved:
            self._anim.stop()

    def _empty_row(self, tab):
        """这一类没设备时的提示卡：不冒充某台设备，也不带 ⋯ 菜单。"""
        kinds = {0: ("没有设备", "接入后自动出现在这里", "mouse"),
                 1: ("没有键盘", "有线键盘接上就会显示连接方式", "kb"),
                 2: ("没有耳机", "支持电量的耳机才会显示百分比", "hs"),
                 3: ("没有手柄", "接上手柄后显示电量", "pad")}
        label, model, kind = kinds.get(tab, kinds[0])
        label, model = T(label), T(model)
        return (label, model, None, False, False, kind, None, 0, "", None,
                True, False)

    def begin_rename(self, dev_id):
        """让当前那张卡原地改名。双击卡片、或菜单里点「重命名」都走这里。"""
        if self.on_rename is None:
            return
        for t in self.swiper.cards:
            if t.dev_id == dev_id:
                self._editing_card = t
                t.rename_cb = self.on_rename
                t.on_edit_end = self._rename_finished
                # 面板平时是 NOACTIVATE，收不到键盘；编辑这一会儿先摘掉
                self.begin_edit()
                if not t.begin_rename():
                    self._editing_card = None
                    self.end_edit()
                else:
                    # 点输入框以外的任何地方都算改完（不光是卡片外面）。
                    # QLabel / 圆环这些控件不抢焦点，只靠 editingFinished 收不到，
                    # 所以编辑期间在应用层看一眼鼠标按下。
                    QApplication.instance().removeEventFilter(self)
                    QApplication.instance().installEventFilter(self)
                return

    def _rename_finished(self):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._editing_card = None
        self.end_edit()

    def _commit_edit(self):
        t = self._editing_card
        if t is not None:
            t._commit_rename()

    def eventFilter(self, obj, ev):
        """改名期间：鼠标按到输入框以外的任何地方，先落字再放行这次点击。

        只靠 QLineEdit 的 editingFinished 不够：点卡片上的名字、图标、圆环
        都是不抢焦点的控件，焦点还在输入框里，editingFinished 不会发。
        """
        if self._editing_card is not None and ev.type() == QEvent.MouseButtonPress:
            edit = self._editing_card.edit
            inside = obj is edit or (isinstance(obj, QWidget)
                                     and edit.isAncestorOf(obj))
            if not inside:
                self._commit_edit()
        return super().eventFilter(obj, ev)

    def _device_menu(self, dev_id, global_pos, order_key=None, kind_hint=None):
        if self.on_menu:
            self.on_menu(dev_id, global_pos, order_key, kind_hint)

    def contextMenuEvent(self, ev):
        if self.mode == "device" and self.on_context:
            self.on_context(ev.globalPos())
            ev.accept()
            return
        super().contextMenuEvent(ev)

    def _apply_height(self):
        """设备页固定 272（圆点行常驻），设置页也是 272，全局一个高度。"""
        if self.mode in ("settings", "scan", "history"):
            h = SET_H if self.mode != "history" else HIST_H
        else:
            h = self._base_h + PIPS_EXTRA
        if h == self._h:
            return
        dh = h - self._h
        self._h = h
        self.setFixedSize(W, h)
        if self.isVisible() and dh:
            # 面板贴着托盘往上长：高度变了底边不能动，否则会往下盖住任务栏；
            # 屏幕矮的时候再夹一下，别冲出顶边
            geo = QApplication.primaryScreen().availableGeometry()
            y = max(geo.top() + 8, self.y() - dh)
            self.move(self.x(), y)
        self._round_region()        # 区域不会自动跟着尺寸走，得重新裁一次

    def busy(self):
        """页签动画/翻页动画/白纱还在跑？跑着就别在 UI 线程插一次 16ms 的读数。"""
        try:
            return any(a.state() == QPropertyAnimation.Running
                       for a in (self.seg.anim, self.swiper.anim,
                                 self.swiper._veil_anim))
        except AttributeError:
            return False

    def show_at(self, anchor, animate=True):
        if self.mode in ("scan", "settings"):
            # 上次停在扫描/设置页：再点开先回设备页（设置是二级页，不该被记住）
            self.mode = "device"
            self._sync_views()
        self.refresh()
        h = self._h
        self.setFixedSize(W, h)
        geo = QApplication.primaryScreen().availableGeometry()
        x = anchor.x() + anchor.width() // 2 - W // 2
        y = anchor.y() - h + 6
        x = max(geo.left() + 8, min(x, geo.right() - W - 8))
        y = max(geo.top() + 8, min(y, geo.bottom() - h - 8))
        self.move(x, y + (12 if animate else 0))
        self.setWindowOpacity(0.0 if animate else 1.0)
        self.show()
        # 绝不抢焦点：游戏里鼠标键盘都不该被打断
        self._make_noactivate()
        self._topmost()
        self._round_region()            # 整窗裁成圆角，和卡片圆角对齐
        # 弹出后 400ms 内不判“点外面”：点托盘的那一下就在面板外，
        # 不挡掉的话会刚出来就被自己收回去
        self._away_armed = time.time() + 0.4
        self._away.start()
        if self.on_open is not None:
            self.on_open()          # 先让窗口出来，再立刻取一次实时数据
            self.refresh()
        self._sync_anim()
        if animate:
            # WinUI 进场：位移 250ms（cubic-bezier(0,0,0,1)）+ 淡入 167ms，
            # 位移比淡入长一点，收尾更稳
            self.anim.stop()
            self.anim.setDuration(MS_NORMAL)
            self.anim.setEasingCurve(_curve("enter"))
            self.anim.setStartValue(QPoint(x, y + 12))
            self.anim.setEndValue(QPoint(x, y))
            self.fade.stop()
            self.fade.setDuration(MS_FAST)
            self.fade.setEasingCurve(_curve("linear"))
            self.fade.setStartValue(0.0)
            self.fade.setEndValue(1.0)
            self.anim.start()
            self.fade.start()

    def _round_region(self):
        """用窗口区域把整窗裁成圆角。

        CreateRoundRectRgn 吃的是**物理像素**，而 self.width()/height() 是
        逻辑像素。100% 缩放时两者相等，所以一直没暴露；125%/150%/200% 缩放
        时区域只有窗口的 1/1.25、2/3、1/2，右半边和下边被整块裁掉——表现
        就是页签「耳机」和右侧电量数字被一条竖线切掉。半径同样要按比例放大，
        否则高缩放下圆角会显得只有一半。"""
        try:
            gdi = ctypes.windll.gdi32
            user32 = ctypes.windll.user32
            hwnd = int(self.winId())
            ratio = self.devicePixelRatioF() or 1.0
            w = int(round(self.width() * ratio))
            h = int(round(self.height() * ratio))
            # 半径比画出来的圆角大 2px：裁切线落在已上色区域里，角上不露白线
            d = int(round((GLASS_R + 2) * 2 * ratio))
            rgn = gdi.CreateRoundRectRgn(0, 0, w + 1, h + 1, d, d)
            user32.SetWindowRgn(hwnd, rgn, True)
        except Exception as exc:
            diag.note("ui.round", "窗口圆角裁剪失败", exc)

    def changeEvent(self, ev):
        """DPI 变了（拖到另一块屏幕、改缩放）：区域是按物理像素建的，得重建。"""
        if ev.type() == QEvent.DevicePixelRatioChange:
            self._round_region()
        super().changeEvent(ev)

    def keyPressEvent(self, ev):
        """Esc 收起面板（在扫描页先退回设置页）；其余交给默认处理。"""
        if ev.key() == Qt.Key_Escape:
            if self.mode == "scan":
                self.close_scan()
            else:
                self.hide_anim()
            ev.accept()
            return
        super().keyPressEvent(ev)

    def begin_edit(self):
        """让数字框能打字：临时摘掉 WS_EX_NOACTIVATE 再提到前台。
        只有真的点了数字框才走到这儿，平时一律不抢焦点。
        前台锁（Windows 的 foreground lock）偶尔会挡住 SetForegroundWindow，
        这时用 AttachThreadInput 借一下前台线程的输入队列，成功率才稳。"""
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            ex = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, ex & ~0x08000000)
            user32.SetForegroundWindow(hwnd)
            if user32.GetForegroundWindow() != hwnd:
                fg = user32.GetForegroundWindow()
                tid_fg = user32.GetWindowThreadProcessId(fg, None)
                tid_me = ctypes.windll.kernel32.GetCurrentThreadId()
                user32.AttachThreadInput(tid_me, tid_fg, True)
                user32.SetForegroundWindow(hwnd)
                user32.SetFocus(hwnd)
                user32.AttachThreadInput(tid_me, tid_fg, False)
        except Exception as exc:
            diag.note("ui.foreground", "抢前台失败", exc)
        self.activateWindow()

    def end_edit(self):
        """输入结束，把 NOACTIVATE 挂回去，继续不打扰前台窗口。"""
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            ex = user32.GetWindowLongW(hwnd, -20)
            user32.SetWindowLongW(hwnd, -20, ex | 0x08000000)
        except Exception as exc:
            diag.note("ui.end_edit", "恢复 NOACTIVATE 失败", exc)

    def _make_noactivate(self):
        """给窗口加 WS_EX_NOACTIVATE：弹出时不抢焦点，也不改前台窗口。"""
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            WS_EX_TOOLWINDOW = 0x00000080
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE,
                                  ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
            self._no_activate_done = True
        except Exception as exc:
            diag.note("ui.noactivate", "设置 NOACTIVATE 失败", exc)

    def _topmost(self):
        """置顶但不激活（SWP_NOACTIVATE），等效 ShowWindow(SW_SHOWNA)。"""
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            HWND_TOPMOST = -1
            SWP_NOMOVE, SWP_NOSIZE = 0x0002, 0x0001
            SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0010, 0x0040
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
                                | SWP_SHOWWINDOW)
        except Exception as exc:
            diag.note("ui.topmost", "窗口置顶失败", exc)

    def _check_away(self):
        """点面板外面就收起。NOACTIVATE 窗口没有失活事件，只能自己盯鼠标。

        认的是 GetAsyncKeyState 的最低位（“上次查询以来按过没有”），
        不是“此刻按着”——快点点一下（<120ms 按下即松）也能抓到；
        按住拖动时该位只在按下的那一下置位，手滑出面板也不会误收。
        """
        if not self.isVisible():
            self._away.stop()
            return
        if self._hold:                  # 小窗开着：它在面板外面，别误收
            return
        try:
            state = ctypes.windll.user32.GetAsyncKeyState(0x01) & 0xFFFF
        except Exception as exc:                       # 极端环境拿不到按键状态
            diag.note("ui.away", "读取鼠标按键失败，停掉点外收起", exc)
            self._away.stop()
            return
        if not (state & 0x0001):                       # 这 120ms 内没按过左键
            return
        if time.time() < self._away_armed:
            return
        # 菜单弹出时光标在菜单里，但菜单不属于面板：这时的点击要放过去
        if QApplication.activePopupWidget() is not None:
            return
        if self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            return
        if self._editing_card is not None:
            # 正在原地改名：点面板外面按惯例算“保存”，然后照常收起
            self._commit_edit()
            if not self.isVisible():
                return
        self.hide_anim()

    def hide_anim(self):
        if not self.isVisible():
            return
        self._away.stop()
        self._anim.stop()
        self.last_hide = time.time()
        self._commit_edit()             # 还开着输入框就先落字，再关窗
        self.end_edit()                 # 关窗时别把 NOACTIVATE 的改动留下
        end = self.pos() + QPoint(0, 10)
        self.anim.stop()
        # WinUI 退场：167ms，cubic-bezier(0,0,0,1)；淡出只要 83ms
        self.anim.setDuration(MS_FAST)
        self.anim.setEasingCurve(_curve("exit"))
        self.anim.setStartValue(self.pos())
        self.anim.setEndValue(end)
        self.fade.stop()
        self.fade.setDuration(MS_FADE)
        self.fade.setEasingCurve(_curve("linear"))
        self.fade.setStartValue(self.windowOpacity())
        self.fade.setEndValue(0.0)
        self.fade.finished.connect(self._after_hide)
        self.anim.start()
        self.fade.start()

    def _after_hide(self):
        try:
            self.fade.finished.disconnect(self._after_hide)
        except (RuntimeError, TypeError) as exc:
            diag.note("ui.fade", "断开淡出回调失败", exc)
        self.hide()
        if self.on_hide is not None:
            self.on_hide()



def _draw_comet(p, rect, th, head_deg, span_deg):
    """沿圆弧画一段“彗尾”：头亮、尾淡。

    参考 Apple Watch 圆环 / MKRingProgressView 的做法：把弧描成一条有厚度
    的路径（round cap），再用锥形渐变填充——头在 0°、尾在 span°，alpha 递减。
    比自己堆几十段小弧平滑，也不会有分段亮斑。
    """
    if span_deg <= 0.2:
        return
    tail = head_deg + span_deg
    path = QPainterPath()
    path.arcMoveTo(rect, tail)
    path.arcTo(rect, tail, -span_deg)
    def outline(width, alpha):
        st = QPainterPathStroker()
        st.setWidth(width)
        st.setCapStyle(Qt.RoundCap)
        grad = QConicalGradient(rect.center(), head_deg)
        grad.setColorAt(0.0, QColor(255, 255, 255, alpha))
        grad.setColorAt(min(0.999, span_deg / 360.0),
                        QColor(255, 255, 255, 0))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        return st.createStroke(path), grad

    p.save()
    p.setPen(Qt.NoPen)
    # 先铺一层宽一点、很淡的外晕，再压亮芯：5px 的环上单画高光太不明显
    halo, grad_a = outline(th + 4.0, 46)
    p.setBrush(grad_a)
    p.drawPath(halo)
    core, grad_b = outline(th, 238)
    p.setBrush(grad_b)
    p.drawPath(core)
    p.restore()


class Ring(QWidget):
    """设备卡的圆形电量：粗环 + 环内百分比 + 环下说明（剩余时间）。

    和耳机卡的三环同一套画法（Qt arc、圆头、12 点起顺时针），
    鼠标 / 键盘 / 手柄 / 耳机放在一起是同一个视觉体系。
    没电量（pct=None）就只画灰环加破折号，不摆假数字。
    """

    D = 62
    TH = 5.0
    TAIL = 13

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pct = None
        self.charging = False
        self.tail = ""
        self.ink = INK2
        self.dim = False
        self.phase = 0.0        # 充电扫光的相位（0–1），由面板的动画计时器推进
        self.setFixedSize(self.D, self.D + self.TAIL)
        self.hide()

    def set_state(self, pct, charging=False, tail="", ink=None, dim=False):
        self.pct = pct
        self.charging = bool(charging)
        self.tail = tail or ""
        self.ink = ink or INK
        self.dim = bool(dim)
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.TH / 2.0, self.TH / 2.0,
                      self.D - self.TH, self.D - self.TH)
        color = QColor(self.ink)
        if self.dim:                 # 休眠：整环压到半透明，一眼看出不是实时值
            color.setAlpha(105)
        track = QColor(GREEN) if self.charging else QColor(TRACK)
        if self.charging:
            track.setAlpha(58)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(track, self.TH))
        p.drawEllipse(rect)
        if self.pct is not None:
            pen = QPen(color, self.TH)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(rect, 90 * 16, -int(self.pct * 3.6 * 16))
            if self.charging and not self.dim and self.pct:
                # 充电：彗尾沿已充的弧往前推，头亮尾淡。没充电/没读数时不画。
                deg = self.pct * 3.6
                span = max(8.0, min(72.0, deg * 0.55, deg))
                run = max(0.0, deg - span)
                head = 90 - (self.phase % 1.0) * run
                _draw_comet(p, rect, self.TH - 1.0, head, span)
        f = QFont()
        f.setPixelSize(16 if self.pct is not None else 15)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(color)
        p.drawText(rect, Qt.AlignCenter,
                   "--" if self.pct is None else f"{int(self.pct)}%")
        if self.tail:
            f2 = QFont()
            f2.setPixelSize(9)
            p.setFont(f2)
            p.setPen(QColor(INK2))
            p.drawText(QRectF(0, self.D + 1, self.D, self.TAIL),
                       Qt.AlignHCenter | Qt.AlignTop, self.tail)
        p.end()


class PodsRow(QWidget):
    """耳机卡的三个环：左耳 / 右耳 / 盒子，环下是百分比（照 iOS 浮层的排版）。

    环用 Qt 原生 arc 画：粗环、圆头、12 点起顺时针，缺口留白——和 iPhone
    电量浮层一个画法。环里的图形全部纯黑：L / R 是字母，盒子用 Tabler
    Icons 的 device-airpods-case（MIT）。数据缺哪一路就是灰环加破折号。
    """

    D = 44
    GAP = 18
    TH = 4.0
    _LABEL = 15

    _case_cache = {}         # 盒子图标按配色各渲一次（浅色黑、深色白）

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data = None
        self.phase = 0.0        # 三环共用同一个相位，充电扫光一起走
        self.setFixedSize(self.D * 3 + self.GAP * 2, self.D + self._LABEL)
        self.hide()

    def set_data(self, data):
        self.data = data
        self.setVisible(bool(data))
        self.update()

    @classmethod
    def _case_icon(cls, ink):
        pm = cls._case_cache.get(ink)
        if pm is not None:
            return pm
        pm = QPixmap(40, 40)
        pm.fill(Qt.transparent)
        try:
            path = os.path.join(_UI_ICON_DIR, "device-airpods-case.svg")
            txt = open(path, encoding="utf-8").read()
            txt = txt.replace("currentColor", ink)
            r = QSvgRenderer(QByteArray(txt.encode("utf-8")))
            p = QPainter(pm)
            r.render(p)
            p.end()
        except Exception as exc:
            diag.note("ui.pods", "盒子图标读不到", exc)
        cls._case_cache[ink] = pm
        return pm

    def paintEvent(self, _ev):
        if not self.data:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        for i, key in enumerate(("left", "right", "case")):
            x = i * (self.D + self.GAP)
            rect = QRectF(x + self.TH / 2.0, self.TH / 2.0,
                          self.D - self.TH, self.D - self.TH)
            pct = self.data.get(key)
            charging = bool(self.data.get(key + "_charging"))

            # 底环：充电时淡绿（一眼看出在充），其余浅灰
            track = QColor(GREEN) if charging else QColor(TRACK)
            if charging:
                track.setAlpha(58)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(track, self.TH))
            p.drawEllipse(rect)

            if pct is not None:
                pen = QPen(QColor(level_color(pct, charging)), self.TH)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.drawArc(rect, 90 * 16, -int(pct * 3.6 * 16))
                if charging:
                    deg = pct * 3.6
                    span = max(6.0, min(52.0, deg * 0.6, deg))
                    run = max(0.0, deg - span)
                    head = 90 - (self.phase % 1.0) * run
                    _draw_comet(p, rect, self.TH - 0.8, head, span)

            # 环内图形：纯黑（不用灰），L / R 用字母，盒子用 Tabler 图标
            if key == "case":
                pm = self._case_icon(INK)
                p.drawPixmap(int(rect.center().x()) - 9,
                             int(rect.center().y()) - 10, 18, 18, pm)
            else:
                f = QFont()
                f.setPixelSize(15)
                f.setWeight(QFont.DemiBold)
                p.setFont(f)
                p.setPen(QColor(INK))
                p.drawText(rect, Qt.AlignCenter,
                           "L" if key == "left" else "R")

            # 环下百分比：13px，颜色跟环同色（和设备卡一套规则）
            f2 = QFont()
            f2.setPixelSize(13)
            f2.setWeight(QFont.DemiBold)
            p.setFont(f2)
            if pct is None:
                p.setPen(QColor(INK2))
                label = "—"
            else:
                # 和设备卡一样：低电红、20–45 琥珀、其余绿；充电不覆盖分档，
                # 免得出现“红环里一个绿字”
                p.setPen(QColor(level_color(pct, charging)))
                label = f"{int(pct)}%"
            p.drawText(QRectF(x, self.D + 1, self.D, self._LABEL),
                       Qt.AlignHCenter | Qt.AlignTop, label)
        p.end()

    def any_charging(self):
        """三只里有任意一只在充电：动画计时器才需要跑。"""
        if not self.data:
            return False
        return any(self.data.get(k + "_charging")
                   for k in ("left", "right", "case"))


class SortSheet(QWidget):
    """调设备顺序：竖着的一列，按住行上下拖，松手就生效。

    设备页是一张一张翻的轮播：在卡上横拖会跟翻页抢手势，一屏又只看得见
    一张，拖到哪儿根本看不出来。竖向列表是拖排序最稳的形态，排序本身交给
    Qt 自带的 InternalMove，不用自己算碰撞。
    """

    W = 300

    def __init__(self, items, on_done):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool |
                         Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.on_done = on_done
        self.on_close = None
        self._done = False

        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(10, 10, 10, 10)
        card = QFrame()
        card.setObjectName("sortCard")
        card.setStyleSheet(
            f"#sortCard{{background:{CARD};border:1px solid {TRACK};"
            "border-radius:18px;}}")
        wrap.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(8)
        title = QLabel(T("调整顺序"))
        themed(title, "color:{INK};font-size:12px;font-weight:600;")
        lay.addWidget(title)
        hint = QLabel(T("按住行上下拖 · 默认按注册顺序"))
        themed(hint, "color:{INK2};font-size:11px;")
        lay.addWidget(hint)

        self.list = QListWidget()
        self.list.setDragEnabled(True)
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setDefaultDropAction(Qt.MoveAction)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setFixedHeight(min(len(items), 6) * 34 + 8)
        self.list.setStyleSheet(
            f"QListWidget{{background:{SEG};border:none;border-radius:12px;"
            "padding:4px;outline:none;}"
            f"QListWidget::item{{background:{CARD};border-radius:8px;"
            f"margin:2px 0px;padding-left:10px;color:{INK};font-size:12px;}}"
            f"QListWidget::item:selected{{background:{CARD};color:{INK};}}"
            f"QListWidget::item:hover{{background:{HOVER};}}")
        for dev, label in items:
            it = QListWidgetItem("≡   " + label)
            it.setData(Qt.UserRole, dev)
            it.setSizeHint(QSize(0, 30))
            self.list.addItem(it)
        lay.addWidget(self.list)

        row = QHBoxLayout()
        row.addStretch()
        ok = QPushButton(T("完成"))
        ok.setCursor(Qt.PointingHandCursor)
        ok.setStyleSheet(
            "QPushButton{background:%s;border:none;border-radius:9px;"
            "padding:6px 16px;color:#FFFFFF;font-size:12px;font-weight:600;}"
            "QPushButton:hover{background:#0A84FF;}" % FOCUS)
        ok.clicked.connect(self._ok)
        row.addWidget(ok)
        lay.addLayout(row)

        self.setFixedWidth(self.W)
        self.adjustSize()

    def _ok(self):
        if self._done:
            return
        self._done = True
        ids = [self.list.item(i).data(Qt.UserRole)
               for i in range(self.list.count())]
        self.close()
        if self.on_done:
            self.on_done(ids)

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(ev)

    def closeEvent(self, ev):
        super().closeEvent(ev)
        if self.on_close is not None:
            self.on_close()


class UpdateDownloadThread(QThread):
    """后台下载更新包，进度通过信号回 UI 线程。"""

    progress = Signal(int, int)
    done = Signal(bool, str)

    def __init__(self, info, dest_dir, parent=None):
        super().__init__(parent)
        self.info = info
        self.dest_dir = dest_dir
        self.cancel = threading.Event()

    def stop(self):
        self.cancel.set()

    def run(self):
        try:
            got = updater.download_release(
                self.info, self.dest_dir,
                progress=lambda done, total: self.progress.emit(done, total),
                cancel=self.cancel)
            self.done.emit(True, got.get("path") or "")
        except Exception as exc:
            self.done.emit(False, str(exc))


class UpdateDialog(QDialog):
    """发现新版本：说明更新内容，下载校验后静默安装并自动重启。"""

    def __init__(self, parent, info, current, dest_dir, on_skip=None):
        super().__init__(parent)
        self.info = info
        self.current = current
        self.dest_dir = dest_dir
        self.on_skip = on_skip
        self._thread = None
        self._done = False

        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint |
                            Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setFixedWidth(480)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        card = QFrame()
        card.setObjectName("updateCard")
        card.setStyleSheet(
            f"QFrame#updateCard{{background:{CARD};border:1px solid {TRACK};"
            "border-radius:18px;}}")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(17, 24, 39, 60))
        card.setGraphicsEffect(shadow)
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(26, 22, 26, 22)
        lay.setSpacing(10)

        title = QLabel(Tf("发现新版本 {tag}", tag=info.get("tag") or ""))
        themed(title, "color:{INK};font-size:19px;font-weight:700;")
        asset = next((a for a in info.get("assets") or []
                      if a.get("name", "").lower().endswith(".exe")
                      and "setup" in a.get("name", "").lower()), {})
        subtitle = QLabel(
            Tf("当前 v{cur} · 安装包 {size}", cur=current,
               size=updater.human_size(int(asset.get("size") or 0))))
        themed(subtitle, "color:{INK2};font-size:12px;")
        lay.addWidget(title)
        lay.addWidget(subtitle)

        notes = _clean_notes(info.get("notes") or "")
        if notes:
            box = QTextBrowser()
            box.setPlainText(notes)
            box.setFixedHeight(112)
            box.setStyleSheet(
                f"QTextBrowser{{background:{SEG};border:none;border-radius:10px;"
                f"padding:8px 10px;color:{INK2};font-size:12px;}}")
            lay.addWidget(box)

        self.skip_box = QCheckBox(T("以后不再提示这个版本"))
        themed(self.skip_box, "QCheckBox{{color:{INK2};font-size:12px;}}"
              "QCheckBox::indicator{{width:15px;height:15px;}}")
        lay.addWidget(self.skip_box)

        self.progress_wrap = QWidget()
        pw = QVBoxLayout(self.progress_wrap)
        pw.setContentsMargins(0, 0, 0, 0)
        pw.setSpacing(6)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        self.bar.setStyleSheet(
            f"QProgressBar{{background:{TRACK};border:none;border-radius:4px;}}"
            f"QProgressBar::chunk{{background:{FOCUS};border-radius:4px;}}")
        self.progress_text = QLabel("")
        themed(self.progress_text, "color:{INK2};font-size:11px;")
        pw.addWidget(self.bar)
        pw.addWidget(self.progress_text)
        self.progress_wrap.hide()
        lay.addWidget(self.progress_wrap)

        self.fail_text = QLabel("")
        self.fail_text.setWordWrap(True)
        themed(self.fail_text, "color:%s;font-size:12px;" % RED)
        self.fail_text.hide()
        lay.addWidget(self.fail_text)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch()
        self.btn_later = QPushButton(T("稍后"))
        themed(self.btn_later, "QPushButton{{background:{SEG};color:{INK};"
              "border:none;border-radius:9px;padding:7px 16px;font-size:13px;}}"
              "QPushButton:hover{{background:{HOVER};}}")
        self.btn_later.clicked.connect(self._later)
        self.btn_update = QPushButton(T("立即更新"))
        themed(self.btn_update, "QPushButton{{background:{FOCUS};color:#fff;"
              "border:none;border-radius:9px;padding:7px 18px;font-size:13px;"
              "font-weight:600;}}"
              "QPushButton:hover{{background:#0A84FF;}}"
              "QPushButton:disabled{{background:#C7D9FF;}}")
        self.btn_update.clicked.connect(self._start)
        row.addWidget(self.btn_later)
        row.addWidget(self.btn_update)
        lay.addLayout(row)

    def _remember_skip(self):
        if self.skip_box.isChecked() and self.on_skip and self.info.get("tag"):
            self.on_skip(self.info["tag"])

    def _later(self):
        if self._thread is not None:
            self._thread.stop()
            return
        self._remember_skip()
        self.reject()

    def closeEvent(self, ev):
        if self._thread is not None and self._thread.isRunning():
            self._thread.stop()
        else:
            self._remember_skip()
        super().closeEvent(ev)

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Escape:
            self._later()
            return
        super().keyPressEvent(ev)

    def _start(self):
        asset = next((a for a in self.info.get("assets") or []
                      if a.get("name", "").lower().endswith(".exe")
                      and "setup" in a.get("name", "").lower()), None)
        if asset is None:
            self._fail("发布页里没有 Setup 安装包")
            return
        self.skip_box.hide()
        self.btn_update.setEnabled(False)
        self.btn_update.setText(T("正在下载…"))
        self.btn_later.setText(T("取消"))
        self.progress_wrap.show()
        self.fail_text.hide()
        self._thread = UpdateDownloadThread(self.info, self.dest_dir, self)
        self._thread.progress.connect(self._on_progress)
        self._thread.done.connect(self._on_done)
        self._thread.start()

    def _on_progress(self, done, total):
        total = total or 1
        self.bar.setValue(min(1000, int(done * 1000 / total)))
        self.progress_text.setText(
            Tf("正在下载 {done} / {total}", done=updater.human_size(done),
               total=updater.human_size(total)))

    def _on_done(self, ok, payload):
        self._thread = None
        if not ok:
            self._fail(payload or "下载中断或被取消")
            return
        self.progress_text.setText(T("校验通过，正在安装…"))
        if not updater.run_installer(payload):
            self._fail("安装程序启动失败")
            return
        self._done = True
        QTimer.singleShot(700, QApplication.quit)

    def _fail(self, reason):
        self.btn_update.setEnabled(True)
        self.btn_update.setText(T("重试"))
        self.btn_later.setText(T("稍后"))
        self.progress_wrap.hide()
        page = self.info.get("url") or ""
        self.fail_text.setText(Tf("自动更新失败：{why}", why=reason) +
                               (f"\n{page}" if page else ""))
        self.fail_text.show()


def _clean_notes(body):
    """把 Release 说明压成纯文本，最多 7 行，去掉 Markdown 符号。"""
    lines = []
    for raw in (body or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        line = line.lstrip("-* ").replace("**", "").replace("`", "")
        if line:
            lines.append(line)
        if len(lines) >= 7:
            break
    return "\n".join(lines)


class Bubble(QWidget):
    """自绘提醒气泡：不进 Windows 通知中心，专注助手也拦不住。

    系统托盘那条 showMessage 在「专注助手」开着时会被静默吞掉，低电
    提醒就成哑炮。这里自己开一个置顶小窗，右下角弹出，5 秒后淡出。

    版式照 iOS 的通知卡：左边一枚圆角图标徽章，右边上边一行「应用名 ·
    现在」，下面是标题和正文。比原来那条 8px 小圆点 + 12px 字好认。
    """

    W = 360                # 卡片本身 340（左右各留 10px 给阴影）
    _ICON = {}             # (icon, color, size) -> QPixmap，气泡反复弹也别重画

    _KIND_ICON = {"warn": "battery-low", "ok": "bolt", "info": "plug"}
    _KIND_COLOR = {"warn": RED, "ok": GREEN, "info": INK2}

    def __init__(self, title, text, kind="warn", icon=None, parent=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool |
                         Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        accent = self._KIND_COLOR.get(kind, INK2)
        icon = icon or self._KIND_ICON.get(kind, "bolt")

        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(10, 10, 10, 10)
        card = QFrame()
        card.setObjectName("bubbleCard")
        card.setStyleSheet(
            f"#bubbleCard{{background:{CARD};border:1px solid {TRACK};"
            "border-radius:20px;}}")
        wrap.addWidget(card)

        lay = QHBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(14)

        # 图标徽章：底色是强调色的 11%，图标本身用纯强调色
        badge = QLabel()
        badge.setFixedSize(40, 40)
        bg = QColor(accent)
        badge.setStyleSheet(
            f"background:rgba({bg.red()},{bg.green()},{bg.blue()},28);"
            "border-radius:11px;")
        badge.setPixmap(self._icon_pm(icon, accent, 23))
        badge.setAlignment(Qt.AlignCenter)
        lay.addWidget(badge, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(5)
        app = QLabel("LumiBatt")
        app.setStyleSheet(f"color:{INK2};font-size:11px;font-weight:600;")
        now = QLabel(T("· 现在"))
        now.setStyleSheet(f"color:{INK2};font-size:11px;")
        head.addWidget(app)
        head.addWidget(now)
        head.addStretch()
        close = CloseButton(self._bye, box=24, icon=13, color=INK2)
        head.addWidget(close, 0, Qt.AlignTop)
        col.addLayout(head)

        t = QLabel(title)
        t.setStyleSheet(f"color:{INK};font-size:15px;font-weight:600;")
        m = QLabel(text)
        m.setStyleSheet(f"color:{INK2};font-size:12px;")
        m.setWordWrap(True)
        col.addWidget(t)
        col.addWidget(m)
        lay.addLayout(col, 1)

        eff = QGraphicsDropShadowEffect(self)
        eff.setBlurRadius(30)
        eff.setOffset(0, 8)
        eff.setColor(QColor(0, 0, 0, 60))
        card.setGraphicsEffect(eff)

        self.setFixedWidth(self.W)
        self.adjustSize()

        # 和 Win11 通知 / iOS 横幅一样：点卡片任意位置就收掉。
        # 子控件都装一层事件过滤（关闭键自己那套不装），点到文字也算。
        self._closing = False
        for w in [card] + card.findChildren(QWidget):
            if w is close or close.isAncestorOf(w):
                continue
            w.installEventFilter(self)
        card.setCursor(Qt.PointingHandCursor)

        self.fade = QPropertyAnimation(self, b"windowOpacity", self)
        self.fade.setDuration(MS_FAST)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._bye)
        self._linked = False

    @classmethod
    def _icon_pm(cls, icon, color, size):
        key = (icon, color, size)
        pm = cls._ICON.get(key)
        if pm is not None:
            return pm
        svg = SVG_TMPL.format(c=color, w=2, body=SVG_BODY.get(icon, "")).encode()
        pm = QPixmap(size * 2, size * 2)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        QSvgRenderer(QByteArray(svg)).render(p, QRectF(0, 0, size * 2, size * 2))
        p.end()
        pm.setDevicePixelRatio(2.0)
        cls._ICON[key] = pm
        return pm

    def eventFilter(self, obj, ev):
        """点一下就关：按下给一点反馈，松手开始淡出。"""
        if ev.type() == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            self.setWindowOpacity(0.85)
            return False
        if ev.type() == QEvent.MouseButtonRelease and ev.button() == Qt.LeftButton:
            self.setWindowOpacity(1.0)
            self._bye()
            return True
        return super().eventFilter(obj, ev)

    def enterEvent(self, ev):
        # 鼠标停在通知上时别倒计时——想点关闭键，不能它先自己消失
        if not self._closing:
            self._hold.stop()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        if not self._closing and self.isVisible():
            self.setWindowOpacity(1.0)
            self._hold.start(3000)
        super().leaveEvent(ev)

    def show_corner(self):
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        geo = scr.availableGeometry()
        self.move(geo.right() - self.width() - 16,
                  geo.bottom() - self.height() - 16)
        self.setWindowOpacity(0.0)
        self.show()
        self.fade.setDuration(MS_FAST)
        self.fade.setStartValue(0.0)
        self.fade.setEndValue(1.0)
        self.fade.start()
        self._hold.start(5000)

    def _bye(self):
        if self._closing:
            return
        self._closing = True
        self._hold.stop()
        self.fade.stop()
        self.fade.setDuration(MS_NORMAL)
        self.fade.setStartValue(self.windowOpacity())
        self.fade.setEndValue(0.0)
        if not self._linked:
            self.fade.finished.connect(self.close)
            self._linked = True
        self.fade.start()
