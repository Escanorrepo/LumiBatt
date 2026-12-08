# -*- coding: utf-8 -*-
"""监听 0xFF06 厂商流（鼠标动起来就有帧），把每帧落盘，用于找电量/充电位。

跑法：python tools\watch_vendor.py 60
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.win32 import hid  # noqa: E402

VID, PID = 0x373B, 0x101B


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
    out = os.path.join(ROOT, "data", "probe.jsonl")
    tgt = next((d for d in hid.enumerate_hid()
                if (d.vid, d.pid) == (VID, PID) and d.usage_page == 0xFF06),
               None)
    if tgt is None:
        print("没找到 0xFF06 集合")
        return 1
    end = time.time() + seconds
    n = 0
    with open(out, "w", encoding="utf-8") as fh:
        while time.time() < end:
            t = time.time()
            try:
                frames = hid.drain_input(tgt.path, 20, timeout_ms=200,
                                        deadline=t + 1.5) or []
            except Exception as exc:
                fh.write(json.dumps({"err": str(exc)}) + "\n")
                frames = []
            for rid, buf in frames:
                fh.write(json.dumps({"t": round(time.time(), 3),
                                     "rid": rid,
                                     "len": len(buf),
                                     "hex": buf.hex()}) + "\n")
                n += 1
            fh.flush()
    print(f"抓到 {n} 帧 -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
