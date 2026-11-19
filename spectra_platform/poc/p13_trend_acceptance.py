# -*- coding: utf-8 -*-
"""P13 验收：趋势曲线（同一峰沿一个条件的变化）。

判据分六组：

**A x 解析**：只在无歧义时给数。区间、±、逗号、中文前缀必须拒绝并说明原因——
    猜错的那一次不会有人发现，整条曲线的横轴都是错的而图看起来完全正常。

**B 取数**：窗口内取**最近**的峰而不是最强（按最强会在两条线强度交叉时换线，
    曲线仍然连续）；无峰、多曲线未指定、无 x、坏 x 都必须如实排除并说清。

**C 真实链路**：建库 → index peaks → trend，峰高必须与直接跑配方的结果**逐值
    相同**（同一批数，不是重算）。重复点合成一点，σ 取较大者。

**D 边界**：旧库（无 σ）、空库、库路径不存在、分组过多、--strict 退出码。

**E 统计口径**：重复散布超过测量噪声时打 scatter；无 σ 的点打 no_sigma 且
    图上画空心——"σ 很小"与"σ 不知道"不能用同一种标记。

**F 单位口径**：峰位模式 y 的单位来自轴（nm），不是强度单位（cps）。

所有期望值都由本脚本按定义现算，不从被测代码里取。
"""
import csv
import json
import math
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)

from spectra_core import trend as T                                    # noqa: E402
from spectra_core.index import Index                                   # noqa: E402
from spectra_core.pipeline import Pipeline                             # noqa: E402
from spectra_core.registry import Registry                             # noqa: E402

CHECKS = []
TMP = tempfile.mkdtemp(prefix='p13_trend_')
DATA = os.path.join(TMP, 'data')
DB = os.path.join(TMP, 'idx.db')
OUT = os.path.join(TMP, 'out')


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': u'%s' % detail})
    print(u'  %s %s  %s' % (u'OK  ' if ok else u'FAIL', name, detail))


# ---------------------------------------------------------------- 造数
SPECS = [
    ('p100.csv', '100 W', 800.0, 500.00, 'Ar'),
    ('p150.csv', '150 W', 1200.0, 500.02, 'N2'),
    ('p200a.csv', '200 W', 1600.0, 500.05, 'Ar'),
    ('p200b.csv', '200.0 W', 1640.0, 500.06, 'N2'),
    ('p250.csv', '250 W', 2000.0, 500.08, 'Ar'),
    ('pbad.csv', '100-200 W', 900.0, 500.03, 'Ar'),
]
X0, STEP, N = 480.0, 0.05, 800
random.seed(11)
os.makedirs(DATA, exist_ok=True)


def _spectrum(center, amp):
    xs, ys, sig = [], [], []
    for i in range(N):
        x = X0 + STEP * i
        v = 40.0 + 0.02 * (x - X0)
        t = (x - center) / 0.09
        if abs(t) < 6:
            v += amp * math.exp(-0.5 * t * t)
        xs.append(x)
        noise = random.gauss(0, math.sqrt(max(v, 1.0)))
        ys.append(round(v + noise, 2))
        sig.append(round(math.sqrt(max(v, 1.0)), 4))
    return xs, ys, sig


for _name, _raw, _amp, _c, _gas in SPECS:
    _xs, _ys, _sig = _spectrum(_c, _amp)
    with open(os.path.join(DATA, _name), 'w', encoding='ascii', newline='\n') as f:
        f.write('# p13 synthetic  power=%s gas=%s\n' % (_raw, _gas))
        f.write('wavelength_nm,cps,cps_sigma\n')
        for _x, _y, _s in zip(_xs, _ys, _sig):
            f.write('%.4f,%.3f,%.4f\n' % (_x, _y, _s))

# 宽表：一个文件三条谱，列名即 x
_wide = {}
for _label, _amp in (('100W', 800.0), ('200W', 1600.0), ('300W', 2400.0)):
    _wide[_label] = _spectrum(500.0, _amp)[1]
with open(os.path.join(DATA, 'wide.csv'), 'w', encoding='ascii', newline='\n') as f:
    f.write('# p13 wide table\n')
    f.write('wavelength_nm,' + ','.join(_wide) + '\n')
    for _i in range(N):
        f.write('%.4f,' % (X0 + STEP * _i)
                + ','.join('%.3f' % _wide[k][_i] for k in _wide) + '\n')

idx = Index(DB)
idx.build([DATA], incremental=False)
idx.build_peaks(recipe='standard_single')
idx.close()

print(u'[造数] 6 个单谱 + 1 个宽表（3 列）→ %s' % DATA)

# ---------------------------------------------------------------- A 解析
print()
print(u'A. x 解析')
for text, want in [('100', (100.0, '')), ('100 W', (100.0, 'W')),
                   ('100W', (100.0, 'W')), ('1.5e3', (1500.0, '')),
                   ('0.5 %', (0.5, '%'))]:
    try:
        got = T.parse_number(text)
    except ValueError as e:
        got = u'拒绝(%s)' % e
    add(u'A1 接受 %r' % text, got == want, u'%r' % (got,))

bad_hits = 0
reasons = []
for text in ('100-200', '100±5', '1,5 W', '约 100', '', '100 (设定)'):
    try:
        T.parse_number(text)
        reasons.append(u'%r 被当成数字' % text)
    except ValueError as e:
        bad_hits += 1
        reasons.append(u'%r→%s' % (text, str(e)[:18]))
add('A2 六种歧义写法全部拒绝', bad_hits == 6, u'；'.join(reasons[:3]))
add('A3 单位指数可接受（W·cm^-2）',
    T.parse_number('1.2 W·cm^-2') == (1.2, u'W·cm^-2'))
try:
    T.parse_number('1,5 W')
    _m = u''
except ValueError as _e:
    _m = str(_e)
add('A4 逗号拒绝时把两种读法都写出来',
    u'1.5' in _m and u'1500' in _m, _m[:40])

# ---------------------------------------------------------------- B 取数
print()
print(u'B 取数')
_rows = [
    # 同一对象两个峰：500.00 弱、500.40 强，目标 500.05 → 必须选近的（弱的）
    {'object_id': 'o1', 'path': r'X:\a.csv', 'fidelity': 'F2', 'state': 'parsed',
     'axis_quantity': 'wavelength', 'axis_unit': 'nm', 'measure': 'cps',
     'unit': 'cps', 'position': 500.00, 'height': 100.0, 'sigma': 5.0,
     'pos_u': 0.025, 'snr': 20.0, 'conds': {'power': '10 W'},
     'cond_sources': {'power': 'header'}},
    {'object_id': 'o1', 'path': r'X:\a.csv', 'fidelity': 'F2', 'state': 'parsed',
     'axis_quantity': 'wavelength', 'axis_unit': 'nm', 'measure': 'cps',
     'unit': 'cps', 'position': 500.40, 'height': 900.0, 'sigma': 5.0,
     'pos_u': 0.025, 'snr': 180.0, 'conds': {'power': '10 W'},
     'cond_sources': {'power': 'header'}},
]
_meta = {'recipe': 'standard_single', 'axis': 'wavelength', 'built_at': 'x',
         'objects': 1, 'with_peaks': 1}
ctx = T.collect(_rows, _meta, x_key='power', peak=500.05, tol=0.5)
add('B1 窗口内取最近峰（不是最强）',
    len(ctx['points']) == 1 and abs(ctx['points'][0]['peak_nm'] - 500.00) < 1e-9,
    u'选中 %s nm（强峰在 500.40）'
    % (ctx['points'][0]['peak_nm'] if ctx['points'] else '—'))
add('B2 次近峰高度 ≥ 一半时打 ambiguous',
    'ambiguous' in (ctx['points'][0]['flags'] if ctx['points'] else []),
    str(ctx['points'][0]['flags'] if ctx['points'] else []))

# 必须有一个能用的点，否则 collect 会整体判"没有点"（那是另一条判据）
_rows_ok = _rows + [dict(_rows[0], object_id='o2', position=505.00,
                         height=300.0, conds={'power': '20 W'})]
_ctx2 = T.collect(_rows_ok, _meta, x_key='power', peak=505.0, tol=0.5)
add('B3 窗口内无峰 → no_peak 且给出最近峰位',
    len(_ctx2['points']) == 1 and len(_ctx2['excluded']) == 1
    and _ctx2['excluded'][0]['reason'] == 'no_peak'
    and '500.400' in _ctx2['excluded'][0]['detail'],
    _ctx2['excluded'][0]['detail'] if _ctx2['excluded'] else u'无排除项')

_multi = [dict(_rows[0], measure='100', position=500.0),
          dict(_rows[0], measure='200', position=500.0)]
_multi = _multi + [dict(_rows[0], object_id='o3', measure='cps',
                         position=500.0, conds={'power': '30 W'})]
_ctxb = T.collect(_multi, _meta, x_key='power', peak=500.0, tol=0.5)
_ctx3 = T.collect(_multi, _meta, peak=500.0, tol=0.5, x_from='measure')
add('B4 多曲线未指定 → 排除并给两条出路；measure 模式逐条成点',
    bool(_ctxb['excluded'])
    and _ctxb['excluded'][0]['reason'] == 'ambiguous_measure'
    and u'--x-from measure' in _ctxb['excluded'][0]['detail']
    and sorted(p['x'] for p in _ctx3['points']) == [100.0, 200.0],
    u'ctx=%d 点 / %s' % (len(_ctx3['points']),
                         _ctxb['excluded'][0]['reason'] if _ctxb['excluded'] else u'-'))

_ctx4 = T.collect(_rows + [dict(_rows[0], object_id='o4', conds={},
                                 cond_sources={})],
                  _meta, x_key='power', peak=500.0, tol=0.5)
add('B5 无该条件 → no_x 并列出已登记键',
    _ctx4['excluded'] and _ctx4['excluded'][0]['reason'] == 'no_x'
    and 'power' in _ctx4['excluded'][0]['detail'],
    _ctx4['excluded'][0]['detail'][:60] if _ctx4['excluded'] else u'无')

# ---------------------------------------------------------------- C 真实链路
print()
print(u'C 真实链路')
res = T.run(DB, out_dir=OUT, x_key='power', peak=500.0, tol=1.0)
_rows_all, _meta_all = Index(DB).peak_rows()
_ctx_all = T.collect(_rows_all, _meta_all, x_key='power', peak=500.0, tol=1.0)
_agg = T.aggregate(_ctx_all['points'])
add('C1 4 个条件点（100/150/200/250）且按 x 升序',
    [p['x'] for p in _agg] == [100.0, 150.0, 200.0, 250.0],
    u'x=%s' % [p['x'] for p in _agg])
add('C2 200 W 两个文件合成一点（n=2）',
    [p['n'] for p in _agg] == [1, 1, 2, 1] and [p['x'] for p in _agg]
    == [100.0, 150.0, 200.0, 250.0],
    u'n=%s' % [p['n'] for p in _agg])

# 峰高必须与直接跑配方逐值相同（同一批数，不是重算）
_pipe = Pipeline()
_obj = _pipe.import_file(os.path.join(DATA, 'p100.csv'))[0]
_out = Registry().recipe('standard_single').run(_obj, Registry())
_pk = min(_out.extensions['peaks'], key=lambda p: abs(p['lam'] - 500.0))
_csv = list(csv.DictReader(open(res['files']['csv'], encoding='utf-8-sig')))
_y100 = float([r for r in _csv if float(r['x']) == 100.0][0]['y'])
add('C3 峰高与直接跑配方逐值相同',
    abs(_y100 - _pk['net']) < 1e-9,
    u'trend=%.6f recipe=%.6f' % (_y100, _pk['net']))

# 聚合公式（手算）
_pts = []
for _y, _s in ((10.0, 1.0), (14.0, 1.0)):
    _pts.append({'x': 5.0, 'y': _y, 'y_sigma': _s, 'unit': 'cps', 'series': '',
                 'measure': 'cps', 'peak_nm': 500.0, 'flags': [],
                 'name': 'f', 'path': 'p', 'x_unit': 'W'})
_ag = T.aggregate(_pts)[0]
_exp_meas = math.sqrt(2.0) / 2.0                     # 0.7071
_exp_scat = math.sqrt(2 * 2.0 ** 2 / 1.0) / math.sqrt(2.0)   # 2.0
add('C4 重复点：σ=max(测量标准误, 散布标准误) 与手算一致',
    abs(_ag['sem_meas'] - _exp_meas) < 1e-9
    and abs(_ag['sem_scatter'] - _exp_scat) < 1e-12
    and abs(_ag['y_sigma'] - _exp_scat) < 1e-12,
    u'meas=%.4f scat=%.4f used=%.4f'
    % (_ag['sem_meas'], _ag['sem_scatter'], _ag['y_sigma']))
add('C5 散布超过测量噪声 2 倍 → scatter',
    'scatter' in _ag['flags'], str(_ag['flags']))

for _k, _want in (('csv', '.csv'), ('png', '.png'), ('pdf', '.pdf'),
                  ('report', '_report.md')):
    add('C6 产物 %s 已生成且非空' % _k,
        os.path.isfile(res['files'][_k])
        and os.path.getsize(res['files'][_k]) > 200,
        u'%d bytes' % (os.path.getsize(res['files'][_k])
                       if os.path.isfile(res['files'][_k]) else 0))

_rep = open(res['files']['report'], encoding='utf-8').read()
add('C7 报告写明峰表配方与三件事',
    'standard_single' in _rep and u'必须知道的三件事' in _rep
    and u'x 的不确定度未登记' in _rep)
add('C8 报告列出被排除对象',
    u'被排除的对象' in _rep and 'pbad.csv' in _rep and 'bad_x' in _rep)
add('C9 CSV 的 σ 全为非空正数',
    all(r['y_sigma'] and float(r['y_sigma']) > 0 for r in _csv),
    u'%d 行' % len(_csv))

print()
print(u'D 边界')
# 旧库：σ 与半步长都不存在
OLD = os.path.join(TMP, 'old.db')
shutil.copy(DB, OLD)
_con = sqlite3.connect(OLD)
_con.execute('UPDATE peaks SET sigma=NULL, pos_u=NULL')
_con.commit()
_con.close()
_res_old = T.run(OLD, out_dir=os.path.join(TMP, 'old_out'), x_key='power',
                 peak=500.0, tol=1.0)
_old_csv = list(csv.DictReader(open(_res_old['files']['csv'], encoding='utf-8-sig')))
add('D1 旧库峰高 σ 由信噪比反解并留痕',
    all('sigma_from_snr' in (r['flags'] or '') or r['n'] == '2' for r in _old_csv)
    and all(float(r['y_sigma']) > 0 for r in _old_csv),
    u'%d/%d 行带 sigma_from_snr'
    % (sum(1 for r in _old_csv if 'sigma_from_snr' in (r['flags'] or '')),
       len(_old_csv)))
try:
    T.run(OLD, out_dir=os.path.join(TMP, 'old2'), x_key='power', peak=500.0,
          tol=1.0, metric='center')
    _err = u'没有抛错'
except T.TrendError as e:
    _err = e.code
add('D2 旧库画峰位 → TREND_NO_SIGMA（不画无误差棒的点）',
    _err == 'TREND_NO_SIGMA', _err)

_empty = os.path.join(TMP, 'empty.db')
Index(_empty).close()
try:
    T.run(_empty, out_dir=os.path.join(TMP, 'e'), x_key='power', peak=500.0)
    _err = u'没有抛错'
except T.TrendError as e:
    _err = e.code
add('D3 空库 → TREND_NO_PEAKS', _err == 'TREND_NO_PEAKS', _err)

try:
    T.run(os.path.join(TMP, 'nope.db'), out_dir=os.path.join(TMP, 'n'),
          x_key='power', peak=500.0)
    _err, _made = u'没有抛错', os.path.isfile(os.path.join(TMP, 'nope.db'))
except T.TrendError as e:
    _err, _made = e.code, os.path.isfile(os.path.join(TMP, 'nope.db'))
add('D4 库路径不存在 → TREND_DB_MISSING，且不顺手建空库',
    _err == 'TREND_DB_MISSING' and not _made, u'%s made=%s' % (_err, _made))

try:
    T.split_series([{'series': 's%d' % i, 'points': []} for i in range(9)],
                   series_key='g')
    _err = u'没有抛错'
except T.TrendError as e:
    _err = e.code
add('D5 分组超过 8 条 → TREND_TOO_MANY_SERIES', _err == 'TREND_TOO_MANY_SERIES',
    _err)

_proc = subprocess.run(
    [sys.executable, '-m', 'spectra_core.cli', 'trend', '--db', DB,
     '--x-key', 'power', '--peak', '500', '--tol', '1.0', '--strict',
     '--out', os.path.join(TMP, 'strict')],
    cwd=PLATFORM, capture_output=True, text=True, encoding='utf-8')
add('D6 --strict 有排除项时退出码 1', _proc.returncode == 1,
    u'rc=%d' % _proc.returncode)
_proc0 = subprocess.run(
    [sys.executable, '-m', 'spectra_core.cli', 'trend', '--db', DB,
     '--x-key', 'power', '--peak', '500', '--tol', '1.0', '--quiet',
     '--out', os.path.join(TMP, 'plain')],
    cwd=PLATFORM, capture_output=True, text=True, encoding='utf-8')
add('D7 不加 --strict 时退出码 0（部分排除是常态）', _proc0.returncode == 0,
    u'rc=%d' % _proc0.returncode)

print()
print(u'E 统计与标记')
_ctx_ns = T.collect(
    [dict(_rows[0], object_id='a', sigma=None, snr=None, position=500.0),
     dict(_rows[0], object_id='b', sigma=5.0, snr=None, position=500.1)],
    _meta, x_key='power', peak=500.0, tol=0.5)
add('E1 缺 σ 的点打 no_sigma（不是 σ=0）',
    len(_ctx_ns['points']) == 2
    and 'no_sigma' in _ctx_ns['points'][0]['flags']
    and _ctx_ns['points'][0]['y_sigma'] is None,
    str(_ctx_ns['points'][0]['flags']))
_png, _pdf = T.render([{'key': '', 'label': '',
                        'points': T.aggregate(_ctx_ns['points'])}],
                      os.path.join(TMP, 'mixed.png'), xlabel='x', ylabel='y',
                      note=u'1 个点无不确定度（空心标记）')
add('E2 混合 σ 时仍能出图（空心标记路径）',
    os.path.isfile(_png) and os.path.getsize(_png) > 1000,
    u'%d bytes' % os.path.getsize(_png))

print()
print(u'F 单位口径')
_c_ctx = T.collect(_rows_all, _meta_all, x_key='power', peak=500.0, tol=1.0,
                   metric='center')
_c_agg = T.aggregate(_c_ctx['points'])
add('F1 峰位模式的 y 单位来自轴（nm）',
    all(p['unit'] == 'nm' for p in _c_agg),
    u'%s' % sorted({p['unit'] for p in _c_agg}))
add('F2 峰位模式的 y 值在 500 nm 附近（不是强度）',
    all(499.0 < p['y'] < 501.0 for p in _c_agg),
    u'%s' % [round(p['y'], 3) for p in _c_agg])
add('F3 峰位模式的歧义判据按峰高（不误报）',
    all('ambiguous' not in p['flags'] for p in _c_agg),
    u'%d 点带 ambiguous'
    % sum(1 for p in _c_agg if 'ambiguous' in p['flags']))

print()
print(u'G 宽表（x 来自列名）')
_resw = T.run(DB, out_dir=os.path.join(TMP, 'wide'), x_from='measure',
              peak=500.0, tol=1.0)
add('G1 宽表三条谱各成一点，x=100/200/300 W',
    _resw['points'] == 3
    and [round(p['x']) for s in T.split_series(
        T.aggregate(T.collect(*Index(DB).peak_rows(), x_from='measure',
                              peak=500.0, tol=1.0)['points']))
        for p in s['points']] == [100, 200, 300],
    u'points=%d' % _resw['points'])
add('G2 列名的单位被识别为 W', _resw['x']['unit'] == 'W', _resw['x']['unit'])

# ---------------------------------------------------------------- 汇总
print()
print('=' * 70)
_ok = sum(1 for c in CHECKS if c['ok'])
print(u'P13 趋势曲线：%d/%d 通过' % (_ok, len(CHECKS)))
for c in CHECKS:
    if not c['ok']:
        print(u'  FAIL %s  %s' % (c['name'], c['detail']))
print('=' * 70)
with open(os.path.join(HERE, 'p13_result.json'), 'w', encoding='utf-8') as _fh:
    json.dump({'all_passed': _ok == len(CHECKS), 'total': len(CHECKS),
               'passed': _ok, 'checks': CHECKS}, _fh,
              ensure_ascii=False, indent=1)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if _ok == len(CHECKS) else 1)
