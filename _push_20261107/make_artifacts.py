# -*- coding: utf-8 -*-
"""生成推送产物：update.zip（整包）/ boot.zip（纯 ASCII 引导）+ SHA256。"""
import hashlib
import os
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
SRC = os.path.join(BASE, '发布包', 'SpectroConsole')


def make_zip(out, rel_files):
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for rel in rel_files:
            z.write(os.path.join(SRC, rel), rel)
    return os.path.getsize(out)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


all_rel = []
for dp, dn, fn in os.walk(SRC):
    for n in fn:
        all_rel.append(os.path.relpath(os.path.join(dp, n), SRC)
                       .replace('\\', '/'))
all_rel.sort()
boot_rel = [r for r in all_rel if r.startswith('py32/')]
for r in boot_rel:
    r.encode('ascii')  # 引导包必须纯 ASCII，.NET 4.5 才解得动

n1 = make_zip(os.path.join(HERE, 'update.zip'), all_rel)
n2 = make_zip(os.path.join(HERE, 'boot.zip'), boot_rel)
for name in ('update.zip', 'boot.zip'):
    p = os.path.join(HERE, name)
    with open(p + '.sha256', 'w', encoding='ascii') as f:
        f.write('%s  %s\n' % (sha256(p), name))
print('update.zip: %d files, %.1f MB' % (len(all_rel), n1 / 1e6))
print('boot.zip  : %d files, %.1f MB' % (len(boot_rel), n2 / 1e6))
print('sha256 update.zip:', sha256(os.path.join(HERE, 'update.zip')))
