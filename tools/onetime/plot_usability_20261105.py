# -*- coding: utf-8 -*-
"""2026-11-05 可用性检查主图（2000×1000，16:9）。

左：546.07 nm 光路监测时间序列（10 min + 5 min，n=2）
右：546.07 峰信号 vs 540.0 nm 离峰背景（n=2），看谱对比度
"""
import csv
import io
import os

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SNAP = os.path.join(BASE, '现场验证_SR430快照')
OUT = os.path.join(BASE, '可用性检查_546nm_20261105_图1.png')

plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei']
plt.rcParams['axes.unicode_minus'] = False


def load(name):
    rows = list(csv.DictReader(io.open(os.path.join(SNAP, name), encoding='utf-8')))
    return ([float(r['elapsed_s']) for r in rows],
            [float(r['cps']) for r in rows])


x10, y10 = load('monitor_wl546.229nm_20261105170608.csv')
x5, y5 = load('monitor_wl546.229nm_20261105193029.csv')


def stats(ys):
    n = len(ys)
    m = sum(ys) / n
    sd = (sum((v - m) ** 2 for v in ys) / (n - 1)) ** 0.5
    return m, sd, sd / m * 100.0


m10, s10, cv10 = stats(y10)
m5, s5, cv5 = stats(y5)

sig = [785244.0, 787240.0]
off = [228879.0, 152230.0]

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 5), dpi=200,
                               gridspec_kw={'width_ratios': [2.1, 1.0]})
fig.suptitle(u'546.07 nm 可用性检查  ·  HV −1000 V  ·  DCLV −10 mV  ·  BWTH 14  ·  缝 10',
             fontsize=11, y=0.98)

ax1.plot(x10, y10, color='0.65', lw=0.8, label=u'10 min（n=431，CV %.1f%%）' % cv10)
ax1.plot(x5, y5, color='#1f6fb2', lw=0.9, label=u'5 min（n=215，CV %.1f%%）' % cv5)
ax1.axhline(m10, color='0.45', ls='--', lw=0.8)
ax1.axhline(m5, color='#1f6fb2', ls='--', lw=0.8)
ax1.set_xlabel(u'时间（s）')
ax1.set_ylabel(u'计数率（cps）')
ax1.set_xlim(0, 620)
ax1.set_ylim(0, 1.6e6)
ax1.grid(alpha=0.25)
ax1.legend(loc='upper right', fontsize=8, frameon=False)
ax1.set_title(u'(a) 长稳：均值 %.0f kcps，CV %.1f–%.1f%%（源抖动）' % (m5 / 1e3, cv10, cv5),
              fontsize=9, loc='left')

ax2.axhline(0, color='none')
ax2.bar([0], [sum(sig) / 2], width=0.55, color='#1f6fb2', alpha=0.85)
ax2.bar([1], [sum(off) / 2], width=0.55, color='#d08a2e', alpha=0.85)
ax2.plot([0, 0], sig, 'k.', ms=5)
ax2.plot([1, 1], off, 'k.', ms=5)
ax2.set_xticks([0, 1])
ax2.set_xticklabels([u'546.07 峰', u'540.0 离峰'])
ax2.set_ylabel(u'计数率（cps）')
ax2.set_ylim(0, 9e5)
ax2.grid(axis='y', alpha=0.25)
ax2.set_title(u'(b) 谱对比度：离峰背景为峰值的 %.0f–%.0f%%'
              % (min(off) / max(sig) * 100, max(off) / min(sig) * 100),
              fontsize=9, loc='left')
for x, vals in ((0, sig), (1, off)):
    ax2.text(x, max(vals) + 3.5e4, u'%.0f k' % (sum(vals) / 2 / 1e3),
             ha='center', fontsize=8)

fig.tight_layout(rect=(0, 0, 1, 0.95))
fig.savefig(OUT, dpi=200)
print('saved', OUT)
print('size check:', plt.imread(OUT).shape)
