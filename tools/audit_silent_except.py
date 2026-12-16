# -*- coding: utf-8 -*-
"""静默吞异常审计：列出"异常被无声吃掉"的分支，连文件/函数/行号/分类一起给。

为什么需要
----------
体检报告 §五 写着「崩溃上报被 21 处 `except: pass` 抵消」。但**不是所有静默都有害**：

    ✅ 合理     关串口 / 关 socket、探测可选设备、best-effort 清理临时文件
    ⚠️ 危险     采集主循环、写盘、GPIB 读写、配置读写、日志写入
                —— 吞掉这些会造成**静默的错误数据**或**静默的危险**

所以本工具**不给结论**，只把事实摆出来，由人判断。判据走 AST，不用正则猜。

2026-12-16 起（审查 P1-16）补两点：
  1. 默认扫描**生产运行时文件集合**（由 `build_dist` 的 ROOT_PY + PY32_PY 派生），
     不再硬编码 12 个；`--all` 才把 py32/ 与 tools/ 第一层诊断脚本也纳入。
  2. 不只认 `except: pass`：还分类 `return None` / 返回空容器 / 返回兜底值 /
     `break`/`continue` / 赋空值后继续 等"把异常静默变成默认值或提前退出"的写法。
     **本工具不能证明整个仓库不存在静默错误**，只提供审计线索。

用法（在项目根目录）
--------------------
    py32\\python.exe tools\\audit_silent_except.py          # 生产运行时文件
    py32\\python.exe tools\\audit_silent_except.py --all    # 加诊断/一次性脚本
"""
import ast
import io
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 发布包里没有 build_dist，退回这份清单；测试会核对它与 build_dist 的清单一致。
FALLBACK_PROD = [
    'sp_gui.py', 'sp_style.py', 'sp_optics.py', 'sp_config.py', 'sp_log.py',
    'wl_cal.py', 'sp_curve.py', 'sp_uistate.py', 'sp_uitext.py', 'sp_std.py',
    'sp_stats.py', 'sp_proto.py', 'sp_icons.py', 'sp_baseline.py',
    'py32/sp_paths.py', 'py32/sp_worker.py', 'py32/sp_lock.py',
    'py32/sp_bins.py', 'py32/sp_peaks.py', 'py32/spectro_daemon.py',
    'py32/spectro_console.py', 'py32/sp_client.py', 'py32/scan_guard.py',
    'py32/sp_daemon_stop.py', 'py32/sp_check.py', 'py32/sp_wavelength_cal.py',
    'py32/sham_probe.py', 'py32/ftdi_kick.py', 'py32/sp_hv.py',
]

# 函数名里含这些词 = 大概率在关键路径上（吞掉后果严重），优先人工看
HOT = ('scan', 'tscan', 'read', 'write', 'save', 'rec', 'gpib', 'ibrd', 'ibwrt',
       'bin', 'hv', 'aux2', 'optics', 'base', 'config', 'log', 'lock', 'sync')

KIND_CN = {
    'pass': 'except: pass（全忽略）',
    'return-empty': '返回 None / 空容器（静默变空结果）',
    'return-fallback': '返回 False/0/-1/\'\'（静默变兜底值）',
    'return-value': '返回其他值（静默变默认值）',
    'early-exit': 'break / continue（提前退出分支）',
    'assign-default': '赋空值后继续（静默变空结果）',
    'other': '其他短语句（人工判断）',
    'handled': '有 raise / 实际处理（不计静默）',
}

_EMPTY_FN = ('set', 'list', 'dict', 'tuple')


def prod_files():
    """生产运行时文件集合：以 build_dist 的两份清单为准（函数内 import，避免被
    check_manifest 的 import 闭包当成构建期依赖）。
    """
    try:
        sys.path.insert(0, os.path.join(BASE, 'tools'))
        from build_dist import ROOT_PY, PY32_PY  # noqa: E402
        return sorted(set(ROOT_PY) | set('py32/' + n for n in PY32_PY))
    except Exception:                                  # noqa: BLE001
        return sorted(FALLBACK_PROD)


def _is_empty(node):
    """AST 节点是否是"空结果"字面量。"""
    if isinstance(node, ast.Constant):
        return node.value is None or node.value == '' or node.value == 0
    if isinstance(node, ast.Constant) and node.value is False:
        return True
    if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        items = getattr(node, 'elts', None)
        if items is None:
            items = getattr(node, 'keys', [])
        return not items
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id in _EMPTY_FN and not node.args and not node.keywords
    return False


def _fallback_const(node):
    if isinstance(node, ast.Constant):
        return node.value is False or node.value in (0, -1)
    return False


def classify(body):
    """给 except 的 handler body 归类。返回 (kind, detail)。

    只有"静默"写法才会返回需要列出的 kind；含 raise 的算 handled（调用方跳过）。
    """
    if not body:
        return ('pass', '')
    for b in body:
        if isinstance(b, ast.Raise):
            return ('handled', '')
    kinds = []
    detail = []
    for b in body:
        if isinstance(b, ast.Pass):
            kinds.append('pass')
        elif isinstance(b, ast.Return):
            v = b.value
            if v is None:
                kinds.append('return-empty')
                detail.append('return None')
            elif _is_empty(v):
                kinds.append('return-empty')
                detail.append('return 空结果')
            elif _fallback_const(v):
                kinds.append('return-fallback')
                detail.append('return 兜底值')
            else:
                kinds.append('return-value')
                detail.append('return 其他值')
        elif isinstance(b, (ast.Break, ast.Continue)):
            kinds.append('early-exit')
            detail.append('break/continue')
        elif isinstance(b, ast.Assign) and _is_empty(b.value):
            kinds.append('assign-default')
            detail.append('赋空值')
        elif isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant) \
                and isinstance(b.value.value, str):
            continue                                  # 文档字符串，不算实际处理
        else:
            kinds.append('other')
            detail.append(type(b).__name__)
    u = sorted(set(kinds))
    if u == ['pass']:
        return ('pass', '')
    return ('+'.join(u), ' / '.join(detail[:3]))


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
        kind, detail = classify(node.body)
        if kind != 'handled':
            self.hits.append({
                'line': node.lineno,
                'fn': '/'.join(self.stack) or '(模块级)',
                'bare': node.type is None,
                'kind': kind,
                'detail': detail,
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


def extra_files():
    """--all 追加：py32/ 与 tools/ 第一层脚本（旧行为）。"""
    out = []
    for d in ('py32', 'tools'):
        p = os.path.join(BASE, d)
        if not os.path.isdir(p):
            continue
        for n in sorted(os.listdir(p)):
            if n.endswith('.py'):
                out.append('%s/%s' % (d, n))
    return out


def main():
    only_all = '--all' in sys.argv
    targets = prod_files()
    if only_all:
        for rel in extra_files():
            if rel not in targets:
                targets.append(rel)

    total = hot = bare = 0
    kinds = {}
    hot_list = []
    print('=' * 72)
    print('静默吞异常审计（异常分支分类）—— 只列事实，结论由人下')
    print('范围：%s（%d 个文件）%s' % (
        '生产运行时文件集合，由 build_dist 清单派生' if not only_all
        else '生产集合 + py32/ 与 tools/ 第一层脚本',
        len(targets), '；本工具不证明全仓无静默错误'))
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
            for k in h['kind'].split('+'):
                kinds[k] = kinds.get(k, 0) + 1
            print('  L%-5d %-28s %-16s %s%s%s' % (
                h['line'], h['fn'], h['kind'], h['text'],
                ('  ← ' + h['detail']) if h['detail'] else '', flag))

    print('\n' + '=' * 72)
    print('分类合计：%s' % (' / '.join('%s=%d' % (k, kinds[k])
                                   for k in sorted(kinds)) if kinds else '（无）'))
    for k in sorted(kinds):
        print('  · %-16s %s' % (k, KIND_CN.get(k, '人工判断')))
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
            print('  %s  →  %s()  L%d  [%s]' % (rel, h['fn'], h['line'], h['kind']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
