# -*- coding: utf-8 -*-
import sys
import numpy as np
from openpyxl import load_workbook
from scipy.ndimage import median_filter, percentile_filter
from scipy.signal import find_peaks
sys.path.insert(0, r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
from lines3 import ATOMS, BANDS

P = r"C:\Users\15418\OneDrive\Desktop\波长测定数据汇总.xlsx"
wb = load_workbook(P, data_only=True); s = wb["Sheet1"]
wl = np.array([float(s.cell(r, 1).value) for r in range(3, 1004)])
names = [str(s.cell(2, c).value) for c in range(2, 8)]
Y = {n: np.array([float(s.cell(r, c).value) for r in range(3, 1004)])
     for c, n in zip(range(2, 8), names)}
NIST = [d for d in ATOMS if not d.get("lit")]

print("=== 组2 噪声污染诊断 ===")
y = Y["2"]
bl = median_filter(y, 51, mode="nearest")
r = y - bl
print("残差分位:", {p: round(float(np.percentile(r, p)), 1) for p in [1, 5, 25, 50, 75, 95, 99]})
print("残差 >500 的点数:", int((r > 500).sum()), " >1000:", int((r > 1000).sum()))
idx = np.argsort(r)[-15:][::-1]
print("最大 15 个正残差:", [(round(float(wl[j]), 1), round(float(r[j]))) for j in idx])
# 用百分位滤波(25%)作基线再看
bl25 = percentile_filter(y, percentile=25, size=51, mode="nearest")
r25 = y - bl25
sig25 = 1.4826 * np.median(np.abs(r25 - np.median(r25)))
print("25分位基线法 σ=%.1f, 无峰区(|r25|<=3σ)占比=%.3f" %
      (sig25, float((np.abs(r25) <= 3 * sig25).mean())))
for k, yy in Y.items():
    b = median_filter(yy, 51, mode="nearest")
    rr = yy - b
    sg = 1.4826 * np.median(np.abs(rr - np.median(rr)))
    b25 = percentile_filter(yy, percentile=25, size=51, mode="nearest")
    rr25 = yy - b25
    sg25 = 1.4826 * np.median(np.abs(rr25 - np.median(rr25)))
    print("  %-5s σ(中值)=%7.1f  σ(25分位)=%7.1f  median(滚动中值)=%8.1f  p25(y)=%8.1f" %
          (k, sg, sg25, float(np.median(b)), float(np.percentile(yy, 25))))

print("\n=== 共有强峰（在 3_1 上检测，再看 6 组一致性）===")
BASE = {}
for k, yy in Y.items():
    b = median_filter(yy, 51, mode="nearest")
    BASE[k] = float(np.median(b))
SIG = {}
for k, yy in Y.items():
    rr = yy - median_filter(yy, 51, mode="nearest")
    SIG[k] = 1.4826 * np.median(np.abs(rr - np.median(rr)))
OFF = 0.22
yr = Y["3_1"] - BASE["3_1"]
p, pr = find_peaks(yr, prominence=10 * SIG["3_1"], distance=2, width=1)
print("3_1 上 prominence>=10σ 的峰数:", len(p))
cand = []
for i, j in enumerate(p):
    w = float(wl[j])
    hits = [d for d in NIST if abs(w - (d["w"] + OFF)) <= 0.4]
    sp = max(hits, key=lambda d: d["I"])["sp"] if hits else "?"
    hs = []
    for k in names:
        sel = np.where(np.abs(wl - w) <= 0.2)[0]
        hs.append(float(np.max((Y[k] - BASE[k])[sel])))
    hs = np.array(hs)
    if hs.min() <= 0:
        continue
    # 扣整体尺度后的残差 CV
    scale = hs / hs[names.index("3_1")]
    norm = hs / np.median(hs)
    cv = float(np.std(norm) / np.mean(norm))
    cand.append((w, sp, hs, cv))
cand.sort(key=lambda z: -z[2].mean())
print("\n%-8s %-7s %10s %8s %s" % ("波长", "归属", "3_1净高", "CV", "6组净高"))
for w, sp, hs, cv in cand[:30]:
    print("%-8.1f %-7s %10.0f %8.3f %s" %
          (w, sp, hs[names.index("3_1")], cv, " ".join("%8.0f" % v for v in hs)))
print("\nCV 最小的 15 个（强度>2000）:")
for w, sp, hs, cv in sorted([c for c in cand if c[2].mean() > 2000], key=lambda z: z[3])[:15]:
    print("  %.1f %-7s 均高=%9.0f CV=%.3f" % (w, sp, hs.mean(), cv))
