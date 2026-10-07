# -*- coding: utf-8 -*-
"""分段标定数据出图 + 漂移扣除分析。

用法:  python slit_plan_plot.py <csv> [out_png]

判读逻辑（重要）：不能只看各段均值 —— 光路本身会缓慢漂移。
本工具做三件事：
  1. 全局线性拟合（cps vs 时间），把"缓慢漂移"和"段内突变"分开；
  2. 每段给"实测均值"与"趋势线在同刻的预测值"，差值 = 该段的真实异常量；
  3. 出两联图：时间序列（按段着色 + 趋势线 + 段均值）、段均值误差棒 vs 趋势。

这样能回答："某段偏低"究竟是光源漂移，还是那一段真的发生了什么。
"""
import io
import sys

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
plt.rcParams['axes.unicode_minus'] = False


def load(path):
    rows = []
    with io.open(path, encoding='utf-8') as f:
        for line in f:
            if line.startswith('#') or line.startswith('abs_time'):
                continue
            p = line.strip().split(',')
            if len(p) < 4:
                continue
            try:
                rows.append((float(p[1]), p[2], float(p[3])))
            except ValueError:
                continue
    return rows


def segment(rows):
    segs = []
    for t, ph, c in rows:
        if not segs or segs[-1]['name'] != ph:
            segs.append({'name': ph, 't0': t, 't1': t, 'cps': [c]})
        else:
            segs[-1]['t1'] = t
            segs[-1]['cps'].append(c)
    for s in segs:
        s['mid'] = (s['t0'] + s['t1']) / 2.0
        s['mean'] = float(np.mean(s['cps']))
        s['std'] = float(np.std(s['cps']))
        s['n'] = len(s['cps'])
    return segs


def main():
    csv = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else csv.replace('.csv', '.png')

    rows = load(csv)
    if not rows:
        print('没有数据')
        return 1
    t = np.array([r[0] for r in rows])
    cps = np.array([r[2] for r in rows])
    segs = segment(rows)

    k, b = np.polyfit(t, cps, 1)                 # 全局趋势
    pred_at = lambda x: k * x + b

    print('=== 全局趋势 ===')
    print('  斜率 %.3f cps/s  →  7 分钟漂移约 %.0f cps (%.1f%%)'
          % (k, k * (t[-1] - t[0]), k * (t[-1] - t[0]) / cps[:10].mean() * 100))
    print()
    print('=== 分段：实测 vs 趋势线预测（差 = 该段真实异常）===')
    print('  %-6s %4s %9s %8s %9s %10s %8s' %
          ('段', '点数', '实测均值', 'std', '趋势预测', '偏差', '偏差%'))
    base = segs[0]['mean']
    flags = []
    for s in segs:
        pr = pred_at(s['mid'])
        dev = s['mean'] - pr
        pct = dev / pr * 100
        mark = ''
        if abs(pct) > 8:
            mark = '  <<< 异常'
            flags.append(s['name'])
        print('  %-6s %4d %9.0f %8.0f %9.0f %10.0f %7.1f%%%s'
              % (s['name'], s['n'], s['mean'], s['std'], pr, dev, pct, mark))
    print()
    print('  基线 = %.0f cps' % base)
    print('  异常段（|偏差|>8%%）: %s' % (', '.join(flags) if flags else '无'))

    # ---------- 分段斜率诊断 ----------
    def slope(mask):
        if mask.sum() < 2:
            return float('nan')
        return float(np.polyfit(t[mask], cps[mask], 1)[0])

    ph = np.array([r[1] for r in rows])
    mid_pt = segs[len(segs) // 2]['t0']
    phases_of_interest = [
        ('前段（基线+进1~进8）', ph != '复测', None),
    ]
    # 自动把"最后两段"划成退回/复测区
    k_pre = slope(t <= segs[-2]['t0'])
    k_mid = slope((t > segs[-2]['t0']) & (t <= segs[-1]['t0']))
    k_post = slope(t > segs[-1]['t0'])

    # 中位数滤波（去单点尖刺）
    w = 5
    sm = np.array([np.median(cps[max(0, i - w // 2):i + w // 2 + 1])
                   for i in range(len(cps))])

    # 最大跃变
    d = np.diff(cps)
    imax = int(np.argmax(np.abs(d)))
    print()
    print('=== 分段斜率（诊断核心）===')
    print('  前段(基线+进) %+.3f cps/s   退回段 %+.3f cps/s   复测段 %+.3f cps/s'
          % (k_pre, k_mid, k_post))
    if abs(k_pre) > 1e-9:
        print('  退回段斜率是前段的 %.0f 倍' % (k_mid / k_pre))
    print('  最大单点跃变: %.1fs -> %.1fs  %+.0f cps'
          % (t[imax], t[imax + 1], d[imax]))

    # ---------- 画图 ----------
    fig, axes = plt.subplots(2, 1, figsize=(12.5, 9.2),
                             gridspec_kw={'height_ratios': [2, 1]})
    colors = plt.cm.tab20(np.linspace(0, 1, max(len(segs), 2)))

    ax = axes[0]
    for i, s in enumerate(segs):
        tt = [r[0] for r in rows if r[1] == s['name']]
        cc = [r[2] for r in rows if r[1] == s['name']]
        ax.axvspan(s['t0'] - 3, s['t1'] + 3, color=colors[i], alpha=0.10)
        ax.plot(tt, cc, 'o-', color=colors[i], ms=4.5, lw=1.2, alpha=0.85,
                label='%s (%d, %.0f)' % (s['name'], s['n'], s['mean']))
        ax.text(s['mid'], max(cps) * 1.015, s['name'], ha='center',
                fontsize=8, color=colors[i])
    ax.plot(t, sm, '-', color='#111', lw=2.4, alpha=0.85,
            label='中位数滤波（去单点尖刺后的真实趋势）')
    ax.plot(t, pred_at(t), 'k--', lw=1.4, alpha=0.6,
            label='全局趋势 %.2f cps/s' % k)
    ax.axhline(base, color='gray', ls=':', lw=1.2, label='基线 %.0f' % base)
    ax.plot([t[imax + 1]], [cps[imax + 1]], 'v', color='#c00', ms=11,
            label='最大跃变 %+.0f cps' % d[imax])
    ax.set_ylabel('计数率 (cps)')
    ax.set_xlabel('自开始的时间 (s)')
    ax.set_title('手动狭缝标定 · 时间序列（黑粗线=去尖刺趋势；看它对得上"拧动"还是"漂移"）',
                 fontsize=12)
    ax.legend(fontsize=8, ncol=3, loc='lower left')
    ax.grid(alpha=0.25)
    ax.annotate('前段 %+.2f cps/s' % k_pre, xy=(60, max(cps)),
                fontsize=9, color='#1f4e79')
    ax.annotate('退回段 %+.2f cps/s' % k_mid,
                xy=(segs[-2]['t0'] + 2, min(cps) + 40), fontsize=9, color='#c00')
    ax.annotate('复测段 %+.2f cps/s' % k_post,
                xy=(segs[-1]['t0'] + 6, min(cps) + 10), fontsize=9, color='#2e7d32')

    ax = axes[1]
    xs = [s['mid'] for s in segs]
    ms = [s['mean'] for s in segs]
    es = [s['std'] for s in segs]
    ax.errorbar(xs, ms, yerr=es, fmt='o', capsize=4, ms=7, color='#1f4e79',
                ecolor='#888', lw=1.5, label='段均值 ± std')
    ax.plot(t, pred_at(t), 'k--', lw=1.6, alpha=0.75, label='全局趋势')
    ax.axhline(base, color='gray', ls=':', lw=1.2)
    for s in segs:
        pr = pred_at(s['mid'])
        ax.plot([s['mid'], s['mid']], [pr, s['mean']], '-', color='#c00',
                lw=2, alpha=0.8)
    ax.set_ylabel('段均值 (cps)')
    ax.set_xlabel('自开始的时间 (s)')
    ax.set_title('段均值 vs 趋势线（红竖线 = 该段偏离趋势的量 = 真实异常）',
                 fontsize=12)
    ax.legend(fontsize=9)
    ax.grid(alpha=0.25)

    plt.tight_layout()
    plt.savefig(out, dpi=140)
    print()
    print('图已保存: %s' % out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
