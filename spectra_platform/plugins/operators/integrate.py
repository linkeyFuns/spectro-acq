# -*- coding: utf-8 -*-
"""示例算子：谱线积分强度（区间梯形积分 + 可选线性基线 + σ 传播）。

放在 `plugins/operators/` 下即被加载，**不需要改 spectra_core/ 任何文件**。
自己写插件时照这份抄：声明 PLUGIN_API 与 OPERATORS 就够了。

口径（写在这里，不在别处再来一套）：
  1. 积分用梯形法。`baseline='linear'` 先减去区间两端点的连线（弦），
     `'none'` 不扣。减弦而不是减常数：宽区间上倾斜本底很常见，
     减常数会把斜率算进强度里。
  2. σ 传播用精确系数，不是"σ × 区间宽度"的估计：
     面积 = Σ w_i·(y_i − b_i)，把 b 展开成端点 y 的线性组合后，
     每个 y_i 的系数 c_i 就是它的权重，var = Σ (c_i·σ_i)²（独立假设）。
  3. 轴有缺测段时按段分别积分再相加，并出诊断说明；**绝不跨段连线**。
"""
from spectra_core.grid import segments as _segments, step_of as _step_of
from spectra_core.model import Axis, Measure
from spectra_core.operators.contract import Operator, OperatorError, derive


def _pieces(x, y, segs, lo, hi):
    """区间内的连续段：按网格断裂切，遇到越界或缺失值也断开。"""
    out = []
    for a, b in segs:
        cur = []
        for i in range(a, b):
            inside = lo <= x[i] <= hi
            if not inside or y[i] is None:
                if len(cur) >= 2:
                    out.append(cur)
                cur = []
                continue
            cur.append(i)
        if len(cur) >= 2:
            out.append(cur)
    return out


def _area_and_sigma(x, y, sigma, idx, baseline):
    """一段的（净）面积与方差。返回 (area, var, 系数)。"""
    n = len(idx)
    w = []
    for k in range(n):
        if k == 0:
            w.append((x[idx[1]] - x[idx[0]]) / 2.0)
        elif k == n - 1:
            w.append((x[idx[-1]] - x[idx[-2]]) / 2.0)
        else:
            w.append((x[idx[k + 1]] - x[idx[k - 1]]) / 2.0)

    if baseline == 'linear' and n >= 2:
        x0, xn = x[idx[0]], x[idx[-1]]
        span = xn - x0
        t = [(x[i] - x0) / span if span else 0.0 for i in idx]
        # 面积 = Σ w_i·y_i − y_0·W0 − y_n·Wn，所以端点系数要整体减掉 W0/Wn；
        # 中间点系数就是梯形权重。写成"每点都减 W0(1−t)+Wn·t"是错的——
        # 那样相当于把整条基线又乘了一遍点数，面积会差一个量级（已实测）。
        w0 = sum(wi * (1.0 - ti) for wi, ti in zip(w, t))
        wn = sum(wi * ti for wi, ti in zip(w, t))
        coeff = list(w)
        coeff[0] -= w0
        coeff[-1] -= wn
    else:
        coeff = list(w)

    area = sum(c * y[i] for c, i in zip(coeff, idx))
    if sigma is None:
        return area, None, coeff
    var = sum((c * sigma[i]) ** 2 for c, i in zip(coeff, idx)
              if sigma[i] is not None)
    return area, var, coeff


class Integrate(Operator):
    """区间积分强度：给定量子产额、谱线强度比这类结论提供可复算的量。"""

    id = 'peaks.integrate'
    version = '1'
    requires = ()
    produces = ('integrated_intensity',)
    params = {'lo': None, 'hi': None, 'baseline': 'linear'}

    def apply(self, obj, lo=None, hi=None, baseline='linear'):
        if not obj.axes or not obj.measures:
            raise OperatorError('NO_DATA', u'对象没有轴或强度，无法积分')
        if baseline not in ('linear', 'none'):
            raise OperatorError('BAD_PARAM',
                                u'baseline 只能是 linear 或 none，收到 %r' % baseline)
        ax = obj.axes[0]
        x = ax.values
        if any(not isinstance(v, (int, float)) for v in x):
            raise OperatorError('NON_NUMERIC_AXIS',
                                u'轴 `%s` 不是数值（%s），无法按区间积分'
                                % (ax.name, ax.unit or '无单位'))

        xmin, xmax = min(x), max(x)
        req_lo = xmin if lo is None else float(lo)
        req_hi = xmax if hi is None else float(hi)
        if req_hi <= req_lo:
            raise OperatorError('BAD_RANGE',
                                u'区间下限 %.6g 不小于上限 %.6g' % (req_lo, req_hi))
        lo_c, hi_c = max(req_lo, xmin), min(req_hi, xmax)
        clipped = (lo_c != req_lo) or (hi_c != req_hi)
        if hi_c <= lo_c:
            raise OperatorError(
                'EMPTY_RANGE',
                u'区间 %.6g–%.6g 与数据范围 %.6g–%.6g 没有交集'
                % (req_lo, req_hi, xmin, xmax))

        out = derive(obj, self.id, {'lo': lo, 'hi': hi, 'baseline': baseline})
        out.axes = [Axis(**{**a.__dict__, 'values': list(a.values)}) for a in obj.axes]
        out.measures = [Measure(**{**m.__dict__, 'values': list(m.values),
                                   'sigma': list(m.sigma) if m.sigma else None})
                        for m in obj.measures]

        step = _step_of(x)
        segs = _segments(x, step) if step else [(0, len(x))]
        rows, notes = [], []
        for me in obj.measures:
            pieces = _pieces(x, me.values, segs, lo_c, hi_c)
            if not pieces:
                notes.append(u'曲线 `%s` 在区间内不足 2 个有效点，未积分' % me.name)
                continue
            total, var, n_pts = 0.0, 0.0, 0
            for idx in pieces:
                area, v, _c = _area_and_sigma(x, me.values, me.sigma, idx, baseline)
                total += area
                n_pts += len(idx)
                if v is None:
                    var = None
                elif var is not None:
                    var += v
            sig = None if var is None else var ** 0.5
            rows.append({
                u'曲线': me.name,
                u'区间下限': round(lo_c, 6),
                u'区间上限': round(hi_c, 6),
                u'点数': n_pts,
                u'连续段': len(pieces),
                u'积分强度': round(total, 6),
                u'σ': None if sig is None else round(sig, 6),
                u'单位': '%s·%s' % (me.unit or '?', ax.unit or '?'),
                u'基线': baseline,
            })
            if me.sigma is None:
                notes.append(u'曲线 `%s` 无不确定度：积分强度可用，σ 留空（不编造）'
                             % me.name)

        if not rows:
            raise OperatorError('NO_DATA', u'区间内没有可积分的点')

        out.extensions['integration'] = {
            'baseline': baseline, 'lo': lo_c, 'hi': hi_c,
            'clipped': clipped, 'segments': len(segs), 'rows': rows,
        }
        out.extensions['tables'] = [{'name': 'integration', 'title': u'积分强度',
                                     'rows': rows}]
        out.diag('INTEGRATED', 'info', 'intensity',
                 '%.6g–%.6g' % (lo_c, hi_c),
                 u'积分强度已算出；σ 为独立假设下的传播结果')
        if clipped:
            out.diag('INTEGRATION_CLIPPED', 'maintenance', 'intensity',
                     '%.6g–%.6g' % (req_lo, req_hi),
                     u'请求区间超出数据范围，已按 %.6g–%.6g 截断'
                     % (lo_c, hi_c))
        if len(pieces) > 1:
            out.diag('INTEGRATION_SEGMENTED', 'maintenance', 'axis',
                     '%d 段' % len(pieces),
                     u'区间内有缺测段或越界点：已按段分别积分再相加，未跨段连线')
        for n in notes:
            out.diag('INTEGRATION_NOTE', 'info', 'intensity', '', n)
        return out


PLUGIN_API = 1
OPERATORS = [Integrate()]
