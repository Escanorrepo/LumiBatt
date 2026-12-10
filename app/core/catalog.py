# -*- coding: utf-8 -*-
"""设备型号目录：VID:PID → 型号、协议、可读性与验证等级。

和开源参照的差别（RapooBatteryTray / BatteryHub / myfinder-device-battery）：

  * 它们按「型号 + 接收器」判定，不按品牌 —— 同一家不同型号协议完全不同；
  * 它们给每个型号标「已实机验证 / 未验证 / 确认无电量通道」；
  * 它们对共享接收器（一个 dongle 挂多台设备）先做预分发门禁，
    避免把 A 型号的报文当成 B 型号。

本文件就是这三件事的落地：
  * 精确到 PID，而不是只看 VID；
  * 每条带 grade，A=本机实测过，B=协议已知但本机没实测，C=仅有第三方资料，
    D=确认硬件没有电量通道（键盘/有线设备）；
  * 带 must（集合长度/产品串）门禁，门禁不过一律不自动建配置。

grade D 的条目不会自动加进配置，只在扫描页里显示「无电量通道」，
不编造百分比 —— 这一点三家里只有 myfinder 做到了。
"""
from __future__ import annotations

from dataclasses import dataclass, field

# 共享接收器：一个 dongle 后面挂多台设备，必须先过门禁再发查询
RECEIVER_VIDS = {0x046D, 0x0C45, 0x05AC, 0x320F, 0x3554, 0x373B, 0x36B0, 0x38A6,
                 0x1532, 0x3837, 0x5253, 0x24AE}


@dataclass(frozen=True)
class Entry:
    vid: int
    pid: object                 # int，或 "*" 表示该 VID 下未单列的型号
    brand: str
    model: str
    provider: str               # 本程序已实现的读取器；"" = 只登记、不读
    usage_page: int = -1
    kind: str = "mouse"
    grade: str = "C"            # A 实测 / B 已知协议 / C 第三方资料 / D 无通道
    note: str = ""
    min_output_len: int = 0     # 门禁：输出报文长度下限
    min_input_len: int = 0
    product_hint: tuple = ()    # 门禁：产品串必须包含其中之一（小写）
    fields: dict = field(default_factory=dict)   # 写进配置的协议字段


def _e(pid, brand, model, provider, **kw):
    return Entry(0, pid, brand, model, provider, **kw)


# ------------------------------------------------------------------ 目录
_CATALOG = [
    # ---- 罗技 HID++ 2.0：接收器 / 蓝牙都走 0xFF00，槽位靠 provider 自己找
    Entry(0x046D, "C53F", "Logitech", "Lightspeed 接收器", "logitech", 0xFF00, "mouse", "B"),
    Entry(0x046D, "C52B", "Logitech", "Unifying 接收器", "logitech", 0xFF00, "mouse", "B"),
    Entry(0x046D, "C547", "Logitech", "Lightspeed 接收器", "logitech", 0xFF00, "mouse", "B"),
    Entry(0x046D, "C54F", "Logitech", "PRO X3 SUPERSTRIKE 接收器", "logitech", 0xFF00, "mouse", "B"),
    Entry(0x046D, "C548", "Logitech", "Bolt 接收器", "logitech", 0xFF00, "mouse", "B"),
    Entry(0x046D, "B013", "Logitech", "蓝牙鼠标", "logitech", 0xFF00, "mouse", "B"),
    Entry(0x046D, "B017", "Logitech", "蓝牙键盘", "logitech", -1, "keyboard", "B",
          fields={"note": "HID++ 0xFF43，device index 0xFF"}),
    Entry(0x046D, "*", "Logitech", "罗技设备", "logitech", 0xFF00, "mouse", "B"),

    # ---- ATK / VXE：0xFF02 厂商通道，17 字节
    Entry(0x373B, "101B", "ATK", "X1 PRO MAX", "atk", 0xFF04, "mouse", "A",
          min_input_len=17, fields={"link": "atk_x1_pro_max"}),
    Entry(0x373B, "1017", "ATK", "X1 PRO MAX 有线", "atk", 0xFF04, "mouse", "B",
          min_input_len=17, fields={"link": "atk_x1_pro_max"}),
    Entry(0x373B, "1178", "ATK", "8K Nano 接收器", "atk", 0xFF04, "mouse", "B", min_input_len=17),
    Entry(0x373B, "1216", "ATK", "NANO 接收器", "atk", 0xFF04, "mouse", "B", min_input_len=17),
    Entry(0x373B, "124F", "ATK", "8K 接收器", "atk", 0xFF04, "mouse", "B", min_input_len=17),
    Entry(0x373B, "1155", "ATK", "8K 接收器", "atk", 0xFF04, "mouse", "B", min_input_len=17),
    Entry(0x373B, "*", "ATK", "ATK 设备", "atk", 0xFF04, "mouse", "B", min_input_len=17),

    # ---- CompX 系（VXE / 多彩 / 狼蛛共用接收器）：0xFF02，同样 17 字节
    Entry(0x3554, "FB50", "VXE", "蜻蜓 F1 SE", "atk", 0xFF04, "mouse", "B", min_input_len=17),
    Entry(0x3554, "FB2A", "VXE", "蜻蜓 8K 接收器", "atk", 0xFF04, "mouse", "B", min_input_len=17),
    Entry(0x3554, "F5D5", "VXE", "V3 SE 接收器", "atk", 0xFF04, "mouse", "B", min_input_len=17),
    Entry(0x3554, "F54F", "VXE", "接收器", "atk", 0xFF04, "mouse", "B", min_input_len=17),
    # ---- AULA / 狼蛛 / Sonix 2.4G 键盘：FF60:0061，0 号报告 33 字节
    Entry(0x0C45, "FEFE", "AULA 狼蛛", "F87 Pro V2 / MINI 60 HE PRO", "aula",
          0xFF60, "keyboard", "B",
          min_input_len=33, min_output_len=33,
          product_hint=("aula f87prov2d dongle", "mini 60 he pro dongle"),
          fields={"usage": 0x0061, "input_len": 33, "output_len": 33},
          note="AA 10 18 00 查询；回复第 25 字节电量"),
    Entry(0x38A6, "2712", "AULA 狼蛛", "F87 Pro V2 C 有线/接收器端点", "aula",
          0xFF68, "keyboard", "B",
          min_input_len=65, min_output_len=65,
          product_hint=("aula f87prov2c", "aula f87 pro v2 c", "f87 pro v2 c"),
          fields={"usage": 0x0061, "input_len": 65, "output_len": 65},
          note="00 AA 10 38 00 00 00 01，回复 55 10 38 00，identity A6 38 12 27"),
    Entry(0x0C45, "FEFC", "AULA 狼蛛 / 狼途 / Sonix", "F87 Pro V2 C / T87 Ultra / 其他",
          "aula", 0xFF80, "keyboard", "B",
          min_input_len=33, min_output_len=33,
          product_hint=("aula f87prov2c dongle", "f87 pro v2 c dongle",
                        "t87ultra-2.4g", "mini60he max dongle",
                        "aula nova98 dongle"),
          fields={"usage": 0x0001, "input_len": 33, "output_len": 33},
          note="00 AA 10 18 00，回复 identity 必须为 A6 38 12 27"),
    Entry(0x36B0, "3002", "PMO / WOB", "PMO 共享接收器（Aurora 80/P75/Wave75）",
          "pmo_keyboard", 0xFF60, "keyboard", "B",
          min_input_len=33, min_output_len=33,
          product_hint=("pmo", "wob", "rdr"),
          note="RDR: 10 -> 12 identity -> 30 battery；未认出 keyboardType 不发查询"),
    Entry(0x36B0, "3004", "PMO", "Aurora 80 线连端点", "pmo_keyboard",
          0xFF60, "keyboard", "B", min_input_len=33, min_output_len=33,
          product_hint=("aurora 80", "pmo")),
    Entry(0x36B0, "302B", "PMO", "P75 线连端点", "pmo_keyboard",
          0xFF60, "keyboard", "B", min_input_len=33, min_output_len=33,
          product_hint=("p75", "pmo")),
    Entry(0x36B0, "3009", "PMO", "Wave75 线连端点", "pmo_keyboard",
          0xFF60, "keyboard", "B", min_input_len=33, min_output_len=33,
          product_hint=("wave75", "pmo")),
    Entry(0x36B0, "3012", "PMO", "PMO 80 线连端点", "pmo_keyboard",
          0xFF60, "keyboard", "B", min_input_len=33, min_output_len=33,
          product_hint=("pmo 80", "pmo")),
    Entry(0x05AC, "024F", "AULA 狼蛛 / Sonix", "F108 Pro / 狼途 / 瓦尔基里",
          "aula", 0xFF60, "keyboard", "B",
          min_input_len=33, min_output_len=33,
          product_hint=("aula f108pro dongle", "f108pro dongle", "2.4g dongle",
                        "vk99pro wireless receiver", "vk 75 wireless receiver",
                        "lt95pro-2.4g", "lt75pro-2.4g", "pd100m 2.4g",
                        "t88-2.4g", "gs3104t-pro 2.4g", "gs3108t-pro 2.4g"),
          fields={"usage": 0x0061, "input_len": 33, "output_len": 33},
          note="Sonix 20 01 查询 + AA 10 18 00 回退；产品串硬门禁"),

    # ---- ATK / VGN / VXE / Z87 2.4G 键盘：FF1C:0092，输出报 04
    Entry(0x320F, "5088", "ATK / VGN / VXE", "V75X / S99 / V98 Pro / N75 Pro 接收器",
          "atk_keyboard", 0xFF1C, "keyboard", "B",
          min_input_len=32, min_output_len=32,
          product_hint=("atk v75x", "vgn s99", "vgn v98", "vgn n75",
                        "vgn vxe75", "vxe v87", "wireless gaming keyboard",
                        "rainy 75"),
          fields={"usage": 0x0092, "note": "32/64 字节都接受"},
          note="04 seq seq 1A 00/06；回复第 8 字节电量、第 9 字节充电态"),
    Entry(0x320F, "5055", "ATK / VGN / VXE", "V75X / VGN 键盘有线",
          "atk_keyboard", 0xFF1C, "keyboard", "B",
          min_input_len=32, min_output_len=32,
          product_hint=("atk v75x", "vgn s99", "vgn v98", "vgn n75",
                        "vgn vxe75", "vxe v87", "wireless gaming keyboard",
                        "rainy 75"),
          fields={"usage": 0x0092, "note": "线连优先，每次轮询都问"},
          note="同接收器协议；线连时不受 5 分钟冷却"),

    # ---- AULA / 狼蛛 CompX 2.4G 键盘（F87Pro 本机实测，F75/F99 Pro 同协议）
    Entry(0x3554, "FA09", "AULA 狼蛛 / CompX",
          "F87Pro / F75 / F99 Pro 2.4G 键盘", "aula", 0xFF02, "kb", "A",
          min_input_len=20, min_output_len=20,
          product_hint=("2.4g wireless receiver", "2.4g keyboard"),
          fields={"usage": 0x0002, "input_len": 20, "output_len": 20,
                  "poll_sec": 5},
          note="0x13/0x05 查询；byte[6] 电量，byte[7]=1 无线才采信；"
               "F87Pro 实机 100%，同协议型号未逐一实机"),

    # ---- MCHOSE / CompX 鼠标：0xFF01，65 字节
    Entry(0x3837, "1014", "MCHOSE", "A7 V3 8K", "mchose", 0xFF01, "mouse", "B"),
    Entry(0x3837, "1018", "MCHOSE", "A7 V3", "mchose", 0xFF01, "mouse", "B"),
    Entry(0x3837, "1016", "MCHOSE", "1K 接收器", "mchose", 0xFF01, "mouse", "B"),
    Entry(0x3837, "385D", "MCHOSE", "G9 PRO", "mchose", 0xFF01, "mouse", "B"),
    Entry(0x3837, "3033", "MCHOSE", "K99 V3 / G75 V2 / G87 V2", "mchose_keyboard",
          0x0001, "keyboard", "B",
          min_input_len=65, min_output_len=65,
          product_hint=("mchose", "2.4g"),
          fields={"usage": 0x0000, "input_len": 65, "output_len": 65},
          note="GLW 0x55/0xAA 帧；K87S 走 QHW，读不到不建卡片"),
    Entry(0x3837, "1015", "MCHOSE", "G98 V3 / K87 V3 / G87 V3", "mchose_qhw_keyboard",
          0xFF80, "keyboard", "B",
          min_input_len=11, min_output_len=9,
          product_hint=("mchose g98 v3", "mchose k87 v3", "mchose g87 v3"),
          fields={"usage": 0x0001, "input_len": 11, "output_len": 9},
          note="QHW report 0x4D：01 03 00 04 09 00 seq (0E^seq)，应答 01 03 02 04 09 00 seq charge level"),
    Entry(0x3837, "*", "MCHOSE", "MCHOSE 设备", "mchose", 0xFF01, "mouse", "B"),
    Entry(0x5253, "*", "MCHOSE", "MCHOSE 设备", "mchose", 0xFF01, "mouse", "B"),

    # ---- 雷蛇：90 字节 feature report，接口不固定
    Entry(0x1532, "0536", "Razer", "Barracuda X", "razer", -1, "headset", "C"),
    Entry(0x1532, "054E", "Razer", "Barracuda X 2022", "razer", -1, "headset", "C"),
    Entry(0x1532, "0574", "Razer", "Barracuda X Chroma", "razer", -1, "headset", "C"),
    Entry(0x1532, "0A55", "Razer", "BlackShark V3 Pro Xbox", "razer", -1, "headset", "C"),
    Entry(0x1532, "*", "Razer", "雷蛇设备", "razer", -1, "mouse", "C"),

    # ---- 只上报、不回应：靠被动监听读（协议据 RapooBatteryTray 实机记录）
    Entry(0x24AE, "1411", "Rapoo", "VT3S", "passive", 0xFF00, "mouse", "B",
          note="FF00:0002 报 7、18 字节；status 非 0 才采信电量；本机未验证",
          fields={"report_id": 7, "offset": 7, "status_offset": 6, "scale": 1}),
    Entry(0x24AE, "1870", "Rapoo", "MT760", "", 0xFF00, "mouse", "C",
          note="雷柏 0xBB 被动报文，字段未核实"),
    Entry(0x046A, "00EA", "CHERRY", "MX 3.0S Wireless", "", 0xFF1C, "keyboard", "C",
          note="厂商 HID 查询 0x1A"),
    Entry(0x1D57, "FA65", "Inphic", "IN10R MAX", "", 0xFF00, "mouse", "C",
          note="Xenta 被动状态帧"),
    Entry(0x258A, "002F", "Redragon", "M602-KS", "", 0xFF00, "mouse", "C"),
    Entry(0x19F5, "A011", "NuPhy", "WH80", "", 0xFF00, "keyboard", "C"),
    Entry(0x3434, "D030", "Keychron", "1K 接收器", "", 0xFFC1, "keyboard", "D",
          note="原厂固件只在蓝牙上报电量，2.4G 需刷改版固件"),
    Entry(0x048D, "C102", "ITE", "2.4G 键盘", "", 0xFF89, "keyboard", "D",
          note="厂商集合里 offset7/offset2 恒为常量，无电量字节"),
    # ---- 以下来自 BatteryHub / Solaar 的公开型号表，只做到“认得出来”。
    # 没有本机实测或没有对应读取器的，一律 C 级：扫描页显示“暂不支持”，
    # 不自动进配置、不猜字节、不产出任何百分比。
    Entry(0x373B, "1154", "ATK", "Zero 有线", "atk", 0xFF05, "mouse", "C",
          min_input_len=17),
    Entry(0x373B, "107C", "ATK", "Mercury I / M1", "atk", 0xFF22, "headset", "C",
          min_input_len=17),
    Entry(0x373B, "1012", "ATK", "Z87 接收器", "atk_keyboard", 0xFF1C, "keyboard", "B",
          min_input_len=32, min_output_len=32,
          product_hint=("atk z87 dongle",),
          fields={"usage": 0x0092},
          note="Z87 的 04 seq seq 1A 帧；回复 FF 表示睡着"),
    Entry(0x373B, "305F", "ATK", "V100 2.4G 接收器", "atk_keyboard", 0xFF1C, "keyboard", "B",
          min_input_len=32, min_output_len=32,
          product_hint=("atk v100 2.4g dongle",),
          fields={"usage": 0x0092},
          note="ATK V100 键盘接收器"),
    Entry(0x373B, "1085", "ATK", "R1 SE+ 接收器", "atk", 0xFF04, "mouse", "B",
          min_input_len=17),
    Entry(0x373B, "1272", "ATK", "R1 Pro 接收器", "atk", 0xFF04, "mouse", "B",
          min_input_len=17),
    Entry(0x3554, "F512", "ATK", "Chimera V2 接收器", "atk", 0xFF04, "mouse", "B",
          min_input_len=17),
    Entry(0x3554, "F527", "Zaopin", "8K 接收器", "atk", 0xFF04, "mouse", "B",
          min_input_len=17),
    Entry(0x3554, "F58A", "VXE", "R1 Pro 接收器", "atk", 0xFF04, "mouse", "B",
          min_input_len=17),
    Entry(0x3554, "F58F", "VXE", "R1 SE+ 接收器", "atk", 0xFF04, "mouse", "B",
          min_input_len=17),
    Entry(0x3554, "*", "VXE", "VXE 设备", "", 0xFF02, "mouse", "C"),

    Entry(0x1532, "053A", "Razer", "Barracuda Pro", "razer", -1, "headset", "C"),
    Entry(0x1532, "0A4E", "Razer", "BlackShark V3 Pro 有线", "razer", -1, "headset", "C"),
    Entry(0x1532, "0550", "Razer", "Barracuda X 2022 接收器", "razer", -1, "headset", "C"),
    Entry(0x1532, "0552", "Razer", "Barracuda X 2022 接收器", "razer", -1, "headset", "C"),
    Entry(0x1532, "185C", "Razer", "Aerox 5", "razer", -1, "mouse", "C"),
    Entry(0x1532, "185E", "Razer", "Aerox 5", "razer", -1, "mouse", "C"),
    Entry(0x1532, "1860", "Razer", "Aerox 5 Diablo IV", "razer", -1, "mouse", "C"),
    Entry(0x1532, "1878", "Razer", "Aerox 3 CS2 接收器", "razer", -1, "mouse", "C"),
    Entry(0x1532, "187A", "Razer", "Aerox 3 CS2 有线", "razer", -1, "mouse", "C"),
    Entry(0x1532, "1890", "Razer", "Aerox 3 Gen 2 接收器", "razer", -1, "mouse", "C"),
    Entry(0x1532, "1892", "Razer", "Aerox 3 Gen 2 有线", "razer", -1, "mouse", "C"),

    Entry(0x1038, "225D", "SteelSeries", "Arctis Nova 7", "", -1, "headset", "C"),
    Entry(0x1038, "2244", "SteelSeries", "Arctis Nova Elite 基站", "", -1, "headset", "C"),
    Entry(0x1038, "185C", "SteelSeries", "Aerox 5", "", -1, "mouse", "C"),
    Entry(0x1038, "185E", "SteelSeries", "Aerox 5", "", -1, "mouse", "C"),
    Entry(0x1038, "1860", "SteelSeries", "Aerox 5 Diablo IV", "", -1, "mouse", "C"),
    Entry(0x1038, "1878", "SteelSeries", "Aerox 3 CS2 接收器", "", -1, "mouse", "C"),
    Entry(0x1038, "187A", "SteelSeries", "Aerox 3 CS2 有线", "", -1, "mouse", "C"),
    Entry(0x1038, "1890", "SteelSeries", "Aerox 3 Gen 2 接收器", "", -1, "mouse", "C"),
    Entry(0x1038, "1892", "SteelSeries", "Aerox 3 Gen 2 有线", "", -1, "mouse", "C"),

    Entry(0x1B1C, "2B00", "Corsair", "Slipstream 接收器", "", -1, "mouse", "C"),
    Entry(0x1B1C, "2B2A", "Corsair", "Sabre V2 Pro 无线", "", -1, "mouse", "C"),
    Entry(0x03F0, "0F98", "HyperX", "Pulsefire Haste 2 接收器", "", -1, "mouse", "C"),
    Entry(0x03F0, "028E", "HyperX", "Pulsefire Haste 接收器", "", -1, "mouse", "C"),
    Entry(0x03F0, "048E", "HyperX", "Pulsefire Haste 有线", "", -1, "mouse", "C"),
    Entry(0x03F0, "0A8E", "HyperX", "Cloud Stinger Core 无线", "", -1, "headset", "C"),
    Entry(0x0951, "16E1", "HyperX", "Pulsefire Dart 接收器", "", -1, "mouse", "C"),

    Entry(0x3710, "5402", "Pulsar", "X2 V3 1K 接收器", "", -1, "mouse", "C"),
    Entry(0x3710, "5403", "Pulsar", "X2 V3 eS 8K 接收器", "", -1, "mouse", "C"),
    Entry(0x3710, "5404", "Pulsar", "Feinmann FO1 接收器", "", -1, "mouse", "C"),
    Entry(0x3710, "5405", "Pulsar", "PRO Dongle 接收器", "", -1, "mouse", "C"),
    Entry(0x3710, "5406", "Pulsar", "8K Dongle Gen.2", "", -1, "mouse", "C"),
    Entry(0x3710, "3402", "Pulsar", "X2 V3 有线", "", -1, "mouse", "C"),
    Entry(0x3710, "3406", "Pulsar", "X2 V3 eS 有线", "", -1, "mouse", "C"),
    Entry(0x3710, "7401", "Pulsar", "ZYWOO The Chosen X 有线", "", -1, "mouse", "C"),

    Entry(0x3434, "D038", "Keychron", "4K Link 接收器", "", 0xFFC1, "mouse", "C"),
    Entry(0x3434, "D028", "Keychron", "Ultra-Link 8K 接收器", "", 0xFFC1, "mouse", "C"),
    Entry(0x3434, "D031", "Keychron", "1K 接收器", "", 0xFFC1, "mouse", "C"),
    Entry(0x3434, "D026", "Keychron", "Link-KM 接收器", "", 0xFFC1, "mouse", "C"),
    Entry(0x3434, "D029", "Keychron", "Link-KM 接收器", "", 0xFFC1, "mouse", "C"),
    Entry(0x3434, "D062", "Keychron", "BM25 有线", "", -1, "mouse", "C"),
    Entry(0x046A, "00E3", "CHERRY", "MX 3.0S 有线", "", 0xFF1C, "keyboard", "C"),
    Entry(0x046A, "0330", "CHERRY", "XTRFY 1K 接收器", "", -1, "mouse", "C"),
    Entry(0x19F5, "324A", "NuPhy", "WH80 蓝牙", "", -1, "keyboard", "C"),
    Entry(0x19F5, "3247", "NuPhy", "Halo96 V2 接收器", "", -1, "keyboard", "C"),
    Entry(0x320F, "226F", "Redragon", "K1NG M999 接收器", "", 0xFF1C, "keyboard", "C"),
    Entry(0x3654, "6901", "DARKRIM", "SHADOW 接收器", "", -1, "mouse", "C"),
    Entry(0x36F9, "C001", "XIBERIA", "K03S 接收器", "", 0xFF90, "headset", "C"),
    Entry(0x7768, "6434", "Press Play", "ICARUS V2 接收器", "", 0xFFB2, "mouse", "C"),
    Entry(0x36A7, "A874", "WLMouse", "YING 8K 接收器", "", -1, "mouse", "C"),
    Entry(0x36A7, "A856", "WLMouse", "Beast X V2 接收器", "", -1, "mouse", "C"),
    Entry(0x36A7, "A860", "WLMouse", "Beast G 接收器", "", -1, "mouse", "C"),
    Entry(0x36A7, "A861", "WLMouse", "Beast G 有线", "", -1, "mouse", "C"),
    Entry(0x3367, "1961", "Endgame Gear", "XM2we 接收器", "", -1, "mouse", "C"),
    Entry(0x373E, "000A", "Arbiter", "Akitsu 8K 接收器", "", -1, "mouse", "C"),
    Entry(0x373E, "0009", "Arbiter", "Akitsu 有线", "", -1, "mouse", "C"),
    Entry(0x373E, "0038", "Arbiter", "Akitsu 3950 有线", "", -1, "mouse", "C"),
    Entry(0x373E, "0039", "Arbiter", "Akitsu 3950 接收器", "", -1, "mouse", "C"),
    Entry(0x373E, "0066", "Arbiter", "Akitsu Medium 有线", "", -1, "mouse", "C"),
    Entry(0x373E, "0067", "Arbiter", "Akitsu Medium 接收器", "", -1, "mouse", "C"),
]


def _index():
    exact = {}
    wild = {}
    for e in _CATALOG:
        if e.pid == "*":
            wild.setdefault(e.vid, e)
        else:
            exact[(e.vid, int(e.pid, 16) if isinstance(e.pid, str) else e.pid)] = e
    return exact, wild


_EXACT, _WILD = _index()


def lookup(vid, pid):
    """精确匹配优先，其次该 VID 的通配条目；都没有返回 None。"""
    e = _EXACT.get((vid, pid))
    if e is not None:
        return e
    return _WILD.get(vid)


def all_entries():
    return list(_CATALOG)


def grade_of(vid, pid):
    e = lookup(vid, pid)
    return e.grade if e else "?"


def no_channel(vid, pid):
    """确认硬件没有电量通道：UI 应该写明白，而不是显示「未知设备」。"""
    e = lookup(vid, pid)
    return bool(e and e.grade == "D")


def gate_ok(dev, entry):
    """共享接收器门禁：集合长度、产品串对不上就不发查询。

    三家开源里只有 myfinder 做了这一层（它还加了父设备与固件版本），
    这里用最便宜的两条：报文长度 + 产品串关键字。
    """
    if entry is None:
        return False
    if entry.min_output_len and (dev.output_len or 0) < entry.min_output_len:
        return False
    if entry.min_input_len and (dev.input_len or 0) < entry.min_input_len:
        return False
    fields = entry.fields or {}
    # 同一 usage_page 下经常同时有 MI_03（33B）和 MI_04（65B）两个集合。
    # 只给下限会把 65B 的配置集合也放进来，首枪就打到错的那个；有明确
    # 长度/usage 时按精确值过滤，和开源实现的 fail-closed 一致。
    for key, attr in (("input_len", "input_len"), ("output_len", "output_len"),
                      ("usage", "usage")):
        exact = fields.get(key)
        if exact is not None and int(getattr(dev, attr, -1)) != int(exact):
            return False
    if entry.product_hint:
        name = (dev.product or "").lower()
        if not any(h in name for h in entry.product_hint):
            return False
    return True


def suggest_spec(dev, devs=None):
    """给一台枚举到的 HID 集合生成配置条目；不该自动加的返回 None。

    规则（比三家的「型号表 + 自动识别」更保守）：
      * 只自动添加 grade A/B 且本程序有读取器的型号；
      * grade C 只登记不读取，D 明确无通道，两者都不进配置；
      * 同一接收器上已经有别的条目占用时，靠调用方去重。
    """
    entry = lookup(dev.vid, dev.pid)
    if entry is None or not entry.provider:
        return None
    if entry.grade not in ("A", "B"):
        return None
    if not gate_ok(dev, entry):
        return None
    spec = {
        "id": f"auto_{dev.vid:04x}_{dev.pid:04x}",
        "label": entry.model if entry.model else entry.brand,
        "model": entry.model,
        "vid": f"0x{dev.vid:04X}",
        "pid": f"0x{dev.pid:04X}",
        "usage_page": (f"0x{entry.usage_page:04X}"
                       if entry.usage_page >= 0 else "-1"),
        "provider": entry.provider,
        "kind": entry.kind,
        "grade": entry.grade,
        "enabled": True,
    }
    spec.update(entry.fields or {})
    return spec
