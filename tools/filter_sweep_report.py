# -*- coding: utf-8 -*-
"""滤光片轮 UV 扫描结果汇总（2026-10-21）

读 RUN_FILTER_SWEEP.bat 产出的 wlcal_*.csv，按 滤光片位 × 谱线 出表：
    · 峰计数率 cps、背景、S/B、泊松信噪比
    · 同一滤光片位内 253/436、365/436 的比值
    · 相对第 1 位的增益（找"哪一位透 UV"最直接的判据）

用法（项目根目录）：
    py32\\python.exe tools\\filter_sweep_report.py            # 默认看最近 3 小时
    py32\\python.exe tools\\filter_sweep_report.py --hours 12
    py32\\python.exe tools\\filter_sweep_report.py --all
    py32\\python.exe tools\\filter_sweep_report.py --uv 253.65 --ref 436

判据：
    253.65 与 365.02 的 S/B 同时 >= 3  → 该位透 UV（3 = 可检出；10-19 实测
                                          253.65 的 S/B 为 3.65，5 会误判）
    253.65 相对第 1 位增益 >= 5 倍     → 该位明显更透 UV
    六位都在同一量级（互相 <2 倍）      → 滤光片轮不是 UV 弱的原因
"""
import argparse
import csv
import glob
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'py32'))
import sp_paths                                          # noqa: E402


def _search(pat, text, cast=float, default=None):
    m = re.search(pat, text)
    if not m:
        return default
    try:
        return cast(m.group(1))
    except (TypeError, ValueError):
        return default


def parse_csv(path):
    """解析一份 wlcal CSV → dict；格式不认识就返回 None。"""
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    if len(lines) < 4:
        return None
    head, head2 = lines[0], lines[1]
    nominal = _search(r'nominal=([\d.]+)', head2)
    bg = _search(r'bg=([\d.]+)', head2, default=0.0)
    filt = _search(r'filter=(\d+)', head, int)
    window = _search(r'window=([\d.]+)s', head)
    bwth = _search(r'BWTH=(\d+)', head, int)
    grating = _search(r'grating=(\d+)', head, int)
    if nominal is None or filt is None:
        return None

    peak_nm = peak_cps = None
    trusted = None
    vals = []
    for ln in lines[2:]:
        if ln.startswith('#'):
            peak_nm = _search(r'peak_nm=([\d.]+)', ln, default=peak_nm)
            trusted = _search(r'trusted=(\d+)', ln, int, trusted)
            continue
        parts = ln.split(',')
        if len(parts) < 2:
            continue
        try:
            vals.append(float(parts[1]))
        except ValueError:
            continue
    if not vals:
        return None
    # 顶 3 点平均：比单点最大值少一点噪声，又不至于把窄峰抹平
    top = sorted(vals, reverse=True)[:3]
    peak_cps = sum(top) / len(top)

    sb = (peak_cps / bg) if bg else float('inf')
    if window and peak_cps + bg > 0:
        snr = (peak_cps - bg) * (window / (peak_cps + bg)) ** 0.5
    else:
        snr = None

    # ★ rc68：戳统一走 sp_paths.parse_name（新格式 14 位 / 老格式带下划线都认）。
    #   以前只认老格式 `wlcal_20261021_153835`，2026-10-22 之后的文件在这张
    #   表里时间列是空的（数据本身没问题，只是报表少一列可读信息）。
    _pn = sp_paths.parse_name(os.path.basename(path))
    _raw = (_pn or {}).get('stamp') or ''
    if re.match(r'^\d{14}$', _raw):
        stamp = '%s-%s-%s %s:%s:%s' % (_raw[:4], _raw[4:6], _raw[6:8],
                                       _raw[8:10], _raw[10:12], _raw[12:])
    else:
        stamp = _raw.replace('_', ' ')
    return {
        'file': os.path.basename(path),
        'path': path,
        'stamp': stamp,
        'mtime': os.path.getmtime(path),
        'filter': filt,
        'nominal': nominal,
        'grating': grating,
        'bwth': bwth,
        'window': window,
        'peak_nm': peak_nm,
        'cps': peak_cps,
        'bg': bg,
        'sb': sb,
        'snr': snr,
        'trusted': trusted,
    }


def load(hours=None):
    pat = os.path.join(sp_paths.SNAP_DIR, 'wlcal_*.csv')
    now = time.time()
    rows = []
    for p in glob.glob(pat):
        if hours is not None and now - os.path.getmtime(p) > hours * 3600:
            continue
        r = parse_csv(p)
        if r:
            rows.append(r)
    return rows


def latest_by_key(rows):
    """同一 (filter, nominal) 只留最新一次（重复跑时以最后一次为准）。"""
    best = {}
    for r in rows:
        k = (r['filter'], round(r['nominal'], 2))
        if k not in best or r['mtime'] > best[k]['mtime']:
            best[k] = r
    return best


def nearest(nominals, target, tol=2.0):
    """把命令行给的波长对到实际扫过的那条线（--ref 436 也能命中 435.84）。

    超出 tol 就返回 None —— 不能用"最近的一条线"硬顶，否则缺 435.84 时
    会拿 334 或 546 冒充参考线，比值全错还看不出来。
    """
    if not nominals:
        return None
    x = min(nominals, key=lambda v: abs(v - target))
    return x if abs(x - target) <= tol else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--hours', type=float, default=3.0,
                    help='只看最近 N 小时的 CSV（默认 3）')
    ap.add_argument('--all', action='store_true', help='不限时间')
    ap.add_argument('--uv', type=float, default=253.65, help='UV 判据线（默认 253.65）')
    ap.add_argument('--ref', type=float, default=436.0, help='可见参考线（默认 435.84）')
    args = ap.parse_args()

    rows = load(None if args.all else args.hours)
    if not rows:
        print('没找到符合条件的 wlcal CSV（目录：%s）' % sp_paths.SNAP_DIR)
        return 2

    best = latest_by_key(rows)
    filters = sorted({r['filter'] for r in best.values()})
    nominals = sorted({r['nominal'] for r in best.values()})
    uv_key = nearest(nominals, args.uv)
    ref_key = nearest(nominals, args.ref)
    line546_key = nearest(nominals, 546.07)
    key365 = nearest(nominals, 365.02)

    out = []
    out.append('滤光片轮 UV 扫描汇总  %s' % time.strftime('%Y-%m-%d %H:%M:%S'))
    out.append('数据目录: %s' % sp_paths.SNAP_DIR)
    out.append('参与统计: %d 份 CSV，%d 个滤光片位' % (len(rows), len(filters)))
    missing_pos = [f for f in range(1, 7) if f not in filters]
    if missing_pos:
        out.append('[WARN] 缺位：%s —— 滤光片可能没动，或对应 CSV 没写成'
                   % '、'.join('位%d' % f for f in missing_pos))
    for f in filters:
        lack = [nom for nom in (253.65, 365.02, 435.84, 546.07)
                if (f, round(nom, 2)) not in best]
        if lack:
            out.append('[WARN] 位%d 缺线：%s'
                       % (f, '、'.join('%.2f' % x for x in lack)))
    out.append('')

    # 1) 原始计数率
    out.append('== 峰计数率 cps ==')
    out.append('%-10s' % '线(nm)' + ''.join('%16s' % ('位%d' % f) for f in filters))
    any_untrusted = False
    for nom in nominals:
        cells = []
        for f in filters:
            r = best.get((f, round(nom, 2)))
            if r:
                val = '%.4g' % r['cps']
                if r['trusted'] == 0:
                    val += '*'
                    any_untrusted = True
            else:
                val = '-'
            cells.append('%16s' % val)
        out.append('%-10.2f' % nom + ''.join(cells))
    if any_untrusted:
        out.append('* = 峰落在扫描边界（trusted=0），峰位/峰高不可信，需加大 span 重测')
    out.append('')

    out.append('== S/B（峰/背景）==')
    out.append('%-10s' % '线(nm)' + ''.join('%10s' % ('位%d' % f) for f in filters))
    for nom in nominals:
        cells = []
        for f in filters:
            r = best.get((f, round(nom, 2)))
            cells.append('%10s' % (('%.3g' % r['sb']) if r else '-'))
        out.append('%-10.2f' % nom + ''.join(cells))
    out.append('')

    # 2) 比值表
    out.append('== 同一位内比值（判断"UV 相对可见"是否变好）==')
    hdr = '%-16s' % '滤光片位'
    for f in filters:
        hdr += '%12s' % ('位%d' % f)
    out.append(hdr)
    for label, a, b in (('UV/参考', uv_key, ref_key),
                        ('UV/546', uv_key, line546_key)):
        line = '%-16s' % ('%.2f/%.2f' % (a, b) if a and b else label)
        for f in filters:
            ra = best.get((f, round(a, 2))) if a else None
            rb = best.get((f, round(b, 2))) if b else None
            if ra and rb and rb['cps'] > 0:
                line += '%12.4g' % (ra['cps'] / rb['cps'])
            else:
                line += '%12s' % '-'
        out.append(line)
    out.append('')

    # 3) 相对第 1 位的增益
    base = {nom: best.get((1, round(nom, 2))) for nom in nominals}
    out.append('== 相对第 1 位的增益（>1 = 比位 1 更亮）==')
    out.append('%-10s' % '线(nm)' + ''.join('%10s' % ('位%d' % f) for f in filters))
    for nom in nominals:
        b = base.get(nom)
        cells = []
        for f in filters:
            r = best.get((f, round(nom, 2)))
            if r and b and b['cps'] > 0:
                cells.append('%10.3g' % (r['cps'] / b['cps']))
            else:
                cells.append('%10s' % '-')
        out.append('%-10.2f' % nom + ''.join(cells))
    out.append('')

    # 3b) 重复测量（漂移对照）
    by_key = {}
    for r in rows:
        by_key.setdefault((r['filter'], round(r['nominal'], 2)), []).append(r)
    dup = {k: v for k, v in by_key.items() if len(v) > 1}
    if dup:
        out.append('== 重复测量（同一位同一条线多次跑）==')
        for k in sorted(dup):
            vs = sorted(dup[k], key=lambda x: x['mtime'])
            seq = ' -> '.join('%.3g' % x['cps'] for x in vs)
            ratio = (vs[-1]['cps'] / vs[0]['cps']) if vs[0]['cps'] > 0 else float('nan')
            out.append('位%d %.2f nm: %s cps   末/首=%.2f'
                       % (k[0], k[1], seq, ratio))
        out.append('')

    # 4) 判据
    out.append('== 判据 ==')
    bbase = base.get(uv_key) if uv_key is not None else None
    for f in filters:
        ruv = best.get((f, round(uv_key, 2))) if uv_key is not None else None
        r365 = best.get((f, round(key365, 2))) if key365 is not None else None
        if not ruv:
            out.append('位%d: 无 %0.2f nm 数据' % (f, args.uv))
            continue
        gain = (ruv['cps'] / bbase['cps']) if bbase and bbase['cps'] > 0 else None
        rref = best.get((f, round(ref_key, 2))) if ref_key is not None else None
        bref = best.get((1, round(ref_key, 2))) if ref_key is not None else None
        rel = None
        if rref and bref and bbase and bbase['cps'] > 0 and bref['cps'] > 0:
            rel = (ruv['cps'] / rref['cps']) / (bbase['cps'] / bref['cps'])
        tags = []
        if ruv['sb'] >= 3 and r365 and r365['sb'] >= 3:
            tag = 'UV 通（253/365 S/B>=3）'
            if rel is not None and rel >= 2:
                tag += '，253/参考 比位1 高 %.1f 倍' % rel
            tags.append(tag)
        elif gain is not None and gain >= 5:
            tags.append('253 绝对高 %.1f 倍，但参考线未同步核验 → 先排耦合漂移' % gain)
        if not tags:
            tags.append('UV 弱')
        line = '位%d: 253 S/B=%.2f' % (f, ruv['sb'])
        if r365:
            line += '，365 S/B=%.2f' % r365['sb']
        if rel is not None:
            line += '，253/参考 相对位1=%.2f' % rel
        out.append(line + ' | ' + '，'.join(tags))
    out.append('')
    if len(filters) >= 2:
        out.append('说明：若各位 253 增益互相 <2 倍 → 滤光片轮不是 UV 弱的主因，'
                   '转查光纤/灯窗/耦合。')

    text = '\n'.join(out)
    print(text)

    txt_path = os.path.join(ROOT, 'filter_sweep_summary.txt')
    csv_path = os.path.join(ROOT, 'filter_sweep_summary.csv')
    with open(txt_path, 'w', encoding='utf-8', newline='\r\n') as f:
        f.write(text + '\n')
    with open(csv_path, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['filter', 'nominal', 'peak_nm', 'cps',
                                          'bg', 'sb', 'snr', 'trusted', 'stamp', 'file'])
        w.writeheader()
        for r in sorted(best.values(), key=lambda x: (x['filter'], x['nominal'])):
            w.writerow({k: r[k] for k in w.fieldnames})
    print('\n已写: %s' % txt_path)
    print('已写: %s' % csv_path)
    return 0


if __name__ == '__main__':
    sys.exit(main())
