# -*- coding: utf-8 -*-
"""蓝牙电量离线扫描：只查 Windows 设备属性，不打开面板、不连设备。

用法：双击 蓝牙扫描.bat，或 python tools\\bt_scan.py
看得到名字和百分比 = 面板也能显示；这里空着 = Windows 没报电量，
面板同样不会编一个数字出来。
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.providers import system_bt  # noqa: E402

KIND = {"mouse": "鼠标", "kb": "键盘", "hs": "耳机/音箱"}


def main():
    entries = system_bt.scan()
    print("Windows 已知电量的蓝牙设备：")
    if not entries:
        print("  （没有）设备没连上，或 Windows 根本没有它的电量")
    for e in entries:
        state = "已连接" if e["connected"] else "未连接（显示的是上次读数）"
        print(f"  {e['name']}  {e['pct']}%  {KIND.get(e['kind'], e['kind'])}"
              f"  {state}")
        print(f"      {e['id']}")
    pending = list(system_bt._QUEUE)
    if pending:
        print(f"\n有 {len(pending)} 台要读 BLE 标准电池服务（0x180F），")
        print("正在后台读，最多等 8 秒……")
        system_bt.kick_pending()
        for _ in range(16):
            time.sleep(0.5)
            with system_bt._LOCK:
                if not system_bt._INFLIGHT:
                    break
        print("\nBLE 读到的：")
        got = False
        for mac, (level, _ts) in system_bt._BLE.items():
            print(f"  {mac}  {level}%")
            got = True
        if not got:
            print("  （没有）设备不在范围内，或没有 0x180F 电池服务")
    print("\n完成。")


if __name__ == "__main__":
    main()
