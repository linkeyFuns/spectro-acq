# -*- coding: utf-8 -*-
"""给《第二部分 · 硬件规格》的章节号加 A- 前缀。

原因：合并后第一部分（操作规程）与第二部分（硬件规格）都有"一、二、三…"，
同一个文档里出现两组"一、"会让交叉引用和口头沟通都乱。
规格部分的编号加 A- 前缀（A-1、A-2 …），操作规程部分编号保持原样
（因为外部文档引用的是"说明书 §七之二"，不能动）。
"""
import io
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = os.path.join(BASE, '_tmp_merge', '02_规格.md')

CN = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5,
      '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}


def main():
    with io.open(P, encoding='utf-8') as f:
        text = f.read()

    out = []
    n = 0
    in_fence = False
    for line in text.split('\n'):
        s = line.lstrip()
        if s.startswith('```') or s.startswith('~~~'):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        m = re.match(r'^###\s*([一二三四五六七八九十])、(.*)$', line)
        if m:
            n += 1
            out.append('### A-%d、%s' % (CN[m.group(1)], m.group(2)))
        else:
            out.append(line)

    with io.open(P, 'w', encoding='utf-8') as f:
        f.write('\n'.join(out))
    print('改写 %d 个章节号 → %s' % (n, P))
    return 0


if __name__ == '__main__':
    sys.exit(main())
