"""P0 侦察：只读抓取 HID 输入报文并做差分分析，定位疑似电量字段。

用法：
    python tools\sniffer.py --seconds 12
    python tools\sniffer.py --hwid 373B:101B --seconds 20 --save
"""
import argparse
import json
import os
import sys
import threading
import time
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.win32 import hid  # noqa: E402

TARGETS = {(0x373B, 0x101B), (0x41E4, 0x211A)}


def capture(dev, deadline, max_reports, store):
    try:
        recs = hid.drain_input(dev.path, max_reports, timeout_ms=120,
                               deadline=deadline)
    except OSError as exc:
        store["error"] = str(exc)
        return
    store["records"] = recs


def analyze(recs):
    """按 (report_id, len) 分组，逐字节统计取值范围。"""
    groups = defaultdict(list)
    for rid, payload in recs:
        groups[(rid, len(payload))].append(payload)
    out = []
    for (rid, ln), rows in groups.items():
        n = len(rows)
        cols = []
        for off in range(ln):
            vals = Counter(r[off] for r in rows)
            cols.append({
                "off": off,
                "distinct": len(vals),
                "min": min(vals),
                "max": max(vals),
                "top": vals.most_common(4),
            })
        out.append({"report_id": rid, "len": ln, "count": n, "cols": cols})
    out.sort(key=lambda g: (-g["count"], g["report_id"]))
    return out


def score(g):
    """电量候选打分：取值少、范围落在 0..100、且不是常量。"""
    best = []
    for c in g["cols"]:
        if c["distinct"] == 1:
            continue
        if 2 <= c["distinct"] <= 40 and 0 <= c["min"] and c["max"] <= 100:
            best.append(c)
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=12)
    ap.add_argument("--max", type=int, default=6000)
    ap.add_argument("--hwid", default="")
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    only = None if args.all else TARGETS
    devs = hid.enumerate_hid(only)
    if args.hwid:
        want = args.hwid.upper().replace(":", "")
        devs = [d for d in devs if d.hwid.replace(":", "") == want]
    # 只抓有输入报文的集合
    devs = [d for d in devs if d.input_len]

    print(f"抓取 {len(devs)} 个集合，时长 {args.seconds}s ……（可正常使用鼠标键盘）")
    deadline = time.time() + args.seconds
    stores, threads = [], []
    for d in devs:
        st = {}
        t = threading.Thread(target=capture,
                             args=(d, deadline, args.max, st), daemon=True)
        t.start()
        threads.append(t)
        stores.append((d, st))
    for t in threads:
        t.join(timeout=args.seconds + 5)

    dump = []
    for d, st in stores:
        recs = st.get("records", [])
        tag = f"{d.hwid} up={d.usage_page:#06x} u={d.usage:#04x} " \
              f"in={d.input_len}"
        print("\n" + "=" * 70)
        print(f"[{tag}] 收到 {len(recs)} 条报文"
              + (f"  错误: {st['error']}" if "error" in st else ""))
        if not recs:
            continue
        groups = analyze(recs)
        for g in groups[:6]:
            print(f"  报文 ID 0x{g['report_id']:02X} len={g['len']} "
                  f"count={g['count']}")
            cand = score(g)
            if cand:
                for c in cand:
                    print(f"    ★ 疑似电量 偏移[{c['off']}] 取值 {c['min']}~"
                          f"{c['max']} 分布 {c['top']}")
            else:
                var = [c for c in g["cols"] if c["distinct"] > 1]
                desc = ", ".join(
                    f"[{c['off']}]:{c['min']}-{c['max']}"
                    f"({c['distinct']}种)" for c in var[:8]) or "全常量"
                print(f"    变动字节: {desc}")
        dump.append({"dev": tag, "groups": groups})

    if args.save and dump:
        path = os.path.join(ROOT, "docs", "sniff_dump.json")
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(dump, fp, ensure_ascii=False, indent=2, default=str)
        print(f"\n原始统计已写入 {path}")


if __name__ == "__main__":
    main()
