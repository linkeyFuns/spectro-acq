# -*- coding: utf-8 -*-
"""两组各自的波长偏差、强 Ar II 内标增益、峰位错格程度。"""
import csv
import numpy as np
from scipy.ndimage import median_filter, percentile_filter
from scipy.signal import find_peaks
from lines3 import ATOMS, BANDS, LINES

rows = list(csv.DictReader(open("pair_wl.csv", encoding="utf-8-sig")))
wl = np.array([float(r["wl"]) for r in rows])
Y = {"A": np.array([float(r["3"]) for r in rows]),
     "B": np.array([float(r["3_1"]) for r in rows])}
NIST = [d for d in ATOMS if not d.get("lit")]

BASE, SIG = {}, {}
for k, y in Y.items():
    BASE[k] = percentile_filter(y, size=51, percentile=25, mode="nearest")
    resid = y - median_filter(y, size=51, mode="nearest")
    SIG[k] = 1.4826 * np.median(np.abs(resid - np.median(resid)))

def detect(y, sigma):
    p, pr = find_peaks(y, prominence=3*sigma, distance=2, width=1)
    return [dict(wl=float(wl[j]), raw=float(y[j]), snr=float(pr["prominences"][i]/sigma))
            for i, j in enumerate(p)]

print("=== 波长偏差（孤立强单线，NIST 唯一匹配 ±0.4nm，snr>=10）===")
OFF = {}
for k, y in Y.items():
    clean = []
    for p in detect(y, SIG[k]):
        hits = [d for d in NIST if abs(p["wl"] - d["w"]) <= 0.4]
        if len(hits) == 1 and p["snr"] >= 10:
            clean.append((p["wl"] - hits[0]["w"], p["wl"], hits[0]["sp"]))
    off = float(np.median([c[0] for c in clean]))
    OFF[k] = off
    print("%s: offset = %+.4f nm  n=%d  spread %s" %
          (k, off, len(clean), [round(c[0],2) for c in sorted(clean)]))
    print("   线:", [(round(c[1],1), c[2]) for c in sorted(clean, key=lambda z:z[1])])

print("\n=== 峰位错格（两组检出峰按 ±0.15nm 匹配，看差）===")
PA, PB = detect(Y["A"], SIG["A"]), detect(Y["B"], SIG["B"])
wa = sorted([p["wl"] for p in PA]); wb = sorted([p["wl"] for p in PB])
shifts = []
for x in wa:
    d = wb[np.argmin(np.abs(np.array(wb)-x))] - x if wb else np.nan
    if abs(d) <= 0.15: shifts.append(d)
print("匹配峰 %d 个, 峰位差 B-A: 中位 %+.3f, 非零 %d, 分布 %s" %
      (len(shifts), np.median(shifts), sum(abs(s)>1e-9 for s in shifts),
       dict(zip(*np.unique([round(s,1) for s in shifts], return_counts=True)))))

print("\n=== 强 Ar II 内标（NIST I>=50，两组独立取峰，净峰高比）===")
GAP = 0.22
def groups_of(lines, gap=GAP):
    g=[]
    for d in sorted(lines, key=lambda z:z["w"]):
        if g and d["w"]-g[-1][-1]["w"] <= gap: g[-1].append(d)
        else: g.append([d])
    return g

def local_peak(k, center, tol=0.35):
    sel = np.where(np.abs(wl-center) <= tol+1e-9)[0]
    if not len(sel): return None
    y = Y[k]; net = y - BASE[k]
    j = sel[np.argmax(net[sel])]
    area = float(np.sum(np.maximum(net[sel],0)) * 0.1)
    return dict(wl=float(wl[j]), raw=float(y[j]), net=float(net[j]),
                sigma=SIG[k], area=area, det=bool(net[j] >= 3*SIG[k]))

ratios_h, ratios_a, picked = [], [], []
for g in groups_of(ATOMS):
    r = max(g, key=lambda d:d["I"])
    if not r["sp"].startswith("Ar II") or r["I"] < 50: continue
    c = r["w"] + OFF["A"]
    ma, mb = local_peak("A", c), local_peak("B", c)
    if ma is None or mb is None: continue
    if ma["det"] and mb["det"] and ma["net"]>=10*ma["sigma"] and mb["net"]>=10*mb["sigma"]:
        rh, ra = mb["net"]/ma["net"], mb["area"]/ma["area"]
        ratios_h.append(rh); ratios_a.append(ra)
        picked.append((r["w"], r["I"], round(ma["wl"],1), round(mb["wl"],1), round(ma["net"]), round(mb["net"]), round(rh,3), round(ra,3)))
for p in picked: print("  ", p)
print("n=%d  g(峰高)=%.3f  g(面积)=%.3f" % (len(ratios_h), np.median(ratios_h), np.median(ratios_a)))
