# -*- coding: utf-8 -*-
"""诊断导出：把「这台机器上都有什么、谁读得出来、谁没有通道」打成一页文本。

对标 BatteryHub 的 --dump / RapooBatteryTray 的 --probe：
别人要帮你适配，只需要这一页，不用来回问 VID:PID。

只读：只枚举、只 HidD_GetInputReport / GetFeature，不向任何设备写报文。
"""
from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core import catalog  # noqa: E402
from app.win32 import hid  # noqa: E402

GRADE_TEXT = {
    "A": "实测可用",
    "B": "协议已知",
    "C": "资料待验",
    "D": "无电量通道",
}


def _hex(data, limit=32):
    if not data:
        return ""
    return " ".join(f"{b:02x}" for b in data[:limit])


def _collections(devs):
    out = {}
    for d in devs:
        out.setdefault((d.vid, d.pid, (d.product or "").strip()), []).append(d)
    return out


def build_report(devs=None):
    if devs is None:
        devs = hid.enumerate_hid()
    lines = ["LumiBatt 诊断报告", "=" * 46, ""]
    lines.append(f"HID 集合总数：{len(devs)}")
    lines.append("")
    groups = _collections(devs)
    for (vid, pid, product) in sorted(groups):
        cols = groups[(vid, pid, product)]
        entry = catalog.lookup(vid, pid)
        grade = GRADE_TEXT.get(entry.grade if entry else "?", "未知")
        brand = entry.brand if entry else "?"
        model = entry.model if entry else ""
        lines.append(f"[{vid:04X}:{pid:04X}] {product or '(无名)'}")
        lines.append(f"    目录：{brand} {model} · {grade}")
        if entry and entry.note:
            lines.append(f"    备注：{entry.note}")
        if entry and not entry.provider and entry.grade != "D":
            lines.append("    本程序还没有这个型号的读取器")
        for d in sorted(cols, key=lambda x: (x.usage_page, x.usage)):
            lines.append(
                f"    集合 usage {d.usage_page:04X}:{d.usage:04X}"
                f"  in={d.input_len} out={d.output_len} feat={d.feature_len}")
            if d.feature_len >= 2:
                # 只读最后一次输入报文：不抢占句柄、不触发设备动作
                rep = hid.get_input_report(d.path, d.input_len)
                if rep:
                    lines.append(f"      last input: {_hex(rep)}")
        spec = catalog.suggest_spec(cols[0])
        if spec:
            lines.append("    可自动添加：" + ", ".join(
                f"{k}={v}" for k, v in spec.items() if k in
                ("label", "vid", "pid", "usage_page", "provider")))
        lines.append("")
    lines.append("把这一页整段发出去即可；里面没有用户名和路径。")
    return "\n".join(lines)


def main():
    try:
        text = build_report()
    except Exception as exc:                # 枚举失败也要给出原因
        text = f"枚举 HID 失败：{type(exc).__name__}: {exc}"
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "diagnostics.txt")
    try:
        with open(out, "w", encoding="utf-8") as fp:
            fp.write(text)
        print(text)
        print(f"\n已写入 {out}")
    except OSError:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
