# -*- coding: utf-8 -*-
"""对三块 Al 靶光谱做「噪声偏移检验 + 扣除」并写入新表。

方法（已在隔离环境验证）：
  偏移 = 局部基线 B(λ) = 以 λ 为中心 ±1.5 nm（31 点）窗口内中位数，再 5 点中位数平滑。
  净强度 = 原始强度 − B(λ)。
  噪声（偏移的离散度）= 无峰平坦区内 1.4826×MAD(net)。
源表不修改；新表写到桌面，含 6 个新增列 + 说明工作表。
"""
import shutil
from pathlib import Path

import numpy as np
import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter

SRC = r"C:\Users\15418\OneDrive\Desktop\新旧Al靶光谱对比1.xlsx"
OUT = r"C:\Users\15418\OneDrive\Desktop\新旧Al靶光谱对比1_扣噪偏移.xlsx"
BAK = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak\新旧Al靶光谱对比1_原始备份_20261112.xlsx"

shutil.copy2(SRC, BAK)  # 可逆备份，源表仍保留在桌面

# ---------------------------------------------------------------- 读源数据
wb = openpyxl.load_workbook(SRC, data_only=True, read_only=True)
ws = wb.active
rows = [r for r in ws.iter_rows(values_only=True) if any(v is not None for v in r)]
head = list(rows[0])
wl = np.array([float(r[0]) for r in rows[1:]])
Y = {k: np.array([float(r[k]) for r in rows[1:]], float) for k in (1, 2, 3)}
print("源表:", head, " 数据行:", len(wl), " 波长范围", wl.min(), "-", wl.max())

# ---------------------------------------------------------------- 基线 / 净强度
def baseline(y, win=31, sm=5):
    n = len(y); half = win // 2
    b = np.empty(n)
    for i in range(n):
        lo = max(0, i - half); hi = min(n, i + half + 1)
        b[i] = np.median(y[lo:hi])
    if sm > 1:
        k = sm // 2; bb = np.empty(n)
        for i in range(n):
            lo = max(0, i - k); hi = min(n, i + k + 1); bb[i] = np.median(b[lo:hi])
        b = bb
    return b

flat = ((wl >= 360) & (wl <= 364)) | ((wl >= 405) & (wl <= 409)) | ((wl >= 492) & (wl <= 494))
summary = {}
B = {}; NET = {}
for k in (1, 2, 3):
    B[k] = baseline(Y[k])
    NET[k] = Y[k] - B[k]
    fm = flat
    medB = float(np.median(B[k]))
    noise = float(1.4826 * np.median(np.abs(NET[k][fm] - np.median(NET[k][fm]))))
    summary[k] = dict(medB=medB, noise=noise,
                      netmed=float(np.median(NET[k][fm])),
                      maxnet=float(NET[k].max()))
    print(f"靶{k}: 典型偏移(基线中位)={medB:.1f}  噪声(1.48*MAD)={noise:.1f}  "
          f"平坦区净中位={summary[k]['netmed']:.2f}  最大净强度={summary[k]['maxnet']:.1f}")

# ---------------------------------------------------------------- 写新表
owb = openpyxl.Workbook()
o = owb.active
o.title = "光谱"
new_cols = ["靶1_基线偏移", "靶1_扣偏移后", "靶2_基线偏移", "靶2_扣偏移后",
            "靶3_基线偏移", "靶3_扣偏移后"]
o.append(head + new_cols)
for i in range(len(wl)):
    o.append([float(wl[i]), float(Y[1][i]), float(Y[2][i]), float(Y[3][i]),
              round(B[1][i], 2), round(NET[1][i], 2),
              round(B[2][i], 2), round(NET[2][i], 2),
              round(B[3][i], 2), round(NET[3][i], 2)])
# 表头样式
for c in o[1]:
    c.font = Font(bold=True)
    c.alignment = Alignment(horizontal="center")
# 原列 2-4 保留 1 位，新增列 2 位
for r in range(2, o.max_row + 1):
    for col in (2, 3, 4):
        o.cell(r, col).number_format = "0.0"
    for col in range(5, 11):
        o.cell(r, col).number_format = "0.00"
widths = [8, 12, 12, 12, 13, 13, 13, 13, 13, 13]
for i, w in enumerate(widths, 1):
    o.column_dimensions[get_column_letter(i)].width = w

# ---------------------------------------------------------------- 说明工作表
info = owb.create_sheet("偏移与噪声说明")
info.append(["三块 Al 靶光谱 · 噪声偏移检验与扣除"])
info.append([])
info.append(["方法", "说明"])
info.append(["基线(偏移)估计", "以每点为中心 ±1.5 nm（31 点）窗口取中位数，再做 5 点中位数平滑；"
             "发射线窄（约 0.1-0.3 nm），窗口内多数为无峰区，故中位数落在连续本底/噪声下限附近。"])
info.append(["净强度", "= 原始强度 − 该点基线偏移。无峰区净强度应≈0（仅剩噪声），峰处为净峰高。"])
info.append(["噪声(离散度)", "无峰平坦区（360-364 / 405-409 / 492-494 nm）内 1.4826×MAD(net)，即噪声标准差估计。"])
info.append(["波长缺口", "450-490 nm 源表无数据，窗口跨越缺口时仅用已有侧数据，不影响其余点。"])
info.append([])
info.append(["靶", "典型偏移(基线中位)", "噪声(标准差估计)", "平坦区净中位", "最大净强度"])
for k in (1, 2, 3):
    s = summary[k]
    info.append([f"靶{k}", round(s["medB"], 1), round(s["noise"], 1),
                 round(s["netmed"], 2), round(s["maxnet"], 1)])
info.append([])
info.append(["读表提示", "「_扣偏移后」列为已扣除噪声/本底偏移的净强度；"
             "「_基线偏移」列为各点估计的连续本底水平，可用来核对扣除量。"])
for r in info.iter_rows():
    for c in r:
        c.alignment = Alignment(vertical="top", wrap_text=True)
info.column_dimensions["A"].width = 16
info.column_dimensions["B"].width = 60
for col in ("C", "D", "E"):
    info.column_dimensions[col].width = 18

owb.save(OUT)
print("已写出:", OUT)
print("备份(源表副本):", BAK)
