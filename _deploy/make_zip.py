# 把发布包打成 final.zip（用 py32 的 zipfile，Unicode 文件名安全）
import os, zipfile, sys

BASE = r'C:/Users/15418/WorkBuddy/2026-09-09-10-02-24'
SRC = os.path.join(BASE, r'发布包\SpectroConsole')
DST = os.path.join(BASE, r'_deploy\final.zip')

if os.path.exists(DST):
    os.remove(DST)
os.makedirs(os.path.dirname(DST), exist_ok=True)

n = 0
with zipfile.ZipFile(DST, 'w', zipfile.ZIP_DEFLATED) as z:
    for root, _, files in os.walk(SRC):
        for f in files:
            fp = os.path.join(root, f)
            arc = os.path.relpath(fp, SRC)
            z.write(fp, arc)
            n += 1
print('zipped %d files -> %s (%.1f MB)' % (n, DST, os.path.getsize(DST) / 1e6))
