# -*- coding: utf-8 -*-
"""新旧 Al 靶 OES 峰识别与指认：从实测数据算峰位/强度，与 NIST 谱线库比对。

数据源: 新旧Al靶光谱对比.xlsx (Sheet1, 350-450 + 490-500 nm, 步长 0.1 nm)
谱线库: NIST Handbook Strong Lines (Al/Ar/N, 空气波长) + 项目方案所列 N2/N2+ 带head
"""
import csv
import json
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter, percentile_filter
from scipy.signal import find_peaks, peak_widths

OUT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")

# ---------------------------------------------------------------- 谱线库
# NIST Handbook "Strong Lines"：Al / N 原表为 Å，此处 /10 转 nm；Ar 原表即 nm。
AR_RAW = """
350.9778 25 Ar II
351.4388 25 Ar II
354.5596 25 Ar II
354.5845 25 Ar II
355.9508 30 Ar II
356.1030 30 Ar II
357.6616 25 Ar II
358.1608 8 Ar II
358.2355 15 Ar II
358.8441 25 Ar II
362.2138 8 Ar II
363.9833 7 Ar II
371.8206 12 Ar II
372.9309 25 Ar II
373.7889 15 Ar II
376.5270 50 Ar II
376.6119 15 Ar II
377.0369 1 Ar I
377.0520 7 Ar II
378.0840 8 Ar II
380.3172 8 Ar II
380.9456 15 Ar II
385.0581 25 Ar II
386.8528 12 Ar II
392.5719 12 Ar II
392.8623 15 Ar II
393.2547 8 Ar II
394.6097 25 Ar II
394.8979 1 Ar I
397.9356 7 Ar II
399.4792 12 Ar II
401.3857 15 Ar II
403.3809 15 Ar II
403.5460 7 Ar II
404.2894 50 Ar II
404.4418 1 Ar I
405.2921 30 Ar II
407.2005 70 Ar II
407.2385 25 Ar II
407.6628 8 Ar II
407.9574 12 Ar II
408.2387 8 Ar II
410.3912 50 Ar II
413.1724 100 Ar II
415.6086 12 Ar II
415.8590 11 Ar I
416.4180 1 Ar I
417.9297 12 Ar II
418.1884 1 Ar I
419.0713 3 Ar I
419.1029 1 Ar I
419.8317 6 Ar I
420.0674 11 Ar I
421.8665 8 Ar II
422.2637 8 Ar II
422.6988 8 Ar II
422.8158 30 Ar II
423.7220 30 Ar II
425.1185 1 Ar I
425.9362 6 Ar I
426.6286 3 Ar I
426.6527 25 Ar II
427.2169 4 Ar I
427.7528 200 Ar II
428.2898 7 Ar II
430.0101 3 Ar I
430.0650 8 Ar II
430.9239 25 Ar II
433.1200 70 Ar II
433.2030 15 Ar II
433.3561 3 Ar I
433.5338 1 Ar I
434.5168 1 Ar I
434.8064 250 Ar II
435.2205 15 Ar II
436.2066 8 Ar II
436.7832 15 Ar II
437.0753 70 Ar II
437.1329 25 Ar II
437.5954 15 Ar II
437.9667 50 Ar II
438.5057 15 Ar II
440.0097 25 Ar II
440.0986 70 Ar II
442.6001 130 Ar II
443.0189 50 Ar II
443.0996 15 Ar II
443.3838 15 Ar II
443.9461 7 Ar II
444.8879 12 Ar II
447.4759 30 Ar II
448.1811 70 Ar II
451.0733 3 Ar I
452.2323 1 Ar I
453.0552 7 Ar II
454.5052 130 Ar II
456.4405 7 Ar II
457.9350 130 Ar II
458.9898 130 Ar II
460.9567 200 Ar II
463.7233 12 Ar II
465.7901 130 Ar II
472.1591 7 Ar II
472.6868 200 Ar II
473.2053 15 Ar II
473.5906 100 Ar II
476.4865 250 Ar II
480.6020 200 Ar II
484.7810 50 Ar II
486.5910 15 Ar II
487.9864 250 Ar II
488.9042 25 Ar II
490.4752 7 Ar II
493.3209 12 Ar II
496.5080 70 Ar II
"""

AL_RAW = """
358.6557 400 Al II
390.0675 400 Al II
394.4006 500 Al I
396.1520 1000 Al I
466.3056 1000 Al II
466.6800 600 Al II
"""

N_RAW = """
395.585 20 N II
399.500 50 N II
404.131 30 N II
424.178 20 N II
444.703 30 N II
460.148 30 N II
460.716 20 N II
462.139 20 N II
463.054 40 N II
464.308 30 N II
480.329 20 N II
496.398 80 N I
499.436 20 N II
"""

# 分子带带头：来源 测量方案_300-500nm_Al-Ar-N2_20261109.md §一（非 NIST 原子线）
BAND_RAW = """
357.69 0 N2 C-B(0-1) 第二正带
380.49 0 N2 C-B(0-2) 第二正带
391.44 0 N2+ B-X(0-0) 第一负带
427.81 0 N2+ B-X(0-1) 第一负带
470.92 0 N2+ B-X(0-2) 第一负带
"""


def parse(raw, kind):
    out = []
    for line in raw.strip().splitlines():
        p = line.split()
        if kind == "band":
            out.append(dict(w=float(p[0]), I=0, sp=" ".join(p[2:]), ref="方案", band=True))
        else:
            out.append(dict(w=float(p[0]), I=float(p[1]), sp=" ".join(p[2:]), ref="NIST", band=False))
    return out


LINES = parse(AR_RAW, "atom") + parse(AL_RAW, "atom") + parse(N_RAW, "atom") + parse(BAND_RAW, "band")
LINES.sort(key=lambda d: d["w"])

# ---------------------------------------------------------------- 读数
rows = list(csv.DictReader(open(OUT / "Sheet1.csv", encoding="utf-8-sig")))
wl = np.array([float(r["波长"]) for r in rows])
F = np.array([float(r["First"]) for r in rows])
N = np.array([float(r["New"]) for r in rows])

SEGS = (("350-450", wl <= 450.0 + 1e-9), ("490-500", wl >= 490.0 - 1e-9))


def detect(x, y):
    """返回候选峰：稳健基线、噪声 sigma、净峰高、prominence、FWHM。"""
    base = percentile_filter(y, size=51, percentile=25, mode="nearest")
    resid = y - median_filter(y, size=51, mode="nearest")
    sigma = 1.4826 * np.median(np.abs(resid - np.median(resid)))
    p, props = find_peaks(y, prominence=3 * sigma, distance=2, width=1)
    widths = peak_widths(y, p, rel_height=0.5)[0] * 0.1
    rec = []
    for i, k in enumerate(p):
        rec.append(dict(
            wl=round(float(x[k]), 1), raw=round(float(y[k]), 1),
            base=round(float(base[k]), 1), net=round(float(y[k] - base[k]), 1),
            prom=round(float(props["prominences"][i]), 1),
            snr=round(float(props["prominences"][i] / sigma), 2),
            sigma=round(float(sigma), 1),
            fwhm=round(float(widths[i]), 2),
        ))
    return rec, sigma


PF, PN = [], []
for sname, mask in SEGS:
    rec_f, s_f = detect(wl[mask], F[mask])
    rec_n, s_n = detect(wl[mask], N[mask])
    for r in rec_f:
        r["seg"] = sname
    for r in rec_n:
        r["seg"] = sname
    PF += rec_f
    PN += rec_n

# ---------------------------------------------------------------- 两靶配对 + 谱线指认
MATCH_TOL = 0.40  # nm，覆盖 0.1 nm 步长 + 本机标定 ~0.2 nm 偏差 + 仪器线宽
PAIR_TOL = 0.20   # nm，同一物理峰在两靶间的允许峰位差


def assign(lam, tol=MATCH_TOL):
    hits = [dict(d, delta=round(lam - d["w"], 3)) for d in LINES if abs(lam - d["w"]) <= tol]
    hits.sort(key=lambda d: abs(d["delta"]))
    return hits


def fmt(d):
    return f'{d["sp"]} {d["w"]:.4f} ({d["I"]:g})'


used_n = set()
merged = []
for pf in PF:
    cand = [pn for i, pn in enumerate(PN) if i not in used_n and abs(pn["wl"] - pf["wl"]) <= PAIR_TOL]
    pn = max(cand, key=lambda p: p["prom"]) if cand else None
    if pn is not None:
        used_n.add(PN.index(pn))
    lam = (pf["wl"] + pn["wl"]) / 2 if pn else pf["wl"]
    merged.append(dict(F=pf, N=pn, lam=lam))

for i, pn in enumerate(PN):
    if i not in used_n:
        merged.append(dict(F=None, N=pn, lam=pn["wl"]))

merged.sort(key=lambda m: m["lam"])
for m in merged:
    m["hits"] = assign(m["lam"])
    m["primary"] = m["hits"][0] if m["hits"] else None
    m["blend"] = [fmt(d) for d in m["hits"][1:4]]

# ---------------------------------------------------------------- 系统波长偏差
clean = []
for m in merged:
    h = m["hits"]
    strong = (m["F"] and m["F"]["snr"] >= 10) or (m["N"] and m["N"]["snr"] >= 10)
    if h and strong and len([d for d in h if not d["band"]]) == 1 and abs(h[0]["delta"]) <= 0.35:
        clean.append(h[0]["delta"])
offset = float(np.median(clean)) if clean else 0.0
print("clean single-line peaks:", len(clean), "median offset (meas-NIST):", round(offset, 3))
print("offset spread:", [round(v, 2) for v in sorted(clean)])

# ---------------------------------------------------------------- 输出诊断
print("\nwl_F  I_F     wl_N  I_N     dWl(靶间)  ratio   dRef   primary / blend")
for m in merged:
    f, n, h = m["F"], m["N"], m["primary"]
    fw = f"{f['wl']:.1f}" if f else "  -  "
    nw = f"{n['wl']:.1f}" if n else "  -  "
    fi = f"{f['raw']:.1f}" if f else "-"
    ni = f"{n['raw']:.1f}" if n else "-"
    dw = f"{n['wl']-f['wl']:+.1f}" if f and n else "  -  "
    ra = f"{n['raw']/f['raw']:.2f}" if f and n and f["raw"] else "  -  "
    dr = f"{h['delta']:+.3f}" if h else "  -  "
    pr = fmt(h) if h else "未指认"
    print(f"{fw} {fi:>9} {nw} {ni:>9} {dw:>8} {ra:>6} {dr:>7}  {pr} | {'; '.join(m['blend'])}")

with open(OUT / "peaks_diag.json", "w", encoding="utf-8") as fh:
    json.dump(dict(offset=offset, clean=clean, merged=merged), fh, ensure_ascii=False, indent=1)
print("\ntotal merged peaks:", len(merged))
