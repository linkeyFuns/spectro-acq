# -*- coding: utf-8 -*-
"""回退说明书里"SR430 面板状态快照"的相关内容（2026-09-23）。

删三处：§5.6 整节、§十一 菜单表第 11 行、§十三 脚本清单里的 sr430_panel.py 行。
每处都要求唯一命中，否则中止报告。
"""
import pathlib
import sys

p = pathlib.Path(r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\光谱仪标准使用说明书.md')
s = p.read_text(encoding='utf-8')
report = []


def cut(start_marker, end_marker, label, keep_end=True):
    global s
    if s.count(start_marker) != 1 or s.count(end_marker) != 1:
        report.append('✗ %-24s 标记不唯一 —— 未改动' % label)
        return False
    a = s.index(start_marker)
    b = s.index(end_marker)
    if b <= a:
        report.append('✗ %-24s 标记顺序不对 —— 未改动' % label)
        return False
    s = s[:a] + (s[b:] if keep_end else s[b + len(end_marker):])
    report.append('✓ %-24s 已删除 %d 字符' % (label, b - a))
    return True


def drop(line, label):
    global s
    if s.count(line) != 1:
        report.append('✗ %-24s 命中 %d 次 —— 未改动' % (label, s.count(line)))
        return False
    s = s.replace(line, '')
    report.append('✓ %-24s 已删除' % label)
    return True


ok = cut('### 5.6 开工前 30 秒', '## 六、关机流程', '§5.6 整节', keep_end=True)
ok &= drop("""| **11** | 面板状态快照（只读） | 见 §5.6：把 SR430 面板上能读到的**全部**状态读回并标出与标准配置的不一致项 |
""", '§十一 菜单第 11 行')
ok &= drop("""| `py32\\sr430_panel.py` | **SR430 面板状态只读快照**（快照+解码+与标准配置比对，纯标准库） | 由 §5.6 的三种入口调用；也可 `python sr430_panel.py` 跑离线自检 |
""", '§十三 脚本行')

p.write_text(s, encoding='utf-8')
print('\n'.join(report))
left = [k for k in ('5.6', 'sr430_panel', '面板状态') if k in s]
print('\n残留（文本里还提到这些词的次数）：', {k: s.count(k) for k in left} or '无')
sys.exit(0 if ok else 1)
