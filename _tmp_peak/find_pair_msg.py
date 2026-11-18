# -*- coding: utf-8 -*-
import json, glob, os
ROOT = r"C:\Users\15418\.workbuddy\projects\c-Users-15418-WorkBuddy-2026-09-09-10-02-24"
fs = sorted(glob.glob(os.path.join(ROOT, "*.jsonl")), key=os.path.getmtime, reverse=True)
for f in fs[:2]:
    L = open(f, encoding="utf-8", errors="replace").readlines()
    for i, line in enumerate(L, 1):
        try:
            o = json.loads(line)
        except Exception:
            continue
        if o.get("type") != "message" or o.get("role") != "user":
            continue
        c = o.get("content", "")
        if isinstance(c, list):
            t = "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
        else:
            t = str(c)
        if "3_1" in t and ("182616" in t or "321.9" in t):
            print("FILE", os.path.basename(f), "LINE", i, "TEXTLEN", len(t))
            print("HEAD:", repr(t[:120]))
            print("TAIL:", repr(t[-120:]))
            with open("pair_msg.txt", "w", encoding="utf-8") as out:
                out.write(t)
            print(">>> saved pair_msg.txt")
