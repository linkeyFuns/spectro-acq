import csv

def load(p):
    d = {}
    with open(p, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            try:
                wl = round(float(r['波长']),1)
                d[wl] = (float(r['靶1']), float(r['靶2']), float(r['靶3']))
            except: pass
    return d

disk = load(r"C:/Users/15418/WorkBuddy/2026-09-09-10-02-24/_tmp_peak/Sheet1_3targets.csv")
paste = load(r"C:/Users/15418/WorkBuddy/2026-09-09-10-02-24/_tmp_peak/pasted_3targets.csv")

print("disk wl range:", min(disk), max(disk), "n=", len(disk))
print("paste wl range:", min(paste), max(paste), "n=", len(paste))

common = sorted(set(disk) & set(paste))
print("common wl count:", len(common))

import statistics
for idx, name in [(0,'靶1'),(1,'靶2'),(2,'靶3')]:
    ratios = []
    maxdiff = 0
    for wl in common:
        a = disk[wl][idx]; b = paste[wl][idx]
        if a != 0:
            ratios.append(b/a)
            maxdiff = max(maxdiff, abs(b-a))
    med = statistics.median(ratios)
    print(f"{name}: median(paste/disk)={med:.4f}  max|diff|={maxdiff:.1f}  minratio={min(ratios):.3f} maxratio={max(ratios):.3f}")

# look at disk 450-500 segment: are there real values or blanks/zeros?
print("\n=== disk 450-500 sample ===")
ks = sorted(disk)
for wl in ks:
    if 449.5 <= wl <= 500.5:
        print(wl, disk[wl])
        if wl > 492: break
