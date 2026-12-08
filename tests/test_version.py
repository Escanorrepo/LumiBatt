# -*- coding: utf-8 -*-
"""版本号规则：像微信 8.0.1 那样不补零，修订最多到 99，之后进 1.7.0。"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "bump_version", ROOT / "tools" / "bump_version.py")
bump_version = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bump_version)


class VersionTests(unittest.TestCase):
    def test_no_padding(self):
        self.assertEqual(bump_version.render(1, 6, 7), "1.6.7")
        self.assertEqual(bump_version.render(1, 6, 42), "1.6.42")

    def test_zero(self):
        self.assertEqual(bump_version.render(1, 7, 0), "1.7.0")

    def test_carry_after_99(self):
        self.assertEqual(bump_version.bump(1, 6, 99), (1, 7, 0))
        self.assertEqual(bump_version.render(*bump_version.bump(1, 6, 99)),
                         "1.7.0")

    def test_normal_step(self):
        self.assertEqual(bump_version.bump(1, 6, 7), (1, 6, 8))
        self.assertEqual(bump_version.render(*bump_version.bump(1, 6, 7)),
                         "1.6.8")

    def test_parse_current_file(self):
        text = (ROOT / "PeripheralBatteryQt.pyw").read_text(encoding="utf-8")
        major, minor, patch = bump_version.parse(text)
        self.assertEqual((major, minor), (1, 6))
        self.assertLess(patch, 100)


if __name__ == "__main__":
    unittest.main()
