# -*- coding: utf-8 -*-
"""生成「明显的峰指认结论表」(三块 Al 靶, 以靶1为基准)。
数据 = result3.json (来自磁盘源文件 新旧Al靶光谱对比1.xlsx, 自洽)。
只输出"明显/高置信"的峰: 多靶复现 + 强参考线 + 指认无歧义。
"""
import json
from pathlib import Path

T = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
j = json.load(open(T / "result3.json", encoding="utf-8"))
rows = j["rows"]
OFF = j["offset"]

def is_n2(sp):
    return ("N2" in sp) or ("N II" in sp) or ("N I" in sp)

def confidence(r):
    ndet = sum(1 for k in (1, 2, 3) if r[f"det{k}"])
    if is_n2(r["sp"]):
        return "N2候选"
    if r["relI"] >= 50 and ndet >= 2:
        return "高"
    if ndet >= 2:
        return "中"
    if ndet == 1:
        return "弱(单靶)"
    return "未检出"

# 明显峰: 非 N2, 置信 高 或 中
obvious = [r for r in rows if not is_n2(r["sp"]) and confidence(r) in ("高", "中")]
obvious.sort(key=lambda r: r["ref"])

# N2 相关峰重点行
n2 = [r for r in rows if is_n2(r["sp"])]
n2.sort(key=lambda r: r["ref"])

def fmt(x):
    if x is None:
        return "—"
    if isinstance(x, float):
        return f"{x:.1f}"
    return str(x)

# ---------------- 输出 markdown ----------------
L = []
A = L.append
A("# 明显的峰指认结论表 · 三块 Al 靶 (以靶1为基准)\n")
A(f"> 数据来源: 磁盘源文件 `新旧Al靶光谱对比1.xlsx` (350–450 + 490–500 nm, 450–490 缺测)。")
A(f"> 系统波长偏差已扣除: 实测 − NIST = **+{OFF:.3f} nm** (8 条孤立强单线, +0.12~+0.26)。")
A("> 强度为**扣本底后净强度**(窗口中位数基线)。置信度: 高=强参考线+≥2靶复现; 中=≥2靶复现。\n")

A("## 一、原子/离子明确峰 (共 %d 条)\n" % len(obvious))
A("| # | 实测λ(靶1) nm | 参考λ nm | 主指认 | 离子态 | 靶1 净强 | 靶2 净强 | 靶3 净强 | Δλ21 nm | Δλ31 nm | 置信 |")
A("|---|---:|---:|---|---|---:|---:|---:|---:|---:|:--|")
for i, r in enumerate(obvious, 1):
    sp = r["sp"]
    ion = "Al I" if "Al I" in sp else ("Al II" if "Al II" in sp else ("Ar I" if "Ar I" in sp else ("Ar II" if "Ar II" in sp else "—")))
    A(f"| {i} | {r['w1']:.1f} | {r['ref']:.4f} | {sp} | {ion} | "
      f"{fmt(r['net1'])} | {fmt(r['net2'])} | {fmt(r['net3'])} | "
      f"{r['d21']:+.1f} | {r['d31']:+.1f} | {confidence(r)} |")

A("\n## 二、N₂ 相关峰 (重点)\n")
A("本数据中 N₂ 分子带整体很弱, 以下为含氮候选/弱线, 置信均低于原子强线:\n")
A("| 实测λ(靶1) nm | 参考λ nm | 主指认 | 靶1 净强 | 靶2 净强 | 靶3 净强 | 说明 |")
A("|---|---:|---|---:|---:|---:|---|")
for r in n2:
    note = r.get("note") or r.get("n2") or ""
    A(f"| {r['w1']:.1f} | {r['ref']:.4f} | {r['sp']} | {fmt(r['net1'])} | {fmt(r['net2'])} | {fmt(r['net3'])} | {note[:46]} |")

A("\n## 三、关键结论\n")
A("1. **峰位自洽**: 三靶 Δλ(靶2−靶1) 与 Δλ(靶3−靶1) 全部 ≤0.2 nm (1–2 个 0.1nm 采样点), 不支持三靶存在相对波长漂移。")
A("2. **Al 谱线 (靶1/靶2 为主) 最强**: Al I 396.152 净强 142347.8 (靶1) / 143072.0 (靶2); Al II 390.068 净强 6291.2 / 3776.0。")
A("3. **Ar 谱线普遍强**: Ar II 434.806、442.600、448.181 等构成强线簇, 靶2 多为靶1 的 1.5–2.5 倍 (原始 I₂/I₁)。")
A("4. **N₂ 分子带弱**: N₂⁺ FNS (0,0) 391.44 三靶仅弱峰; 多数 SPS 带头 (357.69/375.54/380.49/405.94) 接近本底未达 3σ。")
A("5. **384.0 nm 强峰候选 N₂⁺ FNS (3,3) 383.54**: 校正后 383.77 nm, 383.4–384.0 呈 ~0.6 nm 宽隆起, 三靶同点显著, 且带区内无强原子线 — 但仍属候选, 需 0.02 nm 复扫确证。")
A("\n> ⚠ **数据一致性提示**: 你贴出的数据中靶3 与磁盘源文件差约 10 倍 (如 396.4 处贴图 182617 vs 源文件 16984)。")
A("> 本表靶3 采用**磁盘源文件自洽值**。若贴图靶3 才是新版, 请确认, 我再重算靶3 相关列。\n")

out = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\峰指认结论表_三块Al靶_20261112.md")
out.write_text("\n".join(L), encoding="utf-8")
print("obvious peaks:", len(obvious), "| N2 rows:", len(n2))
print("confidence dist:", {c: sum(1 for r in rows if confidence(r)==c) for c in ("高","中","弱(单靶)","N2候选","未检出")})
print("wrote:", out)
