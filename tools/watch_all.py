# -*- coding: utf-8 -*-
"""同时监听 0xFF06(49B) 与 0xFF02(17B) 两条通道，抓驱动与接收器的收发帧。

用法：python tools\watch_all.py 30
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.win32 import hid  # noqa: E402

VID, PID = 0x373B, 0x101B
OUT = os.path.join(ROOT, "data", "probe.jsonl")
lock = threading.Lock()


def watch(dev, seconds, tag):
    end = time.time() + seconds
    while time.time() < end:
        try:
            frames = hid.drain_input(dev.path, 30, timeout_ms=120,
                                     deadline=time.time() + 1.0) or []
        except Exception as exc:
            with lock:
                with open(OUT, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"tag": tag, "err": str(exc)}) + "\n")
            frames = []
        for rid, buf in frames:
            with lock:
                with open(OUT, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"tag": tag, "t": round(time.time(), 3),
                                         "rid": rid, "len": len(buf),
                                         "hex": buf.hex()}) + "\n")


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 30.0
    open(OUT, "w", encoding="utf-8").close()
    devs = [d for d in hid.enumerate_hid()
            if (d.vid, d.pid) == (VID, PID)
            and d.usage_page in (0xFF06, 0xFF02)]
    print("监听", [(hex(d.usage_page), d.input_len) for d in devs])
    ths = [threading.Thread(target=watch,
                            args=(d, seconds, hex(d.usage_page)), daemon=True)
           for d in devs]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    lines = [ln for ln in open(OUT, encoding="utf-8") if ln.strip()]
    print(f"共 {len(lines)} 行 -> {OUT}")
    for ln in lines[:10]:
        print(ln.strip()[:120])


if __name__ == "__main__":
    main()
