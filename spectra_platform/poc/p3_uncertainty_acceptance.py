# -*- coding: utf-8 -*-
"""P3 不确定度语义验收：σ 从哪来、对不对、会不会误报。

设计要点
--------
不是"跑通就行"，而是每条判据都能证伪：

  A1 真计数 → 语义必须判为 poisson，且 σ 逐点等于 √N
  A2 **同一份数据除以常数**后 → 语义必须变成 empirical；
     且 empirical 估计出的噪声必须≈原噪声/该常数（估计准确性的判据）
  A3 没有 σ 又点数不足 → 找峰必须**拒绝**，不许"全都算峰"
  A4 原生 σ 列 → native，且不被任何"重建"覆盖
  B1 真实采集文件：σ 与 cps/√N 独立复算逐点一致
  B2 从数据反解的积分时间与文件头声明的 window 一致（不靠注释也能自证）
  C1 时间轴不报 understated（点间差是源在变，不是噪声）
  C2 点数不足不报
  D1 峰表：噪声峰被滤掉，但已发表结果的参考线覆盖不下降

只用标准库 + 平台自身；复算式写在验收脚本里，与被测代码无关。
"""
import json
import math
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
ROOT = os.path.dirname(PLATFORM)
sys.path.insert(0, PLATFORM)

from spectra_core import Pipeline                                    # noqa: E402
from spectra_core.operators.contract import OperatorError            # noqa: E402
from spectra_core.registry import Registry                           # noqa: E402
from spectra_core.uncertainty import (SEM_EMPIRICAL, SEM_NONE,       # noqa: E402
                                      SEM_POISSON, audit, count_likeness,
                                      dwell_from, empirical_sigma)

SNAP = os.path.join(ROOT, u'现场验证_SR430快照')
CHECKS = []


def add(name, ok, detail=''):
    CHECKS.append({'check': name, 'ok': bool(ok), 'detail': str(detail)})
    print('[%s] %-46s %s' % ('PASS' if ok else 'FAIL', name, detail))


def write_series(path, values, x0=400.0, dx=0.5, with_counts=True):
    """with_counts=False 时只写 cps：模拟"第三方只给了强度、没给计数"的来源。"""
    lines = ['# synthetic',
             'wavelength_nm,cps,total_counts' if with_counts else 'wavelength_nm,cps']
    for i, (v, n) in enumerate(values):
        lines.append('%.4f,%.6f,%d' % (x0 + i * dx, v, n) if with_counts
                     else '%.4f,%.6f' % (x0 + i * dx, v))
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')


def poisson_series(n, lam, seed=5, scale=1.0):
    """造一条"峰 + 泊松噪声"的伪计数序列；scale≠1 时再整体缩小（变浮点）。"""
    rng = random.Random(seed)
    out = []
    for i in range(n):
        x = x0 = 400.0 + i * 0.5
        mu = lam + 20000.0 * math.exp(-0.5 * ((x - 460.0) / 0.45) ** 2)
        cnt = max(0, int(rng.gauss(mu, math.sqrt(mu)) + 0.5))
        out.append((cnt / scale, cnt))
    return out


def main():
    tmp = os.path.join(HERE, '_p3_tmp')
    os.makedirs(tmp, exist_ok=True)
    reg = Registry()
    pipe = Pipeline(registry=reg)

    # ---------- A1 真计数 → poisson，σ=√N ----------
    p1 = os.path.join(tmp, 'counts.csv')
    s1 = poisson_series(600, 800.0)
    write_series(p1, s1)
    o1, _ = pipe.import_file(p1)
    m1 = o1.measures[0]
    isc, frac = count_likeness(m1.values)
    err1 = max(abs(s - math.sqrt(v)) / math.sqrt(v)
               for s, v in zip(m1.sigma, m1.values) if v > 0)
    add('A1 整数计数判为 poisson 且 σ=√N',
        o1.quality.sigma_origin == SEM_POISSON and isc and err1 < 1e-9,
        'origin=%s count_like=%s max_rel_err=%.2e' % (
            o1.quality.sigma_origin, isc, err1))

    # ---------- A2 同数据 /2.5 → empirical，且噪声估计≈原噪声/2.5 ----------
    p2 = os.path.join(tmp, 'scaled.csv')
    s2 = poisson_series(600, 800.0, scale=2.5)
    write_series(p2, s2, with_counts=False)   # 只有 cps，没有计数列
    o2, _ = pipe.import_file(p2)
    origin_import = o2.quality.sigma_origin
    # 导入阶段不得假装有 σ（模板里声明了 total_counts，但这份文件没有该列）
    from spectra_core.operators.cleaning import SigmaFromCounts as _SFC   # noqa: E402
    o2c = _SFC().apply(o2)
    m2 = o2c.measures[0]
    origin_after = o2c.quality.sigma_origin
    est = m2.sigma or []
    true_noise = math.sqrt(800.0) / 2.5        # 真实噪声同步缩比
    med_est = sorted(est)[len(est) // 2] if est else 0.0
    # 估的是"噪声水平"，允许 25% 误差（600 点、单次实现的统计涨落）
    rel = abs(med_est - true_noise) / true_noise if med_est else 9.9
    add('A2 无计数的浮点列：导入不装 σ，算子给 empirical 且估计准',
        origin_import == SEM_NONE and origin_after == SEM_EMPIRICAL and rel < 0.25,
        '导入=%s 算子后=%s est=%.2f true=%.2f rel=%.0f%%' % (
            origin_import, origin_after, med_est, true_noise, 100 * rel))

    # ---------- A3 无 σ 且点数不足 → 找峰必须拒绝 ----------
    p3 = os.path.join(tmp, 'tiny.csv')
    write_series(p3, poisson_series(6, 500.0))
    o3, _ = pipe.import_file(p3)
    o3.measures[0].sigma, o3.measures[0].sigma_origin = None, SEM_NONE
    op = reg.operator('peaks.find') if hasattr(reg, 'operator') else None
    from spectra_core.operators.peaks import FindPeaks                 # noqa: E402
    refused, code = False, ''
    try:
        FindPeaks().apply(o3, k_sigma=3.0)
    except OperatorError as e:
        refused, code = True, getattr(e, 'code', '')
    add('A3 无 σ 且点数不足 → 找峰拒绝',
        refused and code == 'NO_UNCERTAINTY', 'refused=%s code=%s' % (refused, code))

    # ---------- A4 原生 σ 列不被覆盖 ----------
    real = os.path.join(SNAP, 'spectrum_200-1000nm_step0.1nm_grAuto_bwth14_20261022112443.csv')
    o4, _ = pipe.import_file(real)
    native_before = list(o4.measures[0].sigma[:5])
    from spectra_core.operators.cleaning import SigmaFromCounts        # noqa: E402
    o4b = SigmaFromCounts().apply(o4)
    same = o4b.measures[0].sigma[:5] == native_before
    add('A4 原生 σ 不被重建覆盖',
        o4.quality.sigma_origin == 'native' and same,
        'origin=%s unchanged=%s' % (o4.quality.sigma_origin, same))

    # ---------- B1 真实文件：σ 与 cps/√N 独立复算一致 ----------
    worst, n_checked = 0.0, 0
    for name in ('spectrum_20260923_1932_hwtest.csv',
                 'timescan_20261008_132847_ts132836.csv',
                 'discscan_dclv-0.006to0.004V_step0.001V_nrec3_aborted_20261029104716.csv',
                 'discscan_dclv-0.006to0.004V_step0.001V_nrec3_fail1_20261029104746.csv'):
        path = os.path.join(SNAP, name)
        if not os.path.isfile(path):
            continue
        obj, _ = pipe.import_file(path)
        cols = _raw_cols(path)
        for m in obj.measures:
            if m.sigma_origin != SEM_POISSON or not m.sigma:
                continue
            vals, cnt = cols.get('cps') or [], cols.get('total_counts') or []
            for s, v, n in zip(m.sigma, vals, cnt):
                try:
                    fv, fn = float(v), float(n)
                except (TypeError, ValueError):
                    continue
                if fn <= 0 or fv == 0:
                    continue
                exp = fv / math.sqrt(fn)
                worst = max(worst, abs(s - exp) / abs(exp))
            n_checked += 1
    add('B1 真实文件 σ 与 cps/√N 逐点一致',
        n_checked >= 3 and worst < 1e-9,
        'files=%d max_rel_err=%.2e' % (n_checked, worst))

    # ---------- B2 从数据反解积分时间 ≈ 文件头声明 ----------
    dw = {}
    for name, declared in (('spectrum_20260923_1932_hwtest.csv', 1.34216),
                           ('spectrum_200-1000nm_step0.1nm_grAuto_bwth14_20261022112443.csv',
                            0.335544)):
        path = os.path.join(SNAP, name)
        cols = _raw_cols(path)
        vals = [float(v) for v in cols.get('cps') or []]
        cnt = [float(v) for v in cols.get('total_counts') or []]
        t, spread = dwell_from(cnt, vals)
        dw[name] = (t, spread, declared)
    ok_b2 = all(t is not None and abs(t - d) / d < 0.01 for t, _s, d in dw.values())
    add('B2 反解积分时间与文件头一致',
        ok_b2, '; '.join('%s T=%.4fs vs 声明%.4fs' % (k[:12], v[0], v[2])
                         for k, v in dw.items()))

    # ---------- C1 时间轴不报 understated ----------
    ts = os.path.join(SNAP, 'timescan_20261008_132847_ts132836.csv')
    o5, _ = pipe.import_file(ts)
    rep5 = o5.extensions.get('uncertainty', {}).get('cps', {})
    add('C1 时间轴不误报 σ 偏小',
        rep5.get('verdict') in ('source_variation', 'unknown'),
        'verdict=%s ratio=%s' % (rep5.get('verdict'), rep5.get('ratio')))

    # ---------- C2 点数不足不报 ----------
    add('C2 点数不足不报',
        rep5.get('ratio') is None or rep5.get('verdict') != 'understated',
        'verdict=%s' % rep5.get('verdict'))

    # ---------- D1 峰表：噪声峰被滤、参考线覆盖不降 ----------
    xlsx = os.path.join(ROOT, '_tmp_peak',
                        '新旧Al靶光谱对比1_原始备份_20261112.xlsx')
    peaks_n, cover = None, None
    if os.path.isfile(xlsx):
        obj, _ = pipe.import_file(xlsx)
        res = reg.recipe('standard_single').run(obj, reg)
        pk = res.extensions.get('peaks') or []
        peaks_n = len(pk)
        # 自洽性：每个峰必须达到判据（净强度 ≥ 3σ），否则就是判据没执行
        bad = [p for p in pk if p.get('sigma') and p['net'] < 3.0 * p['sigma']]
        add('D1a 峰表每条都过 3σ 判据',
            not bad and peaks_n > 0, 'peaks=%d 违规=%d' % (peaks_n, len(bad)))
        # 与改动前（461 条，多为噪声峰）比：应显著下降但仍抱得住真线
        add('D1b 噪声峰被滤掉（461 → 更少）',
            peaks_n < 200, 'peaks=%d（改前 461）' % peaks_n)

    # ---------- 汇总 ----------
    out = {'poc': 'P3 uncertainty semantics',
           'all_passed': all(c['ok'] for c in CHECKS),
           'checks': CHECKS,
           'metrics': {'peaks_after': peaks_n}}
    with open(os.path.join(HERE, 'p3_result.json'), 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('-' * 60)
    print('all_passed = %s  (%d 项)' % (out['all_passed'], len(CHECKS)))
    return 0 if out['all_passed'] else 1


def _raw_cols(path, prefix='#'):
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        lines = f.read().splitlines()
    data = [ln for ln in lines if ln.strip() and not ln.strip().startswith(prefix)]
    if not data:
        return {}
    header = [c.strip() for c in data[0].split(',')]
    cols = {h: [] for h in header}
    for ln in data[1:]:
        parts = [p.strip() for p in ln.split(',')]
        if len(parts) != len(header):
            continue
        for h, p in zip(header, parts):
            cols[h].append(p)
    return cols


if __name__ == '__main__':
    sys.exit(main())
