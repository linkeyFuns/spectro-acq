# -*- coding: utf-8 -*-
"""波长扫描结果出图 + 判读。

用法：
    python tools/plot_spectrum.py <spectrum_*.csv>              # 出 PNG，同名
    python tools/plot_spectrum.py <csv> <out.png>               # 指定输出
    python tools/plot_spectrum.py --latest                      # 自动找最新一个
    python tools/plot_spectrum.py <csv> --log                   # 纵轴用对数（弱信号段看得清）

图分两联：
  · 上：cps vs 波长（原始 + 扣本底），标出峰位
  · 下：单 bin 峰值 vs 波长（与 SR430 面板 y=cnts 同口径，可人工对表复核）

为什么纵轴要有对数选项：200→800 nm 跨了光栅效率与 PMT 响应的巨大变化，
线性轴下 UV 段往往被压成一条平线 —— 对数轴才能同时看清强弱两端。

⚠️ 本文件是"光谱"（光强 vs 波长）。内部 AUX1 触发（模式 B）下时间轴无意义，
   这份数据不可用于任何时间分辨 / 寿命结论。
"""
import argparse
import glob
import io
import os
import sys

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
plt.rcParams['axes.unicode_minus'] = False

SNAP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        '现场验证_SR430快照')


def load(path):
    """读扫描 CSV。返回 (wls, cps, cps_sub, peak_bin, meta)"""
    wls, cps, csub, pk = [], [], [], []
    meta = []
    with io.open(path, encoding='utf-8') as f:
        header_cols = None
        for line in f:
            if line.startswith('#'):
                meta.append(line.rstrip('\n'))
                continue
            p = line.strip().split(',')
            if not p or not p[0]:
                continue
            if p[0] == 'wavelength_nm':
                header_cols = p
                continue
            if header_cols is None:
                continue
            try:
                wls.append(float(p[0]))
                cps.append(float(p[1]))
                csub.append(float(p[2]) if len(p) > 2 and p[2] else 0.0)
                pk.append(float(p[4]) if len(p) > 4 and p[4] else 0.0)
            except (ValueError, IndexError):
                continue
    return wls, cps, csub, pk, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('csv', nargs='?', help='扫描 CSV 路径')
    ap.add_argument('out', nargs='?', help='输出 PNG 路径')
    ap.add_argument('--latest', action='store_true', help='自动取最新一个 spectrum_*.csv')
    ap.add_argument('--log', action='store_true', help='纵轴用对数')
    args = ap.parse_args()

    path = args.csv
    if args.latest or not path:
        cands = sorted(glob.glob(os.path.join(SNAP_DIR, 'spectrum_*.csv')))
        cands = [c for c in cands if '_bins' not in c]
        if not cands:
            print('✗ 没找到 spectrum_*.csv（在 %s）' % SNAP_DIR)
            return 1
        path = cands[-1]
        print('自动选择: %s' % path)

    if not os.path.exists(path):
        print('✗ 文件不存在: %s' % path)
        return 1

    wls, cps, csub, pk, meta = load(path)
    if len(wls) < 2:
        print('✗ 有效数据点太少（%d）' % len(wls))
        return 1

    wls = np.array(wls)
    cps = np.array(cps)
    csub = np.array(csub)
    pk = np.array(pk)

    # 峰位：用扣本底后的曲线，且排除边界点（边界峰不可信）
    y = csub - np.nanmin(csub) if np.all(np.isfinite(csub)) else csub
    i_pk = int(np.argmax(y))
    peak_ok = 0 < i_pk < len(wls) - 1
    peak_nm = wls[i_pk]
    peak_v = csub[i_pk]

    out = args.out or os.path.splitext(path)[0] + '.png'
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 8), sharex=True,
                                   gridspec_kw={'height_ratios': [3, 1]})

    ax1.plot(wls, cps, '-', lw=0.8, color='#9aa5b1', label='原始 cps', zorder=1)
    ax1.plot(wls, csub, '-', lw=1.6, color='#1f6feb', label='扣暗本底', zorder=2)
    if peak_ok:
        ax1.axvline(peak_nm, color='#d1242f', ls='--', lw=1, alpha=0.7)
        ax1.plot([peak_nm], [peak_v], 'v', color='#d1242f', ms=9, zorder=5)
        ax1.annotate('峰 %.2f nm\n%.0f cps' % (peak_nm, peak_v),
                     xy=(peak_nm, peak_v), xytext=(12, 18),
                     textcoords='offset points', fontsize=10, color='#d1242f',
                     arrowprops=dict(arrowstyle='->', color='#d1242f', lw=1))
    ax1.set_ylabel('计数率 (cps)')
    ax1.grid(alpha=0.25, lw=0.6)
    ax1.legend(fontsize=9, loc='best')
    if args.log:
        ax1.set_yscale('log')
    title = os.path.basename(path)
    if not peak_ok:
        # 注意：图里别用 ⚠ / ✅ 这类符号 —— Microsoft YaHei 没有这些字形，
        # 会画成方框并抛 UserWarning。用纯文字。
        title += '   [注意] 峰位落在边界，不可信'
    ax1.set_title(title, fontsize=11)

    ax2.plot(wls, pk, '-', lw=1.2, color='#8250df')
    ax2.set_xlabel('波长 (nm)')
    ax2.set_ylabel('单 bin 峰值\n(cnts)')
    ax2.grid(alpha=0.25, lw=0.6)
    if args.log:
        ax2.set_yscale('log')

    # 光栅切换台阶提示：相邻点比值突变
    if len(csub) > 3:
        with np.errstate(divide='ignore', invalid='ignore'):
            ratio = csub[1:] / np.maximum(csub[:-1], 1e-9)
        # 只看"跳变幅度大且两侧都非零"的（光栅效率台阶或谱线）
        jump = np.where((ratio > 3) | (ratio < 1 / 3.0))[0]
        for j in jump[:3]:
            if 0 < j + 1 < len(wls):
                ax1.axvline(wls[j + 1], color='#bf8700', ls=':', lw=0.8, alpha=0.6)

    fig.tight_layout()
    fig.savefig(out, dpi=130)
    print('✓ 图: %s' % out)

    print()
    print(' ── 数据概况 ──')
    print('  点数      : %d' % len(wls))
    print('  波长范围  : %.2f → %.2f nm' % (wls.min(), wls.max()))
    print('  cps 范围  : %.1f → %.1f' % (cps.min(), cps.max()))
    print('  峰位      : %.2f nm @ %.1f cps (扣本底)%s'
          % (peak_nm, peak_v, '' if peak_ok else '  ⚠ 边界，不可信'))
    for m in meta:
        if 'bg=' in m or 'start=' in m:
            print('  %s' % m.strip('# ').strip())
    print()
    print(' 判读提示：')
    print('  · 曲线整体单调下滑 → 光栅效率/PMT 响应的正常色散，不是光路坏了')
    print('  · 某处突然掉很多再恢复 → 那里可能跨了光栅闪烁区或存在滤光片边界')
    print('  · 要精扫某个窗口：用 scan:start=..,stop=..,step=0.1,nrec=5 重扫那一小段')
    return 0


if __name__ == '__main__':
    sys.exit(main())
