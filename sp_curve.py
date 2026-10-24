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


def curve_geom(w, h, nm0, nm1, vmax, xlabel='波长 (nm)', vmin=0.0):
    """纯几何：画布尺寸 + 数据范围 → "数据 → 像素"映射与刻度间隔。

    只看数值、不碰任何控件，所以能在无界面环境里被验证脚本直接调用。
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
    span = vtop - vbot
    if span <= 0:
        span = 1.0

    def sx(nm):
        return x0 + (nm - nm0) / (nm1 - nm0) * (x1 - x0)

    def sy(v):
        return y1 - (max(min(v, vtop), vbot) - vbot) / span * (y1 - y0)

    return dict(w=w, h=h, x0=x0, y0=y0, x1=x1, y1=y1, nm0=nm0, nm1=nm1,
                vtop=vtop, vbot=vbot, sx=sx, sy=sy, xlabel=xlabel,
                xstep=nice_step_for_width(nm1 - nm0, x1 - x0),
                ystep=nice_step(span, 5))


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


def y_ticks(L):
    """y 轴刻度值：以 0 为锚向两侧展开（vbot 可能为负）。

    Canvas 与 SVG 导出共用这一份，保证屏幕与导出的刻度一致；
    0 基线（扣本底后的零点）一定是刻度点，绘制时画成实线。
    vbot=0（无负值）时退化为 [0 … vtop]，与旧行为一致。
    """
    ys = L['ystep']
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


def info_line(pts, xfmt):
    """曲线下方那行文字：最近点 / 峰值 / 已画点数。"""
    if not pts:
        return ''
    nm, v = pts[-1]
    pnm, pv = max(pts, key=lambda t: t[1])
    return (u'最近点 %s = %.0f cps　｜　峰值 %s @ %.0f cps　｜　已画 %d 点'
            % (xfmt % nm, v, xfmt % pnm, pv, len(pts)))
