# -*- coding: utf-8 -*-
"""报文监听：选一台设备，实时打印它上报的十六进制帧。

用途：以后遇到没见过的鼠标/键盘，先在这里看它主动发什么帧、报告 ID 是几，
再去对开源协议，而不是靠猜。双击「报文监听.bat」运行，Ctrl+C 停止。

想存下来发给别人：加参数 --save 文件名，例如
    报文监听.bat --save D:\TxtCNN_Temp\frames.txt
"""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.providers.atk_proto import HidReportChannel  # noqa: E402
from app.win32 import hid  # noqa: E402
from app.core import diag


def _decode_hint(frame: bytes) -> str:
    """认识的协议顺手翻译一下，认不出就只给原始帧。"""
    body = frame[1:] if frame else b""
    if not body:
        return ""
    xored = bytes(b ^ 0xFF for b in body)
    if len(xored) >= 17 and xored[0] == 0xE2:
        pct = xored[4]
        charging = "充电中" if xored[3] else "电池"
        name = ""
        for byte in xored[9:]:
            if byte == 0:
                break
            if 32 <= byte < 127:
                name += chr(byte)
        return f"  ← MCHOSE/CompX：{pct}% {charging} {name}".rstrip()
    if len(body) >= 16 and (sum(body[:16]) & 0xFF) == 0x4D:
        return f"  ← ATK/CompX：电量 {body[5]}%"
    return ""


def main(argv):
    save_path = None
    if "--save" in argv:
        idx = argv.index("--save")
        if idx + 1 < len(argv):
            save_path = argv[idx + 1]

    try:
        devices = [d for d in hid.enumerate_hid() if d.input_len]
    except Exception as exc:
        print(f"枚举失败：{exc}")
        return 1
    if not devices:
        print("没有可监听的可读集合。")
        return 1

    print("可监听的 HID 集合：")
    for i, dev in enumerate(devices, 1):
        print(f"  {i:>2}. {dev.vid:04X}:{dev.pid:04X}  "
              f"{(dev.product or '(无名)'):<26} "
              f"page={dev.usage_page:#06x} in={dev.input_len}")

    try:
        pick = input("\n输入序号（回车取消）：").strip()
    except (EOFError, KeyboardInterrupt):
        return 0
    if not pick.isdigit() or not 1 <= int(pick) <= len(devices):
        print("已取消。")
        return 0

    dev = devices[int(pick) - 1]
    print(f"\n开始监听 {dev.vid:04X}:{dev.pid:04X} {dev.product}，Ctrl+C 停止…\n")

    fp = open(save_path, "a", encoding="utf-8") if save_path else None
    channel = None
    try:
        channel = HidReportChannel(dev, report_id=0,
                                   buffer_size=max(dev.input_len, 8),
                                   timeout=0.5, retries=1)
        channel.open()
    except Exception as exc:
        print(f"打不开这个集合：{exc}")
        if fp:
            fp.close()
        return 1

    seen = {}
    last_report = time.monotonic()
    try:
        while True:
            frame = channel._read_once(0.5)
            now = time.monotonic()
            if frame:
                last_report = now
                stamp = time.strftime("%H:%M:%S")
                hexs = " ".join(f"{b:02x}" for b in frame)
                hint = _decode_hint(frame)
                line = f"[{stamp}] id={frame[0]:#04x} len={len(frame):2d}  {hexs}{hint}"
                print(line)
                if fp:
                    fp.write(line + "\n")
                    fp.flush()
                key = frame[0]
                seen[key] = seen.get(key, 0) + 1
            elif now - last_report > 5:
                print(f"[{time.strftime('%H:%M:%S')}] （5 秒没有新帧，"
                      f"设备空闲时会这样；动一下鼠标/按个键试试）")
                last_report = now
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        try:
            channel.close()
        except Exception as exc:
            diag.note("tool.close", "关闭探测通道失败", exc)
        if fp:
            fp.close()
            print(f"日志已写入：{save_path}")
    if seen:
        print("收到过的报告 ID：" + "、".join(f"{k:#04x}" for k in sorted(seen)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
