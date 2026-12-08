# 安全说明

## 报告问题

请通过 GitHub 的私密安全公告提交：

<https://github.com/Escanorrepo/LumiBatt/security/advisories/new>

不要在公开 Issue 里贴可被利用的细节、账号信息、设备序列号或完整本机路径。

## 设计边界

- 设备读取使用只读 HID feature/input report 和 Windows CfgMgr32 属性，不向设备写入。
- 不主动连接未配对的蓝牙设备；BLE 只读已配对节点，并做连接冷却。
- 不收集遥测、不上传设备信息、不包含崩溃上报。
- 唯一网络请求是 GitHub Releases 更新检查；下载安装包前必须校验 SHA-256，没有校验值就拒绝。
- 配置、历史、日志保存在程序目录旁，不写系统目录；卸载默认保留，`/DELETEDATA=1` 才删除。

## 依赖

PySide6 / Qt 以 LGPL-3.0 动态库随包分发，见 `licenses/`。第三方协议参考和许可见 `THIRD_PARTY_NOTICES.md`。
