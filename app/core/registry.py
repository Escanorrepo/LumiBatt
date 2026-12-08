"""设备注册：按配置把 HID 集合绑定到对应 Provider。

新增设备只需三步：
  1) 在 app/providers/ 下加一个实现 base.Provider 的文件；
  2) 在下面的 PROVIDERS 里登记名字；
  3) 在 config.json 的 devices 里加一条 vid/pid/usage_page 映射。
"""
from __future__ import annotations

from app.core import config as cfgmod
from app.core.device import Runtime
from app.providers import (aula, atk, atk_kb, custom, logitech, mchose,
                           mchose_kb, mchose_qhw_kb, passive, pmo_kb, razer,
                           system_bt)
from app.providers.base import Provider
from app.win32 import hid
from . import diag

PROVIDERS = {
    "atk": atk.AtkProvider,
    "logitech": logitech.LogitechProvider,
    "mchose": mchose.MchoseProvider,
    "mchose_keyboard": mchose_kb.MchoseKeyboardProvider,
    "mchose_qhw_keyboard": mchose_qhw_kb.MchoseQhwKeyboardProvider,
    "aula": aula.AulaKeyboardProvider,
    "atk_keyboard": atk_kb.AtkKeyboardProvider,
    "pmo_keyboard": pmo_kb.PmoKeyboardProvider,
    "razer": razer.RazerProvider,
    # 蓝牙 / BLE：没有 HID 句柄，读数来自 Windows 设备属性与 0x180F
    "system": system_bt.SystemProvider,
    # 校准出来的自定义读法：report_id / offset / scale 存在设备条目里
    "passive": passive.PassiveProvider,
    "custom": custom.CustomProvider,
}


class BrokenProvider(Provider):
    """配置写错时的占位：宁可报错，也不拿估算值冒充真实读数。"""

    name = "invalid"

    def __init__(self, bad_name=""):
        super().__init__()
        self.bad_name = bad_name

    def read(self):
        raise RuntimeError(f"未知 provider: {self.bad_name!r}")


def _match_device(devs, vid, pid, want_page, exclude=(), want_usage=-1,
                  want_in_len=-1, want_out_len=-1):
    """按 vid/pid/usage_page 找一条 HID 集合；exclude 里是已被别的设备占用的
    device path —— 两只同型号的鼠标 vid/pid/usage_page 完全一样，不去重的话
    第二条配置会绑到同一只上，读数一真一假。

    键盘接收器常常在同一 usage_page 下同时暴露 MI_03/MI_04 两个集合
    （33 字节和 65 字节），只看 page 会先绑到配置集合，首枪永远读不到。
    spec 里带 usage/input_len/output_len 时按精确值过滤。"""
    for dev in devs:
        if dev.vid != vid or dev.pid != pid:
            continue
        if want_page >= 0 and (dev.usage_page or 0) != want_page:
            continue
        if want_usage >= 0 and (dev.usage or 0) != want_usage:
            continue
        if want_in_len >= 0 and (dev.input_len or 0) != want_in_len:
            continue
        if want_out_len >= 0 and (dev.output_len or 0) != want_out_len:
            continue
        if exclude and getattr(dev, "path", None) in exclude:
            continue
        return dev
    return None


def find_device(spec, cfg=None, exclude=()):
    """单独重找一台设备的 HID 集合（热插拔恢复用）。"""
    vid = cfgmod.as_int(spec.get("vid"))
    pid = cfgmod.as_int(spec.get("pid"))
    if not vid:                      # 蓝牙虚拟设备没有 vid/pid，别枚举
        return None
    want_page = cfgmod.as_int(spec.get("usage_page"), -1)
    want_usage = cfgmod.as_int(spec.get("usage"), -1)
    want_in = cfgmod.as_int(spec.get("input_len"), -1)
    want_out = cfgmod.as_int(spec.get("output_len"), -1)
    try:
        devs = hid.enumerate_hid({(vid, pid)})
    except OSError:
        return None
    return _match_device(devs, vid, pid, want_page, exclude,
                         want_usage, want_in, want_out)


def reattach(rt, cfg=None, exclude=()):
    """给一台 runtime 重新找 HID 集合并绑定。

    开机那次 build() 时设备若在睡眠 / 还没插上，会绑到 None，此后 read()
    一律返回 None —— 面板就一直停在“未接入”，只有重启程序才好。
    插拔、唤醒、开面板时都要靠这个补绑；找不到就保持原样。
    exclude：别的设备已经占用的 path，别把两只同型号的绑成同一只。
    """
    # 蓝牙/BLE 没有 HID 集合，vid/pid 也是空的：压根不用找。
    # 不挡这一下的话，每次补绑都会白跑一次全量枚举（实测 4.5ms）。
    if rt.spec.get("bus") or not rt.spec.get("vid"):
        return False
    try:
        dev = find_device(rt.spec, cfg, exclude)
    except OSError:
        return False
    if dev is None:
        return False
    try:
        rt.provider.close()
    except Exception as exc:
        diag.note("hid.close", "关闭 HID 句柄失败", exc)
    rt.provider.attach(dev)
    return True


def build(cfg, root, log=None):
    # hidden = 用户在面板里隐藏的设备：配置和历史留着，但不建 runtime，
    # 也就是彻底不读、不占位；恢复时重新 build 一次就回来了
    specs = [d for d in cfg.get("devices", [])
             if d.get("enabled", True) and not d.get("hidden")]
    wanted = set()
    for spec in specs:
        wanted.add((cfgmod.as_int(spec.get("vid")),
                    cfgmod.as_int(spec.get("pid"))))
    if not wanted:
        devs = []
    else:
        try:
            devs = hid.enumerate_hid(wanted)
        except OSError:
            devs = []

    interval = int(cfg.get("app", {}).get("poll_interval_sec", 30))
    runtimes = []
    taken = set()            # 已被前一条配置占用的 device path
    for spec in specs:
        vid = cfgmod.as_int(spec.get("vid"))
        pid = cfgmod.as_int(spec.get("pid"))
        want_page = cfgmod.as_int(spec.get("usage_page"), -1)
        want_usage = cfgmod.as_int(spec.get("usage"), -1)
        want_in = cfgmod.as_int(spec.get("input_len"), -1)
        want_out = cfgmod.as_int(spec.get("output_len"), -1)
        match = _match_device(devs, vid, pid, want_page, taken,
                              want_usage, want_in, want_out)
        if match is not None and getattr(match, "path", None):
            taken.add(match.path)

        pname = spec.get("provider")
        cls = PROVIDERS.get(pname)
        if cls is None:
            if log:
                log(f"配置错误：设备 {spec.get('id')} 的 provider={pname!r} 不存在")
            provider = BrokenProvider(str(pname))
        else:
            provider = cls()

        if hasattr(provider, "root"):
            provider.root = root
            provider.device_id = spec.get("id", "")
            provider.drain_per_day = float(spec.get("drain_per_day", 4.0))
        # 虚拟设备（蓝牙/BLE）没有 HID 句柄，但同样需要知道自己是哪一条配置
        if hasattr(provider, "device_id"):
            provider.device_id = spec.get("id", "")
        # custom 这类"配置即协议"的 provider 需要整条配置（report_id/offset/scale）
        provider.spec = spec
        provider.attach(match)
        # 键盘接收器默认 5 分钟：协议本来就慢，频繁叫醒只会让键盘更早睡。
        # 鼠标/耳机仍用全局基础间隔，再由 Runtime 的“稳定则加倍”自适应。
        try:
            per_device = int(spec.get("poll_sec", interval))
        except (TypeError, ValueError):
            per_device = interval
        runtimes.append(Runtime(spec, provider, interval=max(2, per_device)))
    return runtimes
