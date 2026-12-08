# -*- coding: utf-8 -*-
"""罗技键盘侧回归：0x1004 unified battery、0xFF 直连槽、多槽选键盘。"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.providers.logitech import LogitechProvider  # noqa: E402


def reply(dev_idx, feat_idx, func_id, params=()):
    data = bytearray(20)
    data[0] = 0x11
    data[1] = dev_idx
    data[2] = feat_idx
    data[3] = (func_id << 4) | 0x01
    for i, value in enumerate(params):
        data[4 + i] = value
    return bytes(data)


class UnifiedFake:
    def transact(self, dev_idx, feat_idx, func, params=(), timeout=0.0):
        if feat_idx == 0x0B and func == 0x01:
            # [state of charge, level, status]；status 1=充电
            return reply(0xFF, 0x0B, 0x01, (85, 0x02, 1))


class SlotFake:
    """索引 1 是鼠标、索引 2 是键盘；模拟一个共享接收器。"""

    def transact(self, dev_idx, feat_idx, func, params=(), timeout=0.0):
        if feat_idx == 0x00 and func == 0x00:
            fid = (params[0] << 8 | params[1]) if len(params) >= 2 else 0
            feat = 0x00
            if dev_idx in (1, 2):
                if fid == 0x1000:
                    feat = 0x06
                elif fid == 0x0005:
                    feat = 0x07
            return reply(dev_idx, 0x00, 0x00, (feat, 0))
        if feat_idx == 0x07:
            if func == 0x00:
                return reply(dev_idx, 0x07, 0x00, (7,))
            if func == 0x01:
                name = b"MX Keys" if dev_idx == 2 else b"G304"
                start = int(params[0]) if params else 0
                chunk = name[start:start + 16]
                return reply(dev_idx, 0x07, 0x01,
                             tuple(chunk) + (0,) * (16 - len(chunk)))
            if func == 0x02:
                return reply(dev_idx, 0x07, 0x02, (0 if dev_idx == 2 else 3, 0))
        return None


class FullFake:
    def transact(self, dev_idx, feat_idx, func, params=(), timeout=0.0):
        if feat_idx == 0x0B and func == 0x01:
            # status 3 = 已充满（HID++ 0x1004）
            return reply(0xFF, 0x0B, 0x01, (100, 0x02, 3))


class UnifiedTests(unittest.TestCase):
    def test_reads_0x1004_and_charging(self):
        p = LogitechProvider()
        p.dev = object()
        p._ready = True
        p._dev_idx = 0xFF
        p._unified_feat = 0x0B
        p._battery_feat = 0
        p._voltage_feat = -1
        p._ch = UnifiedFake()
        got = p.read()
        self.assertIsNotNone(got)
        self.assertEqual(got.pct, 85)
        self.assertTrue(got.charging)
        self.assertEqual(got.source, "hidpp-u")

    def test_full_status_3_is_not_just_percentage(self):
        p = LogitechProvider()
        p.dev = object()
        p._ready = True
        p._dev_idx = 0xFF
        p._unified_feat = 0x0B
        p._battery_feat = 0
        p._voltage_feat = -1
        p._ch = FullFake()
        got = p.read()
        self.assertIsNotNone(got)
        self.assertEqual(got.pct, 100)
        self.assertTrue(got.charging)   # 还插着充电器
        self.assertTrue(got.full)       # 但协议明确说充满了


class SlotTests(unittest.TestCase):
    def test_prefers_keyboard_slot_by_devicetype(self):
        p = LogitechProvider()
        p.spec = {"kind": "keyboard"}
        self.assertTrue(p._bind(SlotFake()))
        self.assertEqual(p._dev_idx, 2)
        self.assertEqual(p.device_kind, "keyboard")
        self.assertEqual(p.model_name, "MX Keys")


if __name__ == "__main__":
    unittest.main()
