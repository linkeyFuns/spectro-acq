# -*- coding: utf-8 -*-
"""分析暗计数 CSV：计数在 bin 上的分布形态，判断是随机本底还是串扰/周期性干扰"""
import sys
import collections

p = sys.argv[1] if len(sys.argv) > 1 else r'现场验证_SR430快照\dark_2A_HVoff_20260921_1436.csv'
rows = []
with open(p, encoding='utf-8') as f:
    next(f)
    for line in f:
        a, b = line.strip().split(',')
        rows.append((int(a), int(b)))

n = len(rows)
data = [v for _, v in rows]
nz = [(i, v) for i, v in rows if v > 0]
total = sum(data)

print('=' * 72)
print(' %s' % p)
print('=' * 72)
print(' bin 总数 = %d   非零 bin 数 = %d   总计数 = %d   均值 = %.4f'
      % (n, len(nz), total, total / n))
print(' 非零 bin 占比 = %.1f%%' % (100.0 * len(nz) / n))
print()

# --- 1. 计数按位置分段，看是否集中 ---
print(' [1] 按 1/8 分段看计数分布（判断是否集中在某段）')
seg = n // 8
for s in range(8):
    lo, hi = s * seg, (s + 1) * seg if s < 7 else n
    c = sum(data[lo:hi])
    print('     bin %4d~%4d : 计数 %4d  (%.1f%%)' % (lo, hi - 1, c, 100.0 * c / total if total else 0))
print()

# --- 2. 前 40 个非零 bin ---
print(' [2] 前 40 个非零 bin（看是否集中在开头 = AUX 跳变串扰）')
for i, v in nz[:40]:
    print('     bin %4d = %d' % (i, v))
print()

# --- 3. 非零 bin 的最小/最大/四分位 ---
idx = [i for i, _ in nz]
if idx:
    idx_sorted = sorted(idx)
    print(' [3] 非零 bin 位置统计')
    print('     最小 = %d   最大 = %d   中位 = %d'
          % (idx_sorted[0], idx_sorted[-1], idx_sorted[len(idx_sorted) // 2]))
    print('     前 10 个位置 = %s' % idx_sorted[:10])
    print('     后 10 个位置 = %s' % idx_sorted[-10:])
print()

# --- 4. 计数高度分布 ---
print(' [4] 计数高度分布（每个 bin 落了多少计数）')
c = collections.Counter(data)
for k in sorted(c):
    bar = '#' * min(60, c[k] // 10)
    print('     %2d 个计数 : %4d 个 bin  %s' % (k, c[k], bar))
print()

# --- 5. 泊松检验 ---
mean = total / n
if mean > 0:
    var = sum((v - mean) ** 2 for v in data) / (n - 1)
    print(' [5] 泊松检验')
    print('     均值 = %.4f   方差 = %.4f   方差/均值 = %.3f' % (mean, var, var / mean))
    print('     （纯随机泊松过程应 ≈ 1；>1 = 过散，说明有聚集/串扰/周期性干扰）')
    print('     若只有前半段集中 = AUX 跳变串扰；若均匀散布 = 真随机本底')
print()
print('=' * 72)
