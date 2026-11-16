# -*- coding: utf-8 -*-
"""组合式适配部件：分隔表格的通用解析（唯一实现）。

native_table 与第三方示例插件都只调用这里，避免第二份列切分逻辑。
单位换算、σ 重建、保真度由 pipeline.bind 统一处理。

两条\"不绑定\"原则（P2 §20 通用性体检的结论）：

1. **分隔符靠内容嗅探，不靠常量**。仪器导出的文本有逗号、制表符、分号、空白对齐
   四种常见形态，写死 `','` 等于只认自家软件。
2. **列名靠声明 + 推断，不靠白名单**。已知格式用模板精确声明；未知的纯数值表走
   `parse_generic`，按单位/词根推断轴语义，**并如实降保真度**——推断出来的东西
   不能冒充原生口径。
"""

CANDIDATES = (',', '\t', ';', '|')
#: 纯数值表的资格线（达不到就走 F4 存档，不硬猜）
NUM_MIN_ROWS = 3
NUM_MIN_COLS = 2
NUM_CONSISTENCY = 0.9
NUM_VALUE_RATIO = 0.8


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _axis_value(v):
    """轴可以是时间字符串或 bin 索引等非数值量，不可强行转数值。"""
    n = _num(v)
    return n if n is not None else v


def data_lines(lines, prefix):
    """数据行 = 非空且不是注释。注释语法由上下文给出，不猜。"""
    out = []
    for ln in lines:
        s = ln.strip()
        if not s or (prefix and s.startswith(prefix)):
            continue
        out.append(s)
    return out


def sniff_delimiter(lines, prefix=''):
    """嗅探分隔符，返回 (delim, n_fields)。

    判据：取前 20 个数据行，逐候选统计字段数；要求字段数 >= 2、众数占比不低于
    一致性阈值，选\"众数占比最高 → 字段数最多\"。都不满足返回 (None, 0)，
    由调用方按连续空白切分（空白对齐的导出表很常见）。
    """
    from collections import Counter

    rows = data_lines(lines, prefix)[:20]
    if not rows:
        return None, 0
    best = (None, 0, 0.0)
    for d in CANDIDATES:
        counts = Counter(len(r.split(d)) for r in rows)
        if not counts:
            continue
        n_fields, hit = counts.most_common(1)[0]
        if n_fields < 2:
            continue
        ratio = hit / float(len(rows))
        if ratio < NUM_CONSISTENCY:
            continue
        key = (ratio, n_fields)
        if key > (best[2], best[1]):
            best = (d, n_fields, ratio)
    if best[0]:
        return best[0], best[1]
    # 空白兜底：首行按空白切出 >=2 段且全为数值，才认
    parts = rows[0].split()
    if len(parts) >= 2 and all(_num(p) is not None for p in parts):
        return None, len(parts)
    return None, 0


def split_row(row, delim):
    return [p.strip() for p in (row.split(delim) if delim else row.split())]


def looks_numeric_table(lines, prefix=''):
    """是否\"一张纯数值表\"：列数稳定、绝大多数字段是数、行数够。

    这是通用兜底模板的资格判据。用内容判据而不是扩展名，是因为同名扩展名下
    什么都有（`.txt` 可能是日志、也可能是数据）；反过来 `.dat` 也可能是数据。
    """
    rows = data_lines(lines, prefix)
    if len(rows) < NUM_MIN_ROWS:
        return False, 0, None
    delim, n_fields = sniff_delimiter(lines, prefix)
    if n_fields < NUM_MIN_COLS:
        return False, 0, None
    body = [r for r in rows if len(split_row(r, delim)) == n_fields]
    if len(body) < NUM_MIN_ROWS:
        return False, 0, None
    cells, vals = 0, 0
    for r in body:
        for c in split_row(r, delim):
            cells += 1
            if _num(c) is not None:
                vals += 1
    if not cells or vals / float(cells) < NUM_VALUE_RATIO:
        return False, 0, None
    return True, n_fields, delim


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


def _read_lines(ctx, path, lines=None):
    """读全文；`lines` 给出时直接用它。

    `lines` 这个口子是给适配器用的：某些格式要先做一次文本变换（例如小数逗号
    转小数点）才能套通用列映射。变换后传进来，仍然走同一份列映射与嗅探实现，
    避免"换个格式就重写一遍解析"。
    """
    if lines is not None:
        return list(lines)
    with open(path or ctx['path'], 'r', encoding=ctx['encoding'],
              errors='replace') as f:
        return f.read().splitlines()


def _find_header(lines, prefix, delim):
    """首个"不是纯数值"的数据行当作表头，返回 (行号, 字段, 原文)。

    为什么按内容判：没有表头的导出文件（两列裸数字）很常见，按位置硬取首行会把
    第一行数据当列名吃掉。
    """
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or (prefix and s.startswith(prefix)):
            continue
        parts = split_row(s, delim)
        if len(parts) >= 2 and not all(_num(p) is not None for p in parts):
            return i, parts, s
    return None, [], ''


def _dedup_names(names):
    seen, out = {}, []
    for i, n in enumerate(names):
        n = (n or '').strip() or 'col%d' % (i + 1)
        if n in seen:
            seen[n] += 1
            n = '%s_%d' % (n, seen[n])
        else:
            seen[n] = 1
        out.append(n)
    return out


def parse_delimited(ctx, template, path=None, lines=None):
    """按模板声明的列映射解析分隔表格，返回草案（分隔符由内容嗅探）。"""
    prefix = ctx['prefix']
    lines = _read_lines(ctx, path, lines)
    delim, n_fields = sniff_delimiter(lines, prefix)
    if n_fields == 0:
        delim = ','                     # 退化：仍然只试逗号，行为同旧版

    header_idx, columns, _raw = _find_header(lines, prefix, delim)
    if header_idx is None:
        return None
    columns = _dedup_names(columns)

    raw = {c: [] for c in columns}
    for ln in lines[header_idx + 1:]:
        s = ln.strip()
        if not s or (prefix and s.startswith(prefix)):
            continue
        parts = split_row(s, delim)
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


# ---- 通用数值表兜底 -------------------------------------------------------
#: 轴语义推断用的词根（小写匹配）。顺序即优先级：越具体的越先匹配。
AXIS_HINTS = (
    (('wavelength', 'lambda', '波长', 'wl'), 'wavelength', 'nm'),
    (('raman', '拉曼', 'shift'), 'raman_shift', 'cm-1'),
    (('energy', 'electronvolt', '能量'), 'energy', 'eV'),
    (('elapsed', 'time', 'second', '时间'), 'time', 's'),
    (('bin', 'channel', 'pixel', '道', '像素'), 'index', 'index'),
)
SIGMA_HINTS = ('sigma', 'std', 'stderr', 'uncert', 'error', 'err', '误差', '不确定')
COUNTS_HINTS = ('total_counts', 'counts', 'count', '总计数')
RATE_HINTS = ('cps', 'count_rate', 'rate')


def _axis_factor(name, qty, notes):
    """轴单位的换算系数：列名写了什么单位就按什么单位换算，返回 None 表示不改。

    为什么必须做：`lambda_A` 含 'lambda' 会命中 wavelength，但它的单位是埃(Å)。
    按 nm 原样读入，4000 Å 会变成 4000 nm——**峰位差 10 倍且不报错**。
    很多仪器（尤其老型号）默认导出 Å，这不是罕见格式。
    """
    low = name.lower()
    if qty == 'wavelength':
        if low.endswith('_a') or '(a)' in low or 'angstrom' in low or u'å' in low:
            notes.append(u'轴 `%s` 按埃(Å)识别，已换算为 nm（×0.1）' % name)
            return 0.1
        if (low.endswith('_um') or 'micron' in low or low.endswith('_µm')
                or u'µm' in low):
            notes.append(u'轴 `%s` 按微米识别，已换算为 nm（×1000）' % name)
            return 1000.0
    return None


def _infer_specs(names):
    """按列名推断轴/测量/σ 角色；返回 (specs, axis_quantity, notes)。

    只做\"能说清依据\"的推断：命中词根才算，命不中就按位置取第一列当轴，并在
    notes 里写明\"按列位置推断\"——报告里必须能看出这是猜的。
    """
    lowered = [n.lower() for n in names]
    specs, notes = {}, []
    axis_name, axis_qty, axis_unit = names[0], 'index', 'index'
    for hints, qty, unit in AXIS_HINTS:
        hit = next((n for n, low in zip(names, lowered)
                    if any(h in low for h in hints)), None)
        if hit:
            axis_name, axis_qty, axis_unit = hit, qty, unit
            factor = _axis_factor(hit, qty, notes)
            specs[axis_name] = {'role': 'axis', 'quantity': axis_qty,
                                'unit': axis_unit}
            if factor:
                specs[axis_name]['factor'] = factor
            notes.append(u'轴 `%s` 由列名判定为 %s' % (hit, qty))
            break
    else:
        notes.append(u'轴按列位置取第一列 `%s`（列名无可用单位线索）' % names[0])
        specs[axis_name] = {'role': 'axis', 'quantity': axis_qty,
                            'unit': axis_unit}

    measures, sigmas, counts, rates = [], [], [], []
    for n, low in zip(names, lowered):
        if n == axis_name:
            continue
        if any(h in low for h in SIGMA_HINTS):
            sigmas.append(n)
        elif any(h in low for h in COUNTS_HINTS):
            counts.append(n)
        else:
            measures.append(n)
            if any(h in low for h in RATE_HINTS):
                rates.append(n)
    if not measures:
        # 只有轴 + σ 之类：退回把第一个非轴列当测量
        rest = [n for n in names if n != axis_name]
        if not rest:
            return None, axis_qty, notes
        measures = [rest[0]]
        counts = [n for n in rest[1:]]
        sigmas = []
    first = measures[0]
    unit = 'cps' if first in rates else 'a.u.'
    specs[first] = {'role': 'measure', 'quantity': 'intensity', 'unit': unit}
    for n in measures[1:]:
        specs[n] = {'role': 'measure', 'quantity': 'intensity',
                    'unit': 'cps' if n in rates else 'a.u.'}
    for n in sigmas:
        specs[n] = {'role': 'sigma', 'of': first, 'unit': unit}
    for n in counts:
        specs[n] = {'role': 'counts', 'of': first}
    if rates and counts:
        notes.append(u'同时存在计数率与计数列，可按泊松重建 σ')
    return specs, axis_qty, notes


def parse_generic(ctx, template, path=None, lines=None):
    """通用数值表：不依赖任何预先声明的列名，按单位词根推断语义。

    推断结果**必须**降保真度（模板 fidelity_base 为 F1/F2），因为保真度回答的
    是\"这个数值口径可信到什么程度\"，不是\"解析器有没有跑通\"。
    """
    prefix = ctx['prefix']
    lines = _read_lines(ctx, path, lines)
    delim, n_fields = sniff_delimiter(lines, prefix)
    if n_fields < NUM_MIN_COLS:
        return None

    rows = data_lines(lines, prefix)
    header_idx, header, header_raw = _find_header(lines, prefix, delim)
    notes = []
    # 表头列数必须与数据列数一致，否则表头不可信（导出软件多一列/少一列很常见）
    has_header = header_idx is not None and len(header) == n_fields
    if header_idx is not None and not has_header:
        notes.append(u'表头列数(%d)与数据列数(%d)不一致，表头不可信，按列位置命名'
                     % (len(header), n_fields))
    names = (_dedup_names(header) if has_header
             else ['col%d' % (i + 1) for i in range(n_fields)])
    body = [r for r in rows if len(split_row(r, delim)) == len(names)]
    if has_header and body and body[0].strip() == header_raw:
        body = body[1:]
    if len(body) < NUM_MIN_ROWS:
        return None

    specs, axis_qty, more = _infer_specs(names)
    notes.extend(more)
    if not specs:
        return None

    raw = {n: [] for n in names}
    for r in body:
        for n, v in zip(names, split_row(r, delim)):
            raw[n].append(v)

    # 轴必须是数值且真的在变化：否则说明分隔符或列序判错了。
    # 宁可退回"仅存档"，也不要产出一张轴无意义的图——静默的错比对不上更糟糕。
    axis_name = next(n for n, s in specs.items() if s['role'] == 'axis')
    axis_raw = raw[axis_name]
    numeric_axis = sum(1 for v in axis_raw if _num(v) is not None)
    if numeric_axis < NUM_VALUE_RATIO * len(axis_raw):
        notes.append(u'轴列 `%s` 多为非数值，无法作为自变量' % axis_name)
        return None
    distinct = len({round(_num(v), 9) for v in axis_raw if _num(v) is not None})
    if distinct < 2:
        notes.append(u'轴列 `%s` 无变化（全为同一值），分隔符或列序可能判错' % axis_name)
        return None

    cols = {}
    for n, spec in specs.items():
        if spec['role'] == 'axis':
            cols[n] = [_axis_value(v) for v in raw[n]]
        else:
            cols[n] = [_num(v) for v in raw[n]]

    caps = ['peak_detection']
    if axis_qty == 'wavelength':
        caps.insert(0, 'wavelength_axis')
    if any(s['role'] == 'counts' for s in specs.values()) and \
            any(s['role'] == 'measure' for s in specs.values()):
        caps.append('quantitative_intensity')

    # 语义靠推断 ⇒ 一律 F2（R4）。F1 只能由显式模板声明获得：
    # 保真度回答"这个数值口径可信到什么程度"，不是"解析器跑通了没有"。
    fidelity = 'F2'
    tags = ['generic_table'] + (['spectrum'] if axis_qty == 'wavelength' else [])
    if not has_header:
        notes.append(u'无表头，列名与语义均为位置推断')

    return {
        'columns': cols,
        'column_specs': specs,
        'capabilities': caps,
        'semantic_tags': tags,
        'guessed': True,
        'fidelity_base': fidelity,
        'no_context_required': False,
        'segments_declared': [],
        'segment_count': 0,
        'row_count': len(next(iter(cols.values()), [])),
        # notes 同时给顶层：绑定阶段要拿它生成诊断，嵌在 inferred 里没人会去翻
        'notes': list(notes),
        'inferred': {'delimiter': 'TAB' if delim == '\t' else (delim or 'whitespace'),
                     'header': has_header, 'axis_quantity': axis_qty,
                     'notes': notes},
    }
