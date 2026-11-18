# -*- coding: utf-8 -*-
"""生成 300–500 nm Al/Ar/N2 放电分段扫描方案（精扫 0.1 nm / 粗扫 1 nm）。
谱线来源：NIST Handbook Strong Lines（Al/Ar/N）+ N2/N2+ 带head。
"""
LO, HI = 300.0, 500.0
FINE_STEP, COARSE_STEP = 0.1, 1.0
MARGIN = 0.6          # 精扫窗口在峰两侧各留 0.6 nm
MERGE_GAP = 2.0       # 峰间距 < 2 nm 聚成一个精扫窗口

# (波长 nm, 物种, 备注) —— 取诊断意义强线/带head
PEAKS = [
    (305.007, 'Al I', ''), (305.714, 'Al I', ''),
    (308.215, 'Al I', '强'), (309.271, 'Al I', '强'),
    (337.13, 'N2 SPS', 'C-B (0-0) 带head'),
    (357.69, 'N2 SPS', 'C-B (0-1) 带head'),
    (358.656, 'Al II', ''),
    (376.527, 'Ar II', ''),
    (380.49, 'N2 SPS', 'C-B (0-2) 带head'),
    (390.068, 'Al II', ''),
    (391.44, 'N2+ FNS', 'B-X (0-0) 带head'),
    (394.401, 'Al I', '共振强线'), (395.585, 'N II', ''),
    (396.152, 'Al I', '共振最强'), (399.500, 'N II', '与 Ar II 399.479 混'),
    (404.131, 'N II', ''), (404.289, 'Ar II', '与 N II 404.13 混'),
    (407.201, 'Ar II', ''), (410.391, 'Ar II', ''), (413.172, 'Ar II', ''),
    (415.859, 'Ar I', ''), (420.067, 'Ar I', ''),
    (424.178, 'N II', ''), (425.936, 'Ar I', ''), (426.629, 'Ar I', ''),
    (427.217, 'Ar I', '与 Ar II 427.75/N2+ 427.81 混'),
    (427.753, 'Ar II', '强'), (427.81, 'N2+ FNS', 'B-X (0-1) 带head'),
    (430.010, 'Ar I', ''), (433.120, 'Ar II', ''), (433.356, 'Ar I', ''),
    (434.806, 'Ar II', '强'), (437.075, 'Ar II', ''), (437.967, 'Ar II', ''),
    (440.099, 'Ar II', ''), (442.600, 'Ar II', '强'), (443.019, 'Ar II', ''),
    (444.703, 'N II', ''), (448.181, 'Ar II', ''),
    (451.073, 'Ar I', ''), (454.505, 'Ar II', ''),
    (457.935, 'Ar II', ''), (458.990, 'Ar II', ''),
    (460.148, 'N II', ''), (460.957, 'Ar II', '强'),
    (463.054, 'N II', ''), (464.308, 'N II', ''), (465.790, 'Ar II', ''),
    (466.306, 'Al II', '强'), (466.680, 'Al II', '强'),
    (470.92, 'N2+ FNS', 'B-X (0-2) 带head'),
    (472.687, 'Ar II', '强'), (473.591, 'Ar II', ''),
    (476.487, 'Ar II', '强'), (480.329, 'N II', ''), (480.602, 'Ar II', '强'),
    (484.781, 'Ar II', ''), (487.986, 'Ar II', '强'),
    (496.398, 'N I', '本波段唯一强 N I'), (496.508, 'Ar II', '与 N I 496.40 混'),
]


def npts(lo, hi, step):
    return int(round((hi - lo) / step)) + 1


# 1) 峰聚类 → 精扫窗口
peaks = sorted(p[0] for p in PEAKS)
clusters = []
cur = [peaks[0]]
for w in peaks[1:]:
    if w - cur[-1] <= MERGE_GAP:
        cur.append(w)
    else:
        clusters.append(cur); cur = [w]
clusters.append(cur)
fine = [(round(max(LO, c[0] - MARGIN), 1), round(min(HI, c[-1] + MARGIN), 1))
        for c in clusters]
# 合并重叠/相接的精扫窗口
merged = []
for lo, hi in fine:
    if merged and lo <= merged[-1][1] + 1e-9:
        merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
    else:
        merged.append((lo, hi))
fine = merged

# 2) 粗扫填充空隙
segs = []
pos = LO
for lo, hi in fine:
    if lo - pos >= COARSE_STEP + 1.0:
        segs.append((round(pos, 1), round(lo - 1.0, 1), COARSE_STEP, 'coarse'))
    segs.append((lo, hi, FINE_STEP, 'fine'))
    pos = hi + 0.1
if HI - pos >= COARSE_STEP - 1e-9:
    segs.append((round(pos, 1), HI, COARSE_STEP, 'coarse'))

# 3) 输出
print('=== 精扫窗口（0.1 nm）覆盖的特征峰簇 ===')
for (lo, hi), c in zip(fine, clusters):
    sp = sorted({p[1] for p in PEAKS if lo - 1e-9 <= p[0] <= hi + 1e-9})
    print('  %6.1f–%6.1f nm  %3d 点  物种: %s' % (lo, hi, npts(lo, hi, 0.1), '/'.join(sp)))
print()
print('=== 完整分段表（升序、不重叠）===')
total = 0
for i, (lo, hi, st, kind) in enumerate(segs, 1):
    n = npts(lo, hi, st)
    total += n
    print('  %2d  %7.2f → %7.2f  step %.2f  %4d 点  %s' % (i, lo, hi, st, n, kind))
print()
print('段数 = %d（软件当前上限 16）  总点数 = %d（上限 100000）' % (len(segs), total))
fine_n = sum(npts(lo, hi, st) for lo, hi, st, k in segs if k == 'fine')
print('精扫点 %d / 粗扫点 %d' % (fine_n, total - fine_n))
print()
segs_str = ';'.join('%g:%g:%g' % (lo, hi, st) for lo, hi, st, k in segs)
print('segs=' + segs_str)
