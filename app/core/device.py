"""设备运行时模型：把一次采集结果和调度状态收在一个对象里。"""
from __future__ import annotations

import threading
import time

# 连续失败几次判定为断开。两次约 1.5 分钟，既不被偶发抖动误判，
# 也不会让用户长时间看到"假满电"。
OFFLINE_FAILS = 2

# 充电标志的可信时长：设备睡着后 charging 会沿用它，久了就不能再当真
CHARGING_FRESH_SEC = 600

# 插线瞬间允许的最大电量跳升。真正的充电是每小时几个到几十个点，
# 不可能 40%→100% 在两秒内完成；超过这个值先按“固件假满电”处理，
# 不发布、不写历史、不弹“已充满”。（MyFinder 对 ATK HFD 的做法更保守：
# 充电时直接不报百分比；罗技则把 charging/almost full/full 分成三种状态。）
CHARGE_JUMP_LIMIT = 8


class Reading:
    """一次电量读数。"""

    __slots__ = ("pct", "charging", "source", "raw", "ts", "settling",
                 "level_trusted", "full")

    def __init__(self, pct, charging=None, source="", raw="",
                 settling=False, level_trusted=True, full=None):
        self.pct = max(0, min(100, int(pct)))
        self.charging = charging
        self.source = source
        self.raw = raw
        # False：协议明确说“充电时不给可信百分比”，或读数出现物理上
        # 不可能的插线瞬间跳升。这个数只用于内部对照，不往界面发布。
        self.level_trusted = bool(level_trusted)
        # True 只有协议明确回“已充满”才成立；100% + 充电中不等于充满。
        # （罗技 HID++ 的 status=3 才是 full；ATK HFD 充电时干脆不报百分比。）
        self.full = full
        # 防抖在等第二帧（source 带 +hold），不是设备睡着了：
        # 充电时电量一直在涨，每一帧都会走到这里，不能算休眠
        self.settling = bool(settling)
        self.ts = time.time()

    def __repr__(self):
        return (f"<Reading {self.pct}% charging={self.charging} "
                f"src={self.source}>")


class Runtime:
    """一台设备的调度与最新状态。"""

    __slots__ = ("id", "label", "spec", "provider", "pct", "charging",
                 "source", "ts", "fails", "error", "interval", "next_due",
                 "online", "last_hist_pct", "last_hist_ts", "offline_since",
                 "slept", "live_ts", "busy", "lock", "base_interval",
                 "stable_reads", "level_trusted", "full")

    def __init__(self, spec, provider, interval=30):
        self.id = spec["id"]
        self.label = spec.get("label") or self.id
        self.spec = spec
        self.provider = provider
        self.pct = None
        self.charging = None
        self.source = ""
        self.ts = 0.0
        self.fails = 0
        self.error = ""
        self.base_interval = max(2, int(interval or 2))
        self.interval = self.base_interval
        self.stable_reads = 0
        self.next_due = 0.0
        self.online = False
        self.offline_since = 0.0
        # 有读数但其实是“沿用上次”（atk-hold 那类）：设备在位、睡着了，
        # 值冻住不动。live_ts 记最后一次真读数，卡片上的“上次多久前”用它
        self.slept = False
        self.live_ts = 0.0
        self.level_trusted = True
        self.full = None
        self.last_hist_pct = None
        self.last_hist_ts = 0.0
        # 后台读线程在跑这一台时 busy=True：定时器再看到它也不会重复排队。
        # lock 把“读”和“补绑/关句柄”串起来，避免 UI 线程拆掉正在读的通道。
        self.busy = False
        self.lock = threading.Lock()

    # ---------------------------------------------------------------- 采集
    def poll(self, now, max_backoff=600):
        """同步读一次（测试与单次诊断用）。界面常驻路径走后台线程 + accept。"""
        error = ""
        try:
            reading = self.provider.read()
        except Exception as exc:  # 单个设备异常不能拖垮主循环
            reading = None
            error = f"{type(exc).__name__}: {exc}"
        return self.accept(reading, now, error, max_backoff)

    def accept(self, reading, now, error="", max_backoff=600):
        """把一次读取结果落进状态机。reading=None 表示这次没拿到。"""
        self.error = error or ""

        # 0% 突降保护：上一帧还有 20% 以上，这一帧突然 0 又不在充电，
        # 基本都是休眠/断连时设备回的残缺帧。不认它，按“这次没读到”处理，
        # 免得面板闪一下 0%、还弹一条“该充电了”。
        if (reading is not None and reading.pct == 0 and self.pct
                and self.pct >= 20 and not reading.charging):
            reading = None
            self.error = "0% 突降，按读取失败处理"

        if reading is None:
            self.fails += 1
            # 一次没读到就把自适应间隔收回基础值：失败后先快速重试一次，
            # 再按 fails 做指数退避；不要把已经涨到 5 分钟的间隔拿来当起点。
            self.stable_reads = 0
            self.interval = self.base_interval
            if self.fails >= OFFLINE_FAILS and self.online:
                self.online = False
                self.offline_since = now
                self.slept = False
            elif self.fails >= OFFLINE_FAILS and not self.online:
                self.offline_since = self.offline_since or now
            delay = min(self.base_interval * (self.fails + 1), max_backoff)
            self.next_due = now + delay
            return None

        old_pct, old_charging = self.pct, self.charging
        hold = (str(reading.source or "").endswith("hold")
                and not getattr(reading, "settling", False))
        trusted = bool(getattr(reading, "level_trusted", True))
        # 插线瞬间 40%→100%：多数外设的电量计不是库仑计，而是看电压。
        # 充电器一插，端电压立刻抬高，固件就把“电压高”当成“快满了”。
        # 这不可能是真实电量，先扣住旧值；等拔线或后续真实爬升再认。
        if (trusted and reading.charging and old_pct is not None
                and reading.pct > old_pct + CHARGE_JUMP_LIMIT):
            trusted = False
            self.error = "充电瞬间跳升，按不可信读数处理"
        changed = (old_pct is None or reading.pct != old_pct
                   or bool(reading.charging) != bool(old_charging))
        self.fails = 0
        self.online = True
        self.offline_since = 0.0
        # live_ts 只记“可信读数”的时间：充电跳升被扣住时，pct 还是插线前
        # 的旧值，若把当前时间写进 live_ts，断开后的“上次 N 分钟前”会变成 0。
        if not hold and trusted:
            self.live_ts = reading.ts
        self.charging = reading.charging
        # 充电优先：插着线就不可能是在“睡觉”，两个状态互斥。
        # 开源电量工具（xbattext、GNOME Power Monitor）也都是充电态压过其它态。
        self.slept = hold and not bool(self.charging)
        self.source = reading.source
        self.ts = reading.ts
        self.level_trusted = trusted
        self.full = getattr(reading, "full", None) if trusted else None
        if trusted:
            self.pct = reading.pct

        # 自适应调度：数值变了 / 正在充电 → 回到基础间隔；连续稳定不变
        # → 逐次加倍，最多 5 分钟。电量本来就是慢变量，没必要每 2 秒叫醒
        # 接收器；打开面板或手动刷新会 force 一次，看到的仍是当前值。
        if changed or bool(self.charging):
            self.stable_reads = 0
            self.interval = self.base_interval
        else:
            self.stable_reads += 1
            if self.stable_reads >= 2:
                self.interval = min(max(self.interval * 2, self.base_interval),
                                    300)
        self.next_due = now + self.interval
        return reading

    # ---------------------------------------------------------------- 展示
    @property
    def charging_live(self):
        """充电标志的新鲜版：只有最近真读到过才算数。

        设备睡着以后 charging 一直沿用最后一次的值；如果那次正好在充电，
        卡片就会永远挂着“充电中”、还把“休眠中”压掉。超过 10 分钟没有真
        读数，就当作充电未知，回到正常的休眠 / 上次读数展示。
        """
        if not self.charging:
            return False
        # 充电但电量不可信时，live_ts 里还是插线前的旧值；充电标志本身
        # 是这一帧刚读到的，所以用 ts 判断新鲜度。
        ref = self.ts if not self.level_trusted else (self.live_ts or self.ts)
        return bool(ref) and (time.time() - ref) <= CHARGING_FRESH_SEC

    @property
    def stale(self):
        """有历史读数但当前已失联：界面上必须灰掉，不能继续报旧数字。"""
        return self.pct is not None and not self.online
