"""临时诊断：每 30 秒记一次 ATK 电量帧，用于判断读数是否为实时值。

用户拔掉充电线正常使用后，若数值开始下降 → 读数是活的；
若长时间维持 100 → 固件在充电/满电时钳位，需要换通道才能拿到真实电量。
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.win32 import hid  # noqa: E402

OUT = os.path.join(ROOT, "data", "charge_probe.jsonl")


def read_frame():
    for d in hid.enumerate_hid({(0x373B, 0x101B)}):
        if d.usage_page != 0xFF04:
            continue
        r = hid.get_feature(d.path, 6, 8)
        if r:
            return r
    return None


def main(minutes=20, interval=30):
    end = time.time() + minutes * 60
    with open(OUT, "a", encoding="utf-8") as fp:
        while time.time() < end:
            r = read_frame()
            row = {
                "t": int(time.time()),
                "hex": r.hex() if r else None,
                "pct": r[3] if r and len(r) > 3 else None,
            }
            fp.write(json.dumps(row) + "\n")
            fp.flush()
            time.sleep(interval)


if __name__ == "__main__":
    main()
