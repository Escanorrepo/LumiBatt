# -*- coding: utf-8 -*-
"""历史点读取：按设备过滤、按时间升序、支持 since 截断。"""
import json
import os
import tempfile
import unittest

from app.core.history import History


class PointsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "history.jsonl")
        rows = [
            {"t": 300, "id": "a", "pct": 80},
            {"t": 100, "id": "a", "pct": 90},
            {"t": 200, "id": "b", "pct": 50},
            {"t": 200, "id": "a", "pct": 85},
        ]
        with open(self.path, "w", encoding="utf-8") as fp:
            for r in rows:
                fp.write(json.dumps(r) + "\n")
        self.hist = History(self.path)

    def tearDown(self):
        self.dir.cleanup()

    def test_only_this_device_and_sorted(self):
        self.assertEqual(self.hist.points("a"),
                         [(100.0, 90), (200.0, 85), (300.0, 80)])

    def test_since_cuts_old_points(self):
        self.assertEqual(self.hist.points("a", 200), [(200.0, 85), (300.0, 80)])

    def test_unknown_device_is_empty(self):
        self.assertEqual(self.hist.points("ghost"), [])


if __name__ == "__main__":
    unittest.main()
