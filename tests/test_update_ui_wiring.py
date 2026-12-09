"""更新窗口与卡片菜单的接线回归：不启动 GUI，只验证回调参数不被吞掉。"""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from app.core import updater


class _MenuSink:
    def on_menu(self, *args):
        self.args = args


class UiWiringTests(unittest.TestCase):
    def test_popup_forwards_generic_order_key(self):
        # 1.6.28 的回归根因：Tile 给菜单回调多传了 order_key/kind，
        # Popup._device_menu 仍按旧的两参数签名，点 ⋯ 会 TypeError。
        from app.qt.ui import Popup

        sink = _MenuSink()
        Popup._device_menu(sink, None, "pos", "ui_kb_3554_fa09", "kb")
        self.assertEqual(sink.args, (None, "pos", "ui_kb_3554_fa09", "kb"))


class UpdaterFlowTests(unittest.TestCase):
    def test_progress_reports_full_size(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "LumiBatt-1.6.30-Setup.exe"
            payload = b"installer-bytes" * 64
            src.write_bytes(payload)
            sums = Path(d) / "SHA256SUMS-1.6.30.txt"
            digest = hashlib.sha256(payload).hexdigest()
            sums.write_text(f"{digest}  {src.name}\n", encoding="utf-8")
            info = {"tag": "v1.6.30", "assets": [
                {"name": src.name, "url": src.as_uri(), "size": len(payload),
                 "digest": ""},
                {"name": sums.name, "url": sums.as_uri(), "size": 0,
                 "digest": ""},
            ]}
            seen = []
            got = updater.download_release(
                info, str(Path(d) / "out"),
                progress=lambda done, total: seen.append((done, total)))
            self.assertTrue(os.path.exists(got["path"]))
            self.assertEqual(seen[-1], (len(payload), len(payload)))

    def test_size_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "LumiBatt-1.6.30-Setup.exe"
            src.write_bytes(b"short")
            sums = Path(d) / "SHA256SUMS-1.6.30.txt"
            sums.write_text(
                hashlib.sha256(src.read_bytes()).hexdigest() + f"  {src.name}\n",
                encoding="utf-8")
            info = {"tag": "v1.6.30", "assets": [
                {"name": src.name, "url": src.as_uri(), "size": 999,
                 "digest": ""},
                {"name": sums.name, "url": sums.as_uri(), "size": 0,
                 "digest": ""},
            ]}
            with self.assertRaises(ValueError):
                updater.download_release(info, str(Path(d) / "out"))


if __name__ == "__main__":
    unittest.main()
