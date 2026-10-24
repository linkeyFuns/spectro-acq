# -*- coding: utf-8 -*-
r"""Verify wavelength residuals and the Hg-Ar line list.

Usage: py32\python.exe tools\verify_hg_spectrum.py [csv]
No argument: use baseline_200-1000nm_calibrated_20261022.csv.
Read-only; writes verify_hg_summary.txt.
"""
import io
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'py32'))
import sp_paths  # noqa: E402

HG = [(253.652, 'S'), (296.728, 'm'), (302.150, 'w'), (313.155, 'm'),
      (334.148, 'w'), (365.015, 'm'), (404.656, 'm'), (407.783, 'm'),
      (435.833, 'S'), (546.074, 'S'), (576.960, 'S'), (579.066, 'S')]
AR = [696.543, 706.722, 714.704, 727.294, 738.398, 750.387, 763.511,
      772.376, 794.818, 800.616, 811.531, 826.452, 842.465, 852.144,
      866.794, 912.297, 922.450]
ALL = [w for w, _ in HG] + AR
# 366.3 is a weak Hg line beside 365.0; the doubled values are second-order
# diffractions (the monochromator has no order-sorting filter).
ALL += [366.288] + [2.0 * w for w, _ in HG if 2.0 * w <= 1000.0]
REF = 435.833


def load(path):
    d = []
    for ln in io.open(path, encoding='utf-8', errors='replace'):
        if ln.startswith('#'):
            continue
        p = ln.split(',')
        if len(p) >= 2:
            try:
                d.append((float(p[0]), float(p[1])))
            except ValueError:
                pass
    return d


def near(d, w):
    seg = [(x, y) for x, y in d if abs(x - w) <= 0.8]
    return max(seg, key=lambda t: t[1]) if seg else None


def bg(d, w):
    xs = [y for x, y in d if 3 <= abs(x - w) <= 12
          and all(abs(x - t) > 1.5 for t in ALL)]
    return statistics.median(xs) if xs else 0.0


def main():
    if len(sys.argv) > 1:
        path = sys.argv[1]
    else:
        path = os.path.join(sp_paths.SNAP_DIR,
                            'baseline_200-1000nm_calibrated_20261022.csv')
        if not os.path.exists(path):
            fs = [os.path.join(sp_paths.SNAP_DIR, f)
                  for f in os.listdir(sp_paths.SNAP_DIR)
                  if f.startswith('spectrum_') and f.endswith('.csv')]
            path = max(fs, key=os.path.getmtime) if fs else ''
    d = load(path) if path and os.path.exists(path) else []
    if not d:
        print('no data:', path)
        return 2

    out = ['Hg-Ar spectrum verification',
           'file: %s' % os.path.basename(path),
           'points=%d  range=%.2f..%.2f nm' % (len(d), d[0][0], d[-1][0]),
           '',
           '%-9s %-2s %9s %8s %9s %8s %5s' %
           ('nominal', 'k', 'observed', 'resid', 'cps', 'S/B', 'tag')]
    ok = 0
    res = []
    pk = {}
    for w, k in HG:
        p = near(d, w)
        if not p:
            out.append('%-9.3f %-2s no data' % (w, k))
            continue
        b = bg(d, w)
        sb = p[1] / b if b > 0 else float('inf')
        r = p[0] - w
        tag = 'OK' if sb >= 3 else ('weak' if sb >= 2 else 'MISS')
        ok += 1 if tag == 'OK' else 0
        if sb >= 5:
            res.append(r)
        pk[w] = (p[0], p[1], b)
        out.append('%-9.3f %-2s %9.3f %+8.3f %9.0f %8.2f %5s'
                   % (w, k, p[0], r, p[1], sb, tag))

    mean = statistics.mean(res) if res else float('nan')
    std = statistics.pstdev(res) if len(res) > 1 else 0.0
    mx = max([abs(x) for x in res]) if res else float('nan')
    out += ['',
            'CALIBRATION n=%d mean=%+.3f std=%.3f max=%.3f'
            % (len(res), mean, std, mx),
            'CALIBRATION: %s' % ('PASS' if mx <= 0.06 else 'OFFSET %.3f nm' % mx),
            '']

    ar_ok = 0
    for w in AR:
        p = near(d, w)
        if p:
            b = bg(d, w)
            if b > 0 and p[1] / b >= 3:
                ar_ok += 1
    out.append('Ar lines visible (S/B>=3): %d/%d' % (ar_ok, len(AR)))
    out.append('')

    def rat(w):
        a, b = pk.get(w), pk.get(REF)
        if a and b and b[1] > b[2]:
            return (a[1] - a[2]) / (b[1] - b[2])
        return None

    for w in (253.652, 296.728, 313.155, 365.015, 404.656, 407.783,
              546.074, 576.960, 579.066):
        v = rat(w)
        out.append('  %-8.3f / 435.833 = %s' % (w, '%.4g' % v if v else '-'))
    out.append('')

    extra = []
    for i in range(1, len(d) - 1):
        x, y = d[i]
        if not (200.0 <= x <= 600.0):
            continue
        if y > d[i - 1][1] and y >= d[i + 1][1]:
            b = bg(d, x)
            if b > 0 and y / b >= 10 and all(abs(x - t) > 1.5 for t in ALL):
                extra.append((x, y, y / b))
    extra.sort(key=lambda t: -t[1])
    out.append('Unexpected strong peaks 200-600 nm '
               '(S/B>=10, >1.5 nm from known lines):')
    if extra:
        for x, y, sb in extra[:10]:
            out.append('  %.3f nm  %.0f cps  S/B %.1f' % (x, y, sb))
    else:
        out.append('  none')
    out.append('  (>600 nm is Ar-rich; not treated as unexpected)')
    out.append('')

    bad = []
    if ok < 12:
        bad.append('%d/12 Hg lines OK' % ok)
    r253, r546 = rat(253.652), rat(546.074)
    r577, r579 = rat(576.960), rat(579.066)
    if r253 is not None and r253 < 0.10:
        bad.append('253/435=%.3f (<0.10)' % r253)
    if r546 is not None and r546 < 0.15:
        bad.append('546/435=%.3f (<0.15)' % r546)
    if r577 and r579 and not 0.2 <= r577 / r579 <= 5.0:
        bad.append('577/579=%.2f' % (r577 / r579))
    if extra:
        bad.append('%d extra strong peak(s)' % len(extra))
    if bad:
        out.append('SPECTRUM: NOT a clean Hg-Ar standard: ' + '; '.join(bad))
    else:
        out.append('SPECTRUM: consistent with a standard Hg-Ar spectrum')

    text = '\n'.join(out)
    print(text)
    p = os.path.join(ROOT, 'verify_hg_summary.txt')
    with open(p, 'w', encoding='utf-8', newline='\r\n') as f:
        f.write(text + '\n')
    print('\nwritten: %s' % p)
    return 0


if __name__ == '__main__':
    sys.exit(main())
