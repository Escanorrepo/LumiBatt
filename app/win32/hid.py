"""纯 ctypes 封装的 HID 访问层（hid.dll / setupapi.dll）。

设计约束：零第三方依赖、零常驻内存开销。所有缓冲都在调用方按需创建。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
hid = ctypes.WinDLL("hid.dll", use_last_error=True)
setupapi = ctypes.WinDLL("setupapi.dll", use_last_error=True)

# ---------------------------------------------------------------- 常量
DIGCF_PRESENT = 0x02
DIGCF_DEVICEINTERFACE = 0x10

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x01
FILE_SHARE_WRITE = 0x02
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_IO_PENDING = 997
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


# {4D1E55B2-F16F-11CF-88CB-001111000030}
GUID_DEVINTERFACE_HID = GUID(
    0x4D1E55B2, 0xF16F, 0x11CF,
    (ctypes.c_ubyte * 8)(0x88, 0xCB, 0x00, 0x11, 0x11, 0x00, 0x00, 0x30),
)


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("InterfaceClassGuid", GUID),
        ("Flags", wt.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class SP_DEVICE_INTERFACE_DETAIL_DATA_W(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("DevicePath", wt.WCHAR * 1),
    ]


class HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wt.ULONG),
        ("VendorID", wt.USHORT),
        ("ProductID", wt.USHORT),
        ("VersionNumber", wt.USHORT),
    ]


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wt.USHORT),
        ("UsagePage", wt.USHORT),
        ("InputReportByteLength", wt.USHORT),
        ("OutputReportByteLength", wt.USHORT),
        ("FeatureReportByteLength", wt.USHORT),
        ("Reserved", wt.USHORT * 17),
        ("NumberLinkCollectionNodes", wt.ULONG),
        ("NumberInputButtonCaps", wt.ULONG),
        ("NumberInputValueCaps", wt.ULONG),
        ("NumberInputDataIndices", wt.ULONG),
        ("NumberOutputButtonCaps", wt.ULONG),
        ("NumberOutputValueCaps", wt.ULONG),
        ("NumberOutputDataIndices", wt.ULONG),
        ("NumberFeatureButtonCaps", wt.ULONG),
        ("NumberFeatureValueCaps", wt.ULONG),
        ("NumberFeatureDataIndices", wt.ULONG),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wt.DWORD),
        ("OffsetHigh", wt.DWORD),
        ("hEvent", wt.HANDLE),
    ]


# ---------------------------------------------------------------- 原型
setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
setupapi.SetupDiEnumDeviceInterfaces.restype = wt.BOOL
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID), wt.DWORD,
    ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wt.BOOL
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
    ctypes.POINTER(SP_DEVICE_INTERFACE_DETAIL_DATA_W), wt.DWORD,
    ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
setupapi.SetupDiDestroyDeviceInfoList.restype = wt.BOOL
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

kernel32.CreateFileW.restype = wt.HANDLE
kernel32.CreateFileW.argtypes = [
    wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD,
    wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.ReadFile.restype = wt.BOOL
kernel32.ReadFile.argtypes = [
    wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
    ctypes.POINTER(OVERLAPPED)]
kernel32.CreateEventW.restype = wt.HANDLE
kernel32.CreateEventW.argtypes = [
    ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.GetOverlappedResult.restype = wt.BOOL
kernel32.GetOverlappedResult.argtypes = [
    wt.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wt.DWORD), wt.BOOL]
kernel32.CancelIo.restype = wt.BOOL
kernel32.CancelIo.argtypes = [wt.HANDLE]

hid.HidD_GetAttributes.restype = wt.BOOL
hid.HidD_GetAttributes.argtypes = [wt.HANDLE, ctypes.POINTER(HIDD_ATTRIBUTES)]
hid.HidD_GetPreparsedData.restype = wt.BOOL
hid.HidD_GetPreparsedData.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
hid.HidD_FreePreparsedData.restype = wt.BOOL
hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
hid.HidP_GetCaps.restype = ctypes.c_long
hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
hid.HidD_GetProductString.restype = wt.BOOL
hid.HidD_GetProductString.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
hid.HidD_GetManufacturerString.restype = wt.BOOL
hid.HidD_GetManufacturerString.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
hid.HidD_GetFeature.restype = wt.BOOL
hid.HidD_GetFeature.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
hid.HidD_SetNumInputBuffers.restype = wt.BOOL
hid.HidD_SetNumInputBuffers.argtypes = [wt.HANDLE, wt.ULONG]
# Win10+：无需读句柄即可取该集合最后一次输入报文，绕过标准集合被独占的问题
hid.HidD_GetInputReport.restype = wt.BOOL
hid.HidD_GetInputReport.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
hid.HidD_SetFeature.restype = wt.BOOL
hid.HidD_SetFeature.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]


# ---------------------------------------------------------------- 设备
class Device:
    __slots__ = ("path", "vid", "pid", "version", "product", "manufacturer",
                 "usage_page", "usage", "input_len", "feature_len",
                 "output_len")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    @property
    def hwid(self):
        return f"{self.vid:04X}:{self.pid:04X}"

    def __repr__(self):
        return (f"<Device {self.hwid} up={self.usage_page:#06x} "
                f"u={self.usage:#04x} in={self.input_len} "
                f"feat={self.feature_len} {self.product!r}>")


def open_path(path, read=False, overlapped=False):
    access = 0 if not read else GENERIC_READ
    flags = FILE_FLAG_OVERLAPPED if overlapped else 0
    h = kernel32.CreateFileW(path, access, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             None, OPEN_EXISTING, flags, None)
    if h == INVALID_HANDLE_VALUE or h is None:
        raise ctypes.WinError(ctypes.get_last_error())
    return h


def _wide(buf):
    return buf.value if buf is not None else ""


def query(dev: Device):
    """打开设备补齐能力信息（只读、0 权限句柄，不干扰系统正常输入）。"""
    h = open_path(dev.path)
    try:
        attrs = HIDD_ATTRIBUTES()
        attrs.Size = ctypes.sizeof(HIDD_ATTRIBUTES)
        if hid.HidD_GetAttributes(h, ctypes.byref(attrs)):
            dev.vid = attrs.VendorID
            dev.pid = attrs.ProductID
            dev.version = attrs.VersionNumber

        buf = ctypes.create_unicode_buffer(256)
        if hid.HidD_GetProductString(h, buf, ctypes.sizeof(buf)):
            dev.product = buf.value
        buf2 = ctypes.create_unicode_buffer(256)
        if hid.HidD_GetManufacturerString(h, buf2, ctypes.sizeof(buf2)):
            dev.manufacturer = buf2.value

        pp = ctypes.c_void_p()
        if hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
            try:
                caps = HIDP_CAPS()
                if hid.HidP_GetCaps(pp, ctypes.byref(caps)) >= 0:
                    dev.usage_page = caps.UsagePage
                    dev.usage = caps.Usage
                    dev.input_len = caps.InputReportByteLength
                    dev.output_len = caps.OutputReportByteLength
                    dev.feature_len = caps.FeatureReportByteLength
            finally:
                hid.HidD_FreePreparsedData(pp)
    finally:
        kernel32.CloseHandle(h)
    return dev


def enumerate_hid(only=None):
    """枚举所有 HID 集合。only 可传 {(vid,pid)} 过滤。"""
    out = []
    g = GUID_DEVINTERFACE_HID
    hdev = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(g), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if hdev == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        idx = 0
        while True:
            did = SP_DEVICE_INTERFACE_DATA()
            did.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
            if not setupapi.SetupDiEnumDeviceInterfaces(
                    hdev, None, ctypes.byref(g), idx, ctypes.byref(did)):
                break
            idx += 1
            need = wt.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, ctypes.byref(did), None, 0, ctypes.byref(need), None)
            if need.value <= 0:
                continue
            buf = ctypes.create_string_buffer(need.value)
            detail = ctypes.cast(
                buf, ctypes.POINTER(SP_DEVICE_INTERFACE_DETAIL_DATA_W))
            detail.contents.cbSize = ctypes.sizeof(
                SP_DEVICE_INTERFACE_DETAIL_DATA_W)
            if not setupapi.SetupDiGetDeviceInterfaceDetailW(
                    hdev, ctypes.byref(did), detail, need.value,
                    ctypes.byref(need), None):
                continue
            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            dev = Device(path=path, vid=0, pid=0, version=0, product="",
                         manufacturer="", usage_page=0, usage=0,
                         input_len=0, feature_len=0, output_len=0)
            try:
                query(dev)
            except OSError:
                continue
            if dev.vid == 0:
                continue
            if only and (dev.vid, dev.pid) not in only:
                continue
            out.append(dev)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)
    out.sort(key=lambda d: (d.vid, d.pid, d.usage_page, d.usage))
    return out


# ---------------------------------------------------------------- 报文
def get_feature(path, report_id, length=None):
    """读特征报文。失败返回 None。不写设备，安全。"""
    try:
        h = open_path(path)
    except OSError:
        return None
    try:
        if not length:
            d = query(Device(path=path))
            length = d.feature_len
        if not length:
            return None
        buf = (ctypes.c_ubyte * length)()
        buf[0] = report_id
        if hid.HidD_GetFeature(h, buf, length):
            return bytes(buf)
        return None
    finally:
        kernel32.CloseHandle(h)


def set_feature(path, data, length=None):
    """写特征报文（雷蛇那种 90 字节 feature report 用的）。失败返回 False。

    优先 HidD_SetFeature；那台设备不认的话退回 WriteFile（报文首字节当 report id）。
    """
    length = length or len(data)
    try:
        h = open_path(path, read=True)
    except OSError:
        return False
    try:
        buf = (ctypes.c_ubyte * length)()
        buf[:len(data)] = data
        if hid.HidD_SetFeature(h, buf, length):
            return True
        written = ctypes.c_ulong(0)
        ok = kernel32.WriteFile(h, buf, length, ctypes.byref(written), None)
        return bool(ok)
    finally:
        kernel32.CloseHandle(h)


def get_input_report(path, length=None, report_id=0):
    """零权限读集合最后一次输入报文。比抢占读句柄安全，且不受系统独占影响。"""
    try:
        h = open_path(path)
    except OSError:
        return None
    try:
        if not length:
            d = query(Device(path=path))
            length = d.input_len
        if not length:
            return None
        buf = (ctypes.c_ubyte * length)()
        buf[0] = report_id
        if hid.HidD_GetInputReport(h, buf, length):
            return bytes(buf)
        return None
    finally:
        kernel32.CloseHandle(h)


def drain_input(path, max_reports, timeout_ms=100, deadline=None):
    """只读读取输入报文批次（重叠 IO）。返回 [(report_id, bytes), ...]。"""
    h = open_path(path, read=True, overlapped=True)
    results = []
    try:
        hid.HidD_SetNumInputBuffers(h, 128)
        d = query(Device(path=path))
        buflen = d.input_len or 64
        buf = (ctypes.c_ubyte * max(buflen, 64))()
        nread = wt.DWORD(0)
        while len(results) < max_reports:
            if deadline and __import__("time").time() > deadline:
                break
            ev = kernel32.CreateEventW(None, True, False, None)
            ov = OVERLAPPED()
            ov.hEvent = ev
            ok = kernel32.ReadFile(h, buf, buflen, ctypes.byref(nread),
                                   ctypes.byref(ov))
            err = ctypes.get_last_error()
            got = 0
            if ok:
                got = nread.value
            elif err == ERROR_IO_PENDING:
                rc = kernel32.WaitForSingleObject(ev, timeout_ms)
                if rc == WAIT_OBJECT_0:
                    if kernel32.GetOverlappedResult(
                            h, ctypes.byref(ov), ctypes.byref(nread), False):
                        got = nread.value
                else:
                    kernel32.CancelIo(h)
                    kernel32.WaitForSingleObject(ev, 50)
            kernel32.CloseHandle(ev)
            if got:
                data = bytes(buf[:got])
                results.append((data[0], data[1:got]))
            elif not ok and err != ERROR_IO_PENDING:
                break
    finally:
        kernel32.CloseHandle(h)
    return results
