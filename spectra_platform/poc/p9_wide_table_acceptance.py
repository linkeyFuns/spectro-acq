# -*- coding: utf-8 -*-
"""P9 验收：宽表多曲线（一个文件里并排多条谱）。

为什么单独一轮：真实数据里"一列波长 + 右边并排若干列强度"是最常见的手工
汇总形态。旧口径"一文件一对象"会把第 2 条之后的列整列丢掉，而且不报错——
产物看起来完全正常，只是少了七条谱。

判据分七组：

**A 表头定位**：元信息压在列名上方、纯数字无表头、数据里夹缺失标记，
    三种形态都要定位到正确的那一行。

**B 宽表识别**：数值列成立才认；列名重复要能区分；空列跳过并记账；
    首列不是数值（分类表）或行数太少，一律不认——误判比判成 F4 更糟。

**C 多对象**：id 与内容键必须唯一（否则 8 条谱会互相覆盖）；来源哈希必须
    仍是文件字节；轴与每条强度逐值等于生成时的解析式。

**D 批处理**：一文件 N 行、N 套产物、断点续跑仍生效。

**E 兼容**：普通两列 CSV、旧模板 xlsx、无法解析的文件，行为都不能变。

**F 索引**：files 一行、objects N 行；峰位索引按 object_id 各归各位。

**G 真实数据**：拿实验室实际汇总表跑一遍，核对条数/点数/轴范围。

所有期望值都由生成数据时的解析式现算，不从被测代码里取。
"""
import hashlib
import math
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)

from spectra_core.batch import run_batch                              # noqa: E402
from spectra_core.index import Index                                  # noqa: E402
from spectra_core.pipeline import Pipeline, probe, read_context       # noqa: E402
from spectra_core.registry import Registry                            # noqa: E402
from spectra_core.table_parts import find_header_row                  # noqa: E402

CHECKS = []
TMP = tempfile.mkdtemp(prefix='p9_wide_')


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('[%s] %-56s %s' % ('PASS' if ok else 'FAIL', name, detail))


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


# ---- 造 xlsx（只写 adapter 真正会读的三个部件）----------------------------
def _esc(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


def _ref(ci, ri):
    s, n = '', ci + 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return '%s%d' % (s, ri)


def make_xlsx(path, rows):
    strings, idx = [], {}

    def sid(s):
        if s not in idx:
            idx[s] = len(strings)
            strings.append(s)
        return idx[s]

    body = []
    for ri, row in enumerate(rows, 1):
        cells = []
        for ci, v in enumerate(row):
            if v is None or v == '':
                continue
            ref = _ref(ci, ri)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                cells.append('<c r="%s"><v>%.15g</v></c>' % (ref, float(v)))
            else:
                cells.append('<c r="%s" t="s"><v>%d</v></c>' % (ref, sid(v)))
        if cells:
            body.append('<row r="%d">%s</row>' % (ri, ''.join(cells)))
    NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    RNS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
    CT = 'http://schemas.openxmlformats.org/package/2006/content-types'
    sheet = ('<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="%s">'
             '<sheetData>%s</sheetData></worksheet>') % (NS, ''.join(body))
    sst = ('<?xml version="1.0" encoding="UTF-8"?><sst xmlns="%s">%s</sst>'
           % (NS, ''.join('<si><t>%s</t></si>' % _esc(s) for s in strings)))
    # 必须写成**结构合法的 OPC 包**（[Content_Types] + 两级 rels + r:id）。
    # 早期只写 workbook/sharedStrings/worksheet 三件，自解 XML 的读法能凑合，
    # 但那不是合法 xlsx：Excel、openpyxl、LibreOffice 都打不开。夹具不能
    # 因为"被测实现当时读得懂"就把非法结构当成格式契约。
    wb = ('<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="%s" '
          'xmlns:r="%s"><sheets><sheet name="Sheet1" sheetId="1" '
          'r:id="rId1"/></sheets></workbook>') % (NS, RNS)
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="%s">'
          '<Default Extension="rels" ContentType="application/'
          'vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/workbook.xml" ContentType="application/'
          'vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
          '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="'
          'application/vnd.openxmlformats-officedocument.spreadsheetml.'
          'worksheet+xml"/>'
          '<Override PartName="/xl/sharedStrings.xml" ContentType="'
          'application/vnd.openxmlformats-officedocument.spreadsheetml.'
          'sharedStrings+xml"/></Types>') % CT
    pkg_rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns='
                '"%s"><Relationship Id="rId1" Type="%s/officeDocument" '
                'Target="xl/workbook.xml"/></Relationships>') % (PKG, RNS)
    wb_rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns='
               '"%s"><Relationship Id="rId1" Type="%s/worksheet" '
               'Target="worksheets/sheet1.xml"/>'
               '<Relationship Id="rId2" Type="%s/sharedStrings" '
               'Target="sharedStrings.xml"/></Relationships>'
               ) % (PKG, RNS, RNS)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml', ct)
        z.writestr('_rels/.rels', pkg_rels)
        z.writestr('xl/workbook.xml', wb)
        z.writestr('xl/_rels/workbook.xml.rels', wb_rels)
        z.writestr('xl/sharedStrings.xml', sst)
        z.writestr('xl/worksheets/sheet1.xml', sheet)
    return path


def tmpfile(name):
    return os.path.join(TMP, name)


# ======================================================================
print('=' * 62)
print('A 表头定位（只依赖内容）')
print('=' * 62)
add('A1 标准表头在第 0 行',
    find_header_row([['波长', '强度'], ['350', '1.5'], ['350.1', '2.1']])[0] == 0)
add('A2 元信息压在列名上方 → 仍取列名行',
    find_header_row([['测定顺序', '1', '2', '4'],
                     ['波长', 'A', 'B', 'C'],
                     ['350', '10', '20', '30'],
                     ['350.1', '11', '21', '31']])[0] == 1)
add('A3 纯数字无表头 → -1（不把首行数据当列名）',
    find_header_row([['350', '1.5'], ['350.1', '2.1'], ['350.2', '3.0']])[0] == -1)
add('A4 数据行夹缺失标记仍能定位',
    find_header_row([['波长', '强度'], ['350', '1.5'], ['350.1', '--'],
                     ['350.2', '3.0']])[0] == 0)
# 元信息行本身带数字（测定顺序 1/2/4），不能因此被当成数据行
r5 = find_header_row([['测定顺序', '1', '2', '4', '5'],
                      ['波长', 'A', 'B', 'C', 'D'],
                      ['350', '1', '2', '3', '4'],
                      ['350.1', '2', '3', '4', '5']])
add('A5 元信息行含数字也不误判为数据', r5[0] == 1, r5[1])

# ======================================================================
print('=' * 62)
print('B 宽表识别')
print('=' * 62)
# 160 点、步长 0.1：少于基线窗口宽度的演示数据会被配方前置检查拦下，
# 那是"数据太短"而不是"宽表读错了"，混在一起就看不出真正要验的东西。
XS = [400.0 + 0.1 * k for k in range(160)]


def gauss(x, c, w, h, base):
    return base + h * math.exp(-((x - c) / w) ** 2)


# 三条谱各自一个峰，位置/高度都不同：读串列会立刻在逐值比对上露出来
COLS = {
    'A': [gauss(x, 402.0, 0.35, 800.0, 100.0) for x in XS],
    'B': [gauss(x, 405.5, 0.40, 500.0, 120.0) for x in XS],
    'C': [gauss(x, 408.0, 0.30, 1200.0, 90.0) for x in XS],
}
base_rows = [['波长', 'A', 'B', 'C']] + [
    [XS[k]] + [COLS[c][k] for c in ('A', 'B', 'C')] for k in range(len(XS))]
def wide_of(path):
    """宽表候选（没有候选就返回 None，不假定探测一定命中）。"""
    c = probe(read_context(path), Registry())
    return next((x['wide'] for x in c if x.get('wide')), None)


p1 = make_xlsx(tmpfile('w3.xlsx'), base_rows)
cand = probe(read_context(p1), Registry())
wide = wide_of(p1)
add('B1 三列强度 → 三列测量', wide and len(wide['measure_cols']) == 3,
    [n for _i, n in (wide or {}).get('measure_cols', [])])
add('B2 轴取首列', wide and wide['axis_name'] == u'波长')

# 空列夹在中间：B 全空，后面的 C 仍要收进来
rows_gap = [['波长', 'A', 'gap', 'C']] + [
    [XS[k], COLS['A'][k], None, COLS['C'][k]] for k in range(len(XS))]
p2 = make_xlsx(tmpfile('w_gap.xlsx'), rows_gap)
w2 = wide_of(p2) or {}
add('B3 空列跳过且不吞掉右侧列',
    [n for _i, n in w2.get('measure_cols', [])] == ['A', 'C']
    and len(w2.get('dropped') or []) == 1,
    'kept=%s dropped=%s' % ([n for _i, n in w2.get('measure_cols', [])],
                            [d['column'] for d in w2.get('dropped') or []]))

# 列名重复：去重后必须仍能区分是哪一列
rows_dup = [['波长', 'x', 'x']] + [[XS[k], COLS['A'][k], COLS['B'][k]]
                                   for k in range(len(XS))]
p3 = make_xlsx(tmpfile('w_dup.xlsx'), rows_dup)
w3 = wide_of(p3) or {}
names = [n for _i, n in w3.get('measure_cols', [])]
add('B4 列名重复 → 去重后仍唯一', len(names) == 2 and len(set(names)) == 2, names)

# 首列文本（分类表）不能当宽表
rows_cat = [['样品', '值1', '值2']] + [['s%d' % k, k, k * 2] for k in range(12)]
p4 = make_xlsx(tmpfile('cat.xlsx'), rows_cat)
add('B5 首列非数值 → 不认宽表', wide_of(p4) is None)

# 行数太少
rows_short = [['波长', 'A', 'B']] + [[400 + k, k, k * 2] for k in range(4)]
p5 = make_xlsx(tmpfile('short.xlsx'), rows_short)
add('B6 行数不足 → 不认宽表', wide_of(p5) is None)

# 置信度不能压过显式模板
add('B7 宽表置信度低于显式模板（模板优先）',
    all(c['confidence'] < 85 for c in cand if c.get('wide')),
    [c['confidence'] for c in cand])

# ======================================================================
print('=' * 62)
print('C 多对象（一文件多条谱）')
print('=' * 62)
pipe = Pipeline()
objs = pipe.import_paths(p1)
add('C1 对象数 = 谱数', len(objs) == 3, len(objs))
add('C2 对象 id 唯一', len({o.id for o in objs}) == 3)
add('C3 内容键唯一（否则仓库会去重合并）',
    len({o.content_sha256 for o in objs}) == 3)
add('C4 来源哈希仍是文件字节',
    all(o.provenance.source_sha256.get(os.path.abspath(p1)) == sha(p1)
        for o in objs))
add('C5 轴逐值等于生成式',
    all(len(o.axes[0].values) == len(XS)
        and max(abs(a - b) for a, b in zip(o.axes[0].values, XS)) < 1e-9
        for o in objs))
ok_vals, worst = True, 0.0
for o in objs:
    name = o.measures[0].name
    got = list(o.measures[0].values)
    if len(got) != len(COLS[name]):
        ok_vals = False
        continue
    for a, b in zip(got, COLS[name]):
        d = abs(a - b)
        worst = max(worst, d)
        if d > 1e-9 * max(1.0, abs(b)):
            ok_vals = False
add('C6 每条谱逐值等于它那一列', ok_vals, 'max|Δ|=%.2e' % worst)
add('C7 三条谱共用同一根轴',
    len({tuple(o.axes[0].values) for o in objs}) == 1)
add('C8 推断语义 → F2 且写明是推断',
    all(o.quality.fidelity == 'F2' for o in objs)
    and all('SEMANTICS_GUESSED' in {d['code'] for d in o.diagnostics}
            for o in objs))
add('C9 每条都有 WIDE_TABLE 说明',
    all('WIDE_TABLE' in {d['code'] for d in o.diagnostics} for o in objs))

# 同一文件重复导入：应复用而不是翻倍
pipe2 = Pipeline()
pipe2.import_paths(p1)
again = pipe2.import_paths(p1)
add('C10 重复导入复用同一批对象', len(again) == 3
    and {o.id for o in again} == {o.id for o in objs})

# ======================================================================
print('=' * 62)
print('D 批处理')
print('=' * 62)
indir = os.path.join(TMP, 'in')
outdir = os.path.join(TMP, 'out')
os.makedirs(indir, exist_ok=True)
shutil.copy2(p1, os.path.join(indir, 'w3.xlsx'))
reg = Registry()
res = run_batch([indir], outdir, 'standard_single', reg, plot=False)
rows = res['rows']
add('D1 一文件出三行（逐谱记账）', len(rows) == 3,
    [r.get('label') for r in rows])
add('D2 汇总谱数 = 3', res['summary'].get('objects') == 3)
add('D3 全部 ok', res['summary'].get('ok') == 3,
    '; '.join('%s=%s' % (r.get('label'), r.get('code') or r['status'])
              for r in rows if r['status'] != 'ok'))
outs = [o for r in rows for o in (r.get('outputs') or [])]
add('D4 每谱分到自己的产物', len(outs) == 3 * len(rows[0]['outputs']),
    '%d 个产物' % len(outs))
add('D5 产物名带列名',
    all(any(('-A' in os.path.basename(o)) or ('-B' in os.path.basename(o))
            or ('-C' in os.path.basename(o)) for o in (r.get('outputs') or []))
        for r in rows))
res2 = run_batch([indir], outdir, 'standard_single', reg, plot=False)
add('D6 断点续跑：第二次全跳过', res2['summary'].get('skipped') == 3,
    res2['summary'].get('skipped'))

# ======================================================================
print('=' * 62)
print('E 兼容（旧口径不能被改坏）')
print('=' * 62)
csvp = tmpfile('two_col.csv')
with open(csvp, 'w', encoding='utf-8') as f:
    f.write('wavelength,intensity\n')
    for k in range(12):
        f.write('%.1f,%.1f\n' % (400 + 0.1 * k, 100 + k))
o_csv = Pipeline().import_paths(csvp)
add('E1 两列 CSV 仍是单对象单曲线',
    len(o_csv) == 1 and len(o_csv[0].measures) == 1)

# 旧模板：表头第 0 行、列名 1/2/3 —— 模板优先，一个对象三条曲线
rows_tpl = [['波长', '1', '2', '3']] + [
    [XS[k], COLS['A'][k], COLS['B'][k], COLS['C'][k]] for k in range(len(XS))]
p6 = make_xlsx(tmpfile('tpl.xlsx'), rows_tpl)
o_tpl = Pipeline().import_paths(p6)
add('E2 模板命中时仍走模板（一对象三曲线）',
    len(o_tpl) == 1 and len(o_tpl[0].measures) == 3,
    [(o.measures[0].name, len(o.measures)) for o in o_tpl])

binp = tmpfile('blob.bin')
with open(binp, 'wb') as f:
    f.write(b'\x00\x01\x02' * 400)
o_bin = Pipeline().import_paths(binp)
add('E3 无法解析的文件仍是 F4 单对象',
    len(o_bin) == 1 and o_bin[0].quality.fidelity == 'F4')

# ======================================================================
print('=' * 62)
print('F 索引（files 一行 / objects 多行）')
print('=' * 62)
db = os.path.join(TMP, 'idx.sqlite')
idx = Index(db)
stat = idx.build([indir], registry=Registry(), rules=[])
print('      build:', {k: stat.get(k) for k in ('parsed', 'errors', 'unparsed')})
n_files = idx.db.execute('SELECT COUNT(*) c FROM files').fetchone()['c']
n_obj = idx.db.execute('SELECT COUNT(*) c FROM objects').fetchone()['c']
add('F1 一个文件仍只占一行 files', n_files == 1, 'files=%d' % n_files)
add('F2 objects 收全三条谱', n_obj == 3, 'objects=%d' % n_obj)
ids = {r['id'] for r in idx.db.execute('SELECT id FROM objects')}
# 对象 id 由「文件哈希 + 路径」派生，必须拿**同一个路径**的导入结果来比；
# 拿另一份副本比会全部不等，而那是 id 设计的正确行为。
ref = Pipeline().import_paths(os.path.join(indir, 'w3.xlsx'))
add('F3 索引里的对象 id 与同路径导入一致', ids == {o.id for o in ref},
    len(ids))

# ======================================================================
print('=' * 62)
print('G 真实汇总表')
print('=' * 62)
REAL = os.path.join(PLATFORM, '_work_realdata', 'in', u'波长测定数据汇总.xlsx')
if os.path.isfile(REAL):
    ro = Pipeline().import_paths(REAL)
    ax = ro[0].axes[0].values if ro else []
    add('G1 真实表出 8 条谱', len(ro) == 8, len(ro))
    add('G2 每条 1001 点', all(len(o.measures[0].values) == 1001 for o in ro))
    add('G3 轴 350–450 nm、步长 0.1',
        ax and abs(ax[0] - 350.0) < 1e-9 and abs(ax[-1] - 450.0) < 1e-9
        and abs((ax[1] - ax[0]) - 0.1) < 1e-9,
        '%s..%s' % (ax[0] if ax else '?', ax[-1] if ax else '?'))
    add('G4 列名原样保留（含中文重测后缀）',
        [o.measures[0].name for o in ro] ==
        ['1', '2', '3_1', '3_2', '3_3', '3_0', u'3_2重测', u'3_2重测2'],
        [o.measures[0].name for o in ro])
else:
    add('G1 真实表未找到（跳过）', True, REAL)

# ======================================================================
print('-' * 62)
bad = [c for c in CHECKS if not c['ok']]
print('all_passed = %s  (%d 项)' % (not bad, len(CHECKS)))
if bad:
    for c in bad:
        print('  FAIL %s  %s' % (c['name'], c['detail']))

import json                                                        # noqa: E402
with open(os.path.join(HERE, 'p9_result.json'), 'w', encoding='utf-8') as f:
    json.dump({'checks': CHECKS, 'all_passed': not bad}, f,
              ensure_ascii=False, indent=1)
print('结果：%s' % os.path.join(HERE, 'p9_result.json'))
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if not bad else 1)
