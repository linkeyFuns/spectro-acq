# -*- coding: utf-8 -*-
"""用软件自己的判峰器给"遮光无峰 / 汞灯出峰"下判定。

判据取 sp_peaks.line_metrics：signif = 净峰高 / 泊松σ，>= TH['signif'](3) 算检出。
遮光时要求 detected=False；开灯时要求 detected=True 且峰位偏差在容差内。
"""
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))), 'py32'))
import sp_peaks  # noqa: E402


def load(p):
    wl, cp = [], []
    for line in io.open(p, encoding='utf-8-sig', errors='replace').read().splitlines():
        if line.startswith('#'):
            continue
        f = line.strip().split(',')
        if len(f) < 2 or f[0].lower().startswith('wave'):
            continue
        try:
            wl.append(float(f[0]))
            cp.append(float(f[1]))
        except ValueError:
            pass
    return wl, cp


for arg in sys.argv[1:]:
    path, nominal = arg.rsplit('@', 1)
    wl, cp = load(path)
    m = sp_peaks.line_metrics(wl, cp, bg=None, nominal=float(nominal),
                              window_s=0.335544,
                              step=round(wl[1] - wl[0], 4) if len(wl) > 1 else None)
    verdict = '有峰' if m['detected'] else '无峰'
    print('%-46s %s' % (os.path.basename(path)[:46], verdict))
    print('   峰位 %.2f nm  峰高 %.0f cps  本底 %.0f  净高 %.0f  σ %.0f  signif %.1f  SNR %.1f' % (
        m['peak_nm'] or -1, m['peak_cps'] or 0, m['bg'] or 0, m['net'] or 0,
        m['sigma'] or 0, m['signif'] or 0, m['snr'] or 0))
    if m['issues']:
        print('   提示: %s' % '；'.join(m['issues']))
