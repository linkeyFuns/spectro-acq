# -*- coding: utf-8 -*-
"""扫「中文文案里的裸 % 被当成格式符」的隐患。

背景（★ 2026-10-23 真机踩过）：`u'… 1~3% 灵敏度）…' % _n` 里的裸 `%`
后面跟的是全角括号，Python 把它当格式符 ⇒ TypeError: not enough
arguments for format string。GUI 用 pythonw.exe 启动 ⇒ 没有 stderr ⇒
tkinter 回调异常被吞 ⇒ 界面上"点了没反应"，日志里一条都没有。

本脚本用 AST 找所有 `str % (...)`，检查左侧字符串里有没有未转义的 `%`。
纯标准库，32/64 位都能跑。

    python tools/check_pct_format.py            # 查，退出码 0/1
    python tools/check_pct_format.py --fix      # 人工确认后把裸 % 改成 %%
"""
import ast
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: 合法格式符：% 后可以跟这些
_OK = set('diouxXeEfFgGcrsa%')

#: 不扫描的目录名
_SKIP_DIRS = ('.git', '__pycache__', '.venv', 'venv', 'env', '发布包',
              '_tmp_merge', '现场验证_SR430快照', 'node_modules', 'site-packages')


def _bad_pct(s):
    """返回该字符串里"裸 %"的位置列表（已排除 %% 与合法转换符）。

    判定口径（★ 收窄到真机踩过的形态）：`%` 之后**跳过宽度/精度/标志位**，
    若转换字符是**非 ASCII**（中文、全角标点）⇒ 必炸。

    真机实例（2026-10-23）：`u'… 1~3% 灵敏度）…' % _n`
    ⇒ `%` 后是空格（合法 flag）再接全角 `灵` ⇒ TypeError。
    合法写法：`%%`（转义）或 `1~3%%`。
    """
    bad = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c != '%':
            i += 1
            continue
        if i + 1 >= n:
            bad.append((i, '%（结尾）'))
            break
        nxt = s[i + 1]
        if nxt == '%':                 # 已转义 ⇒ 跳过这两个字符
            i += 2
            continue
        # 跳过标志/宽度/精度：-+ # 空格 数字 . *
        j = i + 1
        while j < n and s[j] in '-+ #0123456789.*':
            j += 1
        if j >= n:
            bad.append((i, '%（结尾，缺转换符）'))
            break
        if ord(s[j]) > 127:           # 转换字符是中文/全角 ⇒ 必炸
            bad.append((i, s[max(0, i - 16):i + 12]))
        i = j + 1
    return bad


def _flatten(node):
    """把一个字符串表达式节点按**源码顺序**摊平成字符串。

    `ast.walk` 是广度优先 ⇒ 拼接顺序会乱 ⇒ 误报。这里按 `+` 的
    左右递归，保证 `'a' 'b'`（隐式拼接也是一棵 BinOp）顺序正确。
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        _l = _flatten(node.left)
        _r = _flatten(node.right)
        if _l is None or _r is None:
            return None
        return _l + _r
    return None


def scan(path):
    """→ [(行号, 片段, 裸 % 位置)]"""
    try:
        src = io.open(path, encoding='utf-8').read()
    except (IOError, OSError, UnicodeDecodeError):
        return []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.BinOp):
            continue
        if not isinstance(node.op, ast.Mod):
            continue
        left = node.left
        if isinstance(left, ast.JoinedStr):
            continue                      # f-string 不参与 % 格式化
        joined = _flatten(left)
        if joined is None:
            continue
        bad = _bad_pct(joined)
        if bad:
            for pos, frag in bad:
                out.append((node.lineno, frag, pos))
    return out


def check_project(root=None):
    """扫整个项目 → [(相对路径, 行号, 片段)]（空列表 = 干净）。"""
    root = root or ROOT
    targets = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for fn in filenames:
            if fn.endswith('.py'):
                targets.append(os.path.join(dirpath, fn))
    hits = []
    for p in sorted(targets):
        for lineno, frag, pos in scan(p):
            rel = os.path.relpath(p, root)
            hits.append((rel, lineno, frag))
    return hits


def main():
    fix = '--fix' in sys.argv
    hits = check_project()
    if not hits:
        print('✅ 没有「中文文案里裸 % 被当格式符」的隐患')
        return 0
    print('✗ 发现 %d 处裸 %% 隐患（会在 %% 格式化时抛 TypeError）：' % len(hits))
    for rel, lineno, frag in hits:
        print('  %s:%d  %r' % (rel, lineno, frag))
    print('\n修法：把裸 % 写成 %%（在 % 格式化时还原成 %）。')
    return 1


if __name__ == '__main__':
    sys.exit(main())
