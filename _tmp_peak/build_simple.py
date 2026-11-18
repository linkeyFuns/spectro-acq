# -*- coding: utf-8 -*-
"""精简交付：明显峰指认 + 相对 3_1 的比值（两种排序：按波长 / 按物种）。
数据源 six_result.json（基线/缩放/归一化已在 reprocess_v5 + build_six 中定死，本脚本不重算）。
口径：已缩放 = (原始 − 基线) × 因子；n = 缩放后 Hk / 缩放后 H_3_1 = 原始峰高比 × 因子。
"""
import json
import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

D = json.load(open("six_result.json", encoding="utf-8"))
ROWS = D["rows"]

# ---- 明显峰：3_1 净峰高 >= 1000（≈32σ），且五组内每组的峰都真实存在（净峰高 >=150）
STRONG = [r for r in ROWS
          if r["net"]["3_1"] >= 1000
          and min(r["net"][k] for k in ["1", "2", "3_1", "3_2", "3_3"]) >= 150]
seen, KEEP = {}, []
for r in sorted(STRONG, key=lambda z: -z["net"]["3_1"]):
    key = (r["ref"], r["sp"])
    if key in seen:
        continue
    seen[key] = 1
    KEEP.append(r)
BYWL = sorted(KEEP, key=lambda z: z["ref"])
print("明显峰 %d 行" % len(KEEP))

SPORDER = ["Al I", "Al II", "Ar I", "Ar II", "N2+ FNS (3,3)"]
FAC = {"1": 1.956253, "2": 0.974434, "3_1": 1.0, "3_2": 1.175476, "3_3": 0.844156, "3_0": 19.215825}
FKEYS = ["1", "2", "3_2", "3_3", "3_0"]

HDR = Font(bold=True, size=10)
TIT = Font(bold=True, size=12)
CEN = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFTC = Alignment(horizontal="left", vertical="center", wrap_text=True)
HFILL = PatternFill("solid", fgColor="DDEBF7")
BAND = PatternFill("solid", fgColor="F2F2F2")
SPFILL = PatternFill("solid", fgColor="E7E6F5")
OKF = PatternFill("solid", fgColor="E2EFDA")
WARNF = PatternFill("solid", fgColor="FFF2CC")
GREYF = PatternFill("solid", fgColor="F2F2F2")
THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

H = (["NIST 波长\n(nm)", "归属", "3_1 净峰高", "组1", "组2", "3_1", "3_2", "3_3", "3_0\n(参考)",
      "判读", "备注"])
WIDTHS = [11, 20, 12, 7, 7, 7, 7, 7, 7, 16, 42]


def head(ws, title):
    ws["A1"] = title
    ws["A1"].font = TIT
    ws.merge_cells("A1:K1")
    ws["A2"] = ("口径：已缩放数据 = (原始计数 − 基线) × 因子（是乘，不是除）；表中各列 = 该组已缩放净峰高 / 3_1 已缩放净峰高，"
                "等价于 n = (原始峰高比) × 因子。3_1 恒为 1.000。因子 >1 表示该组整体偏弱、需放大。波长已扣系统偏差 +0.2079 nm。")
    ws["A2"].font = Font(size=9, color="595959")
    ws.merge_cells("A2:K2")
    ws["A2"].alignment = LEFTC
    ws.row_dimensions[2].height = 34
    ws.append([])
    ws.append(H)
    hr = ws.max_row
    for c in range(1, len(H) + 1):
        cell = ws.cell(hr, c)
        cell.font = HDR
        cell.fill = HFILL
        cell.alignment = CEN
        cell.border = BOX
    ws.row_dimensions[hr].height = 32
    for i, w in enumerate(WIDTHS, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A%d" % (hr + 1)
    return hr


def note_of(r):
    note = []
    if r["other"]:
        note.append(r["other"])
    if r["verdict"].startswith("不适用"):
        note.append("某组偏弱(<10σ)，比值仅供参考")
    if r["sp"].startswith("N2"):
        note.append("分子带，比值不作定量")
    return "；".join(note) or "单线"


def datarow(ws, r):
    n = r["n"]
    ws.append([round(r["ref"], 4), r["sp"], round(r["net"]["3_1"], 0)]
              + [round(n["1"], 2), round(n["2"], 2), 1.00, round(n["3_2"], 2),
                 round(n["3_3"], 2), round(n["3_0"], 2)]
              + [r["verdict"].split("；")[0].replace("·组2可靠性低", ""), note_of(r)])
    row = ws.max_row
    v = r["verdict"]
    ws.cell(row, 10).fill = OKF if v == "一致" else (WARNF if v.startswith("偏离") else GREYF)
    for c in range(1, len(H) + 1):
        cell = ws.cell(row, c)
        cell.border = BOX
        cell.alignment = LEFTC if c == 11 else CEN
        if 4 <= c <= 9:
            cell.number_format = "0.00"
    ws.cell(row, 3).number_format = "#,##0"
    return row


def medrow(ws, label, rs, tag):
    med = [float(np.median([x["n"][k] for x in rs])) for k in FKEYS]
    ws.append([label, tag, round(float(np.median([x["net"]["3_1"] for x in rs])), 0)]
              + [round(med[0], 2), round(med[1], 2), 1.00, round(med[2], 2),
                 round(med[3], 2), round(med[4], 2), "", "中位（该物种上述各行）"])
    row = ws.max_row
    for c in range(1, len(H) + 1):
        cell = ws.cell(row, c)
        cell.border = BOX
        cell.alignment = LEFTC if c == 11 else CEN
        cell.fill = SPFILL
        if 4 <= c <= 9:
            cell.number_format = "0.00"
        if c <= 2:
            cell.font = HDR
    ws.cell(row, 3).number_format = "#,##0"


def tail(ws):
    ws.append([])
    ws.append(["缩放因子（乘）", "已缩放 = (原始−基线) × 因子", "乘子"]
              + [FAC[k] for k in ["1", "2", "3_1", "3_2", "3_3", "3_0"]] + ["", ""])
    fr = ws.max_row
    for i in range(6):
        ws.cell(fr, 4 + i).number_format = "0.000"
    for c in range(1, len(H) + 1):
        ws.cell(fr, c).border = BOX
        ws.cell(fr, c).alignment = CEN
    ws.cell(fr, 1).font = HDR
    ws.append(["示例校验（442.60 nm，组1）：原始峰高比 0.50 × 因子 1.956 = 0.98 ≈ 表中 0.97"])
    rr = ws.max_row
    ws.cell(rr, 1).font = Font(size=9, color="595959")
    ws.merge_cells(start_row=rr, start_column=1, end_row=rr, end_column=11)
    ws.append(["注：3_0 的缩放因子为 19.2，噪声被同比放大（σ≈595），其比值只作量级参考；"
               "其余五组 σ 在 31–78 之间。"])
    ws.cell(ws.max_row, 1).font = Font(size=9, color="595959")
    ws.merge_cells(start_row=ws.max_row, start_column=1, end_row=ws.max_row, end_column=11)


wb = Workbook()

# ---------------- sheet 1：按波长
ws1 = wb.active
ws1.title = "按波长"
head(ws1, "明显峰指认与相对强度（以 3_1 为基准，按波长排序）")
for r in BYWL:
    datarow(ws1, r)
tail(ws1)

# ---------------- sheet 2：按物种
ws2 = wb.create_sheet("按物种")
head(ws2, "明显峰指认与相对强度（以 3_1 为基准，按物种排序）")
for sp in SPORDER:
    rs = sorted([r for r in KEEP if r["sp"] == sp], key=lambda z: z["ref"])
    if not rs:
        continue
    ws2.append([sp, "n=%d" % len(rs), "", "", "", "", "", "", "", "", ""])
    gr = ws2.max_row
    ws2.cell(gr, 1).font = Font(bold=True, size=10)
    ws2.merge_cells(start_row=gr, start_column=1, end_row=gr, end_column=11)
    for c in range(1, len(H) + 1):
        ws2.cell(gr, c).fill = BAND
    for r in rs:
        datarow(ws2, r)
    if len(rs) > 1:
        medrow(ws2, sp + " 中位", rs, "n=%d" % len(rs))
tail(ws2)

out = "../峰指认_明显峰_相对3_1_20261112.xlsx"
import os
try:
    wb.save(out)
    print("saved", out, "| sheets:", wb.sheetnames)
except PermissionError:
    alt = "../峰指认_明显峰_相对3_1_20261112_v2.xlsx"
    wb.save(alt)
    try:
        os.replace(alt, out)
        print("saved(替换)", out, "| sheets:", wb.sheetnames)
    except PermissionError:
        print("!! 原文件被占用（Excel/预览打开中），已写到", alt)
        out = alt

# 控制台预览
for sp in SPORDER:
    rs = sorted([r for r in KEEP if r["sp"] == sp], key=lambda z: z["ref"])
    print("\n[%s] n=%d" % (sp, len(rs)))
    for r in rs:
        print("  %.2f  H3_1=%7d  1:%.2f 2:%.2f 3_2:%.2f 3_3:%.2f 3_0:%.2f"
              % (r["ref"], r["net"]["3_1"], r["n"]["1"], r["n"]["2"],
                 r["n"]["3_2"], r["n"]["3_3"], r["n"]["3_0"]))
