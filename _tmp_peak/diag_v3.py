# -*- coding: utf-8 -*-
"""诊断：对正峰免疫的噪声尺度；Ar 线（工作气体）跨组比值一致性。"""
import sys
import numpy as np
from openpyxl import load_workbook
from scipy.ndimage import median_filter
sys.path.insert(0, r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
from lines3 import ATOMS, BANDS

P = r"C:\Users\15418\OneDrive\Desktop\波长测定数据汇总.xlsx"
wb = load_workbook(P, data_only=True); s = wb["Sheet1"]
wl = np.array([float(s.cell(r, 1).value) for r in range(3, 1004)])
names = [str(s.cell(2, c).value) for c in range(2, 8)]
Y = {n: np.array([float(s.cell(r, c).value) for r in range(3, 1004)])
     for c, n in zip(range(2, 8), names)}
NIST = [d for d in ATOMS if not d.get("lit")]

print("=== 噪声：负残差半边法（峰为正，负侧主要是随机噪声）===")
BASE, SIG = {}, {}
for k, y in Y.items():
    bl = median_filter(y, 51, mode="nearest")
    r = y - bl
    neg = r[r < 0]
    # 半正态：median(lower half) = -0.6745σ
    sg = float(-np.median(neg) / 0.6745)
    b = float(np.median(bl))
    for it in range(15):
        sel = np.abs(y - b) <= 3 * sg
        b2 = float(np.mean(y[sel]))
        r2 = y[sel] - b2
        neg2 = r2[r2 < 0]
        sg2 = float(-np.median(neg2) / 0.6745) if len(neg2) > 20 else sg
        if abs(b2 - b) < 1e-8 and abs(sg2 - sg) < 1e-8:
            b, sg = b2, sg2
            break
        b, sg = b2, sg2
    BASE[k], SIG[k] = b, sg
    print("  %-5s 基线=%8.2f  σ=%6.2f  无峰区=%4d  噪声均值=%+.2f" %
          (k, b, sg, int((np.abs(y - b) <= 3 * sg).sum()),
           float(np.mean(y[np.abs(y - b) <= 3 * sg] - b))))

print("\n=== 孤立 Ar 线（工作气体，不与 Al/N 线或 N2 带头混叠）跨组比值 ===")
OFF = 0.22
iref = names.index("3_1")
cands = []
for d in NIST:
    c = d["w"] + OFF
    if not (350.4 <= c <= 449.6):
        continue
    if not d["sp"].startswith("Ar") or d["I"] < 50:
        continue
    near = [x for x in NIST if x is not d and abs(x["w"] + OFF - c) <= 0.45
            and not x["sp"].startswith("Ar")]
    band = [b for b in BANDS if abs(b["w"] + OFF - c) <= 0.60]
    if near or band:
        continue
    sel = np.where(np.abs(wl - c) <= 0.25)[0]
    if not len(sel):
        continue
    H = np.array([float(np.max((Y[k] - BASE[k])[sel])) for k in names])
    if H[iref] < 10 * SIG["3_1"] or H.min() <= 0:
        continue
    cands.append((d, H))
print("候选 Ar 线 n=%d" % len(cands))
print("%-10s %-7s %6s %9s  %s" % ("NIST nm", "sp", "I", "3_1净高", "相对 3_1 的比值（6组）"))
for d, H in cands:
    print("%-10.4f %-7s %6g %9.0f  %s" %
          (d["w"], d["sp"], d["I"], H[iref],
           " ".join("%.3f" % v for v in H / H[iref])))
R = np.array([H / H[iref] for d, H in cands])
print("\n逐组中位比 / IQR / 范围:")
for g, k in enumerate(names):
    v = R[:, g]
    print("  %-5s 中位 %.4f  IQR %.4f  范围 [%.3f, %.3f]" %
          (k, np.median(v), np.percentile(v, 75) - np.percentile(v, 25), v.min(), v.max()))
print("\n各线相对「所有线中位尺度」的对数残差（稳定性，越小越稳）:")
S = np.median(R, axis=1)
for (d, H), sg in zip(cands, S):
    norm = (H / H[iref]) / sg
    dev = float(np.median(np.abs(np.log(norm))))
    print("  %.4f %-7s dev=%.3f" % (d["w"], d["sp"], dev))
