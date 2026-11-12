# -*- coding: utf-8 -*-
"""无界面命令行入口：S1/S2 的唯一交互形态（P1 不做界面）。

用法（在 spectra_platform/ 目录下）：
    python -m spectra_core.cli import <文件或目录...> [--snapshot out.json]
    python -m spectra_core.cli run <文件或目录...> --out <目录> [--recipe 名]
    python -m spectra_core.cli recipes
    python -m spectra_core.cli summary | rules | operators | capabilities

全程只读输入；不连仪器、不监听端口、不写采集目录。
"""
import argparse
import json
import os
import sys

from . import report as report_mod
from .pipeline import Pipeline, RULES
from .registry import Registry


def _collect(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for base, _dirs, files in os.walk(p):
                for name in sorted(files):
                    out.append(os.path.join(base, name))
        elif os.path.isfile(p):
            out.append(p)
    return out


def _safe_stem(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    bad = '<>:"/\\|?*'
    return ''.join('_' if c in bad else c for c in stem) or 'spectrum'


def _write_report(path, res, recipe, files, notes):
    """一页纸报告：这张图/表能信到什么程度，限制与不可用项必须写出来。"""
    lines = [u'# %s' % os.path.basename(path), '']
    lines += [u'- 逻辑对象：`%s`' % res.id,
              u'- 保真度：%s（σ 来源：%s）' % (res.quality.fidelity,
                                              res.quality.sigma_origin or u'无'),
              u'- 配方：%s v%s' % (recipe.name, recipe.version),
              u'- 能力：%s' % ', '.join(sorted(res.capability_set()))]
    recipe_id = (res.provenance.recipe or {}).get('identity')
    if recipe_id:
        lines.append(u'- 配方身份：`%s`（同一身份必然逐值一致）' % recipe_id)
    if res.quality.forbidden:
        lines.append(u'- **被禁用能力**：')
        for f in res.quality.forbidden:
            lines.append(u'  - `%s` — %s' % (f.get('capability'),
                                             f.get('reason') or u'未说明'))
    lim = report_mod.limitations(res)
    if lim:
        lines += ['', u'## 限制与不可用项', '']
        lines += [u'- ' + x for x in lim]
    peaks = report_mod.peaks_table(res)
    if peaks:
        lines += ['', report_mod.to_markdown(peaks, u'峰值表（峰位不确定度=半步长）')]
    ident = report_mod.identification_table(res)
    if ident:
        lines += ['', report_mod.to_markdown(ident, u'谱线指认')]
    if notes:
        lines += ['', u'## 说明', ''] + [u'- ' + n for n in notes]
    lines += ['', u'## 产物', '']
    lines += [u'- `%s` — %s' % (os.path.basename(v), k)
              for k, v in sorted(files.items())]
    out = os.path.join(os.path.dirname(list(files.values())[0]),
                       _safe_stem(path) + '.report.md')
    with open(out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return out


def _run(args):
    """导入 → 按配方处理 → 出表/出图/出报告。matplotlib 缺失只降级，不失败。"""
    registry = Registry()
    try:
        recipe = registry.recipe(args.recipe)
    except KeyError as e:
        print(json.dumps({'error': str(e)}, ensure_ascii=False, indent=1))
        return 2
    outdir = args.out
    if not outdir:
        print(json.dumps({'error': u'缺少 --out 输出目录'}, ensure_ascii=False))
        return 2
    os.makedirs(outdir, exist_ok=True)

    p = Pipeline(registry=registry)
    rows = []
    used = set()
    for path in _collect(args.paths):
        row = {'path': os.path.basename(path)}
        try:
            obj, _store = p.import_file(path)
            res = recipe.run(obj, registry)
            # 不同目录下的同名文件不能互相覆盖
            base, k = _safe_stem(path), 2
            while os.path.join(outdir, base) in used:
                base, k = '%s-%d' % (_safe_stem(path), k), k + 1
            used.add(os.path.join(outdir, base))
            stem = os.path.join(outdir, base)
            files, notes = {}, []
            files['curves'] = report_mod.curves_csv(res, stem + '.curves.csv')
            peaks = report_mod.peaks_table(res)
            if peaks:
                files['peaks'] = report_mod.write_csv(peaks, stem + '.peaks.csv')
            ident = report_mod.identification_table(res)
            if ident:
                files['identify'] = report_mod.write_csv(
                    ident, stem + '.identify.csv')
            row.update(status='ok', fidelity=res.quality.fidelity,
                       objects=len(res.provenance.recipe.get('steps', [])))
            if args.no_plot:
                notes.append(u'按要求未出图（--no-plot）')
            else:
                try:
                    from . import plotting
                    png, pdf = plotting.render(
                        res, stem + '.png',
                        title=os.path.basename(path),
                        measure=args.measure)
                    files['png'], files['pdf'] = png, pdf
                except ImportError as e:
                    notes.append(u'未安装 matplotlib（%s），已跳过出图；'
                                 u'数据表与报告不受影响' % e)
                    row['plot'] = 'skipped'
            files['report'] = _write_report(path, res, recipe, files, notes)
            row['outputs'] = [os.path.basename(v) for v in files.values()]
        except Exception as e:                          # noqa: BLE001
            row.update(status='failed', error=repr(e))
        rows.append(row)
        print(u'[%s] %s' % (row['status'], row['path']))

    ok = sum(1 for r in rows if r['status'] == 'ok')
    print(u'完成 %d/%d；输出目录：%s' % (ok, len(rows), outdir))
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump({'recipe': recipe.name, 'rows': rows},
                      f, ensure_ascii=False, indent=1)
    return 0 if ok == len(rows) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog='spectra_core')
    sub = ap.add_subparsers(dest='cmd')

    imp = sub.add_parser('import', help=u'只读导入文件或目录')
    imp.add_argument('paths', nargs='+')
    imp.add_argument('--snapshot', default=None,
                     help=u'把仓库快照写到指定 JSON（只写平台目录）')

    sub.add_parser('summary', help=u'打印注册表与仓库摘要')
    sub.add_parser('rules', help=u'打印当前保真度规则（唯一口径）')
    sub.add_parser('operators', help=u'打印算子能力契约（需要什么/产出什么）')
    sub.add_parser('recipes', help=u'打印可用配方（名字/版本/步骤）')

    run = sub.add_parser('run', help=u'按配方处理并输出表、图、报告')
    run.add_argument('paths', nargs='+')
    run.add_argument('--out', required=True, help=u'输出目录（不写输入目录）')
    run.add_argument('--recipe', default='standard_single')
    run.add_argument('--measure', default=None, help=u'只画指定曲线')
    run.add_argument('--no-plot', action='store_true', help=u'只出表与报告')
    run.add_argument('--json', default=None, help=u'把运行清单写成 JSON')

    cap = sub.add_parser('capabilities', help=u'打印对象的能力与被禁能力（为什么不能做什么）')
    cap.add_argument('paths', nargs='+')

    args = ap.parse_args(argv)
    if args.cmd == 'rules':
        print(json.dumps(RULES, ensure_ascii=False, indent=1))
        return 0
    if args.cmd == 'operators':
        from .operators import operator_catalog
        print(json.dumps(operator_catalog(), ensure_ascii=False, indent=1))
        return 0
    if args.cmd == 'recipes':
        reg = Registry()
        print(json.dumps([{'name': r.name, 'version': r.version,
                           'description': getattr(r, 'description', ''),
                           'steps': [s['op'] for s in r.steps]}
                          for r in reg.recipes], ensure_ascii=False, indent=1))
        return 0
    if args.cmd == 'run':
        return _run(args)
    if args.cmd == 'capabilities':
        p = Pipeline()
        rows = []
        for path in _collect(args.paths):
            try:
                obj, _store = p.import_file(path)
                rows.append({
                    'path': os.path.basename(path),
                    'fidelity': obj.quality.fidelity,
                    'capabilities': sorted(obj.capability_set()),
                    'forbidden': [{'capability': f['capability'],
                                   'reason': f.get('reason'),
                                   'evidence': f.get('evidence'),
                                   'source': f.get('source')}
                                  for f in obj.quality.forbidden],
                })
            except Exception as e:                          # noqa: BLE001
                rows.append({'path': os.path.basename(path), 'error': repr(e)})
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    if args.cmd == 'summary':
        p = Pipeline()
        print(json.dumps(p.summary(), ensure_ascii=False, indent=1))
        return 0
    if args.cmd == 'import':
        p = Pipeline()
        rows = []
        for path in _collect(args.paths):
            try:
                obj, _store = p.import_file(path)
                rows.append({
                    'path': os.path.basename(path),
                    'id': obj.id,
                    'fidelity': obj.quality.fidelity,
                    'sigma_origin': obj.quality.sigma_origin,
                    'axes': [a.name for a in obj.axes],
                    'measures': [m.name for m in obj.measures],
                    'diagnostics': [d['code'] for d in obj.diagnostics],
                })
            except Exception as e:                          # noqa: BLE001
                rows.append({'path': os.path.basename(path),
                             'error': repr(e)})
        result = {'rows': rows, 'store': p.store.summary()}
        print(json.dumps(result, ensure_ascii=False, indent=1))
        if args.snapshot:
            p.store.snapshot(args.snapshot)
        return 0
    ap.print_help()
    return 1


if __name__ == '__main__':
    sys.exit(main())
