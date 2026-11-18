# -*- coding: utf-8 -*-
"""新旧 Al 靶光谱：只读源表，导出 CSV + 数据探查 + 宽松寻峰，输出中间产物。"""
import csv
import json
import math
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter, percentile_filter
from scipy.signal import find_peaks, peak_widths
import openpyxl

SRC = Path(r"C:\Users\15418\OneDrive\Desktop\新旧Al靶光谱对比.xlsx")
OUT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
OUT.mkdir(parents=True, exist_ok=True)

wb = openpyxl.load_workbook(SRC, data_only=True, read_only=True)
ws = wb.active
rows = list(ws.iter_rows(values_only=True))
hdr = rows[0][:3]
data = np.array([[float(v) for v in r[:3]] for r in rows[1:]], dtype=float)
wl, F, N = data[:, 0], data[:, 1], data[:, 2]

with open(OUT / "Sheet1.csv", "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.writer(fh)
    w.writerow(hdr)
    for r in data:
        w.writerow([f"{r[0]:.1f}", f"{r[1]:.10g}", f"{r[2]:.10g}"])

print("header:", hdr, "rows:", len(data))
print("gap:", [(wl[i], wl[i + 1]) for i in range(len(wl) - 1) if wl[i + 1] - wl[i] > 0.11])

for name, y in (("First", F), ("New", N)):
    print(name, "min %.1f p1 %.1f p5 %.1f p25 %.1f med %.1f p75 %.1f p95 %.1f p99 %.1f max %.1f mean %.1f" % (
        y.min(), *np.percentile(y, [1, 5, 25, 50, 75, 95, 99]), y.max(), y.mean()))

segs = (("S1_350-450", wl <= 450.0 + 1e-9), ("S2_490-500", wl >= 490.0 - 1e-9))
cands = {}
for sname, mask in segs:
    x = wl[mask]
    for name, yall in (("First", F), ("New", N)):
        y = yall[mask]
        # 本地基线 = 5.1 nm 窗的 25 分位；噪声 = 残差的稳健 MAD
        base = percentile_filter(y, size=51, percentile=25, mode="nearest")
        resid = y - median_filter(y, size=51, mode="nearest")
        sigma = 1.4826 * np.median(np.abs(resid - np.median(resid)))
        peaks, props = find_peaks(y, prominence=3 * sigma, distance=2, width=1)
        widths = peak_widths(y, peaks, rel_height=0.5)[0] * 0.1
        rec = []
        for i, p in enumerate(peaks):
            rec.append({
                "wl": round(float(x[p]), 1),
                "raw": round(float(y[p]), 1),
                "base": round(float(base[p]), 1),
                "net": round(float(y[p] - base[p]), 1),
                "prom": round(float(props["prominences"][i]), 1),
                "snr": round(float(props["prominences"][i] / sigma), 1),
                "fwhm": round(float(widths[i]), 2),
            })
        cands[f"{sname}_{name}"] = {"sigma": round(float(sigma), 2), "peaks": rec}
        print(f"{sname} {name}: sigma={sigma:.1f}, candidates={len(rec)}")
        print("  top20 by prom:", [(r["wl"], r["raw"], r["prom"]) for r in sorted(rec, key=lambda r: -r["prom"])[:20]])

with open(OUT / "candidates.json", "w", encoding="utf-8") as fh:
    json.dump(cands, fh, ensure_ascii=False, indent=1)
