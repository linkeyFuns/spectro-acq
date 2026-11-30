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

try:
    import numpy as _np
except ImportError:                                  # 平台仍能只用标准库启动
    _np = None

from ..grid import step_of as _grid_step, segments as _grid_segments
from ..model import Axis, Measure
from ..uncertainty import (SEM_EMPIRICAL, SEM_NONE, SEM_POISSON, audit,
                           count_likeness, empirical_sigma, normalise)
from .contract import Operator, OperatorError, derive

_NUMPY_HINT = (u'运行 bin\\INSTALL_OFFLINE.bat 装离线依赖（numpy 在 wheelhouse 里）')


def _need_numpy(what):
    if _np is None:
        raise OperatorError('NUMPY_REQUIRED',
                            u'%s需要 numpy：平台把它作为可选依赖，'
                            u'仅 degree=0 标定与纯文本解析可不用' % what,
                            {'suggestion': _NUMPY_HINT})


def step_of(values):
    return _grid_step(values)


def segments_of(values, step):
    """按步长断裂切段（唯一实现在 grid.segments）。"""
    return _grid_segments(values, step)


def poly_offset(x, coefficients, x_ref=0.0, x_scale=1.0):
    """多项式偏差 Δλ(x)=Σ c_k·t^k，t=(x-x_ref)/x_scale。

    系数与 x_ref/x_scale 必须成对使用：同一个物理曲线换一组归一化参数，
    系数数值完全不同。单独抄系数而不抄另外两个参数，是这类标定最常见的错。
    """
    if not coefficients:
        return 0.0
    scale = float(x_scale) if x_scale else 1.0
    t = (float(x) - float(x_ref)) / scale
    total, power = 0.0, 1.0
    for c in coefficients:
        total += float(c) * power
        power *= t
    return total


def _column(values, what=u'本底估计'):
    """整列转 float；缺测显式报错，不让 None 变成 nan 后被静默跳过。

    旧实现走 statistics.median，遇 None 抛 TypeError。这里保持"拒绝"的
    语义，只把报错换成能定位到第几个点的文案。整列转换走一次 C 循环，
    只有出现 nan 时才逐点定位——常规路径不付 Python 循环的账。
    """
    try:
        arr = _np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        arr = _np.full(len(values), _np.nan)
    if arr.size and _np.isnan(arr).any():
        for i, v in enumerate(values):
            if v is None:
                raise OperatorError(
                    'NON_NUMERIC_VALUES',
                    u'%s要求整列数值：第 %d 点为缺测' % (what, i + 1))
            try:
                bad = float(v) != float(v)
            except (TypeError, ValueError):
                bad = True
            if bad:
                raise OperatorError(
                    'NON_NUMERIC_VALUES',
                    u'%s要求整列数值：第 %d 点不是数值（%r）'
                    % (what, i + 1, v))
    return arr


def _window_stats(seg, h, q=None):
    """段内逐点窗口统计；窗口在同一段内截断。返回 (值, 每点有效点数)。

    快路径只给**完整窗口**（前后各 h 点之外）：那部分没有 nan，走
    np.median/percentile 的 partition 实现；边界 2h 行窗口被段边界截断，
    逐行算，成本可忽略。

    不用 np.nanmedian：它在多维 axis 上会退化成 masked array，实测
    20000 点 × 31 窗口要 4.9 s，比被替换掉的 Python 循环还慢 200 倍。
    中位数走 np.partition 而不是 np.median：窗口宽恒为 2h+1（奇数），
    分区到第 h 位即中位数，省掉 median 自己的校验与偶数分支。
    """
    L = len(seg)
    out = _np.empty(L)
    valid = _np.empty(L, dtype=int)
    if L == 0:
        return out, valid
    plain = q is None or float(q) == 50.0
    if L > 2 * h:
        core = _np.lib.stride_tricks.sliding_window_view(seg, 2 * h + 1)
        if plain:
            out[h:L - h] = _np.partition(core, h, axis=1)[:, h]
        else:
            out[h:L - h] = _np.percentile(core, q, axis=1)
        valid[h:L - h] = 2 * h + 1
    for i in list(range(0, min(h, L))) + list(range(max(h, L - h), L)):
        lo, hi = max(0, i - h), min(L, i + h + 1)
        w = seg[lo:hi]
        out[i] = _np.median(w) if plain else _np.percentile(w, q)
        valid[i] = hi - lo
    return out, valid


def window_median(values, half_width, step, segs):
    """逐点窗口中位数；窗口在同一段内截断。返回 (基线, 每点窗口宽度)。"""
    _need_numpy(u'滑动窗口中位数')
    n = len(values)
    h = max(1, int(round(half_width / step))) if step else 1
    arr = _column(values)
    base = _np.zeros(n)
    width = _np.ones(n, dtype=int)
    for a, b in segs:
        v, cnt = _window_stats(arr[a:b], h)
        base[a:b] = v
        width[a:b] = cnt
    return base.tolist(), width.tolist()


def percentile(values, q):
    """线性插值分位数；空列表返回 None（调用方依赖这个语义）。

    算式交给 numpy（默认 linear 与旧手写版逐值一致），这里只保留空列语义。
    平台后处理全链路已依赖 numpy（lock 与 wheelhouse 都带），不再单独实现。
    """
    if not values:
        return None
    _need_numpy(u'分位数')
    return float(_np.percentile(_column(values, u'分位数'), q))


def window_percentile(values, half_width, step, segs, q):
    """逐点窗口分位数；窗口在同一段内截断。返回 (基线, 每点窗口宽度)。

    与中位数的差别只在密集峰区：峰占比超过一半时中位数会被抬高，
    本底偏高→峰高偏低；低分位（常见 10~30）贴着噪声下沿，对密峰更稳。
    """
    _need_numpy(u'滑动窗口分位数')
    n = len(values)
    h = max(1, int(round(half_width / step))) if step else 1
    arr = _column(values)
    base = _np.zeros(n)
    width = _np.ones(n, dtype=int)
    for a, b in segs:
        v, cnt = _window_stats(arr[a:b], h, q)
        base[a:b] = v
        width[a:b] = cnt
    return base.tolist(), width.tolist()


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
    """按给定偏差整体校正波长轴；可套用已解出的多项式系数。

    与 `clean.wavelength_calibrate` 的分工不许混：
      - `offset`：偏差已由外部给出（例如上一轮标定的结论），只负责执行；
      - `calibrate`：只有参考线表，需要从实测谱里把偏差求出来。
    两者的输出能力相同（`wavelength_corrected`），因为对下游而言结果是一回事。

    `coefficients` 非空时按 `Δλ(x)=Σ c_k·t^k`（t=(x-x_ref)/x_scale）扣轴：
    这是把 `calibrate` 解出的模型原样复用的唯一入口，三个参数必须成组使用。
    为空时退回单一平移 `offset_nm`（v1 行为，逐值一致）。
    """

    id = 'clean.wavelength_offset'
    version = '2'        # v2: 支持多项式系数（复用标定结果）
    requires = ('wavelength_axis',)
    produces = ('wavelength_corrected',)
    params = {'offset_nm': 0.0, 'coefficients': None,
              'x_ref': 0.0, 'x_scale': 1.0}

    def apply(self, obj, offset_nm=0.0, coefficients=None,
              x_ref=0.0, x_scale=1.0):
        coeffs = None if coefficients is None else [float(c) for c in coefficients]
        if coeffs is not None:
            if not coeffs:
                raise OperatorError(
                    'EMPTY_COEFFICIENTS',
                    u'coefficients 给了空列表：要么不给（退回 offset_nm），'
                    u'要么至少给一个系数')
            if not x_scale:
                raise OperatorError(
                    'BAD_X_SCALE',
                    u'x_scale 不能为 0：它是多项式自变量的归一化尺度，'
                    u'系数离开它就没有意义')
            mode = 'poly'
            conf = {'coefficients': coeffs, 'x_ref': float(x_ref),
                    'x_scale': float(x_scale)}
        else:
            mode = 'offset'
            conf = {'offset_nm': float(offset_nm)}

        out = derive(obj, self.id, dict(conf, mode=mode))
        peak = 0.0
        for ax in obj.axes:
            if ax.quantity != 'wavelength':
                out.axes.append(Axis(**{**ax.__dict__, 'values': list(ax.values)}))
                continue
            if coeffs is None:
                vals = [v - offset_nm for v in ax.values]
                peak = max(peak, abs(float(offset_nm)))
            else:
                vals, peak = [], 0.0
                for v in ax.values:
                    d = poly_offset(v, coeffs, x_ref, x_scale)
                    peak = max(peak, abs(d))
                    vals.append(v - d)
            out.axes.append(Axis(**{**ax.__dict__, 'values': vals}))
        for me in obj.measures:
            out.measures.append(Measure(**{**me.__dict__,
                                           'values': list(me.values),
                                           'sigma': list(me.sigma) if me.sigma else None}))
        out.extensions['wavelength_offset'] = dict(
            conf, mode=mode, applied=True,
            max_abs_nm=round(peak, 6),
            direction='measured_minus_reference')
        out.diag('WAVELENGTH_OFFSET', 'info', 'axis',
                 ('%+.4f nm' % offset_nm) if coeffs is None
                 else u'模型偏差（max %.4f nm，%d 阶）' % (peak, len(coeffs) - 1),
                 u'系统波长偏差已从轴上扣除（强度不变）',
                 u'该模型是本段光栅上的仪器特性；跨光栅段需各自标定')
        return out


class WavelengthCalibrate(Operator):
    """从参考谱线**反解**系统波长偏差（标定求解），并可选地扣到轴上。

    与 `clean.wavelength_offset` 的分工不许混：
      - `offset`：偏差已由外部给出（例如上一轮标定的结论），只负责执行；
      - `calibrate`：只有参考线表，需要从实测谱里把偏差求出来。
    两者的输出能力相同（`wavelength_corrected`），因为对下游而言结果是一回事。

    判据：
      1. 每条参考线在 ±window_nm 内取**最近**的局部极大点（不取最大点：
         最大点可能属于旁边更强的邻线，会把残差拉到半个窗宽）。
      2. 该峰须达到 min_snr（全谱差分 MAD 噪声），否则不参与——线表里
         有而谱上测不到的弱线，拿它的位置算偏差就是拿噪声算偏差。
      3. `degree=0`：偏差 = 残差中位数（抗单线误配），散布 = MAD。
         `degree≥1`：最小二乘拟合多项式，迭代 sigma-clip 剔除误配线后重拟合。
         为什么不能只做平移：真实单色仪的偏差随波长变化（光栅转角非线性、
         丝杠周期误差），用一个常数硬扣会让两端各偏一点，且**残差不会被报告**。
      4. 参与线数 < max(min_lines, degree+2)，或散布超限 ⇒ 拒绝执行并点名。
         高阶还要多一条：残差改善不足 10% 说明该阶次没有真实依据（过拟合）。

    输出 `extensions['wavelength_calibration']['reusable']` 是一段可直接写进
    配方的参数（喂给 `clean.wavelength_offset`），这是标定复用的唯一途径。
    """

    id = 'clean.wavelength_calibrate'
    version = '2'        # v2: 支持 1~3 阶色散模型、抗差重拟合、外推警示
    requires = ('wavelength_axis',)
    produces = ('wavelength_corrected',)
    params = {'reference': [], 'window_nm': 0.30, 'min_lines': 3,
              'max_mad_nm': 0.10, 'min_snr': 3.0, 'apply': True,
              'degree': 0, 'max_rms_nm': 0.15,
              'extrapolate_warn_nm': 10.0}

    def apply(self, obj, reference, window_nm=0.30, min_lines=3,
              max_mad_nm=0.10, min_snr=3.0, apply=True, degree=0,
              max_rms_nm=0.15, extrapolate_warn_nm=10.0):
        if not reference:
            raise OperatorError('NO_REFERENCE', u'未提供参考谱线表')
        if not obj.axes or not obj.measures:
            raise OperatorError('NO_DATA', u'对象没有轴或强度')
        deg = int(degree)
        if deg < 0 or deg > 3:
            raise OperatorError(
                'CALIB_BAD_DEGREE',
                u'degree 只支持 0~3（给了 %r）：更高阶开始拟合噪声，'
                u'而且参考线数量通常不足以约束' % (degree,),
                {'suggestion': u'先用 degree=1 看残差是否随波长单调；'
                                u'真有弯曲再升到 2'})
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
        # 显著性必须按**高出局部基线的量**算，不能按绝对强度算：
        # 本底 50、噪声 3 cps 时，一个只高出 2 cps 的噪声涨落也有 17σ，
        # 而匹配规则是"取最近的极大"——噪声点会抢在真峰前面被选中。
        # 实测：真偏差 +0.18 nm 的谱被解成 -0.06 nm（选中的是 0.24 nm 外的
        # 噪声起伏），残差表看起来完全正常。峰高门槛才是唯一能挡住它的判据。
        h_local = max(2, int(round(0.5 / step))) if step else 5

        def peak_height(i):
            lo, hi = max(0, i - h_local), min(len(y), i + h_local + 1)
            nb = [v for v in y[lo:hi] if v is not None]
            if len(nb) < 3:
                return None
            return y[i] - statistics.median(nb)

        rows = []
        for r in sorted(reference, key=lambda r: r['wavelength_nm']):
            ref = float(r['wavelength_nm'])
            best = None
            for i in maxima:
                d = xs[i] - ref
                if abs(d) > window_nm:
                    continue
                h = peak_height(i)
                if h is None or h <= 0:
                    continue
                sig = sig_noise[i] if sig_noise else None
                snr = (h / sig) if sig else None
                if sig and snr is not None and snr < min_snr:
                    continue
                if best is None or abs(d) < abs(best[0]):
                    best = (d, i, snr)
            if best is None:
                rows.append({'ref_nm': ref, 'species': r.get('species', ''),
                             'status': 'no_peak', 'measured_nm': None,
                             'residual_nm': None, 'snr': None,
                             'fit_residual_nm': None, 'used': False})
            else:
                rows.append({'ref_nm': ref, 'species': r.get('species', ''),
                             'status': 'matched',
                             'measured_nm': round(xs[best[1]], 4),
                             'residual_nm': round(best[0], 4),
                             'snr': None if best[2] is None else round(best[2], 2),
                             'fit_residual_nm': None, 'used': False})

        matched = [k for k, r in enumerate(rows) if r['status'] == 'matched']
        used = [rows[k]['residual_nm'] for k in matched]
        need = max(1, int(min_lines), deg + 2)
        if len(used) < need:
            if deg == 0:
                raise OperatorError(
                    'CALIB_INSUFFICIENT_LINES',
                    u'参考线只匹配到 %d 条（要求 ≥%d）：线表与这张谱对不上，拒绝标定'
                    % (len(used), need),
                    {'matched': used, 'rows': rows, 'window_nm': window_nm,
                     'suggestion': u'核对线表波长范围、光栅段与步长；'
                                   u'必要时放大 window_nm 或先做粗扫'})
            raise OperatorError(
                'CALIB_DEGREE_TOO_HIGH',
                u'%d 条参考线不足以定 %d 阶色散（至少需 %d 条：每加一阶多一个'
                u'自由参数）' % (len(used), deg, need),
                {'matched': used, 'rows': rows, 'degree': deg, 'need': need,
                 'suggestion': u'改为 degree=1；或把 window_nm 放大以匹配更多线；'
                               u'参考线集中在窄段时高阶本来就没有约束力'})

        clipped_rows = []
        if deg == 0:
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
            coeffs = [round(offset, 8)]
            x_ref, x_scale = 0.0, 1.0
            kept_rows = list(matched)
        else:
            xs_u = [rows[k]['measured_nm'] for k in matched]
            rs_u = [rows[k]['residual_nm'] for k in matched]
            coeffs, x_ref, x_scale, kept_local, clip_local = \
                _fit_poly_robust(xs_u, rs_u, deg)
            kept_rows = [matched[i] for i in kept_local]
            clipped_rows = [matched[i] for i in clip_local]
            if len(kept_rows) < deg + 2:
                raise OperatorError(
                    'CALIB_OUTLIERS_LEFT',
                    u'抗差剔除后只剩 %d 条线（%d 阶至少要 %d 条）'
                    % (len(kept_rows), deg, deg + 2),
                    {'kept': len(kept_rows), 'degree': deg,
                     'suggestion': u'降低阶次或换一份更干净的谱：'
                                   u'多数线都对不上时不是"离群"，是线表错了'})

        # 拟合残差：对所有 matched 行按最终模型重算，未参与拟合的也给出，
        # 这样"被剔掉的那条线偏了多少"在表里看得见，而不是悄悄消失。
        resid = []
        for k in matched:
            pred = poly_offset(rows[k]['measured_nm'], coeffs, x_ref, x_scale)
            r = rows[k]['residual_nm'] - pred
            rows[k]['fit_residual_nm'] = round(r, 6)
            rows[k]['used'] = k in kept_rows
            if k in kept_rows:
                resid.append(r)
        rms = math.sqrt(sum(r * r for r in resid) / len(resid)) if resid else None
        max_abs = max(abs(r) for r in resid) if resid else None
        n_clipped = len(clipped_rows)

        if deg == 0:
            mad = statistics.median([abs(r) for r in resid]) if resid else 0.0
            scatter = round(mad, 6)
            sigma_nm = round(1.4826 * mad, 6)
            version_thr = float(max_mad_nm)
        else:
            mad = statistics.median([abs(r) for r in resid]) if resid else 0.0
            scatter = round(rms, 6) if rms is not None else 0.0
            sigma_nm = round(rms, 6) if rms is not None else None
            version_thr = float(max_rms_nm)
            if rms is not None and rms > version_thr:
                raise OperatorError(
                    'CALIB_SCATTER',
                    u'%d 阶拟合残差仍达 RMS=%.4f nm（上限 %.4f）：偏差不是平滑的'
                    u'色散曲线，硬扣会把轴扣歪' % (deg, rms, version_thr),
                    {'degree': deg, 'rms_nm': rms, 'rows': rows,
                     'suggestion': u'看逐线残差：若个别线偏得远是用错线表；'
                                   u'若整体呈锯齿，是步长/单位与轴不一致'})

        # 过拟合提示：加一阶几乎不改善，说明这阶没有真实依据。
        overfit = None
        if deg >= 1 and len(kept_rows) >= deg + 3:
            xs_u = [rows[k]['measured_nm'] for k in kept_rows]
            rs_u = [rows[k]['residual_nm'] for k in kept_rows]
            try:
                _c, _x0, _s, r_low = _fit_poly(xs_u, rs_u, deg - 1)
                rms_low = math.sqrt(sum(float(v) * float(v) for v in r_low)
                                    / len(r_low)) if len(r_low) else None
            except OperatorError:
                rms_low = None
            if rms_low and rms and rms_low > 0:
                gain = (rms_low - rms) / rms_low
                if gain < 0.10:
                    overfit = round(gain, 4)

        # 外推：参考线没覆盖到的谱段，模型只是"延长线"，必须点名。
        cov = [min(rows[k]['ref_nm'] for k in kept_rows),
               max(rows[k]['ref_nm'] for k in kept_rows)]
        ax_lo, ax_hi = min(xs), max(xs)
        ext_low = max(0.0, cov[0] - ax_lo)
        ext_high = max(0.0, ax_hi - cov[1])
        ext_max = max(ext_low, ext_high)

        conf = {'coefficients': [round(c, 8) for c in coeffs],
                'x_ref': round(float(x_ref), 6),
                'x_scale': round(float(x_scale), 6)}
        out = derive(obj, self.id, {
            'degree': deg, 'n_used': len(kept_rows),
            'model': conf, 'window_nm': window_nm,
            'min_lines': min_lines, 'max_mad_nm': max_mad_nm,
            'max_rms_nm': max_rms_nm, 'min_snr': min_snr,
            'apply': bool(apply)})
        for a in obj.axes:
            if apply and a.quantity == 'wavelength':
                vals = [v - poly_offset(v, coeffs, x_ref, x_scale) for v in a.values]
            else:
                vals = list(a.values)
            out.axes.append(Axis(**{**a.__dict__, 'values': vals}))
        for me in obj.measures:
            out.measures.append(Measure(**{**me.__dict__,
                                           'values': list(me.values),
                                           'sigma': list(me.sigma) if me.sigma else None}))

        out.extensions['wavelength_calibration'] = {
            'model': dict(conf, kind='poly', degree=deg, unit='nm'),
            # offset_nm 保留给旧消费者：degree=0 时是整体偏移；
            # degree≥1 时只是 x_ref 处的偏差，**不是**整体平移，看 model。
            'offset_nm': round(coeffs[0], 6),
            'offset_kind': 'shift' if deg == 0 else 'value_at_x_ref',
            'applied': bool(apply),
            'degree': deg,
            'n_matched': len(matched), 'n_used': len(kept_rows),
            'n_clipped': n_clipped, 'min_lines': min_lines,
            'mad_nm': round(mad, 6), 'rms_nm': None if rms is None else round(rms, 6),
            'max_abs_residual_nm': None if max_abs is None else round(max_abs, 6),
            'sigma_nm': sigma_nm, 'scatter_threshold_nm': version_thr,
            'window_nm': window_nm, 'step_nm': step,
            'coverage_nm': [round(cov[0], 4), round(cov[1], 4)],
            'extrapolation_nm': {'low': round(ext_low, 4),
                                 'high': round(ext_high, 4),
                                 'max': round(ext_max, 4)},
            'overfit_gain': overfit,
            'direction': 'measured_minus_reference',
            'reusable': {
                'op': 'clean.wavelength_offset',
                'params': dict(conf),
                'note': u'把这组参数写进配方的 clean.wavelength_offset 步骤，'
                        u'即可在同类谱上复用本次标定（不必重新解）',
            },
            'lines': rows,
        }
        out.diag('WAVELENGTH_CALIBRATED', 'info', 'axis',
                 ('%+.4f nm (n=%d, MAD=%.4f)' % (coeffs[0], len(kept_rows), mad))
                 if deg == 0 else
                 ('%d 阶 (n=%d, RMS=%.4f nm)' % (deg, len(kept_rows), rms or 0.0)),
                 (u'波长偏差已从轴上扣除' if apply
                  else u'已求出波长偏差但未扣除（apply=false）'),
                 u'该模型是本段光栅上的仪器特性；跨光栅段需各自标定')
        if deg == 0 and scatter > 0 and n_clipped == 0:
            # degree=0 没有重拟合环节，只有散布超限才拒绝；这里不重复提示
            pass
        if n_clipped:
            out.diag('CALIB_OUTLIERS', 'maintenance', 'axis',
                     ','.join('%g' % rows[k]['ref_nm'] for k in clipped_rows),
                     u'%d 条线偏离色散曲线超过 3×MAD，已在拟合中剔除：'
                     u'它们仍列在标定表里（used=false），但没有参与定系数'
                     % n_clipped,
                     u'逐条核对：偏得远通常是线表用错、该线被混叠，或峰顶有尖峰')
        if overfit is not None:
            out.diag('CALIB_OVERFIT', 'maintenance', 'axis',
                     'gain=%.1f%%' % (100.0 * overfit),
                     u'升到 %d 阶只把残差改善 %.1f%%（<10%%）：这一阶没有真实依据，'
                     u'多出来的系数在拟合噪声' % (deg, 100.0 * overfit),
                     u'降到 %d 阶；若残差仍大，问题在峰位读数而不在阶次'
                     % max(0, deg - 1))
        if ext_max > float(extrapolate_warn_nm):
            out.diag('CALIB_EXTRAPOLATED', 'maintenance', 'axis',
                     'low=%.1f nm high=%.1f nm' % (ext_low, ext_high),
                     u'参考线只覆盖 %.1f~%.1f nm，谱轴在两端分别外推了 %.1f / %.1f nm：'
                     u'外推段的波长是模型延长出来的，不是被线约束住的'
                     % (cov[0], cov[1], ext_low, ext_high),
                     u'在该段补测 1~2 条已知线（或把扫描范围缩到线覆盖内）'
                     u'再重新标定；外推段的峰位不得与覆盖段同等引用')
        if any(r['status'] != 'matched' for r in rows):
            out.diag('CALIB_LINES_UNUSED', 'maintenance', 'axis',
                     ','.join('%g' % r['ref_nm'] for r in rows
                              if r['status'] != 'matched'),
                     u'部分参考线在窗内没有达到 %.1fσ 的峰，未参与标定' % min_snr,
                     u'这些线可能超出当前波长范围，或在当前分辨率下不可分辨')
        return out


class Despike(Operator):
    """单点尖峰（宇宙射线/孤立坏点）剔除：只认孤立单点，不碰真实窄线。

    判据三条同时成立（缺一不可）：
      1. 高于局部中值 k_sigma 倍噪声尺度。噪声取**全谱差分 MAD**：单点尖峰
         抬不高全谱尺度，而取峰邻域会被它自己污染（邻域里的"噪声"就是尖峰）。
      2. 严格单点极大：两侧都有点且都低于它——平台、台阶、单调上升沿不满足。
      3. **两侧邻点都在峰高的 1/4 以下**（相对局部基线）。这是唯一能区分
         "1 点尖峰"与"真实窄线"的判据：宇宙射线是 δ 函数，邻点就是基线；
         真实谱线受仪器函数卷积，采样满足 FWHM≥3 步时峰顶两侧 1 点处至少
         还有半高。只比"突出多少"是不够的——窄线峰顶同样突出（实测把
         FWHM 0.14 nm 的线整条误杀，且看起来完全合理）。

    替换用**线性插值**而非中值：中值在陡峭基线上会造出台阶，而插值至少
    与两侧连续。该点的 σ 合成到 sqrt(σ² + (Δ/2)²)——被"打回"的点不能再
    冒充精确点，否则它会以极小的 σ 重新变成显著峰。

    剔除比例超过 max_fraction 直接拒绝：那说明判据与数据不匹配（步长、
    噪声模型、或整份文件根本不是谱），不是"这条谱宇宙射线特别多"。

    **不可判的情形**：步长粗到真实线只占 1 个点时，本算子无法把它与宇宙
    射线区分。此时应当先解决采样（见 `peaks.fit` 的欠采样判据），而不是
    调大 k_sigma —— 调大只会漏掉真的尖峰，调小则开始吃真线。
    """

    id = 'clean.despike'
    version = '1'
    requires = ()
    produces = ()
    params = {'k_sigma': 6.0, 'window': 2, 'action': 'replace',
              'max_fraction': 0.02, 'max_report': 200}

    def apply(self, obj, k_sigma=6.0, window=2, action='replace',
              max_fraction=0.02, max_report=200):
        if action not in ('replace', 'flag'):
            raise OperatorError(
                'BAD_ACTION',
                u'action 只支持 replace / flag（给了 %r）' % (action,),
                {'allowed': ['replace', 'flag'],
                 'suggestion': u'flag 只记账不改值，用于先看命中多少；'
                               u'确认判据合适后再换 replace'})
        if not obj.measures:
            raise OperatorError('NO_DATA', u'对象没有强度列')
        out = derive(obj, self.id, {'k_sigma': k_sigma, 'window': int(window),
                                    'action': action,
                                    'max_fraction': max_fraction})
        for ax in obj.axes:
            out.axes.append(Axis(**{**ax.__dict__, 'values': list(ax.values)}))

        total_hits, all_points, truncated = 0, [], False
        for me in obj.measures:
            y = me.values
            n = len(y)
            sig_all = empirical_sigma(y)
            hits = []
            if sig_all:
                h = max(1, int(window))
                last = -2
                for i in range(1, n - 1):
                    if y[i] is None or y[i - 1] is None or y[i + 1] is None:
                        continue
                    if i - last <= 1:      # 相邻两点不可能都是孤立尖峰
                        continue
                    s = sig_all[i]
                    if not s or s <= 0:
                        continue
                    lo, hi = max(0, i - h), min(n, i + h + 1)
                    nb = [y[j] for j in range(lo, hi)
                          if j != i and y[j] is not None]
                    if len(nb) < 2:
                        continue
                    m = statistics.median(nb)
                    rel = y[i] - m
                    if rel <= float(k_sigma) * s:
                        continue
                    if not (y[i] > y[i - 1] and y[i] > y[i + 1]):
                        continue
                    # 邻点必须在峰高的 1/4 以下：真线是卷积出来的钟形，峰顶
                    # 两侧至少还有半高；只有 δ 函数才会让邻点贴着基线。
                    if max(y[i - 1], y[i + 1]) - m > 0.25 * rel:
                        continue
                    hits.append((i, s))
                    last = i
            frac = (len(hits) / float(n)) if n else 0.0
            if frac > float(max_fraction):
                raise OperatorError(
                    'DESPIKE_TOO_MANY',
                    u'判据命中 %d/%d 点（%.1f%% > %.1f%%）：这不是孤立尖峰，'
                    u'是判据与数据不匹配' % (len(hits), n, 100.0 * frac,
                                             100.0 * float(max_fraction)),
                    {'measure': me.name, 'n_removed': len(hits), 'n_points': n,
                     'suggestion': u'先确认步长与噪声尺度：步长错一个量级时，'
                                   u'真实的窄线会被当成单点尖峰；'
                                   u'若数据本身是示波器波形而非光谱，不要用本算子'})

            new_vals = list(y)
            new_sig = list(me.sigma) if me.sigma else None
            for i, s in hits:
                if action == 'replace':
                    v = 0.5 * (y[i - 1] + y[i + 1])
                    new_vals[i] = v
                    if new_sig is not None and new_sig[i] is not None:
                        new_sig[i] = math.sqrt(
                            new_sig[i] ** 2 + ((y[i] - v) / 2.0) ** 2)
                if len(all_points) < int(max_report):
                    all_points.append({
                        'measure': me.name, 'index': i,
                        'x': out.axes[0].values[i] if out.axes else None,
                        'y': y[i],
                        'y_new': new_vals[i] if action == 'replace' else y[i],
                        'excess_sigma': round((y[i] - 0.5 * (y[i - 1] + y[i + 1])) / s, 2),
                    })
                else:
                    truncated = True
            total_hits += len(hits)
            out.measures.append(Measure(
                **{**me.__dict__, 'values': new_vals,
                   'sigma': new_sig,
                   'sigma_origin': me.sigma_origin}))

        n_all = sum(len(m.values) for m in obj.measures)
        out.extensions['despike'] = {
            'k_sigma': k_sigma, 'window': int(window), 'action': action,
            'n_removed': total_hits,
            'fraction': round(total_hits / float(max(1, n_all)), 6),
            'max_fraction': max_fraction,
            'points': all_points, 'truncated': truncated,
            'note': (u'值为线性插值结果，σ 已按 sqrt(σ²+(Δ/2)²) 放大；'
                     u'被替换的点仍列在 points 里，可逐点核查'),
        }
        if total_hits:
            out.diag('DESPIKE_REMOVED', 'info', 'values',
                     'n=%d, %.2f%%' % (total_hits,
                                       100.0 * out.extensions['despike']['fraction']),
                     u'%s：剔除 %d 个单点尖峰（%s）'
                     % ('、'.join(sorted({p['measure'] for p in all_points}))
                        or '强度列', total_hits,
                        u'已插值替换' if action == 'replace' else u'仅标记未改值'),
                     u'看 points 里的 excess_sigma：正常应在 k_sigma 之上；'
                     u'若密集出现，先查探测器/宇宙射线屏蔽，而不是调大 k_sigma')
        return out


def _fit_poly(xs, ys, degree):
    """最小二乘多项式拟合；返回 (系数, x_ref, x_scale, 残差数组)。

    自变量先归一化到 [-1, 1] 再拟合：直接对 400~800 nm 拟合三次，法方程的
    条件数会到 1e10 量级，系数在数值上完全不可信（看起来收敛，其实三位后就飘）。
    归一化后条件数回到个位数，这一点与 `poly_offset` 必须成对理解。
    """
    try:
        import numpy as np
    except ImportError:
        raise OperatorError(
            'NUMPY_REQUIRED',
            u'多项式标定（degree≥1）需要 numpy：平台把它作为可选依赖，'
            u'degree=0 的平移标定不需要',
            {'suggestion': u'运行 bin\\INSTALL_OFFLINE.bat 装离线依赖；'
                            u'或先用 degree=0'})
    n = len(xs)
    x0 = sum(xs) / float(n)
    half = max(abs(x - x0) for x in xs)
    scale = half if half > 0 else 1.0
    t = np.array([(x - x0) / scale for x in xs], dtype=float)
    V = np.vander(t, degree + 1, increasing=True)
    c, _res, rank, _sv = np.linalg.lstsq(V, np.array(ys, dtype=float), rcond=None)
    if rank < degree + 1:
        raise OperatorError(
            'CALIB_SINGULAR',
            u'参考线在波长上过于集中，%d 阶设计矩阵秩亏（rank=%d/%d）'
            % (degree, rank, degree + 1),
            {'suggestion': u'降低阶次；或增加覆盖不同波长的参考线'})
    r = np.array(ys, dtype=float) - V @ c
    return [float(v) for v in c], float(x0), float(scale), r


def _fit_poly_robust(xs, ys, degree, rounds=3, k=3.0):
    """迭代 sigma-clip 后拟合：先把误配线剔掉，再定系数。

    为什么必须抗差：一条写错 0.3 nm 的参考线，在 3 阶拟合里能把整条曲线
    拉弯，而残差 RMS 只从 0.01 涨到 0.04——不看不出来。剔掉后重拟合是
    唯一能让"个别线错了"和"模型不该这么高阶"区分开的做法。

    返回 (系数, x_ref, x_scale, 保留的局部下标, 被剔除的局部下标)。
    """
    keep = list(range(len(xs)))
    clipped = []
    coeffs, x0, scale, r = _fit_poly([xs[i] for i in keep],
                                     [ys[i] for i in keep], degree)
    for _ in range(int(rounds)):
        if len(keep) <= degree + 2:       # 再剔就没有自由度了
            break
        r = list(r)
        med = statistics.median(r)
        mad = statistics.median([abs(v - med) for v in r])
        if mad <= 0:
            break
        thr = float(k) * 1.4826 * mad
        bad = [i for i, v in zip(keep, r) if abs(v - med) > thr]
        if not bad:
            break
        clipped.extend(bad)
        keep = [i for i in keep if i not in bad]
        coeffs, x0, scale, r = _fit_poly([xs[i] for i in keep],
                                         [ys[i] for i in keep], degree)
    return coeffs, x0, scale, keep, clipped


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
