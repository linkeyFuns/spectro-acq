# -*- coding: utf-8 -*-
"""一次性：导出 sp_gui.py 里所有「说明/状态」文本的清单（CSV）。

背景见 交接_UI说明文字系统整改_20261109.md §3 P0-1：
  「写一次性脚本/手工，导出当前所有 note 文本：文件:行 / 文本 / 长度 / 所属页 /
    控件行还是段底 / 建议 tier / 建议 life」

判据：
  · `self._note(parent, text)`            → 段底说明，建议 L3（durable）
  · `tk.Label(text=..., fg=sem_fg('note'))` → 说明标签；赋给 self.lbl_* 且 text=''
    的属"动态状态占位" → 建议 L2（dynamic）
  · `tk.Label(text=..., fg=C_SUB/C_MUTED/C_IDLE)` → 旧式说明，同上按赋值判
  · 其余带中文的 Label 常量文本 → 视为 L1 字段名/单位（不该超预算）

用法：python tools/onetime/ui_text_inventory.py [-o 输出CSV]
"""
import argparse
import ast
import csv
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
GUI = ROOT / 'sp_gui.py'

# 构建函数 → 页面名（与 STAGES 的页签名一致）
PAGE = {
    '_build_tab_conn': u'连接与高压',
    '_build_tab_optics': u'单色仪与光路',
    '_build_sr430_panel': u'SR430 配置',
    '_build_tab_mode': u'工作模式',
    '_build_tab_health': u'测试',
    '_build_tab_scan': u'波长扫描',
    '_build_tab_tscan': u'时间扫描',
    '_build_tab_mon': u'光路监测',
    '_build_tab_export': u'导出',
    '_build_tab_help': u'说明',
    '_build_tab_maint': u'维护',
    # 非建页函数（弹窗 / 运行中面板）—— 文案上屏，也要在清单里可追
    '_open_peak_table': u'波长扫描·峰表弹窗',
    'do_discscan': u'SR430 配置·DCLV 扫描弹窗',
    'do_sr430_display': u'SR430 配置·参数显示弹窗',
}

CJK_RANGES = ((0x3000, 0x303F), (0x4E00, 0x9FFF), (0xFF00, 0xFFEF),
              (0x2018, 0x201D), (0x3001, 0x3002))


def _cjk_len(s):
    return sum(1 for ch in s if any(a <= ord(ch) <= b for a, b in CJK_RANGES))


def _has_cjk(s):
    return any(u'\u4e00' <= ch <= u'\u9fff' for ch in s)


def _const_str(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return '<f-string>'
    return None


def _kw(call, name):
    for k in call.keywords:
        if k.arg == name:
            return k.value
    return None


def _target_name(stmt):
    """赋值语句左侧的 self.xxx（Label 常被赋值给属性）。"""
    for t in getattr(stmt, 'targets', []):
        if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) \
                and t.value.id == 'self':
            return t.attr
    return ''


def _enclosing_page(tree, line=None):
    """给行号找所属构建函数；不在建页函数里时退回函数名（便于定位）。"""
    best = ''
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            end = getattr(node, 'end_lineno', node.lineno)
            if node.lineno <= line <= end:
                best = PAGE.get(node.name, '(%s)' % node.name)
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('-o', '--out',
                    default=str(ROOT / '_ui_text_inventory_20261110.csv'))
    args = ap.parse_args()

    src = GUI.read_text(encoding='utf-8')
    tree = ast.parse(src)

    # 语句级：Label 赋值 → 属性名（用于判"动态状态占位"）
    attr_by_line = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            nm = _target_name(node)
            if nm and isinstance(node.value, ast.Call):
                attr_by_line[id(node.value)] = nm

    rows = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else (
            fn.id if isinstance(fn, ast.Name) else '')

        # ① self._note(...)
        if name == '_note':
            txt = _const_str(node.args[1]) if len(node.args) > 1 else None
            if txt is None:
                txt = _const_str(_kw(node, 'text')) or '<非字面量>'
            rows.append(dict(
                line=node.lineno, page=_enclosing_page(tree, node.lineno),
                where=u'段底 _note', widget='',
                text=txt.replace('\n', ' '), n=_cjk_len(txt),
                suggest=u'L3', life=u'durable'))
            continue

        # ② tk.Label(...)
        if name != 'Label':
            continue
        tk_ = _const_str(_kw(node, 'text'))
        if tk_ is None or (tk_ and not _has_cjk(tk_)):
            continue
        fg = _kw(node, 'fg')
        fg_s = ''
        if isinstance(fg, ast.Call) and isinstance(fg.func, ast.Name):
            a0 = fg.args[0] if fg.args else None
            fg_s = '%s(%s)' % (fg.func.id,
                               a0.value if isinstance(a0, ast.Constant) else '?')
        elif isinstance(fg, ast.Attribute):
            fg_s = fg.attr
        is_note = fg_s.startswith('sem_fg') or fg_s in (
            'C_SUB', 'C_MUTED', 'C_IDLE', 'C_TEXT2')
        if not is_note:
            continue
        attr = attr_by_line.get(id(node), '')
        empty = (tk_ == '')
        where = u'控件行标签' if not attr else (
            u'状态行（属性）' if empty else u'属性标签')
        rows.append(dict(
            line=node.lineno, page=_enclosing_page(tree, node.lineno),
            where=where, widget=attr,
            text=tk_ or '<空占位>', n=_cjk_len(tk_),
            suggest=u'L2' if empty else (u'L2/L3', ),
            life=u'dynamic' if empty else u'durable'))

    # 归一 suggest（元组会写成 "('L2/L3',)"）
    for r in rows:
        if isinstance(r['suggest'], tuple):
            r['suggest'] = r['suggest'][0]

    rows.sort(key=lambda r: (r['page'], r['line']))
    with open(args.out, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['page', 'line', 'where', 'widget',
                                          'n', 'suggest', 'life', 'text'])
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in w.fieldnames})

    over = [r for r in rows if r['where'] == u'控件行标签' and r['n'] > 12]
    print(u'清单：%d 条 → %s' % (len(rows), args.out))
    print(u'  段底 _note：%d' % sum(1 for r in rows if r['where'] == u'段底 _note'))
    print(u'  控件行标签：%d（其中 >12 字：%d）'
          % (sum(1 for r in rows if r['where'] == u'控件行标签'), len(over)))
    print(u'  状态行占位：%d' % sum(1 for r in rows
                                   if r['where'] == u'状态行（属性）'))
    for r in over:
        print(u'   ⚠ %s:%d %s 「%s」' % (r['page'], r['line'],
                                        r['widget'] or '-', r['text'][:46]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
