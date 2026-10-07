# -*- coding: utf-8 -*-
"""通用：把指定 PDF 的指定页渲染成 PNG（人眼判读图表/装配图用）。

用法：
    python tools/render_pdf_pages.py "<pdf路径>" <页码...> [--dpi 150]
页码从 1 开始。输出到 _图纸/<pdf名>/
"""
import sys
from pathlib import Path

import pymupdf


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    pdf = Path(argv[1])
    dpi = 150
    pages = []
    i = 2
    while i < len(argv):
        if argv[i] == "--dpi":
            dpi = int(argv[i + 1])
            i += 2
            continue
        pages.append(int(argv[i]))
        i += 1
    out = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_图纸") / pdf.stem
    out.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(pdf)
    for p in pages:
        idx = p - 1
        if not (0 <= idx < doc.page_count):
            print(f"[跳过] p{p} 超出范围（共 {doc.page_count} 页）")
            continue
        dst = out / f"p{p:03d}.png"
        doc[idx].get_pixmap(dpi=dpi).save(dst)
        print(f"已渲染 p{p} → {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
