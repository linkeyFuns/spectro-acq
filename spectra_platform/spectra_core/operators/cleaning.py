# -*- coding: utf-8 -*-
"""清洗算子：本底扣除、波长偏差校正、缺测段登记。

口径唯一来源，继承采集端既有定义：
  - 本底 = 滑动窗口内的**分位数**（默认中位数，可切低分位）——分位数对离散尖峰
    与暗计数不敏感，比均值稳；窗口不跨缺测段（否则用 450 nm 的本底去扣 490 nm 的数据）。
    密集峰区用 10~30 分位比中位数更贴噪声下沿（中位数会被峰抬高→峰高偏低）。
  - 波长偏差 = 实测 − 参考的系统量，校正时从轴上整体减去，不改强度。
    偏差可由 `clean.wavelength_calibrate` 从参考线反解，也可由 `clean.wavelength_offset`
    直接给（已知外部标定值时）。
  - 缺测段只登记，不插值填补（插值必须显式开启并留痕）。
"""
import bisect
import math
import os
import statistics

from ..grid import step_of as _grid_step, segments as _grid_segments
from ..model import Axis, Measure
from ..uncertainty import (SEM_EMPIRICAL, SEM_NONE, SEM_POISSON, audit,
                           count_likeness, empirical_sigma, normalise)
from .contract import Operator, OperatorError, derive


def step_of(values):
    return _grid_step(values)


def segments_of(values, step):
    """按步长断裂切段（唯一实现在 grid.segments）。"""
    return _grid_segments(values, step)


def window_median(values, half_width, step, segs):
    """逐点窗口中位数；窗口在同一段内截断。返回 (基线, 每点窗口宽度)。"""
    n = len(values)
    h = max(1, int(round(half_width / step))) if step else 1
    base, width = [0.0] * n, [1] * n
    for a, b in segs:
        for i in range(a, b):
            lo, hi = max(a, i - h), min(b, i + h + 1)
            base[i] = statistics.median(values[lo:hi])
            width[i] = hi - lo
    return base, width


def percentile(values, q):
    """线性插值分位数（与 numpy 默认口径一致）。

    自己实现而不引 numpy：平台运行时不带第三方依赖，这个算式只有十行，
    引入依赖的代价远大于此。q=50 与 `statistics.median` 对偶数个点同值。
    """
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * (float(q) / 100.0)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(s) - 1)
    frac = pos - lo
    return s[lo] * (1.0 - frac) + s[hi] * frac


def window_percentile(values, half_width, step, segs, q):
    """逐点窗口分位数；窗口在同一段内截断。返回 (基线, 每点窗口宽度)。

    与中位数的差别只在密集峰区：峰占比超过一半时中位数会被抬高，
    本底偏高→峰高偏低；低分位（常见 10~30）贴着噪声下沿，对密峰更稳。
    """
    n = len(values)
    h = max(1, int(round(half_width / step))) if step else 1
    base, width = [0.0] * n, [1] * n
    for a, b in segs:
        for i in range(a, b):
            lo, hi = max(a, i - h), min(b, i + h + 1)
            base[i] = percentile(values[lo:hi], q)
            width[i] = hi - lo
    return base, width


class BaselineMedian(Operator):
    """本底估计：滚动中位数或滚动分位数，窗口在同段内截断。

    id 沿用历史名（配方按 id 引用）。`method='percentile'` 是同一件事的不同
    估计量：低分位在密集峰区更稳，中位数在稀疏谱上更不易受单点影响。
    """

    id = 'clean.baseline_median'
    version = '2'        # v2: 增加 method/q，可选滚动分位
    requires = ()
    produces = ('baseline_subtracted',)
    params = {'half_width_nm': 1.5, 'keep_raw': True,
              'method': 'median', 'q': 50.0}

    def apply(self, obj, half_width_nm=1.5, keep_raw=True,
              method='median', q=50.0):
        if method not in ('median', 'percentile'):
            raise OperatorError(
                'BAD_METHOD', u'本底估计方法只支持 median / percentile',
                {'got': method})
        if method == 'percentile':
            try:
                q = float(q)
            except (TypeError, ValueError):
                raise OperatorError('BAD_PARAM', u'q 必须是 0~100 的数值')
            if not 0.0 <= q <= 100.0:
                raise OperatorError('BAD_PARAM', u'q 超出 0~100：%r' % q)
        out = derive(obj, self.id, {'half_width_nm': half_width_nm,
                                    'method': method, 'q': q})
        for ax in obj.axes:
            out.axes.append(Axis(**{**ax.__dict__, 'values': list(ax.values)}))

        for mi, me in enumerate(obj.measures):
            # 一轴多列（多靶/多通道）时不得用 zip 配对，否则静默丢列
            ax = obj.axes[mi] if mi < len(obj.axes) else obj.axes[0]
            step = step_of(ax.values)
            segs = segments_of(ax.values, step)
            if method == 'percentile':
                base, width = window_percentile(me.values, half_width_nm,
                                                step, segs, q)
            else:
                base, width = window_median(me.values, half_width_nm,
                                            step, segs)
            net, sig = [], []
            for i, (v, b) in enumerate(zip(me.values, base)):
                net.append(v - b)
                if me.sigma:
                    # 本底的不确定度按泊松近似：sqrt(b / n_win)
                    sb = math.sqrt(max(b, 0.0) / max(width[i], 1))
                    sig.append(math.hypot(me.sigma[i], sb))
            m = Measure(name=me.name, quantity=me.quantity, unit=me.unit,
                        values=net, sigma=sig or None,
                        sigma_origin=me.sigma_origin if sig else 'none',
                        missing_semantics=dict(me.missing_semantics))
            out.measures.append(m)
            out.extensions.setdefault('baseline', {})
            out.extensions['baseline'] = {
                'method': ('window_percentile' if method == 'percentile'
                           else 'window_median'),
                'q': q if method == 'percentile' else None,
                'half_width_nm': half_width_nm,
                'step_nm': step, 'segments': [list(s) for s in segs],
                'measures': [m.name for m in obj.measures],
            }
            if keep_raw:
                out.extensions['baseline']['raw_values'] = list(me.values)
        out.diag('BASELINE_SUBTRACTED', 'info', 'intensity',
                 ('window percentile q=%.0f ±%.2f nm' % (q, half_width_nm)
                  if method == 'percentile'
                  else 'window median ±%.2f nm' % half_width_nm),
                 (u'本底已扣除（窗口 %.0f 分位）；净强度为负值属正常'
                  % q if method == 'percentile'
                  else u'本底已扣除（窗口中位数），净强度为负值属正常'))
        if len(out.extensions['baseline']['segments']) > 1:
            out.diag('SEGMENTED_AXIS', 'maintenance', 'axis',
                     str(out.extensions['baseline']['segments']),
                     u'轴存在缺测段，本底窗口已按段截断，未做插值')
            out.quality.missing_intervals = [
                [out.axes[0].values[a[1] - 1] if a[1] < len(out.axes[0].values) else None,
                 out.axes[0].values[a[1]] if a[1] < len(out.axes[0].values) else None]
                for a in out.extensions['baseline']['segments'][:-1]]
        return out


class WavelengthOffset(Operator):
    id = 'clean.wavelength_offset'
    version = '1'
    requires = ('wavelength_axis',)
    produces = ('wavelength_corrected',)
    params = {'offset_nm': 0.0}

    def apply(self, obj, offset_nm=0.0):
        out = derive(obj, self.id, {'offset_nm': offset_nm})
        for ax in obj.axes:
            vals = [v - offset_nm for v in ax.values] if ax.quantity == 'wavelength' \
                else list(ax.values)
            out.axes.append(Axis(**{**ax.__dict__, 'values': vals}))
        for me in obj.measures:
            out.measures.append(Measure(**{**me.__dict__,
                                           'values': list(me.values),
                                           'sigma': list(me.sigma) if me.sigma else None}))
        out.extensions['wavelength_offset'] = {'offset_nm': offset_nm,
                                              'direction': 'measured_minus_reference'}
        out.diag('WAVELENGTH_OFFSET', 'info', 'axis', '%+.3f nm' % offset_nm,
                 u'系统波长偏差已从轴上扣除（强度不变）')
        return out


class SigmaFromCounts(Operator):
    """补齐不确定度：有真计数走泊松，没有计数就取实测噪声（不编造）。

    id 沿用历史名（配方按 id 引用），但**不再等同于"从计数算"**：
    数据本身没有整数计数时，泊松模型无从谈起，此时用差分 MAD 估实测噪声。
    两种 σ 的语义不同（见 uncertainty 模块头），靠 `sigma_origin` 区分。
    """

    id = 'clean.sigma_from_counts'
    version = '2'        # v2: 无计数时改走实测噪声；v1 会盲套 sqrt(值)
    requires = ()
    params = {'max_value': None}

    def apply(self, obj, max_value=None):
        out = derive(obj, self.id, {'max_value': max_value})
        for ax in obj.axes:
            out.axes.append(Axis(**{**ax.__dict__, 'values': list(ax.values)}))
        kept, pois, emp, failed = [], [], [], []
        for me in obj.measures:
            if me.sigma:
                # 已有 σ 就不动它：原生 σ 被"重建"覆盖会直接毁掉跨批次可比性
                out.measures.append(Measure(**{**me.__dict__,
                                               'values': list(me.values),
                                               'sigma': list(me.sigma),
                                               'sigma_origin': normalise(
                                                   me.sigma_origin)}))
                kept.append(me.name)
                continue
            is_count, frac = count_likeness(me.values)
            if is_count:
                sig = [math.sqrt(v) if v is not None and v > 0 else None
                       for v in me.values]
                origin = SEM_POISSON
                pois.append(me.name)
            else:
                sig = empirical_sigma(me.values)
                origin = SEM_EMPIRICAL if sig else SEM_NONE
                (emp if sig else failed).append(me.name)
            out.measures.append(Measure(**{**me.__dict__,
                                           'values': list(me.values),
                                           'sigma': sig, 'sigma_origin': origin}))
            out.extensions.setdefault('sigma_audit', {})[me.name] = audit(
                me.values, sig, origin)
            if not is_count:
                out.extensions['sigma_audit'][me.name]['non_integer_frac'] = \
                    round(frac, 4)
        if pois:
            out.quality.sigma_origin = SEM_POISSON
            out.diag('SIGMA_REBUILT_POISSON', 'info', 'sigma',
                     'sigma=sqrt(N)', u'%s：值本身是整数计数，按泊松 σ=√N 重建'
                     % '、'.join(pois))
        if emp:
            out.quality.sigma_origin = SEM_EMPIRICAL
            out.diag('SIGMA_FROM_NOISE', 'maintenance', 'sigma',
                     'diff-MAD; non-integer %.0f%%'
                     % (100.0 * out.extensions['sigma_audit'][emp[0]]
                        ['non_integer_frac']),
                     u'%s：不是整数计数（已归一化/缩放），泊松模型不成立；'
                     u'σ 改为数据自身的实测噪声。可用于显著性判断与相对定量，'
                     u'**不可当作光子统计极限**（不能据此推算光子数/检测限）'
                     % '、'.join(emp))
        if failed:
            out.diag('SIGMA_UNAVAILABLE', 'maintenance', 'sigma',
                     'too few points', u'%s：点数不足，未生成 σ（不伪造）'
                     % '、'.join(failed))
        if kept:
            out.diag('SIGMA_KEPT_EXISTING', 'info', 'sigma', 'unchanged',
                     u'%s：输入已带 σ（来源 %s），本步不重建，避免覆盖既有不确定度'
                     % ('、'.join(kept),
                        normalise(out.quality.sigma_origin) or 'unknown'))
        return out


class WavelengthCalibrate(Operator):
    """从参考谱线**反解**系统波长偏移（标定求解），并可选地整体扣到轴上。

    与 `clean.wavelength_offset` 的分工不许混：
      - `offset`：偏差已由外部给出（例如上一轮标定的结论），只负责执行；
      - `calibrate`：只有参考线表，需要从实测谱里把偏差求出来。
    两者的输出能力相同（`wavelength_corrected`），因为对下游而言结果是一回事。

    判据：
      1. 每条参考线在 ±window_nm 内取**最近**的局部极大点（不取最大点：
         最大点可能属于旁边更强的邻线，会把残差拉到半个窗宽）。
      2. 该峰须达到 min_snr（局部差分 MAD 噪声），否则不参与——线表里
         有而谱上测不到的弱线，拿它的位置算偏差就是拿噪声算偏差。
      3. 偏移 = 残差中位数（抗单线误配）；散布 = MAD。
      4. 参与线数 < min_lines，或 MAD > max_mad_nm ⇒ 拒绝执行并点名。
         这两种情况都说明"线表与这张谱对不上"，硬扣只会把轴扣歪。
    """

    id = 'clean.wavelength_calibrate'
    version = '1'
    requires = ('wavelength_axis',)
    produces = ('wavelength_corrected',)
    params = {'reference': [], 'window_nm': 0.30, 'min_lines': 3,
              'max_mad_nm': 0.10, 'min_snr': 3.0, 'apply': True}

    def apply(self, obj, reference, window_nm=0.30, min_lines=3,
              max_mad_nm=0.10, min_snr=3.0, apply=True):
        if not reference:
            raise OperatorError('NO_REFERENCE', u'未提供参考谱线表')
        if not obj.axes or not obj.measures:
            raise OperatorError('NO_DATA', u'对象没有轴或强度')
        ax = next((a for a in obj.axes if a.quantity == 'wavelength'), None)
        if ax is None:
            raise OperatorError('NO_WAVELENGTH_AXIS', u'没有波长为单位的轴')
        xs = ax.values
        y = obj.measures[0].values
        step = step_of(xs)
        # 显著性门槛用**全谱差分 MAD**，不用峰邻域：邻域窗口量到的是峰自身的斜率，
        # 同一条强线会被算出 SNR≈3.5（与峰高无关），于是"线表里明明有的线"
        # 全部落选、标定被拒。噪声是整张谱的属性，不是峰顶的属性。
        sig_noise = empirical_sigma(y)

        maxima = [i for i in range(1, len(y) - 1)
                  if y[i] is not None and y[i] > 0
                  and y[i] >= y[i - 1] and y[i] >= y[i + 1]]
        rows = []
        for r in sorted(reference, key=lambda r: r['wavelength_nm']):
            ref = float(r['wavelength_nm'])
            best = None
            for i in maxima:
                d = xs[i] - ref
                if abs(d) > window_nm:
                    continue
                sig = sig_noise[i] if sig_noise else None
                snr = (y[i] / sig) if sig else None
                if sig and snr is not None and snr < min_snr:
                    continue
                if best is None or abs(d) < abs(best[0]):
                    best = (d, i, snr)
            if best is None:
                rows.append({'ref_nm': ref, 'species': r.get('species', ''),
                             'status': 'no_peak', 'measured_nm': None,
                             'residual_nm': None, 'snr': None})
            else:
                rows.append({'ref_nm': ref, 'species': r.get('species', ''),
                             'status': 'matched',
                             'measured_nm': round(xs[best[1]], 4),
                             'residual_nm': round(best[0], 4),
                             'snr': None if best[2] is None else round(best[2], 2)})

        used = [r['residual_nm'] for r in rows if r['status'] == 'matched']
        if len(used) < max(1, int(min_lines)):
            raise OperatorError(
                'CALIB_INSUFFICIENT_LINES',
                u'参考线只匹配到 %d 条（要求 ≥%d）：线表与这张谱对不上，拒绝标定'
                % (len(used), min_lines),
                {'matched': used, 'rows': rows, 'window_nm': window_nm,
                 'suggestion': u'核对线表波长范围、光栅段与步长；'
                               u'必要时放大 window_nm 或先做粗扫'})
        offset = statistics.median(used)
        mad = statistics.median([abs(r - offset) for r in used])
        if mad > float(max_mad_nm):
            raise OperatorError(
                'CALIB_SCATTER',
                u'残差散布过大（MAD=%.4f nm > %.4f）：不是单一系统偏移，拒绝硬扣'
                % (mad, max_mad_nm),
                {'offset_candidate': offset, 'mad_nm': mad, 'rows': rows,
                 'suggestion': u'逐线看残差：若随波长单调变化是刻度/步长错了；'
                               u'若个别线偏得远是用错线表或该线被混叠'})

        out = derive(obj, self.id, {'offset_nm': round(offset, 6),
                                    'window_nm': window_nm,
                                    'min_lines': min_lines,
                                    'max_mad_nm': max_mad_nm,
                                    'min_snr': min_snr, 'apply': bool(apply)})
        for a in obj.axes:
            vals = ([v - offset for v in a.values]
                    if (apply and a.quantity == 'wavelength') else list(a.values))
            out.axes.append(Axis(**{**a.__dict__, 'values': vals}))
        for me in obj.measures:
            out.measures.append(Measure(**{**me.__dict__,
                                           'values': list(me.values),
                                           'sigma': list(me.sigma) if me.sigma else None}))
        out.extensions['wavelength_calibration'] = {
            'offset_nm': round(offset, 6),
            'applied': bool(apply),
            'n_matched': len(used), 'min_lines': min_lines,
            'mad_nm': round(mad, 6),
            'sigma_nm': round(1.4826 * mad, 6),
            'window_nm': window_nm, 'step_nm': step,
            'direction': 'measured_minus_reference',
            'lines': rows,
        }
        out.diag('WAVELENGTH_CALIBRATED', 'info', 'axis',
                 '%+.4f nm (n=%d, MAD=%.4f)' % (offset, len(used), mad),
                 (u'系统波长偏差已从轴上扣除' if apply
                  else u'已求出系统波长偏差但未扣除（apply=false）'),
                 u'该偏差是本段光栅上的仪器常数；跨光栅段需各自标定')
        if any(r['status'] != 'matched' for r in rows):
            out.diag('CALIB_LINES_UNUSED', 'maintenance', 'axis',
                     ','.join('%g' % r['ref_nm'] for r in rows
                              if r['status'] != 'matched'),
                     u'部分参考线在窗内没有达到 %.1fσ 的峰，未参与标定' % min_snr,
                     u'这些线可能超出当前波长范围，或在当前分辨率下不可分辨')
        return out


def _grid_state(xs, xd, tol):
    """样品轴与暗谱轴的对齐状态：('exact'|'shifted'|'mismatch', 整体偏移)。"""
    if len(xs) != len(xd):
        return 'mismatch', None
    diff = [a - b for a, b in zip(xs, xd)]
    if all(abs(d) <= tol for d in diff):
        return 'exact', 0.0
    shift = statistics.median(diff)
    if abs(shift) > tol and all(abs(d - shift) <= tol for d in diff):
        return 'shifted', shift
    return 'mismatch', None


def _interp_linear(xd, yd, xs, tol):
    """把暗谱线性插值到样品轴上；出界返回 None（不外推）。

    暗谱是平滑曲线，插值误差远小于相减本身的意义；但**外推**是另一回事：
    窗外没有暗谱数据，凭空延伸等于编造。出界的点一律返回 None 由调用方拒绝。
    """
    out, n = [], len(xd)
    for x in xs:
        i = bisect.bisect_left(xd, x)
        if i < n and abs(xd[i] - x) <= tol:
            out.append(yd[i])
        elif i <= 0:
            out.append(yd[0] if abs(xd[0] - x) <= tol else None)
        elif i >= n:
            out.append(yd[-1] if abs(xd[-1] - x) <= tol else None)
        else:
            x0, x1 = xd[i - 1], xd[i]
            out.append(None if x1 == x0
                       else yd[i - 1] + (yd[i] - yd[i - 1]) * (x - x0) / (x1 - x0))
    return out


class DarkSubtract(Operator):
    """扣实测暗谱（跨文件伴随件）。

    与 `clean.baseline_median` 的分工不许混：

      - `baseline`：**没有**暗谱时，从谱自身的低分位估连续本底（近似）；
      - `dark`：**有**实测暗谱时，逐点相减（真值）。

    两者不互替，顺序也不能反：暗谱扣的是探测器与环境本底（含固定尖峰），
    滚动分位扣的是谱的连续基线。先扣暗谱、再估基线；反过来会把暗谱里的
    固定尖峰当成本底的一部分抹掉。

    判据（全部硬拦，不静默降级）：

      1. 暗谱必须已装配（`extensions['dark']`）。没有就是没有，不拿滚动估计顶替。
      2. 两条轴的网格要么逐点一致，要么显式允许插值；整体错位时点名偏移量，
         因为那通常是"波长校正排在了暗谱扣除之前"。
      3. 两边积分时长都已知且相差 >1%，而 scale 没给 ⇒ 拒绝。暗计数正比于
         积分时长，按 1.0 直接减会整条谱多扣/少扣一截，且乘积上完全看不出来。
      4. σ 按独立假设合成：σ=√(σs²+(scale·σd)²)。暗谱没有 σ 且不像计数时
         不编造，标 σ 不完整。
    """

    id = 'clean.dark_subtract'
    version = '1'
    requires = ()
    produces = ('dark_subtracted',)
    needs_dark = True                 # process 层据此决定要不要去找伴随文件
    params = {'scale': None, 'resample': False, 'tol_nm': None}

    def apply(self, obj, scale=None, resample=False, tol_nm=None):
        spec = (obj.extensions or {}).get('dark')
        if not spec:
            raise OperatorError(
                'NO_DARK',
                u'配方要求扣暗谱，但这个对象没有伴随暗谱',
                {'suggestion': u'按约定命名放在样品旁边（a.csv → a.dark.csv），'
                                u'或用 --dark / --dark-dir 指定；'
                                u'若本就没有暗谱，改用 clean.baseline_median'})
        ax = next((a for a in obj.axes if a.quantity == spec['axis_quantity']),
                  obj.axes[0] if obj.axes else None)
        if ax is None:
            raise OperatorError('NO_AXIS', u'对象没有轴，无法与暗谱对齐')

        xs, xd = list(ax.values), list(spec['axis_values'])
        step = step_of(xs) or 1.0
        tol = float(tol_nm) if tol_nm is not None else max(1e-9, 0.001 * step)
        state, shift = _grid_state(xs, xd, tol)
        if state == 'mismatch':
            if not resample:
                raise OperatorError(
                    'DARK_GRID_MISMATCH',
                    u'暗谱与样品的采样网格不一致（样品 %d 点 %s–%s，'
                    u'暗谱 %d 点 %s–%s），拒绝按点相减'
                    % (len(xs), _num(xs[0]), _num(xs[-1]),
                       len(xd), _num(xd[0]), _num(xd[-1])),
                    {'sample_n': len(xs), 'dark_n': len(xd),
                     'step_nm': step,
                     'suggestion': u'让暗谱与样品用同一组采集参数；'
                                   u'或设 resample=true 由平台插值到样品轴'})

        explicit = scale is not None
        scale = 1.0 if scale is None else float(scale)
        if not scale > 0:
            raise OperatorError('BAD_PARAM', u'scale 必须为正数：%r' % scale)

        # 积分时长核对。**判据按声明单位分档，不能一刀切**：
        #   - 计数率（cps）已经把时长除掉了，两边时长不同照样 1:1 相减；
        #   - 纯计数（counts）正比于时长，时长不同就必须给 scale；
        #   - 单位不明（a.u.）无法判断，只能告警让人自己看。
        # 早期版本不看单位、一律按时长比强制 scale——那会把最常见的 cps 数据
        # 全部拦死，属于"规则正确但前提错了"。
        s_dwell = (obj.extensions.get('acq') or {}).get('dwell_s')
        d_dwell = spec.get('dwell_s')
        uclass = unit_class(spec.get('unit'))
        ratio, scale_conflict, scale_unverified = None, None, False
        if s_dwell and d_dwell:
            ratio = float(s_dwell) / float(d_dwell)
            differs = abs(ratio - 1.0) > 0.01
            if differs and uclass == 'count' and not explicit:
                raise OperatorError(
                    'DARK_SCALE_REQUIRED',
                    u'暗谱与样品都是**计数**，但积分时长不同（样品 %.4g s，'
                    u'暗谱 %.4g s，相差 %.2f 倍）：按 scale=1 相减会系统性'
                    u'多扣/少扣' % (s_dwell, d_dwell, max(ratio, 1.0 / ratio)),
                    {'sample_dwell_s': s_dwell, 'dark_dwell_s': d_dwell,
                     'unit_class': uclass, 'suggested_scale': round(ratio, 6),
                     'suggestion': u'在配方里设 "scale": %.6g；'
                                   u'或让暗谱用与样品相同的累加设置' % ratio})
            if differs and uclass == 'unknown':
                scale_unverified = True
            if explicit and uclass != 'rate' and \
                    abs(scale - ratio) > 0.01 * max(1.0, ratio):
                # 诊断必须挂到**输出**对象上（输入对象不参与报告生成）。
                # 这里先记下来，derive 之后统一发。
                scale_conflict = (scale, ratio)

        dvals = list(spec['values'])
        dsigma = list(spec['sigma']) if spec.get('sigma') else None
        sigma_note = 'native' if dsigma else 'missing'
        if dsigma is None:
            is_count, _frac = count_likeness(dvals)
            if is_count:
                dsigma = [math.sqrt(v) if v is not None and v > 0 else 0.0
                          for v in dvals]
                sigma_note = 'poisson_from_dark'
        if state != 'exact' and resample:
            dvals = _interp_linear(xd, dvals, xs, tol)
            if any(v is None for v in dvals):
                raise OperatorError(
                    'DARK_RANGE_SHORT',
                    u'暗谱覆盖 %s–%s，样品覆盖 %s–%s：超出暗谱范围的部分不能外推'
                    % (_num(xd[0]), _num(xd[-1]), _num(xs[0]), _num(xs[-1])),
                    {'dark_range': [xd[0], xd[-1]],
                     'sample_range': [xs[0], xs[-1]],
                     'suggestion': u'用与样品同范围的暗谱'})
            if dsigma is not None:
                dsigma = _interp_linear(xd, dsigma, xs, tol)
        elif state == 'shifted':
            raise OperatorError(
                'DARK_GRID_SHIFTED',
                u'样品轴相对暗谱整体偏移 %+.4f %s（网格形状一致，只是平移）'
                % (shift, spec.get('axis_unit') or ''),
                {'shift': shift, 'unit': spec.get('axis_unit'),
                 'suggestion': u'这是"暗谱扣除排在了波长校正之后"的典型形态：'
                               u'把 clean.dark_subtract 放到波长校正之前；'
                               u'或先对暗谱做同样的校正。'
                               u'确认只是平移而非不同网格后，也可设 resample=true'})

        out = derive(obj, self.id, {'scale': scale, 'resample': bool(resample),
                                    'tol_nm': tol_nm})
        if scale_conflict:
            out.diag('DARK_SCALE_INCONSISTENT', 'maintenance', 'intensity',
                     'scale=%g 时长比=%g' % scale_conflict,
                     u'给定的 scale 与两边积分时长之比不一致'
                     u'（%.4g vs %.4g），已按给定值执行' % scale_conflict,
                     u'确认哪一边才是对的：时长比来自采集参数，'
                     u'scale 来自人工判断')
        if scale_unverified:
            out.diag('DARK_SCALE_UNVERIFIED', 'maintenance', 'intensity',
                     'unit=%s ratio=%.4g' % (spec.get('unit'), ratio),
                     u'两边积分时长相差 %.2f 倍，但单位 "%s" 判断不出是计数还是'
                     u'计数率，scale 无法自动核对，按 %.4g 执行'
                     % (max(ratio, 1.0 / ratio), spec.get('unit') or u'空', scale),
                     u'纯计数应设 scale=%.6g；计数率（cps）保持 1'
                     % ratio)
        for a in obj.axes:
            out.axes.append(Axis(**{**a.__dict__, 'values': list(a.values)}))

        n_sigma_full = 0
        for me in obj.measures:
            net, sig = [], []
            for i, v in enumerate(me.values):
                net.append(v - scale * dvals[i])
                if me.sigma and dsigma and dsigma[i] is not None:
                    sig.append(math.hypot(me.sigma[i], scale * dsigma[i]))
                    n_sigma_full += 1
            complete = bool(me.sigma) and len(sig) == len(net)
            out.measures.append(Measure(
                name=me.name, quantity=me.quantity, unit=me.unit,
                values=net, sigma=(sig if complete else
                                   (list(me.sigma) if me.sigma else None)),
                sigma_origin=(me.sigma_origin if me.sigma else 'none'),
                missing_semantics=dict(me.missing_semantics)))

        # σ 缺哪一侧就点哪一侧：只说"不完整"等于没说，用户不知道该补哪个文件
        missing_sides = []
        if sigma_note == 'missing':
            missing_sides.append(u'暗谱')
        if any(not m.sigma for m in obj.measures):
            missing_sides.append(u'样品')

        summary = {
            'source': os.path.basename(spec['source_path']),
            'source_path': spec['source_path'],
            'source_sha256': spec['source_sha256'],
            'object_id': spec.get('object_id'),
            'rule': spec.get('rule'),
            'scale': scale, 'scale_explicit': explicit,
            'grid': ('resampled' if (state != 'exact' and resample) else 'exact'),
            'n_points': len(xs),
            'dwell_sample_s': s_dwell, 'dwell_dark_s': d_dwell,
            'dwell_ratio': (round(ratio, 6) if ratio else None),
            'unit_class': uclass,
            'sigma_source': sigma_note,
            'sigma_complete': n_sigma_full > 0,
        }
        out.extensions['dark_subtraction'] = summary
        out.extensions.pop('dark', None)      # 逐点数组不留在对象上
        out.provenance.source_paths.append(spec['source_path'])
        out.provenance.source_sha256[spec['source_path']] = spec['source_sha256']

        out.diag('DARK_SUBTRACTED', 'info', 'intensity',
                 '%s scale=%g' % (summary['source'], scale),
                 u'已逐点扣除实测暗谱 %s（scale=%g，%d 点）'
                 % (summary['source'], scale, len(xs)),
                 u'暗谱来源与哈希记在 dark_subtraction 扩展里，可追溯')
        if summary['grid'] == 'resampled':
            out.diag('DARK_RESAMPLED', 'maintenance', 'axis',
                     'tol=%.3g' % tol,
                     u'暗谱按线性插值对齐到样品轴（最远外推 0 点）；'
                     u'σ 亦按同一插值缩放')
        if sigma_note == 'poisson_from_dark':
            out.diag('DARK_SIGMA_FROM_COUNTS', 'info', 'sigma', 'sqrt(N)',
                     u'暗谱没有 σ 列，但值像整数计数，按泊松 σ=√N 补齐')
        if missing_sides:
            out.diag('DARK_SIGMA_INCOMPLETE', 'maintenance', 'sigma',
                     '、'.join(missing_sides) + ' 无 σ',
                     u'%s没有可用 σ：相减后的 σ 只含另一侧，偏小，'
                     u'显著性会被高估' % u'、'.join(missing_sides),
                     u'给缺失的一侧导出 cps_sigma 或 total_counts 列')
        if not s_dwell or not d_dwell:
            out.diag('DARK_DWELL_UNKNOWN', 'maintenance', 'acq', 'dwell=?',
                     u'未记录积分时长，无法核对暗谱与样品是否同条件；'
                     u'scale 按 %.4g 使用' % scale,
                     u'导出时带上 total_counts 与 cps（平台据此反解时长）')
        _flag_over_subtraction(out)

        if all(m.sigma for m in out.measures):
            out.quality.sigma_origin = obj.quality.sigma_origin
        return out


def unit_class(unit):
    """按**声明单位**给强度分档：rate（计数率）/ count（计数）/ unknown。

    为什么必须分：cps 已经把积分时长除掉，两边时长不同也照 1:1 相减；
    纯 counts 正比于时长，时长不同却按 1:1 就是要扣错倍数。
    只看单位文本，不看数值大小——数值大小区分不了"很多光子"和"很少计数"。
    """
    u = (unit or '').strip().lower().replace(' ', '')
    if not u:
        return 'unknown'
    if any(h in u for h in ('/s', 'cps', 'c/s', 'pers', 'hz')):
        return 'rate'
    if 'count' in u or u in ('n', 'cts', 'ct'):
        return 'count'
    return 'unknown'


def _num(v):
    try:
        return '%.4f' % float(v)
    except (TypeError, ValueError):
        return str(v)


def _flag_over_subtraction(out):
    """整体为负 ⇒ 暗谱多半扣多了。这是唯一能从产物上看出来的过度扣除信号。"""
    for me in out.measures:
        if not me.sigma or not me.values:
            continue
        med = statistics.median(me.values)
        s = statistics.median([x for x in me.sigma if x is not None] or [0.0])
        if s and med < -3.0 * s:
            out.diag('DARK_OVER_SUBTRACTED', 'maintenance', 'intensity',
                     'median=%.3f sigma=%.3f' % (med, s),
                     u'扣除后中位强度 %.3f 低于 -3σ（%.3f）：整条谱为负，'
                     u'暗谱可能扣多了（scale 偏大，或暗谱条件与样品不同）'
                     % (med, s),
                     u'核对两边积分时长与增益；必要时把 scale 调小')
            return


def build_operators():
    return {op.id: op for op in (BaselineMedian(), WavelengthOffset(),
                                 WavelengthCalibrate(), SigmaFromCounts(),
                                 DarkSubtract())}
