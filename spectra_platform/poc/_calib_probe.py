# -*- coding: utf-8 -*-
"""口径校准探针：用原始三靶表反推基线算法，目标是复现已发表净强度。

已发表值（峰指认结论表_三块Al靶_20261112.md）：
  394.6 nm  靶1 100258.0 / 靶2 84802.5 / 靶3 13631.6
  396.4 nm  靶1 142398.5 / 靶2 143560.8 / 靶3 21386.2
  390.3 nm  靶1 6327.0 / 靶2 4065.1 / 靶3 780.9
本底口径：窗口中位数（±1.5 nm，5 点平滑）。
"""
import re
import statistics
import sys
import zipfile
import xml.etree.ElementTree as ET

XLSX = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak\新旧Al靶光谱对比1_原始备份_20261112.xlsx'
M = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
NS = {'m': M[1:-1]}


def read_sheet(path, sheet_index=0):
    z = zipfile.ZipFile(path)
    names = sorted(n for n in z.namelist()
                   if re.match(r'xl/worksheets/sheet\d+\.xml$', n))
    root = ET.fromstring(z.read(names[sheet_index]))
    rows = []
    for r in root.findall('.//m:row', NS):
        vals = {}
        for c in r.findall('m:c', NS):
            ref = c.get('r')
            col = re.match(r'[A-Z]+', ref).group(0)
            v = c.find('m:v', NS)
            txt = v.text if v is not None else None
            if txt is not None:
                vals[col] = txt
        rows.append(vals)
    return rows


def load_series():
    rows = read_sheet(XLSX)
    wl, t1, t2, t3 = [], [], [], []
    for r in rows[1:]:
        if 'A' not in r:
            continue
        try:
            wl.append(float(r['A']))
            t1.append(float(r.get('B', 'nan')))
            t2.append(float(r.get('C', 'nan')))
            t3.append(float(r.get('D', 'nan')))
        except ValueError:
            continue
    return wl, t1, t2, t3


def window_median(y, half_nm, step):
    """±half 窗口内的中位数（按点数算窗口，不假设等间距）。"""
    h = int(round(half_nm / step))
    out = []
    n = len(y)
    for i in range(n):
        lo, hi = max(0, i - h), min(n, i + h + 1)
        out.append(statistics.median(y[lo:hi]))
    return out


def smooth5(y):
    out = []
    n = len(y)
    for i in range(n):
        lo, hi = max(0, i - 2), min(n, i + 3)
        out.append(sum(y[lo:hi]) / (hi - lo))
    return out


def main():
    wl, t1, t2, t3 = load_series()
    print('points', len(wl), 'range', wl[0], wl[-1])
    step = round(wl[1] - wl[0], 6)
    print('step', step)
    # 缺口检测
    gaps = [(wl[i], wl[i + 1]) for i in range(len(wl) - 1)
            if wl[i + 1] - wl[i] > step * 1.5]
    print('gaps', gaps)

    targets = {'靶1': t1, '靶2': t2, '靶3': t3}
    expect = {
        394.6: (100258.0, 84802.5, 13631.6),
        396.4: (142398.5, 143560.8, 21386.2),
        390.3: (6327.0, 4065.1, 780.9),
    }
    idx = {round(x, 4): i for i, x in enumerate(wl)}

    variants = {
        'median±1.5 → smooth5': lambda y: smooth5(window_median(y, 1.5, step)),
        'median±1.5 不平滑': lambda y: window_median(y, 1.5, step),
        'median±1.5 → smooth5 ×2': lambda y: smooth5(smooth5(window_median(y, 1.5, step))),
    }
    for vname, fn in variants.items():
        print('\n===', vname)
        for lam, exps in expect.items():
            i = idx.get(lam)
            if i is None:
                print('  missing', lam)
                continue
            row = []
            for (tname, y), exp in zip(targets.items(), exps):
                base = fn(y)[i]
                row.append('%s 净=%.1f (期望%.1f, Δ%.1f) 本底=%.1f' % (
                    tname, y[i] - base, exp, y[i] - base - exp, base))
            print(' ', lam, ' | '.join(row))


if __name__ == '__main__':
    main()
