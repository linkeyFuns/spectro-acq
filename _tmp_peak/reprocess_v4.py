# -*- coding: utf-8 -*-
"""修正版 v4（定稿口径）：
基线 = 零均值随机噪声取零后的整体偏移（滚动 25 分位下包络 + 0.6745σ 还原），每组一个常数。
定标峰 = Ar 工作气体孤立强线（恒定气氛，只随收光偏移/放电耦合变，不随靶材与氮化变）。
        各组在 ±0.45 nm 窗内取自身峰顶，扣「峰两侧边带线性基线」后的净峰高，
        免疫组2的 0.4 nm 峰位偏移与宽缓连续本底。
        兼顾强度（基准组 >=20σ、其余组 >=5σ）与稳定性（迭代剔除跨组比值离群者）。
缩放因子 f_g = 1 / median_peak( H_g / H_3_1 )，f_3_1 = 1。
"""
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

# 1 基线 ----------------------------------------------------------------
BASE, SIG = {}, {}
for k, y in Y.items():
    lo = percentile_filter(y, percentile=25, size=51, mode="nearest")
    neg = (y - lo)[(y - lo) < 0]
    sg = float(-np.median(neg) / 0.6745)
    BASE[k], SIG[k] = float(np.median(lo) + 0.6745 * sg), sg

# 2 波长系统偏差 --------------------------------------------------------
y = Y["3_3"] - BASE["3_3"]
p, pr = find_peaks(y, prominence=3 * SIG["3_3"], distance=2, width=1)
clean = []
for i, j in enumerate(p):
    hits = [d for d in NIST if abs(wl[j] - d["w"]) <= 0.4]
    if len(hits) == 1 and pr["prominences"][i] / SIG["3_3"] >= 10:
        clean.append(float(wl[j] - hits[0]["w"]))
OFFSET = float(np.median(clean))

# 3 定标峰：宽窗取自身峰顶 + 局部线性基线 --------------------------------
def net_peak(k, center, half=0.45, edge=0.30):
    core = np.where(np.abs(wl - center) <= half + 1e-9)[0]
    lf = np.where((wl >= center - half - edge) & (wl <= center - half))[0]
    rt = np.where((wl >= center + half) & (wl <= center + half + edge))[0]
    if len(core) < 3 or len(lf) < 2 or len(rt) < 2:
        return None, None
    x0, y0 = float(np.mean(wl[lf])), float(np.median(Y[k][lf]))
    x1, y1 = float(np.mean(wl[rt])), float(np.median(Y[k][rt]))
    loc = y0 + (y1 - y0) / (x1 - x0) * (wl[core] - x0)
    net = Y[k][core] - loc
    j = int(np.argmax(net))
    return float(net[j]), float(wl[core[j]])

cands = []
for d in NIST:
    c = d["w"] + OFFSET
    if not (350.6 <= c <= 449.4) or not d["sp"].startswith("Ar") or d["I"] < 50:
        continue
    near = [x for x in NIST if x is not d and abs(x["w"] + OFFSET - c) <= 0.55
            and not x["sp"].startswith("Ar")]
    band = [b for b in BANDS if abs(b["w"] + OFFSET - c) <= 0.70]
    if near or band:
        continue
    H = np.zeros(len(names)); W = np.zeros(len(names))
    ok = True
    for g, k in enumerate(names):
        h, w = net_peak(k, c)
        if h is None or h <= 0:
            ok = False; break
        H[g], W[g] = h, w
    if not ok or H[iref] < 20 * SIG[REF] or any(H[g] < 5 * SIG[k] for g, k in enumerate(names)):
        continue
    cands.append(dict(w=d["w"], sp=d["sp"], I=d["I"], c=c, H=H, W=W))

# 4 稳定性筛选 -----------------------------------------------------------
def scale_of(rows):
    return np.array([float(np.median([r["H"][g] / r["H"][iref] for r in rows]))
                     for g in range(len(names))])

def dev_of(r, S):
    norm = r["H"] / S
    return float(np.median(np.abs(np.log(norm / np.median(norm)))))

keep = list(range(len(cands))); hist = []
for it in range(10):
    rows = [cands[q] for q in keep]
    S = scale_of(rows)
    devs = np.array([dev_of(r, S) for r in rows])
    med = float(np.median(devs))
    new = [q for q, dv in zip(keep, devs) if dv <= 1.5 * med + 1e-9]
    hist.append((it + 1, len(new), med))
    if len(new) < 5 or new == keep:
        keep = new; break
    keep = new
S = scale_of([cands[q] for q in keep])
F = {k: 1.0 / S[g] for g, k in enumerate(names)}; F[REF] = 1.0

print("=== 基线（零均值噪声取零后的整体偏移）===")
for k in names:
    print("  %-5s 基线=%8.2f  σ=%6.2f  原最小=%7.1f" % (k, BASE[k], SIG[k], Y[k].min()))
print("\n波长系统偏差 = %+.4f nm (n=%d)" % (OFFSET, len(clean)))
print("\n=== Ar 定标峰（宽窗自身峰顶 + 局部基线）===")
print("候选 n=%d, 迭代 %s, 保留 n=%d" %
      (len(cands), ["轮%d保留%d中位残差%.3f" % x for x in hist], len(keep)))
print("%-10s %-7s %6s %9s  %s" % ("NIST nm", "sp", "I", "3_1净高", "6组比值(相对3_1)"))
for q in sorted(keep, key=lambda q: -cands[q]["H"][iref]):
    r = cands[q]
    print("%-10.4f %-7s %6g %9.0f  %s" %
          (r["w"], r["sp"], r["I"], r["H"][iref],
           " ".join("%.3f" % v for v in r["H"] / r["H"][iref])))
print("各组峰位:", {k: [round(float(r["W"][g]), 1) for r in [cands[q] for q in keep][:3]]
                   for g, k in enumerate(names)})
print("\n各组尺度 S_g =", {k: round(float(S[g]), 5) for g, k in enumerate(names)})
print("缩放因子 f_g =", {k: round(v, 5) for k, v in F.items()})
print("\n逐峰因子 中位 / IQR / 范围:")
for g, k in enumerate(names):
    v = np.array([r["H"][g] / r["H"][iref] for r in [cands[q] for q in keep]])
    print("  %-5s 中位 %.4f  IQR %.4f  [%.3f, %.3f]" %
          (k, np.median(v), np.percentile(v, 75) - np.percentile(v, 25), v.min(), v.max()))

print("\n=== 对照：Al I 共振双线（随靶材溅射/氮化变，不用于定标）===")
for wlit in (394.4006, 396.1520):
    H = np.array([net_peak(k, wlit + OFFSET)[0] for k in names])
    print("  %.4f 比值 %s" % (wlit, " ".join("%.3f" % v for v in H / H[iref])))

proc = {k: (Y[k] - BASE[k]) * F[k] for k in names}
print("\n=== 处理结果 ===")
for k in names:
    print("  %-5s min=%9.2f max=%9.2f" % (k, proc[k].min(), proc[k].max()))
with open(OUT + r"\processed_v4.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["测定顺序"] + [s.cell(1, c).value for c in range(2, 8)])
    w.writerow(["波长"] + names)
    for i in range(len(wl)):
        w.writerow([wl[i]] + [round(float(proc[k][i]), 2) for k in names])
print("saved processed_v4.csv")
json.dump(dict(base=BASE, sigma=SIG, factors=F, offset=OFFSET,
               peaks=[dict(w=cands[q]["w"], sp=cands[q]["sp"], I=cands[q]["I"],
                           H=[float(v) for v in cands[q]["H"]]) for q in keep],
               n_cand=len(cands), names=names),
          open(OUT + r"\reprocess_v4.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
