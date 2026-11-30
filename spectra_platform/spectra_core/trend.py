# -*- coding: utf-8 -*-
"""趋势曲线：同一条谱线沿一个实验条件的变化。

为什么单独一层而不是"再写个配方"：配方处理的是**一份**数据，趋势处理的是
**一组**数据之间的关系。前者输出峰表，后者输出"峰高随功率怎么变"——这是实验
日常真正要回答的问题，却要人工从 N 份 CSV 里抄数。

数据不重跑：峰表在 `index peaks` 时已入库，这里只做查询 + 统计 + 出图。
因此同一批峰在 CLI、报告、图里必然是同一批数。

三条口径（都写进了报告）：

1. **x 只从登记值来**，不从文件名猜。条件没登记就如实排除并点名，
   猜出来的 x 一旦错，整条曲线的横轴都是错的，而图看起来完全正常。
2. **重复条件合成一点**，σ 取"测量噪声的均值标准误"与"重复点散布的标准误"
   中较大者。后者更大意味着重复之间差得超过各自误差棒——有未登记的变量，
   必须让人看见。
3. **σ 缺失单独标出**，不画成 σ=0。峰高 σ 取该点噪声，峰位 σ 取半步长
   （采样量化不确定度，不是拟合给出的中心误差）。
"""
import math
import os
import re
import time

from . import plot_styles as styles_mod
# 拟合状态的"可用/不可用"与中文短语都从算子层取，不在这一层另立一份：
# 加一个状态只改 fitting.py，否则两处清单迟早分叉，而分叉的表现是
# "某个状态在报告里叫不可用、在趋势里被当成数据点"。
from .operators.fitting import STATUS_ZH, USABLE_STATUS

DEFAULT_TOL_NM = 0.5
MAX_SERIES = 8

METRICS = {
    'height': {'field': 'height', 'sigma': 'sigma',
               'label': u'峰高', 'unit_from': 'measure'},
    'center': {'field': 'position', 'sigma': 'pos_u',
               'label': u'峰位', 'unit_from': 'axis'},
    # 质心峰位：面积加权一阶矩，精度约 0.2 步长，比 position 的半步长量化
    # 好一个量级。只有 peaks.moments 跑过才有值。**不做自动回退到 position**
    # ——同一份数据换版本给不同数，等于让可复算性失效；要哪个由 --y 明说。
    'center_mom': {'field': 'mom_center', 'sigma': 'mom_center_u',
                   'label': u'峰位（质心）', 'unit_from': 'axis'},
    # 拟合/矩量指标：宽度看轴单位，面积是"强度 × 轴"的复合单位（cps·nm）。
    # 峰表里 fwhm/area 的来源由 fit_model 标明（gaussian/lorentzian/voigt/
    # moments）；整列 NULL 时一律排除并说明，不当 0、不静默丢。
    'fwhm': {'field': 'fwhm', 'sigma': 'fwhm_u',
             'label': u'FWHM', 'unit_from': 'axis'},
    'area': {'field': 'area', 'sigma': 'area_u',
             'label': u'峰面积', 'unit_from': 'measure_axis'},
}


def _metric_unit(mdef, best):
    """y 轴单位。峰高看强度、峰位与宽度看轴、面积是两者相乘。

    复合单位不能省略：面积写成 cps 会被当成峰高，写成 nm 会被当成宽度，
    两种误读都"看着有单位"。缺一边时如实返回另一边并留空连接符，
    由调用方在报告里点出来。
    """
    src = mdef.get('unit_from') or 'measure'
    if src == 'axis':
        return best.get('axis_unit') or ''
    if src == 'measure_axis':
        u, a = best.get('unit') or '', best.get('axis_unit') or ''
        if u and a:
            return u + u'\u00b7' + a
        return u or a
    return best.get('unit') or ''


class TrendError(ValueError):
    """数据不足以画出一条可解释的趋势曲线。消息必须给出下一步该做什么。"""

    def __init__(self, msg, code='TREND_INVALID'):
        ValueError.__init__(self, msg)
        self.code = code


# ---------------------------------------------------------------- x 解析
_NUM_HEAD = re.compile(r'^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*)$')
# 单位必须以字母/百分号/角度符号开头，后面允许指数（cm-2、m/s2、W·cm^-2）。
# 以符号或数字开头的一律当"第二个数"——"100-200" 是区间，"100±5" 是误差，
# 都不能冒充一个设定值。
_UNIT_BODY = re.compile(r'^[A-Za-z%\u2030\u00b0\u00b5\u03bc\u03a9\u00c5\u00e5]'
                        r'[A-Za-z0-9%\u2030\u00b0\u00b5\u03bc\u03a9\u00c5\u00e5'
                        r'/\u00b7^\*\.\-\s]*$')


def parse_number(text):
    """把条件字符串解析成 (数值, 单位)。

    只在**无歧义**时返回。带区间（`100-200`）、带误差（`100±5`）、带逗号
    （`1,5` 在小数逗号环境下是 1.5、在千分位环境下是 1500）的一律拒绝并说明
    原因——猜错的那一次不会有人发现。
    """
    s = (text or '').strip()
    if not s:
        raise ValueError(u'空值')
    if u'\u00b1' in s:
        raise ValueError(u'含 ±（中心值±误差），不是一个设定值')
    if u'~' in s or u'\uff5e' in s:
        raise ValueError(u'含 ~（区间），不是一个设定值')
    if ',' in s:
        raise ValueError(u'含逗号（“1,5”在小数逗号环境下是 1.5、在千分位环境下是 '
                         u'1500，无法判断）——请改成小数点后重填')
    m = _NUM_HEAD.match(s)
    if not m:
        raise ValueError(u'不是以数字开头')
    value = float(m.group(1))
    unit = m.group(2).strip()
    if unit and not _UNIT_BODY.match(unit):
        raise ValueError(u'单位部分 %r 无法解释（含第二个数字或中文？）' % unit)
    return value, unit


def _units_of(values):
    """一组单位 → 唯一单位或 None。混用时不猜，返回 None 由调用方点名。"""
    distinct = sorted({v for v in values if v})
    if len(distinct) == 1:
        return distinct[0]
    return None


# ---------------------------------------------------------------- 取数
def _pick_peak(peaks, target, tol):
    """窗口内取**最靠近目标**的峰。

    为什么是"最近"而不是"最强"：条件变化时峰本身会小幅漂移，追的是同一条线；
    按最强取会在两条线强度交叉时突然换线，而曲线看着仍然连续。
    次近峰一并返回，用于判"这个窗口里其实有两条线"。
    """
    cands = [p for p in peaks
             if p.get('position') is not None
             and abs(p['position'] - target) <= tol]
    if not cands:
        return None, None, None
    cands.sort(key=lambda p: abs(p['position'] - target))
    best = cands[0]
    # 同一位置的重复行（同一条线被两条 measure 各记一次）不算"另一个峰"
    distinct = [p for p in cands if abs(p['position'] - best['position']) > 1e-9]
    runner = distinct[0] if distinct else None
    return best, runner, abs(best['position'] - target)


def collect(rows, meta, x_from='cond', x_key=None, peak=None, tol=DEFAULT_TOL_NM,
            metric='height', measure=None, series_key=None):
    """把峰表行整理成"每个对象一个点"。不做统计聚合、不画图。

    返回 {'points': [...], 'excluded': [...], 'notes': [...], 'meta': {...}}。
    排除项必须带原因；"少了几个点"如果不说，曲线会被当成全量数据。
    """
    if metric not in METRICS:
        raise TrendError(u'未知的 y 指标 %r（可用：%s）'
                         % (metric, ', '.join(sorted(METRICS))))
    mdef = METRICS[metric]
    if peak is None:
        raise TrendError(u'必须给目标峰位（--peak）：不允许默认取最强峰——'
                         u'不同条件下最强峰的归属会变，而曲线看起来仍然连续')
    if x_from == 'cond' and not x_key:
        raise TrendError(u'--x-from cond 时必须给 --x-key（条件键名）')

    by_obj = {}
    for r in rows:
        by_obj.setdefault(r['object_id'], []).append(r)

    points, excluded, notes = [], [], []
    sigma_missing = 0
    n_no_metric = 0
    n_fit_bad = 0

    def drop(name, path, reason, detail):
        excluded.append({'name': name, 'path': path,
                         'reason': reason, 'detail': detail})

    for oid, rs in sorted(by_obj.items()):
        base = rs[0]
        fname = os.path.basename(base['path'] or oid[:12])

        # 一个文件里可能并排多条谱（CSV 的多条 measure，或 xlsx 宽表拆出的多个
        # 对象各一条）。每条谱是一个**候选点**：把它们混在一次判峰里挑，等于
        # 在几条不同条件的曲线上找同一个峰。
        measures = sorted({r['measure'] for r in rs})
        if x_from == 'measure':
            units = measures
        elif measure:
            if measure not in measures:
                drop(fname, base['path'], 'measure_missing',
                     u'没有 %r 这条曲线的峰（本文件有：%s）'
                     % (measure, ', '.join(measures) or u'无'))
                continue
            units = [measure]
        elif len(measures) > 1:
            drop(fname, base['path'], 'ambiguous_measure',
                 u'有 %d 条曲线的峰（%s）：用 --measure 指定一条；'
                 u'若每条曲线本身就是不同的 x，改用 --x-from measure'
                 % (len(measures), ', '.join(measures)))
            continue
        else:
            units = measures[:1]

        for one in units:
            rs_one = [r for r in rs if r['measure'] == one]
            name = fname if len(units) == 1 else u'%s:%s' % (fname, one)

            # ---- x
            if x_from == 'cond':
                raw = base['conds'].get(x_key)
                src = base['cond_sources'].get(x_key, '')
                if raw is None:
                    drop(name, base['path'], 'no_x',
                         u'没有登记条件 %r（已登记：%s）'
                         % (x_key, ', '.join(sorted(base['conds'])) or u'无'))
                    continue
            else:
                raw = one
                src = 'measure'
                if not raw:
                    drop(name, base['path'], 'no_x',
                         u'这条谱没有列名（宽表的列名才是 x）')
                    continue
            try:
                x, x_unit = parse_number(raw)
            except ValueError as e:
                drop(name, base['path'], 'bad_x',
                     (u'条件 %r = %r 无法当数值用：%s' % (x_key, raw, e))
                     if x_from == 'cond' else
                     (u'列名 %r 无法当数值用：%s' % (raw, e)))
                continue

            # ---- 分组键
            sea = ''
            if series_key:
                sea = base['conds'].get(series_key)
                if sea is None:
                    drop(name, base['path'], 'no_series',
                         u'没有登记分组条件 %r' % series_key)
                    continue

            # ---- 峰
            best, runner, _dist = _pick_peak(rs_one, peak, tol)
            if best is None:
                nearest = min((r['position'] for r in rs_one),
                              key=lambda v: abs(v - peak))
                drop(name, base['path'], 'no_peak',
                     u'±%.2f nm 内没有峰（最近的峰在 %.3f nm）' % (tol, nearest))
                continue

            y = best.get(mdef['field'])
            if y is None:
                # 拟合指标在"这个峰没拟合成功"时是 NULL。既不能当 0（会画出
                # 一条往下扎的假曲线），也不能静默丢（少掉的往往正是条件最极端、
                # 最想知道的那几个点）。逐点带原因排除，报告里能看到去向。
                n_no_metric += 1
                drop(name, base['path'], 'no_metric',
                     u'该峰没有%s（%s）'
                     % (mdef['label'],
                        u'拟合状态 %s' % best['fit_status']
                        if best.get('fit_status') else u'峰表未做拟合'))
                continue
            # 拟合状态不是"可用"的峰，即使索引里存了宽度/面积也不当数据点。
            # poor_fit（χ² 超标）的数**是给定这个峰形**算出来的，换 Voigt
            # 就变一个数；multipeak 的数更是两条线混在一起的结果。
            # 索引保留这些值（报告要列），筛在这一层做。
            if metric in ('fwhm', 'area') and \
                    best.get('fit_status') not in USABLE_STATUS:
                n_fit_bad += 1
                drop(name, base['path'], 'fit_not_ok',
                     u'拟合状态「%s」，宽度/面积取决于模型假设，不当作数据点'
                     % STATUS_ZH.get(best.get('fit_status'),
                                     best.get('fit_status') or u'未拟合'))
                continue
            sigma = best.get(mdef['sigma'])
            if sigma is None:
                sigma_src = 'none'
            elif metric in ('fwhm', 'area'):
                # 拟合指标的不确定度是拟合的统计误差，不是"直接测量"：
                # 它只含噪声贡献，不含模型偏差（模型偏差由 fit_status 拦在外面）。
                sigma_src = 'fit'
            else:
                sigma_src = 'measured'
            if sigma is None and metric == 'height' and best.get('snr'):
                # 旧库只有 snr 没有 sigma：σ = 峰高/信噪比 是同一个量的另一写法。
                # 但这是**反解**出来的，不是当时记下的，必须留痕。
                sigma = best['height'] / best['snr']
                sigma_src = 'snr'
            if sigma is None:
                sigma_missing += 1

            flags = []
            if sigma is None:
                flags.append('no_sigma')
            if sigma_src == 'snr':
                flags.append('sigma_from_snr')
            # 歧义判据永远按**峰高**比：峰位模式下候选的 y 是波长，
            # 拿 510 >= 0.5*500 去比会天天误报"窗口里有两条线"。
            if runner is not None and runner.get('height') is not None \
                    and best.get('height') and runner['height'] >= 0.5 * best['height']:
                flags.append('ambiguous')
            if tol > 0 and abs(best['position'] - peak) > 0.85 * tol:
                # 峰贴在窗口边上：窗口稍有漂移就会换到邻线
                flags.append('edge')

            points.append({
                'object_id': oid, 'path': base['path'], 'name': name,
                'x': x, 'x_raw': raw, 'x_unit': x_unit, 'x_source': src,
                'y': y, 'y_sigma': sigma,
                # 峰高看强度单位、峰位与宽度看轴单位、面积是两者相乘：
                # 拿 cps 当纳米是这类表最容易的错，复合单位不能省。
                'unit': _metric_unit(mdef, best),
                'peak_nm': best['position'],
                'shift_nm': best['position'] - peak,
                'runner_nm': None if runner is None else runner['position'],
                'runner_y': None if runner is None else runner['height'],
                'measure': best['measure'], 'series': sea,
                'flags': flags,
            })

    if not points:
        # "一个点都没成"有三种原因，补救办法完全不同，必须分开报，
        # 否则用户会去改错东西（最常见的是去调峰位窗口）。
        if n_fit_bad:
            raise TrendError(
                u'%d 个峰拟合状态不可用（模型与数据不符 / 多峰混叠），'
                u'宽度与面积只在**假设的峰形**下成立，不当作数据点。'
                u'先看峰形拟合报告里的 χ² 与残差形状再决定：换模型不一定更好'
                u'（实测换 Voigt 的边界解更多），也可能是步长相对 FWHM 太粗或 '
                u'σ 估计偏小。或先用 --y height 看同一条线'
                % n_fit_bad, 'TREND_FIT_UNUSABLE')
        if n_no_metric:
            if meta.get('fit'):
                raise TrendError(
                    u'%d 个峰都拟合失败（模型 %s），没有一个给出%s。逐峰原因在峰表 '
                    u'fit_status 列（undersampled / edge / flat_top / low_snr / '
                    u'no_width）；放宽对应阈值后重跑 `index peaks`，'
                    u'或先用 --y height 看同一条线'
                    % (n_no_metric, meta.get('fit'), mdef['label']),
                    'TREND_NO_FIT')
            raise TrendError(
                u'%d 个峰都没有%s：峰表是用 %r 建的，配方里没有 peaks.fit。'
                u'用 `index peaks --db <库> --recipe fit_peaks` 重建'
                % (n_no_metric, mdef['label'], meta.get('recipe') or u'某配方'),
                'TREND_NO_FIT')
        detail = u'；'.join(u'%s：%s' % (e['name'], e['detail']) for e in excluded[:5])
        raise TrendError(u'没有一个对象能同时给出 x 与峰（%d 个被排除：%s）'
                         % (len(excluded), detail or u'原因见报告'),
                         'TREND_NO_POINTS')

    if sigma_missing == len(points):
        what = {'height': u'峰高的噪声 σ',
                'center': u'峰位的半步长（pos_u）',
                'fwhm': u'拟合宽度的不确定度（fwhm_u）',
                'area': u'拟合面积的不确定度（area_u）'}.get(
                    metric, u'不确定度')
        raise TrendError(
            u'峰表里没有任何%s：这张表是旧版 index peaks 建的（0.13.0 之前不存'
            u'不确定度）。重跑一次 `index peaks --db <库> --recipe %s` 即可补上'
            u'（会重算峰，耗时与建库同量级）'
            % (what, meta.get('recipe') or 'standard_single'),
            'TREND_NO_SIGMA')

    units = _units_of([p['x_unit'] for p in points])
    if units is None:
        notes.append(u'x 的单位不统一（%s）：轴上不标单位'
                     % ', '.join(sorted({p['x_unit'] for p in points if p['x_unit']})))
    return {'points': points, 'excluded': excluded, 'notes': notes,
            'x_unit': units or '', 'sigma_missing': sigma_missing,
            'meta': meta, 'metric': metric, 'peak': peak, 'tol': tol}


# ---------------------------------------------------------------- 统计
def aggregate(points, x_tol=0.0):
    """同一 x 的重复点合成一点，按 x 升序。

    σ 取 max(测量噪声的标准误, 重复点散布的标准误)。取较大者是保守做法：
    重复之间若差得比各自误差棒还大，说明有未登记的变量在动，此时报小 σ
    等于谎称精度。两项都留在表里，谁占主导一眼能看出。
    """
    groups = []
    for p in sorted(points, key=lambda p: p['x']):
        if groups and abs(p['x'] - groups[-1]['x']) <= \
                x_tol + 1e-9 * max(1.0, abs(p['x'])):
            groups[-1]['items'].append(p)
        else:
            groups.append({'x': p['x'], 'items': [p]})

    out = []
    for g in groups:
        items = g['items']
        ys = [p['y'] for p in items]
        n = len(ys)
        mean = sum(ys) / float(n)
        sigs = [p['y_sigma'] for p in items]
        sem_meas = (math.sqrt(sum(s * s for s in sigs)) / n
                    if all(s is not None for s in sigs) else None)
        if n >= 2:
            var = sum((y - mean) ** 2 for y in ys) / float(n - 1)
            scatter = math.sqrt(var)
            sem_scatter = scatter / math.sqrt(n)
        else:
            scatter, sem_scatter = None, None
        cand = [v for v in (sem_meas, sem_scatter) if v is not None]
        sigma = max(cand) if cand else None

        flags = sorted({f for p in items for f in p['flags']})
        if sem_meas is not None and sem_scatter is not None \
                and sem_meas > 0 and sem_scatter > 2.0 * sem_meas:
            flags = sorted(set(flags) | {'scatter'})
        peaks_nm = [p['peak_nm'] for p in items]
        out.append({
            'x': g['x'], 'x_unit': items[0]['x_unit'], 'series': items[0]['series'],
            'y': mean, 'y_sigma': sigma, 'n': n,
            'y_min': min(ys), 'y_max': max(ys),
            'sem_meas': sem_meas, 'sem_scatter': sem_scatter,
            'scatter': scatter,
            'peak_nm': sum(peaks_nm) / float(n),
            'peak_nm_min': min(peaks_nm), 'peak_nm_max': max(peaks_nm),
            'measure': items[0]['measure'], 'unit': items[0]['unit'],
            'flags': flags,
            'names': [p['name'] for p in items],
            'paths': [p['path'] for p in items],
        })
    return out


def split_series(points, series_key=None):
    """按分组条件拆成多条曲线。分组值必须少而稳，否则一张图什么都看不出来。"""
    if not series_key:
        return [{'key': '', 'label': '', 'points': points}]
    buckets = {}
    for p in points:
        buckets.setdefault(p['series'], []).append(p)
    if len(buckets) > MAX_SERIES:
        raise TrendError(
            u'分组条件 %r 有 %d 个取值，一张图画不下（上限 %d）。'
            u'先用 find --cond 收窄，或改用一个取值更少的分组键'
            % (series_key, len(buckets), MAX_SERIES), 'TREND_TOO_MANY_SERIES')
    return [{'key': k, 'label': k or u'(未登记)', 'points': buckets[k]}
            for k in sorted(buckets)]


# ---------------------------------------------------------------- 出图
def render(series, out_path, xlabel, ylabel, title=None, style=None,
           note=None, xerr=None):
    """画误差棒折线（每条曲线一组点）；返回 (png, pdf)。

    没有 σ 的点画**空心标记**：它不是"σ 很小"，是"σ 不知道"。
    这两种情况在实心标记上完全看不出区别，而结论的可信度差一个量级。
    """
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    st = (styles_mod.resolve(style) if isinstance(style, str) or style is None
          else style)
    rc = styles_mod.rc(st)
    fsize = styles_mod.derived(st)
    ms = max(3.2, float(st['font_size']) * 0.5)

    with plt.rc_context(rc):
        fig, ax = plt.subplots(figsize=tuple(st['figsize']))
        for si, s in enumerate(series):
            pts = s['points']
            xs = [p['x'] for p in pts]
            ys = [p['y'] for p in pts]
            err = [p['y_sigma'] for p in pts]
            have = [e is not None for e in err]
            color = 'C%d' % (si % 10)
            if any(have):
                ex = [x for x, h in zip(xs, have) if h]
                ey = [y for y, h in zip(ys, have) if h]
                ee = [e for e, h in zip(err, have) if h]
                ax.errorbar(ex, ey, yerr=ee, fmt='o', ms=ms, capsize=ms * 0.8,
                            elinewidth=float(st['line_width']) * 0.9,
                            markeredgewidth=float(st['line_width']) * 0.9,
                            color=color, linestyle='none', zorder=3)
            rest = [(x, y) for x, y, h in zip(xs, ys, have) if not h]
            if rest:
                # 空心 = 不确定度未知。它不是"σ 很小"，两者不能画成一样的实心点。
                ax.plot([p[0] for p in rest], [p[1] for p in rest], 'o',
                        ms=ms, mfc='white', mew=float(st['line_width']) * 0.9,
                        color=color, linestyle='none', zorder=3)
            if len(xs) >= 2:
                ax.plot(xs, ys, '-', linewidth=float(st['line_width']) * 0.7,
                        color=color, zorder=2,
                        label=s['label'] if len(series) > 1 else None)
            if xerr:
                ax.errorbar(xs, ys, xerr=[xerr(p['x']) for p in pts],
                            fmt='none', ecolor='0.55',
                            elinewidth=float(st['line_width']) * 0.7, capsize=0)
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        if title:
            ax.set_title(title)
        if len(series) > 1:
            ax.legend(fontsize=fsize['legend'], frameon=False, loc='best')
        if note:
            # 先给底边留出位置再放这句话：不预留时 tight_layout 会把坐标区
            # 一直压到画布底缘，说明文字被裁掉半行——而它恰恰是"不画 x 误差棒"
            # 的唯一交代，看不见等于没说。
            fig.tight_layout(rect=(0, 0.045, 1, 1))
            fig.text(0.5, 0.012, note, ha='center', va='bottom',
                     fontsize=fsize['note'] * 0.95, color='0.4')
        else:
            fig.tight_layout()
        stem, ext = os.path.splitext(out_path)
        png = out_path if ext.lower() == '.png' else stem + '.png'
        pdf = stem + '.pdf'
        fig.savefig(png)
        fig.savefig(pdf)
        plt.close(fig)
    return png, pdf


# ---------------------------------------------------------------- 落盘
def _fmt(v, nd=4):
    if v is None:
        return None
    if isinstance(v, float):
        if v == 0:
            return 0.0
        if abs(v) >= 1e5 or abs(v) < 1e-4:
            return float('%.4g' % v)
        return round(v, nd)
    return v


def csv_rows(series, metric=''):
    """一行一个条件点。`sem_meas` / `sem_scatter` 分列——只给一个 σ 就说不清
    "误差棒是测量噪声还是重复散布"，而这决定了结论能推到多远。"""
    rows = []
    for s in series:
        for p in s['points']:
            rows.append({
                'series': s['key'], 'metric': metric,
                'x': _fmt(p['x'], 6), 'x_unit': p['x_unit'],
                'y': _fmt(p['y'], 6), 'y_sigma': _fmt(p['y_sigma'], 6),
                'n': p['n'],
                'y_min': _fmt(p['y_min'], 6), 'y_max': _fmt(p['y_max'], 6),
                'sem_meas': _fmt(p['sem_meas'], 6),
                'sem_scatter': _fmt(p['sem_scatter'], 6),
                'measure': p['measure'], 'y_unit': p['unit'],
                'peak_nm': _fmt(p['peak_nm'], 4),
                'peak_nm_min': _fmt(p['peak_nm_min'], 4),
                'peak_nm_max': _fmt(p['peak_nm_max'], 4),
                'flags': ';'.join(p['flags']),
                'files': ';'.join(p['names']),
                'paths': ';'.join(p['paths']),
            })
    return rows


def _md_table(rows, cols):
    """cols 每项是 (表头, 字段, 有效位数)。数值按**有效位数**而不是小数位输出：
    条件值 100 写成 100.0000 会让读者以为它精确到 1e-4，而峰位 500.05 写成
    500.1 又丢掉了真实的半步长信息——两者只能用有效位数统一。"""
    out = [u'| ' + u' | '.join(c[0] for c in cols) + u' |',
           u'|' + u'|'.join(['---'] * len(cols)) + u'|']
    for r in rows:
        cells = []
        for _title, key, sig in cols:
            v = r.get(key)
            if v is None or v == '':
                cells.append(u'—')
            elif isinstance(v, float):
                cells.append(('%.' + str(sig) + 'g') % v)
            else:
                cells.append(u'%s' % v)
        out.append(u'| ' + u' | '.join(cells) + u' |')
    return out


def _sigma_label(metric, p):
    """σ 的来历。拟合指标与直读指标必须分开写：fwhm_u 是拟合的统计误差，
    标成"测量"会被读成"直接量出来的宽度误差"，两者差着一整个模型假设。
    重复点散布更大时优先说散布——那是唯一能看见的未登记变量。"""
    if p['n'] > 1 and (p['sem_scatter'] or 0) > (p['sem_meas'] or 0):
        return u'重复散布'
    if metric in ('fwhm', 'area'):
        return u'拟合'
    return u'测量'


def write_report(path, ctx, series, x_key, xlabel, ylabel, extra=None):
    """报告：点表 + 被排除项 + 三件必须知道的事。

    只给一张图和一张表是不够的——使用者无法判断"少掉的那两个点"是没测
    还是没算出来，"误差棒为什么这么大"是噪声还是重复不一致。
    """
    meta = ctx['meta']
    lines = [u'# 趋势曲线：%s @ %.2f ± %.2f nm' % (METRICS[ctx['metric']]['label'],
                                                  ctx['peak'], ctx['tol']), u'']
    lines.append(u'- x：%s' % xlabel)
    lines.append(u'- y：%s' % ylabel)
    lines.append(u'- 峰表来源：配方 `%s`%s' % (
        meta.get('recipe') or u'（未记录）',
        (u'，建于 %s' % meta['built_at']) if meta.get('built_at') else u''))
    if meta.get('fit') == 'moments' and ctx['metric'] in ('fwhm', 'area',
                                                          'center_mom'):
        # 这个数不是拟合来的、也不是直读的：面积是窗口内净信号梯形积分，
        # 半高宽是跨半高线性插值。两者都不假设峰形，但精度由步长决定，
        # 读者必须知道这一点，否则会把 0.05 nm 的量化当统计误差。
        n_cut = sum(1 for e in ctx['excluded']
                    if e['reason'] in ('fit_not_ok', 'no_metric'))
        lines.append(u'- y 来源：矩量法（`peaks.moments`，不假设峰形）。'
                     u'面积=窗口内净信号梯形积分，半高宽=跨半高线性插值；'
                     u'半高宽精度按半步长计，不随信噪比变小%s'
                     % ((u'；另有 %d 个峰因峰翼触窗/窗口内多峰被排除（见下）'
                         % n_cut) if n_cut else u''))
    elif meta.get('fit') and ctx['metric'] in ('fwhm', 'area'):
        # y 是拟合值，不是直读值。这句话必须写在表前：读者要知道"这个数
        # 换了峰形会变"，也要知道有多少峰因为模型不符被挡在外面。
        n_bad = sum(1 for e in ctx['excluded'] if e['reason'] == 'fit_not_ok')
        lines.append(u'- y 来源：峰形拟合（模型 `%s`），只取拟合可用的峰%s'
                     % (meta['fit'],
                        (u'；另有 %d 个峰因模型不符/混叠被排除（见下）' % n_bad)
                        if n_bad else u''))
    if ctx['metric'] == 'center_mom':
        lines.append(u'- 峰位口径：**面积加权质心**，不是网格峰值位置。'
                     u'质心精度约 0.2 步长，比峰值位置的半步长量化更细；'
                     u'两者不可混用（要网格峰值改用 `--y center`）')
    lines.append(u'- 库内对象 %s 个，其中有峰表 %s 个；本图用到 %d 条谱、%d 个条件点'
                 % (meta.get('objects'), meta.get('with_peaks'),
                    sum(p['n'] for s in series for p in s['points']),
                    sum(len(s['points']) for s in series)))
    if meta.get('axis'):
        lines.append(u'- 峰表建在 `%s` 轴上' % meta['axis'])
    lines.append(u'')

    for note in ctx['notes']:
        lines.append(u'> %s' % note)
    if ctx['notes']:
        lines.append(u'')

    cols = [(u'x', 'x', 5), (u'y', 'y', 5), (u'±1σ', 'y_sigma', 3), (u'n', 'n', 0),
            (u'实测峰位/nm', 'peak_nm', 5), (u'σ来源', 'sigma_src', 0),
            (u'备注', 'flags', 0)]
    for s in series:
        if len(series) > 1:
            lines += [u'## %s' % (s['label'] or u'(未分组)'), u'']
        rows = []
        for p in s['points']:
            rows.append({
                'x': p['x'], 'y': p['y'], 'y_sigma': p['y_sigma'], 'n': p['n'],
                'peak_nm': p['peak_nm'], 'flags': ';'.join(p['flags']),
                'sigma_src': _sigma_label(ctx['metric'], p),
            })
        lines += _md_table(rows, cols)
        lines.append(u'')

    if ctx['excluded']:
        lines += [u'## 被排除的对象（%d）' % len(ctx['excluded']), u'']
        lines.append(u'| 文件 | 代码 | 原因 |')
        lines.append(u'|---|---|---|')
        for e in ctx['excluded']:
            lines.append(u'| %s | `%s` | %s |'
                         % (e['name'], e['reason'], e['detail']))
        lines.append(u'')

    lines += [u'## 必须知道的三件事', u'']
    lines.append(u'1. **x 的不确定度未登记**。条件表里只存设定值，没有公差；'
                 u'图上因此不画 x 误差棒（除非显式给了 `--x-err`）。'
                 u'要写进论文，必须先知道设定值的实际波动。')
    shifts = [p['peak_nm'] - ctx['peak'] for s in series for p in s['points']]
    if shifts:
        lines.append(u'2. **峰位在窗口内移动了 %.3f ~ %.3f nm**（相对目标 %.2f nm）。'
                     u'窗口是 ±%.2f nm；移动接近窗口边缘的点已标 `edge`，'
                     u'说明"同一条线"这个前提在该点可能不成立。'
                     % (min(shifts), max(shifts), ctx['peak'], ctx['tol']))
    else:
        lines.append(u'2. **峰位移动**：无数据。')
    scat = [p for s in series for p in s['points'] if 'scatter' in p['flags']]
    has_rep = any(p['n'] > 1 for s in series for p in s['points'])
    if scat:
        xs = u'、'.join('%g' % p['x'] for p in scat[:8])
        lines.append(u'3. **%d 个条件点的重复散布超过测量噪声 2 倍**（x = %s）。'
                     u'误差棒已取较大者；但这意味着同一设定下还有未登记的变量在动，'
                     u'不是"仪器精度不够"。' % (len(scat), xs))
    elif has_rep:
        lines.append(u'3. **重复点的散布**：没有出现"散布显著超过测量噪声"的点，'
                     u'误差棒由测量噪声决定。')
    else:
        lines.append(u'3. **没有重复条件点**：每个条件只有一条谱，σ 全部来自单次'
                     u'测量的噪声，无法据此判断条件本身是否控住了。'
                     u'要评估重复性，同一设定至少测两次。')
    lines.append(u'')

    if extra:
        lines += extra
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(u'\n'.join(lines) + u'\n')
    return path


# ---------------------------------------------------------------- 入口
def run(db_path, out_dir=None, x_from='cond', x_key=None, peak=None,
        tol=DEFAULT_TOL_NM, metric='height', measure=None, series_key=None,
        x_tol=0.0, x_err=None, style=None, title=None, strict=False,
        xlabel=None, ylabel=None):
    """查询索引 → 统计 → 出图/出表/出报告。返回结果摘要（含全部产物路径）。"""
    from .index import Index
    from .report import write_csv

    if x_from not in ('cond', 'measure'):
        raise TrendError(u'--x-from 只支持 cond 或 measure')
    if metric not in METRICS:
        raise TrendError(u'未知的 y 指标 %r' % metric)
    if not os.path.isfile(db_path):
        # 路径敲错时不能"顺手建一个空库"再报"库里没有峰表"——那会把
        # "--db 参数写错"伪装成"索引没建"。
        raise TrendError(u'索引库不存在：%s（先用 index build 建库）' % db_path,
                         'TREND_DB_MISSING')

    idx = Index(db_path)
    try:
        rows, meta = idx.peak_rows()
    finally:
        idx.close()
    if not rows:
        raise TrendError(u'库里没有峰表。先跑 `index peaks --db %s`（它按配方'
                         u'找峰并入库）' % db_path, 'TREND_NO_PEAKS')

    ctx = collect(rows, meta, x_from=x_from, x_key=x_key, peak=peak, tol=tol,
                  metric=metric, measure=measure, series_key=series_key)
    agg = aggregate(ctx['points'], x_tol=x_tol)
    series = split_series(agg, series_key)

    x_unit = ctx['x_unit']
    if x_from == 'cond':
        xlabel = xlabel or (u'%s%s' % (x_key, (u' / %s' % x_unit) if x_unit else u''))
        x_what = u'条件 `%s`%s' % (x_key, (u'（单位 %s）' % x_unit) if x_unit else u'')
    else:
        xlabel = xlabel or (u'列名 / %s' % x_unit if x_unit else u'列名')
        x_what = u'宽表列名（单位 %s）' % (x_unit or u'无')

    mdef = METRICS[metric]
    y_unit = _units_of([p['unit'] for s in series for p in s['points']]) or ''
    ylabel = ylabel or (u'%s%s' % (mdef['label'],
                                   (u' / %s' % y_unit) if y_unit else u''))

    out_dir = os.path.abspath(out_dir or
                              ('trend_%s' % time.strftime('%Y%m%d_%H%M%S')))
    os.makedirs(out_dir, exist_ok=True)
    base = 'trend_%s_%0.1fnm' % (metric, peak)

    rows_csv = csv_rows(series, metric)
    csv_path = write_csv(rows_csv, os.path.join(out_dir, base + '.csv'))

    note = None
    if ctx['sigma_missing']:
        note = u'%d 个点无不确定度（空心标记，不画误差棒）' % ctx['sigma_missing']
    xerr_fn = None
    if x_err:
        if x_err.endswith('%'):
            frac = float(x_err[:-1]) / 100.0
            xerr_fn = lambda v: abs(v) * frac          # noqa: E731
        else:
            fixed = float(x_err)
            xerr_fn = lambda v: fixed                  # noqa: E731
    if xerr_fn is None:
        note = (note + u'；' if note else u'') + u'x 无公差登记（不画 x 误差棒）'

    ttl = title or (u'%s @ %.2f ± %.2f nm' % (mdef['label'], peak, tol))
    png, pdf = render(series, os.path.join(out_dir, base + '.png'),
                      xlabel=xlabel, ylabel=ylabel, title=ttl, style=style,
                      note=note, xerr=xerr_fn)

    xdesc = x_what
    if x_from == 'cond':
        srcs = sorted({p['x_source'] for p in ctx['points']})
        xdesc = u'%s，来源：%s' % (
            x_what, u'人工补录' if srcs == ['manual'] else u'登记值')
    report = write_report(os.path.join(out_dir, base + '_report.md'), ctx,
                          series, x_key, xdesc, ylabel)

    return {
        'db': os.path.abspath(db_path),
        'x': {'from': x_from, 'key': x_key, 'unit': x_unit, 'label': xlabel},
        'y': {'metric': metric, 'label': ylabel, 'unit': y_unit},
        'peak': peak, 'tol': tol,
        'series': [{'key': s['key'], 'n_points': len(s['points']),
                    'x_min': s['points'][0]['x'],
                    'x_max': s['points'][-1]['x']} for s in series],
        'points': sum(len(s['points']) for s in series),
        'objects': sum(p['n'] for s in series for p in s['points']),
        'excluded': ctx['excluded'],
        'notes': ctx['notes'],
        'sigma_missing': ctx['sigma_missing'],
        'meta': meta,
        'files': {'csv': csv_path, 'png': png, 'pdf': pdf, 'report': report},
        'strict_violation': bool(strict and ctx['excluded']),
    }
