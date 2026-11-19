# -*- coding: utf-8 -*-
"""重建 2026-10-31 的 −4 mV 正式暗底基线。

为什么要重建：daemon 每次 darkscan 都把上一版轮进 `暗本底扫描基线.csv.bak`，
今天第二遍（16:46）把 −4 mV 那版挤出 .bak 了。原始数据没丢 —— 10-31 的两遍
归档件都在，正式版是其中 r2（164347）按「25 点滑动中位 + 平移使均值=1243.0」
做的。这里按同一步骤重建，并用原文件头记录的 min/max/mean 校验。
"""
import io
import os
import statistics as st

S = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(S, '现场验证_SR430快照',
                   'darkscan_200-700nm_step1nm_bwth14_20261031164347.csv')
OUT = os.path.join(S, '现场验证_SR430快照', '暗本底扫描基线_dclv-4mV_20261031.csv')
TARGET_MEAN = 1243.0      # 原正式文件头记录
TARGET_MIN, TARGET_MAX = 1153.1, 1326.0


def read_rows(p):
    hdr, rows = [], []
    for line in io.open(p, encoding='utf-8-sig', errors='replace').read().splitlines():
        if line.startswith('#'):
            hdr.append(line)
            continue
        f = line.strip().split(',')
        if len(f) < 2 or f[0].lower().startswith('wave'):
            continue
        try:
            rows.append((float(f[0]), float(f[1])))
        except ValueError:
            pass
    return hdr, rows


hdr, rows = read_rows(SRC)
wl = [x for x, _ in rows]
raw = [v for _, v in rows]


def movmed(v, w=25):
    h = w // 2
    return [st.median(v[max(0, i - h):min(len(v), i + h + 1)]) for i in range(len(v))]


sm = movmed(raw)
shift = TARGET_MEAN - st.mean(sm)
sm = [v + shift for v in sm]

ok = (abs(st.mean(sm) - TARGET_MEAN) < 0.05
      and abs(min(sm) - TARGET_MIN) < 1.0
      and abs(max(sm) - TARGET_MAX) < 1.0)
print('重建结果：mean %.1f（原 %.1f） min %.1f（原 %.1f） max %.1f（原 %.1f） 平移 %+.1f'
      % (st.mean(sm), TARGET_MEAN, min(sm), TARGET_MIN, max(sm), TARGET_MAX, shift))
print('与原正式文件头 %s → %s' % ('一致 ✅' if ok else '不一致 ✗', '通过' if ok else '需人工核对'))
if not ok:
    raise SystemExit(1)

lines = [
    hdr[0],
    '# ts=2026-10-31 16:43:47  n=%d  mean=%.1f  min=%.1f  max=%.1f  BWTH=14 window=0.3355'
    % (len(sm), st.mean(sm), min(sm), max(sm)),
    '# hv=-1000',
    '# tag=dark-b1-uv-r2',
    '# 平滑=25点滑动中位（25 nm），整体平移 %+.1f cps 使均值=源 r2 实测均值 %.1f cps'
    '（原始件 2026-10-31 16:43:47）' % (shift, TARGET_MEAN),
    '# hv_ok=1',
    '# 文件角色=历史基线（−4 mV 口径）。★ 2026-11-04 重建件：原正式文件在'
    ' 2026-11-04 16:46 的 darkscan 中被 .bak 轮换挤出，按原记录的步骤'
    '（25 点中位 + 均值对齐 1243.0）从归档原始件重建，min/max/mean 与原文件头逐项吻合',
    '# ★ 与 −10 mV 基线不可比：DCLV=-0.0040，只用于复算 −4 mV 时代的历史数据',
    'wavelength_nm,cps',
]
for x, v in zip(wl, sm):
    lines.append('%.4f,%.1f' % (x, v))

tmp = OUT + '.tmp'
io.open(tmp, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
os.replace(tmp, OUT)
print('✓ %s（%d 点）' % (os.path.basename(OUT), len(sm)))
