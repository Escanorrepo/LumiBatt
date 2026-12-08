"""设备树属性查询（CfgMgr32）：只读，不打开设备、不占句柄。

Windows 自己已经把配对蓝牙设备的电量、连接状态、友好名放在设备属性里，
这里按 BatteryHub 的 SystemBatteries.cs 同一套调用读出来：
CM_Get_Device_ID_ListW 按类枚举节点，CM_Get_DevNode_PropertyW 按 GUID+PID 取值。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import uuid

_cfg = ctypes.WinDLL("cfgmgr32", use_last_error=True)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD),
                ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wt.DWORD)]


def _guid(text):
    """{xxxxxxxx-....} → GUID 结构（bytes_le 与 Windows 的内存布局一致）。"""
    raw = uuid.UUID(text).bytes_le
    out = GUID()
    ctypes.memmove(ctypes.byref(out), raw, 16)
    return out


_cfg.CM_Get_Device_ID_List_SizeW.argtypes = [
    ctypes.POINTER(wt.ULONG), wt.LPCWSTR, wt.ULONG]
_cfg.CM_Get_Device_ID_List_SizeW.restype = wt.ULONG
_cfg.CM_Get_Device_ID_ListW.argtypes = [
    wt.LPCWSTR, wt.LPWSTR, wt.ULONG, wt.ULONG]
_cfg.CM_Get_Device_ID_ListW.restype = wt.ULONG
_cfg.CM_Locate_DevNodeW.argtypes = [
    ctypes.POINTER(wt.ULONG), wt.LPCWSTR, wt.ULONG]
_cfg.CM_Locate_DevNodeW.restype = wt.ULONG
_cfg.CM_Get_DevNode_PropertyW.argtypes = [
    wt.ULONG, ctypes.POINTER(PropertyKey), ctypes.POINTER(wt.ULONG),
    ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wt.ULONG), wt.ULONG]
_cfg.CM_Get_DevNode_PropertyW.restype = wt.ULONG

_FILTER_PRESENT = 0x100
_FILTER_CLASS = 0x200


def device_ids(class_guid, present_only=True):
    """按设备类 GUID 列出节点实例 ID（只列当前在位的，插拔后自然变化）。"""
    flags = _FILTER_CLASS | (_FILTER_PRESENT if present_only else 0)
    size = wt.ULONG()
    if _cfg.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), class_guid,
                                        flags) != 0 or size.value <= 1:
        return []
    buf = ctypes.create_unicode_buffer(size.value)
    if _cfg.CM_Get_Device_ID_ListW(class_guid, buf, size.value, flags) != 0:
        return []
    raw = ctypes.string_at(ctypes.addressof(buf), size.value * 2)
    text = raw.decode("utf-16-le", errors="ignore")
    return [x for x in text.split("\0") if x]


def locate(dev_id):
    """实例 ID → 设备节点句柄（DWORD）。失败返回 None。"""
    node = wt.ULONG()
    if _cfg.CM_Locate_DevNodeW(ctypes.byref(node), dev_id, 0) != 0:
        return None
    return node.value


def node_prop(node, fmtid, pid):
    """读一个属性，返回 bytes；没有就返回 None。"""
    key = PropertyKey(_guid(fmtid), int(pid))
    kind = wt.ULONG()
    size = wt.ULONG(1024)
    buf = (ctypes.c_ubyte * 1024)()
    if _cfg.CM_Get_DevNode_PropertyW(node, ctypes.byref(key),
                                     ctypes.byref(kind), buf,
                                     ctypes.byref(size), 0) != 0:
        return None
    return bytes(buf[:size.value])


def dev_prop(dev_id, fmtid, pid):
    node = locate(dev_id)
    if node is None:
        return None
    return node_prop(node, fmtid, pid)


def text(value):
    if not value:
        return ""
    return value.decode("utf-16-le", errors="ignore").rstrip("\0").strip()


def first_byte(value):
    return value[0] if value else None
