# -*- coding: utf-8 -*-
"""Check a 250-800 baseline spectrum against the RK-HG line list."""
import glob
import io
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'py32'))
import sp_paths  # noqa: E402

LINES = [
    (253.652, 'Hg'), (296.728, 'Hg'), (302.150, 'Hg'), (313.155, 'Hg'),
    (334.148, 'Hg'), (365.015, 'Hg'), (404.656, 'Hg'), (407.783, 'Hg'),
    (435.833, 'Hg'), (546.074, 'Hg'), (576.960, 'Hg'), (579.066, 'Hg'),
    (696.543, 'Ar'), (706.722, 'Ar'), (714.704, 'Ar'), (727.294, 'Ar'),
    (738.398, 'Ar'), (750.387, 'Ar'), (763.511, 'Ar'), (772.376, 'Ar'),
    (794.818, 'Ar'), (800.616, 'Ar'), (811.531, 'Ar'), (826.452, 'Ar'),
    (842.465, 'Ar'), (852.144, 'Ar'), (866.794, 'Ar'), (912.297, 'Ar'),
    (922.450, 'Ar'),
]
REF = 435.833


def load(path):
    data = []
    head = ''
    for ln in io.open(path, encoding='utf-8', errors='replace'):
        if ln.startswith('#'):
            if not head:
                head = ln.strip()
            continue
        p = ln.split(',')
        if len(p) < 2:
            continue
        try:
            data.append((float(p[0]), float(p[1])))
        except ValueError:
            pass
    return head, data


def near(data, w, tol=1.0):
    seg = [(x, y) for x, y in data if abs(x - w) <= tol]
    return max(seg, key=lambda q: q[1]) if seg else None


def bg(data, w):
    xs = [y for x, y in data
          if 3.0 <= abs(x - w) <= 12.0
          and all(abs(x - t) > 1.5 for t, _ in LINES)]
    return statistics.median(xs) if xs else 0.0


def main():
    if len(sys.argv) > 1:
        path = sys.argv[1]
    else:
        fs = glob.glob(os.path.join(sp_paths.SNAP_DIR, 'spectrum_*.csv'))
        if not fs:
            print('no spectrum CSV in %s' % sp_paths.SNAP_DIR)
            return 2
        path = max(fs, key=os.path.getmtime)

    head, data = load(path)
    if not data:
        print('no data points: %s' % path)
        return 2

    r = near(data, REF)
    rb = bg(data, REF)
    rn = (r[1] - rb) if r else None

    out = []
    out.append('250-800 baseline line check  %s' % os.path.basename(path))
    out.append(head)
    out.append('points=%d  range=%.1f-%.1f nm' % (len(data), data[0][0], data[-1][0]))
    out.append('%-9s %-3s %2s %9s %9s %8s %8s %9s %s'
               % ('line(nm)', 'el', 'G', 'pos', 'cps', 'bg', 'S/B', 'rel435', 'tag'))
    shown = weak = missing = 0
    for w, el in LINES:
        pk = near(data, w)
        g = 1 if w <= 575 else 2
        if not pk:
            out.append('%-9.3f %-3s %2d  no data' % (w, el, g))
            missing += 1
            continue
        b = bg(data, w)
        sb = (pk[1] / b) if b > 0 else float('inf')
        rel = ((pk[1] - b) / rn) if rn and rn > 0 else None
        if sb >= 3:
            tag = 'OK'
            shown += 1
        elif sb >= 2:
            tag = 'weak'
            weak += 1
        else:
            tag = 'MISS'
            missing += 1
        out.append('%-9.3f %-3s %2d %9.3f %9.0f %8.0f %8.2f %9s %s'
                   % (w, el, g, pk[0], pk[1], b, sb,
                      ('%.3g' % rel) if rel is not None else '-', tag))
    out.append('')
    out.append('summary: OK=%d weak=%d missing=%d total=%d'
               % (shown, weak, missing, len(LINES)))
    out.append('note: G=1 for <=575 nm, G=2 for >575 nm; rel435 across the')
    out.append('      575 nm boundary mixes two gratings and is not comparable.')

    text = '\n'.join(out)
    print(text)
    p = os.path.join(ROOT, 'baseline_lines_summary.txt')
    with open(p, 'w', encoding='utf-8', newline='\r\n') as f:
        f.write(text + '\n')
    print('\nwritten: %s' % p)
    return 0


if __name__ == '__main__':
    sys.exit(main())
