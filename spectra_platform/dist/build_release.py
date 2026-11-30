# -*- coding: utf-8 -*-
"""打包：白名单收录 → 写清单 → 出 zip。

原则（与采集端 tools/build_dist.py 同一套教训）：
  - **白名单**收录，不是"拷整个目录再排除"——env/、__pycache__、临时产物绝不该进包；
  - 清单先于压缩：包内每一字节都能被 verify_manifest.py 复核；
  - 包里每个脚本都必须能在干净机器上跑通（缺文件的脚本宁可不放）。

用法：
    python dist/build_release.py            # 打包到 dist/out/
    python dist/build_release.py --no-zip   # 只生成目录（便于检查内容）
"""
import argparse
import hashlib
import os
import shutil
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
OUT_DIR = os.path.join(HERE, 'out')

# 白名单：目录 -> 扩展名过滤（None 表示全部）
INCLUDE_DIRS = {
    'spectra_core': '.py',
    'spectra_ui': None,          # 界面层：含 static/ 下的 html/css/js（无外链）
    'adapters': '.py',
    'templates': '.json',
    'rules': '.json',
    'recipes': '.json',
    'reference': '.json',
    'plugins': '.py',
    'plot_styles': '.json',
}
INCLUDE_FILES = [
    ('dist/selftest.py', 'selftest.py'),
    ('dist/verify_manifest.py', 'verify_manifest.py'),
    ('dist/install_app.py', 'install_app.py'),
    ('requirements.lock.txt', 'requirements.lock.txt'),
    ('VERSION', 'VERSION'),
    ('docs/快速上手.md', 'START_HERE.md'),
    ('docs/分发与回退说明.md', '分发与回退说明.md'),
    ('docs/contract/不确定度语义_v1.md', 'contract/uncertainty-v1.md'),
    ('docs/contract/补录与备份_v1.md', 'contract/annotation-v1.md'),
    ('docs/contract/插件接口_v1.md', 'contract/plugin-v1.md'),
    ('docs/contract/暗谱伴随件_v1.md', 'contract/dark-v1.md'),
    ('docs/二次开发手册.md', '二次开发手册.md'),
    ('docs/术语与口径手册.md', '术语与口径手册.md'),
    ('CHANGELOG.md', 'CHANGELOG.md'),
    ('THIRD_PARTY_NOTICES.md', 'THIRD_PARTY_NOTICES.md'),
]
OPTIONAL_FILES = [('LICENSE', 'LICENSE')]
BIN_DIR = os.path.join(HERE, 'bin')
EVIDENCE = ['s1_acceptance_result.json', 's2_result.json',
            's2b_capability_result.json', 'p2_result.json', 'p3_result.json',
            'p4_result.json', 'p4b_result.json', 'p4c_result.json',
            'p5_result.json', 'p6_result.json', 'p7_result.json',
            'p8_result.json', 'p9_result.json', 'p10_result.json',
            'p11_result.json', 'p12_result.json', 'p13_result.json',
            'p14_result.json', 'p15_result.json', 'p16_result.json',
            'p17_result.json']


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


def read_version():
    path = os.path.join(PLATFORM, 'VERSION')
    with open(path, 'r', encoding='utf-8') as f:
        return f.readline().strip()


def collect():
    """返回 [(源绝对路径, 包内相对路径)]。缺必选文件直接报错，不静默少打。"""
    items, missing = [], []
    for top, ext in INCLUDE_DIRS.items():
        base = os.path.join(PLATFORM, top)
        if not os.path.isdir(base):
            missing.append(top + '/')
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d != '__pycache__')
            for name in sorted(files):
                if ext and not name.endswith(ext):
                    continue
                src = os.path.join(root, name)
                rel = os.path.relpath(src, PLATFORM).replace('\\', '/')
                items.append((src, rel))
    for src_rel, dst_rel in INCLUDE_FILES:
        src = os.path.join(PLATFORM, src_rel)
        if not os.path.exists(src):
            missing.append(src_rel)
            continue
        items.append((src, dst_rel))
    for src_rel, dst_rel in OPTIONAL_FILES:
        src = os.path.join(PLATFORM, src_rel)
        if not os.path.exists(src):
            src = os.path.join(os.path.dirname(PLATFORM), src_rel)
        if os.path.exists(src):
            items.append((src, dst_rel))
    if os.path.isdir(BIN_DIR):
        for name in sorted(os.listdir(BIN_DIR)):
            if name.lower().endswith('.bat'):
                items.append((os.path.join(BIN_DIR, name), 'bin/' + name))
    else:
        missing.append('dist/bin/')
    ev = os.path.join(PLATFORM, 'poc')
    for name in EVIDENCE:
        src = os.path.join(ev, name)
        if os.path.exists(src):
            items.append((src, 'evidence/' + name))
    whl = os.path.join(PLATFORM, 'wheelhouse')
    if os.path.isdir(whl):
        for name in sorted(os.listdir(whl)):
            if name.endswith('.whl'):
                items.append((os.path.join(whl, name), 'wheelhouse/' + name))
    if missing:
        raise SystemExit('缺少必选内容：\n  ' + '\n  '.join(missing))
    return items


def write_manifest(stage):
    rows = []
    for base, _dirs, files in os.walk(stage):
        for name in files:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, stage).replace('\\', '/')
            if rel == 'MANIFEST.sha256':
                continue
            rows.append((rel, sha256(full)))
    rows.sort()
    lines = ['# spectra platform release manifest',
             '# format: <sha256>  <path>   (verify: python verify_manifest.py)',
             '# generated: %s' % time.strftime('%Y-%m-%d %H:%M:%S')]
    lines += ['%s  %s' % (h, rel) for rel, h in rows]
    with open(os.path.join(stage, 'MANIFEST.sha256'), 'w',
              encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')
    return len(rows)


def make_zip(stage, zip_path):
    files = []
    for base, _dirs, names in os.walk(stage):
        for name in names:
            full = os.path.join(base, name)
            files.append((full, os.path.relpath(full, stage)
                          .replace('\\', '/').replace(os.sep, '/')))
    files.sort(key=lambda p: p[1])
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as z:
        for full, rel in files:
            info = zipfile.ZipInfo(rel)
            info.date_time = time.localtime(os.path.getmtime(full))[:6]
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(full, 'rb') as f:
                z.writestr(info, f.read())
    return zip_path


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--no-zip', action='store_true')
    ap.add_argument('--out', default=OUT_DIR)
    args = ap.parse_args(argv)

    version = read_version()
    stamp = time.strftime('%Y%m%d_%H%M')
    name = 'spectra_platform_%s_%s' % (version, stamp)
    stage = os.path.join(args.out, name)
    if os.path.isdir(stage):
        shutil.rmtree(stage)
    os.makedirs(stage)

    items = collect()
    for src, rel in items:
        dst = os.path.join(stage, rel.replace('/', os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)

    count = write_manifest(stage)
    total = sum(os.path.getsize(os.path.join(stage, rel))
                for _src, rel in items)
    print('版本 %s' % version)
    print('文件 %d 个（清单 %d 条），未压缩 %.1f MB'
          % (len(items), count, total / 1e6))
    for top in ('spectra_core', 'adapters', 'templates', 'rules', 'recipes',
                'reference', 'wheelhouse', 'bin', 'evidence'):
        n = sum(1 for _s, rel in items if rel.startswith(top + '/'))
        print('  %-14s %d' % (top + '/', n))
    print('  根文件        %d' % sum(1 for _s, rel in items if '/' not in rel))
    if args.no_zip:
        print('目录：%s' % stage)
        return 0

    zip_path = stage + '.zip'
    make_zip(stage, zip_path)
    size = os.path.getsize(zip_path)
    print('zip：%s（%.1f MB）' % (os.path.basename(zip_path), size / 1e6))
    print('zip sha256：%s' % sha256(zip_path))
    shutil.rmtree(stage)
    print('（已删中间目录，只留 zip；校验：python dist/verify_manifest.py --zip %s）'
          % os.path.basename(zip_path))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
