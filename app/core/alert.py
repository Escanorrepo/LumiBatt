"""电量告警：阈值 + 迟滞 + 静音时段，避免在临界点反复响。"""
from __future__ import annotations

import time


class AlertEngine:
    def __init__(self, conf):
        self.conf = conf or {}
        self.state = {}

    def _quiet(self, ts):
        """免打扰时段，单位是"当天第几分钟"（0–1439），所以 22:30 这种半点也能设。

        老配置里存的是小时（0–23），config.load 会按 schema 迁移成分钟，
        这里再兜一层：万一还拿到 <=23 的旧值，按小时理解。
        """
        span = self.conf.get("quiet_hours") or [0, 0]
        if len(span) != 2 or span[0] == span[1]:
            return False
        start, end = int(span[0]), int(span[1])
        # 老的配置文件里这是小时；config.load 迁移时会写 quiet_unit="min"
        if self.conf.get("quiet_unit", "hour") != "min" and \
                start <= 23 and end <= 23:
            start, end = start * 60, end * 60
        now = time.localtime(ts)
        cur = now.tm_hour * 60 + now.tm_min
        if start < end:
            return start <= cur < end
        return cur >= start or cur < end

    def in_quiet(self, ts=None):
        """对外：现在是否处于免打扰时段（设置页的“测试提醒”要如实说）。"""
        return self._quiet(ts or time.time())

    def check(self, dev_id, pct, charging=None, ts=None, low=None, critical=None):
        """返回 'low' / 'critical' / None。充电中不提醒。

        low / critical 可以由调用方按设备传进来（耳机 30%、鼠标 20%），
        不传就用配置里的全局值——单台设置优先，其次是类型默认，最后才是全局。
        """
        if not self.conf.get("enabled", True):
            return None
        ts = ts or time.time()
        # 免打扰时段直接走人，**不能**先把状态写成“已提醒”——
        # 否则静音结束后电还低着也不会再响，等于把这条提醒吃掉了。
        if self._quiet(ts):
            return None
        if low is None:
            low = int(self.conf.get("low", 20))
        if critical is None:
            critical = int(self.conf.get("critical", 10))
        low, critical = int(low), int(critical)
        hysteresis = int(self.conf.get("hysteresis", 5))
        fired = self.state.get(dev_id)

        if charging:
            self.state[dev_id] = None
            return None

        if pct >= low + hysteresis:
            self.state[dev_id] = None
            return None

        if pct <= critical and fired != "critical":
            self.state[dev_id] = "critical"
            return "critical"

        if pct <= low and fired is None:
            self.state[dev_id] = "low"
            return "low"

        return None
