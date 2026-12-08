# -*- coding: utf-8 -*-
"""充电会话 / 放电速率 / 更新包校验的回归测试。"""
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.core.history import History  # noqa: E402
from app.core import updater  # noqa: E402


class HistorySessionTests(unittest.TestCase):
    def test_sessions_and_rate(self):
        with tempfile.TemporaryDirectory() as d:
            h = History(os.path.join(d, "h.jsonl"))
            base = 1_700_000_000
            # 放电 100→92，每半小时一个点
            for i, pct in enumerate((100, 98, 96, 94, 92)):
                h.record("m", pct, base + i * 1800, "test", False)
            # 充电 92→100
            for i, pct in enumerate((92, 96, 100)):
                h.record("m", pct, base + 5 * 1800 + i * 1800, "test", True)
            # 再放电 100→96
            for i, pct in enumerate((100, 98, 96)):
                h.record("m", pct, base + 8 * 1800 + i * 1800, "test", False)
            sessions = h.sessions("m", 30, base + 12 * 1800)
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["start_pct"], 92)
            self.assertEqual(sessions[0]["end_pct"], 100)
            rate = h.drain_rate("m", 24, base + 12 * 1800)
            self.assertIsNotNone(rate)
            self.assertGreater(rate, 0)

    def test_unknown_chg_never_invents_sessions(self):
        with tempfile.TemporaryDirectory() as d:
            h = History(os.path.join(d, "h.jsonl"))
            h.record("m", 80, 1_700_000_000)
            h.record("m", 70, 1_700_003_600)
            self.assertEqual(h.sessions("m", 30, 1_700_010_000), [])
            self.assertIsNone(h.drain_rate("m", 24, 1_700_010_000))


class UpdaterTests(unittest.TestCase):
    def test_tag_tuple(self):
        self.assertEqual(updater._tag_tuple("v1.6.99"), (1, 6, 99))
        self.assertEqual(updater._tag_tuple("1.7.0"), (1, 7, 0))
        self.assertEqual(updater._tag_tuple("1.6"), (1, 6, 0))

    def test_checksum_from_digest(self):
        assets = [{"name": "LumiBatt-1.6.13-Setup.exe", "url": "x",
                   "digest": "sha256:ABC123"}]
        self.assertEqual(updater._checksum_from_assets(assets, "ignored"),
                         "abc123")

    def test_download_verifies_and_rejects(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "LumiBatt-1.6.13-Setup.exe"
            src.write_bytes(b"installer-bytes")
            sums = Path(d) / "SHA256SUMS.txt"
            digest = hashlib.sha256(src.read_bytes()).hexdigest()
            sums.write_text(f"{digest}  {src.name}\n", encoding="utf-8")
            info = {"tag": "v1.6.13", "assets": [
                {"name": src.name, "url": src.as_uri(), "size": 0,
                 "digest": ""},
                {"name": sums.name, "url": sums.as_uri(), "size": 0,
                 "digest": ""},
            ]}
            got = updater.download_release(info, str(Path(d) / "out"))
            self.assertTrue(os.path.exists(got["path"]))
            self.assertEqual(got["sha256"].lower(), digest)

            sums.write_text("0" * 64 + f"  {src.name}\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                updater.download_release(info, str(Path(d) / "out2"))


if __name__ == "__main__":
    unittest.main()
