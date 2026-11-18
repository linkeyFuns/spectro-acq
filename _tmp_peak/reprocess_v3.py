# -*- coding: utf-8 -*-
"""修正版 v3：
基线 = 随机噪声取零后的整体偏移（下包络 25 分位 + 0.6745σ 还原），每组一个常数。
定标峰 = Ar 工作气体线（恒定气氛，只随收光效率/放电耦合变），
        用「峰两侧局部线性基线扣除后的积分面积」定量，免疫组2的宽缓连续本底；
        兼顾强度（基准组峰高 >= 20σ）与稳定性（迭代剔除跨组比值离群者）。
缩放因子 = 以 3_1 为基准，保留峰面积比的中位数取倒数。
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
DWL = float(wl[1] - wl[0])

# ------------------------------------------------ 1 基线（整体常数偏移）
BASE, SIG = {}, {}
for k, y in Y.items():
    lo = percentile_filter(y, percentile=25, size=51, mode="nearest")
    neg = (y - lo)[(y - lo) < 0]
    sg = float(-np.median(neg) / 0.6745)
    BASE[k] = float(np.median(lo) + 0.6745 * sg)
    SIG[k] = sg
print("=== 基线（零均值噪声取零后的整体偏移）===")
for k in names:
    print("  %-5s 基线=%8.2f  σ=%6.2f" % (k, BASE[k], SIG[k]))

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

# ------------------------------------------------ 3 定标峰：局部基线扣除后积分
def peak_area(k, center, half=0.35, edge=0.25):
    """峰窗 [c-half, c+half] 内，减去两侧边带线性基线后的净面积。"""
    core = np.where(np.abs(wl - center) <= half + 1e-9)[0]
    if len(core) < 3:
        return None, None
    lf = np.where((wl >= center - half - edge) & (wl <= center - half))[0]
    rt = np.where((wl >= center + half) & (wl <= center + half + edge))[0]
    if len(lf) < 2 or len(rt) < 2:
        return None, None
    x0, y0 = float(np.mean(wl[lf])), float(np.median(Y[k][lf]))
    x1, y1 = float(np.mean(wl[rt])), float(np.median(Y[k][rt]))
    slope = (y1 - y0) / (x1 - x0)
    loc = y0 + slope * (wl[core] - x0)
    net = Y[k][core] - loc
    area = float(np.sum(np.maximum(net, 0)) * DWL)
    hi = float(np.max(Y[k][core] - loc))
    return area, hi

cands = []
for d in NIST:
    c = d["w"] + OFFSET
    if not (350.5 <= c <= 449.5) or not d["sp"].startswith("Ar") or d["I"] < 50:
        continue
    # 排除与 Al/N 原子线、N2 带头混叠
    near = [x for x in NIST if x is not d and abs(x["w"] + OFFSET - c) <= 0.55
            and not x["sp"].startswith("Ar")]
    band = [b for b in BANDS if abs(b["w"] + OFFSET - c) <= 0.70]
    if near or band:
        continue
    A = np.zeros(len(names)); H = np.zeros(len(names))
    ok = True
    for g, k in enumerate(names):
        a, h = peak_area(k, c)
        if a is None or a <= 0:
            ok = False; break
        A[g], H[g] = a, h
    if not ok or H[iref] < 20 * SIG[REF]:
        continue
    cands.append(dict(w=d["w"], sp=d["sp"], I=d["I"], c=c, A=A, H=H))

# ------------------------------------------------ 4 稳定性筛选（面积比值）
def scale_of(rows):
    return np.array([float(np.median([r["A"][g] / r["A"][iref] for r in rows]))
                     for g in range(len(names))])

def dev_of(r, S):
    norm = r["A"] / S
    return float(np.median(np.abs(np.log(norm / np.median(norm)))))

keep = list(range(len(cands)))
hist = []
for it in range(10):
    rows = [cands[q] for q in keep]
    S = scale_of(rows)
    devs = np.array([dev_of(r, S) for r in rows])
    med = float(np.median(devs))
    new = [q for q, dv in zip(keep, devs) if dv <= 1.5 * med + 1e-9]
    hist.append((it + 1, len(new), med))
    if len(new) < 5 or new == keep:
        keep = new
        break
    keep = new
S = scale_of([cands[q] for q in keep])
F = {k: 1.0 / S[g] for g, k in enumerate(names)}
F[REF] = 1.0

print("\n=== Ar 定标峰（局部基线扣除后面积）===")
print("候选 n=%d, 迭代 %s, 最终保留 n=%d" %
      (len(cands), ["轮%d保留%d中位残差%.3f" % x for x in hist], len(keep)))
print("%-10s %-7s %6s %9s  %s" % ("NIST nm", "sp", "I", "3_1峰高", "6组面积比(相对3_1)"))
for q in sorted(keep, key=lambda q: -cands[q]["H"][iref]):
    r = cands[q]
    print("%-10.4f %-7s %6g %9.0f  %s" %
          (r["w"], r["sp"], r["I"], r["H"][iref],
           " ".join("%.3f" % v for v in r["A"] / r["A"][iref])))
print("\n各组尺度 S_g =", {k: round(float(S[g]), 5) for g, k in enumerate(names)})
print("缩放因子 f_g =", {k: round(v, 5) for k, v in F.items()})
print("\n逐峰因子 中位 / IQR:")
for g, k in enumerate(names):
    v = np.array([r["A"][g] / r["A"][iref] for r in [cands[q] for q in keep]])
    print("  %-5s 中位 %.4f  IQR %.4f  范围 [%.3f, %.3f]" %
          (k, np.median(v), np.percentile(v, 75) - np.percentile(v, 25), v.min(), v.max()))

# ------------------------------------------------ 5 对照：Al I 双线
print("\n=== 对照：Al I 共振双线（随靶材溅射状态变，不用于定标）===")
for wlit in (394.4006, 396.1520):
    A = np.array([peak_area(k, wlit + OFFSET)[0] for k in names])
    print("  %.4f 面积比 %s" % (wlit, " ".join("%.3f" % v for v in A / A[iref])))

# ------------------------------------------------ 6 输出
proc = {k: (Y[k] - BASE[k]) * F[k] for k in names}
print("\n=== 处理结果 ===")
for k in names:
    print("  %-5s min=%9.2f max=%9.2f" % (k, proc[k].min(), proc[k].max()))
with open(OUT + r"\processed_v3.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["测定顺序"] + [s.cell(1, c).value for c in range(2, 8)])
    w.writerow(["波长"] + names)
    for i in range(len(wl)):
        w.writerow([wl[i]] + [round(float(proc[k][i]), 2) for k in names])
print("saved processed_v3.csv")
json.dump(dict(base=BASE, sigma=SIG, factors=F, offset=OFFSET,
               peaks=[dict(w=cands[q]["w"], sp=cands[q]["sp"], I=cands[q]["I"],
                           A=[float(v) for v in cands[q]["A"]]) for q in keep],
               n_cand=len(cands), names=names),
          open(OUT + r"\reprocess_v3.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print("saved reprocess_v3.json")
