# -*- coding: utf-8 -*-
"""按微信式规则给 APP_VERSION 进位：主.次.修订，不补零，99 之后进 1.7.0。

用法：
    python tools/bump_version.py            # 1.6.7 → 1.6.8
    python tools/bump_version.py --show     # 只打印，不改文件
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYW = ROOT / "PeripheralBatteryQt.pyw"
PATTERN = re.compile(r'(APP_VERSION\s*=\s*")(\d+)\.(\d+)\.(\d+)(")')


def parse(text):
    m = PATTERN.search(text)
    if not m:
        raise SystemExit("读不到 APP_VERSION")
    return int(m.group(2)), int(m.group(3)), int(m.group(4))


def render(major, minor, patch):
    """像微信 8.0.1 那样，修订位就是普通整数，不补零。"""
    return f"{major}.{minor}.{patch}"


def bump(major, minor, patch):
    patch += 1
    if patch >= 100:                  # 最多到 99，再涨就进次版本，不出现 1.6.100
        minor, patch = minor + 1, 0
    if minor >= 100:
        major, minor = major + 1, 0
    return major, minor, patch


def main(argv):
    text = PYW.read_text(encoding="utf-8")
    major, minor, patch = parse(text)
    if "--show" in argv:
        print(render(major, minor, patch))
        return 0
    major, minor, patch = bump(major, minor, patch)
    new = render(major, minor, patch)
    PYW.write_text(
        PATTERN.sub(lambda m: f'{m.group(1)}{new}{m.group(5)}', text, count=1),
        encoding="utf-8")
    print(f"APP_VERSION → {new}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
