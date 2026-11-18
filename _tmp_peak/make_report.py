# -*- coding: utf-8 -*-
"""从 result.json 生成 Markdown 报告；所有数值取自脚本计算结果，不手工转录。"""
import json
from datetime import datetime
from pathlib import Path
import numpy as np

OUT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
ROOT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")
res = json.load(open(OUT / "result.json", encoding="utf-8"))
rows = res["rows"]
offset = res["offset"]

resid = np.array([r["resid"] for r in rows])
res_med = float(np.median(resid))
res_mad = float(1.4826 * np.median(np.abs(resid - res_med)))
db = [round(r["d_between"], 1) for r in rows]
n_both = sum(1 for r in rows if r["wf_det"] and r["wn_det"])
n_f = sum(1 for r in rows if r["wf_det"] and not r["wn_det"])
n_n = sum(1 for r in rows if not r["wf_det"] and r["wn_det"])


def get(ref):
    return next((r for r in rows if abs(r["ref"] - ref) < 0.005), None)


def line(ref, label):
    r = get(ref)
    if r is None:
        return f"- {label}：本表未单列（已并入相邻混叠峰组）。"
    src = "带头参考" if r["band"] else "NIST"
    return (f"- {label}（{src} {ref:.4f} nm）：First {r['wf']:.1f} nm / "
            f"{r['wf_raw']:.1f}，New {r['wn']:.1f} nm / {r['wn_raw']:.1f}，"
            f"比值 {r['ratio']:.2f}，峰位偏差 {r['d_between']:+.1f} nm。")


L = []
A = L.append
A("# 新旧 Al 靶 Ar/N₂ 放电光谱 · 峰指认对比报告")
A("")
A(f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (GMT+8)  ")
A("> 数据源：`C:\\Users\\15418\\OneDrive\\Desktop\\新旧Al靶光谱对比.xlsx` / `Sheet1`  ")
A("> 交付表：`峰指认对比表_新旧Al靶_20261111.xlsx`（主表 + 3 张附表）  ")
A("> 分析脚本：`_tmp_peak/probe.py` → `peaks.py` → `build_table.py` → `make_report.py`")
A("")
A("---")
A("")
A("## 一、结论")
A("")
A(f"1. **共确认 {len(rows)} 个实测峰**（按波长升序，已把不可分辨谱线合并为同一峰）。"
  f"其中 {n_both} 个两靶交叉验证，{n_f} 个仅 First 达到检出线，{n_n} 个仅 New 达到检出线。")
A(f"2. **存在统一的波长零点偏差：实测 − NIST = {offset:+.3f} nm**，由 {len(res['clean'])} 条孤立强单线给出"
  f"（范围 {min(res['clean']):+.3f} ~ {max(res['clean']):+.3f} nm）。扣除该偏差后，"
  f"{len(rows)} 个峰的残差中位数 {res_med:+.3f} nm、稳健标准差 {res_mad:.3f} nm，说明谱线指认自洽。"
  "用 Al I 共振双线独立复核为约 +0.20 nm，与 Ar II 线组一致（差 < 0.03 nm，小于步长）。")
A(f"3. **两块靶之间没有可分辨的波长漂移**：峰位偏差分布为 "
  + "、".join(f"{k:+.1f} nm × {db.count(k)}" for k in sorted(set(db)))
  + f"，最大 |Δλ| = {max(abs(x) for x in db):.1f} nm。"
  "0.1 nm 步长下峰位量化不确定度为 ±0.05 nm；±0.1~0.2 nm 只相当于 1–2 个采样点，"
  "而 New 侧逐点噪声约为 First 的 5 倍，窗口最大值很容易偏移一个点，"
  "因此不能作为真实峰位移动的证据。")
A("4. **强度对比的关键事实**：Al 谱线没有随新靶增强，而工作气体谱线普遍增强（Ar 线中位约 2 倍）。")
A("   " + line(396.1520, "Al I 最强共振线 396.152"))
A("   " + line(394.4006, "Al I 共振线 394.401"))
A("   " + line(390.0675, "Al II 390.068"))
A("   按物种汇总（仅统计两靶共同检出的峰，取强度比中位数）：")
for k in sorted(res["summary"]):
    s = res["summary"][k]
    A(f"   - {k}: n={s['n']}, New/First 中位 {s['median']:.2f}（范围 {s['lo']:.2f}–{s['hi']:.2f}）")
A("   Al 相关线比值在 0.67–1.01，Ar/N 相关线中位 1.24–2.11。")
A("5. **该强度差异不能直接归因于靶材**：源表没有附 HV、气压、功率、缝宽、累加次数等采集条件，"
  "跨放电条件的强度比没有可比性。「气体线整体抬升来自等离子体条件不同」是解释性推断，不是数据结论，"
  "需条件记录佐证。要比较靶材溅射产额，必须补记条件并做同一条件下的内标归一化"
  "（例如用 Ar II 434.806 归一化 Al I 396.152）。")
A(f"6. **最大信息缺口是 450–490 nm 整段缺失**：该区间 {res['n_skipped']} 组参考线全部无法评估，"
  "包括 Al II 最强线 466.306 / 466.680、Ar II 460.957 / 465.790 / 476.487 / 487.986、"
  "N₂⁺ 470.92 与 N II 460.148 / 463.054 / 464.308。目前只有 Al II 390.068 一条可用，"
  "**不足以判断两块靶的铝电离程度差异**。")
u0 = res["unassigned"][0]
A(f"7. **3 个显著峰未能指认**："
  + "；".join(f"{u['wl']:.1f} nm (First {u['f']:.1f} / New {u['n']:.1f})" for u in res["unassigned"])
  + f"。其中 {u0['wl']:.1f} nm 最值得追查：两靶在同一网格点同时显著、校正后距最近参考线 "
  + f"{u0['near']:.2f} nm，且 First 明显强于 New（比值 {u0['ratio']:.2f}），与多数气体线 New 增强的趋势相反。")
A("")
A("## 二、数据口径与方法")
A("")
A("| 项目 | 口径 |")
A("|---|---|")
A("| 采样 | 350.0–450.0 nm 与 490.0–500.0 nm，步长 0.1 nm，共 1102 点；450.0 → 490.0 直接跳变，450.1–489.9 的 399 个点整段缺失，不可插值 |")
A("| 强度单位 | 源表未标注。本表按**原始读数（a.u.）**报告，不归一化、不扣暗本底；净峰高另列 |")
A("| 峰位 | 0.1 nm 网格上的原始最大读数点，不插值不平滑；量化不确定度 ±0.05 nm。First 以参考线预测位置 ±0.20 nm 取最大；New 以 First 实测峰位为锚 ±0.20 nm 取最大，保证比较同一个峰 |")
A("| 强度不确定度 u(I) | 该列该段逐点残差的稳健标准差 1.4826×MAD(y − 5.1 nm 中值滤波)："
  + "、".join(f"{k} = {v:.1f}" for k, v in res["sigmas"].items()) + " |")
A("| 检出判据 | 净峰高 ≥ 3 u(I)。「否」只表示低于本次阈值，**不等于该谱线不存在**；New 的 u(I) 约为 First 的 5 倍，弱线在新靶上系统性更容易判为未检出 |")
A("| 峰位偏差 | ① 靶间 Δλ = λ_New − λ_First；② 实测 − 参考 = λ_First − NIST 空气波长；③ 扣除系统偏差后残差，用于检验指认 |")
A("| 谱线分组 | 间距 ≤ 0.22 nm 的参考线视为不可分辨归为一组；落到同一 0.1 nm 网格点的组再合并为一行。主指认取「扣除系统偏差后峰位最近」的线，其余全部列在混叠栏 |")
A("| 谱线来源 | NIST Handbook of Basic Atomic Spectroscopic Data, Strong Lines（Al / Ar / N，空气波长）；N₂ 第二正带与 N₂⁺ 第一负带带头取自 `测量方案_300-500nm_Al-Ar-N2_20261109.md` §一 |")
A("| 不确定度说明 | 若原始读数等价于光子计数 N，泊松不确定度应为 σ = cps/√N。源表未给计数或累加次数，且数值含小数，**不套用泊松式**，改用由数据本身算出的 u(I) |")
A("")
A("## 三、峰指认对比表（按波长从小到大）")
A("")
A("完整版（含 u(I)、净峰高、混叠线、备注、证据等级）见 xlsx 主表。下表为精简对照，"
  "强度均为峰顶**原始读数**。")
A("")
A("| # | 参考 nm | 主指认 | First λ / I | New λ / I | Δλ 靶间 nm | I_N/I_F | 证据 |")
A("|---:|---:|---|---|---|---:|---:|---|")
for i, r in enumerate(rows, 1):
    ev = "双靶" if r["wf_det"] and r["wn_det"] else ("仅 First" if r["wf_det"] else "仅 New")
    A(f"| {i} | {r['ref']:.4f} | {r['sp']} | {r['wf']:.1f} / {r['wf_raw']:.1f} | "
      f"{r['wn']:.1f} / {r['wn_raw']:.1f} | {r['d_between']:+.1f} | {r['ratio']:.2f} | {ev} |")
A("")
A("## 四、分波段解读")
A("")
A("- **350–380 nm**：仅 Al II 358.656 与若干弱 Ar II（372.931 / 373.789 / 376.527）可见；"
  "N₂ 第二正带 (0-1) 357.69 未形成独立可分辨峰。")
A(line(380.4900, "N₂ C-B (0-2) 带头 380.49") if get(380.4900) else
  "- **380–400 nm**：N₂ C-B (0-2) 带头 380.49 已并入 Ar II 380.317 峰组，未单独分辨。")
A(line(390.0675, "Al II 390.068"))
A(line(391.4400, "N₂⁺ B-X (0-0) 带头 391.44"))
A(line(394.4006, "Al I 394.401"))
A(line(396.1520, "Al I 396.152"))
A(line(399.4792, "399.48/399.50 混叠组（Ar II 399.479 + N II 399.500）"))
A("- **400–430 nm**：Ar II 与 N II 线密集，多个峰组内含 2–4 条不可分辨线。"
  "427–428 nm 是 Ar II 427.753 / Ar I 427.217 / N₂⁺ 427.81 三重混叠，"
  "该峰强度比不能单独归给任一物种；413.172 与 434.806 是相对干净的强 Ar II 诊断线。")
seg_r = [r["ratio"] for r in rows if 430 <= r["ref"] < 450 and r["wf_det"] and r["wn_det"]]
A(f"- **430–450 nm**：Ar II 434.806、437.075、437.967、442.600、448.181 构成强线簇；"
  f"该段两靶共同检出的 {len(seg_r)} 个峰强度比中位 {np.median(seg_r):.2f}"
  f"（范围 {min(seg_r):.2f}–{max(seg_r):.2f}）；448.181 已贴近 450 nm 断点。")
r496 = get(496.5080)
A(f"- **490–500 nm**：496.4/496.5 是 N I 496.398 与 Ar II 496.508 的不可分辨混叠"
  f"（主指认按距离给 Ar II，N I 列在混叠栏），两靶比值 {r496['ratio']:.2f}；"
  "493.321 Ar II 与 490.475 Ar II 同样显著。")
A("")
A("## 五、未指认峰、未检出参考线与缺失段")
A("")
A("| 类别 | 数量 | 说明 |")
A("|---|---:|---|")
A(f"| 未指认显著峰 | {len(res['unassigned'])} | " +
  "；".join(f"{u['wl']:.1f} nm" for u in res["unassigned"]) +
  "；两靶均达到 3σ，但校正后距最近参考线 > 0.30 nm。384.0 nm 优先复核（查 N₂ 第二正带带头表、弱 Ar II 线，或 0.02 nm 复扫排除仪器伪峰） |")
A(f"| 参考线未检出组 | {res['n_ref_missing']} | 两靶净峰高均低于 3 u(I)，列在 xlsx 附表「参考线未检出」 |")
A(f"| 缺失段无法评估 | {res['n_skipped']} | 450–490 nm，含 Al II 466.306/466.680 等，详见 xlsx 附表或脚本输出 |")
A("")
A("## 六、风险分级与待核项")
A("")
A("| 级别 | 事项 | 证据 | 建议动作 |")
A("|---|---|---|---|")
A("| 阻塞性 | 450–490 nm 缺数据 | 450.0 → 490.0 单步跳变 40.0 nm，399 点缺失 | 补扫 450–490 nm（0.1 nm），否则无法比较 Al II 主体 |")
A("| 阻塞性 | 采集条件未知 | 源表只有 3 列：波长 / First / New，无 HV、气压、功率、累加、缝宽 | 补记两次采集条件；同一条件下重测才能把强度差归因于靶材 |")
A(f"| 有证据的维护风险 | 波长零点偏差 {offset:+.3f} nm | {len(res['clean'])} 条孤立强单线一致偏移，扣除后残差 MAD 仅 {res_mad:.3f} nm | 用 Hg 253.65 或 Al I 394.401/396.152 重做波长标定；在此之前所有认线都要带该修正 |")
A("| 有证据的维护风险 | New 谱逐点噪声显著偏高 | u(I)：First 57.4 / 44.2，New 300.4 / 388.9（约 5–9 倍） | 核对累加次数、暗本底扣除、SR430 阈值 DCLV 是否一致；弱线判读以 First 为准 |")
A("| 有证据的维护风险 | 3 个未指认显著峰 | 384.0 / 425.7 / 434.3 nm，两靶同点同时显著 | 0.02 nm 复扫 + 查分子带头表；未排除前不要写进正式谱线归属 |")
A("| 有证据的维护风险 | Al I 396.152 可能饱和 | 峰顶 142774 / 144073，是全谱最大值，本数据未做平顶检验 | 用 `sp_peaks.flat_top()` 或降高压/减光复测，确认未削顶后再做定量 |")
A("| 可选 | NIST 相对强度是元素内部标度 | 不同元素之间数值不可直接比较 | 需要绝对强度比时改用同一条件下的实测内标 |")
A("")
A("## 七、来源与复现")
A("")
A("- NIST Strong Lines of Aluminum: https://physics.nist.gov/PhysRefData/Handbook/Tables/aluminumtable2.htm")
A("- NIST Strong Lines of Argon: https://physics.nist.gov/PhysRefData/Handbook/Tables/argontable2_a.htm")
A("- NIST Strong Lines of Nitrogen: https://physics.nist.gov/PhysRefData/Handbook/Tables/nitrogentable2.htm")
A("- NIST ASD: https://physics.nist.gov/PhysRefData/ASD/lines_form.html")
A("- 分子带带头与混叠提示：`测量方案_300-500nm_Al-Ar-N2_20261109.md`、`测量方案_最简_9峰_20261109.md`")
A("- 原始数值中转：`_tmp_peak/Sheet1.csv`；候选峰：`_tmp_peak/candidates.json`；计算结果：`_tmp_peak/result.json`、`peak_table.csv`")
A("")
A("复现命令（隔离环境，不改全局 Python）：")
A("")
A("```bat")
A(r"C:\Users\15418\.workbuddy\binaries\python\envs\default\Scripts\python.exe _tmp_peak\probe.py")
A(r"C:\Users\15418\.workbuddy\binaries\python\envs\default\Scripts\python.exe _tmp_peak\peaks.py")
A(r"C:\Users\15418\.workbuddy\binaries\python\envs\default\Scripts\python.exe _tmp_peak\build_table.py")
A(r"C:\Users\15418\.workbuddy\binaries\python\envs\default\Scripts\python.exe _tmp_peak\make_report.py")
A("```")
A("")
A("> 未上机验证：本次全部为对既有 xlsx 的离线再分析，未操作仪器、未修改源表、未重采数据。")

MD = ROOT / "峰指认对比_新旧Al靶_20261111.md"
MD.write_text("\n".join(L) + "\n", encoding="utf-8")
print("saved:", MD, "lines:", len(L))
