# -*- coding: utf-8 -*-
"""三靶表探查：导出 CSV、检查断点、统计、与上一版两靶数据逐点比对。"""
import csv
from pathlib import Path
import numpy as np
import openpyxl

ROOT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24")
OUT = ROOT / "_tmp_peak"
SRC = Path(r"C:\Users\15418\OneDrive\Desktop\新旧Al靶光谱对比1.xlsx")

wb = openpyxl.load_workbook(SRC, data_only=True, read_only=True)
ws = wb.active
rows = list(ws.iter_rows(values_only=True))
hdr = [str(v) for v in rows[0][:4]]
data = np.array([[float(v) for v in r[:4]] for r in rows[1:]], dtype=float)
wl = data[:, 0]
Y = {1: data[:, 1], 2: data[:, 2], 3: data[:, 3]}

with open(OUT / "Sheet1_3targets.csv", "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.writer(fh)
    w.writerow(["波长", "靶1", "靶2", "靶3"])
    for r in data:
        w.writerow([f"{r[0]:.1f}"] + [f"{v:.10g}" for v in r[1:]])

print("header:", hdr, "rows:", len(data))
print("gaps:", [(wl[i], wl[i + 1]) for i in range(len(wl) - 1) if wl[i + 1] - wl[i] > 0.11])
for k, y in Y.items():
    print(f"靶{k}: min {y.min():.1f} p25 {np.percentile(y,25):.1f} med {np.median(y):.1f} "
          f"p95 {np.percentile(y,95):.1f} max {y.max():.1f} mean {y.mean():.1f}")

# 与上一版两靶表逐点比对
old_path = OUT / "Sheet1.csv"
if old_path.exists():
    old = list(csv.DictReader(open(old_path, encoding="utf-8-sig")))
    ow = np.array([float(r["波长"]) for r in old])
    of = np.array([float(r["First"]) for r in old])
    on = np.array([float(r["New"]) for r in old])
    print("old rows:", len(old), "wavelength axis identical:",
          len(ow) == len(wl) and np.allclose(ow, wl))
    print("列1 == 旧 First:", np.allclose(Y[1], of), "列2 == 旧 New:", np.allclose(Y[2], on))
    print("靶3 vs 靶1 逐点相关:", round(float(np.corrcoef(Y[3], Y[1])[0, 1]), 4),
          "靶3 vs 靶2:", round(float(np.corrcoef(Y[3], Y[2])[0, 1]), 4))
