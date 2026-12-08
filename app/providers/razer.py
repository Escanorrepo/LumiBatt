"""雷蛇（Razer）无线外设电量读取。

协议来源（公开、可核对）：
  * uchroma 的 Razer HID 协议参考（OpenRazer 逆向整理的同一套东西）：
    https://hyperb1iss.github.io/uchroma/reference/razer-protocol-reference.html
  * 关键参数：90 字节 feature report；命令类 0x07（电源）；
    0x80 = GET_BATTERY_LEVEL（2 字节参数：电量 0-255、是否充电），
    0x84 = GET_CHARGING_STATUS；报头第 1 字节是 transaction id（随代次不同），
    第 88 字节是 1~86 字节的 XOR 校验。

注意：本机没有雷蛇设备，这套代码只按协议写、没有实机验证过。
所以 discover() 是“先试读、读到了才登记”，读不出来的雷蛇不会被写进配置，
最坏情况就是面板里少一张卡，不会出现假数据或报错弹窗。
"""
from __future__ import annotations

import logging
import time

from app.core.device import Reading
from app.win32 import hid

from .base import Provider

LOGGER = logging.getLogger(__name__)

REPORT_LEN = 90
CLASS_POWER = 0x07
CMD_BATTERY = 0x80
CMD_CHARGING = 0x84
STATUS_OK = 0x02
# 不同代次用不同 transaction id，逐个试；命中后记住，后面不再试
TX_IDS = (0x1F, 0xFF, 0x3F, 0x9F, 0x08)


def _crc(report: bytes) -> int:
    x = 0
    for byte in report[1:87]:
        x ^= byte
    return x


def _build(tx: int, command: int, args: bytes = b"") -> bytes:
    rep = bytearray(REPORT_LEN)
    rep[0] = 0x00                       # 请求固定 0
    rep[1] = tx
    rep[5] = len(args)
    rep[6] = CLASS_POWER
    rep[7] = command
    rep[8:8 + len(args)] = args
    rep[88] = _crc(rep)
    return bytes(rep)


class RazerProvider(Provider):
    name = "razer"

    def __init__(self):
        super().__init__()
        self._good = None               # (path, tx) 命中过的组合
        self._last_charging = None

    def attach(self, dev):
        super().attach(dev)
        self._good = None
        self._last_charging = None
        return self

    # ------------------------------------------------------------ 读
    def read(self):
        if self.dev is None:
            return None
        battery = self._query(CMD_BATTERY, size=2)
        if battery is None:
            return None
        raw_level, flags = battery[0], battery[1] if len(battery) > 1 else 0
        if raw_level > 100:
            pct = round(raw_level * 100 / 255)
        else:
            pct = raw_level
        pct = max(0, min(100, pct))
        charging = bool(flags)
        self._last_charging = charging
        return Reading(pct, charging=charging, source="razer",
                       raw=f"{raw_level}/255")

    # ------------------------------------------------------------ 内部
    def _paths(self):
        """先试当前绑定的集合，再试同 vid/pid 的其它集合。"""
        out = []
        if self.dev is not None and self.dev.path:
            out.append(self.dev.path)
        try:
            devs = hid.enumerate_hid({(self.dev.vid, self.dev.pid)})
        except OSError:
            devs = []
        for d in devs:
            if d.path not in out:
                out.append(d.path)
        return out

    def _transact(self, path, tx, command, args=b"", size=2, tries=3):
        if not hid.set_feature(path, _build(tx, command, args), REPORT_LEN):
            return None
        for _ in range(tries):
            rep = hid.get_feature(path, 0, REPORT_LEN)
            if rep is None or len(rep) < 9:
                return None
            status = rep[0]
            if status == STATUS_OK:
                return rep[8:8 + size]
            if status in (0x00, 0x01):      # PENDING / BUSY：等一帧再读
                time.sleep(0.02)
                continue
            return None                 # FAIL / TIMEOUT / UNSUPPORTED
        return None

    def _query(self, command, size=2):
        if self._good is not None:
            path, tx = self._good
            got = self._transact(path, tx, command, size=size, tries=2)
            if got is not None:
                return got
            self._good = None               # 缓存失效，重新整套试
        for path in self._paths():
            for tx in TX_IDS:
                got = self._transact(path, tx, command, size=size)
                if got is not None:
                    self._good = (path, tx)
                    LOGGER.info("雷蛇通道命中：tx=0x%02X %s", tx, path[-24:])
                    return got
        return None
