# -*- coding: utf-8 -*-
"""受限目录浏览：只允许在 `--root` 子树内看目录。

为什么需要它：浏览器拿不到本地文件的真实路径，而"把几十 MB 的原始谱上传到
本机服务再落盘"等于平白复制一份。服务本来就在本机跑，直接 listdir 就行。

安全边界只有一条，但必须做对：**realpath 前缀校验**。字符串前缀比较挡不住
`..\\..\\Windows`，也挡不住指向树外的符号链接；先 realpath 再比，两者一起解决。
"""
import os

# 只是浏览列表的筛选提示（免得目录里几百个无关文件淹没有效项），
# **不是解析白名单**：能不能解析由 Pipeline 的内容嗅探决定，扩展名不对也可能
# 被认出来，反之扩展名像也可能解析失败。界面留了"显示全部"就是这个原因。
BROWSE_EXTS = {
    '.csv', '.txt', '.dat', '.tsv', '.prn', '.asc', '.xlsx', '.xls',
    '.json', '.spc', '.spe', '.chi', '.uxd',
}


def inside(path, root):
    """`path` 是否在 `root` 子树内（都先 realpath）。"""
    p = os.path.realpath(path)
    r = os.path.realpath(root)
    if os.path.normcase(p) == os.path.normcase(r):
        return True
    return os.path.normcase(p).startswith(os.path.normcase(r) + os.sep)


def _count_files(path):
    n = 0
    try:
        for name in os.listdir(path):
            if os.path.splitext(name)[1].lower() in BROWSE_EXTS:
                n += 1
    except OSError:
        return 0
    return n


def list_dir(root, target=None, show_all=False, limit=800):
    """列出目录内容。越界抛 PermissionError，由调用方转 403。"""
    root_abs = os.path.realpath(root)
    cur = os.path.realpath(target or root_abs)
    if not os.path.isdir(cur):
        raise FileNotFoundError('目录不存在：%s' % target)
    if not inside(cur, root_abs):
        raise PermissionError('超出允许浏览的根目录')

    dirs, files = [], []
    try:
        names = sorted(os.listdir(cur), key=lambda s: s.lower())
    except OSError as e:
        raise OSError('无法读取目录：%s' % e)
    for name in names:
        if name.startswith('.') or name.startswith('__'):
            continue
        full = os.path.join(cur, name)
        try:
            if os.path.isdir(full):
                dirs.append({'name': name, 'path': full,
                             'n_files': _count_files(full)})
            elif os.path.isfile(full):
                ext = os.path.splitext(name)[1].lower()
                if not show_all and ext not in BROWSE_EXTS:
                    continue
                files.append({'name': name, 'path': full,
                              'size': os.path.getsize(full), 'ext': ext})
        except OSError:
            continue

    parent = os.path.dirname(cur)
    return {
        'root': root_abs,
        'dir': cur,
        'parent': parent if inside(parent, root_abs) else None,
        'dirs': dirs[:limit],
        'files': files[:limit],
        'truncated': len(dirs) + len(files) > limit,
        'show_all': bool(show_all),
    }
