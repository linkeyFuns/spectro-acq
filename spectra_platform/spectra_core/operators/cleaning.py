# -*- coding: utf-8 -*-
"""清洗算子：本底扣除、波长偏差校正、缺测段登记。

口径唯一来源，继承采集端既有定义：
  - 本底 = 滑动窗口内中位数（默认 ±1.5 nm）——中位数对离散尖峰与暗计数不敏感，
    比均值稳；窗口不跨缺测段（否则用 450 nm 的本底去扣 490 nm 的数据）。
  - 波长偏差 = 实测 − 参考的系统量，校正时从轴上整体减去，不改强度。
  - 缺测段只登记，不插值填补（插值必须显式开启并留痕）。
"""
import math
import statistics

from ..grid import step_of as _grid_step, segments as _grid_segments
from ..model import Axis, Measure
from .contract import Operator, derive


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


class BaselineMedian(Operator):
    id = 'clean.baseline_median'
    version = '1'
    requires = ()
    produces = ('baseline_subtracted',)
    params = {'half_width_nm': 1.5, 'keep_raw': True}

    def apply(self, obj, half_width_nm=1.5, keep_raw=True):
        out = derive(obj, self.id, {'half_width_nm': half_width_nm})
        for ax in obj.axes:
            out.axes.append(Axis(**{**ax.__dict__, 'values': list(ax.values)}))

        for mi, me in enumerate(obj.measures):
            # 一轴多列（多靶/多通道）时不得用 zip 配对，否则静默丢列
            ax = obj.axes[mi] if mi < len(obj.axes) else obj.axes[0]
            step = step_of(ax.values)
            segs = segments_of(ax.values, step)
            base, width = window_median(me.values, half_width_nm, step, segs)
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
                'method': 'window_median', 'half_width_nm': half_width_nm,
                'step_nm': step, 'segments': [list(s) for s in segs],
                'measures': [m.name for m in obj.measures],
            }
            if keep_raw:
                out.extensions['baseline']['raw_values'] = list(me.values)
        out.diag('BASELINE_SUBTRACTED', 'info', 'intensity',
                 'window median ±%.2f nm' % half_width_nm,
                 u'本底已扣除（窗口中位数），净强度为负值属正常')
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
    """原始计数按泊松给 σ：σ = √N。只对"计数"量成立，不得用于已归一化强度。"""

    id = 'clean.sigma_from_counts'
    version = '1'
    requires = ()
    params = {'max_value': None}

    def apply(self, obj, max_value=None):
        out = derive(obj, self.id, {'max_value': max_value})
        for ax in obj.axes:
            out.axes.append(Axis(**{**ax.__dict__, 'values': list(ax.values)}))
        rebuilt = 0
        for me in obj.measures:
            if me.sigma:
                # 已有 σ 就不动它：原生 σ 被"重建"覆盖会直接毁掉跨批次可比性
                out.measures.append(Measure(**{**me.__dict__,
                                               'values': list(me.values),
                                               'sigma': list(me.sigma)}))
                continue
            sig = [math.sqrt(v) if v is not None and v > 0 else 0.0 for v in me.values]
            m = Measure(**{**me.__dict__, 'values': list(me.values),
                           'sigma': sig, 'sigma_origin': 'rebuilt'})
            out.measures.append(m)
            rebuilt += 1
        if rebuilt:
            out.quality.sigma_origin = 'rebuilt'
            out.diag('SIGMA_REBUILT_POISSON', 'info', 'sigma', 'sigma=sqrt(N)',
                     u'σ 由原始计数按泊松重建（不降保真度），跨批次定量前须核对计数口径')
        else:
            out.diag('SIGMA_KEPT_EXISTING', 'info', 'sigma', 'unchanged',
                     u'输入已带 σ（来源 %s），本步不重建，避免覆盖既有不确定度'
                     % (out.quality.sigma_origin or 'unknown'))
        return out


def build_operators():
    return {op.id: op for op in (BaselineMedian(), WavelengthOffset(),
                                 SigmaFromCounts())}
