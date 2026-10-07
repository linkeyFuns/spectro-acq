# -*- coding: utf-8 -*-
"""临时探针：抽取 Mechelle 手册中与「光纤接口 / 转接口」相关的原文与图注。"""
import re
import pymupdf

PATHS = [
    r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\设备说明书\Andor_Mechelle_用户指南_含ME-OPT-0007收光镜规格.pdf',
    r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\设备说明书\Andor_光纤规格书_SR-OPT系列.pdf',
]

KEYS = re.compile(r'M8|1/4|SMA|FC\b|ST\b|ferrule|connector|adaptor|adapter|fibre output|Fitted|brass', re.I)

for path in PATHS:
    print('#' * 90)
    print('#', path.split('\\')[-1])
    doc = pymupdf.open(path)
    print('# 总页数:', doc.page_count)
    for i, page in enumerate(doc):
        t = page.get_text()
        if not t.strip():
            continue
        hits = [ln for ln in t.splitlines() if KEYS.search(ln)]
        if hits:
            print('\n===== p%d =====' % (i + 1))
            for ln in hits:
                print('  |', ln.strip())
    doc.close()
