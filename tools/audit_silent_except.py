# -*- coding: utf-8 -*-
"""静默吞异常审计：把 `except ...: pass` 全找出来，连"在哪个函数里 / 在做什么"一起列。

为什么需要
----------
体检报告 §五 写着「崩溃上报被 21 处 `except: pass` 抵消」。但**不是所有静默都有害**：

    ✅ 合理     关串口 / 关 socket、探测可选设备、best-effort 清理临时文件
    ⚠️ 危险     采集主循环、写盘、GPIB 读写、配置读写、日志写入
                —— 吞掉这些会造成**静默的错误数据**或**静默的危险**

所以本工具**不给结论**，只把事实摆出来、按"在哪个函数里"分组，由人判断。
判据也不用正则瞎猜：走 AST，能准确拿到 except 所在函数名与行号。

用法（在项目根目录）
--------------------
    py32\\python.exe tools\\audit_silent_except.py          # 只看生产路径
    py32\\python.exe tools\\audit_silent_except.py --all    # 连诊断/一次性脚本一起
"""
import ast
import io
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 生产路径（会跑到现场、出错要能查的）
PROD = [
    'py32/sp_worker.py',
    'py32/spectro_daemon.py',
    'py32/spectro_console.py',
    'py32/sp_wavelength_cal.py',
    'py32/sp_bins.py',
    'py32/sp_check.py',
    'py32/sp_lock.py',
    'py32/sp_paths.py',
    'sp_gui.py',
    'sp_optics.py',
    'sp_config.py',
    'sp_log.py',
]

# 函数名里含这些词 = 大概率在关键路径上（吞掉后果严重），优先人工看
HOT = ('scan', 'tscan', 'read', 'write', 'save', 'rec', 'gpib', 'ibrd', 'ibwrt',
       'bin', 'hv', 'aux2', 'optics', 'base', 'config', 'log', 'lock', 'sync')


class Finder(ast.NodeVisitor):
    def __init__(self, lines):
        self.lines = lines
        self.stack = []
        self.hits = []

    def _fn(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = _fn
    visit_AsyncFunctionDef = _fn

    def visit_ExceptHandler(self, node):
        if node.body and all(isinstance(b, ast.Pass) for b in node.body):
            bare = node.type is None
            self.hits.append({
                'line': node.lineno,
                'fn': '/'.join(self.stack) or '(模块级)',
                'bare': bare,
                'text': self.lines[node.lineno - 1].strip(),
            })
        self.generic_visit(node)


def scan(rel):
    p = os.path.join(BASE, rel)
    if not os.path.isfile(p):
        return None
    src = io.open(p, encoding='utf-8').read()
    f = Finder(src.split('\n'))
    f.visit(ast.parse(src))
    return f.hits


def main():
    only_all = '--all' in sys.argv
    targets = list(PROD)
    if only_all:
        for d in ('py32', 'tools'):
            for n in sorted(os.listdir(os.path.join(BASE, d))):
                if n.endswith('.py'):
                    rel = '%s/%s' % (d, n)
                    if rel not in targets:
                        targets.append(rel)

    total = hot = bare = 0
    hot_list = []
    print('=' * 72)
    print('静默吞异常审计（except ...: pass）—— 只列事实，结论由人下')
    print('=' * 72)
    for rel in targets:
        hits = scan(rel)
        if not hits:
            continue
        total += len(hits)
        print('\n%s   %d 处' % (rel, len(hits)))
        for h in hits:
            flag = ''
            if any(k in h['fn'].lower() for k in HOT):
                flag = '  ⚠ 关键路径?'
                hot += 1
                hot_list.append((rel, h))
            if h['bare']:
                bare += 1
                flag += '  [裸 except]'
            print('  L%-5d %-28s %s%s' % (h['line'], h['fn'], h['text'], flag))

    print('\n' + '=' * 72)
    print('合计 %d 处静默；其中' % total)
    print('  · 函数名像关键路径（需人工过一眼）：%d 处' % hot)
    print('  · 裸 `except:`（连 KeyboardInterrupt 一起吞）：%d 处' % bare)
    print('=' * 72)
    if hot_list:
        print('\n建议优先复查这些（按文件）:')
        seen = set()
        for rel, h in hot_list:
            k = (rel, h['fn'])
            if k in seen:
                continue
            seen.add(k)
            print('  %s  →  %s()  L%d' % (rel, h['fn'], h['line']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
