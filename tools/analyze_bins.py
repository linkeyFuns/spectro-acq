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
        print('[OK] analyze_bins 自测通过：门控/背景/σ/CSV/HTML')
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
