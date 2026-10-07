# -*- coding: utf-8 -*-
"""从 Andor Mechelle 用户指南里把「收光镜 / 对准激光 / 光纤接口」相关页渲染成 PNG，
   便于人眼判读原厂是怎么装配的（文本抽取取不到图片里的装配关系）。

输出目录：_图纸/mechelle_pages/
"""
import re
import sys
from pathlib import Path

import pymupdf

PDF = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\设备说明书\Andor_Mechelle_用户指南_含ME-OPT-0007收光镜规格.pdf")
OUT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_图纸\mechelle_pages")
KEYS = [
    "Alignment Laser", "Alignment Module", "Collector/Collimator", "Collector",
    "Fibre Optics Connector", "Figure 8", "Fitted to", "SMA", "CC52",
]
DPI = 150


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(PDF)
    print(f"总页数: {doc.page_count}")
    hits = {}
    for i in range(doc.page_count):
        txt = doc[i].get_text()
        found = [k for k in KEYS if k.lower() in txt.lower()]
        if found:
            hits[i] = found
    print(f"命中页: {len(hits)}")
    for i, found in hits.items():
        print(f"\n--- p{i + 1}: {', '.join(found)}")
        # 打印该页含关键词的段落，便于我判断这一页讲什么
        for line in doc[i].get_text().splitlines():
            s = line.strip()
            if not s:
                continue
            if any(k.lower() in s.lower() for k in KEYS):
                print(f"     {s[:150]}")
        png = OUT / f"p{i + 1:03d}.png"
        doc[i].get_pixmap(dpi=DPI).save(png)
    print(f"\n已渲染 {len(hits)} 页 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
