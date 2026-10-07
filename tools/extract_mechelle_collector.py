# -*- coding: utf-8 -*-
"""从 Andor Mechelle 用户指南里抽出与收光镜（ME-OPT-0007 Collector/Collimator）相关的段落。"""
import sys

try:
    import fitz  # PyMuPDF
except ImportError:
    print('NO_PYMUPDF')
    sys.exit(0)

PATH = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\设备说明书\Andor_Mechelle_用户指南_含ME-OPT-0007收光镜规格.pdf'
KEYS = ('Collector', 'Collimator', 'ME-OPT-0007', 'Alignment Laser', 'CC52',
        'ME-OPT-0009', 'Laser Module', 'Fitted', 'adapter', '3V', 'fibre coupler',
        'Laser Aperture', 'fibre is disconnected')

doc = fitz.open(PATH)
print('总页数:', doc.page_count)
for i, page in enumerate(doc):
    t = page.get_text()
    if any(k in t for k in KEYS):
        print('\n===== page %d =====' % (i + 1))
        print(t.strip()[:1800])
doc.close()
