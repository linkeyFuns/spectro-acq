# -*- coding: utf-8 -*-
"""从已发表的三靶主表生成参考谱线库（不手抄数值）。

来源：峰指认对比_三块Al靶_数据处理方案_20261112.xlsx
      sheet2「主表(扣本底+归一化,靶1基准)」的 参考 nm / 主指认 两列
      sheet3「N2相关峰专表」的 波长/带头 nm / 跃迁 两列
产出：reference/lines_ar_al_n_20261112.json（含来源文件哈希与条目数）
"""
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
WORKSPACE = os.path.dirname(PLATFORM)
sys.path.insert(0, HERE)

from _calib_probe2 import read_rows, num        # noqa: E402

SRC = os.path.join(WORKSPACE, '峰指认对比_三块Al靶_数据处理方案_20261112.xlsx')
OUT = os.path.join(PLATFORM, 'reference', 'lines_ar_al_n_20261112.json')

# 强 Ar II 参考线：既用于增益估计，也用于"哪些线算强线"的显式声明。
# 取 NIST 相对强度较高的 Ar II 线，逐条列明便于复核。
STRONG_AR_II = [427.7528, 434.8064, 442.6001, 437.0753, 448.1811,
                496.5080, 435.2205, 426.6527]


def main():
    rows = read_rows(SRC, 1)
    lines, seen = [], set()
    for r in rows[1:]:
        lam = num(r.get(0))
        sp = (r.get(1) or '').strip()
        if lam is None or not sp:
            continue
        key = round(lam, 4)
        if key in seen:
            continue
        seen.add(key)
        lines.append({'wavelength_nm': key, 'species': sp})

    bands = []
    brows = read_rows(SRC, 2)
    for r in brows[1:]:
        head = num(r.get(1))
        if head is None:
            continue
        bands.append({'head_nm': head, 'transition': (r.get(2) or '').strip(),
                      'family': (r.get(0) or '').strip()})

    sha = hashlib.sha256(open(SRC, 'rb').read()).hexdigest()
    payload = {
        'name': 'ar_al_n_reference',
        'version': '2026-11-12',
        'source': {
            'file': os.path.basename(SRC),
            'sha256': sha,
            'sheets': ['主表(扣本底+归一化,靶1基准)', 'N2相关峰专表'],
            'note': u'波长与指认逐条取自源表，未手工重录；NIST ASD 为原始出处',
        },
        'lines': lines,
        'bands': bands,
        'strong_ar_ii_nm': STRONG_AR_II,
        'counts': {'lines': len(lines), 'bands': len(bands)},
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print('wrote', OUT)
    print('lines', len(lines), 'bands', len(bands), 'sha', sha[:12])
    print('species:', sorted({l['species'] for l in lines}))
    print('first 5:', lines[:5])


if __name__ == '__main__':
    main()
