# -*- coding: utf-8 -*-
"""陌生键盘协议指纹的资格/候选测试（不打开真实 HID）。"""
from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.core import protocol_probe  # noqa: E402


def dev(vid, pid, page, usage, in_len, out_len, product, path="p"):
    return SimpleNamespace(vid=vid, pid=pid, usage_page=page, usage=usage,
                           input_len=in_len, output_len=out_len,
                           product=product, path=path)


def group(vid, pid, product):
    return [dev(vid, pid, 0x0001, 0x0006, 8, 1, product),
            dev(vid, pid, 0xFF60, 0x0061, 33, 33, product)]


class ProtocolProbeTests(unittest.TestCase):
    def test_aula_f87c_65_endpoint_is_candidate(self):
        d = dev(0x38A6, 0x2712, 0xFF68, 0x0061, 65, 65,
                "AULA F87 Pro V2 C")
        ds = group(0x38A6, 0x2712, "AULA F87 Pro V2 C")
        self.assertTrue(protocol_probe.keyboard_like(d, ds))
        tags = [tag for _, tag in protocol_probe.candidates(d, ds)]
        self.assertIn("aula", tags)

    def test_atk_and_mchose_are_recognised_by_shape_and_brand(self):
        atk = dev(0x320F, 0x5088, 0xFF1C, 0x0092, 32, 32,
                  "VGN S99 2.4G Dongle")
        self.assertIn("atk", [t for _, t in protocol_probe.candidates(
            atk, group(0x320F, 0x5088, "VGN S99 2.4G Dongle"))])
        qhw = dev(0x3837, 0x1015, 0xFF80, 0x0001, 11, 9,
                  "MCHOSE G98 V3 2.4G")
        self.assertIn("mchose_qhw", [t for _, t in protocol_probe.candidates(
            qhw, group(0x3837, 0x1015, "MCHOSE G98 V3 2.4G"))])

    def test_mouse_without_keyboard_is_rejected(self):
        d = dev(0x0C45, 0xFEFE, 0xFF60, 0x0061, 33, 33,
                "AULA Gaming Mouse")
        self.assertFalse(protocol_probe.keyboard_like(
            d, [d, dev(0x0C45, 0xFEFE, 1, 2, 8, 1, "AULA Gaming Mouse")]))

    def test_unknown_brand_is_not_candidate(self):
        d = dev(0x1234, 0x5678, 0xFF60, 0x0061, 33, 33, "Random Keyboard")
        self.assertTrue(protocol_probe.keyboard_like(
            d, group(0x1234, 0x5678, "Random Keyboard")))
        self.assertEqual(protocol_probe.candidates(
            d, group(0x1234, 0x5678, "Random Keyboard")), [])


if __name__ == "__main__":
    unittest.main()
