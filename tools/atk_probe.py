# -*- coding: utf-8 -*-
"""ATK 接收器协议调试器（唯一的厂商通道入口，替代早期 tx_*.py 试探脚本）。

用法::

    python tools\\atk_probe.py info
    python tools\\atk_probe.py battery
    python tools\\atk_probe.py raw --cmd 1 --type 0x81 --length 14 --hex
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.providers import atk_proto  # noqa: E402
from app.win32 import hid  # noqa: E402

VID, PID = 0x373B, 0x101B


def cmd_info(_args) -> int:
    for device in hid.enumerate_hid(only={(VID, PID)}):
        print(f"{device.usage_page:#06x} usage={device.usage:#06x} "
              f"in={device.input_len} out={device.output_len} "
              f"feat={device.feature_len}")
    return 0


def cmd_battery(args) -> int:
    device = atk_proto.find_battery_device(VID, PID)
    status = atk_proto.read_battery(device, timeout=args.timeout)
    state = "充电中" if status.charging else "放电中"
    print(f"电量 {status.percent}%  电压 {status.voltage:.3f}V "
          f"({status.millivolt} mV)  {state}")
    return 0


def cmd_capture(args) -> int:
    """静默抓取各集合的输入报文，验证读路径是否可用。"""
    import threading
    import time

    devices = list(hid.enumerate_hid(only={(VID, PID)}))
    counters: dict[str, int] = {}
    samples: dict[str, str] = {}
    stop = threading.Event()

    def worker(device) -> None:
        key = f"{device.usage_page:#06x}/{device.usage:#04x}"
        while not stop.is_set():
            for rid, payload in (hid.drain_input(device.path, 8,
                                                 timeout_ms=120,
                                                 deadline=time.time() + 0.4)
                                 or []):
                counters[key] = counters.get(key, 0) + 1
                samples.setdefault(key, f"rid={rid:#04x} {payload.hex(' ')}")

    threads = [threading.Thread(target=worker, args=(d,), daemon=True)
               for d in devices]
    for thread in threads:
        thread.start()
    time.sleep(args.seconds)
    stop.set()
    for thread in threads:
        thread.join(1.0)

    for device in devices:
        key = f"{device.usage_page:#06x}/{device.usage:#04x}"
        print(f"{key} in={device.input_len:<3} 报文={counters.get(key, 0):<4} "
              f"{samples.get(key, '')}")
    return 0


def cmd_watch(args) -> int:
    """连续采样电量应答，观察插拔数据线时的字节变化。"""
    import time

    device = atk_proto.find_device(VID, PID, atk_proto.BATTERY_USAGE_PAGE)
    last = None
    end = time.monotonic() + args.seconds
    with atk_proto.HidReportChannel(
            device, report_id=atk_proto.BATTERY_REPORT_ID,
            buffer_size=atk_proto.BATTERY_PAYLOAD_SIZE + 1,
            timeout=0.5) as channel:
        while time.monotonic() < end:
            try:
                reply = channel.transact(
                    atk_proto.build_battery_query(),
                    match=lambda r: r[:1] == bytes([atk_proto.BATTERY_REPORT_ID]))
            except atk_proto.AtkProtocolError as exc:
                print(f"{time.strftime('%H:%M:%S')} 无应答：{exc}")
                time.sleep(1.0)
                continue
            payload = reply[1:]
            status = payload[4]
            percent = payload[5]
            millivolt = payload[7] << 8 | payload[8]
            stamp = (status, percent, millivolt)
            if stamp != last:
                pids = sorted({d.pid for d in hid.enumerate_hid()
                               if d.vid == VID})
                print(f"{time.strftime('%H:%M:%S')} 状态位={status:#04x} "
                      f"电量={percent}% 电压={millivolt}mV "
                      f"PID={[hex(p) for p in pids]}\n    {reply.hex(' ')}")
                last = stamp
            time.sleep(args.interval)
    return 0


def cmd_sweep(args) -> int:
    """对命令帧的关键字节做小范围枚举，找出能唤起应答的组合。"""
    import itertools

    device = atk_proto.find_vendor_device(VID, PID)
    hits = 0
    with atk_proto.AtkVendorChannel(device, timeout=args.timeout,
                                    retries=1) as channel:
        for lead, typ, length, request in itertools.product(
                (0x01, 0xAA, 0x00), (0x81, 0x01, 0x00), (0x0E, 0x20, 0x00),
                (0, 0x1234)):
            frame = bytearray(atk_proto.FRAME_SIZE)
            frame[0] = lead
            frame[1] = typ
            frame[2] = length
            frame[5] = request & 0xFF
            frame[6] = request >> 8 & 0xFF
            try:
                reply = channel.transact(bytes(frame), request_id=request)
            except atk_proto.AtkProtocolError:
                continue
            hits += 1
            print(f"有应答 lead={lead:#04x} type={typ:#04x} "
                  f"len={length:#04x} req={request:#06x} -> {reply.hex(' ')}")
    print(f"共 {hits} 组有应答")
    return 0 if hits else 1


def cmd_raw(args) -> int:
    device = atk_proto.find_vendor_device(VID, PID)
    frame = bytearray(atk_proto.FRAME_SIZE)
    frame[0] = args.cmd
    frame[1] = args.type
    frame[2] = args.length
    with atk_proto.AtkVendorChannel(device, timeout=args.timeout) as channel:
        try:
            reply = channel.transact(bytes(frame), request_id=args.request)
        except atk_proto.AtkProtocolError as exc:
            print(f"失败：{exc}")
            return 1
    print(reply.hex(" "))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="ATK 接收器协议调试器")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("info", help="列出设备的 HID 集合与报文长度")

    battery = sub.add_parser("battery", help="读取真实电量")
    battery.add_argument("--timeout", type=float, default=atk_proto.DEFAULT_TIMEOUT)
    battery.set_defaults(func=cmd_battery)

    capture = sub.add_parser("capture", help="静默抓取输入报文")
    capture.add_argument("--seconds", type=float, default=3.0)
    capture.set_defaults(func=cmd_capture)

    watch = sub.add_parser("watch", help="连续采样，观察插线前后变化")
    watch.add_argument("--seconds", type=float, default=25.0)
    watch.add_argument("--interval", type=float, default=1.0)
    watch.set_defaults(func=cmd_watch)

    sweep = sub.add_parser("sweep", help="枚举帧关键字节找应答")
    sweep.add_argument("--timeout", type=float, default=0.5)
    sweep.set_defaults(func=cmd_sweep)

    raw = sub.add_parser("raw", help="发送自定义帧")
    raw.add_argument("--cmd", type=lambda v: int(v, 0),
                     default=int(atk_proto.CommandId.CONTROL_DATA))
    raw.add_argument("--type", type=lambda v: int(v, 0),
                     default=int(atk_proto.DataType.GET))
    raw.add_argument("--length", type=int, default=14)
    raw.add_argument("--request", type=int, default=0)
    raw.add_argument("--timeout", type=float, default=atk_proto.DEFAULT_TIMEOUT)
    raw.set_defaults(func=cmd_raw)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s")
    if args.command == "info":
        return cmd_info(args)
    try:
        return args.func(args)
    except atk_proto.AtkProtocolError as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
