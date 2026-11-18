# -*- coding: utf-8 -*-
"""三靶版谱线库：NIST 原子线 + 扩充的 N2 / N2+ 分子带带头表（多来源交叉核验）。

带头数值来源（均为文献给出的带头波长，空气/近空气波长）：
- Optica 1983, Appl. Opt. 22(22):3612, "New vibrational bands in nitrogen laser emission spectra"
  https://opg.optica.org/ao/abstract.cfm?uri=ao-22-22-3612
- AGU 2021, JGR: Atmospheres 126, doi:10.1029/2021JD035016, Table 1 (引 Gilmore 1992 / Camacho 2007)
  https://elib.dlr.de/142534/1/2021JD035016.pdf
- PST 2014, Plasma Sci. Technol. 16(5), Table 1
  http://pst.hfcas.ac.cn/cn/article/pdf/preview/10.1088/1009-0630/16/5/04.pdf
- 《光谱学与光谱分析》2023, 43(9):2694, 表 2 (N2 第二正带)
- MDPI 2021, Appl. Sci. 11(24):11930, Table 1
- Bakerian Lecture 1928, Proc. R. Soc. A 120(785):327, Table IV (N2+ 第一负带带头，原表为 Å)
- 项目内 测量方案_300-500nm_Al-Ar-N2_20261109.md §一
"""
import contextlib
import io

with contextlib.redirect_stdout(io.StringIO()):
    from peaks import LINES as OLD_LINES

# NIST Handbook Strong Lines: Al / Ar / N（空气波长），去掉上一版的 6 条旧带头
ATOMS = [dict(d) for d in OLD_LINES if not d["band"]]
# 文献补两条 N I 线（NIST Strong Lines 表未收录，标注来源，不参与 NIST 相对强度比较）
for w, sp in ((401.113, "N I"), (425.010, "N I")):
    ATOMS.append(dict(w=w, I=0, sp=sp, ref="PST2014 表1", band=False, lit=True))
ATOMS.sort(key=lambda d: d["w"])

# N2 第二正带 SPS: C3Pi_u -> B3Pi_g（带头，向长波降解）
SPS_RAW = """
350.05 (2,3) MDPI2021
353.67 (1,2) Optica1983/PST2014
357.69 (0,1) Optica1983/PST2014
371.05 (2,4) Optica1983/PST2014
375.54 (1,3) Optica1983/PST2014
380.49 (0,2) Optica1983/PST2014
385.80 (4,7) AGU2021
394.30 (2,5) PST2014/AGU2021
399.84 (1,4) Optica1983/PST2014
405.94 (0,3) Optica1983/AGU2021
409.50 (4,8) AGU2021
420.05 (2,6) AGU2021
434.40 (0,4) AGU2021
441.70 (3,8) AGU2021
"""

# N2+ 第一负带 FNS: B2Sigma_u+ -> X2Sigma_g+
FNS_RAW = """
356.30 (2,1) Bakerian1928
358.10 (1,0) Bakerian1928
383.54 (3,3) AGU2021
385.79 (2,2) AGU2021
388.43 (1,1) AGU2021/PST2014
391.44 (0,0) AGU2021/PST2014/项目方案
410.90 (6,7) AGU2021
419.91 (2,3) PST2014/AGU2021(420.00)
423.65 (1,2) PST2014/Bakerian1928
427.81 (0,1) AGU2021/PST2014/项目方案
446.66 (6,8) AGU2021
465.10 (1,3) Bakerian1928
470.92 (0,2) 项目方案/Bakerian1928(470.8)
"""


def parse_bands(raw, system):
    out = []
    for line in raw.strip().splitlines():
        p = line.split()
        out.append(dict(w=float(p[0]), sp=system, trans=p[1], ref=p[2], band=True, I=0))
    return out


BANDS = sorted(parse_bands(SPS_RAW, "N2 SPS") + parse_bands(FNS_RAW, "N2+ FNS"),
               key=lambda d: d["w"])
LINES = sorted(ATOMS + BANDS, key=lambda d: d["w"])

if __name__ == "__main__":
    print("NIST/文献原子线:", len(ATOMS), " 分子带头:", len(BANDS),
          "(SPS", len(parse_bands(SPS_RAW, "")), "/ FNS", len(parse_bands(FNS_RAW, "")), ")")
    print("350-500 nm 内带头:", [d["w"] for d in BANDS])
