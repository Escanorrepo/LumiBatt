# -*- coding: utf-8 -*-
"""被动监听读取器的帧解析与状态位门禁。"""
import unittest
from types import SimpleNamespace

from app.providers.passive import PassiveProvider


def provider(**spec):
    p = PassiveProvider()
    p.spec = spec or {"report_id": 7, "offset": 7, "status_offset": 6}
    p.dev = SimpleNamespace(path="x")
    return p


def frame(pct, status=1, size=18, report_id=7):
    payload = bytearray(size)
    payload[6] = status
    payload[7] = pct
    return report_id, bytes(payload)


class ParseTests(unittest.TestCase):
    def test_valid_frame(self):
        self.assertEqual(provider().parse(*frame(87)), (87, None))

    def test_status_zero_is_rejected(self):
        # 设备刚唤醒会先发几帧 status=0，电量字段是残留值
        self.assertIsNone(provider().parse(*frame(12, status=0)))

    def test_wrong_report_id_is_rejected(self):
        self.assertIsNone(provider().parse(*frame(87, report_id=8)))

    def test_short_frame_is_rejected(self):
        # 只有 7 个字节，连 offset 7 都取不到
        self.assertIsNone(provider().parse(7, bytes(7)))

    def test_out_of_range_is_rejected(self):
        self.assertIsNone(provider().parse(*frame(200)))

    def test_layout_comes_from_spec(self):
        p = provider(report_id=0xBB, offset=5, status_offset=-1)
        payload = bytearray(10)
        payload[5] = 40
        self.assertEqual(p.parse(0xBB, bytes(payload)), (40, None))

    def test_other_layout_does_not_read_garbage(self):
        p = provider(report_id=0xBB, offset=5, status_offset=-1)
        self.assertIsNone(p.parse(0x07, bytes(bytearray(10))))


if __name__ == "__main__":
    unittest.main()
