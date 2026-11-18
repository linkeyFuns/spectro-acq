# -*- coding: utf-8 -*-
import re, csv
t = open("pair_msg.txt", encoding="utf-8").read()
body = re.search(r"<long_text_quote>(.*?)</long_text_quote>", t, re.S).group(1)
lines = body.strip().splitlines()
# 首行是表头 "3\t3_1"，丢弃
head = lines[0]
rows = []
for ln in lines[1:]:
    a, b = ln.split("\t")
    rows.append((float(a), float(b)))
print("header:", repr(head), "data rows:", len(rows))
print("first:", rows[:2], "last:", rows[-2:])
print("col1 min/max", min(r[0] for r in rows), max(r[0] for r in rows))
print("col2 min/max", min(r[1] for r in rows), max(r[1] for r in rows))

# 波长网格 350.0 + 0.1*i
with open("pair_wl.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["wl", "3", "3_1"])
    for i, (a, b) in enumerate(rows):
        w.writerow([round(350.0 + 0.1*i, 1), a, b])
print("saved pair_wl.csv; last wl =", round(350.0+0.1*(len(rows)-1),1))

# 与上次粘贴的三靶表比对
import os
p = "pasted_3targets.csv"
if os.path.exists(p):
    d = list(csv.reader(open(p, encoding="utf-8-sig")))
    print("pasted_3targets header:", d[0], "rows:", len(d)-1)
    # 找靶3列
    hdr = d[0]
    print("hdr:", hdr)
    try:
        j = hdr.index("3")
    except ValueError:
        j = 3
    old3 = [float(r[j]) for r in d[1:] if len(r) > j]
    print("old col3 rows:", len(old3), "head:", old3[:3], "max:", max(old3))
    n = min(len(old3), len(rows))
    diff = [abs(old3[i]-rows[i][0]) for i in range(n)]
    print("col1 vs old靶3: n=", n, "exact match=", sum(x==0 for x in diff),
          "maxdiff=", max(diff), "median ratio=",
          __import__("statistics").median([rows[i][0]/old3[i] for i in range(n) if old3[i]>0]))
    # 波长列
    wlold = [float(r[0]) for r in d[1:] if len(r) > j]
    print("old wl head/tail:", wlold[:2], wlold[-2:])
else:
    print("pasted_3targets.csv NOT FOUND")
