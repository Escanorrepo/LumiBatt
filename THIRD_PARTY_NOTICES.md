# 第三方组件与协议来源声明

本程序（LumiBatt / 外设电量）自有代码以 MIT 许可发布，见 `LICENSE`。
下表列出随包分发的第三方组件，以及协议实现时参考过的开源项目。

## 一、运行时与构建期组件

| 组件 | 版本 | 许可 | 说明 |
|---|---|---|---|
| PySide6（Qt for Python） | 6.12.1 | **LGPL-3.0** | 界面与托盘能力。以动态库形式随包分发，全文见 `licenses/LGPL-3.0.txt` 与 `licenses/GPL-3.0.txt` |
| Qt 6 | 6.12.x | **LGPL-3.0** | 随 PySide6 一同分发 |
| shiboken6 | 6.12.1 | **LGPL-3.0** | PySide6 绑定层 |
| bleak | 0.22+ | MIT | BLE 标准电池服务 0x180F 扫描与读取 |
| winrt / pywinrt 后端 | 随 bleak | MIT | Windows BLE 的 WinRT 绑定 |
| qtawesome | 1.4.2 | MIT | 仅构建期取关闭键字形；运行时只读预渲染 PNG，不随包 |
| QtPy | 2.4.3 | MIT | qtawesome 的构建期依赖 |
| Font Awesome Free（字体） | 5.x | SIL OFL 1.1 / CC BY 4.0 | 仅构建期取字形 |

构建工具（不随包分发）：PyInstaller（GPL-2.0 + bootloader exception）、Inno Setup 7（Inno Setup License）。它们只用于生成 `dist/` 产物。

### 关于 LGPL-3.0 的三条义务

1. 本程序**未静态链接** Qt，Qt 以独立的动态库（`Qt6*.dll`、`PySide6/*.pyd`）随包提供。
2. 你可以用**接口兼容的修改版 Qt** 替换包内同名 DLL 后继续运行本程序。
3. LGPL-3.0 与 GPL-3.0 全文见 `licenses/`，Qt 源码可从 <https://www.qt.io/download-open-source> 获取。

## 二、协议实现参考（MIT，已按许可要求署名）

以下项目为鼠标/接收器电量协议的开源实现，本项目按其协议逻辑用 Python 重写，
未整体拷贝其源码目录结构：

| 项目 | 作者 | 许可 | 用在哪 |
|---|---|---|---|
| [noosxe/atk-tool](https://github.com/noosxe/atk-tool) | © 2026 Levon Kirakosyan | MIT | ATK / CompX 2.4G 电量协议（`app/providers/atk_proto.py`） |
| [Techxey/atk-mouse-battery](https://github.com/Techxey/atk-mouse-battery) | © 2026 Techxey | MIT | 同上，交叉验证应答帧结构 |
| [Fransice/dsh-mchose-battery](https://github.com/Fransice/dsh-mchose-battery) | © Fransice | MIT | MCHOSE / CompX `0xFF01` 协议（`app/providers/mchose.py`） |
| [BatteryHub](https://github.com/krisgfx9/BatteryHub)（原名 Wireless Battery） | © krisgfx9 | MIT | Windows 蓝牙电池属性与 HFP 节点电量口径（`app/providers/system_bt.py`） |

## 三、仅参考文档、未使用代码的项目

| 项目 | 许可 | 说明 |
|---|---|---|
| [Solaar](https://github.com/pwr-Solaar/Solaar) | GPL-2.0-or-later | 参考其文档、HID++ 行为描述与 0x1001 电压→电量的一组实测拐点（13 个数值，见 `logitech.py` 注释）；其余代码按 Logitech 公开的 HID++ 2.0 规范独立实现 |
| [uchroma](https://hyperb1iss.github.io/uchroma/) | LGPL-3.0 | 只读其公开的 Razer HID 协议参考页；`app/providers/razer.py` 按该文档独立实现，**未复制其源码**（且未实机验证） |
| [libratbag](https://github.com/libratbag/libratbag) | MIT | 交叉核对 HID++ 特征编号 |
| [OpenRazer](https://github.com/openrazer/openrazer) | GPL-2.0 | 交叉核对 Razer 报文长度（仅文档层面） |

## 四、界面与图形来源

| 来源 | 许可 | 用在哪 |
|---|---|---|
| WinUI / Fluent Motion 规范 | MIT | 动效时长与缓动曲线（250 / 167 / 83 ms，`cubic-bezier(0,0,0,1)`） |
| iOS `UISwitch` 比例与 `#34C759` | — | 滑动开关外观（自绘） |
| Lucide / Tabler 线性图标 | ISC / MIT | 托盘与界面图标（自绘，未直接引用图标文件） |
| `qt-material` / `QDarkStyleSheet` | BSD / MIT | 仅借鉴 token 化换肤思路，未引入依赖 |

## 五、商标声明

Logitech、罗技、ATK、MCHOSE / 迈从、Razer / 雷蛇、Microsoft、Windows 等名称与商标
归各自权利人所有。本项目与上述厂商**无隶属、无授权、无背书关系**，
仅在描述兼容性时使用这些名称。
