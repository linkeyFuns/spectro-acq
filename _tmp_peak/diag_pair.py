# -*- coding: utf-8 -*-
"""诊断：合并组丢失峰顶、以及错格对净峰高比的影响；对比面积口径。"""
import csv
import numpy as np
from scipy.ndimage import median_filter, percentile_filter
from lines3 import ATOMS

rows = list(csv.DictReader(open("pair_wl.csv", encoding="utf-8-sig")))
wl = np.array([float(r["wl"]) for r in rows])
Y = {"A": np.array([float(r["3"]) for r in rows]),
     "B": np.array([float(r["3_1"]) for r in rows])}
BASE, SIG, NET = {}, {}, {}
for k, y in Y.items():
    BASE[k] = percentile_filter(y, size=51, percentile=25, mode="nearest")
    resid = y - median_filter(y, size=51, mode="nearest")
    SIG[k] = float(1.4826*np.median(np.abs(resid-np.median(resid))))
    NET[k] = y - BASE[k]
OFFSET = 0.2279

def meas(k, center, tol=0.35):
    sel = np.where(np.abs(wl-center) <= tol+1e-9)[0]
    j = sel[np.argmax(NET[k][sel])]
    area = float(np.sum(np.maximum(NET[k][sel],0))*0.1)
    return wl[j], NET[k][j], area

print("=== 8 条显著偏离：净峰高口径 vs 面积口径（用组内代表线中心重新测）===")
targets = [(390.0675,"Al II"),(396.1520,"Al I"),(425.9362,"Ar I"),
           (427.2169,"Ar I"),(427.7528,"Ar II"),(434.8064,"Ar II"),
           (437.0753,"Ar II"),(448.1811,"Ar II")]
g_h, g_a = 0.8477, 0.7980
print(f"{'nm':>10} {'sp':<7} {'A峰位':>6} {'B峰位':>6} {'A净':>9} {'B净':>9} "
      f"{'nH':>6} {'A面积':>9} {'B面积':>9} {'nA':>6} {'峰位差':>7}")
for w, sp in targets:
    c = w + OFFSET
    wa, ha, aa = meas("A", c); wb, hb, ab = meas("B", c)
    print(f"{w:10.4f} {sp:<7} {wa:6.1f} {wb:6.1f} {ha:9.0f} {hb:9.0f} "
          f"{hb/ha/g_h:6.3f} {aa:9.0f} {ab:9.0f} {ab/aa/g_a:6.3f} {wb-wa:+7.1f}")

print("\n=== 面积口径下，全表 47 行的归一化比分布（用代表线中心重测）===")
GAP=0.22
def groups_of(lines, gap=GAP):
    g=[]
    for d in sorted(lines,key=lambda z:z["w"]):
        if g and d["w"]-g[-1][-1]["w"]<=gap: g[-1].append(d)
        else: g.append([d])
    return g
ns=[]
for gr in groups_of(ATOMS):
    r=max(gr,key=lambda d:d["I"]); c=r["w"]+OFFSET
    if c<wl[0]-0.35 or c>wl[-1]+0.35: continue
    wa,ha,aa=meas("A",c); wb,hb,ab=meas("B",c)
    if ha>=10*SIG["A"] and hb>=10*SIG["B"] and ha>0 and hb>0:
        ns.append((r["w"],r["sp"],hb/ha/g_h,ab/aa/g_a,round(wb-wa,1)))
print("满足10σ的行数:",len(ns))
for x in ns: print("  %10.4f %-7s nH=%.3f nA=%.3f dl=%+.1f"%(x[0],x[1],x[2],x[3],x[4]))
print("\nnH 中位 %.3f  IQR %.3f ; nA 中位 %.3f  IQR %.3f" % (
    np.median([x[2] for x in ns]), np.percentile([x[2] for x in ns],75)-np.percentile([x[2] for x in ns],25),
    np.median([x[3] for x in ns]), np.percentile([x[3] for x in ns],75)-np.percentile([x[3] for x in ns],25)))
