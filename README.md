# LumiBatt

**Windows 托盘里的无线外设电量，只报真值。**

鼠标、键盘、耳机、手柄——能读到就显示，读不到就明确说“未知”，不拿电压、时间或报文猜一个数字冒充电量。

![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![License](https://img.shields.io/badge/license-MIT-green)
![Version](https://img.shields.io/badge/release-1.6.26-blue)

![LumiBatt 设备面板](docs/dev_home.png)

## 为什么做这个

Windows 自带的外设电量入口很碎：罗技走 HID++，国产 2.4G 键鼠走厂商私有报文，蓝牙设备走 CfgMgr32 属性，AirPods 又要走 BLE 标准电池服务。很多工具能显示一个百分比，但遇到“插上线就瞬间 100%”的固件，会把假值当真值报出来。

LumiBatt 的原则很简单：

- **读不到就不编**：没有可信读数时显示 `--`，不估算、不沿用旧值冒充当前值。
- **充电时防假满**：充电中单帧跳升超过 8 个百分点，按固件电压误判处理，不发布、不写历史、不弹“已充满”。
- **只有协议明确说“满”才叫满**：单纯 `100% + 充电中` 不算。
- **型号能力有边界**：协议回归通过不等于实机验证通过，文档里会标清楚。

## 功能

- **托盘常驻**：每台设备一个电池环图标，左键打开面板，点面板外自动收起。
- **设备页**：鼠标 / 键盘 / 耳机 / 手柄分页；每台设备一张卡，显示电量、连接方式、剩余时间和充电状态。
- **设置页**：菜单 + 子菜单，常规、提醒、设备、关于四组；支持刷新间隔、主题、开机自启、阈值、免打扰、语言。
- **六种联合国主要语言**：简体中文、英语、法语、俄语、西班牙语、阿拉伯语。
- **低电提醒**：全局阈值 + 按设备覆盖、迟滞、免打扰、充电不提醒、充满提醒。
- **电量历史**：24 小时曲线，记录可信读数；充电假跳变不写入历史。
- **菜单栏读数**：托盘右键直接列每台设备的电量，点一行跳到对应卡片。
- **命令行**：`--json`、`--text`、`--list`，方便状态栏、脚本和其他工具接入。
- **自动更新**：启动时读取 GitHub Releases；发现新版弹窗，下载后校验 SHA-256，静默覆盖安装并自动重启；可勾选跳过当前版本。
- **离线可诊断**：`设备扫描.bat`、`报文监听.bat`、`蓝牙扫描.bat`，只读、不向设备写入。

## 支持范围

目前型号目录 **122 条**，其中键盘 **25 条**。下面列出协议族；具体型号以 `app/core/catalog.py` 为准。

| 设备 / 协议 | 状态 | 说明 |
|---|---|---|
| 罗技 HID++ 2.0 鼠标、键盘、耳机 | ✅ 实机 | `0x1004` 新电量特征、`0x1000` 旧特征、`0x1001` 电压兜底；接收器 1–6 槽按 DeviceType 分键盘/鼠标 |
| ATK / CompX 2.4G 鼠标 | ✅ 实机 | `0xFF02`，17 字节，校验和低 8 位 = `0x4D` |
| MCHOSE / CompX 2.4G 鼠标 | ✅ 实机 | `0xFF01`，65 字节，`0x11` 请求 / `0x13` 应答 |
| 雷蛇 | ⚠️ 未实机 | 90 字节 feature report，按 uchroma 公开协议实现 |
| AULA / 狼蛛 F87 Pro V2、MINI 60 HE PRO | ✅ 协议回归 | `0C45:FEFE`，FF60:0061，AA 10 18 00 查询；产品串硬门禁 |
| AULA F87 Pro V2 C / LANGTU T87 Ultra / NOVA98 | ✅ 协议回归 | `38A6:2712` 65 字节端点 + `0C45:FEFC` 33 字节接收器；identity `A6 38 12 27` 必须匹配 |
| AULA F87Pro / 狼蛛 CompX 2.4G 键盘 | ✅ F87Pro 实机 | `3554:FA09`，FF02:0002，20 字节；`13 4A 01` → `13 CA` → `13 05`；`13 4A` 带充/满电标志，`13 05` 只给电量；F75/F99 Pro 同协议未逐一实机 |
| AULA F108 Pro / 狼途 / 瓦尔基里 / GANSS | ✅ 协议回归 | `05AC:024F`，20 01 查询 + AA 10 18 00 回退，校验和必须通过 |
| ATK / VGN / VXE 2.4G 键盘 | ✅ 协议回归 | 320F:5088/5055、373B:1012/305F，FF1C:0092，04 序号帧；VGN 用 06 字节 |
| MCHOSE G75 V2 / G87 V2 / K99 V3 | ✅ 协议回归 | 3837:3033，GLW 55/AA 65 字节，size + offset + payload 校验 |
| MCHOSE G98 V3 / K87 V3 / G87 V3 | ✅ 协议回归 | 3837:1015，FF80:0001，report 0x4D 的 QHW 序号帧；0% 不采纳 |
| PMO / WOB Aurora 80、P75、Wave75 | ✅ 协议回归 | 36B0:3002/3004/302B/3009/3012，FF60:0061，RDR 10→12→30 会话；接收器必须认出 keyboardType |
| 任意配对蓝牙键鼠 / 耳机 / 音箱 | ✅ | Windows CfgMgr32 设备属性，只读、不建立连接、不唤醒设备 |
| BLE 标准电池服务（0x180F） | ⚠️ 待真机 | 只读已配对设备；Windows 没挂电量时才连一次 |
| 2.4G 键盘（无电量通道） | 只显示连接方式 | 硬件本身不报电量，不编数字 |
| 其他 HID 外设 | ✅ 需校准 | 设置 → 设备 → 校准新设备，逐字节试读，对得上才写入配置 |

> 说明：`✅ 协议回归` 表示已有真实报文样本和单元测试覆盖，不等于每一款型号都在本机实机验证。没有实机过的型号不会写成“实测通过”。

## 安装 / 运行

### 使用安装包

从 GitHub Releases 下载 `LumiBatt-<版本>-Setup.exe`，双击安装。默认安装到 `D:\LumiBatt`；没有 D 盘时回退到 `%LOCALAPPDATA%\Programs\LumiBatt`。安装包是 per-user，不弹 UAC。

### 从源码运行

要求 **Windows 10/11 + Python 3.10+**。

```powershell
pip install -r requirements.txt
py -3 PeripheralBatteryQt.pyw
```

也可以双击 `启动.bat`。首次启动会自动发现设备并写 `config.json`；配置、日志、历史都在程序目录旁，不写注册表（开机自启除外）。

## 界面

设备页：

![设备页](docs/dev_home.png)

设置 → 设备：

![设置设备页](docs/set_devices_new.png)

设置 → 关于（检查更新、自动检查更新）：

![设置关于页](docs/set_about_new.png)

历史曲线：

![历史页](docs/set_history.png)

信息气泡（右上角关闭，点气泡也可关闭）：

![信息气泡](docs/bubble_close.png)

英文界面示例：

![英文设备页](docs/lang_en_device.png)

## 命令行

```powershell
py -3 PeripheralBatteryQt.pyw --json
py -3 PeripheralBatteryQt.pyw --text
py -3 PeripheralBatteryQt.pyw --list
```

`--json` 输出字段：

```text
id / label / kind / model / pct / level_trusted / full / online / charging / transport / age_sec
```

读一轮约 1.2 秒；终端需要 UTF-8 才能正常显示中文。面板和命令行共用同一套读数与“可信值”规则。

## 构建

构建链：PyInstaller onedir + Inno Setup 7，必须使用 **PowerShell 7**。

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File installer\build_installer.ps1
# 只重新打安装包（复用 dist\LumiBatt）
pwsh -NoProfile -ExecutionPolicy Bypass -File installer\build_installer.ps1 -SkipApp
# 额外生成免安装 zip
pwsh -NoProfile -ExecutionPolicy Bypass -File installer\build_installer.ps1 -Portable
```

产物：

- `dist\LumiBatt\`：绿色版目录；
- `dist\安装包\LumiBatt-<版本>-Setup.exe`：安装包；
- `-Portable` 时另出 `dist\LumiBatt-<版本>-便携版.zip`。

如果依赖放在项目 `libs\`，构建脚本会自动加入 `PYTHONPATH`；也可以用 `LUMIBATT_LIBS` 指向依赖目录。安装 Inno Setup：`winget install JRSoftware.InnoSetup.7`。

## 项目结构

架构细节见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)，协议帧记录见 [`docs/protocols.md`](docs/protocols.md)。

```text
PeripheralBatteryQt.pyw   入口：托盘、面板、调度、命令行
app\
  core\                   配置、设备运行时、历史、告警、扫描、更新、i18n
  providers\              厂商协议：罗技、ATK、MCHOSE、AULA、PMO、蓝牙、雷蛇、HID
  qt\ui.py                PySide6 面板与设置页
  win32\                  ctypes 的 HID 与 CfgMgr32 封装
icons\                    托盘电量环图标（深浅两套）
data\models.json          型号显示名
tests\                    协议、充电守卫、配置、历史、i18n、版本号回归
tools\                    设备扫描、报文采样、诊断导出
docs\                     协议记录与界面截图
installer\                Inno Setup 与构建脚本
```

## 新增一个厂商

1. 在 `app/providers/` 新建 provider，实现 `attach / read / close`，返回 `Reading(pct, charging=...)`；
2. 在 `app/core/registry.py` 的 `PROVIDERS` 注册；
3. 在 `PeripheralBatteryQt.pyw` 的 `VENDOR_HINTS` 加 VID / usage_page / kind；
4. 在 `app/core/catalog.py` 加型号条目；
5. 补 `tests/test_keyboard_providers.py` 或对应测试，附真实报文样本；
6. 在 `docs/protocols.md` 记录协议来源、帧格式和实测边界。

**没有真实报文样本、没有可信读数路径的型号，不要加入自动识别。** 宁可少一张卡，也不要多一个假电量。

## 测试

```powershell
py -3 -m unittest discover -s tests -t .
```

当前回归：**185 条通过（GUI 测试在无 PySide6 环境时跳过）**。覆盖充电假跳变、协议帧、型号门禁、配置迁移、历史会话、i18n、版本号进位、更新包 SHA-256/进度与大小校验、卡片菜单回调等。

## 隐私与安全

- 设备读取全部是**只读 HID / 设备属性**，不向设备写入数据，不主动连接未配对设备。
- 不收集遥测，不上传设备信息；唯一的网络请求是检查 GitHub Releases 更新。
- 更新包只有拿到 SHA-256 校验值才会下载；校验不通过直接删除。
- 配置、历史、日志都保存在本机程序目录旁，卸载时默认保留，`/DELETEDATA=1` 才清理。

## 已知限制

- 部分无线外设的“电量计”是电压表，充电瞬间会虚高；程序会压住跳变，但无法把硬件本身变成库仑计。
- 没有充电状态位的设备，不显示闪电图标，也不猜充电状态。
- 2.4G 设备睡着后厂商接口会从系统消失；读到过的设备会保留灰卡和“上次读数”，没读到过的不占位。
- 只允许一个常驻实例；再次启动会直接退出，避免两个托盘抢 HID 句柄。
- 未覆盖的厂商仍可通过“校准新设备”读单字节电量；命令型协议需要新增 provider。

## 许可

自有代码 **MIT**，见 `LICENSE`。界面依赖 PySide6 / Qt（**LGPL-3.0**），随包附 `licenses/` 全文。协议参考、图形规范和商标声明见 `THIRD_PARTY_NOTICES.md`；Solaar（GPL-2.0）与 uchroma（LGPL-3.0）只作协议文档参考，未复制其源码。

## 参与

见 `CONTRIBUTING.md`。提交新设备支持时，请附：

- 设备型号、VID/PID、连接方式（有线 / 2.4G 接收器 / 蓝牙）；
- `设备扫描.bat` 输出；
- 能复现的报文样本或 `报文监听.bat --save` 文件；
- 读数与官方驱动界面的对照（如果能拿到）。

## 版本号

按微信式 `主.次.修订`：`1.6.26`，修订最多到 99，再进 `1.7.0`。不补零。


