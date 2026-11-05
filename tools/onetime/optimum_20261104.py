# -*- coding: utf-8 -*-
"""今天全部线形扫描：按 DCLV 多遍统计，用每份文件内部自洽的比值定工作点。

比值（峰/底、S/√B）在同一份扫描内取，对灯漂不敏感；绝对峰高跨档不可比。
"""
import sys, io, os, glob, re, math, statistics as st
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
S = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\现场验证_SR430快照"

recs = []
for p in sorted(glob.glob(os.path.join(S, "spectrum_545-547.2nm_step0.1nm_bwth14_2026110*.csv")),
                key=os.path.getmtime):
    if p.endswith("_excel.csv"):
        continue
    hdr, d = "", {}
    for l in io.open(p, "rb").read().decode("utf-8-sig", errors="replace").splitlines():
        if l.startswith("#"):
            if not hdr:
                hdr = l
            continue
        f = l.strip().split(",")
        if len(f) < 9 or f[0].lower().startswith("wave"):
            continue
        try:
            d[round(float(f[0]), 1)] = float(f[1])
        except ValueError:
            pass
    if not d or "DCLV=" not in hdr:
        continue
    dv = round(float(re.search(r"DCLV=(-?[0-9.]+)", hdr).group(1)) * 1000)
    t = re.search(r"_(\d{8})(\d{6})", os.path.basename(p))
    ks = sorted(d)
    im = max(ks, key=lambda k: d[k])
    bg = st.median([d[k] for k in ks if abs(k - im) >= 0.4])
    if bg <= 0:
        continue
    hhmmss = t.group(2)
    clock = "%s:%s:%s" % (hhmmss[:2], hhmmss[2:4], hhmmss[4:])
    recs.append((dv, clock, d[im], bg, d[im] / bg, d[im] / math.sqrt(bg)))

G = {}
for r in recs:
    G.setdefault(r[0], []).append(r)

print("多遍统计（峰=最大点，底=±0.4 nm 外线翼中位，同一份扫描内取比值）")
print("%7s %3s %11s %11s %11s %10s %10s" % (
    "DCLV", "遍", "峰/底", "峰/底全距", "S/√B", "S/√B全距", "峰cps"))
res = []
for v in sorted(G, reverse=True):
    g = G[v]
    r = [x[4] for x in g]
    sb = [x[5] for x in g]
    mr, ms, mp = st.median(r), st.median(sb), st.median([x[2] for x in g])
    dr = (max(r) / min(r)) if len(r) > 1 else 0
    ds = (max(sb) / min(sb)) if len(sb) > 1 else 0
    res.append((ms, v, mr, ds, len(g), mp, dr))
    print("%6dmV %3d %11.0f %10.2f× %11.0f %9.2f× %10.0f" % (v, len(g), mr, dr, ms, ds, mp))

res.sort(reverse=True)
print("\n按 S/√B 排序：")
for ms, v, mr, ds, n, mp, dr in res:
    print("   %5dmV  S/√B=%7.0f (n=%d, 全距 %.2f×)  峰/底=%6.0f  峰=%8.0f" % (v, ms, n, ds, mr, mp))
top = sorted(x[1] for x in res if x[0] >= 0.93 * res[0][0])
print("\n★ 顶部平坦带（S/√B ≥ 最优的 93%%）：%s" % top)
b = [x for x in res if x[1] == -4]
if b:
    bb, be = b[0], res[0]
    print("  最优 %dmV vs 现行 −4mV：S/√B +%.0f%%，峰/底 ×%.1f，峰高 %d%%" % (
        be[1], 100 * (be[0] / bb[0] - 1), be[2] / bb[2], round(100 * be[5] / bb[5])))
for v in ([-16] if any(x[0] == -16 for x in recs) else []):
    seq = [(x[1], int(x[2])) for x in recs if x[0] == v]
    print("  %dmV 各遍时间序（看灯漂与突发）：%s" % (v, seq))
