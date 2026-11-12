# -*- coding: utf-8 -*-
"""内置适配器：采集端 `<stem>.meta.json`（schema `spectro-meta/1`）条件上下文。

只登记为元数据对象，不与实测谱混存；条件头与 meta.json 的权威关系由
后续元数据合并器处理，S1 暂不改写任何一方。
"""
import json


def detect(ctx, templates):
    if ctx['ext'] != 'json' or not ctx['name'].endswith('.meta.json'):
        return []
    if '"schema"' not in '\n'.join(ctx['lines']):
        return []
    return [{
        'template': {
            'name': 'meta_json_inline', 'version': '1',
            'columns': {}, 'fidelity_base': 'F0',
            'no_context_required': True,
            'capabilities': ['condition_context', 'trace'],
            'semantic_tags': ['metadata'],
        },
        'confidence': 95,
        'evidence': 'schema field + .meta.json suffix',
    }]


def parse(ctx, chosen):
    with open(ctx['path'], 'r', encoding=ctx['encoding'], errors='replace') as f:
        data = json.load(f)
    return {
        'columns': {}, 'column_specs': {},
        'capabilities': ['condition_context', 'trace'],
        'semantic_tags': ['metadata', 'spectro-meta'],
        'guessed': False, 'fidelity_base': 'F0',
        'no_context_required': True,
        'metadata': data,
    }


PROBES = [{'id': 'meta_json', 'version': '1', 'priority': 150,
           'detect': detect}]
PARSERS = [{'id': 'meta_json_parse', 'version': '1',
            'probe_id': 'meta_json', 'parse': parse}]
