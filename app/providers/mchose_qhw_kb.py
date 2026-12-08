# -*- coding: utf-8 -*-
"""MCHOSE QHW 2.4G 键盘（G98 V3 / K87 V3 / G87 V3）只读电量。

协议事实来自 M HUB / CZ SDK（M1/M2）：FF80:0001，Report ID 0x4D，
请求 ``01 03 00 04 09 00 seq (0E^seq)``，应答
``01 03 02 04 09 00 seq charge level``。

QHW 的校验字节算法官方没有公开，MyFinder 也没有编一个 XOR 校验；
这里同样不猜：只校验固定头、序号、充电态和 1..100 的电量。读不到
或 0% 一律返回 None，由 Runtime 保留旧值。
"""
from __future__ import annotations

import logging
import time

from app.core.device import Reading
from app.providers.atk_proto import HidReportChannel
from app.providers.base import Provider
from ..core import diag

LOGGER = logging.getLogger(__name__)

VID = 0x3837
PID = 0x1015
COLLECTION_PAGE = 0xFF80
COLLECTION_USAGE = 0x0001
REPORT_ID = 0x4D
INPUT_BYTES = 11
OUTPUT_BYTES = 9
ASK_INTERVAL_SEC = 60
MODELS = {
    "mchose g98 v3 2.4g": "MCHOSE G98 V3",
    "mchose k87 v3 2.4g": "MCHOSE K87 V3",
    "mchose g87 v3 2.4g": "MCHOSE G87 V3",
}


def build_request(sequence):
    if type(sequence) is not int or not 0 <= sequence <= 255:
        raise ValueError("invalid QHW sequence")
    body = [1, 3, 0, 4, 9, 0, sequence, 0x0E ^ sequence]
    return bytes([REPORT_ID] + body)


def _payload(report):
    data = bytes(report or b"")
    if data and data[0] == REPORT_ID and len(data) in (INPUT_BYTES, INPUT_BYTES - 1):
        return data[1:]
    if len(data) in (INPUT_BYTES, INPUT_BYTES - 1):
        return data
    return None


def parse_reply(report, sequence):
    data = _payload(report)
    if data is None or len(data) < 9:
        return None
    if data[:7] != bytes([1, 3, 2, 4, 9, 0, sequence]):
        return None
    charge, level = data[7], data[8]
    if charge not in (0, 1, 2):
        return None
    if not 1 <= level <= 100:
        return None
    return level, charge == 1, "mchose-qhw"


def model_name_for(product):
    return MODELS.get((product or "").strip().casefold(), "MCHOSE QHW 无线键盘")


class MchoseQhwKeyboardProvider(Provider):
    name = "mchose_qhw_keyboard"
    device_kind = "keyboard"

    def __init__(self):
        super().__init__()
        self._ch = None
        self._seq = 0
        self._last = None
        self._last_charge = False
        self._last_mono = 0.0
        self.model_name = "MCHOSE QHW 无线键盘"

    def attach(self, dev):
        super().attach(dev)
        self._ch = None
        self._seq = 0
        self._last = None
        self._last_charge = False
        self._last_mono = 0.0
        self.model_name = model_name_for(getattr(dev, "product", ""))
        return self

    def read(self):
        if self.dev is None:
            return None
        if (self._last is not None
                and time.monotonic() - self._last_mono < ASK_INTERVAL_SEC):
            return Reading(self._last, charging=self._last_charge,
                           source="mchose-qhw-hold", raw="cached")
        if not self._ensure():
            return None
        seq = self._seq
        self._seq = (seq + 1) & 0xFF
        try:
            reply = self._ch.transact(
                build_request(seq),
                match=lambda raw: parse_reply(raw, seq) is not None,
                timeout=0.7)
            parsed = parse_reply(reply, seq)
            if parsed is None:
                return None
            pct, charging, source = parsed
            self._last = pct
            self._last_charge = charging
            self._last_mono = time.monotonic()
            return Reading(pct, charging=charging, source=source, raw="QHW")
        except Exception as exc:
            diag.note("mchose_qhw.read", "MCHOSE QHW 键盘查询失败", exc)
            self._drop()
            return None

    def close(self):
        self._drop()

    def _ensure(self):
        if self._ch is not None:
            return True
        try:
            if int(getattr(self.dev, "input_len", 0) or 0) != INPUT_BYTES:
                return False
            if int(getattr(self.dev, "output_len", 0) or 0) != OUTPUT_BYTES:
                return False
            self._ch = HidReportChannel(
                self.dev, report_id=REPORT_ID, buffer_size=INPUT_BYTES,
                timeout=0.7, retries=2)
            self._ch.open()
            return True
        except Exception as exc:
            LOGGER.debug("MCHOSE QHW 通道打不开：%s", exc)
            self._ch = None
            return False

    def _drop(self):
        if self._ch is not None:
            try:
                self._ch.close()
            except Exception as exc:
                diag.note("hid.close", "关闭 MCHOSE QHW 句柄失败", exc)
            self._ch = None


__all__ = ["VID", "PID", "MODELS", "MchoseQhwKeyboardProvider",
           "build_request", "parse_reply", "model_name_for"]
