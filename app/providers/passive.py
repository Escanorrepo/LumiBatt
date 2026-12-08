# -*- coding: utf-8 -*-
"""被动监听读取器：设备只在输入报文里上报，不响应任何主动查询。

适用对象（厂家私有、只上报不回应）：雷柏 VT3S 这类 0xFF00 厂商集合，
鼠标一动就往外发状态帧，帧里有电量、CPI、信号强度，但没有任何查询命令。

设计原则（照 RapooBatteryTray 的安全边界 + myfinder 的只读纪律）：
  * 只 ReadFile，从不 WriteFile / SetFeature —— 不碰设备状态；
  * 状态字节非 0 才采信电量（设备刚唤醒会先发几帧 status=0，电量字段不可信）；
  * 同一帧连续出现两次才落地，避免单帧跳变；
  * 没有帧就沿用上次读数，从不编数字。

帧布局由设备条目里的 report_id / offset / status_offset 指定，
不同型号各自登记，互不猜测。
"""
from __future__ import annotations

import logging
import time

from app.core.device import Reading
from app.core.gate import WakeGate, confirm
from app.win32 import hid

from .base import Provider

LOGGER = logging.getLogger(__name__)

DEFAULT_WINDOW = 0.55       # 每次读最多监听这么久；无线设备一般一动就有帧
MAX_REPORTS = 160


class PassiveProvider(Provider):
    name = "passive"

    def __init__(self):
        super().__init__()
        self._last = None
        self._last_charging = None
        self._last_ts = 0.0
        self._pending = None
        self._gate = WakeGate()
        self.model_name = ""

    def attach(self, dev):
        super().attach(dev)
        self._last = None
        self._last_charging = None
        self._last_ts = 0.0
        self._pending = None
        self._gate.reset()
        return self

    # ------------------------------------------------------------ 配置
    @property
    def _layout(self):
        spec = getattr(self, "spec", None) or {}
        return (int(spec.get("report_id", 7)),
                int(spec.get("offset", 7)),
                int(spec.get("status_offset", 6)),
                float(spec.get("scale", 1) or 1))

    def parse(self, report_id, payload):
        """返回 (pct, charging) 或 None。status 为 0 的帧一律丢弃。"""
        want_id, offset, status_off, scale = self._layout
        if report_id != want_id:
            return None
        if status_off >= 0:
            if len(payload) <= max(status_off, offset):
                return None
            if not payload[status_off]:
                return None          # 刚唤醒的过渡帧：电量字段不可信
        if len(payload) <= offset:
            return None
        raw = payload[offset]
        pct = round(raw / scale) if scale and scale != 1 else raw
        if not 0 <= pct <= 100:
            return None
        return int(pct), None

    # -------------------------------------------------------------- 读
    def read(self):
        if self.dev is None:
            return None
        try:
            reports = hid.drain_input(self.dev.path, MAX_REPORTS,
                                      timeout_ms=120,
                                      deadline=time.time() + DEFAULT_WINDOW)
        except Exception as exc:
            LOGGER.debug("被动监听打不开：%s", exc)
            return self._hold()
        got = None
        for report_id, payload in reports:
            parsed = self.parse(report_id, payload)
            if parsed is None:
                continue
            got = parsed[0]
            if self._pending is not None and confirm(self._pending, got):
                break
            self._pending = got
        if got is None:
            return self._hold()

        # 刚醒 + 明显变低：压一帧，等下一次再确认（真掉电第二帧就会一致）
        if self._gate.suspect(self._last, got):
            self._gate.seen()
            return self._hold(settling=True)
        if self._pending is not None and not confirm(self._pending, got):
            self._gate.seen()
            return self._hold(settling=True)

        self._gate.seen()
        self._last = got
        self._last_ts = time.time()
        self._pending = None
        return Reading(got, charging=False, source="passive",
                       raw=f"{len(reports)}帧")

    def _hold(self, settling=False):
        if self._last is None:
            return None
        return Reading(self._last, charging=self._last_charging,
                       source="passive-hold", raw="", settling=settling)
