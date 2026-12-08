# -*- coding: utf-8 -*-
"""HID++ 2.0 getFeature 的请求参数与回包解析（1.6.07 的回归测试）。

历史 bug：_feature_index 发 (0x10, hi, lo)，设备把它当成 0x1010 去查，
回「没有此特征」，绑定永远失败 —— 表现就是罗技鼠标读不出电量。
"""
import unittest

from app.providers.logitech import LogitechProvider


class FakeChannel:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def transact(self, dev_idx, feat_idx, func, params=(), timeout=0.0):
        self.calls.append((dev_idx, feat_idx, func, tuple(params), timeout))
        return self.reply


def provider():
    p = LogitechProvider()
    p._last_error = 0
    return p


class FeatureIndexTests(unittest.TestCase):
    def test_two_byte_feature_id(self):
        ch = FakeChannel(bytes([0x11, 0x01, 0x00, 0x00, 0x05, 0x00, 0x02]))
        idx = provider()._feature_index(ch, 0x01, 0x1000)
        self.assertEqual(idx, 5)
        self.assertEqual(ch.calls[0][3], (0x10, 0x00))     # 只有 hi/lo 两字节

    def test_low_byte_of_feature_id(self):
        ch = FakeChannel(bytes([0x11, 0x01, 0x00, 0x00, 0x07, 0x00, 0x02]))
        provider()._feature_index(ch, 0x01, 0x1001)
        self.assertEqual(ch.calls[0][3], (0x10, 0x01))

    def test_error_reply_is_not_a_feature(self):
        p = provider()
        ch = FakeChannel(bytes([0x11, 0x01, 0x00, 0x00, 0xFF, 0x09, 0x00]))
        self.assertEqual(p._feature_index(ch, 0x01, 0x1000), 0)
        self.assertEqual(p._last_error, 0x09)

    def test_zero_is_not_a_feature(self):
        ch = FakeChannel(bytes([0x11, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00]))
        self.assertEqual(provider()._feature_index(ch, 0x01, 0x1000), 0)

    def test_timeout_is_lifted_for_wakeup_frames(self):
        ch = FakeChannel(bytes([0x11, 0x01, 0x00, 0x00, 0x05, 0x00, 0x02]))
        provider()._feature_index(ch, 0x01, 0x1000)
        self.assertGreaterEqual(ch.calls[0][4], 0.15)


if __name__ == "__main__":
    unittest.main()
