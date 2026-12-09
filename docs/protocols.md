# 外设电量协议记录

这份文档记录每个已支持的厂商**用的是什么协议、从哪份开源代码来的、报文怎么拼**。
以后再遇到同厂商的新设备，先照这里对帧；对不上再去改代码。

原则：**先找现成开源实现，照抄帧格式，不猜。**
没实机验证过的协议必须走“先试读、读到才登记”，读不出来就不写配置——
最坏情况是面板里少一张卡，不会出现假电量。

---

## 1. 罗技（Logitech HID++ 2.0）

- 实现：`app/providers/logitech.py`
- 通道：`usage_page 0xFF00`，20 字节长报（`REPORT_ID 0x11`）
- 特征：`0x0005` 设备名、`0x1000` 电量状态
- 关键点：**必须核对回包的 feature index 和 function**，否则迟到帧会串号
  （曾出现 3% / 37% / 71% 乱跳就是这个原因）
- 实测：本机 `046D:C53F` 接收器，稳态一次 10ms

## 2. ATK / CompX 2.4G 鼠标

- 实现：`app/providers/atk.py` + `atk_proto.py`
- 通道：`usage_page 0xFF02`，20 字节，报告 ID `0x08`
- 帧：16 字节载荷，`[0]=命令字 0x04`，末字节补校验使 **16 字节之和低 8 位 = 0x4D**
- 应答：`payload[5]=电量`、`payload[6]=充电`、`payload[7:9]=电压 mV`
- 备用：`0xFF04` 的 8 字节特征报只用来判在位（其数值是固件钳位的 100，不能采信）
- 实测：ATK X1 PRO MAX，60%

## 3. MCHOSE / CompX 8K 无线鼠标

- 实现：`app/providers/mchose.py`
- 来源（MIT，WebHID 客户端，直接照抄帧格式）：
  <https://github.com/Fransice/dsh-mchose-battery>（npm: `dsh-mchose-battery`）
- 通道：`usage_page 0xFF01`，65 字节报文
- 请求：输出报 / 特征报 **`0x11`**，64 字节载荷全 `0xFF`，
  头两字节是编码过的 `0x0B`、`0xAA`（即 `0xF4`、`0x55`）：
  `11 F4 55 FF FF …`（共 65 字节）
- 应答：输入报 **`0x13`**，**整帧异或 `0xFF`**，异或后首字节应为 `0xE2`
  - `b[3] != 0` → 充电中
  - `b[4]` → 电量百分比
  - `b[9:]` 到 `0` 为止 → 型号名（ASCII）
- 已验证 VID/PID：`5253:1020`（MCHOSE L7 Pro，2.4G）
- 开源实现里另列的：`3837:100A`（2.4G 接收器）、`3837:4018`（USB 有线）
- 实测：L7 Pro 92%，首读 270ms、稳态 95ms
- 坑：这类鼠标还会挂一个 `usage 0x0006` 的键盘集合（宏键），
  不能让键盘页把它当成键盘——见 `hid_inputs.scan_keyboards` 的主接口判断

## 4. 雷蛇（Razer）

- 实现：`app/providers/razer.py`
- 来源：<https://hyperb1iss.github.io/uchroma/reference/razer-protocol-reference.html>
- 通道：90 字节 feature report，命令类 `0x07`
- `0x80` 读电量（2 字节参数：0–255 电量、充电标志）、`0x84` 读充电状态
- transaction id 随代次不同：`0x1F / 0xFF / 0x3F / 0x9F / 0x08` 逐个试
- 校验：`CRC = XOR(bytes[1..86])`，放在第 88 字节
- **状态：未实机验证**（本机没有雷蛇设备）

## 5. 蓝牙：Windows 设备属性（不连设备）

- 实现：`app/providers/system_bt.py` + `app/win32/devprops.py`
- 来源（MIT）：BatteryHub 的 `src/main/batteries/SystemBatteries.cs`
  <https://github.com/DORON177/battery-hub>
- 做法：`CM_Get_Device_ID_ListW` 按蓝牙类
  `{e0cbf06c-cd8b-4647-bb8a-263b43f0f974}` 枚举节点，
  再 `CM_Get_DevNode_PropertyW` 读属性：
  - `{104EA319-6EE2-4701-BD47-8DDBF425BBE5},2` → 电量字节
  - `{83DA6326-97A6-4088-9453-A1923F573B29},15` → 是否连着
  - `{b725f130-47ef-101a-a5f1-02608c9eebac},10` → 友好名
  - `{8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c},2` → 容器 ID
- 为什么要容器 ID：蓝牙设备名常常不说明自己是什么（“萝莉炮”是音箱），
  但 Windows 给这台物理设备建的键盘/鼠标/音频节点能说明 —— 按容器 ID 把
  `{4d36e96b…}`（键盘）、`{4d36e96f…}`（鼠标）、`{4d36e96c…}`（音频）
  归到同一台，才知道该放哪个页签
- 经典耳机的电量挂在 `BTHENUM\…&MAC_C…` 的 Hands-Free 服务节点上，
  名字/连接状态要从同 MAC 的设备节点取
- **只读属性，不建立连接、不唤醒设备**，一次约 10ms；面板外每 20 秒扫一次
- 实测：本机蓝牙音箱 `646876EB018E` 读到 100%（未连接时显示上次值）

## 6. 蓝牙 LE：标准 Battery Service

- 实现：同上，`_read_ble()`
- 来源（MIT）：BatteryHub 的 `src/main/batteries/BleBatteries.cs`
- 只对“Windows 没挂电量、但 PnP 里确实有 `BTHLE\DEV_<MAC>`”的设备读：
  bleak 连接后取 `0x180F` 服务的 `0x2A19` 特征，读第一个字节
- 只读、不独占；同一台 3 分钟内不重复连（连接会唤醒设备）
- 只读已配对节点，不扫描陌生设备；手机（iPhone/Android）直接跳过
- **状态：解析逻辑用假客户端验证过（0x5C → 92%），本机没有 BLE 鼠标可做真机验证**

---

## 7. AULA / 狼蛛 CompX 3554:FA09 2.4G 键盘

- 实现：`app/providers/aula.py` 的 `parse_aula_wl_4a()` / `parse_aula_wl()`
- 来源（开源，Rust）：<https://gitlab.com/dark_siders/keyboard-control>
  `src/devices/aula_f75.rs`，2026-12 在 F87Pro 接收器上复核
- 参考（开源，Windows）：<https://github.com/s0ng1v/Octans>
  对同一颗 `3554:FA09` 用 `13 4A 01`（Bytech/AULA 20B），并解析充/满电标志
- 通道：`usage_page 0xFF02`，`usage 0x0002`，输入/输出各 20 字节，
  报告 ID `0x13`
- 查询顺序：`13 4A 01` → `13 CA` → `13 05`（纯电量回退）
- `13 4A` 应答：`13 4A 01 00 <ver> <电量> <flags> ... <checksum>`；
  `byte[5]` 电量（0x64=100），`byte[6]` 高半字节 `1` = 充电、
  低半字节 `1` = 充满；`byte[19]` 为前 19 字节和的低 8 位（0 = 老固件不填）
- `13 05` 应答：`13 0A 01 00 04 <fw> <电量> 01 ...`；
  `byte[6]` 电量（0x64=100），`byte[7]=1` 表示无线键盘
- 真实性门禁：固定头、电量 `1..100`；`0` 视为睡眠/关机，不显示 0%；
  只有 `13 4A` 明确返回充电位才显示“充电中”，`13 05` 不编充电
- 实测（1.6.25，充电中）：请求 `13 4A 01 … 5E`，接收器回复
  `13 4A 01 00 02 64 10 … D4`：`byte[5]=0x64` 即 100%，
  `byte[6]=0x10` 高半字节 1 = 充电中；`13 CA`、`13 05` 也返回同一帧。
  拔掉充电线后若标志变为 `0x00`，按放电显示；充满时低半字节为 `1`
- 早期 1.6.24 只发 `13 05`，没有解析充电位，所以充电时只能显示
  “未响应”；1.6.25 增加 `13 4A` 后同一时刻可读到 100% + 充电中
- 参考实现 `keyboard-control` 是**按需真查**，没有缓存 hold；LumiBatt
  1.6.21–1.6.23 为了少叫醒键盘加了 60 秒 `aula-hold`，Runtime 把 hold
  当成“休眠中”，面板就显示“100% · 休眠中 · 上次 1 分钟前”。1.6.24 起
  CompX 2.4G（F87Pro/F75）取消 hold，每次按 `poll_sec` 真问；1.6.25 起
  只有鼠标显示“休眠中”，键盘/耳机/手柄显示“未响应”
- F75 / F99 Pro 共用该协议，但本机只对 F87Pro 做了实机验证

---

## 新增一个厂商要改哪几处

1. `app/providers/<厂商>.py`：实现 `attach / read / close`，返回 `Reading(pct, charging=…)`
2. `app/core/registry.py`：`PROVIDERS` 里登记名字
3. `PeripheralBatteryQt.pyw` 的 `VENDOR_HINTS`：`VID → {provider, usage_page, kind, label}`
   —— 登记后 `discover()` 会在开机/插拔时**先试读**，读到才写进 `config.json`
4. 本文件补一节：协议来源链接 + 帧格式 + 实测数据

---

## 离线工具（不在面板里，双击即用）

三个 `.bat` 放在项目根目录，`py -3` 直接跑，**不联网、不起托盘**：

| 文件 | 作用 |
|---|---|
| `设备扫描.bat` | 列出配置设备（在位给读数 / 不在位标“未接入”）、当前所有 HID 设备、键盘连接方式 |
| `报文监听.bat` | 选一台设备，实时打印它上报的十六进制帧，认识的协议会自动翻译成“电量 92%”这种 |
| `蓝牙扫描.bat` | 列出 Windows 已知电量的蓝牙设备（名字 / 百分比 / 是否连着）+ 待读的 BLE 0x180F |
| `采样.bat` | 60 秒只读采样全部设备，做逐字节差分统计，结果写 `docs\sniff_dump.json`（找未知电量字段用） |

监听工具加 `--save 文件路径` 就能把帧存成文本，方便贴给他人对照协议：

```
报文监听.bat --save D:\TxtCNN_Temp\frames.txt
```

调新厂商时的标准流程：先 `报文监听` 看它主动发什么帧（报告 ID、长度、有没有握手），
再去 [BatteryHub](https://github.com/DORON177/battery-hub) 或
[dsh-mchose-battery](https://github.com/Fransice/dsh-mchose-battery) 里找同族芯片的实现，
照抄帧格式，最后用 `设备扫描` 验证读数。
