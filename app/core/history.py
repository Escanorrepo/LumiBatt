"""历史电量：追加写入 JSONL，按期滚动裁剪，内存零加载。"""
from __future__ import annotations

import json
import os
import time

from . import diag


class History:
    def __init__(self, path, max_kb=512, keep_days=30, min_delta=1,
                 max_gap=600):
        self.path = path
        self.max_bytes = max_kb * 1024
        self.keep_days = keep_days
        self.min_delta = min_delta
        self.max_gap = max_gap
        self._last = {}          # dev_id -> (pct, ts)
        self._last_chg = {}      # dev_id -> 上次记录的充电状态（None=未知）
        self._last_trim = 0.0
        self._est_at = 0.0
        self._est = {}           # dev_id -> 还能用几小时（None 表示样本不足）
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.trim()
        self._seed_from_tail()

    # ------------------------------------------------------------ 写入
    def _seed_from_tail(self):
        """用文件末尾的状态初始化 _last，避免每次启动重复写同一个点。"""
        try:
            with open(self.path, "r", encoding="utf-8") as fp:
                for line in fp:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                        dev = item.get("id")
                        if dev:
                            self._last[dev] = (int(item.get("pct", 0)),
                                               float(item.get("t", 0)))
                            if "chg" in item:
                                self._last_chg[dev] = bool(item.get("chg"))
                    except (ValueError, TypeError):
                        continue
        except OSError as exc:
            diag.note("history.read", "读历史文件失败，先当空的用", exc)

    def record(self, dev_id, pct, ts=None, source="", chg=None):
        ts = ts or time.time()
        prev = self._last.get(dev_id)
        prev_chg = self._last_chg.get(dev_id)
        # 充电状态变化必须落一个点，否则充电会话的起止会被“电量没变”
        # 吞掉；旧记录没有 chg 字段，不能拿它和 False 比较出假跳变。
        changed = (chg is not None and prev_chg is not None
                   and bool(chg) != bool(prev_chg))
        if prev is not None and not changed:
            prev_pct, prev_ts = prev
            if (abs(pct - prev_pct) < self.min_delta
                    and ts - prev_ts < self.max_gap):
                return False
        self._last[dev_id] = (pct, ts)
        if chg is not None:
            self._last_chg[dev_id] = bool(chg)
        line = json.dumps({"t": int(ts), "id": dev_id, "pct": int(pct),
                           "src": source,
                           **({"chg": bool(chg)} if chg is not None else {})},
                          ensure_ascii=False)
        try:
            with open(self.path, "a", encoding="utf-8") as fp:
                fp.write(line + "\n")
        except OSError:
            return False
        if ts - self._last_trim > 3600:
            self._last_trim = ts
            self.trim()
        return True

    # ------------------------------------------------------------ 删除
    def drop(self, dev_id):
        """把这台设备的点从文件里抹掉（卡片上“彻底移除”时用）。

        直接重写整个 JSONL：文件大不了几百 KB，比重建索引简单可靠。
        """
        kept = []
        dropped = 0
        try:
            with open(self.path, "r", encoding="utf-8") as fp:
                for line in fp:
                    line = line.rstrip("\n")
                    if not line.strip():
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        kept.append(line)
                        continue
                    if item.get("id") == dev_id:
                        dropped += 1
                        continue
                    kept.append(line)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fp:
                for line in kept:
                    fp.write(line + "\n")
            os.replace(tmp, self.path)
        except OSError:
            return 0
        self._last.pop(dev_id, None)
        self._last_chg.pop(dev_id, None)
        self._est.pop(dev_id, None)
        return dropped

    def last(self, dev_id):
        """这台设备最后一次读到的 (pct, ts)；从没记过返回 None。

        断开时界面靠它显示“上次读数”，重启后也能从文件末尾恢复，
        不用为了一个数字往 config.json 里反复写盘。
        """
        return self._last.get(dev_id)

    def points(self, dev_id, since=None):
        """这台设备的历史点 [(时间戳, 电量)]，按时间升序；只读文件，不动内存。"""
        since = 0 if since is None else float(since)
        needle = f'"id": "{dev_id}"'
        out = []
        try:
            with open(self.path, "r", encoding="utf-8") as fp:
                for line in fp:
                    if needle not in line:
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    if item.get("id") != dev_id:
                        continue
                    t = float(item.get("t", 0))
                    if t >= since:
                        out.append((t, int(item.get("pct", 0))))
        except OSError:
            return []
        out.sort()
        return out

    def points_detail(self, dev_id, since=None):
        """带充电状态的原始点：[(ts, pct, chg)]，chg 可能是 None（旧记录）。

        供充电会话和放电速率使用；普通曲线仍然走 points()，不改变旧格式。
        """
        since = 0 if since is None else float(since)
        needle = f'"id": "{dev_id}"'
        out = []
        try:
            with open(self.path, "r", encoding="utf-8") as fp:
                for line in fp:
                    if needle not in line:
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    if item.get("id") != dev_id:
                        continue
                    t = float(item.get("t", 0))
                    if t >= since:
                        chg = item.get("chg")
                        out.append((t, int(item.get("pct", 0)),
                                    None if chg is None else bool(chg)))
        except OSError:
            return []
        out.sort()
        return out

    def sessions(self, dev_id, days=30, now=None):
        """充电会话：开始/结束时间、起止电量；还在充的 end 为 None。

        只依赖充电状态变化点，不猜“电量上升”就算充电——有些设备
        校准或换电池时电量也会跳，不能把上升当充电。
        """
        now = now or time.time()
        pts = self.points_detail(dev_id, now - int(days) * 86400)
        out = []
        cur = None
        for t, pct, chg in pts:
            if chg is True:
                if cur is None:
                    cur = [t, t, pct, pct]
                else:
                    cur[1], cur[3] = t, pct
            elif chg is False and cur is not None:
                cur[1], cur[3] = t, pct
                if cur[1] - cur[0] >= 60:
                    out.append({"start": cur[0], "end": cur[1],
                                "start_pct": cur[2], "end_pct": cur[3],
                                "minutes": int((cur[1] - cur[0]) // 60)})
                cur = None
        if cur is not None and now - cur[0] >= 60:
            out.append({"start": cur[0], "end": None,
                        "start_pct": cur[2], "end_pct": cur[3],
                        "minutes": int((now - cur[0]) // 60)})
        return out

    def drain_rate(self, dev_id, hours=24, now=None):
        """最近放电段的平均掉电速度（%/小时）；不满足条件返回 None。

        只取明确处于“未充电”的连续点；旧记录没有充电字段就宁可不报，
        也不把充电中的电压波动算成耗电。
        """
        now = now or time.time()
        pts = self.points_detail(dev_id, now - int(hours) * 3600)
        best = None
        seg = []

        def evaluate(points):
            nonlocal best
            if len(points) < 2:
                return
            span = points[-1][0] - points[0][0]
            drop = points[0][1] - points[-1][1]
            if span >= 1800 and drop >= 1:
                rate = drop / (span / 3600.0)
                if best is None or span > best[0]:
                    best = (span, rate)

        for t, pct, chg in pts:
            if chg is False:
                seg.append((t, pct))
            else:
                evaluate(seg)
                seg = []
        evaluate(seg)
        if best is None:
            return None
        return round(min(100.0, best[1]), 1)

    # ------------------------------------------------------------ 预测
    def estimate_hours(self, dev_id, pct, window_hours=8, now=None):
        """按最近 8 小时的实际放电斜率粗估还能用多久。

        门槛故意立得高：至少 4 个点、跨度 15 分钟以上、总降幅 3% 以上。
        不满足就返回 None —— 宁可不说，也不要给一个凭空的“约 3 天”。
        """
        now = now or time.time()
        if now - self._est_at > 120:
            self._est, self._est_at = {}, now
        if dev_id in self._est:
            return self._est[dev_id]

        since = now - window_hours * 3600
        needle = f'"id": "{dev_id}"'
        pts = []
        try:
            with open(self.path, "r", encoding="utf-8") as fp:
                for line in fp:
                    if needle not in line:      # 先做字符串粗筛，省掉大部分 json 解析
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    if item.get("id") != dev_id:
                        continue
                    t = float(item.get("t", 0))
                    if t >= since:
                        pts.append((t, int(item.get("pct", 0))))
        except OSError:
            return None

        hours = None
        if len(pts) >= 4:
            pts.sort()
            span = pts[-1][0] - pts[0][0]
            drop = pts[0][1] - pts[-1][1]
            if span >= 900 and drop >= 3:
                per_hour = drop / (span / 3600.0)
                if per_hour > 0.05:
                    hours = min(2000.0, max(0.0, pct / per_hour))
        self._est[dev_id] = hours
        return hours

    # ------------------------------------------------------------ 裁剪
    def trim(self, force=False):
        """超过体积或超期就重写文件；只在启动和每小时触发一次。"""
        try:
            size = os.path.getsize(self.path)
        except OSError:
            self._last_trim = time.time()
            return 0
        if not force and size <= self.max_bytes:
            self._last_trim = time.time()
            return 0
        cutoff = time.time() - self.keep_days * 86400
        kept = []
        dropped = 0
        try:
            with open(self.path, "r", encoding="utf-8") as fp:
                for line in fp:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        dropped += 1
                        continue
                    if item.get("t", 0) < cutoff:
                        dropped += 1
                        continue
                    kept.append(line)
        except OSError:
            return 0
        # 仍超体积则保留尾部；总长度只算一次，删一行减一行，避免平方复杂度
        total = sum(len(x) + 1 for x in kept)
        start = 0
        while start < len(kept) and total > self.max_bytes:
            total -= len(kept[start]) + 1
            start += 1
            dropped += 1
        if start:
            kept = kept[start:]
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fp:
            fp.write("\n".join(kept) + ("\n" if kept else ""))
        os.replace(tmp, self.path)
        self._last_trim = time.time()
        return dropped
