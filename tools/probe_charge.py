# -*- coding: utf-8 -*-
"""找充电位：把接收器每个 HID 集合的所有 report id 都读一遍。

跑完看控制台输出，重点找 0/1 翻转的字节。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.win32 import hid  # noqa: E402

VID, PID = 0x373B, 0x101B


def main():
    devs = hid.enumerate_hid()
    targets = [d for d in devs if d.vid == VID and d.pid == PID]
    print(f"集合数 {len(targets)}")
    for d in targets:
        print(f"\n== usage_page=0x{d.usage_page:04X} usage=0x{d.usage:04X} "
              f"in={d.input_len} out={d.output_len} feat={d.feature_len}")
        if not d.feature_len:
            continue
        for rid in range(0, 0x12):
            try:
                buf = hid.get_feature(d.path, rid, d.feature_len)
            except Exception as exc:
                print(f"   rid 0x{rid:02X} 异常 {exc}")
                continue
            if not buf:
                continue
            print(f"   rid 0x{rid:02X} -> {buf.hex(' ')}")


if __name__ == "__main__":
    main()
