# -*- coding: utf-8 -*-
"""批量调度：把\"一堆文件\"处理成\"一份可交代的账\"。

三条设计约束（都是踩过的坑）：

1. **分组而不是一个失败数**。`ok / skipped / duplicate / unsupported / blocked /
   failed` 六类分开报。把\"没有解析器\"和\"数值算崩了\"混成一个 `failed` 会让
   人永远查不到真问题——前者补模板就好，后者是 bug。
2. **断点续跑的键是内容哈希 + 配方签名**，不是文件名或序号。改名、挪目录、
   换顺序都不该触发重跑；反之配方参数一改就必须重跑，否则会拿旧产物当新结果。
3. **单个文件出错绝不中断整批**。批处理的价值就在于\"跑一千个，坏三个，剩下
   九百九十七个照常出结果\"，并且那三个能被点名。
"""
import concurrent.futures
import hashlib
import json
import os
import shutil
import threading
import time

from . import darks
from .model import sha256_file
from .process import process_file, unique_stem

SCHEMA = 'spectra-batch/1'
STATE_NAME = '_batch_state.json'
RESULT_NAME = 'batch_result.json'
REPORT_NAME = 'batch_report.md'
ISSUES_NAME = 'batch_issues.csv'

GROUP_ORDER = ['ok', 'skipped', 'duplicate', 'unsupported', 'blocked', 'failed']
GROUP_LABEL = {
    'ok': u'已产出',
    'skipped': u'已存在（断点续跑跳过）',
    'duplicate': u'重复内容（同哈希，只算一份）',
    'unsupported': u'仅存档（无解析器）',
    'blocked': u'被前置检查拦下',
    'failed': u'真错误',
}
#: 只有这两类算\"运行故障\"；其余是数据属性，不该让退出码变成失败
FATAL = {'failed'}


def recipe_signature(recipe, registry):
    """配方签名 = 配方名/版本 + 每步算子版本与参数。

    用途有二：断点续跑判\"配方有没有变\"，以及同一批结果能否互相比较。
    """
    payload = {
        'recipe': recipe.name, 'version': recipe.version,
        'steps': [{'op': s['op'], 'version': registry[s['op']].version,
                   'params': s['params']} for s in recipe.steps],
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


def _atomic_write_json(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _load_state(path):
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data.get('items') or {}
    except (OSError, ValueError):
        return {}


def _outputs_intact(outputs):
    """产物还在、且没被改过（sha256 一致）才算可跳过。"""
    for item in outputs or []:
        path = item.get('path') if isinstance(item, dict) else item
        if not path or not os.path.isfile(path):
            return False
        if isinstance(item, dict):
            if os.path.getsize(path) != item.get('size'):
                return False
            if sha256_file(path) != item.get('sha256'):
                return False
    return True


def _snapshot_outputs(paths):
    out = []
    for p in paths:
        if os.path.isfile(p):
            out.append({'path': p, 'size': os.path.getsize(p),
                        'sha256': sha256_file(p)})
    return out


def _write_issues(path, rows):
    """未产出清单：非 ok 全部列出（含 duplicate），按状态可筛。"""
    import csv
    bad = [r for r in rows if r['status'] != 'ok']
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['path', 'column', 'status', 'code', 'message', 'object_id'])
        for r in bad:
            w.writerow([r['path'], r.get('label') or '', r['status'],
                        r.get('code') or '',
                        (r.get('message') or '').replace('\n', ' '),
                        r.get('object_id') or ''])
    return path


def _write_report(path, ctx, rows, summary):
    by = {k: [r for r in rows if r['status'] == k] for k in GROUP_ORDER}
    lines = [u'# 批处理报告 · %s' % ctx['recipe'], '']
    lines += [u'- 输出目录：`%s`' % ctx['out'],
              u'- 配方签名：`%s`（同签名同输入必然逐值一致）' % ctx['sig'][:16],
              u'- 并发：%d；断点续跑：%s' % (ctx['workers'],
                                            u'开' if ctx['resume'] else u'关'),
              u'- 用时：%.1f s' % summary['elapsed_s'],
              u'- 输入文件数：%d（去重后 %d 份内容）'
              % (summary['total'], summary['unique'])]
    if summary.get('objects') and summary['objects'] != summary['total']:
        # 一个文件里多条谱时必须显式说清楚，否则"8 个文件 64 行结果"看起来像重复
        lines.append(u'- 谱数：%d（宽表一个文件并排多条，逐谱独立产出）'
                     % summary['objects'])
    if summary.get('darks_excluded'):
        # 排除是"少处理了文件"，必须显式记账；否则报告看起来一切正常。
        lines.append(u'- 暗谱伴随件：%d 个已从样品列表排除（`a_dark.csv` 有对应 '
                     u'`a.csv` 时视为前者的暗谱；`--include-darks` 可改）'
                     % summary['darks_excluded'])
    lines += ['', u'## 分组', '', u'| 分组 | 数量 | 含义 |', '| --- | --- | --- |']
    for k in GROUP_ORDER:
        lines.append(u'| %s | %d | %s |' % (k, len(by[k]), GROUP_LABEL[k]))
    lines += ['', u'## 逐条', '',
              u'| 文件 | 分组 | 保真度 | 说明 |', '| --- | --- | --- | --- |']
    for r in rows:
        note = r.get('message') or ''
        if r['status'] == 'ok':
            note = u'%d 个产物' % len(r.get('outputs') or [])
        elif r['status'] == 'duplicate':
            note = u'与 `%s` 同内容' % (r.get('dup_of') or '')
        elif r['status'] == 'skipped':
            note = u'产物已存在且未改动'
        name = os.path.basename(r['path'])
        if r.get('label'):
            name = u'%s · %s' % (name, r['label'])
        lines.append(u'| %s | %s | %s | %s |' % (
            _md(name), r['status'],
            r.get('fidelity') or '-', _md(note)[:120]))
    if by['failed'] or by['blocked']:
        lines += ['', u'## 未产出清单（按原因）', '']
        for k in ('failed', 'blocked', 'unsupported'):
            for r in by[k]:
                lines.append(u'- **%s** `%s` — %s%s' % (
                    k, _md(os.path.basename(r['path'])), _md(r.get('message') or ''),
                    (u'（%s）' % r['code']) if r.get('code') else ''))
    lines += ['', u'## 口径说明', '',
              u'- `unsupported` 与 `blocked` **不是运行故障**：前者缺解析器（可补模板后'
              u'升级重解析），后者数据本身不支持该结论（能力被禁用或缺前置）。',
              u'- `duplicate` 按内容哈希判定，与文件名无关。',
              u'- 除当前目录外，输入文件未被修改。']
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return path


def _md(text):
    return str(text).replace('|', '\\|')


def run_batch(paths, out, recipe_name, registry, workers=1, plot=True,
              resume=True, measure=None, plot_style=None, dark=None,
              include_darks=False, should_stop=None):
    """扫描 → 去重 → 断点续跑判定 → 并发处理 → 汇总落盘。

    should_stop：可选回调，返回 True 时**在文件边界**停止（当前文件跑完为止），
    未开始的条目标 `cancelled` 并在 `summary['stopped']` 记账。给界面用的协作式
    中止；CLI 不传，行为与以前完全一致。为什么不做成"立即停"：一个文件内部
    没有可安全中断的点，硬杀线程会留下半截产物。
    """
    from .registry import Registry
    registry = registry or Registry()
    recipe = registry.recipe(recipe_name)          # 不存在则 KeyError，由调用方处理
    os.makedirs(out, exist_ok=True)

    t0 = time.time()
    sig = recipe_signature(recipe, registry)
    psig = registry.parser_signature()
    state_path = os.path.join(out, STATE_NAME)
    state = _load_state(state_path)

    # 1) 展开输入并算内容哈希（此时还谈不上\"解析\"，只是认字节）
    files = _ordered_files(paths)
    # 伴随暗谱不是样品：`a.csv` 与 `a_dark.csv` 同在一个目录时，后者是前者的
    # 输入而不是又一个待处理的谱。只在"对应样品确实存在"时才排除，且排除
    # 数量写进报告——少处理一个文件必须能被看见，不能靠猜。
    darks_found = []
    if not include_darks:
        named = [p for p in paths if os.path.isfile(p)]
        files, darks_found = darks.partition(files, keep=named)
    entries, seen = [], {}
    for path in files:
        try:
            sha = sha256_file(path)
        except OSError as e:
            entries.append({'path': path, 'status': 'failed', 'sha': None,
                            'code': type(e).__name__, 'message': str(e)})
            continue
        if sha in seen:
            entries.append({'path': path, 'status': 'duplicate', 'sha': sha,
                            'dup_of': seen[sha],
                            'message': u'与 %s 内容相同' % os.path.basename(seen[sha])})
            continue
        seen[sha] = path
        entries.append({'path': path, 'status': 'pending', 'sha': sha})

    # 2) 断点续跑：配方签名与解析指纹都没变时跳过
    #    - ok：产物还在且未被改动
    #    - unsupported：确实无解析器（补了模板 → psig 变 → 自动重试）
    todo = []
    for e in entries:
        if e['status'] != 'pending':
            continue
        done = state.get(e['sha'])
        reusable = (resume and done and done.get('sig') == sig
                    and done.get('psig') == psig)
        if reusable and done.get('status') == 'ok' and _outputs_intact(done.get('outputs')):
            e.update(status='skipped', fidelity=done.get('fidelity'),
                     outputs=[o['path'] if isinstance(o, dict) else o
                              for o in done.get('outputs') or []],
                     object_id=done.get('object_id'),
                     labels=done.get('labels') or [],
                     recipe_identity=done.get('recipe_identity'))
            continue
        if reusable and done.get('status') == 'unsupported':
            e.update(status='skipped', fidelity='F4',
                     object_id=done.get('object_id'),
                     labels=done.get('labels') or [],
                     message=done.get('message'))
            continue
        todo.append(e)

    # 3) 处理：每个任务独立 Pipeline（ObjectStore 不共享），Registry 只读共享
    render_lock = threading.Lock() if (plot and workers > 1) else None
    lock = threading.Lock()

    def work(entry):
        pipeline = _new_pipeline(registry)
        stem = unique_stem(entry['path'], entry['sha'], out)
        results = process_file(entry['path'], recipe, registry, out, stem=stem,
                               plot=plot, measure=measure, pipeline=pipeline,
                               render_lock=render_lock, plot_style=plot_style,
                               dark=dark)
        entry['results'] = results
        # 文件级分组取"最坏"的那个谱：只要有谱没产出，这个文件就不算跑完。
        # 逐谱明细完整留在 results 里，报告与清单都按谱列出。
        statuses = [r['status'] for r in results]
        entry['status'] = next((s for s in ('failed', 'blocked', 'unsupported', 'ok')
                                if s in statuses), 'failed')
        first_bad = next((r for r in results if r['status'] != 'ok'), None)
        if results:
            entry['fidelity'] = results[0].get('fidelity')
            entry['object_id'] = results[0].get('object_id')
            entry['recipe_identity'] = results[0].get('recipe_identity')
        if first_bad:
            entry['code'] = first_bad.get('code')
            entry['message'] = first_bad.get('message')
        entry['outputs'] = _snapshot_outputs(
            [o for r in results for o in (r.get('outputs') or [])])
        if entry['status'] in ('ok', 'unsupported'):
            with lock:
                state[entry['sha']] = {
                    'path': entry['path'], 'sig': sig, 'psig': psig,
                    'status': entry['status'],
                    'fidelity': entry.get('fidelity'),
                    'object_id': entry.get('object_id'),
                    'message': entry.get('message'),
                    'recipe_identity': entry.get('recipe_identity'),
                    'n_objects': len(results),
                    'labels': [r.get('label') for r in results],
                    'outputs': entry['outputs'],
                }
                _atomic_write_json(state_path, {'schema': SCHEMA, 'sig': sig,
                                                'psig': psig, 'items': state})
        return entry

    stopped = False
    if workers <= 1:
        for i, e in enumerate(todo):
            if should_stop is not None and should_stop():
                stopped = True
                for rest in todo[i:]:
                    rest.update(status='cancelled',
                                message=u'用户中止（尚未开始）')
                break
            work(e)
            print(u'[%s] %s' % (e['status'], os.path.basename(e['path'])))
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {}
            for e in todo:
                # 只有还没提交的能撤；已经在跑的那些照常跑完（文件是原子单位）
                if should_stop is not None and should_stop():
                    stopped = True
                    e.update(status='cancelled', message=u'用户中止（尚未开始）')
                    continue
                futures[pool.submit(work, e)] = e
            for fut in concurrent.futures.as_completed(futures):
                e = futures[fut]
                try:
                    fut.result()
                except Exception as exc:            # noqa: BLE001
                    e.update(status='failed', code=type(exc).__name__,
                             message=str(exc))
                print(u'[%s] %s' % (e['status'], os.path.basename(e['path'])))

    # 4) 汇总（按输入顺序，不按完成顺序——报告要可复现）
    rows = []
    for e in entries:
        detail = e.get('results') or []
        if not detail:
            # 断点续跑跳过时没有 results：按上次记录的列名展开，保证"谱数"
            # 在两次运行之间一致——否则第一次 ok=3、第二次 skipped=1，
            # 看起来像丢了两条谱。
            labels = e.get('labels') or []
            for lb in (labels or [None]):
                rows.append({'path': e['path'], 'status': e['status'],
                             'code': e.get('code'), 'message': e.get('message'),
                             'fidelity': e.get('fidelity'), 'label': lb,
                             'outputs': e.get('outputs') or [],
                             'object_id': e.get('object_id'),
                             'dup_of': e.get('dup_of'),
                             'recipe_identity': e.get('recipe_identity')})
            continue
        for r in detail:
            rows.append({'path': e['path'], 'status': r['status'],
                         'code': r.get('code'), 'message': r.get('message'),
                         'fidelity': r.get('fidelity'), 'label': r.get('label'),
                         'outputs': r.get('outputs') or [],
                         'object_id': r.get('object_id'), 'dup_of': None,
                         'recipe_identity': r.get('recipe_identity')})
    summary = {'total': len(entries), 'unique': len(seen),
               'objects': len(rows),
               'recipe': recipe.name, 'sig': sig,
               'workers': workers, 'elapsed_s': round(time.time() - t0, 2),
               'darks_excluded': len(darks_found)}
    for k in GROUP_ORDER:
        summary[k] = sum(1 for r in rows if r['status'] == k)
    if stopped:
        # 中止是"少处理了文件"，必须显式记账；否则报告看起来像跑完了
        summary['stopped'] = True
    ctx = {'recipe': recipe.name, 'out': os.path.abspath(out),
           'sig': sig, 'workers': workers, 'resume': resume}

    files = {'state': state_path,
             'result': os.path.join(out, RESULT_NAME),
             'report': os.path.join(out, REPORT_NAME),
             'issues': os.path.join(out, ISSUES_NAME)}
    _atomic_write_json(files['result'],
                       {'schema': SCHEMA, 'summary': summary, 'rows': [
                           {k: (v if k != 'outputs' else
                                [os.path.basename(o['path'] if isinstance(o, dict) else o)
                                 for o in v])
                            for k, v in r.items()} for r in rows]})
    _write_report(files['report'], ctx, rows, summary)
    _write_issues(files['issues'], rows)
    return {'summary': summary, 'files': files, 'rows': rows}


def _ordered_files(paths):
    """稳定顺序：路径排序。并发下报告与状态文件因此可复现。

    文件枚举与 run/import/index 共用同一实现：`@清单.txt` 在三条入口行为一致，
    检索结果才能直接当批处理输入用。
    """
    from .index import iter_files
    return iter_files(paths)


def _new_pipeline(registry):
    from .pipeline import Pipeline
    return Pipeline(registry=registry)
