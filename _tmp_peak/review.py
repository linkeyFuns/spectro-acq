# -*- coding: utf-8 -*-
import csv
import json
from pathlib import Path
import numpy as np

OUT = Path(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_tmp_peak")
res = json.load(open(OUT / "result.json", encoding="utf-8"))
rows = res["rows"]
print("rows", len(rows), "offset", round(res["offset"], 4))
print("ref   sp               wF   I_F      wN   I_N     dWl  dRef resid  detF detN")
for r in rows:
    print(f'{r["ref"]:8.4f} {r["sp"][:16]:16s} {r["wf"]:5.1f} {r["wf_raw"]:9.1f} '
          f'{r["wn"]:5.1f} {r["wn_raw"]:9.1f} {r["d_between"]:+5.1f} {r["d_ref"]:+6.3f} '
          f'{r["resid"]:+6.3f}  {int(r["wf_det"])}    {int(r["wn_det"])}')

resid = np.array([r["resid"] for r in rows])
db = np.array([r["d_between"] for r in rows])
print("\nresid median", round(float(np.median(resid)), 3),
      "MAD", round(float(1.4826 * np.median(np.abs(resid - np.median(resid)))), 3),
      "range", round(resid.min(), 3), round(resid.max(), 3))
from collections import Counter
cnt = Counter(round(float(v), 1) for v in db)
print("between-target dWl distribution:", dict(sorted(cnt.items())),
      " max|dWl| =", round(float(np.max(np.abs(db))), 1))
print("detected both =", sum(1 for r in rows if r["wf_det"] and r["wn_det"]),
      " First only =", sum(1 for r in rows if r["wf_det"] and not r["wn_det"]),
      " New only =", sum(1 for r in rows if not r["wf_det"] and r["wn_det"]))
print("sigma:", {k: round(v, 1) for k, v in res["sigmas"].items()})
print("skipped (missing 450-490):", len(res["skipped"]))
print("  ", [(round(w, 2), s) for w, s in res["skipped"]])
print("unassigned:", res["unassigned"])
print("summary:", res["summary"])
