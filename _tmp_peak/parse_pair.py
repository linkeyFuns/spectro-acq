# -*- coding: utf-8 -*-
"""解析本轮粘贴的两列数据（表头 3 / 3_1），输出统计与 CSV。"""
import re, csv
t = open("pair_msg.txt", encoding="utf-8").read()
m = re.search(r"<long_text_quote>(.*?)</long_text_quote>", t, re.S)
if not m:
    raise SystemExit("no long_text_quote")
body = m.group(1)
lines = body.strip().splitlines()
print("total lines:", len(lines))
print("first 3:", [repr(x) for x in lines[:3]])
print("last 3:", [repr(x) for x in lines[-3:]])

rows = []
bad = []
for i, ln in enumerate(lines, 1):
    parts = ln.split("\t")
    if len(parts) != 2:
        parts = ln.split()
    if len(parts) != 2:
        bad.append((i, ln))
        continue
    try:
        a, b = float(parts[0]), float(parts[1])
        rows.append((a, b))
    except ValueError:
        bad.append((i, ln))

print("parsed data rows:", len(rows), "bad:", len(bad))
if bad[:5]:
    print("bad samples:", bad[:5])
print("head:", rows[:3])
print("tail:", rows[-3:])
print("col1 min/max:", min(r[0] for r in rows), max(r[0] for r in rows))
print("col2 min/max:", min(r[1] for r in rows), max(r[1] for r in rows))
print("col1 has 182616.7?", any(abs(r[0]-182616.7)<0.1 for r in rows),
      "col2?", any(abs(r[1]-182616.7)<0.1 for r in rows))

with open("pair_raw.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["3", "3_1"])
    w.writerows(rows)
print("saved pair_raw.csv")
