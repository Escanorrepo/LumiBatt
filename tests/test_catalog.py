# -*- coding: utf-8 -*-
"""型号目录：精确匹配、通配回退、验证等级、接收器门禁。"""
import unittest
from types import SimpleNamespace

from app.core import catalog


def dev(vid, pid, usage_page=0xFF00, input_len=20, output_len=20, product=""):
    return SimpleNamespace(vid=vid, pid=pid, usage_page=usage_page,
                           input_len=input_len, output_len=output_len,
                           product=product, path="x")


class LookupTests(unittest.TestCase):
    def test_exact_pid_beats_wildcard(self):
        e = catalog.lookup(0x046D, 0xC53F)
        self.assertEqual(e.model, "Lightspeed 接收器")
        self.assertEqual(e.provider, "logitech")

    def test_falls_back_to_vendor_wildcard(self):
        e = catalog.lookup(0x046D, 0x1234)
        self.assertIsNotNone(e)
        self.assertEqual(e.provider, "logitech")

    def test_unknown_vid(self):
        self.assertIsNone(catalog.lookup(0x9999, 0x0001))

    def test_keyboard_without_channel(self):
        self.assertFalse(catalog.no_channel(0x3554, 0xFA09))
        self.assertTrue(catalog.no_channel(0x048D, 0xC102))
        self.assertFalse(catalog.no_channel(0x046D, 0xC53F))


class GateTests(unittest.TestCase):
    def test_atk_needs_17_byte_input(self):
        e = catalog.lookup(0x373B, 0x101B)
        self.assertTrue(catalog.gate_ok(dev(0x373B, 0x101B, 0xFF04, 17), e))
        self.assertFalse(catalog.gate_ok(dev(0x373B, 0x101B, 0xFF04, 8), e))

    def test_product_hint(self):
        e = catalog.Entry(0x1, 0x2, "X", "Y", "z", product_hint=("receiver",))
        self.assertTrue(catalog.gate_ok(dev(1, 2, product="USB Receiver"), e))
        self.assertFalse(catalog.gate_ok(dev(1, 2, product="Mouse"), e))


class SuggestTests(unittest.TestCase):
    def test_verified_device_gets_spec(self):
        spec = catalog.suggest_spec(dev(0x373B, 0x101B, 0xFF04, 17))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "atk")
        self.assertEqual(spec["usage_page"], "0xFF04")

    def test_no_channel_never_autoadds(self):
        self.assertIsNone(catalog.suggest_spec(dev(0x048D, 0xC102, 0xFF89, 20)))

    def test_protocol_known_model_is_autoaddable(self):
        # 雷柏 VT3S：协议来自第三方实机记录，本程序有被动监听读取器；
        # 真正写配置前还要试读成功，读不到不会留下假卡片
        spec = catalog.suggest_spec(dev(0x24AE, 0x1411, 0xFF00, 19))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "passive")
        self.assertEqual(spec["report_id"], 7)

    def test_gate_failure_never_autoadds(self):
        self.assertIsNone(catalog.suggest_spec(dev(0x373B, 0x101B, 0xFF04, 8)))


if __name__ == "__main__":
    unittest.main()
