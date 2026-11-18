# -*- coding: utf-8 -*-
"""两列数据（3 / 3_1）客观探查：基线、噪声、逐点比值、峰位一致性。"""
import csv
import numpy as np
from scipy.ndimage import median_filter, percentile_filter
from scipy.signal import find_peaks

rows = list(csv.DictReader(open("pair_wl.csv", encoding="utf-8-sig")))
wl = np.array([float(r["wl"]) for r in rows])
A = np.array([float(r["3"]) for r in rows])      # 组A = 列"3"
B = np.array([float(r["3_1"]) for r in rows])    # 组B = 列"3_1"

print("n =", len(wl), "wl", wl[0], "->", wl[-1], "step", round(wl[1]-wl[0], 3))

# 基线（5.1nm 25分位）+ 噪声（1.4826*MAD 残差）
def stats(y):
    base = percentile_filter(y, size=51, percentile=25, mode="nearest")
    resid = y - median_filter(y, size=51, mode="nearest")
    sigma = 1.4826 * np.median(np.abs(resid - np.median(resid)))
    return base, sigma

bA, sA = stats(A)
bB, sB = stats(B)
print("组A: 基线中位 %.1f  sigma %.1f  原始中位 %.1f  max %.1f @ %.1fnm" %
      (np.median(bA), sA, np.median(A), A.max(), wl[A.argmax()]))
print("组B: 基线中位 %.1f  sigma %.1f  原始中位 %.1f  max %.1f @ %.1fnm" %
      (np.median(bB), sB, np.median(B), B.max(), wl[B.argmax()]))

# 逐点比值（只在两组都明显高于基线处，避免噪声爆炸）
nA, nB = A - bA, B - bB
for thr in (3, 10, 30, 100):
    m = (nA >= thr*sA) & (nB >= thr*sB)
    r = nB[m] / nA[m]
    print("净峰都>=%3dσ: n=%3d  比值B/A 中位 %.3f  5-95%% [%.3f, %.3f]  IQR %.3f" %
          (thr, m.sum(), np.median(r), np.percentile(r,5), np.percentile(r,95),
           np.percentile(r,75)-np.percentile(r,25)))

# 全谱相关（对数尺度，压缩强峰主导）
la, lb = np.log1p(np.maximum(nA,0)), np.log1p(np.maximum(nB,0))
print("log(净) Pearson r = %.4f ; 净 Pearson r = %.4f" %
      (np.corrcoef(la,lb)[0,1], np.corrcoef(nA,nB)[0,1]))

# 峰检测
def peaks(y, sigma):
    p, pr = find_peaks(y, prominence=3*sigma, distance=2, width=1)
    return [(round(wl[k],1), round(y[k],1), round(pr["prominences"][i]/sigma,1)) for i,k in enumerate(p)]
PA, PB = peaks(A,sA), peaks(B,sB)
print("组A 峰数", len(PA), "组B 峰数", len(PB))
# 峰位匹配
wa = np.array([p[0] for p in PA]); wb = np.array([p[0] for p in PB])
common = 0
for x in wa:
    if np.min(np.abs(wb-x)) <= 0.15: common += 1
print("两组峰位±0.15nm 匹配:", common, "/", len(wa))

# 强峰逐点对比（A 净峰最高的前 15）
order = np.argsort(nA)[-15:][::-1]
print("\n最强 15 点： wl / A净 / B净 / B净/A净")
for j in order:
    print("  %.1f  %9.1f %9.1f   %.3f" % (wl[j], nA[j], nB[j], nB[j]/nA[j] if nA[j]>0 else float('nan')))
