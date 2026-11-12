# -*- coding: utf-8 -*-
"""PoC-4 示例插件：虚构厂商格式 LABX-SPEC/1。

安装方式：把本文件放到 adapters/ 即被注册表自动发现，
**不需要修改 spectra_core/ 任何文件**。
"""
import os
import sys

_PLATFORM = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PLATFORM not in sys.path:
    sys.path.insert(0, _PLATFORM)
from spectra_core.table_parts import parse_delimited          # noqa: E402


def detect(ctx, templates):
    joined = '\n'.join(ctx['lines'])
    if 'LABX-SPEC/1' not in joined or ctx['prefix'] != '!':
        return []
    template = next((t for t in templates if t.get('name') == 'labx_v1'), None)
    if template is None:
        return []
    return [{
        'template': template,
        'confidence': 95,
        'evidence': 'magic LABX-SPEC/1 + comment prefix !',
    }]


def parse(ctx, chosen):
    return parse_delimited(ctx, chosen['template'])


PROBES = [{'id': 'labx_probe', 'version': '1', 'priority': 200,
           'detect': detect}]
PARSERS = [{'id': 'labx_parse', 'version': '1',
            'probe_id': 'labx_probe', 'parse': parse}]
