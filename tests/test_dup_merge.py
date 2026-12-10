# -*- coding: utf-8 -*-
"""重复连接合并：只藏“没读数的那条”，两条都活着就都留着。"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "lumi_cli", ROOT / "PeripheralBatteryQt.pyw")


def load():
    mod = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(mod)
    return mod


class ShadowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def test_dead_twin_is_shadowed(self):
        live = {(0x046D, self.m._norm_name("MX Master 3"))}
        self.assertTrue(self.m._is_shadowed(None, False, 0x046D,
                                            "MX Master 3", live))

    def test_named_difference_still_matches(self):
        live = {(0x046D, self.m._norm_name("mx-master 3"))}
        self.assertTrue(self.m._is_shadowed(None, False, 0x046D,
                                            "MX Master 3", live))

    def test_live_twin_is_not_shadowed(self):
        live = {(0x046D, self.m._norm_name("MX Master 3"))}
        self.assertFalse(self.m._is_shadowed(55, True, 0x046D,
                                             "MX Master 3", live))

    def test_other_vendor_is_not_shadowed(self):
        live = {(0x046D, self.m._norm_name("MX Master 3"))}
        self.assertFalse(self.m._is_shadowed(None, False, 0x373B,
                                             "MX Master 3", live))

    def test_lonely_dead_device_is_kept(self):
        self.assertFalse(self.m._is_shadowed(None, False, 0x046D,
                                             "MX Master 3", set()))

    def test_old_connection_with_last_reading_is_shadowed_by_live_link(self):
        # 8K 2.4G 的 ATK 鼠标切到有线后，旧条目还留着上次电量；
        # 同组的新连接一旦在线，旧卡必须隐藏，不能显示“已断开”。
        self.assertTrue(self.m._is_shadowed(
            95, False, 0x373B, "ATK 鼠标", set(),
            link="atk_x1_pro_max", live_links={"atk_x1_pro_max"}))

    def test_no_live_link_keeps_old_reading(self):
        self.assertFalse(self.m._is_shadowed(
            95, False, 0x373B, "ATK 鼠标", set(),
            link="atk_x1_pro_max", live_links=set()))


if __name__ == "__main__":
    unittest.main()
