# -*- coding: utf-8 -*-
"""认设备、认连接方式，不读电量。

三模键鼠在 HID 上的差别只在实例路径和产品名：

  * 蓝牙 —— 路径是 HID-over-GATT 的 ``{00001812-…}`` 集合（或 BTHENUM/BTHLE 实例）；
  * 2.4G —— USB 上挂着的是“接收器”产品（Receiver / Dongle / 2.4G / Wireless）；
  * 有线 —— 其余 USB 直连。

这类设备（例如 MCHOSE Jet75-II）既没有 0xFFxx 厂商通道，也没有 0x0006
电池页，Windows 侧也不给它建 Battery 设备，所以电量就是读不到。
这里只出“是什么设备 + 怎么连的”，绝不编一个百分比出来。

枚举走 SetupAPI，21 个节点约 10ms；结果缓存 1.5 秒，插拔时由
``invalidate()`` 立刻作废（WM_DEVICECHANGE → 重扫）。
"""
from __future__ import annotations

import re
import time

from app.win32 import hid

WIRED = "有线"
WIRELESS_24G = "2.4G"
BLUETOOTH = "蓝牙"

_RANK = {WIRED: 0, WIRELESS_24G: 1, BLUETOOTH: 2}

# 蓝牙 HID 的实例路径：HOGP 集合 GUID，或 BTHENUM/BTHLE 前缀
_BT = re.compile(r"\{00001812|bthhenum|bthle", re.I)
# 接收器产品名：这类名字出现在 USB 上，说明走的是 2.4G 而不是直连
_DONGLE = re.compile(r"receiver|dongle|2\.?4g|wireless|8k dongle", re.I)
# 这些产品不是键盘：鼠标、触控板、笔、手柄（部分三模键盘会顺带暴露鼠标集合，
# 但产品名不会是它们的名字）
_NOT_KEYBOARD = re.compile(
    r"mouse|dongle|touchpad|touch ?pad|touch ?screen|pen|digitizer|gamepad|"
    r"xbox|joystick|consumer control", re.I)

_cache = {"at": 0.0, "rows": []}


def invalidate():
    """设备树变了，下次 scan 一定重新枚举。"""
    _cache["at"] = 0.0


def transport_of(path, product):
    if _BT.search(path or ""):
        return BLUETOOTH
    if _DONGLE.search(product or ""):
        return WIRELESS_24G
    return WIRED


def _iface_of(path):
    """从实例路径里取接口号：``&MI_01&Col04`` → ``MI_01``，没有则是空串。

    一把鼠标常常在**同一个接口**里再挂一个 usage=6 的键盘集合（宏键、多媒体键），
    不区分接口的话它会被当成键盘。组合接收器则是键盘/鼠标各占一个接口。
    """
    m = re.search(r"mi_(\d{2})", path or "", re.I)
    return f"MI_{m.group(1)}" if m else ""


def scan_keyboards(exclude=(), max_age=1.5):
    """枚举键盘类设备。

    返回 ``[{vendor, product, transport, vid, pid}]``：

      * vendor —— 厂商名（``MCHOSE``），卡片第一行（黑体）用它；
      * product —— 产品名（``Jet75-II``），卡片第二行（小字）用它；
      * transport —— ``有线`` / ``2.4G`` / ``蓝牙``。

    ``exclude`` 是已知设备的 ``(vid, pid)`` 集合：接收器常常同时暴露键盘集合，
    按配置排除掉，免得鼠标的接收器被当成一把键盘。
    """
    now = time.monotonic()
    if now - _cache["at"] < max_age:
        return list(_cache["rows"])

    try:
        devices = hid.enumerate_hid()
    except OSError:
        devices = []
    except Exception:                 # SetupAPI 偶发驱动层报错，不能拖垮界面
        devices = []

    # 主接口（MI_00，没有 MI 就是唯一接口）是鼠标的，整台设备按鼠标算：
    # 它的键盘集合只是宏键/多媒体键。组合接收器正好相反——MI_00 是键盘。
    mouse_primary = set()
    for dev in devices:
        if dev.usage_page == 0x0001 and dev.usage == 0x0002:
            if _iface_of(dev.path) in ("MI_00", ""):
                mouse_primary.add((dev.vid, dev.pid))

    picked = {}
    for dev in devices:
        # 只看标准键盘集合（usage page 1 / usage 6）
        if dev.usage_page != 0x0001 or dev.usage != 0x0006:
            continue
        label = (dev.product or "").strip()
        if not label or _NOT_KEYBOARD.search(label):
            continue
        if (dev.vid, dev.pid) in set(exclude):
            continue
        if (dev.vid, dev.pid) in mouse_primary:
            continue              # 主接口是鼠标 → 整台设备是鼠标
        transport = transport_of(dev.path, label)
        key = (dev.vid, dev.pid, label)
        old = picked.get(key)
        # 一把键盘会拆出好几个集合，也可能三种模式同时在位：有线 > 2.4G > 蓝牙
        if old is None or _RANK[transport] < _RANK[old["transport"]]:
            picked[key] = {
                "vendor": (dev.manufacturer or "").strip(),
                "product": label,
                "transport": transport,
                "vid": dev.vid,
                "pid": dev.pid,
            }

    rows = sorted(picked.values(),
                  key=lambda r: (_RANK[r["transport"]],
                                 (r["vendor"] or r["product"]).lower()))
    _cache.update(at=now, rows=rows)
    return list(rows)
