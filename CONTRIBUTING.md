# 参与 LumiBatt

欢迎提交 Bug、设备协议样本和新厂商支持。这个项目最怕的不是“设备少”，而是“为了让设备多而编一个假电量”。所有改动都请守住这条线。

## 开发环境

- Windows 10 / 11
- Python 3.10+
- PowerShell 7（构建安装包时）
- 依赖：`pip install -r requirements.txt`
- 可选：Inno Setup 7（只打安装包时需要）

```powershell
git clone https://github.com/Escanorrepo/LumiBatt.git
cd LumiBatt
py -3 -m pip install -r requirements.txt
py -3 PeripheralBatteryQt.pyw
```

## 提交前自检

```powershell
py -3 -m unittest discover -s tests -t .
py -3 -m compileall -q app PeripheralBatteryQt.pyw tools
```

- 全量测试必须通过；新增协议必须带真实报文样本。
- 不要提交 `config.json`、`data/`、`dist/`、`build/pyi/`、`libs/`、日志或诊断文件。
- 不要提交任何密钥、令牌、个人路径或本机用户名。
- UI 改动请附截图；样式保持现有极简风格，不引入品牌色大改。

## 新设备 / 新厂商

需要准备：

1. 设备型号、VID、PID、连接方式（有线 / 2.4G 接收器 / 蓝牙）；
2. `设备扫描.bat` 输出；
3. `报文监听.bat --save` 的帧样本，或能说明请求/应答结构的真实报文；
4. 读数与官方驱动界面的对照（能拿到就附，拿不到要写明“未实机对照”）；
5. 新增 `tests/test_*`，至少覆盖帧长度、校验、0% 边界、充电标志。

代码位置：

- `app/providers/<vendor>.py`：协议读取；
- `app/core/registry.py`：注册 provider；
- `PeripheralBatteryQt.pyw`：`VENDOR_HINTS` 自动识别；
- `app/core/catalog.py`：型号目录与门禁；
- `docs/protocols.md`：协议来源、帧格式、实测边界。

### 硬性规则

- 没有可信读数路径的设备，不加入自动识别；
- 没有充电状态位的设备，不编充电状态；
- 单帧异常不直接发布，必须有确认/防抖/边界检查；
- 协议来源必须写清楚，参考 GPL / LGPL 项目时只读文档、不复制源码；
- 任何“为了好看”的假 100%、假满电、假充电图标都不接受。

## 版本号

版本号在 `PeripheralBatteryQt.pyw` 的 `APP_VERSION`，按微信式 `主.次.修订`：

- `1.6.20` → `1.6.21`；
- `1.6.99` → `1.7.0`；
- 不补零。

`tools/bump_version.py` 可以辅助修改入口、`build/version_info.txt` 和安装器版本。

## Pull Request

- 一个 PR 只做一件事；协议支持、UI、构建不要混在一起。
- 说明“改了什么、为什么、怎么验证”。
- 涉及读数的改动，附前后对比和失败场景。
- 不要 force-push 已公开的分支。
