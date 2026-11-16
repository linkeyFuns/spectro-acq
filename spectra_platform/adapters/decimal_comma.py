# -*- coding: utf-8 -*-
"""示例适配器：分号分隔 + 小数逗号的仪器导出（欧洲区常见写法）。

`400,0;1234,5` 这种文件用任何按逗号切分的解析器都会读错：分隔符是分号，
数值里的小数点是逗号。这里只做**一处**文本变换（把数值单元里的 `,` 换成 `.`），
然后原样交给核心的列映射解析器——不重写第二套解析逻辑。

安装：本文件在 `adapters/` 下即被注册表发现；模板在同名 json 里。
新增一种格式照这份抄，改 id、改表头词、改列映射即可。
"""
import os
import re
import sys

_PLATFORM = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PLATFORM not in sys.path:
    sys.path.insert(0, _PLATFORM)

from spectra_core.table_parts import parse_delimited            # noqa: E402

TEMPLATE = 'decimal_comma_v1'
_HEADER_WORDS = ('wavelength', 'wellenlaenge', 'lambda', u'波长')
_DECIMAL = re.compile(r'^[+-]?\d+,\d+(?:[eE][+-]?\d+)?$')


def _content_lines(ctx):
    prefix = ctx['prefix']
    return [ln for ln in ctx['lines']
            if ln.strip() and not (prefix and ln.strip().startswith(prefix))]


def detect(ctx, templates):
    template = next((t for t in templates if t.get('name') == TEMPLATE), None)
    if template is None:
        return []
    lines = _content_lines(ctx)
    if len(lines) < 2 or ';' not in lines[0]:
        return []
    head = lines[0].lower()
    if not any(w in head for w in _HEADER_WORDS):
        return []
    # 小数逗号必须出现在数据行里。只看表头会把"分号分隔 + 点小数点"的普通
    # CSV 也吃进来，那种文件交给通用解析器更合适。
    if not any(_DECIMAL.match(c.strip()) for c in lines[1].split(';')):
        return []
    return [{'template': template, 'confidence': 90,
             'evidence': 'semicolon + decimal comma + header:%s'
                         % next(w for w in _HEADER_WORDS if w in head)}]


def parse(ctx, chosen):
    with open(ctx['path'], 'r', encoding=ctx['encoding'], errors='replace') as f:
        raw = f.read().splitlines()
    converted = []
    for ln in raw:
        if ';' not in ln:
            converted.append(ln)
            continue
        cells = [c.strip() for c in ln.split(';')]
        converted.append(';'.join(
            c.replace(',', '.') if _DECIMAL.match(c) else c for c in cells))
    return parse_delimited(ctx, chosen['template'], lines=converted)


PROBES = [{'id': 'decimal_comma_probe', 'version': '1', 'priority': 210,
           'detect': detect}]
PARSERS = [{'id': 'decimal_comma_parse', 'version': '1',
            'probe_id': 'decimal_comma_probe', 'parse': parse}]
