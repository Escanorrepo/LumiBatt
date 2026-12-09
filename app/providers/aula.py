# -*- coding: utf-8 -*-
"""AULA / 狼蛛 / Sonix 2.4G 键盘电量（只读）。

参考了三个开源实现后，按本项目的「读不到就不报」规则重写：

* myfinder-device-battery（AULA F87ProV2 / F108Pro / 瓦尔基里 / 狼途等
  Sonix 接收器）把厂商 App 的 USB 抓包整理成了两种查询；
* BatteryHub 的 Keychron/ATK 键盘驱动说明了「接收器会装睡、不要每 30 秒
  去叫醒它」这个关键经验；
* Solaar 的 HID++ 多槽位经验用在本项目 logitech.py 的键盘侧。

这里只实现协议本身，不抄界面、不猜字节。所有回复都必须：

  * 长度恰好 32 字节（Windows 的 0 号报告会多带一个前导 0，先剥掉）；
  * 回显正确的命令头；
  * 电量在 1..100（0 视为键盘睡了/关了，不能当成真 0%）；
  * 有校验的型号必须校验通过。

支持的两种帧：

1) AULA 0C45:FEFE（F87ProV2 / MINI 60 HE PRO 接收器）
   集合 FF60:0061，33 字节 0 号报告。
   请求：00 AA 10 18 00 ...（33 字节）
   回复：55 10 18 00 ...，第 25 字节是电量。

2) Sonix 05AC:024F（AULA F108Pro、狼途 LT95/LT75、瓦尔基里 VK99/VK75、
   GANSS GS3104T/GS3108T 等）
   同一集合，请求：00 20 01 00 ... 00 21（末字节是校验和）
   回复：20 01 00 <电量> ... <第 31 字节为前 31 字节和的低 8 位>
   某些固件只答 00 AA 10 18 00 设备信息查询，所以保留同集合回退。

3) CompX 3554:FA09（AULA F87Pro / F75 / F99 Pro 2.4G 键盘）
   FF02:0002，报告 ID 0x13，20 字节。
   按“信息更多优先”的顺序查询：13 4A 01（Octans/Bytech 20B，byte[5]
   电量、byte[6] 高半字节=充电、低半字节=满电）→ 13 CA → 13 05
   （keyboard-control 的纯电量回退；回复 13 0A 01 00 04 <fw> <电量> 01）。
   0 视为键盘睡了/关了，不当成真 0%。

产品串是硬门禁：0C45、05AC 和 3554 都被多家厂商复用，只凭 VID/PID 发查询
会把别的键盘的电量读成这把键盘的。产品串不对就一行报文都不发。
"""
from __future__ import annotations

import logging
import time

from app.core.device import Reading
from app.providers.atk_proto import HidReportChannel
from app.providers.base import Provider
from ..core import diag

LOGGER = logging.getLogger(__name__)

AULA_VID = 0x0C45
AULA_PID = 0xFEFE
AULA_C_VID = 0x38A6
AULA_C_PID = 0x2712
AULA_C_DONGLE_VID = 0x0C45
AULA_C_DONGLE_PID = 0xFEFC
SONIX_VID = 0x05AC
SONIX_PID = 0x024F

# CompX 3554:FA09 键盘接收器（AULA F87Pro / F75 / F99 Pro 同协议）
AULA_WL_VID = 0x3554
AULA_WL_PID = 0xFA09
AULA_WL_REPORT_ID = 0x13
AULA_WL_MODEL = "AULA F87Pro / 狼蛛 2.4G 键盘"

# 接收器查询间隔：键盘自己决定什么时候睡，轮询太勤会把它反复叫醒。
# 开源实现里 ATK/VGN、MCHOSE 都用了 10 分钟这个量级，这里取 5 分钟，
# 面板打开时仍可手动刷新；线连键盘则每次轮询都问。
RECEIVER_ASK_SEC = 300

AULA_MODELS = {
    "aula f87prov2d dongle": "AULA F87 Pro V2",
    "mini 60 he pro dongle": "AULA MINI 60 HE PRO",
    "aula f87prov2c": "AULA F87 Pro V2 C",
    "aula f87 pro v2 c": "AULA F87 Pro V2 C",
}
AULA_C_DONGLE_MODELS = {
    "aula f87prov2c dongle": "AULA F87 Pro V2 C",
    "aula f87 pro v2 c dongle": "AULA F87 Pro V2 C",
    "t87ultra-2.4g": "LANGTU T87 Ultra",
    "mini60he max dongle": "AULA MINI60HE MAX",
    "aula nova98 dongle": "AULA NOVA98",
}

SONIX_MODELS = {
    "aula f108pro dongle": "AULA F108 Pro",
    "f108pro dongle": "AULA F108 Pro",
    "2.4g dongle": "2.4G 无线键盘（Sonix）",
    "vk99pro wireless receiver": "瓦尔基里 VK99 Pro",
    "vk 75 wireless receiver": "瓦尔基里 VK75",
    "lt95pro-2.4g": "狼途 LT95 Pro",
    "lt75pro-2.4g": "狼途 LT75 Pro",
    "pd100m 2.4g": "PD100M 2.4G",
    "t88-2.4g": "狼途 T88",
    "gs3104t-pro 2.4g": "GANSS GS3104T-PRO",
    "gs3108t-pro 2.4g": "GANSS GS3108T-PRO",
}

AULA_REQUEST = bytes([0x00, 0xAA, 0x10, 0x18] + [0] * 29)
SONIX_REQUEST = bytes([0x00, 0x20, 0x01] + [0] * 29 + [0x21])
AULA_C_REQUEST = bytes([0x00, 0xAA, 0x10, 0x38, 0x00, 0x00, 0x00, 0x01]
                        + [0] * 57)
AULA_C_DONGLE_REQUEST = bytes([0x00, 0xAA, 0x10, 0x18] + [0] * 29)
# CompX 3554:FA09：输出报 0x13（20 字节）。
# 开源 Octans 对同一颗接收器优先用 13 4A（带充/满电标志），再退 13 CA；
# keyboard-control 的 13 05 只给电量。这里按“信息更多优先”的顺序试：
#   13 4A 01 ... -> 13 CA ... -> 13 05 ...
def _wl_request(cmd: int, param: int = 0) -> bytes:
    out = bytearray(20)
    out[0] = AULA_WL_REPORT_ID
    out[1] = cmd
    out[2] = param
    out[19] = sum(out[:19]) & 0xFF
    return bytes(out)


AULA_WL_REQUEST_4A = _wl_request(0x4A, 0x01)
AULA_WL_REQUEST_CA = _wl_request(0xCA, 0x00)
AULA_WL_REQUEST = bytes([0x13, 0x05] + [0] * 18)


def _payload(report, size=32):
    """Windows 0 号报告带前导 0；hidapi 可能不带。两种都接受。"""
    if not report:
        return None
    data = bytes(report)
    if len(data) == size:
        return data
    if len(data) == size + 1 and data[0] == 0:
        return data[1:]
    return None


def parse_aula(report):
    """AULA F87ProV2 / MINI 60 HE PRO 32 字节回复 -> (pct, None, source)。"""
    data = _payload(report)
    if data is None or len(data) != 32:
        return None
    if data[0:4] != b"\x55\x10\x18\x00":
        return None
    pct = data[25]
    if not 1 <= pct <= 100:
        return None
    # 协议没有给出可信的充电位，宁可不报，也不编一个“充电中”
    return pct, None, "aula-aa"


def parse_sonix(report):
    """Sonix 05AC:024F 32 字节回复 -> (pct, None, source)。"""
    data = _payload(report)
    if data is None or len(data) != 32:
        return None
    if data[0:3] != b"\x20\x01\x00":
        return None
    if data[31] != (sum(data[:31]) & 0xFF):
        return None
    pct = data[3]
    if not 1 <= pct <= 100:
        return None
    return pct, None, "sonix-20"


def parse_sonix_fallback(report):
    """部分 Sonix 固件只答 AA 10 18 00 设备信息查询。"""
    data = _payload(report)
    if data is None or len(data) != 32:
        return None
    if data[0:4] != b"\x55\x10\x18\x00":
        return None
    pct = data[25]
    if not 1 <= pct <= 100:
        return None
    return pct, None, "sonix-aa"


def parse_aula_c(report):
    """AULA F87 Pro V2 C 的 65 字节 endpoint（38A6:2712）。"""
    data = _payload(report, size=64)
    if data is None or len(data) != 64:
        return None
    if data[0:4] != b"\x55\x10\x38\x00":
        return None
    if data[12:16] != b"\xA6\x38\x12\x27":
        return None
    pct = data[25]
    if not 1 <= pct <= 100:
        return None
    return pct, None, "aula-c"


def parse_aula_c_dongle(report):
    """AULA F87 Pro V2 C / LANGTU T87 的 33 字节 Sonix dongle。"""
    data = _payload(report)
    if data is None or len(data) != 32:
        return None
    if data[0:4] != b"\x55\x10\x18\x00":
        return None
    if data[12:16] != b"\xA6\x38\x12\x27":
        return None
    pct = data[25]
    if not 1 <= pct <= 100:
        return None
    return pct, None, "aula-c-dongle"


def parse_aula_wl_4a(report):
    """CompX 3554:FA09 的 13 4A 回复（AULA HUB / Bytech 20B 协议）。

    实机/开源 Octans 验证的帧形：
      13 4A 01 00 <ver> <电量> <flags> ... <checksum>
    byte[5] = 电量 1..100；byte[6] 高半字节 1 = 充电，低半字节 1 = 充满。
    byte[7..18] 保留；byte[19] 是前 19 字节和的低 8 位（部分固件填 0，按 0 放行）。
    没有充电位时 charging=False，不用 None 伪装成“不知道”。
    """
    data = bytes(report) if report else b""
    if len(data) == 21 and data[0] == 0:
        data = data[1:]
    if len(data) != 20:
        return None
    if data[0:4] != b"\x13\x4A\x01\x00":
        return None
    if not 2 <= data[4] <= 14:
        return None
    pct = data[5]
    if not 1 <= pct <= 100:
        return None
    if data[19] not in (0, sum(data[:19]) & 0xFF):
        return None
    flags = data[6]
    chg = ((flags >> 4) & 0x0F) == 1
    full = (flags & 0x0F) == 1
    return pct, bool(chg), "aula-4a", bool(chg and full and pct >= 95)


def parse_aula_wl(report):
    """CompX 3554:FA09 键盘接收器的 20 字节无线电量回复。

    实机回复样本：
      13 0a 01 00 04 05 64 01 ... 8c
    byte[6] = 电量（0x64 = 100），byte[7] = 0x01 表示无线键盘。
    只接受这个固定头 + type=1 + 1..100；0 视为睡眠/关机，不当成真 0%。
    """
    data = bytes(report) if report else b""
    if len(data) == 21 and data[0] == 0:
        data = data[1:]       # 某些 Windows 集合会带一个前导 0
    if len(data) != 20:
        return None
    if data[0:5] != b"\x13\x0a\x01\x00\x04":
        return None
    if data[7] != 0x01:       # 1 = 无线键盘；其它类型不采信
        return None
    pct = data[6]
    if not 1 <= pct <= 100:
        return None
    return pct, None, "aula-wl"


def model_name_for(vid, pid, product):
    product = (product or "").strip()
    folded = product.casefold()
    if vid == AULA_VID and pid == AULA_PID:
        return AULA_MODELS.get(folded, "AULA 无线键盘")
    if vid == AULA_C_VID and pid == AULA_C_PID:
        return AULA_MODELS.get(folded, "AULA F87 Pro V2 C")
    if vid == AULA_C_DONGLE_VID and pid == AULA_C_DONGLE_PID:
        return AULA_C_DONGLE_MODELS.get(folded, "AULA / LANGTU 2.4G 键盘")
    if vid == AULA_WL_VID and pid == AULA_WL_PID:
        return AULA_WL_MODEL
    if vid == SONIX_VID and pid == SONIX_PID:
        return SONIX_MODELS.get(folded, "Sonix 2.4G 无线键盘")
    return product or "无线键盘"


class AulaKeyboardProvider(Provider):
    """AULA / 狼蛛 / Sonix 2.4G 键盘，只读电量。"""

    name = "aula"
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
        self.model_name = model_name_for(
            getattr(dev, "vid", 0), getattr(dev, "pid", 0),
            getattr(dev, "product", ""))
        return self

    def read(self):
        if self.dev is None:
            return None

        vid = getattr(self.dev, "vid", 0)
        pid = getattr(self.dev, "pid", 0)
        page = int(getattr(self.dev, "usage_page", 0) or 0)
        out_len = int(getattr(self.dev, "output_len", 0) or 0)
        wireless = ((vid, pid) == (AULA_WL_VID, AULA_WL_PID)
                    or (page == 0xFF02 and out_len == 20))
        c_mode = ((vid, pid) == (AULA_C_VID, AULA_C_PID)
                  or (page == 0xFF68 and out_len == 65))
        c_dongle = ((vid, pid) == (AULA_C_DONGLE_VID, AULA_C_DONGLE_PID)
                    or (page == 0xFF80 and out_len == 33))
        sonix = (vid, pid) == (SONIX_VID, SONIX_PID)

        # 接收器上的键盘：错过冷却期就沿用上次真实读数，并明确标成 hold。
        # Runtime 会把它显示成“上次 X 分钟前”，不会当成刚读到的。
        # CompX 2.4G（F87Pro/F75）例外：hold 会被 Runtime 当成“休眠中”，
        # 但键盘其实醒着；这条通道必须每次真问，读不到才由 fails 判休眠。
        if (self._last is not None and not wireless
                and time.monotonic() - self._last_mono < RECEIVER_ASK_SEC):
            return Reading(self._last, charging=None, source="aula-hold",
                           raw="cached")

        if not self._ensure():
            return None

        # CompX 2.4G 键盘：按“信息更多优先”的顺序真问，不吃 hold。
        # 13 4A 带充/满电标志；13 CA 是 LEOBOG/Bytech 变体；13 05 是
        # keyboard-control 的纯电量回退。任何一档失败都继续下一档。
        if wireless:
            variants = (
                (AULA_WL_REQUEST_4A, parse_aula_wl_4a),
                (AULA_WL_REQUEST_CA, parse_aula_wl_4a),
                (AULA_WL_REQUEST, parse_aula_wl),
            )
            for req, parser in variants:
                for attempt in range(2):
                    try:
                        reply = self._ch.transact(
                            req, match=self._match, timeout=0.55)
                    except Exception as exc:
                        diag.note("aula.read", "AULA 2.4G 查询失败", exc)
                        break
                    parsed = parser(reply)
                    if parsed is not None:
                        return self._accept(parsed, "20B")
                    if attempt == 0:
                        time.sleep(0.3)
            self._drop()
            return None

        attempts = 2
        for attempt in range(attempts):
            if c_mode:
                req, parser = AULA_C_REQUEST, parse_aula_c
            elif c_dongle:
                req, parser = AULA_C_DONGLE_REQUEST, parse_aula_c_dongle
            elif sonix:
                req, parser = SONIX_REQUEST, parse_sonix
            else:
                req, parser = AULA_REQUEST, parse_aula
            try:
                reply = self._ch.transact(req, match=self._match, timeout=0.5)
            except Exception as exc:
                diag.note("aula.read", "AULA 键盘查询失败", exc)
                self._drop()
                return None
            parsed = parser(reply)
            if parsed is None and sonix:
                # 同集合的 AA 10 18 00 回退，只在这一个已通过产品串门禁的
                # Sonix 接收器上发，不会扫别的键盘。
                try:
                    reply = self._ch.transact(AULA_REQUEST, match=self._match, timeout=0.5)
                    parsed = parse_sonix_fallback(reply)
                except Exception:
                    parsed = None
            if parsed is not None:
                return self._accept(parsed, "32B", c_mode)
            if attempt < attempts - 1:
                time.sleep(0.12)
        return None

    def _accept(self, parsed, raw, c_mode=False):
        """把协议解析结果落到 Reading；C 口有线端点补 charging。"""
        pct, charging, source = parsed[:3]
        full = parsed[3] if len(parsed) > 3 else None
        # F87 Pro V2 C 的 65 字节端点是有线连接时才出现；这类键盘
        # 插线就是在充电。协议本身没有充电位，这里只在“确定是有线
        # 端点”时补上，接收器路径仍然保持 charging=None，不编状态。
        if c_mode and charging is None:
            charging = True
        self._last = pct
        self._last_wall = time.time()
        self._last_mono = time.monotonic()
        return Reading(pct, charging=charging, source=source,
                       raw=raw, full=full)

    def close(self):
        self._drop()

    # ------------------------------------------------------------ 内部
    def _match(self, report):
        raw = bytes(report) if report else b""
        if len(raw) == 20 and raw[0:2] in (b"\x13\x0a", b"\x13\x4a", b"\x13\xca"):
            return True
        if len(raw) == 21 and raw[0] == 0 and raw[1:3] in (
                b"\x13\x0a", b"\x13\x4a", b"\x13\xca"):
            return True
        data = _payload(report)
        if data is None:
            data = _payload(report, size=64)
        if data is None:
            return False
        if len(data) == 32:
            return (data[0:4] == b"\x55\x10\x18\x00"
                    or data[0:3] == b"\x20\x01\x00")
        if len(data) == 64:
            return data[0:4] == b"\x55\x10\x38\x00"
        return False

    def _ensure(self):
        if self._ch is not None:
            return True
        try:
            vid = getattr(self.dev, "vid", 0)
            pid = getattr(self.dev, "pid", 0)
            page = int(getattr(self.dev, "usage_page", 0) or 0)
            out_len = int(getattr(self.dev, "output_len", 0) or 0)
            wireless = ((vid, pid) == (AULA_WL_VID, AULA_WL_PID)
                        or (page == 0xFF02 and out_len == 20))
            if wireless:
                self._ch = HidReportChannel(
                    self.dev, report_id=AULA_WL_REPORT_ID, buffer_size=20,
                    timeout=1.2, retries=1)
            else:
                size = 65 if ((vid, pid) == (AULA_C_VID, AULA_C_PID)
                              or (page == 0xFF68 and out_len == 65)) else 33
                self._ch = HidReportChannel(
                    self.dev, report_id=0, buffer_size=size,
                    timeout=0.5, retries=2)
            self._ch.open()
            return True
        except Exception as exc:
            LOGGER.debug("AULA 通道打不开：%s", exc)
            self._ch = None
            return False

    def _drop(self):
        if self._ch is not None:
            try:
                self._ch.close()
            except Exception as exc:
                diag.note("hid.close", "关闭 AULA 句柄失败", exc)
            self._ch = None


# 供 diag/测试使用，不参与运行
__all__ = [
    "AULA_VID", "AULA_PID", "AULA_C_VID", "AULA_C_PID",
    "AULA_C_DONGLE_VID", "AULA_C_DONGLE_PID", "SONIX_VID", "SONIX_PID",
    "AULA_WL_VID", "AULA_WL_PID", "AULA_WL_REPORT_ID",
    "AULA_REQUEST", "AULA_WL_REQUEST", "AULA_WL_REQUEST_4A",
    "AULA_WL_REQUEST_CA", "SONIX_REQUEST",
    "AULA_C_REQUEST", "AULA_C_DONGLE_REQUEST",
    "AulaKeyboardProvider", "parse_aula", "parse_aula_wl",
    "parse_aula_wl_4a", "parse_sonix",
    "parse_sonix_fallback", "parse_aula_c", "parse_aula_c_dongle",
    "model_name_for",
]
