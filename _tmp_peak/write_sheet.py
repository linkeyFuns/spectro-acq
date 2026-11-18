# -*- coding: utf-8 -*-
"""把 processed_v5.csv 分块写进工作簿新 sheet，并写参数栏与口径说明。"""
import csv
import json
import subprocess
import sys
from pathlib import Path

EDS = Path(r"C:/Users/15418/AppData/Local/Programs/WorkBuddyAI/resources/app.asar.unpacked/resources/plugins/workbuddy-builtin/skills/workbuddy-local-office-edit/edsdk.py")
PY = r"C:/Users/15418/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
FILE_ID = "C:/Users/15418/OneDrive/Desktop/波长测定数据汇总.xlsx"
SHEET_ID = "a8LtAH"
HERE = Path(__file__).parent


def call(tool, **kw):
    args = [PY, str(EDS), "call", tool]
    for k, v in kw.items():
        args.append(f"{k}={v}")
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (r.stdout or "") + (r.stderr or "")
    return out.strip()


# ---- 读 csv（去 BOM）
rows = []
with open(HERE / "processed_v5.csv", encoding="utf-8-sig", newline="") as f:
    for r in csv.reader(f):
        rows.append(r)
print("csv rows:", len(rows), "cols:", len(rows[0]))

# ---- 分块写入 A1 起，每块 200 行
CHUNK = 200
for i in range(0, len(rows), CHUNK):
    block = rows[i:i + CHUNK]
    buf = []
    for r in block:
        buf.append(",".join('""' if c == "" else c for c in r))
    data = "\n".join(buf)
    res = call("sheet_set_range_value_by_csv", file_id=FILE_ID, sheet_id=SHEET_ID,
               start_row=i, start_col=0, csv_data=data)
    print(f"chunk rows {i}-{i+len(block)-1}: {res[:120]}")
