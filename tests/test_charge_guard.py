# -*- coding: utf-8 -*-
"""充电瞬间“假满电”防线的回归测试（不需要真设备）。

外设电量计常常不是库仑计：插上线后端电压被充电器抬高，固件会把
“电压高”误判成“快满了”。这组测试保证这种跳升不会发布到界面/历史，
拔线后的真实读数仍能正常接收。
"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.core.device import Reading, Runtime  # noqa: E402


class _Prov:
    def read(self):
        return None


def _rt(pct=40, charging=True):
    rt = Runtime({"id": "charge_guard", "label": "测试鼠标"}, _Prov())
    rt.pct = pct
    rt.charging = charging
    rt.online = True
    rt.level_trusted = True
    return rt


class ChargeJumpGuardTest(unittest.TestCase):
    def test_impossible_jump_is_not_published(self):
        rt = _rt(40, charging=True)
        rt.accept(Reading(100, charging=True, source="atk-hid"), 100.0)
        self.assertEqual(rt.pct, 40)
        self.assertFalse(rt.level_trusted)
        self.assertTrue(rt.charging)
        self.assertTrue(rt.charging_live)

    def test_jump_at_limit_is_accepted(self):
        rt = _rt(40, charging=True)
        rt.accept(Reading(48, charging=True, source="atk-hid"), 100.0)
        self.assertEqual(rt.pct, 48)
        self.assertTrue(rt.level_trusted)

    def test_jump_over_limit_is_held(self):
        rt = _rt(40, charging=True)
        rt.accept(Reading(49, charging=True, source="atk-hid"), 100.0)
        self.assertEqual(rt.pct, 40)
        self.assertFalse(rt.level_trusted)

    def test_gradual_charging_is_accepted(self):
        rt = _rt(40, charging=True)
        rt.accept(Reading(42, charging=True, source="atk-hid"), 100.0)
        self.assertEqual(rt.pct, 42)
        self.assertTrue(rt.level_trusted)

    def test_unplug_restores_real_value(self):
        rt = _rt(40, charging=True)
        rt.accept(Reading(100, charging=True, source="atk-hid"), 100.0)
        self.assertFalse(rt.level_trusted)
        rt.accept(Reading(100, charging=False, source="atk-hid"), 101.0)
        self.assertEqual(rt.pct, 100)
        self.assertTrue(rt.level_trusted)
        self.assertFalse(rt.charging)

    def test_protocol_says_untrusted_while_charging(self):
        rt = _rt(40, charging=True)
        rt.accept(Reading(80, charging=True, source="hidpp",
                          level_trusted=False), 100.0)
        self.assertEqual(rt.pct, 40)
        self.assertFalse(rt.level_trusted)

    def test_normal_unplugged_reading_is_always_trusted(self):
        rt = _rt(40, charging=False)
        rt.accept(Reading(90, charging=False, source="hidpp"), 100.0)
        self.assertEqual(rt.pct, 90)
        self.assertTrue(rt.level_trusted)

    def test_full_is_only_from_protocol_evidence(self):
        rt = _rt(99, charging=True)
        rt.accept(Reading(100, charging=True, full=True,
                          source="hidpp"), 100.0)
        self.assertTrue(rt.level_trusted)
        self.assertTrue(rt.full)
        rt.accept(Reading(100, charging=True, full=False,
                          source="hidpp"), 101.0)
        self.assertFalse(rt.full)

    def test_untrusted_jump_cannot_claim_full(self):
        rt = _rt(40, charging=True)
        rt.accept(Reading(100, charging=True, full=True,
                          source="atk-hid"), 100.0)
        self.assertEqual(rt.pct, 40)
        self.assertFalse(rt.level_trusted)
        self.assertIsNone(rt.full)


if __name__ == "__main__":
    unittest.main()
