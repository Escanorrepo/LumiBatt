# -*- coding: utf-8 -*-
"""后台读线程：提交必须立刻返回，慢设备不能占 UI 线程。"""
from __future__ import annotations

import importlib.util
import os
import queue
import sys
import time
import unittest
from importlib.machinery import SourceFileLoader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    import PySide6  # noqa: F401
    _HAS_QT = True
except Exception:
    _HAS_QT = False


def _load_main():
    path = os.path.join(ROOT, "PeripheralBatteryQt.pyw")
    loader = SourceFileLoader("lumibatt_main_test", path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class _SlowProvider:
    def __init__(self, delay):
        self.delay = delay

    def read(self):
        time.sleep(self.delay)
        from app.core.device import Reading
        return Reading(66, charging=False, source="slow")


@unittest.skipUnless(_HAS_QT, "需要 PySide6")
class ReadWorkerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load_main()

    def test_submit_returns_before_slow_read_finishes(self):
        from app.core.device import Runtime
        out = queue.Queue()
        worker = self.mod.ReadWorker(out)
        worker.start()
        try:
            rt = Runtime({"id": "slow", "label": "慢设备"},
                         _SlowProvider(0.15))
            t0 = time.perf_counter()
            worker.submit(rt)
            submit_ms = (time.perf_counter() - t0) * 1000
            self.assertLess(submit_ms, 30, "submit 不能等设备读完")
            got_rt, reading, error, elapsed = out.get(timeout=2)
            self.assertIs(got_rt, rt)
            self.assertEqual(error, "")
            self.assertEqual(reading.pct, 66)
            self.assertGreaterEqual(elapsed, 100)
        finally:
            worker.stop()
            worker.join(timeout=1)


if __name__ == "__main__":
    unittest.main()
