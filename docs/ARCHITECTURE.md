# 架构

LumiBatt 是 Windows 托盘程序，核心目标不是“尽可能显示数字”，而是**只显示可信读数**。所有层都围绕这条规则设计。

## 分层

```text
PeripheralBatteryQt.pyw
  托盘 / 面板 / 设置页 / 命令行 / 调度
        │
        ├── app/core/       配置、设备运行时、历史、告警、扫描、i18n、更新
        ├── app/providers/  厂商协议：Logitech、ATK、MCHOSE、AULA、PMO、蓝牙、Razer、HID
        ├── app/qt/ui.py    PySide6 弹窗与设置
        └── app/win32/      ctypes HID / CfgMgr32（只读）
```

UI 不认识具体设备；provider 不认识 UI。换一款设备只新增 provider + 型号条目，主程序不改。

## 读取链路

1. `scanner` / `registry` 枚举 HID 集合，按 VID/PID、usage_page 和型号门禁选 provider；
2. provider 发只读请求，解析出 `Reading(pct, charging, full, level_trusted, transport)`；
3. `Runtime` 做防抖、充电防假满、离线判定、历史写入和告警；
4. 托盘 / 面板 / `--json` 只读 `Runtime` 的可信状态，不直接碰 HID。

## 充电防假满

不少无线外设的电量计是电池端电压表，插上线后电压被抬高，固件会突然报 100%。处理规则：

- 充电中单帧电量比上一可信值跳升超过 `CHARGE_JUMP_LIMIT = 8` 个百分点 → 判为不可信；
- 不可信读数不发布、不写历史、不弹“已充满”；
- 旧可信值只作为“上次可信 40%”备注，不冒充当前值；
- 只有协议明确 `full=True` 或状态 3（罗技 `0x1004`）才显示“已充满”。

## 型号目录与门禁

`app/core/catalog.py` 保存型号、VID/PID、usage_page、能力和门禁条件。协议识别不能只看 VID：很多接收器同 VID 下挂键盘/鼠标/耳机，必须同时核对产品串、报文长度、usage_page 或 DeviceType。

`app/core/protocol_probe.py` 先按报文形状找候选，再由 `gate.py` 做确认；没有确认就不自动写配置。

## 历史与告警

`History` 以 JSONL 追加，按 `max_kb` / `keep_days` 裁剪；只有可信读数才写入。`AlertEngine` 做阈值、迟滞、免打扰、充电不提醒、充满提醒，状态落在配置里，重启不重复轰炸。

## 构建

PyInstaller onedir 生成 `dist/LumiBatt/`，Inno Setup 再收成 per-user 安装包。Qt / PySide6 以动态库分发，满足 LGPL-3.0 的可替换要求；`icons/`、`data/models.json`、`licenses/`、`使用说明.txt` 在打包后补到 exe 旁边。

`APP_VERSION` 是版本唯一来源，构建脚本据此生成文件属性和安装器版本号。
