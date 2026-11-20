# -*- coding: utf-8 -*-
"""标准测量配置的单一来源（SR430 + 单色仪）。

★ 为什么单独成模块：这些值原先在 `py32/sp_worker.py` 和 6 个独立脚本里各写
  一份字面量。2026-11-04 把鉴别器工作点从 −4 mV 改到 −10 mV 时要手改 8 个
  文件；漏一处就会出现"标准配置写旧值"或"自检误报不符"——2026-10-30 的六条
  固定伪峰，直接原因就是标准配置把 −4 mV 覆盖回 −2 mV。

★ 只放"配置值"，不放时序与实测依据：门控宽度、等待窗、重试次数仍在
  `sp_worker.py` / `sp_optics.py`，那里的注释跟着各自的现场证据走。

★ 依赖：零（纯常量）。64 位界面、32 位后端、离线自检脚本都可以 import。
"""

# ---- 鉴别器（SR430 前面板 SIGNAL INPUT 的门槛）----
# 2026-11-04 定 −10 mV：−4 mV 踩在高压引线干扰脉冲幅度分布最陡处
# （阈值漂 0.4 mV 暗底就变 15%，斜率 37.1 %/mV）；−10 mV 的峰/底 = 793/30
# （对比度几何均值 ×2.41），斜率 1.8 %/mV，暗底约 446 cps。
# 代价：−4 mV 时代的历史数据与新数据不可直接比。
DISC_V = -0.010
DISC_SLOPE = 1          # DCSL：1 = 下降沿

# ---- 触发（AUX1 → TRIGGER 回环，模式 B 的边沿由此产生）----
TRIG_LEVEL_V = -0.2     # TRLV
# ★★ 2026-11-10 实测结论（两轮，含反证）：
#   ① 触发必须**穿越阈值**才有边沿。TRLV=−0.2 V 时 0→+5 全程在阈值之上，
#      **一个沿都不产生**（20 次全部 SCAN?=0，但 ERRS bit6 也是 0 —— 只看
#      bit6 会误判成"很干净"，这是本日踩过的判据坑）。上升沿必须从阈值
#      **以下**起步（如 −5→+5）。
#   ② 下降沿（+5→−5）每点只发一条触发，却仍有约 20% 的 ERRS bit6。
#      已排除：收尾回零沿、+5 驻留时间、脉冲幅度、触发电平、上膛等待时长。
#   ③ 因此**维持下降沿**（TRSL=1，+5→−5）—— 这是本机唯一稳定能触发、
#      且与既有全部脚本/历史数据一致的方案。
TRIG_SLOPE = 1          # TRSL：1 = 下降沿
# 模式 B 的触发波形：前 → 后。方向必须与 TRIG_SLOPE 配套，否则「永远触发不了
# 且不报错」；而且**必须跨越 TRIG_LEVEL_V**（见上面 ①）。
TRIG_PULSE_PRE = 5.0    # 阈值之上
TRIG_PULSE_POST = -5.0  # 阈值之下（这一步才是触发沿）

# ---- 单色仪 ---- 
SLIT_UM = 10.0          # 入缝工作宽度（µm）；缝宽与线宽基准绑定
EXIT_SLIT = 10.0        # 出口手动狭缝登记刻度（程序读不到，只能比对人工登记值）
FLIPPER2 = 1            # 出口摆镜：1 = 侧出 → PMT

# ---- 采集档 ----
DEFAULT_BWTH = 14       # 默认 bin 宽度档（自动选档的封顶值）

# ==== SR430 档位表（bin 宽，秒）====
# ★★ 唯一字面量。这张表是**非线性**的（手册原文，**没有 10 ns / 20 ns 档**：
#   0=5 ns、1=40 ns、2=80 ns…），必须查表，不能按倍数推算。
#   2026-11-19 收敛：此前它在 5 处各有一份 ——
#     py32/sp_worker.py、sp_gui.py（BWTH_BIN_S）、py32/sp_wavelength_cal.py、
#     py32/sr430_darkcount.py、py32/sr430_fastscan_probe.py。
#   其中 darkcount 那份把 16~19 档抄成了 1.3107e-3 / 2.6214e-3 / 5.2429e-3 /
#   10.486e-3（与原值差 0.002%）—— 这就是"同一事实抄多份"必然的结局：
#   数值全合法、不报错、只是 cps 分母悄悄变了。
#   改档位只改这里；其余文件一律 `= sp_std.BIN_WIDTH` 或 `sp_std.NBINS`。
BIN_WIDTH = {0: 5e-9, 1: 40e-9, 2: 80e-9, 3: 160e-9, 4: 320e-9, 5: 640e-9,
             6: 1.28e-6, 7: 2.56e-6, 8: 5.12e-6, 9: 10.24e-6, 10: 20.48e-6,
             11: 40.96e-6, 12: 81.92e-6, 13: 163.84e-6, 14: 327.68e-6,
             15: 655.36e-6, 16: 1.31072e-3, 17: 2.62144e-3, 18: 5.24288e-3,
             19: 10.48576e-3}
NBINS = 1024            # 记录长度（BREC=1 时的 bin 数）
#: 下标即档位的元组（给"按索引取"的调用方用，如界面的 BWTH_WINDOW[bwth]）
BIN_WIDTH_LIST = tuple(BIN_WIDTH[i] for i in range(20))
#: 各档采集窗口（秒）= NBINS × bin 宽；窗口既是等待判据又是 cps 的分母
BWTH_WINDOW = tuple(NBINS * BIN_WIDTH[i] for i in range(20))

# ==== 触发时序：Tbusy 与记录间隔 ====
# ★★ 唯一来源（2026-11-20 从 py32/sp_worker.py 收到这里）。
#   后端用它判"触发频率是否装得下 nrec"（_report_trigger_limit），
#   界面用它算"还剩多久"（sp_gui._point_seconds）—— 两边必须同一个数，
#   否则会出现"后端拒绝启动、界面却说只要 2 分钟"。
# Tbusy = N×Tbin + N×250 ns + 150 µs：一次触发从开始到可再次触发的忙时。
# 触发在 SYNC/BUSY 为高期间到达会被 SR430 **静默丢弃**，不报任何错。
TRIG_ACCUM_PER_BIN_S = 250e-9
TRIG_OVERHEAD_S = 150e-6
#: nrec>1 时两条记录之间的重武装余量（秒）。
#: 0.2 有真机依据：50 ms 时 60 点里 24 点只采到 2 条（丢第 3 条）。
#: 后端可用环境变量 SP_NREC_GAP_S 覆盖（只在 daemon 启动时读）；界面估时按
#: 这个默认值算 —— 真调小了界面会略微高估，方向安全（不会谎报"快好了"）。
NREC_GAP_DEFAULT_S = 0.2
#: 模式 A 的重武装余量（秒）。
#: ★★ A 档不需要像 B 档那样睡满 0.2 s —— 外部触发周期 1/f 本身就在等，
#:   仪器在 BUSY 期间丢掉的触发是硬件行为，不需要软件再补时间。
#:   只需补齐「Tbusy 超出 1/f 的那部分」+ 这点建立余量，见 nrec_gap_s()。
#:   2026-11-20 实测依据：10 Hz / BWTH11 / nrec5（H1）每条记录多花 0.265 s，
#:   其中 0.2 s 全是 `time.sleep` 的死等，实际只需要 Tbusy 0.042 + 余量。
TRIGA_REARM_MARGIN_S = 0.05


def tbusy_s(bwth, nbins=NBINS):
    """一次触发从开始到可再次触发的忙时（秒）；档位非法返回 None。"""
    try:
        t_bin = BIN_WIDTH[int(bwth)]
    except (KeyError, TypeError, ValueError):
        return None
    return nbins * t_bin + nbins * TRIG_ACCUM_PER_BIN_S + TRIG_OVERHEAD_S


def max_trigger_hz(bwth, nbins=NBINS):
    """该 bin 宽度下的最高触发频率（Hz）；档位非法返回 None。"""
    t = tbusy_s(bwth, nbins)
    return (1.0 / t) if t else None


def nrec_gap_s(bwth, trig_mode, trig_hz=0.0, base_gap=None):
    """`nrec>1` 时两条记录之间**还要额外等**多久（秒）。

    ★★ 唯一实现（2026-11-20）：后端 `read_records` 的开销、界面估时、
      用例的判据全部调这里，避免"后端已经不等了、界面还在按 0.2 s 估"。

    B 档（内部 AUX1）：固定 base_gap。软件要发脉冲、要轮询，仪器重武装的时间
      没人替它等 —— 实测 50 ms 会丢第 3 条（2026-11-05），所以不能压。

    A 档（外部 TTL）：**1/f 本身就在等**。仪器在 BUSY 期间到达的触发是硬件
      丢弃的（ERRS bit6），不需要软件补时间；只有 1/f 短于 Tbusy 时才要补差额。
      返回 `max(0, Tbusy + 余量 − 1/f)`。

    频率未登记（trig_hz<=0）时退回 base_gap：判不了周期就不猜。
    """
    if base_gap is None:
        base_gap = NREC_GAP_DEFAULT_S
    if (trig_mode or '').strip().upper() != 'A':
        return float(base_gap)
    try:
        f = float(trig_hz or 0.0)
    except (TypeError, ValueError):
        f = 0.0
    if not (f > 0):
        return float(base_gap)
    tb = tbusy_s(bwth) or 0.0
    return max(0.0, tb + TRIGA_REARM_MARGIN_S - 1.0 / f)


def disc_v_str(nd: int = 3) -> str:
    """DCLV 的定长字符串（默认 '-0.010'）。

    写 SR430 命令时必须保留 3 位小数：`%g` 会给出 '-0.01'，虽然仪器能接，
    但日志/自检里两种写法混着出现，排查时容易当成两个值。
    """
    return '%.*f' % (nd, DISC_V)
