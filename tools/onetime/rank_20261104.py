# -*- coding: utf-8 -*-
"""强线 546 nm 与弱线 313 nm 逐遍明细，挑单一工作点用。

中位数会被"两遍里的一遍好值"抬高，所以这里把每一遍单独列出来，
再看候选档在两条线上是否**每一遍**都赢过 −4。
"""
import sys, io, os, glob, re, math, statistics as st
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
S = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\现场验证_SR430快照"


def load(pat, nd):
    out = []
    for p in sorted(glob.glob(os.path.join(S, pat)), key=os.path.getmtime):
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
                d[round(float(f[0]), nd)] = float(f[1])
            except ValueError:
                pass
        if not d or "DCLV=" not in hdr:
            continue
        dv = round(float(re.search(r"DCLV=(-?[0-9.]+)", hdr).group(1)) * 1000)
        hhmmss = re.search(r"_(\d{8})(\d{6})", os.path.basename(p)).group(2)
        ks = sorted(d)
        im = max(ks, key=lambda k: d[k])
        bg = st.median([d[k] for k in ks if abs(k - im) >= 0.4])
        if bg <= 0:
            continue
        out.append((dv, "%s:%s:%s" % (hhmmss[:2], hhmmss[2:4], hhmmss[4:]),
                    d[im], bg, d[im] / bg, d[im] / math.sqrt(bg)))
    return out


strong = load("spectrum_545-547.2nm_step0.1nm_bwth14_2026110*.csv", 1)
weak = load("spectrum_312.5-314.5nm_step0.05nm_bwth14_2026110*.csv", 2)

for name, recs, cand in (("强线 546.07 nm", strong, [-4, -8, -10, -12, -16]),
                         ("弱线 313.10 nm", weak, [-4, -8, -10, -12, -16])):
    print("=" * 78)
    print("%s：逐遍" % name)
    print("=" * 78)
    g = {}
    for r in recs:
        g.setdefault(r[0], []).append(r)
    ref = {}
    for v in cand:
        rows = sorted(g.get(v, []), key=lambda x: x[1])
        if v == -4 and rows:
            ref["sb"] = st.median([x[5] for x in rows])
            ref["rt"] = st.median([x[4] for x in rows])
            ref["pk"] = st.median([x[2] for x in rows])
    for v in cand:
        rows = sorted(g.get(v, []), key=lambda x: x[1])
        if not rows:
            print("  %5dmV  无数据" % v)
            continue
        print("  %5dmV  n=%d  S/√B: %s   峰/底: %s   峰cps: %s" % (
            v, len(rows),
            "  ".join("%.0f@%s" % (x[5], x[1]) for x in rows),
            "  ".join("%.0f" % x[4] for x in rows),
            "  ".join("%.0f" % x[2] for x in rows)))
    if not ref:
        continue
    print("  --- 相对 −4（中位）---")
    for v in cand:
        rows = g.get(v, [])
        if not rows:
            continue
        ms = st.median([x[5] for x in rows])
        mr = st.median([x[4] for x in rows])
        mp = st.median([x[2] for x in rows])
        worst = min(x[5] for x in rows)
        print("  %5dmV  S/√B %+4.0f%%  峰/底 ×%.2f  信号 %3d%%   最差一遍仍为 −4 中位的 %.0f%%" % (
            v, 100 * (ms / ref["sb"] - 1), mr / ref["rt"], round(100 * mp / ref["pk"]),
            100 * worst / ref["sb"]))

print("\n" + "=" * 78)
print("单一工作点判据：两条线 S/√B 都要赢过 −4，且信号保留尽量高")
print("=" * 78)
for v in [-8, -10, -12, -16]:
    a = [x[5] for x in strong if x[0] == v]
    b = [x[5] for x in weak if x[0] == v]
    r4s = st.median([x[5] for x in strong if x[0] == -4])
    r4w = st.median([x[5] for x in weak if x[0] == -4])
    if not a or not b:
        continue
    sa = st.median(a) / r4s
    sb = st.median(b) / r4w
    print("  %5dmV  强线 ×%.2f  弱线 ×%.2f  → 两条线都涨：%s" % (
        v, sa, sb, "是" if sa > 1 and sb > 1 else "否"))
