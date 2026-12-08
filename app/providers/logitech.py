# -*- coding: utf-8 -*-
"""Logitech HID++ 2.0 电量读取（G304 / Lightspeed 接收器这一代）。

协议是开源的，Solaar、libratbag 都按同一套实现：

  * 通道是厂商集合（usage page 0xFF00）上的 report 0x11；
  * 20 字节长报可以 WriteFile，7 / 32 字节的集合只读不写
    （Windows 对它们返回 ERROR_INVALID_FUNCTION，所以只能写 20 字节那个）；
  * 请求格式 ``11 devIdx featIdx (func<<4|swId) params…``，
    回包 ``11 devIdx featIdx addr params…``；
  * 型号在 feature 0x0005（DEVICE_NAME）里，是分块 ASCII；
  * 电量在 feature 0x1000（BATTERY_STATUS）里，func 0 回
    ``flags, level, nextLevel, lastLevel``。

本机的 G304 回的是 ``14 00 00 …``：flags 位里既有“充电中”也有“电量告急”，
而 G304 是 AA 电池不可能充电 —— 所以这台固件的字节顺序是
``level, flags, …``，取 params[0] 当百分比才合理。两种顺序都试，
取落在 0–100 且自洽的那个。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time

from app.core.device import Reading
from app.providers.base import Provider
from app.win32 import hid
from ..core import diag

REPORT_ID = 0x11
LONG = 20
SHORT = 7
SW_ID = 0x01

FEATURE_DEVICE_NAME = 0x0005
FEATURE_BATTERY_STATUS = 0x1000
FEATURE_BATTERY_VOLTAGE = 0x1001
FEATURE_UNIFIED_BATTERY = 0x1004

# 电压 → 电量曲线：与 Solaar 的 estimate_battery_level_percentage 同一组
# 实测拐点（锂电池 4.186V 满、3.5V 空），两点之间线性插值。只报电压的
# 老设备（0x1001 有、0x1000 没有）靠它给出可显示的百分比。
_VOLTAGE_CURVE = (
    (4186, 100), (4067, 90), (3989, 80), (3922, 70), (3859, 60),
    (3811, 50), (3778, 40), (3751, 30), (3717, 20), (3671, 10),
    (3646, 5), (3579, 2), (3500, 0),
)


def estimate_battery_percent(millivolt: int) -> int | None:
    """毫伏 → 百分比；超出曲线两端就夹到 0/100。"""
    if millivolt <= 0:
        return None
    if millivolt >= _VOLTAGE_CURVE[0][0]:
        return 100
    if millivolt <= _VOLTAGE_CURVE[-1][0]:
        return 0
    for (v_high, p_high), (v_low, p_low) in zip(_VOLTAGE_CURVE,
                                                _VOLTAGE_CURVE[1:]):
        if v_low <= millivolt <= v_high:
            span = v_high - v_low
            return round(p_low + (p_high - p_low) *
                         (millivolt - v_low) / span)
    return 0


class HidppError(RuntimeError):
    pass


class HidppChannel:
    """一个接收器的两把句柄：20 字节管写，20/7 字节管读。"""

    def __init__(self, write_dev, read_devs):
        self._write_dev = write_dev
        self._read_devs = list(read_devs)
        self._hw = None
        self._hr = []

    def open(self):
        if self._hw is not None:
            return
        self._hw = self._open(self._write_dev, write=True)
        self._hr = [(self._open(d), d.input_len or LONG)
                    for d in self._read_devs]

    def close(self):
        for handle in [self._hw] + [h for h, _ in self._hr]:
            if handle:
                hid.kernel32.CloseHandle(handle)
        self._hw, self._hr = None, []

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    @staticmethod
    def _open(dev, write=False):
        access = hid.GENERIC_READ | (hid.GENERIC_WRITE if write else 0)
        return hid.kernel32.CreateFileW(
            dev.path, access, hid.FILE_SHARE_READ | hid.FILE_SHARE_WRITE,
            None, hid.OPEN_EXISTING, hid.FILE_FLAG_OVERLAPPED, None)

    # -------------------------------------------------------------- I/O
    def _write(self, payload, timeout):
        buf = (ctypes.c_ubyte * LONG)(*payload)
        event = hid.kernel32.CreateEventW(None, True, False, None)
        ov = hid.OVERLAPPED()
        ov.hEvent = event
        done = wt.DWORD(0)
        ok = hid.kernel32.WriteFile(self._hw, buf, LONG,
                                    ctypes.byref(done), ctypes.byref(ov))
        if not ok:
            if ctypes.get_last_error() != hid.ERROR_IO_PENDING:
                hid.kernel32.CloseHandle(event)
                raise HidppError(f"写失败 err={ctypes.get_last_error()}")
            if hid.kernel32.WaitForSingleObject(
                    event, int(timeout * 1000)) != 0:
                hid.kernel32.CancelIo(self._hw)
                hid.kernel32.GetOverlappedResult(
                    self._hw, ctypes.byref(ov), ctypes.byref(done), True)
                hid.kernel32.CloseHandle(event)
                raise HidppError("写超时")
            hid.kernel32.GetOverlappedResult(
                self._hw, ctypes.byref(ov), ctypes.byref(done), False)
        hid.kernel32.CloseHandle(event)

    def _read(self, handle, size, timeout):
        event = hid.kernel32.CreateEventW(None, True, False, None)
        ov = hid.OVERLAPPED()
        ov.hEvent = event
        buf = (ctypes.c_ubyte * size)()
        got = wt.DWORD(0)
        ok = hid.kernel32.ReadFile(handle, buf, size, ctypes.byref(got),
                                   ctypes.byref(ov))
        if not ok:
            if ctypes.get_last_error() != hid.ERROR_IO_PENDING:
                hid.kernel32.CloseHandle(event)
                return None
            if hid.kernel32.WaitForSingleObject(
                    event, int(timeout * 1000)) != 0:
                hid.kernel32.CancelIo(handle)
                hid.kernel32.GetOverlappedResult(
                    handle, ctypes.byref(ov), ctypes.byref(got), True)
                hid.kernel32.CloseHandle(event)
                return None
            hid.kernel32.GetOverlappedResult(
                handle, ctypes.byref(ov), ctypes.byref(got), False)
        hid.kernel32.CloseHandle(event)
        return list(buf) if got.value else None

    def transact(self, dev_idx, feat_idx, func, params=(), timeout=0.15):
        """发一条 HID++ 2.0 请求，回 20 字节报文（没有就回 None）。

        回包只会从接收器的某一个读句柄出来，但对每个句柄都等满 timeout 时，
        回包在第二个句柄上就要白等一个 timeout —— 每 5 秒一次的轮询会在 UI
        线程上砸出一次 150ms 卡顿。所以：命中过的句柄记到最前，之后一枪就中；
        同时核对回包的 feat/func，别把上一轮迟到的帧当成这一轮的答案。
        """
        body = [REPORT_ID, dev_idx, feat_idx, (func << 4) | SW_ID]
        body += list(params)
        body += [0] * (LONG - len(body))
        self._write(body, timeout)
        for pos, (handle, size) in enumerate(self._hr):
            wanted = (func << 4) | SW_ID
            deadline = time.monotonic() + timeout
            while True:
                reply = self._read(handle, size, timeout)
                if not reply or reply[0] != REPORT_ID:
                    break
                if reply[2] == feat_idx and reply[3] == wanted:
                    if pos:              # 命中的句柄挪到最前，下次不白等
                        self._hr.insert(0, self._hr.pop(pos))
                    return reply
                if time.monotonic() >= deadline:
                    break
        return None


def _find_channels(vid, pid):
    # USB 走 0xFF00；蓝牙直连的 HID++ 使用 0xFF43。两种都收，否则蓝牙
    # 键盘/鼠标永远找不到 HID++ 通道（Windows 侧它们不再走接收器）。
    devs = [d for d in hid.enumerate_hid({(vid, pid)})
            if d.usage_page in (0xFF00, 0xFF43)]
    if not devs:
        return None
    writers = [d for d in devs if (d.output_len or 0) == LONG]
    if not writers:
        return None
    readers = [d for d in devs if (d.input_len or 0) in (LONG, SHORT)]
    readers.sort(key=lambda d: 0 if d.input_len == LONG else 1)
    return HidppChannel(writers[0], readers)


def _looks_keyboard(name):
    folded = (name or "").casefold()
    return any(word in folded for word in (
        "keyboard", "keys", "kbd", "k400", "k380", "k580", "k650", "k780",
        "craft", "g915", "g815", "g715", "g610", "g810", "g413", "g512",
        "g513", "pro x keyboard", "mechanical"))


def _looks_mouse(name):
    folded = (name or "").casefold()
    return "mouse" in folded or "g304" in folded or "g502" in folded


class LogitechProvider(Provider):
    """罗技 Lightspeed / Unifying 接收器上的鼠标电量。"""

    name = "logitech"

    def __init__(self):
        super().__init__()
        self.model_name = ""
        self._dev_idx = 0
        self._battery_feat = 0
        self._unified_feat = 0
        self._voltage_feat = 0
        self._name_feat = 0
        self._device_type = -1       # 0 键盘 / 3 鼠标 / -1 未知
        self.device_kind = ""
        self._ready = False
        self._mv_pct = None
        self._ch = None
        self._last_error = 0            # 最近一次 getFeature 的错误码，日志用

    def attach(self, dev):
        super().attach(dev)
        self.model_name = ""
        spec = getattr(self, "spec", {}) or {}
        # 配置里带 dev_idx 时只问这一槽；共享接收器上一个 dongle 后面可能
        # 同时挂键盘和鼠标，不写 dev_idx 就会两台都抢到同一个槽。
        self._dev_idx = int(spec.get("dev_idx", 0) or 0)
        self._battery_feat = 0
        self._unified_feat = 0
        self._voltage_feat = 0
        self._name_feat = 0
        self._device_type = -1
        self.device_kind = ""
        self._ready = False
        self._mv_pct = None
        self._last_error = 0
        self._drop()
        return self

    # ------------------------------------------------------------ 初始化
    def _feature_index(self, channel, dev_idx, feature_id):
        """问 0x0000 getFeature，回该特征的索引。

        HID++ 2.0 的 getFeature 参数只有两字节 featureId（高字节在前）。
        以前这里多塞了一个 0x10，设备把它当成 0x1010 去查，回「没有此特征」，
        _bind() 于是永远失败 —— 电量读不出来、配置也写不进去。
        回包布局：4=featureIndex、5=featureType、6=featureVersion；
        featureIndex==0xFF 是错误回包，错误码在 5。
        """
        reply = channel.transact(dev_idx, 0x00, 0x00,
                                 (feature_id >> 8, feature_id & 0xFF),
                                 timeout=0.15)
        if not reply or len(reply) < 6:
            return 0
        if reply[4] == 0xFF:
            self._last_error = reply[5]
            return 0
        feat = reply[4]
        if not 1 <= feat <= 0x1F:
            # 个别固件把索引塞在 version 位，保底再认一次
            feat = reply[6] if len(reply) > 6 else 0
        return feat if 1 <= feat <= 0x1F else 0

    def _bind(self, channel):
        """把设备号、型号/类型、电量特征定下来，之后不再重查。

        开源实现（Solaar / OpenLogi / BatteryHub）已经踩过的坑：
        * 蓝牙直连设备的 device index 是 0xFF，不是 1；
        * 接收器后面可能同时挂键盘和鼠标，不能只认第一个回话的槽；
        * 新键盘可能只有 0x1004 Unified Battery，没有旧 0x1000；
        * 0x1000 的回复里第三字节是充电状态，不能只读前两字节。

        所以这里按槽位收集候选，再用 0x0005 的 DeviceType
        （0=键盘、3=鼠标）和型号名挑匹配 kind 的那一个。配置里写了
        dev_idx 就只问那一槽，避免两个 runtime 抢同一个槽。
        """
        if self._ready:
            return True
        explicit = self._dev_idx
        indices = [explicit] if explicit else [0x01, 0x02, 0x03, 0x04, 0x05,
                                              0x06, 0xFF]
        candidates = []
        for dev_idx in indices:
            unified = self._feature_index(channel, dev_idx,
                                          FEATURE_UNIFIED_BATTERY)
            battery = 0
            voltage = 0
            if not unified:
                battery = self._feature_index(channel, dev_idx,
                                              FEATURE_BATTERY_STATUS)
                if not battery:
                    voltage = self._feature_index(channel, dev_idx,
                                                  FEATURE_BATTERY_VOLTAGE)
            if not (unified or battery or voltage):
                continue
            name_feat = self._feature_index(channel, dev_idx,
                                            FEATURE_DEVICE_NAME)
            name = self._read_name(channel, dev_idx, name_feat) if name_feat else ""
            dtype = self._read_device_type(channel, dev_idx, name_feat) if name_feat else -1
            candidates.append({
                "idx": dev_idx, "unified": unified, "battery": battery,
                "voltage": voltage if (voltage and not (unified or battery)) else -1,
                "name": name, "type": dtype,
            })
            if explicit:
                break
        if not candidates:
            return False

        wanted = ((getattr(self, "spec", {}) or {}).get("kind") or "mouse").lower()

        def score(c):
            if wanted == "keyboard":
                if c["type"] == 0:
                    return 4
                if c["type"] == 3:
                    return 0
                if _looks_keyboard(c["name"]):
                    return 3
                return 1
            if c["type"] == 3:
                return 4
            if c["type"] == 0:
                return 0
            if _looks_mouse(c["name"]):
                return 3
            return 1

        best = max(candidates, key=score)
        self._dev_idx = best["idx"]
        self._unified_feat = best["unified"]
        self._battery_feat = best["battery"]
        self._voltage_feat = best["voltage"]
        self._name_feat = self._feature_index(channel, best["idx"],
                                              FEATURE_DEVICE_NAME)
        self._device_type = best["type"]
        self.device_kind = ("keyboard" if best["type"] == 0
                            else "mouse" if best["type"] == 3 else "")
        self.model_name = best["name"]
        self._ready = True
        return True

    def _read_device_type(self, channel, dev_idx, name_feat):
        """0x0005 func 2：0 键盘、3 鼠标；取不到返回 -1，不猜。"""
        if not name_feat:
            return -1
        reply = channel.transact(dev_idx, name_feat, 0x02, timeout=0.15)
        if reply and len(reply) >= 5:
            dtype = int(reply[4])
            if 0 <= dtype <= 7:
                return dtype
        return -1

    def _read_name(self, channel, dev_idx=None, name_feat=None):
        """型号名：func 0 给长度，func 1 的入参是**字节偏移**（不是块号），
        每次回 16 字节。按偏移拼起来才对，否则会拼出
        “G304 Lightspee304 Lightspeed”这种叠字。"""
        dev_idx = self._dev_idx if dev_idx is None else dev_idx
        name_feat = self._name_feat if name_feat is None else name_feat
        if not name_feat:
            return ""
        reply = channel.transact(dev_idx, name_feat, 0x00)
        if not reply or not reply[4]:
            return ""
        length = min(int(reply[4]), 64)
        out = bytearray(length)
        for offset in range(0, length, 16):
            part = channel.transact(dev_idx, name_feat, 0x01, (offset,))
            if not part:
                break
            chunk = bytes(part[4:20])[:length - offset]
            out[offset:offset + len(chunk)] = chunk
        name = out.decode("ascii", "ignore").replace("\x00", " ").strip()
        # 厂商名把品类也写进去了（“… Wireless Gaming Mouse”），卡片只有 300px，
        # 去掉说话都说腻的尾巴，留下“G304 Lightspeed”这种能被认出来的部分。
        # 键盘尾巴同理；不能把 "Keyboard" 当成鼠标名的一部分。
        tails = (" Wireless Mechanical Keyboard", " Wireless Gaming Keyboard",
                 " Wireless Keyboard", " Mechanical Keyboard", " Keyboard",
                 " Wireless Gaming Mouse", " Wireless Mouse",
                 " Gaming Mouse", " Wireless Receiver", " Mouse")
        for tail in tails:
            if name.endswith(tail):
                name = name[:-len(tail)]
                break
        return name

    # -------------------------------------------------------------- 读
    def read(self):
        if self.dev is None:
            return None
        channel = self._channel()
        if channel is None:
            return None
        if not self._bind(channel):
            self._drop()
            return None
        status_reply = None
        unified_reply = None
        if self._unified_feat:
            # 0x1004 func 1：getBatteryInfo，返回 [电量, 电量档, 充电状态]
            unified_reply = channel.transact(self._dev_idx,
                                             self._unified_feat, 0x01,
                                             timeout=0.3)

        pct = None
        charging = False
        full = None
        source = "hidpp"
        raw = ""
        if unified_reply and len(unified_reply) >= 7:
            level = int(unified_reply[4])
            state = int(unified_reply[6])
            if 1 <= level <= 100:
                pct = level
                # HID++ 0x1004：1 充电、2 快满、3 已充满、4 慢充。
                # 只有 3 才是“已充满”；100% + 1/2 不能直接当满电。
                charging = state in (1, 2, 3, 4)
                full = state == 3
                source = "hidpp-u"
                raw = f"hidpp-u {level}% st={state}"
        elif self._battery_feat:
            status_reply = channel.transact(self._dev_idx,
                                            self._battery_feat, 0x00)

        if pct is None and status_reply and len(status_reply) >= 6:
            first, second = status_reply[4], status_reply[5]
            if 0 <= first <= 100 and (first or second):
                pct = first                  # 标准 0x1000：level, flags, state
            elif 0 <= second <= 100 and (first or second):
                pct = second                 # 个别固件：flags, level
            if pct is not None:
                raw = f"hidpp {first:02x} {second:02x}"
                if len(status_reply) >= 7:
                    state = int(status_reply[6])
                    charging = state in (1, 2, 3, 4)
                    full = state == 3

        # 0x1000 没有或回了不可用的值：用 0x1001 的毫伏按锂电曲线估。
        # 只报电压的设备（不少老 Lightspeed）以前会整台读不出，现在有数了。
        voltage_reply = None
        if pct is None and (not self._battery_feat or status_reply is not None):
            if self._voltage_feat < 0:       # 第一次需要时才查索引
                self._voltage_feat = self._feature_index(
                    channel, self._dev_idx, FEATURE_BATTERY_VOLTAGE)
            if self._voltage_feat:
                voltage_reply = channel.transact(self._dev_idx,
                                                 self._voltage_feat, 0x00)
            if voltage_reply and len(voltage_reply) >= 7:
                millivolt = voltage_reply[4] << 8 | voltage_reply[5]
                pct = estimate_battery_percent(millivolt)
                if pct is not None:
                    flags = voltage_reply[6]
                    charging = bool(flags & (1 << 7))  # HID++：bit7=充电中
                    source = "hidpp-mv"
                    raw = f"{millivolt}mV"
                    # 电压随负载抖 1~2%，1% 死区让卡片数字不要来回跳
                    if self._mv_pct is not None and abs(pct - self._mv_pct) <= 1:
                        pct = self._mv_pct
                    self._mv_pct = pct

        if (status_reply is None and voltage_reply is None
                and unified_reply is None):
            self._drop()                      # 可能是拔了/睡了，下次重新枚举
            return None
        if pct is None:
            return None
        return Reading(pct, charging=charging, full=full,
                       source=source, raw=raw)

    # -------------------------------------------------------- 通道复用
    def _channel(self):
        """枚举一次 HID、开一次句柄，之后一直复用。

        以前每次读都重新 enumerate + CreateFile：SetupAPI 枚举本身就要 80ms 上下，
        再加上首枪找读句柄的等待，一次读数接近 100ms —— 轮询一落到算绘制的时候
        就是肉眼可见的一顿。复用之后稳态一次 ~10ms。
        """
        if self._ch is not None:
            return self._ch
        ch = _find_channels(self.dev.vid, self.dev.pid)
        if ch is None:
            return None
        try:
            ch.open()
        except Exception:
            return None
        self._ch = ch
        return ch

    def _drop(self):
        if self._ch is not None:
            try:
                self._ch.close()
            except Exception as exc:
                diag.note("hid.close", "关闭 HID 句柄失败", exc)
            self._ch = None
        self._ready = False

    def close(self):
        self._drop()
