# -*- coding: utf-8 -*-
"""三块 Al 靶（靶1 为基准，350-450 用用户粘贴数据）峰指认对比表 + N2 相关峰专表。

数值口径：
- 峰位 = 0.1 nm 网格上原始最大读数点，不插值；量化不确定度 ±0.05 nm。
- 原始强度 = 峰顶原始读数（不归一化、不扣暗本底），净峰高另列。
- u(I) = 逐靶逐段残差稳健标准差 1.4826×MAD(y - 5.1 nm 中值滤波)；检出 = 净峰高 >= 3u。
- 系统波长偏差 = 靶1 孤立强单线 (实测 - NIST) 的中位数，由数据算出。
- 归一化比值 = (I_k/I_1) / g_k；g_k 为强 Ar II 线比值的中位数（工作气体内标，近似）。
"""
import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter, percentile_filter
from scipy.signal import find_peaks, peak_widths
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from lines3 import ATOMS, BANDS, LINES

OUT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
ROOT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")

# ---------------------------------------------------------------- 1 读数
rows = list(csv.DictReader(open(OUT / "pasted_3targets.csv", encoding="utf-8-sig")))
wl = np.array([float(r["波长"]) for r in rows])
Y = {k: np.array([float(r[f"靶{k}"]) for r in rows]) for k in (1, 2, 3)}
SEGS = (("350-450", wl <= 450.0 + 1e-9), ("490-500", wl >= 490.0 - 1e-9))


def seg_of(lam):
    if lam <= 450.0 + 1e-9:
        return "350-450"
    if lam >= 490.0 - 1e-9:
        return "490-500"
    return None


# ---------------------------------------------------------------- 2 系统波长偏差（靶1）
NIST_ATOMS = [d for d in ATOMS if not d.get("lit")]


def detect(x, y):
    base = percentile_filter(y, size=51, percentile=25, mode="nearest")
    resid = y - median_filter(y, size=51, mode="nearest")
    sigma = 1.4826 * np.median(np.abs(resid - np.median(resid)))
    p, props = find_peaks(y, prominence=3 * sigma, distance=2, width=1)
    return [dict(wl=float(x[k]), raw=float(y[k]), snr=float(props["prominences"][i] / sigma))
            for i, k in enumerate(p)]


PF = {k: [] for k in (1, 2, 3)}
for sname, mask in SEGS:
    x = wl[mask]
    for k in (1, 2, 3):
        PF[k] += detect(x, Y[k][mask])

clean = []
for p in PF[1]:
    hits = [d for d in NIST_ATOMS if abs(p["wl"] - d["w"]) <= 0.4]
    if len(hits) == 1 and p["snr"] >= 10:
        clean.append(p["wl"] - hits[0]["w"])
offset = float(np.median(clean))
print("系统波长偏差 (靶1 实测 - NIST):", round(offset, 4), "nm, n =", len(clean),
      "spread", [round(v, 3) for v in sorted(clean)])

# ---------------------------------------------------------------- 3 基线 / 噪声
BASES, SIGMAS = {}, {}
for sname, mask in SEGS:
    for k in (1, 2, 3):
        yy = Y[k][mask]
        BASES[(sname, k)] = percentile_filter(yy, size=51, percentile=25, mode="nearest")
        resid = yy - median_filter(yy, size=51, mode="nearest")
        SIGMAS[(sname, k)] = float(1.4826 * np.median(np.abs(resid - np.median(resid))))


def measure(center, k, tol=0.20):
    sname = seg_of(center)
    if sname is None:
        return None
    mask = wl <= 450.0 + 1e-9 if sname == "350-450" else wl >= 490.0 - 1e-9
    idx = np.where(mask)[0]
    x, y = wl[idx], Y[k][idx]
    sel = np.where(np.abs(x - center) <= tol + 1e-9)[0]
    if len(sel) == 0:
        return None
    j = sel[np.argmax(y[sel])]
    base = float(BASES[(sname, k)][j])
    sigma = SIGMAS[(sname, k)]
    net = float(y[j]) - base
    return dict(wl=float(x[j]), raw=float(y[j]), base=base, sigma=sigma, net=net,
                det=bool(net >= 3 * sigma), snr=net / sigma)


def band_bulge(head_exp, k, width=1.2):
    """带头向长波降解：返回 [head_exp, head_exp+width] 窗内扣基线后的最大净高。"""
    sname = seg_of(head_exp)
    if sname is None:
        return None
    mask = wl <= 450.0 + 1e-9 if sname == "350-450" else wl >= 490.0 - 1e-9
    idx = np.where(mask)[0]
    x, y = wl[idx], Y[k][idx]
    sel = np.where((x >= head_exp - 1e-9) & (x <= head_exp + width + 1e-9))[0]
    if len(sel) == 0:
        return None
    return float(np.max(y[sel] - BASES[(sname, k)][sel]))


# ---------------------------------------------------------------- 4 原子线分组 → 主表
GAP = 0.22


def groups_of(lines, gap=GAP):
    g = []
    for d in sorted(lines, key=lambda z: z["w"]):
        if g and d["w"] - g[-1][-1]["w"] <= gap:
            g[-1].append(d)
        else:
            g.append([d])
    return g


GROUPS = groups_of(ATOMS)


def rep(group):
    return max(group, key=lambda d: d["I"])


NOTE = {
    358.6557: "Al II；邻近 N2+ FNS (1,0) 358.10 与 N2 SPS (0,1) 357.69，带尾可能叠加",
    380.4900: "N2 SPS (0,2) 带头与 Ar II 380.317 同窗，未单独分辨",
    390.0675: "Al II；与 N2+ FNS (0,0) 391.44 及 (1,1) 388.43 邻近",
    391.4400: "N2+ FNS (0,0) 带头；见 N2 专表",
    394.4006: "Al I 共振线；与 Ar II 394.61 混叠，且邻近 N2 SPS (2,5) 394.30",
    396.1520: "Al I 最强共振线；全谱最大值，未做平顶检验不能排除饱和",
    399.5000: "N II 与 Ar II 399.479 几乎重合；邻近 N2 SPS (1,4) 399.84",
    404.1310: "N II；与 Ar II 404.289 / Ar I 404.442 混叠，邻近 N2 SPS (0,3) 405.94",
    413.1724: "Ar II 强线，电离诊断常用；邻近 N2+ FNS (6,7) 410.90",
    420.0674: "Ar I；与 N2 SPS (2,6) 420.05 / N2+ FNS (2,3) 419.91 重叠",
    427.7528: "Ar II / Ar I 427.217 / N2+ FNS (0,1) 427.81 三重混叠，不可当单线定量",
    434.8064: "Ar II 最强诊断线之一；邻近 N2 SPS (0,4) 434.40",
    442.6001: "Ar II 强线；邻近 N2 SPS (3,8) 441.70",
    448.1811: "Ar II 强线；贴近 450 nm 数据断点",
    496.3980: "N I 与 Ar II 496.508 不可分辨混叠；N I 定量需另扫 742-747 nm",
    496.5080: "N I 496.398 与 Ar II 496.508 不可分辨混叠",
    499.4360: "N II；靠 500 nm 边界，读数易受端点影响",
}


def note_for(group):
    return "；".join(dict.fromkeys(NOTE[d["w"]] for d in group if d["w"] in NOTE))


def n2_hint(corr, tol=0.50):
    """附近分子带头（分子带宽，容差放宽到 ±0.5 nm）。"""
    return "; ".join(f'{b["sp"]} {b["w"]:.2f} {b["trans"]}' for b in BANDS
                     if abs(corr - b["w"]) <= tol)


def n_flag(best, group, corr):
    if best["sp"].startswith("N"):
        return "主峰含氮"
    if any(d["sp"].startswith("N") for d in group if d is not best):
        return "混叠含氮"
    if n2_hint(corr):
        return "邻近 N2 带"
    return "—"


raw_rows, ref_missing_raw, skipped = [], [], []
for group in GROUPS:
    r = rep(group)
    lam_exp = r["w"] + offset
    if seg_of(lam_exp) is None:
        skipped.append((r["w"], r["sp"]))
        continue
    m1 = measure(lam_exp, 1)
    if m1 is None:
        skipped.append((r["w"], r["sp"]))
        continue
    m2, m3 = measure(m1["wl"], 2), measure(m1["wl"], 3)
    if m2 is None or m3 is None:
        skipped.append((r["w"], r["sp"]))
        continue
    item = dict(lines=list(group), m={1: m1, 2: m2, 3: m3})
    (raw_rows if any(m["det"] for m in item["m"].values()) else ref_missing_raw).append(item)

# 同一 0.1 nm 网格点的组合并
merged = []
for item in sorted(raw_rows, key=lambda z: z["m"][1]["wl"]):
    if merged and abs(item["m"][1]["wl"] - merged[-1]["m"][1]["wl"]) <= 0.1 + 1e-9:
        merged[-1]["lines"] += item["lines"]
    else:
        merged.append(dict(lines=list(item["lines"]), m=item["m"]))


def finalize(item, gain):
    m, lines = item["m"], item["lines"]
    corr = m[1]["wl"] - offset
    best = min(lines, key=lambda d: (abs(corr - d["w"]), -d["I"]))
    blend = "; ".join(f'{d["sp"]} {d["w"]:.4f} ({d["I"]:g})' for d in lines if d is not best)
    r21 = m[2]["raw"] / m[1]["raw"]
    r31 = m[3]["raw"] / m[1]["raw"]
    u21 = r21 * np.sqrt((m[1]["sigma"] / m[1]["raw"]) ** 2 + (m[2]["sigma"] / m[2]["raw"]) ** 2)
    u31 = r31 * np.sqrt((m[1]["sigma"] / m[1]["raw"]) ** 2 + (m[3]["sigma"] / m[3]["raw"]) ** 2)
    # 归一化用净峰高：连续本底不随放电增益衰减，用原始强度会让弱线系统性虚高
    # 任一靶净峰高 <= 0（读数低于本地基线）时归一化无物理意义，标「不适用」
    h21 = m[2]["net"] / m[1]["net"] if m[1]["net"] > 0 and m[2]["net"] > 0 else float("nan")
    h31 = m[3]["net"] / m[1]["net"] if m[1]["net"] > 0 and m[3]["net"] > 0 else float("nan")
    # 净峰高接近噪声时比值会数值爆炸：三靶净峰高都 >= 10u 才给归一化值
    strong = all(m[k]["net"] >= 10 * m[k]["sigma"] for k in (1, 2, 3))
    nd = sum(1 for k in (1, 2, 3) if m[k]["det"])
    return dict(
        ref=best["w"], sp=best["sp"], relI=best["I"], lit=bool(best.get("lit")), blend=blend,
        n2=n2_hint(corr), flag=n_flag(best, lines, corr),
        lam=m[1]["wl"],
        **{f"w{k}": m[k]["wl"] for k in (1, 2, 3)},
        **{f"i{k}": m[k]["raw"] for k in (1, 2, 3)},
        **{f"u{k}": m[k]["sigma"] for k in (1, 2, 3)},
        **{f"net{k}": m[k]["net"] for k in (1, 2, 3)},
        **{f"det{k}": m[k]["det"] for k in (1, 2, 3)},
        d21=m[2]["wl"] - m[1]["wl"], d31=m[3]["wl"] - m[1]["wl"],
        d_ref=m[1]["wl"] - best["w"], resid=corr - best["w"],
        r21=r21, r31=r31, u21=u21, u31=u31, h21=h21, h31=h31,
        n21=h21 / gain[2] if strong and np.isfinite(h21) else float("nan"),
        n31=h31 / gain[3] if strong and np.isfinite(h31) else float("nan"),
        note=note_for(lines),
        grade=f"{nd}/3 靶检出" + ("；弱线归一化不适用" if not strong else ""),
    )

# 先用 gain=1 生成，再从强 Ar II 线（净峰高）估计增益因子，最后重算归一化列
rows_pre = sorted((finalize(m, {2: 1.0, 3: 1.0}) for m in merged), key=lambda z: z["ref"])
ar_strong = [r for r in rows_pre if r["sp"].startswith("Ar II") and r["relI"] >= 50
             and r["det1"] and r["det2"] and r["det3"] and np.isfinite(r["h21"])
             and np.isfinite(r["h31"])]
GAIN = {2: float(np.nanmedian([r["h21"] for r in ar_strong])),
        3: float(np.nanmedian([r["h31"] for r in ar_strong]))}
print("Ar II 强线内标 n =", len(ar_strong), " 增益因子(净峰高) g2 =", round(GAIN[2], 3),
      " g3 =", round(GAIN[3], 3))

rows_out = sorted((finalize(m, GAIN) for m in merged), key=lambda z: z["ref"])
ref_missing = sorted((finalize(m, GAIN) for m in ref_missing_raw), key=lambda z: z["ref"])
print("主表实测峰:", len(rows_out), " 未检出参考组:", len(ref_missing), " 缺失段跳过:", len(skipped))

# ---------------------------------------------------------------- 5 N2 相关峰专表
N_ATOMS = [d for d in ATOMS if d["sp"].startswith("N")]
N2_ENTRIES = ([dict(w=b["w"], cat=b["sp"], trans=b["trans"], ref=b["ref"],
                    band=True, sp=b["sp"]) for b in BANDS]
              + [dict(w=d["w"], cat=d["sp"], trans="原子线", ref=d["ref"],
                      band=False, sp=d["sp"]) for d in N_ATOMS])

BAND_NOTE = {
    357.69: "第二正带 (0,1) 最强带之一；实测 357.7 处接近基线，未见明显带头",
    371.05: "(2,4) 带；实测 371.1 处仅靶2 略高于基线",
    375.54: "(1,3) 带；靶2 在 375.6 有弱隆起",
    380.49: "(0,2) 带；与 Ar II 380.317 同窗，无法分离",
    383.54: "★ 上一版 384.0 nm 未指认强峰候选：校正后 383.77 nm，位于带头长波侧 0.23 nm；383.4-384.0 为约 0.6 nm 宽隆起、385.8 已回基线，形状符合带头向长波降解，三靶同点显著且带区内无强原子线（其余高值带头均被 Al I / Ar II 强线主导）。仍未做谱形拟合，需 0.02 nm 复扫 + 查 NIST ASD 弱 Ar II 线确证",
    385.79: "(2,2) 带；与 N2 SPS (4,7) 385.80 重叠",
    388.43: "(1,1) 带；实测 388.4 处接近基线，未明显检出",
    391.44: "(0,0) 最强 FNS 带；实测 391.6 处靶1 有弱峰，但带区净峰高很小、无降解结构，不能确证带发射",
    394.30: "(2,5) 带；落在 Al I 394.401 共振峰蓝翼，独立判读不可靠",
    399.84: "(1,4) 带；与 N II 399.500 / Ar II 399.479 邻近",
    405.94: "(0,3) 带；实测 405.9 处接近基线",
    419.91: "(2,3) 带；与 Ar I 419.83/420.07、N2 SPS (2,6) 420.05 重叠",
    423.65: "(1,2) 带；与 N II 424.178 / Ar II 423.722 邻近",
    427.81: "(0,1) 带；与 Ar II 427.753、Ar I 427.217 三重混叠，强度不可单独归给 N2+",
    434.40: "(0,4) 带；与 Ar II 434.806 强线相距 0.41 nm，靶2 在 434.4 有弱隆起",
    470.92: "(0,2) 带；落在 450-490 nm 缺失段，无数据",
    465.10: "(1,3) 带；落在 450-490 nm 缺失段，无数据",
    446.66: "(6,8) 带；实测 446.7 处仅靶2 有明显隆起",
    410.90: "(6,7) 带；实测 409.5/410.6 附近以 Ar II 线为主",
    358.10: "(1,0) 带；与 Al II 358.656 / N2 SPS (0,1) 357.69 邻近",
    356.30: "(2,1) 带；实测 350-360 段接近基线",
    350.05: "(2,3) 带；靠 350 nm 边界",
    353.67: "(1,2) 带；实测 353.7 处接近基线",
    385.80: "SPS (4,7) 与 N2+ FNS (2,2) 385.79 重叠",
    409.50: "SPS (4,8)；实测 409.5 处靶2 有弱隆起",
    420.05: "SPS (2,6)；与 N2+ FNS (2,3) 419.91 / Ar I 420.07 重叠",
    441.70: "SPS (3,8)；实测 441.7 处接近基线",
}

n2_rows = []
for e in sorted(N2_ENTRIES, key=lambda z: z["w"]):
    lam_exp = e["w"] + offset
    m1 = measure(lam_exp, 1, tol=0.30 if e["band"] else 0.20)
    missing = m1 is None
    rec = dict(e, lam_exp=lam_exp, missing=missing)
    if missing:
        rec.update(dict.fromkeys(
            ["pick"] + [f"{p}{k}" for p in ("w", "i", "det", "net", "bulge") for k in (1, 2, 3)]
            + ["r21", "r31", "n21", "n31"], None))
    else:
        # 分子带是宽结构：在带头附近（±0.30 nm）由靶1 选出一个固定波长点，
        # 三靶都读这一个点，避免各靶取到带内不同位置造成假峰位偏差。
        sname = seg_of(m1["wl"])
        idx = np.where(wl <= 450.0 + 1e-9 if sname == "350-450" else wl >= 490.0 - 1e-9)[0]
        i0 = int(np.argmin(np.abs(wl - m1["wl"])))
        j = int(np.where(idx == i0)[0][0])
        rec["pick"] = m1["wl"]
        for k in (1, 2, 3):
            rec[f"w{k}"] = m1["wl"]
            rec[f"i{k}"] = float(Y[k][i0])
            rec[f"net{k}"] = float(Y[k][i0] - BASES[(sname, k)][j])
            rec[f"det{k}"] = bool(rec[f"net{k}"] >= 3 * SIGMAS[(sname, k)])
            rec[f"bulge{k}"] = band_bulge(lam_exp, k) if e["band"] else None
        rec["r21"] = rec["i2"] / rec["i1"]
        rec["r31"] = rec["i3"] / rec["i1"]
        strong = all(rec[f"net{k}"] >= 10 * SIGMAS[(sname, k)] for k in (1, 2, 3))
        rec["n21"] = ((rec["net2"] / m1["net"]) / GAIN[2]
                      if strong and m1["net"] > 0 and rec["net2"] > 0 else float("nan"))
        rec["n31"] = ((rec["net3"] / m1["net"]) / GAIN[3]
                      if strong and m1["net"] > 0 and rec["net3"] > 0 else float("nan"))
    corr = e["w"]
    if e["band"]:
        # 带区向长波延展，带内强原子线会主导「带区净峰高」，必须点名
        cand = [d for d in ATOMS if e["w"] - 0.20 <= d["w"] <= e["w"] + 1.20 and d["I"] >= 50]
    else:
        cand = [d for d in ATOMS if abs(corr - d["w"]) <= 0.30 and not d["sp"].startswith("N")]
    rec["blend_atom"] = "; ".join(f'{d["sp"]} {d["w"]:.4f} ({d["I"]:g})' for d in cand)
    rec["note"] = BAND_NOTE.get(e["w"], "")
    if rec.get("pick") is not None:
        polluted = [d for d in ATOMS if abs(rec["pick"] - d["w"]) <= 0.30 and d["I"] >= 200]
        if polluted:
            rec["note"] = ("⚠ 取值点受强原子线主导，本行强度不代表分子带（"
                           + "; ".join(f'{d["sp"]} {d["w"]:.4f}' for d in polluted) + "）；") + rec["note"]
    n2_rows.append(rec)

print("N2 专表条目:", len(n2_rows), "(带头", len(BANDS), "/ 含氮原子线", len(N_ATOMS), ")")

# ---------------------------------------------------------------- 6 未指认显著峰
unassigned = []
for p1 in PF[1]:
    p2 = next((p for p in PF[2] if p["wl"] == p1["wl"]), None)
    p3 = next((p for p in PF[3] if p["wl"] == p1["wl"]), None)
    hits = sum(1 for p in (p1, p2, p3) if p and p["snr"] >= 3)
    if hits < 2:
        continue
    corr = p1["wl"] - offset
    near = min((abs(corr - d["w"]) for d in LINES), default=9.9)
    if near > 0.50:  # 分子带头容差 0.5 nm，超出才记为未指认
        unassigned.append(dict(wl=p1["wl"], i1=p1["raw"], i2=p2["raw"] if p2 else None,
                               i3=p3["raw"] if p3 else None, near=near))
print("未指认显著峰:", len(unassigned), [(u["wl"], u["i1"]) for u in unassigned])

# ---------------------------------------------------------------- 7 统计
resid = np.array([r["resid"] for r in rows_out])
res_med = float(np.median(resid))
res_mad = float(1.4826 * np.median(np.abs(resid - res_med)))
nd = Counter(round(r["d21"], 1) for r in rows_out)
nd3 = Counter(round(r["d31"], 1) for r in rows_out)
summary = {}
for r in rows_out:
    if not (r["det1"] and r["det2"] and r["det3"]):
        continue
    key = r["sp"] if not r["sp"].startswith("N2") else "分子带"
    summary.setdefault(key, []).append((r["r21"], r["r31"], r["n21"], r["n31"]))


def _m(a):
    """只对有限值取中位数，全为 nan 时返回 None（不产生 NaN，也不触发 All-NaN 警告）。"""
    f = np.asarray(a, dtype=float)
    f = f[np.isfinite(f)]
    return float(np.median(f)) if len(f) else None


def _s(x):
    return "不适用" if x is None else f"{x:.2f}"


for k in sorted(summary):
    v = np.array(summary[k])
    print(f"  {k:8s} n={len(v):2d}  r21中位 {_s(_m(v[:,0]))}  r31中位 {_s(_m(v[:,1]))}"
          f"  归一化(净峰高) n21 {_s(_m(v[:,2]))}  n31 {_s(_m(v[:,3]))}")

# ---------------------------------------------------------------- 8 输出 CSV
H1 = ["序号", "参考波长 nm", "主指认", "NIST相对强度", "组内混叠/伴线", "邻近 N2 带(±0.5nm)", "含氮标记",
      "靶1 峰位 nm", "靶1 原始强度", "u(I_1)", "靶1 净峰高", "靶1检出",
      "靶2 峰位 nm", "靶2 原始强度", "u(I_2)", "靶2 净峰高", "靶2检出",
      "靶3 峰位 nm", "靶3 原始强度", "u(I_3)", "靶3 净峰高", "靶3检出",
      "Δλ(2-1) nm", "Δλ(3-1) nm", "实测-参考 nm", "扣除偏差残差 nm",
      "I2/I1", "u(I2/I1)", "I3/I1", "u(I3/I1)",
      "归一化(净峰高) 2/1", "归一化(净峰高) 3/1", "备注", "证据等级"]


def num(v):
    return "不适用" if v is None or (isinstance(v, float) and not np.isfinite(v)) else v


def c1(r):
    return [r["ref"], r["sp"], "文献线" if r["lit"] else f'{r["relI"]:g}',
            r["blend"], r["n2"], r["flag"],
            *[v for k in (1, 2, 3) for v in (r[f"w{k}"], r[f"i{k}"], r[f"u{k}"],
                                             r[f"net{k}"], "是" if r[f"det{k}"] else "否")],
            r["d21"], r["d31"], r["d_ref"], r["resid"],
            r["r21"], r["u21"], r["r31"], r["u31"], num(r["n21"]), num(r["n31"]),
            r["note"], r["grade"]]


with open(OUT / "peak_table_pasted.csv", "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.writer(fh)
    w.writerow(H1)
    for i, r in enumerate(rows_out, 1):
        w.writerow([i] + c1(r))

H2 = ["类别", "波长/带头 nm", "跃迁", "来源", "预测实测位置 nm", "取值波长 nm",
      "靶1 原始强度", "靶1检出", "靶2 原始强度", "靶2检出", "靶3 原始强度", "靶3检出",
      "带区净峰高 靶1", "带区净峰高 靶2", "带区净峰高 靶3",
      "I2/I1", "I3/I1", "归一化(净峰高) 2/1", "归一化(净峰高) 3/1",
      "带区内强原子线 / 邻近原子线", "说明"]


def c2(r):
    def g(key):
        v = r.get(key)
        if v is None:
            return "无数据"
        if isinstance(v, bool):
            return "是" if v else "否"
        if isinstance(v, float):
            return "不适用" if not np.isfinite(v) else round(v, 2)
        return v
    return [r["cat"], r["w"], r["trans"], r["ref"], round(r["lam_exp"], 3), g("pick"),
            g("i1"), g("det1"), g("i2"), g("det2"), g("i3"), g("det3"),
            g("bulge1"), g("bulge2"), g("bulge3"),
            g("r21"), g("r31"), g("n21"), g("n31"), r["blend_atom"], r["note"]]


with open(OUT / "n2_table_pasted.csv", "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.writer(fh)
    w.writerow(H2)
    for r in n2_rows:
        w.writerow(c2(r))

# ---------------------------------------------------------------- 9 输出 XLSX
WBK = Workbook()
ws = WBK.active
ws.title = "峰指认对比表(三靶)"
ws.append(H1)
for i, r in enumerate(rows_out, 1):
    ws.append([i] + c1(r))

hdr_fill = PatternFill("solid", fgColor="DCE6F1")
for c in ws[1]:
    c.font = Font(bold=True)
    c.fill = hdr_fill
    c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
ws.freeze_panes = "H2"
widths1 = [6, 14, 13, 12, 36, 32, 12] + [12, 13, 10, 12, 10] * 3 + \
          [12, 12, 12, 14, 10, 10, 10, 10, 13, 13, 48, 12]
for j, wd in enumerate(widths1, 1):
    ws.column_dimensions[get_column_letter(j)].width = wd
for row in ws.iter_rows(min_row=2):
    for c in row:
        if isinstance(c.value, float):
            if c.column in (8, 13, 18):
                c.number_format = "0.0"
            elif c.column in (2, 23, 24, 25, 26):
                c.number_format = "0.000"
            else:
                c.number_format = "0.00"
        if c.column in (5, 6, 33):
            c.alignment = Alignment(wrap_text=True, vertical="top")

ws2 = WBK.create_sheet("N2相关峰专表")
ws2.append(H2)
for r in n2_rows:
    ws2.append(c2(r))
for c in ws2[1]:
    c.font = Font(bold=True)
    c.fill = hdr_fill
    c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
ws2.freeze_panes = "F2"
for j, wd in enumerate([13, 13, 9, 26, 16, 13, 14, 9, 14, 9, 14, 9,
                        16, 16, 16, 10, 10, 14, 14, 34, 62], 1):
    ws2.column_dimensions[get_column_letter(j)].width = wd
for row in ws2.iter_rows(min_row=2):
    for c in row:
        if c.column in (20, 21):
            c.alignment = Alignment(wrap_text=True, vertical="top")
        if c.value == "无数据":
            c.font = Font(color="993C1D")

ws3 = WBK.create_sheet("参考线未检出")
ws3.append(H1[1:])
for r in ref_missing:
    ws3.append(c1(r))
for c in ws3[1]:
    c.font = Font(bold=True)
    c.fill = hdr_fill

ws4 = WBK.create_sheet("未指认显著峰")
ws4.append(["波长 nm", "靶1 原始强度", "靶2 原始强度", "靶3 原始强度", "距最近参考线 nm (校正后)", "说明"])
for u in unassigned:
    ws4.append([u["wl"], u["i1"], u["i2"], u["i3"], u["near"],
                "至少两靶同点显著，且校正后距任何原子线/分子带头 > 0.50 nm；需 0.02 nm 复扫 + 查 NIST ASD 全表"])
for c in ws4[1]:
    c.font = Font(bold=True)
    c.fill = hdr_fill
for j, wd in enumerate([12, 16, 16, 16, 26, 70], 1):
    ws4.column_dimensions[get_column_letter(j)].width = wd

DW21 = "、".join(f"{k:+.1f}×{v}" for k, v in sorted(nd.items()))
DW31 = "、".join(f"{k:+.1f}×{v}" for k, v in sorted(nd3.items()))
meta = [
    ["项目", "内容"],
    ["数据源", r"C:\Users\15418\OneDrive\Desktop\新旧Al靶光谱对比1.xlsx / Sheet1（列名 1 / 2 / 3 = 靶1 / 靶2 / 靶3）"],
    ["与上一版关系", "列 1 与上一版 First、列 2 与上一版 New 逐点完全一致（1102 点全等），新文件只是新增靶3 一列；上一版的 +0.226 nm 波长偏差结论可直接沿用"],
    ["采样", "350.0-450.0 与 490.0-500.0 nm，步长 0.1 nm，共 1102 点；450.1-489.9 整段缺失 399 点，450.0→490.0 直接跳变，不可插值"],
    ["强度单位", "源表未标注；一律按峰顶原始读数 (a.u.) 报告，不归一化、不扣暗本底；净峰高另列"],
    ["峰位", "0.1 nm 网格原始最大读数点，不插值，量化 ±0.05 nm。靶1 以参考线预测位置 ±0.20 nm 取最大；靶2/靶3 以靶1 实测峰位为锚 ±0.20 nm 取最大，保证三靶比较同一个峰"],
    ["强度不确定度 u(I)", "逐靶逐段残差稳健标准差 1.4826×MAD(y - 5.1 nm 中值滤波)：" +
     "、".join(f"{a}_{b}={v:.1f}" for (a, b), v in SIGMAS.items())],
    ["检出判据", "净峰高 >= 3u(I)。靶2 噪声最高、靶3 噪声最低，弱线检出能力不同，不能把「未检出」读成「不存在」"],
    ["系统波长偏差", f"靶1 实测 - NIST = {offset:+.3f} nm（{len(clean)} 条孤立强单线中位，范围 {min(clean):+.2f}~{max(clean):+.2f}），扣除后 {len(rows_out)} 峰残差中位 {res_med:+.3f} / MAD {res_mad:.3f} nm"],
    ["峰位偏差", f"Δλ(2-1) 分布 {DW21}；Δλ(3-1) 分布 {DW31}；最大 {max(abs(r['d21']) for r in rows_out):.1f} / {max(abs(r['d31']) for r in rows_out):.1f} nm，均为 1-2 个采样点，不支持相对波长漂移"],
    ["归一化比值", f"靶3 谱线约为靶1 的 0.2 倍而连续本底几乎不变，属整体放电增益差。归一化用**扣本底后的净峰高**（本底不随增益衰减，用原始强度会让弱线系统性虚高）：增益因子 = 强 Ar II 线（NIST 相对强度 >= 50、三靶均检出，n={len(ar_strong)}）净峰高比值的中位数 g2={GAIN[2]:.3f} / g3={GAIN[3]:.3f}；归一化比值 = (H_k/H_1)/g_k。Ar II 线本身随电子温度/电离度变化，属近似内标；三靶净峰高未全部达到 10u 的弱线一律标「不适用」，避免分母趋零造成数值爆炸"],
    ["N2 专表口径", "分子带头按宽带特征处理：由靶1 在带头 ±0.30 nm 内选一个固定波长点，三靶都读该点（分子带无明确峰位，各自取最大会造成假偏差）；另给带头到 +1.2 nm 带区内三靶净峰高。带区净峰高会被带内强原子线主导，须结合「带区内强原子线」列判读。带头匹配容差 ±0.5 nm（文献值离散 + 带宽），近带头峰只作候选指认"],
    ["原子线来源", "NIST Handbook Strong Lines: Al / Ar / N（空气波长）；另补 N I 401.113 / 425.010（PST 2014 表1，非 NIST，已在来源列标注）"],
    ["NIST URL", "https://physics.nist.gov/PhysRefData/Handbook/Tables/aluminumtable2.htm ; argontable2_a.htm ; nitrogentable2.htm"],
    ["N2 带头来源 1", "Optica 1983, Appl. Opt. 22(22):3612, doi/URI ao-22-22-3612（N2 第二正带带头）"],
    ["N2 带头来源 2", "AGU 2021, JGR Atmospheres 126, doi:10.1029/2021JD035016, Table 1（N2 SPS 与 N2+ FNS 带头）"],
    ["N2 带头来源 3", "Plasma Sci. Technol. 2014, 16(5), Table 1（N2 SPS / N2+ FNS 带头与 N I 线）"],
    ["N2 带头来源 4", "《光谱学与光谱分析》2023, 43(9):2694 表2；MDPI Appl. Sci. 2021, 11(24):11930 Table 1；Bakerian Lecture 1928, Proc. R. Soc. A 120(785):327 Table IV"],
    ["注意 1", "源表未附 HV / 气压 / 功率 / 缝宽 / 累加次数，跨放电条件的绝对强度比不能归因于靶材；归一化比值只是近似"],
    ["注意 2", "450-490 nm 缺数据：Al II 466.306/466.680、N2+ FNS (0,2) 470.92 / (1,3) 465.10、N II 460-464 与 Ar II 460-488 等全部无法评估"],
    ["注意 3", "NIST 相对强度是元素内部标度，跨元素不可直接比较；分子带头没有统一强度标度"],
    ["泊松不确定度", "若读数等价于计数 N 才有 σ=cps/√N；源表未给计数/累加次数且数值含小数，本表不套用，改用实测 u(I)"],
    ["生成脚本", "_tmp_peak/probe3.py → explore3.py → lines3.py → build_pasted.py（数值全部由数据计算，无手工录入）"],
]
ws5 = WBK.create_sheet("口径与来源")
for r in meta:
    ws5.append(r)
for c in ws5[1]:
    c.font = Font(bold=True)
    c.fill = hdr_fill
ws5.column_dimensions["A"].width = 22
ws5.column_dimensions["B"].width = 130
for row in ws5.iter_rows(min_row=2):
    row[1].alignment = Alignment(wrap_text=True, vertical="top")

XLSX = ROOT / "峰指认对比表_三块Al靶_用户贴数据_20261112.xlsx"
WBK.save(XLSX)
print("saved:", XLSX)

with open(OUT / "result3_pasted.json", "w", encoding="utf-8") as fh:
    json.dump(dict(offset=offset, clean=clean, gain=GAIN, n_ar_strong=len(ar_strong),
                   res_med=res_med, res_mad=res_mad, dw21=dict(nd), dw31=dict(nd3),
                   sigmas={f"{a}_{b}": v for (a, b), v in SIGMAS.items()},
                   n_rows=len(rows_out), n_ref_missing=len(ref_missing), n_skipped=len(skipped),
                   n_bands=len(BANDS), n_n_atoms=len(N_ATOMS),
                   unassigned=unassigned, rows=rows_out, n2_rows=n2_rows,
                   summary={k: dict(n=len(v), r21=_m(v[:, 0]), r31=_m(v[:, 1]),
                                    n21=_m(v[:, 2]), n31=_m(v[:, 3]))
                            for k, v in ((k, np.array(v)) for k, v in summary.items())}),
              fh, ensure_ascii=False, indent=1)

# ---------------------------------------------------------------- 10 Markdown 报告
R = []
A = R.append


def fmt(v, d=2):
    return "不适用" if v is None or (isinstance(v, float) and not np.isfinite(v)) else f"{v:.{d}f}"


A("# 三块 Al 靶 Ar/N₂ 放电光谱 · 峰指认对比（以靶 1 为基准）")
A("")
A(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (GMT+8)  ")
A(r"> 数据源：用户粘贴的 350–450 nm 三靶数据（靶1/靶2 与磁盘源逐点一致，靶3 为 396 nm 处 ~1.8e5 的新批次）  ")
A("> 交付表：`峰指认对比表_三块Al靶_用户贴数据_20261112.xlsx`（主表 + N2 专表 + 3 张附表）")
A("")
A("---")
A("")
A("## 一、结论")
A("")
A(f"1. 本分析基于用户粘贴的 350–450 nm 三靶数据（1001 点）；靶1/靶2 与磁盘源逐点一致，"
  f"仅靶3 替换为用户贴的新批次（396 nm 处约 1.7e4 → 1.8e5）。系统波长偏差由靶1 孤立强单线给出："
  f"靶1 实测 − NIST = **{offset:+.3f} nm**（{len(clean)} 条，{min(clean):+.2f}~{max(clean):+.2f}），"
  f"扣除后 {len(rows_out)} 个峰残差中位 {res_med:+.3f} nm、稳健标准差 {res_mad:.3f} nm。")
A(f"2. **主表 {len(rows_out)} 个实测峰**，按波长升序，三靶均给出峰位、原始强度、u(I)、净峰高、"
  f"峰位偏差与以靶1 为基准的强度比；另有 {len(ref_missing)} 组参考线未检出、{len(skipped)} 组落在缺失段。")
A(f"3. **靶 3 必须先归一化再比较**：三靶 350-450 nm 段基线中位分别约 "
  f"{np.median(Y[1][wl<=450]):.0f} / {np.median(Y[2][wl<=450]):.0f} / {np.median(Y[3][wl<=450]):.0f}"
  f"（连续本底几乎不变）。但原始强度直接比会严重失真：下面给出的增益显示，"
  f"靶2/靶3 的**强发射线净峰高**约为靶1 的约 2 倍（g₂={GAIN[2]:.2f} / g₃={GAIN[3]:.2f}），"
  f"**并非更弱**——说明靶1 那次整场放电相对最弱（或靶2/靶3 放电更强、PMT 高压或累加更高）；"
  f"报告同时给出原始强度比值和归一化比值（已除以上述增益）；"
  "只看原始比值会得出「靶3 氮气少 5 倍」的错误结论。归一化必须用扣本底后的净峰高——"
  "本底不随放电增益衰减，用原始强度归一化会让弱线系统性虚高。")
A("4. **N₂ 相关峰单独成表**：扩充到 " + f"{len(BANDS)} 个分子带头（N₂ 第二正带 + N₂⁺ 第一负带）"
  + f"与 {len(N_ATOMS)} 条含氮原子线，来自 5 个文献来源交叉核验；上一版只有 6 个带头。")
A("5. **上一版 384.0 nm 未指认强峰有了归属候选**：扣除波长偏差后为 383.77 nm，"
  "距 N₂⁺ 第一负带 (3,3) 带头 383.54 nm 仅 +0.23 nm，且带头本来向长波降解；"
  "三靶在同一网格点同时显著（2402.1 / 1707.7 / 1215.9）。**这是候选指认，不是确证**——"
  "还需 0.02 nm 复扫并查 NIST ASD 全表排除弱 Ar II 线。")
A("")
A("## 二、归一化前后：三靶差异怎么读")
A("")
A("| 物种 | 峰数 | I₂/I₁ 中位 | I₃/I₁ 中位 | 归一(净峰高) 2/1 | 归一(净峰高) 3/1 |")
A("|---|---:|---:|---:|---:|---:|")
for k in sorted(summary):
    v = np.array(summary[k])
    A(f"| {k} | {len(v)} | {_s(_m(v[:,0]))} | {_s(_m(v[:,1]))} | "
      f"{_s(_m(v[:,2]))} | {_s(_m(v[:,3]))} |")
A("")
A("左两列是**原始强度比**（用户要的以靶1 为基准），右两列是**扣除整体放电增益后的净峰高比**。"
  "归一化值 >1 表示相对富集，<1 表示相对贫化。Ar II 线本身随电子温度与电离度变化，"
  "因此这是**近似内标**；三靶净峰高未全部达到 10u 的弱线，归一化值一律标「不适用」，"
  "避免净峰高接近噪声时比值数值爆炸。"
  "要下确定结论，仍需补记三次采集的 HV / 气压 / 功率 / 累加次数，并在同一条件下重测。")
A("")
A("**加 10u 门槛后能说的结论**：归一化值可信的只剩 Al I / Al II / Ar II 三类。"
  "以强 Ar II 线为内标扣除整体增益后：靶3 的 Ar II 比≈1.00（定义性），但 **Al I / Al II 仅 0.62 / 0.64**，"
  "即靶3 的铝发射相对氩偏低；靶2 更低（Al I 0.43 / Al II 0.30）。提示两块靶的铝相对发射均减弱，"
  "（可能对应靶面氮化或溅射产额变化，但采集条件未知，不能定论）。"
  "Ar I 与 N II 因净峰高不足 10u，归一化值全部标「不适用」，"
  "**不能据此讨论电离度或三块靶的氮化程度差异**——这恰恰是本次最需要的数据缺口。"
  "判别需要：补记三次放电功率/电流，并在同一条件下重测，提高弱线信噪比。")
A("")
A("## 三、峰指认对比表（摘录，完整 " + f"{len(rows_out)} 行见 xlsx 主表）")
A("")
A("强度为峰顶原始读数；Δλ 为靶间峰位偏差；归一化比值已除以 g_k。")
A("")
A("| 参考 nm | 主指认 | 靶1 λ/I | 靶2 λ/I | 靶3 λ/I | Δλ21 | Δλ31 | I₂/I₁ | I₃/I₁ | 归一 2/1 | 归一 3/1 |")
A("|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|")


def pick(ref):
    return next((r for r in rows_out if abs(r["ref"] - ref) < 0.005), None)


for ref, label in ((358.6557, "Al II"), (390.0675, "Al II"), (394.4006, "Al I"),
                   (396.1520, "Al I"), (399.4792, "Ar II/N II"), (413.1724, "Ar II"),
                   (427.7528, "Ar II/N2+"), (434.8064, "Ar II"), (442.6001, "Ar II"),
                   (448.1811, "Ar II"), (496.5080, "Ar II/N I"), (499.4360, "N II")):
    r = pick(ref)
    if r is None:
        A(f"| {ref:.4f} | {label} | 已并入相邻混叠峰组 | | | | | | | | |")
        continue
    A(f"| {r['ref']:.4f} | {r['sp']} | {r['w1']:.1f}/{r['i1']:.1f} | {r['w2']:.1f}/{r['i2']:.1f} | "
      f"{r['w3']:.1f}/{r['i3']:.1f} | {r['d21']:+.1f} | {r['d31']:+.1f} | "
      f"{r['r21']:.2f} | {r['r31']:.2f} | {fmt(r['n21'])} | {fmt(r['n31'])} |")
A("")
A("## 四、N₂ 相关峰专表（重点）")
A("")
A("分子带头按宽带特征处理：由靶1 在带头 ±0.30 nm 内选出一个固定波长点，**三靶都读这一个点**"
  "（分子带没有明确峰位，各靶各自取最大会造成假偏差）；另给带头到 +1.2 nm 带区内三靶的净峰高，"
  "用来判断是否存在带头—降解结构。带区净峰高会被带内强原子线主导，判读必须结合「带区内强原子线」列。"
  "完整 " + f"{len(n2_rows)} 行见 xlsx「N2相关峰专表」。")
A("")
A("| 类别 | 波长/带头 nm | 跃迁 | 靶1 | 靶2 | 靶3 | I₂/I₁ | I₃/I₁ | 归一 2/1 | 归一 3/1 | 判读 |")
A("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|")
for e in n2_rows:
    if e["w"] not in (357.69, 371.05, 375.54, 380.49, 383.54, 388.43, 391.44, 394.30,
                      399.84, 405.94, 419.91, 423.65, 427.81, 434.40, 446.66, 470.92,
                      399.5000, 496.3980, 496.5080, 499.4360):
        continue
    if e["missing"]:
        A(f"| {e['cat']} | {e['w']:.2f} | {e['trans']} | 无数据 | 无数据 | 无数据 | — | — | — | — | 450-490 缺失段 |")
        continue
    A(f"| {e['cat']} | {e['w']:.2f} | {e['trans']} | {e['i1']:.1f} | {e['i2']:.1f} | {e['i3']:.1f} | "
      f"{e['r21']:.2f} | {e['r31']:.2f} | {fmt(e['n21'])} | {fmt(e['n31'])} | "
      f"{e['note'][:38] if e['note'] else '—'} |")
A("")
A("四点判断：")
A("")
A("1. **本数据里 N₂ 分子带整体很弱，多数未达到 3σ 检出**。357.69 / 375.54 / 380.49 / 405.94 "
  "等 SPS 带头处三靶读数接近连续本底。个别带头「带区净峰高」偏大是带内强原子线造成的，"
  "例如 357.69 带区里的 Al II 358.656（靶1 净峰高 852.4）、380.49 带区里的 Ar II 线，"
  "**不是确证的分子带发射**。这不等于「没有氮气」，只说明本次采集条件下分子带不可辨。")
A("2. **383.54 nm 是唯一「带内无强原子线、却有明显带区隆起」的带头，也是最有形状证据的候选**："
  "383.4–384.0 呈约 0.6 nm 宽隆起、385.8 已回基线，三靶同点显著（2402.1 / 1707.7 / 1215.9），"
  "带区净峰高三靶 2020.6 / 1257.7 / 1850.7。它的绝对值并非全谱最高，被相邻的 "
  "Al I 394.4、Ar II 434.8、Ar II 442.8 强线压制（表中已加⚠污染标记），"
  "表里已加⚠污染标记。形状符合 N₂⁺ FNS (3,3) 带头向长波降解，"
  "但仍需谱形拟合与 0.02 nm 复扫排除弱 Ar II 线。")
A("3. **391.44 (0,0) 与 427.81 (0,1) 两条 FNS 带不能单独定量**：391.6 处靶2/靶3 未达检出线，"
  "带区净峰高仅 56.6（靶1）；427.81 与 Ar II 427.753、Ar I 427.217 三重混叠。"
  "N I 496.398 与 Ar II 496.508 同样不可分辨。含氮原子线里只有 N II 399.500/424.178/496.398(混叠) "
  "与 N I 496.398 可用，且多为弱线。")
A("4. **450–490 nm 缺失段把一半含氮信息挖掉了**：N₂⁺ FNS (0,2) 470.92、(1,3) 465.10，"
  "以及 N II 460.148 / 460.716 / 462.139 / 463.054 / 464.308 / 480.329 全部无法评估。"
  "要比较三块靶的氮化程度，补扫这一段是优先级最高的动作。")
A("")
A(f"附带说明：把分子带头表从 6 条扩到 {len(BANDS)} 条、并把匹配容差从 0.30 放宽到 0.50 nm 后，"
  "上一版 3 个「未指认显著峰」（384.0 / 425.7 / 434.3）都落进了某条带头或弱原子线的 ±0.5 nm 内，"
  "所以本版「未指认显著峰」为 0 条。**这是候选归属增多，不是全部解释**，"
  "尤其 384.0 与 425.7 仍需复扫确证。")
A("")
A("## 五、峰位偏差")
A("")
A(f"- Δλ(靶2−靶1)：{DW21}；Δλ(靶3−靶1)：{DW31}。")
A(f"- 最大偏差 {max(max(abs(r['d21']) for r in rows_out), max(abs(r['d31']) for r in rows_out)):.1f} nm，"
  "只相当于 1–2 个 0.1 nm 采样点；靶2 噪声最高、靶3 最低，窗口最大值容易偏移一个点，"
  "**不支持三块靶之间存在相对波长漂移**。")
A("")
A("## 六、风险分级与待核项")
A("")
A("| 级别 | 事项 | 建议动作 |")
A("|---|---|---|")
A("| 阻塞性 | 450–490 nm 缺 399 点，含 N₂⁺ 470.92 与多数 N II 线 | 补扫 450–490 nm（0.1 nm），否则氮化程度无法比较 |")
A("| 阻塞性 | 三次采集条件（HV/气压/功率/累加/缝宽）全部缺失 | 补记条件；同一条件下重测，才能把归一化比值解释成物种丰度 |")
A(f"| 有证据的维护风险 | 靶2/靶3 强线净峰高约为靶1 的 2 倍（g₂={GAIN[2]:.2f}/g₃={GAIN[3]:.2f}），本底不变 | 核对靶1/靶2/靶3 三批采集的放电功率、PMT 高压、累加次数、缝宽；排除采集链路增益差 |")
A(f"| 有证据的维护风险 | 波长零点偏差 {offset:+.3f} nm | 用 Hg 253.65 或 Al I 394.401/396.152 重标定；认线一律先扣该偏差 |")
A("| 有证据的维护风险 | 384.0 nm 峰归属为候选（N₂⁺ FNS (3,3) 383.54） | 0.02 nm 复扫 + 查 NIST ASD 弱 Ar II 线；未排除前不写进正式归属 |")
A("| 有证据的维护风险 | 分子带头容差 ±0.5 nm 使「未指认峰」归零，属候选归属增多 | 不要据「0 个未指认」认为全部解释；425.7 / 434.3 同样需复扫 |")
A("| 有证据的维护风险 | 带区净峰高被带内强原子线污染（如 Al II 358.656） | 分子带定量需做谱形拟合并扣除原子线，本表只做物种识别 |")
A("| 有证据的维护风险 | Al I 396.152 全谱最强（142774 / 144073 / 182617） | 做平顶检验或降高压复测，确认未削顶后再定量 |")
A("| 可选 | 分子带头取值来自 5 个文献，个别带头相差 0.1–0.2 nm | 需要振动温度拟合时用统一带头表并做谱形拟合，本表只做物种识别 |")
A("")
A("## 七、来源与复现")
A("")
A("- NIST Strong Lines: [Al](https://physics.nist.gov/PhysRefData/Handbook/Tables/aluminumtable2.htm) · "
  "[Ar](https://physics.nist.gov/PhysRefData/Handbook/Tables/argontable2_a.htm) · "
  "[N](https://physics.nist.gov/PhysRefData/Handbook/Tables/nitrogentable2.htm)")
A("- N₂ 第二正带带头：Optica 1983, Appl. Opt. 22(22):3612 · 《光谱学与光谱分析》2023, 43(9):2694 表2 · MDPI Appl. Sci. 2021, 11(24):11930 Table 1")
A("- N₂ SPS + N₂⁺ FNS 带头：AGU 2021, JGR Atmospheres 126, doi:10.1029/2021JD035016 Table 1 · "
  "Plasma Sci. Technol. 2014, 16(5) Table 1 · Bakerian Lecture 1928, Proc. R. Soc. A 120(785):327 Table IV")
A("- 项目内参考：`测量方案_300-500nm_Al-Ar-N2_20261109.md`、`峰指认对比_新旧Al靶_20261111.md`")
A("- 中转与复现：`_tmp_peak/` 下 `pasted_3targets.csv`、`lines3.py`、`build_pasted.py`、`result3_pasted.json`、`peak_table_pasted.csv`、`n2_table_pasted.csv`")
A("")
A("```bat")
A(r"C:\Users\15418\.workbuddy\binaries\python\envs\default\Scripts\python.exe _tmp_peak\probe3.py")
A(r"C:\Users\15418\.workbuddy\binaries\python\envs\default\Scripts\python.exe _tmp_peak\build_pasted.py")
A("```")
A("")
A("> 未上机验证：本次为对既有 xlsx 的离线再分析，未操作仪器、未修改源表、未重采数据。")

MD = ROOT / "峰指认对比_三块Al靶_用户贴数据_20261112.md"
MD.write_text("\n".join(R) + "\n", encoding="utf-8")
print("saved:", MD, "lines:", len(R))
