# -*- coding: utf-8 -*-
"""重复点 exe 的命名事件：第二个实例敲、常驻实例收。"""
from __future__ import annotations

import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ActivationEventTest(unittest.TestCase):
    def test_event_roundtrip(self):
        try:
            import PySide6  # noqa: F401
        except Exception:
            self.skipTest("没有 PySide6，跳过（打包环境才跑）")

        spec = importlib.util.spec_from_file_location(
            "lumi_main", os.path.join(ROOT, "PeripheralBatteryQt.pyw"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        old = mod._ACT_NAME
        mod._ACT_NAME = "Local\\LumiBatt.Activate.UnitTest"
        try:
            handle = mod._create_activation_event()
            self.assertTrue(handle, "命名事件没建出来")
            self.assertTrue(mod._signal_running(), "第二个实例敲不响")
            self.assertTrue(mod._wait_event(handle), "常驻实例没收到")
            self.assertFalse(mod._wait_event(handle), "事件应自动复位")
        finally:
            mod._ACT_NAME = old


if __name__ == "__main__":
    unittest.main()
