# -*- coding: utf-8 -*-
"""P8 验收：暗谱相减（伴随文件机制）。

判据分六组：

**A 发现**：五条命名规则逐一命中；多候选必须拒绝（不按顺序猜）；
    没有对应样品的 `*_dark.*` 仍是样品（不按名字一刀切）。

**B 数值**：逐点相减与 σ 合成全部与闭式解比对；暗谱缺 σ 时，像计数就按
    泊松补、不像计数就明说"不完整"，绝不编造。

**C 拒绝**：网格不一致 / 整体平移 / 积分时长不同 三种情况都必须拦下并
    点名原因——这三种如果放过去，产物看起来完全正常，数却是错的。

**D 插值**：用线性函数构造暗谱，插值结果与解析解逐点比对；出界不外推。

**E 追溯**：暗谱路径与哈希进 provenance、报告写明扣了哪个文件、
    逐点数组不残留在对象上、原文件字节不变。

**F 批处理**：伴随件不进样品队列，且"排除了几个"写进汇总与报告。

所有期望值都由生成数据时的解析式现算，不从被测代码里取。
"""
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)

from spectra_core import darks                                        # noqa: E402
from spectra_core.batch import run_batch                              # noqa: E402
from spectra_core.operators.contract import OperatorError, Recipe     # noqa: E402
from spectra_core.pipeline import Pipeline                            # noqa: E402
from spectra_core.registry import Registry                            # noqa: E402

CHECKS = []
TMP = tempfile.mkdtemp(prefix='p8_dark_')


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('[%s] %-52s %s' % ('PASS' if ok else 'FAIL', name, detail))


def close(a, b, tol=1e-9):
    return a is not None and b is not None and abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


def gen(path, amp=900.0, dwell=2.0, n=201, start=400.0, step=0.1,
        base=100.0, center=405.0, width=0.15, counts=True, sigma_col=True,
        dark=None):
    """生成一份可解析的谱，同时返回解析式数组（期望值由它现算）。"""
    wl = [start + step * i for i in range(n)]
    y = []
    for x in wl:
        if dark is not None:
            y.append(dark(x))
            continue
        y.append(base + amp * math.exp(-0.5 * ((x - center) / width) ** 2))
    sig = [math.sqrt(v / dwell) if v > 0 else 0.0 for v in y]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('# synthetic dwell=%.6g\n' % dwell)
        cols = ['wavelength_nm', 'cps']
        if sigma_col:
            cols.append('cps_sigma')
        if counts:
            cols.append('total_counts')
        f.write(','.join(cols) + '\n')
        for i, x in enumerate(wl):
            # %.15g：写进去再读回来与内存值一致，期望值才敢与解析式逐位比
            row = ['%.15g' % x, '%.15g' % y[i]]
            if sigma_col:
                row.append('%.15g' % sig[i])
            if counts:
                row.append('%.15g' % (y[i] * dwell))
            f.write(','.join(row) + '\n')
    return {'wl': wl, 'y': y, 'sigma': sig, 'dwell': dwell}


def obj_of(path, reg=None):
    reg = reg or Registry()
    return Pipeline(registry=reg).import_file(path)[0]


def run(obj, steps, reg=None):
    reg = reg or Registry()
    return Recipe('t', steps).run(obj, reg)


def fail_code(fn):
    try:
        fn()
    except OperatorError as e:
        return e.code, str(e), e.detail
    except Exception as e:                                    # noqa: BLE001
        return type(e).__name__, str(e), {}
    return None, '', {}


def attach(obj, path, reg=None, **kw):
    reg = reg or Registry()
    payload, _note = darks.resolve(obj, path, reg, darks.Spec(**kw))
    if payload:
        obj.extensions['dark'] = payload
    return payload


def main():
    reg = Registry()
    ops = reg.operators

    # ---------------------------------------------------------------- A 发现
    rules = {
        'stem.dark.ext': ('a1.csv', 'a1.dark.csv', None),
        'stem_dark.ext': ('a2.csv', 'a2_dark.csv', None),
        'stem-dark.ext': ('a3.csv', 'a3-dark.csv', None),
        'dark/stem.ext': ('a4.csv', 'dark/a4.csv', None),
        'dark/stem.dark.ext': ('a5.csv', 'dark/a5.dark.csv', None),
    }
    hit = []
    for want, (sample, dark, _x) in rules.items():
        d = os.path.join(TMP, 'names', want.replace('/', '_'))
        gen(os.path.join(d, sample))
        gen(os.path.join(d, dark))
        got = darks.find(os.path.join(d, sample))
        hit.append((want, got[0] if got else None))
    add('A1 五条命名规则逐一命中', all(a == b for a, b in hit),
        '; '.join('%s→%s' % (a, b) for a, b in hit))

    d = os.path.join(TMP, 'amb')
    gen(os.path.join(d, 'a.csv'))
    gen(os.path.join(d, 'a.dark.csv'))
    gen(os.path.join(d, 'dark', 'a.csv'))
    code, msg, detail = fail_code(lambda: darks.find(os.path.join(d, 'a.csv')))
    add('A2 多候选不按顺序猜，直接拒绝', code == 'DARK_AMBIGUOUS',
        '%s：%s' % (code, msg[:60]))
    add('A3 歧义信息列出全部候选来源',
        len(detail.get('candidates') or []) == 2,
        '、'.join(c['rule'] for c in detail.get('candidates') or []))

    d = os.path.join(TMP, 'lonely')
    gen(os.path.join(d, 'x_dark.csv'))
    some = os.path.join(d, 'x_dark.csv')
    samples, companions = darks.partition([some])
    add('A4 无对应样品的 *_dark 仍当样品（不误杀）',
        samples == [some] and not companions, 'samples=%d' % len(samples))

    d = os.path.join(TMP, 'keep')
    gen(os.path.join(d, 'x.csv'))
    gen(os.path.join(d, 'x_dark.csv'))
    samples, companions = darks.partition(
        [os.path.join(d, 'x.csv'), os.path.join(d, 'x_dark.csv')])
    kept, _c = darks.partition(
        [os.path.join(d, 'x.csv'), os.path.join(d, 'x_dark.csv')],
        keep=[os.path.join(d, 'x_dark.csv')])
    add('A5 命令行显式点名的文件不被当作伴随件',
        len(samples) == 1 and len(companions) == 1 and len(kept) == 2,
        '自动=%d 点名=%d' % (len(samples), len(kept)))

    d = os.path.join(TMP, 'survey')
    gen(os.path.join(d, 'p.csv'))
    gen(os.path.join(d, 'p.dark.csv'))
    gen(os.path.join(d, 'q.csv'))
    rows = darks.survey([os.path.join(d, 'p.csv'), os.path.join(d, 'q.csv')])
    add('A6 预检如实区分"有/没有"',
        [r['status'] for r in rows] == ['found', 'missing'],
        '、'.join(r['status'] for r in rows))

    # ---------------------------------------------------------------- B 数值
    d = os.path.join(TMP, 'num')
    s1 = gen(os.path.join(d, 's1.csv'), amp=900.0, dwell=2.0)
    k1 = gen(os.path.join(d, 's1.dark.csv'), amp=0.0, dwell=2.0, base=100.0)
    o = obj_of(os.path.join(d, 's1.csv'), reg)
    payload = attach(o, os.path.join(d, 's1.csv'), reg)
    add('B0 暗谱装配成功（规则与点数）',
        payload is not None and payload['rule'] == 'stem.dark.ext'
        and len(payload['values']) == len(s1['y']),
        '%s n=%d' % (payload['rule'], len(payload['values'])))

    r = run(o, [('clean.dark_subtract', {})], reg)
    got = r.measures[0].values
    exp = [a - b for a, b in zip(s1['y'], k1['y'])]
    add('B1 逐点相减与闭式解一致',
        all(close(a, b, 1e-9) for a, b in zip(got, exp)),
        'max|Δ|=%.3g' % max(abs(a - b) for a, b in zip(got, exp)))

    gs = r.measures[0].sigma
    exp_s = [math.hypot(a, b) for a, b in zip(s1['sigma'], k1['sigma'])]
    add('B2 σ 按 √(σs²+σd²) 合成',
        all(close(a, b, 1e-9) for a, b in zip(gs, exp_s)),
        'σ[0]=%.6f vs %.6f' % (gs[0], exp_s[0]))

    d = os.path.join(TMP, 'noscale')
    s2 = gen(os.path.join(d, 's2.csv'), dwell=2.0)
    gen(os.path.join(d, 's2.dark.csv'), amp=0.0, dwell=2.0, base=50.0,
        sigma_col=False)
    o = obj_of(os.path.join(d, 's2.csv'), reg)
    attach(o, os.path.join(d, 's2.csv'), reg)
    r = run(o, [('clean.sigma_from_counts', {}), ('clean.dark_subtract', {})], reg)
    n_ok = r.measures[0].sigma is not None and all(
        close(v, math.hypot(a, math.sqrt(50.0 / 2.0)), 1e-9)
        for v, a in zip(r.measures[0].sigma, s2['sigma']))
    add('B3 暗谱缺 σ 但像计数 → 按泊松补齐（不缩小误差）', n_ok,
        'σ[0]=%.6f' % r.measures[0].sigma[0])

    d = os.path.join(TMP, 'nosig')
    gen(os.path.join(d, 's3.csv'), dwell=2.0)
    # 暗谱：无 σ 列、无计数列，且是半整数（不像计数）
    p = os.path.join(d, 's3.dark.csv')
    with open(p, 'w', encoding='utf-8', newline='\n') as f:
        f.write('# no sigma\nwavelength_nm,cps\n')
        for i in range(201):
            f.write('%.4f,%.4f\n' % (400.0 + 0.1 * i, 100.5))
    o = obj_of(os.path.join(d, 's3.csv'), reg)
    attach(o, os.path.join(d, 's3.csv'), reg)
    r = run(o, [('clean.sigma_from_counts', {}), ('clean.dark_subtract', {})], reg)
    codes = [x['code'] for x in r.diagnostics]
    add('B4 暗谱不像计数且无 σ → 不编造并明确告警',
        'DARK_SIGMA_INCOMPLETE' in codes
        and len(r.measures[0].sigma) == len(r.measures[0].values),
        ','.join(c for c in codes if 'DARK' in c))

    d = os.path.join(TMP, 'e2e')
    gen(os.path.join(d, 's4.csv'), amp=900.0, dwell=2.0)
    gen(os.path.join(d, 's4.dark.csv'), amp=0.0, dwell=2.0, base=100.0)
    o = obj_of(os.path.join(d, 's4.csv'), reg)
    attach(o, os.path.join(d, 's4.csv'), reg)
    r = run(o, [('clean.sigma_from_counts', {}),
                ('clean.dark_subtract', {}),
                ('clean.baseline_median', {'half_width_nm': 1.5}),
                ('peaks.find', {'k_sigma': 3.0})], reg)
    pk = r.extensions['peaks']
    add('B5 端到端：扣暗谱后仍准确找到峰（峰位±半步长、净高≈幅值）',
        len(pk) == 1 and abs(pk[0]['lam'] - 405.0) <= 0.05
        and abs(pk[0]['net'] - 900.0) < 40.0,
        'n=%d lam=%s net=%.1f' % (len(pk), pk[0]['lam'] if pk else '-',
                                  pk[0]['net'] if pk else -1))

    # ---------------------------------------------------------------- C 拒绝
    d = os.path.join(TMP, 'grid')
    gen(os.path.join(d, 's5.csv'), n=201, step=0.1)
    gen(os.path.join(d, 's5.dark.csv'), amp=0.0, n=101, step=0.1)
    o = obj_of(os.path.join(d, 's5.csv'), reg)
    attach(o, os.path.join(d, 's5.csv'), reg)
    code, msg, _ = fail_code(lambda: run(o, [('clean.dark_subtract', {})], reg))
    add('C1 网格点数不一致 → 拒绝', code == 'DARK_GRID_MISMATCH', msg[:70])

    d = os.path.join(TMP, 'shift')
    gen(os.path.join(d, 's6.csv'))
    gen(os.path.join(d, 's6.dark.csv'), amp=0.0)
    o = obj_of(os.path.join(d, 's6.csv'), reg)
    attach(o, os.path.join(d, 's6.csv'), reg)
    code, msg, detail = fail_code(lambda: run(
        o, [('clean.wavelength_offset', {'offset_nm': 0.23}),
            ('clean.dark_subtract', {})], reg))
    add('C2 整体平移 → 明确报出偏移量（提示顺序错了）',
        code == 'DARK_GRID_SHIFTED' and close(detail.get('shift'), -0.23, 1e-9),
        '%s shift=%s' % (code, detail.get('shift')))

    def payload_of(sample, **over):
        o = obj_of(sample, reg)
        attach(o, sample, reg)
        o.extensions['dark'].update(over)
        return o

    d = os.path.join(TMP, 'dwell')
    s7 = os.path.join(d, 's7.csv')
    k7 = os.path.join(d, 's7.dark.csv')
    gen(s7, dwell=2.0)
    gen(k7, amp=0.0, dwell=4.0)

    # 计数（不是计数率）：时长差 2 倍而 scale 未给 —— 必须拦
    o = payload_of(s7, unit='counts')
    code, msg, detail = fail_code(lambda: run(o, [('clean.dark_subtract', {})], reg))
    add('C3 纯计数且时长不同 → 拒绝并给出建议 scale=0.5',
        code == 'DARK_SCALE_REQUIRED'
        and close(detail.get('suggested_scale'), 0.5, 1e-9),
        '%s suggested=%s' % (code, detail.get('suggested_scale')))

    # 计数率（cps）：时长不同**不该**拦 —— 时长已经被除掉了
    o = obj_of(s7, reg)
    attach(o, s7, reg)
    r = run(o, [('clean.dark_subtract', {})], reg)
    add('C4 计数率（cps）时差不同不拦，照 1:1 相减',
        abs(r.measures[0].values[0]) < 1e-6
        and r.extensions['dark_subtraction']['unit_class'] == 'rate'
        and 'DARK_SCALE_REQUIRED' not in [x['code'] for x in r.diagnostics],
        'net[0]=%.3g class=%s' % (r.measures[0].values[0],
                                  r.extensions['dark_subtraction']['unit_class']))

    # 单位不明：判不了就说不判，不假装核对过
    o = payload_of(s7, unit='a.u.')
    r = run(o, [('clean.dark_subtract', {})], reg)
    add('C5 单位不明且时长不同 → 告警但执行（不假装核对过）',
        'DARK_SCALE_UNVERIFIED' in [x['code'] for x in r.diagnostics],
        'net[0]=%.3g' % r.measures[0].values[0])

    # 人工给的 scale 与时长比不一致：以人的判断为准，但必须留痕
    o = payload_of(s7, unit='counts')
    r = run(o, [('clean.dark_subtract', {'scale': 1.0})], reg)
    add('C6 scale 与时长比不一致 → 告警但执行（人给的值为准）',
        'DARK_SCALE_INCONSISTENT' in [x['code'] for x in r.diagnostics],
        'net[0]=%.1f' % r.measures[0].values[0])

    d = os.path.join(TMP, 'nodark')
    gen(os.path.join(d, 's8.csv'))
    o = obj_of(os.path.join(d, 's8.csv'), reg)
    code, msg, _ = fail_code(lambda: run(o, [('clean.dark_subtract', {})], reg))
    add('C7 配方要暗谱但没有 → 明确失败（不拿滚动估计顶替）',
        code == 'NO_DARK', msg[:60])

    d = os.path.join(TMP, 'f4')
    gen(os.path.join(d, 's9.csv'))
    with open(os.path.join(d, 's9.dark.csv'), 'wb') as f:
        f.write(b'\x00\x01\x02binary dark' * 10)
    o = obj_of(os.path.join(d, 's9.csv'), reg)
    code, msg, _ = fail_code(lambda: attach(o, os.path.join(d, 's9.csv'), reg))
    add('C8 暗谱无法解析（F4）→ 拒绝，不用空对象去减',
        code == 'DARK_UNPARSED', msg[:60])

    # ---------------------------------------------------------------- D 插值
    d = os.path.join(TMP, 'interp')
    sA = gen(os.path.join(d, 'sA.csv'), n=201, start=400.0, step=0.1)
    gen(os.path.join(d, 'sA.dark.csv'), n=300, start=400.0, step=0.07,
        sigma_col=True, dark=lambda x: 50.0 + 2.0 * (x - 400.0))
    o = obj_of(os.path.join(d, 'sA.csv'), reg)
    attach(o, os.path.join(d, 'sA.csv'), reg)
    r = run(o, [('clean.dark_subtract', {'resample': True})], reg)
    exp = [sA['y'][i] - (50.0 + 2.0 * (400.0 + 0.1 * i - 400.0))
           for i in range(201)]
    err = max(abs(a - b) for a, b in zip(r.measures[0].values, exp))
    add('D1 插值对齐与解析解一致（线性函数，误差 <1e-9）', err < 1e-9,
        'max|Δ|=%.3g' % err)
    add('D2 插值模式留 DARK_RESAMPLED 诊断',
        'DARK_RESAMPLED' in [x['code'] for x in r.diagnostics])

    d = os.path.join(TMP, 'short')
    gen(os.path.join(d, 'sB.csv'), n=201, start=400.0, step=0.1)
    gen(os.path.join(d, 'sB.dark.csv'), amp=0.0, n=101, start=400.0, step=0.1)
    o = obj_of(os.path.join(d, 'sB.csv'), reg)
    attach(o, os.path.join(d, 'sB.csv'), reg)
    code, msg, _ = fail_code(lambda: run(
        o, [('clean.dark_subtract', {'resample': True})], reg))
    add('D3 暗谱覆盖不足 → 拒绝外推', code == 'DARK_RANGE_SHORT', msg[:70])

    # ---------------------------------------------------------------- E 追溯
    d = os.path.join(TMP, 'trace')
    sample = os.path.join(d, 'sC.csv')
    darkp = os.path.join(d, 'sC.dark.csv')
    gen(sample)
    gen(darkp, amp=0.0)
    before = (sha(sample), sha(darkp))
    o = obj_of(sample, reg)
    payload = attach(o, sample, reg)
    r = run(o, [('clean.dark_subtract', {})], reg)
    add('E1 暗谱路径与哈希进 provenance',
        darkp in r.provenance.source_paths
        and r.provenance.source_sha256.get(darkp) == payload['source_sha256'],
        '%d 个来源' % len(r.provenance.source_paths))
    add('E2 输出对象不残留逐点暗谱数组', 'dark' not in r.extensions,
        'extensions=%s' % ','.join(sorted(k for k in r.extensions
                                          if 'dark' in k)))

    from spectra_core import report as report_mod
    lim = report_mod.limitations(r)
    add('E3 报告写明扣了哪个文件、按什么比例',
        any(u'已扣实测暗谱' in x and 'sC.dark.csv' in x for x in lim),
        (lim[0][:60] if lim else ''))

    o = obj_of(sample, reg)
    attach(o, sample, reg)
    outdir = os.path.join(TMP, 'trace_out')
    from spectra_core import process as process_mod
    row = process_mod.process_one(sample, Recipe('t', [
        ('clean.dark_subtract', {})]), reg, outdir, plot=False)
    rep = [p for p in row['outputs'] if p.endswith('.report.md')]
    text = open(rep[0], encoding='utf-8').read() if rep else ''
    add('E4 落盘报告含暗谱行、原文件字节未变',
        u'已扣实测暗谱' in text and (sha(sample), sha(darkp)) == before,
        'status=%s' % row['status'])

    # ---------------------------------------------------------------- F 批处理
    d = os.path.join(TMP, 'batch')
    os.makedirs(d, exist_ok=True)
    gen(os.path.join(d, 'p.csv'))
    gen(os.path.join(d, 'p.dark.csv'), amp=0.0)
    gen(os.path.join(d, 'q.csv'), amp=500.0)
    gen(os.path.join(d, 'q.dark.csv'), amp=0.0)
    out = os.path.join(TMP, 'batch_out')
    res = run_batch([d], out, 'dark_single', reg, plot=False)
    add('F1 批处理把伴随件排除，并在汇总里记账',
        res['summary']['darks_excluded'] == 2 and res['summary']['total'] == 2
        and res['summary']['ok'] == 2,
        'total=%d excluded=%d ok=%d' % (res['summary']['total'],
                                        res['summary']['darks_excluded'],
                                        res['summary']['ok']))
    rep = open(res['files']['report'], encoding='utf-8').read()
    add('F2 批处理报告写明排除了几个', u'暗谱伴随件：2 个' in rep,
        '')
    out2 = os.path.join(TMP, 'batch_out2')
    res2 = run_batch([d], out2, 'dark_single', reg, plot=False,
                     include_darks=True)
    add('F3 --include-darks 时不排除（4 个输入全进队列）',
        res2['summary']['total'] == 4, 'total=%d' % res2['summary']['total'])

    return summarize()


def summarize():
    passed = sum(1 for c in CHECKS if c['ok'])
    out = {
        'phase': 'P8',
        'name': u'暗谱相减（伴随文件）',
        'when': '2026-11-18',
        'all_passed': passed == len(CHECKS),
        'passed': passed, 'total': len(CHECKS),
        'failed': [c['name'] for c in CHECKS if not c['ok']],
        'checks': CHECKS,
        'naming_rules': list(darks.RULES),
        'boundaries': [
            u'暗谱是"同一测量的组成部分"，不是另一个样品：装配走扩展域，'
            u'不进 measures（否则会被出图/找峰当成数据）',
            u'扣不扣由配方决定：文件旁边有暗谱但配方没有 clean.dark_subtract 时，'
            u'平台不擅自扣（否则同一数据在两种配方下给出两组数）',
            u'发现只认命名约定且只有这一份实现；命中多条一律报错，不按顺序猜',
            u'积分时长不同而 scale 未给时拒绝：暗计数正比于时长，'
            u'扣错倍数在产物上完全看不出来',
            u'插值允许、外推不允许：窗外没有暗谱数据，延伸等于编造',
        ],
    }
    path = os.path.join(HERE, 'p8_result.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('all_passed = %s  (%d/%d 项)' % (out['all_passed'], passed, len(CHECKS)))
    print(u'结果：%s' % path)
    return 0 if out['all_passed'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
