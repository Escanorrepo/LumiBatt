# -*- coding: utf-8 -*-
"""PMO / WOB RDR 2.4G 键盘电量（只读）。

协议来自 MyFinder 对 PMO 官方 PMOHub Web 包（RDR 协议）与真机抓包的整理，
按本项目的规则重写：使用页 FF60:0061、0 号报告、33/65 字节；每条请求
都必须回显命令/偏移并带 0x55 成功位。

会话顺序：START_COMM(0x10) -> GET_DEVICEINFO(0x12，仅共享接收器)
-> GET_BATTERY_STATUS(0x30) -> STOP_COMM(0x11)。共享接收器还必须在
DEVICEINFO 里认出 PMO 的 keyboardType 101/102/103/151，或回显 PMO 的
USB VID/PID；认不出就不读，避免把 36B0:3002 后面别的键盘当成 PMO。

产品串/型号门禁：
  * 36B0:3002 是 PMO 共享接收器；
  * 36B0:3004/302B/3009/3012 是 Aurora 80 / P75 / Wave75 / PMO 80 的线连端点。

充电位来自 PMOHub 的 frame[9]；0/1 以外的值整帧不采纳，充电态按回包
原样显示，不根据“连着线”猜。
"""
from __future__ import annotations

import logging
import time

from app.core.device import Reading
from app.providers.atk_proto import HidReportChannel
from app.providers.base import Provider
from ..core import diag

LOGGER = logging.getLogger(__name__)

VID = 0x36B0
RECEIVER_PID = 0x3002
PIDS = {
    0x3002: "PMO 2.4G 键盘",
    0x3004: "PMO Aurora 80",
    0x302B: "PMO P75",
    0x3009: "PMO Wave75",
    0x3012: "PMO 80",
}
USB_PIDS = {0x3004: "PMO Aurora 80", 0x302B: "PMO P75",
            0x3009: "PMO Wave75", 0x3012: "PMO 80"}
KEYBOARD_TYPES = {101: "PMO Aurora 80", 102: "PMO P75",
                  103: "PMO Wave75", 151: "PMO 80"}
COLLECTION_PAGE = 0xFF60
COLLECTION_USAGE = 0x0061
REPORT_ID = 0x00
SUPPORTED_SIZES = (33, 65)
START_COMM = 0x10
STOP_COMM = 0x11
DEVICE_INFO = 0x12
BATTERY_STATUS = 0x30
SUCCESS = 0x55
ASK_INTERVAL_SEC = 300


def build_request(cmd, offset=0, length=56, size=33):
    """RDR 请求：0 号报告 + AA cmd offset(2) length(1) + 0..."""
    if cmd not in (START_COMM, STOP_COMM, DEVICE_INFO, BATTERY_STATUS):
        raise ValueError("undocumented PMO command")
    if size not in SUPPORTED_SIZES:
        raise ValueError("unsupported PMO report size")
    frame = bytearray(size)
    frame[0] = REPORT_ID
    frame[1] = 0xAA
    frame[2] = cmd
    frame[3] = offset & 0xFF
    frame[4] = (offset >> 8) & 0xFF
    frame[5] = length & 0xFF
    return bytes(frame)


def _payload(report, size):
    """Return payload without report ID; accepts 32/64 or 33/65. """
    data = bytes(report or b"")
    if len(data) == size - 1:
        return data
    if len(data) == size and data[0] == REPORT_ID:
        return data[1:]
    return None


def _valid(raw, cmd, size, offset=0):
    data = _payload(raw, size)
    if data is None:
        return None
    if len(data) < 8:
        return None
    if data[0] != 0xAA or data[1] != cmd:
        return None
    if data[2] != (offset & 0xFF) or data[3] != ((offset >> 8) & 0xFF):
        return None
    if data[7] != SUCCESS:
        return None
    return data


def parse_device_info(raw, size=33):
    """Recognise PMO keyboardType or echoed USB VID/PID. Never guess."""
    data = _valid(raw, DEVICE_INFO, size)
    if data is None or len(data) <= 19:
        return None
    kb_type = int(data[19])
    if kb_type in KEYBOARD_TYPES:
        return KEYBOARD_TYPES[kb_type]
    # #1288 Wave75 / #1330 P75 的 firmware 会回 AA BB <VID LE> <PID LE>
    if data[8:10] == b"\xAA\xBB":
        vid = int.from_bytes(data[10:12], "little")
        pid = int.from_bytes(data[12:14], "little")
        if vid == VID:
            return USB_PIDS.get(pid)
    return None


def parse_battery(raw, size=33):
    data = _valid(raw, BATTERY_STATUS, size)
    if data is None or len(data) < 10:
        return None
    level = data[8]
    charge = data[9]
    if not 1 <= level <= 100 or charge not in (0, 1):
        return None
    return level, charge == 1, "pmo"


class PmoKeyboardProvider(Provider):
    name = "pmo_keyboard"
    device_kind = "keyboard"

    def __init__(self):
        super().__init__()
        self._ch = None
        self._size = 33
        self._last = None
        self._last_charge = False
        self._last_mono = 0.0
        self.model_name = ""

    def attach(self, dev):
        super().attach(dev)
        self._ch = None
        self._size = 33
        self._last = None
        self._last_charge = False
        self._last_mono = 0.0
        self.model_name = PIDS.get(getattr(dev, "pid", 0), "PMO 无线键盘")
        return self

    def read(self):
        if self.dev is None:
            return None
        if (self._last is not None
                and time.monotonic() - self._last_mono < ASK_INTERVAL_SEC):
            return Reading(self._last, charging=self._last_charge,
                           source="pmo-hold", raw="cached")
        if not self._ensure():
            return None
        pid = getattr(self.dev, "pid", 0)
        try:
            started = self._ch.transact(
                build_request(START_COMM, size=self._size),
                match=lambda raw: _valid(raw, START_COMM, self._size) is not None,
                timeout=0.6)
            if started is None:
                return None
            model = PIDS.get(pid)
            if pid == RECEIVER_PID:
                info = self._ch.transact(
                    build_request(DEVICE_INFO, size=self._size),
                    match=lambda raw: parse_device_info(raw, self._size) is not None,
                    timeout=0.8)
                model = parse_device_info(info, self._size) if info else None
                if not model:
                    return None
                self.model_name = model
            battery = self._ch.transact(
                build_request(BATTERY_STATUS, length=24, size=self._size),
                match=lambda raw: parse_battery(raw, self._size) is not None,
                timeout=0.8)
            parsed = parse_battery(battery, self._size)
            if parsed is None:
                return None
            pct, charging, source = parsed
            self._last = pct
            self._last_charge = charging
            self._last_mono = time.monotonic()
            return Reading(pct, charging=charging, source=source,
                           raw=f"{self._size}B")
        except Exception as exc:
            diag.note("pmo.read", "PMO 键盘查询失败", exc)
            self._drop()
            return None
        finally:
            # 关闭会话，别让键盘一直停在厂商命令态。
            if self._ch is not None:
                try:
                    self._ch.transact(
                        build_request(STOP_COMM, size=self._size),
                        match=lambda raw: _valid(raw, STOP_COMM, self._size) is not None,
                        timeout=0.2)
                except Exception:
                    pass

    def close(self):
        self._drop()

    def _ensure(self):
        if self._ch is not None:
            return True
        try:
            out = int(getattr(self.dev, "output_len", 33) or 33)
            inp = int(getattr(self.dev, "input_len", 33) or 33)
            size = out if out in SUPPORTED_SIZES else 33
            if inp != size:
                # 只接受输入/输出同长的集合；33 和 65 都行，混搭不接受
                return False
            self._size = size
            self._ch = HidReportChannel(
                self.dev, report_id=REPORT_ID, buffer_size=size,
                timeout=0.9, retries=2)
            self._ch.open()
            return True
        except Exception as exc:
            LOGGER.debug("PMO 通道打不开：%s", exc)
            self._ch = None
            return False

    def _drop(self):
        if self._ch is not None:
            try:
                self._ch.close()
            except Exception as exc:
                diag.note("hid.close", "关闭 PMO 句柄失败", exc)
            self._ch = None


__all__ = ["VID", "PIDS", "PmoKeyboardProvider", "build_request",
           "parse_device_info", "parse_battery"]
