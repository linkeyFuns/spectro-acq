# -*- coding: utf-8 -*-
"""无界面命令行入口：P1 阶段的唯一交互形态（界面按决策推到 P2 之后）。

用法（在 spectra_platform/ 目录下）：
    python -m spectra_core.cli import <文件或目录...> [--snapshot out.json]
    python -m spectra_core.cli run    <文件或目录...> --out <目录> [--recipe 名]
    python -m spectra_core.cli batch  <文件或目录...> --out <目录> [--recipe 名]
    python -m spectra_core.cli recipes
    python -m spectra_core.cli summary | rules | operators | capabilities

`run` 与 `batch` 的区别只有调度方式：两者用同一份单文件实现（process.process_one），
因此同名覆盖规则、报告字段、出图降级口径完全一致。

全程只读输入；不连仪器、不监听端口、不写采集目录。
"""
import argparse
import json
import os
import sys

from . import process as process_mod
from .pipeline import Pipeline, RULES
from .registry import Registry

_SKIP_DIRS = {'__pycache__', '.git', '.idea', '.vscode'}


def _collect(paths, skip_dirs=None):
    """展开输入路径。目录递归，跳过隐藏目录与缓存目录。

    这个函数不认识任何\"光谱格式\"——输入是普通文件就是普通文件，能不能解析
    由探测器决定。批处理因此可以放心指向一个混杂目录。
    """
    skip = _SKIP_DIRS if skip_dirs is None else skip_dirs
    out = []
    for p in paths:
        if os.path.isdir(p):
            for base, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs
                                 if d not in skip and not d.startswith('.'))
                for name in sorted(files):
                    out.append(os.path.join(base, name))
        elif os.path.isfile(p):
            out.append(p)
    return out


def _run(args):
    """单跑：逐文件处理并落盘。同名文件加序号后缀（人工逐个看时的习惯）。"""
    registry = Registry()
    try:
        recipe = registry.recipe(args.recipe)
    except KeyError as e:
        print(json.dumps({'error': str(e)}, ensure_ascii=False, indent=1))
        return 2
    if not args.out:
        print(json.dumps({'error': u'缺少 --out 输出目录'}, ensure_ascii=False))
        return 2
    os.makedirs(args.out, exist_ok=True)

    p = Pipeline(registry=registry)
    rows, used = [], set()
    for path in _collect(args.paths):
        base = process_mod.safe_stem(path)
        k = 2
        while base in used:
            base, k = '%s-%d' % (process_mod.safe_stem(path), k), k + 1
        used.add(base)
        row = {'path': os.path.basename(path)}
        row.update(process_mod.process_one(
            path, recipe, registry, args.out,
            stem=os.path.join(args.out, base),
            plot=not args.no_plot, measure=args.measure, pipeline=p))
        row['outputs'] = [os.path.basename(v) for v in row['outputs']]
        rows.append(row)
        print(u'[%s] %s' % (row['status'], row['path']))

    ok = sum(1 for r in rows if r['status'] == 'ok')
    print(u'完成 %d/%d；输出目录：%s' % (ok, len(rows), args.out))
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump({'recipe': recipe.name, 'rows': rows},
                      f, ensure_ascii=False, indent=1)
    return 0 if ok == len(rows) else 1


def _batch(args):
    from .batch import run_batch
    registry = Registry()
    try:
        result = run_batch(
            args.paths, args.out, args.recipe, registry=registry,
            workers=args.workers, plot=not args.no_plot,
            resume=not args.no_resume, measure=args.measure)
    except KeyError as e:
        print(json.dumps({'error': str(e)}, ensure_ascii=False, indent=1))
        return 2
    print(json.dumps(result['summary'], ensure_ascii=False, indent=1))
    print(u'报告：%s' % result['files']['report'])
    # 只有\"真错误\"才返回非零；blocked / unsupported 是数据属性，不是运行故障
    return 0 if result['summary']['failed'] == 0 else 1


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

    run = sub.add_parser('run', help=u'按配方逐个处理并输出表、图、报告')
    run.add_argument('paths', nargs='+')
    run.add_argument('--out', required=True, help=u'输出目录（不写输入目录）')
    run.add_argument('--recipe', default='standard_single')
    run.add_argument('--measure', default=None, help=u'只画指定曲线')
    run.add_argument('--no-plot', action='store_true', help=u'只出表与报告')
    run.add_argument('--json', default=None, help=u'把运行清单写成 JSON')

    bat = sub.add_parser('batch', help=u'批量处理目录：断点续跑 + 分组汇总 + 失败清单')
    bat.add_argument('paths', nargs='+')
    bat.add_argument('--out', required=True, help=u'输出目录（不写输入目录）')
    bat.add_argument('--recipe', default='standard_single')
    bat.add_argument('--workers', type=int, default=1,
                     help=u'并发数（默认 1；>1 时绘图自动串行）')
    bat.add_argument('--measure', default=None, help=u'只画指定曲线')
    bat.add_argument('--no-plot', action='store_true', help=u'只出表与报告')
    bat.add_argument('--no-resume', action='store_true',
                     help=u'忽略已完成记录，全部重跑（不会删除旧产物）')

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
    if args.cmd == 'batch':
        return _batch(args)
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
