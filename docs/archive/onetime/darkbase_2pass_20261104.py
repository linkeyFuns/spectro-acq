# -*- coding: utf-8 -*-
"""−10 mV 暗底两遍对照：水平、可复现性、突发点是否落在同一波长。"""
import io
import os
import statistics as st

S = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
A = os.path.join(S, '现场验证_SR430快照',
                'darkscan_200-700nm_step1nm_bwth14_20261104162809.csv')
B = os.path.join(S, '现场验证_SR430快照',
                'darkscan_200-700nm_step1nm_bwth14_20261104164623.csv')


def load(p):
    d = {}
    if not os.path.exists(p):
        return None
    for line in io.open(p, encoding='utf-8-sig', errors='replace').read().splitlines():
        if line.startswith('#'):
            continue
        f = line.strip().split(',')
        if len(f) < 2 or f[0].lower().startswith('wave'):
            continue
        try:
            d[round(float(f[0]), 2)] = float(f[1])
        except ValueError:
            pass
    return d


a, b = load(A), load(B)
if b is None:
    print('第二遍文件没找到，候选：')
    for f in sorted(os.listdir(os.path.join(S, '现场验证_SR430快照'))):
        if f.startswith('darkscan_200-700nm_step1nm_bwth14_20261104'):
            print('  ', f)
    raise SystemExit(1)

ks = sorted(set(a) & set(b))
print('两遍共同点 %d / %d / %d' % (len(ks), len(a), len(b)))
for name, d in (('第一遍', a), ('第二遍', b)):
    v = [d[k] for k in ks]
    print('  %s：均值 %.1f  中位 %.1f  σ %.1f (CV %.1f%%)  min %.0f  max %.0f' % (
        name, st.mean(v), st.median(v), st.pstdev(v),
        100 * st.pstdev(v) / st.mean(v), min(v), max(v)))

print('\n逐点两遍比（同波长，第二遍/第一遍）')
r = [b[k] / a[k] for k in ks if a[k] > 0]
print('  中位 %.2f  10%%–90%% 区间 %.2f–%.2f  |偏差|>25%% 的点 %d 个' % (
    st.median(r), sorted(r)[len(r) // 10], sorted(r)[9 * len(r) // 10],
    sum(1 for x in r if abs(x - 1) > 0.25)))

print('\n突发点（>1.8×该遍中位）')
for name, d in (('第一遍', a), ('第二遍', b)):
    m = st.median([d[k] for k in ks])
    hi = sorted([(v, k) for k in ks for v in [d[k]] if v > 1.8 * m], reverse=True)
    print('  %s：%s' % (name, ', '.join('%.0fnm:%.0f(%.1f×)' % (k, v, v / m) for v, k in hi) or '无'))

# 两遍平均后仍突出的点（真结构？还是各自独立的突发？）
avg = {k: (a[k] + b[k]) / 2 for k in ks}
m = st.median(avg.values())
hi = sorted([(avg[k], k) for k in ks if avg[k] > 1.4 * m], reverse=True)
print('\n两遍平均后 >1.4×中位的点 %d 个：%s' % (
    len(hi), ', '.join('%.0fnm:%.0f' % (k, v) for v, k in hi[:10]) or '无'))

# 25 点滑动中位（沿用旧正式基线的口径）
def movmed(vals, w=25):
    n = len(vals)
    h = w // 2
    return [st.median(vals[max(0, i - h):min(n, i + h + 1)]) for i in range(n)]

vals = [avg[k] for k in ks]
sm = movmed(vals)
print('\n25 点滑动中位后：均值 %.1f（原始 %.1f，平移 %+.1f）  极值 %.0f–%.0f' % (
    st.mean(sm), st.mean(vals), st.mean(vals) - st.mean(sm), min(sm), max(sm)))
