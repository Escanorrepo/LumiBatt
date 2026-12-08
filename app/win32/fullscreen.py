# -*- coding: utf-8 -*-
"""全屏检测：只回答“前台窗口是否真的铺满一块显示器”。

不靠进程名猜游戏，也不 hook DirectX；用 Win32 的窗口矩形和显示器矩形比对。
这样全屏独占、无边框全屏、全屏视频都能识别，最大化窗口（还留着标题栏、
任务栏）不会误判。任何异常都返回 False，绝不影响正常轮询。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os


class _RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG),
                ("right", wt.LONG), ("bottom", wt.LONG)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", _RECT),
                ("rcWork", _RECT), ("dwFlags", wt.DWORD)]


_MONITOR_DEFAULTTONEAREST = 2
_SHELL_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
}


def _class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    try:
        n = ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
        return buf.value[:n] if n else ""
    except Exception:
        return ""


def is_fullscreen(exclude_pid=None):
    """前台窗口覆盖整块显示器 >=98% 就当作全屏。"""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        if exclude_pid:
            pid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == int(exclude_pid):
                return False
        if _class_name(hwnd) in _SHELL_CLASSES:
            return False

        rect = _RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        mon = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
        if not mon:
            return False
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(mon, ctypes.byref(info)):
            return False
        mr = info.rcMonitor
        mw = max(1, mr.right - mr.left)
        mh = max(1, mr.bottom - mr.top)
        iw = max(0, min(rect.right, mr.right) - max(rect.left, mr.left))
        ih = max(0, min(rect.bottom, mr.bottom) - max(rect.top, mr.top))
        return (iw / mw) >= 0.98 and (ih / mh) >= 0.98
    except Exception:
        return False
