# -*- coding: utf-8 -*-
import json, glob, os
ROOT = r"C:\Users\15418\.workbuddy\projects\c-Users-15418-WorkBuddy-2026-09-09-10-02-24"
fs = sorted(glob.glob(os.path.join(ROOT, "*.jsonl")), key=os.path.getmtime, reverse=True)
print("newest 5:")
for f in fs[:5]:
    print(" ", os.path.basename(f), os.path.getmtime(f), round(os.path.getsize(f)/1e6,2), "MB")

f = fs[0]
lines = open(f, "r", encoding="utf-8", errors="replace").readlines()
print("total lines", len(lines))
# 打印最后 12 条 user 消息概览
cnt = 0
for i in range(len(lines)-1, -1, -1):
    try:
        o = json.loads(lines[i])
    except Exception:
        continue
    role = o.get("type") or o.get("role") or ""
    m = o.get("message", {})
    if isinstance(m, dict):
        r2 = m.get("role", "")
    else:
        r2 = ""
    s = json.dumps(o, ensure_ascii=False)
    if r2 == "user" or role == "user":
        cnt += 1
        print("LINE", i+1, "role", r2 or role, "len", len(s), "has3_1", "3_1" in s, "has182616", "182616" in s)
        print("   head:", s[:180].replace("\\n", " "))
        if cnt >= 8:
            break
