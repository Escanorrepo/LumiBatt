"""MCHOSE / CompX 系无线鼠标电量读取。

协议照抄开源实现 ``dsh-mchose-battery``（MIT，WebHID 客户端）：
https://github.com/Fransice/dsh-mchose-battery  →  lib/client.js
协议细节、实测数据、坑点都记在 ``docs/protocols.md`` 第 3 节。
  * 接口：usage_page 0xFF01 的厂商集合，65 字节报文；
  * 请求：特征报 0x11（或普通输出报 0x11），载荷 64 字节全 0xFF，
    头两字节 ``0x0B^0xFF = 0xF4``、``0xAA^0xFF = 0x55``（厂家自己的异或编码）；
  * 应答：输入报 0x13，**整帧异或 0xFF** 后首字节是 0xE2；
    电量 = 第 4 字节，充电 = 第 3 字节非零，第 9 字节起是型号名（到 0 结束）。

实测这台 ``5253:1020 MCHOSE L7 Pro``：0x11 / 0x12 / 0x14 是可用输出报，
0x13 是它主动推的状态帧，异或后首字节正是 0xE2，与实现一致。
"""
from __future__ import annotations

import logging
import time

from app.core.device import Reading
from app.providers.atk_proto import HidReportChannel
from app.win32 import hid

from .base import Provider
from ..core import diag

LOGGER = logging.getLogger(__name__)

REPORT_CMD = 0x11
REPORT_INPUT = 0x13
STATUS_MAGIC = 0xE2
PACKET = 65


def build_reload() -> bytes:
    """重载配置命令：64 字节全 0xFF，头两字节是 0x0B / 0xAA 的异或编码。"""
    return bytes([REPORT_CMD, 0x0B ^ 0xFF, 0xAA ^ 0xFF] + [0xFF] * 62)


def decode(frame: bytes):
    """输入帧 → (电量, 是否充电, 型号名)；不是状态帧就返回 None。"""
    body = frame[1:] if frame and frame[0] == REPORT_INPUT else frame
    body = bytes(b ^ 0xFF for b in body)
    if len(body) < 17 or body[0] != STATUS_MAGIC:
        return None
    pct = body[4]
    charging = body[3] != 0
    name = ""
    for byte in body[9:]:
        if byte == 0:
            break
        if 32 <= byte < 127:
            name += chr(byte)
    if not 0 <= pct <= 100:
        return None
    return pct, charging, name


class MchoseProvider(Provider):
    name = "mchose"

    def __init__(self):
        super().__init__()
        self._ch = None
        self._last = None
        self._last_charging = None
        self.model_name = ""

    def attach(self, dev):
        super().attach(dev)
        self._ch = None
        self._last = None
        self._last_charging = None
        return self

    def read(self):
        if self.dev is None:
            return None
        if not self._ensure():
            return None
        try:
            if not self._ch._write_once(build_reload()):
                self._drop()
                return self._stale()
            deadline = time.monotonic() + 0.7
            while time.monotonic() < deadline:
                rep = self._ch._read_once(0.2)
                if not rep:
                    continue
                got = decode(rep)
                if got is None:
                    continue
                pct, charging, name = got
                if name:
                    self.model_name = name
                self._last = pct
                self._last_charging = charging
                return Reading(pct, charging=charging, source="mchose",
                               raw=f"{len(rep)}B")
            return self._stale()
        except Exception as exc:                 # 通道被拔/驱动重载
            LOGGER.debug("MCHOSE 读取失败：%s", exc)
            self._drop()
            return self._stale()

    def close(self):
        self._drop()

    # ------------------------------------------------------------ 内部
    def _ensure(self):
        if self._ch is not None:
            return True
        try:
            self._ch = HidReportChannel(self.dev, report_id=REPORT_CMD,
                                        buffer_size=self.dev.output_len or PACKET,
                                        timeout=0.4, retries=1)
            self._ch.open()
            return True
        except Exception as exc:
            LOGGER.debug("MCHOSE 通道打不开：%s", exc)
            self._ch = None
            return False

    def _drop(self):
        if self._ch is not None:
            try:
                self._ch.close()
            except Exception as exc:
                diag.note("hid.close", "关闭 HID 句柄失败", exc)
            self._ch = None

    def _stale(self):
        """这一轮没拿到新帧：沿用上次数值，但标成 hold，避免数字忽有忽无。"""
        if self._last is None:
            return None
        return Reading(self._last, charging=self._last_charging,
                       source="mchose-hold", raw="")


__all__ = ["MchoseProvider", "build_reload", "decode", "hid"]
