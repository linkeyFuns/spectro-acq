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
        with zipfile.ZipFile(ctx['path']) as z:
            sheets = sheet_names(z)
            header = None
            files = [n for n in z.namelist()
                     if re.match(r'xl/worksheets/sheet\d+\.xml$', n)]
            if files:
                root = ET.fromstring(z.read(sorted(files)[0]))
                first = root.find('.//m:row', NS)
                if first is not None:
                    shared = _shared_strings(z)
                    vals = []
                    for c in first.findall('m:c', NS):
                        v = c.find('m:v', NS)
                        if v is None:
                            continue
                        vals.append(shared[int(v.text)] if c.get('t') == 's' else v.text)
                    header = vals
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        return [{'code': 'XLSX_UNREADABLE', 'evidence': repr(e), 'confidence': 0}]

    out = []
    for t in templates:
        d = t.get('detect', {})
        if d.get('format') != 'xlsx':
            continue
        want = d.get('sheet')
        if want and want not in sheets:
            continue
        need = d.get('header_contains', [])
        if need and not all(any(n in str(h) for h in (header or [])) for n in need):
            continue
        out.append({'template': t, 'confidence': 85,
                    'evidence': 'xlsx sheet=%s header=%s' % (want or sheets[0],
                                                             header)})
    return out


def parse(ctx, chosen):
    t = chosen.get('template') or {}
    d = t.get('detect', {})
    rows, sheet = read_sheet(ctx['path'], d.get('sheet'))
    header_row = int(d.get('header_row', 0))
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

    specs = t.get('columns', {})
    missing = [c for c in specs if c not in cols]
    if missing:
        raise ValueError('模板列在工作表中不存在：%s（表头=%s）' % (missing, header))

    axis_col = next((c for c, s in specs.items() if s.get('role') == 'axis'), None)
    if axis_col is None:
        raise ValueError('模板未声明轴列')
    ai = header.index(axis_col)

    # 按行对齐：轴为空则整行丢弃，其余列保留 None（未知≠0）
    kept = {c: [] for c in specs}
    dropped_rows = 0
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
        'sheet': sheet,
        'n_rows': n,
        'dropped_rows': dropped_rows,
    }


PROBES = [{'id': 'xlsx_table', 'version': '1', 'priority': 120, 'detect': detect}]
PARSERS = [{'id': 'xlsx_table_parse', 'version': '1',
            'probe_id': 'xlsx_table', 'parse': parse}]
