# -*- coding: utf-8 -*-
"""出图：与表同源、必带 ±1σ、字体与版式沿用既有学术规范。

只从 DataObject 取数，不读文件；无 σ 时不出误差带并在图上注明，
避免"看起来像有不确定度"的误导。
"""
import os

# Arial + Nature 取向（与 tools/plot_spectrum.py 同一口径）
RC = {
    # Arial 优先；中文按字形逐字回退（matplotlib 3.6+ 的字体回退）
    'font.family': ['Arial', 'Microsoft YaHei', 'DejaVu Sans'],
    'axes.unicode_minus': False,
    'font.size': 8,
    'axes.linewidth': 0.8,
    'xtick.direction': 'in',
    'ytick.direction': 'in',
    'xtick.top': True,
    'ytick.right': True,
    'legend.frameon': False,
    'figure.dpi': 120,
}


def _breaks(x):
    """采样网格断裂处：返回断了的位置（用中位步长的 3 倍判，不写死阈值）。

    缺测段与跨光栅段都靠这里断开折线——否则图会把两段连成一条"连续谱"，
    这是最容易骗过眼睛、也最容易写进论文的错。
    """
    diffs = [x[i + 1] - x[i] for i in range(len(x) - 1)]
    pos = sorted(d for d in diffs if d > 0)
    if not pos:
        return []
    step = pos[len(pos) // 2]
    return [i for i, d in enumerate(diffs) if d > step * 3]


def _split(values, cuts, pad=None):
    """在断点处插入 pad（折线用 None，误差带用 NaN），不改动原数组。"""
    out, start = [], 0
    for i in cuts:
        out.extend(values[start:i + 1])
        out.append(pad)
        start = i + 1
    out.extend(values[start:])
    return out


def render(obj, out_path, title='', xlabel=None, ylabel=None,
           measure=None, annotate=None, sigma_band=True, labels=None):
    """画一条或多条测量曲线的 ±1σ 带；返回 (png, pdf) 路径。"""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    if not obj.axes or not obj.measures:
        raise ValueError('对象没有可绘制的数据')
    ax0 = obj.axes[0]
    x = ax0.values
    picks = [m for m in obj.measures if measure is None or m.name == measure]
    cuts = _breaks(x)

    with plt.rc_context(RC):
        fig, ax = plt.subplots(figsize=(3.4, 2.6))
        labels = labels or {}
        for lo, hi in (ax0.missing_intervals or []):
            if lo is None or hi is None:
                continue
            ax.axvspan(lo, hi, color='0.88', alpha=0.55, linewidth=0, zorder=0)
            ax.annotate(u'缺测', xy=((lo + hi) / 2.0, 1.0),
                        xycoords=('data', 'axes fraction'),
                        xytext=(0, -9), textcoords='offset points',
                        ha='center', va='top', fontsize=6, color='0.35')
        xs = _split(x, cuts, float('nan'))
        for m in picks:
            if m.sigma and sigma_band:
                lo = _split([v - s for v, s in zip(m.values, m.sigma)], cuts,
                            float('nan'))
                hi = _split([v + s for v, s in zip(m.values, m.sigma)], cuts,
                            float('nan'))
                ax.fill_between(xs, lo, hi, color='0.6', alpha=0.35, linewidth=0)
            ax.plot(xs, _split(m.values, cuts), linewidth=0.9,
                    label=labels.get(m.name, m.name) if len(picks) > 1 else None)
        ax.set_xlabel(xlabel or ('%s / %s' % (ax0.quantity, ax0.unit)).strip(' /'))
        ax.set_ylabel(ylabel or ('%s / %s' % (picks[0].quantity,
                                               picks[0].unit)).strip(' /'))
        if title:
            ax.set_title(title, fontsize=8)
        if annotate:
            top = max(max(m.values) for m in picks) or 1.0
            for note in annotate:
                above = note['y'] < 0.85 * top
                ax.annotate(note['text'], xy=(note['x'], note['y']),
                            xytext=(0, 7 if above else -12),
                            textcoords='offset points', fontsize=6.5,
                            ha='center', va='bottom' if above else 'top')
        if len(picks) > 1:
            ax.legend(fontsize=6.5, loc='upper right')
        if not any(m.sigma for m in picks):
            ax.text(0.01, 0.98, u'无不确定度数据（不画误差带）',
                    transform=ax.transAxes, va='top', fontsize=6, color='0.4')
        fig.tight_layout()
        stem, ext = os.path.splitext(out_path)
        png = out_path if ext.lower() == '.png' else stem + '.png'
        pdf = stem + '.pdf'
        fig.savefig(png)
        fig.savefig(pdf)
        plt.close(fig)
    return png, pdf
