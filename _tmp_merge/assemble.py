# -*- coding: utf-8 -*-
"""把 _tmp_merge\\ 下的分块拼成根目录的《光谱仪使用手册.md》。

★ 改手册的正确姿势：改 `00`~`03` 这些**分块**，然后跑本脚本重新拼。
  **不要直接改根目录的成品**——下次一拼就被覆盖（2026-09-29 踩过）。

分块来源：
  00_封面与导航.md   手写
  01_操作.md         由 merge_parts.py 从《光谱仪标准使用说明书.md》降级生成
  02_规格.md         由 merge_parts.py + prefix_spec.py 从《仪器软硬件规格总表.md》生成
  03_程序怎么用.md   手写

手工改完 01/02 后若想从源文档**重新生成**，先跑：
  python _tmp_merge\\merge_parts.py     # 降级合并（会覆盖 01/02）
  python _tmp_merge\\prefix_spec.py     # 给 02 的章节号加 A- 前缀
然后再跑本脚本。
"""
import io
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.path.join(BASE, '_tmp_merge')
OUT = os.path.join(BASE, '光谱仪使用手册.md')

PARTS = ['00_封面与导航.md', '01_操作.md', '02_规格.md', '03_程序怎么用.md']

sys.path.insert(0, TMP)
import figures  # noqa: E402


def inject(text, part_name):
    """把 figures.INJECT 里登记的插图插进指定位置。

    ★ 与 merge_parts.py 同样的坑：源码块里有 `# 1) 体检` 这种伪标题，
      找"下一个标题"时必须跟踪 ``` 围栏跳过，否则会插错位置。
    ★ 'tail' 要跳过 `####` 这类**更深层**的子节标题，只认同级或更高级的。
    """
    jobs = [j for j in figures.INJECT if j[0] == part_name]
    if not jobs:
        return text, 0

    lines = text.split('\n')
    # 先算出所有插入点（行号），再从后往前插，避免下标错位
    patches = []
    for _part, anchor, pos, blocks in jobs:
        try:
            a = lines.index(anchor)
        except ValueError:
            print('  [warn] 锚点没找到，跳过：%s' % anchor)
            continue
        if pos == 'head':
            patches.append((a + 1, blocks, 'head'))
            continue
        level = len(anchor) - len(anchor.lstrip('#'))
        end = len(lines)
        in_fence = False
        for i in range(a + 1, len(lines)):
            s = lines[i].lstrip()
            if s.startswith('```') or s.startswith('~~~'):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            if s.startswith('#') and (len(s) - len(s.lstrip('#'))) <= level:
                end = i
                break
        patches.append((end, blocks, 'tail'))

    if not patches:
        return text, 0

    for end, blocks, pos in sorted(patches, key=lambda x: -x[0]):
        chunk = []
        for title, key in blocks:
            caption, fname = figures.FIGURES[key][0], '%s.svg' % key
            if title:
                if pos == 'tail':
                    chunk.extend(['', '---', ''])   # 小节末尾：加分隔线
                else:
                    chunk.append('')                 # 标题正下方：不要分隔线
                chunk.append('**' + title.lstrip('*').rstrip('*') + '**')
                chunk.append('')
            else:
                chunk.append('')                     # 无小标题（图自己够清楚）
            # md 里引用独立 SVG 文件（Typora / Obsidian / 浏览器插件都能显示）；
            # HTML 版会把同一份 SVG 内联进去，保证单文件可分发。
            chunk.append('![%s](图示/%s)' % (caption, fname))
            chunk.append('')
        # 末尾块自带空行，去掉最后一个多余空行，避免连续两个空行
        if chunk and chunk[-1] == '':
            chunk.pop()
        lines[end:end] = chunk
    return '\n'.join(lines), len(patches)


def main():
    chunks = []
    n_fig = 0
    for name in PARTS:
        p = os.path.join(TMP, name)
        if not os.path.isfile(p):
            print('[FAIL] 缺分块：%s' % p)
            return 1
        with io.open(p, encoding='utf-8') as f:
            body = f.read().rstrip()
        body, n = inject(body, name)
        n_fig += n
        chunks.append(body + '\n')
        print('  拼入 %-22s %5d 行（插图 %d 处）' % (name, body.count('\n'), n))

    # ---- 落盘所有 SVG 图（md 引用它们，HTML 内联它们）----
    fig_dir = os.path.join(BASE, '图示')
    figures.build_all(fig_dir)
    print('  图示 %d 张 -> %s' % (len(figures.FIGURES), fig_dir))

    text = '\n---\n\n'.join(chunks)
    with io.open(OUT, 'w', encoding='utf-8') as f:
        f.write(text)

    # 复核：两大部分都要在，且规格部分的章节号都带 A- 前缀
    n_a = len([l for l in text.split('\n') if l.startswith('### A-')])
    ok = ('## 第一部分 · 操作规程' in text
          and '## 第二部分 · 硬件规格' in text
          and '## 第三部分 · 软件（控制台程序）怎么用' in text
          and n_a == 10)
    print('\n成品：%s' % OUT)
    print('  总行数 %d ／ 规格章节 A-1..A-10：%d 个 ／ 插图注入 %d 处 ／ 结构完整：%s'
          % (text.count('\n'), n_a, n_fig, '是' if ok else '★否★'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
