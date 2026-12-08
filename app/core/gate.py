# -*- coding: utf-8 -*-
"""唤醒门禁：设备刚醒来的第一帧可能带着固件残留值。

实测过的形态：无线鼠标睡一会儿再动，第一帧回 0% 或 12%，第二帧才回到真实值。
直接把第一帧发出去，用户看到的就是「电量突然掉到 12%」，下一次刷新又跳回来。

规则（只压「可疑的低值」，不压正常变化）：
  * 设备刚醒（距上次读数超过 idle_sec）且这一帧比上次低超过 tol → 可疑；
  * 可疑时必须再读一帧，两帧一致才采信 —— 真掉电也会被确认，不会一直压着；
  * 不是刚醒、或电量没明显下降 → 直接采信，不额外增加往返。
"""
from __future__ import annotations

import time


class WakeGate:
    def __init__(self, idle_sec=15.0, tol=3, confirm_window=1.2):
        self.idle_sec = float(idle_sec)
        self.tol = int(tol)
        self.confirm_window = float(confirm_window)
        self._seen_ts = 0.0

    def reset(self):
        self._seen_ts = 0.0

    def woke(self, now=None):
        """距上次读数超过 idle_sec 就算刚醒。第一次读也算。"""
        now = time.monotonic() if now is None else now
        return (self._seen_ts == 0.0
                or (now - self._seen_ts) >= self.idle_sec)

    def suspect(self, prev, pct, now=None):
        """这一帧要不要先压住。只怀疑「刚醒 + 明显变低」。"""
        if prev is None or pct is None:
            return False
        if pct >= prev - self.tol:
            return False
        return self.woke(now)

    def seen(self, now=None):
        """无论采信与否，都要记一次「设备刚才还在说话」。"""
        self._seen_ts = time.monotonic() if now is None else now


def confirm(mine, other, tol=3):
    """两帧是不是同一个值。用于「再读一帧」的对比。"""
    if mine is None or other is None:
        return False
    return abs(int(mine) - int(other)) <= int(tol)
