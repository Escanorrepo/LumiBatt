# -*- coding: utf-8 -*-
"""设备扫描：把「这台机器上有什么外设、能不能读到电量」整理成结构化数据。

一份数据两个去处：
  - 设置页里的「设备扫描」（app/qt/ui.py 的扫描页，后台线程调用）
  - 命令行的 tools/scan_devices.py（设备扫描.bat，打印成文字）

只做枚举和一次试读，不写配置、不改状态。
"""
from __future__ import annotations

import time

from . import config, registry
from . import catalog
from ..providers import hid_inputs
from ..win32 import hid
from . import diag
from .i18n import T, Tf

MAX_FAIL_TEXT = 46          # 一句失败原因最多这么长，面板里放不下要截


def _short(text, limit=MAX_FAIL_TEXT):
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _read_one(spec):
    """按配置读一次电量；读不到返回 (None, 原因)。"""
    cls = registry.PROVIDERS.get(spec.get("provider"))
    if cls is None:
        return None, f"未知 provider={spec.get('provider')!r}"
    dev = registry.find_device(spec)
    if dev is None:
        return None, T("未接入（系统里找不到这个 VID/PID）")
    provider = None
    try:
        provider = cls().attach(dev)
        reading = provider.read()
        if reading is None:
            time.sleep(0.3)                # 休眠的设备常常第二次才应答
            reading = provider.read()
        if reading is None:
            return None, T("在位，但这次没读到（可能在休眠）")
        return reading, ""
    except Exception as exc:               # 驱动/通道层任何异常都只报不崩
        return None, Tf("读取失败：{err}", err=type(exc).__name__)
    finally:
        if provider is not None:
            try:
                provider.close()
            except Exception as exc:
                diag.note("hid.close", "关闭 HID 句柄失败", exc)


def _vid_pid(spec):
    return config.as_int(spec.get("vid")), config.as_int(spec.get("pid"))


def _configured(cfg):
    specs = [s for s in (cfg.get("devices") or []) if isinstance(s, dict)]
    rows = []
    for spec in specs:
        vid, pid = _vid_pid(spec)
        name = spec.get("label") or spec.get("id") or "?"
        sub = f"{vid:04X}:{pid:04X} · {spec.get('provider') or '?'}"
        if spec.get("hidden"):
            sub += " · " + T("已隐藏")
        reading, why = _read_one(spec)
        if reading is None:
            rows.append({"left": name, "sub": _short(why) or T("未接入"),
                         "right": "--", "pct": None, "ok": False})
        else:
            right = f"{int(reading.pct)}%"
            if getattr(reading, "charging", False):
                right += " " + T("充")
            rows.append({"left": name, "sub": sub, "right": right,
                         "pct": int(reading.pct), "ok": True})
    if not rows:
        rows.append({"left": T("（配置里还没有设备）"),
                     "sub": T("接上鼠标会自动出现"),
                     "right": "", "pct": None, "ok": False})
    return rows


def _present(cfg, devices):
    specs = [s for s in (cfg.get("devices") or []) if isinstance(s, dict)]
    known = {_vid_pid(s) for s in specs}
    groups = {}
    for dev in devices:
        groups.setdefault((dev.vid, dev.pid, (dev.product or "").strip()),
                          []).append(dev)
    rows = []
    for (vid, pid, product) in sorted(groups):
        cols = groups[(vid, pid, product)]
        pages = sorted({f"{d.usage_page:04X}" for d in cols})
        entry = catalog.lookup(vid, pid)
        if (vid, pid) in known:
            right = T("已配置")
        elif entry is None:
            right = T("陌生")
        elif entry.grade == "D":
            right = T("无电量通道")
        elif entry.grade == "C":
            right = T("可识别（未验证）")
        elif not entry.provider:
            right = T("暂不支持")
        else:
            right = T("可识别")
        rows.append({
            "left": product or T("(无名)"),
            "sub": Tf("{vid}:{pid} · {n} 个集合 {pages}",
                      vid=f"{vid:04X}", pid=f"{pid:04X}", n=len(cols),
                      pages=" ".join("0x" + p for p in pages)),
            "right": right,
            "pct": None,
            "ok": (vid, pid) in known,
        })
    if not rows:
        rows.append({"left": T("（没枚举到 HID 设备）"), "sub": "",
                     "right": "", "pct": None, "ok": False})
    return rows


def _keyboards(cfg):
    known = {_vid_pid(s) for s in (cfg.get("devices") or [])
             if isinstance(s, dict)}
    try:
        found = hid_inputs.scan_keyboards(exclude=known)
    except Exception as exc:
        return [{"left": T("键盘枚举失败"), "sub": _short(str(exc)),
                 "right": "", "pct": None, "ok": False}]
    rows = []
    for kb in found:
        model = kb["product"] if kb["vendor"] else ""
        sub = f"{model} · {kb['vid']:04X}:{kb['pid']:04X}".strip(" ·")
        rows.append({"left": kb["vendor"] or kb["product"] or T("(无名键盘)"),
                     "sub": _short(sub), "right": kb["transport"],
                     "pct": None, "ok": True})
    if not rows:
        rows.append({"left": T("（没识别到独立键盘）"),
                     "sub": T("接收器类设备已归到上面"),
                     "right": "", "pct": None, "ok": False})
    return rows


def collect(cfg, devices=None):
    """返回 [{"title": 段名, "rows": [{left, sub, right, pct, ok}]}]。

    devices 可以传进来复用一次枚举结果；不传就自己枚举。
    整个函数可能要一两秒（逐台试读），必须在后台线程里跑。
    """
    if devices is None:
        try:
            devices = hid.enumerate_hid()
        except Exception as exc:
            devices = []
            failed = _short(Tf("枚举 HID 失败：{err}", err=type(exc).__name__))
        else:
            failed = ""
    else:
        failed = ""
    sections = [{"title": T("配置里的设备"), "rows": _configured(cfg)}]
    if failed:
        sections.append({"title": T("现插着的 HID 设备"),
                         "rows": [{"left": failed, "sub": "", "right": "",
                                   "pct": None, "ok": False}]})
    else:
        sections.append({"title": T("现插着的 HID 设备"),
                         "rows": _present(cfg, devices)})
    sections.append({"title": T("键盘与连接方式"), "rows": _keyboards(cfg)})
    return sections
