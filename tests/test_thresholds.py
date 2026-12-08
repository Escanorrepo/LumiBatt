# -*- coding: utf-8 -*-
"""按设备阈值的判定：单台设置优先，其次类型默认，最后全局。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.alert import AlertEngine  # noqa: E402


def engine(**extra):
    conf = {"enabled": True, "low": 20, "critical": 10, "hysteresis": 5,
            "quiet_hours": [0, 0]}
    conf.update(extra)
    return AlertEngine(conf)


class PerDeviceThresholdTests(unittest.TestCase):
    def test_headphone_fires_earlier_than_global(self):
        e = engine()
        self.assertIsNone(e.check("mouse", 28))            # 全局 20：不报
        self.assertEqual(e.check("hs", 28, low=30, critical=15), "low")

    def test_critical_uses_device_value(self):
        e = engine()
        self.assertEqual(e.check("hs", 14, low=30, critical=15), "critical")
        # 同样的 14%，鼠标按 20/10 算也是 critical，但手柄 25/12 会先报 low
        e2 = engine()
        self.assertEqual(e2.check("pad", 13, low=25, critical=12), "low")

    def test_hysteresis_still_holds(self):
        e = engine()
        self.assertEqual(e.check("hs", 30, low=30, critical=15), "low")
        self.assertIsNone(e.check("hs", 34, low=30, critical=15))   # 没回到 35 以上

    def test_charging_never_fires(self):
        e = engine()
        self.assertIsNone(e.check("hs", 8, charging=True, low=30, critical=15))

    def test_quiet_hours_win(self):
        e = engine(quiet_hours=[0, 1439])
        self.assertIsNone(e.check("hs", 3, low=30, critical=15))


class DeviceLimitsTests(unittest.TestCase):
    """device_limits：单台设置 > 类型默认 > 全局；0 表示这台不提醒。"""

    def setUp(self):
        from importlib.machinery import SourceFileLoader
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.pb = SourceFileLoader(
            "pbqt_thr", os.path.join(root, "PeripheralBatteryQt.pyw")).load_module()

    def limits(self, kind, spec=None, devices=None, low=20):
        class Dummy:
            pass

        d = Dummy()
        d.cfg = {"alert": {"low": low}, "devices": devices or []}
        d.KIND_LOW = self.pb.App.KIND_LOW
        rt = type("R", (), {"id": "x", "kind": kind, "spec": spec or {}})()
        return self.pb.App.device_limits(d, rt)

    def test_kind_defaults(self):
        self.assertEqual(self.limits("hs"), (30, 15))
        self.assertEqual(self.limits("mouse"), (20, 10))
        self.assertEqual(self.limits("pad"), (25, 12))
        self.assertEqual(self.limits("kb"), (15, 7))      # 键盘最耐放
        self.assertEqual(self.limits("other"), (20, 10))  # 未列类型走全局

    def test_device_override(self):
        devs = [{"id": "x", "alert_low": 35}]
        self.assertEqual(self.limits("hs", devices=devs), (35, 17))

    def test_device_off(self):
        devs = [{"id": "x", "alert_low": 0}]
        self.assertEqual(self.limits("hs", devices=devs), (0, 0))


if __name__ == "__main__":
    unittest.main()
