# -*- coding: utf-8 -*-
"""内置适配器：通用分隔表格（由 templates/ 下的列映射模板驱动）。

探测器只做内容嗅探（表头词、注释前缀、魔数），不按文件名分派。
新增一种表格格式通常只需新增一个 JSON 模板，本文件无需改动。
"""
import os
import sys

_PLATFORM = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PLATFORM not in sys.path:
    sys.path.insert(0, _PLATFORM)
from spectra_core.table_parts import (looks_numeric_table, parse_delimited,   # noqa: E402
                                      parse_generic)


def _is_fallback(template):
    return bool((template.get('detect') or {}).get('numeric_fallback'))


def detect(ctx, templates):
    cols = set(ctx['columns'])
    out = []
    for t in templates:
        d = t.get('detect', {})
        if d.get('magic'):
            continue                     # 带魔数的格式由专属适配器负责
        if _is_fallback(t):
            # 通用兜底：不认列名，只认\"这是不是一张纯数值表\"。置信度压到最低，
            # 任何声明了列名的模板都会优先于它。
            ok, n_fields, _delim = looks_numeric_table(ctx['lines'], ctx['prefix'])
            if ok:
                out.append({'template': t,
                            'confidence': 20,
                            'evidence': 'numeric table (%d cols)' % n_fields})
            continue
        if not cols:
            continue
        if d.get('comment_prefix') and d['comment_prefix'] != ctx['prefix']:
            continue
        req = d.get('header_contains', [])
        if not req or not all(c in cols for c in req):
            continue
        out.append({
            'template': t,
            'confidence': 60 + 10 * len(req),   # 更具体的模板优先
            'evidence': 'header=' + ','.join(sorted(req)),
        })
    return out


def parse(ctx, chosen):
    if _is_fallback(chosen['template']):
        return parse_generic(ctx, chosen['template'])
    return parse_delimited(ctx, chosen['template'])


PROBES = [{'id': 'native_table', 'version': '1', 'priority': 100,
           'detect': detect}]
PARSERS = [{'id': 'native_table_parse', 'version': '1',
            'probe_id': 'native_table', 'parse': parse}]
