"""ATK / Compx 2.4G 接收器 HID 协议。

两套通道并存，用途不同：

* 电量通道 ``usage_page = 0xFF02``，输入/输出报均 17 字节，报告 ID ``0x08``，
  载荷 16 字节且**校验和（低 8 位）恒为 0x4D**；查询电量用命令字 ``0x04``。
  应答中 ``[5]`` 为电量百分比、``[7..8]`` 为电压毫伏（大端）。
* 控制数据通道 ``usage_page = 0xFF06``，输出报 49 字节（报告 ID 0x09、载荷 48），
  承载 32 字节命令帧（``[0]`` 命令号、``[1]`` 类型 0x80 写 / 0x81 读、``[2]`` 长度）。
  该通道在 X1 PRO MAX 上未得到应答，保留备用。

协议来源：ATK HUB 前端代码与开源实现 noosxe/atk-tool、Techxey/atk-mouse-battery。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import queue
import threading
import time
from dataclasses import dataclass
from enum import IntEnum

from app.win32 import hid

LOGGER = logging.getLogger(__name__)

BATTERY_USAGE_PAGE = 0xFF02
BATTERY_REPORT_ID = 0x08
BATTERY_PAYLOAD_SIZE = 16
BATTERY_CHECKSUM = 0x4D
BATTERY_QUERY_CMD = 0x04
IDENTITY_QUERY_CMD = 0x10      # GetMouseCIDMID：回 CID + MID，型号靠 MID 认

CONTROL_USAGE_PAGE = 0xFF06
CONTROL_REPORT_ID = 0x09      # 49 字节输出报（id + 48 载荷）
FRAME_SIZE = 32
DEFAULT_TIMEOUT = 0.45
MAX_RETRIES = 2


class AtkProtocolError(RuntimeError):
    """通道打不开、写失败、超时或应答不合法。"""


# ---------------------------------------------------------------- 电量协议
def build_frame(cmd: int, data: bytes = b"") -> bytes:
    """通用 17 字节帧：报告 ID + 16 字节载荷（[0] 命令字、末字节补校验）。
    校验规则是“16 字节之和的低 8 位恒为 0x4D”，各命令通用。"""
    payload = bytearray(BATTERY_PAYLOAD_SIZE)
    payload[0] = cmd
    if data:
        payload[1:1 + min(len(data), BATTERY_PAYLOAD_SIZE - 2)] = \
            data[:BATTERY_PAYLOAD_SIZE - 2]
    payload[-1] = (BATTERY_CHECKSUM - sum(payload[:-1])) & 0xFF
    return bytes([BATTERY_REPORT_ID]) + bytes(payload)


def build_battery_query() -> bytes:
    """构造电量查询报（含报告 ID）。"""
    return build_frame(BATTERY_QUERY_CMD)


def is_battery_reply(report: bytes) -> bool:
    """一帧电量应答必须同时对上报告 ID 和命令字。

    只按报告 ID 匹配会把同通道的型号应答、上一轮迟到的帧也算进来；
    BatteryStatus.parse 虽然会再校验命令字，但那时已经“匹配成功”，
    真正想要的下一帧反而被丢掉了。
    """
    return (len(report) >= 2
            and report[0] == BATTERY_REPORT_ID
            and report[1] == BATTERY_QUERY_CMD)


def is_identity_reply(report: bytes) -> bool:
    """一帧型号应答：报告 ID 0x08 + 命令字 0x10。"""
    return (len(report) >= 2
            and report[0] == BATTERY_REPORT_ID
            and report[1] == IDENTITY_QUERY_CMD)


def checksum_ok(payload: bytes) -> bool:
    return len(payload) == BATTERY_PAYLOAD_SIZE and \
        sum(payload) & 0xFF == BATTERY_CHECKSUM


@dataclass(frozen=True)
class BatteryStatus:
    """一次电量应答的结果。"""

    percent: int
    millivolt: int
    charging: bool

    @property
    def voltage(self) -> float:
        return self.millivolt / 1000.0

    @classmethod
    def parse(cls, report: bytes) -> "BatteryStatus":
        if len(report) < 9:
            raise AtkProtocolError(f"应答过短：{len(report)} 字节")
        payload = report[1:] if report[0] == BATTERY_REPORT_ID else report
        if not checksum_ok(payload):
            raise AtkProtocolError(f"应答校验失败：{report.hex(' ')}")
        if payload[0] != BATTERY_QUERY_CMD:
            raise AtkProtocolError(f"应答命令字不符：{payload[0]:#04x}")
        percent = payload[5]
        charging = payload[6] != 0        # 实测：插线 0x01、无线 0x00
        millivolt = payload[7] << 8 | payload[8]
        if not 0 <= percent <= 100:
            raise AtkProtocolError(f"电量越界：{percent}")
        return cls(percent=percent, millivolt=millivolt, charging=charging)


# ---------------------------------------------------------------- 身份
@dataclass(frozen=True)
class Identity:
    """GetMouseCIDMID(0x10) 的应答：厂商 ID + 型号 ID。

    X1 PRO MAX 实测 ``08 10 00 00 00 03 02 27 2c ...``：cid=0x0302、mid=0x272C。
    型号名字不在固件里（整条通道都没有 ASCII），要靠 MID 查表，
    和 ATK HUB 网页驱动的做法一样：表在 app/core/models.py。
    """

    cid: int
    mid: int

    @classmethod
    def parse(cls, report: bytes) -> "Identity":
        if len(report) < 9:
            raise AtkProtocolError(f"应答过短：{len(report)} 字节")
        payload = report[1:] if report[0] == BATTERY_REPORT_ID else report
        if not checksum_ok(payload):
            raise AtkProtocolError(f"应答校验失败：{report.hex(' ')}")
        if payload[0] != IDENTITY_QUERY_CMD:
            raise AtkProtocolError(f"应答命令字不符：{payload[0]:#04x}")
        return cls(cid=payload[4] << 8 | payload[5],
                   mid=payload[6] << 8 | payload[7])


def read_identity(device: hid.Device, *,
                  timeout: float = DEFAULT_TIMEOUT) -> Identity:
    with HidReportChannel(device, report_id=BATTERY_REPORT_ID,
                          buffer_size=BATTERY_PAYLOAD_SIZE + 1,
                          timeout=timeout) as channel:
        reply = channel.transact(
            build_frame(IDENTITY_QUERY_CMD),
            match=is_identity_reply)
    return Identity.parse(reply)


# ---------------------------------------------------------------- 控制数据协议
class CommandId(IntEnum):
    CONTROL_DATA = 1
    CONTROL_PERFORMANCE = 2
    CONTROL_DPI = 3


class DataType(IntEnum):
    SET = 0x80
    GET = 0x81


@dataclass(frozen=True)
class ControlData:
    dpi_level: int
    battery_level: int
    battery_charge: int
    mouse_version: int
    dongle_version: int
    onboard: int
    report_rate: int
    boot_flag: int
    connect_type: int
    mouse_mid: int

    @classmethod
    def parse(cls, payload: bytes) -> "ControlData":
        if len(payload) < 14:
            raise AtkProtocolError(f"控制数据长度不足：{len(payload)}")
        return cls(
            dpi_level=payload[1], battery_level=payload[2],
            battery_charge=payload[3], mouse_version=payload[4],
            dongle_version=payload[5], onboard=payload[6],
            report_rate=payload[8], boot_flag=payload[10],
            connect_type=payload[12], mouse_mid=payload[13],
        )

    @property
    def is_online(self) -> bool:
        return self.battery_charge != 2


def build_get_control_data(request_id: int = 0) -> bytes:
    frame = bytearray(FRAME_SIZE)
    frame[0] = int(CommandId.CONTROL_DATA)
    frame[1] = int(DataType.GET)
    frame[2] = 14
    frame[5] = request_id & 0xFF
    frame[6] = request_id >> 8 & 0xFF
    return bytes(frame)


# ---------------------------------------------------------------- 通道
class HidReportChannel:
    """厂商 HID 集合上的重叠 I/O 通道。"""

    def __init__(self, device: hid.Device, *, report_id: int,
                 buffer_size: int | None = None,
                 timeout: float = DEFAULT_TIMEOUT,
                 retries: int = MAX_RETRIES) -> None:
        self._device = device
        self._report_id = report_id
        self._buffer_size = buffer_size or device.output_len or 0
        self._timeout = timeout
        self._retries = max(1, retries)
        self._handle: int | None = None
        # 常驻读线程：以前每次 transact 都新建一个线程（5 秒一轮，一天一万多个），
        # 线程创建/销毁比一次 HID 往返还贵。改成通道活着线程就活着，
        # 用 go/halt 两个事件开合读窗口；不 transact 时线程完全睡着，不空转。
        self._inbox: "queue.Queue[bytes]" = queue.Queue()
        self._go = threading.Event()
        self._halt = threading.Event()
        self._quit = threading.Event()
        self._idle = threading.Event()
        self._idle.set()               # 读线程初始就在等 go，算是空闲
        self._reader: threading.Thread | None = None

    @property
    def report_id(self) -> int:
        return self._report_id

    @property
    def buffer_size(self) -> int:
        return self._buffer_size

    def __enter__(self) -> "HidReportChannel":
        self.open()
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def open(self) -> None:
        if self._handle is not None:
            return
        handle = hid.kernel32.CreateFileW(
            self._device.path,
            hid.GENERIC_READ | hid.GENERIC_WRITE,
            hid.FILE_SHARE_READ | hid.FILE_SHARE_WRITE,
            None, hid.OPEN_EXISTING, hid.FILE_FLAG_OVERLAPPED, None)
        if handle in (None, hid.INVALID_HANDLE_VALUE, 0xFFFFFFFFFFFFFFFF):
            raise AtkProtocolError(
                f"打开集合失败（错误码 {ctypes.get_last_error()}）")
        self._handle = handle

    def close(self) -> None:
        if self._reader is not None:
            self._quit.set()
            self._go.set()
            # 先叫停挂起的 ReadFile，再关句柄；否则读线程可能卡到超时才退
            cancel = getattr(hid.kernel32, "CancelIoEx", None)
            if self._handle is not None and cancel is not None:
                cancel(self._handle, None)
            self._reader.join(timeout=0.4)
            self._reader = None
        if self._handle is not None:
            hid.kernel32.CloseHandle(self._handle)
            self._handle = None
        while True:
            try:
                self._inbox.get_nowait()
            except queue.Empty:
                break

    # ------------------------------------------------------------ 底层 I/O

    def _reap(self, overlapped, transferred) -> bool:
        """取消后必须回收这一次 I/O，否则驱动会写已释放的 OVERLAPPED。"""
        ok = hid.kernel32.GetOverlappedResult(
            self._handle, ctypes.byref(overlapped),
            ctypes.byref(transferred), True)
        return bool(ok)

    def _abort(self, event, overlapped, transferred) -> None:
        hid.kernel32.CancelIo(self._handle)
        self._reap(overlapped, transferred)
        hid.kernel32.CloseHandle(event)

    def _write_once(self, buf: bytes) -> bool:
        if self._handle is None:
            raise AtkProtocolError("通道未打开")
        event = hid.kernel32.CreateEventW(None, True, False, None)
        overlapped = hid.OVERLAPPED()
        overlapped.hEvent = event
        written = wt.DWORD(0)
        data = (ctypes.c_ubyte * len(buf))(*buf)
        ok = hid.kernel32.WriteFile(self._handle, data, len(buf),
                                    ctypes.byref(written),
                                    ctypes.byref(overlapped))
        if not ok:
            if ctypes.get_last_error() != hid.ERROR_IO_PENDING:
                hid.kernel32.CloseHandle(event)
                return False
            if hid.kernel32.WaitForSingleObject(
                    event, int(self._timeout * 1000)) != hid.WAIT_OBJECT_0:
                self._abort(event, overlapped, written)
                return False
            ok = bool(hid.kernel32.GetOverlappedResult(
                self._handle, ctypes.byref(overlapped),
                ctypes.byref(written), False))
        hid.kernel32.CloseHandle(event)
        return ok and written.value == len(buf)

    def _read_once(self, timeout: float) -> bytes | None:
        if self._handle is None:
            raise AtkProtocolError("通道未打开")
        size = self._device.input_len or 64
        event = hid.kernel32.CreateEventW(None, True, False, None)
        overlapped = hid.OVERLAPPED()
        overlapped.hEvent = event
        read = wt.DWORD(0)
        buf = (ctypes.c_ubyte * max(size, 64))()
        ok = hid.kernel32.ReadFile(self._handle, buf, size,
                                   ctypes.byref(read),
                                   ctypes.byref(overlapped))
        if not ok:
            if ctypes.get_last_error() != hid.ERROR_IO_PENDING:
                hid.kernel32.CloseHandle(event)
                return None
            if hid.kernel32.WaitForSingleObject(
                    event, max(1, int(timeout * 1000))) != hid.WAIT_OBJECT_0:
                self._abort(event, overlapped, read)
                return None
            if not hid.kernel32.GetOverlappedResult(
                    self._handle, ctypes.byref(overlapped),
                    ctypes.byref(read), False):
                hid.kernel32.CloseHandle(event)
                return None
        hid.kernel32.CloseHandle(event)
        return bytes(buf[:read.value]) or None

    # ------------------------------------------------------------ 请求/应答
    def _ensure_reader(self) -> None:
        if self._reader is not None and self._reader.is_alive():
            return
        self._quit.clear()
        self._reader = threading.Thread(target=self._reader_loop,
                                        name="atk-hid-reader", daemon=True)
        self._reader.start()

    def transact(self, buf: bytes, *, match=None,
                 timeout: float | None = None) -> bytes:
        """写出并等待满足 ``match`` 的应答（常驻读线程负责收）。

        ``timeout`` 为单次覆盖；不传时沿用通道创建时的 ``self._timeout``。
        """
        self._ensure_reader()
        # 等上一轮读线程真正退出读窗口，再清队列：否则它的迟到帧可能
        # 刚好落在“清空”之后，被当成本轮应答。空闲时这一步 0 开销。
        self._idle.wait(0.2)
        # 上一轮可能在队列里留了迟到帧；先清掉，别把旧电量当这次应答
        while True:
            try:
                self._inbox.get_nowait()
            except queue.Empty:
                break
        self._halt.clear()
        self._go.set()
        wait_sec = self._timeout if timeout is None else max(0.01, timeout)
        try:
            for attempt in range(1, self._retries + 1):
                if not self._write_once(buf):
                    raise AtkProtocolError("写输出报失败")
                deadline = time.monotonic() + wait_sec
                while time.monotonic() < deadline:
                    try:
                        reply = self._inbox.get(
                            timeout=max(0.01, deadline - time.monotonic()))
                    except queue.Empty:
                        break
                    if match is None or match(reply):
                        return reply
                    LOGGER.debug("忽略不匹配应答：%s", reply.hex(" "))
                LOGGER.debug("第 %d 次询问无应答", attempt)
            raise AtkProtocolError("接收器无应答")
        finally:
            self._halt.set()
            # 不用 join：读线程退出这一轮后会停在 go.wait() 上，下次直接用。
            # 以前每次 join(0.02) + 新建线程，一天下来白烧一万多次线程创建。

    def _reader_loop(self) -> None:
        while not self._quit.is_set():
            if not self._go.wait(0.5):
                continue
            self._go.clear()
            self._idle.clear()
            try:
                while not self._halt.is_set() and not self._quit.is_set():
                    try:
                        data = self._read_once(0.008)
                    except AtkProtocolError:
                        return
                    if data:
                        self._inbox.put(data)
            finally:
                self._idle.set()


# ---------------------------------------------------------------- 对外入口
def find_device(vid: int, pid: int, usage_page: int) -> hid.Device:
    for device in hid.enumerate_hid(only={(vid, pid)}):
        if device.usage_page == usage_page:
            return device
    raise AtkProtocolError(f"{vid:04X}:{pid:04X} 缺少集合 {usage_page:#06x}")


def find_battery_device(vid: int, pid: int) -> hid.Device:
    return find_device(vid, pid, BATTERY_USAGE_PAGE)


def read_battery(device: hid.Device, *,
                 timeout: float = DEFAULT_TIMEOUT) -> BatteryStatus:
    """读取真实电量与电压。device 需为电量集合（0xFF02）。"""
    with HidReportChannel(device, report_id=BATTERY_REPORT_ID,
                          buffer_size=BATTERY_PAYLOAD_SIZE + 1,
                          timeout=timeout) as channel:
        reply = channel.transact(
            build_battery_query(),
            match=is_battery_reply)
    return BatteryStatus.parse(reply)


def read_control_data(device: hid.Device, *,
                      timeout: float = DEFAULT_TIMEOUT) -> ControlData:
    """读取控制数据（备用通道，X1 PRO MAX 上未得到应答）。"""
    with HidReportChannel(device, report_id=CONTROL_REPORT_ID,
                          buffer_size=device.output_len,
                          timeout=timeout) as channel:
        payload = bytearray(channel.buffer_size)
        payload[0] = channel.report_id
        payload[1:FRAME_SIZE + 1] = build_get_control_data(0)
        reply = channel.transact(bytes(payload))
    return ControlData.parse(reply[2:])
