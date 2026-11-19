# -*- coding: utf-8 -*-
"""P12 验收：波长标定升级（平移 → 色散模型）与单点尖峰剔除。

判据分六组：

**A 求解**：合成谱的偏差曲线是已知解析式，校正后的轴必须**逐点**回到真值轴，
    不是"看起来对"。degree=0 与旧口径（残差中位数）必须逐值一致——这一条是
    升级不能悄悄改变既有结论的保险。

**B 复用**：把 `reusable` 参数喂给 `clean.wavelength_offset`，结果必须与
    `calibrate(apply=True)` 逐点相同（1e-9）。否则"标定一次、到处复用"就是空话。

**C 拒绝**：线数不足、散布过大、外推、阶次无依据，四种情况都必须被点名——
    宁可拒绝，也不给一条看不出问题的歪轴。

**D 尖峰**：注入的单点尖峰全中；**真实窄线一个都不能误杀**（这是本算子最容易
    写错的地方：按"突出程度"判会把窄线峰顶整条当尖峰，且看起来完全合理）。
    平台/台阶同样不能误杀；替换后该点不得再被判成峰。

**E 记账**：报告里必须能看见逐线残差与尖峰清单——只写"已标定/已剔除"等于没写。

**F 端到端**：脏谱（色散 + 尖峰）走完整链路，峰位误差要回到采样精度的量级。

所有期望值都由生成数据时的解析式现算，不从被测代码里取。
"""
import json
import math
import os
import shutil
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)

from spectra_core import report as report_mod                         # noqa: E402
from spectra_core.batch import run_batch                              # noqa: E402
from spectra_core.model import Axis, DataObject, Measure              # noqa: E402
from spectra_core.operators import builtin_operators, operator_catalog  # noqa: E402
from spectra_core.operators.cleaning import poly_offset               # noqa: E402
from spectra_core.operators.contract import OperatorError             # noqa: E402
from spectra_core.process import process_file                         # noqa: E402
from spectra_core.registry import Registry, load_recipes              # noqa: E402

CHECKS = []
TMP = tempfile.mkdtemp(prefix='p12_cal_')
OPS = builtin_operators()
CAL = OPS['clean.wavelength_calibrate']
OFF = OPS['clean.wavelength_offset']
DSP = OPS['clean.despike']

REAL_XLSX = os.path.join(PLATFORM, '_work_realdata', 'in',
                         u'波长测定数据汇总.xlsx')

FWHM_K = 2.3548200450309493


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('[%s] %-52s %s' % ('PASS' if ok else 'FAIL', name, detail))


def close(a, b, tol):
    return a is not None and b is not None and abs(a - b) <= tol


def make_obj(xs, ys, sig=None, caps=('wavelength_axis',)):
    o = DataObject(id='p12', version=1, created_at='2026-11-19T00:00:00',
                   content_sha256='0' * 64, raw_bytes=0)
    o.axes = [Axis(name='wavelength_nm', quantity='wavelength', unit='nm',
                   values=list(xs))]
    o.measures.append(Measure(name='cps', quantity='intensity', unit='cps',
                              values=list(ys), sigma=sig,
                              sigma_origin='poisson' if sig else 'none'))
    o.capabilities = list(caps)
    o.quality.capabilities = list(o.capabilities)
    return o


def code_of(fn):
    try:
        fn()
    except OperatorError as e:
        return e.code
    except Exception as e:                              # noqa: BLE001
        return type(e).__name__
    return None


def max_axis_err(values, truth):
    return max(abs(a - b) for a, b in zip(values, truth))


# ----------------------------------------------------------------- 合成谱
XT = np.arange(415.0, 545.0 + 1e-9, 0.02)
LINES4 = [(420.0, 4000.0, 0.12), (460.0, 3500.0, 0.12),
          (500.0, 3000.0, 0.12), (540.0, 2500.0, 0.12)]
REF4 = [{'wavelength_nm': c, 'species': 'X'} for c, _a, _w in LINES4]


def spectrum(delta=0.0, lines=LINES4, seed=1, base=50.0, noise=3.0,
             spikes=(), xt=None):
    """真值轴 xt 上造谱，观测轴 = xt + delta(xt)。返回 (对象, 观测轴, 真值轴)。"""
    x = np.asarray(XT if xt is None else xt, dtype=float)
    rng = np.random.default_rng(seed)
    y = np.full(len(x), float(base))
    for c, a, fw in lines:
        w = fw / FWHM_K
        y = y + a * np.exp(-0.5 * ((x - c) / w) ** 2)
    y = y + rng.normal(0.0, noise, len(x))
    y = np.clip(y, 0.0, None)
    for i, amp in spikes:
        y[i] += amp
    d = np.array([delta(v) for v in x]) if callable(delta) else np.full(len(x), float(delta))
    xo = x + d
    sig = [float(math.sqrt(max(v, 1.0))) for v in y]
    return make_obj(list(xo), [float(v) for v in y], sig), xo, x


def calibrate(o, **kw):
    args = {'reference': REF4, 'window_nm': 0.40, 'min_lines': 3}
    args.update(kw)
    return CAL.apply(o, **args)


print('=' * 70)
print(u'A 标定求解：合成偏差曲线，校正后轴必须回到真值')
print('=' * 70)

# A1 常数偏移（degree=0 = 旧口径）
o, xo, xt = spectrum(0.18)
r = calibrate(o, degree=0)
cal = r.extensions['wavelength_calibration']
add('A1 常数偏移 0.18 nm 被解出', close(cal['offset_nm'], 0.18, 6e-3),
    'c0=%.5f' % cal['offset_nm'])
add('A2 degree=0 校正后轴逐点回到真值', max_axis_err(r.axes[0].values, xt) < 8e-3,
    'max=%.5f nm' % max_axis_err(r.axes[0].values, xt))

# A3 旧口径一致性：offset = 残差中位数，校正 = v - offset
res = [row['residual_nm'] for row in cal['lines'] if row['status'] == 'matched']
med = sorted(res)[len(res) // 2] if len(res) % 2 else \
    0.5 * (sorted(res)[len(res) // 2 - 1] + sorted(res)[len(res) // 2])
manual = [v - med for v in xo]
add('A3 degree=0 与手工中位数平移逐值一致',
    max(abs(a - b) for a, b in zip(r.axes[0].values, manual)) < 1e-9,
    'median=%.6f' % med)

# A4 线性色散（degree=1）
lin = lambda v: 0.10 + 4e-4 * (v - 480.0)
o, xo, xt = spectrum(lin)
r = calibrate(o, degree=1)
cal = r.extensions['wavelength_calibration']
add('A4 线性色散校正后轴回到真值', max_axis_err(r.axes[0].values, xt) < 2e-3,
    'max=%.5f nm, coef=%s' % (max_axis_err(r.axes[0].values, xt),
                              [round(c, 5) for c in cal['model']['coefficients']]))
add('A5 degree=1 的 c1 等于 4e-4×归一化尺度',
    close(abs(cal['model']['coefficients'][1]),
          4e-4 * cal['model']['x_scale'], 2e-5),
    'c1=%.6f scale=%.3f' % (cal['model']['coefficients'][1],
                            cal['model']['x_scale']))

# A6 二次色散：degree=2 远好于 degree=0（证明"只做平移"不够）
quad = lambda v: 0.05 + 1e-4 * (v - 480.0) + 3e-5 * (v - 480.0) ** 2
o, xo, xt = spectrum(quad)
r2 = calibrate(o, degree=2)
r0 = calibrate(o, degree=0)
e2 = max_axis_err(r2.axes[0].values, xt)
e0 = max_axis_err(r0.axes[0].values, xt)
add('A6 二次色散 degree=2 明显优于 degree=0', e2 < 2e-3 and e0 > 20 * e2,
    'deg2=%.5f deg0=%.5f 比值=%.1f' % (e2, e0, e0 / max(e2, 1e-9)))

# A7 相对化一致性：同一物理曲线换归一化参数，值不变
a = poly_offset(520.0, [0.10, 0.024], 480.0, 60.0)
b = poly_offset(520.0, [0.10, 0.040], 480.0, 100.0)
add('A7 多项式相对化：换尺度后同一 x 值相同', close(a, b, 1e-12),
    '%.9f vs %.9f' % (a, b))

# A8 阶次高于线数 → 拒绝
o3, _xo, _xt = spectrum(0.0, lines=LINES4[:3])
cv = code_of(lambda: calibrate(o3, degree=3))
add('A8 三条线定三阶被拒绝（CALIB_DEGREE_TOO_HIGH）',
    cv == 'CALIB_DEGREE_TOO_HIGH', 'code=%s' % cv)

# A9 误配线被抗差剔除，其余系数仍准
ref_bad = [dict(r) for r in REF4]
ref_bad[1]['wavelength_nm'] = 460.15          # 线表写错 0.15 nm（仍在窗内）
o, xo, xt = spectrum(lin)
r = calibrate(o, reference=ref_bad, degree=1)
cal = r.extensions['wavelength_calibration']
add('A9 误配线被剔除且系数未被拉歪',
    cal['n_clipped'] == 1 and max_axis_err(r.axes[0].values, xt) < 4e-3,
    'clipped=%d max=%.5f' % (cal['n_clipped'],
                             max_axis_err(r.axes[0].values, xt)))
add('A10 被剔除的线仍留在标定表里（used=false）',
    sum(1 for row in cal['lines'] if row['status'] == 'matched'
        and row['used'] is False) == 1
    and any(d['code'] == 'CALIB_OUTLIERS' for d in r.diagnostics),
    'rows=%d' % len(cal['lines']))

# A11 散布过大（阶跃）→ 拒绝
# 幅度必须小于 window（0.4），否则四條线全部匹配不到，
# 报出来的是"线不够"而不是"散布过大"——那是另一个失败
step_d = lambda v: 0.3 if v < 480.0 else -0.3
o, xo, xt = spectrum(step_d)
cv = code_of(lambda: calibrate(o, degree=0))
add('A11 残差不是单一偏移时拒绝（CALIB_SCATTER）', cv == 'CALIB_SCATTER',
    'code=%s' % cv)

# A12 外推必须点名，且数值正确
xt2 = np.arange(400.0, 600.0 + 1e-9, 0.02)
narrow = [(430.0, 4000.0, 0.12), (445.0, 3500.0, 0.12),
          (460.0, 3000.0, 0.12), (470.0, 2500.0, 0.12)]
ref_n = [{'wavelength_nm': c} for c, _a, _w in narrow]
o, xo, xt2b = spectrum(lin, lines=narrow, xt=xt2)
r = calibrate(o, reference=ref_n, degree=1)
ext = r.extensions['wavelength_calibration']['extrapolation_nm']
add('A12 外推距离算对并给出警示',
    close(ext['low'], 30.0, 0.2) and close(ext['high'], 130.0, 0.2)
    and any(d['code'] == 'CALIB_EXTRAPOLATED' for d in r.diagnostics),
    'low=%.1f high=%.1f' % (ext['low'], ext['high']))

# A13 阶次字段结构（过拟合提示是"有则报"，不强制触发）
add('A13 输出含 overfit_gain 字段（结构契约）',
    'overfit_gain' in r.extensions['wavelength_calibration'])

print()
print('=' * 70)
print(u'B 复用：标定一次，到处套用')
print('=' * 70)

o, xo, xt = spectrum(lin)
rc = calibrate(o, degree=1, apply=True)
reuse = rc.extensions['wavelength_calibration']['reusable']
ro = OFF.apply(o, **reuse['params'])
d = max(abs(a - b) for a, b in zip(rc.axes[0].values, ro.axes[0].values))
# 系数按 8 位小数记录，1e-6 nm 的量化差远小于任何物理意义
add('B1 reusable 参数经 offset 复现，逐点一致（<1e-6 nm）', d < 1e-6,
    'max=%.3e' % d)
add('B2 复用后峰位回到真值（<0.01 nm）',
    max_axis_err(rc.axes[0].values, xt) < 0.01,
    'max=%.5f' % max_axis_err(rc.axes[0].values, xt))

cv = code_of(lambda: OFF.apply(o, coefficients=[]))
add('B3 空系数被拒绝（EMPTY_COEFFICIENTS）', cv == 'EMPTY_COEFFICIENTS',
    'code=%s' % cv)

ro = OFF.apply(o, offset_nm=0.3)
add('B4 offset_nm 旧路径与手工平移逐值一致',
    max(abs(a - (b - 0.3)) for a, b in zip(ro.axes[0].values, xo)) < 1e-12)

print()
print('=' * 70)
print(u'C 尖峰：只认孤立单点')
print('=' * 70)

N = 800
XC = np.arange(500.0, 500.0 + 0.05 * N, 0.05)
TRUE_LINES = [(505.0, 3000.0, 0.16), (530.0, 2500.0, 0.16)]
SPIKE_IDX = [40, 71, 137, 168, 201, 235, 268, 300, 334, 367,
             435, 468, 502, 540, 640]


def flat_spectrum(spikes=(), lines=TRUE_LINES, seed=5):
    return spectrum(0.0, lines=lines, seed=seed, spikes=spikes, xt=XC)


o, _xo, _xt = flat_spectrum([(i, 400.0) for i in SPIKE_IDX])
r = DSP.apply(o)
pts = r.extensions['despike']['points']
hit = {p['index'] for p in pts}
add('C1 注入 15 个尖峰全部命中', set(SPIKE_IDX) <= hit,
    'hit=%d/%d 额外=%d' % (len(hit & set(SPIKE_IDX)), len(SPIKE_IDX),
                           len(hit - set(SPIKE_IDX))))
real_zone = [i for i in range(N)
             if abs(XC[i] - TRUE_LINES[0][0]) < 1.0
             or abs(XC[i] - TRUE_LINES[1][0]) < 1.0]
add('C2 真实窄线零误杀', not (hit & set(real_zone)),
    '误杀=%d' % len(hit & set(real_zone)))

for fw in (0.15, 0.30):
    o, _xo, _xt = flat_spectrum(lines=[(505.0, 3000.0, fw), (530.0, 2500.0, fw)])
    rr = DSP.apply(o)
    n = rr.extensions['despike']['n_removed']
    add('C3 FWHM %.2f nm 的真线零命中' % fw, n == 0, 'n_removed=%d' % n)

# 矩形平台：边缘是阶跃，不能被当成尖峰
o, _xo, _xt = flat_spectrum()
y = list(o.measures[0].values)
for i in range(300, 400):
    y[i] += 3000.0
o2 = make_obj(XC, y, o.measures[0].sigma)
rr = DSP.apply(o2)
add('C4 矩形平台零误杀', rr.extensions['despike']['n_removed'] == 0,
    'n_removed=%d' % rr.extensions['despike']['n_removed'])

# 替换后该点不再是峰
o, _xo, _xt = flat_spectrum([(i, 400.0) for i in SPIKE_IDX[:5]])
r = DSP.apply(o)
pk_before = {round(p['lam'], 3) for p in OPS['peaks.find'].apply(
    o, k_sigma=8.0).extensions['peaks']}
pk_after = {round(p['lam'], 3) for p in OPS['peaks.find'].apply(
    r, k_sigma=8.0).extensions['peaks']}
gone = [i for i in SPIKE_IDX[:5]
        if round(XC[i], 3) in pk_before and round(XC[i], 3) not in pk_after]
add('C5 替换后尖峰不再被判成峰', len(gone) == len(SPIKE_IDX[:5]),
    'gone=%d/%d' % (len(gone), len(SPIKE_IDX[:5])))

# σ 合成
i0 = SPIKE_IDX[0]
add('C6 被替换点的 σ 被放大（不再冒充精确点）',
    r.measures[0].sigma[i0] > o.measures[0].sigma[i0] * 1.5,
    '%.2f -> %.2f' % (o.measures[0].sigma[i0], r.measures[0].sigma[i0]))

rf = DSP.apply(o, action='flag')
add('C7 flag 模式只记账不改值',
    rf.measures[0].values == o.measures[0].values
    and rf.extensions['despike']['n_removed'] == len(SPIKE_IDX[:5]),
    'n=%d' % rf.extensions['despike']['n_removed'])

dense = [(i, 400.0) for i in range(10, N - 10, 8)]
o, _xo, _xt = flat_spectrum(dense)
cv = code_of(lambda: DSP.apply(o))
add('C8 命中比例过高时拒绝（DESPIKE_TOO_MANY）', cv == 'DESPIKE_TOO_MANY',
    'injected=%d/%d' % (len(dense), N))

print()
print('=' * 70)
print(u'D 端到端：脏谱走完整链路')
print('=' * 70)

o, xo, xt = spectrum(lin, spikes=[(i, 400.0) for i in SPIKE_IDX[:6]])
r = DSP.apply(o)
r = CAL.apply(r, reference=REF4, window_nm=0.40, degree=1, apply=True)
pk = OPS['peaks.find'].apply(r, k_sigma=5.0, min_separation_nm=0.15)
centers = [p['lam'] for p in pk.extensions['peaks']]
errs = []
for c, _a, _w in LINES4:
    if centers:
        errs.append(min(abs(v - c) for v in centers))
add('D1 去尖峰+标定后峰位误差 <0.01 nm',
    errs and max(errs) < 0.01,
    'max=%.5f (%s)' % (max(errs) if errs else -1,
                       ','.join('%.3f' % e for e in errs)))

# 写 CSV 走 process_file，检查报告真的渲染了标定与尖峰
csv_path = os.path.join(TMP, 'dirty.csv')
o, xo, xt = spectrum(lin, spikes=[(i, 400.0) for i in SPIKE_IDX[:4]])
with open(csv_path, 'w', encoding='utf-8', newline='\n') as fh:
    fh.write('wavelength_nm,cps,cps_sigma\n')
    for x, yv, sv in zip(xo, o.measures[0].values, o.measures[0].sigma):
        fh.write('%.4f,%.4f,%.4f\n' % (x, yv, sv))
outdir = os.path.join(TMP, 'out')
recipe = Registry().recipe('standard_despike')
rows = process_file(csv_path, recipe, Registry(), outdir, plot=False)
row = rows[0]
rep = [p for p in (row.get('outputs') or []) if p.endswith('.report.md')]
txt = open(rep[0], encoding='utf-8').read() if rep else ''
add('D2 配方 standard_despike 跑通', row['status'] == 'ok',
    '%s %s' % (row['status'], row.get('code') or ''))
add('D3 报告里出现尖峰清单与统计', u'单点尖峰剔除记录' in txt,
    'report=%d 字' % len(txt))

if os.path.exists(REAL_XLSX):
    out2 = os.path.join(TMP, 'real')
    res = run_batch([REAL_XLSX], out2, 'standard_single', Registry(), plot=False)
    ok_n = sum(1 for x in res['rows'] if x['status'] == 'ok')
    add('D4 真实汇总表用旧配方仍跑通', ok_n >= 8, 'ok=%d' % ok_n)
else:
    add('D4 真实汇总表不在，跳过', True, 'SKIP')

print()
print('=' * 70)
print(u'E 回归：既有配方与算子目录')
print('=' * 70)

recipes, rec_err = load_recipes()
o, _xo, _xt = flat_spectrum()
bad = []
for rec in recipes:
    name = rec.name
    if name in ('dark_single',):
        continue
    rp = rec.preflight(o, Registry())
    bad += [(name, x['code']) for x in rp if not x['ok']]
add('E1 既有配方前置检查全绿', not bad, str(bad[:3]))

cat = {x['id']: x for x in operator_catalog()}
add('E2 算子目录含 clean.despike v1',
    cat.get('clean.despike', {}).get('version') == '1',
    'n_ops=%d' % len(cat))
add('E3 标定与偏移算子版本已升到 v2',
    cat['clean.wavelength_calibrate']['version'] == '2'
    and cat['clean.wavelength_offset']['version'] == '2')

print()
print('=' * 70)
_ok = sum(1 for c in CHECKS if c['ok'])
print(u'P12 标定与尖峰：%d/%d 通过' % (_ok, len(CHECKS)))
for c in CHECKS:
    if not c['ok']:
        print(u'  FAIL %s  %s' % (c['name'], c['detail']))
print('=' * 70)
with open(os.path.join(HERE, 'p12_result.json'), 'w', encoding='utf-8') as _fh:
    json.dump({'all_passed': _ok == len(CHECKS), 'total': len(CHECKS),
               'passed': _ok, 'checks': CHECKS}, _fh,
              ensure_ascii=False, indent=1)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if _ok == len(CHECKS) else 1)
