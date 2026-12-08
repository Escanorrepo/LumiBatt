# -*- coding: utf-8 -*-
"""型号表：MID → 型号名。

ATK 的固件只回 CID/MID（GetMouseCIDMID 0x10），型号名是驱动侧的对照表
（ATK HUB 网页驱动也是这么干的）。这份表放在 ``data/models.json``，
认不出来的 MID 记一笔日志，用户照着填一行就能显示，不用改代码。
"""
from __future__ import annotations

import json
import os
from . import diag

# 用户实测确认过的条目；其余留空，宁可不说，也不猜错型号
DEFAULTS = {
    "272c": "ATK X1 PRO MAX",
}

_TABLE = None
_PATH = None


def table_path(root):
    return os.path.join(root, "data", "models.json")


def load(root):
    """读表；没有就按默认写一份，方便用户自己加型号。"""
    global _TABLE, _PATH
    _PATH = table_path(root)
    _TABLE = None
    data = {}
    try:
        if os.path.exists(_PATH):
            with open(_PATH, "r", encoding="utf-8-sig") as fp:
                data = json.load(fp) or {}
    except (OSError, ValueError):
        data = {}
    table = {}
    for key, name in DEFAULTS.items():
        table[key.lower()] = name
    for key, name in (data.get("models") or {}).items():
        if isinstance(name, str) and name.strip():
            table[str(key).lower().lstrip("0x")] = name.strip()
    _TABLE = table
    if not os.path.exists(_PATH):
        try:
            os.makedirs(os.path.dirname(_PATH), exist_ok=True)
            with open(_PATH, "w", encoding="utf-8") as fp:
                json.dump({"models": DEFAULTS}, fp, ensure_ascii=False, indent=2)
        except OSError as exc:
            diag.note("models.save", "写型号表失败", exc)
    return table


def name_for(mid):
    """MID（int）→ 型号名；不知道返回空串。"""
    if mid is None:
        return ""
    key = f"{int(mid):04x}"
    if _TABLE is None:
        return DEFAULTS.get(key, "")
    return _TABLE.get(key, "")
