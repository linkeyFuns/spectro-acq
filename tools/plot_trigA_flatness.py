# -*- coding: utf-8 -*-
"""A 档（外部 TTL）时间轴平坦性图 —— 2026-11-11 真机演示
左：546.3 nm 的 1024 bin 按 32 段（每段 327.7 us）聚合，带泊松误差棒
右：同一条记录的分段偏离（%），检验有无时间结构
仅用标准库 + matplotlib；标签用英文以避开 matplotlib 中文字体坑。
"""
import math
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

SRC = u"现场验证_SR430快照/spectrum_546.2-546.4nm_step0.1nm_bwth9_nrec10_trigA_20261111222328_bins.csv"
OUT = u"现场验证_SR430快照/A档时间轴平坦性_20261111.png"
T_BIN = 10.24e-6
SEG = 32

rows = {}
for line in open(SRC, encoding='utf-8'):
    if line.startswith('#') or line.startswith('wl_nm'):
        continue
    a = line.strip().split(',')
    if len(a) < 100:
        continue
    rows[float(a[0])] = [int(x) for x in a[1:]]

wl = 546.3
b = rows[wl]
k = len(b) // SEG
seg = [sum(b[i * k:(i + 1) * k]) for i in range(SEG)]
m = sum(seg) / float(SEG)
err = [math.sqrt(x) for x in seg]
t_ms = [(i + 0.5) * k * T_BIN * 1e3 for i in range(SEG)]
chi = sum((x - m) ** 2 / m for x in seg) / (SEG - 1)

plt.rcParams.update({'font.family': 'Arial', 'font.size': 9,
                     'axes.linewidth': 0.8, 'figure.dpi': 150})

fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(6.4, 4.6), sharex=True,
                               gridspec_kw={'height_ratios': [2.2, 1]})

ax1.errorbar(t_ms, seg, yerr=err, fmt='o', ms=3.2, lw=0.9,
             color='#1f4e79', ecolor='#7f9db9', capsize=1.6,
             label=u'Gate width 0.33 ms')
ax1.axhline(m, color='#c00000', lw=1.0, ls='--',
            label=u'Mean = %.0f counts' % m)
ax1.set_ylabel(u'Counts per 0.33 ms')
ax1.set_title(u'Mode A (external TTL) time axis flatness \u2014 Hg 546.3 nm, '
              u'BWTH=9 (10.24 \u03bcs/bin), nrec=10', fontsize=9)
ax1.legend(frameon=False, fontsize=8, loc='upper right')
ax1.text(0.015, 0.06, u'chi$^2$/dof = %.2f  (1.0 = Poisson-flat)' % chi,
         transform=ax1.transAxes, fontsize=8, color='#333333')

dev = [(x - m) / m * 100 for x in seg]
ax2.axhline(0, color='#666666', lw=0.8)
_s3 = 3 * 100 / math.sqrt(m)
ax2.axhspan(-_s3, _s3, color='#e8e8e8', zorder=0,
            label=u'\u00b13\u03c3 Poisson (\u00b1%.1f%%)' % _s3)
ax2.plot(t_ms, dev, 'o-', ms=3.0, lw=0.9, color='#1f4e79')
ax2.set_ylim(-1.25 * _s3, 1.25 * _s3)
ax2.set_xlabel(u'Time since external trigger (ms)')
ax2.set_ylabel(u'Deviation (%)')
ax2.legend(frameon=False, fontsize=8, loc='upper right')

for ax in (ax1, ax2):
    ax.tick_params(direction='out', length=3, width=0.8)
fig.tight_layout()
fig.savefig(OUT, bbox_inches='tight')
print(u'saved: ' + OUT)
print(u'segments: mean=%.1f  chi2/dof=%.2f  max deviation=%.1f%%'
      % (m, chi, max(abs(d) for d in dev)))
