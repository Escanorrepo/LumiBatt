"""通用电量探测：不认型号，直接在报文的字节里找"像电量"的那一位。

思路照 Solaar 的"能力发现优先"：先试标准电池特征（HID Usage Page 0x06
Generic Device Controls / Usage 0x20 Battery Strength），拿不到就扫全部
特征报文的每个字节，按三条打分挑候选：

1. 取值落在 0–100（电量的合法范围）；
2. 连读几次不跳（同一时刻应该在同一个数上）；
3. 不是恒定的 0 或 255（那是空字段/填充）。

找到高分候选就能自动认；分数不够就交给用户校准——界面里把候选连值
一起列出来，人一眼能认出哪个跟着电量变。
"""
from __future__ import annotations

import time

from ..win32 import hid

# 标准电池相关的 usage page / usage：命中就直接给高分
STD_PAGES = {0x06: (0x20,), 0x0B: (0x20,)}
MAX_REPORT_ID = 8          # 特征报文 id 0–7 足够覆盖外设，再大就少见
ROUNDS = 3                 # 每个字节连读几次看稳定性
GAP = 0.12                 # 两次读之间停一下，别把设备问烦


def _read_all(path):
    """把特征报文全读一遍：{report_id: bytes}。读不到的 id 直接跳过。

    另外抓一份"最后一次输入报文"，存成 key=-1：不少 2.4G 鼠标的电量是
    随输入报文一起上报的，只翻特征报文会漏掉这一类。
    """
    out = {}
    for rid in range(MAX_REPORT_ID):
        data = hid.get_feature(path, rid)
        if data and len(data) > 1:
            out[rid] = data
    try:
        last = hid.get_input_report(path)
    except Exception:
        last = None
    if last and len(last) > 1:
        out[-1] = last
    return out


def _score(values, raw_max=255):
    """给一串采样值打分（0–1）。规则越像"电量"分越高。"""
    if not values:
        return 0.0
    lo, hi = min(values), max(values)
    if hi > raw_max:                # 超出这个宽度能表示的范围，肯定不是电量
        return 0.0

    if hi <= 100:
        in_range = 1.0
        guess = "percent"
        scale = 1.0
    elif hi <= raw_max:
        # 255 满量程：常见于把电量放大成 0–255 的固件
        in_range = 0.45
        guess = "raw255"
        scale = round(100.0 / raw_max, 3)
    else:
        return 0.0

    stable = 1.0 - min(1.0, (hi - lo) / 5.0)
    # 三次采样一模一样：可能真是电量（变化慢），也可能是固件写死的常量。
    # 光看字节分不清，所以压低分数、交给用户确认，不自动采纳。
    if lo == hi:
        stable = 0.62
    empty = 1.0
    if lo == hi and lo in (0, raw_max):     # 恒 0 / 恒满量程：多半是空字段
        empty = 0.25
    if lo == hi and lo == 100:
        # 恒 100 是固件"钳位值"的典型特征（ATK 就是这样，真电量走另一路）
        empty = 0.45

    score = (0.55 * in_range + 0.30 * stable + 0.15 * empty)
    return round(score, 3), guess, scale


def candidates(path, rounds=ROUNDS, gap=GAP):
    """扫一台设备的报文，返回按分数排好的候选字节。

    每项：{report_id, offset, values, score, guess, scale}
    report_id = -1 表示来自输入报文。
    """
    samples = []
    for i in range(rounds):
        snap = _read_all(path)
        samples.append(snap)
        if i + 1 < rounds:
            time.sleep(gap)
    if not samples:
        return []

    out = []
    ids = set().union(*[set(s) for s in samples]) if samples else set()
    for rid in sorted(ids):
        reports = [s[rid] for s in samples if rid in s]
        if not reports:
            continue
        length = min(len(r) for r in reports)
        for off in range(1, length):        # 第 0 字节是 report id，跳过
            vals = [r[off] for r in reports]
            scored = _score(vals)
            if not scored or scored[0] <= 0:
                continue
            score, guess, scale = scored
            out.append({
                "report_id": rid,
                "offset": off,
                "values": vals,
                "score": score,
                "guess": guess,
                "scale": scale,
            })
    out.sort(key=lambda c: (-c["score"], c["report_id"], c["offset"]))
    return out


def best_auto(cands, threshold=0.9):
    """分数够高才自动认，宁可漏也不乱认（给用户看个假电量更糟）。

    恒定值（三次采样完全一样）一律不自动采纳：字节层面分不清
    "电量变化慢" 和 "固件写死的常量"，必须让人看一眼。
    """
    for c in cands:
        if c["score"] < threshold or c.get("guess") != "percent":
            continue
        vals = c.get("values") or []
        if vals and min(vals) == max(vals):
            continue
        return c
    return None


def read_custom(path, report_id, offset, scale=1):
    """按校准结果读一次。返回 0–100 的整数，读不到返回 None。

    report_id < 0 表示读输入报文（2.4G 鼠标常见）。
    """
    rid = int(report_id)
    if rid < 0:
        data = hid.get_input_report(path)
    else:
        data = hid.get_feature(path, rid)
    if not data or len(data) <= int(offset):
        return None
    raw = data[int(offset)]
    try:
        val = int(round(raw * float(scale)))
    except (TypeError, ValueError):
        return None
    return max(0, min(100, val))
