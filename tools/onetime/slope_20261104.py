# -*- coding: utf-8 -*-
"""今天暗室阈值曲线：正反平均，逐档相对斜率，找平缓段。"""
import sys, io, os, glob
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
S = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\现场验证_SR430快照"


def rd(p):
    d = {}
    for l in io.open(p, encoding="utf-8", errors="replace"):
        if l.startswith("#") or l.startswith("dclv"):
            continue
        f = l.strip().split(",")
        if len(f) >= 4:
            try:
                d[round(float(f[0]) * 1000)] = float(f[1])
            except ValueError:
                pass
    return d


new = sorted(glob.glob(os.path.join(S, "discscan_*_2026110*.csv")), key=os.path.getmtime)
fwd, rev = rd(new[-2]), rd(new[-1])
both = {k: (fwd[k] + rev[k]) / 2 for k in set(fwd) & set(rev)}
pts = sorted(both.items(), key=lambda x: x[0], reverse=True)
print("今天暗室阈值曲线（正/反平均）逐档相对斜率，出口缝刻度10、546.07 nm")
print("%8s %9s %14s %10s" % ("DCLV", "cps", "斜率 %/mV", "正/反"))
rows = []
for i in range(len(pts)):
    v, n = pts[i]
    ab = max(fwd[v], rev[v]) / min(fwd[v], rev[v]) if min(fwd[v], rev[v]) > 0 else 0
    if i == 0 or i == len(pts) - 1:
        print("%7dmV %9.0f %14s %10.2f" % (v, n, "—", ab))
        continue
    vp, np_ = pts[i - 1]
    vn, nn = pts[i + 1]
    sl = abs(nn - np_) / abs(vn - vp) / n * 100
    rows.append((sl, v, n, ab))
    print("%7dmV %9.0f %13.1f %10.2f" % (v, n, sl, ab))
sl_lo = sorted(rows)[:5]
print("\n最平（相对斜率最小）5 档：" + "  ".join("%dmV:%.1f%%/mV(N=%d)" % (v, s, n) for s, v, n, _ in sl_lo))
print("最陡 5 档：" + "  ".join("%dmV:%.1f%%/mV" % (v, s) for s, v, n, _ in sorted(rows)[-5:]))
ok = [r for r in rows if r[3] <= 1.15]
print("\n正/反一致到 ≤15%% 的档位：%s" % ([ "%dmV"%v for _,v,_,ab in rows if ab<=1.15],))
print("→ 只有这些档位的读数今天算“可复现”，其余两遍差 >15%")
