# -*- coding: utf-8 -*-
"""休眠 / 充电互斥 + ATK 防抖的回归测试（不需要真设备）。"""
from __future__ import annotations

import os
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.core.device import Reading, Runtime  # noqa: E402
from app.providers.atk import AtkProvider      # noqa: E402


class _Prov:
    def __init__(self, reading):
        self.reading = reading

    def read(self):
        return self.reading


def _runtime(reading):
    rt = Runtime({"id": "auto_test", "label": "测试鼠标"}, _Prov(reading))
    rt.pct = 50
    rt.charging = True
    rt.online = True
    rt.poll(100.0)
    return rt


class SleepChargingTest(unittest.TestCase):
    def test_hold_while_charging_is_awake(self):
        """充电时读到沿用值：是充电态，不算休眠。"""
        rt = _runtime(Reading(50, charging=True, source="atk-hold"))
        self.assertFalse(rt.slept)

    def test_hold_unplugged_is_sleep(self):
        """没充电又读不到新值：这才是真的睡了。"""
        rt = _runtime(Reading(50, charging=False, source="atk-hold"))
        self.assertTrue(rt.slept)

    def test_settling_hold_is_awake(self):
        """防抖在等第二帧（+hold settling）不算睡眠。"""
        rt = _runtime(Reading(51, charging=True, source="atk-hid+hold",
                              settling=True))
        self.assertFalse(rt.slept)


class ChargingFreshTest(unittest.TestCase):
    def _rt(self, age):
        rt = Runtime({"id": "x", "label": "X"}, _Prov(Reading(50)))
        rt.charging = True
        rt.live_ts = time.time() - age
        rt.ts = rt.live_ts
        return rt

    def test_recent_charging_counts(self):
        self.assertTrue(self._rt(60).charging_live)

    def test_stale_charging_dropped(self):
        # 睡着超过 10 分钟：不能再挂着“充电中”
        self.assertFalse(self._rt(700).charging_live)


class AsyncAcceptTest(unittest.TestCase):
    """后台线程只负责 read，结果由 accept 落地：这条路径必须和 poll 等价。"""

    def test_accept_updates_state_without_touching_provider(self):
        class _Boom:
            def read(self):
                raise AssertionError("accept 不能再去读设备")

        rt = Runtime({"id": "async", "label": "异步"}, _Boom())
        rt.accept(Reading(64, charging=False, source="hid"), 100.0)
        self.assertTrue(rt.online)
        self.assertEqual(rt.pct, 64)
        self.assertEqual(rt.fails, 0)
        self.assertGreater(rt.next_due, 100.0)

    def test_accept_failure_counts_and_backoff(self):
        rt = Runtime({"id": "async", "label": "异步"}, _Prov(None))
        rt.accept(None, 100.0, "TimeoutError: 无应答")
        self.assertEqual(rt.fails, 1)
        self.assertIn("TimeoutError", rt.error)
        self.assertGreater(rt.next_due, 100.0)


class AtkSettleTest(unittest.TestCase):
    def setUp(self):
        self.p = AtkProvider()
        self.p._last = 50
        self.p._last_charging = True

    def test_small_drift_accepts_immediately(self):
        r = self.p._settle(52, "3900mV", source="atk-hid", charging=True)
        self.assertEqual(r.pct, 52)
        self.assertFalse(r.settling)

    def test_big_jump_needs_two_frames(self):
        first = self.p._settle(60, "3901mV", source="atk-hid", charging=True)
        self.assertEqual(first.pct, 50)
        self.assertTrue(first.settling)
        second = self.p._settle(60, "3901mV", source="atk-hid", charging=True)
        self.assertEqual(second.pct, 60)
        self.assertFalse(second.settling)


if __name__ == "__main__":
    unittest.main()
