# -*- coding: utf-8 -*-
"""同一天的 −4 mV 与 −10 mV 暗底，用同一套指标比"噪声"。

关键：今天上午三条 1000 V 遮光扫描（−4 mV）与今天下午两条 darkscan（−10 mV）
是同一天、同一套光路。跨天比（10-31 的 −4 扫描）会被当天 EMI 环境干扰。
"""
import io
import os
import re
import statistics as st

S = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SNAP = os.path.join(S, '现场验证_SR430快照')
FILES = [
    'spectrum_200-600nm_step1nm_bwth14_20261104095034_1000V.csv',
    'spectrum_200-600nm_step1nm_bwth14_20261104100226_1000V.csv',
    'spectrum_200-600nm_step1nm_bwth14_20261104101429_1000V.csv',
    'darkscan_200-700nm_step1nm_bwth14_20261104162809.csv',
    'darkscan_200-700nm_step1nm_bwth14_20261104164623.csv',
]

print('%-30s %7s %7s %6s %8s %7s %7s %8s' % (
    '文件（时刻）', 'DCLV', '均值', 'CV', 'max/中位', '>1.8×', '偏度', '泊松CV'))
for fn in FILES:
    p = os.path.join(SNAP, fn)
    dclv, v = '?', []
    for l in io.open(p, encoding='utf-8-sig').read().splitlines():
        if l.startswith('#'):
            m = re.search(r'DCLV=(-?[0-9.]+)', l)
            if m and dclv == '?':
                dclv = m.group(1)
            continue
        f = l.split(',')
        if len(f) >= 2 and not f[0].lower().startswith('wave'):
            try:
                v.append(float(f[1]))
            except ValueError:
                pass
    if not v:
        continue
    m_, md, sd = st.mean(v), st.median(v), st.pstdev(v)
    if not m_ or not sd:
        continue
    sk = (sum((x - m_) ** 3 for x in v) / len(v)) / sd ** 3
    # 泊松预期 CV：每点计数 N = cps × 0.3355
    poi = 100 * (1 / (m_ * 0.335544)) ** 0.5
    t = re.search(r'_(\d{8})(\d{6})', fn).group(2)
    print('%-30s %7s %7.0f %5.1f%% %8.2f %7d %7.2f %7.1f%%' % (
        '%s@%s:%s' % (fn.split('_')[0], t[:2], t[2:4]), dclv, m_,
        100 * sd / m_, max(v) / md, sum(1 for x in v if x > 1.8 * md), sk, poi))
