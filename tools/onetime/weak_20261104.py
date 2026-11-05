# -*- coding: utf-8 -*-
"""弱线 313.10 的阈值曲线（四档 × 两遍，交替采集抵灯漂）——定弱线最优点。"""
import sys, io, os, glob, re, math, statistics as st
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
S = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\现场验证_SR430快照"
G = {}
fs = [p for p in sorted(glob.glob(os.path.join(
    S, "spectrum_312.5-314.5nm_step0.05nm_bwth14_2026110*.csv")), key=os.path.getmtime)
    if not p.endswith("_excel.csv")]
for p in fs:
    hdr, d = "", {}
    for l in io.open(p, "rb").read().decode("utf-8-sig", errors="replace").splitlines():
        if l.startswith("#"):
            if not hdr:
                hdr = l
            continue
        f = l.strip().split(",")
        if len(f) < 9 or f[0].lower().startswith("wave"):
            continue
        d[round(float(f[0]), 2)] = float(f[1])
    if not d or "DCLV=" not in hdr:
        continue
    dv = round(float(re.search(r"DCLV=(-?[0-9.]+)", hdr).group(1)) * 1000)
    core = [k for k in d if 312.85 <= k <= 313.45]
    ip = max(core, key=lambda k: d[k])
    pk = d[ip]
    bg = st.median([d[k] for k in d if abs(k - ip) >= 0.40])
    G.setdefault(dv, []).append((pk, bg, pk / bg, pk / math.sqrt(bg)))

print("弱线 313.10 nm（灯开、缝10、BWTH14；峰=心区最大点，底=距峰 ≥0.4 nm 中位）")
print("%7s %3s %10s %9s %9s %9s %9s %11s" % (
    "DCLV", "遍", "峰 cps", "底 cps", "峰/底", "S/√B", "两遍峰差", "档案对照"))
rows = []
for v in sorted(G, reverse=True):
    g = G[v]
    pk = st.median([x[0] for x in g])
    bg = st.median([x[1] for x in g])
    r = st.median([x[2] for x in g])
    sb = st.median([x[3] for x in g])
    dc = (max(x[0] for x in g) / min(x[0] for x in g)) if len(g) > 1 else 0
    rows.append((sb, v, r, pk, bg, len(g), dc))
    print("%6dmV %3d %10.0f %9.0f %9.0f %9.0f %8.2f× %11s" % (v, len(g), pk, bg, r, sb, dc, ""))
rows.sort(reverse=True)
base = [x for x in rows if x[1] == -4][0]
print("\n按弱线 S/√B 排序：")
for sb, v, r, pk, bg, n, dc in rows:
    print("   %5dmV  S/√B=%6.0f  峰/底=%5.0f  峰=%7.0f (%.0f%% of −4)  n=%d 两遍差 %.2f×" % (
        v, sb, r, pk, 100 * pk / base[3], n, dc))
band = sorted(x[1] for x in rows if x[0] >= 0.95 * rows[0][0])
print("\n★ 弱线最优带（S/√B ≥ 最优的 95%%）：%s    最优 = %dmV" % (band, rows[0][1]))
print("  最优 vs 现行 −4：S/√B +%.0f%%，峰/底 ×%.2f，信号保留 %d%%" % (
    100 * (rows[0][0] / base[0] - 1), rows[0][2] / base[2], round(100 * rows[0][3] / base[3])))
print("\n档案对照：313 nm 峰/底 4.9–14（今天 −4 mV 实测中位见上表）")
