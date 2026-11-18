# -*- coding: utf-8 -*-
"""靶3 两组数据（列 3 / 3_1，350-450 nm）峰指认表 + 归一化对比。

口径（与三靶版一致）：
- 峰位 = 0.1 nm 网格上原始最大读数点，不插值；量化不确定度 ±0.05 nm。
- 原始强度 = 峰顶原始读数；净峰高 = 原始 - 本地基线（5.1 nm 25 分位）。
- u(I) = 1.4826×MAD(y - 5.1 nm 中值滤波)；检出 = 净峰高 >= 3u。
- 系统波长偏差 = 孤立强单线 (实测 - NIST) 的中位数，两组各自估计。
- 归一化比值 = (H_B/H_A) / g；g 为强 Ar II 线净峰高比的中位数（工作气体内标，近似）。
- 弱线门槛：两组净峰高都需 >= 10u，否则归一化标「不适用」。
- 双口径：净峰高（各组独立取峰，±0.35 nm 窗）+ 面积（同一固定窗积分，免疫 0.1 nm 错格）。
"""
import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter, percentile_filter
from scipy.signal import find_peaks
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from lines3 import ATOMS, BANDS, LINES

OUT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
ROOT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")
XLSX = ROOT / "峰指认对比表_靶3两组_归一化_20261112.xlsx"
MD = ROOT / "峰指认对比_靶3两组_归一化_20261112.md"

# ---------------------------------------------------------------- 1 读数
rows = list(csv.DictReader(open(OUT / "pair_wl.csv", encoding="utf-8-sig")))
wl = np.array([float(r["wl"]) for r in rows])
Y = {"A": np.array([float(r["3"]) for r in rows]),
     "B": np.array([float(r["3_1"]) for r in rows])}
NIST = [d for d in ATOMS if not d.get("lit")]

BASE, SIG = {}, {}
for k, y in Y.items():
    BASE[k] = percentile_filter(y, size=51, percentile=25, mode="nearest")
    resid = y - median_filter(y, size=51, mode="nearest")
    SIG[k] = float(1.4826 * np.median(np.abs(resid - np.median(resid))))


def detect(y, sigma):
    p, pr = find_peaks(y, prominence=3 * sigma, distance=2, width=1)
    return [dict(wl=float(wl[j]), raw=float(y[j]),
                 snr=float(pr["prominences"][i] / sigma)) for i, j in enumerate(p)]


# ---------------------------------------------------------------- 2 系统波长偏差
CLEAN = {}
OFF = {}
for k, y in Y.items():
    cl = []
    for p in detect(y, SIG[k]):
        hits = [d for d in NIST if abs(p["wl"] - d["w"]) <= 0.4]
        if len(hits) == 1 and p["snr"] >= 10:
            cl.append(dict(d=float(p["wl"] - hits[0]["w"]), wl=p["wl"], sp=hits[0]["sp"]))
    CLEAN[k] = cl
    OFF[k] = float(np.median([c["d"] for c in cl]))
OFFSET = float(np.median([OFF["A"], OFF["B"]]))

# ---------------------------------------------------------------- 3 峰测量
GAP = 0.22


def groups_of(lines, gap=GAP):
    g = []
    for d in sorted(lines, key=lambda z: z["w"]):
        if g and d["w"] - g[-1][-1]["w"] <= gap:
            g[-1].append(d)
        else:
            g.append([d])
    return g


def rep(group):
    return max(group, key=lambda d: d["I"])


def local_peak(k, center, tol=0.35):
    """在固定窗内：独立取净峰高点 + 固定窗净面积积分。"""
    sel = np.where(np.abs(wl - center) <= tol + 1e-9)[0]
    if not len(sel):
        return None
    y, net = Y[k], Y[k] - BASE[k]
    j = sel[np.argmax(net[sel])]
    area = float(np.sum(np.maximum(net[sel], 0)) * 0.1)  # nm·counts
    return dict(wl=float(wl[j]), raw=float(y[j]), net=float(net[j]),
                sigma=SIG[k], area=area, det=bool(net[j] >= 3 * SIG[k]))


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
}


def note_for(group):
    return "；".join(dict.fromkeys(NOTE[d["w"]] for d in group if d["w"] in NOTE))


def n2_hint(corr, tol=0.50):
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


GROUPS = groups_of(ATOMS)
ITEMS, MISSING = [], []
for group in GROUPS:
    r = rep(group)
    lam_exp = r["w"] + OFFSET
    if lam_exp < wl[0] - 0.35 or lam_exp > wl[-1] + 0.35:
        MISSING.append((r["w"], r["sp"]))
        continue
    ma, mb = local_peak("A", lam_exp), local_peak("B", lam_exp)
    if ma is None or mb is None:
        MISSING.append((r["w"], r["sp"]))
        continue
    item = dict(lines=list(group), m={"A": ma, "B": mb})
    if ma["det"] or mb["det"]:
        ITEMS.append(item)
    else:
        MISSING.append((r["w"], r["sp"]))

# 同一 0.1 nm 网格点的组合并。
# 注意：只保留谱线清单，不保留任一 item 的测量结果 —— 合并后必须由「组内最强线」
# 重新定中心、两组各自取峰顶。否则会沿用邻近组的测量点，把峰翼当峰顶（假差异）。
MERGED = []
for item in sorted(ITEMS, key=lambda z: z["m"]["A"]["wl"]):
    if MERGED and abs(item["m"]["A"]["wl"] - MERGED[-1]["anchor"]) <= 0.1 + 1e-9:
        MERGED[-1]["lines"] += item["lines"]
    else:
        MERGED.append(dict(lines=list(item["lines"]), anchor=item["m"]["A"]["wl"]))

# 合并后统一重测：以组内最强线为中心，两组各自在 ±0.35 nm 窗内取峰顶
for it in MERGED:
    c = rep(it["lines"])["w"] + OFFSET
    it["m"] = {"A": local_peak("A", c), "B": local_peak("B", c)}

# ---------------------------------------------------------------- 4 内标增益 g
def strong_pair(it):
    a, b = it["m"]["A"], it["m"]["B"]
    return (a["net"] >= 10 * a["sigma"] and b["net"] >= 10 * b["sigma"]
            and a["net"] > 0 and b["net"] > 0)


AR = []
for it in MERGED:
    r = rep(it["lines"])
    if not r["sp"].startswith("Ar II") or r["I"] < 50:
        continue
    if strong_pair(it):
        AR.append(dict(w=r["w"], I=r["I"], sp=r["sp"],
                       wa=it["m"]["A"]["wl"], wb=it["m"]["B"]["wl"],
                       na=it["m"]["A"]["net"], nb=it["m"]["B"]["net"],
                       aa=it["m"]["A"]["area"], ab=it["m"]["B"]["area"],
                       rh=it["m"]["B"]["net"] / it["m"]["A"]["net"],
                       ra=it["m"]["B"]["area"] / it["m"]["A"]["area"]))
G_H = float(np.median([d["rh"] for d in AR]))
G_A = float(np.median([d["ra"] for d in AR]))
# 增益估计的标准误（只含统计涨落）
mad_h = float(1.4826 * np.median(np.abs(np.array([d["rh"] for d in AR]) - G_H)))
U_G = mad_h / np.sqrt(len(AR)) if AR else 0.0
# 经验离散：内标线归一化后对 1 的稳健标准差。
# 内标线是同一物种、同一条件，其离散已包含 0.1 nm 网格错格、峰形变化、
# 混叠与噪声的全部影响 —— 用它做判读阈值，比纯统计 u(n) 诚实得多。
AR_N = np.array([d["rh"] / G_H for d in AR])
SIGMA_EMP = float(1.4826 * np.median(np.abs(AR_N - np.median(AR_N)))) if len(AR) else 0.0
THR = 3 * SIGMA_EMP

# ---------------------------------------------------------------- 5 逐行结果
def finalize(it):
    m, lines = it["m"], it["lines"]
    a, b = m["A"], m["B"]
    corr = a["wl"] - OFFSET
    best = min(lines, key=lambda d: (abs(corr - d["w"]), -d["I"]))
    blend = "; ".join(f'{d["sp"]} {d["w"]:.4f} ({d["I"]:g})'
                      for d in lines if d is not best)
    strong = strong_pair(it)
    rh = b["net"] / a["net"] if a["net"] > 0 and b["net"] > 0 else float("nan")
    ra = b["area"] / a["area"] if a["area"] > 0 else float("nan")
    nh = rh / G_H if strong and np.isfinite(rh) else float("nan")
    na_ = ra / G_A if strong and np.isfinite(ra) else float("nan")
    # 归一化比的不确定度：传播两组的噪声 + 内标增益估计误差
    uh = (nh * np.sqrt((a["sigma"] / a["net"]) ** 2 + (b["sigma"] / b["net"]) ** 2
                       + (U_G / G_H) ** 2)
          if strong and np.isfinite(nh) and a["net"] > 0 and b["net"] > 0 else float("nan"))
    dl = b["wl"] - a["wl"]
    # 双口径一致性：净峰高与面积归一化比是否同向偏离 1
    if np.isfinite(nh) and np.isfinite(na_):
        agree = ((nh - 1) * (na_ - 1) >= 0) or (abs(nh-1) <= THR and abs(na_-1) <= THR)
    else:
        agree = None
    if not strong:
        verdict = "不适用（弱线 <10σ）"
    elif not np.isfinite(nh):
        verdict = "不适用（净峰≤0）"
    elif abs(nh - 1) <= THR:
        verdict = "一致"
    elif agree is False:
        verdict = "偏离·双口径矛盾（需复扫）"
    elif abs(dl) >= 0.1 - 1e-9:
        verdict = "偏离·伴峰位错格（需复扫）"
    elif nh > 1:
        verdict = "偏离·偏高（需复扫）"
    else:
        verdict = "偏离·偏低（需复扫）"
    return dict(
        ref=best["w"], sp=best["sp"], relI=best["I"], blend=blend,
        flag=n_flag(best, lines, corr), hint=n2_hint(corr), note=note_for(lines),
        wa=a["wl"], wb=b["wl"], dl=dl,
        ia=a["raw"], ib=b["raw"], na=a["net"], nb=b["net"],
        aa=a["area"], ab=b["area"],
        ua=a["sigma"], ub=b["sigma"],
        detA=a["det"], detB=b["det"],
        rh=rh, ra=ra, nh=nh, narea=na_, uh=uh, verdict=verdict,
        grade=("2/2 检出" if a["det"] and b["det"] else
               "1/2 检出" if a["det"] or b["det"] else "0/2 检出"),
    )


RES = sorted((finalize(it) for it in MERGED), key=lambda z: z["ref"])

# ---------------------------------------------------------------- 6 N2 / Al 重点
FOCUS = []
for it in MERGED:
    r = finalize(it)
    if (r["sp"].startswith("Al") or r["sp"].startswith("N ")
            or r["flag"] != "—" or r["hint"]):
        FOCUS.append(r)
# 分子带头：A 组在带头附近选固定点，两组同点读（避免带内不同位置）
BAND_ROWS = []
for b in BANDS:
    head = b["w"] + OFFSET
    if head < wl[0] - 0.3 or head > wl[-1] + 0.3:
        continue
    ma = local_peak("A", head, tol=0.30)
    if ma is None:
        continue
    # 同点读两组
    j = int(np.argmin(np.abs(wl - ma["wl"])))
    bb = dict(wl=float(wl[j]), raw=float(Y["B"][j]),
              net=float(Y["B"][j] - BASE["B"][j]), sigma=SIG["B"])
    bulge_a = float(np.max((Y["A"] - BASE["A"])[np.where(
        (wl >= head - 1e-9) & (wl <= head + 1.2 + 1e-9))[0]]))
    bulge_b = float(np.max((Y["B"] - BASE["B"])[np.where(
        (wl >= head - 1e-9) & (wl <= head + 1.2 + 1e-9))[0]]))
    strong = (ma["net"] >= 10 * ma["sigma"] and bb["net"] >= 10 * bb["sigma"]
              and ma["net"] > 0 and bb["net"] > 0)
    rh = bb["net"] / ma["net"] if ma["net"] > 0 else float("nan")
    BAND_ROWS.append(dict(w=b["w"], sp=b["sp"], trans=b["trans"],
                          head=head, wl=ma["wl"],
                          na=ma["net"], nb=bb["net"],
                          bulge_a=bulge_a, bulge_b=bulge_b,
                          detA=bool(ma["net"] >= 3 * SIG["A"]),
                          detB=bool(bb["net"] >= 3 * SIG["B"]),
                          nh=(rh / G_H if strong else float("nan")),
                          note=("带区净峰高受强原子线主导" if bulge_a > 3 * ma["net"] else "—")))

# ---------------------------------------------------------------- 7 统计摘要
STAT = {}
for k, y in Y.items():
    STAT[k] = dict(base=float(np.median(BASE[k])), sigma=SIG[k],
                   rawmed=float(np.median(y)), mx=float(y.max()),
                   wmx=float(wl[y.argmax()]))
netA, netB = Y["A"] - BASE["A"], Y["B"] - BASE["B"]
CORR = float(np.corrcoef(netA, netB)[0, 1])
PA, PB = detect(Y["A"], SIG["A"]), detect(Y["B"], SIG["B"])
wa = sorted(p["wl"] for p in PA)
wb = sorted(p["wl"] for p in PB)
shifts = []
for x in wa:
    d = wb[int(np.argmin(np.abs(np.array(wb) - x)))] - x
    if abs(d) <= 0.15:
        shifts.append(d)
SHIFT0 = sum(abs(s) < 1e-9 for s in shifts)
N_PEAK_A, N_PEAK_B = len(PA), len(PB)

# 归一化后判读统计
VC = Counter(r["verdict"] for r in RES)
DEVIATE = [r for r in RES if r["verdict"].startswith("偏离")]
DEV_DBL = [r for r in DEVIATE if "双口径矛盾" in r["verdict"]]
DEV_SHIFT = [r for r in DEVIATE if "峰位错格" in r["verdict"]]
VALID = [r for r in RES if np.isfinite(r["nh"])]
IQ_NH = (float(np.percentile([r["nh"] for r in VALID], 75)
               - np.percentile([r["nh"] for r in VALID], 25)) if VALID else float("nan"))
STAT_NOTE = f"分别为 {STAT['A']['base']:.0f} / {STAT['B']['base']:.0f} a.u."
# 两口径同向但幅度差大的行（证据更弱）
AMP_GAP = [r for r in DEVIATE if np.isfinite(r["narea"])
           and abs(r["nh"] - r["narea"]) >= 0.2]

# ---------------------------------------------------------------- 8 写 xlsx
HDR_FILL = PatternFill("solid", fgColor="1F4E79")
SUB_FILL = PatternFill("solid", fgColor="DDEBF7")
WARN_FILL = PatternFill("solid", fgColor="FCE4D6")
OK_FILL = PatternFill("solid", fgColor="E2EFDA")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def fnum(v, nd=1):
    return "" if v is None or (isinstance(v, float) and not np.isfinite(v)) else round(float(v), nd)


def sheet(wb, title, headers, data, widths, warns=None):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(1, c)
        cell.fill = HDR_FILL
        cell.font = Font(bold=True, color="FFFFFF", size=10)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER
    ws.row_dimensions[1].height = 34
    for r_i, row in enumerate(data, 2):
        ws.append(row)
        for c in range(1, len(headers) + 1):
            cell = ws.cell(r_i, c)
            cell.border = BORDER
            cell.alignment = Alignment(vertical="center", wrap_text=(c in (2, 3, len(headers))))
            cell.font = Font(size=10)
        if warns:
            col = warns(r_i - 2)
            if col:
                for c in range(1, len(headers) + 1):
                    ws.cell(r_i, c).fill = col
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{len(data)+1}"
    return ws


wb = Workbook()
wb.remove(wb.active)

MAIN_H = ["NIST 波长\n(nm)", "主指认", "NIST\n相对强度", "组内其他谱线（混叠）",
          "含氮标记", "邻近 N2 带", "备注",
          "组 3 峰位\n(nm)", "组 3 原始\n(a.u.)", "组 3 净峰高", "组 3 σ", "组 3 检出",
          "组 3_1 峰位\n(nm)", "组 3_1 原始\n(a.u.)", "组 3_1 净峰高", "组 3_1 σ", "组 3_1 检出",
          "峰位差\n3_1−3 (nm)", "净峰高比\n3_1/3", "面积比\n3_1/3",
          "归一化比\n(净峰高)", "u(n) 统计下限", "归一化比\n(面积)", "判读", "证据等级"]
MAIN_D = []
for r in RES:
    MAIN_D.append([
        round(r["ref"], 4), r["sp"], r["relI"], r["blend"], r["flag"], r["hint"], r["note"],
        round(r["wa"], 1), fnum(r["ia"]), fnum(r["na"]), fnum(r["ua"], 1), "是" if r["detA"] else "否",
        round(r["wb"], 1), fnum(r["ib"]), fnum(r["nb"]), fnum(r["ub"], 1), "是" if r["detB"] else "否",
        round(r["dl"], 2), fnum(r["rh"], 3), fnum(r["ra"], 3),
        fnum(r["nh"], 3), fnum(r["uh"], 3), fnum(r["narea"], 3),
        r["verdict"], r["grade"],
    ])


def warn_main(i):
    r = RES[i]
    if r["verdict"].startswith("偏离"):
        return WARN_FILL
    return None


sheet(wb, "峰指认与归一化对比", MAIN_H, MAIN_D,
      [11, 10, 8, 30, 11, 26, 34, 10, 11, 12, 9, 9, 11, 11, 12, 9, 9,
       11, 11, 10, 12, 12, 11, 17, 11], warns=warn_main)

# N2 / Al 重点
FOC_H = ["NIST 波长\n(nm)", "主指认", "组内混叠", "含氮标记", "邻近 N2 带",
         "组 3 净峰高", "组 3_1 净峰高", "归一化比\n(净峰高)", "判读", "备注"]
FOC_D = [[round(r["ref"], 4), r["sp"], r["blend"], r["flag"], r["hint"],
          fnum(r["na"]), fnum(r["nb"]), fnum(r["nh"], 3), r["verdict"], r["note"]]
         for r in FOCUS]
sheet(wb, "Al与N2重点", FOC_H, FOC_D, [11, 10, 30, 11, 28, 13, 13, 12, 17, 36])

# 分子带头专表
BAND_H = ["带头 NIST\n(nm)", "带系", "跃迁", "带头+偏差\n(nm)", "同读波长\n(nm)",
          "组 3 同点净高", "组 3_1 同点净高", "归一化比", "组 3 带区净峰高",
          "组 3_1 带区净峰高", "3σ 检出", "备注"]
BAND_D = [[round(b["w"], 2), b["sp"], b["trans"], round(b["head"], 2),
           round(b["wl"], 1), fnum(b["na"]), fnum(b["nb"]), fnum(b["nh"], 3),
           fnum(b["bulge_a"]), fnum(b["bulge_b"]),
           ("3+3_1" if b["detA"] and b["detB"] else "仅3" if b["detA"] else
            "仅3_1" if b["detB"] else "未检出"), b["note"]]
          for b in BAND_ROWS]
sheet(wb, "N2分子带头", BAND_H, BAND_D, [12, 12, 12, 12, 11, 14, 14, 11, 15, 15, 10, 30])

# 内标线清单
AR_H = ["NIST 波长\n(nm)", "指认", "NIST 相对强度", "组3 峰位", "组3_1 峰位",
        "组3 净峰高", "组3_1 净峰高", "净峰高比", "面积比"]
AR_D = [[round(d["w"], 4), d["sp"], d["I"], round(d["wa"], 1), round(d["wb"], 1),
         fnum(d["na"]), fnum(d["nb"]), fnum(d["rh"], 3), fnum(d["ra"], 3)]
        for d in sorted(AR, key=lambda z: z["w"])]
sheet(wb, "内标ArII线", AR_H, AR_D, [12, 10, 14, 11, 11, 13, 13, 11, 11])

# 口径与参数
META = [
    ["项目", "值 / 口径"],
    ["数据源", "用户粘贴两列数据（表头 3 / 3_1），350.0–450.0 nm，0.1 nm 网格，1001 点"],
    ["列 3 与上一版三靶表靶3", "逐点全等（1001/1001，maxdiff=0）"],
    ["峰位", "0.1 nm 网格上原始最大读数点，不插值；量化不确定度 ±0.05 nm"],
    ["系统波长偏差 组3", f"{OFF['A']:+.4f} nm（n={len(CLEAN['A'])} 条孤立强单线）"],
    ["系统波长偏差 组3_1", f"{OFF['B']:+.4f} nm（n={len(CLEAN['B'])} 条孤立强单线）"],
    ["采用偏差", f"{OFFSET:+.4f} nm（两组一致，取中位）"],
    ["基线", "5.1 nm 窗口 25 分位（percentile_filter size=51）"],
    ["噪声 u(I)", "1.4826×MAD(y − 5.1 nm 中值滤波)，逐组估计"],
    ["检出", "净峰高 >= 3u"],
    ["归一化公式", "n = (H_3_1 / H_3) / g；H 为扣本底后的净峰高"],
    ["增益 g（净峰高）", f"{G_H:.4f}（强 Ar II 线净峰高比中位，n={len(AR)}）"],
    ["增益 g（面积）", f"{G_A:.4f}（同一批线面积比中位）"],
    ["内标选择", "Ar II 且 NIST 相对强度 >= 50，且两组净峰高均 >= 10u"],
    ["增益估计标准误 u_g", f"{U_G:.4f}（1.4826×MAD / sqrt(n)，仅统计涨落）"],
    ["弱线门槛", "两组净峰高都 >= 10u 才给归一化值，否则标「不适用」"],
    ["u(n) 统计下限", "u(n)=n×sqrt((u₃/H₃)²+(u₃_1/H₃_1)²+(u_g/g)²)；只含噪声与内标误差，不含错格/峰形/混叠"],
    ["经验离散 σ_emp", f"{SIGMA_EMP:.4f}（内标线归一化比对 1 的稳健标准差；含错格、峰形、混叠全部实际影响）"],
    ["判读阈值", f"|n−1| <= 3σ_emp = {THR:.3f} 记「一致」；超出记「偏离·需复扫」，并按双口径是否同向 / 是否伴峰位错格再分类"],
    ["为何不用 3u(n)", f"实测归一化比 IQR = {IQ_NH:.3f}，远大于 u(n)（约 0.03–0.10）；纯统计判据会把仪器层面差异误报成物种变化"],
    ["双口径", "净峰高 = 各组在 ±0.35 nm 窗内独立取峰；面积 = 同一固定窗内净强度求和×0.1 nm，免疫 0.1 nm 错格"],
    ["强度单位", "源表未标注；一律按峰顶原始读数 (a.u.) 报告"],
    ["局限 1", "Ar II 线随电子温度/电离度变化，属近似内标，不是绝对定量"],
    ["局限 2", "源表未附 HV / 气压 / 功率 / 缝宽 / 累加次数，整体增益差不能归因于靶材"],
    ["局限 3", "Al I 396.152 为全谱最强，未做平顶检验，不能排除饱和使比值失真"],
    ["局限 4", "本次范围为用户指定的 350–450 nm；450–490 nm 属范围外（非缺测），含氮离子线（N II、N2+ FNS 465.10 / 470.92）无法评估"],
]
sheet(wb, "口径与参数", META[0], META[1:], [24, 92])
ws = wb["口径与参数"]
ws.auto_filter.ref = None
for c in range(1, 3):
    ws.cell(1, c).fill = HDR_FILL
    ws.cell(1, c).font = Font(bold=True, color="FFFFFF", size=10)

wb.save(XLSX)
print("saved:", XLSX)

# ---------------------------------------------------------------- 9 写 md
A_ = []
def A(s=""):
    A_.append(s)

A(f"# 靶3 两组数据（3 / 3_1）峰指认表与归一化对比")
A("")
A(f"> 数据源：用户粘贴两列数据，350.0–450.0 nm、0.1 nm 网格、1001 点。  ")
A(f"> 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}；交付表：`{XLSX.name}`（5 个 sheet）  ")
A(f"> 列 3 与上一版三靶表的靶3 **逐点全等**（1001/1001，maxdiff=0）；列 3_1 为本次新增的一组。")
A("")
A("## 一、结论先行")
A("")
A(f"1. **两组谱形高度一致，差异主体是整体亮度，而不是谱线换了**。净强度 Pearson "
  f"r = {CORR:.3f}；{len(shifts)} 个匹配峰中 {SHIFT0} 个峰位完全同位，其余仅 ±0.1 nm 网格量化错格；"
  f"两组基线中位 {STAT_NOTE}、噪声同量级。以强 Ar II 线（n={len(AR)}）为内标，"
  f"组 3_1 相对组 3 的整体增益 **g = {G_H:.3f}（净峰高）/ {G_A:.3f}（面积）**，"
  f"即 3_1 组整体暗约 {100*(1-G_H):.0f}%（峰高口径）。"
  f"这符合「同一谱形、不同曝光」的特征；但源表未附采集条件，"
  f"**不能据此断言两次是同一放电条件或同一块靶**，归一化后再比才有意义。")
A(f"2. **归一化后以「一致」为主，偏离项只作异常清单、不作物种变化结论**：主表 {len(RES)} 行中，"
  f"「一致」{VC.get('一致',0)} 行、偏离待复核 {len(DEVIATE)} 行（其中双口径矛盾 {len(DEV_DBL)} 行、"
  f"伴峰位错格 {len(DEV_SHIFT)} 行）、弱线不适用 {VC.get('不适用（弱线 <10σ）',0)} 行。"
  f"判据用**内标线自身的经验离散** |n−1| ≤ 3σ_emp = {THR:.3f}，而不是纯统计 u(n)。")
A(f"   **为什么**：实测归一化比 IQR = {IQ_NH:.3f}，而 u(n) 只有约 0.03–0.10 —— "
  f"u(n) 只含光子噪声与内标误差，没含 0.1 nm 网格错格、峰形变化和谱线混叠。"
  f"若用 3u(n) 判「显著」，会把仪器层面的差异误报成物种丰度变化。"
  f"因此本表把超出阈值的行标为「偏离·需复扫」，并区分是双口径矛盾还是峰位错格所致。")
A(f"3. **两组波长标定一致**：组3 {OFF['A']:+.4f} nm（n={len(CLEAN['A'])}）、"
  f"组3_1 {OFF['B']:+.4f} nm（n={len(CLEAN['B'])}），差 {abs(OFF['A']-OFF['B']):.4f} nm，"
  f"远小于 0.1 nm 网格；统一按 {OFFSET:+.4f} nm 扣除。")
A("")
A("### 归一化方法（沿用上一版口径）")
A("")
A("把 Ar II 强线当「尺子」：两卷胶卷曝光不同，先量出曝光倍数再校正所有物体。"
  "具体为 `n = (H_3_1 / H_3) / g`，H 是**扣本底后的净峰高**（本底不随放电增益衰减，"
  "用原始强度会让弱线系统性虚高），g 是强 Ar II 线净峰高比的中位数。"
  "n≈1 表示扣掉整体亮度差后两组该谱线相对氩的比例一致；>1 相对富集，<1 相对贫化。")
A("")
A(f"- 内标线：Ar II、NIST 相对强度 ≥ 50、两组净峰高均 ≥ 10u → n={len(AR)} 条，见「内标ArII线」sheet")
A(f"- g(净峰高)={G_H:.4f}，g(面积)={G_A:.4f}，两者差 {100*abs(G_H-G_A)/G_H:.1f}%（面积口径免疫 0.1 nm 错格，可作稳健性检查）")
A(f"- 弱线门槛：任一组净峰高 < 10u 一律标「不适用」，避免分母趋零数值爆炸")
A(f"- u(n) 统计下限：n×√[(u₃/H₃)²+(u₃_1/H₃_1)²+(u_g/g)²]，仅噪声与内标误差，主表保留此列但**不用于判读**")
A(f"- 判读阈值：内标线归一化比的稳健标准差 σ_emp={SIGMA_EMP:.4f}，"
  f"|n−1| ≤ 3σ_emp={THR:.3f} 记「一致」；超出记「偏离·需复扫」并再分类")
A("")
A("## 二、两组整体统计")
A("")
A("| 量 | 组 3 | 组 3_1 |")
A("|---|---|---|")
A(f"| 基线中位 (a.u.) | {STAT['A']['base']:.1f} | {STAT['B']['base']:.1f} |")
A(f"| 噪声 σ (a.u.) | {STAT['A']['sigma']:.1f} | {STAT['B']['sigma']:.1f} |")
A(f"| 原始读数中位 | {STAT['A']['rawmed']:.1f} | {STAT['B']['rawmed']:.1f} |")
A(f"| 全谱最大原始读数 | {STAT['A']['mx']:.1f} @ {STAT['A']['wmx']:.1f} nm | "
  f"{STAT['B']['mx']:.1f} @ {STAT['B']['wmx']:.1f} nm |")
A(f"| 检出峰数（prominence≥3σ） | {N_PEAK_A} | {N_PEAK_B} |")
A(f"| 波长偏差 | {OFF['A']:+.4f} nm | {OFF['B']:+.4f} nm |")
A("")
A("注意：两组**基线几乎相同**（本底不随增益变），而强峰明显变弱——这正是「整场放电增益差」"
  "的典型特征，也再次说明必须用净峰高归一化。")
A("")
A("## 三、归一化后超出一致性范围的峰（异常清单，需复扫）")
A("")
A(f"阈值 |n−1| ≤ 3σ_emp = {THR:.3f}。下表**不是**物种丰度变化结论，而是需要针对性复核的谱线；"
  "判读列已标明是双口径矛盾、峰位错格，还是双口径同向偏离。")
A("")
if DEVIATE:
    A("| NIST nm | 指认 | 组3 净峰高 | 组3_1 净峰高 | 归一化比 n(峰高) | n(面积) | 峰位差 nm | 判读 |")
    A("|---|---|---|---|---|---|---|---|")
    for r in sorted(DEVIATE, key=lambda z: z["ref"]):
        A(f"| {r['ref']:.4f} | {r['sp']} | {r['na']:.0f} | {r['nb']:.0f} | "
          f"{r['nh']:.3f} | {fnum(r['narea'],3)} | {r['dl']:+.1f} | {r['verdict']} |")
else:
    A("无。所有满足 10u 门槛的谱线归一化后均落在一致性范围内。")
A("")
A("**如何复核**：① 对「双口径矛盾」的行，先看 0.02 nm 步长复扫是否把峰形分开；"
  "② 对「伴峰位错格」的行，优先采用面积口径（对 0.1 nm 错格免疫）；"
  "③ 只有双口径同向、且峰位差为 0 的偏离，才值得进一步查采集条件或物种丰度。")
if AMP_GAP:
    A("")
    A("**证据更弱的一档**：下列行虽然双口径同向偏高，但两个口径的归一化比相差 ≥0.20，"
      "说明峰形/窗宽对结果影响很大，不宜直接解读为相对富集：" +
      "、".join(f"{r['ref']:.4f} {r['sp']}（峰高 {r['nh']:.2f} / 面积 {r['narea']:.2f}）"
                for r in sorted(AMP_GAP, key=lambda z: z["ref"])) + "。")
A("")
A("## 四、Al 与 N₂ 重点")
A("")
A("| NIST nm | 指认 | 组3 净峰高 | 组3_1 净峰高 | 归一化比 | 判读 | 备注 |")
A("|---|---|---|---|---|---|---|")
for r in FOCUS:
    if r["sp"].startswith("Al") or r["flag"] in ("主峰含氮", "混叠含氮"):
        nt = r["note"] if len(r["note"]) <= 60 else r["note"][:58] + "…"
        A(f"| {r['ref']:.4f} | {r['sp']} | {r['na']:.0f} | {r['nb']:.0f} | "
          f"{fnum(r['nh'],3)} | {r['verdict']} | {nt} |")
A("")
A("- Al II 线在 350–450 nm 段仅 2 条（358.6557 / 390.0675）；**450–490 nm 不在本次范围**（用户指定 350–450，"
  "非缺测）使 Al II 466.306 / 466.680 等最强离子线无法评估，因此**不能据此比较铝电离程度**。")
A(f"- N₂ 分子带：本次共 {len(BAND_ROWS)} 个带头落在测量段内，逐带数值见「N2分子带头」sheet。"
  "分子带整体很弱，多数未达 3σ；带区净峰高偏大的带头多被带内强原子线主导，不能当确证分子带发射。")
A("")
A("## 五、数据处理方案（可复现）")
A("")
A("1. 波长轴：350.0 + 0.1×i（i=0…1000）；认线前扣系统偏差 "
  f"{OFFSET:+.4f} nm。")
A("2. 基线：5.1 nm 窗口 25 分位；噪声：1.4826×MAD(y − 5.1 nm 中值滤波)；检出 3σ。")
A("3. 谱线库：`lines3.py`（NIST 强线 + 文献 N₂/N₂⁺ 带头）；同组内谱线按 ≤0.22 nm 合并，"
  "同一 0.1 nm 网格点的组再合并，避免重复计行。")
A("4. 峰测量：固定 ±0.35 nm 窗，两组各自独立取净峰高点（报告峰位差）；另对同一固定窗积分得面积，"
  "作为免疫 0.1 nm 错格的交叉口径。")
A(f"5. 归一化：强 Ar II 内标 → g；逐峰算 n、u(n) 与面积口径 n；10u 门槛；"
  f"以内标线经验离散 3σ_emp={THR:.3f} 判读，偏离项标「需复扫」而非「显著」。")
A("")
A("## 六、风险与未验证项")
A("")
A("| 等级 | 事项 | 建议 |")
A("|---|---|---|")
A("| 后续采集建议 | 450–490 nm 不在本次范围（用户指定 350–450） | 若要比较铝电离程度或氮化程度，需补扫该段，含 Al II 466.3 / N₂⁺ 465.10、470.92 及多数 N II 线 |")
A(f"| 有证据的维护风险 | 两组整体增益差 {100*(1-G_H):.0f}%（{G_H:.3f}）但本底不变 | "
  "补记两组各自的放电功率/PMT 高压/累加次数/缝宽；归一化只能消除整体差，不能替代条件记录 |")
A("| 有证据的维护风险 | 最强 Al I 396.152 两组峰位错 0.1 nm | 做平顶检验或降高压复测；"
  "该点峰高比受错格影响，优先看面积口径 |")
A(f"| 有证据的维护风险 | 归一化比实测 IQR={IQ_NH:.3f}，远大于 u(n) | "
  "0.1 nm 网格下的错格/峰形差异主导离散；要定量比较物种比例需 0.02 nm 步长复扫 |")
A("| 有证据的维护风险 | 源表未附采集条件 | 补记 HV / 气压 / 功率 / 累加 / 缝宽，否则跨条件绝对比不能归因靶材 |")
A("| 可选风格 | Ar II 属近似内标 | 若需绝对定量，改用已知浓度内标气或同步功率归一 |")
A("| 口径说明 | 面积口径 g 与峰高口径差 " + f"{100*abs(G_H-G_A)/G_H:.1f}% | "
  "面积归一化比整体略偏 1（固定窗积分含基线残差），故面积仅作同向性交叉验证，不单独定量 |")
A("")
A("> 未上机验证：本表为离线数据处理，不涉及仪器操作。")

MD.write_text("\n".join(A_) + "\n", encoding="utf-8")
print("saved:", MD)
print("RES", len(RES), "FOCUS", len(FOCUS), "BANDS", len(BAND_ROWS),
      "g", round(G_H, 4), round(G_A, 4), "verdict", dict(VC))

json.dump(dict(offset=OFF, offset_used=OFFSET, gain_h=G_H, gain_area=G_A,
               u_g=U_G, n_ar=len(AR), n_res=len(RES), verdict=dict(VC),
               corr=CORR, shift0=SHIFT0, n_match=len(shifts)),
          open(OUT / "pair_result.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
