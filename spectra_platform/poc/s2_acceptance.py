# -*- coding: utf-8 -*-
"""S2 验收：算子链在真实三靶数据上与已发表结果逐值对齐。

被验对象：`_tmp_peak/新旧Al靶光谱对比1_原始备份_20261112.xlsx`
          （350–500 nm / 0.1 nm；450–490 nm 缺测；三靶各一列原始计数）
比对基准：`峰指认对比_三块Al靶_数据处理方案_20261112.xlsx`（净强度主表）
          + 同目录 `峰指认结论表_三块Al靶_20261112.md`（增益与结论）

判据（分开报，不合并成一个"通过"）：
  A1 原始文件哈希前后一致（只读）
  A2 峰位：|Δ| ≤ 1 个采样点（0.1 nm）
  A3 净强度：|Δ| ≤ 0.6 counts
  A4 缺测段 450–490 nm 被识别并登记
  A5 混叠组被识别，且组内统一取同一点（不得各取各的峰翼）
  A6 增益与发表值的相对偏差，以及归一化后的物种比趋势
  A7 同一配方连跑两次逐值一致（幂等），批量重复输入命中缓存
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
WORKSPACE = os.path.dirname(PLATFORM)
sys.path.insert(0, PLATFORM)
sys.path.insert(0, HERE)

from spectra_core import Pipeline                                  # noqa: E402
from spectra_core.operators import (Recipe, BatchRunner,           # noqa: E402
                                    builtin_operators, operator_catalog)
from spectra_core import report as report_mod                      # noqa: E402
from spectra_core import plotting                                  # noqa: E402

RAW = os.path.join(WORKSPACE, '_tmp_peak', '新旧Al靶光谱对比1_原始备份_20261112.xlsx')
PLAN = os.path.join(WORKSPACE, '峰指认对比_三块Al靶_数据处理方案_20261112.xlsx')
DOC = os.path.join(WORKSPACE, '峰指认对比_三块Al靶_数据处理方案_20261112.md')
REF = os.path.join(PLATFORM, 'reference', 'lines_ar_al_n_20261112.json')
OUT = os.path.join(HERE, 's2_result.json')
FIG = os.path.join(HERE, 's2_target1_spectrum')

MEAS = {'target_1': (2, 3), 'target_2': (4, 5), 'target_3': (6, 7)}   # 峰位/净列


def sha(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()


def published_gains():
    txt = open(DOC, encoding='utf-8').read()
    m2 = re.search(r'g₂\s*=\s*([\d.]+)', txt)
    m3 = re.search(r'g₃\s*=\s*([\d.]+)', txt)
    return {'target_2': float(m2.group(1)) if m2 else None,
            'target_3': float(m3.group(1)) if m3 else None}


CONCL = os.path.join(WORKSPACE, '峰指认结论表_三块Al靶_20261112.md')
CONCL_COLS = {'target_1': 4, 'target_2': 5, 'target_3': 6}


def published_conclusion():
    """解析结论表（另一版净强度修订），用于区分"算法错"与"版本不同"。"""
    out = {}
    if not os.path.exists(CONCL):
        return out
    row_re = re.compile(r'^\|\s*\d+\s*\|(.+)\|\s*$')
    for line in open(CONCL, encoding='utf-8'):
        m = row_re.match(line.strip())
        if not m:
            continue
        cells = [c.strip() for c in m.group(1).split('|')]
        if len(cells) < 10:
            continue
        try:
            ref = float(cells[1])
        except ValueError:
            continue
        vals = {}
        for name, i in CONCL_COLS.items():
            try:
                vals[name] = float(cells[i])
            except (ValueError, IndexError):
                vals[name] = None
        out[round(ref, 4)] = vals
    return out


def main():
    # 这四份是 2026-11-12 那次一次性分析任务的输入与产物，**不在平台目录内**。
    # 工作区清理后它们会消失；那是"证据不在"，不是"平台坏了"。如实跳过，
    # 不判通过也不判失败——把缺文件写成 PASS 会让回归失去意义。
    missing = [p for p in (RAW, PLAN, DOC, CONCL) if not os.path.isfile(p)]
    if missing:
        print('[SKIP] S2 一次性验收的输入已不在工作区：')
        for _p in missing:
            print('   - %s' % _p)
        print('结论：跳过。要复现需先恢复上述文件。')
        return
    res = {'inputs': {'raw': os.path.relpath(RAW, WORKSPACE),
                      'plan': os.path.relpath(PLAN, WORKSPACE),
                      'doc': os.path.relpath(DOC, WORKSPACE)}}
    h0 = sha(RAW)
    res['inputs']['raw_sha256_before'] = h0

    pipe = Pipeline()
    obj, _store = pipe.import_file(RAW)
    res['import'] = {
        'id': obj.id, 'fidelity': obj.quality.fidelity,
        'measures': [m.name for m in obj.measures],
        'axes': [(a.name, a.quantity, a.unit, len(a.values)) for a in obj.axes],
        'capabilities': list(obj.capabilities),
        'diagnostics': [d['code'] for d in obj.diagnostics],
    }

    ref = json.load(open(REF, encoding='utf-8'))
    ops = builtin_operators()
    recipe = Recipe('three_target_compare', [
        ('clean.sigma_from_counts', {}),
        ('clean.baseline_median', {'half_width_nm': 1.5}),
        ('peaks.identify', {'reference': ref['lines'], 'offset_nm': 0.226,
                            'window_nm': 0.20, 'group_window_nm': 0.25}),
        ('normalize.gain', {'base_measure': 'target_1',
                            'lines_nm': ref['strong_ar_ii_nm'], 'min_snr': 10.0}),
        ('normalize.ratios', {'base_measure': 'target_1', 'min_snr': 10.0}),
    ], version='1')
    out = recipe.run(obj, ops)
    res['recipe'] = {'name': recipe.name, 'version': recipe.version,
                     'identity': out.provenance.recipe['identity'],
                     'steps': [s['op'] for s in recipe.steps]}

    # ---- A2/A3 与发表值逐值对齐
    from _calib_probe2 import read_rows, num
    pub = read_rows(PLAN, 1)
    pubmap = {}
    for r in pub[1:]:
        lam = num(r.get(0))
        if lam is None:
            continue
        pubmap[round(lam, 4)] = r
    ident = {(r['measure'], round(r['ref_nm'], 4)): r
             for r in out.extensions['identification']}
    groups = {(g['measure'], g['group']): g for g in out.extensions['line_groups']}
    alias_refs = set()
    for g in out.extensions['line_groups']:
        if g['alias_risk']:
            alias_refs.update(round(x, 4) for x in g['members'])

    per = {}
    concl = published_conclusion()
    for name, (cp, cn) in MEAS.items():
        pos_ok = pos_bad = net_ok = net_bad = 0
        worst = []
        alias_bad = other_rev = unresolved = 0
        strong_ok = strong_total = 0
        rel = []
        for lam, r in pubmap.items():
            row = ident.get((name, lam))
            exp_pos, exp_net = num(r.get(cp)), num(r.get(cn))
            if row is None or exp_pos is None or exp_net is None:
                continue
            dpos = row['measured_nm'] - exp_pos
            dnet = row['net'] - exp_net
            if exp_net >= 1000:                     # 强线：决定结论的那批
                strong_total += 1
                if abs(dnet) <= max(1.0, 0.01 * exp_net):
                    strong_ok += 1
            if exp_net:
                rel.append(abs(dnet) / abs(exp_net))
            if abs(dpos) <= 0.1001:
                pos_ok += 1
            else:
                pos_bad += 1
            if abs(dnet) <= 0.6:
                net_ok += 1
            else:
                net_bad += 1
                # 归因：混叠 / 与另一版净强度表一致 / 未解释
                # 跨版本比较用 1% 相对容差：两版表在最强线处本身相差约 60 counts
                alt = (concl.get(lam) or {}).get(name)
                if lam in alias_refs:
                    alias_bad += 1
                    cause = 'aliased'
                elif alt is not None and abs(row['net'] - alt) <= max(1.0, 0.01 * abs(alt)):
                    other_rev += 1
                    cause = 'matches_conclusion_revision'
                else:
                    unresolved += 1
                    cause = 'unresolved'
                worst.append({'ref_nm': lam, 'species': row['species'],
                              'net_calc': round(row['net'], 1),
                              'net_published': exp_net,
                              'delta': round(dnet, 1), 'cause': cause})
        worst.sort(key=lambda w: -abs(w['delta']))
        per[name] = {'pos_ok': pos_ok, 'pos_total': pos_ok + pos_bad,
                     'net_ok': net_ok, 'net_total': net_ok + net_bad,
                     'strong_ok': strong_ok, 'strong_total': strong_total,
                     'median_rel_dev': round(sorted(rel)[len(rel) // 2], 4) if rel else None,
                     'net_bad_aliased': alias_bad,
                     'net_bad_other_revision': other_rev,
                     'net_bad_unresolved': unresolved,
                     'worst': worst[:5]}
    res['alignment'] = per
    res['alignment'] = per

    # ---- A4 缺测段
    seg = out.extensions.get('baseline', {}).get('segments')
    res['missing_interval'] = {
        'segments': seg,
        'missing': out.quality.missing_intervals,
        'expected_450_490': bool(seg and len(seg) == 2),
    }

    # ---- A5 混叠组
    alias_groups = [g for g in out.extensions['line_groups'] if g['alias_risk']]
    res['alias'] = {
        'n_groups': len(alias_groups),
        'sample': alias_groups[:4],
        'shared_point_all': all(
            ident[(g['measure'], round(m, 4))]['shared_point']
            for g in alias_groups for m in g['members']
            if (g['measure'], round(m, 4)) in ident),
    }

    # ---- A6 增益与归一化
    gains = out.extensions['gains']
    pubg = published_gains()
    gr = {}
    for name, g in gains.items():
        exp = pubg.get(name)
        gr[name] = {'gain': round(g['gain'], 4), 'n_used': g['n_used'],
                    'spread_rel': round(g['spread_rel'], 4) if g['spread_rel'] else None,
                    'published': exp,
                    'rel_diff': round((g['gain'] - exp) / exp, 4) if exp else None}
    ratios = out.extensions['ratios']
    species_rep = {394.4006: 'Al I', 390.0675: 'Al II', 434.8064: 'Ar II'}
    rep = {}
    for lam, sp in species_rep.items():
        for r in ratios:
            if round(r['ref_nm'], 4) == lam:
                rep.setdefault(r['measure'], {})[sp] = {
                    'normalized': None if r['normalized'] is None else round(r['normalized'], 3),
                    'status': r['status']}
    res['normalization'] = {
        'gains': gr,
        'n_ratios': len(ratios),
        'ok': sum(1 for r in ratios if r['status'] == 'ok'),
        'not_applicable': sum(1 for r in ratios if r['status'] == 'not_applicable'),
        'species_representative': rep,
    }

    # ---- A7 幂等 + 批量
    out2 = recipe.run(obj, ops)
    same = ([round(x['net'], 6) for x in out.extensions['identification']] ==
            [round(x['net'], 6) for x in out2.extensions['identification']])
    batch = BatchRunner(ops, {'reference': ref['version']}).run(recipe, [obj, obj])
    res['idempotence'] = {
        'same_values': same,
        'same_identity': (out.provenance.recipe['identity'] ==
                          out2.provenance.recipe['identity']),
        'batch_status': [b['status'] for b in batch],
    }

    # ---- 出图（±1σ，从同一对象取数）
    ann = []
    for lam in (394.4006, 396.1520, 390.0675):
        i = min(range(len(out.axes[0].values)),
                key=lambda t: abs(out.axes[0].values[t] - (lam + 0.226)))
        ann.append({'text': '%.2f' % out.axes[0].values[i],
                    'x': out.axes[0].values[i],
                    'y': out.measures[0].values[i]})
    png, pdf = plotting.render(out, FIG + '.png',
                               title=u'三靶 Al 放电光谱（靶1，扣本底后，±1σ）',
                               ylabel=u'净计数 / counts',
                               xlabel=u'波长 / nm（已扣系统偏差 +0.226 nm）',
                               measure='target_1', annotate=ann,
                               labels={'target_1': u'靶1'})
    res['figure'] = {'png': os.path.basename(png), 'pdf': os.path.basename(pdf),
                     'sigma_origin': out.measures[0].sigma_origin}

    rows = report_mod.comparison_table(out, 'target_1')
    res['report'] = {'rows': len(rows),
                     'limitations': report_mod.limitations(out)[:8],
                     'csv': os.path.basename(report_mod.write_csv(
                         rows, os.path.join(HERE, 's2_comparison_target1.csv')))}

    res['inputs']['raw_sha256_after'] = sha(RAW)
    res['raw_unchanged'] = res['inputs']['raw_sha256_before'] == \
        res['inputs']['raw_sha256_after']
    res['operators'] = [o['id'] for o in operator_catalog()]

    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

    # ---- 控制台摘要
    print('import :', res['import']['fidelity'], res['import']['measures'],
          'axes', res['import']['axes'])
    for name, p in per.items():
        print('%-9s 峰位 %2d/%2d  净强度 %2d/%2d  强线(≥1e3) %d/%d  中位相对偏差 %.2f%%' % (
            name, p['pos_ok'], p['pos_total'], p['net_ok'], p['net_total'],
            p['strong_ok'], p['strong_total'], 100 * (p['median_rel_dev'] or 0)))
        print('          差异归因: 混叠 %d / 另一版表 %d / 未解释 %d' % (
            p['net_bad_aliased'], p['net_bad_other_revision'],
            p['net_bad_unresolved']))
        if p['worst']:
            w = p['worst'][0]
            print('          最大偏差 %s: 算 %.1f / 表 %.1f (%+.1f) [%s]' % (
                w['ref_nm'], w['net_calc'], w['net_published'], w['delta'],
                w['cause']))
    print('缺测段 :', res['missing_interval']['missing'],
          '两段=', res['missing_interval']['expected_450_490'])
    print('混叠组 :', res['alias']['n_groups'], '统一取点=',
          res['alias']['shared_point_all'])
    print('增益   :', {k: (v['gain'], v['published'], v['rel_diff'])
                     for k, v in gr.items()})
    print('归一化 : ok=%d 不适用=%d' % (res['normalization']['ok'],
                                    res['normalization']['not_applicable']))
    print('靶3 归一样本:', rep.get('target_3'))
    print('幂等   :', res['idempotence'])
    print('只读   :', res['raw_unchanged'], ' 图:', res['figure']['png'])
    print('结果写入', OUT)


if __name__ == '__main__':
    main()
