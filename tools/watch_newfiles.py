# -*- coding: utf-8 -*-
"""
被动监视：原 LabVIEW 程序跑扫描时，它在往哪儿写文件、多久写一次、什么格式。

完全被动——不碰 GPIB、不碰 SR430、不碰单色仪，只读文件系统，绝对不会干扰原程序。

用法：
    py32\\python.exe -u tools\\watch_newfiles.py                       # 用内置默认目录
    py32\\python.exe -u tools\\watch_newfiles.py <目录1> [目录2 ...]   # 指定目录
    可选：--sec 1800（监视秒数，默认 1800）  --head 200（新文件打印前几字节）

默认目录（在 Python 里解析，因此能安全包含中文路径）：
    工作区\\LAB_work\\LAB\\2011andorSR430积分
    工作区\\LAB_src\\LAB\\2011andorSR430积分
    %USERPROFILE%\\Desktop
    %USERPROFILE%\\Documents

输出：新文件 / 被修改的文件，带时间戳、大小，并打印新文件开头若干字节。Ctrl+C 结束。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..'))

DEFAULT_DIRS = [
    os.path.join(ROOT, 'LAB_work', 'LAB', '2011andorSR430积分'),
    os.path.join(ROOT, 'LAB_src', 'LAB', '2011andorSR430积分'),
    os.path.join(os.path.expanduser('~'), 'Desktop'),
    os.path.join(os.path.expanduser('~'), 'Documents'),
]

SKIP_DIRS = {'$recycle.bin', 'system volume information', '.git', '__pycache__',
             'node_modules', 'appdata'}


def parse_args(argv):
    sec, head, roots = 1800, 200, []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--sec' and i + 1 < len(argv):
            i += 1
            sec = int(argv[i])
        elif a == '--head' and i + 1 < len(argv):
            i += 1
            head = int(argv[i])
        else:
            roots.append(a)
        i += 1
    return sec, head, roots


def snapshot(roots):
    seen = {}
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS]
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                try:
                    st = os.stat(p)
                    seen[p] = (st.st_mtime, st.st_size)
                except OSError:
                    pass
    return seen


def head_of(path, n):
    try:
        with open(path, 'rb') as f:
            raw = f.read(n)
        return raw.decode('utf-8', 'replace').replace('\r', '\\r').replace('\n', '\\n')
    except Exception as e:
        return '(读不到: %r)' % (e,)


def main():
    sec, head, roots = parse_args(sys.argv[1:])
    if not roots:
        roots = DEFAULT_DIRS

    print('=' * 74)
    print(' 被动文件监视（不碰仪器）')
    print(' 监视目录:')
    ok_roots = []
    for r in roots:
        mark = '' if os.path.isdir(r) else '   [不存在，跳过]'
        print('   %s%s' % (r, mark))
        if os.path.isdir(r):
            ok_roots.append(r)
    if not ok_roots:
        print('\n 没有任何可监视的目录 —— 请把原程序实际保存数据的目录作为参数传进来。')
        return 2
    print(' 时长上限 %d 秒，Ctrl+C 结束' % sec)
    print('=' * 74)

    base = snapshot(ok_roots)
    print(' 基线文件数: %d   开始监视 …\n' % len(base))
    t0 = time.time()
    try:
        while time.time() - t0 < sec:
            time.sleep(1.0)
            now = snapshot(ok_roots)
            for p, (mt, sz) in now.items():
                old = base.get(p)
                if old is None:
                    print('[+%7.2f s] 新文件  %s  (%d B)' % (time.time() - t0, p, sz))
                    print('           开头: %s' % head_of(p, head))
                elif mt != old[0] or sz != old[1]:
                    print('[+%7.2f s] 已改动  %s  (%d -> %d B)'
                          % (time.time() - t0, p, old[1], sz))
            base = now
    except KeyboardInterrupt:
        pass
    print('\n[结束] 共监视 %.1f 秒' % (time.time() - t0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
