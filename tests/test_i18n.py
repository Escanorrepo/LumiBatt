# -*- coding: utf-8 -*-
"""翻译表自检：T()/Tf() 用到的每一条都得有五种语言的译文。"""
import ast
import os
import sys
import unittest

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.core import i18n  # noqa: E402

FILES = [ROOT / "PeripheralBatteryQt.pyw",
         ROOT / "app" / "qt" / "ui.py",
         ROOT / "app" / "core" / "scanner.py"]


def literal_keys(path):
    with open(path, encoding="utf-8") as fp:
        tree = ast.parse(fp.read())
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = getattr(f, "id", None) or getattr(f, "attr", None)
        if name in ("T", "Tf") and node.args:
            a = node.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                found.add(a.value)
    return found


class I18nTests(unittest.TestCase):
    def test_tables_cover_same_keys(self):
        keys = set(i18n._TABLES["zh"])
        for code in ("en", "fr", "ru", "es", "ar"):
            self.assertEqual(set(i18n._TABLES[code]), keys, code)

    def test_every_call_has_translation(self):
        missing = []
        for path in FILES:
            for key in literal_keys(path):
                if key not in i18n._TABLES["en"]:
                    missing.append((os.path.basename(path), key))
        self.assertEqual(missing, [])

    def test_no_empty_translation(self):
        for code, table in i18n._TABLES.items():
            for key, val in table.items():
                self.assertTrue(val.strip(), f"{code}: {key}")

    def test_resolve(self):
        self.assertEqual(i18n.resolve("auto", "zh_CN"), "zh")
        self.assertEqual(i18n.resolve("auto", "de_DE"), "en")
        self.assertEqual(i18n.resolve("fr", "zh_CN"), "fr")


if __name__ == "__main__":
    unittest.main()
