# -*- coding: utf-8 -*-
"""全谱可行性检查：连续性、有没有死区、扣基线前后、检出哪些线。

判据与程序一致：净高/泊松σ ≥3 且 净高/本底 ≥3（2026-11-04 起的双闸门）。
"""
import glob
import io
import os
import re
import statistics as st
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))), 'py32'))
import sp_peaks  # noqa: E402

S = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SNAP = os.path.join(S, '现场验证_SR430快照')
pat = sys.argv[1] if len(sys.argv) > 1 else 'spectrum_200-800nm_step2nm*.csv'
files = sorted(glob.glob(os.path.join(SNAP, pat)), key=os.path.getmtime)
if not files:
    print('没找到 %s' % pat)
    raise SystemExit(1)
P = files[-1]

wl, cp, sub, win, hdr = [], [], [], 0.335544, []
for line in io.open(P, encoding='utf-8-sig', errors='replace').read().splitlines():
    if line.startswith('#'):
        hdr.append(line)
        m = re.search(r'window=([0-9.]+)s', line)
        if m:
            win = float(m.group(1))
        continue
    f = line.strip().split(',')
    if len(f) < 3 or f[0].lower().startswith('wave'):
        continue
    try:
        wl.append(float(f[0]))
        cp.append(float(f[1]))
        sub.append(float(f[2]))
    except ValueError:
        pass

print('文件：%s' % os.path.basename(P))
print('点数 %d  %.1f → %.1f nm  step %.2f  窗口 %.4f s' % (
    len(wl), wl[0], wl[-1], wl[1] - wl[0], win))
for h in hdr[:2]:
    if 'BG' in h.upper() or 'bg_mode' in h:
        print('  ' + h[:150])

print('\n分波段（raw cps / 扣基线后）')
print('%12s %10s %10s %10s' % ('波段', '中位', '最大', '扣后中位'))
for a in range(200, 800, 100):
    b = a + 99
    v = [(cp[i], sub[i]) for i in range(len(wl)) if a <= wl[i] <= b]
    if not v:
        continue
    print('%4d-%4d %10.0f %10.0f %10.0f' % (
        a, b, st.median([x[0] for x in v]), max(x[0] for x in v),
        st.median([x[1] for x in v])))

# 死区：连续 >=3 点计数率低于该波段中位的 10%
band = [st.median([v for w, v in zip(wl, cp) if a <= w <= a + 99])
        for a in range(200, 800, 100)]
dead = []
run = 0
for i in range(len(wl)):
    lo = band[min(int((wl[i] - 200) // 100), len(band) - 1)] * 0.1
    if cp[i] < lo:
        run += 1
    else:
        if run >= 3:
            dead.append((wl[i - run], wl[i - 1], run))
        run = 0
print('\n疑似死区（连续 ≥3 点 < 该段中位的 10%%）：%s' % (
    ', '.join('%.0f–%.0f nm(%d点)' % d for d in dead) or '无'))

# 局部极大 + 双闸门判峰
bg = st.median(cp)
peaks = []
for i in range(1, len(wl) - 1):
    if cp[i] <= cp[i - 1] or cp[i] < cp[i + 1]:
        continue
    idx = list(range(max(0, i - 3), min(len(cp), i + 4)))
    b0 = st.median([cp[j] for j in idx if abs(j - i) > 1]) or bg
    net = cp[i] - b0
    if net <= 0:
        continue
    sig = net / (cp[i] / win) ** 0.5
    snr = net / b0
    if sig >= 3 and snr >= 3:
        peaks.append((wl[i], cp[i], b0, net, sig, snr))
peaks.sort(key=lambda x: -x[1])
print('\n检出峰 %d 个（≥3σ 且 净高/本底 ≥3）：' % len(peaks))
for p in peaks[:16]:
    tag = sp_peaks.hg_tag(p[0], tol=0.5)
    print('  %7.2f nm  %9.0f cps  本底 %7.0f  SNR %5.1f  %5.0fσ  %s' % (
        p[0], p[1], p[2], p[5], p[4], tag or ''))
