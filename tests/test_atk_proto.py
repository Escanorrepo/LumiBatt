# -*- coding: utf-8 -*-
"""ATK 协议层：校验和、电量/身份/控制数据解析（不需要真设备）。"""
from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from unittest.mock import patch  # noqa: E402

from app.providers import atk_proto  # noqa: E402
from app.providers.atk import AtkProvider  # noqa: E402
from app.providers.atk_proto import (  # noqa: E402
    AtkProtocolError, BatteryStatus, ControlData, Identity,
    BATTERY_CHECKSUM, BATTERY_REPORT_ID, checksum_ok,
)


def make_payload(cmd, pct=55, charge=0, millivolt=3968, **fields):
    payload = bytearray(16)
    payload[0] = cmd
    payload[5] = pct
    payload[6] = charge
    payload[7] = millivolt >> 8
    payload[8] = millivolt & 0xFF
    for idx, val in fields.items():
        payload[int(idx)] = val
    payload[-1] = (BATTERY_CHECKSUM - sum(payload[:-1])) & 0xFF
    return bytes(payload)


def make_report(**kw):
    return bytes([BATTERY_REPORT_ID]) + make_payload(atk_proto.BATTERY_QUERY_CMD, **kw)


class FrameTest(unittest.TestCase):
    def test_query_frame_checksum(self):
        frame = atk_proto.build_battery_query()
        self.assertEqual(frame[0], BATTERY_REPORT_ID)
        self.assertEqual(frame[1], atk_proto.BATTERY_QUERY_CMD)
        self.assertTrue(checksum_ok(frame[1:]))

    def test_checksum_rejects_wrong_length(self):
        self.assertFalse(checksum_ok(b"\x04" * 15))


class BatteryParseTest(unittest.TestCase):
    def test_parse_charging(self):
        st = BatteryStatus.parse(make_report(pct=55, charge=1, millivolt=3968))
        self.assertEqual(st.percent, 55)
        self.assertEqual(st.millivolt, 3968)
        self.assertTrue(st.charging)
        self.assertAlmostEqual(st.voltage, 3.968)

    def test_parse_unplugged(self):
        st = BatteryStatus.parse(make_report(pct=80, charge=0))
        self.assertFalse(st.charging)

    def test_bad_checksum(self):
        bad = bytearray(make_report())
        bad[-1] ^= 0xFF
        with self.assertRaises(AtkProtocolError):
            BatteryStatus.parse(bytes(bad))

    def test_wrong_command(self):
        with self.assertRaises(AtkProtocolError):
            BatteryStatus.parse(make_payload(atk_proto.IDENTITY_QUERY_CMD))

    def test_percent_out_of_range(self):
        with self.assertRaises(AtkProtocolError):
            BatteryStatus.parse(make_payload(atk_proto.BATTERY_QUERY_CMD, pct=101))

    def test_too_short(self):
        with self.assertRaises(AtkProtocolError):
            BatteryStatus.parse(b"\x08\x04")


class IdentityParseTest(unittest.TestCase):
    def test_real_sample(self):
        payload = make_payload(atk_proto.IDENTITY_QUERY_CMD, 5, 0x03, 0x0227)
        payload = bytearray(payload)
        payload[4], payload[5] = 0x03, 0x02
        payload[6], payload[7] = 0x27, 0x2C
        payload[-1] = (BATTERY_CHECKSUM - sum(payload[:-1])) & 0xFF
        ident = Identity.parse(bytes([BATTERY_REPORT_ID]) + bytes(payload))
        self.assertEqual(ident.cid, 0x0302)
        self.assertEqual(ident.mid, 0x272C)


class ReplyMatchTest(unittest.TestCase):
    def test_battery_reply_needs_command(self):
        self.assertTrue(atk_proto.is_battery_reply(make_report()))
        wrong = bytes([BATTERY_REPORT_ID]) + make_payload(
            atk_proto.IDENTITY_QUERY_CMD)
        self.assertFalse(atk_proto.is_battery_reply(wrong))
        self.assertFalse(atk_proto.is_battery_reply(b"\x08"))

    def test_identity_reply_needs_command(self):
        payload = make_payload(atk_proto.IDENTITY_QUERY_CMD)
        report = bytes([BATTERY_REPORT_ID]) + payload
        self.assertTrue(atk_proto.is_identity_reply(report))
        self.assertFalse(atk_proto.is_identity_reply(make_report()))


class AtkIdentifyRetryTest(unittest.TestCase):
    def test_retries_three_times_with_backoff(self):
        provider = AtkProvider()
        provider.dev = object()
        provider._read_battery = lambda: BatteryStatus(50, 3900, False)
        calls = []
        provider._identify = lambda: calls.append(1)

        # 每次取 monotonic 前进 300 秒：第一轮就试，之后每轮都够 5 分钟退避。
        # 上限是 3 次，多读几轮也不该再试。
        clock = {"t": 100.0}

        def mono():
            clock["t"] += 300.0
            return clock["t"]

        with patch("app.providers.atk.time.monotonic", side_effect=mono), \
                patch("app.providers.atk.time.sleep"):
            for _ in range(8):
                provider.read()

        self.assertEqual(len(calls), 3)
        self.assertEqual(provider._ident_tried, 3)


class ControlDataTest(unittest.TestCase):
    def test_fields_and_online(self):
        payload = bytearray(14)
        payload[1] = 4          # dpi_level
        payload[2] = 77         # battery_level
        payload[3] = 1          # battery_charge
        payload[12] = 2         # connect_type
        payload[13] = 0x2C      # mouse_mid
        data = ControlData.parse(bytes(payload))
        self.assertEqual(data.battery_level, 77)
        self.assertTrue(data.is_online)
        payload[3] = 2
        self.assertFalse(ControlData.parse(bytes(payload)).is_online)


if __name__ == "__main__":
    unittest.main()
