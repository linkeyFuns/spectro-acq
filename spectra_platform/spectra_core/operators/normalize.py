# -*- coding: utf-8 -*-
"""归一化算子：增益估计与比值归一。

口径：
  - 增益 g 只能由**同一组强参考线**的净强度比中位数给出，且两侧都必须达到
    10σ 门槛；弱线一律标"不适用"，绝不输出被噪声放大的假比值。
  - 归一化值 = (净比) / g；g 的来源、参与线数、散布必须随结果一起落盘，
    否则该归一化值不可复现。
  - g 是"整体放电增益"，不是物种浓度；缺 HV / 气压 / 功率时只能作趋势参考。
"""
import math
import statistics

from ..model import Axis, Measure
from .contract import Operator, OperatorError, derive

SNR_GATE = 10.0
#: 中位数渐近标准误系数 sqrt(pi/2)；与 sd/√n 相乘得到 u(median)
MEDIAN_SE = 1.2533


def _rel_sigma(net, sigma):
    """相对不确定度 σ/|net|；任一侧缺 σ 或 net 为 0 则返回 None（不编造）。"""
    if sigma is None or net in (None, 0) or sigma <= 0:
        return None
    return float(sigma) / abs(float(net))


def _u_ratio(a_net, b_net, a_sig, b_sig):
    """比值 r=a/b 的 σ（两侧独立假设）：u(r)=|r|·√((σa/a)²+(σb/b)²)。

    两组数若共用同一条基线，严格说并非独立；平台按独立处理并显式标注，
    这是**保守方向**（不低估），与积分算子的 σ 传播同一口径。
    """
    if not b_net:
        return None
    ra, rb = _rel_sigma(a_net, a_sig), _rel_sigma(b_net, b_sig)
    if ra is None or rb is None:
        return None
    return abs(a_net / b_net) * math.hypot(ra, rb)


def _rows_by(obj):
    ident = obj.extensions.get('identification') or []
    out = {}
    for r in ident:
        out.setdefault(r['measure'], {})[round(r['ref_nm'], 4)] = r
    return out


class GainFromReference(Operator):
    id = 'normalize.gain'
    version = '2'        # v2: 增益带 σ（中位数标准误），并记录单线测量不确定度
    requires = ('wavelength_axis', 'quantitative_intensity')
    produces = ('gain_calibrated',)
    params = {'base_measure': None, 'lines_nm': [], 'min_snr': SNR_GATE}

    def apply(self, obj, base_measure=None, lines_nm=None, min_snr=SNR_GATE):
        lines_nm = lines_nm or []
        if not lines_nm:
            raise OperatorError('NO_LINES', u'增益估计需要显式给出参考线清单')
        bym = _rows_by(obj)
        names = [m.name for m in obj.measures]
        if base_measure not in names:
            raise OperatorError('BAD_BASE', u'基准测量列 %r 不在对象中' % base_measure,
                                {'available': names})
        out = derive(obj, self.id, {'base_measure': base_measure,
                                    'lines_nm': list(lines_nm), 'min_snr': min_snr})
        out.axes = [Axis(**{**a.__dict__, 'values': list(a.values)}) for a in obj.axes]
        out.measures = [Measure(**{**m.__dict__, 'values': list(m.values),
                                   'sigma': list(m.sigma) if m.sigma else None})
                        for m in obj.measures]
        base = bym.get(base_measure, {})
        gains, detail = {}, {}
        for name in names:
            if name == base_measure:
                continue
            cur = bym.get(name, {})
            ratios, used, ur, origins = [], [], [], []
            for lam in lines_nm:
                a = cur.get(round(lam, 4))
                b = base.get(round(lam, 4))
                if not a or not b:
                    detail.setdefault(name, []).append(
                        {'ref_nm': lam, 'status': 'no_line'})
                    continue
                if (a['snr'] or 0) < min_snr or (b['snr'] or 0) < min_snr:
                    detail.setdefault(name, []).append(
                        {'ref_nm': lam, 'status': 'below_gate',
                         'snr_a': a['snr'], 'snr_b': b['snr']})
                    continue
                if b['net'] == 0:
                    continue
                r = a['net'] / b['net']
                u = _u_ratio(a['net'], b['net'], a.get('sigma'), b.get('sigma'))
                ratios.append(r)
                used.append(lam)
                if u is not None:
                    ur.append(u)
                origins.append(a.get('sigma_origin') or 'none')
                origins.append(b.get('sigma_origin') or 'none')
                detail.setdefault(name, []).append(
                    {'ref_nm': lam, 'status': 'used', 'ratio': r,
                     'ratio_sigma': u,
                     'sigma_origins': [a.get('sigma_origin') or 'none',
                                       b.get('sigma_origin') or 'none']})
            if not ratios:
                detail.setdefault(name, []).append({'status': 'no_usable_line'})
                continue
            g = statistics.median(ratios)
            mad = statistics.median([abs(r - g) for r in ratios])
            n = len(ratios)
            # u(g)：中位数的渐近标准误 1.2533·sd/√n。
            # sd 取「线间散布」与「单线测量不确定度」的较大者 —— 当所有比值恰好
            # 相等时散布为 0，但 g 本身仍有测量误差，取 max 才不会报出 u(g)=0 的假精度。
            sd_scatter = 1.4826 * mad
            sd_meas = statistics.median(ur) if ur else 0.0
            scale = max(sd_scatter, sd_meas)
            u_g = (MEDIAN_SE * scale / math.sqrt(n)) if (n >= 3 and scale > 0) \
                else None
            gains[name] = {
                'gain': g, 'n_used': n, 'lines_nm': used,
                'median_abs_dev': mad,
                'spread_rel': (mad / g) if g else None,
                'sigma': u_g,
                'sigma_rel': (u_g / g) if (u_g is not None and g) else None,
                'n_sigma': len(ur),
                'sigma_origins': sorted(set(origins)),
                # σ 的"证据等级"：只要掺了实测噪声，就不能再宣称光子统计极限
                'sigma_basis': ('poisson/native' if set(origins) <= {'poisson',
                                                                     'native'}
                                else 'empirical' if origins else 'none'),
                'sigma_method': 'median_se=1.2533*max(1.4826*MAD, median(u_r))/sqrt(n)',
                'method': 'median of net-intensity ratios on strong reference lines',
            }
        out.extensions['gains'] = gains
        out.extensions['gain_detail'] = detail
        for name, g in gains.items():
            out.diag('GAIN_ESTIMATED', 'info', 'normalization',
                     '%s=%.4f±%s (n=%d)' % (
                         name, g['gain'],
                         '?' if g['sigma'] is None else '%.4f' % g['sigma'],
                         g['n_used']),
                     u'增益由强参考线净比中位数给出；仅代表整体放电增益，'
                     u'缺 HV/气压/功率时只能作趋势参考')
            if g['sigma'] is None:
                out.diag('GAIN_SIGMA_UNAVAILABLE', 'maintenance', 'normalization',
                         'n_used=%d, n_sigma=%d' % (g['n_used'], g['n_sigma']),
                         u'增益 %s 未能给出不确定度（可用线少于 3 条，'
                         u'或参与线缺 σ）：其下游归一化值的 σ 将为空' % name,
                         u'补足至少 3 条强参考线并确保输入带 σ（先跑 σ 重建）')
        return out


class NormalizeRatios(Operator):
    id = 'normalize.ratios'
    version = '2'        # v2: 比值与归一化值带 σ（独立假设，含 g 的 σ）
    requires = ('quantitative_intensity',)
    produces = ('normalized_ratios',)
    params = {'base_measure': None, 'min_snr': SNR_GATE}

    def apply(self, obj, base_measure=None, min_snr=SNR_GATE):
        bym = _rows_by(obj)
        names = [m.name for m in obj.measures]
        if base_measure not in names:
            raise OperatorError('BAD_BASE', u'基准测量列 %r 不在对象中' % base_measure,
                                {'available': names})
        gains = obj.extensions.get('gains') or {}
        out = derive(obj, self.id, {'base_measure': base_measure, 'min_snr': min_snr})
        out.axes = [Axis(**{**a.__dict__, 'values': list(a.values)}) for a in obj.axes]
        out.measures = [Measure(**{**m.__dict__, 'values': list(m.values),
                                   'sigma': list(m.sigma) if m.sigma else None})
                        for m in obj.measures]
        base = bym.get(base_measure, {})
        table = []
        for name in names:
            if name == base_measure:
                continue
            cur = bym.get(name, {})
            g = (gains.get(name) or {}).get('gain')
            g_sig = (gains.get(name) or {}).get('sigma')
            for lam in sorted(base.keys()):
                a = cur.get(lam)
                b = base.get(lam)
                if not a or not b:
                    continue
                row = {'measure': name, 'ref_nm': lam,
                       'species': b.get('species', ''),
                       'net_base': b['net'], 'net_other': a['net'],
                       'delta_lambda_nm': round(a['measured_nm'] - b['measured_nm'], 4),
                       'aliased': bool(a.get('aliased') or b.get('aliased')),
                       'ratio_sigma': None, 'normalized_sigma': None,
                       'sigma_basis': None}
                weak = ((a['snr'] or 0) < min_snr) or ((b['snr'] or 0) < min_snr)
                u_r = _u_ratio(a['net'], b['net'], a.get('sigma'), b.get('sigma'))
                if b['net'] == 0:
                    row.update({'ratio': None, 'normalized': None,
                                'status': 'not_applicable',
                                'reason': 'base_net_zero'})
                elif weak:
                    row.update({'ratio': a['net'] / b['net'], 'normalized': None,
                                'ratio_sigma': u_r,
                                'status': 'not_applicable',
                                'reason': 'below_%.0f_sigma' % min_snr})
                elif not g:
                    row.update({'ratio': a['net'] / b['net'], 'normalized': None,
                                'ratio_sigma': u_r,
                                'status': 'not_normalized',
                                'reason': 'no_gain'})
                else:
                    r = a['net'] / b['net']
                    nval = r / g
                    u_n = None
                    if u_r is not None and g_sig:
                        u_n = abs(nval) * math.hypot(u_r / abs(r), g_sig / abs(g))
                    langs = {a.get('sigma_origin') or 'none',
                             b.get('sigma_origin') or 'none'}
                    basis = ('poisson/native' if langs <= {'poisson', 'native'}
                             else 'empirical' if langs - {'none'} else 'none')
                    if (gains.get(name) or {}).get('sigma_basis') == 'empirical':
                        basis = 'empirical'
                    row.update({'ratio': r, 'ratio_sigma': u_r,
                                'normalized': nval, 'normalized_sigma': u_n,
                                'sigma_basis': basis if u_n is not None else None,
                                'status': 'ok', 'reason': '',
                                'sigma_note': ('' if u_n is not None
                                               else 'sigma_unavailable')})
                table.append(row)
        out.extensions['ratios'] = table
        na = sum(1 for r in table if r['status'] == 'not_applicable')
        n_ok = sum(1 for r in table if r['status'] == 'ok')
        n_sig = sum(1 for r in table if r.get('normalized_sigma') is not None)
        out.diag('RATIO_GATE', 'info', 'normalization',
                 'n=%d, not_applicable=%d' % (len(table), na),
                 u'净强度低于 %.0fσ 的比值标"不适用"，不输出被噪声放大的假值'
                 % min_snr)
        if n_ok:
            out.diag('RATIO_SIGMA', 'info', 'normalization',
                     'ok=%d, with_sigma=%d' % (n_ok, n_sig),
                     u'比值与归一化值的 σ 按两侧独立假设传播（u(r)=|r|·'
                     u'√((σa/a)²+(σb/b)²)），并计入增益自身的 σ；'
                     u'基准与对比列若共用同一条基线，严格说并非独立，'
                     u'此近似偏保守（不低估）')
        if n_ok and n_sig < n_ok:
            out.diag('RATIO_SIGMA_PARTIAL', 'maintenance', 'normalization',
                     'missing=%d' % (n_ok - n_sig),
                     u'有 %d 条归一化值没有 σ：输入缺 σ 或增益无 σ，'
                     u'报数时必须标为"无不确定度"，不得当作精确值'
                     % (n_ok - n_sig),
                     u'先跑 clean.sigma_from_counts，并确保增益由 ≥3 条强线给出')
        return out


def build_operators():
    return {op.id: op for op in (GainFromReference(), NormalizeRatios())}
