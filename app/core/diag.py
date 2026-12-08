"""诊断日志：给"吞掉异常"的地方留一条可查的线。

以前满项目都是 `except: pass`——真出问题时日志里一片安静，
只能靠猜。这里不是要把每个可忽略的异常都喊出来，而是：

* 写一条到 app.log，带模块 / 动作 / 异常类型；
* 同一个 key 默认 60 秒只写一条，末尾标"（同类已合并 N 次）"，
  免得每 2 秒轮询一次就往日志里灌 30 条；
* 真正严重的路径用 force=True，不节流。

零依赖，任何层都能 import（不反向依赖 .pyw）。
"""
from __future__ import annotations

import time
import traceback

_sink = None            # 由宿主（PeripheralBatteryQt.pyw）注入真正的 log()
_last = {}              # key -> (时间戳, 合并次数)
DEFAULT_INTERVAL = 60.0


def set_sink(fn):
    """注入日志落点：签名 fn(str)。没注入时退到 stderr，CLI 工具也能看到。"""
    global _sink
    _sink = fn


def _write(text):
    if _sink is not None:
        try:
            _sink(text)
            return
        except Exception:       # 日志本身失败就绝不能把业务再拖崩
            pass
    try:
        import sys
        print(text, file=sys.stderr)
    except Exception:
        pass


def note(key, message, exc=None, interval=DEFAULT_INTERVAL, force=False,
         with_trace=False):
    """记一条"被忽略的异常"。同 key 在 interval 秒内只写一次。"""
    now = time.time()
    prev = _last.get(key)
    if not force and prev is not None:
        ts, count = prev
        if now - ts < interval:
            _last[key] = (ts, count + 1)
            return False
        _last[key] = (now, 0)
        if count:
            message = f"{message}（同类已合并 {count} 次）"
    else:
        _last[key] = (now, 0)

    if exc is not None:
        head = f"[忽略] {key}: {message} -> {type(exc).__name__}: {exc}"
    else:
        head = f"[提示] {key}: {message}"
    if with_trace and exc is not None:
        head += "\n" + "".join(traceback.format_exception(
            type(exc), exc, exc.__traceback__))
    _write(head)
    return True


def reset():
    """给测试用：清掉节流状态。"""
    _last.clear()
