# -*- coding: utf-8 -*-
"""确定"随机噪声取零后的整体偏移"：对正峰免疫的基线估计，并诊断组2。"""
import numpy as np
from openpyxl import load_workbook
from scipy.ndimage import percentile_filter, median_filter

P = r"C:\Users\15418\OneDrive\Desktop\波长测定数据汇总.xlsx"
wb = load_workbook(P, data_only=True); s = wb["Sheet1"]
wl = np.array([float(s.cell(r, 1).value) for r in range(3, 1004)])
names = [str(s.cell(2, c).value) for c in range(2, 8)]
Y = {n: np.array([float(s.cell(r, c).value) for r in range(3, 1004)])
     for c, n in zip(range(2, 8), names)}

print("组2 分位数:", {p: round(float(np.percentile(Y["2"], p)), 1)
                     for p in [1, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 99]})
print("组1 分位数:", {p: round(float(np.percentile(Y["1"], p)), 1)
                     for p in [1, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 99]})
print("\n组2 中值>800 的点数:", int((Y["2"] > 800).sum()),
      "组1:", int((Y["1"] > 800).sum()))
print("组2 前 30 个最大值的波长:", [round(float(wl[j]), 1) for j in np.argsort(Y["2"])[-30:][::-1]])

print("\n=== 低分位滚动基线（对正峰免疫）===")
for k, y in Y.items():
    lo = percentile_filter(y, percentile=25, size=51, mode="nearest")
    B = float(np.median(lo))          # 整体偏移
    d = y - B
    neg = d[d < 0]
    sg = float(-np.median(neg) / 0.6745)
    # 用 3σ 对称截尾重估（噪声零均值，取均值即"取零"）
    for it in range(20):
        sel = np.abs(y - B) <= 3 * sg
        B2 = float(np.mean(y[sel]))
        d2 = y[sel] - B2
        neg2 = d2[d2 < 0]
        sg2 = float(-np.median(neg2) / 0.6745) if len(neg2) > 20 else sg
        if abs(B2 - B) < 1e-8 and abs(sg2 - sg) < 1e-8:
            B, sg = B2, sg2
            break
        B, sg = B2, sg2
    sel = np.abs(y - B) <= 3 * sg
    print("  %-5s 基线=%8.2f  σ=%6.2f  无峰区=%4d  噪声均值=%+.2f  "
          "B±3σ=[%.0f, %.0f]  min-基线=%+.1f" %
          (k, B, sg, int(sel.sum()), float(np.mean(y[sel] - B)),
           B - 3 * sg, B + 3 * sg, y.min() - B))
