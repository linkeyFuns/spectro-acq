# -*- coding: utf-8 -*-
"""在设备说明书 PDF 里检索官方订货号（SR-OPT- / ME-OPT- / ACC- / LK- / ME-SLT- 等）并打印上下文。

用途：找齐配件时，需要"官方叫什么、订货号是多少"，直接从原厂 PDF 里捞出，避免凭记忆猜。
"""
import re
import sys
from pathlib import Path

import pymupdf

DOCS = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\设备说明书")
PAT = re.compile(r"\b(?:SR|ME|ACC|LK|FC|SH)[-–][A-Z0-9][A-Z0-9\-]{3,}", re.I)
KEY = re.compile(
    r"(fibre|fiber|SMA|FC\b|adapter|adaptor|connector|collector|collimator|"
    r"alignment|laser|slit|ferrule|bundle)",
    re.I,
)


def main():
    for pdf in sorted(DOCS.glob("*.pdf")):
        doc = pymupdf.open(pdf)
        print("=" * 96)
        print(f"■ {pdf.name}  （{doc.page_count} 页）")
        seen = set()
        for i in range(doc.page_count):
            txt = doc[i].get_text()
            for line in txt.splitlines():
                s = " ".join(line.split())
                if len(s) < 4:
                    continue
                codes = PAT.findall(s)
                if codes and KEY.search(s):
                    tag = (i + 1, s[:160])
                    if tag in seen:
                        continue
                    seen.add(tag)
                    print(f"  p{i + 1:>3} | {s[:160]}")
        if not seen:
            print("  （无匹配）")
        doc.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
