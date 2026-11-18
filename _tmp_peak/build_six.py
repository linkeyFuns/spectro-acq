# -*- coding: utf-8 -*-
"""六组处理后数据（减基线 + 以 3_1 为基准缩放）的峰指认表。

数据源：桌面 波长测定数据汇总.xlsx / sheet「减基线并缩放_修正口径」
        （A 列波长 350.0-450.0 nm，B-G = 组 1 / 2 / 3_1 / 3_2 / 3_3 / 3_0）

口径：
1. 峰位：处理后数据的 0.1 nm 网格最大点，不插值；量化不确定度 ±0.05 nm。
2. 局部基线：51 点（5.1 nm）25 分位滚动下包络 + 0.6745σ（25 分位比中位低这么多，
   要加回来），对正峰免疫。全局常数基线已扣过，这一步只清残余的宽缓起伏（组 2）。
3. 噪声 σ：残差负半轴中位数 / 0.6745（对正峰与宽本底都免疫）。
   检出阈值 prominence >= 3σ；组 3_0 因子 19.2 把噪声放大到 σ≈595，单独用 6σ。
4. 系统波长偏差：+0.2079 nm（6 组统一），峰位减它再对 NIST。
5. 指认：LINES（NIST 原子线 + N2 SPS / N2+ FNS 带头），窗 ±0.30 nm，
   同窗内 NIST 相对强度最大者为主指认，其余列为混叠。
6. 归一化比：数据已缩放到 3_1，故 n_k = H_k / H_3_1 即已扣除整体亮度差。
   判读阈值取 Ar II 线族比值的经验离散 3σ_emp（含 0.1 nm 错格 / 峰形 / 混叠）。
7. 组 3_0 存在物理前提问题（弱的是放电发射非收光效率），比值列出但不参与判读。
"""
import csv
import json
import statistics as st
from pathlib import Path

import numpy as np
from scipy.ndimage import percentile_filter
from scipy.signal import find_peaks
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from lines3 import ATOMS, BANDS, LINES

SRC = Path(r"C:\Users\15418\OneDrive\Desktop\波长测定数据汇总.xlsx")
OUT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
ROOT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")
XLSX = ROOT / "峰指认表_六组处理后_20261112.xlsx"
MD = ROOT / "峰指认表_六组处理后_20261112.md"

NAMES = ["1", "2", "3_1", "3_2", "3_3", "3_0"]
REF = "3_1"
JUDGE = ["1", "2", "3_2", "3_3"]   # 参与判读的组（3_1 恒为 1，3_0 前提存疑）
OFFSET = 0.2079
GAP = 0.22          # 谱线组聚类半宽
TOL = 0.30          # 原子线指认匹配窗
BAND_TOL = 0.45     # 分子带头匹配窗（带头向长波降解，峰顶可偏离带头 0.3-0.5 nm）
BLEND_NM = 0.60     # 两线间距小于此值视为 0.1 nm 网格下未分辨
WING_NM = 0.70      # 峰翼判定：与更强邻线的实测间距上限
WING_RATIO = 0.30   # 峰翼判定：自身净峰高不足邻线此比例
NEAR_NM = 0.65      # 邻近未分离：实测间距小于约一个线宽
NEAR_H = 2000       # 邻近未分离：只对弱线适用（强线有足够峰顶梯度可定位）
PEAK_TOL = 0.35     # 各组独立取峰顶的窗
WEAK_SNR = 10.0     # 弱线门槛（10σ）

# ---------------------------------------------------------------- 1 读数
wb0 = load_workbook(SRC, data_only=True)
ws0 = wb0["减基线并缩放_修正口径"]
WL = np.array([float(ws0.cell(r, 1).value) for r in range(3, 1004)])
Y = {}
for j, k in enumerate(NAMES, start=2):
    Y[k] = np.array([float(ws0.cell(r, j).value) for r in range(3, 1004)])

# 源表 Sheet1 用于取原始读数与缩放因子（表里已写入，独立核对用）
ws1 = wb0["Sheet1"]
RAW = {}
for j, k in enumerate(NAMES, start=2):
    RAW[k] = np.array([float(ws1.cell(r, j).value) for r in range(3, 1004)])

# ---------------------------------------------------------------- 2 噪声与局部基线
SIG, LOC = {}, {}
for k, y in Y.items():
    lo = percentile_filter(y, percentile=25, size=51, mode="nearest")
    resid = y - lo
    neg = resid[resid < 0]
    SIG[k] = float(-np.median(neg) / 0.6745) if len(neg) else float(np.std(resid))
    LOC[k] = lo + 0.6745 * SIG[k]


def detect(y, sigma, thr=3.0):
    p, pr = find_peaks(y, prominence=thr * sigma, distance=2, width=1)
    return [dict(wl=float(WL[j]), raw=float(y[j]),
                 snr=float(pr["prominences"][i] / sigma)) for i, j in enumerate(p)]


PEAKS = {k: detect(y, SIG[k], 6.0 if k == "3_0" else 3.0) for k, y in Y.items()}

# 系统波长偏差复核（基准组孤立强单线）
NIST_ATOMS = [d for d in ATOMS if not d.get("lit")]
offs = []
for p in PEAKS[REF]:
    hits = [d for d in NIST_ATOMS if abs(p["wl"] - d["w"]) <= 0.4]
    if len(hits) == 1 and p["snr"] >= 10:
        offs.append(p["wl"] - hits[0]["w"])
OFF_CHK = float(np.median(offs)) if offs else float("nan")

# ---------------------------------------------------------------- 3 聚类成谱线组
# 骨架 = 基准组（3_1，峰位最干净）的实测峰；其他组只在骨架 ±0.45 nm 内没有峰时才新增中心，
# 避免各组 ±0.3 nm 的峰位错格把同一个物理峰拆成两行（上一版 434.81/435.22 的重叠即由此而来）。
CENTERS = [p["wl"] for p in PEAKS[REF]]
for k in NAMES:
    if k == REF:
        continue
    for p in PEAKS[k]:
        if not any(abs(p["wl"] - c) <= 0.45 for c in CENTERS):
            CENTERS.append(p["wl"])
CENTERS.sort()

# 相邻中心过近则合并（迭代到收敛，否则平均后的中心会与下一项再次落入阈值内）
while True:
    out, changed = [], False
    for c in CENTERS:
        if out and c - out[-1] < 0.45:
            out[-1] = 0.5 * (out[-1] + c)
            changed = True
        else:
            out.append(c)
    CENTERS = out
    if not changed:
        break

# 每个中心的最近邻距离 -> 动态测量窗（防止窗重叠导致两组取到同一峰顶）
GAP_NEAR = {}
for i, c in enumerate(CENTERS):
    nb = []
    if i > 0:
        nb.append(c - CENTERS[i - 1])
    if i < len(CENTERS) - 1:
        nb.append(CENTERS[i + 1] - c)
    GAP_NEAR[c] = min(nb) if nb else 99.0


def measure(k, center):
    """在该组自身峰顶处取净峰高（双口径）。窗半宽随最近邻间距自适应。"""
    half = min(PEAK_TOL, 0.5 * GAP_NEAR.get(center, 99.0) - 0.02)
    m = np.where(np.abs(WL - center) <= half)[0]
    if len(m) == 0:
        return None
    j = int(m[np.argmax(Y[k][m])])
    base = float(LOC[k][j])
    h = float(Y[k][j] - base)
    area = float(np.sum(np.maximum(Y[k][m] - LOC[k][m], 0.0)) * 0.1)
    return dict(wl=float(WL[j]), raw=float(Y[k][j]), base=base,
                net=h, area=area, sigma=float(SIG[k]),
                det=(h >= 3 * SIG[k]))


def identify(center):
    c = center - OFFSET
    hits = [d for d in LINES
            if abs(c - d["w"]) <= (BAND_TOL if d.get("band") else TOL)]
    if not hits:
        return None, []
    hits = sorted(hits, key=lambda d: (-d.get("I", 0), abs(c - d["w"])))
    return hits[0], hits


def sp_label(d):
    if d is None:
        return "未指认"
    if d.get("band"):
        return f"{d['sp']} {d['trans']}"
    return d["sp"]


# ---------------------------------------------------------------- 4 逐组测量
ROWS = []
for center in CENTERS:
    best, hits = identify(center)
    ms = {k: measure(k, center) for k in NAMES}
    det_groups = [k for k in NAMES if ms[k] and ms[k]["det"]]
    if len([k for k in det_groups if k != "3_0"]) < 2:
        continue
    others = [f"{sp_label(d)} {d['w']:.2f}" for d in hits if d is not best]
    if (best is not None) and best.get("band") and abs(center - OFFSET - best["w"]) > TOL:
        others.insert(0, f"峰顶偏离带头 {center - OFFSET - best['w']:+.2f} nm")
    ROWS.append(dict(
        ref=best["w"] if best else float(center - OFFSET),
        sp=sp_label(best),
        relI=(best or {}).get("I", 0),
        band=bool((best or {}).get("band")),
        trans=(best or {}).get("trans", ""),
        wl_meas=center,
        dev=center - (best["w"] if best else float(center - OFFSET)),
        other="；".join(others),
        m=ms, n_det=len(det_groups),
    ))

ROWS.sort(key=lambda r: r["ref"])

# 相邻谱线间距（用实测峰位而非 NIST 波长：可分辨性由实测间距决定）与带内结构注释
for i, r in enumerate(ROWS):
    nb = [abs(r["wl_meas"] - o["wl_meas"]) for j, o in enumerate(ROWS) if j != i]
    r["near"] = min(nb) if nb else 99.0
    if r["band"] and abs(r["dev"]) > TOL:
        r["bandnote"] = f"带内结构，峰顶偏离带头 {r['dev']:+.2f} nm"
    else:
        r["bandnote"] = ""

# ---------------------------------------------------------------- 5 归一化比与判读
def ratio(r, k):
    a, b = r["m"][k], r["m"][REF]
    if not a or not b or b["net"] <= 0:
        return float("nan")
    return a["net"] / b["net"]


for r in ROWS:
    r["n"] = {k: ratio(r, k) for k in NAMES}
    r["narea"] = {}
    for k in NAMES:
        a, b = r["m"][k], r["m"][REF]
        r["narea"][k] = (a["area"] / b["area"]) if (a and b and b["area"] > 0) else float("nan")
    # 判读口径：强峰（基准组净峰高 >=3000）用面积——0.1 nm 网格上一个峰只有 2-3 个点，
    # 峰顶落在网格点之间时单点峰高会被系统性低估/高估（Al I 396 两组分别落在 396.3 / 396.4，
    # 峰高比 1.53 而积分比 1.87）；弱峰面积会累加噪声，仍用峰高。
    r["basis"] = "面积" if (r["m"][REF]["net"] >= 3000 and r["m"][REF]["area"] > 0) else "峰高"
    r["nu"] = r["narea"] if r["basis"] == "面积" else r["n"]
    # 双口径分歧：只在面积口径下检查——用峰高的弱线本来就不看面积，报分歧没意义
    r["conflict"] = ([k for k in JUDGE
                      if np.isfinite(r["n"][k]) and np.isfinite(r["narea"][k])
                      and abs(r["n"][k] - r["narea"][k]) > 0.30]
                     if r["basis"] == "面积" else [])

# 经验离散：只用 Ar II 强线（基准组净峰高 >=1000、5 个正常组都 >=10σ）在 4 个判读组上的 n 值。
# 不能用全部 Ar II 行——弱线会把离散撑到 0.4 以上，判读阈值失去判别力。
MAIN5 = ["1", "2", "3_1", "3_2", "3_3"]
samp = []
for r in ROWS:
    if r["sp"] != "Ar II":
        continue
    if r["m"][REF]["net"] < 1000:
        continue
    if any(r["m"][k]["net"] < WEAK_SNR * r["m"][k]["sigma"] for k in MAIN5):
        continue
    for k in JUDGE:
        v = r["nu"][k]
        if np.isfinite(v):
            samp.append(v)
S_EMP = float(1.4826 * np.median(np.abs(np.array(samp) - np.median(samp)))) if len(samp) > 3 else float("nan")
THR = 3 * S_EMP

for r in ROWS:
    vals = [r["nu"][k] for k in JUDGE if np.isfinite(r["nu"][k])]
    weak = [k for k in MAIN5
            if (not r["m"][k]) or r["m"][k]["net"] < WEAK_SNR * r["m"][k]["sigma"]]
    if not vals:
        r["verdict"] = "不适用（无有效比值）"
    elif weak:
        r["verdict"] = "不适用（弱线 <10σ）"
    elif max(abs(v - 1) for v in vals) <= THR:
        r["verdict"] = "一致"
    else:
        over = [k for k in JUDGE if np.isfinite(r["nu"][k]) and abs(r["nu"][k] - 1) > THR]
        dirs = {("偏高" if r["nu"][k] > 1 else "偏低") for k in over}
        r["verdict"] = ("偏离·" + "/".join(sorted(dirs))) + f"（{','.join(over)}）"
        if over == ["2"]:
            r["verdict"] += "·组2可靠性低"
    if (not r["verdict"].startswith("不适用")) and r["conflict"]:
        r["verdict"] += f"；{'/'.join(r['conflict'])} 两口径差>0.3"
    r["weak"] = weak
    # 峰翼/肩峰处理：与更强邻线很近、且自身峰高不足邻线 30% 时，本行信号主要是邻线拖尾，
    # 比值由线宽与峰形决定而非物种（427.217 曾因此四个组一致虚报偏高 1.5 倍）
    if not r["verdict"].startswith("不适用"):
        nb = [o for o in ROWS if o is not r and abs(o["wl_meas"] - r["wl_meas"]) < WING_NM]
        if nb:
            top = max(nb, key=lambda o: o["m"][REF]["net"])
            if (r["m"][REF]["net"] < WING_RATIO * top["m"][REF]["net"]
                    and abs(r["wl_meas"] - top["wl_meas"]) < WING_NM):
                r["verdict"] = (f"混叠·峰翼（距 {top['ref']:.2f} 峰 {r['near']:.2f} nm，"
                                f"峰高仅其 {r['m'][REF]['net']/top['m'][REF]['net']:.0%}）")
    # 邻近未分离的弱线：间距小于约一个线宽、且邻峰本身够强（>= 本行一半）时，
    # 测量窗必然吃进邻峰翼，比值由峰位差而非物种决定
    # （N II 424.178 因此对 Ar II 423.72 虚报偏高 5 倍；邻峰是弱线则不构成污染）
    if (not r["verdict"].startswith("不适用")
            and r["near"] < NEAR_NM and r["m"][REF]["net"] < NEAR_H):
        nb = [o for o in ROWS if o is not r and abs(o["wl_meas"] - r["wl_meas"]) < NEAR_NM]
        if any(o["m"][REF]["net"] >= 0.5 * r["m"][REF]["net"] for o in nb):
            r["verdict"] = f"邻近未分离（间距 {r['near']:.2f} nm，弱线不判读）"
    # 分子带：峰顶落在带内哪个起伏取决于带形与仪器的响应，不是原子线的固定峰位，
    # 因此峰高比不可当物种比读（带区净峰高见 N₂ 分子带头 sheet）
    if r["band"] and abs(r["dev"]) > TOL and not r["verdict"].startswith("不适用"):
        r["verdict"] = "分子带·带形峰顶（不作比值判读）"

# ---------------------------------------------------------------- 6 统计
STRONG = [r for r in ROWS if min(r["m"][k]["net"] for k in ["1", "2", "3_1", "3_2", "3_3"]) >= 800]
BYS = {}
for r in ROWS:
    BYS.setdefault(r["sp"], []).append(r)

VC = {}
for r in ROWS:
    VC[r["verdict"]] = VC.get(r["verdict"], 0) + 1

print("=" * 78)
print("sigma:", {k: round(v, 1) for k, v in SIG.items()})
print("偏差复核 %.4f nm (n=%d)  设定 %.4f" % (OFF_CHK, len(offs), OFFSET))
print("谱线组 %d, 主表 %d 行, Ar II 强线样本 %d, sigma_emp %.4f, 3sigma %.4f"
      % (len(CENTERS), len(ROWS), len(samp), S_EMP, THR))
print("判读:", VC)
print("明显峰(5组净峰高>=800):", len(STRONG))

# ================================================================ 输出 xlsx
HDR_F = Font(bold=True, size=10)
TIT_F = Font(bold=True, size=12)
CEN = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="top", wrap_text=True)
HDR_FILL = PatternFill("solid", fgColor="DDEBF7")
OK_FILL = PatternFill("solid", fgColor="E2EFDA")
WARN_FILL = PatternFill("solid", fgColor="FFF2CC")
GREY_FILL = PatternFill("solid", fgColor="F2F2F2")
THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def style_sheet(ws, nrow, ncol, widths, hdr_row=1):
    for c in range(1, ncol + 1):
        cell = ws.cell(hdr_row, c)
        cell.font = HDR_F
        cell.fill = HDR_FILL
        cell.alignment = CEN
        cell.border = BOX
    for r in range(1, nrow + 1):
        for c in range(1, ncol + 1):
            ws.cell(r, c).border = BOX
            if r > hdr_row:
                ws.cell(r, c).alignment = CEN
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = ws.cell(hdr_row + 1, 1)


wb = Workbook()
ws = wb.active
ws.title = "峰指认主表"

H = (["NIST\n(nm)", "实测\n(nm)", "偏差\n(nm)", "主指认", "NIST\nI"]
     + [f"净峰高\n组{k}" + ("\n(不判读)" if k == "3_0" else "") for k in NAMES]
     + [f"n = 组{k}/3_1" + ("\n(不判读)" if k == "3_0" else "") for k in NAMES]
     + ["判读口径", "检出组数", "组内混叠 / 邻近谱线", "判读"])
ws.append(H)
for r in ROWS:
    weak_row = r["verdict"].startswith("不适用")
    vals = [round(r["ref"], 4), round(r["wl_meas"], 2), round(r["dev"], 2), r["sp"], r["relI"] or "-"]
    vals += [round(r["m"][k]["net"]) if r["m"][k] else None for k in NAMES]
    # 弱线的比值分母趋零，数值不可用，直接留空避免被当真实差异读
    vals += ["—" if weak_row else (round(r["nu"][k], 3) if np.isfinite(r["nu"][k]) else "—")
             for k in NAMES]
    vals += [r["basis"], r["n_det"], r["other"] or "单线", r["verdict"]]
    ws.append(vals)
    row = ws.max_row
    if r["verdict"] == "一致":
        fill = OK_FILL
    elif r["verdict"].startswith("偏离"):
        fill = WARN_FILL
    else:
        fill = GREY_FILL
    for c in range(1, len(H) + 1):
        ws.cell(row, c).fill = fill
    # 3_0 两列独立置灰（不参与判读）
    for c in (11, 17):
        ws.cell(row, c).fill = GREY_FILL
style_sheet(ws, ws.max_row, len(H),
            [9, 8, 7, 15, 6] + [11] * 6 + [10] * 6 + [9, 8, 34, 30])

# ---- 明显峰（精简视图）
ws2 = wb.create_sheet("明显峰")
H2 = (["NIST\n(nm)", "主指认", "组内混叠 / 邻近", "净峰高 3_1"]
      + [f"n_{k}" for k in JUDGE] + ["口径", "判读"])
ws2.append(H2)
for r in sorted(STRONG, key=lambda z: z["ref"]):
    ws2.append([round(r["ref"], 4), r["sp"], r["other"] or "单线",
                round(r["m"][REF]["net"])]
               + [round(r["nu"][k], 3) if np.isfinite(r["nu"][k]) else "—" for k in JUDGE]
               + [r["basis"], r["verdict"]])
    row = ws2.max_row
    fill = OK_FILL if r["verdict"] == "一致" else (WARN_FILL if r["verdict"].startswith("偏离") else GREY_FILL)
    for c in range(1, len(H2) + 1):
        ws2.cell(row, c).fill = fill
style_sheet(ws2, ws2.max_row, len(H2), [9, 16, 34, 12] + [9] * 4 + [7, 34])

# ---- 按物种汇总
ws3 = wb.create_sheet("按物种汇总")
ws3.append(["物种 / 带系", "峰数", "有判读", "n 中位（4 组）", "n 范围（仅判读行）",
            "一致", "偏离", "主要成员 nm"])
for sp, rs in sorted(BYS.items(), key=lambda z: -len(z[1])):
    # 只统计给出判读的行：弱线（<10σ）净峰高趋零会让比值爆炸（曾出现 16.1、62.2 的假范围）
    rs_ok = [r for r in rs if r["verdict"] == "一致" or r["verdict"].startswith("偏离")]
    vs = [r["nu"][k] for r in rs_ok for k in JUDGE if np.isfinite(r["nu"][k])]
    ok = sum(1 for r in rs if r["verdict"] == "一致")
    dv = sum(1 for r in rs if r["verdict"].startswith("偏离"))
    ws3.append([sp, len(rs), len(rs_ok),
                round(float(np.median(vs)), 3) if vs else "—",
                f"{min(vs):.2f} – {max(vs):.2f}" if vs else "—",
                ok, dv,
                "、".join(f"{r['ref']:.2f}" for r in sorted(rs, key=lambda z: -z["m"][REF]["net"])[:6])])
style_sheet(ws3, ws3.max_row, 8, [20, 7, 8, 14, 14, 7, 7, 46])

# ---- N2 分子带头专表
ws4 = wb.create_sheet("N2分子带头")
ws4.append(["带头\nNIST nm", "带系", "跃迁", "实测 nm"]
           + [f"同点净峰高\n组{k}" for k in NAMES]
           + [f"n_{k}" for k in JUDGE] + ["检出", "窗内强原子线", "可用性"])
BAND_ROWS = []
for d in BANDS:
    m = {k: measure(k, d["w"] + OFFSET) for k in NAMES}
    if not any(m[k] for k in NAMES):
        continue
    nn = {}
    for k in NAMES:
        a, b = m[k], m[REF]
        nn[k] = (a["net"] / b["net"]) if (a and b and b["net"] > 0) else float("nan")
    det = [k for k in NAMES if m[k] and m[k]["net"] >= 3 * m[k]["sigma"]]
    # 主导判断用实测净峰高而不是 NIST 相对强度：Ar I 420.067 的 NIST I 只有 11，
    # 实测却是该窗最强峰（1412），按 NIST 阈值会漏判；反之强 NIST 线在本样品里也可能很弱。
    h_ref = m[REF]["net"] if m[REF] else 0.0
    dom = [r for r in ROWS if (not r["band"]) and abs(r["ref"] - d["w"]) <= 0.30
           and r["m"][REF]["net"] >= 0.5 * max(h_ref, 1.0)]
    poll_strong = [f"{r['sp']} {r['ref']:.2f}" for r in dom]
    BAND_ROWS.append(dict(d=d, m=m, n=nn, det=det,
                          poll=poll_strong, poll_strong=poll_strong))

for b in BAND_ROWS:
    d = b["d"]
    h = b["m"][REF]["net"] if b["m"][REF] else 0.0
    vs_ok = h >= 155
    if b["poll_strong"]:
        use = "⚠ 被原子线主导，不可定量"
    elif len(b["det"]) < 2:
        use = "未检出"
    elif not vs_ok:
        use = "过弱，比值不可用"
    else:
        use = "带形可辨（比值仅参考）"
    ws4.append([d["w"], d["sp"], d["trans"], round(b["m"][REF]["wl"], 2) if b["m"][REF] else "—"]
               + [round(b["m"][k]["net"]) if b["m"][k] else None for k in NAMES]
               + [round(b["n"][k], 3) if (np.isfinite(b["n"][k]) and vs_ok) else "—" for k in JUDGE]
               + [f"{len(b['det'])}/{len(NAMES)}", "、".join(b["poll_strong"]) or "无", use])
    row = ws4.max_row
    if b["poll_strong"]:
        for c in range(1, ws4.max_column + 1):
            ws4.cell(row, c).fill = GREY_FILL
    elif use == "可用" and d["w"] == 383.54:
        for c in range(1, ws4.max_column + 1):
            ws4.cell(row, c).fill = OK_FILL
style_sheet(ws4, ws4.max_row, 4 + 6 + 4 + 3, [9, 12, 7, 8] + [11] * 6 + [8] * 4 + [8, 26, 26])

# ---- 口径与参数
ws5 = wb.create_sheet("口径与参数")
ws5.append(["项目", "取值 / 说明"])
INFO = [
    ("数据源", "桌面 波长测定数据汇总.xlsx / sheet「减基线并缩放_修正口径」"),
    ("处理口径", "(原始读数 − 整体偏移基线) × 缩放因子；基线见 sheet 内参数栏，因子以 3_1 = 1"),
    ("波长范围", "350.0 – 450.0 nm，步长 0.1 nm，1001 点（Δλ 外推不可用）"),
    ("系统波长偏差", f"+{OFFSET:.4f} nm（6 组统一；本次用基准组孤立强单线复核 {OFF_CHK:+.4f} nm，n={len(offs)}）"),
    ("局部基线", "51 点（5.1 nm）25 分位滚动下包络 + 0.6745σ；对正峰与宽缓本底免疫"),
    ("噪声 σ", "；".join(f"{k}={SIG[k]:.1f}" for k in NAMES)),
    ("检出阈值", "prominence ≥ 3σ；组 3_0 用 6σ（其因子 19.2 把噪声放大到 σ≈595）"),
    ("净峰高", "±0.35 nm 窗内各组独立取峰顶 − 局部基线；宽窗免疫 0.1 nm 网格错格"),
    ("面积口径", "同一 ±0.35 nm 窗内 (数据−局部基线) 正部求和 ×0.1 nm；对错格免疫，是强峰的主判读口径"),
    ("判读口径", "基准组净峰高 ≥3000 的强峰用面积（0.1 nm 网格上峰只有 2–3 点，单点峰顶会被低估）；"
                "弱峰面积会累加噪声，仍用峰高。两口径某组差 >0.3 时在判读后点名"),
    ("归一化比 n", "数据已缩放到 3_1，故 n_k = H_k / H_3_1 即为扣除整体亮度差后的比值"),
    ("判读阈值", f"Ar II 线族经验离散 σ_emp={S_EMP:.4f} → 3σ_emp={THR:.3f}（区间 {1-THR:.3f}–{1+THR:.3f}）"),
    ("判读规则", "4 个参与组 |n−1| 全部 ≤ 3σ_emp 记「一致」；否则记「偏离·偏高/偏低」并点名组别"),
    ("弱线门槛", "任一组净峰高 < 10σ 记「不适用（弱线 <10σ）」，不给判读"),
    ("3_0 特殊处理", "比值列出但不参与判读：其低信号源于放电发射弱而非收光效率（噪声与本底未同比下降），"
                    "缩放因子 19.2 的物理前提不成立"),
    ("N2 表的 n", "分子带表的 n 是带头位置同点净峰高比，与主表的带区峰顶比不同；带顶位置随带形变化，比值仅作参考"),
    ("峰位不确定度", "±0.05 nm（0.1 nm 步长的一半）；0.1 nm 内的相邻谱线视为不可分辨"),
    ("已知局限", "①450–490 nm 不在本次范围，Al II 466.3 / N2+ 465.10、470.92 无法评估；"
                "②0.1 nm 步长不足以做线形拟合与解混叠；③未做仪器响应校正，只能比相对比例"),
]
for k, v in INFO:
    ws5.append([k, v])
for r in range(2, ws5.max_row + 1):
    ws5.cell(r, 1).font = HDR_F
    ws5.cell(r, 2).alignment = LEFT
style_sheet(ws5, ws5.max_row, 2, [18, 108])
ws5.freeze_panes = None

wb.save(XLSX)

# ================================================================ 输出 md
L = []
A = L.append
A("# 六组处理后数据（减基线 + 3_1 基准缩放）峰指认表")
A("")
A(f"> 数据源：`波长测定数据汇总.xlsx` / sheet「减基线并缩放_修正口径」　"
  f"范围 350.0–450.0 nm（0.1 nm，1001 点）　波长偏差统一扣 +{OFFSET:.4f} nm  ")
A(f"> 生成时间：2026-11-12")
A("")
A("## 一、结论先行")
A("")
n_all = len(ROWS)
n_ok = VC.get("一致", 0)
n_dev = sum(v for k, v in VC.items() if k.startswith("偏离"))
n_wing = sum(v for k, v in VC.items() if k.startswith("混叠"))
n_near = sum(v for k, v in VC.items() if k.startswith("邻近"))
n_band = sum(v for k, v in VC.items() if k.startswith("分子带"))
n_na = sum(v for k, v in VC.items() if k.startswith("不适用"))
A(f"1. **共指认 {n_all} 个谱线组**（骨架 = 基准组实测峰，其他组在 ±0.45 nm 内补峰，"
  f"且至少两个正常组在窗内有峰）。判读分布：**一致 {n_ok}、偏离 {n_dev}、"
  f"混叠·峰翼 {n_wing}、邻近未分离 {n_near}、分子带带形 {n_band}、弱线不适用 {n_na}**。")
A(f"2. **判读阈值来自 Ar II 线族自身的经验离散**：σ_emp={S_EMP:.4f}，3σ_emp={THR:.3f}"
  f"（n 在 {1-THR:.3f}–{1+THR:.3f} 内算一致）。它已包含 0.1 nm 网格错格、峰形变化与轻度混叠的实际影响；"
  f"若只传播光子噪声，u(n) 只有 0.03–0.10，会把仪器层面的差异误报成物种变化。")
A("3. **Ar II 族围绕 1 是定义使然，不是独立验证**：缩放因子就是用 4 条 Ar II 孤立强线定出来的。"
  "真正有信息量的是非内标族——Al I / Al II / Ar I / N₂ 带，它们没参与定标。")
AL_OK = [r for r in ROWS if r["sp"].startswith("Al") and r["basis"] == "面积"]
ALMED = {k: float(np.median([r["nu"][k] for r in AL_OK])) for k in JUDGE} if AL_OK else {}
ALMED_H = {k: float(np.median([r["n"][k] for r in AL_OK])) for k in JUDGE} if AL_OK else {}
A(f"4. **最实质的组间差异在铝/氩发射比**（本表的主要物理结论，详见 §二）。"
  f"取 {len(AL_OK)} 条铝线（Al I 394.4 / 396.15、Al II 390.07，均用面积口径）的归一化比中位："
  f"**组 1 = {ALMED['1']:.2f}、组 2 = {ALMED['2']:.2f}、3_2 = {ALMED['3_2']:.2f}、3_3 = {ALMED['3_3']:.2f}**"
  f"（基准组 3_1 = 1）。即相同 Ar/N₂ 条件下 **组 1 的铝相对氩高约 {ALMED['1']:.1f} 倍，"
  f"组 2 低约 {100*(1-ALMED['2']):.0f}%，3_2 与 3_3 与基准组无差别**。"
  f"这与铝靶溅射产额或表面氮化状态一致，但本次没有采集条件记录，不能归因到具体原因。")
A(f"   同一批线若改用峰高口径则得 组 1 = {ALMED_H['1']:.2f}、组 2 = {ALMED_H['2']:.2f}，"
  f"方向一致但幅度偏小——0.1 nm 网格上一个峰只有 2–3 个点，峰顶落在网格点之间时单点峰高会低估，"
  f"**幅度以面积口径为准**。")
A("5. **N₂ 分子带整体仍极弱**：25 条带头的同点净峰高多在 15–400 a.u.（噪声水平附近），"
  "唯一可用的是 **383.54 nm（N₂⁺ FNS (3,3)）**：带内无强原子线、6/6 组检出、同点净峰高 1100。"
  "其余带头要么未检出，要么窗内被 Al I 394.40 / Ar II 434.81 / Ar I 420.07 等原子线主导（表内标灰）。")
A("6. **组 3_0 不参与判读**：它是弱放电（Al I 396 净峰高仅其余组约 1/8），但无峰区噪声与本底并未同比下降，"
  "说明弱的是放电发射本身而非收光效率——用 Ar 线反推的因子 19.2 会把噪声放大到 σ≈595，其比值仅作列示。")
A("7. **组 2 的比值可靠性最低**：它有额外宽缓连续本底（370–390 nm 段低分位 458，其余组 361–387），"
  "σ=77.6 是其余组的 2 倍，多条 Ar II 线比值偏离（0.40–1.69），峰位也系统性偏长波约 0.4 nm。"
  "组 2 的 n 值只宜作方向参考，不宜单独下结论。")
A("")

A("## 二、明显峰的归属与归一化比")
A("")
A(f"筛选：5 个主要组（1/2/3_1/3_2/3_3）净峰高均 ≥ 800 a.u.，共 **{len(STRONG)}** 条。")
A("")
A("| NIST nm | 归属 | 组内混叠 / 邻近 | 净峰高 3_1 | n₁ | n₂ | n₃₋₂ | n₃₋₃ | 口径 | 判读 |")
A("|---|---|---|---|---|---|---|---|---|---|")
for r in sorted(STRONG, key=lambda z: z["ref"]):
    wr = r["verdict"].startswith("不适用")
    A(f"| {r['ref']:.4f} | {r['sp']} | {r['other'] or '单线'} | {r['m'][REF]['net']:.0f} | "
      + " | ".join("—" if wr else (f"{r['nu'][k]:.3f}" if np.isfinite(r["nu"][k]) else "—")
                   for k in JUDGE)
      + f" | {r['basis']} | {r['verdict']} |")
A("")

A("## 三、按物种汇总")
A("")
A("| 物种 / 带系 | 峰数 | 有判读 | n 中位 | n 范围（仅判读行） | 一致 | 偏离 |")
A("|---|---|---|---|---|---|---|")
for sp, rs in sorted(BYS.items(), key=lambda z: -len(z[1])):
    rs_ok = [r for r in rs if r["verdict"] == "一致" or r["verdict"].startswith("偏离")]
    vs = [r["nu"][k] for r in rs_ok for k in JUDGE if np.isfinite(r["nu"][k])]
    A(f"| {sp} | {len(rs)} | {len(rs_ok)} | "
      + (f"{np.median(vs):.3f} | {min(vs):.2f} – {max(vs):.2f} | " if vs else "— | — | ")
      + f"{sum(1 for r in rs if r['verdict']=='一致')} | "
      f"{sum(1 for r in rs if r['verdict'].startswith('偏离'))} |")
A("")
A("n 范围只统计给出判读的行。弱线（<10σ）净峰高接近零，比值在分母趋零时会爆炸"
  "（未过滤时曾出现 16.1、62.2 这类假范围），不能当作真实离散度。")
A("")

A("## 四、N₂ 分子带带头")
A("")
A("| 带头 nm | 带系 | 跃迁 | 同点净峰高 3_1 | n 中位 | 检出组数 | 窗内强原子线 | 可用性 |")
A("|---|---|---|---|---|---|---|---|")
for b in sorted(BAND_ROWS, key=lambda z: z["d"]["w"]):
    h = b["m"][REF]["net"] if b["m"][REF] else 0.0
    vs = [b["n"][k] for k in JUDGE if np.isfinite(b["n"][k])] if h >= 155 else []
    if b["poll_strong"]:
        use = "⚠ 被原子线主导，不可定量"
    elif len(b["det"]) < 2:
        use = "未检出"
    elif not vs:
        use = "过弱，比值不可用"
    else:
        use = "带形可辨（比值仅参考）"
    A(f"| {b['d']['w']:.2f} | {b['d']['sp']} | {b['d']['trans']} | {h:.0f} | "
      + (f"{np.median(vs):.3f}" if vs else "—")
      + f" | {len(b['det'])}/6 | {'、'.join(b['poll_strong']) or '无'} | {use} |")
A("")

A("## 五、口径与局限")
A("")
for k, v in INFO:
    A(f"- **{k}**：{v}")
A("")

MD.write_text("\n".join(L), encoding="utf-8")

json.dump(dict(
    names=NAMES, sigma=SIG, offset=OFFSET, s_emp=S_EMP, thr=THR,
    rows=[dict(ref=r["ref"], sp=r["sp"], other=r["other"], verdict=r["verdict"],
               wl=r["wl_meas"], n={k: (r["n"][k] if np.isfinite(r["n"][k]) else None) for k in NAMES},
               net={k: r["m"][k]["net"] for k in NAMES}) for r in ROWS],
), open(OUT / "six_result.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

with open(OUT / "six_table.csv", "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["NIST", "实测", "偏差", "指认", "NIST_I", "混叠"] + [f"H_{k}" for k in NAMES] + [f"n_{k}" for k in NAMES] + ["判读"])
    for r in ROWS:
        wr = r["verdict"].startswith("不适用")
        w.writerow([round(r["ref"], 4), round(r["wl_meas"], 2), round(r["dev"], 2), r["sp"], r["relI"] or "",
                    r["other"]] + [round(r["m"][k]["net"]) for k in NAMES]
                   + [("" if (wr or not np.isfinite(r["n"][k])) else round(r["n"][k], 4)) for k in NAMES]
                   + [r["verdict"]])

print("saved:", XLSX.name, MD.name, "rows", len(ROWS), "bands", len(BAND_ROWS))
print()
print("=== 明显峰 ===")
for r in sorted(STRONG, key=lambda z: z["ref"]):
    print("%.4f %-16s H=%8.0f  n=%s  [%s] %s" % (
        r["ref"], r["sp"], r["m"][REF]["net"],
        " ".join(f"{r['nu'][k]:.2f}" for k in JUDGE), r["basis"], r["verdict"]))
