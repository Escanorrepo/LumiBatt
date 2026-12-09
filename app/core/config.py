"""配置读写：JSON 格式，零第三方依赖，缺项自动补默认值。"""
from __future__ import annotations

import copy
import json
import os
import shutil

from . import diag

DEFAULTS = {
    "schema": 3,               # 配置结构版本：以后字段改名靠它判断要不要迁移
    "app": {
        "poll_interval_sec": 2,
        "retry_interval_sec": 10,   # 空绑设备多久补绑一次（实测 10 秒最顺手）
        "max_backoff_sec": 600,     # 连续读失败时，退避的上限
        "autostart": True,
        "minimize_memory": True,    # 内存守门开关（60 秒一次，超阈值就压回去）
        "theme": "auto",            # auto=跟系统 / light / dark
        # 断开后“上次读数”保留多久；超时不再显示，避免旧值被当现值
        "last_keep": "24h",         # 1h / 24h / 7d / forever
        # 检测到全屏程序（游戏/视频）时暂停轮询，退出全屏自动恢复
        "pause_fullscreen": False,
        # 每个分类的主设备：{kind: 排序键}，不写卡片外观，只影响排序和默认停靠
        "primary": {},
        # 用户勾选“以后不再提示这个版本”后记住的 tag
        "update_skip_version": "",
    },
    "alert": {
        "enabled": True,
        "low": 20,
        "critical": 10,
        "hysteresis": 5,
        "sound": True,
        # 免打扰时段，单位是"当天第几分钟"：22:30 → 1350，07:00 → 420
        "quiet_hours": [0, 0],
        "quiet_unit": "min",        # 迁移标记：schema 2 及以前是小时
        "balloon": True,            # 弹提醒：现在是自绘气泡，专注助手拦不住
        "full": True,               # 充满提醒：换电池的设备不适用
        "plug": True,               # 设备接入 / 断开各报一次
        "sleep": False,             # 休眠 / 唤醒提示（默认关，无线鼠标太爱睡）
    },
    "history": {
        "max_kb": 512,
        "keep_days": 30,
        "min_delta": 1,
    },
    "devices": [
        {
            "id": "atk_mouse",
            "label": "ATK 鼠标",
            "vid": "0x373B",
            "pid": "0x101B",
            "usage_page": "0xFF04",
            "provider": "atk",
            "enabled": True,
        },
    ],
}


def _merge(base, over):
    out = copy.deepcopy(base)
    if not isinstance(over, dict):
        return out
    for key, val in over.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], val)
        else:
            out[key] = val
    return out


def migrate(cfg):
    """把老结构的配置升到当前 schema，返回 (cfg, 是否迁移过)。

    schema 2 → 3：`alert.quiet_hours` 从"小时"改成"当天第几分钟"，
    这样免打扰才能设 22:30 而不是只能整点。
    """
    try:
        ver = int(cfg.get("schema", 1))
    except (TypeError, ValueError):
        ver = 1
    if ver >= 3:
        cfg["schema"] = 3
        return cfg, False

    al = cfg.setdefault("alert", {})
    span = al.get("quiet_hours") or [0, 0]
    if isinstance(span, list) and len(span) == 2:
        try:
            start, end = int(span[0]), int(span[1])
            if start <= 23 and end <= 23:      # 旧值一定是小时
                al["quiet_hours"] = [start * 60, end * 60]
        except (TypeError, ValueError):
            al["quiet_hours"] = [0, 0]
    al["quiet_unit"] = "min"
    cfg["schema"] = 3
    diag.note("config.migrate", "配置已从 schema 2 升到 3（免打扰改分钟）",
              force=True)
    return cfg, True


def load(path):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as fp:
                raw = _merge(DEFAULTS, json.load(fp))
            # 迁移和写回都放在 with 外面：Windows 上文件还开着就 replace 不了
            cfg, moved = migrate(raw)
            if moved:                 # 迁移结果立刻落盘，别每次启动都算一遍
                try:
                    save(path, cfg)
                except OSError as exc:
                    diag.note("config.save", "迁移后写回失败", exc)
            return cfg
        except ValueError as exc:
            # 语法写错：先留一份 .bad 备份再重建默认，别让用户手改的内容凭空消失
            diag.note("config.parse", "配置文件语法错误，已重建默认值", exc)
            try:
                shutil.copy2(path, path + ".bad")
            except OSError as copy_exc:
                diag.note("config.bad", "备份坏配置失败", copy_exc)
        except OSError as exc:
            diag.note("config.read", "读配置失败，已重建默认值", exc)
    cfg = copy.deepcopy(DEFAULTS)
    try:
        save(path, cfg)
    except OSError as exc:
        diag.note("config.reset", "写回默认配置失败", exc)
    return cfg


def save(path, cfg):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(cfg, fp, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def as_int(value, default=0):
    try:
        if isinstance(value, str):
            return int(value, 0)
        return int(value)
    except (TypeError, ValueError):
        return default
