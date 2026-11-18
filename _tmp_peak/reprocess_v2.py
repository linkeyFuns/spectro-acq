# -*- coding: utf-8 -*-
"""修正版：基线=零均值噪声取零后的整体偏移（下包络+分位还原）；
缩放因子由「只受收光偏移影响」的稳定强峰（Ar 工作气体线）给出。"""
import sys, csv, json
import numpy as np
from openpyxl import load_workbook
from scipy.ndimage import percentile_filter
from scipy.signal import find_peaks
sys.path.insert(0, r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
from lines3 import ATOMS, BANDS

SRC = r"C:\Users\15418\OneDrive\Desktop\波长测定数据汇总.xlsx"
OUT = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak"
wb = load_workbook(SRC, data_only=True); s = wb["Sheet1"]
wl = np.array([float(s.cell(r, 1).value) for r in range(3, 1004)])
names = [str(s.cell(2, c).value) for c in range(2, 8)]
Y = {n: np.array([float(s.cell(r, c).value) for r in range(3, 1004)])
     for c, n in zip(range(2, 8), names)}
NIST = [d for d in ATOMS if not d.get("lit")]
REF = "3_1"; iref = names.index(REF)

# ------------------------------------------------ 1 基线（整体常数偏移）
# 下包络 = 51 点滚动 25 分位，对正峰免疫；其 25 分位位置比噪声均值低 0.6745σ，
# 加上该量即还原为「随机噪声取零后」的期望位置 = 整体偏移。
BASE, SIG = {}, {}
for k, y in Y.items():
    lo = percentile_filter(y, percentile=25, size=51, mode="nearest")
    r = y - lo
    neg = r[r < 0]
    sg = float(-np.median(neg) / 0.6745)          # 负半边估 σ（正侧有峰）
    B = float(np.median(lo) + 0.6745 * sg)
    BASE[k], SIG[k] = B, sg
print("=== 基线（零均值噪声取零后的整体偏移）===")
for k in names:
    print("  %-5s 基线=%8.2f  σ=%6.2f  原最小=%7.1f  最小-基线=%+.1f" %
          (k, BASE[k], SIG[k], Y[k].min(), Y[k].min() - BASE[k]))

# ------------------------------------------------ 2 波长系统偏差
y = Y["3_3"] - BASE["3_3"]
p, pr = find_peaks(y, prominence=3 * SIG["3_3"], distance=2, width=1)
clean = []
for i, j in enumerate(p):
    hits = [d for d in NIST if abs(wl[j] - d["w"]) <= 0.4]
    if len(hits) == 1 and pr["prominences"][i] / SIG["3_3"] >= 10:
        clean.append(float(wl[j] - hits[0]["w"]))
OFFSET = float(np.median(clean))
print("\n波长系统偏差 = %+.4f nm (n=%d)" % (OFFSET, len(clean)))

# ------------------------------------------------ 3 候选定标峰：孤立 Ar 线
# Ar 是恒定工作气体，相同放电条件下不随靶材/氮化状态变；
# 排除与 Al/N 原子线或 N2 分子带头混叠的线；固定 ±0.15 nm 窗在同一物理峰取值。
def peak_at(k, center, tol=0.15):
    sel = np.where(np.abs(wl - center) <= tol + 1e-9)[0]
    if not len(sel):
        return None
    j = sel[np.argmax((Y[k] - BASE[k])[sel])]
    return float(Y[k][j] - BASE[k])

cands = []
for d in NIST:
    c = d["w"] + OFFSET
    if not (350.3 <= c <= 449.7) or not d["sp"].startswith("Ar") or d["I"] < 50:
        continue
    near = [x for x in NIST if x is not d and abs(x["w"] + OFFSET - c) <= 0.45
            and not x["sp"].startswith("Ar")]
    band = [b for b in BANDS if abs(b["w"] + OFFSET - c) <= 0.60]
    if near or band:
        continue
    H = np.array([peak_at(k, c) for k in names], dtype=float)
    if np.any(~np.isfinite(H)) or H.min() <= 0:
        continue
    # 强度门槛：基准组 >= 20σ，其余组 >= 5σ
    if H[iref] < 20 * SIG[REF] or any(H[g] < 5 * SIG[k] for g, k in enumerate(names)):
        continue
    cands.append(dict(w=d["w"], sp=d["sp"], I=d["I"], c=c, H=H))
print("\n=== Ar 定标峰候选 n=%d ===" % len(cands))

# ------------------------------------------------ 4 稳定性筛选（迭代剔除离群）
def scale_of(rows):
    return np.array([float(np.median([r["H"][g] / r["H"][iref] for r in rows]))
                     for g in range(len(names))])

def dev_of(r, S):
    norm = r["H"] / S
    return float(np.median(np.abs(np.log(norm / np.median(norm)))))

keep = list(range(len(cands)))
hist = []
for it in range(10):
    rows = [cands[q] for q in keep]
    S = scale_of(rows)
    devs = np.array([dev_of(r, S) for r in rows])
    med = float(np.median(devs))
    thr = 1.5 * med + 1e-9
    new = [q for q, dv in zip(keep, devs) if dv <= thr]
    hist.append((it + 1, len(new), med, thr))
    if len(new) < 5 or new == keep:
        keep = new
        break
    keep = new
S = scale_of([cands[q] for q in keep])
F = {k: 1.0 / S[g] for g, k in enumerate(names)}
F[REF] = 1.0
print("迭代:", ["轮%d保留%d中位残差%.3f" % (a, b, c) for a, b, c, d in hist])
print("\n=== 最终定标峰 n=%d ===" % len(keep))
print("%-10s %-7s %6s %9s %s" % ("NIST nm", "sp", "I", "3_1净高", "6组相对3_1比值"))
for q in sorted(keep, key=lambda q: -cands[q]["H"][iref]):
    r = cands[q]
    print("%-10.4f %-7s %6g %9.0f %s" %
          (r["w"], r["sp"], r["I"], r["H"][iref],
           " ".join("%.3f" % v for v in r["H"] / r["H"][iref])))
print("\n各组尺度 S_g =", {k: round(float(S[g]), 5) for g, k in enumerate(names)})
print("缩放因子 f_g =", {k: round(v, 5) for k, v in F.items()})
print("\n逐峰因子中位数 / IQR:")
for g, k in enumerate(names):
    v = np.array([r["H"][g] / r["H"][iref] for r in [cands[q] for q in keep]])
    print("  %-5s 中位 %.4f  IQR %.4f" % (k, np.median(v),
          np.percentile(v, 75) - np.percentile(v, 25)))

# ------------------------------------------------ 5 对照：Al I 双线（受靶材影响）
print("\n=== 对照：Al I 共振双线（不用于定标）===")
for wlit in (394.4006, 396.1520):
    H = np.array([peak_at(k, wlit + OFFSET) for k in names], dtype=float)
    print("  %.4f Al I: %s  相对3_1 %s" %
          (wlit, " ".join("%8.0f" % v for v in H),
           " ".join("%.3f" % v for v in H / H[iref])))

# ------------------------------------------------ 6 输出
proc = {k: (Y[k] - BASE[k]) * F[k] for k in names}
print("\n=== 处理结果 ===")
for k in names:
    print("  %-5s min=%9.2f max=%9.2f" % (k, proc[k].min(), proc[k].max()))

with open(OUT + r"\processed_v2.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["测定顺序"] + [s.cell(1, c).value for c in range(2, 8)])
    w.writerow(["波长"] + names)
    for i in range(len(wl)):
        w.writerow([wl[i]] + [round(float(proc[k][i]), 2) for k in names])
print("saved processed_v2.csv")

json.dump(dict(base=BASE, sigma=SIG, factors=F, offset=OFFSET,
               peaks=[dict(w=cands[q]["w"], sp=cands[q]["sp"], I=cands[q]["I"],
                           H=[float(v) for v in cands[q]["H"]]) for q in keep],
               n_cand=len(cands), names=names),
          open(OUT + r"\reprocess_v2.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print("saved reprocess_v2.json")
