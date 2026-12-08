"""AirPods / Beats 的三维电量：左右耳 + 充电盒。

Windows 的设备属性里 AirPods 完全不报电量（设置里那行是空的），
只能从它们自己发的 BLE 广播里读：厂商号 0x004C、消息类型 0x07
（Proximity Pairing），一包里带左右耳各一个 0-10 的档位、盒子一个
档位，外加三个充电位。

字节布局来自公开逆向（furiousMAC/continuity、OpenPods、Red Balloon
Security 的格式图、cidermill-apple-ble）：

    0x07 | len | 0x01 | model(2) | status | 电量1 | 电量2 | 盒盖 | 颜色 | 00 | 密文(16)
                    ↑data[3..4]          ↑data[6] ↑data[7] ↑data[8]

    电量1：低 4 位 = 左耳，高 4 位 = 右耳（0~10，0xF = 没数据）
    电量2：低 4 位 = 盒子；bit4 左充、bit5 右充、bit6 盒充
    盒盖：bit3 = 已合盖

注意两点：
1. 档位只有 0/10/…/100，不是 1% 精度。iOS 显示的 99/97 是它自己插值出来的，
   这里照同样的思路做：记住每档第一次出现的时刻，之后按学到的掉档速度在
   本档区间内缓慢推进（详见 _drift）。原始档位仍留在 info["raw"] 里。
2. AirPods 的 BLE 地址是随机轮换的，广播里也不带身份。所以这里只保留
   “最近一次看到的 AirPods 状态”，由上层按设备名去对——一个人同时挂两副
   AirPods 的情况先不管。
"""
from __future__ import annotations

import asyncio
import re
import threading
import time

LATEST: dict = {}          # 最近一次解析结果，空的表示没看到过
_LOCK = threading.Lock()
_STARTED = False
FRESH_SEC = 600            # 超过这么久没再收到广播，就当它已经收进盒子了
DEFAULT_STEP_SEC = 1800.0  # 没学到速度时按 30 分钟掉一档算（AirPods Pro 约 4.5h）

_ANCHOR = {}               # key -> (档位 0..10, 这一档第一次看到的时刻)
_STEP = {}                 # key -> 学到的“掉一档要多少秒”


def parse(data: bytes):
    """解析一包 0x004C 的厂商数据（从 0x07 开始）。不像 AirPods 就返回 None。"""
    if len(data) < 9 or data[0] != 0x07:
        return None
    # 长度 0x0F 是“配对模式”包，只有型号没有电量
    if data[1] < 0x10:
        return None

    def level(nib):
        return None if nib == 0x0F else min(100, nib * 10)

    b1, b2 = data[6], data[7]
    left, right = level(b1 & 0x0F), level((b1 >> 4) & 0x0F)
    case = level(b2 & 0x0F)
    if left is None and right is None and case is None:
        return None
    return {
        "model": (data[3] << 8) | data[4],
        "left": left,
        "right": right,
        "case": case,
        "left_charging": bool(b2 & 0x10),
        "right_charging": bool(b2 & 0x20),
        "case_charging": bool(b2 & 0x40),
        "lid_closed": bool(data[8] & 0x08),
        "ts": time.time(),
    }


def _radio_off(exc):
    """蓝牙 radio 没开时 bleak 抛的那类错误。"""
    text = str(exc).lower()
    return ("not powered on" in text
            or "powered_off" in text
            or "bluetooth is off" in text
            or "radio is off" in text)


def _run(log):
    """后台被动扫 BLE 广播。只认 0x004C，别的包一律丢。

    蓝牙没开时不退出：每 30 秒重试一次，用户自己打开蓝牙就接上。
    早先这里直接 return，关着蓝牙启动过的程序就永远没有 AirPods 电量，
    只能重启程序——而蓝牙平时关着的人不少。
    """
    try:
        from bleak import BleakScanner
    except Exception as exc:                      # 没装 bleak / 适配器不支持
        log(f"BLE 扫描不可用，AirPods 电量读不到: {exc}")
        return

    def cb(dev, adv):
        md = adv.manufacturer_data or {}
        raw = md.get(0x004C)
        if not raw:
            return
        try:
            info = parse(bytes(raw))
        except Exception:
            return
        if info is None:
            return
        info["name"] = adv.local_name or dev.name or ""
        with _LOCK:
            _track(info)
            LATEST.clear()
            LATEST.update(info)

    state = {"off": False}

    def ready():
        if state["off"]:
            state["off"] = False
            log("蓝牙已开启，AirPods 电量恢复")

    async def loop():
        try:
            factory = lambda: BleakScanner(  # noqa: E731
                detection_callback=cb, scanning_mode="passive")
            scanner = factory()
        except TypeError:                          # bleak < 0.19
            scanner = BleakScanner(cb)
        async with scanner:
            ready()
            while True:
                await asyncio.sleep(3600)

    while True:
        try:
            asyncio.run(loop())
            return
        except Exception as exc:
            if _radio_off(exc):
                if not state["off"]:
                    state["off"] = True
                    log("蓝牙未开启，AirPods 电量暂停；打开蓝牙后会自动接上")
            else:
                log(f"BLE 扫描线程退出: {exc}")
        time.sleep(30)


def _track(info):
    """记下每档的起点时刻，顺便从真实的掉档间隔里学速度（充电上升不算）。"""
    now = info.get("ts") or time.time()
    for key in ("left", "right", "case"):
        base = info.get(key)
        if base is None:
            continue
        nib = int(base // 10)
        prev = _ANCHOR.get(key)
        if prev is None or prev[0] != nib:
            if prev is not None and nib < prev[0]:
                dt = now - prev[1]
                if 60 <= dt <= 6 * 3600:      # 太快太慢都不像真实放电，丢掉
                    old = _STEP.get(key)
                    _STEP[key] = dt if old is None else 0.6 * old + 0.4 * dt
            _ANCHOR[key] = (nib, now)


def _drift(info):
    """把十档推成看起来连续的百分比（0 和 100 是端点，不漂）。"""
    out = dict(info)
    out["raw"] = {k: info.get(k) for k in ("left", "right", "case")}
    now = time.time()
    for key in ("left", "right", "case"):
        base = info.get(key)
        if base is None:
            out[key] = None
            continue
        if base <= 0 or base >= 100:          # 0% / 100% 就是端点，没有插值空间
            out[key] = base
            continue
        anchor = _ANCHOR.get(key)
        if anchor is None or anchor[0] != int(base // 10):
            out[key] = base
            continue
        sec = max(0.0, now - anchor[1])
        per_point = max(1.0, _STEP.get(key, DEFAULT_STEP_SEC) / 10.0)
        delta = min(9.0, sec / per_point)     # 最多推到本档区间的另一头
        val = base + delta if info.get(key + "_charging") else base - delta
        out[key] = max(1, min(100, int(round(val))))
    return out


def start(log=print):
    """开一次就够了，重复调用直接忽略。"""
    global _STARTED
    if _STARTED:
        return
    _STARTED = True
    threading.Thread(target=_run, args=(log,), daemon=True,
                     name="airpods-ble").start()


def fresh():
    """最近还看得到 AirPods 在广播吗（刚合盖也还会再发一会儿）。"""
    with _LOCK:
        if not LATEST:
            return None
        if time.time() - LATEST.get("ts", 0) > FRESH_SEC:
            _ANCHOR.clear()          # 真的走了，锚点别留给下一次
            _STEP.clear()
            return None
        return dict(LATEST)


def pods_for(spec, name_hint=""):
    """这台设备能不能用三维电量。只有 AirPods / Beats 有这套广播。"""
    data = fresh()
    if not data:
        return None
    text = " ".join(str(x or "") for x in (
        spec.get("label"), spec.get("model"), name_hint, data.get("name")))
    if re.search(r"airpods|beats|powerbeats", text, re.I):
        with _LOCK:
            return _drift(data)
    return None
