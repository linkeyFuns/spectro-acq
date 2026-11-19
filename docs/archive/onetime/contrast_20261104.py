# -*- coding: utf-8 -*-
"""对灯漂免疫的工作点排序：只用**同一份扫描内部**的 峰/底，不用 S/√B。

S/√B = 峰/√底，分子是计数率、分母是平方根 ⇒ 正比于 √(灯强)。
灯在今天 14:20–15:40 这段既漂又突发，跨时段比 S/√B 会把灯的状态当成阈值收益。
峰/底 在同一份文件里取，灯漂整体缩放分子分母 ⇒ 真正可跨档比。

信号保留（绝对峰高）只在**同一批次内**读，跨批次标为不可信。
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
        h = re.search(r"_(\d{8})(\d{6})", os.path.basename(p)).group(2)
        ks = sorted(d)
        im = max(ks, key=lambda k: d[k])
        bgv = [d[k] for k in ks if abs(k - im) >= 0.4]
        if not bgv:
            continue
        bg = st.median(bgv)
        if bg <= 0:
            continue
        out.append((dv, "%s:%s" % (h[0:2], h[2:4]), d[im], bg, d[im] / bg))
    return out


lines = (("强线 546.07", load("spectrum_545-547.2nm_step0.1nm_bwth14_2026110*.csv", 1)),
         ("弱线 313.10", load("spectrum_312.5-314.5nm_step0.05nm_bwth14_2026110*.csv", 2)))
CAND = [-4, -8, -10, -12, -16]
# 暗室阈值曲线（同一天、遮光、缝10、546 nm）的斜率与水平，取自 slope_20261104.py 的输出
DARK_SLOPE = {-4: 37.1, -8: 19.3, -10: 1.8, -12: 3.3, -16: 9.2}
DARK_CPS = {-4: 1370, -8: 520, -10: 446, -12: 551, -16: 358}

con = {}
for name, recs in lines:
    g = {}
    for r in recs:
        g.setdefault(r[0], []).append(r)
    con[name] = {v: st.median([x[4] for x in g[v]]) for v in g}

print("同一份扫描内的 峰/底（对灯漂免疫）")
print("%8s %10s %10s %11s %12s %10s" % (
    "DCLV", "强线峰/底", "弱线峰/底", "对比度几何均值", "暗底斜率%", "暗底cps"))
rows = []
for v in CAND:
    a = con[lines[0][0]].get(v)
    b = con[lines[1][0]].get(v)
    if not a or not b:
        continue
    gm = math.sqrt(a * b)
    rows.append((gm, v, a, b))
    print("%6dmV %10.0f %10.0f %11.2f %12.1f %10.0f" % (
        v, a, b, gm, DARK_SLOPE.get(v, 0), DARK_CPS.get(v, 0)))

rows.sort(reverse=True)
base = [x for x in rows if x[1] == -4][0][0]
print("\n相对 −4 的对比度增益（几何均值）：")
ref = [x for x in rows if x[1] == -4][0]
for gm, v, a, b in rows:
    print("   %5dmV  ×%.2f   （强线 ×%.2f，弱线 ×%.2f）" % (
        v, gm / ref[0], a / ref[2], b / ref[3]))

print("\n时间序（看哪些档是同批次可直比、哪些跨了时段）：")
for name, recs in lines:
    seq = sorted([(x[1], x[0]) for x in recs])
    print("  %s: %s" % (name, "  ".join("%s@%dmV" % (t, v) for t, v in seq)))
