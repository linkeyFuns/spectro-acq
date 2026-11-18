# -*- coding: utf-8 -*-
"""P6 验收：把"通用方法"纳入核心时，不许把"本次数据"一起塞进来。

判据分成两半，缺一不可：

**纳入的部分必须真能用**
  A 比值的不确定度：与闭式解逐位比对（不调被测算子自证），且必须计入增益自身的 σ；
  B 基线分位：q=50 与中位数同值（不是"差不多"），低分位在密峰区确实更低；
  C 平顶：真平顶检出、真峰不误报，判据与采集端 sp_peaks.flat_top 同口径；
  D 标定求解：已知偏移能反解回来，扣掉后再解一次≈0（闭环）；散布大/线不够必须拒绝。

**不纳入的部分必须留下边界**
  E 轴生成只允许模板显式声明；通用兜底对同样的单列文件必须**不生成轴**（F4 存档），
    否则"轴是猜的"会伪装成原生口径流向下游。

所有数值都由闭式解或独立实现算出后比对，没有一处把期望值写死。
"""
import json
import math
import os
import shutil
import statistics
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)

from spectra_core.model import Axis, DataObject, Measure               # noqa: E402
from spectra_core.operators import builtin_operators                   # noqa: E402
from spectra_core.operators.contract import OperatorError               # noqa: E402
from spectra_core.pipeline import Pipeline                              # noqa: E402
from spectra_core.registry import Registry                              # noqa: E402
from spectra_core.report import comparison_table, peaks_table           # noqa: E402
from spectra_core.table_parts import generate_axis                      # noqa: E402

CHECKS = []
TMP = tempfile.mkdtemp(prefix='p6_generality_')


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('[%s] %-52s %s' % ('PASS' if ok else 'FAIL', name, detail))


def close(a, b, tol=1e-9):
    return a is not None and b is not None and abs(a - b) <= tol * max(1.0, abs(b))


def gauss(wl, center, height, width):
    return [height * math.exp(-0.5 * ((x - center) / width) ** 2) for x in wl]


def make_obj(wl, cols, caps=None, sigma_origin='poisson'):
    """cols: [(name, values, sigma_list|None)]"""
    obj = DataObject(id='obj-p6', version=1, created_at='2026-11-17 00:00:00',
                     content_sha256='0' * 64, raw_bytes=0)
    obj.axes = [Axis(name='wavelength_nm', quantity='wavelength', unit='nm',
                     values=list(wl))]
    for name, vals, sig in cols:
        obj.measures.append(Measure(name=name, quantity='intensity', unit='cps',
                                    values=list(vals), sigma=sig,
                                    sigma_origin=sigma_origin if sig else 'none'))
    obj.capabilities = list(caps or ['wavelength_axis', 'quantitative_intensity',
                                     'peak_detection'])
    obj.quality.capabilities = list(obj.capabilities)
    return obj


OPS = builtin_operators()


# ---------------------------------------------------------------- A 比值 σ
def test_ratio_sigma():
    wl = [400.0 + 0.1 * i for i in range(201)]
    lines = [405.0, 410.0, 415.0]
    ha, hb = [1000.0, 800.0, 600.0], [500.0, 400.0, 300.0]
    ya, yb = [0.0] * len(wl), [0.0] * len(wl)
    for c, h in zip(lines, ha):
        for i, v in enumerate(gauss(wl, c, h, 0.15)):
            ya[i] += v
    for c, h in zip(lines, hb):
        for i, v in enumerate(gauss(wl, c, h, 0.15)):
            yb[i] += v
    sa, sb = [50.0] * len(wl), [30.0] * len(wl)
    obj = make_obj(wl, [('A', ya, sa), ('B', yb, sb)])
    ref = [{'wavelength_nm': c, 'species': 'X'} for c in lines]

    o = OPS['peaks.identify'].run(obj, reference=ref, offset_nm=0.0,
                                  window_nm=0.2, group_window_nm=0.25)
    o = OPS['normalize.gain'].run(o, base_measure='A', lines_nm=lines, min_snr=10)
    g = o.extensions['gains']['B']

    # 闭式解（口径：gain 是"非基准列 ÷ 基准列"，即 B/A）
    # u(r)=|r|√((σb/b)²+(σa/a)²)；sd=max(1.4826·MAD, median(u_r))；u(g)=1.2533·sd/√n
    rr, uu = [], []
    for a, b in zip(ha, hb):
        r = b / a
        rr.append(r)
        uu.append(abs(r) * math.hypot(sb[0] / b, sa[0] / a))
    expect_g = statistics.median(rr)
    mad = statistics.median([abs(r - expect_g) for r in rr])
    expect_ug = 1.2533 * max(1.4826 * mad, statistics.median(uu)) / math.sqrt(3)

    add('A1 增益与闭式解一致', close(g['gain'], expect_g, 1e-9),
        'g=%.6f vs %.6f' % (g['gain'], expect_g))
    add('A2 增益 σ 与闭式解一致（含单线测量不确定度）',
        close(g['sigma'], expect_ug, 1e-9),
        'u(g)=%.6f vs %.6f' % (g['sigma'] or -1, expect_ug))
    add('A3 比值全等时 σ 不为 0（不报假精度）',
        g['sigma'] is not None and g['sigma'] > 0,
        'MAD=0 仍给出 u(g)=%.6f' % (g['sigma'] or -1))

    with_ratios = OPS['normalize.ratios'].run(o, base_measure='A', min_snr=10)
    rows = {round(r['ref_nm'], 4): r for r in with_ratios.extensions['ratios']}
    r0 = rows[405.0]
    exp_un = abs(r0['ratio'] / expect_g) * math.hypot(
        uu[0] / rr[0], expect_ug / expect_g)
    add('A4 归一化值 σ 与闭式解一致',
        close(r0['normalized_sigma'], exp_un, 1e-9),
        'u(n)=%.6f vs %.6f' % (r0['normalized_sigma'] or -1, exp_un))
    tab = comparison_table(with_ratios, 'A')
    add('A5 报告表带 σ 列（净比σ/归一化σ/相对σ）',
        all(k in tab[0] for k in ('净比σ', '归一化σ', '相对σ/%')),
        ','.join(tab[0].keys()))

    # 无 σ 输入：不许编。峰做宽（峰顶 7 点近似平）并加确定纹波，
    # 否则"局部噪声"估到的是峰自己的斜率，snr 与峰高无关（=3.46），进不了 10σ 门。
    wl2 = [400.0 + 0.1 * i for i in range(201)]
    ya2, yb2 = [0.0] * len(wl2), [0.0] * len(wl2)
    for c, h in zip(lines, ha):
        for i, v in enumerate(gauss(wl2, c, h, 1.5)):
            ya2[i] += v + (2.0 if i % 2 else -2.0)
    for c, h in zip(lines, hb):
        for i, v in enumerate(gauss(wl2, c, h, 1.5)):
            yb2[i] += v + (2.0 if i % 2 else -2.0)
    obj2 = make_obj(wl2, [('A', ya2, None), ('B', yb2, None)])
    p2 = OPS['peaks.identify'].run(obj2, reference=ref, offset_nm=0.0)
    p2 = OPS['normalize.gain'].run(p2, base_measure='A', lines_nm=lines, min_snr=10)
    g2 = p2.extensions['gains']['B']
    p2 = OPS['normalize.ratios'].run(p2, base_measure='A', min_snr=10)
    ok_rows = [r for r in p2.extensions['ratios'] if r['status'] == 'ok']
    add('A6 无原生 σ 时不冒充泊松（σ 证据等级标 empirical）',
        g2['sigma_basis'] == 'empirical'
        and all(r['sigma_basis'] == 'empirical' for r in ok_rows),
        'gain=%s row=%s' % (g2['sigma_basis'],
                            ok_rows[0]['sigma_basis'] if ok_rows else None))
    snr_max = max(r['snr'] or 0 for r in p2.extensions['identification'])
    add('A7 噪声按全谱估（不再出现 SNR 恒≈3.46 的邻域假象）',
        snr_max > 50, 'max snr=%.1f（旧实现约 3.46）' % snr_max)


# ---------------------------------------------------------- B 基线分位数
def test_baseline_percentile():
    wl = [500.0 + 0.1 * i for i in range(1001)]
    y = [100.0] * len(wl)
    dense = [i for i, x in enumerate(wl) if 505.0 <= x <= 506.9]
    for i in dense:
        y[i] = 200.0
    obj = make_obj(wl, [('S', y, [10.0] * len(wl))])

    med = OPS['clean.baseline_median'].run(obj, half_width_nm=1.5)
    q25 = OPS['clean.baseline_median'].run(obj, half_width_nm=1.5,
                                           method='percentile', q=25)
    q50 = OPS['clean.baseline_median'].run(obj, half_width_nm=1.5,
                                           method='percentile', q=50)
    i0 = dense[len(dense) // 2]
    b_med = med.extensions['baseline']['raw_values'][i0] - med.measures[0].values[i0]
    b_q25 = q25.extensions['baseline']['raw_values'][i0] - q25.measures[0].values[i0]
    add('B1 密峰区中位数本底被抬高（现象先成立）', close(b_med, 200.0, 1e-9),
        'median 本底=%.1f' % b_med)
    add('B2 q=25 贴噪声下沿、不被峰抬高', close(b_q25, 100.0, 1e-9),
        'q25 本底=%.1f（净高 %.1f vs %.1f）'
        % (b_q25, y[i0] - b_q25, y[i0] - b_med))
    same = all(close(a, b, 1e-12) for a, b in
               zip(q50.measures[0].values, med.measures[0].values))
    add('B3 q=50 与中位数逐点同值（向后兼容）', same,
        'method=%s' % med.extensions['baseline']['method'])
    add('B4 方法名与 q 如实落盘',
        q25.extensions['baseline']['method'] == 'window_percentile'
        and q25.extensions['baseline']['q'] == 25,
        str(q25.extensions['baseline']['method']))
    bad = None
    try:
        OPS['clean.baseline_median'].run(obj, method='percentile', q=150)
    except OperatorError as e:
        bad = e.code
    add('B5 非法 q 拒绝而不是静默截断', bad == 'BAD_PARAM', 'code=%s' % bad)


# ------------------------------------------------------------ C 平顶检验
def test_flat_top():
    wl = [500.0 + 0.1 * i for i in range(201)]
    y = gauss(wl, 505.0, 900.0, 0.15)
    for i, x in enumerate(wl):
        if 511.6 <= x <= 512.1:                 # 6 个点一般高 = 削顶指纹
            y[i] = 900.0
    obj = make_obj(wl, [('S', y, [5.0] * len(wl))])
    o = OPS['peaks.find'].run(obj, k_sigma=3.0, min_separation_nm=0.15)
    pk = {round(p['lam'], 2): p for p in o.extensions['peaks']}
    normal = pk[505.0]
    # 平台上现在只剩**两端各一条**（首点严格上升、末点严格下降）；中间的点
    # 两侧都等值，不再逐点成峰。旧实现用 >= 判，平台的 6 个点会各自成峰、
    # 再被 min_separation 拆成 3 条，恰好能取到 512.0。取平台上最靠后那条验。
    _plat = [p for k, p in pk.items() if 511.6 <= k <= 512.2]
    flat = max(_plat, key=lambda p: p['lam']) if _plat else None
    add('C1 真峰不误报平顶',
        normal['flat_top'] is False and normal['n_top'] <= 3,
        'n_top=%d spread=%s' % (normal['n_top'], normal['flat_spread']))
    add('C2 削顶峰被检出（≥4 点、起伏 <3%）',
        flat is not None and flat['flat_top'] is True and flat['n_top'] >= 4
        and flat['flat_spread'] <= 0.03,
        'n_top=%s spread=%s' % (flat['n_top'] if flat else None,
                                flat['flat_spread'] if flat else None))
    add('C3 峰表导出带平顶列',
        '平顶' in peaks_table(o)[0] and '顶面起伏' in peaks_table(o)[0],
        ','.join(peaks_table(o)[0].keys()))
    add('C4 削顶给出可行动的诊断',
        any(d['code'] == 'PEAK_CLIPPED' for d in o.diagnostics),
        [d['evidence'] for d in o.diagnostics if d['code'] == 'PEAK_CLIPPED'])


# ---------------------------------------------------------- D 标定求解
def test_calibrate():
    true = [404.656, 407.783, 435.833, 546.074]
    off = 0.23
    wl = [400.0 + 0.05 * i for i in range(int((560 - 400) / 0.05) + 1)]
    y = [0.0] * len(wl)
    for c in true:
        for i, v in enumerate(gauss(wl, c + off, 1000.0, 0.06)):
            y[i] += v
    obj = make_obj(wl, [('S', y, [10.0] * len(wl))])
    ref = [{'wavelength_nm': c, 'species': 'Hg'} for c in true]

    o = OPS['clean.wavelength_calibrate'].run(obj, reference=ref, window_nm=0.3,
                                              min_lines=3, max_mad_nm=0.10)
    cal = o.extensions['wavelength_calibration']
    add('D1 已知偏移能反解回来（±半步长内）', abs(cal['offset_nm'] - off) <= 0.025,
        '解出 %+.4f（真值 %+.4f，n=%d）' % (cal['offset_nm'], off, cal['n_matched']))
    peak = max(range(len(o.measures[0].values)),
               key=lambda k: o.measures[0].values[k])
    add('D2 扣轴后峰位与参考线重合',
        abs(o.axes[0].values[peak] - true[3]) <= 0.025,
        '%.3f vs %.3f' % (o.axes[0].values[peak], true[3]))
    o2 = OPS['clean.wavelength_calibrate'].run(o, reference=ref, window_nm=0.3)
    add('D3 闭环：再解一次≈0（不重复扣）',
        abs(o2.extensions['wavelength_calibration']['offset_nm']) <= 0.025,
        '第二轮 %+.4f' % o2.extensions['wavelength_calibration']['offset_nm'])

    # 谱峰间距与线表不符（不是单一偏移）→ 必须拒绝，不能硬扣
    y2 = [0.0] * len(wl)
    for c in (404.50, 408.20, 435.40, 546.30):
        for i, v in enumerate(gauss(wl, c, 1000.0, 0.06)):
            y2[i] += v
    obj2 = make_obj(wl, [('S', y2, [10.0] * len(wl))])
    code = None
    try:
        OPS['clean.wavelength_calibrate'].run(obj2, reference=ref, window_nm=0.5,
                                              max_mad_nm=0.10)
    except OperatorError as e:
        code = e.code
    add('D4 残差散布过大时拒绝（CALIB_SCATTER）', code == 'CALIB_SCATTER',
        'code=%s' % code)

    code2 = None
    try:
        OPS['clean.wavelength_calibrate'].run(
            obj, reference=[{'wavelength_nm': 700.0}, {'wavelength_nm': 710.0},
                            {'wavelength_nm': 720.0}], window_nm=0.3)
    except OperatorError as e:
        code2 = e.code
    add('D5 可用线不足时拒绝（INSUFFICIENT_LINES）',
        code2 == 'CALIB_INSUFFICIENT_LINES', 'code=%s' % code2)

    keep = obj
    OPS['clean.wavelength_calibrate'].run(keep, reference=ref, window_nm=0.3,
                                          apply=False)
    add('D6 apply=false 只求解不扣轴（可先看后改）',
        keep.axes[0].values[0] == wl[0], '首点仍为 %.3f' % keep.axes[0].values[0])


# ------------------------------------------------------------ E 轴生成
TPL_TEXT = {
    'name': 'p6_single_column', 'version': '1', 'priority': 130,
    'detect': {'single_column': True},
    'columns': {'intensity_au': {'role': 'measure', 'quantity': 'intensity',
                                 'unit': 'a.u.'}},
    'axis_spec': {'name': 'wavelength_nm', 'quantity': 'wavelength',
                  'unit': 'nm', 'start': 350.0, 'step': 0.1, 'count': 11},
    'capabilities': ['wavelength_axis', 'peak_detection'],
    'semantic_tags': ['spectrum'], 'fidelity_base': 'F0',
}


def write_text(path, n=11, header='intensity_au', comment='# 只有强度列'):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(comment + '\n' + header + '\n')
        for i in range(n):
            f.write('%.3f\n' % (10.0 + i))


_CT = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>
</Types>'''
_RELS = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>'''
_WB = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'''
_WB_RELS = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>
</Relationships>'''


def write_xlsx(path, header, values):
    """最小 xlsx：只写适配器真正读的三部分（workbook / sheet / sharedStrings）。"""
    sst = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
           ' count="1" uniqueCount="1"><si><t>%s</t></si></sst>' % header)
    rows = ['<row r="1"><c r="A1" t="s"><v>0</v></c></row>']
    for i, v in enumerate(values):
        rows.append('<row r="%d"><c r="A%d"><v>%s</v></c></row>'
                    % (i + 2, i + 2, v))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetData>%s</sheetData></worksheet>' % ''.join(rows))
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml', _CT)
        z.writestr('_rels/.rels', _RELS)
        z.writestr('xl/workbook.xml', _WB)
        z.writestr('xl/_rels/workbook.xml.rels', _WB_RELS)
        z.writestr('xl/sharedStrings.xml', sst)
        z.writestr('xl/worksheets/sheet1.xml', sheet)


def test_axis_generation():
    txt = os.path.join(TMP, 'single_col.txt')
    write_text(txt)
    reg = Registry()
    reg.templates.append(dict(TPL_TEXT))
    obj, _ = Pipeline(registry=reg).import_file(txt)
    codes = [d['code'] for d in obj.diagnostics]
    vals = obj.axes[0].values if obj.axes else []
    add('E1 模板声明后可生成等间距轴',
        len(vals) == 11 and close(vals[0], 350.0) and close(vals[-1], 351.0),
        '%s…%s' % (vals[:1], vals[-1:]))
    add('E2 生成轴的对象保真度降为 F1', obj.quality.fidelity == 'F1',
        'fidelity=%s' % obj.quality.fidelity)
    add('E3 生成轴留痕（AXIS_GENERATED + extensions）',
        'AXIS_GENERATED' in codes and obj.extensions.get('axis_spec', {}).get('step') == 0.1,
        ','.join(c for c in codes if 'AXIS' in c))

    # 同样的文件，模板不声明 axis_spec：通用兜底不得凭空造轴
    txt2 = os.path.join(TMP, 'single_col2.txt')
    write_text(txt2, header='signal')
    obj2, _ = Pipeline(registry=Registry()).import_file(txt2)
    add('E4 未声明时绝不生成轴（F4 存档，不猜起点）',
        obj2.quality.fidelity == 'F4'
        and not any(a.quantity == 'wavelength' for a in obj2.axes),
        'fidelity=%s axes=%d' % (obj2.quality.fidelity, len(obj2.axes)))

    xp = os.path.join(TMP, 'two_col.xlsx')
    write_xlsx(xp, 'intensity_au', [3.0, 4.0, 5.0, 6.0, 7.0])
    tpl = dict(TPL_TEXT)
    tpl['detect'] = {'format': 'xlsx', 'header_contains': ['intensity_au']}
    tpl['axis_spec'] = dict(TPL_TEXT['axis_spec'], start=400.0, step=0.5,
                            count=5)
    reg2 = Registry()
    reg2.templates.append(tpl)
    obj3, _ = Pipeline(registry=reg2).import_file(xp)
    vals3 = obj3.axes[0].values if obj3.axes else []
    add('E5 xlsx 单列同样生效（共用同一份生成实现）',
        len(vals3) == 5 and close(vals3[0], 400.0) and close(vals3[-1], 402.0),
        '%s…%s' % (vals3[:1], vals3[-1:]))

    # 声明点数与实际行数不符：按实际行数生成，但必须报出来
    tpl2 = dict(TPL_TEXT)
    tpl2['axis_spec'] = dict(TPL_TEXT['axis_spec'], count=99)
    t3 = os.path.join(TMP, 'mismatch.txt')
    write_text(t3)
    reg3 = Registry()
    reg3.templates.append(tpl2)
    obj4, _ = Pipeline(registry=reg3).import_file(t3)
    add('E6 声明点数与行数不符时告警',
        any(d['code'] == 'AXIS_COUNT_MISMATCH' for d in obj4.diagnostics),
        'n=%d' % len(obj4.axes[0].values))
    bad_vals, bad_info = generate_axis(
        {'name': 'x', 'start': 1.0, 'step': 0.0}, 5)
    add('E7 step=0 被拒绝（轴不会变化）',
        bad_vals is None and u'step' in bad_info.get('error', ''),
        'info=%s' % bad_info.get('error'))


def main():
    print('P6 通用性验收：纳入通用方法 / 守住数据专用边界')
    print('-' * 62)
    test_ratio_sigma()
    test_baseline_percentile()
    test_flat_top()
    test_calibrate()
    test_axis_generation()

    passed = sum(1 for c in CHECKS if c['ok'])
    out = {
        'status': 'ok' if passed == len(CHECKS) else 'fail',
        'p6': u'通用方法纳入核心（比值σ/基线分位/平顶/标定求解/模板轴生成）',
        'checks': CHECKS, 'passed': passed, 'total': len(CHECKS),
        'all_passed': passed == len(CHECKS),
        'failed': [c['name'] for c in CHECKS if not c['ok']],
        'boundaries': [
            u'轴生成只允许模板显式声明；通用兜底不生成轴',
            u'归一化仍要求显式给出基准列与参考线清单，不自动选线',
            u'平滑/线形拟合/响应函数校正不在本批（会改峰形或需新数据模型）',
        ],
    }
    path = os.path.join(HERE, 'p6_result.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('-' * 62)
    print('all_passed = %s  (%d 项)' % (out['all_passed'], len(CHECKS)))
    print(u'结果：%s' % path)
    return 0 if out['all_passed'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
