# -*- coding: utf-8 -*-
"""无界面命令行入口：P1 阶段的唯一交互形态（界面按决策推到 P2 之后）。

用法（在 spectra_platform/ 目录下）：
    python -m spectra_core.cli import <文件或目录...> [--snapshot out.json]
    python -m spectra_core.cli run    <文件或目录...> --out <目录> [--recipe 名]
    python -m spectra_core.cli batch  <文件或目录...> --out <目录> [--recipe 名]
    python -m spectra_core.cli recipes
    python -m spectra_core.cli styles [--plot-style-dir 目录]
    python -m spectra_core.cli summary | rules | operators | plugins | capabilities
    python -m spectra_core.cli index  build <目录...> --db 索引.db [--no-incremental]
    python -m spectra_core.cli index  stats|check|peaks --db 索引.db
    python -m spectra_core.cli index  annotate <文件或目录...> --set 键=值 --who 登记人
    python -m spectra_core.cli index  annotations|backup|restore|rebuild
    python -m spectra_core.cli find   --db 索引.db [条件...] [--files 清单.txt]

`run` 与 `batch` 的区别只有调度方式：两者用同一份单文件实现（process.process_one），
因此同名覆盖规则、报告字段、出图降级口径完全一致。

用 argparse 与 JSON；`@list.txt` 可作为路径参数（每行一个，相对清单文件所在目录）。

全程只读输入；不连仪器、不监听端口、不写采集目录。
"""
import argparse
import json
import os
import sys

from . import annotate
from . import process as process_mod
from .index import DEFAULT_DB, Index, iter_files, restore
from .pipeline import Pipeline, RULES
from .registry import Registry

_SKIP_DIRS = {'__pycache__', '.git', '.idea', '.vscode'}


def _collect(paths, skip_dirs=None):
    """展开输入路径。目录递归，跳过隐藏目录与缓存目录。

    这个函数不认识任何\"光谱格式\"——输入是普通文件就是普通文件，能不能解析
    由探测器决定。批处理因此可以放心指向一个混杂目录。
    """
    return iter_files(paths, skip_dirs)


def _plot_style(args):
    """按命令行参数解析出图样式；非法即中止（配置错不该降级成"图变小了"）。

    返回 (样式 dict 或 None, 退出码 或 None)。样式名非法时直接打印全部可用项，
    因为这是最容易犯的错：名字记错一个字符，得到的却是"正常出图"。
    """
    from . import plot_styles
    dirs = getattr(args, 'plot_style_dir', None)
    name = getattr(args, 'plot_style', None)
    if not dirs and not name:
        return None, None
    styles, problems = plot_styles.load(dirs)
    if any(p['level'] == 'error' for p in problems):
        print(json.dumps({'error': u'出图样式加载失败', 'problems': problems},
                         ensure_ascii=False, indent=1))
        return None, 2
    for p in problems:
        print(u'[样式] %s' % p['message'], file=sys.stderr)
    try:
        st = plot_styles.resolve(name or plot_styles.DEFAULT, styles)
    except plot_styles.PlotStyleError as e:
        print(json.dumps({'error': str(e), 'code': e.code,
                          'available': plot_styles.catalog(styles)},
                         ensure_ascii=False, indent=1))
        return None, 2
    return st, None


def _run(args):
    """单跑：逐文件处理并落盘。同名文件加序号后缀（人工逐个看时的习惯）。"""
    registry = Registry(plugin_dirs=getattr(args, 'plugin_dir', None))
    try:
        recipe = registry.recipe(args.recipe)
    except KeyError as e:
        print(json.dumps({'error': str(e)}, ensure_ascii=False, indent=1))
        return 2
    if not args.out:
        print(json.dumps({'error': u'缺少 --out 输出目录'}, ensure_ascii=False))
        return 2
    style, rc = _plot_style(args)
    if rc is not None:
        return rc
    os.makedirs(args.out, exist_ok=True)

    from . import darks as darks_mod
    files = _collect(args.paths)
    if args.dark and len(files) > 1:
        print(json.dumps({'error': u'--dark 只能用于单个输入文件；'
                                   u'多文件请改用 --dark-dir 或命名约定'},
                         ensure_ascii=False, indent=1))
        return 2
    dspec = darks_mod.Spec(enabled=not args.no_dark, explicit=args.dark,
                           dirs=args.dark_dir)
    # 命令行上点名的文件不算"伴随件"（见 darks.partition 的 keep 参数）
    named = [x for x in args.paths if os.path.isfile(x)]
    files, companions = darks_mod.partition(files, keep=named)
    if companions:
        print(u'[暗谱] %d 个文件被识别为伴随暗谱，已从样品列表排除：%s'
              % (len(companions),
                 '、'.join(os.path.basename(c['path']) for c in companions)),
              file=sys.stderr)

    p = Pipeline(registry=registry)
    rows, used = [], set()
    for path in files:
        base = process_mod.safe_stem(path)
        k = 2
        while base in used:
            base, k = '%s-%d' % (process_mod.safe_stem(path), k), k + 1
        used.add(base)
        row = {'path': os.path.basename(path)}
        row.update(process_mod.process_one(
            path, recipe, registry, args.out,
            stem=os.path.join(args.out, base),
            plot=not args.no_plot, measure=args.measure, pipeline=p,
            plot_style=style, dark=dspec))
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


def _darks(args):
    """预检：谁有暗谱、谁没有、用的是哪条规则。"""
    from . import darks as darks_mod
    files = _collect(args.paths)
    samples, companions = darks_mod.partition(files)
    rows = darks_mod.survey(samples, darks_mod.Spec(dirs=args.dark_dir))
    found = [r for r in rows if r['status'] == 'found']
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump({'companions': companions, 'rows': rows},
                      f, ensure_ascii=False, indent=1)
    for r in rows:
        print(u'%-9s %-28s %s' % (
            r['status'], os.path.basename(r['sample']),
            (u'%s  [%s]' % (os.path.basename(r['dark']), r['rule'])
             if r['dark'] else (r['message'] or u''))))
    print(u'共 %d 个样品：找到暗谱 %d，缺失 %d；另有 %d 个文件被识别为暗谱伴随件'
          % (len(rows), len(found), len(rows) - len(found), len(companions)))
    return 0 if len(found) == len(rows) else 1


def _batch(args):
    from .batch import run_batch
    from . import darks as darks_mod
    registry = Registry(plugin_dirs=getattr(args, 'plugin_dir', None))
    style, rc = _plot_style(args)
    if rc is not None:
        return rc
    dspec = darks_mod.Spec(enabled=not args.no_dark, dirs=args.dark_dir)
    try:
        result = run_batch(
            args.paths, args.out, args.recipe, registry=registry,
            workers=args.workers, plot=not args.no_plot,
            resume=not args.no_resume, measure=args.measure,
            plot_style=style, dark=dspec,
            include_darks=getattr(args, 'include_darks', False))
    except KeyError as e:
        print(json.dumps({'error': str(e)}, ensure_ascii=False, indent=1))
        return 2
    print(json.dumps(result['summary'], ensure_ascii=False, indent=1))
    print(u'报告：%s' % result['files']['report'])
    # 只有\"真错误\"才返回非零；blocked / unsupported 是数据属性，不是运行故障
    return 0 if result['summary']['failed'] == 0 else 1


def _index(args):
    """建库 / 统计 / 一致性检查 / 峰位索引 / 补录 / 备份恢复。"""
    from .query import parse_condition

    ann = getattr(args, 'annotations', None)
    # restore 必须在构造 Index 之前处理：构造会创建库文件，
    # 一旦创建，"目标库已存在"的检查就永远为真。
    if args.action == 'restore':
        try:
            rep = restore(args.src, db_path=args.db, ann_path=ann,
                          rebuild=not args.no_rebuild, overwrite=args.overwrite)
        except (OSError, ValueError) as e:
            print(json.dumps({'error': str(e)}, ensure_ascii=False, indent=1))
            return 2
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0 if rep['ok'] else 1

    idx = Index(args.db, ann_path=ann)
    try:
        if args.action == 'build':
            stat = idx.build(args.paths, incremental=not args.no_incremental,
                             rules_path=args.rules,
                             progress=lambda i, n: print(u'  ... %d/%d' % (i, n))
                             if args.verbose else None)
            print(json.dumps(stat, ensure_ascii=False, indent=1))
            return 0 if stat['errors'] == 0 else 1
        if args.action == 'rebuild':
            # 只搬走可重建的投影文件，原始数据一个字节都不碰
            bak = idx.path + '.bak'
            idx.close()
            if os.path.isfile(bak):
                os.remove(bak)
            if os.path.isfile(idx.path):
                os.replace(idx.path, bak)
            idx = Index(args.db, ann_path=ann)
            stat = idx.build(args.paths, incremental=False,
                             rules_path=args.rules,
                             progress=lambda i, n: print(u'  ... %d/%d' % (i, n))
                             if args.verbose else None)
            stat['old_db'] = bak
            print(json.dumps(stat, ensure_ascii=False, indent=1))
            return 0 if stat['errors'] == 0 else 1
        if args.action == 'annotate':
            sets = []
            for spec in (args.set or []):
                sets.append(('set',) + parse_condition(spec))
            for key in (args.unset or []):
                sets.append(('unset', key.strip(), '?', ''))
            if not sets:
                print(u'没有要写的字段（用 --set key=value 或 --unset key）')
                return 2
            rows, n_new = [], 0
            for path in _collect(args.paths):
                for kind, key, _op, value in sets:
                    try:
                        rec, in_db = idx.annotate(
                            path, key, value, args.who, args.note,
                            annotate.OP_UNSET if kind == 'unset' else annotate.OP_SET,
                            apply=False)
                    except (OSError, ValueError) as e:
                        rows.append({'path': os.path.basename(path),
                                     'key': key, 'error': str(e)})
                        continue
                    n_new += 1
                    rows.append({'path': os.path.basename(path), 'key': key,
                                 'value': rec['value'], 'op': rec['op'],
                                 'in_db': in_db})
            # 批量写完统一重放一次：每条都重放是 O(n²)
            applied = idx.apply_annotations()
            for r in rows:
                if 'error' not in r:
                    r['verified'] = r.pop('in_db')
            print(json.dumps({'written': n_new, 'active': applied['active'],
                              'rows': rows}, ensure_ascii=False, indent=1))
            return 0 if n_new == len(rows) else 1
        if args.action == 'annotations':
            rows = idx.annotations(only_verified=args.verified)
            if args.key:
                rows = [r for r in rows if r['key'] == args.key]
            _, errors, total = idx.annotation_state()
            print(json.dumps({'file': idx.ann_path, 'records': total,
                              'errors': errors, 'rows': rows},
                             ensure_ascii=False, indent=1))
            return 0
        if args.action == 'backup':
            man = idx.backup(args.to, copy_db=not args.no_db)
            print(json.dumps(man, ensure_ascii=False, indent=1))
            return 0
        if args.action == 'stats':
            print(json.dumps(idx.stats(), ensure_ascii=False, indent=1))
            return 0
        if args.action == 'check':
            res = idx.check(args.roots or None, hash_changed=not args.no_hash)
            print(json.dumps(res['summary'], ensure_ascii=False, indent=1))
            for k in ('missing', 'changed', 'orphan'):
                for item in res[k][:args.show]:
                    print(u'[%s] %s  %s' % (k, item['path'], item['note']))
                if len(res[k]) > args.show:
                    print(u'[%s] 其余 %d 条见 --json' % (k, len(res[k]) - args.show))
            if args.json:
                with open(args.json, 'w', encoding='utf-8') as f:
                    json.dump(res, f, ensure_ascii=False, indent=1)
            return 0
        if args.action == 'peaks':
            aq = None if args.axis_qty in ('all', '*') else args.axis_qty
            res = idx.build_peaks(recipe=args.recipe, limit=args.limit,
                                  axis_quantity=aq)
            print(json.dumps(res, ensure_ascii=False, indent=1))
            return 0
    finally:
        idx.close()
    return 1


def _trend(args):
    """趋势曲线：查询索引 → 统计 → 图/表/报告。

    不重跑配方：峰表来自 `index peaks`。所以这个命令的耗时与文件数无关，
    只与索引大小有关——一万条峰也是秒级。
    """
    from . import trend as trend_mod
    style, rc = _plot_style(args)
    if rc is not None:
        return rc
    try:
        res = trend_mod.run(
            args.db, out_dir=args.out, x_from=args.x_from, x_key=args.x_key,
            peak=args.peak, tol=args.tol, metric=args.metric,
            measure=args.measure, series_key=args.series, x_tol=args.x_tol,
            x_err=args.x_err, style=style, title=args.title,
            strict=args.strict, xlabel=args.xlabel, ylabel=args.ylabel)
    except trend_mod.TrendError as e:
        print(json.dumps({'error': str(e), 'code': e.code},
                         ensure_ascii=False, indent=1))
        return 2

    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    if not args.quiet:
        print(u'趋势：%s @ %.2f ± %.2f nm' % (res['y']['label'], res['peak'], res['tol']))
        print(u'  x：%s' % res['x']['label'])
        print(u'  点：%d 个条件点 / %d 条谱'
              % (res['points'], res['objects']))
        if len(res['series']) > 1:
            print(u'  分组：%s' % u'、'.join(
                u'%s(%d 点)' % (s['key'] or u'(未分组)', s['n_points'])
                for s in res['series']))
        if res['sigma_missing']:
            print(u'  σ：%d 个点无不确定度（图上为空心标记）' % res['sigma_missing'])
        for e in res['excluded'][:10]:
            print(u'  [排除] %s：%s' % (e['name'], e['detail']))
        if len(res['excluded']) > 10:
            print(u'  [排除] 另有 %d 个，见报告' % (len(res['excluded']) - 10))
        for n in res['notes']:
            print(u'  [提示] %s' % n)
        print(u'产物：%s' % res['files']['report'])
    if res.get('strict_violation'):
        return 1
    return 0


def _find(args):
    """结构化检索；结果可直接写成批处理输入清单。"""
    from .query import Criteria, build_sql, parse_condition

    conds = []
    for spec in args.cond or []:
        try:
            conds.append(parse_condition(spec))
        except ValueError as e:
            print(u'条件解析失败：%s（%s）' % (spec, e))
            return 2
    annos = []
    for spec in args.anno or []:
        try:
            annos.append(parse_condition(spec))
        except ValueError as e:
            print(u'补录条件解析失败：%s（%s）' % (spec, e))
            return 2
    c = Criteria(
        fidelity=_split(args.fidelity), state=_split(args.state),
        axis_quantity=args.axis_qty, axis_unit=args.axis_unit,
        axis_min=args.axis_min, axis_max=args.axis_max,
        step_max=args.step_max, step_min=args.step_min,
        n_min=args.n_min, n_max=args.n_max,
        sigma=_split(args.sigma), capability=_split(args.capability),
        forbid=args.forbid, diagnostic=args.diag, conditions=conds,
        cond_sources=_split(args.cond_source), anno=annos,
        anno_missing=args.anno_missing,
        peak=args.peak, peak_tol=args.peak_tol, text=args.text,
        path_prefix=args.path_prefix,
        size_min=args.size_min, size_max=args.size_max,
        scope='all' if args.all else ('derived' if args.derived else
                                      ('unparsed' if args.unparsed else
                                       ('primary' if args.primary else 'default'))),
        order=args.order, limit=args.limit)

    idx = Index(args.db)
    try:
        rows = idx.search(c)
    finally:
        idx.close()
    if args.files:
        n = 0
        with open(args.files, 'w', encoding='utf-8') as f:
            for r in rows:
                for p in r['paths']:
                    f.write(p + '\n')
                    n += 1
        print(u'已写出 %d 个路径 → %s（可直接作为 batch 的 @清单）' % (n, args.files))
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump({'criteria': _criteria_dict(c), 'sql': build_sql(c)[0],
                       'count': len(rows), 'rows': rows},
                      f, ensure_ascii=False, indent=1)
    if not args.quiet:
        print(u'命中 %d 个逻辑对象' % len(rows))
        for r in rows[:args.show]:
            ax = u'%s %s–%s' % (r['axis_quantity'] or '?', _fmt(r['axis_min']),
                                _fmt(r['axis_max']))
            # 补录单独标出来：和仪器读回的字段混在一行里就分不清哪个是实测值
            extra = ''
            if r.get('manual'):
                extra = u'  [补录 %s]' % ', '.join(
                    u'%s=%s' % (k, v) for k, v in sorted(r['manual'].items())[:3])
            print(u'  %-4s %-14s n=%-6s %s  %s%s' % (
                r['fidelity'], ax, r['axis_n'] or '-',
                (r['sigma_origin'] or '-'), r['paths'][0] if r['paths'] else '',
                extra))
        if len(rows) > args.show:
            print(u'  ... 其余 %d 条（用 --json 看全量）' % (len(rows) - args.show))
    return 0


def _criteria_dict(c):
    d = dict(c.__dict__)
    return d


def _split(text):
    if not text:
        return []
    return [x.strip() for x in text.replace('，', ',').split(',') if x.strip()]


def _fmt(v):
    if v is None:
        return '?'
    return ('%.4g' % v) if isinstance(v, float) else str(v)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='spectra_core')
    sub = ap.add_subparsers(dest='cmd')

    imp = sub.add_parser('import', help=u'只读导入文件或目录')
    imp.add_argument('paths', nargs='+')
    imp.add_argument('--snapshot', default=None,
                     help=u'把仓库快照写到指定 JSON（只写平台目录）')

    sub.add_parser('summary', help=u'打印注册表与仓库摘要')
    sub.add_parser('rules', help=u'打印当前保真度规则（唯一口径）')
    ops = sub.add_parser('operators', help=u'打印算子能力契约（需要什么/产出什么）')
    ops.add_argument('--plugin-dir', action='append', default=None,
                     metavar=u'目录',
                     help=u'算子插件目录（可多次；给了就只扫这些目录）')
    sub.add_parser('recipes', help=u'打印可用配方（名字/版本/步骤）')
    sty = sub.add_parser('styles', help=u'打印可用出图样式（含来源与派生字号）')
    sty.add_argument('--plot-style-dir', action='append', default=None,
                     metavar=u'目录', help=u'自定义样式目录（可多次）')
    sty.add_argument('--json', default=None, help=u'把样式清单写成 JSON')
    plg = sub.add_parser('plugins', help=u'列出所有扩展点与实际来源（含加载失败原因）')
    plg.add_argument('--plugin-dir', action='append', default=None,
                     metavar=u'目录', help=u'算子插件目录（可多次）')
    plg.add_argument('--json', default=None, help=u'把全景写成 JSON')

    run = sub.add_parser('run', help=u'按配方逐个处理并输出表、图、报告')
    run.add_argument('paths', nargs='+')
    run.add_argument('--out', required=True, help=u'输出目录（不写输入目录）')
    run.add_argument('--recipe', default='standard_single')
    run.add_argument('--measure', default=None, help=u'只画指定曲线')
    run.add_argument('--no-plot', action='store_true', help=u'只出表与报告')
    run.add_argument('--plugin-dir', action='append', default=None,
                     metavar=u'目录', help=u'算子插件目录（可多次；给了就只扫这些目录）')
    run.add_argument('--plot-style', default=None,
                     help=u'出图样式名（styles 子命令可列；默认 nature_1col）')
    run.add_argument('--plot-style-dir', action='append', default=None,
                     metavar=u'目录', help=u'自定义样式目录（可多次）')
    run.add_argument('--json', default=None, help=u'把运行清单写成 JSON')
    run.add_argument('--dark', default=None, metavar=u'文件',
                     help=u'显式指定暗谱（只处理一个文件时可用；默认按命名约定找）')
    run.add_argument('--dark-dir', action='append', default=None, metavar=u'目录',
                     help=u'到这些目录里找暗谱（可多次）')
    run.add_argument('--no-dark', action='store_true',
                     help=u'不找暗谱（配方要求暗谱时会明确失败）')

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
    bat.add_argument('--plugin-dir', action='append', default=None,
                     metavar=u'目录', help=u'算子插件目录（可多次；给了就只扫这些目录）')
    bat.add_argument('--plot-style', default=None,
                     help=u'出图样式名（styles 子命令可列；默认 nature_1col）')
    bat.add_argument('--plot-style-dir', action='append', default=None,
                     metavar=u'目录', help=u'自定义样式目录（可多次）')
    bat.add_argument('--dark-dir', action='append', default=None, metavar=u'目录',
                     help=u'到这些目录里找暗谱（可多次）')
    bat.add_argument('--no-dark', action='store_true',
                     help=u'不找暗谱（配方要求暗谱时会明确失败）')
    bat.add_argument('--include-darks', action='store_true',
                     help=u'把伴随暗谱也当样品处理（默认排除并在报告里说明）')
    dk = sub.add_parser('darks', help=u'预检：哪些样品找得到暗谱、用的是哪条命名规则')
    dk.add_argument('paths', nargs='+')
    dk.add_argument('--dark-dir', action='append', default=None, metavar=u'目录')
    dk.add_argument('--json', default=None)

    cap = sub.add_parser('capabilities', help=u'打印对象的能力与被禁能力（为什么不能做什么）')
    cap.add_argument('paths', nargs='+')

    idx = sub.add_parser('index', help=u'建索引 / 统计 / 一致性检查 / 峰位索引')
    isub = idx.add_subparsers(dest='action', required=True)
    ib = isub.add_parser('build', help=u'建库或增量更新（只读输入）')
    ib.add_argument('paths', nargs='+')
    ib.add_argument('--db', default=DEFAULT_DB)
    ib.add_argument('--no-incremental', action='store_true', help=u'全部重解析')
    ib.add_argument('--rules', default='rules/index/derived_default.json',
                    help=u'派生件规则包（可替换；给空文件即不做任何标注）')
    ib.add_argument('--annotations', default=None,
                    help=u'补录文件（默认与库同名同目录）')
    ib.add_argument('--verbose', action='store_true')
    ist = isub.add_parser('stats', help=u'库里有什么（计数分布）')
    ist.add_argument('--db', default=DEFAULT_DB)
    ist.add_argument('--annotations', default=None)
    ick = isub.add_parser('check', help=u'对照磁盘：缺失/内容变化/未登记（不修复）')
    ick.add_argument('roots', nargs='*', help=u'给目录时额外找"磁盘有、索引无"')
    ick.add_argument('--db', default=DEFAULT_DB)
    ick.add_argument('--no-hash', action='store_true', help=u'只比大小与时间戳')
    ick.add_argument('--json', default=None)
    ick.add_argument('--show', type=int, default=20)
    ipk = isub.add_parser('peaks', help=u'给主数据建峰位索引（供 --peak 检索）')
    ipk.add_argument('--db', default=DEFAULT_DB)
    ipk.add_argument('--recipe', default='standard_single')
    ipk.add_argument('--axis-qty', default='wavelength',
                     help=u'在哪个轴上找峰（默认 wavelength；给 all 表示不限）')
    ipk.add_argument('--limit', type=int, default=None)

    ian = isub.add_parser('annotate',
                          help=u'登记人工补录字段（写 append-only 事实源，可追溯登记人）')
    ian.add_argument('paths', nargs='+', help=u'文件或目录（库内路径免哈希）')
    ian.add_argument('--set', action='append', default=None,
                     metavar=u'键=值', help=u'要写入的字段，可多次')
    ian.add_argument('--unset', action='append', default=None, metavar=u'键',
                     help=u'撤销某个字段（追加一条反向记录，历史仍可查）')
    ian.add_argument('--who', required=True, help=u'登记人（必填，用于追溯）')
    ian.add_argument('--note', default='', help=u'备注')
    ian.add_argument('--db', default=DEFAULT_DB)
    ian.add_argument('--annotations', default=None,
                     help=u'补录文件（默认与库同名同目录）')

    ial = isub.add_parser('annotations', help=u'列补录（含未入库的记录）')
    ial.add_argument('--db', default=DEFAULT_DB)
    ial.add_argument('--key', default=None, help=u'只看某个键')
    ial.add_argument('--verified', action='store_true',
                     help=u'只看已挂到库内对象的补录')
    ial.add_argument('--annotations', default=None)

    ibk = isub.add_parser('backup', help=u'备份补录事实源（可选带库）')
    ibk.add_argument('--to', required=True, help=u'备份目录')
    ibk.add_argument('--db', default=DEFAULT_DB)
    ibk.add_argument('--annotations', default=None)
    ibk.add_argument('--no-db', action='store_true',
                     help=u'只备份补录（库可重建，不必带走）')

    irs = isub.add_parser('restore', help=u'从备份恢复（重扫源目录 + 重放补录）')
    irs.add_argument('--from', dest='src', required=True, help=u'备份目录')
    irs.add_argument('--db', default=DEFAULT_DB)
    irs.add_argument('--annotations', default=None)
    irs.add_argument('--no-rebuild', action='store_true',
                     help=u'不重扫源目录，直接拷回旧库')
    irs.add_argument('--overwrite', action='store_true',
                     help=u'允许覆盖已存在的目标库')

    irb = isub.add_parser('rebuild', help=u'彻底重建（旧库改名为 .bak，补录重放）')
    irb.add_argument('paths', nargs='+')
    irb.add_argument('--db', default=DEFAULT_DB)
    irb.add_argument('--rules', default='rules/index/derived_default.json')
    irb.add_argument('--annotations', default=None)
    irb.add_argument('--verbose', action='store_true')

    fd = sub.add_parser('find', help=u'结构化检索；结果可写成批处理清单')
    fd.add_argument('--db', default=DEFAULT_DB)
    fd.add_argument('--fidelity', default=None, help=u'F0,F1…')
    fd.add_argument('--state', default=None)
    fd.add_argument('--axis-qty', default=None, help=u'轴量（如 wavelength）')
    fd.add_argument('--axis-unit', default=None, help=u'轴单位（如 nm）')
    fd.add_argument('--min', dest='axis_min', type=float, default=None,
                    help=u'轴区间下限（与对象区间有重叠即命中）')
    fd.add_argument('--max', dest='axis_max', type=float, default=None)
    fd.add_argument('--step-max', type=float, default=None)
    fd.add_argument('--step-min', type=float, default=None)
    fd.add_argument('--n-min', type=int, default=None)
    fd.add_argument('--n-max', type=int, default=None)
    fd.add_argument('--sigma', default=None, help=u'native,poisson,empirical,none')
    fd.add_argument('--capability', default=None, help=u'需具备的能力（逗号分隔，全部满足）')
    fd.add_argument('--forbid', default=None, help=u'该能力被禁用')
    fd.add_argument('--diag', default=None, help=u'诊断代码')
    fd.add_argument('--cond', action='append', default=None,
                    help=u'条件：key=value / key~value / key!=value / key?（可多次）')
    fd.add_argument('--cond-source', default=None,
                    help=u'限定条件来源：header,meta,manual（默认不限）')
    fd.add_argument('--anno', action='append', default=None,
                    help=u'人工补录：key=value / key~value / key!=value / key?')
    fd.add_argument('--anno-missing', default=None, metavar=u'键',
                    help=u'该补录字段尚未登记（找"还没填样品"的数据）')
    fd.add_argument('--peak', type=float, default=None, help=u'峰位（需先 index peaks）')
    fd.add_argument('--peak-tol', type=float, default=0.3)
    fd.add_argument('--text', default=None, help=u'文件头注释包含的文本')
    fd.add_argument('--path-prefix', default=None)
    fd.add_argument('--size-min', type=int, default=None)
    fd.add_argument('--size-max', type=int, default=None)
    fd.add_argument('--all', action='store_true', help=u'含派生件与未解析文件')
    fd.add_argument('--derived', action='store_true', help=u'只看派生件')
    fd.add_argument('--unparsed', action='store_true', help=u'只看未解析（F4 仅存档）')
    fd.add_argument('--primary', action='store_true', help=u'只看主数据')
    fd.add_argument('--order', default='path',
                    choices=['path', 'axis_min', 'axis_max', 'n', 'size', 'time'])
    fd.add_argument('--limit', type=int, default=None)
    fd.add_argument('--show', type=int, default=20)
    fd.add_argument('--json', default=None)
    fd.add_argument('--files', default=None, help=u'写出路径清单（供 batch @file 使用）')
    fd.add_argument('--quiet', action='store_true')

    # 指标清单从 trend.METRICS 取，不在这里另抄一份：加一个指标只改一处，
    # 否则 --y 的 choices 与趋势层认的指标会分叉，而分叉表现为"参数能用但没数"。
    from .trend import METRICS as _TREND_METRICS
    tr = sub.add_parser('trend', help=u'趋势曲线：同一峰沿一个条件的变化（需先 index peaks）')
    tr.add_argument('--db', default=DEFAULT_DB)
    tr.add_argument('--x-from', default='cond', choices=['cond', 'measure'],
                    help=u'x 取条件键（cond，默认）还是宽表列名（measure）')
    tr.add_argument('--x-key', default=None, help=u'条件键名（--x-from cond 时必填）')
    tr.add_argument('--peak', type=float, required=True, help=u'目标峰位（nm）')
    tr.add_argument('--tol', type=float, default=0.5, help=u'峰位匹配窗口 ±nm（默认 0.5）')
    tr.add_argument('--y', dest='metric', default='height',
                    choices=list(_TREND_METRICS),
                    help=u'纵轴：' + u' / '.join(
                        u'%s（%s）' % (k, _TREND_METRICS[k]['label'])
                        for k in _TREND_METRICS))
    tr.add_argument('--measure', default=None, help=u'只取某条曲线的峰（曲线名）')
    tr.add_argument('--series', default=None, help=u'再按某条件分组，一条曲线一组')
    tr.add_argument('--x-tol', type=float, default=0.0,
                    help=u'视为同一条件的 x 容差（默认 0：解析后相等才算同一点）')
    tr.add_argument('--x-err', default=None,
                    help=u'x 误差：绝对值，或百分比（如 1%%）')
    tr.add_argument('--xlabel', default=None)
    tr.add_argument('--ylabel', default=None)
    tr.add_argument('--title', default=None)
    tr.add_argument('--out', default=None, help=u'输出目录（默认 trend_<时间戳>）')
    tr.add_argument('--plot-style', default=None)
    tr.add_argument('--plot-style-dir', default=None)
    tr.add_argument('--strict', action='store_true',
                    help=u'有对象被排除时返回非零（脚本里用）')
    tr.add_argument('--json', default=None, help=u'把摘要写成 JSON')
    tr.add_argument('--quiet', action='store_true')

    args = ap.parse_args(argv)
    if args.cmd == 'trend':
        return _trend(args)
    if args.cmd == 'index':
        return _index(args)
    if args.cmd == 'find':
        return _find(args)
    if args.cmd == 'rules':
        print(json.dumps(RULES, ensure_ascii=False, indent=1))
        return 0
    if args.cmd == 'operators':
        from .operators import operator_catalog
        reg = Registry(plugin_dirs=args.plugin_dir)
        print(json.dumps(operator_catalog(reg), ensure_ascii=False, indent=1))
        # 插件加载失败是静默少算子，必须在这里说出来（stdout 保持纯 JSON）
        for e in reg.plugin_errors:
            print(u'[插件未加载] %s: %s' % (e['file'], e['error']), file=sys.stderr)
        return 0
    if args.cmd == 'plugins':
        reg = Registry(plugin_dirs=args.plugin_dir)
        rep = reg.plugins_report()
        if args.json:
            with open(args.json, 'w', encoding='utf-8') as f:
                json.dump(rep, f, ensure_ascii=False, indent=1)
        print(json.dumps(rep, ensure_ascii=False, indent=1))
        return 0 if rep['ok'] else 1
    if args.cmd == 'recipes':
        reg = Registry()
        print(json.dumps([{'name': r.name, 'version': r.version,
                           'description': getattr(r, 'description', ''),
                           'steps': [s['op'] for s in r.steps]}
                          for r in reg.recipes], ensure_ascii=False, indent=1))
        return 0
    if args.cmd == 'styles':
        from . import plot_styles
        styles, problems = plot_styles.load(args.plot_style_dir)
        rows = plot_styles.catalog(styles)
        if args.json:
            with open(args.json, 'w', encoding='utf-8') as f:
                json.dump({'default': plot_styles.DEFAULT, 'styles': rows,
                           'problems': problems}, f, ensure_ascii=False, indent=1)
        print(json.dumps({'default': plot_styles.DEFAULT, 'styles': rows},
                         ensure_ascii=False, indent=1))
        # 样式文件有问题必须说出来：否则会"安静地用内置默认值出图"
        for p in problems:
            print(u'[样式%s] %s' % (u'错误' if p['level'] == 'error' else u'警告',
                                    p['message']), file=sys.stderr)
        return 0 if not any(p['level'] == 'error' for p in problems) else 1
    if args.cmd == 'darks':
        return _darks(args)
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
                # 一个文件可能产出多条谱（宽表）：逐条列出，不合并
                for obj in p.import_paths(path):
                    rows.append({
                        'path': os.path.basename(path),
                        'column': (obj.measures[0].name if obj.measures else None),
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
