# -*- coding: utf-8 -*-
"""生成「新旧 Al 靶光谱峰指认对比表」。

口径：
- 峰位 = 0.1 nm 网格上的原始局部极大（不插值、不平滑），峰位量化不确定度 ±0.05 nm。
- 原始光强度 = 峰顶原始读数（不扣基线、不归一化）；另给扣本地基线后的净峰高。
- 强度不确定度 u(I) = 该列该段逐点残差的稳健标准差（1.4826×MAD）。
- 检出判据：净峰高 >= 3 u(I)。
- 系统波长偏差 = 孤立强单线 (实测 - NIST) 的中位数；由数据算出，不硬编码。
"""
import contextlib
import csv
import io
import json
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter, percentile_filter
from scipy.signal import find_peaks

with contextlib.redirect_stdout(io.StringIO()):  # 复用谱线库与读数，抑制诊断输出
    from peaks import LINES, OUT, wl, F, N, SEGS, detect, PF, PN

# ---------------------------------------------------------------- 1 系统波长偏差
# 孤立强单线：容差 0.4 nm 内只有一条 NIST 原子线，且至少一靶 prominence >= 10 sigma
clean = []
for pf in PF:
    hits = [d for d in LINES if not d["band"] and abs(pf["wl"] - d["w"]) <= 0.4]
    if len(hits) == 1 and pf["snr"] >= 10:
        clean.append(pf["wl"] - hits[0]["w"])
offset = float(np.median(clean))
print("系统性波长偏差 (实测 - NIST):", round(offset, 4), "nm, n =", len(clean),
      "spread =", [round(v, 3) for v in sorted(clean)])

# ---------------------------------------------------------------- 2 不可分辨谱线分组
GAP = 0.22  # nm；0.1 nm 步长 + 仪器线宽 ~0.14 nm 下，间距小于此值的线不分开


def groups_of(lines, gap=GAP):
    g = []
    for d in sorted(lines, key=lambda z: z["w"]):
        if g and d["w"] - g[-1][-1]["w"] <= gap:
            g[-1].append(d)
        else:
            g.append([d])
    return g


GROUPS = groups_of(LINES)


def rep(group):
    """代表线：优先 NIST 相对强度最高者；纯带头组取带头。"""
    atoms = [d for d in group if not d["band"]]
    pool = atoms or group
    return max(pool, key=lambda d: d["I"])


# ---------------------------------------------------------------- 3 基线 / 噪声（逐列逐段）
BASES, SIGMAS = {}, {}
for sname, mask in SEGS:
    for key, y in (("First", F), ("New", N)):
        yy = y[mask]
        BASES[(sname, key)] = percentile_filter(yy, size=51, percentile=25, mode="nearest")
        resid = yy - median_filter(yy, size=51, mode="nearest")
        SIGMAS[(sname, key)] = float(1.4826 * np.median(np.abs(resid - np.median(resid))))


def seg_of(lam):
    if lam <= 450.0 + 1e-9:
        return "350-450"
    if lam >= 490.0 - 1e-9:
        return "490-500"
    return None


def measure(lam_exp, key, tol=0.20):
    """在指定中心 ±tol nm 内取原始读数的最大值点；返回峰位/原始强度/基线/噪声/净高/检出。

    New 侧以 First 实测峰位为中心搜索，保证两靶比较的是同一个峰，
    避免 New 逐点噪声把窗口最大值拉到相邻 0.3 nm 处造成虚假峰位偏差。
    """
    sname = seg_of(lam_exp)
    if sname is None:
        return None
    mask = wl <= 450.0 + 1e-9 if sname == "350-450" else wl >= 490.0 - 1e-9
    idx = np.where(mask)[0]
    x, y = wl[idx], (F if key == "First" else N)[idx]
    sel = np.where(np.abs(x - lam_exp) <= tol + 1e-9)[0]
    if len(sel) == 0:
        return None
    k = sel[np.argmax(y[sel])]
    base = float(BASES[(sname, key)][k])
    sigma = SIGMAS[(sname, key)]
    raw = float(y[k])
    net = raw - base
    return dict(wl=float(x[k]), raw=raw, base=base, sigma=sigma, net=net,
                detect=bool(net >= 3 * sigma), snr=net / sigma)


NOTE = {
    358.6557: "Al II；与 N2 第二正带 (0-1) 357.69 nm 相邻，弱带尾可能叠加",
    380.4900: "N2 第二正带 (0-2) 带头；分子带，非原子线",
    390.0675: "Al II；与 N2+ 第一负带 391.44 nm 邻近可分辨",
    391.4400: "N2+ 第一负带 (0-0) 带头；分子带，非原子线",
    394.4006: "Al I 共振线；与 Ar II 394.61 nm 混叠（后者相对强度仅 25）",
    394.8979: "位于 Al I 394.401 强峰红翼附近，独立指认存疑",
    395.5850: "落在 Al I 394.401 / 396.152 共振双线之间；First 侧读数接近基线，New 侧可能是强峰翼部或噪声，不作为 N II 独立检出证据",
    396.1520: "Al I 最强共振线；强度最高，注意是否削顶/饱和",
    399.5000: "N II 与 Ar II 399.479 nm 几乎重合，归属需其他 N II 线佐证",
    404.1310: "N II 与 Ar II 404.289 / Ar I 404.442 邻近混叠",
    413.1724: "Ar II 强线，电离度诊断常用",
    420.0674: "Ar I 本波段代表线（中性氩普遍弱）",
    427.7528: "Ar II / Ar I 427.217 / N2+ 427.81 三重混叠，不可当作单线定量",
    434.8064: "Ar II 最强诊断线之一",
    442.6001: "Ar II 强线",
    448.1811: "Ar II 强线；接近 450 nm 数据断点",
    466.3056: "Al II 最强线，落在 450-490 nm 缺失段，本数据无法评估",
    496.3980: "N I 与 Ar II 496.508 nm 混叠，N I 定量需另扫 742-747 nm",
}


def note_for(group, missing):
    if missing:
        return "450-490 nm 原始数据缺失，本段无峰可判"
    out = [NOTE[d["w"]] for d in group if d["w"] in NOTE]
    return "；".join(dict.fromkeys(out))


# ---------------------------------------------------------------- 4 逐组测量 → 按实测峰去重 → 指认
raw_rows, ref_missing_raw, skipped = [], [], []
for group in GROUPS:
    r = rep(group)
    lam_exp = r["w"] + offset
    if seg_of(lam_exp) is None:
        skipped.append((r["w"], r["sp"]))
        continue
    mf = measure(lam_exp, "First")
    if mf is None:
        skipped.append((r["w"], r["sp"]))
        continue
    mn = measure(mf["wl"], "New", tol=0.20)  # 以 First 峰位为锚，比较同一个峰
    if mn is None:
        skipped.append((r["w"], r["sp"]))
        continue
    item = dict(lines=list(group), mf=mf, mn=mn)
    (raw_rows if (mf["detect"] or mn["detect"]) else ref_missing_raw).append(item)


def finalize(item):
    """主指认取「扣除系统偏差后峰位最近」的谱线；同行列出全部不可分辨的混叠线。"""
    mf, mn, lines = item["mf"], item["mn"], item["lines"]
    lam_meas = mf["wl"]
    corr = lam_meas - offset
    best = min(lines, key=lambda d: (abs(corr - d["w"]), -d["I"]))
    blend = "; ".join(f'{d["sp"]} {d["w"]:.4f} ({d["I"]:g})' for d in lines if d is not best)
    ratio = mn["raw"] / mf["raw"] if mf["raw"] else float("nan")
    ur = ratio * np.sqrt((mf["sigma"] / mf["raw"]) ** 2 + (mn["sigma"] / mn["raw"]) ** 2)
    grade = ("双靶交叉验证" if mf["detect"] and mn["detect"] else
             "仅 First 检出（New 噪声高）" if mf["detect"] else "仅 New 检出")
    return dict(
        ref=best["w"], sp=best["sp"], relI=best["I"], band=best["band"], blend=blend,
        lam_meas=lam_meas,
        wf=mf["wl"], wf_raw=mf["raw"], wf_u=mf["sigma"], wf_net=mf["net"], wf_det=mf["detect"],
        wn=mn["wl"], wn_raw=mn["raw"], wn_u=mn["sigma"], wn_net=mn["net"], wn_det=mn["detect"],
        d_between=mn["wl"] - mf["wl"], d_ref=lam_meas - best["w"], resid=corr - best["w"],
        ratio=ratio, ur=ur, grade=grade, note=note_for(lines, False),
    )


# 相邻谱线组可能落到同一个 0.1 nm 网格点：合并成一行，混叠线全部列出
merged = []
for item in sorted(raw_rows, key=lambda z: z["mf"]["wl"]):
    if merged and abs(item["mf"]["wl"] - merged[-1]["mf"]["wl"]) <= 0.1 + 1e-9:
        merged[-1]["lines"] += item["lines"]
    else:
        merged.append(dict(lines=list(item["lines"]), mf=item["mf"], mn=item["mn"]))

rows_out = sorted((finalize(m) for m in merged), key=lambda z: z["ref"])
ref_missing = sorted((finalize(m) for m in ref_missing_raw), key=lambda z: z["ref"])
print("实测峰(去重后):", len(rows_out), " 未检出参考组:", len(ref_missing), " 缺失段跳过:", len(skipped))

# ---------------------------------------------------------------- 5 未指认显著峰
# 两靶在同一 0.1 nm 点上都有 prominence >= 3 sigma 的峰，且距任何参考线 > 0.30 nm（校正后）
unassigned = []
for pf in PF:
    pn = next((p for p in PN if p["wl"] == pf["wl"]), None)
    if pn is None or pf["snr"] < 3 or pn["snr"] < 3:
        continue
    corr = pf["wl"] - offset
    near = min((abs(corr - d["w"]) for d in LINES), default=9.9)
    if near > 0.30:
        unassigned.append(dict(wl=pf["wl"], f=pf["raw"], n=pn["raw"],
                               ratio=pn["raw"] / pf["raw"], near=near))
print("未指认显著峰:", len(unassigned), [(u["wl"], u["f"], u["n"]) for u in unassigned])

# ---------------------------------------------------------------- 6 按物种汇总强度比
summary = {}
for row in rows_out:
    if not (row["wf_det"] and row["wn_det"]):
        continue
    key = row["sp"].split()[0] + " " + (row["sp"].split()[1] if len(row["sp"].split()) > 1 else "")
    if key.startswith("N2") or key.startswith("C-B") or key.startswith("B-X"):
        key = "分子带"
    summary.setdefault(key, []).append(row["ratio"])
for k in sorted(summary):
    v = np.array(summary[k])
    print(f"  {k:8s} n={len(v):2d}  median(New/First)={np.median(v):.2f}  range={v.min():.2f}-{v.max():.2f}")

# ---------------------------------------------------------------- 7 输出 CSV
HEAD = ["序号", "参考波长 nm (NIST)", "主指认物种", "NIST相对强度", "组内混叠 / 伴线",
        "First 峰位 nm", "First 原始强度", "u(I_First)", "First 净峰高", "First 检出(>=3u)",
        "New 峰位 nm", "New 原始强度", "u(I_New)", "New 净峰高", "New 检出(>=3u)",
        "峰位偏差 New-First nm", "实测-参考 nm", "扣除系统偏差后残差 nm",
        "强度比 New/First", "u(比值)", "备注", "证据等级"]


def cells(r):
    return [r["ref"], f'{r["sp"]}', f'{r["relI"]:g}' if not r["band"] else "带head", r["blend"],
            r["wf"], r["wf_raw"], r["wf_u"], r["wf_net"], "是" if r["wf_det"] else "否",
            r["wn"], r["wn_raw"], r["wn_u"], r["wn_net"], "是" if r["wn_det"] else "否",
            r["d_between"], r["d_ref"], r["resid"], r["ratio"], r["ur"], r["note"], r["grade"]]


with open(OUT / "peak_table.csv", "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.writer(fh)
    w.writerow(HEAD)
    for i, r in enumerate(rows_out, 1):
        w.writerow([i] + cells(r))

# ---------------------------------------------------------------- 8 输出 XLSX
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

WBOOK = Workbook()
ws = WBOOK.active
ws.title = "峰指认对比表"
ws.append(HEAD)
for i, r in enumerate(rows_out, 1):
    ws.append([i] + cells(r))

hdr_fill = PatternFill("solid", fgColor="DCE6F1")
for c in ws[1]:
    c.font = Font(bold=True)
    c.fill = hdr_fill
    c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
ws.freeze_panes = "F2"
widths = [6, 16, 14, 12, 40, 13, 14, 11, 13, 13, 13, 14, 11, 13, 13, 16, 14, 18, 14, 11, 46, 22]
for j, wd in enumerate(widths, 1):
    ws.column_dimensions[get_column_letter(j)].width = wd
for row in ws.iter_rows(min_row=2):
    for c in row:
        if isinstance(c.value, float):
            if c.column in (6, 11):
                c.number_format = "0.0"
            elif c.column in (2, 16, 17, 18):
                c.number_format = "0.000"
            else:
                c.number_format = "0.00"
        if c.column in (5, 21):
            c.alignment = Alignment(wrap_text=True, vertical="top")

ws2 = WBOOK.create_sheet("参考线未检出")
ws2.append(HEAD[1:])
for r in ref_missing:
    ws2.append(cells(r))
for c in ws2[1]:
    c.font = Font(bold=True)
    c.fill = hdr_fill
ws2.freeze_panes = "E2"

ws3 = WBOOK.create_sheet("未指认显著峰")
ws3.append(["波长 nm", "First 原始强度", "New 原始强度", "强度比 New/First", "距最近参考线 nm (校正后)", "说明"])
for u in unassigned:
    ws3.append([u["wl"], u["f"], u["n"], u["ratio"], u["near"],
                "两靶均显著但 NIST 强线表无对应；可能为弱 Ar II / N2 分子带转动结构 / 仪器响应，需 0.02 nm 复扫确认"])
for c in ws3[1]:
    c.font = Font(bold=True)
    c.fill = hdr_fill
ws3.freeze_panes = "A2"
for j, wd in enumerate([12, 16, 16, 18, 24, 70], 1):
    ws3.column_dimensions[get_column_letter(j)].width = wd

ws4 = WBOOK.create_sheet("口径与来源")
from collections import Counter
_cnt = Counter(round(r["d_between"], 1) for r in rows_out)
DW_DIST = "、".join(f"{k:+.1f} nm × {v}" for k, v in sorted(_cnt.items()))
meta = [
    ["项目", "内容"],
    ["数据源", r"C:\Users\15418\OneDrive\Desktop\新旧Al靶光谱对比.xlsx / Sheet1"],
    ["采样", "350.0-450.0 nm 与 490.0-500.0 nm，步长 0.1 nm，共 1102 点；450.1-489.9 nm 整段缺失（450.0→490.0 直接跳变）"],
    ["强度单位", "源文件未标注；本表一律按原始读数（a.u.）报告，不做归一化，不扣暗本底"],
    ["峰位", "不插值、不平滑，量化不确定度 ±0.05 nm（半步长）。First：参考线预测位置 ±0.20 nm 窗口内原始最大读数点；New：以 First 实测峰位为锚 ±0.20 nm 内原始最大读数点，保证两靶比较同一个峰"],
    ["原始光强度", "峰顶原始读数；「净峰高」= 原始读数 - 本地基线（5.1 nm 窗 25 分位）"],
    ["强度不确定度 u(I)", "逐列逐段残差的稳健标准差 1.4826×MAD( y - 5.1 nm 中值滤波 )"],
    ["检出判据", "净峰高 >= 3 u(I)；「未检出」仅表示该次测量低于该阈值，不等于该谱线不存在"],
    ["系统波长偏差", f"实测 - NIST = {offset:+.3f} nm（{len(clean)} 条孤立强单线的中位数，范围 {min(clean):+.2f} ~ {max(clean):+.2f} nm），疑似波长标定零点偏差"],
    ["峰位偏差(靶间)", "λ_New - λ_First；0.1 nm 网格下量化到 0.1 nm，可测范围 ±0.2 nm；分布 " + DW_DIST
     + f"，最大 {max(abs(r['d_between']) for r in rows_out):.1f} nm，落在采样量化与 New 高噪声范围内，不支持两靶存在相对波长漂移"],
    ["实测-参考", "First 实测峰位 - NIST 空气波长；含上述系统偏差"],
    ["扣除偏差后残差", "First 实测峰位 - 系统偏差 - NIST 空气波长；用于判断指认是否成立"],
    ["证据等级", "「双靶交叉验证」= 两靶净峰高均 >= 3u；仅单靶检出时标注，弱线判读需谨慎（New 噪声约为 First 的 5 倍）"],
    ["谱线分组/去重", "间距 <= 0.22 nm 的参考线视为不可分辨并归为一组；落到同一 0.1 nm 网格点的组再合并为一行，主指认取扣除系统偏差后最近的那条线，其余全部列在「组内混叠」"],
    ["谱线来源", "NIST Handbook of Basic Atomic Spectroscopic Data, Strong Lines: Al / Ar / N（空气波长）"],
    ["谱线 URL", "https://physics.nist.gov/PhysRefData/Handbook/Tables/aluminumtable2.htm ; argontable2_a.htm ; nitrogentable2.htm"],
    ["分子带来源", "测量方案_300-500nm_Al-Ar-N2_20261109.md §一（N2 第二正带 / N2+ 第一负带带头；非 NIST 原子线）"],
    ["注意 1", "NIST 相对强度是同一元素内部标度，跨元素数值不可直接比较"],
    ["注意 2", "跨放电条件（HV / 气压 / 功率 / 缝宽）的强度比不可直接归因于靶材差异，源文件未附采集条件"],
    ["注意 3", "450-490 nm 缺数据：Al II 466.31/466.68、Ar II 460.96/465.79/476.49/487.99、N2+ 470.92 等强线全部无法评估"],
    ["泊松不确定度", "若原始读数等价于计数 N，则 σ=√N；源文件未给计数/累加次数，故本表不套用，改用实测噪声 u(I)"],
    ["生成脚本", "_tmp_peak/probe.py → peaks.py → build_table.py（数值全部由数据计算，无手工录入）"],
]
for r in meta:
    ws4.append(r)
for c in ws4[1]:
    c.font = Font(bold=True)
    c.fill = hdr_fill
ws4.column_dimensions["A"].width = 22
ws4.column_dimensions["B"].width = 120
for row in ws4.iter_rows(min_row=2):
    row[1].alignment = Alignment(wrap_text=True, vertical="top")

XLSX = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\峰指认对比表_新旧Al靶_20261111.xlsx")
WBOOK.save(XLSX)
print("saved:", XLSX)

with open(OUT / "result.json", "w", encoding="utf-8") as fh:
    json.dump(dict(offset=offset, clean=clean, n_rows=len(rows_out),
                   n_ref_missing=len(ref_missing), n_skipped=len(skipped),
                   skipped=skipped, unassigned=unassigned,
                   summary={k: dict(n=len(v), median=float(np.median(v)),
                                    lo=float(np.min(v)), hi=float(np.max(v)))
                            for k, v in summary.items()},
                   sigmas={f"{a}_{b}": v for (a, b), v in SIGMAS.items()},
                   rows=rows_out), fh, ensure_ascii=False, indent=1)
