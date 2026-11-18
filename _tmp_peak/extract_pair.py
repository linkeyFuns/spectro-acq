# -*- coding: utf-8 -*-
"""从 transcript 里精确提取本次用户粘贴的两列数据（表头 3 / 3_1）。"""
import json, glob, os, re

ROOT = r"C:\Users\15418\.workbuddy\projects\c-Users-15418-WorkBuddy-2026-09-09-10-02-24"
fs = sorted(glob.glob(os.path.join(ROOT, "*.jsonl")), key=os.path.getmtime, reverse=True)

found = []
for f in fs:
    with open(f, "r", encoding="utf-8", errors="replace") as fh:
        for ln, line in enumerate(fh, 1):
            if "3_1" not in line and "182616" not in line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            s = json.dumps(obj, ensure_ascii=False)
            # 找含 "3\t3_1" 或 "3 3_1" 的长文本块
            if "182616" in s or ("3_1" in s and "321.9" in s):
                found.append((f, ln, obj, s))

print("candidate lines:", len(found))
for f, ln, obj, s in found[:6]:
    print("---", os.path.basename(f), "line", ln, "len", len(s), "type", obj.get("type"))

# 取最新的一条，打印其用户文本片段
if found:
    f, ln, obj, s = found[0]
    msg = obj.get("message", obj)
    content = msg.get("content", "")
    if isinstance(content, list):
        texts = []
        for c in content:
            if isinstance(c, dict) and c.get("type") == "text":
                texts.append(c.get("text", ""))
            elif isinstance(c, str):
                texts.append(c)
        text = "\n".join(texts)
    else:
        text = str(content)
    print("=== TEXT len", len(text), "===")
    print(text[:400])
    print("...TAIL...")
    print(text[-300:])
    with open("pasted_pair_raw.txt", "w", encoding="utf-8") as out:
        out.write(text)
    print("saved pasted_pair_raw.txt")
