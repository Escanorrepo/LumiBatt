# -*- coding: utf-8 -*-
"""LumiBatt · Qt 版主程序（PySide6）。

界面（托盘弹窗）全部交给 Qt：抗锯齿圆角、阴影、位移+淡入动画。
设备读取仍复用 app/core 与 app/providers，不重复实现协议。

用法：
    pythonw PeripheralBatteryQt.pyw       常驻
    python PeripheralBatteryQt.pyw --shot  只截一张弹窗图后退出
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import copy
import json
import os
import platform
import queue
import re
import sys
import threading
import time
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    # 打包后：配置、日志、图标都放在 exe 旁边（可写），
    # 不写进 Python 运行时被解包出来的临时目录
    ROOT = os.path.dirname(os.path.abspath(sys.executable))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _bootstrap_libs():
    r"""第三方库位置：项目内 libs\ 或 LUMIBATT_LIBS 指定的目录。
    都没有就让系统自己找 site-packages —— 不把某台开发机的盘符写进源码。
    打包成 exe 后依赖已经在包里，不再去翻外部目录。"""
    if getattr(sys, "frozen", False):
        return
    bases = []
    env_libs = os.environ.get("LUMIBATT_LIBS")
    if env_libs:
        bases.append(env_libs)
    bases.append(os.path.join(ROOT, "libs"))
    for base in bases:
        if not os.path.isdir(base):
            continue
        for sub in (os.path.join(base, "PySide6"), base):
            if os.path.isdir(sub) and sub not in sys.path:
                sys.path.insert(0, sub)


_bootstrap_libs()

try:
    import PySide6  # noqa: F401
except ImportError:
    try:
        ctypes.windll.user32.MessageBoxW(
            None, "找不到 PySide6。\n\n程序会在这些位置找：\n"
                  "  1. <程序目录>\\libs\\PySide6\n"
                  "  2. 环境变量 LUMIBATT_LIBS 指向的目录\n"
                  "  3. 系统 Python 的 site-packages\n\n"
                  "把 PySide6 放回上面任一位置再启动。", "LumiBatt", 0x10)
    except Exception:
        pass            # 连弹框都弹不出来，下面还有日志兜底，不必再挣扎
    with open(os.path.join(ROOT, "data", "app.log"), "a",
              encoding="utf-8") as _fp:
        _fp.write("启动失败：找不到 PySide6\n")
    sys.exit(2)

from PySide6.QtCore import (QAbstractNativeEventFilter, QLocale, QRect,  # noqa: E402
                            Qt, QTimer, QUrl)
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QIcon,  # noqa: E402
                           QPainter)
from PySide6.QtWidgets import (QApplication, QMenu, QSystemTrayIcon,  # noqa: E402
                               QWidget)

from app.core import config, registry  # noqa: E402
from app.core import autostart, catalog, diag, models, probe, protocol_probe, scanner  # noqa: E402
from app.core.alert import AlertEngine  # noqa: E402
from app.core.device import OFFLINE_FAILS  # noqa: E402
from app.core.history import History  # noqa: E402
from app.core import updater  # noqa: E402
from app.core import i18n  # noqa: E402
from app.core.i18n import T, Tf, device_label  # noqa: E402
from app.providers import hid_inputs, system_bt, airpods  # noqa: E402
from app.win32 import hid, fullscreen  # noqa: E402
from app.qt import ui as ui_mod  # noqa: E402
from app.qt.ui import INK2, Popup, level_color  # noqa: E402

CONFIG_PATH = os.path.join(ROOT, "config.json")
ICON_DIR = os.path.join(ROOT, "icons")
DATA_DIR = os.path.join(ROOT, "data")
LOG_PATH = os.path.join(DATA_DIR, "app.log")
APP_VERSION = "1.6.31"         # 主.次.修订，像微信 8.0.1 那样不补零；99 之后进 1.7.0
# 设置里「主题」那一行显示的文案，键是 config 里 app.theme 的取值
THEME_LABEL = {"auto": "跟随系统", "light": "浅色", "dark": "深色"}

# 面板打开/收起两档轮询：打开时用户要“现在”，200ms 一次（实际受单次 HID
# 读取耗时限制）；收起后 5 秒一次，少唤醒键盘/鼠标。
PANEL_POLL_MS = 200
BACKGROUND_POLL_SEC = 5

# HID 插拔指纹的比对节奏（毫秒）。枚举一次 5~7ms，收起时没必要 1.5 秒一次。
WATCH_SLOW = 30000          # 事件通知兜底：插拔由 WM_DEVICECHANGE 即时叫醒
WATCH_FALLBACK = 5000       # 设备通知注册失败时退回轮询
WATCH_FAST = 1500           # 面板打开：事件之外再快一点


# 认识的厂商：VID → 用哪个 provider、认哪个 usage_page。
# 只放“已经有读取实现”的厂商：宁可这台设备不出现，也别加一条读不出数的假记录。
def _build_vendor_hints():
    """VID → 默认 provider / usage_page。

    真正的判定在 app/core/catalog.py（精确到 PID、带验证等级和接收器门禁）；
    这里只是给「老配置里只有 vid:pid 字符串」的恢复入口一个兜底映射。
    """
    out = {}
    for entry in catalog.all_entries():
        if not entry.provider or entry.vid in out:
            continue
        out[entry.vid] = {
            "provider": entry.provider,
            "usage_page": (f"0x{entry.usage_page:04X}"
                           if entry.usage_page >= 0 else "-1"),
            "kind": entry.kind,
            "label": entry.brand,
        }
    return out


VENDOR_HINTS = _build_vendor_hints()


def log(msg):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        # 超过 512KB 就滚一份：这程序常驻数月，日志不能无限长
        try:
            if os.path.getsize(LOG_PATH) > 512 * 1024:
                os.replace(LOG_PATH, LOG_PATH + ".1")
        except OSError:
            pass            # 故意静默：日志轮转失败时不能再往日志里写，会自锁
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except OSError:
        pass                # 故意静默：磁盘满/没权限，再报也无处可报


# 各模块里"忽略异常"的地方统一走 diag，落到同一个 app.log
diag.set_sink(log)


def install_hooks():
    """pythonw 没有控制台，异常默认被静默吞掉 —— 全部记进 app.log。"""

    def hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log("未捕获异常：\n" + "".join(
            traceback.format_exception(exc_type, exc, tb)).rstrip())

    sys.excepthook = hook

    def thread_hook(args):
        if args.exc_type is SystemExit:
            return
        log(f"线程 {args.thread.name if args.thread else '?'} 异常：\n"
            + "".join(traceback.format_exception(
                args.exc_type, args.exc_value, args.exc_traceback)).rstrip())

    threading.excepthook = thread_hook


def single_instance():
    """命名互斥量：只允许一个常驻实例，免得两个托盘抢 HID 句柄。

    进程退出（含崩溃）时系统自动释放，不会留下“幽灵锁”。
    """
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wt.HANDLE
    handle = kernel32.CreateMutexW(None, False, "Local\\LumiBatt.Tray")
    if not handle:
        return True                  # 建不出来就放行，别把程序锁死
    ERROR_ALREADY_EXISTS = 183
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return False
    globals()["_MUTEX"] = handle      # 句柄活到进程结束，别被回收
    return True


_ACT_NAME = "Local\\LumiBatt.Activate"


def _create_activation_event():
    """命名事件：第二个实例 SetEvent 一下，常驻实例就知道“又有人点了 exe”。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateEventW.restype = wt.HANDLE
    k32.CreateEventW.argtypes = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    handle = k32.CreateEventW(None, False, False, _ACT_NAME)
    if handle:
        globals()["_ACT_EVENT"] = handle
    return handle


def _signal_running():
    """已经有实例在跑：敲一下命名事件，让它弹一句“已启动”。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenEventW.restype = wt.HANDLE
    k32.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
    k32.SetEvent.argtypes = [wt.HANDLE]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    EVENT_MODIFY_STATE = 0x0002
    handle = k32.OpenEventW(EVENT_MODIFY_STATE, False, _ACT_NAME)
    if not handle:
        return False
    try:
        return bool(k32.SetEvent(handle))
    finally:
        k32.CloseHandle(handle)


def _wait_event(handle):
    """非阻塞看事件有没有被敲；自动复位，读到即清零。"""
    if not handle:
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    return k32.WaitForSingleObject(handle, 0) == 0


def dark_taskbar():
    try:
        import winreg
        key = (r"Software\Microsoft\Windows\CurrentVersion\Themes"
               r"\Personalize")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def _fmt_hours(hours):
    """还能用多久：按当前语言说人话，别显示 12.7 小时这种精度。"""
    if not hours:
        return ""
    if hours < 1:
        return Tf("约 {n} 分钟", n=max(10, int(hours * 60 // 10 * 10)))
    if hours < 24:
        return Tf("约 {n} 小时", n=int(round(hours)))
    return Tf("约 {n} 天", n=int(round(hours / 24)))


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


def last_input_tick():
    """系统「最后一次键鼠输入」的滴答数（毫秒）。取不到返回 0。

    判断「用户刚动了鼠标」最便宜的办法：一次 user32 调用、不到 1 微秒，
    不装钩子、不开设备句柄。无线鼠标睡下去时 Windows 收不到任何输入，
    一动就会更新 —— 正好拿来当唤醒信号（Solaar、各类托盘工具判空闲也这么干）。
    """
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    try:
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return int(info.dwTime)
    except Exception:
        pass
    return 0


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _DEV_BROADCAST_DEVICEINTERFACE(ctypes.Structure):
    _fields_ = [("dbcc_size", wt.DWORD),
                ("dbcc_devicetype", wt.DWORD),
                ("dbcc_reserved", wt.DWORD),
                ("dbcc_classguid", _GUID),
                ("dbcc_name", ctypes.c_wchar * 1)]


# GUID_DEVINTERFACE_HID {4D1E55B2-F16F-11CF-88CB-001111000030}
_HID_GUID = _GUID(0x4D1E55B2, 0xF16F, 0x11CF,
                  (ctypes.c_ubyte * 8)(0x88, 0xCB, 0x00, 0x11,
                                       0x11, 0x00, 0x00, 0x30))
DBT_DEVTYP_DEVICEINTERFACE = 0x00000005
DEVICE_NOTIFY_WINDOW_HANDLE = 0x00000000


def register_hid_notifications(hwnd):
    """让 Windows 把 HID 接口到达/移除直接投到这个窗口。

    这是 Linux udev 在 Windows 上的对应物：RegisterDeviceNotification 对
    指定 HWND 定向投递 WM_DEVICECHANGE，不依赖“广播给所有顶层窗口”。
    以前没有可见窗口时一条都收不到，只能每 5 秒枚举一遍全部 HID。
    """
    try:
        flt = _DEV_BROADCAST_DEVICEINTERFACE()
        flt.dbcc_size = ctypes.sizeof(flt)
        flt.dbcc_devicetype = DBT_DEVTYP_DEVICEINTERFACE
        flt.dbcc_classguid = _HID_GUID
        user32 = ctypes.windll.user32
        user32.RegisterDeviceNotificationW.restype = ctypes.c_void_p
        user32.RegisterDeviceNotificationW.argtypes = [
            wt.HWND, ctypes.c_void_p, wt.DWORD]
        handle = user32.RegisterDeviceNotificationW(
            wt.HWND(hwnd), ctypes.byref(flt), DEVICE_NOTIFY_WINDOW_HANDLE)
        return int(handle) if handle else 0
    except Exception:
        return 0


class DeviceWatcher(QAbstractNativeEventFilter):
    """插拔、切有线/2.4G/蓝牙的自动刷新。常开，不给开关。

    一次插拔 Windows 会连发两三次 DBT_DEVNODES_CHANGED，用 300ms 单次定时器
    去抖，把一串收敛成一次重扫（重扫 = 枚举 21 个 HID 节点，约 10ms）。
    """

    WM_DEVICECHANGE = 0x0219
    DBT_DEVNODES_CHANGED = 0x0007      # 设备树变了（插拔、切模式）
    DBT_DEVICEARRIVAL = 0x8000         # 接口来了
    DBT_DEVICEREMOVECOMPLETE = 0x8004  # 接口走了
    WM_POWERBROADCAST = 0x0218
    PBT_APMRESUMESUSPEND = 0x0007      # 睡眠唤醒
    PBT_APMRESUMEAUTOMATIC = 0x0012    # 自动唤醒（不动电源键也会来）
    _WAKE = (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC)

    def __init__(self, on_change):
        super().__init__()
        self._on_change = on_change
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fire)

    def _fire(self):
        try:
            self._on_change()
        except Exception as exc:          # 回调里出错不能把主循环带崩
            log(f"设备变化处理失败: {exc}")

    def nativeEventFilter(self, evtype, message):
        if evtype in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = wt.MSG.from_address(int(message))
            except (TypeError, ValueError):
                return False, 0
            if (msg.message == self.WM_DEVICECHANGE
                    and int(msg.wParam) in (self.DBT_DEVNODES_CHANGED,
                                            self.DBT_DEVICEARRIVAL,
                                            self.DBT_DEVICEREMOVECOMPLETE)):
                self._timer.start(300)
            elif (msg.message == self.WM_POWERBROADCAST
                    and int(msg.wParam) in self._WAKE):
                self._timer.start(120)   # 唤醒后别等下一次轮询，立刻重读
        return False, 0


def _as_int(value):
    """配置里的 vid/pid 写成 0x373B 这种十六进制串，统一成 int。"""
    try:
        return int(str(value), 0)
    except (TypeError, ValueError):
        return 0


def _kind_of(product):
    """从产品名猜设备类别，猜不出就按鼠标。"""
    text = (product or "").lower()
    if any(x in text for x in ("headset", "headphone", "earbud", "耳机", "耳麦")):
        return "hs"
    if any(x in text for x in ("keyboard", "键盘", "keychron", "deck")):
        return "kb"
    return "mouse"


# 接收器/中转盒的产品名，不是键盘自己的名字
_RECEIVER_NAME = re.compile(
    r"receiver|dongle|2\.?4g|wireless receiver|usb receiver", re.I)


def _distinguish(rows):
    """名字和型号都撞的设备（两只一模一样的鼠标）才编号：“罗技鼠标-1”。
    名字相同但型号不同的不动——卡片副标题本来就写着型号，名字里再加一遍是重复。"""
    tally = {}
    for r in rows:
        key = (r[0], (r[1] or "").strip())
        tally[key] = tally.get(key, 0) + 1
    dup = {key for key, n in tally.items() if n > 1}
    if not dup:
        return rows
    idx = {}
    out = []
    for r in rows:
        key = (r[0], (r[1] or "").strip())
        if key in dup:
            idx[key] = idx.get(key, 0) + 1
            r = (f"{r[0]}-{idx[key]}",) + tuple(r[1:])
        out.append(r)
    return out


def _row_order_key(row):
    """卡片排序用的键：真实设备用 dev_id，通用 HID 卡用 UI 排序键。"""
    return (row[15] if len(row) > 15 else None) or row[9]


def _norm_name(text):
    """设备名归一化：忽略大小写、空格和连字符，只用来认“是不是同一台”。"""
    return re.sub(r"[\s\-_·（）()]+", "", str(text or "").lower())


def _physical_link(rt):
    """同一只鼠标的有线/接收器连接变体共用的小组键。

    旧配置没有写 link，就按 VID/PID 回查型号目录。找不到组键就返回空，
    不影响任何单设备行为。
    """
    link = rt.spec.get("link")
    if link:
        return str(link)
    vid = _as_int(rt.spec.get("vid"))
    pid = _as_int(rt.spec.get("pid"))
    entry = catalog.lookup(vid, pid) if vid and pid else None
    if entry is None:
        return ""
    return str((entry.fields or {}).get("link") or "")


def _is_shadowed(pct, online, vid, label, live_keys, link="", live_links=()):
    """这条是不是“同一台设备换连接方式”留下的旧条目。

    只有“自己没读数、又不在线，且同厂商同名字有另一条活着”才算。
    两条都活着就都显示——宁可多一张卡，也不把两台真设备合并成一台。

    对 ATK X1 PRO MAX 这类明确登记了 link 的型号，还要处理“旧连接方式
    已经读到过电量、断开后仍留着上次读数”的情况：只要同组的另一条在线，
    旧卡也应该隐藏，否则有线/2.4G 一换就会出现一张灰的“已断开”卡。
    """
    if online:
        return False
    if link and link in live_links:
        return True
    return (pct is None
            and (vid, _norm_name(label)) in live_keys)


def _pair_key(text):
    """配对键：支持 “0x373B:0x101B” 字符串或 {vid, pid} 字典两种写法。"""
    if isinstance(text, dict):
        return _as_int(text.get("vid")), _as_int(text.get("pid"))
    try:
        vid, pid = str(text).split(":")
        return int(vid, 0), int(pid, 0)
    except (ValueError, TypeError):
        return 0, 0


class ReadWorker(threading.Thread):
    """把 HID 读取从 UI 线程挪走。

    一台 MCHOSE 首读 270ms、ATK 一次往返 15ms；串行放在主线程里，
    翻页、动画、拖拽都会一顿一顿。这里一个常驻线程按队列读，
    谁在跑就标 busy，定时器不会把同一台重复排队；结果回主线程落地。
    """

    def __init__(self, out):
        super().__init__(name="LumiBatt.Reader", daemon=True)
        self._q = queue.Queue()
        self._out = out
        self._stopped = threading.Event()

    def submit(self, rt):
        self._q.put(rt)

    def stop(self):
        self._stopped.set()
        self._q.put(None)

    def run(self):
        while not self._stopped.is_set():
            rt = self._q.get()
            if rt is None:
                break
            started = time.monotonic()
            try:
                with rt.lock:               # 和补绑/关句柄互斥
                    reading = rt.provider.read()
                error = ""
            except Exception as exc:
                reading = None
                error = f"{type(exc).__name__}: {exc}"
            elapsed = (time.monotonic() - started) * 1000.0
            self._out.put((rt, reading, error, elapsed))


class App:
    # 按设备类型给的默认低电阈值：耳机最该早喊（摘下才充），手柄夹中间，
    # 键盘最耐放（几个月一换），门槛压到 15%。
    # 设置页的“低电提醒阈值”仍是未列类型（如键盘）的兜底值。
    KIND_LOW = {"hs": 30, "mouse": 20, "pad": 25, "kb": 15}

    def __init__(self, qapp):
        self.qapp = qapp
        self.cfg = config.load(CONFIG_PATH)
        self._discovering = False       # 后台试读在跑
        self._found = queue.Queue()     # 后台试读的结果，回主线程落地
        self._scanning = False          # 设置页的「设备扫描」在跑
        self._scan_q = queue.Queue()    # 扫描结果（结构化），回主线程回填面板
        appc = self.cfg.get("app", {})
        # 语言在建任何控件之前定下来：所有标签、设置行、托盘菜单都按它取词
        cli_lang = ""
        if "--lang" in sys.argv:
            i = sys.argv.index("--lang")
            if i + 1 < len(sys.argv):
                cli_lang = sys.argv[i + 1]
        self.lang_pref = (cli_lang if cli_lang in i18n.LANGS
                          and cli_lang != "auto"
                          else str(appc.get("lang", "auto")))
        self.lang = i18n.resolve(self.lang_pref, QLocale.system().name())
        i18n.set_lang(self.lang)
        # 退避参数走配置：改 config.json 里的值就能调，不用改代码
        self._retry_sec = max(3, min(120, int(appc.get("retry_interval_sec", 10))))
        self._max_backoff = max(60, min(3600, int(appc.get("max_backoff_sec", 600))))
        self.scan_timer = QTimer()      # 150ms 看一眼结果到没到，不阻塞界面
        self.scan_timer.setInterval(150)
        self.scan_timer.timeout.connect(self.drain_scan)
        self._calib_q = queue.Queue()   # 校准试读结果
        self.calib_timer = QTimer()
        self.calib_timer.setInterval(150)
        self.calib_timer.timeout.connect(self.drain_calib)
        models.load(ROOT)               # 型号表：MID → 型号名
        # Windows 自己知道的蓝牙电量（配对设备/耳机）：毫秒级属性查询，不建立连接
        system_bt.scan()
        self.runtimes = registry.build(self.cfg, ROOT, log=log)
        # 陌生设备不在启动时同步试读：一台要 100~300ms，插着两三台就把
        # 托盘图标拖到一秒后才出来。丢后台，结果由 check_presence 收进配置。
        self.discover_async()
        if self.discover_system():      # 蓝牙/手柄：Windows 已经报过电量的
            self.runtimes = registry.build(self.cfg, ROOT, log=log)
        system_bt.kick_pending(log=log)
        for rt in self.runtimes:        # 开机时睡着的先记一笔，之后靠补绑自己恢复
            if getattr(rt.provider, "dev", None) is None and rt.spec.get("provider"):
                log(f"{rt.label} 启动时没找到，等它出现再绑定")
        hist_cfg = self.cfg.get("history", {})
        self.hist = History(os.path.join(DATA_DIR, "history.jsonl"),
                            max_kb=int(hist_cfg.get("max_kb", 256)),
                            keep_days=int(hist_cfg.get("keep_days", 30)),
                            min_delta=int(hist_cfg.get("min_delta", 1)))
        self.alert = AlertEngine(self.cfg.get("alert", {}))
        self.theme = self.want_theme()
        ui_mod.set_theme(self.theme == "dark")   # 建面板前先定配色
        self._icons = {}
        self._focus_id = None       # 面板正停着的那台：托盘图标优先显示它
        # 连续读失败几次才算“拔了”。一次读不到就判离线，面板会忽有忽无
        self._miss = {d.get("id"): 3 for d in self.cfg.get("devices", [])}
        self._bubble = None        # 正挂着的提醒气泡（同一时间只留一个）
        self._seen_online = {}     # 上次看到的在线状态，用来报接入/断开

        self.tray = QSystemTrayIcon(self._icon(None), qapp)
        self.tray.setToolTip("LumiBatt")
        self.tray.activated.connect(self.on_tray)
        self.build_menu()
        self.tray.show()

        # 重复点 exe：第二个实例会被互斥量挡住，但会敲一下命名事件，
        # 这里收到就弹“已启动”，不再给人“点了没反应、像没启动”的错觉
        self._act = _create_activation_event()
        if self._act:
            self.act_timer = QTimer()
            self.act_timer.timeout.connect(self.check_activation)
            self.act_timer.start(400)

        self._settings_page = None      # None＝设置首页（四个入口），否则是子页名
        self._new_version = None        # 查到的新版本号，供以后菜单提示用
        self._release = None            # 最近一次 release 信息（含 assets）
        self._update_dialog = None

        self.popup = Popup(self.pages, self.settings_items, self.setting_click,
                           self.on_pick,
                           self.cfg.get("app", {}).get("last_pick", [0, 0, 0, 0]),
                           on_menu=self.on_device_menu,
                           on_context=self.on_device_context,
                           on_rename=self.rename_commit)
        if self.cfg.get("app", {}).get("auto_update", True):
            # 每次启动只查一次；不周期轮询，避免后台一直发请求打扰。
            QTimer.singleShot(8000, self.check_update)

        self.popup.on_open = self._on_panel_open   # 点开就实时：先刷主设备，再按设定间隔读
        self.popup.on_settings_back = self.settings_back
        self.popup.on_history = self.load_history
        self.popup.on_history_range = self.load_history
        self.popup.on_hide = self.leave_fast      # 收起就省电：30 秒一次
        self.popup.on_scan = self.start_scan      # 设置页点「设备扫描」
        self.popup.on_calib = self.commit_calib   # 校准向导里选中某个字节
        self.popup.on_visible = self.on_card_visible  # 面板停哪台，图标跟哪台
        self.popup.set_pods_cb(self._pods_for)   # 耳机卡：左右耳/盒三维电量

        # AirPods 的左右耳和盒子电量只在它自己的 BLE 广播里（厂商 0x004C、
        # 类型 0x07），Windows 属性只给一个总数。常驻一个被动扫描，
        # 收到就更新；bleak 缺失或适配器不支持时静默降级，不影响其它设备。
        try:
            airpods.start(log)
        except Exception as exc:
            log(f"AirPods 广播监听没起来: {exc}")

        # 设备树一变（插拔、切三模模式）就重扫，常开
        self.watcher = DeviceWatcher(self.on_device_change)
        qapp.installNativeEventFilter(self.watcher)

        # 单开一个 1×1 的隐藏顶层窗口，专门接收 HID 接口事件。
        # 托盘自己的隐藏窗口不保证在消息链上；没有自己的 HWND 时，
        # WM_DEVICECHANGE 这种“广播”一条都收不到（SDL 的老问题）。
        self._msgwin = QWidget()
        self._msgwin.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self._msgwin.resize(1, 1)
        self._hwnd = int(self._msgwin.winId())
        self._devnotify = register_hid_notifications(self._hwnd)
        self.watch_ms = WATCH_SLOW if self._devnotify else WATCH_FALLBACK
        if self._devnotify:
            log("设备通知：已注册 HID 接口事件，插拔即时刷新")
        else:
            log("设备通知注册失败，退回 5 秒轮询")

        # 系统换深浅色：Qt 6.5 起有官方信号 colorSchemeChanged，
        # 不用再靠“下次打开面板时比一次注册表”那种土办法
        try:
            hints = qapp.styleHints()
            if hasattr(hints, "colorSchemeChanged"):
                hints.colorSchemeChanged.connect(self.on_scheme_changed)
                log("系统主题信号：已接 colorSchemeChanged")
        except Exception as exc:
            log(f"系统主题信号接不上（降级为打开面板时比对）: {exc}")

        # 配置里记着开自启，但注册表里没有（换电脑/换解释器）就补一条
        if self.cfg.get("app", {}).get("autostart", True):
            autostart.ensure(True)

        # 读 HID 全部交给一个常驻工作线程，主线程只收结果。
        # 结果队列 50ms 收一次：一次读数 15~300ms，界面一帧都不等它。
        self._reads = queue.Queue()
        self.reader = ReadWorker(self._reads)
        self.reader.start()
        self.read_timer = QTimer()
        self.read_timer.setInterval(50)
        self.read_timer.timeout.connect(self.drain_reads)
        # 有读任务才启动：空闲时一次都不醒，别为了收结果常驻 20Hz 定时器
        self._wake_pending = set()
        self._read_ms_max = 0.0

        self.poll = QTimer()
        self.poll.timeout.connect(self.tick)
        self._fast = False
        self._last_retry = 0.0
        self.apply_poll()

        # 睡着的那几台靠「用户一动鼠标」叫醒：500ms 看一眼系统输入滴答，
        # 变了就立刻补读。定时轮询只管兜底，不再决定体感延迟。
        self._last_input = last_input_tick()
        self._wake_at = 0.0
        self.wake_timer = QTimer()
        self.wake_timer.timeout.connect(self.check_user_input)
        self.wake_timer.start(500)

        # Windows 设备属性里的蓝牙电量：30 秒扫一次。只查属性，不建立连接，
        # 代价是毫秒级，睡着的那台也不会被叫醒。
        self.sys_timer = QTimer()
        self.sys_timer.timeout.connect(self.on_sys_scan)
        self.sys_timer.start(30_000)

        # 有了上面的定向通知，这个指纹轮询只当兜底：30 秒一次（约 2900 次/天），
        # 防“驱动没发通知”“睡眠唤醒漏事件”这种边角；注册失败才退回 5 秒。
        self._presence = self.presence_key()
        self.watch = QTimer()
        self.watch.timeout.connect(self.check_presence)
        self.watch.start(self.watch_ms)
        self.guard = QTimer()                 # 内存守门：超过阈值就把工作集压回去
        self.guard.timeout.connect(self.trim_memory)
        if self.cfg.get("app", {}).get("minimize_memory", True):
            self.guard.start(60_000)
        else:
            log("内存守门：配置里关掉了，不启动")
        self.tick()

    # ---------------------------------------------------------- 数据
    def pages(self):
        """按页签分组：每一类下面的所有设备，就是一串可以左右翻的卡。
        型号优先用配置里手填的 model，没有就按设备回的 MID 查表。
        键盘这类没电量通道的，只给“连接方式”，pct 留空。

        读出过电量、但现在不在的设备留一张灰卡，标“已断开 · 上次读数”：
        鼠标一睡就整条接口消失，卡片直接抹掉的话，用户就只想看个电量也看不到了。
        从没读到过的设备仍然不占位，拔掉的配置和历史都留着，插回来原样出现。
        """
        slots = [("鼠标", "mouse"), ("键盘", "kb"),
                 ("耳机", "hs"), ("手柄", "pad")]
        known = {(_as_int(d.get("vid")), _as_int(d.get("pid")))
                 for d in self.cfg.get("devices", [])}
        keyboards = hid_inputs.scan_keyboards(exclude=known)
        present = None
        if self._presence:
            present = set(self._presence)
        # 同一台设备换了连接方式（有线 ↔ 接收器）会留下两条配置：
        # 这里按「同厂商 + 同名字」认出“活着的那条”，旧条目就不再画卡。
        # 只做显示合并，读数和历史都不动：卡片上的数字永远来自有读数的那条。
        live_keys = set()
        live_links = set()
        for rt in self.runtimes:
            if rt.pct is not None or rt.online:
                live_keys.add((_as_int(rt.spec.get("vid")),
                               _norm_name(rt.label)))
            if rt.online:
                link = _physical_link(rt)
                if link:
                    live_links.add(link)
        now = time.time()
        out = []
        for name, kind in slots:
            group = []
            for rt in self.runtimes:
                k = (getattr(rt, "kind", None) or rt.spec.get("kind")
                     or rt.spec.get("icon", "mouse"))
                if k != kind:
                    continue
                pair = (_as_int(rt.spec.get("vid")), _as_int(rt.spec.get("pid")))
                if _is_shadowed(rt.pct, rt.online, pair[0], rt.label, live_keys,
                                link=_physical_link(rt),
                                live_links=live_links):
                    continue        # 换连接方式留下的旧条目，不画第二张卡
                # 断开后保留最后一次读数：内存里有就用内存的，
                # 重启后内存是空的，就翻历史里最后一条（不写 config，省盘）
                last = self._fresh_last(rt.id, now) if rt.pct is None else None
                if rt.spec.get("bus"):
                    # 蓝牙/BLE 设备不在 HID 指纹里：读到过就留一张卡，
                    # 断开时灰掉并标“已断开 · 上次读数”，不拿旧数字冒充实时
                    if rt.pct is None and not rt.online and last is None:
                        continue
                elif present is not None:
                    if pair not in present and rt.pct is None and last is None:
                        continue     # 从没读到过、现在又不在：不占位
                elif not (rt.online or rt.pct is not None or last is not None
                          or self._miss.get(rt.id, 3) < 3):
                    continue         # 还没拿到过指纹时，退回“连续读不到”的判断
                model = (rt.spec.get("model")
                         or getattr(rt.provider, "model_name", "")
                         or models.name_for(
                             getattr(rt.provider, "model_id", None)))
                # 休眠：手里有“沿用上次”的读数，或读不到但 HID 节点还在
                holding = bool(getattr(rt, "slept", False))
                pair_here = (pair in present) if present is not None else True
                # 充电 = 插着线，不可能同时休眠；但“充电中”只信最近的读数。
                # 设备睡着十分钟还挂着充电中，会把“休眠中”一直压掉。
                # 已经离线时更不能挂“充电中”：卡片要明确是“已断开”。
                charging = bool(rt.online) and getattr(
                    rt, "charging_live", bool(rt.charging))
                sleeping = kind == "mouse" and (not charging) and (
                    holding or (not rt.online and pair_here
                               and not rt.spec.get("bus")))
                # 键盘/耳机/手柄没有“休眠”这个概念：设备在位但读不到，
                # 只显示“未响应”，不把鼠标的休眠状态套到它们身上。
                unresponsive = (kind != "mouse" and not rt.online
                                and pair_here and not rt.spec.get("bus"))
                ref = getattr(rt, "live_ts", 0.0) if holding else rt.ts
                # 充电瞬间的假满电不发布：卡片改成“充电中 · 电量待稳定”，
                # 不把旧值或 100% 冒充当前电量。旧值只作为“上次可信”备注。
                trusted = getattr(rt, "level_trusted", True)
                pct = rt.pct if trusted else None
                last_pct = rt.pct if (not trusted and rt.pct is not None) else None
                # 已经断开时，旧 pct 就是“上次可信读数”，按灰色旧值显示；
                # 它还连着但充电读数不可信，才改用 -- + 上次可信备注。
                if not trusted and not rt.online and rt.pct is not None:
                    pct = rt.pct
                    last_pct = None
                    ref = getattr(rt, "live_ts", 0.0) or rt.ts
                if pct is None and last is not None:
                    pct, ref = last            # 沿用最后一次读数，卡片灰着显示
                age = int(now - ref) if ref else 0
                est = ""
                if pct is not None and rt.online and not charging \
                        and not sleeping:
                    hours = self.hist.estimate_hours(rt.id, pct)
                    est = _fmt_hours(hours)
                group.append((rt.label, model, pct, bool(rt.online),
                              charging, kind,
                              getattr(rt, "transport", None), age, est,
                              rt.id, False, sleeping,
                              bool(getattr(rt, "full", False)), last_pct,
                              unresponsive, rt.id))
            if kind == "kb":
                for kb in keyboards:
                    product = kb["product"] or ""
                    # 接收器的产品名（"2.4G Wireless Receiver"）不是键盘的名字，
                    # 拿它当型号只会让人困惑：这类就显示“无线键盘”
                    generic = bool(_RECEIVER_NAME.search(product))
                    vendor = kb["vendor"] or product
                    model = product if kb["vendor"] else ""
                    if generic:
                        vendor, model = "无线键盘", ""
                    # 通用 HID 卡没有配置 id；给一个只用于排序的稳定键，
                    # 这样有线和无线键盘都能进“调整顺序”，但不参与轮询。
                    kb_key = "ui_kb_%04X_%04X_%s_%s" % (
                        _as_int(kb.get("vid")), _as_int(kb.get("pid")),
                        _norm_name(kb.get("transport")),
                        _norm_name(product)[:16])
                    group.append((vendor, model, None, True, False, kind,
                                  kb["transport"], 0, "", None, False, False,
                                  None, None, False, kb_key))
            if kind == "hs":
                # 连着、但不报电量的蓝牙音响/耳机：和键盘一样只给"怎么连的"。
                # 断开就不在 scan() 的结果里，卡片跟着消失，不占位。
                seen_hs = {row[0] for row in group}
                for au in system_bt.scan():
                    if au.get("pct") is not None or not au.get("connected"):
                        continue
                    if au.get("kind") != "hs" or au.get("name") in seen_hs:
                        continue
                    seen_hs.add(au.get("name"))
                    group.append((au.get("name") or "蓝牙音频", "", None, True,
                                  False, kind, "蓝牙", 0, "", None, False, False,
                                  None, None, False,
                                  "ui_hs_" + _norm_name(au.get("name"))[:24]))
            order = ((self.cfg.get("app") or {}).get("order") or {}).get(kind)
            primary = ((self.cfg.get("app") or {}).get("primary") or {}).get(kind)
            if order or primary:
                rank = {d: i for i, d in enumerate(order or [])}
                group.sort(key=lambda r: (
                    0 if _row_order_key(r) == primary else 1,
                    rank.get(_row_order_key(r), len(rank))))
            out.append(_distinguish(group))
        return out

    def on_pick(self, tab_idx):
        """弹窗翻到哪一只就记下来，下次打开还停在那一只。"""
        app = self.cfg.setdefault("app", {})
        if app.get("last_pick") == list(tab_idx):
            return
        app["last_pick"] = list(tab_idx)
        try:
            config.save(CONFIG_PATH, self.cfg)
        except OSError as exc:
            log(f"写配置失败: {exc}")

    # ------------------------------------------------------ 设备管理
    def _save_cfg(self):
        try:
            config.save(CONFIG_PATH, self.cfg)
            return True
        except OSError as exc:
            log(f"写配置失败: {exc}")
            return False

    def _rebuild(self):
        """改完设备表就重建 runtime：被隐藏的设备从此不再被轮询。"""
        # 旧 runtime 的常驻 HID 通道要主动关：Provider 现在会缓存句柄，
        # 光靠 GC 等着析构的话，每改一次设备表就漏一个句柄。
        for old_rt in self.runtimes:
            try:
                with old_rt.lock:
                    old_rt.provider.close()
            except Exception as exc:
                diag.note("hid.close", "重建时关闭句柄失败", exc)
        self.runtimes = registry.build(self.cfg, ROOT, log=log)
        self._miss = {r.id: 3 for r in self.runtimes}
        self._presence = self.presence_key()
        self.tick(force=True)
        self.popup.refresh()
        self.refresh_tray_tip()

    def _fit_tip(self, lines, limit=100):
        """Windows 的托盘提示只有 128 个宽字符，超过就被系统生硬截断。
        自己先按字数收口，末尾写清还有几台没列出来。"""
        out, used = [], 0
        for i, line in enumerate(lines):
            if out and used + len(line) + 1 > limit:
                out.append(Tf("…还有 {n} 台", n=len(lines) - i))
                break
            out.append(line)
            used += len(line) + 1
        return "\n".join(out)

    def refresh_tray_tip(self):
        live = [r for r in self.runtimes if r.online]
        if not live:
            last = None
            for r in self.runtimes:
                if r.pct is not None and (last is None or r.ts > last.ts):
                    last = r
            if last is not None:
                self.tray.setToolTip(Tf(
                    "LumiBatt · {name} {pct}%（上次读数）",
                    name=device_label(last.label), pct=last.pct))
            else:
                self.tray.setToolTip(T("LumiBatt · 没有接入的设备"))
            return
        lines = []
        for r in live:
            line = (f"{device_label(r.label)}  {r.pct}%"
                    if r.pct is not None else
                    f"{device_label(r.label)}  {T('已连接')}")
            lines.append(line)
        self.tray.setToolTip(self._fit_tip(lines))

    def hidden_specs(self):
        return [d for d in self.cfg.get("devices", []) if d.get("hidden")]

    def on_device_menu(self, dev_id, global_pos, order_key=None, kind_hint=None):
        """卡片上的 ⋯ / 右键：隐藏（保留配置和历史）或彻底移除。

        有线键盘这类通用 HID 卡没有真实设备 id，只有排序键：给它一个
        精简菜单，只提供“调整顺序”，不伪造重命名/移除/低电提醒。
        """
        spec = next((d for d in self.cfg.get("devices", [])
                     if d.get("id") == dev_id), None)
        if spec is None:
            if not order_key:
                return
            kind = kind_hint or "kb"
            tab = {"mouse": 0, "kb": 1, "hs": 2, "pad": 3}.get(kind)
            primary = ((self.cfg.get("app") or {}).get("primary") or {}).get(kind)
            menu = QMenu(self.popup)
            act_primary = menu.addAction(
                T("取消主设备") if primary == order_key else T("设为主设备"))
            act_order = menu.addAction(T("调整顺序…"))
            try:
                peer = len([r for r in self.pages()[tab]
                            if _row_order_key(r)]) if tab is not None else 0
            except Exception:
                peer = 0
            act_order.setEnabled(peer >= 2)
            pick = menu.exec(global_pos)
            if pick is act_primary:
                self.set_primary(kind, order_key)
            elif pick is act_order:
                self.open_sort(kind)
            return
        kind = spec.get("kind") or "mouse"
        menu = QMenu(self.popup)
        act_rename = menu.addAction(T("重命名"))
        primary = ((self.cfg.get("app") or {}).get("primary") or {}).get(kind)
        act_primary = menu.addAction(
            T("取消主设备") if primary == dev_id else T("设为主设备"))
        act_hist = menu.addAction(T("电量历史…"))
        menu.addSeparator()
        base = self.KIND_LOW.get(kind, int(self.cfg.get("alert", {}).get("low", 20)))
        cur = spec.get("alert_low")
        sub_low = menu.addMenu(T("低电提醒"))
        act_auto = sub_low.addAction(Tf("跟随默认（{pct}%）", pct=base))
        act_auto.setCheckable(True)
        act_auto.setChecked(cur is None)
        act_off = sub_low.addAction(T("这台不提醒"))
        act_off.setCheckable(True)
        act_off.setChecked(cur == 0)
        sub_low.addSeparator()
        picks = {}
        for value in (5, 10, 15, 20, 25, 30, 35, 40):
            act = sub_low.addAction(f"{value}%")
            act.setCheckable(True)
            act.setChecked(cur == value)
            picks[act] = value
        menu.addSeparator()
        try:
            tab = {"mouse": 0, "kb": 1, "hs": 2, "pad": 3}.get(kind)
            peer = len([r for r in self.pages()[tab]
                        if _row_order_key(r)]) if tab is not None else 0
        except Exception:
            peer = 0
        act_order = menu.addAction(T("调整顺序…"))
        act_order.setEnabled(peer >= 2)
        menu.addSeparator()
        act_hide = menu.addAction(T("隐藏这台设备"))
        act_hide.setToolTip(T("不再显示、不再读，接回来也不出现"))
        menu.addSeparator()
        act_del = menu.addAction(T("彻底移除（含电量历史）"))
        pick = menu.exec(global_pos)
        if pick is act_rename:
            self.popup.begin_rename(dev_id)
            return
        if pick is act_primary:
            self.set_primary(kind, dev_id)
            return
        if pick is act_hist:
            name = spec.get("label") or dev_id
            self.popup.open_history(device_label(name), dev_id, 1)
            return
        if pick is act_order:
            self.open_sort(kind)
            return
        if pick is act_auto:
            spec.pop("alert_low", None)
            if self._save_cfg():
                log(f"{spec.get('label') or dev_id} 低电提醒 → 跟随默认 {base}%")
                self.popup.refresh()
            return
        if pick is act_off:
            spec["alert_low"] = 0
            if self._save_cfg():
                log(f"{spec.get('label') or dev_id} 低电提醒 → 关闭")
                self.popup.refresh()
            return
        if pick in picks:
            spec["alert_low"] = picks[pick]
            if self._save_cfg():
                log(f"{spec.get('label') or dev_id} 低电提醒 → {picks[pick]}%")
                self.popup.refresh()
            return
        if pick is act_hide:
            spec["hidden"] = True
            log(f"隐藏设备 {spec.get('label') or dev_id}")
            if self._save_cfg():
                self._rebuild()
        elif pick is act_del:
            self.cfg["devices"] = [d for d in self.cfg.get("devices", [])
                                   if d.get("id") != dev_id]
            # 记进忽略名单：否则下次插上又被 discover 自动加回来，等于没删掉。
            # 存整条 spec，将来取消忽略还能拿回原来的 id / 名字 / 型号。
            kept = {k: v for k, v in spec.items() if k != "hidden"}
            ignored = self.cfg.setdefault("ignored", [])
            # 蓝牙设备没有 vid/pid，按 MAC 判重；否则 (0,0) 会撞上所有虚拟设备
            if spec.get("mac"):
                dup = any(isinstance(x, dict) and x.get("mac") == spec["mac"]
                          for x in ignored)
            else:
                dup = any(_pair_key(x) == _pair_key(spec) for x in ignored)
            if not dup:
                ignored.append(kept)
            self.hist.drop(dev_id)
            log(f"移除设备 {spec.get('label') or dev_id}：配置进忽略名单，历史已删")
            if self._save_cfg():
                self._rebuild()

    def on_device_context(self, global_pos):
        """卡片区右键：把隐藏过的、彻底移除过的设备捞回来。"""
        hidden = self.hidden_specs()
        ignored = list(self.cfg.get("ignored", []))
        menu = QMenu(self.popup)
        act_refresh = menu.addAction(T("立即刷新"))
        if hidden:
            menu.addSeparator()
            sub = menu.addMenu(Tf("恢复已隐藏的设备（{n}）", n=len(hidden)))
            for spec in hidden:
                act = sub.addAction(spec.get("label") or spec.get("id"))
                act.setData(spec.get("id"))
        if ignored:
            menu.addSeparator()
            sub2 = menu.addMenu(Tf("已删除的设备（{n}）", n=len(ignored)))
            for item in ignored:
                name = (item.get("label") if isinstance(item, dict)
                        else str(item)) or f"0x{_pair_key(item)[0]:04X}"
                act = sub2.addAction(name + "   " + T("放回列表"))
                if isinstance(item, dict) and item.get("id"):
                    act.setData("restoreid:" + item["id"])
                else:
                    act.setData("restore:{:04X}:{:04X}".format(
                        *_pair_key(item)))
        pick = menu.exec(global_pos)
        if pick is None:
            return
        if pick is act_refresh:
            hid_inputs.invalidate()
            self.tick(force=True)
            self.popup.refresh()
            return
        data = pick.data()
        if not data:
            return
        if data.startswith("restoreid:"):
            rid = data[len("restoreid:"):]
            ignored = self.cfg.get("ignored", [])
            idx = next((i for i, x in enumerate(ignored)
                        if isinstance(x, dict) and x.get("id") == rid), None)
            if idx is None:
                return
            spec = dict(ignored.pop(idx))
            spec.pop("hidden", None)
            devices = self.cfg.setdefault("devices", [])
            if any(d.get("id") == spec.get("id") for d in devices):
                spec["id"] = str(spec.get("id")) + "_2"
            devices.append(spec)
            log(f"放回设备 {spec.get('label') or spec.get('id')}")
            if self._save_cfg():
                self._rebuild()
            return
        if data.startswith("restore:"):
            try:
                _, vid_hex, pid_hex = data.split(":")
                want = (int(vid_hex, 16), int(pid_hex, 16))
            except ValueError:
                return
            ignored = self.cfg.get("ignored", [])
            idx = next((i for i, x in enumerate(ignored)
                        if _pair_key(x) == want), None)
            if idx is None:
                return
            item = ignored.pop(idx)
            if isinstance(item, dict):
                spec = dict(item)
            else:                            # 老配置里只有 "vid:pid" 字符串
                vid, pid = _pair_key(item)
                hint = VENDOR_HINTS.get(vid, {})
                spec = {"id": f"auto_{vid:04x}_{pid:04x}",
                        "label": hint.get("label", "未知设备"),
                        "vid": f"0x{vid:04X}", "pid": f"0x{pid:04X}",
                        "usage_page": hint.get("usage_page", "0xFF00"),
                        "provider": hint.get("provider", ""),
                        "kind": hint.get("kind", "mouse"), "enabled": True}
            if any(d.get("id") == spec.get("id") for d in self.cfg.get("devices", [])):
                spec["id"] = spec["id"] + "_2"
                if any(d.get("id") == spec.get("id") for d in self.cfg.get("devices", [])):
                    return                # 这台本来就在列表里，只把忽略记录去掉就行
            self.cfg.setdefault("devices", []).append(spec)
            log(f"放回设备 {spec.get('label') or spec.get('id')}")
            if self._save_cfg():
                self._rebuild()
            return
        spec = next((d for d in self.cfg.get("devices", [])
                     if d.get("id") == data), None)
        if spec is not None:
            spec.pop("hidden", None)
            log(f"恢复设备 {spec.get('label') or data}")
            if self._save_cfg():
                self._rebuild()

    def settings_items(self):
        """设置条目：首页四个入口，点进去看各页；值每次现算，改完立刻反映。"""
        app = self.cfg.get("app", {})
        al = self.cfg.get("alert", {})
        armed = time.time() - getattr(self, "_reset_armed", 0.0) < 4

        pages = {
            "常规": [
                {"key": "poll", "kind": "step", "label": "实时刷新",
                 "sub": "点数字直接改，收起后 30 秒一次",
                 "value": self.interval(), "unit": "秒",
                 "step": 1, "min": 1, "max": 60},
                {"key": "theme", "kind": "choice", "label": "主题",
                 "sub": "跟随系统时跟着 Windows 的浅色/深色走",
                 "value": THEME_LABEL.get(str(app.get("theme", "auto")).lower(),
                                          "跟随系统")},
                {"key": "lang", "kind": "choice", "label": "界面语言",
                 "sub": "跟随系统语言；改完立即生效",
                 "value": self.lang_value()},
                {"key": "autostart", "kind": "switch", "label": "开机自启动",
                 "sub": "登录 Windows 后自动运行", "on": autostart.enabled()},
                {"key": "last_keep", "kind": "choice", "label": "旧读数保留",
                 "sub": "断开超过这个时间就不再显示上次电量",
                 "value": self.last_keep_label()},
                {"key": "pause_fullscreen", "kind": "switch",
                 "label": "全屏游戏时暂停读取",
                 "sub": "检测到全屏程序就暂停轮询，退出全屏自动恢复",
                 "on": bool(app.get("pause_fullscreen", False))},
                {"key": "refresh", "kind": "action", "label": "立即刷新电量",
                 "sub": "不等退避，马上把每台设备读一遍"},
            ],
            "提醒": [
                {"key": "alert_on", "kind": "switch", "label": "低电提醒",
                 "sub": "全关掉就只记日志，不弹任何东西",
                 "on": bool(al.get("enabled", True))},
                {"key": "full", "kind": "switch", "label": "充满提醒",
                 "sub": "充到 100% 提醒一次，拔线后重新计",
                 "on": bool(al.get("full", True))},
                {"key": "plug", "kind": "switch", "label": "接入/断开通知",
                 "sub": "设备接上或拔掉时各提一句",
                 "on": bool(al.get("plug", True))},
                {"key": "sleep", "kind": "switch", "label": "休眠 / 唤醒提示",
                 "sub": "睡着、醒来各提一句；默认关，免得无线鼠标反复吵",
                 "on": bool(al.get("sleep", False))},
                {"key": "low", "kind": "step", "label": "低电提醒阈值",
                 "sub": "全局默认，单台可在 ⋯ 里改",
                 "value": int(al.get("low", 20)),
                 "unit": "%", "step": 5, "min": 5, "max": 50},
                {"key": "critical", "kind": "step", "label": "严重低电阈值",
                 "sub": "跌到这里按“该充电了”算", "value": int(al.get("critical", 10)),
                 "unit": "%", "step": 5, "min": 5, "max": 45},
                {"key": "balloon", "kind": "switch", "label": "低电弹气泡",
                 "sub": "右下角自己弹，专注助手拦不住",
                 "on": bool(al.get("balloon", True))},
                {"key": "sound", "kind": "switch", "label": "提醒响一声",
                 "sub": "系统提示音，不播音乐", "on": bool(al.get("sound", True))},
                {"key": "quiet_start", "kind": "step", "label": "免打扰开始",
                 "sub": "这段时间只记日志、不弹提醒",
                 "value": int((al.get("quiet_hours") or [0, 0])[0]), "unit": "",
                 "step": 30, "min": 0, "max": 1410, "fmt": "clock"},
                {"key": "quiet_end", "kind": "step", "label": "免打扰结束",
                 "sub": "起止相同＝不启用；可跨午夜",
                 "value": int((al.get("quiet_hours") or [0, 0])[1]), "unit": "",
                 "step": 30, "min": 0, "max": 1410, "fmt": "clock"},
                {"key": "test_alert", "kind": "action", "label": "试一下提醒",
                 "sub": "立刻弹一条示例，验证气泡通不通"},
            ],
            "设备": [
                {"key": "devices", "kind": "action", "label": "已认设备",
                 "sub": "查看、移除已经认下来的外设"},
                {"key": "scan", "kind": "action", "label": "设备扫描",
                 "sub": "枚举外设并试读一次电量"},
                {"key": "calib", "kind": "action", "label": "校准新设备",
                 "sub": "认不出的外设：你报一下现在多少电，我来对"},
                {"key": "cataloginfo", "kind": "info", "label": "型号目录",
                 "sub": Tf("已收录 {n} 个型号；{a} 个本机实测，其余未验证",
                           n=len(catalog.all_entries()),
                           a=sum(1 for e in catalog.all_entries()
                                 if e.grade == "A")),
                 "value": ""},
            ],
            "关于": [
                {"key": "update", "kind": "action", "label": "检查更新",
                 "sub": Tf("当前 v{v}；有新版本会弹更新窗口",
                           v=APP_VERSION)},
                {"key": "auto_update", "kind": "switch", "label": "自动检查更新",
                 "sub": "每次启动 8 秒后查一次，不周期轮询",
                 "on": bool(app.get("auto_update", True))},
                {"key": "reload", "kind": "action", "label": "重新加载配置",
                 "sub": "重读 config.json 与设备列表"},
                {"key": "logs", "kind": "action", "label": "打开日志",
                 "sub": "data\\app.log，排查用"},
                {"key": "diagcopy", "kind": "action", "label": "复制诊断信息",
                 "sub": "版本、设备读数、最近 20 行日志，一次拷走"},
                {"key": "configdir", "kind": "action", "label": "打开配置文件夹",
                 "sub": "config.json 就在这儿，可以手改"},
                {"key": "reset", "kind": "action", "label": "恢复默认设置",
                 "sub": ("再点一次确认（4 秒内）" if armed
                         else "设备绑定保留，其余回到出厂值")},
                {"key": "version", "kind": "info", "label": "LumiBatt",
                 "sub": "外设电量 · 托盘小工具", "value": f"v{APP_VERSION}"},
            ],
        }

        # 查到新版后，“关于”页才出现下载/发布页入口；不把没源的动作摆在首页
        about = pages["关于"]
        rel = self._release or {}
        if self._new_version:
            extra = []
            if any(a.get("name", "").lower().endswith(".exe")
                   and "setup" in a.get("name", "").lower()
                   for a in rel.get("assets") or []):
                extra.append({"key": "download_update", "kind": "action",
                              "label": "立即更新",
                              "sub": "下载校验后静默安装并自动重启"})
            if rel.get("url"):
                extra.append({"key": "update_page", "kind": "action",
                              "label": "打开发布页",
                              "sub": "查看更新说明和所有版本"})
            about[1:1] = extra

        if self._settings_page is None:
            return [
                {"key": "page:常规", "kind": "action", "label": "常规",
                 "sub": "刷新间隔、主题、开机自启动"},
                {"key": "page:提醒", "kind": "action", "label": "提醒",
                 "sub": "低电阈值、充满、接入断开、免打扰"},
                {"key": "page:设备", "kind": "action", "label": "设备",
                 "sub": "已认设备、设备扫描、校准新设备"},
                {"key": "page:关于", "kind": "action", "label": "关于",
                 "sub": "日志、诊断、配置、恢复默认、版本号"},
            ]
        return list(pages.get(self._settings_page, []))

    def lang_value(self):
        """设置行右边显示的语言：auto 时把实际生效的那门语言写出来。"""
        pref = str(self.cfg.get("app", {}).get("lang", "auto"))
        native = i18n.NATIVE.get(self.lang, self.lang)
        if pref == "auto":
            return f"{T('自动')} · {native}"
        return i18n.NATIVE.get(pref, pref)

    def apply_language(self, pref):
        """切语言：不重启，设置页与托盘菜单当场换词。"""
        appc = self.cfg.setdefault("app", {})
        appc["lang"] = pref
        self.lang_pref = pref
        self.lang = i18n.resolve(pref, QLocale.system().name())
        i18n.set_lang(self.lang)
        self.popup.apply_language()
        if self._settings_page:
            self.popup.set_settings_page(self._settings_page)
        else:
            self.popup.refresh()
        self.build_menu()
        try:
            config.save(CONFIG_PATH, self.cfg)
        except OSError as exc:
            log(f"写配置失败: {exc}")

    def interval(self):
        sec = int(self.cfg.get("app", {}).get("poll_interval_sec", 2))
        return max(1, min(60, sec))

    LAST_KEEP = (("1h", 3600, "1 小时"), ("24h", 86400, "24 小时"),
                 ("7d", 604800, "7 天"), ("forever", 0, "永久"))

    def last_keep_sec(self):
        """旧读数允许保留的秒数；0 表示不限期。"""
        val = str(self.cfg.get("app", {}).get("last_keep", "24h"))
        for key, sec, _ in self.LAST_KEEP:
            if key == val:
                return sec
        return 86400

    def last_keep_label(self):
        val = str(self.cfg.get("app", {}).get("last_keep", "24h"))
        for key, _, label in self.LAST_KEEP:
            if key == val:
                return T(label)
        return T("24 小时")

    def _fresh_last(self, dev_id, now=None):
        """历史里的上次读数，超过保留期限就当作没有——旧值绝不冒充当前值。"""
        last = self.hist.last(dev_id)
        if last is None:
            return None
        keep = self.last_keep_sec()
        if keep and (now or time.time()) - last[1] > keep:
            return None
        return last

    def _pause_for_fullscreen(self):
        """全屏时暂停轮询；面板开着时不暂停，用户就是要看最新值。"""
        if not self.cfg.get("app", {}).get("pause_fullscreen", False):
            return False
        if self.popup.isVisible():
            return False
        return fullscreen.is_fullscreen(os.getpid())

    def set_interval(self, sec):
        """实时刷新：改主定时器，同时把各 runtime 的预算一起调，别让退避拖后腿。"""
        sec = max(1, min(60, int(sec)))
        app = self.cfg.setdefault("app", {})
        app["poll_interval_sec"] = sec
        for rt in self.runtimes:
            if hasattr(rt, "interval"):
                if hasattr(rt, "base_interval"):
                    rt.base_interval = sec
                rt.interval = sec
                if hasattr(rt, "stable_reads"):
                    rt.stable_reads = 0
        self.apply_poll()
        return sec

    def apply_poll(self):
        """面板打开 200ms 一档（毫秒级体感）；收起后至少 5 秒一次。"""
        if self._fast:
            self.poll.start(PANEL_POLL_MS)
        else:
            sec = max(BACKGROUND_POLL_SEC, self.interval())
            self.poll.start(sec * 1000)

    def settings_back(self):
        """设置子页的返回键：在子页里退回首页；已在首页返回 False，交给弹窗自己关。"""
        if not self._settings_page:
            return False
        self._settings_page = None
        self.popup.set_settings_page(None)
        return True

    def load_history(self, dev_id, days):
        """历史页要数据：只读文件里的点，多久之前由页签决定。"""
        if not dev_id:
            self.popup.set_history([], days)
            return
        since = time.time() - int(days) * 86400
        pts = self.hist.points(dev_id, since)
        # 速率只看最近 24 小时，窗口太长会把几个月的平均值混进来
        rate = self.hist.drain_rate(dev_id, 24)
        sessions = self.hist.sessions(dev_id, days)
        self.popup.set_history(pts, days, rate=rate, sessions=sessions)

    def _on_panel_open(self):
        """面板打开时先刷一轮，再把每页的默认卡切到该分类的主设备。"""
        self.enter_fast()
        primary = (self.cfg.get("app") or {}).get("primary") or {}
        if not primary:
            return
        try:
            pages = self.pages()
        except Exception:
            return
        for tab, kind in enumerate(("mouse", "kb", "hs", "pad")):
            key = primary.get(kind)
            if not key or tab >= len(pages):
                continue
            for i, row in enumerate(pages[tab]):
                if _row_order_key(row) == key:
                    self.popup.tab_idx[tab] = i
                    break

    def enter_fast(self):
        self._fast = True
        self._settings_page = None        # 每次弹出都从设置首页进，不停在上次的子页
        self.popup.settings_title.setText(T("设置"))
        self.apply_poll()
        self.watch.start(WATCH_FAST)      # 面板开着：事件之外再快一点
        hid_inputs.invalidate()   # 打开面板必定重扫：刚切完有线/2.4G 也是新的
        system_bt.scan()          # 蓝牙属性顺手刷一遍（毫秒级）
        for rt in self.runtimes:  # 面板一开就当作“要看最新的”，别管退避
            rt.next_due = 0.0
        self._last_retry = 0.0    # 顺手给读不到的补绑一次
        self.tick(force=True)
        self.check_presence()

    def leave_fast(self):
        self._fast = False
        self.apply_poll()
        self.watch.start(self.watch_ms)   # 收起后只留兜底节奏

    # ------------------------------------------------------ 唤醒
    def _napping(self):
        """绑着集合、但当前没实时值的设备：睡着了，或刚判离线。"""
        out = []
        for rt in self.runtimes:
            if getattr(rt.provider, "dev", None) is None:
                continue
            if rt.online and not getattr(rt, "slept", False):
                continue
            out.append(rt)
        return out

    def _unbound(self):
        """配置里有、但现在连 HID 集合都没绑上的设备（开机时就在睡的那种）。"""
        out = []
        for rt in self.runtimes:
            if rt.spec.get("bus") or not rt.spec.get("vid"):
                continue
            if getattr(rt.provider, "dev", None) is None:
                out.append(rt)
        return out

    def _wake_all(self):
        """动一次鼠标：先把没绑上的集合补绑，再立刻读一遍。"""
        if self._pause_for_fullscreen():
            return
        for rt in self._unbound():
            rt.fails = OFFLINE_FAILS - 1
            rt.next_due = 0.0
            with rt.lock:
                if registry.reattach(rt, self.cfg, self._used_paths(rt)):
                    log(f"重新绑定 {rt.label}（动鼠标触发）")
        self.wake_read()

    def check_user_input(self):
        """用户一动键鼠，就把睡着的设备立刻读一遍。

        鼠标自己睡下去时，Windows 侧没有插拔事件、HID 指纹也不变，
        光靠定时轮询最长要等 10 分钟才恢复 —— 用户看到的就是「没电量」。
        而「动一下鼠标」本身就是最好的唤醒信号：GetLastInputInfo 一涨就补读。
        """
        tick = last_input_tick()
        if not tick or tick == self._last_input:
            return
        self._last_input = tick
        napping = self._napping()
        unbound = self._unbound()
        if not napping and not unbound:
            return                        # 都在线，不用理
        now = time.time()
        if now - self._wake_at < 1.5:
            return                        # 连续划鼠标时别每 0.5 秒开一次句柄
        self._wake_at = now
        # 先让设备把第一帧发完；开机时就在睡的设备还得先补绑集合
        QTimer.singleShot(200, self._wake_all)

    def wake_read(self):
        napping = self._napping()
        if not napping:
            return
        for rt in napping:
            rt.next_due = 0.0             # 不等退避，立刻读
            self._wake_pending.add(rt.id)
        self.tick()                       # 结果回来后由 drain_reads 统一记日志

    def _backoff(self, rt):
        """还在 HID 枚举里、只是读不到（鼠标睡了）：最多等 60 秒。

        真拔掉的设备（指纹里没有）才放到 600 秒，别白开句柄。
        """
        if self._presence and rt.spec.get("vid"):
            pair = (_as_int(rt.spec.get("vid")), _as_int(rt.spec.get("pid")))
            if pair in self._presence:
                return min(self._max_backoff, 60)
        return self._max_backoff

    def setting_click(self, key, delta=0):
        app = self.cfg.setdefault("app", {})
        al = self.cfg.setdefault("alert", {})
        if isinstance(key, str) and key.startswith("page:"):
            # 设置首页点进某一页：只换数据源，行由 load_settings 重建
            self._settings_page = key[5:]
            self.popup.set_settings_page(key[5:])
            return
        if key == "poll":
            self.set_interval(self.interval() + delta)
        elif key == "alert_on":
            al["enabled"] = bool(delta)
        elif key == "low":
            cur = int(al.get("low", 20))
            al["low"] = max(5, min(50, cur + delta))
            # 严重阈值不能高过普通阈值，否则那条判定永远轮不到
            before = int(al.get("critical", 10))
            al["critical"] = min(before, al["low"])
            if al["critical"] != before:
                log(f"严重阈值 {before}% 跟着低电阈值降到 {al['critical']}%")
        elif key == "critical":
            cur = int(al.get("critical", 10))
            raw = cur + delta
            al["critical"] = max(5, min(int(al.get("low", 20)), raw))
            if al["critical"] != raw:
                log(f"严重阈值 {raw}% 被夹到 {al['critical']}%（5–低电阈值）")
        elif key == "balloon":
            al["balloon"] = bool(delta)
        elif key == "full":
            al["full"] = bool(delta)
        elif key == "plug":
            al["plug"] = bool(delta)
        elif key == "sleep":
            al["sleep"] = bool(delta)
        elif key == "sound":
            al["sound"] = bool(delta)
        elif key in ("quiet_start", "quiet_end"):
            cur = list(al.get("quiet_hours") or [0, 0])
            idx = 0 if key == "quiet_start" else 1
            cur[idx] = max(0, min(1439, int(cur[idx]) + delta))
            al["quiet_hours"] = cur
            al["quiet_unit"] = "min"
            self.alert.conf = al          # 引擎吃的是同一个 dict 引用
        elif key == "theme":
            # 跟随系统 → 浅色 → 深色 → 跟随系统，点一下走一格（左右键反着走）
            order = ["auto", "light", "dark"]
            cur = str(app.get("theme", "auto")).lower()
            if cur not in order:
                cur = "auto"
            app["theme"] = order[(order.index(cur) + (1 if delta >= 0 else -1))
                                 % len(order)]
            self.apply_theme(force=True)
            log(f"主题 → {app['theme']}")
        elif key == "lang":
            order = ["auto", "zh", "en", "fr", "ru", "es", "ar"]
            cur = str(app.get("lang", "auto"))
            if cur not in order:
                cur = "auto"
            app["lang"] = order[(order.index(cur) + (1 if delta >= 0 else -1))
                                % len(order)]
            self.apply_language(app["lang"])
            return
        elif key == "autostart":
            want = bool(delta)
            ok = autostart.set_enabled(want)
            if ok:
                app["autostart"] = want
                log(f"开机自启 → {'开' if want else '关'}")
            else:
                # 写不进去就别装成设上了：开关会跟着真实注册表状态回弹
                log(f"开机自启 → {'开' if want else '关'} 失败")
                try:
                    self.tray.showMessage(
                        "开机自启没设上",
                        "写注册表被拒，可能被组策略或安全软件拦了。已保持原状态。",
                        QSystemTrayIcon.MessageIcon.Warning, 6000)
                except Exception as exc:
                    diag.note("tray.msg", "托盘气泡弹不出来", exc)
                self.popup.refresh()      # 立刻回弹到真实状态
                return
        elif key == "last_keep":
            order = [k for k, _, _ in self.LAST_KEEP]
            cur = str(app.get("last_keep", "24h"))
            if cur not in order:
                cur = "24h"
            nxt = order[(order.index(cur) + (1 if delta >= 0 else -1))
                        % len(order)]
            app["last_keep"] = nxt
            log(f"旧读数保留 → {nxt}")
        elif key == "pause_fullscreen":
            app["pause_fullscreen"] = bool(delta)
            log(f"全屏暂停读取 → {'开' if delta else '关'}")
        elif key == "refresh":
            # 托盘右键菜单同款：跳过一次遍退避，立刻重读并刷面板
            self.tick(force=True)
            log("手动刷新：已强制读一遍")
        elif key == "test_alert":
            self.test_alert()
            return
        elif key == "configdir":
            self.open_config_dir()
            return
        elif key == "reset":
            if time.time() - getattr(self, "_reset_armed", 0.0) < 4:
                self._reset_armed = 0.0
                self.reset_config()
            else:
                self._reset_armed = time.time()
            self.popup.refresh()
            return
        elif key == "devices":
            self.open_device_list()
            return
        elif key == "scan":
            self.popup.open_scan()
            return
        elif key == "calib":
            self.start_calib()
            return
        elif key == "update":
            self.check_update(manual=True)
            return
        elif key == "download_update":
            self.show_update_dialog(self._release or {}, manual=True)
            return
        elif key == "update_page":
            self.open_update_page()
            return
        elif key == "auto_update":
            app["auto_update"] = bool(delta)
            if delta:
                QTimer.singleShot(8000, self.check_update)
        elif key == "reload":
            self.reload()
            return
        elif key == "logs":
            self.open_logs()
            return
        elif key == "diagcopy":
            self.copy_diag()
            return
        try:
            config.save(CONFIG_PATH, self.cfg)
        except OSError as exc:
            log(f"写配置失败: {exc}")
        self.popup.refresh()

    def check_update(self, manual=False):
        """查 GitHub 最新 release：有新版弹更新窗口，可一键下载安装。"""
        if not manual and not self.cfg.get("app", {}).get("auto_update", True):
            return
        info = updater.release_info(APP_VERSION)
        self._release = info
        tag = info.get("tag")
        if info.get("newer"):
            skip = str(self.cfg.get("app", {}).get("update_skip_version") or "")
            if not manual and tag == skip:
                log(f"跳过已忽略的更新版本 {tag}")
                return
            self._new_version = tag
            log(f"发现新版本 {tag}（{info.get('url') or '无发布页'}）")
            self.show_update_dialog(info)
            if self._settings_page:
                self.popup.set_settings_page(self._settings_page)
            return
        if tag is None:
            if manual:
                self.notify(T("检查更新"),
                            T("暂时查不到：GitHub 仓库还没发布，或网络不通。这不影响电量读取。"),
                            "info", force=True)
            return
        self._new_version = None
        if manual:
            self.notify(T("检查更新"),
                        Tf("已是最新版本 v{v}", v=APP_VERSION), "ok",
                        force=True)
        if self._settings_page:
            self.popup.set_settings_page(self._settings_page)

    def show_update_dialog(self, info, manual=False):
        """打开自动更新窗口；下载、校验、静默安装都在窗口里完成。"""
        if not info.get("newer"):
            self.notify(T("暂时不能更新"), T("先检查更新，确认有新版再说。"),
                        "info", force=True)
            return
        if self._update_dialog is not None and self._update_dialog.isVisible():
            return
        dlg = ui_mod.UpdateDialog(
            self.popup, info, APP_VERSION, os.path.join(DATA_DIR, "updates"),
            on_skip=self.remember_update_skip)
        self._update_dialog = dlg
        try:
            dlg.exec()
        finally:
            self._update_dialog = None

    def remember_update_skip(self, tag):
        self.cfg.setdefault("app", {})["update_skip_version"] = str(tag or "")
        try:
            config.save(CONFIG_PATH, self.cfg)
        except OSError as exc:
            log(f"写更新忽略版本失败: {exc}")
            return
        log(f"以后不再提示更新版本 {tag}")

    def download_update(self):
        """兼容旧入口：打开同一个自动更新窗口。"""
        self.show_update_dialog(self._release or {})

    def open_update_page(self):
        url = (self._release or {}).get("url")
        if not url:
            return
        try:
            QDesktopServices.openUrl(QUrl(url))
        except Exception as exc:
            diag.note("update.page", "打开发布页失败", exc)

    def copy_diag(self):
        """把排障要用的东西一次性拷进剪贴板，省得报障靠截图。"""
        lines = [f"LumiBatt v{APP_VERSION}",
                 f"exe: {sys.executable}",
                 f"root: {ROOT}",
                 f"windows: {platform.platform()}",
                 f"python: {sys.version.split()[0]}",
                 f"device_events: {'on' if self._devnotify else 'off'}"
                 f" (watch {self.watch_ms}ms)",
                 f"read_peak_ms: {self._read_ms_max:.1f}",
                 "devices:"]
        for rt in self.runtimes:
            spec = rt.spec
            lines.append(
                "  - {0} {1}:{2} {3} {4} pct={5} online={6} chg={7} src={8}".format(
                    rt.label, spec.get("vid"), spec.get("pid"),
                    spec.get("provider"), spec.get("kind"), rt.pct,
                    bool(rt.online),
                    bool(getattr(rt, "charging_live", rt.charging)),
                    rt.source))
        try:
            with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-20:]
            lines.append("log tail:")
            lines.extend(x.rstrip() for x in tail)
        except OSError as exc:
            lines.append(f"log: 读不到（{exc}）")
        try:
            self.qapp.clipboard().setText("\n".join(lines))
            self.notify(T("诊断信息已复制"), T("直接粘贴给对方就行"), "ok",
                        force=True, icon="plug")
        except Exception as exc:
            log(f"复制诊断信息失败: {exc}")

    # ---------------------------------------------------------- 设备管理
    def open_device_list(self):
        """「已认设备」：把 config 里的设备列出来，右侧红字「移除」。

        删掉只是不再记这条；设备还插着的话，下一轮枚举会重新自动认回来，
        所以误删代价很小，不做二次确认。
        """
        kinds = {"mouse": "鼠标", "kb": "键盘", "hs": "耳机"}
        devs = [d for d in self.cfg.get("devices", []) if d.get("id")]
        rows = []
        for d in devs:
            vid = _as_int(d.get("vid"))
            pid = _as_int(d.get("pid"))
            bits = [f"0x{vid:04X}:0x{pid:04X}",
                    str(d.get("provider") or ""),
                    T(kinds.get(d.get("kind"), "")) if d.get("kind") else ""]
            if d.get("hidden"):
                bits.insert(0, T("已隐藏"))
            rows.append({
                "left": device_label(d.get("label") or d.get("model")
                                     or d.get("id")),
                "sub": " · ".join(b for b in bits if b),
                "right": T("移除记录"), "danger": True, "ok": True,
                "pick": (lambda i=d.get("id"): self.remove_device(i)),
            })
        if not rows:
            rows = [{"left": T("还没有认下任何设备"),
                     "sub": T("插上鼠标键盘会自动认；认不出的用「校准新设备」"),
                     "right": "", "ok": True}]
        self.popup.open_devs([{"title": Tf("共 {n} 台", n=len(devs)),
                               "rows": rows}])

    def remove_device(self, dev_id):
        """从配置里删掉一台设备，然后就地刷新这个列表。"""
        devs = list(self.cfg.get("devices", []))
        keep = [d for d in devs if d.get("id") != dev_id]
        if len(keep) == len(devs):
            return
        gone = next((d for d in devs if d.get("id") == dev_id), {})
        self.cfg["devices"] = keep
        log(f"移除设备 {gone.get('label') or dev_id}")
        if not self._save_cfg():
            return
        self._rebuild()
        self.open_device_list()

    # ---------------------------------------------------------- 校准向导
    def start_calib(self):
        """「校准新设备」：列出还没被任何配置认领的 HID 外设，点一台去试读。

        只枚举，不读电量——真正读要等用户点了某台，避免一进来就把
        所有设备挨个问一遍。
        """
        try:
            devs = hid.enumerate_hid()
        except OSError as exc:
            log(f"校准：枚举失败 {exc}")
            self.popup.open_calib([{"left": T("扫描失败"), "sub": str(exc),
                                    "right": "", "pct": None, "ok": False}])
            return
        known = {(_as_int(d.get("vid")), _as_int(d.get("pid")))
                 for d in self.cfg.get("devices", [])}
        # 同一支鼠标会枚举出七八个集合（鼠标/键盘/厂商页…），电量只在其中
        # 一个里。按 vid/pid 归组，挑"特征报文最长"的那个集合去试读。
        best = {}
        for d in devs:
            key = (d.vid, d.pid)
            if key in known:
                continue
            rank = (d.feature_len, d.input_len)
            old = best.get(key)
            if old is None or rank > (old.feature_len, old.input_len):
                best[key] = d
        rows = []
        for d in best.values():
            name = (d.product or "").strip() or T("未命名设备")
            rows.append({
                "left": name,
                "sub": f"{d.vid:04X}:{d.pid:04X} · "
                       f"usage_page 0x{d.usage_page:04X}",
                "right": "", "pct": None, "ok": True,
                "pick": (lambda dev=d: self.pick_calib_device(dev)),
            })
        if not rows:
            rows = [{"left": T("没有可校准的设备"),
                     "sub": T("所有接上的外设都已经被配置认领了"), "right": "",
                     "pct": None, "ok": True}]
        else:
            rows.insert(0, {"left": T("只列还没认过的设备"),
                            "sub": T("已经能读电量的外设不在这里显示"),
                            "right": "", "pct": None, "ok": True})
        self.popup.open_calib(rows)

    def pick_calib_device(self, dev):
        """选中一台设备：后台连读几次特征报文，回来列候选字节。"""
        self.popup.open_calib(
            [{"left": T("正在试读…"), "sub": T("连读几次，看这台设备会报什么数"),
              "right": "", "pct": None, "ok": True}],
            title=T("校准：试读中"))

        def work():
            try:
                cands = probe.candidates(dev.path)
            except Exception as exc:
                log(f"校准试读失败 {dev.product}: {exc}")
                cands = []
            self._calib_q.put((dev, cands))

        threading.Thread(target=work, name="calib-probe", daemon=True).start()
        self.calib_timer.start()

    def drain_calib(self):
        try:
            dev, cands = self._calib_q.get_nowait()
        except queue.Empty:
            return
        self.calib_timer.stop()
        auto = probe.best_auto(cands)
        info = {"label": (dev.product or "").strip() or T("未命名设备"),
                "vid": dev.vid, "pid": dev.pid, "usage_page": dev.usage_page,
                "path": dev.path}
        self.popup.show_calib_candidates(info, cands, auto)

    def commit_calib(self, dev, cand):
        """认下某个字节：写进配置，重建一次运行时，立刻能看到电量。"""
        vid, pid = int(dev["vid"]), int(dev["pid"])
        spec = {
            "id": f"hido_{vid:04x}_{pid:04x}",
            "label": dev["label"],
            "model": "",
            "vid": f"0x{vid:04X}",
            "pid": f"0x{pid:04X}",
            "usage_page": f"0x{int(dev['usage_page']):04X}",
            "provider": "custom",
            "report_id": int(cand["report_id"]),
            "offset": int(cand["offset"]),
            "scale": float(cand.get("scale", 1) or 1),
            "kind": _kind_of(dev["label"]),
            "icon": "mouse",
            "enabled": True,
        }
        for old in self.cfg.get("devices", []):
            if (_as_int(old.get("vid")), _as_int(old.get("pid"))) == (vid, pid):
                old.update(spec)
                break
        else:
            self.cfg.setdefault("devices", []).append(spec)
        if self._save_cfg():
            where = ("输入报文" if spec["report_id"] < 0
                     else f"报文 {spec['report_id']}")
            log(f"校准完成：{spec['label']} → {where} 第 {spec['offset']} 字节 "
                f"（{int(cand['score'] * 100)} 分）")
            self._rebuild()
            vals = cand.get("values") or []
            pct = vals[-1] if vals else int(cand.get("score", 0) * 100)
            try:
                self.tray.showMessage(
                    T("已接入新设备"),
                    Tf("已接入：{name}，当前 {pct}%", name=spec["label"],
                       pct=pct),
                    QSystemTrayIcon.MessageIcon.Information, 6000)
            except Exception:
                pass

    def start_scan(self):
        """设置页的「设备扫描」：枚举 + 逐台试读要一两秒（MCHOSE 首读 270ms），
        丢后台线程跑，面板先显示「正在扫描」，结果走队列回主线程回填。"""
        if self._scanning:
            return
        self._scanning = True
        cfg = self.cfg

        def work():
            try:
                self._scan_q.put(("ok", scanner.collect(cfg)))
            except Exception as exc:          # 扫不动也只报，不连累面板
                log(f"设备扫描失败: {exc}\n{traceback.format_exc()}")
                self._scan_q.put(("err", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=work, name="scan-devices", daemon=True).start()
        self.scan_timer.start()

    def drain_scan(self):
        """主线程：扫描好了就回填面板，然后停表。"""
        try:
            status, payload = self._scan_q.get_nowait()
        except queue.Empty:
            return
        self.scan_timer.stop()
        self._scanning = False
        if status == "ok":
            self.popup.set_scan(payload)
        else:
            self.popup.set_scan([], error=payload)

    def open_logs(self):
        try:
            if not os.path.exists(LOG_PATH):
                log("（还没有日志，先记一条）")
            os.startfile(LOG_PATH)          # noqa: S606 —— 就是给用户看日志
        except OSError as exc:
            log(f"打开日志失败: {exc}")

    def open_config_dir(self):
        try:
            os.startfile(ROOT)              # noqa: S606 —— 给用户手改配置用
        except OSError as exc:
            log(f"打开配置文件夹失败: {exc}")

    def test_alert(self):
        """设置里的「试一下提醒」：把真实的气泡原样弹一次。
        免打扰时段会照实说明——不然用户以为是坏了。"""
        quiet = self.alert.in_quiet(time.time())
        body = T("真到低电时，大概是这个样子。")
        if quiet:
            body += T("\n（现在在免打扰时段，真提醒会被压住、不弹）")
        if not self.cfg.get("alert", {}).get("balloon", True):
            body += T("\n（气泡提醒当前是关的，这条是手动触发的）")
        try:
            self.notify(T("LumiBatt · 测试提醒"), body, "info", 6000,
                        force=True)
        except Exception as exc:
            log(f"测试提醒失败: {exc}")
            return
        log("测试提醒已弹出" + ("（免打扰中）" if quiet else ""))

    def reset_config(self):
        """恢复默认：设备绑定/隐藏状态保留，其余回到出厂值。"""
        devices = [d for d in self.cfg.get("devices", []) if isinstance(d, dict)]
        fresh = copy.deepcopy(config.DEFAULTS)
        fresh["devices"] = devices
        self.cfg = fresh
        self.alert = AlertEngine(self.cfg.get("alert", {}))
        self.alert.conf.setdefault("notified", {})
        self._retry_sec = max(3, min(120, int(
            self.cfg["app"].get("retry_interval_sec", 10))))
        self._max_backoff = max(60, min(3600, int(
            self.cfg["app"].get("max_backoff_sec", 600))))
        self.set_interval(self.interval())
        self.apply_poll()
        if self.cfg.get("app", {}).get("minimize_memory", True):
            self.guard.start(60_000)
        else:
            self.guard.stop()
        try:
            config.save(CONFIG_PATH, self.cfg)
        except OSError as exc:
            log(f"写配置失败: {exc}")
        self._close_runtimes()
        self.runtimes = registry.build(self.cfg, ROOT, log=log)
        self.tick(force=True)
        self.popup.refresh()
        log("设置已恢复默认（设备绑定保留）")

    def _close_runtimes(self):
        """重建前先把旧句柄放掉：同一个 HID 集合被两个 provider 同时开着，
        后者常常打不开，表现就是“重建之后一直未接入”。"""
        for rt in getattr(self, "runtimes", []):
            try:
                rt.provider.close()
            except Exception as exc:
                diag.note("hid.close", "关闭 HID 句柄失败", exc)

    def reload(self):
        self.cfg = config.load(CONFIG_PATH)
        models.load(ROOT)
        hid_inputs.invalidate()
        self._close_runtimes()
        self.runtimes = registry.build(self.cfg, ROOT, log=log)
        self.alert.conf = self.cfg.get("alert", {})
        self.set_interval(self.interval())
        self.tick(force=True)
        self.popup.refresh()

    # ---------------------------------------------------------- 托盘
    def _icon(self, pct, low=False, dim=False):
        """托盘图标：一枚电量环，不带任何具象造型。按数值缓存，避免每轮读盘。

        低电不换图标集，只在一角点一个红点：环本身表示电量，红点表示“要充了”，
        两套信息不打架。

        dim=True 给“全都睡了、只剩上次读数”用：环照样按电量走，但统一刷成灰色，
        一眼能分出这是旧数，不是实时值。
        """
        raw = pct
        pct = 100 if raw is None else max(0, min(100, int(raw)))
        # 环跟着电量分档上色：绿 / 琥珀 / 红。没设备时保持主题本色（黑/白）。
        tint = None if raw is None else (INK2 if dim else level_color(pct))
        key = (self.theme, pct, low, tint)
        icon = self._icons.get(key)
        if icon is not None:
            return icon
        path = os.path.join(ICON_DIR, self.theme, f"ring_{pct:03d}.ico")
        if not os.path.exists(path):
            path = os.path.join(ICON_DIR, "light", "ring_100.ico")
        icon = QIcon(path)
        if tint is not None:
            # 用 SourceIn 把整枚图标（线条 + 环）换成档位色，保留抗锯齿的透明度
            pix = icon.pixmap(32, 32)
            if not pix.isNull():
                painter = QPainter(pix)
                painter.setCompositionMode(
                    QPainter.CompositionMode.CompositionMode_SourceIn)
                painter.fillRect(pix.rect(), QColor(tint))
                painter.end()
                icon = QIcon(pix)
        if low:
            pix = icon.pixmap(32, 32)
            if not pix.isNull():
                painter = QPainter(pix)
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor("#FF3B30"))
                size = max(5, pix.width() // 5)
                painter.drawEllipse(pix.width() - size - 1,
                                    pix.height() - size - 1, size, size)
                painter.end()
                icon = QIcon(pix)
        self._icons[key] = icon
        return icon

    def build_menu(self):
        """右键菜单：每次弹出前现填，设备增减、电量变化都不用重建菜单对象。"""
        menu = QMenu()
        menu.aboutToShow.connect(self._fill_menu)
        self.menu = menu
        self.tray.setContextMenu(menu)

    def _fill_menu(self):
        """比 Solaar 的“电量写进菜单标签”再多一点：在线/休眠/上次、充电中都标出来，
        点某一行直接跳到那张卡，不用先开面板再翻页。"""
        menu = self.menu
        menu.clear()
        rows = []
        for rt in self.runtimes:
            last = self._fresh_last(rt.id) if rt.pct is None else None
            pct = rt.pct if rt.pct is not None else (last[0] if last else None)
            if rt.online or pct is not None:
                rows.append((rt, pct))
        if rows:
            for rt, pct in rows:
                bits = [device_label(rt.label),
                        f"{pct}%" if pct is not None
                        else T(getattr(rt, "transport", None) or "已连接")]
                if getattr(rt, "charging_live", False):
                    bits.append(T("充电中"))
                elif not rt.online:
                    bits.append(T("上次"))
                elif getattr(rt, "slept", False) and (
                        getattr(rt, "kind", None) or rt.spec.get("kind")) == "mouse":
                    bits.append(T("休眠中"))
                act = QAction("   ".join(bits), menu)
                act.triggered.connect(
                    lambda *_, rid=rt.id: self.focus_device(rid))
                menu.addAction(act)
            menu.addSeparator()
        act_refresh = QAction(T("立即刷新"), menu)
        act_refresh.triggered.connect(lambda *_: self.tick(force=True))
        act_setting = QAction(T("设置…"), menu)
        act_setting.triggered.connect(self.open_settings)
        act_quit = QAction(T("退出"), menu)
        act_quit.triggered.connect(self.qapp.quit)
        menu.addAction(act_refresh)
        menu.addAction(act_setting)
        menu.addSeparator()
        menu.addAction(act_quit)

    def focus_device(self, dev_id):
        """从托盘菜单跳到某台设备的卡：切页签、翻到那一张，再弹面板。"""
        pages = self.pages()
        for tab, rows in enumerate(pages):
            for i, row in enumerate(rows):
                if row[9] != dev_id:
                    continue
                if not self.popup.isVisible():
                    self.ensure_theme()
                    self.popup.show_at(self.anchor())
                self.popup.tab_idx[tab] = i
                self.popup.on_device(tab)
                self.popup.swiper.set_index(i, animate=False)
                self.popup.pips.move_to(i)
                return
        self.popup.show_at(self.anchor())

    def open_settings(self):
        self.discover_async()
        self.popup.show_at(self.anchor())
        if self.popup.mode != "settings":
            self.popup.toggle_mode()

    def on_tray(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            if self.popup.isVisible():
                self.popup.hide_anim()
            elif time.time() - getattr(self.popup, "last_hide", 0.0) < 0.6:
                # 这一下点击刚被“点面板外面自动收起”吃掉了：
                # 光标在任务栏上，本来就在面板外面。别再弹回来，不然关不掉
                pass
            else:
                # 打开面板时再补一次自动发现：键盘在启动时睡着的话，
                # 启动那一轮试读会没应答；用户来点托盘时键盘通常已经醒了。
                self.discover_async()
                self.ensure_theme()
                self.popup.show_at(self.anchor())
        elif reason == QSystemTrayIcon.Context:
            pass

    def theme_pref(self):
        """配置里的主题偏好：auto / light / dark。"""
        t = str(self.cfg.get("app", {}).get("theme", "auto")).lower()
        return t if t in ("auto", "light", "dark") else "auto"

    def want_theme(self):
        """偏好 auto 时问 Windows（注册表 AppsUseLightTheme），否则听设置的。"""
        pref = self.theme_pref()
        if pref == "auto":
            return "dark" if dark_taskbar() else "light"
        return "dark" if pref == "dark" else "light"

    def apply_theme(self, force=False):
        """换配色：改 token → 重贴样式表 → 重画，控件一个都不重建。

        这是 Qt 官方文档推荐的做法（运行时别去动 QApplication 的全局样式表，
        改属性再 unpolish/polish）；面板不重建，滚动位置、焦点、翻页位置全保留。
        """
        theme = self.want_theme()
        if theme == self.theme and not force:
            return
        self.theme = theme
        ui_mod.set_theme(theme == "dark")
        self._icons.clear()             # 托盘图标按新配色重画
        self.popup.retint()             # 关闭键换图、图标按新色重绘、重贴样式
        self.refresh_tray_tip()
        log(f"配色切到 {theme}（{self.theme_pref()}）")

    # 旧名字留一层薄壳：托盘点开时仍先对一次系统深浅色
    def ensure_theme(self):
        self.apply_theme()

    def on_scheme_changed(self, _scheme=None):
        """系统深浅色变了（仅偏好 auto 时生效；手选了浅/深就尊重设置）。"""
        self.apply_theme()

    def anchor(self):
        geo = self.tray.geometry()
        if geo.isValid() and not geo.isEmpty():
            return geo
        return QRect(self.qapp.primaryScreen().availableGeometry().right() - 40,
                     self.qapp.primaryScreen().availableGeometry().bottom() - 8,
                     24, 24)

    # ---------------------------------------------------------- 轮询
    # ---------------------------------------------------------- 内存守门
    def trim_memory(self):
        """工作集超过 120MB 就归还一次空闲页（PySide6 基线约 60MB，留一倍余量）。"""
        try:
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            process = kernel32.GetCurrentProcess()
            if not psapi.GetProcessMemoryInfo(process, ctypes.byref(counters),
                                              counters.cb):
                return
            if counters.WorkingSetSize > 120 * 1024 * 1024:
                psapi.EmptyWorkingSet(process)
                log(f"内存守门：工作集 "
                    f"{counters.WorkingSetSize / 1048576:.0f}MB 已归还")
        except OSError as exc:
            log(f"内存守门失败: {exc}")

    def discover(self):
        """启动时装上的陌生设备：当场试读，读得出来才写进配置。

        这样“接入过就不用再配”是真的：插上就在，拔掉不占位，再插回来还在。
        读不出来的一律不写配置 —— 免得抽屉里多出一条永远“未接入”的垃圾条目。
        """
        known = {(_as_int(d.get("vid")), _as_int(d.get("pid")))
                 for d in self.cfg.get("devices", [])}
        ignored = {_pair_key(x) for x in self.cfg.get("ignored", [])}
        added = self.probe_unknown(known, ignored)
        for spec in added:
            self.cfg.setdefault("devices", []).append(spec)
        if added:
            self._save_cfg()
        return added

    def probe_unknown(self, known, ignored):
        """枚举 + 逐台试读，返回可以写进配置的 spec 列表（不改配置）。

        试读要打开句柄、发命令，MCHOSE 首读实测 270ms —— 插拔时不能占着
        UI 线程，所以 on_device_change 把这个丢到后台线程，结果回主线程再落地。
        """
        added = []
        try:
            devs = hid.enumerate_hid()
        except OSError as exc:
            log(f"自动发现失败: {exc}")
            return added
        seen = set()
        for d in devs:
            key = (d.vid, d.pid)
            if key in known or key in seen or key in ignored:
                continue
            hint_spec = catalog.suggest_spec(d)
            if hint_spec is None:
                entry = catalog.lookup(d.vid, d.pid)
                if entry is not None:
                    # 目录里登记过：要么确认没有电量通道（D），要么只有第三方
                    # 资料、本程序还没读取器（C）。这两种都不自动建配置，
                    # 也不用通用探针去猜 —— 猜出来的键盘百分比是假的。
                    #
                    # 但一个有读取器的 B 级型号通常会在同一个 VID/PID 下暴露
                    # 好几个集合：先是标准键盘，再是 33 字节的厂商通道。
                    # 不能因为标准键盘集合过不了长度门禁就把整个 VID/PID
                    # 标成 seen；否则后面的厂商集合永远轮不到，键盘就“识别
                    # 得到、读不出”。只有真没读取器/确认无通道才跳过整台。
                    if (not entry.provider
                            or entry.grade not in ("A", "B")):
                        seen.add(key)
                    continue
                # 目录里完全没有的键盘：只试已知协议指纹（AULA/Sonix、
                # ATK/VGN、MCHOSE、PMO）。每个候选都必须过身份/序号/校验和，
                # 不是“扫一个像电量的字节”就建配置 —— 那种自动识别会造出
                # 假百分比，宁可显示未验证，也不猜。
                proto = protocol_probe.probe(d, devs)
                if proto is None:
                    continue
                seen.add(key)
                added.append(proto)
                log(f"协议指纹命中：{proto['label']} ({proto['id']}) "
                    f"{proto['provider']}")
                continue
            seen.add(key)
            spec = dict(hint_spec)
            if spec.get("kind") == "keyboard":
                spec.setdefault("poll_sec", 300)
            if d.product and not spec.get("model"):
                spec["label"] = d.product.strip()
            cls = registry.PROVIDERS.get(spec["provider"])
            if cls is None:
                continue
            try:
                dev = registry.find_device(spec, self.cfg)
                provider = cls().attach(dev)
                reading = provider.read()
                provider.close()
            except Exception as exc:
                log(f"试读 {spec['id']} 失败: {exc}")
                continue
            if reading is None:
                continue
            if getattr(provider, "model_name", ""):
                spec["model"] = provider.model_name
            if getattr(provider, "device_kind", ""):
                # 罗技接收器后面挂的是键盘还是鼠标，只有 HID++ 的
                # GetDeviceType（0=键盘、3=鼠标）能回答；不写进配置的话，
                # 键盘会被当成鼠标显示成鼠标图标。
                spec["kind"] = provider.device_kind
            if spec["provider"] == "logitech":
                spec["battery"] = "aa"
            if getattr(provider, "model_name", ""):
                spec["label"] = provider.model_name
            added.append(spec)
            log(f"发现新设备：{spec['label']} ({spec['id']}) 电量 {reading.pct}%")
        return added

    def discover_async(self):
        """插拔后触发的发现：试读放后台，别让面板卡一下。

        结果从线程塞进队列，由 1.5 秒的 check_presence 在 UI 线程里取走落地。
        """
        if self._discovering:
            return
        self._discovering = True
        known = {(_as_int(d.get("vid")), _as_int(d.get("pid")))
                 for d in self.cfg.get("devices", [])}
        ignored = {_pair_key(x) for x in self.cfg.get("ignored", [])}

        def work():
            try:
                specs = self.probe_unknown(known, ignored)
            except Exception as exc:
                log(f"自动发现失败: {exc}")
                specs = []
            finally:
                self._found.put(specs)      # 无论成败都要复位，否则再也不发现新品

        threading.Thread(target=work, name="discover", daemon=True).start()

    def drain_found(self):
        """把后台试读的结果落到配置里（必须在 UI 线程调用）。"""
        while True:
            try:
                specs = self._found.get_nowait()
            except queue.Empty:
                break
            self._discovering = False
            have = {d.get("id") for d in self.cfg.get("devices", [])}
            take = [s for s in specs if s.get("id") not in have]
            if not take:
                continue
            for spec in take:
                self.cfg.setdefault("devices", []).append(spec)
            if self._save_cfg():
                self._rebuild()

    def discover_system(self):
        """把 Windows 已经报过电量的蓝牙设备写进配置。

        和 HID 发现同一条规矩：只有真的读到数才写，读不到就不出现。
        """
        entries = system_bt.scan()
        known = {d.get("id") for d in self.cfg.get("devices", [])}
        ignored = {x.get("id") for x in self.cfg.get("ignored", [])
                   if isinstance(x, dict)}
        # HID 已经认识的产品名：蓝牙再报一遍就是同一台，别出两张卡
        hid_names = set()
        try:
            for d in hid.enumerate_hid():
                if d.product:
                    hid_names.add(d.product.strip().lower())
        except OSError as exc:
            diag.note("hid.enum", "枚举 HID 设备失败", exc)
        added = []
        for e in entries:
            if not e.get("kind") or e.get("pct") is None:
                continue
            if not e.get("connected"):
                continue             # 关着的不写配置：等它开机再说
            if e["id"] in known or e["id"] in ignored:
                continue
            if (e.get("name") or "").strip().lower() in hid_names:
                continue
            spec = {"id": e["id"], "label": e["name"],
                    "provider": "system", "kind": e["kind"],
                    "bus": e["bus"], "enabled": True}
            if e.get("mac"):
                spec["mac"] = e["mac"]
            self.cfg.setdefault("devices", []).append(spec)
            known.add(e["id"])
            added.append(spec)
            log(f"发现蓝牙设备：{spec['label']} ({spec['id']}) "
                f"电量 {e.get('pct')}%")
        if added:
            self._save_cfg()
        return added

    def on_sys_scan(self):
        """30 秒一次的蓝牙属性扫描：只查属性，不连设备。"""
        try:
            added = self.discover_system()
        except Exception as exc:
            log(f"蓝牙扫描失败: {exc}")
            added = []
        system_bt.kick_pending(log=log)
        if added:
            self._rebuild()
            return
        # 只喂虚拟设备（读缓存，零成本）；别顺手把 HID 全读一遍，
        # 那会把收起后 30 秒一次的省电节奏打回 20 秒
        now = time.time()
        for rt in self.runtimes:
            if rt.spec.get("bus"):
                rt.next_due = 0.0
                self.submit_read(rt)      # 蓝牙属性也是毫秒级，但别在 UI 线程等
        self.popup.refresh()
        self.refresh_tray_tip()

    def _used_paths(self, except_rt=None):
        """别的 runtime 已经拿着的 HID 集合路径：两只同型号设备靠它区分，
        补绑时不能把第二只抢到第一只身上。"""
        out = set()
        for rt in self.runtimes:
            if rt is except_rt:
                continue
            dev = getattr(rt.provider, "dev", None)
            path = getattr(dev, "path", None)
            if path:
                out.add(path)
        return out

    def on_device_change(self):
        """真的插了/拔了：先看有没有新认识的面孔，再清退避、放句柄、立刻重读。

        不清退避的话，拔掉一段时间后 next_due 已经退到 600 秒，
        再接回来要等十分钟才认出来 —— 这就是“换了设备面板没反应”的根因。
        """
        hid_inputs.invalidate()
        # 试读要开句柄、发命令（MCHOSE 首读 270ms），丢后台，别卡住面板
        self.discover_async()
        for rt in self.runtimes:
            rt.fails = OFFLINE_FAILS - 1     # 再失败一次就判离线，不等两轮
            rt.next_due = 0.0
            # 和后台读线程互斥：别在它正读的时候把句柄拆了
            with rt.lock:
                try:
                    rt.provider.close()      # 罗技/ATK 那种复用句柄的，必须放手
                except Exception as exc:
                    diag.note("hid.close", "关闭 HID 句柄失败", exc)
                # 关完必须重新找一次集合：鼠标睡醒后接口是新建的，
                # 不补绑的话 read() 一直拿到 None，卡片永远“未接入”
                if registry.reattach(rt, self.cfg, self._used_paths(rt)):
                    log(f"重新绑定 {rt.label}")
            self._miss[rt.id] = 3            # 读成功才会清零；拔掉就一直不出现
        self.tick(force=True)
        self.popup.refresh()
        # 事件处理完顺手把指纹刷新掉：不然 30 秒兜底轮询还会看到“差异”，
        # 把同一次插拔再重绑一遍（日志里会出现两条“重新绑定”）。
        self._presence = self.presence_key()

    def presence_key(self):
        """HID 集合的指纹：只按 (vid, pid) 聚合，枚举一次约 5~7ms。

        早先指纹里带了 usage_page 和产品名，鼠标休眠/唤醒时厂商集合会少一条，
        指纹就抖成 -1 / +1，白白重扫一遍还刷日志。设备在不在，看这对 ID 就够了。
        """
        try:
            return frozenset((d.vid, d.pid) for d in hid.enumerate_hid())
        except Exception as exc:
            log(f"枚举 HID 失败: {exc}")
            return None

    def check_presence(self):
        # 枚举一次 5~7ms，正好一帧：动画/拖动中间不要插进去
        if self.popup.isVisible() and self.popup.busy():
            return
        self.drain_found()      # 后台试读的结果在这里落地（必须在 UI 线程）
        key = self.presence_key()
        if key is None:
            return
        if self._presence is None:
            self._presence = key
            return
        if key == self._presence:
            return
        added = len(key - self._presence)
        removed = len(self._presence - key)
        self._presence = key
        log(f"设备集合变化（+{added} / -{removed}），重新枚举")
        self.on_device_change()

    def tick(self, force=False):
        # 手动刷新时也补一次自动发现：键盘刚被敲醒，这次大概率能应答。
        if force:
            self.discover_async()
        # 全屏游戏/视频：不主动问设备，退出全屏后下一轮自动恢复。
        # 手动刷新（force）和面板打开时不受影响，用户要的永远是“现在”。
        if not force and self._pause_for_fullscreen():
            self._refresh_tray()
            self.popup.refresh()
            return
        # 只做调度：到点的丢给后台线程，UI 线程一次 HID 都不碰。
        # 动画正在跑也照排，结果回来时再刷新，不会再插一帧顿挫。
        now = time.time()
        # 兜底：设备在启动那一刻在睡眠时，build() 绑不到集合（dev=None），
        # 之后一直读不到。每 10 秒给这种“空绑”的补一次，插回来自动恢复。
        retry = force or (now - self._last_retry >= self._retry_sec)
        if retry:
            self._last_retry = now
        for rt in self.runtimes:
            if getattr(rt, "busy", False):
                continue                 # 上一轮还没读完，不重复排队
            if not force and now < getattr(rt, "next_due", 0.0) - 0.5 \
                    and not rt.online:
                continue                 # 离线设备仍尊重退避；在线设备按
                                          # 面板 200ms / 收起 5s 的定时器走
            if retry and not rt.online and getattr(rt.provider, "dev", None) is None:
                # 只补“压根没绑上”的；句柄还在但读不到是设备自己睡了，别去撬它
                try:
                    with rt.lock:
                        ok = registry.reattach(rt, self.cfg,
                                               self._used_paths(rt))
                    if ok:
                        rt.fails = OFFLINE_FAILS - 1
                except Exception as exc:
                    log(f"补绑失败 {rt.label}: {exc}")
            self.submit_read(rt)
        self._refresh_tray()
        self.popup.refresh()

    def submit_read(self, rt):
        """排队读一台；busy 挡住同一台的重复任务。"""
        if getattr(rt, "busy", False):
            return
        rt.busy = True
        self.reader.submit(rt)
        if not self.read_timer.isActive():
            self.read_timer.start()

    def drain_reads(self):
        """主线程收结果：落地状态、写历史、刷界面、判提醒。"""
        got = False
        woke = []
        while True:
            try:
                rt, reading, error, elapsed = self._reads.get_nowait()
            except queue.Empty:
                break
            got = True
            rt.busy = False
            self._read_ms_max = max(self._read_ms_max, elapsed)
            if error:
                log(f"读取异常 {rt.label}: {error}")
            rt.accept(reading, time.time(), error, self._backoff(rt))
            # 面板按“连续几次读不到”决定要不要显示这台，避免一次抖动就消失/出现
            if rt.online:
                self._miss[rt.id] = 0
            else:
                self._miss[rt.id] = min(3, self._miss.get(rt.id, 0) + 1)
            if (rt.online and rt.pct is not None
                    and getattr(rt, "level_trusted", True)):
                try:
                    self.hist.record(rt.id, rt.pct, rt.ts, rt.source,
                                    getattr(rt, "charging", False))
                except OSError as exc:
                    log(f"写历史失败: {exc}")
            if rt.id in self._wake_pending and rt.online and not rt.slept:
                woke.append(rt.label)
            self._wake_pending.discard(rt.id)
        if not got:
            self._stop_read_timer_if_idle()
            return
        if woke:
            log(f"动了鼠标，已读回：{'、'.join(woke)}")
        self._watch_online()
        self._refresh_tray()
        self.check_alerts()
        self.popup.refresh()
        self._stop_read_timer_if_idle()

    def _stop_read_timer_if_idle(self):
        """队列空、没有 busy 的读取就停掉收结果定时器。"""
        if not self._reads.empty():
            return
        if any(getattr(rt, "busy", False) for rt in self.runtimes):
            return
        self.read_timer.stop()

    def wait_reads(self, timeout=2.0):
        """截图/诊断用：等所有在飞的读取落地（正常运行时绝不调）。"""
        end = time.time() + timeout
        while time.time() < end:
            self.drain_reads()
            if not any(getattr(rt, "busy", False) for rt in self.runtimes):
                break
            self.qapp.processEvents()
            time.sleep(0.01)
        self.drain_reads()

    def on_card_visible(self, dev_id):
        """面板滑到哪台，托盘图标就换成哪台；切页签、设备增减也会走到这儿。"""
        if dev_id == self._focus_id:
            return
        self._focus_id = dev_id
        self._refresh_tray()

    def _refresh_tray(self):
        """托盘图标跟“面板正停着的那台”走；没停在具体设备上才回到最该充电的。

        悬浮提示永远列全部设备：在线的给实时值，睡着的给上次读数，
        没有电量通道的给连接方式——一张提示看全，不用挨个翻。
        """
        low_limit = int(self.cfg.get("alert", {}).get("low", 20))
        focus = None
        if self._focus_id:
            focus = next((r for r in self.runtimes
                          if r.id == self._focus_id and r.pct is not None
                          and getattr(r, "level_trusted", True)), None)
            if focus is not None and not focus.online:
                # 同一只鼠标从 2.4G 切到有线后，旧连接条目还留着上次读数。
                # 面板会把旧卡隐藏，托盘也不能继续跟着这张灰卡走。
                link = _physical_link(focus)
                if link:
                    alt = next((r for r in self.runtimes
                                if r.online and r.pct is not None
                                and getattr(r, "level_trusted", True)
                                and _physical_link(r) == link), None)
                    if alt is not None:
                        self._focus_id = alt.id
                        focus = alt
        if focus is not None:
            self.tray.setIcon(self._icon(focus.pct,
                                         low=focus.pct <= low_limit,
                                         dim=not focus.online))
        else:
            weakest = None
            for rt in self.runtimes:
                if (rt.online and rt.pct is not None
                        and getattr(rt, "level_trusted", True)):
                    if weakest is None or rt.pct < weakest.pct:
                        weakest = rt
            if weakest is not None:
                pct = weakest.pct
                self.tray.setIcon(self._icon(pct, low=pct <= low_limit))
            else:
                # 一台在线的都没有：环跟着“最后一次读数”走、刷成灰色，
                # 睡着的鼠标也看得到数，又不跟实时值混起来
                keep = self.last_keep_sec()
                now = time.time()
                last = None
                for r in self.runtimes:
                    if r.pct is None:
                        continue
                    if r.online and not getattr(r, "level_trusted", True):
                        continue        # 充电假满电不拿来画托盘
                    if keep and now - r.ts > keep:
                        continue        # 超过保留期：托盘也不展示旧值
                    if last is None or r.ts > last.ts:
                        last = r
                if last is not None:
                    self.tray.setIcon(self._icon(last.pct,
                                                 low=last.pct <= low_limit,
                                                 dim=True))
                else:
                    self.tray.setIcon(self._icon(None))
        self.tray.setToolTip(self._tip_text())

    def _tip_text(self):
        """悬浮提示：只列**当前连着**的设备，断开的、没接入的都不写。

        已认设备走 runtimes；但插着的有线键盘、没电量通道的蓝牙耳机
        并不在 runtimes 里（它们只在卡片上临时出现），这里补扫一遍，
        不然“接了键盘，托盘提示里却没有”。
        """
        lines = []
        seen = set()
        for r in self.runtimes:
            if not r.online:
                continue
            if r.pct is not None:
                if r.online and not getattr(r, "level_trusted", True):
                    line = (f"{device_label(r.label)}  {T('充电中')}"
                            f" · {T('电量待稳定')}")
                else:
                    line = f"{device_label(r.label)}  {r.pct}%"
                    if getattr(r, "full", False):
                        line += "  " + T("已充满")
                    elif r.charging:
                        line += "  " + T("充电中")
                    else:
                        est = _fmt_hours(self.hist.estimate_hours(r.id, r.pct))
                        if est:
                            line += f"  {est}"
            elif r.online and not getattr(r, "level_trusted", True):
                line = (f"{device_label(r.label)}  {T('充电中')}"
                        f" · {T('电量待稳定')}")
            else:
                line = (f"{device_label(r.label)}  "
                        f"{T(getattr(r, 'transport', None) or '已连接')}")
            lines.append(line)
            seen.add((r.label or "").strip())
        # 临时接着、没进配置的键盘：名字规则和卡片一致（接收器名不算键盘名）
        try:
            known = {(_as_int(d.get("vid")), _as_int(d.get("pid")))
                     for d in self.cfg.get("devices", [])}
            for kb in hid_inputs.scan_keyboards(exclude=known):
                product = kb.get("product") or ""
                if _RECEIVER_NAME.search(product):
                    name, model = T("无线键盘"), ""
                else:
                    name = kb.get("vendor") or product or T("键盘")
                    # 有品牌才把型号带上，纯品牌名（"MCHOSE"）看不出这是键盘
                    model = product if kb.get("vendor") else ""
                label = f"{name} {model}".strip()
                if label in seen:
                    continue
                seen.add(label)
                lines.append(f"{label}  {kb.get('transport') or T('已连接')}")
        except Exception as exc:
            log(f"提示里补扫键盘失败: {exc}")
        # 连着、但不报电量的蓝牙耳机/音响（报电量的已经在上面的 runtimes 里）
        try:
            for au in system_bt.scan():
                if not au.get("connected") or au.get("kind") != "hs" \
                        or au.get("pct") is not None:
                    continue
                name = au.get("name") or T("蓝牙音频")
                if name in seen:
                    continue
                seen.add(name)
                lines.append(f"{name}  {T('蓝牙')}")
        except Exception as exc:
            log(f"提示里补扫蓝牙失败: {exc}")
        return self._fit_tip(lines) if lines else T("LumiBatt · 没有接入的设备")

    def _pods_for(self, dev_id):
        """这台设备有没有左右耳/盒子三维电量（只有 AirPods / Beats 有）。

        广播里不带设备身份，所以按名字认：配置里的 label / model、运行时
        的 label，加上广播自己报的名字，命中 airpods/beats 才给数据。
        """
        if not dev_id:
            return None
        spec = None
        for d in self.cfg.get("devices", []):
            if d.get("id") == dev_id:
                spec = d
                break
        if spec is None:
            spec = {}
        hint = ""
        for rt in self.runtimes:
            if getattr(rt, "id", None) == dev_id:
                hint = getattr(rt, "label", "") or ""
                break
        return airpods.pods_for(spec, hint)

    @staticmethod
    def _dev_state(rt):
        """在线态三档：awake 在用 / sleep 在位但读不到 / off 真不在了。"""
        if not rt.online:
            return "off"
        if getattr(rt, "charging_live",
                   bool(getattr(rt, "charging", False))):
            return "awake"          # 充电优先，避免“充电中 · 休眠中”同时出现
        return "sleep" if getattr(rt, "slept", False) else "awake"

    def _watch_online(self):
        """接入 / 断开 / 休眠 / 唤醒：按状态机各报一次。

        第一次看到的那批只记状态不报：开机时三台设备一起“出现”，
        连弹三个气泡就没意义了。休眠默认不吵（设置里可开），唤醒也只在
        离开超过 3 分钟时提一句——无线鼠标两分钟就睡一次，每次睡醒都弹
        两条会把人烦死。
        """
        al = self.cfg.get("alert", {})
        on = bool(al.get("plug", True))
        sleep_on = bool(al.get("sleep", False))
        quiet = 180              # 短睡短醒不报，超过这秒数才算“离开过”
        now = time.time()
        for rt in self.runtimes:
            state = self._dev_state(rt)
            prev = self._seen_online.get(rt.id)
            if prev is None:
                self._seen_online[rt.id] = (state, now)
                continue
            pstate, pts = prev
            if pstate == state:
                self._seen_online[rt.id] = (state, pts)
                continue
            self._seen_online[rt.id] = (state, now)
            away = now - pts
            if state == "off":
                if on:
                    self.notify(T("设备已断开"),
                               Tf("{name} 断开了", name=device_label(rt.label)),
                               "info", icon="unplug")
            elif state == "sleep":
                if on and sleep_on:
                    self.notify(T("已休眠"),
                               Tf("{name} 进入休眠",
                                  name=device_label(rt.label)), "info",
                               icon="moon")
            else:
                if away < quiet:
                    continue
                if pstate == "sleep":
                    if on and sleep_on:
                        self.notify(T("已唤醒"),
                                   Tf("{name} 醒了",
                                      name=device_label(rt.label)), "ok",
                                   icon="sun")
                elif on:
                    self.notify(T("设备已接入"),
                               Tf("{name} 接上了", name=rt.label), "ok",
                               icon="plug")

    def set_primary(self, kind, key):
        """把一台设备设成这一分类的主设备：排第一、打开面板默认停它。

        只记录排序键，不在卡片上加星标或绿色文字；再点一次取消。
        """
        if not kind or not key:
            return
        app = self.cfg.setdefault("app", {})
        primary = app.setdefault("primary", {})
        tab = {"mouse": 0, "kb": 1, "hs": 2, "pad": 3}.get(kind)
        if primary.get(kind) == key:
            primary.pop(kind, None)
            label = "取消主设备"
        else:
            primary[kind] = key
            label = "设为主设备"
            try:
                keys = [_row_order_key(r) for r in self.pages()[tab]
                        if _row_order_key(r)]
            except Exception:
                keys = []
            order = [key] + [d for d in keys if d != key]
            app.setdefault("order", {})[kind] = order
            if tab is not None:
                self.popup.tab_idx[tab] = 0
        if self._save_cfg():
            log(f"{label} {kind} → {key}")
        self.popup.refresh()

    def open_sort(self, kind):
        """调顺序：把这一类里能排的设备按当前顺序列出来，拖完写回配置。"""
        tab = {"mouse": 0, "kb": 1, "hs": 2, "pad": 3}.get(kind)
        if tab is None:
            return
        items = [(_row_order_key(r), r[0]) for r in self.pages()[tab]
                 if _row_order_key(r)]
        if len(items) < 2:
            return

        def done(ids):
            ids = [d for d in ids if d]
            app = self.cfg.setdefault("app", {})
            app.setdefault("order", {})[kind] = ids
            if self._save_cfg():
                log(f"排序 {kind} → {ids}")
            self.popup.refresh()

        box = ui_mod.SortSheet(items, done)
        self._dialog = box
        self.popup.hold_away(True)
        box.on_close = lambda: self.popup.hold_away(False)        # 留个引用，否则 Python 一回收窗口就没了
        geo = self.popup.geometry()
        box.move(geo.x() + (geo.width() - box.width()) // 2,
                 geo.y() + 70)
        box.show()
        box.raise_()
        box.activateWindow()

    def rename_commit(self, dev_id, text):
        """就地改名提交：写回设备表里的 label，就地刷新，不重建 runtime。

        重建会把整条卡片链拆了重来，点击落字这一下正好点在卡上，
        轻则闪一下、重则点到已删除的控件；改名只是显示层的事，
        改 runtime 的 label 再 refresh 就够了。
        """
        spec = next((d for d in self.cfg.get("devices", [])
                     if d.get("id") == dev_id), None)
        if spec is None:
            return
        text = (text or "").strip()
        if not text or text == spec.get("label"):
            return
        old = spec.get("label")
        spec["label"] = text
        for rt in self.runtimes:
            if getattr(rt, "id", None) == dev_id:
                rt.label = text
                if isinstance(getattr(rt, "spec", None), dict):
                    rt.spec["label"] = text
        if self._save_cfg():
            log(f"重命名 {old} → {text}")
            self.popup.refresh()
            self.refresh_tray_tip()

    def device_limits(self, rt):
        """这台设备实际用的（低电, 严重）。alert_low=0 表示这台不提醒。"""
        al = self.cfg.get("alert", {})
        spec = next((d for d in self.cfg.get("devices", [])
                     if d.get("id") == rt.id), None) or {}
        low = spec.get("alert_low")
        if low is None:
            kind = (getattr(rt, "kind", None) or rt.spec.get("kind")
                    or rt.spec.get("icon", "mouse"))
            low = self.KIND_LOW.get(kind, int(al.get("low", 20)))
        low = int(low)
        if low <= 0:
            return 0, 0
        crit = spec.get("alert_critical")
        if crit is None:
            crit = max(5, low // 2)     # 30→15，20→10，25→12
        return low, min(int(crit), low)

    def check_alerts(self):
        """三级提醒：跌破 low、跌破 critical、充到满，各报一次。

        判定与去抖在 AlertEngine 里（迟滞 5%、静音时段）；这里还管两件事：
        同一等级 6 小时内只提醒一次，免得每次重启都拿“还剩 20%”再吵一遍；
        充满提醒只在“从没满到满”的那一刻响一次，一直插着不会反复念叨。
        """
        al = self.cfg.get("alert", {})
        seen = al.setdefault("notified", {})
        full = al.setdefault("full_done", {})
        now = time.time()
        changed = False
        full_on = bool(al.get("full", True))
        for rt in self.runtimes:
            if not rt.online or rt.pct is None:
                continue
            # 充电标志只有“最近真读到过”才算数，睡着久了别拿它压低电提醒
            chg = getattr(rt, "charging_live", bool(rt.charging))
            # 充满提醒：换电池的（AA/AAA）没有“充满”这回事，跳过；
            # 静音时段先不落状态，等免打扰结束还在满电再响
            replaceable = rt.spec.get("battery") in ("aa", "aaa", "replaceable")
            if not full_on or replaceable:
                full.pop(rt.id, None)
            elif (chg and rt.pct >= 100
                  and getattr(rt, "level_trusted", True)
                  and getattr(rt, "full", None) is True
                  and not full.get(rt.id)):
                if self.alert._quiet(now):
                    continue
                full[rt.id] = True
                changed = True
                text = Tf("{name} 已充满 100%，可以拔了",
                          name=device_label(rt.label))
                if al.get("balloon", True):
                    self.notify(T("已充满"), text, "ok", icon="bolt")
                log(f"提醒：已充满 · {text}")
            elif not chg or rt.pct < 95:
                full.pop(rt.id, None)   # 拔线或掉电：下个充电周期重新报
            low_at, crit_at = self.device_limits(rt)
            if low_at <= 0:          # 这台被设成“不提醒”
                continue
            try:
                level = self.alert.check(rt.id, rt.pct, chg,
                                         low=low_at, critical=crit_at)
            except Exception as exc:
                log(f"告警判定异常: {exc}")
                continue
            if not level:
                continue
            last = seen.get(rt.id) or {}
            if last.get("level") == level and now - last.get("t", 0) < 6 * 3600:
                continue
            seen[rt.id] = {"level": level, "t": int(now)}
            changed = True
            title = T("电量告急") if level == "critical" else T("电量偏低")
            # 换电池的（AA/AAA）不能说“充电”，否则等于让人去插线
            replaceable = rt.spec.get("battery") in ("aa", "aaa", "replaceable")
            advice = T("该换电池了") if replaceable else T("该充电了")
            text = Tf("{name} {left}，{advice}", name=device_label(rt.label),
                      left=Tf("还剩 {pct}%", pct=rt.pct), advice=advice)
            if al.get("balloon", True):
                self.notify(title, text, "warn", icon="battery-low")
            if al.get("sound", True):
                self.qapp.beep()
            log(f"提醒：{title} · {text}")
        if changed:
            try:
                config.save(CONFIG_PATH, self.cfg)
            except OSError as exc:
                log(f"写配置失败: {exc}")

    def check_activation(self):
        """又有人点了 exe：回应一声，证明它一直活着。"""
        if not _wait_event(getattr(self, "_act", None)):
            return
        self.notify(T("LumiBatt 已启动"),
                    T("已经在后台运行着，托盘里那个图标就是我"),
                    "ok", force=True)

    def notify(self, title, text, kind="warn", ms=8000, force=False,
               icon=None):
        """提醒统一出口：自绘气泡优先，托盘通知兜底。

        托盘那条 showMessage 走 Windows 通知中心，专注助手一开就被静默
        丢掉——低电提醒就成哑炮。自己画一个置顶小窗就绕过去了；真画不
        出来（极端情况）再退回系统通知。
        """
        if not force and not self.cfg.get("alert", {}).get("balloon", True):
            return
        try:
            if self._bubble is not None:
                # 旧气泡被回收时会发 destroyed，必须先把回调摘掉：
                # 否则它会在新气泡已经赋值之后把 self._bubble 清成 None
                old = self._bubble
                self._bubble = None
                try:
                    old.destroyed.disconnect(self._drop_bubble)
                except (RuntimeError, TypeError):
                    pass
                old.close()
            b = ui_mod.Bubble(title, text, kind, icon)
            b.destroyed.connect(self._drop_bubble)
            self._bubble = b
            b.show_corner()
        except Exception as exc:
            diag.note("app.notify", "自绘气泡失败，改走托盘通知", exc)
            icon = (QSystemTrayIcon.MessageIcon.Warning if kind == "warn"
                    else QSystemTrayIcon.MessageIcon.Information)
            self.tray.showMessage(title, text, icon, ms)

    def _drop_bubble(self, *_a):
        self._bubble = None


def _ago_text(sec):
    """把“多少秒以前”说成人话；None 就空着。"""
    if sec is None:
        return ""
    if sec < 60:
        return f"{sec} 秒前"
    if sec < 3600:
        return f"{sec // 60} 分钟前"
    if sec < 86400:
        return f"{sec // 3600} 小时前"
    return f"{sec // 86400} 天前"


def dump_devices(fmt="json"):
    """--json/--list/--text：读一轮，把设备列表打到标准输出就退出。

    给脚本、状态栏、别的程序用：不出面板、不进单实例互斥。
    App 构造时托盘图标会闪一下，进程结束就没了。
    """
    qapp = QApplication(sys.argv)
    app = App(qapp)
    deadline = time.time() + 1.2     # 等后台发现把陌生设备认完
    while time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.05)
    app.apply_poll()
    app.wait_reads()                  # 后台读是异步的，别输出 pct=null
    out = []
    now = time.time()
    for rt in app.runtimes:
        trusted = getattr(rt, "level_trusted", True)
        pct = rt.pct if trusted else None
        age = int(max(0, now - rt.ts)) if rt.ts else None
        cached = False
        if pct is None and trusted:
            # 常驻实例握着 HID 通道时，第二个进程读不到——退到历史里
            # 最后一次真实读数，并且把“多久以前”一起打出来，绝不冒充当前值。
            last = app._fresh_last(rt.id, now)
            if last:
                pct, age, cached = last[0], int(now - last[1]), True
        out.append({
            "id": rt.id,
            "label": rt.label,
            "kind": getattr(rt, "kind", None) or rt.spec.get("kind"),
            "model": (rt.spec.get("model")
                      or getattr(rt.provider, "model_name", "")
                      or models.name_for(
                          getattr(rt.provider, "model_id", None))),
            "pct": pct,
            "level_trusted": trusted,
            "full": bool(rt.online and getattr(rt, "full", False)),
            "online": bool(rt.online),
            "charging": bool(rt.online and rt.charging),
            "transport": getattr(rt, "transport", None),
            "age_sec": age,
            "cached": cached,
        })
    try:                             # 终端不是 UTF-8 时也别把中文换成 \uXXXX
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if fmt == "json":
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif fmt == "text":
        # 一行一条，方便贴在状态栏：只写名字和读数，没读数就写 --
        parts = []
        for d in out:
            if not d["level_trusted"] and d["online"]:
                parts.append(f"{d['label']} 充电中（电量待稳定）")
            elif d["pct"] is None:
                parts.append(f"{d['label']} --")
            elif d["cached"]:
                parts.append(f"{d['label']} {d['pct']}%（{_ago_text(d['age_sec'])}）")
            elif d["full"]:
                parts.append(f"{d['label']} {d['pct']}%（已充满）")
            else:
                parts.append(f"{d['label']} {d['pct']}%")
        print("   ".join(parts))
    else:
        for d in out:
            pct = f"{d['pct']}%" if d["pct"] is not None else "--"
            if not d["level_trusted"] and d["online"]:
                state = "充电中 · 电量待稳定"
            elif d["cached"]:
                state = f"上次 {_ago_text(d['age_sec'])}"
            elif d["full"]:
                state = "已充满"
            else:
                state = ("充电中" if d["charging"] else
                         "在线" if d["online"] else "离线")
            print(f"{d['label']}\t{pct}\t{state}\t{d['transport'] or ''}"
                  f"\t{d['id']}")
    app.tray.hide()
    return 0


def main():
    install_hooks()
    log(f"LumiBatt v{APP_VERSION} 启动")
    if "--json" in sys.argv:         # 一次性输出，不占单实例
        return dump_devices("json")
    if "--list" in sys.argv:
        return dump_devices("list")
    if "--text" in sys.argv:
        return dump_devices("text")
    shot = "--shot" in sys.argv
    # 截图模式是一次性的，别被常驻实例挡住（它只读一次就退出）
    if not shot and not single_instance():
        log("已有实例在运行，本次启动退出")
        # 不能毫无反应：叫常驻实例弹一句“已启动”
        if _signal_running():
            log("已通知常驻实例：又有人点了启动")
        return 0
    qapp = QApplication(sys.argv)
    qapp.setQuitOnLastWindowClosed(False)
    app = App(qapp)
    if not shot and "--autostart" not in sys.argv:
        # 手动点开：告诉用户“我起来了”。开机自启那条带 --autostart，不弹
        QTimer.singleShot(700, lambda: app.notify(
            "LumiBatt 已启动", "托在这里了，鼠标一动就刷新",
            "ok", force=True))
    if "--shot" in sys.argv:
        i = sys.argv.index("--shot")
        dev = 0
        if i + 1 < len(sys.argv) and sys.argv[i + 1].isdigit():
            dev = int(sys.argv[i + 1])
        app.wait_reads()                  # 读数已经在后台跑，截图前等它落地
        app.popup.seg.set_index(dev)
        if "--card" in sys.argv:
            card = int(sys.argv[sys.argv.index("--card") + 1])
            app.popup.tab_idx[app.popup.seg.idx] = card
            app.popup.refresh()
            app.popup.swiper.set_index(card)
            app.popup.pips.move_to(card)
        app.popup.show_at(app.anchor(), animate=False)
        if "--history" in sys.argv:       # 截图用：直接翻到第一台设备的历史页
            dev_id = app.popup._visible_id()
            spec = next((d for d in app.cfg.get("devices", [])
                         if d.get("id") == dev_id), {})
            app.popup.open_history(spec.get("label") or "电量历史", dev_id, 1)
            qapp.processEvents()
        if "--settings" in sys.argv:
            app.popup.toggle_mode()
            if "--sub" in sys.argv:          # 截图用：直接进某一页子页
                app._settings_page = sys.argv[sys.argv.index("--sub") + 1]
                app.popup.set_settings_page(app._settings_page)
            qapp.processEvents()
            print("geo", app.popup.size(), "min", app.popup.minimumSizeHint(),
                  "pos", app.popup.pos())
        qapp.processEvents()
        qapp.processEvents()
        app.popup.grab().save(
            os.path.join(ROOT, "docs", f"qt_app_{dev}.png"))
        print("shot ok", dev)
        return 0
    return qapp.exec()


if __name__ == "__main__":
    sys.exit(main())
