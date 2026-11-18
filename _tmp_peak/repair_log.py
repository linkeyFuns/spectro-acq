# -*- coding: utf-8 -*-
"""修复日志里被 shell 命令替换吃掉的反引号内容（只做定点替换，不重写全文）。"""
from pathlib import Path

P = Path(r"C:/Users/15418/WorkBuddy/2026-09-09-10-02-24/.workbuddy/memory/2026-11-12.md")
t = P.read_text(encoding="utf-8")

FIX = [
    ("基线正确做法（唯一实现 \\）", "基线正确做法（唯一实现 `_tmp_peak/reprocess_v5.py`）"),
    ("交付：桌面 \\ 新增 sheet **\\**",
     "交付：桌面 `波长测定数据汇总.xlsx` 新增 sheet **`减基线并缩放_修正口径`**"),
    ("旧版 sheet \\ 均保留未动", "旧版 sheet `减基线并缩放_3_1基准` 均保留未动"),
    ("edsdk 的 \\ **总单元格", "edsdk 的 `sheet_set_range_value_by_csv` **总单元格"),
    ("须先 \\ 扩容", "须先 `sheet_insert_dimension(dimension_type=row,index=200,count=810,direction=after)` 扩容"),
]

for old, new in FIX:
    n = t.count(old)
    if n == 0:
        print("NOT FOUND:", repr(old[:40]))
        continue
    t = t.replace(old, new)
    print(f"fixed x{n}: {old[:34]}")

P.write_text(t, encoding="utf-8")
print("done")
