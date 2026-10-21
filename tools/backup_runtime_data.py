# -*- coding: utf-8 -*-
"""把「不入 git 但丢了就没了」的现场数据镜像到 D 盘。

为什么需要它：2026-10-21 起，标定/基线/现场快照都被 .gitignore 挡在版本控制外
（它们不是源码，而且 git 回退会用旧标定盖掉现场实测）。git 镜像备份不再覆盖它们，
所以这边补一条通道。目标是**可重入**的：每次跑都是最新覆盖，不堆历史。

跑法（BACKUP_GIT.bat 的第 3 步就是这个）：
    py32\\python.exe tools\\backup_runtime_data.py
"""
import os
import shutil
import sys

# 本脚本从 bat 里调用，控制台代码页可能是 936 —— 遇到 ✓ 这类字符会直接
# UnicodeEncodeError 把备份打断（check_eol.py 就是这么崩的）。自己把 stdout
# 固定成 UTF-8 并要求"编码不了就替换"，绝不因为打印问题而中断真正的拷贝。
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except (AttributeError, ValueError):
    pass

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEST_ROOT = r'D:\spectro-git-backup\runtime-data'

# 根目录这几个是仪器实测出来的状态，换机/重装都要带上
LOOSE_FILES = [
    '波长标定.json',
    '暗本底基线.json',
    '暗本底扫描基线.csv',
    '光学条件.json',
    '操作日志.md',
]

# 整个目录镜像：现场验证的原始谱、wlcal 标定记录、图（4.7 MB 量级）
LOOSE_DIRS = [
    '现场验证_SR430快照',
]

# 明显是过程垃圾或可重建的，不占备份空间
SKIP_NAMES = {'__pycache__', '.spectro_lock.json', '.spectro_gui_lock.json'}


def human(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return '%.1f %s' % (n, unit)
        n /= 1024.0


def copy_file(src, dst_dir):
    if not os.path.isfile(src):
        return 0, False
    name = os.path.basename(src)
    if name in SKIP_NAMES:
        return 0, False
    if not os.path.isdir(dst_dir):
        os.makedirs(dst_dir)
    shutil.copy2(src, os.path.join(dst_dir, name))
    return os.path.getsize(src), True


def main():
    if not os.path.isdir(os.path.dirname(DEST_ROOT)):
        print(u'⚠ 目标盘不存在：%s（插了 D 盘再跑）' % os.path.dirname(DEST_ROOT))
        return 2

    total = 0
    copied = 0
    missing = []

    print(u'[根目录实测状态]')
    for name in LOOSE_FILES:
        n, ok = copy_file(os.path.join(BASE, name), DEST_ROOT)
        if ok:
            print(u'  ✓ %-22s %s' % (name, human(n)))
            total += n
            copied += 1
        else:
            missing.append(name)

    print(u'')
    print(u'[现场数据目录]')
    for name in LOOSE_DIRS:
        src_dir = os.path.join(BASE, name)
        if not os.path.isdir(src_dir):
            missing.append(name + '/')
            continue
        dst_dir = os.path.join(DEST_ROOT, name)
        sub_total = 0
        sub_count = 0
        for root, dirs, files in os.walk(src_dir):
            dirs[:] = [d for d in dirs if d not in SKIP_NAMES]
            rel = os.path.relpath(root, src_dir)
            target = dst_dir if rel == '.' else os.path.join(dst_dir, rel)
            for f in files:
                n, ok = copy_file(os.path.join(root, f), target)
                if ok:
                    sub_total += n
                    sub_count += 1
        print(u'  ✓ %-22s %d 个文件 %s' % (name + '/', sub_count, human(sub_total)))
        total += sub_total
        copied += sub_count

    print(u'')
    print(u'—— 合计 %d 个文件 %s → %s' % (copied, human(total), DEST_ROOT))
    if missing:
        print(u'⚠ 这些在开发机上不存在（没测过 / 已改名，需人工确认）：')
        for m in missing:
            print(u'   · %s' % m)
    return 0


if __name__ == '__main__':
    sys.exit(main())
