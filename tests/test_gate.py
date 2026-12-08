# -*- coding: utf-8 -*-
"""真实性校验：唤醒门禁与「两帧一致」确认。

这一层的存在意义只有一个：宁可暂时不显示，也不把固件残留值当成真电量。
"""
import unittest

from app.core.gate import WakeGate, confirm


class WakeGateTests(unittest.TestCase):
    def test_first_contact_counts_as_wake(self):
        g = WakeGate()
        self.assertTrue(g.woke(now=100.0))

    def test_no_wake_within_idle(self):
        g = WakeGate(idle_sec=15)
        g.seen(now=100.0)
        self.assertFalse(g.woke(now=105.0))
        self.assertTrue(g.woke(now=120.0))

    def test_drop_right_after_wake_is_suspect(self):
        g = WakeGate(idle_sec=15, tol=3)
        g.seen(now=100.0)
        self.assertTrue(g.suspect(65, 12, now=140.0))

    def test_drop_while_awake_is_not_suspect(self):
        g = WakeGate(idle_sec=15, tol=3)
        g.seen(now=100.0)
        self.assertFalse(g.suspect(65, 62, now=103.0))

    def test_small_drop_after_wake_is_not_suspect(self):
        g = WakeGate(idle_sec=15, tol=3)
        g.seen(now=100.0)
        self.assertFalse(g.suspect(65, 63, now=140.0))

    def test_rise_after_wake_is_not_suspect(self):
        g = WakeGate(idle_sec=15, tol=3)
        g.seen(now=100.0)
        self.assertFalse(g.suspect(12, 65, now=140.0))

    def test_no_previous_value_never_suspect(self):
        self.assertFalse(WakeGate().suspect(None, 12))


class ConfirmTests(unittest.TestCase):
    def test_same_value_confirms(self):
        self.assertTrue(confirm(20, 20))
        self.assertTrue(confirm(20, 22))       # ±3 以内算同一档

    def test_far_value_does_not_confirm(self):
        self.assertFalse(confirm(20, 12))
        self.assertFalse(confirm(65, 12))

    def test_missing_frame_does_not_confirm(self):
        self.assertFalse(confirm(None, 20))
        self.assertFalse(confirm(20, None))


if __name__ == "__main__":
    unittest.main()
