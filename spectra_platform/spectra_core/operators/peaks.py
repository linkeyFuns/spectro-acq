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


MOM_WINDOW_NM = 0.8        # 矩量积分半窗（约为本机 FWHM 0.3 nm 的 2.7 倍）
MOM_EDGE_FRAC = 0.02       # 窗口边缘残余 > 峰高 2% ⇒ 峰翼被截，面积不可信
MOM_MIN_SNR = 5.0          # 半高宽只在这个信噪比以上才给：低于它半高位置由噪声决定


def _half_span(xwin, net, half, center_i):
    """从峰顶向两侧找半高边界。返回 (左, 右)。

    起点取**顶部区域的加权质心**而不是单点最大值：欠采样/削顶时峰顶是
    一片平台，带噪声时"哪个点最大"是随机的，从随机点出发会让左右半宽比
    假性失衡（实测一条完全对称的梯形峰算出 asym=1.59）。

    两侧各自**就近**找交叉，不从窗口边缘扫描：窗口边缘若有一条低于检出
    阈值的邻近结构（未进峰表，multi 检测不到），从边缘扫描会把它当成
    本峰的半高边界——实测 405.46 nm 的质心因此飞到 431.35 nm。
    """
    xl = xr = None
    k = center_i
    while k - 1 >= 0:
        if net[k - 1] < half <= net[k]:
            t = (half - net[k - 1]) / (net[k] - net[k - 1])
            xl = xwin[k - 1] + t * (xwin[k] - xwin[k - 1])
            break
        k -= 1
    k = center_i
    while k + 1 < len(net):
        if net[k + 1] < half <= net[k]:
            t = (half - net[k]) / (net[k + 1] - net[k])
            xr = xwin[k] + t * (xwin[k + 1] - xwin[k])
            break
        k += 1
    return xl, xr


class PeakMoments(Operator):
    """用矩量法取面积 / 半高宽，不假设任何峰形函数。

    为什么需要它（实测，见 docs/术语与口径手册.md §11.4）：
    本机 0.1 nm 步长下，狭缝卷积出的峰只剩 2~3 个平台点加两步阶跃，
    斜坡宽度（≈0.02 nm）比步长还窄。任何 5~6 参数的解析峰形在这个尺度上
    都不可辨识——同一份宽扫谱实测 χ²/dof：gaussian 194~475、梯形 103~1408、
    Voigt 更差（63/75 条参数顶边界）。这不是"模型选错"，是采样定理的边界。

    矩量法只做三件对形状不敏感的事：
      - 面积：窗口内净信号的**梯形积分**。光子数守恒，与峰形无关。
      - 半高宽：峰顶两侧跨半高的线性插值。只有一个可调量，3~5 点峰仍可解；
        合成数据实测单次精度 0.035 nm（0.35 步长）——这是 0.1 nm 步长的上限。
      - 不对称度：左右半宽比，作为"这个 FWHM 是否被双线/肩峰污染"的质量指标。

    它不替换 peaks.fit：峰宽 ≫ 步长且信噪比高时，拟合给的不确定度更小。
    两者并存，由配方选。
    """

    id = 'peaks.moments'
    version = '1'
    requires = ('peak_table', 'baseline_subtracted')
    produces = ('peak_moments',)
    params = {'window_nm': MOM_WINDOW_NM, 'edge_frac_max': MOM_EDGE_FRAC,
              'min_snr': MOM_MIN_SNR, 'resid_pts': 5}

    def apply(self, obj, window_nm=MOM_WINDOW_NM, edge_frac_max=MOM_EDGE_FRAC,
              min_snr=MOM_MIN_SNR, resid_pts=5):
        peaks = obj.extensions.get('peaks') or []
        if not peaks:
            raise OperatorError(
                'NO_PEAKS', u'没有峰表：peaks.moments 必须接在 peaks.find 之后')
        if not obj.axes or not obj.measures:
            raise OperatorError('NO_DATA', u'对象没有轴或强度，无法算矩量')
        out = derive(obj, self.id, {'window_nm': window_nm,
                                    'edge_frac_max': edge_frac_max,
                                    'min_snr': min_snr})
        out.axes = [Axis(**{**a.__dict__, 'values': list(a.values)})
                    for a in obj.axes]
        out.measures = [Measure(**{**m.__dict__, 'values': list(m.values),
                                   'sigma': list(m.sigma) if m.sigma else None})
                        for m in obj.measures]

        ax = obj.axes[0]
        xs = ax.values
        n = len(xs)
        step = _axis_step(ax)
        cols = {m.name: m for m in obj.measures}
        k_win = max(2, int(round(window_nm / step))) if step else 4

        n_ok, n_cut, n_weak, n_uneven = 0, 0, 0, 0
        # 轴必须等间距。面积是 Σ net×step、半高插值也按等步长写的；
        # 标定用的离散点集合（hgcheck 常每段只扫几条线，点间跨几 nm）
        # 在这套算式下会给出荒谬结果——实测一条 net=253 cps 的峰算出
        # area=48492 cps·nm、质心被甩到 26 nm 外。宁可不给，不给假数。
        _ds = [xs[j + 1] - xs[j] for j in range(len(xs) - 1)]
        _med = statistics.median(_ds) if _ds else 0.0
        uneven = bool(_ds) and (
            _med <= 0
            or any(abs(d - _med) > max(1e-9, 0.01 * abs(_med)) for d in _ds))

        for p in peaks:
            me = cols.get(p.get('measure'))
            i0 = p.get('index')
            if me is None or i0 is None:
                p['mom_status'] = 'no_measure'
                continue
            if uneven:
                p['mom_status'] = 'uneven_axis'
                p['area'], p['area_u'] = None, None
                p['fwhm'], p['fwhm_u'] = None, None
                n_uneven += 1
                continue
            lo, hi = max(0, i0 - k_win), min(n, i0 + k_win + 1)
            if hi - lo < 6:
                p['mom_status'] = 'too_narrow'
                continue
            y = me.values[lo:hi]
            # 缺测点不插值：插值会把一个洞变成一段假信号，面积随之虚增。
            if any(v is None for v in y):
                p['mom_status'] = 'has_missing'
                continue
            # 残余基线取窗口两端各 resid_pts 点的中位数。配方已扣底，这里只
            # 收拾扣不干净的余量；用两端而不是全窗中位数，是因为峰占满窗时
            # 全窗中位数会爬到半腰。
            r = max(1, min(int(resid_pts), (hi - lo) // 4))
            resid = statistics.median(y[:r] + y[-r:])
            net = [v - resid for v in y]
            pk = max(net)
            if pk <= 0:
                p['mom_status'] = 'no_signal'
                continue

            # 窗口里还藏着别的峰时，面积会把邻居一起加进来——宁可标不可用。
            # 判据取 peaks.find 的峰表，而不是"窗口内的局部极大"：等值平台
            # （削顶或欠采样）上每个点都满足局部极大，会把一条峰数成十几个，
            # 于是所有削顶峰都被误判成"多峰"而丢掉面积。
            multi = any(
                q is not p and q.get('measure') == p.get('measure')
                and q.get('lam') is not None
                and abs(q['lam'] - (p.get('lam') or 0.0)) <= float(window_nm)
                for q in peaks)

            half = pk / 2.0
            xwin = xs[lo:hi]
            # 顶部 10% 的加权质心作为"峰顶在哪"的稳健估计：噪声不会把它
            # 像单点最大值那样推来推去，平台峰也自然落在平台中央。
            top = [(j, net[j]) for j in range(len(net)) if net[j] >= 0.9 * pk]
            sw_t = sum(w for _j, w in top)
            c_top = (sum(xwin[j] * w for j, w in top) / sw_t) if sw_t > 0 \
                else xwin[net.index(pk)]
            c_i = min(range(len(net)), key=lambda j: abs(xwin[j] - c_top))

            sig = me.sigma[lo:hi] if me.sigma else None
            sig_med = statistics.median([float(v) for v in sig if v]) if sig else 0.0
            # **峰区** = 从峰顶向两侧扩到净信号落到阈值以下，面积/质心/半高
            # 都只在这段上算，不整窗积分。阈值取 min(20% 峰高, 3σ)：
            # 强峰用 3σ（把整个翼包进来），弱峰用 20%（不把噪声当峰体）。
            # 这一条是必需的：窗口边缘常有一条低于检出阈值的邻近结构，
            # 它不入峰表，multi 查不到，整窗积分会把它算进面积、把质心
            # 拖出几十纳米（实测 405 nm 的峰质心落在 431 nm）。
            thr = min(0.2 * pk, 3.0 * sig_med) if sig_med else 0.2 * pk
            a0 = a1 = c_i
            while a0 - 1 >= 0 and net[a0 - 1] > thr:
                a0 -= 1
            while a1 + 1 < len(net) and net[a1 + 1] > thr:
                a1 += 1
            seg = net[a0:a1 + 1]
            xseg = xwin[a0:a1 + 1]
            edge_hit = (a0 == 0) or (a1 == len(net) - 1)

            # 面积：梯形法。矩形法（sum×step）在 3 点峰上会因曲率系统性偏小。
            area = 0.0
            for a in range(len(seg) - 1):
                area += 0.5 * (seg[a] + seg[a + 1]) * step
            area_u = None
            if sig and all(sig):
                var = 0.0
                for a in range(len(seg)):
                    w = step if 0 < a < len(seg) - 1 else 0.5 * step
                    var += (w * float(sig[a0 + a])) ** 2
                area_u = math.sqrt(var)

            xl, xr = _half_span(xseg, seg, half, c_i - a0)
            fwhm = (xr - xl) if (xl is not None and xr is not None) else None
            # 对称度：左右半宽比。削顶让顶部变平、两侧同时变宽，比值仍≈1；
            # 双线/肩峰才明显偏离，此时 FWHM 不是单一物理宽度。
            asym = None
            if fwhm and fwhm > 0 and xr > c_top:
                asym = (c_top - xl) / (xr - c_top)

            edge_frac = max(0.0, net[0], net[-1]) / pk
            snr = p.get('snr') or 0.0
            p['mom_edge_frac'] = round(edge_frac, 4)

            # 峰区触到窗口边界，或窗口内另有一条入表的峰：面积与半高宽
            # 同时不可信（翼被截既丢面积也压不准半高）。数值一律置 None，
            # 不留给下游"看着像数"的机会。
            if edge_hit or multi:
                p['mom_status'] = 'truncated' if edge_frac > float(edge_frac_max) \
                    else 'multi'
                p['area'], p['area_u'] = None, None
                p['fwhm'], p['fwhm_u'] = None, None
                n_cut += 1
            else:
                p['area'] = area
                p['area_u'] = area_u
                if snr and snr < float(min_snr):
                    # 面积仍可用（光子数不因信噪比低而偏），半高宽不行。
                    p['fwhm'], p['fwhm_u'] = None, None
                    p['mom_status'] = 'ok'
                    p['mom_weak'] = True
                    n_weak += 1
                else:
                    p['fwhm'] = fwhm
                    # 半高宽的精度由步长量化决定，不是由拟合协方差决定。
                    # 合成实测单次 std 0.035 nm < 半步长 0.05 ⇒ 报半步长（保守）。
                    p['fwhm_u'] = (step / 2.0) if fwhm else None
                    if fwhm:
                        p['mom_status'] = 'ok'
                        n_ok += 1
                    else:
                        # 峰只有 1 个点高于半高（比步长还窄）：半高交叉不存在。
                        # 状态必须说出来，否则"给了 FWHM"与"给不出"看起来一样。
                        p['mom_status'] = 'no_width'
                        n_cut += 1
            # 质心只在本峰完整可见时给。峰翼触窗或窗口内有另一条峰时，
            # 质心代表的是"窗口内可见那部分的质心"，不是峰位——这类峰的
            # 质心会正好落在窗口边缘（实测偏差恒等于窗口半宽 0.8 nm）。
            if not (edge_hit or multi):
                # 面积加权一阶矩。精度约 0.02 nm（0.2 步），比网格峰值的
                # 半步长量化好一个量级——峰位漂移这类问题才看得见。
                sw = sum(seg)
                if sw > 0.5 * pk:
                    p['mom_center'] = sum(seg[a] * xseg[a]
                                          for a in range(len(seg))) / sw
                    if sig and all(sig):
                        p['mom_center_u'] = math.sqrt(
                            sum(((float(sig[a0 + a]) if sig[a0 + a] else 0.0)
                                 * (xseg[a] - p['mom_center'])) ** 2
                                for a in range(len(seg)))) / sw
            p['mom_asym'] = None if asym is None else round(asym, 4)

        out.extensions['peaks'] = peaks
        out.extensions['moments_params'] = {
            'window_nm': window_nm, 'edge_frac_max': edge_frac_max,
            'min_snr': min_snr, 'axis_step': step}
        out.diag('PEAK_MOMENTS', 'info', 'peaks',
                 'ok=%d cut=%d weak=%d uneven=%d'
                 % (n_ok, n_cut, n_weak, n_uneven),
                 u'矩量法：%d 条峰给出面积与半高宽（不依赖峰形模型）；'
                 u'%d 条峰翼触窗或窗口内有邻峰，未给面积；%d 条信噪比不足，只给面积；'
                 u'%d 条峰所在轴不等间距（离散点集合），未计算。'
                 u'半高宽精度按半步长 %.3f nm 计（当前步长的上限）'
                 % (n_ok, n_cut, n_weak, n_uneven, (step or 0) / 2.0))
        if n_uneven:
            out.diag('MOMENTS_UNEVEN_AXIS', 'maintenance', 'peaks',
                     'n=%d' % n_uneven,
                     u'%d 条峰所在谱的波长轴不等间距（标定用的离散点集合）：'
                     u'面积与半高宽在这类数据上没有意义，已跳过。'
                     u'要它们就必须按连续扫描重采' % n_uneven)
        strong = [p for p in peaks if p.get('mom_asym') is not None]
        off = [p for p in strong if abs(p['mom_asym'] - 1.0) > 0.5]
        if off:
            out.diag('PEAK_ASYMMETRIC', 'maintenance', 'peaks',
                     'n=%d: %s' % (len(off),
                                   ','.join('%.2f' % p['lam'] for p in off[:8])),
                     u'%d 条峰的左右半宽比偏离 1 超过 50%%：单线假设可能不成立'
                     u'（双线/肩峰，或扫描方向的拖尾）。这些峰的 FWHM 不是'
                     u'单一物理宽度' % len(off))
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
    return {op.id: op for op in (FindPeaks(), PeakMoments(), IdentifyLines(),
                                 BandHeads())}
