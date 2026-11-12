# -*- coding: utf-8 -*-
"""清单校验：缺文件 / 内容被改 / 多出文件，三类分开报。

用法：
    python verify_manifest.py                # 校验本目录
    python verify_manifest.py <目录>
    python verify_manifest.py --zip 包.zip    # 不下载、不解压也能校验

退出码：0 = 一致；2 = 有差异（缺/改/多任一）；1 = 用法或读取失败。
只用标准库，任何机器可直接跑。
"""
import argparse
import hashlib
import os
import sys
import zipfile

MANIFEST = 'MANIFEST.sha256'


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def read_manifest(text):
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        out[parts[1].lstrip('*').replace('\\', '/')] = parts[0].lower()
    return out


def check_dir(root):
    path = os.path.join(root, MANIFEST)
    if not os.path.exists(path):
        return None, ['缺少 %s' % MANIFEST]
    with open(path, 'r', encoding='utf-8') as f:
        expected = read_manifest(f.read())
    actual = {}
    for base, _dirs, files in os.walk(root):
        for name in files:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, root).replace('\\', '/')
            if rel == MANIFEST:
                continue
            with open(full, 'rb') as f:
                actual[rel] = sha256_bytes(f.read())
    return compare(expected, actual), []


def check_zip(path):
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if not n.endswith('/')]
        prefix = ''
        # 允许整包被套了一层目录
        tops = {n.split('/')[0] for n in names if '/' in n}
        if len(tops) == 1 and (MANIFEST not in names):
            cand = [n for n in names if n.endswith('/' + MANIFEST)]
            if cand:
                prefix = cand[0][:-len(MANIFEST)]
        man = prefix + MANIFEST
        if man not in names:
            return None, ['包内缺少 %s' % MANIFEST]
        expected = read_manifest(z.read(man).decode('utf-8'))
        actual = {}
        for n in names:
            if n == man:
                continue
            rel = n[len(prefix):] if prefix else n
            actual[rel] = sha256_bytes(z.read(n))
    return compare(expected, actual), []


def compare(expected, actual):
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(k for k in set(expected) & set(actual)
                     if expected[k] != actual[k])
    return {'total': len(expected), 'missing': missing,
            'changed': changed, 'extra': extra}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('target', nargs='?', default=None,
                    help='解包后的目录（默认：本脚本所在目录）')
    ap.add_argument('--zip', default=None, help='直接校验 zip 包')
    args = ap.parse_args(argv)
    try:
        if args.zip:
            result, errors = check_zip(args.zip)
            label = args.zip
        else:
            root = args.target or os.path.dirname(os.path.abspath(__file__))
            result, errors = check_dir(root)
            label = root
    except (OSError, zipfile.BadZipFile) as e:
        print('ERROR %s' % e)
        return 1
    if errors:
        for e in errors:
            print('ERROR %s' % e)
        return 1
    print('manifest: %d files expected' % result['total'])
    for key, title in (('missing', 'MISSING'), ('changed', 'CHANGED'),
                       ('extra', 'EXTRA')):
        for name in result[key]:
            print('%-8s %s' % (title, name))
    bad = len(result['missing']) + len(result['changed']) + len(result['extra'])
    print('-' * 60)
    print('%s: %s' % (label, 'OK (all files match)' if not bad
                      else '%d mismatch(es)' % bad))
    return 0 if not bad else 2


if __name__ == '__main__':
    sys.exit(main())
