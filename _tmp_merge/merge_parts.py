# -*- coding: utf-8 -*-
"""把两份源文档降级合并为《光谱仪使用手册》的第一、第二部分。

为什么用脚本：两份源文档合计 1200+ 行，手抄必然出错；脚本只做"标题降级"，
正文一字不动。

★ 关键坑：源文档的代码块里有 `# 1) 体检` 这种行，它们不是标题。
  所以必须跟踪 ``` 围栏，围栏内一律不动。
"""
import io
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.path.join(BASE, '_tmp_merge')
os.makedirs(TMP, exist_ok=True)

def _find_src(name):
    """找源文档：先根目录，再 docs/contract/。

    ★ 2026-10-08：文档分层后，《仪器软硬件规格总表》这类**长期约束文档**
      搬到了 docs/contract/ —— 原来写死根目录，搬完手册就再也生不成了
      （脚本会直接报"缺少源文档"）。这里按位置找，两处都支持。
    """
    for d in (BASE, os.path.join(BASE, 'docs', 'contract')):
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    return os.path.join(BASE, name)


SRC_OP = _find_src('光谱仪标准使用说明书.md')
SRC_SP = _find_src('仪器软硬件规格总表.md')


def demote(text, new_h2, src_note):
    """把整篇文档的标题整体降一级（#→##，##→###，###→####），
    原 H1 替换成 new_h2。代码块内的行不动。"""
    out = []
    in_fence = False
    for line in text.split('\n'):
        stripped = line.lstrip()
        if stripped.startswith('```') or stripped.startswith('~~~'):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        m = re.match(r'^(#+)( *)(.*)$', line)
        if m:
            level = len(m.group(1))
            if level == 1:
                # 原 H1（文档标题）→ 替换成新 H2；原文档的元信息块保留
                out.append(new_h2)
            else:
                out.append('#' * (level + 1) + m.group(2) + m.group(3))
        else:
            out.append(line)
    return '\n'.join(out)


def main():
    for p in (SRC_OP, SRC_SP):
        if not os.path.isfile(p):
            print('缺少源文档：%s' % p)
            return 1

    with io.open(SRC_OP, encoding='utf-8') as f:
        op = f.read()
    with io.open(SRC_SP, encoding='utf-8') as f:
        sp = f.read()

    p1 = demote(op, '## 第一部分 · 操作规程', SRC_OP)
    p2 = demote(sp, '## 第二部分 · 硬件规格', SRC_SP)

    with io.open(os.path.join(TMP, '01_操作.md'), 'w', encoding='utf-8') as f:
        f.write(p1)
    with io.open(os.path.join(TMP, '02_规格.md'), 'w', encoding='utf-8') as f:
        f.write(p2)

    print('OK  01_操作.md  %d 行' % p1.count('\n'))
    print('OK  02_规格.md  %d 行' % p2.count('\n'))

    # 自检 1：真标题必须被降级（### 5.1 → #### 5.1）
    n_h4 = len([l for l in p1.split('\n') if re.match(r'^####\s*5\.1', l)])
    n_h3 = len([l for l in p1.split('\n') if re.match(r'^###\s*5\.1', l)])
    print('（自检1）5.1 应为 #### 而非 ### → h4=%d h3=%d %s'
          % (n_h4, n_h3, 'OK' if n_h4 == 1 and n_h3 == 0 else 'FAIL'))

    # 自检 2：代码块里的伪标题必须保持原样（"# 1) 体检" 不能被加 #）
    n_pseudo = len([l for l in p1.split('\n') if re.match(r'^#{2,}\s*1\)\s*体检', l)])
    print('（自检2）代码块内 "# 1) 体检" 不得被降级 → 被误改 %d 处 %s'
          % (n_pseudo, 'OK' if n_pseudo == 0 else 'FAIL'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
