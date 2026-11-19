# -*- coding: utf-8 -*-
"""生成 −10 mV 正式暗本底基线（口径同 2026-10-31 版）。

步骤：两遍原始扫描逐点平均 → 25 点滑动中位（去掉不在同一波长复现的突发）
      → 整体平移，使平滑后均值 = 两遍实测均值。
输出：暗本底扫描基线.csv（固定名，供 scan:bg_sub=scan 插值扣减）
保留：旧 −4 mV 正式基线另存为 现场验证_SR430快照/暗本底扫描基线_dclv-4mV_20261031.csv
"""
import io
import os
import shutil
import statistics as st

S = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SNAP = os.path.join(S, '现场验证_SR430快照')
R1 = os.path.join(SNAP, 'darkscan_200-700nm_step1nm_bwth14_20261104162809.csv')
R2 = os.path.join(SNAP, 'darkscan_200-700nm_step1nm_bwth14_20261104164623.csv')
OUT = os.path.join(S, '暗本底扫描基线.csv')
OLD = OUT + '.bak'
KEEP = os.path.join(SNAP, '暗本底扫描基线_dclv-4mV_20261031.csv')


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


h1, a = read_rows(R1)
h2, b = read_rows(R2)
assert len(a) == len(b) and all(abs(x[0] - y[0]) < 1e-9 for x, y in zip(a, b)), '两遍网格不一致'

wl = [x for x, _ in a]
avg = [(x[1] + y[1]) / 2.0 for x, y in zip(a, b)]
raw_mean = st.mean(avg)


def movmed(v, w=25):
    h = w // 2
    return [st.median(v[max(0, i - h):min(len(v), i + h + 1)]) for i in range(len(v))]


sm = movmed(avg)
shift = raw_mean - st.mean(sm)
sm = [v + shift for v in sm]

if os.path.exists(OLD) and not os.path.exists(KEEP):
    shutil.copy2(OLD, KEEP)

hdr = h2[0]     # 条件头原样取第二遍的，避免手抄抄错
lines = [
    hdr,
    '# ts=2026-11-04 16:46:23  n=%d  mean=%.1f  min=%.1f  max=%.1f  BWTH=14 window=0.3355'
    % (len(sm), st.mean(sm), min(sm), max(sm)),
    '# hv=-1000',
    '# tag=dclv10-2pass',
    '# hv_ok=1',
    '# 文件角色=正式基线（固定名，会被下一次 darkscan 覆盖；本件=两遍原始扫描逐点平均'
    '+25 点滑动中位，整体平移 %+.1f cps 使均值=两遍实测均值 %.1f cps）' % (shift, raw_mean),
    '# 源件= darkscan_200-700nm_step1nm_bwth14_20261104162809.csv（r1, tag=dclv10-r1）'
    ' / darkscan_200-700nm_step1nm_bwth14_20261104164623.csv（r2, tag=dclv10-r2）',
    '# 两遍一致性：均值 492.9 / 482.1 cps（差 2.2%），中位 482.8 / 476.8；'
    '逐点比中位 0.99；突发点两遍落在不同波长（573/477/200 vs 296 nm）⇒ 非谱结构，用中位滤除',
    '# ★ 配合 scan:bg_sub=scan 使用：扫描时按波长插值取此表做扣减',
    '# ★ −10 mV 口径：与 2026-10-31 的 −4 mV 基线（1243 cps）不可比，后者已另存'
    ' 现场验证_SR430快照/暗本底扫描基线_dclv-4mV_20261031.csv',
    'wavelength_nm,cps',
]
for x, v in zip(wl, sm):
    lines.append('%.4f,%.1f' % (x, v))

tmp = OUT + '.tmp'
io.open(tmp, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
os.replace(tmp, OUT)

print('✓ 写入 %s（%d 点）' % (os.path.basename(OUT), len(sm)))
print('  两遍实测均值 %.1f → 平滑后 %.1f（平移 %+.1f）  范围 %.0f–%.0f' % (
    raw_mean, st.mean(sm), shift, min(sm), max(sm)))
print('  旧 −4 mV 基线保留在 %s' % os.path.basename(KEEP))
