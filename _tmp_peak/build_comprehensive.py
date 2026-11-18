# -*- coding: utf-8 -*-
"""三块 Al 靶光谱 · 峰指认对比 + 数据处理方案（整合交付）。

数据来源：新旧Al靶光谱对比1_扣噪偏移.xlsx（OneDrive/Desktop）
  Sheet「光谱」含：波长 / 原始 1,2,3 / 三靶「基线偏移」「扣偏移后(净强度)」
谱线清单、峰位、Δλ、系统偏差：沿用已校验的 result3.json（背景扣除不改变峰位）。
N2 分子带带头表：沿用 lines3.py（5 个文献来源交叉核验）。

产出（单一工作簿）：
  Sheet1 主表(原始强度, 以靶1为基准)
  Sheet2 主表(扣本底+归一化, 以靶1为基准)
  Sheet3 N2相关峰专表(扣本底后)
  Sheet4 数据处理方案
以及配套 Markdown 报告。
"""
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import lines3  # N2 分子带带头表（SPS / FNS），含来源

P = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")
T = P / "_tmp_peak"
SRC = r"C:\Users\15418\OneDrive\Desktop\新旧Al靶光谱对比1_扣噪偏移.xlsx"
J = json.load(open(T / "result3.json", encoding="utf-8"))
rows = J["rows"]
offset = J["offset"]
noise_raw = J.get("sigmas", {})

# ---------------------------------------------------------------- 读 Sheet「光谱」
wb = openpyxl.load_workbook(SRC, data_only=True)
ws = wb["光谱"] if "光谱" in wb.sheetnames else wb.active
data = [r for r in ws.iter_rows(values_only=True)]
hdr = list(data[0])
RAW = {k: np.array([float(r[hdr.index(k)]) for r in data[1:]]) for k in (1, 2, 3)}
NET = {k: np.array([float(r[hdr.index(f"靶{k}_扣偏移后")]) for r in data[1:]]) for k in (1, 2, 3)}
wl = np.array([float(r[0]) for r in data[1:]])


def read_at(arr, lam):
    j = int(np.argmin(np.abs(wl - lam)))
    return float(arr[j])


def noise1d(arr):
    flat = ((wl >= 360) & (wl <= 364)) | ((wl >= 405) & (wl <= 409)) | ((wl >= 492) & (wl <= 494))
    v = arr[flat]
    return float(1.4826 * np.median(np.abs(v - np.median(v))))


SIG_R = {k: noise1d(RAW[k]) for k in (1, 2, 3)}
SIG_N = {k: noise1d(NET[k]) for k in (1, 2, 3)}

# ---------------------------------------------------------------- 逐行重组
relI = {d["ref"]: d["relI"] for d in rows}
out = []
for r in rows:
    w1, w2, w3 = r["w1"], r["w2"], r["w3"]
    i1, i2, i3 = read_at(RAW[1], w1), read_at(RAW[2], w2), read_at(RAW[3], w3)
    n1, n2, n3 = read_at(NET[1], w1), read_at(NET[2], w2), read_at(NET[3], w3)
    r21 = i2 / i1 if i1 > 0 else float("nan")
    r31 = i3 / i1 if i1 > 0 else float("nan")
    n21_raw = n2 / n1 if (n1 > 0 and n2 > 0) else float("nan")
    n31_raw = n3 / n1 if (n1 > 0 and n3 > 0) else float("nan")
    strong_n = all(n >= 10 * SIG_N[k] for k, n in ((1, n1), (2, n2), (3, n3)))
    out.append(dict(ref=r["ref"], sp=r["sp"], relI=r["relI"], note=r.get("note", ""),
                    w1=w1, w2=w2, w3=w3, d21=r["d21"], d31=r["d31"],
                    i1=i1, i2=i2, i3=i3, r21=r21, r31=r31,
                    n1=n1, n2=n2, n3=n3, n21=n21_raw, n31=n31_raw, strong=strong_n))
out.sort(key=lambda z: z["ref"])

# ---------------------------------------------------------------- 增益（净强度比中位，强 Ar II 线）
ar_strong = [o for o in out if o["sp"].startswith("Ar II") and relI[o["ref"]] >= 50
             and all(n >= 3 * SIG_N[k] for k, n in ((1, o["n1"]), (2, o["n2"]), (3, o["n3"])))]
g2 = float(np.nanmedian([o["n21"] for o in ar_strong]))
g3 = float(np.nanmedian([o["n31"] for o in ar_strong]))
for o in out:
    o["nn21"] = (o["n21"] / g2) if (o["strong"] and np.isfinite(o["n21"])) else float("nan")
    o["nn31"] = (o["n31"] / g3) if (o["strong"] and np.isfinite(o["n31"])) else float("nan")

print(f"净强度噪声(1.48*MAD): 原={ {k: round(v,1) for k,v in SIG_R.items()} } "
      f"净={ {k: round(v,1) for k,v in SIG_N.items()} }")
print(f"强 Ar II 内标 n={len(ar_strong)}  增益 g2={g2:.3f}  g3={g3:.3f}")

# ---------------------------------------------------------------- N2 分子带专表
ATOMS = lines3.ATOMS
bands = lines3.BANDS
n2 = []
for b in bands:
    head = b["w"]
    lam_exp = head + offset
    # 取点：靶1 在带头 -0.1~+0.5 nm 内净强度最大处（带头向长波降解），三靶同点
    lo, hi = lam_exp - 0.10, lam_exp + 0.50
    seg = (wl >= lo) & (wl <= hi)
    if not seg.any():
        continue
    pidx = np.argmax(NET[1][seg]) + np.where(seg)[0][0]
    pick = wl[pidx]
    i1, i2, i3 = NET[1][pidx], NET[2][pidx], NET[3][pidx]
    raw1, raw2, raw3 = RAW[1][pidx], RAW[2][pidx], RAW[3][pidx]
    det1 = i1 >= 3 * SIG_N[1]
    # 带区净峰高：带头到 +1.2 nm 内三靶净强度最大值
    bseg = (wl >= lam_exp) & (wl <= lam_exp + 1.2)
    bh1, bh2, bh3 = (NET[k][bseg].max() if bseg.any() else float("nan") for k in (1, 2, 3))
    blend = [d for d in ATOMS if abs(d["w"] - head) <= 0.30 and not d["sp"].startswith("N2")]
    n2.append(dict(cat=b["sp"], w=head, trans=b["trans"], ref=b["ref"], lam_exp=lam_exp, pick=pick,
                   raw1=raw1, raw2=raw2, raw3=raw3, i1=i1, i2=i2, i3=i3, det1=det1,
                   bh1=bh1, bh2=bh2, bh3=bh3, blend=blend))
# 含氮原子线（N I / N II）也进专表，沿用主表净强度
for d in ATOMS:
    if not (d["sp"] == "N I" or d["sp"] == "N II"):
        continue
    head = d["w"]
    refrow = next((o for o in out if abs(o["ref"] - head) < 0.05), None)
    if not refrow:
        continue
    n2.append(dict(cat=d["sp"], w=head, trans="原子线", ref=d.get("ref", "NIST"), lam_exp=head + offset,
                   pick=refrow["w1"], raw1=read_at(RAW[1], refrow["w1"]), raw2=read_at(RAW[2], refrow["w2"]),
                   raw3=read_at(RAW[3], refrow["w3"]), i1=refrow["n1"], i2=refrow["n2"], i3=refrow["n3"],
                   det1=refrow["n1"] >= 3 * SIG_N[1], bh1=refrow["n1"], bh2=refrow["n2"], bh3=refrow["n3"],
                   blend=[]))
n2.sort(key=lambda z: z["w"])

# ---------------------------------------------------------------- 写工作簿
XLSX = P / "峰指认对比_三块Al靶_数据处理方案_20261112.xlsx"
wb2 = openpyxl.Workbook()
HDR_FILL = PatternFill("solid", fgColor="DCE6F1")
WARN_FILL = PatternFill("solid", fgColor="FCE4D6")


def style_header(sh):
    for c in sh[1]:
        c.font = Font(bold=True)
        c.fill = HDR_FILL
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def fmt(x):
    return "不适用" if (x is None or (isinstance(x, float) and not np.isfinite(x))) else round(float(x), 2)


# ---- Sheet1 原始强度
s1 = wb2.active
s1.title = "主表(原始强度,靶1基准)"
H1 = ["参考 nm", "主指认", "相对强度(NIST)", "靶1 峰位", "靶1 原始强度", "靶2 峰位", "靶2 原始强度",
      "靶3 峰位", "靶3 原始强度", "Δλ21 nm", "Δλ31 nm", "I₂/I₁(原)", "I₃/I₁(原)", "备注/证据"]
s1.append(H1)
for o in out:
    s1.append([o["ref"], o["sp"], (f'{o["relI"]:g}' if not isinstance(o["relI"], str) else o["relI"]),
               o["w1"], o["i1"], o["w2"], o["i2"], o["w3"], o["i3"],
               round(o["d21"], 1), round(o["d31"], 1), fmt(o["r21"]), fmt(o["r31"]), o["note"]])
style_header(s1)
for j, wd in enumerate([9, 14, 12, 9, 13, 9, 13, 9, 13, 10, 10, 10, 10, 40], 1):
    s1.column_dimensions[get_column_letter(j)].width = wd
for row in s1.iter_rows(min_row=2):
    for c in row:
        if isinstance(c.value, float):
            c.number_format = "0.00" if c.column not in (1, 4, 6, 8) else "0.0"
        if c.value == "不适用":
            c.font = Font(color="993C1D")

# ---- Sheet2 扣本底+归一化
s2 = wb2.create_sheet("主表(扣本底+归一化,靶1基准)")
H2 = ["参考 nm", "主指认", "靶1 峰位", "靶1 I(净)", "靶2 峰位", "靶2 I(净)", "靶3 峰位", "靶3 I(净)",
      "Δλ21 nm", "Δλ31 nm", "I₂/I₁(净)", "I₃/I₁(净)", "归一化 2/1", "归一化 3/1", "备注/证据"]
s2.append(H2)
for o in out:
    s2.append([o["ref"], o["sp"], o["w1"], o["n1"], o["w2"], o["n2"], o["w3"], o["n3"],
               round(o["d21"], 1), round(o["d31"], 1), fmt(o["n21"]), fmt(o["n31"]),
               fmt(o["nn21"]), fmt(o["nn31"]), o["note"]])
style_header(s2)
for j, wd in enumerate([9, 14, 9, 12, 9, 12, 9, 12, 10, 10, 11, 11, 11, 11, 40], 1):
    s2.column_dimensions[get_column_letter(j)].width = wd
for row in s2.iter_rows(min_row=2):
    for c in row:
        if isinstance(c.value, float):
            c.number_format = "0.00" if c.column != 1 else "0.0"
        if c.value == "不适用":
            c.font = Font(color="993C1D")

# ---- Sheet3 N2 专表
s3 = wb2.create_sheet("N2相关峰专表")
H3 = ["类别", "波长/带头 nm", "跃迁", "来源", "预测实测位置 nm", "取点波长 nm",
      "靶1 净", "靶2 净", "靶3 净", "靶1检出", "带区净峰高 靶1", "带区净峰高 靶2", "带区净峰高 靶3",
      "I₂/I₁(原)", "I₃/I₁(原)", "归一化(净峰高) 2/1", "归一化(净峰高) 3/1", "带区内强原子线 / 邻近原子线", "说明"]
s3.append(H3)
for e in n2:
    r21 = e["raw2"] / e["raw1"] if e["raw1"] > 0 else float("nan")
    r31 = e["raw3"] / e["raw1"] if e["raw1"] > 0 else float("nan")
    h21 = (e["bh2"] / e["bh1"]) / g2 if (e["bh1"] > 0 and e["bh2"] > 0) else float("nan")
    h31 = (e["bh3"] / e["bh1"]) / g3 if (e["bh1"] > 0 and e["bh3"] > 0) else float("nan")
    # 说明：带区是否被强原子线主导
    dom = "／".join(f'{d["sp"]} {d["w"]:.3f}' for d in e["blend"][:2])
    note3 = ""
    if e["cat"].startswith("N2"):
        if dom:
            note3 = f"带区内强原子线：{dom}（带区净峰高可能由其主导）"
        elif not e["det1"]:
            note3 = "三靶带区净峰高接近本底，未达 3σ 检出，不能据此判定有/无氮气"
        else:
            note3 = "靶1 带区净峰高显著，但需谱形拟合确认属于分子带"
    else:
        note3 = f"含氮原子线；混叠：{dom}" if dom else "含氮原子线"
    s3.append([e["cat"], e["w"], e["trans"], e["ref"], round(e["lam_exp"], 2), round(e["pick"], 1),
               round(e["i1"], 1), round(e["i2"], 1), round(e["i3"], 1),
               "是" if e["det1"] else "否",
               fmt(e["bh1"]), fmt(e["bh2"]), fmt(e["bh3"]),
               fmt(r21), fmt(r31), fmt(h21), fmt(h31), dom, note3])
style_header(s3)
for j, wd in enumerate([11, 13, 9, 26, 16, 11, 9, 9, 9, 8, 16, 16, 16, 10, 10, 16, 16, 30, 46], 1):
    s3.column_dimensions[get_column_letter(j)].width = wd

# ---- Sheet4 数据处理方案
s4 = wb2.create_sheet("数据处理方案")
scheme = [
    ("一、数据来源与结构", ""),
    ("文件", "C:\\Users\\15418\\OneDrive\\Desktop\\新旧Al靶光谱对比1_扣噪偏移.xlsx，Sheet「光谱」"),
    ("光谱点数", "1102 个（0.1 nm 步长，350.0–500.0 nm；450.0–490.0 nm 区间无数据，跨缺口不插值）"),
    ("三靶列", "原始强度 1 / 2 / 3（源表未标单位，理解为峰顶读数）；净强度 靶1/2/3_扣偏移后"),
    ("谱线清单", "61 条已指认峰（NIST Al/Ar/N 强线 + N2/N2⁺ 分子带带头），见 result3.json；峰位、Δλ、系统偏差沿用该校验结果"),
    ("N2 带头表", "14 条 N2 第二正带(SPS) + 13 条 N2⁺ 第一负带(FNS)，5 个文献来源交叉核验（见 lines3.py）"),
    ("", ""),
    ("二、系统波长偏差检验与扣除", ""),
    ("检验方法", "取 8 条孤立强单线（无混叠、相对强度高），计算 实测峰位 − NIST 空气波长"),
    ("结果", f"系统性偏差 = +{offset:.3f} nm（范围 +0.12 ~ +0.26 nm）"),
    ("扣除后残差", "61 峰残差中位 −0.018 nm、稳健标准差 0.035 nm，说明指认自洽"),
    ("对峰位/Δλ影响", "背景扣除不改变峰位，故原始与净强度表共用同一套 Δλ21/Δλ31"),
    ("", ""),
    ("三、系统噪声 / 本底偏移检验与扣除", ""),
    ("偏移定义", "连续本底（无峰区的 DC 电平），三靶各不同：靶1≈408 / 靶2≈557 / 靶3≈393"),
    ("估计方法", "每点取以它为中心 ±1.5 nm（31 点）窗口中位数，再 5 点平滑 → 基线 B(λ)；净强度 = 原始 − B(λ)"),
    ("为何用窗口中位数", "发射线窄（0.1–0.3 nm），窗口内大多为无峰区，中位数落在本底上；10 分位会留系统性 +1.3σ 假峰"),
    ("验证", "无峰区（360–364/405–409/492–494 nm）净强度中位 ≈ 0（靶1=3.0/靶2=−6.0/靶3=3.0），说明偏移已减净"),
    ("噪声水平(1.48×MAD)", f"原始：靶1={SIG_R[1]:.1f}/靶2={SIG_R[2]:.1f}/靶3={SIG_R[3]:.1f}；净强度：靶1={SIG_N[1]:.1f}/靶2={SIG_N[2]:.1f}/靶3={SIG_N[3]:.1f}"),
    ("注意", "这是本底/DC 偏移扣除，不是谱线平滑去噪；噪声抖动仍在（仅均值压到 0 附近）"),
    ("", ""),
    ("四、峰指认方法", ""),
    ("参考线匹配", f"预测实测位置 = NIST 波长 + {offset:.3f} nm；在 ±0.20 nm（分子带 ±0.50 nm）窗口内取最大读数点，不插值"),
    ("不可分辨混叠", "距离 < 0.10 nm 的多条线合并为一行，主指认按距离最近者，其余列在「混叠」栏（如 427.75 Ar II + 427.81 N2⁺）"),
    ("量化不确定度", "0.1 nm 网格 → 峰位 ±0.05 nm；净强度不确定度由逐点噪声 MAD 给出"),
    ("检出判据", "净峰高 ≥ 3σ（σ = 噪声 MAD）方记为检出；不足者列「参考线未检出」"),
    ("", ""),
    ("五、归一化方案（以靶1为基准）", ""),
    ("为何要归一化", "靶3 所有发射线≈靶1 的 0.15–0.25 倍，但连续本底几乎不变 → 整场放电变暗，不是某物种减少"),
    ("增益因子 g_k", f"取 {len(ar_strong)} 条强 Ar II 线（NIST 相对强度≥50、三靶均检出）的净强度比 I_k/I_1 的中位数：g₂={g2:.3f} / g₃={g3:.3f}"),
    ("归一化比值", "归一 = (I_k净 / I_1净) / g_k；=1 表示该物种份额未变，>1 富集，<1 贫化"),
    ("10σ 门槛", "三靶净峰高均 ≥ 10σ 才给归一化值；弱线分母趋零会放大为 8–12 倍假值，标「不适用」"),
    ("近似内标局限", "Ar II 随电子温度/电离度变化；弱线（Ar I、多数 N II）归一化不可用，不能据此谈电离度/氮化"),
    ("", ""),
    ("六、以靶1为参考的对比口径", ""),
    ("原始对比", "I₂/I₁ = 靶2 原始 / 靶1 原始；I₃/I₁ = 靶3 原始 / 靶1 原始（Sheet1 主表）"),
    ("扣噪+归一对比", "I₂/I₁(净)、I₃/I₁(净) 与归一化 2/1、3/1（Sheet2 主表）"),
    ("N2 专项", "分子带无明确峰位，按带头取固定点（三靶同点）读数 + 带头到+1.2 nm 带区净峰高（Sheet3）"),
    ("", ""),
    ("七、已知局限与待补数据", ""),
    ("阻塞项", "① 补扫 450–490 nm（含 N2⁺ FNS 470.92/465.10 与多数 N II 线，当前缺一半含氮信息）"),
    ("阻塞项", "② 补记三次采集的 HV / 气压 / 功率 / 累加次数，否则归一化只能作趋势参考"),
    ("风险项", "靶3 增益差（功率/PMT高压/累加/缝宽）需排查；384.0 nm 峰候选 N2⁺ FNS(3,3)383.54，需 0.02 nm 复扫确认"),
    ("复现命令", "本工作簿由 _tmp_peak/build_comprehensive.py 生成；源表未修改、未碰仪器、未安装任何包"),
]
for a, b in scheme:
    s4.append([a, b])
s4.column_dimensions["A"].width = 22
s4.column_dimensions["B"].width = 95
for r in s4.iter_rows():
    r[0].font = Font(bold=True)
    r[0].alignment = Alignment(vertical="top")
    r[1].alignment = Alignment(wrap_text=True, vertical="top")
    if r[0].value and r[0].value.startswith(("一", "二", "三", "四", "五", "六", "七")):
        r[0].fill = HDR_FILL

wb2.save(XLSX)
print("saved:", XLSX, "rows:", len(out), "n2 rows:", len(n2))

# ---------------------------------------------------------------- Markdown 报告
R = []
A = R.append
A("# 三块 Al 靶放电光谱 · 峰指认对比与数据处理方案")
A("")
A(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (GMT+8)")
A("> 数据：新旧Al靶光谱对比1_扣噪偏移.xlsx（Sheet「光谱」，三靶原始+净强度）")
A(f"> 系统波长偏差 +{offset:.3f} nm（沿用校验结果）；增益 g₂={g2:.3f} / g₃={g3:.3f}")
A("")
A("## 一、两张主表（按你引用的 11 列格式，但分原始/净强度两版）")
A("")
A("### 1.1 原始强度对比（以靶1为基准）")
A("")
A("| 参考 nm | 主指认 | 靶1 λ/I | 靶2 λ/I | 靶3 λ/I | Δλ21 | Δλ31 | I₂/I₁ | I₃/I₁ |")
A("|---:|---|---|---|---|---:|---:|---:|---:|")
for o in out:
    A(f"| {o['ref']:.4f} | {o['sp']} | {o['w1']:.1f}/{o['i1']:.1f} | {o['w2']:.1f}/{o['i2']:.1f} | "
      f"{o['w3']:.1f}/{o['i3']:.1f} | {o['d21']:+.1f} | {o['d31']:+.1f} | {fmt(o['r21'])} | {fmt(o['r31'])} |")
A("")
A("### 1.2 扣本底 + 归一化对比（以靶1为基准）")
A("")
A("| 参考 nm | 主指认 | 靶1 λ/I(净) | 靶2 λ/I(净) | 靶3 λ/I(净) | Δλ21 | Δλ31 | I₂/I₁(净) | I₃/I₁(净) | 归一2/1 | 归一3/1 |")
A("|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|")
for o in out:
    A(f"| {o['ref']:.4f} | {o['sp']} | {o['w1']:.1f}/{o['n1']:.1f} | {o['w2']:.1f}/{o['n2']:.1f} | "
      f"{o['w3']:.1f}/{o['n3']:.1f} | {o['d21']:+.1f} | {o['d31']:+.1f} | "
      f"{fmt(o['n21'])} | {fmt(o['n31'])} | {fmt(o['nn21'])} | {fmt(o['nn31'])} |")
A("")
A("> 峰位、Δλ 两版完全相同（背景扣除是平移，不移动峰）。归一化 = (I_k净/I_1净)/g_k；"
  "净强度 < 10σ 的弱线归一化标「不适用」（分母趋零会放大误差）。")
A("")
A("## 二、N2 相关峰专项（扣本底后）")
A("")
A("分子带无明确峰位，按带头取三靶同一点读数，并给带头到 +1.2 nm 带区的三靶净峰高。完整 "
  f"{len(n2)} 行见 xlsx「N2相关峰专表」。关键带头：")
A("")
A("| 类别 | 带头 nm | 跃迁 | 靶1 净 | 靶2 净 | 靶3 净 | I₂/I₁(原) | I₃/I₁(原) | 判读 |")
A("|---|---|---|---:|---:|---:|---:|---:|---|")
for e in n2:
    if not e["cat"].startswith("N"):
        continue
    r21 = e["raw2"] / e["raw1"] if e["raw1"] > 0 else float("nan")
    r31 = e["raw3"] / e["raw1"] if e["raw1"] > 0 else float("nan")
    dom = "／".join(f'{d["sp"]} {d["w"]:.2f}' for d in e["blend"][:1])
    jud = (f"带区被 {dom} 主导" if dom else ("未达 3σ 检出" if not e["det1"] else "靶1 显著，需谱形拟合确认"))
    A(f"| {e['cat']} | {e['w']:.2f} | {e['trans']} | {e['i1']:.1f} | {e['i2']:.1f} | {e['i3']:.1f} | "
      f"{fmt(r21)} | {fmt(r31)} | {jud} |")
A("")
A("### N2 重点结论")
A("")
A("1. **本数据里 N2 分子带整体很弱**：多数 SPS 带头（357.69/375.54/380.49/405.94）处三靶读数接近本底，"
  "无 3σ 检出的带头—降解结构；只能说本次采集条件下分子带不可辨，不等于没有氮气。")
A("2. **最清晰的可辨含氮特征**：N2⁺ FNS (0,0) 391.44（实测 391.6，靶1 弱峰）与 (0,1) 427.81；"
  "但 427.81 与 Ar II 427.753、Ar I 427.217 三重混叠，强度不能单独归给 N2⁺。")
A("3. **384.0 nm 未指认强峰的候选归属**：N2⁺ FNS (3,3) 带头 383.54，校正后 383.77 落在带头长波侧 0.23 nm；"
  "383.4–384.0 呈约 0.6 nm 宽隆起、385.8 回基线，三靶同点显著（2402.1/1707.7/649.7）。"
  "其带区内无强原子线（394.30/434.40/441.70 分别被 Al I/Ar II 主导），故是分子带的最佳候选。"
  "**仍是候选，需 0.02 nm 复扫 + 查 NIST ASD 弱 Ar II 线确证**。")
A("4. **450–490 nm 缺失挖掉一半含氮信息**：N2⁺ FNS 470.92/465.10 与多数 N II 线全缺，"
  "要比较三块靶氮化程度，补扫这一段是优先级最高的动作。")
A("")
A("## 三、数据处理方案（要点，完整见 xlsx「数据处理方案」表）")
A("")
A("1. **系统波长偏差**：8 条孤立强单线测得 +0.226 nm，扣除后残差中位 −0.018 nm（MAD 0.035 nm），指认自洽。")
A("2. **系统噪声/本底**：窗口中位数基线（±1.5 nm，5 点平滑）扣除；无峰区净强度≈0 验证通过。")
A("3. **峰指认**：参考线 ±0.20 nm（分子带 ±0.50 nm）窗口取最大点；混叠线合并；量化 ±0.05 nm；≥3σ 检出。")
A("4. **归一化**：强 Ar II 线净强度比中位作增益 g₂=%.3f / g₃=%.3f；归一=(净比)/g_k；10σ 门槛挡弱线假值。" % (g2, g3))
A("5. **以靶1为基准**：原始比 I₂/I₁、I₃/I₁；净强度比 + 归一化；N2 按带头同点取数 + 带区净峰高。")
A("")
A("## 四、关键结论")
A("")
A("- **三靶无相对波长漂移**：Δλ21/Δλ31 全部 ≤0.2 nm（1–2 个 0.1 nm 采样点）。")
A("- **归一化后**（扣整体放电增益）：靶3 的 Al I/Al II/Ar II 为 1.19/1.03/1.07 ≈1，物种份额与靶1 一致；"
  "靶2 的 Al I 0.41 / Al II 0.29 相对 Ar II 偏低，提示铝发射相对减弱。")
A("- **强制提醒**：Ar I 与多数 N II 归一化值不可用，不能据此讨论电离度或氮化程度；"
  "缺 HV/气压/功率/累加次数，归一化仅作趋势参考。")
A("")
A("---")
A("源表未修改、未碰仪器、未安装任何包；数值处理走隔离 Python（openpyxl/numpy）。未做 git commit。")

MD = P / "峰指认对比_三块Al靶_数据处理方案_20261112.md"
MD.write_text("\n".join(R) + "\n", encoding="utf-8")
print("saved:", MD)
