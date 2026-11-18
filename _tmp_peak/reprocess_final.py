# -*- coding: utf-8 -*-
"""按用户修正口径重算 6 组光谱：
1) 基线 = 零均值随机噪声取零后的整体偏移 = 无峰区（迭代 3sigma 截尾）均值。
2) 缩放基准峰 = 从共有强峰里，迭代剔除"扣除各组整体尺度后残差大"的峰，
   保留强度高且跨组一致（基本只受收光偏移影响）的峰；以 3_1 为基准。
3) 处理后值 = (原值 - 基线_g) * f_g。负值保留（随机噪声本就零均值，不截断）。
输出 processed.csv 供写入工作簿。
"""
import csv
import sys
import numpy as np
from openpyxl import load_workbook
from scipy.signal import find_peaks

sys.path.insert(0, r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
from lines3 import ATOMS

SRC = r"C:\Users\15418\OneDrive\Desktop\波长测定数据汇总.xlsx"
OUT = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak"
wb = load_workbook(SRC, data_only=True)
s = wb["Sheet1"]
wl = np.array([float(s.cell(r, 1).value) for r in range(3, 1004)])
names = [str(s.cell(2, c).value) for c in range(2, 8)]
Y = {n: np.array([float(s.cell(r, c).value) for r in range(3, 1004)])
     for c, n in zip(range(2, 8), names)}
NIST = [d for d in ATOMS if not d.get("lit")]
REF = "3_1"
iref = names.index(REF)

# ---------------------------------------------------------------- 1 基线 / 噪声
BASE, SIG, FLAT = {}, {}, {}
for k, y in Y.items():
    # 初值用中位数与 MAD：峰稀疏，MAD 由无峰区噪声主导
    b = float(np.median(y))
    sg = 1.4826 * np.median(np.abs(y - b))
    for it in range(12):
        sel = np.abs(y - b) <= 3 * sg
        b_new = float(np.mean(y[sel]))
        # 噪声由截尾区残差重新估计（零均值假设下用双侧 MAD）
        r = y[sel] - b_new
        sg_new = 1.4826 * np.median(np.abs(r - np.median(r)))
        if abs(b_new - b) < 1e-9 and abs(sg_new - sg) < 1e-9:
            b, sg = b_new, sg_new
            break
        b, sg = b_new, sg_new
    sel = np.abs(y - b) <= 3 * sg
    BASE[k], SIG[k], FLAT[k] = b, sg, sel
    print("组 %-5s 基线=%8.2f  σ=%6.2f  无峰区=%4d/1001  噪声均值=%+.2f  "
          "原最小=%7.1f min-基线=%+.1f" %
          (k, b, sg, int(sel.sum()), float(np.mean(y[sel] - b)),
           y.min(), y.min() - b))

# ---------------------------------------------------------------- 2 波长系统偏差
y = Y["3_3"]
sg = SIG["3_3"]
p, pr = find_peaks(y, prominence=3 * sg, distance=2, width=1)
clean = []
for i, j in enumerate(p):
    hits = [d for d in NIST if abs(wl[j] - d["w"]) <= 0.4]
    if len(hits) == 1 and pr["prominences"][i] / sg >= 10:
        clean.append(float(wl[j] - hits[0]["w"]))
OFFSET = float(np.median(clean))
print("\n波长系统偏差 = %+.4f nm (n=%d, 中位)" % (OFFSET, len(clean)))

# ---------------------------------------------------------------- 3 共有强峰
# 在基准组 3_1 上找强峰，再要求其它 5 组同窗内可测
yr = Y[REF] - BASE[REF]
pk, prp = find_peaks(yr, prominence=8 * SIG[REF], distance=2, width=1)
PEAKS = []
for i, j in enumerate(pk):
    w = float(wl[j])
    hits = [d for d in NIST if abs(w - (d["w"] + OFFSET)) <= 0.4]
    sp = max(hits, key=lambda d: d["I"])["sp"] if hits else "?"
    lit = hits[0]["w"] if hits else None
    H = []
    for k in names:
        sel = np.where(np.abs(wl - w) <= 0.2)[0]
        H.append(float(np.max((Y[k] - BASE[k])[sel])))
    H = np.array(H)
    # 强度门槛：基准组 >= 20σ，其它组 >= 3σ（弱组 3_0 允许更宽松但需为正）
    if H[iref] < 20 * SIG[REF] or H.min() <= 3 * SIG["3_0"]:
        continue
    PEAKS.append(dict(w=w, sp=sp, lit=lit, H=H))
print("共有强峰候选 n=%d" % len(PEAKS))

# ---------------------------------------------------------------- 4 迭代挑稳定峰
def scales(rows):
    return np.array([float(np.median([r["H"][g] / r["H"][iref] for r in rows]))
                     for g in range(len(names))])

keep = list(range(len(PEAKS)))
log = []
for it in range(8):
    rows = [PEAKS[q] for q in keep]
    S = scales(rows)
    # 每峰：扣除组尺度后，跨组对自身中位的对数残差稳健离散
    dev = []
    for r in rows:
        norm = r["H"] / S
        lg = np.log(norm / np.median(norm))
        dev.append(float(np.median(np.abs(lg))))
    dev = np.array(dev)
    med = float(np.median(dev))
    thr = max(0.10, 1.8 * med)
    new = [q for q, d in zip(keep, dev) if d <= thr]
    log.append((it + 1, len(new), med, thr))
    if len(new) < 6 or new == keep:
        keep = new
        break
    keep = new
S = scales([PEAKS[q] for q in keep])
F = {k: 1.0 / S[g] for g, k in enumerate(names)}
F[REF] = 1.0

print("\n迭代收敛：", ["轮%d 保留%d 中位残差%.3f 阈值%.3f" % x for x in log])
print("\n最终保留的稳定强峰 n=%d:" % len(keep))
print("%-8s %-8s %-10s %9s %s" % ("实测nm", "归属", "NIST nm", "3_1净高", "6组净高"))
for q in sorted(keep, key=lambda q: -PEAKS[q]["H"][iref]):
    r = PEAKS[q]
    print("%-8.1f %-8s %-10s %9.0f %s" %
          (r["w"], r["sp"], ("%.4f" % r["lit"]) if r["lit"] else "—",
           r["H"][iref], " ".join("%8.0f" % v for v in r["H"])))
from collections import Counter
print("物种构成:", dict(Counter(PEAKS[q]["sp"] for q in keep)))
print("\n各组整体尺度 S_g =", {k: round(float(S[g]), 6) for g, k in enumerate(names)})
print("缩放因子 f_g =", {k: round(v, 6) for k, v in F.items()})

# 逐峰因子离散（稳定性证据）
ratios = {k: [r["H"][g] / r["H"][iref] for r in [PEAKS[q] for q in keep]]
          for g, k in enumerate(names)}
print("\n逐峰因子比值中位/IQR:")
for k in names:
    v = np.array(ratios[k])
    print("  %-5s 中位 %.4f  IQR %.4f  (最终取 1/S=%.4f)" %
          (k, np.median(v), np.percentile(v, 75) - np.percentile(v, 25), F[k]))

# ---------------------------------------------------------------- 5 输出
proc = {k: (Y[k] - BASE[k]) * F[k] for k in names}
print("\n处理结果（减基线并缩放后）:")
for k in names:
    print("  %-5s min=%9.2f max=%9.2f 峰高=%9.2f" %
          (k, proc[k].min(), proc[k].max(), proc[k].max() - proc[k].min()))

with open(OUT + r"\processed.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["测定顺序"] + [s.cell(1, c).value for c in range(2, 8)])
    w.writerow(["波长"] + names)
    for i in range(len(wl)):
        w.writerow([wl[i]] + [round(float(proc[k][i]), 2) for k in names])
print("saved processed.csv (%d rows)" % len(wl))

import json
json.dump(dict(base=BASE, sigma=SIG, factors=F, offset=OFFSET,
               peaks=[dict(w=PEAKS[q]["w"], sp=PEAKS[q]["sp"], lit=PEAKS[q]["lit"],
                           H=[float(v) for v in PEAKS[q]["H"]]) for q in keep],
               n_cand=len(PEAKS), names=names),
          open(OUT + r"\reprocess_result.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print("saved reprocess_result.json")
