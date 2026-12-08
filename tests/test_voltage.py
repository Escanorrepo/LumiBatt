# -*- coding: utf-8 -*-
"""罗技 0x1001 电压兜底：只报电压的设备也要有百分比。"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.providers.logitech import (  # noqa: E402
    LogitechProvider, estimate_battery_percent)


class VoltageCurveTest(unittest.TestCase):
    def test_curve_endpoints(self):
        self.assertEqual(estimate_battery_percent(4186), 100)
        self.assertEqual(estimate_battery_percent(4300), 100)
        self.assertEqual(estimate_battery_percent(3500), 0)
        self.assertEqual(estimate_battery_percent(3000), 0)

    def test_curve_midpoints(self):
        self.assertEqual(estimate_battery_percent(3989), 80)
        self.assertEqual(estimate_battery_percent(3859), 60)
        self.assertEqual(estimate_battery_percent(3811), 50)
        self.assertEqual(estimate_battery_percent(3671), 10)

    def test_invalid_voltage(self):
        self.assertIsNone(estimate_battery_percent(0))


class _FakeChannel:
    """按 (feat, func) 回包；0x1000 不存在，只有 0x1001 电压。"""

    def __init__(self, payload=None):
        self.payload = payload or b""

    def transact(self, dev_idx, feat, func, params=(), timeout=None):
        if feat == 0x00 and func == 0x00:
            # HID++ 2.0 getFeature：两个参数是 featureId 的高/低字节，
            # 回包的 featureIndex 在第 4 字节
            fid = params[0] << 8 | params[1]
            reply = bytearray(20)
            if fid == 0x1001:
                reply[4] = 0x0C
            return bytes(reply)
        if feat == 0x0C and func == 0x00:
            return self.payload
        return None


class VoltageFallbackTest(unittest.TestCase):
    def test_bind_accepts_voltage_only_device(self):
        p = LogitechProvider()
        self.assertTrue(p._bind(_FakeChannel()))
        self.assertEqual(p._voltage_feat, 0x0C)
        self.assertEqual(p._battery_feat, 0)

    def test_read_uses_voltage_and_charging_bit(self):
        p = LogitechProvider()
        p.dev = object()               # 假装已绑定；read 只看是不是 None
        p._ready = True
        p._dev_idx = 0x01
        p._battery_feat = 0
        p._voltage_feat = 0x0C
        # 0x0F95 = 3989mV → 80%；flags bit7 = 充电中
        p._ch = _FakeChannel(bytes([0x11, 0x01, 0x0C, 0x00,
                                    0x0F, 0x95, 0x80]))
        got = p.read()
        self.assertIsNotNone(got)
        self.assertEqual(got.pct, 80)
        self.assertTrue(got.charging)
        self.assertEqual(got.source, "hidpp-mv")
        self.assertIn("3989mV", got.raw)

    def test_voltage_deadband_keeps_last_percent(self):
        p = LogitechProvider()
        p.dev = object()
        p._ready = True
        p._dev_idx = 0x01
        p._battery_feat = 0
        p._voltage_feat = 0x0C
        p._ch = _FakeChannel(bytes([0x11, 0x01, 0x0C, 0x00,
                                    0x0F, 0x95, 0x00]))
        first = p.read()
        # 3986mV 仍在 80% 附近，1% 死区不该让数字跳
        p._ch = _FakeChannel(bytes([0x11, 0x01, 0x0C, 0x00,
                                    0x0F, 0x92, 0x00]))
        second = p.read()
        self.assertEqual(first.pct, second.pct)


if __name__ == "__main__":
    unittest.main()
