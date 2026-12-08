"""Windows 已经知道的电量：配对蓝牙设备 + BLE 标准电池服务。

照抄 BatteryHub 的两个官方口径实现（MIT）：
  * SystemBatteries.cs —— 蓝牙设备/耳机的电量就放在设备属性里
    （DEVPKEY {104EA319-6EE2-4701-BD47-8DDBF425BBE5},2），
    用 CfgMgr32 直接读，毫秒级、不建立连接、不唤醒设备；
  * BleBatteries.cs —— 有些 BLE 鼠标有标准 Battery Service（0x180F），
    Windows 却没把电量挂到设备上，这时才用 bleak 读一次 0x2A19。

原则不变：读得到才出现，读不到就不出现，绝不编数字。
"""
from __future__ import annotations

import re
import threading
import time

from app.core.device import Reading
from app.providers.base import Provider
from app.win32 import devprops
from ..core import diag

BLUETOOTH_CLASS = "{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}"
SYSTEM_CLASS = "{4d36e97d-e325-11ce-bfc1-08002be10318}"
KEYBOARD_CLASS = "{4d36e96b-e325-11ce-bfc1-08002be10318}"
MOUSE_CLASS = "{4d36e96f-e325-11ce-bfc1-08002be10318}"
MEDIA_CLASS = "{4d36e96c-e325-11ce-bfc1-08002be10318}"

BATTERY = ("104EA319-6EE2-4701-BD47-8DDBF425BBE5", 2)
CONNECTED = ("83DA6326-97A6-4088-9453-A1923F573B29", 15)
NAME = ("b725f130-47ef-101a-a5f1-02608c9eebac", 10)
CONTAINER = ("8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c", 2)

_DEV_RE = re.compile(r"^BTHENUM\\DEV_([0-9A-F]{12})\\", re.I)
_BLE_RE = re.compile(r"^BTHLE\\DEV_([0-9A-F]{12})\\", re.I)
_SYS_MAC_RE = re.compile(r"&([0-9A-F]{12})_C[0-9A-F]+$", re.I)
_PHONE_RE = re.compile(
    r"iphone|ipad|ipod|smartphone|\bphone\b|手机|macbook|galaxy|pixel"
    r"|android|平板", re.I)
_AUDIO_RE = re.compile(
    r"headset|headphone|earbud|buds|airpods|耳机|耳麦|音箱|speaker|soundbar|音响",
    re.I)
# 手柄的名字：DualSense / DualShock 在 Windows 里统一叫 "Wireless Controller"，
# Xbox 是 "Xbox Wireless Controller"，国产多为 8BitDo / 北通 / 飞智
_PAD_RE = re.compile(
    r"dualsense|dualshock|wireless controller|xbox|gamepad|joystick|"
    r"controller|手柄|joy-?con|8bitdo|pro controller|betop|北通|飞智", re.I)

CACHE = {}          # id -> {"pct", "connected", "name", "kind", "bus", "mac"}
_BLE = {}           # mac -> (level, ts)
_BLE_TTL = 180      # 秒：同一只 BLE 鼠标 3 分钟内不重复连（连接会唤醒它）
_LOCK = threading.Lock()
_QUEUE = []         # 等着读 0x2A19 的 mac
_INFLIGHT = set()


def _container_mask():
    """容器 ID → 这台物理设备被 Windows 认成了什么（键盘/鼠标/音频）。"""
    mask = {}
    for class_guid, bit in ((KEYBOARD_CLASS, 1), (MOUSE_CLASS, 2),
                            (MEDIA_CLASS, 4)):
        try:
            ids = devprops.device_ids(class_guid)
        except OSError:
            continue
        for dev_id in ids:
            node = devprops.locate(dev_id)
            if node is None:
                continue
            value = devprops.node_prop(node, CONTAINER[0], CONTAINER[1])
            if value and len(value) == 16:
                mask[value] = mask.get(value, 0) | bit
    return mask


def _mask_of(node, mask):
    value = devprops.node_prop(node, CONTAINER[0], CONTAINER[1])
    if not value or len(value) != 16:
        return 0
    return mask.get(value, 0)


def _kind_of(name, mask):
    """给四个页签认设备：键盘 / 鼠标 / 耳机（含音箱）/ 手柄。"""
    text = name or ""
    # 手柄先认：不少手柄的 HID 描述符同时挂着鼠标集合，按 mask 会误判成鼠标
    if _PAD_RE.search(text):
        return "pad"
    if mask == 1:
        return "kb"
    if mask == 2:
        return "mouse"
    if mask & 4 and not (mask & 3):
        return "hs"
    if _AUDIO_RE.search(text):
        return "hs"
    if re.search(r"keyboard|键盘|keychron", text, re.I):
        return "kb"
    if re.search(r"mouse|鼠标", text, re.I):
        return "mouse"
    return None


def _battery(node):
    value = devprops.node_prop(node, BATTERY[0], BATTERY[1])
    if not value:
        return None
    level = value[0]
    return level if 0 <= level <= 100 else None


def _connected(node):
    value = devprops.node_prop(node, CONNECTED[0], CONNECTED[1])
    return True if value is None else value[0] != 0


def _name(node):
    return devprops.text(devprops.node_prop(node, NAME[0], NAME[1]))


def _add(entries, dev_id, mac, name, kind, pct, connected, bus):
    entries.append({
        "id": dev_id,
        "mac": mac,
        "name": name or "蓝牙设备",
        "kind": kind,
        "bus": bus,
        "pct": pct,
        "connected": connected,
    })


def _scan_bluetooth(entries):
    kinds = _container_mask()
    devices = {}                 # mac -> 设备节点（经典蓝牙设备节点）
    ble_nodes = []               # 没有 Windows 电量的 BLE 节点，等 bleak 读

    for dev_id in devprops.device_ids(BLUETOOTH_CLASS):
        node = devprops.locate(dev_id)
        if node is None:
            continue
        m = _DEV_RE.match(dev_id)
        b = _BLE_RE.match(dev_id)
        if m:
            mac = m.group(1).upper()
            devices[mac] = node
        elif b:
            mac = b.group(1).upper()
        else:
            continue

        name = _name(node)
        if _PHONE_RE.search(name or "") and not _AUDIO_RE.search(name or ""):
            continue                  # 手机不是外设：不上面板，也不去连它（Buds 除外）
        pct = _battery(node)
        kind = _kind_of(name, _mask_of(node, kinds))
        if kind is None:
            continue
        if pct is not None:
            _add(entries, "bt:" + mac, mac, name, kind, pct,
                 _connected(node), "bt")
        elif b:
            cached = _BLE.get(mac)
            if cached and time.time() - cached[1] < _BLE_TTL:
                _add(entries, "ble:" + mac, mac, name, kind, cached[0],
                     True, "ble")
            else:
                ble_nodes.append((mac, name, kind))
        elif kind == "hs":
            # 连着、但系统不给电量的蓝牙音响/耳机（经典 A2DP 大多如此）：
            # 只报"连着"，面板出一张"蓝牙 / 无电量上报"的卡；断开时
            # _connected 为假，这条不进结果，卡片自动消失。
            if _connected(node):
                _add(entries, "bt:" + mac, mac, name, kind, None, True, "bt")

    # 经典耳机：电量挂在 Hands-Free 服务节点上，名字和连接状态要从设备节点取
    for dev_id in devprops.device_ids(SYSTEM_CLASS):
        if not dev_id.upper().startswith("BTHENUM\\"):
            continue
        node = devprops.locate(dev_id)
        if node is None:
            continue
        mac_match = _SYS_MAC_RE.search(dev_id)
        if not mac_match:
            continue
        mac = mac_match.group(1).upper()
        device = devices.get(mac)
        if device is None or _battery(device) is not None:
            continue                  # 设备节点已经报过，别重复
        pct = _battery(node)
        if pct is None:
            continue
        name = _name(device) or _name(node)
        if _PHONE_RE.search(name or "") and not _AUDIO_RE.search(name or ""):
            continue
        kind = _kind_of(name, _mask_of(device, kinds))
        if kind is None:
            continue
        _add(entries, "bt:" + mac, mac, name, kind, pct,
             _connected(device), "bt")

    if ble_nodes:
        with _LOCK:
            for mac, name, kind in ble_nodes:
                if mac in _INFLIGHT:
                    continue
                _QUEUE.append((mac, name, kind))
                _INFLIGHT.add(mac)
    return entries


def scan():
    """快速扫一遍（毫秒级）：蓝牙属性 + 之前 BLE 读到的缓存。"""
    entries = []
    try:
        _scan_bluetooth(entries)
    except OSError as exc:
        diag.note("bt.scan", "蓝牙属性扫描失败", exc)
    fresh = {}
    for item in entries:
        fresh[item["id"]] = item
    # 保留还在 TTL 内的 BLE 缓存，免得一次没扫到就把卡片抹掉
    for mac, (level, ts) in list(_BLE.items()):
        if time.time() - ts >= _BLE_TTL:
            continue
        dev_id = "ble:" + mac
        if dev_id in fresh:
            continue
        old = CACHE.get(dev_id)
        if old:
            item = dict(old)
            item["pct"] = level
            fresh[dev_id] = item
    CACHE.clear()
    CACHE.update(fresh)
    return entries


def kick_pending(log=None):
    """把排队的 BLE 设备丢给后台线程去读，不阻塞界面。"""
    with _LOCK:
        queue = list(_QUEUE)
        _QUEUE.clear()
    if not queue:
        return

    def work():
        for mac, name, kind in queue:
            level = _read_ble(mac)
            if level is not None:
                _BLE[mac] = (level, time.time())
                if log:
                    log(f"BLE 读到 {name}：{level}%")
            elif log:
                log(f"BLE 没读到 {name}（不支持 0x180F 或不在范围内）")
            with _LOCK:
                _INFLIGHT.discard(mac)

    threading.Thread(target=work, name="ble-read", daemon=True).start()


async def _level_from_client(client):
    """已连上的客户端里找 0x180F / 0x2A19，读第一个字节。"""
    for svc in client.services:
        uuid = str(svc.uuid).lower()
        if not uuid.startswith("0000180f"):
            continue
        for char in svc.characteristics:
            if not str(char.uuid).lower().startswith("00002a19"):
                continue
            data = await client.read_gatt_char(char)
            return int(data[0]) if data else None
    return None


def _read_ble(mac, timeout=5.0):
    """读标准 Battery Service 的 0x2A19，只读、不独占。失败返回 None。"""
    try:
        from bleak import BleakClient
    except Exception:
        return None
    addr = ":".join(mac[i:i + 2] for i in range(0, 12, 2))

    async def run():
        client = BleakClient(addr, timeout=timeout)
        try:
            await client.connect()
        except Exception:
            return None
        try:
            return await _level_from_client(client)
        except Exception:
            return None
        finally:
            try:
                await client.disconnect()
            except Exception as exc:
                diag.note("bt.disconnect", "BLE 断开失败", exc)

    try:
        # 只有真要连 BLE 才导入 asyncio：启动时它要占 ~50ms，而九成时间用不上
        import asyncio
        return asyncio.run(run())
    except Exception:
        return None


class SystemProvider(Provider):
    """虚拟设备：读数来自 scan() 的缓存，没有句柄、没有协议。"""

    name = "system"
    device_id = ""

    def read(self):
        item = CACHE.get(self.device_id)
        if not item or item.get("pct") is None:
            return None
        if not item.get("connected", True):
            return None
        return Reading(item["pct"], None, item["bus"], item.get("name", ""))
