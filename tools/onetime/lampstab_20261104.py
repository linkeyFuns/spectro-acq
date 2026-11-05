# -*- coding: utf-8 -*-
"""灯的长稳：漂移、噪声、周期、突发占比。

判据：
  · 漂移 = 线性拟合斜率（cps/min）
  · 噪声 = 残差的稳健 σ（MAD×1.4826）与泊松预期 √(cps/window) 比 —— 比值 >2 就是非计数噪声
  · 周期 = 残差自相关找次级峰（间隔秒数）
"""
import glob
import io
import math
import os
import statistics as st
import sys

S = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
pat = sys.argv[1] if len(sys.argv) > 1 else 'timescan_wl546.1nm*.csv'
files = sorted(glob.glob(os.path.join(S, '现场验证_SR430快照', pat)),
               key=os.path.getmtime)
if not files:
    print('没找到 ' + pat)
    raise SystemExit(1)
P = files[-1]

t, c, win = [], [], 0.335544
for line in io.open(P, encoding='utf-8-sig', errors='replace').read().splitlines():
    if line.startswith('#'):
        if 'window=' in line:
            try:
                win = float(line.split('window=')[1].split('s')[0])
            except (IndexError, ValueError):
                pass
        continue
    f = line.strip().split(',')
    if len(f) < 6 or f[0].startswith('time'):
        continue
    try:
        t.append(float(f[1]))
        c.append(float(f[4]))
    except ValueError:
        pass

n = len(c)
print('%s' % os.path.basename(P))
print('点数 %d  时长 %.1f s  窗口 %.4f s' % (n, t[-1] - t[0], win))
med = st.median(c)
mean = st.mean(c)
sd = st.pstdev(c)
print('均值 %.0f  中位 %.0f  σ %.0f (CV %.2f%%)  min %.0f  max %.0f' % (
    mean, med, sd, 100 * sd / mean, min(c), max(c)))

# 线性漂移
mt = st.mean(t)
bm = sum((x - mt) * (y - mean) for x, y in zip(t, c)) / sum((x - mt) ** 2 for x in t)
print('线性漂移 %+.1f cps/s = %+.0f cps/min（全程 %+.1f%%）' % (
    bm, bm * 60, 100 * bm * (t[-1] - t[0]) / mean))
res = [y - (mean + bm * (x - mt)) for x, y in zip(t, c)]

# 稳健噪声 vs 泊松
mad = st.median([abs(r - st.median(res)) for r in res])
rob = 1.4826 * mad
poi = math.sqrt(mean / win)
print('残差稳健 σ %.0f cps   泊松预期 %.0f cps   比值 %.2f×' % (rob, poi, rob / poi))

# 滞后自相关（1..60 s 内找最强次级峰）
def acf(lag):
    a = res[:-lag]
    b = res[lag:]
    ma, mb = st.mean(a), st.mean(b)
    va = sum((x - ma) ** 2 for x in a) ** 0.5
    vb = sum((y - mb) ** 2 for y in b) ** 0.5
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) if va and vb else 0

dt = (t[-1] - t[0]) / max(1, n - 1)
best = max(range(1, min(61, n // 3)), key=lambda k: acf(k))
print('间隔 %.2f s/点  自相关最强次级峰在 %d 点 ≈ %.0f s（r=%.2f），滞后1点 r=%.2f' % (
    dt, best, best * dt, acf(best), acf(1)))

# 突发/掉坑
hi = sum(1 for r in res if r > 3 * rob)
lo = sum(1 for r in res if r < -3 * rob)
print('偏离 ±3σ 的点：高 %d 个（%.1f%%）、低 %d 个（%.1f%%）' % (
    hi, 100 * hi / n, lo, 100 * lo / n))
print('分位：5%% %.0f  25%% %.0f  50%% %.0f  75%% %.0f  95%% %.0f' % tuple(
    sorted(c)[int(q * (n - 1))] for q in (0.05, 0.25, 0.5, 0.75, 0.95)))
