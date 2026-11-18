# -*- coding: utf-8 -*-
"""写参数栏、定标峰表与口径说明到新 sheet 右侧。"""
import csv
import io
import subprocess
from pathlib import Path

EDS = Path(r"C:/Users/15418/AppData/Local/Programs/WorkBuddyAI/resources/app.asar.unpacked/resources/plugins/workbuddy-builtin/skills/workbuddy-local-office-edit/edsdk.py")
PY = r"C:/Users/15418/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
FILE_ID = "C:/Users/15418/OneDrive/Desktop/波长测定数据汇总.xlsx"
SHEET_ID = "a8LtAH"


def call(tool, **kw):
    args = [PY, str(EDS), "call", tool]
    for k, v in kw.items():
        args.append(f"{k}={v}")
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return ((r.stdout or "") + (r.stderr or "")).strip()


def to_csv(rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for r in rows:
        w.writerow(r)
    return buf.getvalue().rstrip("\n")


# 数据与参数
PARAMS = [
    ("1", 399.4, 30.99, 1.95625309),
    ("2", 479.9, 79.61, 0.97443384),
    ("3_1", 423.2, 30.99, 1.00000000),
    ("3_2", 438.2, 35.43, 1.17547589),
    ("3_3", 456.0, 39.73, 0.84415568),
    ("3_0", 384.5, 30.99, 19.21582475),
]

# ---- 块1：I1 起 5 列
blk1 = [["口径与参数（修正版）", "", "", "", ""],
        ["组别", "基线值（整体偏移）", "噪声 σ（白噪声分量）", "缩放因子", "处理后噪声 σ"]]
for name, base, sig, fac in PARAMS:
    blk1.append([name, base, sig, fac, round(sig * fac, 2)])
res = call("sheet_set_range_value_by_csv", file_id=FILE_ID, sheet_id=SHEET_ID,
           start_row=0, start_col=8, csv_data=to_csv(blk1))
print("参数块:", res[:100])

# ---- 块2：I10 起 10 列（定标峰）
PEAKS = [
    (434.8064, "Ar II", 250, 8006, 0.523, 0.771, 1.000, 0.894, 1.320, 0.060),
    (437.9667, "Ar II", 50, 1654, 0.548, 1.395, 1.000, 0.845, 1.193, 0.070),
    (442.6001, "Ar II", 130, 5676, 0.499, 1.085, 1.000, 0.856, 1.176, 0.044),
    (443.0189, "Ar II", 50, 5795, 0.494, 0.967, 1.000, 0.840, 1.164, 0.043),
]
blk2 = [["【定标峰：Ar II 工作气体孤立强线，不随靶材/氮化变化】", "", "", "", "", "", "", "", "", ""],
        ["NIST nm", "归属", "NIST 相对强度", "3_1 净峰高", "1 比值", "2 比值", "3_1 比值", "3_2 比值", "3_3 比值", "3_0 比值"]]
for p in PEAKS:
    blk2.append(list(p))
blk2.append(["缩放因子 = 1 / 该组 4 条线比值的中位数", "", "", "", "", "", "", "", "", ""])
res = call("sheet_set_range_value_by_csv", file_id=FILE_ID, sheet_id=SHEET_ID,
           start_row=9, start_col=8, csv_data=to_csv(blk2))
print("定标峰块:", res[:100])

# ---- 块3：I18 起 1 列（说明）
NOTES = [
    "【口径说明】",
    "1. 基线 = 零均值随机噪声被平均掉后剩余的整体偏移（连续本底），不是最小值。",
    "   做法：51 点窗 25 分位下包络（对正峰免疫，不会被强峰密集区抬高）→ 残差负半轴中位数换算出 σ",
    "   → 基线 = 中位(下包络) + 0.6745σ（25 分位比中位数低 0.6745σ，故加回）。",
    "   σ 为白噪声分量；无峰区（350–364 / 378–381 nm）直接标准差为 34–47（组 1、2 更高），",
    "   两者差异说明该段仍有弱结构，故 σ 仅用于基线定位，不作为总噪声报告。",
    "2. 缩放基准 = Ar II 434.8064 / 437.9667 / 442.6001 / 443.0189 四条孤立强线。",
    "   Ar 是工作气体，浓度与靶材氮化无关，是「只随整体亮度变化」的最佳代理。",
    "   选线兼顾强度（3_1 净峰高 1654~8006，弱线易被噪声和峰位错格带偏）",
    "   与跨组稳定性（1/3_1/3_2/3_3 四条线比值 IQR 仅 0.02~0.05）。",
    "3. 缩放因子 = 1 / 该组四条线「净峰高 ÷ 3_1 净峰高」的中位数；3_1 定义为 1。",
    "4. 波长系统偏差 +0.2079 nm（6 组统一），认线前已扣除。",
    "5. 负值全部保留（随机噪声零均值，减基线后必然有负值，不截断）。",
    "【必须注意 — 影响结论有效性】",
    "· 组 3_0 的缩放不满足前提。它的 Al I 396.3 峰只有其他组的 1/8（21747 vs 137k~199k），",
    "  但无峰区噪声与其他组相同（σ 34 vs 34~46），连续本底也未同比下降（376 vs 374~511）。",
    "  若为收光衰减（ND/缝宽），散粒噪声应随 √信号 一起下降 2~3 倍，实际没有。",
    "  因此 3_0 弱的是「放电发射本身」，不是收光效率。用它反推的因子 19.2 在物理上",
    "  等于「把弱放电放大到与其他组同等发射」，不是消除收光偏移。",
    "  → 3_0 已按要求输出，但**不建议与其余 5 组同图定量比较**；其处理后噪声 σ 达 595，",
    "    是其他组的 10~20 倍，图上表现为粗噪声带。",
    "· 组 2 存在额外宽缓连续本底（370–390 nm 低分位 458，其余组 361–387），无峰区 σ 198，",
    "  四条定标线比值 IQR 约 0.24（其他组 0.02~0.05），其因子不确定性明显大于其他组。",
    "· 缩放只消除整体亮度差，不改变谱形与相对谱线比例；要比较物种比例需另做内标归一化。",
    "【逐点读数注意 —— 0.1 nm 网格错格】",
    "· 最强峰 Al I 落在 396.3–396.4 nm，各组峰顶分居这两格（3_1 在 396.4，组 2 在 396.3）。",
    "  直接拿同一格比强峰高会得到完全不同的数（如 396.4：组 1 = 278521、组 2 = 55458），",
    "  这不是强度差，是峰顶被切在相邻网格点。比峰高务必在 ±0.35 nm 窗内取各自峰顶，",
    "  或用积分面积；缩放因子本身正是在宽窗取峰顶算的，未受此影响。",
]
blk3 = [[n] for n in NOTES]
res = call("sheet_set_range_value_by_csv", file_id=FILE_ID, sheet_id=SHEET_ID,
           start_row=17, start_col=8, csv_data=to_csv(blk3))
print("说明块:", res[:100])
