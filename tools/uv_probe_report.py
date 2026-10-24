# -*- coding: utf-8 -*-
"""UV 探针汇总：读最近 N 分钟的 wlcal CSV，按谱线取最新，打印 cps/bg 和比值。

用法：py32\\python.exe tools\\uv_probe_report.py --minutes 15
"""
import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import filter_sweep_report as fsr  # noqa: E402

LINES = (253.65, 365.02, 435.84, 546.07)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--minutes', type=float, default=15,
                    help='只看最近 N 分钟的 CSV（默认 15）')
    args = ap.parse_args()

    rows = fsr.load(args.minutes / 60.0)
    if not rows:
        print('没有最近 %g 分钟的 wlcal CSV（目录：%s）'
              % (args.minutes, fsr.sp_paths.SNAP_DIR))
        return 2

    best = {}
    for r in rows:
        k = round(r['nominal'], 2)
        if k not in best or r['mtime'] > best[k]['mtime']:
            best[k] = r

    out = []
    out.append('UV 探针汇总  %s' % time.strftime('%Y-%m-%d %H:%M:%S'))
    out.append('CSV 目录: %s' % fsr.sp_paths.SNAP_DIR)
    out.append('取最近 %g 分钟内每条线的最新一次' % args.minutes)
    out.append('')
    out.append('%-9s %10s %8s %8s %9s %8s'
               % ('线(nm)', 'cps', 'bg', 'S/B', '峰位', 'trusted'))
    for nom in LINES:
        r = best.get(round(nom, 2))
        if not r:
            out.append('%-9.2f %10s' % (nom, '-'))
            continue
        out.append('%-9.2f %10.4g %8.0f %8.2f %9.3f %8s'
                   % (nom, r['cps'], r['bg'], r['sb'],
                      r['peak_nm'] if r['peak_nm'] is not None else -1,
                      r['trusted']))

    def ratio(a, b):
        ra, rb = best.get(round(a, 2)), best.get(round(b, 2))
        if ra and rb and rb['cps'] > 0:
            return ra['cps'] / rb['cps']
        return None

    out.append('')
    for label, a, b in (('253/435', 253.65, 435.84),
                        ('365/435', 365.02, 435.84),
                        ('253/546', 253.65, 546.07)):
        v = ratio(a, b)
        out.append('%-9s %s' % (label, ('%.5g' % v) if v is not None else '-'))
    out.append('')
    out.append('判读：253/435 从 0.0055 升到 >=0.05 → 刚移除的那一段是 UV 瓶颈；')
    out.append('      基本不变 → 瓶颈还在下游（光纤/单色仪）或灯本身。')

    text = '\n'.join(out)
    print(text)
    path = os.path.join(os.path.dirname(HERE), 'uv_probe_summary.txt')
    with open(path, 'w', encoding='utf-8', newline='\r\n') as f:
        f.write(text + '\n')
    print('\n已写: %s' % path)
    return 0


if __name__ == '__main__':
    sys.exit(main())
