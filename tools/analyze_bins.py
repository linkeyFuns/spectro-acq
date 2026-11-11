# -*- coding: utf-8 -*-
"""λ×t 门控分析：从 `spectrum_*_bins.csv` 算时间窗积分谱。

背景
----
`scan:...,save_bins=1` 会把每个波长的 1024 个 bin 存成
`wl_nm,bin0,...,bin1023` 的矩阵（`*_bins.csv`）。默认的 `cps` 是整条
记录求和；做时间分辨/门控 OES 时，真正要的是：

    cps_gated = (门内计数 - 背景计数×门宽/背景宽) / (门宽 × nrec)

本工具只读 `_bins.csv`，不连仪器、不需要 numpy/matplotlib，输出：
  · `<stem>_gate.csv`  每个波长的门控计数/净计数/cps/σ
  · `<stem>_gate.html` （可选）λ×t 热图 + 门控谱，纯 SVG

用法
----
  py32\\python.exe tools\\analyze_bins.py 现场验证_SR430快照\\spectrum_xxx_bins.csv ^
      --gate 0.2:1.0 --unit ms --bg 2.0:3.0 --html

  # 不扣背景、整条记录
  py32\\python.exe tools\\analyze_bins.py xxx_bins.csv

  # 离线自测
  py32\\python.exe tools\\analyze_bins.py --selftest

时间轴约定
----------
bin#k 覆盖 [k×T_BIN, (k+1)×T_BIN)；门控按 **bin 中心** 是否落在
[start, end) 内选 bin。SR430 的触发→首 bin 插入延迟是 45 ns，但那是
硬件固定延迟，门控通常只关心相对时间，所以本工具默认不加 45 ns；
需要绝对时间时用 `--add-insertion-delay` 把 45 ns 加到时间轴上。
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import math
import os
import re
import sys
import tempfile

# 与 py32/sp_worker.py 的 BIN_WIDTH 同源；本工具要能被 64 位 Python 跑，
# 所以不 import sp_worker（那个模块是 32 位后端用的）。
BIN_WIDTH = {
    0: 5e-9, 1: 40e-9, 2: 80e-9, 3: 160e-9, 4: 320e-9, 5: 640e-9,
    6: 1.28e-6, 7: 2.56e-6, 8: 5.12e-6, 9: 10.24e-6, 10: 20.48e-6,
    11: 40.96e-6, 12: 81.92e-6, 13: 163.84e-6, 14: 327.68e-6,
    15: 655.36e-6, 16: 1.31072e-3, 17: 2.62144e-3, 18: 5.24288e-3,
    19: 10.48576e-3,
}

INSERTION_DELAY_S = 45e-9

_UNIT = {'ns': 1e-9, 'us': 1e-6, 'µs': 1e-6, 'ms': 1e-3, 's': 1.0}


def _parse_window(text, unit):
    """'0.2:1.0' + 'ms' → (0.0002, 0.001)；None/空 → None。"""
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    if s.lower() in ('all', 'full', '*'):  # 整条记录
        return None
    parts = s.replace('，', ',').replace('：', ':').split(':')
    if len(parts) != 2:
        raise ValueError('时间窗要写成 start:end（收到 %r）' % text)
    scale = _UNIT.get(str(unit or 'ns').strip().lower())
    if scale is None:
        raise ValueError('不认识的单位 %r（可用 ns/us/µs/ms/s）' % unit)
    try:
        a, b = float(parts[0]) * scale, float(parts[1]) * scale
    except ValueError:
        raise ValueError('时间窗不是数字：%r' % text)
    if not (math.isfinite(a) and math.isfinite(b)) or b <= a:
        raise ValueError('时间窗必须 start < end（收到 %r）' % text)
    return a, b


def _parse_meta(lines):
    """从 `#` 头里取 BWTH / T_BIN。"""
    bwth = None
    t_bin = None
    for ln in lines:
        m = re.search(r'\bBWTH=(\d+)\b', ln)
        if m and bwth is None:
            bwth = int(m.group(1))
        m = re.search(r'T_BIN\s*=\s*k\s*[×x*]\s*([0-9.eE+\-]+)\s*s', ln)
        if m and t_bin is None:
            t_bin = float(m.group(1))
        if t_bin is None:
            m = re.search(r'\bT_BIN=([0-9.eE+\-]+)s', ln)
            if m:
                t_bin = float(m.group(1))
    if t_bin is None and bwth is not None:
        t_bin = BIN_WIDTH.get(bwth)
    return bwth, t_bin


def _read_nrec(bins_path):
    """从同名主 CSV 头里读 nrec；读不到返回 None。"""
    main = bins_path[:-len('_bins.csv')] + '.csv' \
        if bins_path.endswith('_bins.csv') else ''
    if not main or not os.path.isfile(main):
        return None
    try:
        with io.open(main, 'r', encoding='utf-8', errors='replace') as f:
            for _ in range(40):
                ln = f.readline()
                if not ln:
                    break
                m = re.search(r'\bnrec=(\d+)', ln)
                if m:
                    return int(m.group(1))
    except OSError:
        pass
    return None


def read_bins(path, t_bin_override=None, nrec_override=None):
    """读 `_bins.csv` → dict(t_bin, nrec, bwth, wl=[], rows=[[]], meta=[])。"""
    meta = []
    header = None
    rows = []
    with io.open(path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            if line.startswith('#'):
                meta.append(line.rstrip('\n'))
                continue
            if not line.strip():
                continue
            if header is None:
                header = [x.strip() for x in line.rstrip('\n').split(',')]
                continue
            parts = [x.strip() for x in line.rstrip('\n').split(',')]
            if len(parts) < 2:
                continue
            try:
                wl = float(parts[0])
                vals = [int(float(x)) for x in parts[1:] if x != '']
            except ValueError:
                continue
            rows.append((wl, vals))
    if header is None:
        raise ValueError('文件里没有 CSV 表头：%s' % path)
    nbins = len(header) - 1
    if nbins <= 0:
        raise ValueError('表头没有 bin 列：%s' % path)
    bwth, t_bin = _parse_meta(meta)
    if t_bin_override is not None:
        t_bin = float(t_bin_override)
    if t_bin is None or t_bin <= 0:
        raise ValueError('读不到 T_BIN（头里没有 BWTH/T_BIN）；请用 --t-bin 指定')
    nrec = nrec_override if nrec_override is not None else _read_nrec(path)
    if nrec is None or nrec < 1:
        nrec = 1
    clean = []
    for wl, vals in rows:
        if len(vals) < nbins:
            vals = vals + [0] * (nbins - len(vals))
        clean.append((wl, vals[:nbins]))
    if not clean:
        raise ValueError('文件里没有数据行：%s' % path)
    return {'t_bin': t_bin, 'nrec': int(nrec), 'bwth': bwth,
            'nbins': nbins, 'rows': clean, 'meta': meta, 'path': path}


def _indices(nbins, t_bin, window, insertion=0.0):
    """按 bin 中心选时间窗内的 bin 下标。window=None → 全部。"""
    if window is None:
        return list(range(nbins))
    a, b = window
    out = []
    for k in range(nbins):
        center = insertion + (k + 0.5) * t_bin
        if a <= center < b:
            out.append(k)
    return out


def analyze(data, gate=None, bg=None, insertion=0.0):
    """逐波长算门控积分 → list[dict]。gate/bg 为秒，None = 整条/不扣。"""
    nbins = data['nbins']
    t_bin = data['t_bin']
    nrec = data['nrec']
    gi = _indices(nbins, t_bin, gate, insertion)
    bi = _indices(nbins, t_bin, bg, insertion) if bg else []
    if not gi:
        raise ValueError('门控窗内没有 bin（检查 --gate/--unit 与 T_BIN）')
    if bg and not bi:
        raise ValueError('背景窗内没有 bin（检查 --bg/--unit 与 T_BIN）')
    gate_w = len(gi) * t_bin
    bg_w = len(bi) * t_bin if bi else 0.0
    ratio = (gate_w / bg_w) if bi else 0.0
    out = []
    for wl, vals in data['rows']:
        g = sum(vals[i] for i in gi)
        b = sum(vals[i] for i in bi) if bi else 0
        net = g - b * ratio
        denom = gate_w * nrec
        cps = net / denom
        if bi:
            var = g + (ratio ** 2) * b
        else:
            var = g
        sigma = math.sqrt(max(var, 0.0)) / denom
        full = sum(vals)
        out.append({
            'wavelength_nm': wl,
            'gate_counts': g,
            'bg_counts': b,
            'net_counts': net,
            'cps_gated': cps,
            'cps_gated_sigma': sigma,
            'cps_full': full / (nbins * t_bin * nrec),
            'peak_bin': max(range(nbins), key=lambda i: vals[i]),
            'peak_counts': max(vals),
        })
    out.sort(key=lambda r: r['wavelength_nm'])
    info = {
        't_bin': t_bin, 'nrec': nrec, 'nbins': nbins,
        'gate_bins': len(gi), 'gate_width_s': gate_w,
        'bg_bins': len(bi), 'bg_width_s': bg_w, 'ratio': ratio,
        'gate': gate, 'bg': bg, 'insertion': insertion,
    }
    return out, info


def write_csv(path, rows, info, source):
    with io.open(path, 'w', encoding='utf-8', newline='') as f:
        f.write('# λ×t 门控分析  source=%s\n' % os.path.basename(source))
        f.write('# T_BIN=%.8gs nbins=%d nrec=%d gate_bins=%d gate_width=%.8gs '
                'bg_bins=%d bg_width=%.8gs ratio=%.6g insertion=%.2gns\n'
                % (info['t_bin'], info['nbins'], info['nrec'],
                   info['gate_bins'], info['gate_width_s'],
                   info['bg_bins'], info['bg_width_s'], info['ratio'],
                   info['insertion'] * 1e9))
        w = csv.writer(f)
        w.writerow(['wavelength_nm', 'gate_counts', 'bg_counts', 'net_counts',
                    'cps_gated', 'cps_gated_sigma', 'cps_full',
                    'peak_bin', 'peak_counts'])
        for r in rows:
            w.writerow(['%.6f' % r['wavelength_nm'], r['gate_counts'],
                        r['bg_counts'], '%.6f' % r['net_counts'],
                        '%.6f' % r['cps_gated'], '%.6f' % r['cps_gated_sigma'],
                        '%.6f' % r['cps_full'], r['peak_bin'],
                        r['peak_counts']])


def _parse_trace(text):
    """'546.3,577.0' → [546.3, 577.0]；空 → []。"""
    if not text:
        return []
    out = []
    for x in str(text).replace('，', ',').split(','):
        x = x.strip()
        if not x:
            continue
        try:
            out.append(float(x))
        except ValueError:
            raise ValueError('--trace 里的波长不是数字：%r' % x)
    return out


def trace_series(data, wls, tol=0.05, insertion=0.0):
    """按波长选行 → 每个 bin 的 cps 与泊松 σ。

    时间用 **bin 中心**（与 `_indices` 同一约定）；cps 已按 nrec 归一，
    所以与主 CSV 的 `cps` 同量纲，可直接对照。
    """
    if not wls:
        return []
    nbins, t_bin, nrec = data['nbins'], data['t_bin'], data['nrec']
    out = []
    used = set()
    for w in wls:
        best = None
        for idx, (wl, vals) in enumerate(data['rows']):
            d = abs(wl - w)
            if best is None or d < best[0]:
                best = (d, idx, wl, vals)
        if best is None:
            raise ValueError('文件里没有数据行，无法取 --trace %g' % w)
        d, idx, wl, vals = best
        if d > tol:
            raise ValueError(
                '找不到 %g nm：最近的是 %.4f nm，相差 %.4f nm，超过容差 %.3f nm。'
                '文件里的波长：%s'
                % (w, wl, d, tol,
                   ', '.join('%.3f' % x for x, _ in data['rows'][:12])))
        if idx in used:
            continue
        used.add(idx)
        denom = t_bin * nrec
        counts = [int(v) for v in vals[:nbins]]
        cps = [c / denom for c in counts]
        sig_c = [math.sqrt(c) for c in counts]           # 泊松：σ_N = √N
        sig_cps = [s / denom for s in sig_c]
        t = [insertion + (k + 0.5) * t_bin for k in range(nbins)]
        out.append({'wl_nm': wl, 'requested': w,
                    'counts': counts, 'cps': cps,
                    'sigma_counts': sig_c, 'sigma_cps': sig_cps, 't_s': t,
                    'denom': denom, 'group': 1})
    return out


def write_trace_csv(path, series, info, source):
    with io.open(path, 'w', encoding='utf-8', newline='') as f:
        f.write('# 单波长时间谱（每 bin 一行）  source=%s\n'
                % os.path.basename(source))
        f.write('# T_BIN=%.8gs nbins=%d nrec=%d insertion=%.2gns\n'
                % (info['t_bin'], info['nbins'], info['nrec'],
                   info['insertion'] * 1e9))
        f.write('# cps = counts/(T_BIN*nrec)；sigma_counts = sqrt(counts)（泊松）；'
                'sigma_cps = sigma_counts/(T_BIN*nrec)\n')
        _g = series[0].get('group', 1) if series else 1
        if _g > 1:
            f.write('# 每点 = %d 个 bin 合并，有效积分 = %.8gs；'
                    'counts 为该组合计\n' % (_g, info['t_bin'] * _g))
        f.write('# ⚠ 实测单 bin 的 var/mean = 1.48~2.23（泊松为 1.0）⇒ '
                '上面的 σ 是**下限**，真实不确定度约为 1.2~1.5 倍\n')
        w = csv.writer(f)
        w.writerow(['wl_nm', 'bin', 't_s', 'counts', 'cps',
                    'sigma_counts', 'sigma_cps'])
        for s in series:
            for k in range(len(s['counts'])):
                w.writerow(['%.6f' % s['wl_nm'], k, '%.9g' % s['t_s'][k],
                            s['counts'][k], '%.6f' % s['cps'][k],
                            '%.4f' % s['sigma_counts'][k],
                            '%.6f' % s['sigma_cps'][k]])


def _t_scale(span_s):
    """跨度 → (倍数, 单位名)，让横轴落在 0.1~1000 之间。"""
    if span_s <= 0:
        return 1e-3, 'ms'
    if span_s < 1e-6:
        return 1e-9, 'ns'
    if span_s < 1e-3:
        return 1e-6, 'µs'
    if span_s < 1.0:
        return 1e-3, 'ms'
    return 1.0, 's'


_TRACE_COLORS = ['#1f77b4', '#d62728', '#2ca02c', '#9467bd', '#ff7f0e',
                 '#17becf', '#8c564b', '#e377c2']


def _fmt_cps(v):
    """cps 刻度：198202 → '198k'、2.4e6 → '2.4M'。科学计数太难读。"""
    if v == 0:
        return '0'
    a = abs(v)
    if a >= 1e6:
        return '%.3gM' % (v / 1e6)
    if a >= 1e3:
        return '%.4gk' % (v / 1e3)
    if a >= 1:
        return '%.4g' % v
    return '%.2g' % v


def _svg_trace(series, info, width=860, height=300,
               logy=False, y_max=None, y_min=None):
    """单波长 t 曲线 + ±1σ 带（纯 SVG）。

    `y_min=None` 时：若数据整体远离 0（min > 0.4×max），纵轴自动截到
    数据下沿并在图上标注「未从 0 起」——否则强信号曲线会被压在图顶 1/3。
    """
    if not series:
        return ''
    nbins = len(series[0]['t_s'])          # 合并后点数（≠ 原始 bin 数）
    span = series[0]['t_s'][-1] if nbins > 1 else info['t_bin']
    scale, uname = _t_scale(span)
    xs = [t / scale for t in series[0]['t_s']]
    x0, x1 = xs[0], xs[-1]
    if x1 <= x0:
        x1 = x0 + 1e-9

    def _top(s, k):
        y = s['cps'][k] + s['sigma_cps'][k]
        return y if y > 0 else 1e-9

    if logy:
        ys_lo = [max(c, 1e-9) for s in series for c in s['cps']]
        ys_hi = [_top(s, k) for s in series for k in range(nbins)]
        y0 = min(min(ys_lo), 1.0) * 0.5
        y1 = max(ys_hi) * 2.0
        y0 = max(y0, 1e-9)
    else:
        _peak = max(_top(s, k) for s in series for k in range(nbins))
        # 留 5% 余量：否则 ±1σ 带的上沿正好贴在图顶
        y1 = y_max if y_max else _peak * 1.05
        _lo = min(max(s['cps'][k] - s['sigma_cps'][k], 0.0)
                  for s in series for k in range(nbins))
        if y_min is not None:
            y0 = float(y_min)
        elif _lo > 0.4 * y1:
            y0 = _lo * 0.95          # 数据整体远离 0 → 截轴，图内会标注
        else:
            y0 = 0.0
        if y1 <= y0:
            y1 = y0 + 1.0
    _cut = (not logy) and y0 > 0

    def px(x):
        return 58 + (x - x0) / (x1 - x0) * width

    def py(y):
        if logy:
            ly = math.log10(max(y, y0))
            l0, l1 = math.log10(y0), math.log10(y1)
            return 10 + (l1 - ly) / (l1 - l0) * height
        return 10 + (y1 - y) / (y1 - y0) * height

    w_svg, h_svg = width + 78, height + 76
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_svg}" '
         f'height="{h_svg}" viewBox="0 0 {w_svg} {h_svg}" '
         f'font-family="Arial,Helvetica,sans-serif" font-size="11">',
         f'<rect width="100%" height="100%" fill="#ffffff"/>']
    # 网格 + y 刻度
    ngr = 4
    for i in range(ngr + 1):
        if logy:
            l0, l1 = math.log10(y0), math.log10(y1)
            yv = 10 ** (l0 + (l1 - l0) * i / ngr)
        else:
            yv = y0 + (y1 - y0) * i / ngr
        yy = py(yv)
        p.append(f'<line x1="58" y1="{yy:.2f}" x2="{58 + width}" y2="{yy:.2f}" '
                 f'stroke="#e8e8e8" stroke-width="1"/>')
        p.append(f'<text x="54" y="{yy + 4:.2f}" text-anchor="end" '
                 f'fill="#555">{_fmt_cps(yv)}</text>')
    # 每条曲线：先 ±1σ 带，再中线
    for i, s in enumerate(series):
        col = _TRACE_COLORS[i % len(_TRACE_COLORS)]
        up = [(px(xs[k]), py(_top(s, k))) for k in range(nbins)]
        lo = [(px(xs[k]), py(max(s['cps'][k] - s['sigma_cps'][k], y0)))
              for k in range(nbins)]
        poly = ' '.join(f'{x:.2f},{y:.2f}' for x, y in up + lo[::-1])
        p.append(f'<polygon points="{poly}" fill="{col}" fill-opacity="0.18" '
                 f'stroke="none"/>')
        mid = ' '.join(f'{px(xs[k]):.2f},{py(s["cps"][k]):.2f}'
                       for k in range(nbins))
        p.append(f'<polyline fill="none" stroke="{col}" stroke-width="1.3" '
                 f'points="{mid}"/>')
    # 坐标轴
    p.append(f'<line x1="58" y1="{10 + height}" x2="{58 + width}" '
             f'y2="{10 + height}" stroke="#999"/>')
    p.append(f'<line x1="58" y1="10" x2="58" y2="{10 + height}" stroke="#999"/>')
    p.append(f'<text x="58" y="{10 + height + 17}" fill="#555">0</text>')
    p.append(f'<text x="{58 + width}" y="{10 + height + 17}" text-anchor="end" '
             f'fill="#555">{x1:.4g} {uname}</text>')
    p.append(f'<text x="{58 + width / 2}" y="{10 + height + 34}" '
             f'text-anchor="middle" fill="#333">时间（{uname}，bin 中心）</text>')
    _ylab = 'cps（log）' if logy else 'cps'
    _my = 10 + height / 2.0
    p.append(f'<text x="13" y="{_my:.1f}" '
             f'transform="rotate(-90 13 {_my:.1f})" text-anchor="middle" '
             f'fill="#333">{_ylab}</text>')
    # 图例
    lx, ly = 58 + width - 168, 20
    for i, s in enumerate(series):
        col = _TRACE_COLORS[i % len(_TRACE_COLORS)]
        p.append(f'<line x1="{lx}" y1="{ly + i * 16}" x2="{lx + 22}" '
                 f'y2="{ly + i * 16}" stroke="{col}" stroke-width="2.2"/>')
        p.append(f'<text x="{lx + 28}" y="{ly + i * 16 + 4}" fill="#333">'
                 f'{s["wl_nm"]:.3f} nm</text>')
    if _cut:
        p.append(f'<text x="58" y="{10 + height + 53}" fill="#b00000" '
                 f'font-size="10">纵轴未从 0 起（{_fmt_cps(y0)} – {_fmt_cps(y1)}'
                 f' cps）：只用于看相对起伏，不要按面积/比值读幅度</text>')
    p.append('</svg>')
    return ''.join(p)


def write_trace_html(path, series, info, source, logy=False, y_max=None,
                     y_min=None):
    title = os.path.basename(source)
    h = ['<!doctype html><html><head><meta charset="utf-8">',
         '<title>单波长时间谱 · %s</title>' % html.escape(title),
         '<style>body{font-family:system-ui,"Microsoft YaHei",sans-serif;'
         'margin:24px;color:#222}h1{font-size:18px}h2{font-size:15px;'
         'margin-top:26px}code{background:#f4f4f4;padding:1px 4px;'
         'border-radius:3px}.note{background:#fff8e1;border-left:3px solid '
         '#f0ad4e;padding:8px 12px;font-size:13px;max-width:900px}</style>',
         '</head><body>',
         '<h1>单波长时间谱 · %s</h1>' % html.escape(title),
         '<p>T_BIN = <code>%.8g s</code> · nbins = %d · nrec = %d · '
         '记录窗 = <code>%.8g s</code> · 插入延迟 = %.0f ns</p>'
         % (info['t_bin'], info['nbins'], info['nrec'],
            info['nbins'] * info['t_bin'], info['insertion'] * 1e9),
         '<div class="note"><b>误差带说明：</b>阴影带是 ±1σ，'
         'σ 按泊松 <code>√N</code> 算（N = 该 bin 的计数）。'
         '本系统实测单 bin 的 <code>var/mean = 1.48~2.23</code>（泊松为 1.0），'
         '所以这条带是<b>下限</b>，真实不确定度约为 1.2~1.5 倍。'
         '要把曲线当定量结果，请把相邻 bin 合成 ≥10 个（≥100 µs）再读。</div>',
         '<p>显示粒度：每点 = <code>%d</code> 个 bin 合并 · 有效积分 '
         '<code>%.6g µs</code> · 原始数据见同名 <code>_trace.csv</code>。</p>'
         % (series[0].get('group', 1), info['t_bin'] * 1e6
            * series[0].get('group', 1)),
         '<h2>光强随时间的演化</h2>',
         _svg_trace(series, info, logy=logy, y_max=y_max, y_min=y_min)]
    # 数据摘要
    h.append('<h2>各波长摘要</h2><table border="1" cellspacing="0" '
             'cellpadding="4" style="border-collapse:collapse;font-size:12px">'
             '<tr><th>λ (nm)</th><th>总计数</th><th>平均 cps</th>'
             '<th>最大 bin cps</th><th>最大 bin 位置</th></tr>')
    for s in series:
        npts = len(s['cps'])
        k = max(range(npts), key=lambda i: s['cps'][i])
        h.append('<tr><td>%.3f</td><td>%d</td><td>%.2f</td><td>%.2f</td>'
                 '<td>第 %d 点 / %.4g s</td></tr>'
                 % (s['wl_nm'], sum(s['counts']),
                    sum(s['cps']) / npts, s['cps'][k], k, s['t_s'][k]))
    h.append('</table></body></html>')
    with io.open(path, 'w', encoding='utf-8') as f:
        f.write(''.join(h))


def group_series(series, n):
    """把相邻 n 个 bin 合并成一点（counts 相加，σ 按 √ΣN）。

    单 bin 在正常光强下只有几个计数，曲线是一团毛刺；合并后既保留
    **原始总计数不变**（可回算），又把噪声降到 1/√n，趋势才看得出来。
    n<=1 原样返回。
    """
    n = int(n or 1)
    if n <= 1:
        return series
    out = []
    for s in series:
        cnt = s['counts']
        nb = len(cnt)
        base = s['denom']          # 单个 bin 的有效积分时间 = t_bin × nrec
        g_counts, g_cps, g_sigc, g_sigcps, g_t = [], [], [], [], []
        for a in range(0, nb, n):
            b = min(a + n, nb)
            m = b - a              # 最后一组可能不足 n（1024 不是 n 的倍数时）
            c = sum(cnt[a:b])
            d = base * m
            g_counts.append(c)
            g_cps.append(c / d)
            g_sigc.append(math.sqrt(c))
            g_sigcps.append(math.sqrt(c) / d)
            seg_t = s['t_s'][a:b]
            g_t.append(sum(seg_t) / float(len(seg_t)))
        out.append({
            'wl_nm': s['wl_nm'], 'requested': s['requested'],
            'counts': g_counts, 'cps': g_cps,
            'sigma_counts': g_sigc, 'sigma_cps': g_sigcps,
            't_s': g_t, 'group': n, 'denom': base * n,
        })
    return out


def _color(v):
    """0..1 → #rrggbb（蓝→青→黄→红）。"""
    stops = [(0.0, (247, 251, 255)), (0.25, (198, 219, 239)),
             (0.5, (103, 169, 207)), (0.75, (28, 144, 153)),
             (1.0, (8, 64, 129))]
    v = max(0.0, min(1.0, v))
    for i in range(len(stops) - 1):
        a, ca = stops[i]
        b, cb = stops[i + 1]
        if a <= v <= b:
            t = (v - a) / (b - a) if b > a else 0.0
            rgb = tuple(int(ca[j] + (cb[j] - ca[j]) * t) for j in range(3))
            return '#%02x%02x%02x' % rgb
    return '#%02x%02x%02x' % stops[-1][1]


def _svg_heatmap(data, info, width=860, height=420):
    rows = data['rows']
    nbins = data['nbins']
    nrow = len(rows)
    ncol = min(nbins, 240)
    # 时间降采样：每个像素列取该段最大值（保留峰）
    cols = []
    for c in range(ncol):
        a = int(c * nbins / ncol)
        b = max(a + 1, int((c + 1) * nbins / ncol))
        cols.append((a, b))
    # 行降采样
    row_idx = list(range(nrow))
    if nrow > height:
        step = nrow / float(height)
        row_idx = [int(i * step) for i in range(height)]
    vmax = 1.0
    for _wl, vals in rows:
        for a, b in cols:
            vmax = max(vmax, max(vals[a:b]))
    logmax = math.log10(vmax + 1.0)
    cw = width / float(ncol)
    ch = height / float(len(row_idx))
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" font-family="sans-serif" font-size="11">'
             % (width + 70, height + 50, width + 70, height + 50)]
    parts.append('<rect width="100%%" height="100%%" fill="white"/>')
    for rr, ri in enumerate(row_idx):
        _wl, vals = rows[ri]
        y = 10 + rr * ch
        for cc, (a, b) in enumerate(cols):
            v = max(vals[a:b])
            norm = math.log10(v + 1.0) / logmax if logmax > 0 else 0.0
            x = 55 + cc * cw
            parts.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
                         'fill="%s" stroke="none"/>'
                         % (x, y, cw + 0.35, ch + 0.35, _color(norm)))
    # 门控窗竖线
    if info['gate']:
        a, b = info['gate']
        for t in (a, b):
            x = 55 + (t / (nbins * data['t_bin'])) * width
            parts.append('<line x1="%.1f" y1="10" x2="%.1f" y2="%.1f" '
                         'stroke="#d62728" stroke-width="1.5" stroke-dasharray="4,3"/>'
                         % (x, x, 10 + height))
    # 轴标签
    parts.append('<text x="55" y="%d">%.4g s</text>' % (height + 26, 0.0))
    parts.append('<text x="%d" y="%d" text-anchor="end">%.4g s</text>'
                 % (55 + width, height + 26, nbins * data['t_bin']))
    parts.append('<text x="8" y="24">%.4g nm</text>' % rows[0][0])
    parts.append('<text x="8" y="%d">%.4g nm</text>' % (10 + height, rows[-1][0]))
    parts.append('<text x="%d" y="%d" text-anchor="end" fill="#666">'
                 'log color, max=%d counts</text>'
                 % (55 + width, height + 42, int(vmax)))
    parts.append('</svg>')
    return ''.join(parts)


def _svg_spectrum(rows, width=860, height=260):
    if not rows:
        return ''
    xs = [r['wavelength_nm'] for r in rows]
    ys = [r['cps_gated'] for r in rows]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(0.0, min(ys)), max(ys)
    if x1 == x0:
        x1 = x0 + 1.0
    if y1 == y0:
        y1 = y0 + 1.0

    def px(x):
        return 55 + (x - x0) / (x1 - x0) * width

    def py(y):
        return 10 + (y1 - y) / (y1 - y0) * height

    pts = ' '.join('%.1f,%.1f' % (px(x), py(y)) for x, y in zip(xs, ys))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width + 70}" '
        f'height="{height + 40}" viewBox="0 0 {width + 70} {height + 40}" '
        f'font-family="sans-serif" font-size="11">'
        f'<rect width="100%" height="100%" fill="white"/>'
        f'<polyline fill="none" stroke="#1f77b4" stroke-width="1.4" points="{pts}"/>'
        f'<line x1="55" y1="{10 + height}" x2="{55 + width}" y2="{10 + height}" stroke="#999"/>'
        f'<line x1="55" y1="10" x2="55" y2="{10 + height}" stroke="#999"/>'
        f'<text x="55" y="{10 + height + 18}">{x0:.4g} nm</text>'
        f'<text x="{55 + width}" y="{10 + height + 18}" text-anchor="end">{x1:.4g} nm</text>'
        f'<text x="50" y="14" text-anchor="end">{y1:.4g} cps</text>'
        f'</svg>'
    )


def write_html(path, data, rows, info):
    title = os.path.basename(data['path'])
    h = ['<!doctype html><html><head><meta charset="utf-8">',
         '<title>λ×t 门控分析 · %s</title>' % html.escape(title),
         '<style>body{font-family:system-ui,"Microsoft YaHei",sans-serif;'
         'margin:24px;color:#222}h1{font-size:18px}h2{font-size:15px;'
         'margin-top:28px}code{background:#f4f4f4;padding:1px 4px;'
         'border-radius:3px}table{border-collapse:collapse;font-size:12px}'
         'td,th{border:1px solid #ddd;padding:3px 8px;text-align:right}'
         'th{background:#f7f7f7}</style></head><body>',
         '<h1>λ×t 门控分析 · %s</h1>' % html.escape(title),
         '<p>T_BIN = <code>%.8g s</code> · nbins = %d · nrec = %d · '
         '门宽 = <code>%d bins / %.8g s</code> · 背景 = <code>%d bins / %.8g s</code>'
         % (info['t_bin'], info['nbins'], info['nrec'], info['gate_bins'],
            info['gate_width_s'], info['bg_bins'], info['bg_width_s']),
         ' · 插入延迟 = %.0f ns</p>' % (info['insertion'] * 1e9),
         '<h2>λ×t 热图（红虚线 = 门控窗）</h2>',
         _svg_heatmap(data, info),
         '<h2>门控积分谱</h2>',
         _svg_spectrum(rows),
         '<h2>前 20 行</h2>',
         '<table><tr><th>λ (nm)</th><th>门内计数</th><th>背景</th>'
         '<th>净计数</th><th>cps</th><th>σ</th></tr>']
    for r in rows[:20]:
        h.append('<tr><td>%.4f</td><td>%d</td><td>%d</td><td>%.1f</td>'
                 '<td>%.2f</td><td>%.2f</td></tr>'
                 % (r['wavelength_nm'], r['gate_counts'], r['bg_counts'],
                    r['net_counts'], r['cps_gated'], r['cps_gated_sigma']))
    h.append('</table></body></html>')
    with io.open(path, 'w', encoding='utf-8') as f:
        f.write(''.join(h))


def _expand_inputs(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                if name.endswith('_bins.csv'):
                    out.append(os.path.join(p, name))
        else:
            out.append(p)
    return out


def run_one(path, args):
    data = read_bins(path, t_bin_override=args.t_bin,
                     nrec_override=args.nrec)
    gate = _parse_window(args.gate, args.unit)
    bg = _parse_window(args.bg, args.unit)
    insertion = INSERTION_DELAY_S if args.add_insertion_delay else 0.0
    rows, info = analyze(data, gate=gate, bg=bg, insertion=insertion)
    # ★ 先把 --trace 的波长校验做完再写任何文件：
    #   否则波长写错时 _gate.csv 已经落盘，看起来像"成功了一半"。
    wls = _parse_trace(getattr(args, 'trace', ''))
    series = None
    if wls:
        series = trace_series(data, wls,
                              tol=getattr(args, 'trace_tol', 0.05),
                              insertion=insertion)
    out_dir = args.out_dir or os.path.dirname(os.path.abspath(path))
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.basename(path)
    if stem.endswith('_bins.csv'):
        stem = stem[:-len('_bins.csv')]
    out_csv = os.path.join(out_dir, stem + '_gate.csv')
    write_csv(out_csv, rows, info, path)
    print('[OK] %s' % out_csv)
    print('     T_BIN=%.8gs nrec=%d 门宽=%d bins/%.8gs 背景=%d bins/%.8gs'
          % (info['t_bin'], info['nrec'], info['gate_bins'],
             info['gate_width_s'], info['bg_bins'], info['bg_width_s']))
    if args.html:
        out_html = os.path.join(out_dir, stem + '_gate.html')
        write_html(out_html, data, rows, info)
        print('[OK] %s' % out_html)
    # ---- 单波长时间谱（--trace）----
    if series is not None:
        _grp = int(getattr(args, 'trace_bin', 1) or 1)
        if _grp > 1:
            series = group_series(series, _grp)
        # 合并版单独命名，别覆盖原始单 bin 产物
        _suf = '_trace' if _grp <= 1 else '_trace_g%d' % _grp
        out_tcsv = os.path.join(out_dir, stem + _suf + '.csv')
        write_trace_csv(out_tcsv, series, info, path)
        print('[OK] %s' % out_tcsv)
        for s in series:
            print('     %.3f nm：%d 点，总计数 %d，平均 %.1f cps'
                  % (s['wl_nm'], len(s['counts']), sum(s['counts']),
                     sum(s['cps']) / len(s['cps'])))
        if args.html:
            out_thtml = os.path.join(out_dir, stem + _suf + '.html')
            write_trace_html(out_thtml, series, info, path,
                             logy=getattr(args, 'trace_logy', False),
                             y_max=getattr(args, 'trace_ymax', None),
                             y_min=getattr(args, 'trace_ymin', None))
            print('[OK] %s' % out_thtml)
    return out_csv


def _selftest():
    """离线自测：10 bins / T_BIN=1 ms / nrec=2，门控 2–4 ms，背景 8–10 ms。"""
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, 'spectrum_test_bins.csv')
        with io.open(p, 'w', encoding='utf-8') as f:
            f.write('# 测试\n')
            f.write('# BWTH=6\n')
            f.write('# 时间轴：bin#k 的时刻 = k × T_BIN = k × 0.00100000 s\n')
            f.write('wl_nm,' + ','.join('bin%d' % i for i in range(10)) + '\n')
            f.write('500.0,0,0,100,100,0,0,0,0,10,10\n')
            f.write('500.1,0,0,50,50,0,0,0,0,5,5\n')
        main = os.path.join(td, 'spectrum_test.csv')
        with io.open(main, 'w', encoding='utf-8') as f:
            f.write('wavelength_nm,cps\n')
            f.write('# nrec=2\n')
        data = read_bins(p)
        assert abs(data['t_bin'] - 0.001) < 1e-12, data['t_bin']
        assert data['nrec'] == 2, data['nrec']
        rows, info = analyze(data, gate=(0.002, 0.004), bg=(0.008, 0.010))
        assert info['gate_bins'] == 2, info
        assert info['bg_bins'] == 2, info
        r0 = rows[0]
        # 门内 200，背景 20，ratio=1 ⇒ 净 180；cps = 180/(2ms×2)=45000
        assert abs(r0['net_counts'] - 180.0) < 1e-9, r0
        assert abs(r0['cps_gated'] - 45000.0) < 1e-6, r0
        assert abs(r0['cps_full'] - (220.0 / (0.010 * 2))) < 1e-6, r0
        out_csv = os.path.join(td, 'out.csv')
        write_csv(out_csv, rows, info, p)
        assert os.path.getsize(out_csv) > 0
        out_html = os.path.join(td, 'out.html')
        write_html(out_html, data, rows, info)
        assert os.path.getsize(out_html) > 0
        # ---- --trace 单波长时间谱 ----
        ts = trace_series(data, [500.0])
        assert len(ts) == 1 and abs(ts[0]['wl_nm'] - 500.0) < 1e-9, ts
        s0 = ts[0]
        assert s0['counts'][2] == 100, s0['counts']
        # cps = 100 / (1 ms × nrec=2) = 50000
        assert abs(s0['cps'][2] - 50000.0) < 1e-6, s0['cps'][2]
        assert abs(s0['sigma_counts'][2] - 10.0) < 1e-12, s0['sigma_counts']
        assert abs(s0['sigma_cps'][2] - 5000.0) < 1e-6, s0['sigma_cps'][2]
        # 时间用 bin 中心：bin0 中心 = 0.5 × T_BIN
        assert abs(s0['t_s'][0] - 0.0005) < 1e-12, s0['t_s'][0]
        # 容差外必须报错，不能静默取最近行
        try:
            trace_series(data, [501.0], tol=0.05)
        except ValueError as e:
            assert '找不到' in str(e), e
        else:
            raise AssertionError('--trace 超出容差却没有报错')
        out_tcsv = os.path.join(td, 'out_trace.csv')
        write_trace_csv(out_tcsv, ts, info, p)
        with io.open(out_tcsv, encoding='utf-8') as f:
            lines = [x for x in f if not x.startswith('#')]
        assert len(lines) == 1 + 10, len(lines)  # 表头 + nbins
        out_thtml = os.path.join(td, 'out_trace.html')
        write_trace_html(out_thtml, ts, info, p)
        assert os.path.getsize(out_thtml) > 0
        # 合并 N bin：总计数必须守恒，cps 与逐 bin 平均一致
        g = group_series(ts, 5)
        assert len(g[0]['counts']) == 2, g[0]['counts']
        assert sum(g[0]['counts']) == sum(ts[0]['counts']) == 220
        # 组0 = bin0..4 = 200 counts；denom = 1 ms×2×5 = 0.01 s ⇒ 20000 cps
        assert g[0]['counts'][0] == 200, g[0]['counts']
        assert abs(g[0]['cps'][0] - 20000.0) < 1e-6, g[0]['cps'][0]
        # 末组只有 5 个 bin（1024 不是 n 倍数时同理）：denom 必须按实际 bin 数
        g3 = group_series(ts, 3)
        assert len(g3[0]['counts']) == 4, g3[0]['counts']
        # 末组只剩 bin9 一个 → counts=10，denom 须按 1 个 bin 算 ⇒ 5000 cps
        assert g3[0]['counts'][3] == 10, g3[0]['counts']
        assert abs(g3[0]['cps'][3] - 5000.0) < 1e-6, g3[0]['cps'][3]
        print('[OK] analyze_bins 自测通过：门控/背景/σ/CSV/HTML/trace/合并')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description='λ×t 门控分析：从 *_bins.csv 算时间窗积分谱（无第三方依赖）')
    ap.add_argument('paths', nargs='*', help='一个或多个 *_bins.csv / 目录')
    ap.add_argument('--gate', default='', help='门控窗 start:end（默认整条记录）')
    ap.add_argument('--bg', default='', help='背景窗 start:end（默认不扣）')
    ap.add_argument('--unit', default='ns', help='时间单位 ns/us/µs/ms/s（默认 ns）')
    ap.add_argument('--t-bin', type=float, default=None, help='覆盖 T_BIN（秒）')
    ap.add_argument('--nrec', type=int, default=None, help='覆盖每条累加次数')
    ap.add_argument('--out-dir', default='', help='输出目录（默认与输入同目录）')
    ap.add_argument('--html', action='store_true', help='同时输出 HTML 热图/谱线')
    ap.add_argument('--trace', default='',
                    help='单波长时间谱：波长列表（逗号分隔，nm），如 546.3,577.0')
    ap.add_argument('--trace-tol', type=float, default=0.05,
                    help='--trace 匹配波长的容差 nm（默认 0.05）')
    ap.add_argument('--trace-bin', type=int, default=1,
                    help='时间谱合并相邻 N 个 bin（默认 1=原始单 bin；'
                         '单 bin 计数少时曲线全是毛刺，建议 10~50）')
    ap.add_argument('--trace-logy', action='store_true',
                    help='时间谱纵轴用对数（暗信号/跨量级时用）')
    ap.add_argument('--trace-ymax', type=float, default=None,
                    help='时间谱纵轴上限（cps），默认自动')
    ap.add_argument('--trace-ymin', type=float, default=None,
                    help='时间谱纵轴下限（cps），默认自动（数据远离 0 时截轴并标注）')
    ap.add_argument('--add-insertion-delay', action='store_true',
                    help='时间轴加 SR430 的 45 ns 触发→首 bin 延迟')
    ap.add_argument('--selftest', action='store_true', help='跑离线自测')
    args = ap.parse_args(argv)
    if args.selftest:
        return _selftest()
    if not args.paths:
        ap.print_help()
        return 2
    files = _expand_inputs(args.paths)
    if not files:
        print('[FAIL] 没找到 *_bins.csv')
        return 1
    bad = 0
    for p in files:
        try:
            run_one(p, args)
        except Exception as e:  # noqa: BLE001
            print('[FAIL] %s: %s' % (p, e))
            bad += 1
    return 0 if not bad else 1


if __name__ == '__main__':
    sys.exit(main())
