# -*- coding: utf-8 -*-
"""按用户修正的口径重算：基线=零均值随机噪声取零后的整体偏移；
缩放因子取自"基本只受收光偏移影响"的稳定强 Ar 线。"""
import sys
import numpy as np
from openpyxl import load_workbook
from scipy.ndimage import median_filter
from scipy.signal import find_peaks

sys.path.insert(0, r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
from lines3 import ATOMS, BANDS

P = r"C:\Users\15418\OneDrive\Desktop\波长测定数据汇总.xlsx"
wb = load_workbook(P, data_only=True)
s = wb["Sheet1"]
wl = np.array([float(s.cell(r, 1).value) for r in range(3, 1004)])
names = [str(s.cell(2, c).value) for c in range(2, 8)]
Y = {n: np.array([float(s.cell(r, c).value) for r in range(3, 1004)])
     for c, n in zip(range(2, 8), names)}
NIST = [d for d in ATOMS if not d.get("lit")]

print("=== 1 基线：零均值噪声取零后的整体偏移 ===")
BASE, SIG = {}, {}
for k, y in Y.items():
    bl = median_filter(y, size=51, mode="nearest")      # 5.1 nm 中值：去掉窄峰
    resid = y - bl
    sig = 1.4826 * np.median(np.abs(resid - np.median(resid)))
    flat = np.abs(resid) <= 3 * sig                     # 无峰区（含正负随机噪声）
    b_flat = float(np.mean(y[flat]))                    # 噪声取零后的整体偏移
    b_bl = float(np.median(bl))
    BASE[k], SIG[k] = b_flat, sig
    print("%-5s 基线(无峰区均值)=%8.2f  median(滚动中值)=%8.2f  σ=%6.2f  "
          "min=%8.1f  p25=%7.1f  中位=%7.1f  噪声均值=%+.2f" %
          (k, b_flat, b_bl, sig, y.min(), np.percentile(y, 25), np.median(y),
           resid[flat].mean()))

print("\n=== 2 波长系统偏差（用最强组孤立强单线）===")
strong = max(names, key=lambda k: Y[k].max())
y = Y[strong]
bl = median_filter(y, size=51, mode="nearest")
resid = y - bl
sig = 1.4826 * np.median(np.abs(resid - np.median(resid)))
p, pr = find_peaks(y, prominence=3 * sig, distance=2, width=1)
clean = []
for i, j in enumerate(p):
    hits = [d for d in NIST if abs(wl[j] - d["w"]) <= 0.4]
    if len(hits) == 1 and pr["prominences"][i] / sig >= 10:
        clean.append(float(wl[j] - hits[0]["w"]))
OFFSET = float(np.median(clean))
print("参考组 %s, n=%d, offset=%+.4f nm, spread=%s" %
      (strong, len(clean), OFFSET, [round(v, 2) for v in sorted(clean)]))

print("\n=== 3 候选 Ar 线（工作气体，排除 Al/N/分子带混叠）===")
cands = []
for d in NIST:
    c = d["w"] + OFFSET
    if not (350.4 <= c <= 449.6):
        continue
    if not d["sp"].startswith("Ar") or d["I"] < 50:
        continue
    near = [x for x in NIST if x is not d and abs(x["w"] + OFFSET - c) <= 0.45
            and not x["sp"].startswith("Ar")]
    band = [b for b in BANDS if abs(b["w"] + OFFSET - c) <= 0.60]
    if near or band:
        continue
    cands.append(d)
print("候选线 n=%d" % len(cands))

H = {}
for d in cands:
    c = d["w"] + OFFSET
    sel = np.where(np.abs(wl - c) <= 0.35)[0]
    if not len(sel):
        continue
    for k in names:
        j = sel[np.argmax(Y[k][sel])]
        H[(d["w"], k)] = float(Y[k][j] - BASE[k])

rows = []
for d in cands:
    hs = [H.get((d["w"], k), np.nan) for k in names]
    if any((not np.isfinite(v)) or v < 10 * SIG[k] for v, k in zip(hs, names)):
        continue
    rows.append((d, hs))
print("全部 6 组均 >=10σ 的线 n=%d" % len(rows))
for d, hs in rows:
    print("  %.4f %-6s I=%-5g 净峰高 %s" %
          (d["w"], d["sp"], d["I"], " ".join("%9.0f" % v for v in hs)))

print("\n=== 4 稳定性：扣除各组整体尺度后的残差 ===")
ref = "3_1"
iref = names.index(ref)
# 初始尺度：所有候选线比值的中位数
s = {k: float(np.median([hs[i] / hs[iref] for d, hs in rows])) for i, k in enumerate(names)}
# 迭代 3 次，剔除残差大的线
keep = list(range(len(rows)))
for it in range(3):
    cv = []
    for q in keep:
        hs = rows[q][1]
        norm = [hs[i] / s[k] for i, k in enumerate(names)]
        cv.append(float(np.std(norm) / np.mean(norm)))
    med = float(np.median(cv))
    keep = [q for q, c in zip(keep, cv) if c <= 1.5 * med + 1e-9]
    s = {k: float(np.median([rows[q][1][i] / rows[q][1][iref] for q in keep]))
         for i, k in enumerate(names)}
    print(" iter%d 保留 %d/%d 条, 中位CV=%.4f" % (it + 1, len(keep), len(rows), med))

print("\n保留的稳定强线：")
for q in keep:
    d, hs = rows[q]
    print("  %.4f %-6s I=%-5g %s" % (d["w"], d["sp"], d["I"],
                                     " ".join("%9.0f" % v for v in hs)))
print("\n各组相对 3_1 的尺度 s_g =", {k: round(v, 6) for k, v in s.items()})
F = {k: 1.0 / s[k] for k in names}
print("缩放因子 f_g = 1/s_g =", {k: round(v, 6) for k, v in F.items()})
print("\n缩放后各组峰高（减基线后 × f）:")
for k in names:
    net = Y[k] - BASE[k]
    print("  %-5s 净峰高=%9.1f → 缩放后=%9.1f" % (k, net.max(), net.max() * F[k]))
