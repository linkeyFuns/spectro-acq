# -*- coding: utf-8 -*-
"""曲线（扫描谱 / 时间扫描）的**纯几何与纯计算** —— 与界面控件无关。

为什么单独一个文件
------------------
2026-10-20 之前，这些常量和函数住在 `sp_gui.py` 里（一个 4000+ 行、120 个方法的
`App` 类旁边）。后果：

  · 想知道"刻度是怎么算的"要翻 4000 行；
  · `tools/check_curve_text.py` 为了验几何，只能 **import 整个 sp_gui**
    （连带把 tkinter 拖进来，因此那个守卫必须在带 tkinter 的 64 位 Python 下跑）；
  · 屏幕绘制（Canvas）和 SVG 导出各写了一遍刻度/折线逻辑，只能靠注释保证一致。

这个文件只做**数值 → 数值**的事：挑刻度间隔、算数据→像素映射、给刻度值、
算该画哪些圆点、找最近点、拼 SVG 字符串。**不 import tkinter、不碰任何控件**，
所以能在无界面环境里被直接验证（32 位解释器也行）。

边界（有意为之）
----------------
  · **画布尺寸**由调用方给（GUI 从 `Canvas.winfo_width()` 取，SVG 用固定 900×420）；
  · **颜色 / 字体**也由调用方传进来 —— 本文件不认识 `sp_style`，只认传参；
  · 真正的 `cv.create_line(...)` 之类仍留在 `sp_gui.App._curve_*` 里
    （那部分必须依赖 tkinter），但它们只做"照着这里给的数字画"。

与既有守卫的关系
----------------
`tools/check_curve_text.py` 现在直接 `import sp_curve`（不再需要 tkinter）。
另有两处元断言：① 几何常量必须仍从这里导出；② `sp_gui` 的绘制代码必须引用这些
常量而不是写死数字 —— 防"抽出来了却被架空"。
"""
import math


class CurveState:
    """单条曲线的**运行时数据**捆（每个数据源一个实例）。

    为什么单独一个类
    ----------------
    之前这些字段散在 `App` 上（`scan_pts` / `scan_range` / `scan_file` /
    `scan_meta` 以及时间扫描的同名 `tscan_*`），加第三种曲线就得在 `App` 上
    再添一整套属性、并在每个 `_curve_*` 方法里加 `if src == ...`。现在每源一份
    `CurveState`，`_curve_src` / `_export_ctx` 只做「取哪一份 + 拼 GUI 接线」的转发。

    边界（有意为之）
    ----------------
    · 本类只存**数据**（点序列 / x 轴范围 / 最近文件 / 最近元信息 / 悬停 item id /
      已画点数）；不碰任何 tkinter、不知道画布控件叫什么。
    · 几何 / 轴标签 / 颜色由调用方（`sp_gui.App._curve_*`）负责，本类不掺和。
    """

    def __init__(self, xr=(0.0, 0.0)):
        self.pts = []              # [(x, 扣本底 cps), ...] x 递增
        self.range = tuple(xr)     # 曲线 x 轴范围（= 本次扫描起止 / 时间窗）
        self.file = None           # 最近一次落盘的 CSV 完整路径
        self.meta = {}             # 最近一次 *_done 事件的全部字段
        self.hover_ids = ()        # 悬停十字线的 canvas item id（tuple）
        self.rendered = 0          # 已画出的点数（避免同一帧重复重画）
        # ★ rc50：亮峰表里选中的峰 (x, v)；画竖线 + 圈，随重画保留。
        #   只影响显示，不动数据；_curve_reset 会清掉。
        self.highlight = None
        # ★ rc51：框选放大后的横轴视野 (x0, x1)；None = 全范围。
        #   只影响显示：第 3 秒的 CSV 仍是全量；SVG 导出按当前视野。
        self.view = None
        # ★ 2026-11-07：每个点所属的扫描段（与 pts 等长；None = 不分段）。
        #   用途只有一个 —— 段间**未测量空隙不画连线**（分段扫描同一张图里
        #   有多段数据时，一条贯穿空隙的直线会伪造出"测过"的假象）。
        self.seg_ids = []
        self.cur_seg = None


# ============ 曲线几何常量（画图与"几何回归测试"共用同一份）============
# ★ 2026-10-08：这些数字原来直接写死在 App._curve_redraw 里，
#   而 tools/check_curve_text.py 是**照着公式另抄了一遍**去验证的 ——
#   公式改了、抄的那份没跟着改，验证照样全绿，等于没验。
#   现在抽成模块常量 + curve_geom() 纯函数：绘制代码和验证脚本引用**同一份**，
#   几何一旦被改坏，验证会立刻失败（而不是安静地继续打印"全部通过"）。
CURVE_PAD = (68, 16, 14, 40)     # 左 / 右 / 上 / 下 内边距
CURVE_EDGE_GUARD = 14            # 刻度离左右边界小于它 → 换锚点（防被框切掉）
CURVE_TICK_DY = 6                # x 刻度数字在轴线下方的偏移
CURVE_TITLE_DY = 22              # 轴标题单独占底部一行（与刻度分开，防叠字）
CURVE_YLABEL_DX = 6              # y 轴数字与轴线之间的间隙
CURVE_LABEL_H = 10               # 单行文字包围盒高度（8 px 字号 + 余量）
CURVE_CHAR_W = 4.5               # 保守字宽（用于估算包围盒，宁可估宽不估窄）
# ★ 2026-10-13（fun："步长小的时候曲线上的点太密集"）：相邻数据点的像素间距
#   小于它时不再逐点画圆点（0.01 nm 步长下 100 nm 有一万个点，逐点画圆必然糊成
#   一片、且每 tick 重画上万个圆会卡），改为只高亮"当前测量点"；
#   间距足够时才逐点画小圆点（保留每点可见的细节）。
CURVE_MARKER_MIN_GAP = 6         # 逐点画圆点的最小像素间距（px）
# ★ 2026-10-24（fun："扫描曲线要尽量展示好图谱形状"）：纵轴的两处自适应。
#   ★ 2026-10-24 rc48 修正：原来的"98 分位 + 3 倍"会把**真实窄谱线**当尖峰削掉 ——
#     一条 FWHM 0.35 nm 的 Hg 线在 0.1 nm 步长下只占 ~4 个点（<2%），
#     分位数 q98 仍落在基线上 ⇒ vtop 被收到基线附近，整条谱被压平。
#     现在只认"**孤立**单点/两点尖峰"（宇宙线、放电脉冲）：在 ±2 邻域内，
#     高度 ≥ 峰值 50% 的点 ≤ 2 个才收顶；真实谱线在同样邻域内有 3~5 个点，
#     不会被误判。波长步长 > 0.1 nm 时真实窄线可能只占 1 点 ⇒ **不做收顶**。
#   ② 贴底：连续谱 + 弱线（本底 3800、峰 4200）时下界若仍锚在 0，
#      400 cps 的起伏只占画布高的 8.5%（约 24 px）。数据整体远高于 0 时把下界收到贴着数据，
#      并在信息行/导出里标"纵轴起点非 0"。
CURVE_SPIKE_SUPPORT = 2          # ±2 邻域内 ≥50% 峰值的点数 ≤ 它 → 孤立尖峰
CURVE_SPIKE_MED_KNEE = 3.0       # 还要高于中位数的 3 倍（基线噪声不参与）
#   0.11 而不是 0.1：3300 点扫 330 nm 时步长算出来是 0.10003，卡 0.1 会误关。
CURVE_SPIKE_MAX_STEP_NM = 0.11   # 波长步长 > 它时不做收顶（真实窄线可能只占 1 点）
CURVE_FLOOR_RATIO = 0.25         # vmin > ratio × vtop 时，下界不再锚 0
CURVE_FLOOR_PAD = 0.08           # 下界在数据最小值之下再留 8% 窗口余量
# ★ 2026-10-24 rc48：动态范围大时自动改用 asinh 纵轴。
#   实测 200~1000 nm 谱：最强 9.2e4、基线 68、弱线 137~492 cps。
#   线性轴里弱线只占 0.1~0.5%（<1 px），谱形只剩几根强线；
#   asinh 在 0 附近近似线性、对大值取对数，强弱线能同时看清，且负值（扣本底）也有定义。
#   刻度仍写**真实 cps**（1/2/5×10^n），不是变换后的数。
CURVE_LOG_RATIO = 50.0           # vtop / 基线中位数 ≥ 它 → 自动 asinh
CURVE_LOG_MIN_POINTS = 8         # 点数太少不判断（早期几个点不乱跳轴）
CURVE_MIN_TICK_GAP = 16          # asinh 轴上相邻刻度至少隔这么多像素（防 0/1/10 叠字）
# ★ rc49（fun："扫描时曲线图自动标出亮峰，规则尽量简单"）：
#   亮峰 = 局部最高 + 高度 ≥ 最高峰的 10% + 彼此至少隔 45 px，最多标 5 个。
#   "最高峰 / 基线中位数 < 2.5" 视为没有真峰（纯噪声 / 平连续谱）⇒ 一个都不标。
#   只标波长（nm）；全局最大峰仍单独标"nm / cps"，两者相距 <30 px 时只留最大峰。
CURVE_PEAK_FRAC = 0.10           # 亮峰高度阈值（相对最高峰）
CURVE_PEAK_MAX = 5               # 最多标几个
CURVE_PEAK_MIN_SEP_PX = 45       # 相邻亮峰的最小像素间距（防标签叠）
CURVE_PEAK_MIN_KNEE = 2.5        # 最高峰 / 基线中位数 ≥ 它才认为"有真峰"
CURVE_PEAK_EDGE_PX = 26          # 靠近左右边界时换锚点（防标签出框）
CURVE_PEAK_TOP_PAD = 12          # 靠近顶部时标签改放到点下方
CURVE_PEAK_MAX_GAP_PX = 30       # 与全局最大峰标签的最小间距（不重复标）


def _isolated_spikes(vals):
    """孤立尖峰的下标集合（只用于**显示收顶**，不改数据）。

    判据：v 远高于中位数，且 v 的 ±2 邻域里"高度 ≥ 50% v"的点 ≤ CURVE_SPIKE_SUPPORT。
    真实谱线（峰两侧还有 3~5 个点过半数）不会被选中；宇宙线通常只有 1~2 个点。
    """
    n = len(vals)
    if n < 12:
        return set()
    med = quantile(vals, 0.5)
    out = set()
    for i, v in enumerate(vals):
        if v <= CURVE_SPIKE_MED_KNEE * max(med, 1.0):
            continue
        lo, hi = max(0, i - 2), min(n, i + 3)
        support = sum(1 for j in range(lo, hi) if vals[j] >= 0.5 * v)
        if support <= CURVE_SPIKE_SUPPORT:
            out.add(i)
    return out


def quantile(vals, q):
    """线性插值分位数（q ∈ [0,1]）；vals 不必预排序，空表返回 0.0。"""
    vs = sorted(vals)
    if not vs:
        return 0.0
    if len(vs) == 1:
        return vs[0]
    i = min(max(q, 0.0), 1.0) * (len(vs) - 1)
    lo = int(math.floor(i))
    hi = min(lo + 1, len(vs) - 1)
    return vs[lo] + (vs[hi] - vs[lo]) * (i - lo)


def nice_step(span, target):
    """给坐标轴挑一个好看的刻度间隔（1/2/2.5/5 × 10^n）。"""
    if span <= 0:
        return 1.0
    raw = span / float(target)
    mag = 10.0 ** math.floor(math.log10(raw))
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if raw <= m * mag:
            return m * mag
    return 10.0 * mag


def nice_step_for_width(span, px, per_label=44):
    """按**画布实际像素宽**挑刻度间隔，避免刻度数字互相叠字。

    fun 反馈"波长刻度和标签文字重叠"。原来固定 `nice_step(span, 8)`（目标 8 个刻度），
    但画布只有 200 px 宽时，8 个标签必然挤在一起。
    现在按"每个标签至少占 per_label 像素"反推最大可放几个：
      max_labels = max(2, 可用宽 // 每标签宽)
      step = nice_step(span, max_labels)   —— 再向上取整到 1/2/2.5/5×10^n
    这样窄画布自动少画几个刻度，宽画布照旧密集。
    """
    if span <= 0 or px <= 0:
        return 1.0
    usable = max(60.0, float(px) - 24.0)      # 24 = 左右留白
    n = int(usable // float(per_label))
    n = max(2, min(12, n))                    # 至少 2 个，最多 12 个
    return nice_step(span, n)


def curve_geom(w, h, nm0, nm1, vmax, xlabel='波长 (nm)', vmin=0.0, vals=None):
    """纯几何：画布尺寸 + 数据范围 → "数据 → 像素"映射与刻度间隔。

    只看数值、不碰任何控件，所以能在无界面环境里被验证脚本直接调用。

    ★ 2026-10-24：`vals`（本帧全部 y 值）是**可选**的——给了才启用"收顶 + 贴底"两处
      纵轴自适应；不给时行为与旧版逐像素一致（分位数需要整列数据，只有调用方有）。
    """
    if nm1 <= nm0:
        nm1 = nm0 + 1.0
    pad_l, pad_r, pad_t, pad_b = CURVE_PAD
    x0, y0, x1, y1 = pad_l, pad_t, w - pad_r, h - pad_b
    vtop = max(vmax * 1.12, 1.0)
    # ★ 2026-10-13（fun："显示值留下负值，扣除基底可能有负"）：
    #   扣暗本底后的 cps 完全可能为负（本底是估计值，统计涨落会越过 0）。
    #   旧 sy() 把负值一律钳到底部轴线 ⇒ 负值贴边成一条线、看不出大小。
    #   现在下界 vbot 也随数据最小值下探（仅当真有负值时才低于 0）；
    #   vmin=0（默认）时 vbot=0、span=vtop，与旧行为逐像素一致。
    vbot = min(vmin * 1.12, 0.0)
    clipped = 0
    floored = False
    ylog = False
    log_scale = 1.0
    if vals:
        # ① 收顶：只排除"孤立单点/两点尖峰"，真实谱线的峰顶必须保留。
        _spikes = set()
        _step = None
        if len(vals) > 1 and nm1 > nm0:
            _step = (nm1 - nm0) / float(len(vals) - 1)
        _is_wl = ('nm' in (xlabel or '').lower()) or ('波长' in (xlabel or ''))
        if (not _is_wl) or (_step is not None
                            and _step <= CURVE_SPIKE_MAX_STEP_NM):
            _spikes = _isolated_spikes(vals)
        _fit = [v for i, v in enumerate(vals) if i not in _spikes]
        _vmax_fit = max(_fit) if _fit else vmax
        vtop = max(_vmax_fit * 1.12, 1.0)
        clipped = sum(1 for v in vals if v > vtop)
        # ② 动态范围大（强峰 / 基线 ≥ 50 倍）→ asinh 纵轴，强弱线同时看得见。
        #   基线取 |v| 的中位数：对"平基线 + 窄线"稳健，不被强峰拉走。
        _base = quantile([abs(v) for v in vals], 0.5)
        _ratio = vtop / max(_base, 1.0)
        if (len(vals) >= CURVE_LOG_MIN_POINTS
                and _ratio >= CURVE_LOG_RATIO):
            ylog = True
            log_scale = max(_base, 1.0)
            _vmin = min(vals)
            vbot = 0.0 if _vmin >= 0.0 else _vmin * 1.08   # 0 为底；负值留 8% 余量
            floored = False
        else:
            # ③ 贴底：线性轴下，数据整体远高于 0 时下界收到贴着数据
            qlo = min(vals)
            if vbot == 0.0 and qlo > CURVE_FLOOR_RATIO * vtop:
                prov = nice_step(max(vtop - qlo, 1.0), 5)
                vbot = max(0.0, math.floor(
                    (qlo - CURVE_FLOOR_PAD * (vtop - qlo)) / prov) * prov)
                floored = vbot > 0.0

    def sx(nm):
        return x0 + (nm - nm0) / (nm1 - nm0) * (x1 - x0)

    if ylog:
        _t_lo = math.asinh(vbot / log_scale)
        _t_hi = math.asinh(vtop / log_scale)
        if _t_hi <= _t_lo:
            _t_hi = _t_lo + 1.0

        def sy(v):
            _vv = max(min(v, vtop), vbot)
            return y1 - (math.asinh(_vv / log_scale) - _t_lo) / (
                _t_hi - _t_lo) * (y1 - y0)
        _ystep = None
    else:
        span = vtop - vbot
        if span <= 0:
            span = 1.0

        def sy(v):
            return y1 - (max(min(v, vtop), vbot) - vbot) / span * (y1 - y0)
        _ystep = nice_step(span, 5)

    return dict(w=w, h=h, x0=x0, y0=y0, x1=x1, y1=y1, nm0=nm0, nm1=nm1,
                vtop=vtop, vbot=vbot, sx=sx, sy=sy, xlabel=xlabel,
                xstep=nice_step_for_width(nm1 - nm0, x1 - x0),
                ystep=_ystep, ylog=ylog, log_scale=log_scale,
                clipped=clipped, floored=floored)


def x_ticks(L):
    """x 轴刻度值列表（从 nm0 向上取整到 xstep 的倍数，到 nm1 为止）。"""
    out = []
    nm = math.ceil(L['nm0'] / L['xstep']) * L['xstep']
    while nm <= L['nm1'] + 1e-9:
        out.append(nm)
        nm += L['xstep']
    return out


def tick_anchor(x, L):
    """刻度数字的锚点与微调偏移（★ 边缘刻度换个锚点，防被框边切掉）。

    贴着左框的刻度用 'w' 向左让、贴右框的用 'e' 向右让，否则半个字被框边切掉
    （fun 指出"有的文字被框遮住了部分"）。
    """
    if x - L['x0'] < CURVE_EDGE_GUARD:
        return 'w', 3
    if L['x1'] - x < CURVE_EDGE_GUARD:
        return 'e', -3
    return 'n', 0


def _log_ticks(vbot, vtop):
    """asinh 纵轴的刻度：真实 cps 的 1/2/5×10^n（含 0 与负侧）。

    刻度值不是等距的（这正是 asinh 压缩后的样子），但**数值仍是真实计数率**。
    按跨度自动选 1/2/5 或只取每十倍一个，避免 220 px 高的画布挤满数字。
    """
    out = []
    if vbot <= 0.0 <= vtop:
        out.append(0.0)
    if vtop > 0.0:
        _lo = max(vbot, 1e-12)
        _k0 = int(math.floor(math.log10(_lo))) if vbot > 0 else 0
        _k1 = int(math.floor(math.log10(vtop)))
        _nd = max(1, _k1 - _k0 + 1)
        _ms = ((1, 2, 5) if _nd <= 2 else ((1, 5) if _nd <= 5 else (1,)))
        for _k in range(_k0, _k1 + 1):
            for _m in _ms:
                _v = _m * 10.0 ** _k
                if (_v > 0.0 and vbot - 1e-9 <= _v <= vtop + 1e-9
                        and _v not in out):
                    out.append(_v)
    if vbot < 0.0:
        _ab = abs(vbot)
        _k1 = int(math.floor(math.log10(_ab))) if _ab > 0 else 0
        _ms = ((1, 2, 5) if _k1 <= 1 else ((1, 5) if _k1 <= 3 else (1,)))
        for _k in range(0, _k1 + 1):
            for _m in _ms:
                _v = -_m * 10.0 ** _k
                if (vbot - 1e-9 <= _v < 0.0 and _v not in out):
                    out.append(_v)
    return sorted(out)


def y_ticks(L):
    """y 轴刻度值。

    Canvas 与 SVG 导出共用这一份，保证屏幕与导出的刻度一致。
    · 下界为 0 或负：**0 基线（扣本底后的零点）一定是刻度点**，绘制时画成实线，
      并从 0 向两侧展开；vbot=0（无负值）时退化为 [0 … vtop]，与旧行为一致。
    · ★ 2026-10-24 下界被"贴底"收到 0 以上（`L['floored']`）：**不再画 0**
      （0 在窗口之外，画出来会压在底部轴线上、读起来像"起点是 0"），
      改从第一个不小于 vbot 的整数倍开始。
    · ★ rc48 自动 asinh（`L['ylog']`）：刻度取真实 cps 的 1/2/5×10^n，
      间距按压缩后的坐标画（不等距，这是对数轴的本意）。
    """
    if L.get('ylog'):
        # asinh 轴底部的 0/1/10 可能挤在几个像素内 ⇒ 按像素间距抽稀。
        out, _last = [], None
        for _v in _log_ticks(L['vbot'], L['vtop']):
            try:
                _y = L['sy'](_v)
            except Exception:                # noqa: BLE001
                _y = None
            # 顶部刻度让位给轴单位「cps」（它画在 y0 上方），否则两个标签会叠。
            if _y is not None and _y < L['y0'] + CURVE_LABEL_H + 6:
                continue
            if _last is None or _y is None or abs(_y - _last) >= CURVE_MIN_TICK_GAP:
                out.append(_v)
                _last = _y
        return out
    ys = L['ystep']
    out = []
    if L['vbot'] > 0.0:
        v = math.ceil(L['vbot'] / ys - 1e-9) * ys
        while v <= L['vtop'] + 1e-9:
            out.append(v)
            v += ys
        return out
    out = [0.0]
    v = ys
    while v <= L['vtop'] + 1e-9:
        out.append(v)
        v += ys
    v = -ys
    while v >= L['vbot'] - 1e-9:
        out.append(v)
        v -= ys
    return out


def flat_polyline(pts, L):
    """折线的扁平坐标 [x0,y0,x1,y1,…] —— 直接喂给 Canvas.create_line。"""
    flat = []
    for nm, v in pts:
        flat += [L['sx'](nm), L['sy'](v)]
    return flat


# ★ 2026-10-24（P2）：显示/导出最多画这么多点。监测跑一夜是 1 Hz × 几小时，
#   逐点整幅重画是 O(N²)；而画布宽度只有几百像素，超过这个数肉眼已分不出。
CURVE_MAX_DRAW_PTS = 4000


def decimate_minmax(pts, max_points=CURVE_MAX_DRAW_PTS):
    """按 x 分桶、每桶保留最小值与最大值 → 抽稀但**不丢峰**。

    只用于绘制（屏幕 Canvas 与 SVG 导出共用同一份），不改变原始数据；
    点数不超过 max_points 时原样返回。
    """
    n = len(pts)
    if n <= max_points or max_points < 4:
        return pts
    buckets = max(1, max_points // 2)
    size = (n + buckets - 1) // buckets
    out = [pts[0]]
    for i in range(0, n, size):
        chunk = pts[i:i + size]
        if not chunk:
            continue
        lo = min(chunk, key=lambda p: p[1])
        hi = max(chunk, key=lambda p: p[1])
        for p in ((lo, hi) if lo[0] <= hi[0] else (hi, lo)):
            if p is not out[-1]:
                out.append(p)
    if out[-1] is not pts[-1]:
        out.append(pts[-1])
    return out


def split_at(pts, breaks):
    """按索引把点列切成多段 —— `breaks` 是"新段第一个点"的下标。

    分段扫描的段间空隙**不得连线**：一条贯穿空隙的直线会让人以为那里测过。
    屏幕与 SVG 导出共用这一份切分（与 decimate_minmax 同层，纯函数）。
    """
    if not pts:
        return []
    if not breaks:
        return [pts]
    out, last = [], 0
    for b in sorted({int(x) for x in breaks}):
        if b <= last or b >= len(pts):
            continue
        out.append(pts[last:b])
        last = b
    if last < len(pts):
        out.append(pts[last:])
    return [p for p in out if p]


def marker_circles(pts, L, dense):
    """要画的数据点圆 [(x0,y0,x1,y1), …]（Canvas 用 create_oval 的包围盒）。

    dense=True（点太密）时只返回**当前测量点**（半径 3、深色实心圆），
    否则逐点返回半径 2 的小圆 —— 与 2026-10-13 的约定一致。
    """
    out = []
    if dense:
        nm, v = pts[-1]
        x, y = L['sx'](nm), L['sy'](v)
        out.append((x - 3, y - 3, x + 3, y + 3))
    else:
        for nm, v in pts:
            x, y = L['sx'](nm), L['sy'](v)
            out.append((x - 2, y - 2, x + 2, y + 2))
    return out


def peak_point(pts):
    """峰值点（(x, y) 像素坐标，供画峰值圈与标注）。"""
    pnm, pv = max(pts, key=lambda t: t[1])
    return pnm, pv


def segment_groups(pts, seg_ids):
    """按段号把点列分组 → [(seg_id, [pts...]), …]（保持原顺序）。

    分段扫描的判峰/统计必须**逐段**做：段内是等步长栅格，跨段既有空隙又有
    不同步长（0.1 / 1 nm），合在一起算步长或抛物线峰位都会错。
    """
    if not pts:
        return []
    if not seg_ids or len(seg_ids) != len(pts):
        return [(None, list(pts))]
    out = []
    sid = seg_ids[0]
    cur = [pts[0]]
    for p, s in zip(pts[1:], seg_ids[1:]):
        if s != sid:
            out.append((sid, cur))
            sid, cur = s, [p]
        else:
            cur.append(p)
    out.append((sid, cur))
    return out


def peak_table_segments(pts, seg_ids, **kw):
    """逐段亮峰表：[(seg_id, rank, x, v, ratio), …]。

    与 peak_table 同一套判据，只是先按段切开（每段独立算最高峰/间距）。
    """
    rows = []
    for sid, sub in segment_groups(pts, seg_ids):
        for rank, x, v, ratio in peak_table(sub, **kw):
            rows.append((sid, rank, x, v, ratio))
    return rows


def bright_peaks(pts, L, max_n=CURVE_PEAK_MAX, min_frac=CURVE_PEAK_FRAC,
                 min_sep_px=CURVE_PEAK_MIN_SEP_PX, breaks=None):
    """亮峰（供自动标注）：[(x, v), …]，按 x 递增。

    规则（保持简单，见文件头常量）：
      1) 局部最高：v ≥ 左邻 且 v > 右邻；
      2) v ≥ 最高峰 × min_frac（默认 10%）；
      3) 纯噪声/平连续谱不标：最高峰 < 2.5 × 基线中位数 ⇒ 返回空；
      4) 按高度从高到低挑，相邻已选峰在像素上至少隔 min_sep_px；
      5) 最多 max_n 个，最后按 x 排序（绘制顺序稳定）。
    """
    n = len(pts)
    if n < 3:
        return []
    vals = [v for _x, v in pts]
    vmax = max(vals)
    if vmax < CURVE_PEAK_MIN_KNEE * max(quantile(vals, 0.5), 1.0):
        return []
    thr = min_frac * vmax
    _brk = set(breaks or ())
    cand = []
    for i in range(1, n - 1):
        # ★ 2026-11-09：段边界不判峰 —— pts[i-1]/pts[i+1] 可能属于另一段，
        #   x 相距很远，"列表相邻"不等于"谱线相邻"。
        if i in _brk or (i + 1) in _brk:
            continue
        x, v = pts[i]
        if v < thr:
            continue
        if v >= pts[i - 1][1] and v > pts[i + 1][1]:
            cand.append((x, v))
    cand.sort(key=lambda t: -t[1])
    picked = []
    for x, v in cand:
        px = L['sx'](x)
        if any(abs(px - L['sx'](qx)) < min_sep_px for qx, _qv in picked):
            continue
        picked.append((x, v))
        if len(picked) >= max_n:
            break
    picked.sort(key=lambda t: t[0])
    return picked


def peak_table(pts, min_frac=CURVE_PEAK_FRAC, min_sep_frac=0.005,
               max_n=20, min_knee=CURVE_PEAK_MIN_KNEE):
    """亮峰表（比图上标签更全）：[(rank, x, v, ratio_pct), …]，按 x 递增。

    与图上标签的区别：
      · 图内最多标 5 个（按像素 45 px 防叠）；表格列全部（最多 20 个），
        间距按 **x 跨度的 0.5%** 算 —— 表格不该随窗口宽度变。
      · 同样要求：局部最高、v ≥ 最高峰 × min_frac、最高峰 ≥ knee × 基线中位数
        （否则视为纯噪声/平连续谱，返回空）。
      · 先按高度挑，rank=1 为最高峰；返回时按波长递增排列（便于对照谱图）。
    """
    n = len(pts)
    if n < 3:
        return []
    vals = [v for _x, v in pts]
    vmax = max(vals)
    if vmax < min_knee * max(quantile(vals, 0.5), 1.0):
        return []
    thr = min_frac * vmax
    _span = pts[-1][0] - pts[0][0]
    _sep = abs(_span) * min_sep_frac
    cand = []
    for i in range(1, n - 1):
        x, v = pts[i]
        if v < thr:
            continue
        if v >= pts[i - 1][1] and v > pts[i + 1][1]:
            cand.append((x, v))
    cand.sort(key=lambda t: -t[1])
    picked = []
    for x, v in cand:
        if any(abs(x - qx) < _sep for qx, _qv in picked):
            continue
        picked.append((x, v))
        if len(picked) >= max_n:
            break
    picked.sort(key=lambda t: -t[1])
    ranked = [(i + 1, x, v, (100.0 * v / vmax if vmax > 0 else 0.0))
              for i, (x, v) in enumerate(picked)]
    ranked.sort(key=lambda t: t[1])
    return ranked


def peak_labels(pts, L, max_pt=None, max_n=CURVE_PEAK_MAX,
                min_frac=CURVE_PEAK_FRAC, min_sep_px=CURVE_PEAK_MIN_SEP_PX):
    """亮峰标签布局：[(px, py, ty, text, anchor), …]。

    · px/py = 峰点像素；ty = 文字锚点的 y；anchor 供 Tk create_text 用
      （'s'/'sw'/'se' 在点上方，'n'/'nw'/'ne' 在点下方）。
    · max_pt（全局最大峰）：相距 < CURVE_PEAK_MAX_GAP_PX 的亮峰跳过 ——
      最大峰由画布另外标"nm / cps"，不重复。
    · 靠近左右边界换 'w'/'e' 锚点，靠近顶部改到点下方，避免出框/压线。
    """
    out = []
    _mx = L['sx'](max_pt[0]) if max_pt else None
    for x, v in bright_peaks(pts, L, max_n=max_n, min_frac=min_frac,
                             min_sep_px=min_sep_px,
                             breaks=L.get('breaks')):
        px, py = L['sx'](x), L['sy'](v)
        if _mx is not None and abs(px - _mx) < CURVE_PEAK_MAX_GAP_PX:
            continue
        anc = 's'
        if px - L['x0'] < CURVE_PEAK_EDGE_PX:
            anc = 'sw'
        elif L['x1'] - px < CURVE_PEAK_EDGE_PX:
            anc = 'se'
        ty = py - 6
        if ty < L['y0'] + CURVE_PEAK_TOP_PAD:
            ty = py + 6
            anc = {'s': 'n', 'sw': 'nw', 'se': 'ne'}[anc]
        out.append((px, py, ty, '%g' % round(x, 1), anc))
    return out


def nearest_point(pts, L, px, max_px=30.0):
    """鼠标像素横坐标 → 最近的数据点 ((nm, v) 或 None；超过 max_px 认为没悬停上)。"""
    best, bd = None, 1e9
    for nm, v in pts:
        d = abs(L['sx'](nm) - px)
        if d < bd:
            bd, best = d, (nm, v)
    if best is None or bd > max_px:
        return None
    return best


def polyline_points_svg(pts, L):
    """SVG `<polyline points="…">` 用的 "x,y x,y …" 字符串。"""
    return ' '.join('%.2f,%.2f' % (L['sx'](a), L['sy'](b)) for a, b in pts)


def clipped_points(pts, L):
    """纵轴收顶后被挡在窗口外的点 → [(像素 x, 原始值), …]（供画"到顶"三角）。

    只影响显示：`pts` 与落盘 CSV 里的数值一个都不改。
    """
    if not L.get('clipped'):
        return []
    return [(L['sx'](nm), v) for nm, v in pts if v > L['vtop']]


def y_window_note(L):
    """信息行 / 导出图右上角那句纵轴口径说明；没有特殊情况时返回空串。"""
    # ★ rc50：asinh 不再放信息行（那里要放「亮峰表…」按钮），改标在纵轴单位上
    #   「cps（asinh）」。信息行只留"起点非 0 / n 点收顶"两种短提示。
    bits = []
    if L.get('floored'):
        bits.append('起点 %g' % L['vbot'])
    if L.get('clipped'):
        bits.append('%d 点收顶' % L['clipped'])
    return ('　｜　' + '　'.join(bits)) if bits else ''


def info_line(pts, xfmt, note=''):
    """曲线下方那行文字：最近点 / 峰值 / 已画点数（+ 纵轴口径说明）。"""
    if not pts:
        return ''
    nm, v = pts[-1]
    pnm, pv = max(pts, key=lambda t: t[1])
    # ★ rc50：压短（同一行还要放「亮峰表…」按钮）。首个 cps 已给单位，
    #   峰值后面的数字同口径省略单位，避免底部信息行被按钮挤掉。
    return (u'最近 %s = %.0f cps　｜　峰值 %s @ %.0f　｜　已画 %d 点%s'
            % (xfmt % nm, v, xfmt % pnm, pv, len(pts), note))
