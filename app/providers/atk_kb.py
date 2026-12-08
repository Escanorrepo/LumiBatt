# -*- coding: utf-8 -*-
"""ATK / VGN / VXE 2.4G 键盘电量（只读）。

协议来自 BatteryHub 的 `atk_keyboard.cpp` 与其列出的 ATK HUB / VGN HUB
前端、HaloBattery（MIT）实机记录，按本项目规则重写：

* 集合 FF1C:0092，输出报 04，32 字节（部分 Z87 是 64 字节）；
* 请求 [04][seq lo][seq hi][1A][00 或 06][00 ...]
* 回复 [04][seq lo][seq hi][1A][..][00 00][..][pct][state]
  state 0=放电，1/2=充电；pct 必须在 1..100。

电池查询带序号，必须回显本次序号，否则会把上一轮迟到帧当成本轮答案。
接收器超过 5 分钟才问一次，线连每次轮询都可问；读不到就返回 None，
由 Runtime 保留旧值并变灰，绝不补一个假百分比。

产品串是硬门禁：320F:5088 被 ATK、VGN、VXE、Feker 等多个品牌共用，
只认开源实现里已经出现过的产品名；不在表里的接收器不发查询。
"""
from __future__ import annotations

import logging
import time

from app.core.device import Reading
from app.providers.atk_proto import HidReportChannel
from app.providers.base import Provider
from ..core import diag

LOGGER = logging.getLogger(__name__)

ATK_VID = 0x320F
ATK_RECEIVER_PID = 0x5088
ATK_CABLE_PID = 0x5055
Z87_VID = 0x373B
Z87_RECEIVER_PID = 0x1012
Z87_V100_PID = 0x305F

REPORT_ID = 0x04
CMD_BATTERY = 0x1A
ASK_INTERVAL_SEC = 300

# 产品串 -> 显示名；值为 True 表示按 VGN HUB 的字节 06 发。
MODELS = {
    "atk v75x 2.4g dongle": ("ATK V75X", False),
    "atk v75x": ("ATK V75X", False),
    "vgn s99 2.4g dongle": ("VGN S99", True),
    "vgn s99": ("VGN S99", True),
    "vgn v98pro v2 2.4g dongle": ("VGN V98 Pro V2", True),
    "vgn v98pro v2": ("VGN V98 Pro V2", True),
    "vgn v98 pro 2.4g dongle": ("VGN V98 Pro", True),
    "vgn v98pro": ("VGN V98 Pro", True),
    "vgn n75 pro 2.4g dongle": ("VGN N75 Pro", True),
    "vgn n75 pro": ("VGN N75 Pro", True),
    "vgn vxe75 v2 2.4g dongle": ("VGN VXE75 V2", True),
    "vgn vxe75 v2": ("VGN VXE75 V2", True),
    "vgn vxe75 2.4g dongle": ("VGN VXE75", True),
    "vgn vxe75": ("VGN VXE75", True),
    "vxe v87 2.4g dongle": ("VXE V87", True),
    "vxe v87": ("VXE V87", True),
    "vxe v87 rgb": ("VXE V87 RGB", True),
    # Feker Alice80 等使用同一颗 Evision 控制器的公版接收器
    "wireless gaming keyboard": ("无线机械键盘（Evision）", False),
    "rainy 75": ("Wobkey Rainy 75", False),
}

Z87_MODELS = {
    "atk z87 dongle": ("ATK Z87", False),
    "atk v100 2.4g dongle": ("ATK V100", False),
}


def _clean_product(product):
    name = (product or "").strip()
    suffix = " 2.4G Dongle"
    if len(name) > len(suffix) and name[-len(suffix):].casefold() == suffix.casefold():
        return name[:-len(suffix)]
    return name


def model_for(product):
    folded = (product or "").strip().casefold()
    if folded in MODELS:
        return MODELS[folded]
    if folded in Z87_MODELS:
        return Z87_MODELS[folded]
    return None


def is_vgn(product):
    folded = (product or "").strip().casefold()
    model = MODELS.get(folded)
    return bool(model and model[1])


def build_request(seq, vgn=False, size=32):
    """构造 32/64 字节输出报；第一个字节 04 是报告 ID。"""
    size = max(32, int(size or 32))
    buf = bytearray(size)
    buf[0] = REPORT_ID
    buf[1] = seq & 0xFF
    buf[2] = (seq >> 8) & 0xFF
    buf[3] = CMD_BATTERY
    buf[4] = 0x06 if vgn else 0x00
    return bytes(buf)


def parse_reply(report, seq, size=32):
    """校验回显序号并取出 (pct, charging, source)；不合法返回 None。"""
    if not report:
        return None
    data = bytes(report)
    # Windows 的 ReadFile 在 report id 4 下从 04 开始；不会再有前导 0。
    if len(data) < 10:
        return None
    if data[0] != REPORT_ID:
        return None
    if data[1] != (seq & 0xFF) or data[2] != ((seq >> 8) & 0xFF):
        return None
    if data[3] == 0xFF:          # Z87 睡着时明确回 FF
        return None
    if data[3] != CMD_BATTERY:
        return None
    if data[5] != 0 or data[6] != 0:
        return None
    pct = data[8]
    state = data[9]
    if not 1 <= pct <= 100 or state > 2:
        return None
    return pct, state in (1, 2), "atk-kb"


class AtkKeyboardProvider(Provider):
    """ATK / VGN / VXE / Feker 2.4G 键盘，只读电量。"""

    name = "atk_keyboard"
    device_kind = "keyboard"

    def __init__(self):
        super().__init__()
        self._ch = None
        self._seq = 0
        self._last = None
        self._last_wall = 0.0
        self._last_mono = 0.0
        self.model_name = ""
        self._vgn = False

    def attach(self, dev):
        super().attach(dev)
        self._ch = None
        self._seq = 0
        self._last = None
        self._last_wall = 0.0
        self._last_mono = 0.0
        self._vgn = is_vgn(getattr(dev, "product", ""))
        model = model_for(getattr(dev, "product", ""))
        self.model_name = model[0] if model else "ATK / VGN 无线键盘"
        return self

    def read(self):
        if self.dev is None:
            return None
        # 只有接收器才需要控制叫醒频率；线连键盘有电，随时可问。
        receiver = self._is_receiver()
        if (self._last is not None and receiver
                and time.monotonic() - self._last_mono < ASK_INTERVAL_SEC):
            return Reading(self._last, charging=None, source="atk-kb-hold",
                           raw="cached")
        if not self._ensure():
            return None

        self._seq = (self._seq % 0xFFFF) + 1
        req = build_request(self._seq, self._vgn,
                            size=getattr(self.dev, "output_len", 32) or 32)
        try:
            reply = self._ch.transact(
                req, match=lambda rep: parse_reply(rep, self._seq) is not None,
                timeout=2.5 if receiver else 1.0)
        except Exception as exc:
            diag.note("atk_kb.read", "ATK 键盘查询失败", exc)
            self._drop()
            return None
        parsed = parse_reply(reply, self._seq)
        if parsed is None:
            return None
        pct, charging, source = parsed
        self._last = pct
        self._last_wall = time.time()
        self._last_mono = time.monotonic()
        return Reading(pct, charging=charging, source=source, raw=f"{len(reply)}B")

    def close(self):
        self._drop()

    def _is_receiver(self):
        product = (getattr(self.dev, "product", "") or "").casefold()
        return ("dongle" in product or "receiver" in product
                or "2.4g" in product or "wireless" in product)

    def _ensure(self):
        if self._ch is not None:
            return True
        try:
            size = max(32, int(getattr(self.dev, "output_len", 32) or 32))
            self._ch = HidReportChannel(
                self.dev, report_id=REPORT_ID, buffer_size=size,
                timeout=2.6, retries=2)
            self._ch.open()
            return True
        except Exception as exc:
            LOGGER.debug("ATK 键盘通道打不开：%s", exc)
            self._ch = None
            return False

    def _drop(self):
        if self._ch is not None:
            try:
                self._ch.close()
            except Exception as exc:
                diag.note("hid.close", "关闭 ATK 键盘句柄失败", exc)
            self._ch = None


__all__ = [
    "ATK_VID", "ATK_RECEIVER_PID", "ATK_CABLE_PID",
    "Z87_VID", "Z87_RECEIVER_PID", "Z87_V100_PID",
    "AtkKeyboardProvider", "build_request", "parse_reply", "model_for", "is_vgn",
]
