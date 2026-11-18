# -*- coding: utf-8 -*-
"""外部表格适配器：xlsx（标准库 zipfile + XML，不引入 openpyxl）。

新增这一种格式只做两件事：本文件 + templates/ 下一个 JSON 模板。
spectra_core/ 未做任何修改（core_fingerprint 可验证）。

只读：整个解析过程只用 zipfile 读取，不写工作簿。
"""
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

_PLATFORM = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PLATFORM not in sys.path:
    sys.path.insert(0, _PLATFORM)

from spectra_core.table_parts import (_dedup_names, find_header_row,   # noqa: E402
                                      generate_axis)

NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
_M = '{%s}' % NS['m']


def _col_index(ref):
    letters = re.match(r'[A-Z]+', ref or '').group(0) if ref else 'A'
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _shared_strings(z):
    if 'xl/sharedStrings.xml' not in z.namelist():
        return []
    root = ET.fromstring(z.read('xl/sharedStrings.xml'))
    return [''.join(t.text or '' for t in si.iter(_M + 't'))
            for si in root.findall('m:si', NS)]


def sheet_names(z):
    wb = ET.fromstring(z.read('xl/workbook.xml'))
    return [s.get('name') for s in wb.iter(_M + 'sheet')]


def read_sheet(path, sheet_name=None):
    """返回 (rows, sheet)；rows 为 [[cell_text, ...], ...]。"""
    with zipfile.ZipFile(path) as z:
        names = sheet_names(z)
        idx = 0
        if sheet_name and sheet_name in names:
            idx = names.index(sheet_name)
        files = sorted(n for n in z.namelist()
                       if re.match(r'xl/worksheets/sheet\d+\.xml$', n))
        if idx >= len(files):
            raise ValueError('工作表索引越界：%s' % sheet_name)
        shared = _shared_strings(z)
        root = ET.fromstring(z.read(files[idx]))
    rows = []
    for r in root.findall('.//m:row', NS):
        cells = {}
        for c in r.findall('m:c', NS):
            v = c.find('m:v', NS)
            if v is None or v.text is None:
                continue
            txt = v.text
            if c.get('t') == 's':
                txt = shared[int(txt)]
            cells[_col_index(c.get('r'))] = txt
        if not cells:
            continue
        width = max(cells) + 1
        rows.append([cells.get(i) for i in range(width)])
    return rows, (names[idx] if idx < len(names) else None)


def _num(s):
    if s is None:
        return None
    s = str(s).strip().replace(',', '')
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def detect(ctx, templates):
    ext = os.path.splitext(ctx['name'])[1].lower().lstrip('.')
    if ext not in ('xlsx', 'xlsm'):
        return []
    try:
        rows, sheet0 = read_sheet(ctx['path'])
        with zipfile.ZipFile(ctx['path']) as z:
            sheets = sheet_names(z)
    except (zipfile.BadZipFile, KeyError, ET.ParseError, ValueError) as e:
        return [{'code': 'XLSX_UNREADABLE', 'evidence': repr(e), 'confidence': 0}]

    # 列名行按内容定位，不再假定第 0 行：手工汇总表常在列名上方压
    # `测定顺序` / 单位 / 备注 等元信息行，写死 0 会让全部列名错位。
    hidx, hev = find_header_row(rows)
    header = ([str(c).strip() for c in rows[hidx] if c is not None]
              if 0 <= hidx < len(rows) else [])

    out = []
    for t in templates:
        d = t.get('detect', {})
        if d.get('format') != 'xlsx':
            continue
        want = d.get('sheet')
        if want and want not in sheets:
            continue
        need = d.get('header_contains', [])
        # 判定用**模板自己声明的表头行**，不能用全局定位行：两者不一致时
        # 会出现"靠第 1 行命中、按第 0 行解析"的自相矛盾，报错信息还指向列名。
        hr = d.get('header_row', 0)
        if hr == 'auto':
            check = header
        else:
            try:
                i = int(hr)
            except (TypeError, ValueError):
                i = 0
            check = ([str(c).strip() for c in rows[i] if c is not None]
                     if 0 <= i < len(rows) else [])
        if need and not all(any(n in str(h) for h in check) for n in need):
            continue
        cols = t.get('columns') or {}
        if cols and not all(c in check for c in cols):
            # 模板是精确列映射：声明的列名不在表头里，解析阶段必然会抛
            # "列不存在"。让它先命中，等于把"模板不适用"伪装成"这个文件
            # 处理失败"——批处理里会变成一条查不出原因的 failed。
            continue
        out.append({'template': t, 'confidence': 85,
                    'evidence': 'xlsx sheet=%s header_row=%s header=%s'
                                % (want or sheet0, hr, check)})

    layout = _wide_layout(rows, hidx, hev)
    if layout:
        out.append({
            'template': {'name': 'xlsx_wide_table', 'version': '1',
                         'guessed': True, 'fidelity_base': 'F1',
                         'no_context_required': True,
                         'capabilities': _wide_caps(layout)},
            'confidence': 62,
            'evidence': 'xlsx wide sheet=%s %s measures=%s'
                        % (sheet0, layout['evidence'],
                           [n for _i, n in layout['measure_cols']]),
            'wide': dict(layout, sheet=sheet0, sheets=sheets),
        })
    return out


# ---- 宽表：一列轴 + N 列强度并排 -------------------------------------------
#: 宽表资格线。行数下限不是洁癖：3~7 行的表多是结果汇总而非一条谱，
#: 误判成"宽表光谱"比判成 F4 更糟——后者明确不可用，前者会被当真。
WIDE_MIN_ROWS = 8
WIDE_AXIS_RATIO = 0.9        #: 轴列必须是数值，几乎无例外
WIDE_COL_RATIO = 0.5         #: 强度列允许有缺测（留空/NA），但不能过半
WIDE_COL_MIN = 3


def _num_ratio(values):
    vals = [v for v in values if v is not None and str(v).strip()]
    if not vals:
        return 0.0, 0
    ok = sum(1 for v in vals if _num(v) is not None)
    return ok / float(len(vals)), ok


def _axis_meta(name):
    """按列名判轴语义，返回 (quantity, unit, 是否命中词根)。"""
    from spectra_core.table_parts import AXIS_HINTS
    low = (name or '').lower()
    for hints, qty, unit in AXIS_HINTS:
        if any(h in low for h in hints):
            return qty, unit, True
    return 'index', 'index', False


def _wide_caps(wide):
    caps = ['quantitative_intensity', 'peak_detection']
    if _axis_meta(wide['axis_name'])[0] == 'wavelength':
        caps.insert(0, 'wavelength_axis')
    return caps


def _wide_layout(rows, hidx, evidence=''):
    """识别宽表布局；不成立返回 None。

    形态：第 0 列是逐行可比的轴（数值），右边并排放若干条强度列。
    这是多曲线导出与手工汇总的主流形态——按"一文件一对象"的旧口径读，
    第 2 条之后的谱会被整列丢掉，且不报错。
    """
    if hidx is None or hidx < 0:
        hidx = 0
    if hidx >= len(rows):
        return None
    body = rows[hidx + 1:]
    if len(body) < WIDE_MIN_ROWS:
        return None
    width = max([len(rows[hidx])] + [len(r) for r in body])
    if width < 2:
        return None
    header = rows[hidx]
    names = []
    for i in range(width):
        raw = header[i] if i < len(header) else None
        names.append(('' if raw is None else str(raw).strip()) or 'col%d' % (i + 1))

    axis_ratio, axis_n = _num_ratio([r[0] if r else None for r in body])
    if axis_ratio < WIDE_AXIS_RATIO or axis_n < WIDE_MIN_ROWS:
        return None

    measures, dropped = [], []
    for i in range(1, width):
        ratio, n = _num_ratio([r[i] if i < len(r) else None for r in body])
        if ratio >= WIDE_COL_RATIO and n >= WIDE_COL_MIN:
            measures.append((i, names[i]))
        else:
            dropped.append({'column': names[i], 'index': i,
                            'numeric': n, 'ratio': round(ratio, 3)})
    if not measures:
        return None
    # 列名可能重名（同一组测两遍）或为空：去重后仍要能区分是哪一列
    clean = _dedup_names([n for _i, n in measures])
    measures = [(i, nm) for (i, _old), nm in zip(measures, clean)]
    return {'axis_index': 0, 'axis_name': names[0], 'measure_cols': measures,
            'header_row': hidx, 'dropped': dropped,
            'n_rows': len(body), 'evidence': evidence or 'wide'}


def parse(ctx, chosen):
    # 宽表：一个文件里并排多条谱，产出多个对象。列角色没有模板依据，
    # 全部按推断处理（guessed），保真度上限 F1、实际落 F2。
    if chosen.get('wide'):
        return _parse_wide(ctx, chosen, chosen['wide'])
    t = chosen.get('template') or {}
    d = t.get('detect', {})
    rows, sheet = read_sheet(ctx['path'], d.get('sheet'))
    hr = d.get('header_row', 0)
    if hr == 'auto':
        # 表头行交给内容判据：同一份模板要能吃"带标题行"和"不带标题行"两种导出
        hr, _ev = find_header_row(rows)
        if hr < 0:
            hr = 0
    header_row = int(hr)
    if len(rows) <= header_row:
        raise ValueError('工作表为空：%s' % sheet)
    header = [str(h).strip() if h is not None else '' for h in rows[header_row]]
    body = rows[header_row + 1:]

    cols = {h: [] for h in header if h}
    for r in body:
        for i, h in enumerate(header):
            if not h:
                continue
            cols[h].append(r[i] if i < len(r) else None)

    specs = dict(t.get('columns', {}))
    gen = t.get('axis_spec') or None
    gen_name = gen.get('name') if gen else None
    axis_col = next((c for c, s in specs.items() if s.get('role') == 'axis'), None)

    # 轴可以由模板声明生成（文件里没有该列）。生成口径与文本解析共用一份实现。
    axis_generated = False
    if gen_name and gen_name not in cols and (axis_col is None
                                              or axis_col == gen_name):
        axis_generated = True
        axis_col = gen_name
        specs.setdefault(gen_name, {'role': 'axis',
                                    'quantity': gen.get('quantity', 'wavelength'),
                                    'unit': gen.get('unit', 'nm')})

    missing = [c for c in specs if c not in cols and c != axis_col]
    if missing:
        raise ValueError('模板列在工作表中不存在：%s（表头=%s）' % (missing, header))
    if axis_col is None:
        raise ValueError('模板未声明轴列')
    if not axis_generated and axis_col not in header:
        raise ValueError('轴列 `%s` 不在工作表中，且模板未声明 axis_spec' % axis_col)
    ai = header.index(axis_col) if axis_col in header else None

    kept = {c: [] for c in specs}
    dropped_rows = 0
    if axis_generated:
        # 轴要生成：没有"轴为空就丢行"的依据，改为"整行没有任何数值才丢"
        body_rows = []
        for r in body:
            row = {}
            for c in specs:
                if c == axis_col:
                    continue
                i = header.index(c) if c in header else None
                row[c] = _num(r[i]) if i is not None and i < len(r) else None
            if all(v is None for v in row.values()):
                dropped_rows += 1
                continue
            body_rows.append(row)
        vals, axis_gen = generate_axis(gen, len(body_rows))
        if vals is None:
            raise ValueError('axis_spec 无法生成轴：%s' % axis_gen.get('error'))
        axis_gen = dict(axis_gen, name=axis_col,
                        source='template:%s' % t.get('name'))
        for k, row in enumerate(body_rows):
            kept[axis_col].append(vals[k])
            for c, v in row.items():
                kept[c].append(v)
    else:
        # 按行对齐：轴为空则整行丢弃，其余列保留 None（未知≠0）
        axis_gen = None
        for r in body:
            av = _num(r[ai] if ai < len(r) else None)
            if av is None:
                dropped_rows += 1
                continue
            for c in specs:
                i = header.index(c)
                raw = r[i] if i < len(r) else None
                kept[c].append(av if c == axis_col else _num(raw))

    n = len(kept[axis_col])
    return {
        'columns': kept,
        'column_specs': specs,
        'guessed': bool(t.get('guessed')),
        'capabilities': list(t.get('capabilities', [])),
        'semantic_tags': list(t.get('semantic_tags', [])),
        'fidelity_base': t.get('fidelity_base'),
        'axis_generated': axis_gen,
        'sheet': sheet,
        'n_rows': n,
        'dropped_rows': dropped_rows,
    }


def _parse_wide(ctx, chosen, wide):
    """按宽表布局投影成 N 个草案：每条强度列一条谱，共用同一根轴。

    轴值逐行取真值（不生成、不外推）；轴为空的行整行丢弃——未知≠0。
    """
    rows, sheet = read_sheet(ctx['path'], wide.get('sheet'))
    hidx = int(wide['header_row'])
    body = rows[hidx + 1:]
    axis_raw = [_num(r[0] if r else None) for r in body]
    keep = [k for k, v in enumerate(axis_raw) if v is not None]
    if not keep:
        raise ValueError('宽表轴列 `%s` 全为空' % wide['axis_name'])
    axis = [axis_raw[k] for k in keep]

    qty, unit, axis_hit = _axis_meta(wide['axis_name'])
    notes = [u'宽表布局：轴列 `%s`（第 %d 行表头），强度列并排 %d 条'
             % (wide['axis_name'], hidx + 1, len(wide['measure_cols']))]
    if not axis_hit:
        notes.append(u'轴列名无单位线索，按 index 处理')

    objs = []
    for idx, label in wide['measure_cols']:
        vals = [_num(body[k][idx] if idx < len(body[k]) else None) for k in keep]
        objs.append({
            'columns': {wide['axis_name']: list(axis), label: vals},
            'column_specs': {
                wide['axis_name']: {'role': 'axis', 'quantity': qty,
                                    'unit': unit},
                label: {'role': 'measure', 'quantity': 'intensity',
                        'unit': 'a.u.', 'label': label},
            },
            'capabilities': _wide_caps(wide),
            'semantic_tags': ['spectrum', 'external_table', 'wide_table'],
            'guessed': True,
            'fidelity_base': 'F1',
            'no_context_required': True,
            'label': label,
            'notes': list(notes),
        })
    return {
        'objects': objs,
        'wide': {
            'sheet': sheet, 'header_row': hidx, 'axis': wide['axis_name'],
            'measures': [n for _i, n in wide['measure_cols']],
            'dropped': list(wide.get('dropped') or []),
            'sheets': list(wide.get('sheets') or []),
            'n_rows': len(keep),
        },
    }


PROBES = [{'id': 'xlsx_table', 'version': '1', 'priority': 120, 'detect': detect}]
PARSERS = [{'id': 'xlsx_table_parse', 'version': '1',
            'probe_id': 'xlsx_table', 'parse': parse}]
