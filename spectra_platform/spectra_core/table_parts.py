# -*- coding: utf-8 -*-
"""组合式适配部件：分隔表格的通用解析（唯一实现）。

native_table 与第三方示例插件都只调用这里，避免第二份列切分逻辑。
单位换算、σ 重建、保真度由 pipeline.bind 统一处理。
"""


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _axis_value(v):
    """轴可以是时间字符串或 bin 索引等非数值量，不可强行转数值。"""
    n = _num(v)
    return n if n is not None else v


def find_segments(lines, prefix, marker):
    """按模板声明的段标记统计分段（例：`# [光栅 N] 自 200.0 nm 起`）。

    段标记是内容事实，不是文件名推测；返回每段的起始位置（能解析到的第一个浮点数）。
    """
    if not marker:
        return []
    out = []
    for ln in lines:
        s = ln.strip()
        if not s or (prefix and not s.startswith(prefix)):
            continue
        # 只认"注释正文以标记开头"的行；正文里提到 `# [光栅 N]` 的说明句不算分段
        body = s[len(prefix):].strip() if prefix else s
        if not body.startswith(marker):
            continue
        start = None
        for tok in s.replace('，', ' ').replace(',', ' ').split():
            v = _num(tok)
            if v is not None:
                start = v
                break
        out.append({'index': len(out) + 1, 'start': start, 'line': s[:80]})
    return out


def parse_delimited(ctx, template, path=None):
    """按模板声明的列映射解析分隔表格，返回草案。"""
    prefix = ctx['prefix']
    with open(path or ctx['path'], 'r', encoding=ctx['encoding'],
              errors='replace') as f:
        lines = f.read().splitlines()

    header_idx, columns = None, []
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or (prefix and s.startswith(prefix)) or ',' not in s:
            continue
        header_idx = i
        columns = [c.strip() for c in s.split(',')]
        break
    if header_idx is None:
        return None

    raw = {c: [] for c in columns}
    for ln in lines[header_idx + 1:]:
        s = ln.strip()
        if not s or (prefix and s.startswith(prefix)):
            continue
        parts = [p.strip() for p in s.split(',')]
        if len(parts) != len(columns):
            continue
        for c, v in zip(columns, parts):
            raw[c].append(v)

    specs = template.get('columns', {})
    cols = {}
    for c, spec in specs.items():
        if c not in raw:
            continue
        if spec.get('role') == 'axis':
            cols[c] = [_axis_value(v) for v in raw[c]]
        elif spec.get('role') in ('measure', 'sigma', 'counts'):
            cols[c] = [_num(v) for v in raw[c]]
        else:
            cols[c] = list(raw[c])

    segments = find_segments(lines, prefix, template.get('segment_marker'))

    return {
        'columns': cols,
        'column_specs': specs,
        'capabilities': list(template.get('capabilities', [])),
        'semantic_tags': list(template.get('semantic_tags', [])),
        'guessed': bool(template.get('guessed')),
        'fidelity_base': template.get('fidelity_base', 'F0'),
        'no_context_required': bool(template.get('no_context_required')),
        'segments_declared': segments,
        'segment_count': len(segments),
        'row_count': len(next(iter(cols.values()), [])),
    }
