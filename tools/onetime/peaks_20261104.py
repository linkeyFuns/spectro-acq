# -*- coding: utf-8 -*-
"""11-04 早上三遍 1000 V 遮光扫描 + 0 V 对照：峰到底是不是光。"""
import sys, io, os, re, json, math, statistics as st
from collections import Counter
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

SNAP = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\现场验证_SR430快照"
FILES = [
    ("0V  09:32",  "spectrum_200-600nm_step1nm_bwth14_20261104093215_0V.csv"),
    ("1kV A 09:50", "spectrum_200-600nm_step1nm_bwth14_20261104095034_1000V.csv"),
    ("1kV B 10:02", "spectrum_200-600nm_step1nm_bwth14_20261104100226_1000V.csv"),
    ("1kV C 10:14", "spectrum_200-600nm_step1nm_bwth14_20261104101429_1000V.csv"),
]
PREV = ("11-03 22:05", "spectrum_200-500nm_step1nm_bwth14_20261103220529_1000V-1.csv")


def load(name):
    p = os.path.join(SNAP, name)
    rows, hdr, meta = [], "", {}
    raw = open(p, "rb").read().decode("utf-8-sig", errors="replace")
    for line in raw.splitlines():
        if line.startswith("#"):
            if not hdr:
                hdr = line
            continue
        f = line.strip().split(",")
        if len(f) < 9 or f[0].lower().startswith("wavelength"):
            continue
        try:
            rows.append((float(f[0]), float(f[1]), float(f[3]), int(float(f[4]))))
        except ValueError:
            pass
    for k in ("DCLV", "BWTH", "HV", "slit", "filter", "flipper2", "grating"):
        m = re.search(k + r"=([^\s]+)", hdr)
        meta[k] = m.group(1) if m else "?"
    return rows, hdr, meta


def rob(v):
    m = st.median(v)
    return m, st.median([abs(x - m) for x in v]) * 1.4826


def peaks(rows, zmin=4.0):
    cps = [r[1] for r in rows]
    m, s = rob(cps)
    out = []
    for w, c, t, pk in rows:
        if s > 0 and (c - m) / s >= zmin:
            out.append((w, c, (c - m) / s, t, pk))
    return m, s, out


print("=" * 84)
data = {}
for lab, fn in FILES + [PREV]:
    rows, hdr, meta = load(fn)
    if not rows:
        print("%s 空文件" % lab); continue
    m, s, pk = peaks(rows)
    data[lab] = (rows, m, s, pk, meta)
    cps = [r[1] for r in rows]
    tot = sum(r[2] for r in rows)
    if m == 0:
        nz = sum(1 for c in cps if c > 0)
        print("\n### %-13s n=%d  %s nm   DCLV=%s BWTH=%s HV登记=%s 缝=%s 摆镜=%s 光栅=%s 滤光=%s" % (
            lab, len(rows), "%g-%g" % (rows[0][0], rows[-1][0]),
            meta["DCLV"], meta["BWTH"], meta["HV"], meta["slit"], meta["flipper2"],
            meta["grating"], meta["filter"]))
        print("    ★ 中位=0，全条总计数=%d，非零点数=%d/%d，max=%.0f  → 这份几乎没有计数"
              % (tot, nz, len(rows), max(cps)))
        data[lab] = (rows, 0.0, 0.0, [], meta)
        continue
    print("\n### %-13s n=%d  %s nm   DCLV=%s BWTH=%s HV登记=%s 缝=%s 摆镜=%s 光栅=%s 滤光=%s" % (
        lab, len(rows), "%g-%g" % (rows[0][0], rows[-1][0]),
        meta["DCLV"], meta["BWTH"], meta["HV"], meta["slit"], meta["flipper2"],
        meta["grating"], meta["filter"]))
    print("    中位=%.0f  稳健σ=%.0f (%.1f%%)  min=%.0f max=%.0f 总计数=%d  z≥4 峰 %d 个" % (
        m, s, 100 * s / m, min(cps), max(cps), tot, len(pk)))
    print("    峰: " + ", ".join("%.0fnm:%.0f(z%.1f,N%d,pk%d)" % (w, c, z, t, p)
                                 for w, c, z, t, p in sorted(pk, key=lambda x: -x[1])[:14]))

print("\n" + "=" * 84)
print("三遍 1000 V 之间：峰位可重复吗")
print("=" * 84)
ks = [k for k, _ in FILES if k in data and k.startswith("1kV")]
sets = {}
for k in ks:
    m, s, pk = data[k][1], data[k][2], data[k][3]
    sets[k] = set(int(round(w)) for w, _, _, _, _ in pk)
    for k2 in ks:
        pass
allpos = sorted(set().union(*sets.values())) if sets else []
print("  各遍峰位: " + "  ".join("%s:%s" % (k.split()[1], sorted(sets[k])) for k in ks))
reps = [p for p in allpos if sum(any(abs(p - q) <= 1 for q in sets[k]) for k in ks) >= 2]
print("  ≥2/3 遍都出现的峰位: %s" % (reps,))
print("  3/3 遍都出现的峰位: %s" % ([p for p in allpos
                                    if all(any(abs(p - q) <= 1 for q in sets[k]) for k in ks)],))

print("\n" + "=" * 84)
print("关键判据：0 V 对照里，同样位置有没有峰（0 V 时 PMT 无增益，光子出不来）")
print("=" * 84)
if "0V  09:32" in data:
    rows0 = data["0V  09:32"][0]
    d0 = {int(round(w)): c for w, c, _, _ in rows0}
    t0 = sum(r[2] for r in rows0)
    nz0 = sum(1 for _, c, _, _ in rows0 if c > 0)
    print("  0 V 这份：总计数=%d，非零点数=%d/%d，max=%.0f cps" % (
        t0, nz0, len(rows0), max(d0.values()) if d0 else 0))
    print("  → 0 V 下光电倍增管没有增益，光子不会变成计数；"
          "0 V 若同位置仍有峰=电的，0 V 干净=要增益才出来（光，或需增益的噪声）")
    for k in ks:
        pos = sorted(int(round(w)) for w, _, _, _, _ in data[k][3])
        at0 = [p for p in pos if p in d0 and d0[p] > 0]
        print("  %s: %d 个 z≥4 峰；0 V 同位置也有计数的 %d 个 %s"
              % (k, len(pos), len(at0), at0[:10]))

print("\n" + "=" * 84)
print("峰位与已知线/已知伪峰对照")
print("=" * 84)
DOC6 = [301, 329, 368, 378, 409, 527]          # 10-30 六条伪峰（−2 mV 下）
HG = {253.65: "Hg 253.65", 313.15: "Hg 313.15", 334.16: "Hg 334.16",
      365.01: "Hg 365.01", 404.66: "Hg 404.66", 435.83: "Hg 435.83",
      546.07: "Hg 546.07", 576.96: "Hg 576.96", 578.96: "Hg 579"}
union = sorted(set().union(*[set(int(round(w)) for w, _, _, _, _ in data[k][3])
                             for k in data if k.startswith("1kV")])) if data else []
for p in union:
    near = [v for k, v in HG.items() if abs(p - k) <= 1.5]
    tag6 = "∈六条伪峰" if any(abs(p - d) <= 1 for d in DOC6) else ""
    halves = ["%s/%d阶" % (v, n) for k, v in HG.items() for n in (2, 3)
              if abs(p - k / n) <= 1.2]
    print("  %3d nm  %s  %s  %s" % (p, ",".join(near), tag6, ",".join(halves)))

print("\n  峰的连续（成串）情况：每遍列出相邻峰")
for k in data:
    pos = sorted(int(round(w)) for w, _, _, _, _ in data[k][3])
    runs, cur = [], []
    for p in pos:
        if cur and p - cur[-1] <= 1:
            cur.append(p)
        else:
            if cur:
                runs.append(cur)
            cur = [p]
    if cur:
        runs.append(cur)
    print("  %-13s 峰 %2d 个，成串(相邻)：%s" % (k, len(pos), [r for r in runs if len(r) > 1]))

print("\n" + "=" * 84)
print("峰在**时间**上的结构（波长≈时间单调，1.85 s/点）")
print("=" * 84)


def load_elapsed(name):
    p = os.path.join(SNAP, name)
    out = []
    raw = open(p, "rb").read().decode("utf-8-sig", errors="replace")
    for line in raw.splitlines():
        if line.startswith("#"):
            continue
        f = line.strip().split(",")
        if len(f) < 9 or f[0].lower().startswith("wavelength"):
            continue
        try:
            out.append((float(f[0]), float(f[1]), float(f[7])))
        except ValueError:
            pass
    return out


for lab, fn in FILES + [PREV]:
    if not lab.startswith("1kV"):
        continue
    rows = load_elapsed(fn)
    cps = [r[1] for r in rows]
    m, s = rob(cps)
    t = [(w, c, e) for w, c, e in rows if (c - m) / s >= 4]
    if not t:
        continue
    gaps = [round(t[i + 1][2] - t[i][2], 1) for i in range(len(t) - 1)]
    print("\n  %s: %d 个峰，起止 t=%.0f~%.0f s" % (lab, len(t), t[0][2], t[-1][2]))
    print("    峰时刻 t(s): %s" % ", ".join("%.0f" % e for _, _, e in t))
    print("    相邻峰间隔(s): %s" % gaps)
    g5 = sum(1 for g in gaps if g <= 5)
    print("    间隔≤5 s 的对数 = %d / %d  → %s" % (
        g5, len(gaps), "明显成串（突发持续几秒）" if g5 >= 2 else "彼此孤立"))
    # 全程点数与峰占比
    print("    峰占全条 = %.1f%%；全条用时 %.0f s" % (100.0 * len(t) / len(rows), rows[-1][2]))
