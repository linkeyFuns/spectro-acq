"""曲线刻度/文字几何验证（纯计算，不建界面 —— 快且可当回归测试跑）。

问题（fun 2026-10-07 反馈）：
  ① 波长刻度数字与轴标题「波长 nm」重叠
  ② 边缘刻度被画布框切掉一部分
  ③ 窄画布上刻度挤成一团
根因：刻度间隔按固定"目标 8 个"算，与画布实际宽度无关；轴标题与刻度同行同高。

本脚本复刻 sp_gui 的布局公式，在多种画布尺寸下断言：
  ① 任意两段文字包围盒不相交
  ② 所有文字都在画布内（不被框遮住）
  ③ 刻度行与轴标题行不同
  ④ 相邻刻度的像素间距 ≥ 每标签所需宽度
"""
import math

TICK_H = 10      # 8px 字高 + 余量
CHAR_W = 4.5     # 保守字宽（8px 字号）
PAD_L, PAD_R, PAD_T, PAD_B = 68, 16, 14, 40
EDGE_GUARD = 14  # 距左右边界小于它就改锚点


def nice_step(span, target):
    if span <= 0:
        return 1.0
    raw = span / float(target)
    mag = 10.0 ** math.floor(math.log10(raw))
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if raw <= m * mag:
            return m * mag
    return 10.0 * mag


def nice_step_for_width(span, px, per_label=44):
    """★ 2026-10-07：按画布实际像素宽挑刻度间隔，避免标签叠字。"""
    if span <= 0 or px <= 0:
        return 1.0
    usable = max(60.0, float(px) - 24.0)
    n = max(2, min(12, int(usable // float(per_label))))
    return nice_step(span, n)


def layout(w, h, nm0=400.0, nm1=700.0, vmax=12000.0):
    x0, y0 = PAD_L, PAD_T
    x1, y1 = w - PAD_R, h - PAD_B
    vtop = max(vmax * 1.12, 1.0)

    def sx(nm):
        return x0 + (nm - nm0) / float(nm1 - nm0) * (x1 - x0)

    def sy(v):
        return y1 - max(min(v, vtop), 0.0) / vtop * (y1 - y0)

    return dict(x0=x0, y0=y0, x1=x1, y1=y1, sx=sx, sy=sy, vtop=vtop,
                xstep=nice_step_for_width(nm1 - nm0, x1 - x0),
                ystep=nice_step(vtop, 5))


def texts_of(L, xlabel='波长 nm'):
    out = []
    step = L['xstep']
    nm = step * (int(400.0 / step) + (1 if abs(400.0 % step) > 1e-9 else 0))
    while nm <= 700.0 + 1e-9:
        x = L['sx'](nm)
        if x - L['x0'] < EDGE_GUARD:
            anc, dx = 'w', 3
        elif L['x1'] - x < EDGE_GUARD:
            anc, dx = 'e', -3
        else:
            anc, dx = 'n', 0
        half = len('%g' % round(nm, 6)) * CHAR_W
        y0 = L['y1'] + 6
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
        out.append(('y:%g' % v, (L['x0'] - 6 - 2 * half, y - 5, L['x0'] - 6, y + 5)))
        v += L['ystep']
    ax = (L['x0'] + L['x1']) / 2
    out.append(('轴标题', (ax - len(xlabel) * CHAR_W, L['y1'] + 22,
                          ax + len(xlabel) * CHAR_W, L['y1'] + 22 + TICK_H)))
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
    # 相邻刻度像素间距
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


print('== 曲线文字几何验证 ==')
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

print()
if FAILS:
    print('FAIL %d 项：%s' % (len(FAILS), ' / '.join(FAILS)))
    raise SystemExit(1)
print('全部通过')