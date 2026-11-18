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
from ..uncertainty import (SEM_EMPIRICAL, SEM_NONE, audit, empirical_sigma,
                           noise_at, normalise)
from .contract import Operator, OperatorError, derive

SIGMA_K = 3.0
NOISE_WINDOW_NM = 5.0
NOISE_RATIO_WARN = 1.5      # 实测噪声 ≥1.5×声明 σ 即点名：再采信峰表就会把噪声当峰


def local_sigma(values, i, n_half):
    """局部噪声（唯一实现在 uncertainty.noise_at，此处只保留历史名）。"""
    return noise_at(values, i, n_half)


def _axis_step(ax):
    """步长唯一实现在 grid.step_of（此处只做 Axis 适配）。"""
    return step_of(ax.values)


class FindPeaks(Operator):
    """找峰：净强度 ≥ kσ 的局部极大 + 近邻合并，并顺手做平顶（饱和）检验。

    平顶判据沿用采集端 `py32/sp_peaks.flat_top` 的形状法（不是固定 cps 阈值）：
    峰高 90% 以上连续 ≥4 个点、彼此相差 <3%。真实谱线在 90% 以上只占
    ≈0.28×FWHM 且两端与中心差约 10%，测出来"又宽又平"只能是削顶。
    两处代码不共享（32 位运行时与 64 位平台有分发边界），但**判据必须一致**，
    改这里要同步改那里。
    """

    id = 'peaks.find'
    version = '2'        # v2: 峰表增加平顶/饱和列（形状判据，形状法）
    requires = ()
    produces = ('peak_table',)
    params = {'k_sigma': SIGMA_K, 'min_separation_nm': 0.15,
              'noise_window_nm': NOISE_WINDOW_NM,
              'flat_cut': 0.90, 'flat_nmin': 4, 'flat_spread_max': 0.03}

    def apply(self, obj, k_sigma=SIGMA_K, min_separation_nm=0.15,
              noise_window_nm=NOISE_WINDOW_NM, flat_cut=0.90,
              flat_nmin=4, flat_spread_max=0.03):
        if not obj.axes or not obj.measures:
            raise OperatorError('NO_DATA', u'对象没有轴或强度，无法找峰')
        out = derive(obj, self.id, {'k_sigma': k_sigma,
                                    'min_separation_nm': min_separation_nm,
                                    'flat_cut': flat_cut,
                                    'flat_nmin': flat_nmin,
                                    'flat_spread_max': flat_spread_max})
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
            # σ 整列估计一次即可；逐点重复算同一个移动窗口纯属浪费
            sig_col = me.sigma or empirical_sigma(y)
            if me.sigma:
                origin = normalise(me.sigma_origin)
            else:
                origin = SEM_EMPIRICAL if sig_col else SEM_NONE
            if not sig_col:
                raise OperatorError(
                    'NO_UNCERTAINTY',
                    u'“%s”没有不确定度且点数不足以估计噪声：无法判断峰是否显著，'
                    u'拒绝出峰表（生成假的 σ 会把噪声写成峰）' % me.name)
            for i in range(1, len(y) - 1):
                # 至少**一侧严格大于**：等值连续段（补零段、饱和削平段、
                # 恒定基线）若用 >= 判，段内每个点都是"局部极大"——一条
                # 平谱能刷出几百个峰，而且每个峰的 top 会沿等值区间扩散到
                # 整段，spread 全部失真。真峰永远有严格上升的一侧。
                if not ((y[i] > y[i - 1] and y[i] >= y[i + 1]) or
                        (y[i] >= y[i - 1] and y[i] > y[i + 1])):
                    continue
                if y[i] <= 0:
                    continue
                sig = sig_col[i] if sig_col[i] else local_sigma(y, i, n_half)
                if sig and y[i] < k_sigma * sig:
                    continue
                # 局部极大去肩：极近的次峰被强峰吞掉
                cut = flat_cut * y[i]
                lo, hi = i, i
                while lo - 1 >= 0 and y[lo - 1] is not None and y[lo - 1] >= cut:
                    lo -= 1
                while hi + 1 < len(y) and y[hi + 1] is not None and y[hi + 1] >= cut:
                    hi += 1
                top = [y[k] for k in range(lo, hi + 1)]
                mx = max(top)
                # 只有一个点时"起伏"无定义，报 0.0 会让人误读成"非常平"
                spread = (((mx - min(top)) / mx) if mx > 0 else None) \
                    if len(top) >= 2 else None
                flat = bool(spread is not None and len(top) >= int(flat_nmin)
                            and spread <= float(flat_spread_max))
                peaks.append({
                    'measure': me.name, 'index': i,
                    'lam': round(ax.values[i], 4),
                    'net': y[i], 'sigma': sig, 'sigma_origin': origin,
                    'snr': (y[i] / sig) if sig else None,
                    'pos_u': round(step / 2.0, 4),
                    'n_top': len(top),
                    'flat_spread': None if spread is None else round(spread, 4),
                    'flat_top': flat,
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
        out.extensions['peak_params'] = {
            'k_sigma': k_sigma, 'axis_step': step,
            'min_separation_nm': min_separation_nm,
            'flat_cut': flat_cut, 'flat_nmin': flat_nmin,
            'flat_spread_max': flat_spread_max}
        out.diag('PEAKS_FOUND', 'info', 'peaks', 'n=%d' % len(merged),
                 u'峰值表已生成（判据 %.1fσ，峰位不确定度=半步长 %.3f nm）'
                 % (k_sigma, step / 2.0))
        clipped = [p for p in merged if p.get('flat_top')]
        if clipped:
            out.diag('PEAK_CLIPPED', 'maintenance', 'peaks',
                     'n=%d: %s' % (len(clipped),
                                   ','.join('%.2f' % p['lam'] for p in clipped[:8])),
                     u'%d 条峰顶呈平顶（峰高 90%% 以上 ≥%d 点、彼此相差 <%g%%）：'
                     u'疑似探测器/计数链饱和，峰高不可用作定量'
                     % (len(clipped), flat_nmin, 100 * flat_spread_max),
                     u'降光应关小入缝 / 加 ND / 降高压；'
                     u'调 BWTH 只改窗长不改光子到达速率，对饱和无效')
        # σ 与实测噪声对一次账，只**记录**不报警：
        # 报警的唯一出口是导入阶段的 validate()（SIGMA_UNDERSTATED/OVERSTATED），
        # 这里再报一次会让同一问题在报告里出现两条、还带两个不同的 code。
        # 时间轴上相邻点是源的演化而非重复采样，audit 会判 source_variation。
        for mi, me in enumerate(obj.measures):
            ax_q = (obj.axes[mi].quantity if mi < len(obj.axes)
                    else obj.axes[0].quantity)
            rep = audit(me.values, me.sigma, origin=me.sigma_origin,
                        window=n_half * 2, axis_quantity=ax_q)
            if rep.get('ratio') is None:
                continue
            out.extensions.setdefault('noise_check', {})[me.name] = rep['ratio']
        return out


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
            # 无原生 σ 时的兜底尺度：**全谱差分 MAD**，不是峰邻域。
            # 峰邻域（±3 点）测到的是峰自己的斜率——同一根线越高"噪声"越大，
            # SNR 恒为 ~3.5，与峰高无关（实测：1000 与 500 的峰 snr 都是 3.459）。
            # 这个坑会让"强线"在 10σ 门前全部落选，且看起来完全合理。
            sig_all = None if me.sigma else empirical_sigma(me.values)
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
                    if me.sigma:
                        sig = me.sigma[j]
                        s_origin = normalise(me.sigma_origin)
                    else:
                        sig = sig_all[j] if sig_all else None
                        s_origin = SEM_EMPIRICAL if sig else SEM_NONE
                    rows.append({
                        'measure': me.name,
                        'group': gid,
                        'ref_nm': r['wavelength_nm'],
                        'species': r.get('species', ''),
                        'measured_nm': round(xs[j], 4),
                        'residual_nm': round(xs[j] - offset_nm - r['wavelength_nm'], 4),
                        'net': y,
                        'sigma': sig,
                        'sigma_origin': s_origin,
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
