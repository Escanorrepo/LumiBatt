# -*- coding: utf-8 -*-
"""设备扫描：离线列出所有外设，并对已支持协议的设备试读一次电量。

双击项目根目录的「设备扫描.bat」即可，不需要联网、不需要改代码。
数据来自 app/core/scanner.py —— 和设置页里的「设备扫描」是同一份实现，
两处结果永远一致。
"""
from __future__ import annotations

import os
import sys
import time
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.core import config, scanner  # noqa: E402

CONFIG_PATH = os.path.join(ROOT, "config.json")
SEP = "─" * 62


def _width(text):
    """中文算两格：不然 f-string 的 <30 对不齐。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1
               for c in text)


def _pad(text, width):
    return text + " " * max(0, width - _width(text))


def main():
    cfg = config.load(CONFIG_PATH)
    print("LumiBatt · 离线扫描")
    print(f"时间 {time.strftime('%Y-%m-%d %H:%M:%S')}   配置文件 {CONFIG_PATH}")
    for section in scanner.collect(cfg):
        print()
        print(SEP)
        print(f" {section['title']}")
        print(SEP)
        for row in section["rows"]:
            head = "  " + _pad(row["left"], 26)
            tail = row.get("right") or ""
            line = f"{head}{tail:>8}   {row.get('sub') or ''}"
            print(line.rstrip())

    ignored = cfg.get("ignored", [])
    if ignored:
        print()
        print("  已删除/忽略的型号：")
        for item in ignored:
            label = item.get("label") if isinstance(item, dict) else str(item)
            print(f"    {label}")

    print()
    print("说明：读不到电量的设备（多数 2.4G 键盘、没接的三模设备）本来就")
    print("     不向系统上报，这里只会显示「--」，不会编造数字。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
