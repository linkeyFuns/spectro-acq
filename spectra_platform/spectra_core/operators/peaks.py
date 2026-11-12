# -*- coding: utf-8 -*-
"""峰提取与指认算子。

三条口径必须写死在这里，不允许第二套实现：
  1. 峰位 = 窗口内净强度最大值点；**峰位不确定度 = 半步长**（采样网格决定，
     不是拟合精度）；显著峰位不确定度只能更小，不能凭空声称。
  2. 检出判据 = 净强度 ≥ 3σ（σ 缺失时按局部噪声 MAD 估计，并标 noise_from=residual）。
  3. **合并谱线组必须按组内最强线重定中心、再统一重测**：
     否则取到的是同一个峰的翼部，弱线会比强线"增强"，造出假结论。
"""
import math
import statistics

from ..grid import step_of
from ..model import Axis, Measure
from .contract import Operator, OperatorError, derive

SIGMA_K = 3.0
NOISE_WINDOW_NM = 5.0
NOISE_RATIO_WARN = 1.5      # 实测噪声 ≥1.5×声明 σ 即点名：再采信峰表就会把噪声当峰


def local_sigma(values, i, n_half):
    """局部噪声：邻域内一阶差分的 MAD 估计（对峰不敏感）。"""
    lo, hi = max(1, i - n_half), min(len(values) - 1, i + n_half)
    diffs = [values[j + 1] - values[j] for j in range(lo, hi)]
    if len(diffs) < 3:
        return 0.0
    med = statistics.median(diffs)
    mad = statistics.median([abs(d - med) for d in diffs])
    return 1.4826 * mad / math.sqrt(2.0)


def _axis_step(ax):
    """步长唯一实现在 grid.step_of（此处只做 Axis 适配）。"""
    return step_of(ax.values)


class FindPeaks(Operator):
    id = 'peaks.find'
    version = '1'
    requires = ()
    produces = ('peak_table',)
    params = {'k_sigma': SIGMA_K, 'min_separation_nm': 0.15,
              'noise_window_nm': NOISE_WINDOW_NM}

    def apply(self, obj, k_sigma=SIGMA_K, min_separation_nm=0.15,
              noise_window_nm=NOISE_WINDOW_NM):
        if not obj.axes or not obj.measures:
            raise OperatorError('NO_DATA', u'对象没有轴或强度，无法找峰')
        out = derive(obj, self.id, {'k_sigma': k_sigma,
                                    'min_separation_nm': min_separation_nm})
        out.axes = [Axis(**{**a.__dict__, 'values': list(a.values)}) for a in obj.axes]
        out.measures = [Measure(**{**m.__dict__, 'values': list(m.values),
                                   'sigma': list(m.sigma) if m.sigma else None})
                        for m in obj.measures]

        ax = obj.axes[0]
        step = _axis_step(ax)
        n_half = max(2, int(round(noise_window_nm / step / 2))) if step else 3
        peaks = []
        for mi, me in enumerate(obj.measures):
            y = me.values
            for i in range(1, len(y) - 1):
                if not (y[i] >= y[i - 1] and y[i] >= y[i + 1]):
                    continue
                if y[i] <= 0:
                    continue
                sig = me.sigma[i] if me.sigma else local_sigma(y, i, n_half)
                # σ 的来源按 Measure 的登记值走：有 σ 不等于"原生 σ"。
                # 重建的 σ 一律标 rebuilt，不得冒充原生不确定度（铁律：不画假误差带）。
                if me.sigma:
                    origin = me.sigma_origin if me.sigma_origin not in ('', 'none') \
                        else 'native'
                else:
                    origin = 'residual_mad'
                if sig and y[i] < k_sigma * sig:
                    continue
                # 局部极大去肩：极近的次峰被强峰吞掉
                peaks.append({
                    'measure': me.name, 'index': i,
                    'lam': round(ax.values[i], 4),
                    'net': y[i], 'sigma': sig, 'sigma_origin': origin,
                    'snr': (y[i] / sig) if sig else None,
                    'pos_u': round(step / 2.0, 4),
                    'detected': True,
                })
        peaks.sort(key=lambda p: (p['measure'], p['lam']))
        merged = []
        for p in peaks:
            if merged and merged[-1]['measure'] == p['measure'] and \
                    (p['lam'] - merged[-1]['lam']) < min_separation_nm:
                if p['net'] > merged[-1]['net']:
                    merged[-1] = p
                continue
            merged.append(p)
        out.extensions['peaks'] = merged
        out.extensions['peak_params'] = {'k_sigma': k_sigma, 'axis_step': step,
                                         'min_separation_nm': min_separation_nm}
        out.diag('PEAKS_FOUND', 'info', 'peaks', 'n=%d' % len(merged),
                 u'峰值表已生成（判据 %.1fσ，峰位不确定度=半步长 %.3f nm）'
                 % (k_sigma, step / 2.0))
        # σ 与实测噪声先对一次账：声明的 σ 偏小会把噪声当成峰，且不报错。
        for me in obj.measures:
            ratio = _noise_ratio(me, n_half)
            if ratio is None:
                continue
            out.extensions.setdefault('noise_check', {})[me.name] = round(ratio, 3)
            if ratio >= NOISE_RATIO_WARN:
                out.diag('NOISE_EXCEEDS_SIGMA', 'maintenance', me.name,
                         'ratio=%.2f' % ratio,
                         u'“%s”的实测噪声是声明 σ 的 %.1f 倍：%.1fσ 判据会放过假峰。'
                         u'先核对计数口径（counts 还是 cps）或提高 k_sigma，'
                         u'不要直接采信峰值表' % (me.name, ratio, k_sigma))
        return out


def _noise_ratio(me, n_half):
    """实测噪声 / 声明 σ（中位数比）。无 σ 或数据过短时返回 None。"""
    if not me.sigma or len(me.values) < 9:
        return None
    sig = [s for s in me.sigma if s]
    if not sig:
        return None
    step = max(1, len(me.values) // 200)
    est = [local_sigma(me.values, i, n_half)
           for i in range(1, len(me.values) - 1, step)]
    est = sorted(e for e in est if e)
    if not est:
        return None
    med_est = est[len(est) // 2]
    med_sig = statistics.median(sig)
    return (med_est / med_sig) if med_sig else None


class IdentifyLines(Operator):
    """按参考谱线表指认；组内混叠合并 + 最强线重定中心。"""

    id = 'peaks.identify'
    version = '1'
    requires = ('wavelength_axis',)
    produces = ('peak_identification',)
    params = {'reference': [], 'offset_nm': 0.0, 'window_nm': 0.20,
              'group_window_nm': 0.25, 'k_sigma': SIGMA_K}

    def apply(self, obj, reference, offset_nm=0.0, window_nm=0.20,
              group_window_nm=0.25, k_sigma=SIGMA_K):
        if not reference:
            raise OperatorError('NO_REFERENCE', u'未提供参考谱线表')
        if not obj.axes or not obj.measures:
            raise OperatorError('NO_DATA', u'对象没有轴或强度')
        out = derive(obj, self.id, {'offset_nm': offset_nm, 'window_nm': window_nm,
                                    'reference_version': reference[0].get('source_version')
                                    if reference else None})
        out.axes = [Axis(**{**a.__dict__, 'values': list(a.values)}) for a in obj.axes]
        out.measures = [Measure(**{**m.__dict__, 'values': list(m.values),
                                   'sigma': list(m.sigma) if m.sigma else None})
                        for m in obj.measures]
        ax = obj.axes[0]
        step = _axis_step(ax)
        xs = ax.values

        def nearest(x):
            lo, hi = 0, len(xs) - 1
            while lo < hi:
                mid = (lo + hi) // 2
                if xs[mid] < x:
                    lo = mid + 1
                else:
                    hi = mid
            if lo > 0 and abs(xs[lo - 1] - x) <= abs(xs[lo] - x):
                return lo - 1
            return lo

        # 分组：参考波长相距 < group_window 的线视为同组（物理上分不开）
        refs = sorted(reference, key=lambda r: r['wavelength_nm'])
        groups, cur = [], [refs[0]]
        for r in refs[1:]:
            if r['wavelength_nm'] - cur[-1]['wavelength_nm'] < group_window_nm:
                cur.append(r)
            else:
                groups.append(cur)
                cur = [r]
        groups.append(cur)

        rows, groups_out = [], []
        for me in obj.measures:
            for g in groups:
                # 先在各自的窗口取最大点
                cand = []
                for r in g:
                    center = r['wavelength_nm'] + offset_nm
                    i0 = nearest(center)
                    half = int(round(window_nm / step)) if step else 0
                    lo, hi = max(0, i0 - half), min(len(xs), i0 + half + 1)
                    if hi <= lo:
                        continue
                    j = max(range(lo, hi), key=lambda t: me.values[t])
                    cand.append((r, j, me.values[j]))
                if not cand:
                    continue
                # 最强线决定中心（关键：不按各自的峰翼取数）
                anchor = max(cand, key=lambda c: c[2])
                center_j = anchor[1]
                gid = 'G%03d' % (len(groups_out) + 1)
                members = []
                for r in g:
                    j = center_j
                    y = me.values[j]
                    sig = me.sigma[j] if me.sigma else None
                    if sig is None:
                        sig = local_sigma(me.values, j, 3)
                    rows.append({
                        'measure': me.name,
                        'group': gid,
                        'ref_nm': r['wavelength_nm'],
                        'species': r.get('species', ''),
                        'measured_nm': round(xs[j], 4),
                        'residual_nm': round(xs[j] - offset_nm - r['wavelength_nm'], 4),
                        'net': y,
                        'sigma': sig,
                        'snr': (y / sig) if sig else None,
                        'detected': bool(sig and y >= k_sigma * sig),
                        'pos_u': round(step / 2.0, 4),
                        'aliased': len(g) > 1,
                        'shared_point': len(g) > 1,
                        'center_from': anchor[0]['wavelength_nm'] if len(g) > 1 else None,
                    })
                    members.append(r['wavelength_nm'])
                groups_out.append({'group': gid, 'measure': me.name,
                                   'members': members,
                                   'center_nm': round(xs[center_j], 4),
                                   'alias_risk': len(g) > 1})
        out.extensions['identification'] = rows
        out.extensions['line_groups'] = groups_out
        out.extensions['identify_params'] = {
            'offset_nm': offset_nm, 'window_nm': window_nm,
            'group_window_nm': group_window_nm, 'axis_step': step}
        aliased = sum(1 for g in groups_out if g['alias_risk'])
        if aliased:
            out.diag('ALIASED_LINES', 'maintenance', 'identification', '%d groups' % aliased,
                     u'存在组内混叠：已按最强线重定中心、统一取同一点，'
                     u'强度不得单独归属给任一成员')
        out.diag('RESIDUAL_OFFSET', 'info', 'identification',
                 'n=%d' % len(rows),
                 u'已按系统偏差 %+.3f nm 校正，残差列 residual_nm 为校正后与参考之差'
                 % offset_nm)
        return out


class BandHeads(Operator):
    """分子带：无明确峰位时按带头同点取数 + 带区净峰高。"""

    id = 'peaks.band_heads'
    version = '1'
    requires = ('wavelength_axis',)
    produces = ('band_table',)
    params = {'bands': [], 'offset_nm': 0.0, 'band_width_nm': 1.2}

    def apply(self, obj, bands, offset_nm=0.0, band_width_nm=1.2):
        if not bands:
            raise OperatorError('NO_BANDS', u'未提供分子带表')
        out = derive(obj, self.id, {'offset_nm': offset_nm,
                                    'band_width_nm': band_width_nm})
        out.axes = [Axis(**{**a.__dict__, 'values': list(a.values)}) for a in obj.axes]
        out.measures = [Measure(**{**m.__dict__, 'values': list(m.values),
                                   'sigma': list(m.sigma) if m.sigma else None})
                        for m in obj.measures]
        xs = obj.axes[0].values
        y = obj.measures[0].values
        rows = []
        for b in bands:
            head = b['head_nm'] + offset_nm
            if head < xs[0] or head > xs[-1]:
                rows.append({'head_nm': b['head_nm'], 'transition': b.get('transition'),
                             'status': 'out_of_range'})
                continue
            i = min(range(len(xs)), key=lambda t: abs(xs[t] - head))
            if abs(xs[i] - head) > 0.25:
                rows.append({'head_nm': b['head_nm'], 'transition': b.get('transition'),
                             'status': 'gap'})
                continue
            j = min(range(len(xs)), key=lambda t: abs(xs[t] - (head + band_width_nm)))
            seg = y[i:j + 1] if j >= i else [y[i]]
            rows.append({
                'head_nm': b['head_nm'], 'transition': b.get('transition'),
                'point_nm': round(xs[i], 4), 'point_net': y[i],
                'band_peak_net': max(seg), 'status': 'ok',
                'overlapped_by': b.get('overlapped_by', []),
                'attributable': not b.get('overlapped_by'),
            })
        out.extensions['band_heads'] = rows
        out.diag('BAND_HEADS', 'info', 'bands', 'n=%d' % len(rows),
                 u'分子带按带头同点取数；带区被强原子线主导时 attributable=false')
        return out


def build_operators():
    return {op.id: op for op in (FindPeaks(), IdentifyLines(), BandHeads())}
