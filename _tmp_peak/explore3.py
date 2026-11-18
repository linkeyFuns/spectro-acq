# -*- coding: utf-8 -*-
"""三靶关键点位探查：判断整体增益差 vs 物种差异。"""
import csv
from pathlib import Path
import numpy as np

OUT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
rows = list(csv.DictReader(open(OUT / "Sheet1_3targets.csv", encoding="utf-8-sig")))
wl = np.array([float(r["波长"]) for r in rows])
Y = {k: np.array([float(r[f"靶{k}"]) for r in rows]) for k in (1, 2, 3)}

for k in (2, 3):
    ratio = Y[k] / Y[1]
    print(f"逐点 靶{k}/靶1: 中位 {np.median(ratio):.3f}, p10 {np.percentile(ratio,10):.3f}, "
          f"p90 {np.percentile(ratio,90):.3f}")

print("\n关键点位 (靶1 / 靶2 / 靶3, 比值 t2/t1, t3/t1)")
for w in (350.0, 357.7, 358.9, 371.1, 375.6, 380.5, 383.4, 383.5, 384.0, 385.8,
          388.4, 390.3, 391.6, 394.3, 394.6, 396.4, 399.8, 399.9, 405.9, 409.5,
          413.4, 419.9, 420.1, 423.7, 427.8, 428.0, 434.4, 435.0, 441.7, 442.8,
          446.7, 448.4, 490.0, 493.5, 496.7, 499.8):
    i = int(np.argmin(np.abs(wl - w)))
    a, b, c = (Y[k][i] for k in (1, 2, 3))
    print(f"  {wl[i]:6.1f}  {a:9.1f} {b:9.1f} {c:9.1f}   {b/a:6.2f}  {c/a:6.2f}")

print("\n代表峰（局部最大值，±0.15 nm 窗口）")
for name, w in (("Al I 394.401", 394.6), ("Al I 396.152", 396.4),
                ("Al II 390.068", 390.3), ("Ar II 434.806", 435.0),
                ("Ar II 442.600", 442.8), ("N2+ FNS 391.44", 391.6),
                ("N2+ FNS 427.81", 428.0), ("N I/N II 496.4/496.5", 496.7)):
    sel = np.where(np.abs(wl - w) <= 0.15)[0]
    vals = {k: float(Y[k][sel].max()) for k in (1, 2, 3)}
    print(f"  {name:24s} " + " ".join(f"t{k}={vals[k]:9.1f}" for k in (1, 2, 3))
          + f"  t2/t1={vals[2]/vals[1]:.2f}  t3/t1={vals[3]/vals[1]:.2f}")

# 各列噪声（稳健）
from scipy.ndimage import median_filter
for k in (1, 2, 3):
    seg = Y[k][wl <= 450]
    resid = seg - median_filter(seg, 51, mode="nearest")
    print(f"靶{k} 350-450 噪声 u(I) = {1.4826*np.median(np.abs(resid-np.median(resid))):.1f}, "
          f"基线中位 = {np.median(seg):.1f}")
