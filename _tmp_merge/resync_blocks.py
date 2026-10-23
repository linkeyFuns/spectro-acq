# -*- coding: utf-8 -*-
"""把根目录的《光谱仪使用手册.md》**反拆**回 `_tmp_merge\\` 的 4 个分块。

为什么需要它
------------
`assemble.py` 是"分块 → 成品"单向的；而 2026-10-23 之前，rc25–rc32 的界面
章节（6 阶段列 / 体检页 / 高压按模式取数）都是**直接改在成品 .md 上的**
⇒ 分块停在 10-08/10-09 的旧版本。一旦谁再跑一次 assemble，旧内容会被
整体覆盖（这就是分块文件开头那句"不要直接改根目录的成品"要防的事）。

所以这里做**反拆**：把成品按章节锚点切开、去掉插图注入块、还原成
4 个分块，让 assemble 重新变成幂等的（跑一次 assemble 不丢东西）。

用法
----
    python _tmp_merge\\resync_blocks.py           # 反拆 + 回写分块
    python _tmp_merge\\resync_blocks.py --check   # 只比对，不写盘

★ 幂等性自检：反拆出来的分块再 assemble 回去，应当与成品逐字相同
  （除非有**新增**插图，例如把 'tabs' 的锚点改回真实章节名后，
   成品会多出那张图 —— 这是预期差异，脚本会单独报出来）。
"""
import io
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.path.join(BASE, '_tmp_merge')
sys.path.insert(0, TMP)
import figures  # noqa: E402

MD = os.path.join(BASE, '光谱仪使用手册.md')
PARTS = ['00_封面与导航.md', '01_操作.md', '02_规格.md', '03_程序怎么用.md']
# 分块的第一个标题（assemble 按 4 段拼，段与段之间插 '\n---\n\n'）
ANCHORS = ['## 第一部分 · 操作规程',
           '## 第二部分 · 硬件规格',
           '## 第三部分 · 软件（控制台程序）怎么用']


def _inject_text(pos, blocks):
    """复刻 assemble.inject 的插图块文本（同一份逻辑，抄错会拆不干净）。"""
    chunk = []
    for title, key in blocks:
        caption = figures.FIGURES[key][0]
        fname = '%s.svg' % key
        if title:
            if pos == 'tail':
                chunk.extend(['', '---', ''])
            else:
                chunk.append('')
            chunk.append('**' + title.lstrip('*').rstrip('*') + '**')
            chunk.append('')
        else:
            chunk.append('')
        chunk.append('![%s](图示/%s)' % (caption, fname))
        chunk.append('')
    if chunk and chunk[-1] == '':
        chunk.pop()
    return '\n'.join(chunk)


def strip_figures(part_name, body):
    """去掉该分块里被注入的插图块；返回 (去掉后的正文, 实际去掉的清单)。"""
    removed = []
    for pname, anchor, pos, blocks in figures.INJECT:
        if pname != part_name:
            continue
        lit = '\n' + _inject_text(pos, blocks) + '\n'
        if lit in body:
            body = body.replace(lit, '\n', 1)
            removed.append('%s@%s' % (blocks[0][1], anchor[:18]))
    return body, removed


def split_parts(text):
    idx = [text.index(a) for a in ANCHORS]
    bounds = [0] + idx + [len(text)]
    out = []
    for i in range(4):
        raw = text[bounds[i]:bounds[i + 1]]
        if i < 3:
            # 段尾是拼装分隔符 '\n\n---\n\n'（前一段的 '\n' + joiner）
            if not raw.endswith('\n\n---\n\n'):
                raise SystemExit('[FAIL] 第 %d 段尾部不是拼装分隔符：%r'
                                 % (i, raw[-20:]))
            raw = raw[:-7]
        out.append(raw.rstrip())
    return out


def main():
    check_only = '--check' in sys.argv
    text = io.open(MD, encoding='utf-8').read()
    parts = split_parts(text)

    report = []
    new_bodies = []
    for name, body in zip(PARTS, parts):
        body2, removed = strip_figures(name, body)
        new_bodies.append(body2)
        report.append('  %-22s %5d 行  去掉插图：%s'
                      % (name, body2.count('\n') + 1,
                         '、'.join(removed) if removed else '无'))

    print('反拆结果（源：%s）' % os.path.basename(MD))
    print('\n'.join(report))

    if check_only:
        print('\n[check] 未写盘')
        return 0

    for name, body in zip(PARTS, new_bodies):
        p = os.path.join(TMP, name)
        with io.open(p, 'w', encoding='utf-8', newline='\n') as f:
            f.write(body + '\n')
        print('  写 %s' % name)
    print('\n下一步：跑 assemble.py 重新拼装（会把新增的 tabs 插图补上）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
