# -*- coding: utf-8 -*-
"""陌生键盘的协议指纹探测。

这里只做“已知协议、未知型号”的归一化发现，不做通用字节猜测：

  * 先确认这是一把键盘（标准键盘集合或产品名带键盘/品牌），避免把鼠标
    的厂商集合当键盘；
  * 再按 VID/PID 之外的 HID 形状（usage page、usage、输入/输出长度）挑
    候选协议；
  * 每个候选都走自己的 `Provider.read()`，只有严格校验通过（身份字段、
    序号、校验和、1..100 电量）才返回 spec；
  * 任何一个字节对不上都放弃，绝不拿扫出来的“像电量”字节建配置。

这样陌生型号只要用的是 AULA/Sonix、ATK/VGN、MCHOSE GLW/QHW 或 PMO
RDR 中的一种，就能自动接进来；不是这些协议的键盘仍然显示“可识别
未验证”，交给用户校准，不会出现假百分比。
"""
from __future__ import annotations

import re

from ..providers import atk_kb, aula, mchose_kb, mchose_qhw_kb, pmo_kb

_KEYBOARD_WORD = re.compile(r"keyboard|键盘|kbd", re.I)
_MOUSE_WORD = re.compile(r"mouse|鼠标|touchpad|touch ?pad|gamepad", re.I)
_AULA_WORD = re.compile(
    r"aula|狼蛛|sonix|狼途|瓦尔基里|ganss|f87|f108|f99|vk ?99|vk ?75|"
    r"lt ?95|lt ?75|t87|nova ?98", re.I)
_ATK_WORD = re.compile(r"atk|vgn|vxe|feker|z87|v100", re.I)
_MCHOSE_WORD = re.compile(r"mchose|迈从|g98|g87|g75|k87|k99", re.I)
_PMO_WORD = re.compile(r"pmo|wob|aurora|wave ?75|p75", re.I)


def _values(dev):
    return (int(getattr(dev, "usage_page", 0) or 0),
            int(getattr(dev, "usage", 0) or 0),
            int(getattr(dev, "input_len", 0) or 0),
            int(getattr(dev, "output_len", 0) or 0))


def _group_products(dev, all_devs):
    return " ".join(
        (getattr(x, "product", "") or "")
        for x in all_devs
        if (getattr(x, "vid", 0), getattr(x, "pid", 0))
        == (getattr(dev, "vid", 0), getattr(dev, "pid", 0))
    )


def keyboard_like(dev, all_devs):
    """同 VID/PID 里至少有一个标准键盘集合，或产品串明确是键盘/品牌键盘。"""
    for x in all_devs:
        if ((getattr(x, "vid", 0), getattr(x, "pid", 0))
                != (getattr(dev, "vid", 0), getattr(dev, "pid", 0))):
            continue
        if int(getattr(x, "usage_page", 0) or 0) == 0x01 \
                and int(getattr(x, "usage", 0) or 0) == 0x06:
            return True
    product = _group_products(dev, all_devs)
    if _MOUSE_WORD.search(product) and not _KEYBOARD_WORD.search(product):
        return False
    return bool(_KEYBOARD_WORD.search(product))


def _candidates(dev, all_devs):
    page, usage, in_len, out_len = _values(dev)
    product = _group_products(dev, all_devs)

    # QHW 的 FF80:0001 / 11+9 与 AULA 的 FF80 / 33 字节不同，先认窄的。
    if page == 0xFF80 and usage in (0, 0x0001) \
            and in_len == 11 and out_len == 9 and _MCHOSE_WORD.search(product):
        yield mchose_qhw_kb.MchoseQhwKeyboardProvider, "mchose_qhw"

    # ATK / VGN / VXE 的 FF1C 是独占集合，32/64 字节都支持。
    if page == 0xFF1C and in_len in (32, 64) and out_len in (32, 64) \
            and _ATK_WORD.search(product):
        yield atk_kb.AtkKeyboardProvider, "atk"

    # MCHOSE GLW 的 0x0001 / FF31 在 65 字节集合里。
    if page in (0x0001, 0xFF31) and in_len == 65 and out_len == 65 \
            and _MCHOSE_WORD.search(product):
        yield mchose_kb.MchoseKeyboardProvider, "mchose_glw"

    # AULA / Sonix：33 字节 AA，或 F87 Pro V2 C 的 65 字节 38 端点。
    if page in (0xFF60, 0xFF68, 0xFF80) and in_len == out_len \
            and in_len in (33, 65) and _AULA_WORD.search(product):
        yield aula.AulaKeyboardProvider, "aula"

    # PMO / WOB RDR：FF60:0061 的 33/65 字节，接收器会回 keyboardType。
    if page == 0xFF60 and usage == 0x0061 \
            and in_len in (33, 65) and out_len == in_len \
            and _PMO_WORD.search(product):
        yield pmo_kb.PmoKeyboardProvider, "pmo"


def _read(provider_cls, dev):
    provider = provider_cls()
    try:
        provider.attach(dev)
        for _ in range(2):
            reading = provider.read()
            if reading is not None:
                return reading, provider
        return None, provider
    except Exception:
        return None, provider
    finally:
        # 先不关闭；成功时调用方要读 model_name，失败时这里统一关。
        pass


def _close(provider):
    try:
        provider.close()
    except Exception:
        pass


def probe(dev, all_devs):
    """返回可写进配置的 spec；没有严格证据就返回 None。"""
    if not keyboard_like(dev, all_devs):
        return None
    for provider_cls, _tag in _candidates(dev, all_devs):
        reading, provider = _read(provider_cls, dev)
        if reading is None:
            _close(provider)
            continue
        page, usage, in_len, out_len = _values(dev)
        model = ((getattr(provider, "model_name", "") or "").strip()
                 or (getattr(dev, "product", "") or "").strip()
                 or "无线键盘")
        spec = {
            "id": (f"auto_{getattr(dev, 'vid', 0):04x}_"
                   f"{getattr(dev, 'pid', 0):04x}_{page:04x}_{usage:04x}"),
            "label": model,
            "model": model,
            "vid": f"0x{getattr(dev, 'vid', 0):04X}",
            "pid": f"0x{getattr(dev, 'pid', 0):04X}",
            "usage_page": f"0x{page:04X}",
            "usage": f"0x{usage:04X}",
            "input_len": in_len,
            "output_len": out_len,
            "provider": getattr(provider, "name", provider_cls.name),
            "kind": "keyboard",
            "icon": "keyboard",
            "enabled": True,
            "poll_sec": 300,
            "discovered": "protocol",
        }
        _close(provider)
        return spec
    return None


__all__ = ["probe", "keyboard_like", "candidates"]


def candidates(dev, all_devs):
    """给测试/诊断用：返回候选列表 [(类, 标签)]。"""
    return list(_candidates(dev, all_devs))
