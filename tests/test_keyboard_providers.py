# -*- coding: utf-8 -*-
"""键盘协议回归：AULA/狼蛛、Sonix、CompX、ATK/VGN、MCHOSE 与型号门禁。

测试主要喂 20/32/64 字节协议样本，不枚举本机 HID；F87Pro 的 20 字节
样本来自本机实机接收器，其余型号仍靠真机复测，不能凭样本宣称实机通过。
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.core import catalog  # noqa: E402
from app.core import registry  # noqa: E402
from app.providers.aula import (  # noqa: E402
    AULA_C_DONGLE_REQUEST, AULA_C_REQUEST, AULA_REQUEST, AULA_WL_REQUEST,
    AULA_WL_REQUEST_4A, AULA_WL_REQUEST_CA,
    SONIX_REQUEST, AulaKeyboardProvider, model_name_for, parse_aula,
    parse_aula_c, parse_aula_c_dongle, parse_aula_wl, parse_aula_wl_4a,
    parse_sonix,
    parse_sonix_fallback)
from app.providers.atk_kb import build_request, is_vgn, parse_reply  # noqa: E402
from app.providers.mchose_kb import build_request as mchose_request  # noqa: E402
from app.providers.mchose_kb import parse_reply as mchose_parse  # noqa: E402
from app.providers.pmo_kb import build_request as pmo_request  # noqa: E402
from app.providers.pmo_kb import parse_battery as pmo_battery  # noqa: E402
from app.providers.pmo_kb import parse_device_info as pmo_info  # noqa: E402
from app.providers.mchose_qhw_kb import (  # noqa: E402
    build_request as qhw_request, parse_reply as qhw_parse)


def a_dev(vid, pid, page, out_len, product="", usage=0, in_len=None):
    return SimpleNamespace(
        vid=vid, pid=pid, usage_page=page, usage=usage,
        input_len=in_len if in_len is not None else out_len,
        output_len=out_len, product=product, path="x")


class AulaTests(unittest.TestCase):
    def test_request_is_33_bytes(self):
        self.assertEqual(len(AULA_REQUEST), 33)
        self.assertEqual(AULA_REQUEST[:4], b"\x00\xaa\x10\x18")
        self.assertEqual(len(SONIX_REQUEST), 33)
        self.assertEqual(SONIX_REQUEST[0], 0)
        self.assertEqual(SONIX_REQUEST[-1], 0x21)

    def test_aula_reply_with_and_without_report_id(self):
        data = bytearray(32)
        data[0:4] = b"\x55\x10\x18\x00"
        data[25] = 47
        self.assertEqual(parse_aula(bytes(data)), (47, None, "aula-aa"))
        self.assertEqual(parse_aula(bytes([0]) + bytes(data)), (47, None, "aula-aa"))

    def test_aula_zero_is_not_real_zero(self):
        data = bytearray(32)
        data[0:4] = b"\x55\x10\x18\x00"
        data[25] = 0
        self.assertIsNone(parse_aula(bytes(data)))

    def test_sonix_checksum_is_enforced(self):
        data = bytearray(32)
        data[0:3] = b"\x20\x01\x00"
        data[3] = 66
        data[31] = sum(data[:31]) & 0xFF
        self.assertEqual(parse_sonix(bytes(data)), (66, None, "sonix-20"))
        data[31] ^= 0x01
        self.assertIsNone(parse_sonix(bytes(data)))
        self.assertIsNone(parse_sonix(bytes([0]) + bytes(data)))

    def test_sonix_aa_fallback(self):
        data = bytearray(32)
        data[0:4] = b"\x55\x10\x18\x00"
        data[25] = 9
        self.assertEqual(parse_sonix_fallback(bytes(data)), (9, None, "sonix-aa"))

    def test_model_names(self):
        self.assertEqual(
            model_name_for(0x0C45, 0xFEFE, "AULA F87ProV2D Dongle"),
            "AULA F87 Pro V2")
        self.assertEqual(
            model_name_for(0x05AC, 0x024F, "AULA F108Pro Dongle"),
            "AULA F108 Pro")

    def test_f87_v2c_65_byte_endpoint(self):
        self.assertEqual(len(AULA_C_REQUEST), 65)
        self.assertEqual(AULA_C_REQUEST[:8], b"\x00\xaa\x10\x38\x00\x00\x00\x01")
        data = bytearray(64)
        data[0:4] = b"\x55\x10\x38\x00"
        data[12:16] = b"\xa6\x38\x12\x27"
        data[25] = 23
        self.assertEqual(parse_aula_c(bytes(data)), (23, None, "aula-c"))
        self.assertEqual(parse_aula_c(bytes([0]) + bytes(data)),
                         (23, None, "aula-c"))

    def test_f87_v2c_33_byte_dongle(self):
        self.assertEqual(len(AULA_C_DONGLE_REQUEST), 33)
        data = bytearray(32)
        data[0:4] = b"\x55\x10\x18\x00"
        data[12:16] = b"\xa6\x38\x12\x27"
        data[25] = 100
        self.assertEqual(parse_aula_c_dongle(bytes(data)),
                         (100, None, "aula-c-dongle"))
        data[12:16] = b"\x00\x00\x00\x00"
        self.assertIsNone(parse_aula_c_dongle(bytes(data)))

    def test_aula_wl_request_and_sample(self):
        """3554:FA09 CompX 接收器：F87Pro 实机回复样本。"""
        self.assertEqual(len(AULA_WL_REQUEST), 20)
        self.assertEqual(AULA_WL_REQUEST[:2], b"\x13\x05")
        sample = bytes([0x13, 0x0A, 0x01, 0x00, 0x04, 0x05, 0x64, 0x01]
                       + [0] * 11 + [0x8C])
        self.assertEqual(len(sample), 20)
        self.assertEqual(parse_aula_wl(sample), (100, None, "aula-wl"))
        self.assertEqual(parse_aula_wl(bytes([0]) + sample),
                         (100, None, "aula-wl"))

    def test_aula_wl_rejects_zero_type_and_bad_header(self):
        sample = bytearray([0x13, 0x0A, 0x01, 0x00, 0x04, 0x05, 0x64, 0x01]
                           + [0] * 11 + [0x8C])
        sample[6] = 0
        self.assertIsNone(parse_aula_wl(bytes(sample)))
        sample[6] = 100
        sample[7] = 0x02
        self.assertIsNone(parse_aula_wl(bytes(sample)))
        sample[7] = 0x01
        sample[0] = 0x12
        self.assertIsNone(parse_aula_wl(bytes(sample)))

    def test_aula_wl_4a_has_charging_flag(self):
        """Octans 同款 13 4A：byte[6] 高半字节 1 = 充电。"""
        sample = bytes([0x13, 0x4A, 0x01, 0x00, 0x04, 0x64, 0x10]
                       + [0] * 12 + [0xD6])
        self.assertEqual(len(sample), 20)
        self.assertEqual(parse_aula_wl_4a(sample),
                         (100, True, "aula-4a", False))
        full = bytearray(sample)
        full[6] = 0x11
        full[19] = 0xD7
        self.assertEqual(parse_aula_wl_4a(bytes(full)),
                         (100, True, "aula-4a", True))
        self.assertEqual(len(AULA_WL_REQUEST_4A), 20)
        self.assertEqual(AULA_WL_REQUEST_4A[:3], b"\x13\x4A\x01")
        self.assertEqual(len(AULA_WL_REQUEST_CA), 20)
        self.assertEqual(AULA_WL_REQUEST_CA[:2], b"\x13\xCA")

    def test_aula_wl_4a_rejects_bad_checksum_and_header(self):
        sample = bytearray([0x13, 0x4A, 0x01, 0x00, 0x04, 0x64, 0x10]
                           + [0] * 12 + [0xD6])
        sample[19] = 0x00
        self.assertEqual(parse_aula_wl_4a(bytes(sample)),
                         (100, True, "aula-4a", False))  # 0 = 老固件不填校验
        sample[19] = 0xAA
        self.assertIsNone(parse_aula_wl_4a(bytes(sample)))
        sample[19] = 0xD6
        sample[1] = 0x0A
        self.assertIsNone(parse_aula_wl_4a(bytes(sample)))

    def test_aula_wl_model_name(self):
        self.assertEqual(
            model_name_for(0x3554, 0xFA09, "2.4G Wireless Receiver"),
            "AULA F87Pro / 狼蛛 2.4G 键盘")

    def test_aula_wl_provider_reads_20_byte_sample(self):
        class FakeChannel:
            def transact(self, req, match=None, timeout=0):
                return bytes([0x13, 0x0A, 0x01, 0x00, 0x04, 0x05, 0x64, 0x01]
                             + [0] * 11 + [0x8C])

        p = AulaKeyboardProvider()
        p.dev = a_dev(0x3554, 0xFA09, 0xFF02, 20, "2.4G Wireless Receiver",
                      usage=2)
        p._ch = FakeChannel()
        got = p.read()
        self.assertIsNotNone(got)
        self.assertEqual(got.pct, 100)
        self.assertIsNone(got.charging)
        self.assertEqual(got.source, "aula-wl")
        self.assertEqual(got.raw, "20B")

    def test_aula_wl_does_not_return_cached_hold(self):
        """2.4G 键盘醒着时不能用 hold 缓存，否则 UI 会误标“休眠中”。"""
        class FakeChannel:
            calls = 0

            def transact(self, req, match=None, timeout=0):
                self.calls += 1
                return bytes([0x13, 0x4A, 0x01, 0x00, 0x04, 0x64, 0x10]
                             + [0] * 12 + [0xD6])

        p = AulaKeyboardProvider()
        p.dev = a_dev(0x3554, 0xFA09, 0xFF02, 20, "2.4G Wireless Receiver",
                      usage=2)
        p._ch = FakeChannel()
        p._last = 50
        p._last_mono = time.monotonic()
        got = p.read()
        self.assertIsNotNone(got)
        self.assertEqual(got.pct, 100)
        self.assertTrue(got.charging)
        self.assertEqual(got.source, "aula-4a")
        self.assertEqual(p._ch.calls, 1)

    def test_cable_endpoint_marks_charging_without_inventing_pct(self):
        """F87 Pro V2 C 的有线端点：协议没有充电位，但插线就是充电。

        只补 charging=True，让 Runtime 的插线跳升防线生效；百分比仍来自
        协议第 25 字节，不在这里编。
        """
        class FakeChannel:
            def transact(self, req, match=None, timeout=0):
                data = bytearray(65)
                data[0] = 0
                data[1:5] = b"\x55\x10\x38\x00"
                data[13:17] = b"\xa6\x38\x12\x27"
                data[26] = 23
                return bytes(data)

        p = AulaKeyboardProvider()
        p.dev = a_dev(0x38A6, 0x2712, 0xFF68, 65, "AULA F87 Pro V2 C")
        p._ch = FakeChannel()
        got = p.read()
        self.assertIsNotNone(got)
        self.assertEqual(got.pct, 23)
        self.assertTrue(got.charging)
        self.assertEqual(got.source, "aula-c")


class AtkKeyboardTests(unittest.TestCase):
    def test_request_echo_seq(self):
        req = build_request(7, vgn=False)
        self.assertEqual(len(req), 32)
        self.assertEqual(req[0], 0x04)
        self.assertEqual(req[1:3], b"\x07\x00")
        self.assertEqual(req[3], 0x1A)
        self.assertEqual(req[4], 0)
        self.assertEqual(build_request(7, vgn=True)[4], 0x06)

    def test_reply_with_charging(self):
        data = bytearray(32)
        data[0], data[1], data[2], data[3] = 0x04, 7, 0, 0x1A
        data[8], data[9] = 55, 1
        self.assertEqual(parse_reply(bytes(data), 7), (55, True, "atk-kb"))

    def test_reply_must_match_seq(self):
        data = bytearray(32)
        data[0], data[1], data[2], data[3] = 0x04, 8, 0, 0x1A
        data[8] = 55
        self.assertIsNone(parse_reply(bytes(data), 7))

    def test_sleeping_frame_is_not_zero(self):
        data = bytearray(32)
        data[0], data[1], data[2], data[3] = 0x04, 7, 0, 0xFF
        data[8] = 0
        self.assertIsNone(parse_reply(bytes(data), 7))

    def test_vgn_product(self):
        self.assertTrue(is_vgn("VGN S99 2.4G Dongle"))
        self.assertFalse(is_vgn("ATK V75X 2.4G Dongle"))


class MchoseKeyboardTests(unittest.TestCase):
    def _reply(self, pct=72, charging=True):
        data = bytearray(64)
        data[0], data[1], data[4], data[5], data[6], data[7] = 0xAA, 0x05, 56, 0, 0, 0
        data[8 + 32] = pct | (0x80 if charging else 0)
        data[3] = (data[4] + data[5] + data[6] + data[7]
                   + sum(data[8:8 + 56])) & 0xFF
        return bytes(data)

    def test_request_is_zero_report_65(self):
        req = mchose_request()
        self.assertEqual(len(req), 65)
        self.assertEqual(req[0], 0)
        self.assertEqual(req[1:3], b"\x55\x05")
        self.assertEqual(req[4], 56)

    def test_reply_with_charging(self):
        self.assertEqual(mchose_parse(self._reply(72, True)), (72, True, "mchose-kb"))

    def test_reply_bad_checksum(self):
        data = bytearray(self._reply(72, False))
        data[3] ^= 0x01
        self.assertIsNone(mchose_parse(bytes(data)))

    def test_report_id_prefix_is_accepted(self):
        self.assertEqual(mchose_parse(bytes([0]) + self._reply(33, False)),
                         (33, False, "mchose-kb"))


class MchoseQhwKeyboardTests(unittest.TestCase):
    def _reply(self, seq, pct=68, charge=0):
        body = bytearray([1, 3, 2, 4, 9, 0, seq, charge, pct])
        return bytes([0x4D]) + bytes(body)

    def test_request_shape(self):
        req = qhw_request(7)
        self.assertEqual(len(req), 9)
        self.assertEqual(req[0], 0x4D)
        self.assertEqual(req[1:8], bytes([1, 3, 0, 4, 9, 0, 7]))
        self.assertEqual(req[8], 0x0E ^ 7)

    def test_reply_and_charging(self):
        self.assertEqual(qhw_parse(self._reply(7, 68, 0), 7), (68, False, "mchose-qhw"))
        self.assertEqual(qhw_parse(self._reply(7, 68, 1), 7), (68, True, "mchose-qhw"))

    def test_sequence_mismatch_and_zero_are_rejected(self):
        self.assertIsNone(qhw_parse(self._reply(8, 68, 0), 7))
        self.assertIsNone(qhw_parse(self._reply(7, 0, 0), 7))


class PmoKeyboardTests(unittest.TestCase):
    def _frame(self, cmd, level=0, charge=0, info=False):
        data = bytearray(32)
        data[0] = 0xAA
        data[1] = cmd
        data[7] = 0x55
        if info:
            data[19] = 102
        else:
            data[8] = level
            data[9] = charge
        return bytes(data)

    def test_request_is_rdr_frame(self):
        frame = pmo_request(0x30, length=24, size=33)
        self.assertEqual(len(frame), 33)
        self.assertEqual(frame[:6], b"\x00\xaa\x30\x00\x00\x18")

    def test_battery_and_info(self):
        self.assertEqual(pmo_battery(self._frame(0x30, 64, 0)), (64, False, "pmo"))
        self.assertEqual(pmo_battery(self._frame(0x30, 64, 1)), (64, True, "pmo"))
        self.assertEqual(pmo_battery(self._frame(0x30, 0, 0)), None)
        self.assertEqual(pmo_info(self._frame(0x12, info=True)), "PMO P75")

    def test_bad_success_bit_and_unknown_info_are_rejected(self):
        data = bytearray(self._frame(0x12, info=True))
        data[7] = 0
        self.assertIsNone(pmo_info(bytes(data)))
        data = bytearray(self._frame(0x12, info=True))
        data[19] = 0
        self.assertIsNone(pmo_info(bytes(data)))


class CatalogGateTests(unittest.TestCase):
    def test_aula_keyboard_is_autoaddable_only_with_product_and_length(self):
        dev = a_dev(0x0C45, 0xFEFE, 0xFF60, 33, "AULA F87ProV2D Dongle",
                    usage=0x61)
        spec = catalog.suggest_spec(dev)
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "aula")
        self.assertEqual(spec["output_len"], 33)
        bad_product = a_dev(0x0C45, 0xFEFE, 0xFF60, 33, "Other Keyboard",
                            usage=0x61)
        self.assertIsNone(catalog.suggest_spec(bad_product))
        wrong_len = a_dev(0x0C45, 0xFEFE, 0xFF60, 65, "AULA F87ProV2D Dongle",
                          usage=0x61)
        self.assertIsNone(catalog.suggest_spec(wrong_len))

    def test_sonix_product_gate(self):
        spec = catalog.suggest_spec(
            a_dev(0x05AC, 0x024F, 0xFF60, 33, "AULA F108Pro Dongle", usage=0x61))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "aula")

    def test_aula_wl_f87pro_gate(self):
        spec = catalog.suggest_spec(
            a_dev(0x3554, 0xFA09, 0xFF02, 20, "2.4G Wireless Receiver", usage=2))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "aula")
        self.assertEqual(spec["kind"], "kb")
        self.assertEqual(spec["usage_page"], "0xFF02")
        # 同一个 VID/PID 下的 17 字节鼠标集合不能当成键盘电量通道
        self.assertIsNone(catalog.suggest_spec(
            a_dev(0x3554, 0xFA09, 0xFF02, 17, "2.4G Wireless Receiver", usage=2)))
        # 产品串不对不发查询
        self.assertIsNone(catalog.suggest_spec(
            a_dev(0x3554, 0xFA09, 0xFF02, 20, "Other Receiver", usage=2)))

    def test_f87_v2c_endpoint_gate(self):
        spec = catalog.suggest_spec(
            a_dev(0x38A6, 0x2712, 0xFF68, 65, "AULA F87ProV2C", usage=0x61))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "aula")
        self.assertEqual(spec["output_len"], 65)
        # 同 VID/PID 但产品串不是 F87ProV2C 时不发查询
        self.assertIsNone(catalog.suggest_spec(
            a_dev(0x38A6, 0x2712, 0xFF68, 65, "Other Keyboard", usage=0x61)))

    def test_f87_v2c_dongle_gate(self):
        spec = catalog.suggest_spec(
            a_dev(0x0C45, 0xFEFC, 0xFF80, 33,
                  "AULA F87ProV2C Dongle", usage=0x01))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "aula")
        self.assertEqual(spec["usage_page"], "0xFF80")

    def test_atk_keyboard_entry(self):
        spec = catalog.suggest_spec(
            a_dev(0x320F, 0x5088, 0xFF1C, 32, "VGN S99 2.4G Dongle", usage=0x92))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "atk_keyboard")
        self.assertEqual(spec["kind"], "keyboard")

    def test_mchose_keyboard_entry(self):
        spec = catalog.suggest_spec(
            a_dev(0x3837, 0x3033, 0x0001, 65, "MCHOSE G75 V2 2.4G", usage=0))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "mchose_keyboard")
        self.assertEqual(spec["output_len"], 65)

    def test_pmo_keyboard_entry(self):
        spec = catalog.suggest_spec(
            a_dev(0x36B0, 0x3002, 0xFF60, 33, "PMO RDR Dongle", usage=0x61))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "pmo_keyboard")
        self.assertEqual(spec["kind"], "keyboard")

    def test_mchose_qhw_entry(self):
        spec = catalog.suggest_spec(
            a_dev(0x3837, 0x1015, 0xFF80, 9, "MCHOSE G98 V3 2.4G",
                  usage=1, in_len=11))
        self.assertIsNotNone(spec)
        self.assertEqual(spec["provider"], "mchose_qhw_keyboard")
        self.assertEqual(spec["input_len"], 11)


class RegistryExactMatchTests(unittest.TestCase):
    def test_picks_33_byte_usage61_not_65_byte_config_collection(self):
        # 同一接收器常见两个 FF60:0061：MI_03=33B 数据、MI_04=65B 配置。
        # 先枚举到的往往是 65B；没有精确长度过滤时首枪永远打错集合。
        short = a_dev(0x0C45, 0xFEFE, 0xFF60, 33,
                      "AULA F87ProV2D Dongle", usage=0x61)
        long = a_dev(0x0C45, 0xFEFE, 0xFF60, 65,
                     "AULA F87ProV2D Dongle", usage=0x61)
        long.path, short.path = "long", "short"
        got = registry._match_device(
            [long, short], 0x0C45, 0xFEFE, 0xFF60,
            want_usage=0x61, want_in_len=33, want_out_len=33)
        self.assertEqual(got.path, "short")


if __name__ == "__main__":
    unittest.main()

