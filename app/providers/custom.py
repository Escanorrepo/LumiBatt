"""自定义电量：把「校准」出来的读法存进配置，下次直接按它读。

配置里的设备条目带这几个字段就够了：

    "provider": "custom",
    "report_id": 4,      # 特征报文 id
    "offset": 7,         # 第几个字节
    "scale": 1           # 原始值 × scale = 百分比（有的设备给 0–200 或 0–5 格）

不写死任何 VID/PID，所以任何外设只要电量在特征报文里，都能这么接。
"""
from __future__ import annotations

from .base import Provider
from ..core import probe
from ..core.device import Reading


class CustomProvider(Provider):
    def __init__(self):
        super().__init__()
        self.path = None
        self.dev = None
        self.report_id = 0
        self.offset = 1
        self.scale = 1.0

    def attach(self, dev):
        self.dev = dev
        self.path = getattr(dev, "path", None)
        # 配置整条从 registry 注入（self.spec）；单独 attach 时退回 dev.spec
        spec = getattr(self, "spec", None) or getattr(dev, "spec", None) or {}
        self.report_id = int(spec.get("report_id", 0))
        self.offset = int(spec.get("offset", 1))
        try:
            self.scale = float(spec.get("scale", 1) or 1)
        except (TypeError, ValueError):
            self.scale = 1.0
        return self

    def read(self):
        if not self.path:
            return None
        pct = probe.read_custom(self.path, self.report_id, self.offset,
                                self.scale)
        if pct is None:
            return None
        return Reading(pct=pct, source="custom")

    def close(self):
        self.path = None
        self.dev = None
