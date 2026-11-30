# -*- coding: utf-8 -*-
"""峰形拟合算子：给每条检出峰定中心、峰高、FWHM、面积及各自的不确定度。

设计立场（与"能拟合就拟合"相反）：
**先判这条峰到底能不能定宽度，再谈拟合。**

三条硬判据，任何一条不满足就不给参数，而不是给一串看起来精密、其实由
单点或边界顶出来的数：

  1. **半高以内至少 `min_half_points` 个采样点**。1~2 个点约束不出 FWHM，
     拟合会"收敛"到某个值（通常贴着初值或边界），协方差也照样能算出来，
     但那个 σ 只反映噪声、不反映"这个宽度根本不是数据定出来的"。
  2. **峰翼必须真的降到半高以下**（`estimate_fwhm` 的 complete）。
     撞到数据边界或与邻峰连成一片时，测到的是"半个峰的宽度"。
  3. **窗口内不能有间距 < FWHM 的第二条峰**。那样的窗口是双峰，单峰模型
     的残差会把它记成噪声，χ² 可能仍过关（如果 σ 刚好够大），宽度是错的。

χ²/dof 是"模型对不对"的客观判据：> `chi2_poor` 说明峰形模型与数据不符
（多峰残余、非对称、探测器拖尾），此时参数一律标为不可用于定量。
"""
import math
import statistics

import numpy as np

from .. import fitting as F
from ..grid import step_of
from ..model import Axis, Measure
from .contract import Operator, OperatorError, derive

# 状态码 → 报告里给人看的中文短语。新增状态必须在这里登记，
# 否则表里会出现英文 code（那是给程序看的，不是给人看的）。
STATUS_ZH = {
    'ok': u'可用',
    'sigma_loose': u'可用(σ偏大)',
    'undersampled': u'欠采样',
    'edge': u'峰翼不全',
    'multipeak': u'多峰混叠',
    'window_short': u'窗口不足',
    'flat_top': u'平顶饱和',
    'low_snr': u'不显著',
    'no_width': u'宽度不可估',
    'not_converged': u'未收敛',
    'boundary': u'参数顶边界',
    'degenerate': u'Voigt退化',
    'poor_fit': u'模型不符',
    'structure': u'残差有结构',
    'no_data': u'无数据',
}

# 数值可用的状态。其余状态即使 rec 里带了 fwhm/area（拟合跑完了、数算出来了），
# 也只该在报告里展示：那个数取决于**假设的峰形**，换成 Voigt 就是另一个数。
# 拿去做趋势等于把模型误差读成实验变化——曲线会很好看，结论是假的。
# 索引里照样存这些数（检索、报告要看），筛在消费端做。
USABLE_STATUS = ('ok', 'sigma_loose')


def _sigma_window(sig, lo, hi, default=None):
    """取窗口内 σ，并把空值/0 换成该段中位数；返回 (数组, 是否算过绝对 σ)。"""
    seg = sig[lo:hi] if sig else None
    if not seg:
        return np.ones(hi - lo), False
    vals = [v for v in seg if v]
    if not vals:
        return np.ones(hi - lo), False
    med = statistics.median(vals)
    out = np.array([float(v) if v else med for v in seg], dtype=float)
    out[out <= 0] = med
    return out, True


def local_base(y, i, half_span_steps=50):
    """局部基线初值：窗口内**最低四分之一**的中位数。

    为什么不用窗口内中位数：峰比窗口宽时（0.1 nm 步长下很常见），窗口里
    过半的点都在峰上，中位数就爬到峰的半腰——于是"半高"被抬到接近峰顶，
    半高以内只剩 1 个点，整条谱被判成欠采样。这个错不报错、只让结论变成
    "所有峰都不能拟合"，看起来像数据质量问题。

    为什么用最低四分之一：峰占窗口的点数再多也少于一半（否则窗口本身就
    没框住峰），最低 25% 的样本几乎必然落在基线侧；取中位数而不是最小值，
    是为了不被单个下冲噪声拉低。

    这个值只用于"半高在哪"的初判与建窗，最终基线由拟合的 b0/b1 给出。
    """
    n = len(y)
    lo = max(0, i - int(half_span_steps))
    hi = min(n, i + int(half_span_steps) + 1)
    vals = sorted(v for v in y[lo:hi] if v is not None)
    if not vals:
        return 0.0
    k = max(1, len(vals) // 4)
    return statistics.median(vals[:k])


def measure_width(x, y, i, step):
    """实测半高宽 + 半高内点数 + 基线初值。归组半径与建窗**共用这一处**，
    否则两处估法一旦分岔，就会出现"按 A 归组、按 B 建窗"的错配。

    第二轮用第一轮得到的 FWHM 收窄基线窗口。第二轮失败必须退回第一轮：
    噪声小峰的第一轮 FWHM 常常极小，第二轮窗口只剩几格，最低分位就爬到
    峰顶之上，把"估崩了"报成"峰不存在"——理由完全不对。
    """
    base0 = local_base(y, i, 50)
    f, n, complete = F.estimate_fwhm(x, y, i, base0)
    if f and step:
        b2 = local_base(y, i, max(6, int(round(4.0 * f / step))))
        f2, n2, c2 = F.estimate_fwhm(x, y, i, b2)
        if f2:
            return f2, n2, c2, b2
    return f, n, complete, base0


class FitPeaks(Operator):
    """对 `peaks.find` 检出的每条峰做峰形拟合。

    峰形：gaussian / lorentzian / voigt。Voigt 用真 Voigt 剖面（`wofz` 闭式），
    不是 pseudo-Voigt——后者只是拟合便利品，参数没有物理含义。

    基线：窗口内同时拟合 `b0 + b1·t`（t 相对窗口中心）。上游扣过基线时
    b0 应接近 0，**b0 本身就是"基线扣得干不干净"的量化**，会写进表里。

    不确定度：加权最小二乘的协方差 (JᵀWJ)⁻¹。有 σ 时不乘 s²（σ 已经是绝对
    尺度，再乘就双重计数）；无 σ 时按残差估 s² 后缩放。

    注意：拟合的中心不确定度是**统计不确定度**，只含噪声贡献。波长标定的
    系统误差不在这里。采样网格半步长单独作为一列给出——不接受模型假设时，
    那才是能声称的精度。
    """

    id = 'peaks.fit'
    version = '1'
    requires = ('peak_table',)
    produces = ('peak_fit',)
    params = {'model': 'gaussian', 'half_window_fwhm': 4.0,
              'min_half_points': 3, 'chi2_poor': 3.0, 'chi2_tight': 0.5,
              'min_snr': 3.0, 'min_height_snr': 3.0,
              'undersampled': 'reject'}

    def apply(self, obj, model='gaussian', half_window_fwhm=4.0,
              min_half_points=3, chi2_poor=3.0, chi2_tight=0.5,
              min_snr=3.0, min_height_snr=3.0, undersampled='reject'):
        if model not in F.MODELS:
            raise OperatorError('BAD_MODEL',
                                u'未知峰形 %r：只支持 %s'
                                % (model, ' / '.join(F.MODELS)))
        if undersampled not in ('reject', 'position_only'):
            raise OperatorError(
                'BAD_PARAM',
                u'undersampled 只能是 reject（拒绝）或 position_only（只给峰位）',
                {'got': undersampled})
        peaks = obj.extensions.get('peaks')
        if not peaks:
            raise OperatorError(
                'PEAK_TABLE_MISSING',
                u'对象里没有峰表：peaks.fit 必须接在 peaks.find 之后'
                u'（否则会有两套互不相干的峰判据）')
        if not obj.axes or not obj.measures:
            raise OperatorError('NO_DATA', u'对象没有轴或强度，无法拟合')

        out = derive(obj, self.id, {'model': model,
                                    'half_window_fwhm': half_window_fwhm,
                                    'min_half_points': min_half_points,
                                    'chi2_poor': chi2_poor,
                                    'chi2_tight': chi2_tight,
                                    'undersampled': undersampled})
        out.axes = [Axis(**{**a.__dict__, 'values': list(a.values)})
                    for a in obj.axes]
        out.measures = [Measure(**{**m.__dict__, 'values': list(m.values),
                                   'sigma': list(m.sigma) if m.sigma else None})
                        for m in obj.measures]

        fits, notes = [], {'undersampled': [], 'poor': [], 'degenerate': [],
                           'multipeak': [], 'edge': [], 'unresolved': [],
                           'ok': 0}
        by_measure = {}
        for p in peaks:
            by_measure.setdefault(p['measure'], []).append(p)

        for mi, me in enumerate(obj.measures):
            bunch = by_measure.get(me.name) or []
            if not bunch:
                continue
            ax = obj.axes[mi] if mi < len(obj.axes) else obj.axes[0]
            x = list(ax.values)
            y = list(me.values)
            step = step_of(x)
            ordered = sorted(bunch, key=lambda q: q['lam'])

            # 噪声会把一条宽峰的顶打出好几个局部极大，peaks.find 会按
            # `min_separation_nm`（步长尺度）把它们当独立峰。直接用"窗口内
            # 还有别的峰"去拒绝，会让一条本来能拟合的峰被判成多峰混叠——
            # 拒得没有错，但理由错，人也看不出该调什么。
            #
            # 先按「间距 < 自身 FWHM」归组，取组内最强的当代表；组外的峰若
            # 仍在窗口里，才由 χ² 说话：真重叠会欠拟合（poor_fit），噪声分裂
            # 会拟合得很好。让数据裁决，而不是按步长猜。
            order = sorted(range(len(ordered)), key=lambda j: -ordered[j]['net'])
            used = set()
            for j in order:
                if j in used:
                    continue
                seed = ordered[j]
                gap = self._seed_gap(x, y, int(seed['index']), step)
                group = [k for k in range(len(ordered))
                         if k not in used
                         and abs(ordered[k]['lam'] - seed['lam']) < gap]
                used.update(group)
                others = [ordered[k] for k in range(len(ordered))
                          if k not in set(group)]
                rec = self._fit_one(obj, x, y, int(seed['index']), me, step,
                                    model, half_window_fwhm, min_half_points,
                                    chi2_poor, chi2_tight, undersampled,
                                    min_snr, min_height_snr, seed, others)
                rec['merged'] = len(group) - 1
                rec['merged_lam'] = [round(ordered[k]['lam'], 4)
                                     for k in group if k != j]
                # 组里本来就有别的候选峰，而单峰模型又欠拟合（χ² 超标或残差
                # 有结构）——那几乎只能是真重叠峰，不是"峰形选错了"。
                # 措辞必须跟着结论走：说"模型不符"会让人去换峰形，白费功夫。
                if rec['merged'] > 0 and rec['status'] in ('poor_fit',
                                                           'structure'):
                    rec['status'] = 'multipeak'
                    rec['note'] = (u'组内 %d 条候选峰间距 < 1×FWHM，单峰拟合'
                                   u'欠拟合（%s）：很可能是真重叠峰，需先做谱线分离'
                                   % (len(group),
                                      ('χ²/dof=%s' % rec['chi2_red'])
                                      if rec['chi2_red'] is not None
                                      else ('残差自相关 %s' % rec['resid_autocorr'])))
                fits.append(rec)
                st = rec['status']
                if st == 'ok':
                    notes['ok'] += 1
                elif st == 'undersampled':
                    notes['undersampled'].append(rec['lam_obs'])
                elif st in ('poor_fit', 'boundary'):
                    notes['poor'].append((rec['lam_obs'], st))
                elif st == 'degenerate':
                    notes['degenerate'].append(rec['lam_obs'])
                elif st == 'multipeak':
                    notes['multipeak'].append(rec['lam_obs'])
                elif st in ('edge', 'window_short', 'no_width'):
                    notes['edge'].append((rec['lam_obs'], st))
                if st in ('ok', 'sigma_loose') and rec['merged'] > 0:
                    notes['unresolved'].append(rec['lam_obs'])

        out.extensions['fits'] = fits
        out.extensions['fit_params'] = {
            'model': model, 'half_window_fwhm': half_window_fwhm,
            'min_half_points': int(min_half_points),
            'chi2_poor': chi2_poor, 'chi2_tight': chi2_tight,
            'undersampled': undersampled,
            'area_definition': 'analytic_full_space'}
        out.extensions.setdefault('tables', []).append({
            'name': 'fit',
            'title': u'峰形拟合（%s）' % F.MODEL_ZH.get(model, model),
            'rows': self._table(fits)})
        self._diagnose(out, fits, notes, model, step_of(obj.axes[0].values))
        return out

    # ------------------------------------------------------------------
    @staticmethod
    def _seed_gap(x, y, i, step):
        """归组半径 = 种子峰的实测 FWHM；量不出来就退回 2 个步长。"""
        f, _n, _c, _b = measure_width(x, y, i, step)
        if not f or f <= 0:
            return (2.0 * step) if step else 0.1
        return f

    @staticmethod
    def _fit_one(obj, x, y, i, me, step, model, hw, min_half,
                 chi2_poor, chi2_tight, undersampled, min_snr, min_height_snr,
                 pk, others):
        """一条峰的全过程。任何一步不满足都返回带原因的记录，不抛异常。"""
        n = len(y)
        lam_obs = x[i]
        rec = {'measure': me.name, 'index': i, 'lam_obs': round(lam_obs, 6),
               'model': model, 'status': 'ok', 'usable': False,
               'center': None, 'center_u': None, 'height': None,
               'height_u': None, 'fwhm': None, 'fwhm_u': None,
               'area': None, 'area_u': None, 'chi2_red': None,
               'chi2_thr': None, 'resid_autocorr': None, 'residual_rms': None,
               'n_half': 0, 'n_points': 0, 'window_nm': None,
               'base_residual': None, 'grid_step_nm': round(step, 6),
               'neighbors': [], 'note': ''}

        if pk.get('flat_top'):
            rec['status'] = 'flat_top'
            rec['note'] = u'峰顶平顶：探测器/计数链饱和，峰高与宽度都不可用'
            return rec
        if pk.get('snr') is not None and pk['snr'] < min_snr:
            rec['status'] = 'low_snr'
            rec['note'] = u'信噪比 %.1f < %.1f：不作拟合' % (pk['snr'], min_snr)
            return rec

        # 基线初值 → 量半高宽（与归组半径同一处实现）
        fwhm0, n_half, complete, base0 = measure_width(x, y, i, step)
        rec['n_half'] = n_half
        if fwhm0 is None or fwhm0 <= 0:
            rec['status'] = 'no_width'
            rec['note'] = u'峰顶未高过局部基线，量不出半高宽'
            return rec


        if not complete:
            rec['status'] = 'edge'
            rec['note'] = (u'峰翼未降到半高以下（撞数据边界或与邻峰连成一片），'
                           u'半高宽只能当下界，无法拟合')
            return rec

        # 峰体内部的邻峰已由归组处理（间距 < 1×FWHM 的峰是同一个峰的候选），
        # 这里不再用间距拒绝——组外峰必然 ≥1×FWHM 远，按间距判据也判不到，
        # 写了就是死代码。真重叠交给 χ²：组内多峰 + 单峰欠拟合 = multipeak。


        if n_half < min_half:
            # 欠采样：宽度不可定。要么拒绝，要么只给插值峰位。
            if undersampled == 'position_only':
                c, ok = F.parabolic_center(x, y, i)
                if ok:
                    rec['center'] = round(c, 6)
                    rec['center_u'] = round(step / 2.0, 6)
                    rec['note'] = (u'半高内仅 %d 个采样点：只给三点抛物线峰位，'
                                   u'宽度/面积/峰高一律不给' % n_half)
                else:
                    rec['note'] = (u'半高内仅 %d 个采样点，且三点构不成单峰'
                                   % n_half)
            else:
                rec['note'] = (u'半高内仅 %d 个采样点（需 ≥%d）：宽度不可定，'
                               u'拟合会给出贴着初值或边界的假精度'
                               % (n_half, int(min_half)))
            rec['status'] = 'undersampled'
            return rec

        # 建窗：±hw×FWHM，裁到数据范围
        w = hw * fwhm0
        lo = int(np.searchsorted(x, lam_obs - w, side='left'))
        hi = int(np.searchsorted(x, lam_obs + w, side='right'))
        lo, hi = max(0, lo), min(n, hi)
        seg = [v for v in y[lo:hi] if v is not None]
        npar = F.n_params(model)
        if len(seg) < npar + 3:
            rec['status'] = 'window_short'
            rec['note'] = (u'窗口内可用点 %d 个，不足以约束 %d 个参数'
                           % (len(seg), npar))
            return rec
        rec['n_points'] = len(seg)
        rec['window_nm'] = (round(x[lo], 4), round(x[hi - 1], 4))
        # 窗口内的组外邻峰：不拒绝（交给 χ²），但必须记下来——拟合能过
        # 不等于窗口里没别的结构，读表的人有权知道。
        rec['neighbors'] = [round(q['lam'], 4) for q in others
                            if x[lo] <= q['lam'] <= x[hi - 1]]

        xw = np.asarray(x[lo:hi], dtype=float)
        yw = np.asarray([np.nan if v is None else v for v in y[lo:hi]],
                        dtype=float)
        sig_w, absolute = _sigma_window(me.sigma, lo, hi)
        x0 = lam_obs                       # 相对化基准：让斜率项量纲可比
        t = xw - x0
        ok = np.isfinite(yw)
        if int(ok.sum()) < npar + 3:
            rec['status'] = 'window_short'
            rec['note'] = u'窗口内有效点不足（含缺测）'
            return rec

        p0 = F.initial_guess(model, t[ok], yw[ok], int(np.argmax(yw[ok])),
                             fwhm0, base0)
        lo_b, hi_b = F.bounds(model, float(t[ok].max() - t[ok].min()),
                              float(np.max(np.abs(yw[ok]))))
        try:
            from scipy.optimize import least_squares
            res = least_squares(
                lambda p: (F.shape(model, t[ok], p) - yw[ok]) / sig_w[ok],
                p0, bounds=(lo_b, hi_b), method='trf', x_scale='jac',
                ftol=1e-12, xtol=1e-12, gtol=1e-12, max_nfev=5000)
        except Exception as e:                              # noqa: BLE001
            rec['status'] = 'not_converged'
            rec['note'] = u'拟合过程异常：%r' % e
            return rec
        if not res.success:
            rec['status'] = 'not_converged'
            rec['note'] = u'未收敛：%s' % (res.message or '')
            return rec

        p = [float(v) for v in res.x]
        chi2 = float(2.0 * res.cost)
        dof = max(int(ok.sum()) - npar, 1)
        if absolute:
            chi2_red = chi2 / dof
        else:
            # 没有绝对 σ 时，残差是按"数据单位"算的，除以 dof 就是残差方差
            # 本身——它同时就是缩放因子，**按定义恒被归一化到 1**，拿去和
            # 阈值比只会得到 300 这种数，把一条完全正常的拟合成判成"模型
            # 不符"。所以这里不做 χ² 检验，只报残差 RMS，并明说模型未经检验。
            chi2_red = None
            rec['residual_rms'] = round(math.sqrt(chi2 / dof), 6)
        rec['chi2_red'] = None if chi2_red is None else round(chi2_red, 4)

        # 协方差：J 已是加权雅可比（残差已除过 σ），JᵀJ 即 Fisher 信息
        try:
            jtj = np.asarray(res.jac, dtype=float).T @ np.asarray(res.jac, dtype=float)
            cov = np.linalg.inv(jtj)
        except (np.linalg.LinAlgError, ValueError):
            rec['status'] = 'not_converged'
            rec['note'] = u'雅可比奇异（参数不可分辨），协方差算不出来'
            return rec
        if not absolute:
            # 没有绝对 σ：权重只有相对意义，按残差估尺度后缩放
            s2 = chi2 / dof
            cov = cov * s2

        # 物理参数是否顶到边界：active_mask 是 trf 的直接结论，比"离边界小于
        # 某个容差"可靠——它由算法判定，不依赖人为阈值。
        try:
            am = list(res.active_mask)
        except AttributeError:
            am = [0] * len(p)
        if any(am[j] for j in range(min(4, len(am)))):
            rec['status'] = 'boundary'
            hit = [F.PARAM_NAMES[model][j] for j in range(len(am)) if am[j]]
            rec['note'] = u'参数顶到边界：%s（数据不支持该模型或窗口不覆盖整条峰）' \
                % ','.join(hit)
        if model == 'voigt' and rec['status'] == 'ok':
            for j, nm in ((2, 'sigma_g'), (3, 'gamma')):
                u = math.sqrt(max(cov[j, j], 0.0)) if j < cov.shape[0] else None
                if u is None or (p[j] > 0 and u / p[j] > 1.0):
                    rec['status'] = 'degenerate'
                    rec['note'] = (u'Voigt 的高斯/洛伦兹分量不可分辨'
                                   u'（%s 的相对不确定度 %.0f%%）：'
                                   u'改用 gaussian 或 lorentzian'
                                   % (nm, 100.0 * (u / p[j] if p[j] else 0)))
                    break
        # χ²/dof 的期望是 1，但它自己的标准差是 √(2/dof)。dof=200 时 1σ 只有
        # 0.10，χ²_red=2.8 已经不是"有点差"而是偏离 1 达 18σ；固定用 3.0 当
        # 门槛等于：数据点越多越看不见模型错。所以阈值随 dof 收紧，并给一个
        # 1.5 的下限（empirical σ 常被系统性低估 10~20%，1.44 不该报错）。
        chi2_thr = min(float(chi2_poor),
                       max(1.5, 1.0 + 3.0 * math.sqrt(2.0 / dof)))
        rec['chi2_thr'] = round(chi2_thr, 3)
        if rec['status'] == 'ok' and chi2_red is not None \
                and chi2_red > chi2_thr:
            rec['status'] = 'poor_fit'
            rec['note'] = (u'χ²/dof=%.2f > %.2f（dof=%d 时该门槛为 %.2f）：'
                           u'峰形模型与数据不符（多峰残余/非对称/拖尾），'
                           u'参数不可用于定量'
                           % (chi2_red, chi2_thr, dof, chi2_thr))
        elif rec['status'] == 'ok' and chi2_red is not None \
                and chi2_red < chi2_tight:
            rec['status'] = 'sigma_loose'
            rec['note'] = (u'χ²/dof=%.2f < %.1f：σ 可能被高估，'
                           u'不确定度偏保守' % (chi2_red, chi2_tight))

        # 残差一阶自相关：χ² 只能发现"残差太大"，发现不了"残差有结构"。
        # 两条同宽高斯相距 0.4×FWHM 时，其和与一个略宽的单峰几乎无法区分，
        # χ²_red 可以是 0.88——但残差会呈"中间负、两翼正"的系统起伏，
        # 相邻残差同号，自相关显著为正。这是白噪声检验的标准做法，
        # 也是单峰模型唯一还能自证"我不够用"的地方。
        n_e = int(ok.sum())
        if n_e >= 8:
            e = (F.shape(model, t[ok], p) - yw[ok]) / sig_w[ok]
            denom = float(np.sum(e * e))
            rho = float(np.sum(e[:-1] * e[1:]) / denom) if denom > 0 else 0.0
            rec['resid_autocorr'] = round(rho, 4)
            lim = 3.0 / math.sqrt(n_e)
            if rec['status'] == 'ok' and rho > lim:
                rec['status'] = 'structure'
                rec['note'] = (u'残差一阶自相关 %.2f 超出白噪声范围 ±%.2f：'
                               u'模型缺少结构（多峰/非对称/拖尾）'
                               % (rho, lim))

        # 平移回绝对坐标：中心 = x0 + p[0]；其余参数与相对化无关
        center = x0 + p[0]
        p_abs = list(p)
        p_abs[0] = center
        rec.update({
            'center': round(center, 6),
            'center_u': round(math.sqrt(max(cov[0, 0], 0.0)), 6),
            'height': round(p[1], 6),
            'height_u': round(math.sqrt(max(cov[1, 1], 0.0)), 6),
            'fwhm': round(F.fwhm_of(model, p), 6),
            'fwhm_u': _r(F.propagate(lambda q: F.fwhm_of(model, q), p, cov)),
            'area': round(F.area_of(model, p), 6),
            'area_u': _r(F.propagate(lambda q: F.area_of(model, q), p, cov)),
            'base_residual': round(p[-2], 6),
            'usable': rec['status'] in ('ok', 'sigma_loose'),
            # 提图要用：参数相对 x_ref（不是绝对波长），所以两者必须成对存，
            # 单存一个就会让画出来的曲线整体平移——图上看着还挺像。
            'x_ref': round(x0, 9),
            'params': [float(v) for v in p],
        })
        # 峰表是按 y[i] ≥ kσ 筛的，但**谱没扣基线时 y[i] 是绝对值**——400 cps
        # 的基线上 σ≈20，任何局部涨落都能过 3σ。这样的"峰"照样能拟合收敛、
        # χ² 照样过关（对纯泊松噪声拟合高斯，χ² 天生≈1），于是噪声变成一条
        # 带误差棒的漂亮结果。唯一可靠的判据是**峰高自己的显著性**：
        # height/height_u 就是"这个峰的高度是几倍不确定度"。
        if rec['status'] in ('ok', 'sigma_loose'):
            hu = rec['height_u'] or 0.0
            tstat = (rec['height'] / hu) if hu > 0 else 0.0
            if tstat < min_height_snr:
                rec['status'] = 'low_snr'
                rec['usable'] = False
                rec['note'] = (u'拟合峰高 %.1f±%.1f（%.1fσ < %.1fσ）：'
                               u'基线涨落，不是峰'
                               % (rec['height'], hu, tstat, min_height_snr))
        return rec

    # ------------------------------------------------------------------
    @staticmethod
    def _table(fits):
        rows = []
        for r in fits:
            rows.append({
                u'曲线': r['measure'],
                u'观测峰位/nm': r['lam_obs'],
                u'中心/nm': r['center'],
                u'中心1σ/nm': r['center_u'],
                u'网格半步长/nm': round(r['grid_step_nm'] / 2.0, 6),
                u'峰高': None if r['height'] is None else round(r['height'], 3),
                u'峰高1σ': None if r['height_u'] is None else round(r['height_u'], 3),
                u'FWHM/nm': r['fwhm'],
                u'FWHM1σ/nm': r['fwhm_u'],
                u'面积': None if r['area'] is None else round(r['area'], 4),
                u'面积1σ': None if r['area_u'] is None else round(r['area_u'], 4),
                u'基线残余': r['base_residual'],
                u'χ²/dof': r['chi2_red'],
                u'半高点数': r['n_half'],
                u'同组峰数': (r['merged'] + 1) if r.get('merged') is not None else 1,
                u'状态': STATUS_ZH.get(r['status'], r['status']),
            })
        return rows

    # ------------------------------------------------------------------
    @staticmethod
    def _diagnose(out, fits, notes, model, step):
        """诊断只汇总，不逐峰刷屏——一张谱几十条峰，逐条报等于没说。"""
        n = len(fits)
        usable = sum(1 for r in fits if r['usable'])
        out.diag('FIT_DONE', 'info', 'fits', 'n=%d/usable=%d' % (n, usable),
                 u'峰形拟合完成（%s）：%d 条峰中 %d 条参数可用于定量'
                 % (F.MODEL_ZH.get(model, model), n, usable))
        if notes['undersampled']:
            lam = notes['undersampled']
            hint = (u'要定宽度必须减小采样步长重扫：步长 ≤ FWHM/3'
                    u'（当前 %.3f nm 太粗）' % step) if step else \
                   u'要定宽度必须减小采样步长重扫（步长 ≤ FWHM/3）'
            out.diag('FIT_UNDERSAMPLED', 'blocking', 'fits',
                     'n=%d: %s' % (len(lam),
                                   ','.join('%.2f' % v for v in lam[:8])),
                     u'%d 条峰的半高以内采样点不足 %d 个：宽度不可定，峰位仍可用'
                     % (len(lam), 3), hint)
        if notes['multipeak']:
            out.diag('FIT_MULTIPEAK', 'maintenance', 'fits',
                     'n=%d' % len(notes['multipeak']),
                     u'%d 条峰所在窗口内有多条候选峰，且单峰拟合欠拟合'
                     u'（χ² 超标或残差有结构）：很可能是真重叠峰，需谱线分离：%s'
                     % (len(notes['multipeak']),
                        ','.join('%.2f' % v for v in notes['multipeak'][:6])),
                     u'缩小窗口 / 换多峰模型；或先按峰表用"多峰混叠"口径出数')
        if notes['unresolved']:
            out.diag('FIT_UNRESOLVED', 'info', 'fits',
                     'n=%d: %s' % (len(notes['unresolved']),
                                   ','.join('%.2f' % v
                                            for v in notes['unresolved'][:8])),
                     u'%d 条峰通过拟合检验，但窗口内还有别的候选峰'
                     u'（间距 < 1×FWHM）：若它们是**真**重叠峰，这里给出的是'
                     u'等效单峰参数，中心偏于两者之间、FWHM 偏大，'
                     u'不是任何一条真峰的参数' % len(notes['unresolved']),
                     u'要排除这一层：用更小的步长确认峰顶是否分裂，'
                     u'或按多峰模型处理')
        if notes['edge']:
            out.diag('FIT_EDGE', 'info', 'fits',
                     'n=%d: %s' % (len(notes['edge']),
                                   ','.join('%.2f(%s)' % v
                                            for v in notes['edge'][:6])),
                     u'%d 条峰位于数据边界或与邻峰连成一片，峰翼不完整，未拟合'
                     % len(notes['edge']))
        if notes['poor']:
            out.diag('FIT_POOR', 'maintenance', 'fits',
                     'n=%d: %s' % (len(notes['poor']),
                                   ','.join('%.2f(%s)' % v
                                            for v in notes['poor'][:8])),
                     u'%d 条峰拟合后 χ² 不达标或参数顶到边界：'
                     u'参数已写出但标为不可用于定量' % len(notes['poor']),
                     u'换峰形（lorentzian 适合碰撞展宽/仪器拖尾）、'
                     u'缩小窗口避开邻近结构，或检查是否多峰叠加')
        if notes['degenerate']:
            out.diag('FIT_DEGENERATE', 'maintenance', 'fits',
                     'n=%d' % len(notes['degenerate']),
                     u'%d 条峰的 Voigt 高斯/洛伦兹分量不可分辨：'
                     u'单条峰线型本身无法拆出两种展宽机制' % len(notes['degenerate']),
                     u'改用 gaussian（仪器展宽主导）或 lorentzian（碰撞/自然展宽主导）')
        untested = sum(1 for r in fits if r.get('residual_rms') is not None)
        if untested:
            out.diag('FIT_NO_SIGMA', 'maintenance', 'fits', 'n=%d' % untested,
                     u'%d 条峰已完成拟合，但所在曲线没有不确定度：参数照常给出，'
                     u'而**模型是否合适无法检验**（χ² 在无 σ 时按定义恒为 1，'
                     u'那不是拟合好，是检验不成立）' % untested,
                     u'补一列 σ（计数按泊松、已有重复测量按实测），'
                     u'才能判断峰形选得对不对')


def _r(v):
    return None if v is None else round(v, 6)
