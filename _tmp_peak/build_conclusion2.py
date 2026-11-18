# -*- coding: utf-8 -*-
"""峰指认结论表 v2: 重点突出 N2 相关峰 与 Al 离子(Al II) 峰。
数据: result3.json (原子/离子线) + n2_table.csv (N2 分子带专表)。
靶3 采用磁盘源文件自洽值 (贴图靶3 与源文件差~10x, 已标注待确认)。
"""
import json, csv
from pathlib import Path

T = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
j = json.load(open(T / "result3.json", encoding="utf-8"))
rows = j["rows"]
OFF = j["offset"]
n2csv = list(csv.DictReader(open(T / "n2_table.csv", encoding="utf-8-sig")))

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

obvious = [r for r in rows if not is_n2(r["sp"]) and confidence(r) in ("高", "中")]
obvious.sort(key=lambda r: r["ref"])
alii = [r for r in rows if "Al II" in r["sp"]]
alii.sort(key=lambda r: r["ref"])

def f(x):
    if x is None: return "—"
    if isinstance(x, float): return f"{x:.1f}"
    return str(x)

L = []
A = L.append
A("# 峰指认结论表 · 三块 Al 靶 (以靶1为基准) — 重点: Al离子 & N₂\n")
A(f"> 数据: 磁盘源文件 `新旧Al靶光谱对比1.xlsx` (350–450 + 490–500 nm, 450–490 缺测)。")
A(f"> 系统波长偏差已扣: 实测−NIST = **+{OFF:.3f} nm** (8 条孤立强单线 +0.12~+0.26)。")
A("> 强度为**扣本底后净强度**(窗口中位数基线)。置信: 高=强参考线+≥2靶复现; 中=≥2靶复现。\n")

# ---- 一、明显原子/离子峰 (总览) ----
A("## 一、明显峰指认总览 (原子/离子, 共 %d 条)\n" % len(obvious))
A("| # | 实测λ nm | 参考λ nm | 主指认 | 离子态 | 靶1净 | 靶2净 | 靶3净 | Δλ21 | Δλ31 | 置信 |")
A("|---|---:|---:|---|---|---:|---:|---:|---:|---:|:--|")
for i, r in enumerate(obvious, 1):
    sp = r["sp"]
    ion = "Al I" if "Al I" in sp else ("Al II" if "Al II" in sp else ("Ar I" if "Ar I" in sp else ("Ar II" if "Ar II" in sp else "—")))
    A(f"| {i} | {r['w1']:.1f} | {r['ref']:.4f} | {sp} | {ion} | "
      f"{f(r['net1'])} | {f(r['net2'])} | {f(r['net3'])} | {r['d21']:+.1f} | {r['d31']:+.1f} | {confidence(r)} |")

# ---- 二、Al 离子 (Al II) 重点 ----
A("\n## 二、Al 离子 (Al II) 峰 — 重点\n")
A(f"**本数据仅检出 {len(alii)} 条 Al II 峰** (358.6557, 390.0675)。")
A("⚠ **关键限制**: 450–490 nm 缺测, 把最强的 Al II 线 **466.306 / 466.680** 砍掉了;")
A("因此**仅凭现有数据无法比较两块靶的铝电离程度**——Al II/Al I 比值需要 466 nm 那对线才有意义。\n")
A("| 参考λ nm | 主指认 | 实测λ(靶1) | 靶1净强 | 靶2净强 | 靶3净强 | Δλ21 | Δλ31 | 三靶检出 | 说明 |")
A("|---:|---|---:|---:|---:|---:|---:|---:|:--:|---|")
for r in alii:
    det = "/".join("✓" if r[f"det{k}"] else "✗" for k in (1,2,3))
    A(f"| {r['ref']:.4f} | {r['sp']} | {r['w1']:.1f} | {f(r['net1'])} | {f(r['net2'])} | {f(r['net3'])} | "
      f"{r['d21']:+.1f} | {r['d31']:+.1f} | {det} | {r['note'][:48]} |")
A("\n> 读法: Al II 390.068 是数据里最强的铝离子线, 三靶均✓; 358.656 仅靶1检出(靶2/3 弱)。")
A("> 若要评估\"新靶铝电离是否增强\", 必须补扫 450–490 nm 拿到 Al II 466.3/466.7 与 Al I 465.0 等配对线。\n")

# ---- 三、N2 相关峰 重点 ----
A("## 三、N₂ 相关峰 — 重点 (共 %d 条专表项)\n" % len(n2csv))
A("分子带无明确峰位, 故每条给: 带头±0.30nm 内三靶原始强度 + 带区净峰高(带头向长波降解区) + 混叠原子线。\n")
A("### 3.1 N₂⁺ 第一负带 (FNS, B²Σ⁺ᵤ → X²Σ⁺_g)\n")
A("| 带头 nm | 跃迁 | 靶1原 | 靶2原 | 靶3原 | 带区净峰高 靶1/2/3 | I2/I1 | I3/I1 | 混叠原子线 | 说明 |")
A("|---:|---|---:|---:|---:|---|:--:|---:|---:|---|---|")
for r in n2csv:
    if r["类别"] != "N2+ FNS":
        continue
    def g(k):
        v=r.get(k)
        if v in (None,"无数据",""): return "—"
        try: return f"{float(v):.1f}"
        except: return v
    A(f"| {r['波长/带头 nm']} | {r['跃迁']} | {g('靶1 原始强度')} | {g('靶2 原始强度')} | {g('靶3 原始强度')} | "
      f"{g('带区净峰高 靶1')}/{g('带区净峰高 靶2')}/{g('带区净峰高 靶3')} | {g('I2/I1')} | {g('I3/I1')} | "
      f"{r['带区内强原子线 / 邻近原子线'][:30]} | {r['说明'][:30]} |")

A("\n### 3.2 N₂ 第二正带 (SPS, C³Πᵤ → B³Π_g)\n")
A("| 带头 nm | 跃迁 | 靶1原 | 靶2原 | 靶3原 | 带区净峰高 靶1/2/3 | I2/I1 | I3/I1 | 混叠原子线 | 说明 |")
A("|---:|---|---:|---:|---:|---|:--:|---:|---:|---|---|")
for r in n2csv:
    if r["类别"] != "N2 SPS":
        continue
    def g(k):
        v=r.get(k)
        if v in (None,"无数据",""): return "—"
        try: return f"{float(v):.1f}"
        except: return v
    A(f"| {r['波长/带头 nm']} | {r['跃迁']} | {g('靶1 原始强度')} | {g('靶2 原始强度')} | {g('靶3 原始强度')} | "
      f"{g('带区净峰高 靶1')}/{g('带区净峰高 靶2')}/{g('带区净峰高 靶3')} | {g('I2/I1')} | {g('I3/I1')} | "
      f"{r['带区内强原子线 / 邻近原子线'][:30]} | {r['说明'][:30]} |")

A("\n### 3.3 含氮原子线 (N I / N II)\n")
A("| 参考λ nm | 主指认 | 实测λ | 靶1净 | 靶2净 | 靶3净 | Δλ21 | Δλ31 | 说明 |")
A("|---:|---|---:|---:|---:|---:|---:|---:|---|")
for r in n2csv:
    if r["类别"] not in ("N I","N II"):
        continue
    def g(k):
        v=r.get(k)
        if v in (None,"无数据",""): return "—"
        try: return f"{float(v):.1f}"
        except: return v
    # 这批在 n2csv 里可能没有 w1 列; 用 取值波长
    A(f"| {r['波长/带头 nm']} | {r['主指认'] if '主指认' in r else r['类别']} | {g('取值波长 nm')} | "
      f"{g('靶1 净强度') if '靶1 净强度' in r else g('带区净峰高 靶1')} | — | — | — | — | {r['说明'][:34]} |")

A("\n## 四、针对 N₂ 与 Al 离子的关键结论\n")
A("1. **N₂ 分子带整体极弱**: 多数 SPS 带头 (357.69/375.54/380.49/405.94) 三靶读数接近本底, 未达 3σ 检出 —— 不能据此判\"有/无氮气\", 只能说本次条件下分子带不可辨。")
A("2. **最清晰含氮特征 = N₂⁺ FNS (0,0) 391.44**: 靶1 带区净峰高 56.6, 三靶同点有弱峰; 但 (0,1) 427.81 与 **Ar II 427.753 + Ar I 427.217 三重混叠**, 强度不能单独归给 N₂⁺。")
A("3. **★ 384.0 nm 强峰 = N₂⁺ FNS (3,3) 383.54 候选**: 校正后 383.77 nm (带头长波侧 0.23 nm); 383.4–384.0 呈 ~0.6 nm 宽隆起、385.8 回基线, 三靶同点显著 (净 1993.8/1004.4/250.3), 且带区内无强原子线 —— 是分子带最佳候选, 仍属候选, 需 0.02 nm 复扫 + 查 NIST ASD 弱 Ar II 确证。")
A("4. **Al 离子仅 2 条可评**: Al II 358.656 (仅靶1✓) 与 390.068 (三靶✓)。450–490 nm 缺测使最强 Al II 466.3/466.7 缺失, **无法比较靶间铝电离程度**。")
A("5. **450–490 nm 缺失挖掉一半含氮信息**: N₂⁺ FNS (0,2) 470.92、(1,3) 465.10, 及 N II 460.148/460.716/462.139/463.054/464.308/480.329 全部无法评估 —— 补扫该段是优先级最高动作。\n")

A("> ⚠ **数据一致性提示**: 你贴出的数据中靶3 与磁盘源文件差约 10 倍 (396.4 处贴图 182617 vs 源文件 16984)。")
A("> 本表靶3 采用**磁盘源文件自洽值**。若贴图靶3 才是新版, 请确认, 我再重算靶3 相关列。\n")

out = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\峰指认结论表_三块Al靶_20261112.md")
out.write_text("\n".join(L), encoding="utf-8")
print("wrote:", out, "| obvious:", len(obvious), "| AlII:", len(alii), "| N2csv:", len(n2csv))
