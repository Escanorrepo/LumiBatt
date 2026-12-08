"""P0 侦察：枚举 HID 设备并输出能力报告。

用法：
    python tools\probe.py            # 控制台报告 + 写 docs\capability_report.json
    python tools\probe.py --all      # 连��所有 HID（含内置触摸板等）
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.win32 import hid  # noqa: E402

TARGETS = {(0x373B, 0x101B), (0x41E4, 0x211A)}


def describe(d):
    return {
        "hwid": d.hwid,
        "product": d.product or "",
        "manufacturer": d.manufacturer or "",
        "usage_page": d.usage_page,
        "usage": d.usage,
        "input_len": d.input_len,
        "feature_len": d.feature_len,
        "report_id_hint": "vendor" if (d.usage_page or 0) >= 0xFF00 else "std",
        "path": d.path,
    }


def probe_features(d, max_id=0x20):
    """逐个尝试特征报文，记录可读的报文 ID。"""
    found = []
    if not d.feature_len:
        return found
    for rid in range(0, max_id + 1):
        buf = hid.get_feature(d.path, rid, d.feature_len)
        if buf is None:
            continue
        # 全 0 通常表示该 ID 无数据
        if any(b for b in buf[1:]):
            found.append({"report_id": rid, "len": len(buf),
                          "sample": buf.hex()})
    return found


def main():
    show_all = "--all" in sys.argv
    devs = hid.enumerate_hid(None if show_all else TARGETS)

    print("=" * 78)
    print("HID 设备能力报告")
    print("=" * 78)
    print(f"{'设备':<28}{'VID:PID':<12}{'用法页':<8}{'用法':<7}"
          f"{'输入':<6}{'特征':<6}")
    print("-" * 78)
    for d in devs:
        name = (d.product or "(无名称)")[:26]
        print(f"{name:<28}{d.hwid:<12}{hex(d.usage_page or 0):<8}"
              f"{hex(d.usage or 0):<7}{d.input_len or 0:<6}"
              f"{d.feature_len or 0:<6}")

    report = {"devices": []}
    for d in devs:
        item = describe(d)
        item["feature_reports"] = probe_features(d)
        report["devices"].append(item)

    print()
    for it in report["devices"]:
        if it["feature_reports"]:
            print(f"[特征报文] {it['product'] or it['hwid']} "
                  f"({it['hwid']} up={hex(it['usage_page'])})")
            for f in it["feature_reports"]:
                print(f"   ID 0x{f['report_id']:02X}  len={f['len']}  "
                      f"{f['sample']}")
        else:
            print(f"[特征报文] {it['product'] or it['hwid']} "
                  f"({it['hwid']} up={hex(it['usage_page'])}) → 无可用特征报文")

    out = os.path.join(ROOT, "docs", "capability_report.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
    print(f"\n已写入 {out}  设备数={len(report['devices'])}")


if __name__ == "__main__":
    main()
