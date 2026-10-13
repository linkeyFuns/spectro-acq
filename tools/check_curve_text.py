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
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

try:
    import sp_gui
except ImportError as e:
    raise SystemExit('[SKIP/FAIL] 无法导入 sp_gui（需要带 tkinter 的 64 位 Python）：%s' % e)

# ---- 真实几何：常量与纯函数都来自 sp_gui ----
CURVE_PAD = sp_gui.CURVE_PAD
EDGE_GUARD = sp_gui.CURVE_EDGE_GUARD
TICK_DY = sp_gui.CURVE_TICK_DY
TITLE_DY = sp_gui.CURVE_TITLE_DY
YLABEL_DX = sp_gui.CURVE_YLABEL_DX
TICK_H = sp_gui.CURVE_LABEL_H
CHAR_W = sp_gui.CURVE_CHAR_W          # 唯一属于"测试自己的近似"

# ---- 测试用的数据范围（与 sp_gui 里扫描曲线的默认量程一致）----
NM0, NM1, VMAX = 400.0, 700.0, 12000.0


def layout(w, h):
    """真实几何：sp_gui.curve_geom（不是抄本）。"""
    return sp_gui.curve_geom(w, h, NM0, NM1, VMAX, '波长 nm')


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
    v = 0.0
    while v <= L['vtop'] + 1e-9:
        y = L['sy'](v)
        half = len('%g' % round(v, 6)) * CHAR_W
        out.append(('y:%g' % v,
                    (L['x0'] - YLABEL_DX - 2 * half, y - 5, L['x0'] - YLABEL_DX, y + 5)))
        v += L['ystep']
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


print('== 曲线文字几何验证（几何取自 sp_gui 真实实现）==')

# ---- 元断言：产品代码里必须还留着这些常量/函数，且绘制代码引用它们 ----
_src = open(os.path.join(BASE, 'sp_gui.py'), encoding='utf-8').read()
for _n in ('CURVE_PAD', 'CURVE_EDGE_GUARD', 'CURVE_TICK_DY', 'CURVE_TITLE_DY',
           'CURVE_YLABEL_DX', 'CURVE_LABEL_H', 'CURVE_CHAR_W', 'curve_geom'):
    ck(hasattr(sp_gui, _n), 'sp_gui 仍导出 %s（否则本验证会静默失效）' % _n)
ck('curve_geom' in _src and '_curve_layout' in _src
   and 'curve_geom(w, h, nm0, nm1, vmax' in _src.replace('\n', ' ').replace('  ', ' '),
   'App._curve_layout 确实调用模块级 curve_geom（没有另起一份公式）')
ck("L['y1'] + CURVE_TICK_DY" in _src and "L['y1'] + CURVE_TITLE_DY" in _src
   and "L['x0'] - CURVE_YLABEL_DX" in _src,
   '绘制代码引用常量而不是写死 6 / 22 / -6（常量没被架空）')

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
ck(sp_gui._nice_step_for_width(300.0, 200 - CURVE_PAD[0] - CURVE_PAD[1])
   > sp_gui._nice_step_for_width(300.0, 760 - CURVE_PAD[0] - CURVE_PAD[1]),
   '_nice_step_for_width 本身随像素宽单调变化（真实函数）')

print()
print('== 负值场景（fun 2026-10-13：扣暗本底后 cps 可能为负，负值必须可见）==')
_g = sp_gui.curve_geom(500, 200, 400.0, 700.0, 5000.0, '波长 nm', -3000.0)
ck(_g['vbot'] < 0, '有负值时 vbot<0（Y 轴下探容纳负值）', 'vbot=%g' % _g['vbot'])
ck(_g['sy'](-2000.0) < _g['y1'] - 1e-6, '负值点画在底部轴线之上（不再被钳成一条线）',
   'sy(-2000)=%.1f y1=%.1f' % (_g['sy'](-2000.0), _g['y1']))
_yticks = sp_gui.App._curve_yticks(_g)
ck(0.0 in _yticks and any(t < 0 for t in _yticks),
   'y 刻度以 0 为锚、含负值', str(sorted(_yticks)))
ck(all(_g['vbot'] - 1e-6 <= t <= _g['vtop'] + 1e-6 for t in _yticks),
   'y 刻度不越出 [vbot, vtop]')

print()
if FAILS:
    print('FAIL %d 项：%s' % (len(FAILS), ' / '.join(FAILS)))
    raise SystemExit(1)
print('全部通过')
