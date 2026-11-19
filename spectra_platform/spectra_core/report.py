# -*- coding: utf-8 -*-
"""报告与表格导出：与图同源（都从 DataObject 取数），列出限制与不可用项。"""
import csv
import json

from .uncertainty import SEM_EMPIRICAL, SEM_POISSON, normalise


def comparison_table(obj, base_measure, only_detected=False):
    rows = obj.extensions.get('ratios') or []
    out = []
    for r in rows:
        if only_detected and r['status'] == 'not_applicable':
            continue
        out.append({
            '参考λ/nm': r['ref_nm'],
            '主指认': r['species'],
            '对比列': r['measure'],
            'Δλ/nm': r['delta_lambda_nm'],
            '基准净': round(r['net_base'], 3),
            '对比净': round(r['net_other'], 3),
            '净比': None if r['ratio'] is None else round(r['ratio'], 4),
            '净比σ': (None if r.get('ratio_sigma') is None
                      else round(r['ratio_sigma'], 4)),
            '归一化': None if r['normalized'] is None else round(r['normalized'], 4),
            '归一化σ': (None if r.get('normalized_sigma') is None
                        else round(r['normalized_sigma'], 4)),
            '相对σ/%': (None if not r.get('normalized_sigma')
                        or not r.get('normalized')
                        else round(100.0 * r['normalized_sigma']
                                   / abs(r['normalized']), 1)),
            '状态': r['status'],
            '原因': r['reason'],
            '混叠': '是' if r['aliased'] else '',
        })
    return out


def write_csv(rows, path):
    if not rows:
        raise ValueError('没有可导出的行')
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return path


def curves_csv(obj, path):
    """逐点导出：轴 + 每条曲线的值和 σ（σ 缺失时该列留空，不填 0）。

    纯数据表，不写注释行——元数据（保真度、σ 来源、配方）在同名报告里，
    避免读表的人被首行注释绊住。
    """
    if not obj.axes or not obj.measures:
        raise ValueError('对象没有可导出的数据')
    ax = obj.axes[0]
    names = [m.name for m in obj.measures]
    has_sigma = any(m.sigma for m in obj.measures)
    head = [u'%s/%s' % (ax.quantity or 'axis', ax.unit or '')] + names
    if has_sigma:
        head += [u'%s_sigma' % n for n in names]
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(head)
        for i, x in enumerate(ax.values):
            row = [x] + [m.values[i] for m in obj.measures]
            if has_sigma:
                row += [(m.sigma[i] if m.sigma else '') for m in obj.measures]
            w.writerow(row)
    return path


def peaks_table(obj):
    """把 extensions['peaks'] 转成可直接导出的行（带峰位不确定度=半步长）。"""
    rows = []
    for p in obj.extensions.get('peaks') or []:
        rows.append({
            u'曲线': p['measure'],
            u'峰位/nm': p['lam'],
            u'峰位不确定度/nm': p['pos_u'],
            u'净强度': round(p['net'], 4),
            u'σ': None if p.get('sigma') is None else round(p['sigma'], 4),
            u'σ来源': p.get('sigma_origin', ''),
            u'信噪比': None if p.get('snr') is None else round(p['snr'], 2),
            u'平顶': u'是' if p.get('flat_top') else '',
            u'90%以上点数': p.get('n_top', ''),
            u'顶面起伏': p.get('flat_spread', ''),
        })
    return rows


def identification_table(obj):
    rows = []
    for r in obj.extensions.get('identification') or []:
        rows.append({
            u'曲线': r['measure'],
            u'组': r['group'],
            u'参考λ/nm': r['ref_nm'],
            u'指认': r['species'],
            u'实测λ/nm': r['measured_nm'],
            u'残差/nm': r['residual_nm'],
            u'净强度': round(r['net'], 4),
            u'信噪比': None if r.get('snr') is None else round(r['snr'], 2),
            u'检出': u'是' if r['detected'] else u'否',
            u'混叠': u'是' if r['aliased'] else u'',
            u'组内重定中心': r.get('center_from') or '',
        })
    return rows


def calibration_summary(obj):
    """波长标定的结论摘要。**残差必须写出来**——只报"已标定"等于没报。"""
    cal = obj.extensions.get('wavelength_calibration') or {}
    if not cal:
        return []
    deg = int(cal.get('degree') or 0)
    out = []
    if deg == 0:
        out.append(u'模型：平移 %+0.4f nm（degree=0，不含色散）'
                   % float(cal.get('offset_nm') or 0.0))
    else:
        out.append(u'模型：%d 阶多项式（系数见下），残差 RMS %s nm'
                   % (deg, cal.get('rms_nm')))
    out.append(u'参与线：%d 条（匹配 %d 条，剔除 %d 条）'
               % (cal.get('n_used') or 0, cal.get('n_matched') or 0,
                  cal.get('n_clipped') or 0))
    out.append(u'残差：MAD %s nm，最大 |残差| %s nm（门槛 %s nm）'
               % (cal.get('mad_nm'), cal.get('max_abs_residual_nm'),
                  cal.get('scatter_threshold_nm')))
    cov = cal.get('coverage_nm') or [None, None]
    ext = cal.get('extrapolation_nm') or {}
    out.append(u'参考线覆盖：%s~%s nm；谱轴在两端外推 %s / %s nm'
               % (cov[0], cov[1], ext.get('low'), ext.get('high')))
    if cal.get('overfit_gain') is not None:
        out.append(u'**阶次存疑**：升一阶只改善 %.1f%%，该阶没有真实依据'
                   % (100.0 * float(cal['overfit_gain'])))
    reuse = cal.get('reusable') or {}
    if reuse.get('params'):
        out.append(u'复用参数（写进 `%s`）：`%s`'
                   % (reuse.get('op'), json.dumps(reuse['params'],
                                                  ensure_ascii=False,
                                                  sort_keys=True)))
    return out


def calibration_table(obj):
    """逐线标定表：raw 残差与**模型解释后**的残差必须分列，否则看不出谁被剔。"""
    cal = obj.extensions.get('wavelength_calibration') or {}
    rows = []
    for r in cal.get('lines') or []:
        rows.append({
            u'参考λ/nm': r['ref_nm'],
            u'指认': r.get('species') or '',
            u'状态': r.get('status'),
            u'实测λ/nm': r.get('measured_nm'),
            u'残差/nm': r.get('residual_nm'),
            u'拟合残差/nm': r.get('fit_residual_nm'),
            u'参与拟合': u'是' if r.get('used') else u'否',
            u'信噪比': r.get('snr'),
        })
    return rows


def despike_table(obj):
    """单点尖峰记录：逐点列出原值、替换值与被判定的强度。"""
    d = obj.extensions.get('despike') or {}
    rows = []
    flag = (d.get('action') == 'flag')
    for p in d.get('points') or []:
        rows.append({
            u'曲线': p.get('measure'),
            u'点序号': p.get('index'),
            u'波长/nm': p.get('x'),
            u'原值': p.get('y'),
            u'替换为': (u'（未改）' if flag else p.get('y_new')),
            u'超出门槛/σ': p.get('excess_sigma'),
        })
    return rows


def extension_tables(obj):
    """算子产出的汇总表：`extensions['tables']` → [{name, title, rows}]。

    为什么需要这个出口：插件算子算得再对，报告里看不见就等于没算——人只能
    写 Python 去读对象。约定表是**汇总**（每行一个结论），逐点数据走 curves.csv；
    因此这里不做长度限制，但也不接收逐点数组。

    表由算子自己组织（列名即表头），核心不认识任何具体列——这正是插件该有的样子。
    """
    out = []
    for t in obj.extensions.get('tables') or []:
        rows = (t or {}).get('rows') or []
        if not rows:
            continue
        name = str(t.get('name') or 'table')
        out.append({'name': name,
                    'title': t.get('title') or name,
                    'rows': rows})
    return out


def to_markdown(rows, title=''):
    if not rows:
        return ''
    cols = list(rows[0].keys())
    lines = []
    if title:
        lines += ['## ' + title, '']
    lines.append('| ' + ' | '.join(cols) + ' |')
    lines.append('|' + '|'.join(['---:'] * len(cols)) + '|')
    for r in rows:
        lines.append('| ' + ' | '.join(
            '' if r[c] is None else str(r[c]) for c in cols) + ' |')
    return '\n'.join(lines)


def limitations(obj):
    """限制与不可用项：从质量标签与诊断派生，不手写死。"""
    out = []
    ds = obj.extensions.get('dark_subtraction')
    if ds:
        # 暗谱是"本底从哪来"的唯一答案，必须落在报告里：半年后翻回这张谱，
        # 至少能知道它扣的是哪个文件、按什么比例扣的。
        out.append(u'已扣实测暗谱 `%s`（scale=%g，%s，sha256 %s…）'
                   % (ds.get('source'), ds.get('scale', 1.0),
                      u'按点对齐' if ds.get('grid') == 'exact' else u'插值对齐',
                      (ds.get('source_sha256') or '')[:12]))
    for iv in obj.quality.missing_intervals:
        if iv and iv[0] is not None:
            out.append(u'缺测段 %s–%s nm：该段不参与任何比较' % (iv[0], iv[1]))
    for code in obj.quality.warnings:
        out.append(u'告警 %s' % code)
    for d in obj.diagnostics:
        if d['level'] in ('blocking', 'maintenance'):
            out.append(u'%s：%s' % (d['code'], d['message']))
    sem = normalise(obj.quality.sigma_origin)
    if sem == SEM_POISSON:
        out.append(u'σ 由计数按泊松重建（σ=√N/T）：代表光子统计极限，'
                   u'可与理论光子数比较；跨批次比较前须确认积分时间一致')
    elif sem == SEM_EMPIRICAL:
        out.append(u'σ 为数据自身的实测噪声（该列不是整数计数，泊松模型不成立）：'
                   u'可用于显著性判断与相对定量，**不可当作光子统计极限**'
                   u'（不能据此推算光子数或检测限）')
    return out
