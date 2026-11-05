# -*- coding: utf-8 -*-
"""−10 mV 暗本底 vs 旧 −4 mV 基线：形状、水平、突发点。"""
import io
import os
import statistics as st

S = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
NEW = os.path.join(S, '现场验证_SR430快照',
                   'darkscan_200-700nm_step1nm_bwth14_20261104162809.csv')
OLD = os.path.join(S, '暗本底扫描基线.csv.bak')


def load(p):
    d, hdr = {}, []
    for line in io.open(p, encoding='utf-8-sig', errors='replace').read().splitlines():
        if line.startswith('#'):
            hdr.append(line)
            continue
        f = line.strip().split(',')
        if len(f) < 2 or f[0].lower().startswith('wave'):
            continue
        try:
            d[round(float(f[0]), 2)] = float(f[1])
        except ValueError:
            pass
    return d, hdr


new, hn = load(NEW)
old, ho = load(OLD)
print('新 %d 点 / 旧 %d 点' % (len(new), len(old)))
for tag, h in (('新', hn), ('旧', ho)):
    for line in h:
        if 'DCLV' in line:
            print('%s头: %s' % (tag, line[:150]))
            break

print('\n分波段（cps）')
print('%10s %8s %8s %8s %8s' % ('波段', '新中位', '新均值', '旧中位', '新/旧'))
for a, b in ((200, 300), (300, 400), (400, 500), (500, 600), (600, 700)):
    n = [v for k, v in new.items() if a <= k <= b]
    o = [v for k, v in old.items() if a <= k <= b]
    if not n:
        continue
    print('%4d-%4d %8.0f %8.0f %8.0f %8.2f' % (
        a, b, st.median(n), st.mean(n), st.median(o) if o else 0,
        (st.median(n) / st.median(o)) if o and st.median(o) else 0))

mn, mo = st.median(new.values()), st.median(old.values())
print('\n全体：新中位 %.0f（均值 %.0f）  旧中位 %.0f（均值 %.0f）  → 新/旧 = %.2f' % (
    mn, st.mean(new.values()), mo, st.mean(old.values()), mn / mo))

mx = max(new, key=lambda k: new[k])
print('新基线最大值 %.0f cps @ %.0f nm（= 中位的 %.1f 倍）' % (new[mx], mx, new[mx] / mn))
hi = sorted([(v, k) for k, v in new.items() if v > 2 * mn], reverse=True)[:8]
print('>2×中位的点 %d 个，最高几个：%s' % (
    sum(1 for v in new.values() if v > 2 * mn),
    ', '.join('%.0fnm:%.0f' % (k, v) for v, k in hi)))

# 形状相关系数（同一波长上，扣掉各自均值后）
ks = sorted(set(new) & set(old))
an = [new[k] - mn for k in ks]
ao = [old[k] - mo for k in ks]
if len(ks) > 10 and st.pstdev(an) and st.pstdev(ao):
    print('形状相关 r = %.3f（%d 个共同点，已各自扣均值）' % (
        st.correlation(an, ao), len(ks)))
