# -*- coding: utf-8 -*-
"""波长扫描结果出图 + 判读（学术出版取向）。

用法：
    python tools/plot_spectrum.py <spectrum_*.csv>              # 出 PNG，同名
    python tools/plot_spectrum.py <csv> <out.png>               # 指定输出
    python tools/plot_spectrum.py --latest                      # 自动找最新一个
    python tools/plot_spectrum.py <csv> --log                   # 纵轴用对数（弱信号段看得清）
    python tools/plot_spectrum.py <csv> --pdf                   # 额外出一份**矢量** PDF
    python tools/plot_spectrum.py <csv> --dpi 600               # 提高位图分辨率（默认 300）
    python tools/plot_spectrum.py <csv> --no-err                # 不画不确定度带

图分两联：
  · 上：cps vs 波长（原始 + 扣本底），带 **±1σ 计数统计不确定度**，标出峰位
  · 下：单 bin 峰值 vs 波长（与 SR430 面板 y=cnts 同口径，可人工对表复核）

为什么纵轴要有对数选项：200→800 nm 跨了光栅效率与 PMT 响应的巨大变化，
线性轴下 UV 段往往被压成一条平线 —— 对数轴才能同时看清强弱两端。

============================================================================
★ 为什么图上有"不确定度带"（2026-10-11 加）
============================================================================
光子计数是**随机过程**：同一条件下再测一次，得到的计数不一样。单个数据点
累计到 N 个计数时，它的统计不确定度是 √N（泊松分布），对应到计数率就是

        σ(cps) = √N / (nrec × window) = cps / √N

这不是"误差估计"，是**测量本身固有的分辨能力**。以前这张图只画一条线，
读者（包括三个月后的自己）会误以为线上每个点都是精确的 —— 实际
N=30 时相对不确定度是 18%，N=3000 时是 1.8%。带上 ±1σ，一眼就能看出
哪些起伏是真谱线、哪些只是统计涨落。

⚠️ 本文件是"光谱"（光强 vs 波长）。内部 AUX1 触发（模式 B）下时间轴无意义，
   这份数据不可用于任何时间分辨 / 寿命结论。
"""
import argparse
import glob
import io
import os
import re
import sys
import time

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import LogLocator, LogFormatter, NullFormatter

SNAP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        '现场验证_SR430快照')

# ★ 2026-10-22：命名规范收敛到 sp_paths（唯一来源）——DERIVED_SUFFIXES /
#   is_derived 替掉本文件里各写一行的硬编码排除（'_bins' not in c）。
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), 'py32'))
import sp_paths  # noqa: E402


def latest_spectrum(folder=None):
    """目录里最新的一份主数据谱线（按 mtime，不按文件名）。

    ★ 2026-10-24（P3）：以前按文件名字典序取最后一个 —— 文件名以
      `spectrum_<start>-<stop>nm...` 开头，字典序大的是"起始波长更大"，
      不是"更晚"：600-700 的旧文件会压过 200-800 的新文件。
    """
    d = folder or SNAP_DIR
    cands = [c for c in glob.glob(os.path.join(d, 'spectrum_*.csv'))
             if not sp_paths.is_derived(c)]
    return max(cands, key=os.path.getmtime) if cands else None

# ============================================================================
#  学术排版（2026-10-19 起改 Nature 取向，fun 要求"Arial + Nature 作图规范"）
#
#  ★ 字体：Arial（Nature 图表标准无衬线字体），中文回退微软雅黑。
#    matplotlib ≥3.6 的 font fallback：font.family **必须直接给 list**
#    （写 'sans-serif' 字符串不触发逐字形回退，实测中文全缺字形报
#    "Glyph missing from font(s) Arial"）。list 方式下 Arial 覆盖西文/数字/
#    希腊字母，中文字形由雅黑接管（3.11 实测 0 警告）。Arial 缺失退 DejaVu Sans。
#    ⚠ 历史坑（2026-10-11 衬线时期）：曾写 ['Times New Roman','SimSun'] 想
#    "西文 Times、中文回退宋体"，结果中文全方框——当时靠"宋体排最前"绕开。
# ============================================================================
ACADEMIC_RC = {
    'font.family': ['Arial', 'Microsoft YaHei', 'SimHei', 'DejaVu Sans'],
    'mathtext.fontset': 'dejavusans',
    'axes.unicode_minus': True,
    'font.size': 9,
    'axes.labelsize': 10,
    'axes.titlesize': 10.5,
    'xtick.labelsize': 8.5,
    'ytick.labelsize': 8.5,
    'legend.fontsize': 8.5,
    'axes.linewidth': 0.8,
    'lines.linewidth': 1.2,
    'xtick.direction': 'in',
    'ytick.direction': 'in',
    'xtick.top': True,
    'ytick.right': True,
    'xtick.major.size': 4,
    'ytick.major.size': 4,
    'xtick.minor.size': 2,
    'ytick.minor.size': 2,
    'xtick.minor.visible': True,
    'ytick.minor.visible': True,
    'savefig.dpi': 300,
    'figure.dpi': 100,
}
plt.rcParams.update(ACADEMIC_RC)

# 检出限：峰高于基线多少倍 σ 才算"真峰"（3σ 是通用检出限，5σ 才算确认）
SNR_DETECT = 3.0


def load(path):
    """读扫描 CSV。返回 (wls, cps, csub, pk, tot, nrec, sig, meta)

    tot  = 该点累计的总计数（泊松统计的 N）
    nrec = 每点记录条数
    sig  = 文件里带的 cps_sigma 列（2026-10-11 起写入）；旧文件没有 → nan，
           调用方会退回自己按泊松公式算。
    """
    wls, cps, csub, pk, tot, nrec, sig = [], [], [], [], [], [], []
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
                tot.append(float(p[3]) if len(p) > 3 and p[3] else 0.0)
                nrec.append(float(p[6]) if len(p) > 6 and p[6] else 1.0)
                sig.append(float(p[8]) if len(p) > 8 and p[8] else float('nan'))
            except (ValueError, IndexError):
                continue
    return (np.array(wls), np.array(cps), np.array(csub), np.array(pk),
            np.array(tot), np.array(nrec), np.array(sig), meta)


_SEG_HDR_RE = re.compile(r'^# \[段 \d+/\d+\]\s+([\d.]+)\s*→\s*([\d.]+)\s*nm')


def segment_bounds(meta, wls):
    """从 CSV 的 `# [段 i/N] 起 → 止 nm` 段头解析 [(start, stop), …]。

    ★ 2026-11-09：分段扫描的段间有空隙、步长也不同。出图必须按段切开 ——
      一条贯穿空隙的线会伪造"测过"的假象，且 1 nm 精扫窗在全范围里被压扁。
    没有段头时按大空隙（>10× 中位步长）推断；仍没有则返回 []（普通单段谱）。
    """
    out = []
    for line in meta:
        m = _SEG_HDR_RE.match(line)
        if m:
            out.append((float(m.group(1)), float(m.group(2))))
    if out:
        return out
    x = np.sort(np.asarray(wls, dtype=float))
    if len(x) < 3:
        return []
    d = np.diff(x)
    d = d[d > 0]
    if not len(d):
        return []
    med = float(np.median(d))
    cuts = np.where(d > max(10.0 * med, 0.5))[0]
    if not len(cuts):
        return []
    bounds = []
    start = float(x[0])
    for c in cuts:
        bounds.append((start, float(x[c])))
        start = float(x[c + 1])
    bounds.append((start, float(x[-1])))
    return bounds


def sigma_cps(cps, tot):
    """计数率的标准不确定度：σ = √N/(nrec·window) = cps/√N（泊松）。

    N=0 的点给 nan（画不出来，也不该当成 0 误差 —— 那是"没测到"，
    不是"测得极准"）。
    """
    n = np.maximum(np.asarray(tot, dtype=float), 0.0)
    with np.errstate(divide='ignore', invalid='ignore'):
        s = np.where(n > 0, np.asarray(cps, dtype=float) / np.sqrt(n), np.nan)
    return s


def cond_summary(meta):
    """从 CSV 头里挑出"决定这份数据能不能与别次比较"的那几项。

    学术图的图注里必须写清条件，否则图不可复用。这里做成图上的一行小字，
    免得图被单独拷走之后条件就丢了。
    """
    blob = '\n'.join(meta)
    out = []

    def grab(pat, lab, fmt='%s'):
        m = re.search(pat, blob)
        if m:
            out.append(lab + (fmt % m.group(1)))
    grab(r'HV=(-?[\d.]+)', 'HV ', '%s V')
    grab(r'slit=([\d.]+)', 'slit ', '%s um')
    grab(r'grating=(\d+)', 'grating ', '%s')
    grab(r'BWTH=(\d+)', 'BWTH ', '%s')
    grab(r'nrec=(\d+)', 'nrec ', '%s')
    grab(r'window=([\d.]+)', 'win ', '%s s')
    grab(r'bg_mode=(\w+)', 'bg ', '%s')
    return '  '.join(out)


# ============================================================================
#  --cal：Hg 波长标定汇总图（2026-10-19，fun 要 PPT 汇报用）
#
#  数据形态与 spectrum 不同：wlcal CSV 只有 (wavelength_nm, cps, bg_subtracted)
#  三列（没存 tot / bins），σ 按 meta 里的 window 现算：
#      N = cps × window（每点一次 read_once，nrec=1）→ σ = cps/√N = √(cps/window)
#
#  出两张图（PNG 300 dpi + 矢量 PDF）：
#    ① 三联峰形：每条标定线一格，两次运行叠放（复现性一眼可见），带 ±1σ 带
#    ② Δ-λ 标定曲线：三点 + 误差棒（复现半宽）+ 线性拟合 + 机械重复精度参考带
#
#  ⚠ 自动过滤"不可测"组：扣背景峰高 < CAL_SNR_FLOOR 的组跳过 —— 那在本机
#    噪声底（~90 cps）之下，是统计涨落不是谱线（2026-10-19 实测：Hg 296.73 /
#    334.15 即如此，0.1 nm 细扫全段扣背景为负 + 宽扫整段平坦，双重确认）。
# ============================================================================
CAL_SNR_FLOOR = 100.0     # 扣背景峰高下限（cps）：低于此视为本链路不可测


def _cal_groups():
    """SNAP_DIR/wlcal_*.csv → {标称波长: [文件路径按时间序, ...]}"""
    groups = {}
    for p in sorted(glob.glob(os.path.join(SNAP_DIR, 'wlcal_*.csv'))):
        with io.open(p, encoding='utf-8') as f:
            head = []
            for line in f:
                if line.startswith('#'):
                    head.append(line)
                else:
                    break
        m = re.search(r'nominal=([\d.]+)', ''.join(head))
        if m:
            groups.setdefault(float(m.group(1)), []).append(p)
    return groups


def _cal_peak_info(path):
    """从 wlcal CSV meta 抓 (峰位, delta, trusted)"""
    with io.open(path, encoding='utf-8') as f:
        blob = ''.join(l for l in f if l.startswith('#'))
    # ★ 2026-10-19 修：delta_nm 由 '%.4f' 写成（'%+.4f' 带正负号），字符类
    #   必须含 '+' —— 原写法 [\-\d.]+ 丢正号 ⇒ 正的 Δ 全解析成 None，
    #   546.07 两次皆正被整组跳过、"均值"只剩负值幸存（图上全错）。
    pk = re.search(r'peak_nm=([+-]?[\d.]+)', blob)
    dl = re.search(r'delta_nm=([+-]?[\d.]+)', blob)
    tr = re.search(r'trusted=(\d)', blob)
    return (float(pk.group(1)) if pk else None,
            float(dl.group(1)) if dl else None,
            bool(int(tr.group(1))) if tr else False)


def _wl_txt(wl, step):
    """波长标记的有效数字跟着步长走（测量值表示规范）：
    步长 1 nm → 标整数（365 nm）；0.1 nm → 两位小数（253.65 nm）；更细 → 三位。
    ★ 铁律（2026-10-11）：步长决定峰位能标多准，写 365.0 nm 而步长 1 nm
      属于虚假精度；反之 253.650 nm 而步长 0.1 nm 是噪音位数。"""
    if step >= 1:
        return u'%.0f nm' % wl
    if step >= 0.1:
        return u'%.2f nm' % wl
    return u'%.3f nm' % wl


def plot_cal(out_dir=None):
    out_dir = out_dir or SNAP_DIR
    groups = _cal_groups()
    if not groups:
        print(u'[x] 没找到 wlcal_*.csv（在 %s）' % SNAP_DIR)
        return 1
    usable, skipped = [], []
    for center in sorted(groups):
        files = groups[center][-2:]            # 每组取最新 2 次
        wls, cps, csub, pk, tot, nrec, sig_f, meta = load(files[-1])
        peak_h = float(np.nanmax(csub)) if len(csub) else 0.0
        if peak_h < CAL_SNR_FLOOR:
            skipped.append((center, peak_h))
            continue
        usable.append((center, files))
    for c, h in skipped:
        print(u'[跳过] Hg %.2f nm：扣背景峰高仅 %.0f cps（< %.0f，本机噪声底量级）'
              u' —— 本链路不可测，不入图' % (c, h, CAL_SNR_FLOOR))
    if not usable:
        print(u'[x] 没有可入图的标定数据')
        return 1

    stamp = time.strftime('%Y%m%d')
    # 三张图共用的脚注：只留条件关键项，不写说教（图被拷走条件不丢即可）
    foot_cal = (u'HV -1000 V（Local 面板登记）｜入缝 10 um｜光栅 1｜步长 0.1 nm'
                u'｜灰线 = 原始计数，彩线 = 扣背景｜%s' % stamp)

    # ---------- 图 1：三联峰形 ----------
    n = len(usable)
    fig, axes = plt.subplots(n, 1, figsize=(7.0, 2.3 * n), sharex=False)
    if n == 1:
        axes = [axes]
    for ax, (center, files) in zip(axes, usable):
        runs = []
        for p in files:
            wls, cps, csub, pk, tot, nrec, sig_f, meta = load(p)
            peak_nm, delta, trusted = _cal_peak_info(p)
            runs.append(dict(wls=wls, cps=cps, csub=csub,
                             peak_nm=peak_nm, delta=delta))
        cols = ['#1f6feb', '#d1242f']
        # 图例标全：每条线都有归属（原始计数 / 两次扣背景）
        ax.plot(runs[0]['wls'], runs[0]['cps'], '-', lw=0.7, color='#c8cfd8', zorder=2,
                label=u'原始计数（第 1 次）')
        for i, r in enumerate(runs):
            ax.plot(r['wls'], r['csub'], '-', lw=1.2, color=cols[i % 2], zorder=4,
                    label=u'第 %d 次（扣背景）' % (i + 1))
        deltas = [r['delta'] for r in runs if r['delta'] is not None]
        d_mean = float(np.mean(deltas)) if deltas else float('nan')
        d_half = float((max(deltas) - min(deltas)) / 2.0) if len(deltas) > 1 else 0.0
        ax.set_title(u'Hg %.2f nm　Δ = %+.3f ± %.3f nm'
                     % (center, d_mean, d_half), fontsize=10.5, loc='left')
        ax.set_ylabel(u'计数率 (cps)')
        ax.legend(frameon=False, loc='upper right', fontsize=8, ncol=1,
                  handlelength=1.6)
        ax.set_xlim(center - 2.25, center + 2.25)
    axes[-1].set_xlabel(u'波长 (nm)')
    fig.tight_layout(rect=(0.0, 0.032, 1.0, 1.0))
    fig.text(0.5, 0.006, foot_cal, ha='center', va='bottom',
             fontsize=6.5, color='#666666')
    p1 = os.path.join(out_dir, u'Hg标定_峰形三联图_%s.png' % stamp)
    fig.savefig(p1, dpi=300)
    fig.savefig(os.path.splitext(p1)[0] + '.pdf')
    plt.close(fig)
    print(u'[ok] 图: %s（+ .pdf）' % p1)

    # ---------- 图 2：Δ-λ 标定曲线 ----------
    xs, ys, es = [], [], []
    for center, files in usable:
        deltas = []
        for p in files:
            _pk, d, _tr = _cal_peak_info(p)
            if d is not None:
                deltas.append(d)
        if not deltas:
            continue
        xs.append(center)
        ys.append(float(np.mean(deltas)))
        es.append(float((max(deltas) - min(deltas)) / 2.0) if len(deltas) > 1 else 0.0)
    order = np.argsort(xs)
    xs = np.asarray(xs)[order]
    ys = np.asarray(ys)[order]
    es = np.asarray(es)[order]

    fig2, ax = plt.subplots(figsize=(7.0, 4.0))
    ax.axhline(0, color='#8b949e', lw=0.8, zorder=1)
    b = a = None
    if len(xs) >= 2:
        b, a = np.polyfit(xs, ys, 1)
        xx = np.linspace(xs.min() - 12, xs.max() + 12, 50)
        ax.plot(xx, a + b * xx, '--', color='#bf8700', lw=1.2, zorder=3,
                label=u'线性拟合')
    ax.plot(xs, ys, 'o', color='#1f6feb', ms=6, zorder=5, label=u'实测 Δ')
    # 标签统一排版：三点一律放在数据点**正下方**（垂直位置一致、水平居中），
    #   细引线连接；拟合线自左下向右上，点下方的区域天然不压线
    #   （轴范围 240–590 / -0.020–0.082 保证最右点标签不出界）。
    for x, y, e in zip(xs, ys, es):
        ax.annotate(u'%+.3f ± %.3f' % (y, e), (x, y), textcoords='offset points',
                    xytext=(0, -20), ha='center', va='top', fontsize=8.5,
                    color='#1f3860',
                    arrowprops=dict(arrowstyle='-', color='#8b949e', lw=0.5,
                                    shrinkA=0, shrinkB=3))
    if b is not None:
        ax.text(0.985, 0.05, u'Δ = %.1e·λ %+.3f' % (b, a), transform=ax.transAxes,
                ha='right', va='bottom', fontsize=8.5, color='#8a6d1a')
    ax.set_xlim(240, 590)
    ax.set_ylim(-0.020, 0.082)
    ax.set_xlabel(u'标称谱线波长 (nm)')
    ax.set_ylabel(u'波长偏差 Δ (nm)')
    ax.set_title(u'Hg 灯波长标定（光栅 1）', loc='left')
    ax.legend(frameon=False, loc='upper left', fontsize=8.5, handlelength=1.6)
    fig2.tight_layout(rect=(0.0, 0.045, 1.0, 1.0))
    fig2.text(0.5, 0.008, foot_cal + u'｜Δ = 实测峰位 - 标称值',
              ha='center', va='bottom', fontsize=6.5, color='#666666')
    p2 = os.path.join(out_dir, u'Hg标定_Delta-lambda曲线_%s.png' % stamp)
    fig2.savefig(p2, dpi=300)
    fig2.savefig(os.path.splitext(p2)[0] + '.pdf')
    plt.close(fig2)
    print(u'[ok] 图: %s（+ .pdf）' % p2)

    # ---------- 图 3：最新宽扫（单联对数轴，与上两张同风格）----------
    # ★ 2026-12-01：**必须按 mtime，不能按文件名字典序**。
    #   文件名以起止波长开头（`spectrum_200-1000nm_..._20261022112443.csv`），
    #   字典序排的是"起始波长"不是"时间"。实测 606 个主数据文件里：
    #     字典序最后 = spectrum_806-814nm_..._20261029（10-29 的窄扫）
    #     真正最新   = spectrum_364.8-365.8nm_..._20261120（11-20 的窄扫）
    #   ⇒ 报告里的"最新宽扫"会拿 22 天前的数据顶上。
    #   同一坑 2026-10-24 已在 `latest_spectrum()` 修过（改成 max(key=mtime)），
    #   这里是漏改的第二处 —— 现在直接复用那个函数，不再留第二份实现。
    _latest = latest_spectrum()
    if _latest:
        wls, cps, csub, pk, tot, nrec, sig_f, meta = load(_latest)
        if len(wls) >= 2:
            i_pk = int(np.argmax(cps))
            _stp = float(np.median(np.diff(wls)))
            fig3, ax = plt.subplots(figsize=(7.0, 3.4))
            ax.plot(wls, cps, '-', lw=1.2, color='#1f6feb', zorder=4)
            # 纵轴规范（fun 2026-10-19）：对数轴只标 10 的整数次幂（10^1/10^2/10^3），
            #   2~9 的次刻度只画线不标数 —— 默认 LogFormatter 会把 60/200/600 混成
            #   "6×10¹、2×10²" 与 minor 的 "6×2" 式标签，刻度带不工整。
            ax.set_yscale('log')
            ax.yaxis.set_major_locator(LogLocator(base=10.0, subs=(1.0,)))
            ax.yaxis.set_minor_locator(LogLocator(base=10.0, subs=tuple(range(2, 10))))
            ax.yaxis.set_major_formatter(LogFormatter(base=10.0, labelOnlyBase=False))
            ax.yaxis.set_minor_formatter(NullFormatter())
            ax.set_ylim(40, 1000)
            ax.axvline(wls[i_pk], color='#d1242f', ls='--', lw=0.9, alpha=0.75,
                       zorder=3)
            # 波长标记有效数字跟步长走（1 nm 步长 → 标整数）；附峰高把峰"画清楚"
            ax.annotate(u'%s（%.0f cps）' % (_wl_txt(wls[i_pk], _stp), cps[i_pk]),
                        (wls[i_pk], cps[i_pk]), textcoords='offset points',
                        xytext=(10, -2), fontsize=9, color='#d1242f')
            ax.set_xlabel(u'波长 (nm)')
            ax.set_ylabel(u'计数率 (cps)')
            _rng = (u'%d–%d nm' % (round(wls.min()), round(wls.max()))
                    if wls.min() < wls.max() - 1 else u'%.0f nm 附近' % wls.min())
            ax.set_title(u'Hg 灯宽扫光谱（%s，步长 %.2g nm）' % (_rng, _stp), loc='left')
            fig3.tight_layout(rect=(0.0, 0.05, 1.0, 1.0))
            fig3.text(0.5, 0.008,
                      u'HV -1000 V（Local 面板登记）｜入缝 10 um｜光栅 1｜'
                      u'对数纵轴｜%s' % stamp,
                      ha='center', va='bottom', fontsize=6.5, color='#666666')
            p3 = os.path.join(out_dir, u'Hg标定_宽扫光谱_%s.png' % stamp)
            fig3.savefig(p3, dpi=300)
            fig3.savefig(os.path.splitext(p3)[0] + '.pdf')
            plt.close(fig3)
            print(u'[ok] 图: %s（+ .pdf）' % p3)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('csv', nargs='?', help='扫描 CSV 路径')
    ap.add_argument('out', nargs='?', help='输出 PNG 路径')
    ap.add_argument('--latest', action='store_true', help='自动取最新一个 spectrum_*.csv')
    ap.add_argument('--log', action='store_true', help='纵轴用对数')
    ap.add_argument('--pdf', action='store_true', help='额外出一份矢量 PDF（投稿用）')
    ap.add_argument('--dpi', type=int, default=300, help='位图分辨率（默认 300）')
    ap.add_argument('--no-err', action='store_true', help='不画 ±1 sigma 不确定度带')
    ap.add_argument('--cal', action='store_true',
                    help='Hg 标定汇总：分组 SNAP_DIR/wlcal_*.csv（每组最新 2 次），'
                         '出三联峰形图 + Δ-λ 标定曲线（PPT 汇报用）')
    ap.add_argument('--cal-out', help='--cal 输出目录（默认 SNAP_DIR）')
    ap.add_argument('--facets', action='store_true',
                    help='分段扫描：每段一张子图（抓带head/峰细节用）')
    args = ap.parse_args()

    if args.cal:
        return plot_cal(args.cal_out)

    path = args.csv
    if args.latest or not path:
        path = latest_spectrum()
        if not path:
            print('[x] 没找到 spectrum_*.csv（在 %s）' % SNAP_DIR)
            return 1
        print('自动选择: %s' % path)

    if not os.path.exists(path):
        print('[x] 文件不存在: %s' % path)
        return 1

    wls, cps, csub, pk, tot, nrec, sig_f, meta = load(path)
    if len(wls) < 2:
        print('[x] 有效数据点太少（%d）' % len(wls))
        return 1
    # 优先用数据文件里自带的不确定度列；旧文件（没有这一列）就按泊松公式现算。
    use_file_sig = np.any(np.isfinite(sig_f))

    # ★ 2026-11-09：分段扫描按段切开（段头优先；无段头按大空隙推断）
    _bounds = segment_bounds(meta, wls)
    groups = []
    for _a, _b in _bounds:
        _m = (wls >= _a - 1e-6) & (wls <= _b + 1e-6)
        if int(_m.sum()) >= 2:
            groups.append((_m, (_a, _b)))
    if not groups:
        groups = [(np.ones(len(wls), dtype=bool),
                   (float(wls.min()), float(wls.max())))]
    _segmented = len(groups) > 1

    # ---- 峰位：用扣本底后的曲线，且排除边界点（边界峰不可信）----
    y = csub - np.nanmin(csub) if np.all(np.isfinite(csub)) else csub
    i_pk = int(np.argmax(y))
    in_range = 0 < i_pk < len(wls) - 1
    peak_nm = wls[i_pk]
    peak_v = csub[i_pk]

    # ★ 显著性（2026-10-11）：最强起伏是不是**真谱线**，不能只凭"它是最大值"。
    #   判据：峰高于基线中位数的幅度 ÷ 该点的统计不确定度 ≥ SNR_DETECT(3σ)。
    #   不满足就明确说"未检出显著峰"，而不是报一个噪声尖峰当结果。
    sig = sig_f if use_file_sig else sigma_cps(csub, tot)
    sig_typ = float(np.nanmedian(sig)) if np.any(np.isfinite(sig)) else 0.0
    base = float(np.nanmedian(csub))
    snr = ((peak_v - base) / sig_typ) if sig_typ > 0 else float('inf')
    peak_ok = bool(in_range and snr >= SNR_DETECT)

    # ★ 峰位不确定度（2026-10-11）：峰位受**步长**限制，不是无限精确。
    #   以前直接打印 "%.2f nm"，步长 2 nm 时这等于宣称 0.01 nm 的精度 ——
    #   那是虚假精度。峰位不确定度取半个步长，有效数字也跟着步长走。
    # ★ 2026-11-09：步长只在**段内**取（跨段既有 0.1/1 nm 不同步长，也有空隙；
    #   对全数组取 diff 会把段间跳步当成"步长"）。
    _diffs = []
    for _m, _jb in groups:
        _w = wls[_m]
        if len(_w) >= 2:
            _diffs.extend(np.abs(np.diff(_w)).tolist())
    step = float(np.median(_diffs)) if _diffs else 0.0
    peak_u = step / 2.0 if step > 0 else float('nan')
    _dec = max(0, int(round(-np.log10(step)))) if step > 0 else 2

    # ★ 2026-10-22：命名规范（方案第五章）——出版级图统一 `<stem>_光谱图.png`，
    #   与 GUI 导出的 `_曲线/_摘要/_excel` 同一套部件后缀（sp_paths 白名单）。
    out = args.out or os.path.splitext(path)[0] + u'_光谱图.png'
    # ★ 2026-11-09：--facets —— 分段扫描每段一张子图（段间空隙/步长不同，分开看）
    if args.facets and _segmented:
        _n = len(groups)
        _ncols = 2 if _n > 6 else 1
        _nrows = int(np.ceil(_n / float(_ncols)))
        _fig, _axes = plt.subplots(_nrows, _ncols,
                                   figsize=(7.0, 1.9 * _nrows), squeeze=False)
        for _k, (_m, (_a, _b)) in enumerate(groups):
            _ax = _axes[_k // _ncols][_k % _ncols]
            _ax.plot(wls[_m], cps[_m], '-', lw=0.8, color='#9aa5b1',
                     label='原始')
            _ax.plot(wls[_m], csub[_m], '-', lw=1.3, color='#1f6feb',
                     label='扣本底')
            _i = int(np.argmax(csub[_m]))
            _ax.plot([wls[_m][_i]], [csub[_m][_i]], 'v',
                     color='#d1242f', ms=5)
            _ax.set_title(u'段 %d：%.2f–%.2f nm' % (_k + 1, _a, _b),
                          fontsize=8, loc='left')
            _ax.tick_params(labelsize=7)
            _ax.set_ylabel(u'cps', fontsize=7)
        for _k in range(_n, _nrows * _ncols):
            _axes[_k // _ncols][_k % _ncols].axis('off')
        _foot = cond_summary(meta)
        _foot = (_foot + ('\n' if _foot else '')) + os.path.basename(path)
        _fig.tight_layout(rect=(0.0, 0.05, 1.0, 1.0))
        _fig.text(0.5, 0.01, _foot, ha='center', va='bottom',
                  fontsize=6, color='#444444', linespacing=1.3)
        _fig.savefig(out, dpi=args.dpi)
        print(u'[ok] 分段图: %s（%d 段）' % (out, _n))
        if args.pdf:
            _fig.savefig(os.path.splitext(out)[0] + '.pdf')
        plt.close(_fig)
        return 0
    # 双栏期刊正文宽约 7 in；两联 3:1
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.0, 5.6), sharex=True,
                                   gridspec_kw={'height_ratios': [3, 1]})

    # ---- 上联：计数率 ----
    #   ⚠ 误差带**最后**画（zorder=1 保证压在最下层），这样图例里
    #     "原始 / 扣本底 / ±1σ" 的顺序才是数据在前、带宽在后 ——
    #     反过来（带宽排第一）会让人以为主结果是那个带。
    # ★ 2026-11-09：按段画 —— 段间空隙**不连线**（一条贯穿空隙的线会伪造
    #   "测过"的假象）；图例只由第一段提供，避免重复条目。
    for _k, (_m, _jb) in enumerate(groups):
        ax1.plot(wls[_m], cps[_m], '-', lw=1.0, color='#9aa5b1',
                 label=('原始 cps' if _k == 0 else None), zorder=3)
        ax1.plot(wls[_m], csub[_m], '-', lw=1.6, color='#1f6feb',
                 label=(u'扣暗本底' if _k == 0 else None), zorder=4)
        if not args.no_err and np.any(np.isfinite(sig)):
            lo = csub - sig
            hi = csub + sig
            if args.log:
                lo = np.where(lo > 0, lo, np.nan)      # 对数轴下界不能 ≤0
            ax1.fill_between(wls[_m], lo[_m], hi[_m], color='#1f6feb',
                             alpha=0.28, lw=0, zorder=1,
                             label=(u'±1σ（计数统计）' if _k == 0 else None))
    if peak_ok:
        ax1.axvline(peak_nm, color='#d1242f', ls='--', lw=1, alpha=0.7)
        ax1.plot([peak_nm], [peak_v], 'v', color='#d1242f', ms=8, zorder=5)
        # 峰位一定在**最高处**（它就是最大值），所以标注只能往**下**走，
        # 否则必然顶出坐标框、和上面的内容打架（2026-10-11 实测）。
        # 再按峰在左半/右半决定文字往哪边偏，避免盖住峰两侧的曲线。
        _mid = (float(wls.min()) + float(wls.max())) / 2.0
        _right = peak_nm <= _mid
        ax1.annotate('%.*f nm' % (_dec, peak_nm),
                     xy=(peak_nm, peak_v),
                     xytext=(16 if _right else -16, -26),
                     textcoords='offset points', fontsize=9, color='#d1242f',
                     ha='left' if _right else 'right',
                     arrowprops=dict(arrowstyle='->', color='#d1242f', lw=0.8,
                                     shrinkA=0, shrinkB=2))
    # ★ 2026-10-24（P3）：**含 $...$ 的字符串里中文会缺字形** —— matplotlib 把
    #   整条带数学定界符的文本交给数学字体（DejaVu），CJK 不在其中，图上是方框。
    #   这些标签改用 Unicode 符号（± σ λ），走 font.family 的中文回退，0 警告。
    ax1.set_ylabel(u'计数率 (counts/s)')
    if args.log:
        ax1.set_yscale('log')
    ax1.legend(frameon=False, loc='best')

    # ⚠ 不把文件名塞进标题（2026-10-11）：
    #   文件名很长，横在顶上会和"峰位标注"撞在一起（峰往往就在最高处），
    #   而且学术图本来就不该用文件名当标题 —— 图题在图注里写。
    #   文件名与测量条件一起放到图脚的脚注。
    # ⚠ 峰位落在边界是**结论不可信**级别的事，必须仍然显眼：放图内红字。
    if not in_range:
        ax1.text(0.012, 0.97, '峰位落在边界，不可信', transform=ax1.transAxes,
                 ha='left', va='top', fontsize=9, color='#d1242f')

    # ---- 下联：单 bin 峰值（按段画，不跨空隙连线）----
    for _m, _jb in groups:
        ax2.plot(wls[_m], pk[_m], '-', lw=1.3, color='#8250df')
    ax2.set_xlabel(u'波长 λ (nm)')
    ax2.set_ylabel(u'单 bin 峰值 (counts)')
    if args.log:
        ax2.set_yscale('log')

    # ---- 光栅切换台阶提示：相邻点比值突变（只在段内判，段间跳步不算）----
    for _m, _jb in groups:
        _c = csub[_m]
        _w = wls[_m]
        if len(_c) <= 3:
            continue
        with np.errstate(divide='ignore', invalid='ignore'):
            ratio = _c[1:] / np.maximum(_c[:-1], 1e-9)
        jump = np.where((ratio > 3) | (ratio < 1 / 3.0))[0]
        for j in jump[:3]:
            if 0 < j + 1 < len(_w):
                ax1.axvline(_w[j + 1], color='#bf8700', ls=':', lw=0.8, alpha=0.6)

    # ---- 图脚脚注：测量条件 + 数据文件（图被单独拷走后条件不能跟着丢）----
    #   rect 给底部留出空间，脚注才不会压到 x 轴标签。
    _foot = cond_summary(meta)
    _foot = (_foot + ('\n' if _foot else '')) + os.path.basename(path)
    fig.tight_layout(rect=(0.0, 0.055, 1.0, 1.0))
    fig.text(0.5, 0.012, _foot, ha='center', va='bottom',
             fontsize=6.5, color='#444444', linespacing=1.4)

    fig.savefig(out, dpi=args.dpi)
    print(u'[ok] 图: %s  (%d dpi)' % (out, args.dpi))
    if args.pdf:
        pdf = os.path.splitext(out)[0] + '.pdf'
        fig.savefig(pdf)                 # 矢量：投稿/排版不失真
        print(u'[ok] 矢量图: %s' % pdf)
    plt.close(fig)

    print()
    print(u' ── 数据概况 ──')
    print(u'  点数        : %d' % len(wls))
    print(u'  波长范围    : %.2f → %.2f nm' % (wls.min(), wls.max()))
    print(u'  步长        : %.4f nm' % step)
    print(u'  cps 范围    : %.1f → %.1f' % (cps.min(), cps.max()))
    print(u'  典型 1σ     : %.1f cps（计数统计，中位）' % sig_typ)
    if peak_ok:
        print(u'  峰位        : %.*f ± %.*f nm  @ %.1f cps（扣本底）'
              % (_dec, peak_nm, _dec, peak_u, peak_v))
        print(u'  峰显著性    : %.1f sigma（≥%.0f 视为检出）' % (snr, SNR_DETECT))
    else:
        print(u'  峰位        : 未检出显著峰 —— 最强起伏仅 %.1f sigma'
              u'（<%.0f，属统计涨落），最强点 %.2f nm'
              % (snr, SNR_DETECT, peak_nm))
    print(u'  注：峰位不确定度取半个步长（%.4f nm）—— 步长决定了峰位能定多准，'
          u'不是无限精确。' % step)
    for m in meta:
        if 'bg=' in m or 'start=' in m:
            print('  %s' % m.strip('# ').strip())
    print()
    print(u' 判读提示：')
    print(u'  · 曲线整体单调下滑 → 光栅效率/PMT 响应的正常色散，不是光路坏了')
    print(u'  · 某处突然掉很多再恢复 → 那里可能跨了光栅闪耀区或存在滤光片边界')
    print(u'  · 起伏是否可信：看它有没有明显高出 ±1σ 带 —— 带内的起伏是统计涨落')
    print(u'  · 要压低噪声：加 nrec（重复次数）比拉长窗口更有效（σ ∝ 1/√N）')
    print(u'  · 要精扫某个窗口：用 scan:start=..,stop=..,step=0.1,nrec=5 重扫那一小段')
    return 0


if __name__ == '__main__':
    sys.exit(main())
