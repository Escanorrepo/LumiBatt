"""Provider 插件接口。新增设备类型只需实现这四个方法。"""
from __future__ import annotations


class Provider:
    """电量读取器基类。

    约定：
      * attach(dev) 只做绑定与必要的一次性初始化，不能阻塞太久；
      * read() 返回 Reading 或 None（None 表示这次没拿到，交由调度器退避）；
      * 任何异常都会被调度器捕获，不会影响其它设备。
    """

    name = "base"

    def __init__(self):
        self.dev = None

    def attach(self, dev):
        self.dev = dev
        return self

    def read(self):
        raise NotImplementedError

    def close(self):
        pass
