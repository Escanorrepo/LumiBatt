"""厂商通道探针：监听 0xFF06（49 字节输入）与 0xFF04 特征报文，
把原始帧写成 data\\probe.jsonl，用来定位真正的电量字节。

用法：python tools\\probe_vendor.py [秒数]
期间请晃动鼠标 / 开关一次鼠标电源，让设备主动上报状态帧。
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.win32 import hid  # noqa: E402
from app.core import diag

VID, PID = 0x373B, 0x101B
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "data", "probe.jsonl")


def main():
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    devs = [d for d in hid.enumerate_hid() if d.vid == VID and d.pid == PID]
    vendor = next((d for d in devs if d.usage_page == 0xFF06), None)
    feat = next((d for d in devs if d.usage_page == 0xFF04), None)
    if vendor is None:
        print("没找到 0xFF06 集合")
        return

    print(f"监听 {seconds}s -> {OUT}")
    deadline = time.time() + seconds
    seen = 0
    with open(OUT, "w", encoding="utf-8") as fp:
        fp.write(json.dumps({"t": 0, "tag": "start",
                             "feature": (hid.get_feature(feat.path, 6, 8).hex(" ")
                                         if feat else "")}) + "\n")
        while time.time() < deadline:
            frames = []
            try:
                frames = hid.drain_input(vendor.path, 6, timeout_ms=1200)
            except Exception as exc:
                fp.write(json.dumps({"t": round(time.time(), 2),
                                     "err": str(exc)}) + "\n")
                time.sleep(0.5)
            for f in frames:
                seen += 1
                fp.write(json.dumps({"t": round(time.time(), 2),
                                     "raw": f.hex(" ")}) + "\n")
            fp.flush()
            if feat:
                try:
                    cur = hid.get_feature(feat.path, 6, 8)
                    fp.write(json.dumps({"t": round(time.time(), 2),
                                         "feature": cur.hex(" ")}) + "\n")
                except Exception as exc:
                    diag.note("tool.sample", "采样写文件失败", exc)
    print(f"结束，抓到 {seen} 帧")


if __name__ == "__main__":
    main()
