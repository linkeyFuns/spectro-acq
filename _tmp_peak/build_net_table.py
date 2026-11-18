# -*- coding: utf-8 -*-
"""用「扣本底净强度」重建三靶峰指认对比表（与用户引用的 11 列格式一致）。
净强度取自 新旧Al靶光谱对比1_扣噪偏移.xlsx（窗口中位数基线，与上一交付一致）；
峰位 / Δλ / 参考线 / 主指认 / 归一化增益 沿用 result3.json（背景扣除不改变峰位）。
归一化增益 g_k 用强 Ar II 线在净强度上的比值中位重算，保证与净强度同源。
"""
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

P = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")
T = P / "_tmp_peak"
NETXLSX = r"C:\Users\15418\OneDrive\Desktop\新旧Al靶光谱对比1_扣噪偏移.xlsx"
J = json.load(open(T / "result3.json", encoding="utf-8"))
rows = J["rows"]
offset = J["offset"]

# ---------------------------------------------------------------- 读净强度
wb = openpyxl.load_workbook(NETXLSX, data_only=True)
ws = wb["光谱"]
data = [r for r in ws.iter_rows(values_only=True)]
hdr = list(data[0])
icol = {name: hdr.index(name) for name in
        ["波长", "靶1_扣偏移后", "靶2_扣偏移后", "靶3_扣偏移后"]}
wl = np.array([float(r[0]) for r in data[1:]])
NET = {k: np.array([float(r[icol[f"靶{k}_扣偏移后"]]) for r in data[1:]]) for k in (1, 2, 3)}


def net_at(w, k):
    """取波长 w 处净强度（w 为实测峰位，落在 0.1 nm 网格上）。"""
    j = int(np.argmin(np.abs(wl - w)))
    return float(NET[k][j])


def noise(k):
    """无峰平坦区净强度稳健标准差（1.4826×MAD）。"""
    flat = ((wl >= 360) & (wl <= 364)) | ((wl >= 405) & (wl <= 409)) | ((wl >= 492) & (wl <= 494))
    v = NET[k][flat]
    return float(1.4826 * np.median(np.abs(v - np.median(v))))


SIG = {k: noise(k) for k in (1, 2, 3)}
print("净强度噪声(1.48*MAD):", {k: round(v, 1) for k, v in SIG.items()})

# ---------------------------------------------------------------- 重组每行
out = []
for r in rows:
    n1, n2, n3 = net_at(r["w1"], 1), net_at(r["w2"], 2), net_at(r["w3"], 3)
    strong = all(n >= 10 * SIG[k] for k, n in ((1, n1), (2, n2), (3, n3)))
    i21 = (n2 / n1) if (n1 > 0 and n2 > 0) else float("nan")
    i31 = (n3 / n1) if (n1 > 0 and n3 > 0) else float("nan")
    out.append(dict(ref=r["ref"], sp=r["sp"], w1=r["w1"], w2=r["w2"], w3=r["w3"],
                     n1=n1, n2=n2, n3=n3, d21=r["d21"], d31=r["d31"],
                     i21=i21, i31=i31, strong=strong))

# ---------------------------------------------------------------- 增益（净强度比中位，强 Ar II 线）
# 增益估计用 3σ 检出集（与 build3 一致：relI>=50 的 Ar II 线、三靶均检出），
# 终表归一化赋值仍用 10σ 严格门槛避免弱线比值爆炸。
relI = {d["ref"]: d["relI"] for d in rows}
ar_strong = [o for o in out if o["sp"].startswith("Ar II") and relI[o["ref"]] >= 50
             and all(n >= 3 * SIG[k] for k, n in ((1, o["n1"]), (2, o["n2"]), (3, o["n3"])))]
g2 = float(np.nanmedian([o["i21"] for o in ar_strong]))
g3 = float(np.nanmedian([o["i31"] for o in ar_strong]))
print(f"强 Ar II 内标 n={len(ar_strong)}  增益 g2={g2:.3f}  g3={g3:.3f}")

for o in out:
    o["n21"] = (o["i21"] / g2) if (o["strong"] and np.isfinite(o["i21"])) else float("nan")
    o["n31"] = (o["i31"] / g3) if (o["strong"] and np.isfinite(o["i31"])) else float("nan")

out.sort(key=lambda z: z["ref"])

# ---------------------------------------------------------------- 输出
def f2(x):
    return "不适用" if (x is None or (isinstance(x, float) and not np.isfinite(x))) else f"{x:.2f}"


# Markdown
R = []
A = R.append
A(f"# 三块 Al 靶 · 峰指认对比表（扣本底净强度版，以靶1 为基准）")
A("")
A(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (GMT+8)")
A("> 强度与强度比均基于「扣掉噪声/本底偏移」后的净强度（来自 `新旧Al靶光谱对比1_扣噪偏移.xlsx`）。")
A(f"> 系统波长偏差 +{offset:.3f} nm（沿用上版，背景扣除不改变峰位）；归一化增益 g2={g2:.3f} / g3={g3:.3f}（净强度比中位，强 Ar II 线 n={len(ar_strong)}）。")
A("")
A("| 参考 nm | 主指认 | 靶1 λ/I(净) | 靶2 λ/I(净) | 靶3 λ/I(净) | Δλ21 | Δλ31 | I₂/I₁(净) | I₃/I₁(净) | 归一 2/1 | 归一 3/1 |")
A("|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|")
for o in out:
    A(f"| {o['ref']:.4f} | {o['sp']} | {o['w1']:.1f}/{o['n1']:.1f} | {o['w2']:.1f}/{o['n2']:.1f} | "
      f"{o['w3']:.1f}/{o['n3']:.1f} | {o['d21']:+.1f} | {o['d31']:+.1f} | "
      f"{f2(o['i21'])} | {f2(o['i31'])} | {f2(o['n21'])} | {f2(o['n31'])} |")
A("")
A("注：I₂/I₁(净) = 靶2 净强度 / 靶1 净强度；归一 = (净强度比) / g_k（强 Ar II 线近似内标，已扣整体放电增益）。"
  "净强度 < 10σ 的弱线归一化标「不适用」（分母趋零会放大数值）。")
A("")
A(f"净强度噪声(1.48×MAD 平坦区)：靶1={SIG[1]:.1f} / 靶2={SIG[2]:.1f} / 靶3={SIG[3]:.1f}。"
  "未上机验证，源表未改。")

MD = P / "峰指认对比_三块Al靶_扣噪偏移_20261112.md"
MD.write_text("\n".join(R) + "\n", encoding="utf-8")

# XLSX（11 列，与引用格式一致）
XLSX = P / "峰指认对比表_三块Al靶_扣噪偏移_20261112.xlsx"
wb2 = openpyxl.Workbook()
sh = wb2.active
sh.title = "净强度对比表"
H = ["参考 nm", "主指认", "靶1 峰位/净强度", "靶2 峰位/净强度", "靶3 峰位/净强度",
     "Δλ(2-1) nm", "Δλ(3-1) nm", "I₂/I₁(净)", "I₃/I₁(净)", "归一化 2/1", "归一化 3/1"]
sh.append(H)
for o in out:
    sh.append([o["ref"], o["sp"], f'{o["w1"]:.1f}/{o["n1"]:.1f}', f'{o["w2"]:.1f}/{o["n2"]:.1f}',
               f'{o["w3"]:.1f}/{o["n3"]:.1f}', o["d21"], o["d31"],
               o["i21"] if np.isfinite(o["i21"]) else "不适用",
               o["i31"] if np.isfinite(o["i31"]) else "不适用",
               o["n21"] if np.isfinite(o["n21"]) else "不适用",
               o["n31"] if np.isfinite(o["n31"]) else "不适用"])
for c in sh[1]:
    c.font = Font(bold=True)
    c.fill = PatternFill("solid", fgColor="DCE6F1")
    c.alignment = Alignment(horizontal="center", wrap_text=True)
for j, wd in enumerate([10, 14, 16, 16, 16, 12, 12, 11, 11, 11, 11], 1):
    sh.column_dimensions[get_column_letter(j)].width = wd
for row in sh.iter_rows(min_row=2):
    for c in row:
        if isinstance(c.value, float):
            c.number_format = "0.00"
        if isinstance(c.value, str) and c.value == "不适用":
            c.font = Font(color="993C1D")
wb2.save(XLSX)
print("saved:", MD)
print("saved:", XLSX, " rows:", len(out))
