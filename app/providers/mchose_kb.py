# -*- coding: utf-8 -*-
"""MCHOSE 2.4G 键盘电量（GLW 协议，只读）。

参考 BatteryHub 的 `mchose_keyboard.cpp`（协议来自 MCHOSE 官方 M HUB 的
GLW 类：`_simpleGetCommand` / `getFuncConfig` / `parseBaseFuncConfigStruct`，
在真机 G75 V2 上确认过），按本项目规则重写：

  * 集合 0001:0000 或 FF31:0074，65 字节（含 0 号报告 ID）；
  * 请求 55 05 00 00 38 00 00 00 ...，命令 05、偏移 0、长度 56；
  * 回复 AA 05 ...，第 3 字节是 size+offset+payload 的和校验，
    第 8+32 字节的 bit7 是充电、低 7 位是电量。

只认产品串包含 MCHOSE 且为 2.4G 的集合；不是这个接收器就一行都不发。
G75 V2 / G87 V2 / K99 V3 / K87S 共用 3837:3033，但 K87S 走另一套 QHW
协议，不会回这个帧；读不到就返回 None，不显示幽灵电量。

接收器超过 5 分钟才问一次，避免把键盘反复叫醒。
"""
from __future__ import annotations

import logging
import time

from app.core.device import Reading
from app.providers.atk_proto import HidReportChannel
from app.providers.base import Provider
from ..core import diag

LOGGER = logging.getLogger(__name__)

MCHOSE_VID = 0x3837
MCHOSE_PID = 0x3033
REPORT_ID = 0x00
PACKET = 65
FLAG_REQ = 0x55
FLAG_REPLY = 0xAA
CMD_FUNC_CONFIG = 0x05
PAYLOAD = 8
BATTERY_OFFSET = 32
ASK_INTERVAL_SEC = 300


def build_request(size=PACKET):
    """0 号报告 + 64 字节载荷；读命令没有 payload，校验字节写 0。"""
    buf = bytearray(max(PACKET, int(size or PACKET)))
    buf[0] = REPORT_ID
    buf[1] = FLAG_REQ
    buf[2] = CMD_FUNC_CONFIG
    buf[3] = 0x00
    buf[4] = 56          # size
    buf[5] = 0x00        # offset lo
    buf[6] = 0x00        # offset hi
    buf[7] = 0x00
    return bytes(buf)


def _payload(report):
    if not report:
        return None
    data = bytes(report)
    if len(data) == PACKET - 1:
        return data
    if len(data) == PACKET and data[0] == REPORT_ID:
        return data[1:]
    return None


def parse_reply(report):
    """解析 GLW 回包 -> (pct, charging, source)；校验不过返回 None。"""
    data = _payload(report)
    if data is None or len(data) < PAYLOAD + BATTERY_OFFSET + 1:
        return None
    if data[0] != FLAG_REPLY or data[1] != CMD_FUNC_CONFIG:
        return None
    if data[5] != 0 or data[6] != 0:
        return None
    size = data[4]
    if size < BATTERY_OFFSET + 1 or PAYLOAD + size > len(data):
        return None
    total = data[4] + data[5] + data[6] + data[7]
    for byte in data[PAYLOAD:PAYLOAD + size]:
        total += byte
    if (total & 0xFF) != data[3]:
        return None
    raw = data[PAYLOAD + BATTERY_OFFSET]
    pct = raw & 0x7F
    charging = bool(raw & 0x80)
    if not 1 <= pct <= 100:
        return None
    return pct, charging, "mchose-kb"


def model_name_for(product):
    name = (product or "").strip()
    suffix = " 2.4G"
    if len(name) > len(suffix) and name[-len(suffix):].casefold() == suffix.casefold():
        name = name[:-len(suffix)]
    return name or "MCHOSE 无线键盘"


class MchoseKeyboardProvider(Provider):
    """MCHOSE G75 V2 / G87 V2 / K99 V3 等 2.4G 键盘，只读电量。"""

    name = "mchose_keyboard"
    device_kind = "keyboard"

    def __init__(self):
        super().__init__()
        self._ch = None
        self._last = None
        self._last_wall = 0.0
        self._last_mono = 0.0
        self.model_name = ""

    def attach(self, dev):
        super().attach(dev)
        self._ch = None
        self._last = None
        self._last_wall = 0.0
        self._last_mono = 0.0
        self.model_name = model_name_for(getattr(dev, "product", ""))
        return self

    def read(self):
        if self.dev is None:
            return None
        if (self._last is not None
                and time.monotonic() - self._last_mono < ASK_INTERVAL_SEC):
            return Reading(self._last, charging=None, source="mchose-kb-hold",
                           raw="cached")
        if not self._ensure():
            return None
        try:
            reply = self._ch.transact(
                build_request(getattr(self.dev, "output_len", PACKET) or PACKET),
                match=lambda rep: parse_reply(rep) is not None,
                timeout=0.7)
        except Exception as exc:
            diag.note("mchose_kb.read", "MCHOSE 键盘查询失败", exc)
            self._drop()
            return None
        parsed = parse_reply(reply)
        if parsed is None:
            return None
        pct, charging, source = parsed
        self._last = pct
        self._last_wall = time.time()
        self._last_mono = time.monotonic()
        return Reading(pct, charging=charging, source=source, raw=f"{len(reply)}B")

    def close(self):
        self._drop()

    def _ensure(self):
        if self._ch is not None:
            return True
        try:
            size = max(PACKET, int(getattr(self.dev, "output_len", PACKET) or PACKET))
            self._ch = HidReportChannel(
                self.dev, report_id=REPORT_ID, buffer_size=size,
                timeout=0.8, retries=2)
            self._ch.open()
            return True
        except Exception as exc:
            LOGGER.debug("MCHOSE 键盘通道打不开：%s", exc)
            self._ch = None
            return False

    def _drop(self):
        if self._ch is not None:
            try:
                self._ch.close()
            except Exception as exc:
                diag.note("hid.close", "关闭 MCHOSE 键盘句柄失败", exc)
            self._ch = None


__all__ = [
    "MCHOSE_VID", "MCHOSE_PID", "MchoseKeyboardProvider",
    "build_request", "parse_reply", "model_name_for",
]
