# -*- coding: utf-8 -*-
"""列出全部可用 Ar 线在「宽窗自身峰顶+局部基线」下的跨组比值，供定标挑选。"""
import sys
import numpy as np
from openpyxl import load_workbook
from scipy.ndimage import percentile_filter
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
iref = names.index("3_1")
BASE, SIG = {}, {}
for k, y in Y.items():
    lo = percentile_filter(y, percentile=25, size=51, mode="nearest")
    neg = (y - lo)[(y - lo) < 0]
    sg = float(-np.median(neg) / 0.6745)
    BASE[k], SIG[k] = float(np.median(lo) + 0.6745 * sg), sg
y = Y["3_3"] - BASE["3_3"]
p, pr = find_peaks(y, prominence=3 * SIG["3_3"], distance=2, width=1)
cl = []
for i, j in enumerate(p):
    h = [d for d in NIST if abs(wl[j] - d["w"]) <= 0.4]
    if len(h) == 1 and pr["prominences"][i] / SIG["3_3"] >= 10:
        cl.append(float(wl[j] - h[0]["w"]))
OFF = float(np.median(cl))
print("offset", round(OFF, 4), "基线", {k: round(v, 1) for k, v in BASE.items()})

def net_peak(k, c, half=0.45, edge=0.30):
    core = np.where(np.abs(wl - c) <= half + 1e-9)[0]
    lf = np.where((wl >= c-half-edge) & (wl <= c-half))[0]
    rt = np.where((wl >= c+half) & (wl <= c+half+edge))[0]
    if len(core) < 3 or len(lf) < 2 or len(rt) < 2: return None, None
    x0, y0 = float(np.mean(wl[lf])), float(np.median(Y[k][lf]))
    x1, y1 = float(np.mean(wl[rt])), float(np.median(Y[k][rt]))
    loc = y0 + (y1-y0)/(x1-x0)*(wl[core]-x0)
    net = Y[k][core]-loc
    j = int(np.argmax(net))
    return float(net[j]), float(wl[core[j]])

print("\n%-10s %-7s %5s %8s %8s  %s" %
      ("NIST nm", "sp", "I", "3_1净高", "3_0净高", "6组比值(相对3_1)  混叠标记"))
allr = []
for d in NIST:
    c = d["w"] + OFF
    if not (350.6 <= c <= 449.4) or not d["sp"].startswith("Ar") or d["I"] < 30:
        continue
    H = np.array([net_peak(k, c)[0] for k in names], dtype=float)
    if np.any(~np.isfinite(H)) or H[iref] < 800 or H.min() <= 0:
        continue
    near = [x for x in NIST if x is not d and abs(x["w"]+OFF-c) <= 0.45]
    tag = ",".join("%s %.4f" % (x["sp"], x["w"]) for x in near if not x["sp"].startswith("Ar")) or "—"
    band = [b for b in BANDS if abs(b["w"]+OFF-c) <= 0.5]
    if band: tag += " |N2带"
    r = H/H[iref]
    allr.append((d, H, r, tag))
    print("%-10.4f %-7s %5g %8.0f %8.0f  %s  %s" %
          (d["w"], d["sp"], d["I"], H[iref], H[names.index("3_0")],
           " ".join("%.3f" % v for v in r), tag))
print("\n共 %d 条" % len(allr))
R = np.array([x[2] for x in allr])
print("\n逐组中位 / IQR / 范围:")
for g, k in enumerate(names):
    v = R[:, g]
    print("  %-5s 中位 %.4f IQR %.4f [%.3f, %.3f]" %
          (k, np.median(v), np.percentile(v,75)-np.percentile(v,25), v.min(), v.max()))
