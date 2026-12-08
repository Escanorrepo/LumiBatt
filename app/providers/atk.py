"""ATK / Compx 2.4G 鼠标电量读取。

主路径：``usage_page 0xFF02`` 的 17 字节厂商通道（报告 ID 0x08、校验和 0x4D、
命令字 0x04），应答给电量百分比、电压与充电标志，1% 粒度。

降级策略（关键）：
  * 主通道有应答 → 采信；
  * 主通道无应答但接收器特征报仍可读 → 说明设备在位（鼠标休眠或总线忙），
    **沿用上次数值并标记 atk-hold**，绝不使用特征报里恒为 100 的钳位值；
  * 特征报也读不到 → 视为离线，返回 None。

抗抖动：单帧跳变不立刻采信，连续两帧一致才承认。
"""
from __future__ import annotations

import logging
import time

from app.core.device import Reading
from app.core.gate import WakeGate, confirm
from app.providers import atk_proto
from app.win32 import hid

from .base import Provider

LOGGER = logging.getLogger(__name__)

FEATURE_ID = 0x06
FEATURE_LEN = 8
IDENT_RETRY_SEC = 300.0      # 型号读失败后隔 5 分钟再试
IDENT_MAX_TRIES = 3          # 最多试 3 次，别每轮都白等一次往返


class AtkProvider(Provider):
    name = "atk"

    def __init__(self):
        super().__init__()
        self._last = None
        self._pending = None
        self._last_charging = None
        self._battery_dev = None
        self._channel = None            # 常驻 0xFF02 通道：别每次读都 CreateFile
        self.model_id = None            # GetMouseCIDMID 读到的 MID，型号名靠它查表
        self._ident_tried = 0           # 已经试过几次型号
        self._ident_next = 0.0          # 下一次允许试型号的时间（monotonic）
        self._gate = WakeGate()         # 唤醒首帧不可信，要再读一帧

    def attach(self, dev):
        self.close()
        super().attach(dev)
        self._last = None
        self._pending = None
        self._last_charging = None
        self._battery_dev = None
        self.model_id = None
        self._ident_tried = 0
        self._ident_next = 0.0
        self._gate.reset()
        return self

    def close(self):
        if self._channel is not None:
            try:
                self._channel.close()
            except Exception:
                pass
            self._channel = None
        self._battery_dev = None

    def read(self):
        if self.dev is None:
            return None

        status = self._read_battery()
        if status is not None:
            # 真实性校验：刚唤醒（或第一次读）的第一帧可能是固件残留值，
            # 实测会出现「65% 突然变 12%」。先压住，隔 200ms 再读一帧，
            # 两帧一致才算真掉电；对不上就沿用上次，绝不发布假低值。
            if self._last is None or self._gate.suspect(self._last,
                                                         status.percent):
                first = status
                status = self._confirm_by_reread(first)
                if status is None:
                    self._gate.seen()
                    if self._last is None:
                        return None          # 从未读到过真值，不编数字
                    return Reading(self._last, charging=self._last_charging,
                                   source="atk-wake", raw="", settling=True)
            self._gate.seen()
            self._last_charging = status.charging
            now = time.monotonic()
            if (self.model_id is None
                    and self._ident_tried < IDENT_MAX_TRIES
                    and now >= self._ident_next):
                self._ident_tried += 1
                self._ident_next = now + IDENT_RETRY_SEC
                self._identify()            # 成功即缓存；失败隔 5 分钟再试
            return self._settle(status.percent, f"{status.millivolt}mV",
                                source="atk-hid", charging=status.charging)

        if not self._present():
            return None
        if self._last is None:
            return None                      # 从未成功过，不编造数值
        return Reading(self._last, charging=self._last_charging,
                       source="atk-hold", raw="")

    # ------------------------------------------------------------ 内部
    def _battery_device(self):
        """缓存 0xFF02 集合，避免每次都枚举设备树。"""
        if self._battery_dev is not None:
            return self._battery_dev
        try:
            self._battery_dev = atk_proto.find_battery_device(
                self.dev.vid, self.dev.pid)
        except (atk_proto.AtkProtocolError, OSError) as exc:
            LOGGER.debug("找不到电量集合：%s", exc)
            return None
        return self._battery_dev

    def _read_battery(self):
        channel = self._battery_channel()
        if channel is None:
            return None
        try:
            reply = channel.transact(
                atk_proto.build_battery_query(),
                match=atk_proto.is_battery_reply)
            return atk_proto.BatteryStatus.parse(reply)
        except (atk_proto.AtkProtocolError, OSError) as exc:
            LOGGER.debug("电量通道无应答：%s", exc)
            self._drop_channel()             # 可能已换接收器，下次重新枚举
            return None

    def _battery_channel(self):
        """0xFF02 集合 + 句柄都缓存：稳态一次读只剩 HID 往返，不再枚举+开句柄。"""
        if self._channel is not None:
            return self._channel
        device = self._battery_device()
        if device is None:
            return None
        try:
            channel = atk_proto.HidReportChannel(
                device, report_id=atk_proto.BATTERY_REPORT_ID,
                buffer_size=atk_proto.BATTERY_PAYLOAD_SIZE + 1, timeout=0.45)
            channel.open()
        except (atk_proto.AtkProtocolError, OSError) as exc:
            LOGGER.debug("电量通道打不开：%s", exc)
            return None
        self._channel = channel
        return channel

    def _drop_channel(self):
        if self._channel is not None:
            try:
                self._channel.close()
            except Exception:
                pass
        self._channel = None
        self._battery_dev = None

    def _identify(self):
        """读一次 CID/MID，型号名由 app.core.models 查表。失败不影响读数。"""
        channel = self._battery_channel()
        if channel is None:
            return
        try:
            reply = channel.transact(
                atk_proto.build_frame(atk_proto.IDENTITY_QUERY_CMD),
                match=atk_proto.is_identity_reply)
            ident = atk_proto.Identity.parse(reply)
        except (atk_proto.AtkProtocolError, OSError) as exc:
            LOGGER.debug("读型号失败：%s", exc)
            return
        self.model_id = ident.mid
        LOGGER.info("ATK 设备身份：CID=%04X MID=%04X", ident.cid, ident.mid)

    def _confirm_by_reread(self, first):
        """隔 200ms 再读一帧：设备醒透之后的值才是真的。"""
        time.sleep(0.2)
        again = self._read_battery()
        if again is None:
            return None
        if not confirm(first.percent, again.percent):
            return None
        return again

    def _present(self):
        """特征报只用来判在位，其数值是固件钳位的 100，不采信。"""
        buf = hid.get_feature(self.dev.path, FEATURE_ID, FEATURE_LEN)
        return bool(buf) and len(buf) >= FEATURE_LEN and 0 <= buf[3] <= 100

    def _settle(self, pct: int, raw: str, *, source: str,
                charging: bool | None):
        """防抖：±3 以内的正常漂移直接采信，大跳变才要连续两帧一致。

        充电时电量几乎每轮都在涨，若连涨 1% 也要等第二帧，卡片会一直停在
        旧值并标成“沿用上次”，看起来就像一直在休眠。只有休眠回帧、固件
        钳位那种几十个点的大跳变才值得怀疑。
        """
        if self._last is None or pct == self._last:
            self._last = pct
            self._pending = None
            return Reading(pct, charging=charging, source=source, raw=raw)
        if abs(pct - self._last) <= 3:
            self._last = pct
            self._pending = None
            return Reading(pct, charging=charging, source=source, raw=raw)
        if pct == self._pending:
            self._last = pct
            self._pending = None
            return Reading(pct, charging=charging, source=source, raw=raw)
        self._pending = pct
        # 只是防抖在等下一帧（充电时电量一直涨就会一直这样），
        # 标成 settling：上层别把它当“设备睡着了”
        return Reading(self._last, charging=self._last_charging,
                       source=f"{source}+hold", raw=raw, settling=True)
