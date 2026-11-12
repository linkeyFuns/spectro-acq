# -*- coding: utf-8 -*-
"""全表口径比对：原始三靶表 vs 已发表《数据处理方案》净强度列。

判据：每条参考线在 ±0.20 nm 窗口内取最大值点作为峰位；
净强度 = 原始 − 窗口中位数（±1.5 nm）。
输出：位置一致数、净强度逐值偏差分布、偏差最大的若干条。
"""
import statistics
from _calib_probe import load_series
from _inspect_xlsx import col_index, NS
import re
import zipfile
import xml.etree.ElementTree as ET

PLAN = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\峰指认对比_三块Al靶_数据处理方案_20261112.xlsx'


def read_rows(path, sheet_index=1):
    z = zipfile.ZipFile(path)
    names = sorted(n for n in z.namelist()
                   if re.match(r'xl/worksheets/sheet\d+\.xml$', n))
    root = ET.fromstring(z.read(names[sheet_index]))
    out = []
    for r in root.findall('.//m:row', NS):
        vals = {}
        for c in r.findall('m:c', NS):
            col = col_index(c.get('r'))
            v = c.find('m:v', NS)
            if v is None:
                isn = c.find('m:is', NS)
                txt = ''.join(t.text or '' for t in isn.iter(
                    '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t')) if isn is not None else ''
            else:
                txt = v.text
            vals[col] = txt
        out.append(vals)
    return out


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def window_median(y, i, h):
    lo, hi = max(0, i - h), min(len(y), i + h + 1)
    return statistics.median(y[lo:hi])


def main():
    wl, t1, t2, t3 = load_series()
    step = round(wl[1] - wl[0], 6)
    h = int(round(1.5 / step))
    win = int(round(0.20 / step))
    idx = {round(x, 4): i for i, x in enumerate(wl)}

    rows = read_rows(PLAN, 1)          # sheet2: 主表(扣本底+归一化)
    header = rows[0]
    print('header:', [header.get(i) for i in range(14)])
    series = {'1': t1, '2': t2, '3': t3}
    stats = {k: {'pos': 0, 'neg': 0, 'dups': []} for k in series}
    deltas = {k: [] for k in series}
    n = 0
    for r in rows[1:]:
        ref = num(r.get(0))
        if ref is None:
            continue
        center = ref + 0.226          # 系统偏差：预测实测位置
        i0 = min(range(len(wl)), key=lambda t: abs(wl[t] - center))
        if abs(wl[i0] - center) > 0.5:
            continue
        n += 1
        for k, col_pos, col_net in (('1', 2, 3), ('2', 4, 5), ('3', 6, 7)):
            y = series[k]
            lo, hi = max(0, i0 - win), min(len(y), i0 + win + 1)
            j = max(range(lo, hi), key=lambda t: y[t])
            pos = wl[j]
            net = y[j] - window_median(y, j, h)
            exp_pos = num(r.get(col_pos))
            exp_net = num(r.get(col_net))
            if exp_pos is None or exp_net is None:
                continue
            if abs(pos - exp_pos) < 0.001:
                stats[k]['pos'] += 1
            else:
                stats[k]['dups'].append((ref, pos, exp_pos))
            if abs(net - exp_net) < 0.6:
                stats[k]['neg'] += 1
            deltas[k].append((abs(net - exp_net), ref, net, exp_net))

    print('\nrows compared:', n)
    for k in series:
        d = sorted(deltas[k], reverse=True)
        med = statistics.median([x[0] for x in deltas[k]]) if deltas[k] else 0
        print('靶%s 位置一致 %d/%d  净强度一致(<0.6) %d/%d  中位偏差 %.1f' % (
            k, stats[k]['pos'], n, stats[k]['neg'], n, med))
        print('   最大偏差前 4:', ['%.1f@%s(算%.1f/表%.1f)' % (x[0], x[1], x[2], x[3])
                                   for x in d[:4]])
        if stats[k]['dups'][:3]:
            print('   位置不符样例:', stats[k]['dups'][:3])


if __name__ == '__main__':
    main()
