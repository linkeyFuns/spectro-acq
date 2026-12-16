# -*- coding: utf-8 -*-
"""版本三处同步守卫（审查 P1-05）：VERSION / CHANGELOG / 内部变更史。

为什么需要
----------
`VERSION` 第一行是机读版本，人读版本分散在 `CHANGELOG.md`（使用者）与
`docs/archive/内部变更史.md`（重构细节）。以前只靠"改版本号时记得同步"，
三处走散不会有任何脚本报警。本脚本把这件事变成 SELFTEST / CI 的一 step。

判据（只读，不改文件）：
  1. `VERSION` 第一行必须像 `1.23.0-rc37`（正式版 `1.23.0` 也合法）；
  2. `CHANGELOG.md` 最上方 `## [x.y.z...]` 标题的号码要等于它；
  3. `docs/archive/内部变更史.md` 最上方 `x.y.z...（` 条目号要等于它。

退出码：0 = 一致；1 = 不一致或读不到。
"""
import io
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VER_RE = re.compile(r'^\d+\.\d+\.\d+(?:-rc\d+)?$')


def _read(rel):
    p = os.path.join(BASE, rel)
    if not os.path.isfile(p):
        return None
    return io.open(p, encoding='utf-8').read()


def _ver():
    s = _read('VERSION')
    if s is None:
        return None, 'VERSION 读不到'
    first = s.splitlines()[0].strip() if s.splitlines() else ''
    if not VER_RE.match(first):
        return None, 'VERSION 首行不是版本号：%r' % first
    return first, None


def _changelog():
    s = _read('CHANGELOG.md')
    if s is None:
        return None, 'CHANGELOG.md 读不到'
    m = re.search(r'^##\s+\[([^\]]+)\]', s, re.M)
    if not m:
        return None, 'CHANGELOG.md 找不到最新版本标题'
    return m.group(1).strip(), None


def _history():
    s = _read('docs/archive/内部变更史.md')
    if s is None:
        return None, '内部变更史读不到'
    m = re.search(r'^(\d+\.\d+\.\d+(?:-rc\d+)?)\s*[（(]', s, re.M)
    if not m:
        return None, '内部变更史找不到最新版本条目'
    return m.group(1), None


def main():
    v, err = _ver()
    checks = [('VERSION', v, err)]
    for rel, fn in (('CHANGELOG.md', _changelog),
                    ('docs/archive/内部变更史.md', _history)):
        got, e = fn()
        checks.append((rel, got, e))

    print('=' * 64)
    print('版本三处同步检查')
    for rel, got, e in checks:
        print('  %-32s %s' % (rel, e if e else got))
    print('=' * 64)
    bad = [e for _r, _g, e in checks if e]
    vals = [g for _r, g, _e in checks if g]
    if not bad and len(set(vals)) == 1:
        print(' ✓ 三处一致：%s' % vals[0])
        return 0
    if not bad:
        print(' ✗ 版本号不一致：%s' % ' / '.join(vals))
        return 1
    print(' ✗ 检查失败：%s' % '；'.join(bad))
    return 1


if __name__ == '__main__':
    sys.exit(main())
