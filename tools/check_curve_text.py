# -*- coding: utf-8 -*-
"""曲线刻度/文字几何验证 —— **直接引用 sp_gui 里的真实几何实现**。

问题（fun 2026-10-07 反馈）：
  ① 波长刻度数字与轴标题「波长 nm」重叠
  ② 边缘刻度被画布框切掉一部分
  ③ 窄画布上刻度挤成一团
根因：刻度间隔按固定"目标 8 个"算，与画布实际宽度无关；轴标题与刻度同行同高。

★ 2026-10-08 重要修正（fun 的 P1 清单第 11 条）
---------------------------------------------
原来这个脚本**把 sp_gui 的布局公式另抄了一遍**再验证。后果是致命的：
sp_gui 里的公式改了、抄的这份没跟着改，脚本照样打印"全部通过" ——
**这条回归是假的**，它只证明"抄本自己和自己一致"。

现在改成：
  · 几何常量与曲线几何函数直接 `import sp_gui`（`CURVE_*` / `curve_geom`）；
  · 刻度间隔用真实的 `_nice_step` / `_nice_step_for_width`；
  · 只在本地保留"字符宽度估算"这一层（`CURVE_CHAR_W × 字数`）——
    它是**对 Tk 字体度量的近似**，属于测试自己的模型，不该由产品代码提供。
  · 另加两条元断言：几何常量必须还存在于 sp_gui（防改名后静默失效）、
    App 的绘制代码必须引用这些常量而不是写死数字（防抽出来的常量被架空）。

运行：必须用带 tkinter 的 64 位 Python（sp_gui 顶部 import tkinter）。
      C:\\Users\\15418\\AppData\\Local\\Programs\\Python\\Python313\\python.exe tools\\check_curve_text.py
退出码 0 = 通过。
"""
import math
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

# ★ 2026-10-20（审查第 16 条第二步）：曲线几何搬到 sp_curve.py（纯数值、不依赖
#   tkinter）。这里改成**直接 import sp_curve** —— 几何验证不再需要带 tkinter 的
#   64 位 Python，32 位也能跑。sp_gui 仍然导入（下面的元断言要读它的源码），
#   但它只是"转发层"，真正的实现在 sp_curve。
import sp_curve

try:
    import sp_gui
except ImportError as e:
    raise SystemExit('[SKIP/FAIL] 无法导入 sp_gui（需要带 tkinter 的 64 位 Python）：%s' % e)

# ---- 真实几何：常量与纯函数都来自 sp_curve（唯一来源）----
CURVE_PAD = sp_curve.CURVE_PAD
EDGE_GUARD = sp_curve.CURVE_EDGE_GUARD
TICK_DY = sp_curve.CURVE_TICK_DY
TITLE_DY = sp_curve.CURVE_TITLE_DY
YLABEL_DX = sp_curve.CURVE_YLABEL_DX
TICK_H = sp_curve.CURVE_LABEL_H
CHAR_W = sp_curve.CURVE_CHAR_W        # 唯一属于"测试自己的近似"

# ---- 测试用的数据范围（与 sp_gui 里扫描曲线的默认量程一致）----
NM0, NM1, VMAX = 400.0, 700.0, 12000.0


def layout(w, h):
    """真实几何：sp_curve.curve_geom（不是抄本）。"""
    return sp_curve.curve_geom(w, h, NM0, NM1, VMAX, '波长 nm')


def texts_of(L):
    """把"这一帧会画出的所有文字"列成 (名字, 包围盒)。

    ★ 缩放/位置全部取自真实几何 L；这里只负责按 Tk 的 anchor 语义
      把文字换算成包围盒（这一步必须有人做，属于测试的度量模型）。
    """
    out = []
    step = L['xstep']
    nm = step * (int(NM0 / step) + (1 if abs(NM0 % step) > 1e-9 else 0))
    while nm <= NM1 + 1e-9:
        x = L['sx'](nm)
        if x - L['x0'] < EDGE_GUARD:
            anc, dx = 'w', 3
        elif L['x1'] - x < EDGE_GUARD:
            anc, dx = 'e', -3
        else:
            anc, dx = 'n', 0
        half = len('%g' % round(nm, 6)) * CHAR_W
        y0 = L['y1'] + TICK_DY
        if anc == 'n':
            bb = (x - half, y0, x + half, y0 + TICK_H)
        elif anc == 'w':
            bb = (x + dx, y0, x + dx + 2 * half, y0 + TICK_H)
        else:
            bb = (x + dx - 2 * half, y0, x + dx, y0 + TICK_H)
        out.append(('x:%g' % nm, bb))
        nm += step
    # ★ 2026-10-24：y 刻度直接取 sp_curve.y_ticks(L)（原来这里另抄了一遍
    #   "从 0 按 ystep 往上走"的循环 —— 正是本文件开头批评的那种假回归）。
    #   纵轴被"贴底"收到 0 以上时，刻度里不再有 0，抄本会算错。
    for v in sp_curve.y_ticks(L):
        half = len('%g' % round(v, 6)) * CHAR_W
        y = L['sy'](v)
        out.append(('y:%g' % v,
                    (L['x0'] - YLABEL_DX - 2 * half, y - 5, L['x0'] - YLABEL_DX, y + 5)))
    ax = (L['x0'] + L['x1']) / 2
    out.append(('轴标题', (ax - len(L['xlabel']) * CHAR_W, L['y1'] + TITLE_DY,
                          ax + len(L['xlabel']) * CHAR_W, L['y1'] + TITLE_DY + TICK_H)))
    return out


def check(w, h):
    L = layout(w, h)
    texts = texts_of(L)
    ov = []
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            a, b = texts[i][1], texts[j][1]
            if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                ov.append((texts[i][0], texts[j][0]))
    out = [t for t in texts
           if t[1][0] < 0 or t[1][2] > w or t[1][1] < 0 or t[1][3] > h]
    ty = [t[1][1] for t in texts if t[0].startswith('x:')]
    ay = [t[1][1] for t in texts if t[0] == '轴标题']
    sep = bool(ay) and bool(ty) and min(ay) > max(ty)
    xs = sorted(t[1] for t in texts if t[0].startswith('x:'))
    gaps = [xs[i + 1][0] - xs[i][2] for i in range(len(xs) - 1)]
    min_gap = min(gaps) if gaps else 999
    return L, texts, ov, out, sep, min_gap


FAILS = []


def ck(cond, name, detail=''):
    if not cond:
        FAILS.append(name)
    print('  %s %s%s' % ('OK  ' if cond else 'FAIL', name,
                         ('（%s）' % detail) if detail else ''))


print('== 曲线文字几何验证（几何取自 sp_curve 真实实现）==')

# ---- 元断言：产品代码里必须还留着这些常量/函数，且绘制代码引用它们 ----
_src = open(os.path.join(BASE, 'sp_gui.py'), encoding='utf-8').read()
_cur = open(os.path.join(BASE, 'sp_curve.py'), encoding='utf-8').read()
for _n in ('CURVE_PAD', 'CURVE_EDGE_GUARD', 'CURVE_TICK_DY', 'CURVE_TITLE_DY',
           'CURVE_YLABEL_DX', 'CURVE_LABEL_H', 'CURVE_CHAR_W', 'curve_geom'):
    ck(hasattr(sp_curve, _n), 'sp_curve 仍导出 %s（唯一来源，否则本验证会静默失效）' % _n)
    ck(hasattr(sp_gui, _n), 'sp_gui 仍转发 %s（GUI 侧代码与旧引用不破）' % _n)
ck('curve_geom' in _src and '_curve_layout' in _src
   and 'sp_curve.curve_geom(w, h, nm0, nm1, vmax' in _src.replace('\n', ' ').replace('  ', ' '),
   'App._curve_layout 调用 sp_curve.curve_geom（没有另起一份公式）')
ck("L['y1'] + CURVE_TICK_DY" in _src and "L['y1'] + CURVE_TITLE_DY" in _src
   and "L['x0'] - CURVE_YLABEL_DX" in _src,
   '绘制代码引用常量而不是写死 6 / 22 / -6（常量没被架空）')
# 屏幕与导出必须共用同一份刻度/折线计算（2026-10-20 抽出 sp_curve 的全部理由）
ck('sp_curve.x_ticks(L)' in _src and 'sp_curve.y_ticks(L)' in _src
   and _src.count('sp_curve.x_ticks(L)') >= 2,
   'Canvas 与 SVG 导出都从 sp_curve 取刻度（不再各算一份）')
ck('math.ceil(L[' not in _src, 'GUI 里不再有自算的刻度起点（已收口到 sp_curve.x_ticks）')
ck('from sp_curve import' in _src, 'sp_gui 从 sp_curve 导入几何（转发层）')

print()
for w, h in ((200, 100), (320, 182), (500, 200), (760, 300)):
    L, texts, ov, out, sep, mg = check(w, h)
    print('画布 %3dx%-4d xstep=%-6g 文字 %d 条' % (w, h, L['xstep'], len(texts)))
    ck(not ov, '%dx%d 无文字重叠' % (w, h),
       '' if not ov else '%d 处：%s' % (len(ov), ov[:3]))
    ck(not out, '%dx%d 文字不被框遮住' % (w, h),
       '' if not out else '%d 个：%s' % (len(out), [t[0] for t in out[:3]]))
    ck(sep, '%dx%d 刻度与轴标题不同行' % (w, h))
    ck(mg >= 0, '%dx%d 相邻刻度间距非负' % (w, h), 'min_gap=%.0fpx' % mg)

print()
print('== 窄画布的刻度数量应自动变少 ==')
narrow = len([1 for t in texts_of(layout(200, 100)) if t[0].startswith('x:')])
wide = len([1 for t in texts_of(layout(760, 300)) if t[0].startswith('x:')])
print('200px → %d 个刻度；760px → %d 个' % (narrow, wide))
ck(narrow < wide, '窄画布刻度更少', '%d < %d' % (narrow, wide))
# 直接对真实函数下断言，而不是通过渲染结果间接推断
ck(sp_curve.nice_step_for_width(300.0, 200 - CURVE_PAD[0] - CURVE_PAD[1])
   > sp_curve.nice_step_for_width(300.0, 760 - CURVE_PAD[0] - CURVE_PAD[1]),
   'nice_step_for_width 本身随像素宽单调变化（真实函数）')

print()
print('== 负值场景（fun 2026-10-13：扣暗本底后 cps 可能为负，负值必须可见）==')
_g = sp_curve.curve_geom(500, 200, 400.0, 700.0, 5000.0, '波长 nm', -3000.0)
ck(_g['vbot'] < 0, '有负值时 vbot<0（Y 轴下探容纳负值）', 'vbot=%g' % _g['vbot'])
ck(_g['sy'](-2000.0) < _g['y1'] - 1e-6, '负值点画在底部轴线之上（不再被钳成一条线）',
   'sy(-2000)=%.1f y1=%.1f' % (_g['sy'](-2000.0), _g['y1']))
_yticks = sp_curve.y_ticks(_g)
ck(0.0 in _yticks and any(t < 0 for t in _yticks),
   'y 刻度以 0 为锚、含负值', str(sorted(_yticks)))
ck(all(_g['vbot'] - 1e-6 <= t <= _g['vtop'] + 1e-6 for t in _yticks),
   'y 刻度不越出 [vbot, vtop]')

print()
print('== 纵轴自适应（fun 2026-10-24："曲线要尽量展示好图谱形状"）==')


def _mk(high, nhigh, base=300.0, nbase=300):
    """造一帧谱：nbase 个本底点 + nhigh 个高值点，返回 (pts, 值列表, vmax)。"""
    pts = [(400.0 + i, base) for i in range(nbase)]
    pts += [(400.0 + nbase + i, high) for i in range(nhigh)]
    vs = [v for _x, v in pts]
    return pts, vs, max(vs)


_H = 50000.0
# ① 密集扫描里的一个孤立尖峰（宇宙射线 / 首点杂散光）不该把整谱压平。
#   步长 0.1 nm（400→430 共 301 点）—— 粗步长下真实窄线也可能只占 1 点，
#   按设计**不做收顶**（见 ⑥），所以这里必须用密集扫描来验证尖峰判据。
_pts_spike = [(400.0 + i * 0.1, 300.0) for i in range(300)]
_pts_spike.append((430.0, _H))
_vs_spike = [v for _x, v in _pts_spike]
_g2 = sp_curve.curve_geom(500, 286, 400.0, 430.0, _H, '波长 nm', 0.0,
                          vals=_vs_spike)
ck(_g2['vtop'] < 2000.0, '0.1 nm 扫描里的 1 个尖峰 → 纵轴收顶，不被 5 万拉爆',
   'vtop=%g' % _g2['vtop'])
ck(_g2['clipped'] == 1, '只有真正出界的 1 个点被标削顶', 'clipped=%d' % _g2['clipped'])
_旧 = sp_curve.curve_geom(500, 286, 400.0, 430.0, _H, '波长 nm', 0.0)
_占新 = (_g2['y1'] - _g2['sy'](300.0)) / (_g2['y1'] - _g2['y0'])
_占旧 = (_旧['y1'] - _旧['sy'](300.0)) / (_旧['y1'] - _旧['y0'])
ck(_占新 > 0.15, '收顶后本底离开底部（谱形看得见）', '占高 %.1f%%' % (_占新 * 100))
ck(_占旧 < 0.05, '对照：不给 vals 时本底仍贴底（旧行为逐像素保留）',
   '占高 %.1f%%' % (_占旧 * 100))
# ② 连续的高值点群不能被当成尖峰削掉
_pts2, _vs2, _vmax2 = _mk(5000.0, 15)
_g3 = sp_curve.curve_geom(500, 286, 400.0, 700.0, _vmax2, '波长 nm', 0.0, vals=_vs2)
ck(_g3['clipped'] == 0 and abs(_g3['vtop'] - _vmax2 * 1.12) < 1e-6,
   '15 个连续高值点算真实谱线，不触发收顶',
   'clipped=%d vtop=%g' % (_g3['clipped'], _g3['vtop']))
# ③ 连续谱 + 弱线：下界不该锚在 0；400 cps 的起伏要占足够高度
_pts3, _vs3, _vmax3 = _mk(4200.0, 6, base=3800.0)
_g4 = sp_curve.curve_geom(500, 286, 400.0, 700.0, _vmax3, '波长 nm', 0.0, vals=_vs3)
ck(_g4['floored'] and _g4['vbot'] > 3000.0,
   '本底 3800 时纵轴下界贴到数据附近（起点非 0）', 'vbot=%g' % _g4['vbot'])
_占4 = (_g4['sy'](3800.0) - _g4['sy'](4200.0)) / (_g4['y1'] - _g4['y0'])
ck(_占4 > 0.25, '400 cps 的起伏在画布上占到 25% 以上高度', '占高 %.1f%%' % (_占4 * 100))
ck(_g4['sy'](4200.0) < _g4['sy'](3800.0), '峰比本底高（映射方向没反）')
_yt4 = sp_curve.y_ticks(_g4)
ck(0.0 not in _yt4 and all(_g4['vbot'] - 1e-6 <= t <= _g4['vtop'] + 1e-6 for t in _yt4),
   '贴底时刻度里不再有 0、且全部落在窗口内', str(sorted(_yt4)))
# ④ 有负值时仍走老路（0 基线保留，不能被"贴底"顶掉）
ck(sp_curve.curve_geom(500, 286, 400.0, 700.0, 5000.0, '波长 nm', -3000.0,
                       vals=[-3000.0] * 50 + [5000.0] * 50)['vbot'] < 0,
   '有负值时下界仍在 0 之下（0 基线是刻度点）')
# ⑤ 信息行与导出共用那句口径说明
ck(sp_curve.y_window_note(_g4) != '' and '起点' in sp_curve.y_window_note(_g4),
   '贴底时给出"纵轴起点"提示', sp_curve.y_window_note(_g4))
ck(sp_curve.y_window_note(_旧) == '', '没触发任何自适应时不加噪声')
ck(len(sp_curve.clipped_points(_pts_spike, _g2)) == 1 and
   sp_curve.clipped_points(_pts2, _g3) == [],
   'clipped_points 与 clipped 计数一致（屏幕与 SVG 都靠它画三角）')

# ⑥ 粗步长（1 nm）下真实窄线可能只占 1 点 ⇒ 不判尖峰、不削峰
_pts_coarse, _vs_coarse, _vmax_coarse = _mk(5000.0, 1)
_g6 = sp_curve.curve_geom(500, 286, 400.0, 700.0, _vmax_coarse, '波长 nm', 0.0,
                          vals=_vs_coarse)
ck(_g6['clipped'] == 0 and abs(_g6['vtop'] - _vmax_coarse * 1.12) < 1e-6,
   '1 nm 步长下单个高值点按真实谱线处理，不削峰',
   'clipped=%d vtop=%g' % (_g6['clipped'], _g6['vtop']))

# ⑦ 宽动态范围（真实谱 9e4 / 基线 68）→ 自动 asinh，弱线可见
_vs5 = []
for _i in range(4001):
    _x = 200.0 + _i * 0.1
    _y = 68.0
    for _c, _h, _f in ((253.65, 39000, 0.35), (365.02, 5000, 0.35),
                       (435.83, 137, 0.35), (546.07, 2000, 0.35)):
        _y += _h * math.exp(-4 * math.log(2) * ((_x - _c) / _f) ** 2)
    _vs5.append(_y)
_g5 = sp_curve.curve_geom(500, 286, 200.0, 600.0, max(_vs5), '波长 nm',
                          min(_vs5), vals=_vs5)
ck(_g5['ylog'] and _g5['clipped'] == 0,
   '宽动态范围 → asinh，且真实强峰不被削',
   'ylog=%s clipped=%d' % (_g5['ylog'], _g5['clipped']))
_弱高 = (_g5['sy'](68.0) - _g5['sy'](205.0)) / (_g5['y1'] - _g5['y0'])
ck(_弱高 > 0.02, '137 cps 的弱线在图上占 2% 以上高度（线性轴不足 0.1%）',
   '占高 %.1f%%' % (_弱高 * 100))
_yt5 = sp_curve.y_ticks(_g5)
_px5 = [_g5['sy'](v) for v in _yt5]
ck(0.0 in _yt5 and all(abs(a - b) >= sp_curve.CURVE_MIN_TICK_GAP - 0.5
                       for a, b in zip(_px5, _px5[1:])),
   'asinh 刻度含 0 且像素间距 ≥ %d px（不叠字）' % sp_curve.CURVE_MIN_TICK_GAP,
   'ticks=%s' % _yt5)
ck('cps·asinh' in _src,
   'asinh 标在纵轴单位上（不占底部信息行）')

ck(_src.count('sp_curve.clipped_points(') >= 2 and 'sp_curve.y_window_note(L)' in _src,
   'Canvas 与 SVG 导出都引用同一份削顶/口径实现（不各写一份）')
ck('vals=_vals' in _src, 'App._curve_layout 把本帧 y 值传给 curve_geom（否则新逻辑永不生效）')

print()
print('== 自动标亮峰（rc49：局部最高 + ≥10% 最高峰 + 45 px 间距 + 最多 5 个）==')


def _mk_peaks(peaks, base=10.0, step=0.1, n=1000, x0=400.0):
    """400+0.1*i 的谱：base + 若干高斯峰 (中心, 高, FWHM)。"""
    out = []
    for i in range(n):
        x = x0 + i * step
        y = base
        for c, h, f in peaks:
            y += h * math.exp(-4 * math.log(2) * ((x - c) / f) ** 2)
        out.append((x, y))
    return out

_pts7 = _mk_peaks(((410.0, 100.0, 0.35), (440.0, 70.0, 0.35),
                   (470.0, 40.0, 0.35), (495.0, 12.0, 0.35)))
_g7 = sp_curve.curve_geom(600, 220, 400.0, 500.0,
                          max(v for _x, v in _pts7), '波长 (nm)',
                          min(v for _x, v in _pts7), vals=[v for _x, v in _pts7])
_bp7 = sp_curve.bright_peaks(_pts7, _g7)
ck(len(_bp7) == 4, '4 个亮峰全标（12% 的那个也在阈值内）',
   str([(round(x, 1), round(v)) for x, v in _bp7]))
ck([round(x, 1) for x, _v in _bp7] == [410.0, 440.0, 470.0, 495.0],
   '亮峰按波长递增（绘制顺序稳定）',
   str([round(x, 1) for x, _v in _bp7]))

_mx7 = sp_curve.peak_point(_pts7)
_lab7 = sp_curve.peak_labels(_pts7, _g7, max_pt=_mx7)
ck(len(_lab7) == 3 and all(abs(px - _g7['sx'](_mx7[0])) >= 30 for px, *_ in _lab7),
   '最大峰不重复标（其余 3 个亮峰带标签）', str([t[3] for t in _lab7]))
ck(all(isinstance(t[3], str) and t[3] for t in _lab7),
   '标签文字非空（%s）' % [t[3] for t in _lab7])

# 纯噪声：最高峰 / 中位数 < 2.5 ⇒ 一个都不标
_rnd = [(400.0 + i * 0.1, 100.0 + (i % 7) * 1.0) for i in range(1000)]
_g8 = sp_curve.curve_geom(600, 220, 400.0, 500.0, 107.0, '波长 (nm)', 99.0,
                          vals=[v for _x, v in _rnd])
ck(sp_curve.bright_peaks(_rnd, _g8) == [],
   '纯噪声/平场不标亮峰（规则里的 2.5 倍门槛）')

# 两个只隔 2 nm 的峰：像素间距不足 45 px ⇒ 只留高的那个
_pts9 = _mk_peaks(((410.0, 100.0, 0.35), (412.0, 80.0, 0.35)))
_g9 = sp_curve.curve_geom(600, 220, 400.0, 500.0, 110.0, '波长 (nm)', 9.0,
                          vals=[v for _x, v in _pts9])
ck(len(sp_curve.bright_peaks(_pts9, _g9)) == 1,
   '相距 2 nm 的两个峰只标高的一个（45 px 间距规则）',
   str([(round(x, 1), round(v)) for x, v in sp_curve.bright_peaks(_pts9, _g9)]))

# 靠近左边界：标签换 'w' 锚点，不出框
_pts10 = _mk_peaks(((401.0, 50.0, 0.35), (450.0, 100.0, 0.35)))
_g10 = sp_curve.curve_geom(600, 220, 400.0, 500.0, 110.0, '波长 (nm)', 9.0,
                           vals=[v for _x, v in _pts10])
_lab10 = sp_curve.peak_labels(_pts10, _g10, max_pt=sp_curve.peak_point(_pts10))
ck(all(t[4] in ('s', 'sw', 'se', 'n', 'nw', 'ne') for t in _lab10)
   and any(t[4] in ('sw', 'nw') for t in _lab10),
   '靠近左边界的亮峰换 "w" 锚点（标签不出框）', str([t[4] for t in _lab10]))

ck(_src.count('sp_curve.peak_labels(') >= 2,
   '屏幕与 SVG 导出都引用同一份亮峰规则（不各写一套）')

print()
print('== 亮峰表（rc50：表格比图内标签更全，间距按 x 跨度 0.5%）==')
_tab7 = sp_curve.peak_table(_pts7)
ck(len(_tab7) == 4 and [round(r[1], 1) for r in _tab7] == [410.0, 440.0, 470.0, 495.0],
   '表格 4 行、按波长递增', str([(r[0], round(r[1], 1)) for r in _tab7]))
ck([r[0] for r in _tab7] == [1, 2, 3, 4],
   'rank 按高度给（最高=1），行序仍按波长', str([r[0] for r in _tab7]))
ck(abs(_tab7[0][3] - 100.0) < 1e-6 and abs(_tab7[-1][3] - 20.0) < 0.2,
   '占最高峰百分比正确（100%% / 20%%）',
   str([round(r[3], 1) for r in _tab7]))
ck(sp_curve.peak_table(_rnd) == [], '纯噪声/平场表格为空')
# 表格与图内标签的差别：2 nm 近峰表格保留两个（间距 0.5% 跨度），图内只标一个
_tab9 = sp_curve.peak_table(_pts9)
ck(len(_tab9) == 2 and len(sp_curve.bright_peaks(_pts9, _g9)) == 1,
   '2 nm 近峰：表格保留两个、图内标签只留高的一个',
   'table=%d labels=%d' % (len(_tab9),
                           len(sp_curve.bright_peaks(_pts9, _g9))))
# 最多 20 行
_many = _mk_peaks(tuple((402.0 + i * 1.0, 100.0 - i * 2.0, 0.35)
                        for i in range(25)))
ck(len(sp_curve.peak_table(_many)) == 20,
   '最多 20 行（25 个候选也不超过）',
   str(len(sp_curve.peak_table(_many))))

print()
if FAILS:
    print('FAIL %d 项：%s' % (len(FAILS), ' / '.join(FAILS)))
    raise SystemExit(1)
print('全部通过')
