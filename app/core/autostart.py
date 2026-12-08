# -*- coding: utf-8 -*-
"""开机自启：往 HKCU\\...\\CurrentVersion\\Run 写一条命令。

和各大开源托盘项目（Windows AutoStart、PyQt-Frameless-Window 的示例、
TrafficMonitor 等）做法一致：用户级注册表，不需要管理员权限，也不碰
计划任务；关掉时只删自己那一条 value，不动别人的。
"""
from __future__ import annotations

import os
import sys
from . import diag

KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "LumiBatt"
# 改名前写下的旧值名：启动时清掉，免得开机会新旧两条一起拉起来
LEGACY_NAMES = ("PeripheralBattery",)
# app/core/autostart.py → 上三级就是项目根
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "PeripheralBatteryQt.pyw")


def command():
    """启动命令：优先 pythonw（不带黑窗），打包后就是 exe 本身。"""
    if getattr(sys, "frozen", False):
        # 带 --autostart：开机那次不弹“已启动”，只有手动点才弹
        return f'"{sys.executable}" --autostart'
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        alt = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(alt):
            exe = alt
    return f'"{exe}" "{SCRIPT}" --autostart'


def current():
    """注册表里现有的命令；没有（或读不到）返回 None。"""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return winreg.QueryValueEx(key, NAME)[0]
    except OSError:
        return None


def enabled():
    return current() is not None


def purge_legacy():
    """删掉改名前的旧启动项（PeripheralBattery），失败静默。"""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            for old in LEGACY_NAMES:
                try:
                    winreg.DeleteValue(key, old)
                except OSError:
                    pass
    except OSError:
        pass


def set_enabled(on):
    """开/关自启，成功返回 True。"""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, command())
            else:
                try:
                    winreg.DeleteValue(key, NAME)
                except FileNotFoundError as exc:
                    diag.note("autostart.del", "删注册表启动项失败", exc)
            for old in LEGACY_NAMES:
                try:
                    winreg.DeleteValue(key, old)
                except OSError:
                    pass
        return True
    except OSError:
        return False


def ensure(on=True):
    """启动时校正：路径变了（换 Python、挪目录）就重写，别留一条死命令。"""
    purge_legacy()
    cur = current()
    if not on:
        return False
    if cur != command():
        return set_enabled(True)
    return False
