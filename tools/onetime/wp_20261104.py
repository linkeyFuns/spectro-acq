# -*- coding: utf-8 -*-
"""五档阈值 × 正反两遍的 546.07 线形：峰/底（中心±0.3 nm 外取中位）。"""
import sys, io, os, glob, re, statistics as st
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
S = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\现场验证_SR430快照"

rows = []
for p in sorted(glob.glob(os.path.join(S, "spectrum_545*-547.2nm*.csv")), key=os.path.getmtime):
    if p.endswith("_excel.csv"):
        continue
    hdr = ""
    d = {}
    for l in io.open(p, "rb").read().decode("utf-8-sig", errors="replace").splitlines():
        if l.startswith("#"):
            if not hdr:
                hdr = l
            continue
        f = l.strip().split(",")
        if len(f) < 9 or f[0].lower().startswith("wavelength"):
            continue
        try:
            d[round(float(f[0]), 1)] = (float(f[1]), float(f[3]), int(float(f[4])))
        except ValueError:
            pass
    m = re.search(r"DCLV=(-?[0-9.]+)", hdr)
    dv = round(float(m.group(1)) * 1000) if m else None
    ts = re.search(r"(\d\d\d\d-\d\d-\d\d \d\d:\d\d)", hdr)
    if dv is None or not d:
        continue
    pk_w = max(d, key=lambda k: d[k][0])
    lo = st.mean([d[k][0] for k in d if abs(k - pk_w) <= 0.25])
    win = [d[k][0] for k in d if abs(k - pk_w) <= 0.25]
    bg = [d[k][0] for k in d if abs(k - pk_w) > 0.35]
    bgm = st.median(bg) if bg else 0
    pkmax = max(d.values(), key=lambda x: x[0])
    pb = [x[2] / x[1] for x in d.values() if x[1] > 0]
    rows.append((dv, ts.group(1) if ts else "?", pk_w, lo, max(win), bgm,
                 lo / bgm if bgm else 0, st.median(pb), len(d),
                 os.path.basename(p)[-26:]))

print("按 DCLV 分组（每档两遍 = 正向/反向）")
print("%7s %17s %8s %9s %10s %8s %9s" % ("DCLV", "时间", "峰心nm", "中心均值", "线翼中位", "峰/底", "pb/tot"))
for r in sorted(rows):
    print("%6dmV %17s %8.2f %9.0f %10.0f %8.0f %9.3f" % (r[0], r[1], r[2], r[3], r[5], r[6], r[7]))

print("\n每档汇总（两遍）")
print("%7s %14s %12s %14s %10s" % ("DCLV", "峰 cps", "底 cps", "峰/底", "两遍峰/底差"))
groups = {}
for r in rows:
    groups.setdefault(r[0], []).append(r)
for v in sorted(groups, reverse=True):
    g = groups[v]
    pk = st.median([x[3] for x in g]); bg = st.median([x[5] for x in g])
    rat = [x[6] for x in g]
    spread = (max(rat) / min(rat)) if min(rat) > 0 else 0
    print("%6dmV %14.0f %12.0f %14.0f %10.2f×" % (v, pk, bg, st.median(rat), spread))

print("\n参考线：546.07 在缝10/−4 mV/灯已预热的档案值 峰 2.4–5.4×10⁵、峰/底 67–431")
best = sorted(((st.median([x[6] for x in g]), v) for v, g in groups.items()), reverse=True)
print("峰/底 排序：" + "  ".join("%dmV:%.0f" % (v, r) for r, v in best))
