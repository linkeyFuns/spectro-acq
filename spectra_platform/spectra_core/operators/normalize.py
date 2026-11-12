# -*- coding: utf-8 -*-
"""归一化算子：增益估计与比值归一。

口径：
  - 增益 g 只能由**同一组强参考线**的净强度比中位数给出，且两侧都必须达到
    10σ 门槛；弱线一律标"不适用"，绝不输出被噪声放大的假比值。
  - 归一化值 = (净比) / g；g 的来源、参与线数、散布必须随结果一起落盘，
    否则该归一化值不可复现。
  - g 是"整体放电增益"，不是物种浓度；缺 HV / 气压 / 功率时只能作趋势参考。
"""
import statistics

from ..model import Axis, Measure
from .contract import Operator, OperatorError, derive

SNR_GATE = 10.0


def _rows_by(obj):
    ident = obj.extensions.get('identification') or []
    out = {}
    for r in ident:
        out.setdefault(r['measure'], {})[round(r['ref_nm'], 4)] = r
    return out


class GainFromReference(Operator):
    id = 'normalize.gain'
    version = '1'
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
            ratios, used = [], []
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
                ratios.append(r)
                used.append(lam)
                detail.setdefault(name, []).append(
                    {'ref_nm': lam, 'status': 'used', 'ratio': r})
            if not ratios:
                detail.setdefault(name, []).append({'status': 'no_usable_line'})
                continue
            g = statistics.median(ratios)
            mad = statistics.median([abs(r - g) for r in ratios])
            gains[name] = {
                'gain': g, 'n_used': len(ratios), 'lines_nm': used,
                'median_abs_dev': mad,
                'spread_rel': (mad / g) if g else None,
                'method': 'median of net-intensity ratios on strong reference lines',
            }
        out.extensions['gains'] = gains
        out.extensions['gain_detail'] = detail
        for name, g in gains.items():
            out.diag('GAIN_ESTIMATED', 'info', 'normalization',
                     '%s=%.4f (n=%d)' % (name, g['gain'], g['n_used']),
                     u'增益由强参考线净比中位数给出；仅代表整体放电增益，'
                     u'缺 HV/气压/功率时只能作趋势参考')
        return out


class NormalizeRatios(Operator):
    id = 'normalize.ratios'
    version = '1'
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
            for lam in sorted(base.keys()):
                a = cur.get(lam)
                b = base.get(lam)
                if not a or not b:
                    continue
                row = {'measure': name, 'ref_nm': lam,
                       'species': b.get('species', ''),
                       'net_base': b['net'], 'net_other': a['net'],
                       'delta_lambda_nm': round(a['measured_nm'] - b['measured_nm'], 4),
                       'aliased': bool(a.get('aliased') or b.get('aliased'))}
                weak = ((a['snr'] or 0) < min_snr) or ((b['snr'] or 0) < min_snr)
                if b['net'] == 0:
                    row.update({'ratio': None, 'normalized': None,
                                'status': 'not_applicable',
                                'reason': 'base_net_zero'})
                elif weak:
                    row.update({'ratio': a['net'] / b['net'], 'normalized': None,
                                'status': 'not_applicable',
                                'reason': 'below_%.0f_sigma' % min_snr})
                elif not g:
                    row.update({'ratio': a['net'] / b['net'], 'normalized': None,
                                'status': 'not_normalized',
                                'reason': 'no_gain'})
                else:
                    row.update({'ratio': a['net'] / b['net'],
                                'normalized': (a['net'] / b['net']) / g,
                                'status': 'ok', 'reason': ''})
                table.append(row)
        out.extensions['ratios'] = table
        na = sum(1 for r in table if r['status'] == 'not_applicable')
        out.diag('RATIO_GATE', 'info', 'normalization',
                 'n=%d, not_applicable=%d' % (len(table), na),
                 u'净强度低于 %.0fσ 的比值标"不适用"，不输出被噪声放大的假值' % min_snr)
        return out


def build_operators():
    return {op.id: op for op in (GainFromReference(), NormalizeRatios())}
