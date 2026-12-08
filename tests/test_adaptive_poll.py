# -*- coding: utf-8 -*-
"""Runtime 自适应轮询：稳定后加倍、变化/失败回到基础间隔。"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.core.device import Reading, Runtime  # noqa: E402


class _Prov:
    def __init__(self, values):
        self.values = list(values)
        self.dev = object()

    def read(self):
        if not self.values:
            return None
        value = self.values.pop(0)
        if value is None:
            return None
        return Reading(value, charging=False, source="test")

    def attach(self, dev):
        self.dev = dev

    def close(self):
        pass


class AdaptivePollTests(unittest.TestCase):
    def test_stable_values_grow_interval(self):
        rt = Runtime({"id": "k", "label": "K"}, _Prov([80, 80, 80]),
                     interval=2)
        rt.poll(1000.0)
        rt.poll(1002.0)
        rt.poll(1004.0)
        self.assertEqual(rt.base_interval, 2)
        self.assertEqual(rt.interval, 4)

    def test_change_resets_to_base(self):
        rt = Runtime({"id": "k", "label": "K"},
                     _Prov([80, 80, 80, 79]), interval=2)
        for at in (1000.0, 1004.0, 1008.0, 1012.0):
            rt.poll(at)
        self.assertEqual(rt.interval, 2)

    def test_failure_resets_to_base(self):
        rt = Runtime({"id": "k", "label": "K"}, _Prov([80, None]), interval=2)
        rt.poll(1000.0)
        rt.poll(1001.0)
        self.assertEqual(rt.interval, 2)
        self.assertGreater(rt.next_due, 1001.0)


if __name__ == "__main__":
    unittest.main()
