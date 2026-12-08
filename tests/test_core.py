# -*- coding: utf-8 -*-
"""核心逻辑的回归测试（不碰界面、不需要真设备）。

跑法：py -3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.core import config, registry, scanner  # noqa: E402
from app.core.alert import AlertEngine  # noqa: E402
from app.core.device import OFFLINE_FAILS, Runtime  # noqa: E402


def _ts(hour, day_offset=0):
    """造一个“今天/明天 hour 点”的时间戳，用本地时区。"""
    lt = time.localtime()
    base = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + day_offset,
                        hour, 0, 0, 0, 0, -1))
    return base


class AlertTests(unittest.TestCase):
    def test_quiet_same_day(self):
        eng = AlertEngine({"quiet_hours": [13, 15]})
        self.assertTrue(eng.in_quiet(_ts(14)))
        self.assertFalse(eng.in_quiet(_ts(12)))
        self.assertFalse(eng.in_quiet(_ts(15)))

    def test_quiet_minutes_not_only_hours(self):
        """22:30–07:00：22:15 不算、22:45 算、06:59 还算、07:00 结束。"""
        eng = AlertEngine({"quiet_hours": [22 * 60 + 30, 7 * 60],
                           "quiet_unit": "min"})
        self.assertFalse(eng.in_quiet(_ts(22)))
        self.assertTrue(eng.in_quiet(_ts(23)))
        self.assertTrue(eng.in_quiet(_ts(6)))
        self.assertFalse(eng.in_quiet(_ts(7)))
        lt = time.localtime(_ts(22))
        late = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 22, 45, 0,
                            0, 0, -1))
        early = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 22, 15, 0,
                             0, 0, -1))
        self.assertTrue(eng.in_quiet(late))
        self.assertFalse(eng.in_quiet(early))

    def test_quiet_cross_midnight(self):
        eng = AlertEngine({"quiet_hours": [22, 8]})
        self.assertTrue(eng.in_quiet(_ts(23)))
        self.assertTrue(eng.in_quiet(_ts(3)))
        self.assertFalse(eng.in_quiet(_ts(9)))

    def test_quiet_disabled_when_equal(self):
        eng = AlertEngine({"quiet_hours": [0, 0]})
        self.assertFalse(eng.in_quiet(_ts(3)))

    def test_quiet_does_not_swallow_alert(self):
        """静音期间不能把“已提醒”状态写掉，否则静音结束后再也不响。"""
        eng = AlertEngine({"low": 20, "quiet_hours": [0, 23]})
        self.assertIsNone(eng.check("d", 5, ts=_ts(3)))
        eng.conf["quiet_hours"] = [0, 0]
        self.assertEqual(eng.check("d", 5, ts=_ts(12)), "critical")

    def test_hysteresis_and_once(self):
        eng = AlertEngine({"low": 20, "critical": 10, "hysteresis": 5})
        self.assertIsNone(eng.check("d", 30))
        self.assertEqual(eng.check("d", 18), "low")
        self.assertIsNone(eng.check("d", 17))       # 已提醒过，不重复
        self.assertEqual(eng.check("d", 9), "critical")
        # 复位要回到 low + hysteresis（25%）以上，21% 还压着
        self.assertIsNone(eng.check("d", 21))
        self.assertIsNone(eng.check("d", 26))       # 这一下把状态清空
        self.assertEqual(eng.check("d", 19), "low")  # 再跌破才重新提醒

    def test_charging_never_alerts(self):
        eng = AlertEngine({"low": 20, "critical": 10})
        self.assertIsNone(eng.check("d", 3, charging=True))

    def test_disabled_engine(self):
        eng = AlertEngine({"enabled": False, "low": 20})
        self.assertIsNone(eng.check("d", 1))


class ConfigTests(unittest.TestCase):
    def test_merge_keeps_defaults(self):
        merged = config._merge(config.DEFAULTS, {"app": {"poll_interval_sec": 7}})
        self.assertEqual(merged["app"]["poll_interval_sec"], 7)
        self.assertEqual(merged["alert"]["low"], 20)      # 缺的项补默认
        self.assertNotIn("history_interval_sec", merged["app"])  # 死键已删

    def test_bad_json_backs_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("{ 这不是 json ")
            cfg = config.load(path)
            self.assertEqual(cfg["alert"]["low"], 20)
            self.assertTrue(os.path.exists(path + ".bad"))

    def test_save_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            cfg = config.load(path)
            cfg["app"]["poll_interval_sec"] = 9
            config.save(path, cfg)
            again = config.load(path)
            self.assertEqual(again["app"]["poll_interval_sec"], 9)
            self.assertEqual(again["schema"], 3)

    def test_theme_defaults_to_auto(self):
        """没配过主题时必须给 auto（跟随系统），不能默认锁死浅色。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            cfg = config.load(path)
            self.assertEqual(cfg["app"]["theme"], "auto")

    def test_theme_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.json")
            cfg = config.load(path)
            cfg["app"]["theme"] = "dark"
            config.save(path, cfg)
            self.assertEqual(config.load(path)["app"]["theme"], "dark")

    def test_migrate_quiet_hours_to_minutes(self):
        """schema 2 的 [22, 7] 必须变成 [1320, 420]，否则 22:30 永远设不了。"""
        old = {"schema": 2, "alert": {"quiet_hours": [22, 7]}}
        cfg, moved = config.migrate(old)
        self.assertTrue(moved)
        self.assertEqual(cfg["schema"], 3)
        self.assertEqual(cfg["alert"]["quiet_hours"], [1320, 420])
        self.assertEqual(cfg["alert"]["quiet_unit"], "min")

    def test_migrate_keeps_minutes_when_already_minutes(self):
        """已经是分钟的值不能被再乘 60（前端手改过的配置）。"""
        cfg, _ = config.migrate({"schema": 2,
                                 "alert": {"quiet_hours": [1350, 420]}})
        self.assertEqual(cfg["alert"]["quiet_hours"], [1350, 420])


class MatchingTests(unittest.TestCase):
    def _dev(self, path, vid=0x373B, pid=0x101B, page=0xFF04):
        return SimpleNamespace(path=path, vid=vid, pid=pid, usage_page=page)

    def test_same_model_two_devices_get_different_handles(self):
        a = self._dev(r"\\?\hid#a")
        b = self._dev(r"\\?\hid#b")
        first = registry._match_device([a, b], 0x373B, 0x101B, 0xFF04)
        second = registry._match_device([a, b], 0x373B, 0x101B, 0xFF04,
                                       {first.path})
        self.assertIs(first, a)
        self.assertIs(second, b)

    def test_exclude_returns_none_when_only_one(self):
        a = self._dev(r"\\?\hid#a")
        self.assertIsNone(
            registry._match_device([a], 0x373B, 0x101B, 0xFF04, {a.path}))

    def test_usage_page_filter(self):
        a = self._dev(r"p1", page=0x0001)
        b = self._dev(r"p2", page=0xFF04)
        self.assertIs(registry._match_device([a, b], 0x373B, 0x101B, 0xFF04), b)


class RuntimeTests(unittest.TestCase):
    def test_zero_drop_is_rejected(self):
        class Fake:
            dev = None

            def read(self):
                from app.core.device import Reading
                return Reading(0)

            def attach(self, dev):
                pass

            def close(self):
                pass

        spec = {"id": "x", "label": "X"}
        rt = Runtime(spec, Fake(), interval=5)
        rt.pct = 40
        rt.online = True
        self.assertIsNone(rt.poll(time.time(), max_backoff=600))
        self.assertEqual(rt.pct, 40)          # 不被 0% 残帧覆盖

    def test_offline_after_fails(self):
        class Dead:
            dev = None

            def read(self):
                return None

            def attach(self, dev):
                pass

            def close(self):
                pass

        rt = Runtime({"id": "x"}, Dead(), interval=5)
        rt.online = True
        now = time.time()
        for _ in range(OFFLINE_FAILS):
            rt.poll(now, max_backoff=600)
        self.assertFalse(rt.online)

    def test_backoff_capped(self):
        class Dead:
            dev = None

            def read(self):
                return None

            def attach(self, dev):
                pass

            def close(self):
                pass

        rt = Runtime({"id": "x"}, Dead(), interval=5)
        now = time.time()
        for _ in range(50):
            rt.poll(now, max_backoff=120)
        self.assertLessEqual(rt.next_due - now, 120)


class ScannerTests(unittest.TestCase):
    def test_short_truncates(self):
        self.assertEqual(scanner._short("x" * 100),
                         "x" * (scanner.MAX_FAIL_TEXT - 1) + "…")

    def test_collect_shape(self):
        cfg = {"devices": [{"id": "none", "label": "假设备", "vid": "0x0001",
                            "pid": "0x0002", "provider": "atk",
                            "usage_page": "0xFF04"}]}
        sections = scanner.collect(cfg, devices=[])
        self.assertEqual([s["title"] for s in sections],
                         ["配置里的设备", "现插着的 HID 设备", "键盘与连接方式"])
        self.assertEqual(sections[0]["rows"][0]["left"], "假设备")
        self.assertEqual(sections[0]["rows"][0]["right"], "--")


class ProbeTests(unittest.TestCase):
    """校准向导的打分：宁可不认，也别把常量当成电量。"""

    def test_percent_values_score_high(self):
        from app.core import probe
        score, guess, scale = probe._score([96, 96, 95])
        self.assertGreater(score, 0.86)
        self.assertEqual(guess, "percent")
        self.assertEqual(scale, 1.0)

    def test_empty_bytes_score_low(self):
        from app.core import probe
        score, _, _ = probe._score([0, 0, 0])
        self.assertLess(score, 0.86)

    def test_full_scale_255_maps_to_percent(self):
        from app.core import probe
        score, guess, scale = probe._score([196, 196, 196])
        self.assertEqual(guess, "raw255")
        self.assertAlmostEqual(scale, 100 / 255, places=3)
        self.assertLess(score, 0.86)

    def test_changing_value_beats_constant(self):
        from app.core import probe
        self.assertGreater(probe._score([91, 92, 92])[0],
                           probe._score([91, 91, 91])[0])

    def test_best_auto_skips_constant(self):
        """三次采样一模一样 → 不自动采纳（分不清电量慢变和固件常量）。"""
        from app.core import probe
        flat = {"report_id": 4, "offset": 7, "values": [95, 95, 95],
                "score": 0.99, "guess": "percent", "scale": 1}
        self.assertIsNone(probe.best_auto([flat]))
        live = dict(flat, values=[95, 96, 96])
        self.assertIsNotNone(probe.best_auto([live]))

    def test_best_auto_requires_percent_guess(self):
        from app.core import probe
        raw = {"report_id": 4, "offset": 7, "values": [200, 201, 200],
               "score": 0.99, "guess": "raw255", "scale": 0.392}
        self.assertIsNone(probe.best_auto([raw]))


class CustomProviderTests(unittest.TestCase):
    def test_reads_configured_byte(self):
        """registry 把整条配置注入 provider，provider 按 report_id/offset 取字节。"""
        from app.providers.custom import CustomProvider
        import app.providers.custom as custom_mod

        seen = {}

        def fake_read(path, rid, off, scale=1):
            seen.update(path=path, rid=rid, off=off, scale=scale)
            return 88

        real = custom_mod.probe.read_custom
        custom_mod.probe.read_custom = fake_read
        try:
            p = CustomProvider()
            p.spec = {"report_id": 5, "offset": 2, "scale": 0.5}
            p.attach(SimpleNamespace(path="\\\\?\\hid#x"))
            reading = p.read()
        finally:
            custom_mod.probe.read_custom = real
        self.assertEqual(reading.pct, 88)
        self.assertEqual(reading.source, "custom")
        self.assertEqual((seen["rid"], seen["off"], seen["scale"]), (5, 2, 0.5))


if __name__ == "__main__":
    unittest.main()
