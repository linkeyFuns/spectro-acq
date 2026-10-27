# -*- coding: utf-8 -*-
"""nrec 真累加验证（只读分析，不碰硬件）。

比较同一波段的 nrec=1 与 nrec=8 两份扫描 CSV：
  · nrec=8 文件的数据行 `nrec` 列是否真的是 8（不是请求值，是实际条数）
  · N（total_counts）相对 nrec=1 的累计倍数，扣除光源漂移后是否 ≈8
  · 新版文件尾行 `# nrec_req=… nrec_got=…` 是否写 8

用法：
  py32\\python.exe tools\\nrec_verify.py --minutes 15
  py32\\python.exe tools\\nrec_verify.py --f1 <nrec1.csv> --f8 <nrec8.csv>

判据（打印 PASS/FAIL，退出码 0/1）：
  · nrec8 所有公共波长点的数据行 nrec 都是 8
  · 累计倍数 acc = (N8/N1) / (cps8/cps1) 的中位数在 6.0~10.0
  · 新版文件若带尾行，nrec_got 必须含 8 且不含 1

★ 2026-10-27（rc69）：现场报告用 2026-10-26 21:18 的数据判断 nrec 失效；
  那个文件是 rc66 之前的旧代码产物（数据行 nrec=1）。本脚本先用旧数据自测
  应判 FAIL，再用修复后的新扫描判 PASS —— 证明判据本身能抓到问题。
"""
import argparse
import glob
import io
import os
import re
import statistics
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, 'py32'))
import sp_paths  # noqa: E402

_HDR_NREC = re.compile(r'\bnrec=(\d+)')
_TAIL_GOT = re.compile(r'#\s*nrec_req=(\d+)\s+nrec_got=([\d,]+)')


def read_csv(path):
    """→ (meta, rows)。rows[rounded_wl] = {'N','cps','nrec'}。"""
    meta = {'nrec': None, 'nrec_req': None, 'nrec_got': None}
    rows = {}
    cols = None
    with io.open(path, encoding='utf-8') as f:
        for line in f:
            line = line.rstrip('\r\n')
            if not line:
                continue
            if line.startswith('#'):
                m = _HDR_NREC.search(line)
                if m and meta['nrec'] is None:
                    meta['nrec'] = int(m.group(1))
                m = _TAIL_GOT.search(line)
                if m:
                    meta['nrec_req'] = int(m.group(1))
                    meta['nrec_got'] = [int(x) for x in m.group(2).split(',')
                                       if x.strip()]
                continue
            if line.startswith('wavelength_nm'):
                cols = line.split(',')
                continue
            if not cols:
                continue
            vals = line.split(',')
            if len(vals) < len(cols):
                continue
            d = dict(zip(cols, vals))
            try:
                wl = round(float(d['wavelength_nm']), 6)
                rows[wl] = {'N': int(float(d['total_counts'])),
                            'cps': float(d['cps']),
                            'nrec': int(float(d['nrec']))}
            except (KeyError, ValueError):
                continue
    return meta, rows


def find_latest(dir_, note, minutes):
    best = None
    for p in glob.glob(os.path.join(dir_, 'spectrum_*.csv')):
        if sp_paths.is_derived(p):
            continue
        d = sp_paths.parse_name(os.path.basename(p)) or {}
        if d.get('note') != note:
            continue
        if minutes and time.time() - os.path.getmtime(p) > minutes * 60:
            continue
        if best is None or os.path.getmtime(p) > os.path.getmtime(best):
            best = p
    return best


def main(argv=None):
    ap = argparse.ArgumentParser(description='nrec 真累加验证（只读）')
    ap.add_argument('--dir', default=sp_paths.SNAP_DIR,
                    help='数据目录（默认 %s）' % sp_paths.SNAP_DIR)
    ap.add_argument('--minutes', type=float, default=15,
                    help='只看最近 N 分钟内写出的文件（0=不限，默认 15）')
    ap.add_argument('--f1', default='', help='直接指定 nrec=1 的 CSV')
    ap.add_argument('--f8', default='', help='直接指定 nrec=8 的 CSV')
    args = ap.parse_args(argv)

    p1 = args.f1 or find_latest(args.dir, 'nrec1', args.minutes)
    p8 = args.f8 or find_latest(args.dir, 'nrec8', args.minutes)
    if not p1 or not p8:
        print('[缺文件] 没找到 %s 的 nrec1/nrec8 主数据。' % args.dir)
        print('  先跑 RUN_NREC_VERIFY.bat（或 --f1/--f8 指定两份 CSV）。')
        return 2

    m1, r1 = read_csv(p1)
    m8, r8 = read_csv(p8)
    common = sorted(set(r1) & set(r8))
    print('=' * 74)
    print(' nrec 真累加验证')
    print('=' * 74)
    print(' nrec=1 : %s' % os.path.basename(p1))
    print('          请求 %s，实际行 nrec=%s，尾行 got=%s'
          % (m1['nrec'], sorted({r1[w]['nrec'] for w in common}),
             m1['nrec_got']))
    print(' nrec=8 : %s' % os.path.basename(p8))
    print('          请求 %s，实际行 nrec=%s，尾行 got=%s'
          % (m8['nrec'], sorted({r8[w]['nrec'] for w in common}),
             m8['nrec_got']))
    if not common:
        print('  [FAIL] 两份文件没有公共波长点，无法比较。')
        return 1

    print('')
    print(' %-10s %10s %10s %7s %10s %10s %7s'
          % ('波长 nm', 'N(nrec1)', 'N(nrec8)', 'N比', 'cps1', 'cps8', 'acc'))
    accs = []
    for wl in common:
        a, b = r1[wl], r8[wl]
        ratio = (b['N'] / a['N']) if a['N'] else 0.0
        cps_ratio = (b['cps'] / a['cps']) if a['cps'] else 0.0
        acc = (ratio / cps_ratio) if cps_ratio else 0.0
        accs.append(acc)
        print(' %-10.4f %10d %10d %7.2f %10.1f %10.1f %7.2f'
              % (wl, a['N'], b['N'], ratio, a['cps'], b['cps'], acc))
    med = statistics.median(accs)
    got_ok = all(r8[wl]['nrec'] == 8 for wl in common)
    tail_ok = (m8['nrec_got'] is None
               or (8 in m8['nrec_got'] and 1 not in m8['nrec_got']))
    if m8['nrec_got'] is None:
        _tail_txt = u'无尾行（旧文件，按行判）'
    elif tail_ok:
        _tail_txt = u'是'
    else:
        _tail_txt = u'否'
    acc_ok = 6.0 <= med <= 10.0
    ok = got_ok and tail_ok and acc_ok

    print('')
    print(' 累计倍数中位数 acc = %.2f（期望 ≈8，容许 6.0~10.0）' % med)
    print(' 数据行 nrec 全为 8 : %s' % ('是' if got_ok else '否'))
    print(' 尾行 nrec_got 含 8且不含1 : %s' % _tail_txt)
    if ok:
        print(' [PASS] nrec 真累加生效：8 条/点，累计倍数 ≈8。')
        return 0
    print(' [FAIL] nrec 未按请求累加。')
    if not got_ok:
        print('        → 数据行 nrec 不是 8：仪器没接受 RSCN>1，或仍在跑旧代码。')
        print('        → 确认发布包 ≥rc69、daemon 已重启；看日志里的 RSCN issue。')
    elif not acc_ok:
        print('        → 行 nrec=8 但 N 没涨到 8 倍：读数累加/分母有问题。')
    return 1


if __name__ == '__main__':
    sys.exit(main())
