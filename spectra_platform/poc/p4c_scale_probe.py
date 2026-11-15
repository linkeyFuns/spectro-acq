# -*- coding: utf-8 -*-
"""P4 规模探针：万级文件下的建库、增量、检索、校验、补录、备份恢复。

生成本地合成数据，不改动任何真实目录。输出一份 JSON 与一段人读摘要。

判据（不达标不是"慢"，而是"不可用"）：
- 全量建库 10000 文件 < 300 s
- 增量（无变化）< 5 s
- 单次检索（条件/轴/峰位）中位 < 1 s
- check 不哈希 < 20 s
- 补录重放 1000 条 < 20 s
"""
import json
import os
import shutil
import statistics
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
if PLATFORM not in sys.path:
    sys.path.insert(0, PLATFORM)

from spectra_core.index import Index, iter_files, restore          # noqa: E402
from spectra_core.query import Criteria                            # noqa: E402

N_FILES = int(os.environ.get('SCALE_N', '10000'))
N_POINTS = 150


def build_fixture(root, n):
    """造 n 个互不相同的合成谱。每个都有 KV 头，条件表才有量。"""
    os.makedirs(root, exist_ok=True)
    t0 = time.time()
    for i in range(n):
        sub = os.path.join(root, 'm%02d' % (i % 40))
        if i < 40:
            os.makedirs(sub, exist_ok=True)
        lam0 = 200 + ((i * 37) % 900) * 0.5     # 打散，覆盖 200–725 nm
        hv = -800 - (i % 5) * 50
        rows = [
            '# synth run=%d BWTH=%d hv=%d gas=%s grating=%d'
            % (i, 4 + i % 5, hv, 'Ar' if i % 3 else 'N2', 1 + i % 2),
            'wavelength_nm,cps',
        ]
        rows += ['%.4f,%.3f' % (lam0 + k * 0.5,
                                100 + (i * 7 + k * 13) % 900 / 10.0)
                 for k in range(N_POINTS)]
        with open(os.path.join(sub, 's%05d.csv' % i), 'w',
                  encoding='utf-8', newline='\n') as f:
            f.write('\n'.join(rows) + '\n')
    return round(time.time() - t0, 2)


def timed(fn, *a, **kw):
    t0 = time.time()
    out = fn(*a, **kw)
    return out, round(time.time() - t0, 3)


def query_latency(idx, data_root, reps=3):
    cases = {
        'axis 600-700': Criteria(axis_quantity='wavelength', axis_min=600,
                                 axis_max=700),
        'cond hv=-900': Criteria(conditions=[('hv', '=', '-900')]),
        'cond gas=N2': Criteria(conditions=[('gas', '=', 'N2')]),
        'fidelity F0 + n>100': Criteria(fidelity=['F0'], n_min=100),
        'path prefix': Criteria(path_prefix=os.path.join(data_root, 'm0')),
        '组合': Criteria(axis_quantity='wavelength', axis_min=300,
                        axis_max=500, conditions=[('gas', '=', 'Ar')],
                        fidelity=['F0']),
    }
    out = {}
    for name, c in cases.items():
        ts, hits = [], None
        for _ in range(reps):
            (rows, sec) = timed(idx.search, c)
            hits = len(rows)
            ts.append(sec)
        out[name] = {'hits': hits, 'median_s': round(statistics.median(ts), 3)}
    return out


def main():
    root = os.path.join(tempfile.gettempdir(), 'p4_scale_%d' % N_FILES)
    if os.path.isdir(root):
        shutil.rmtree(root)
    data = os.path.join(root, 'data')
    db = os.path.join(root, 'scale.db')
    t_gen = build_fixture(data, N_FILES)
    print(u'生成 %d 个文件：%s s' % (N_FILES, t_gen))

    report = {'n_files': N_FILES, 'n_points': N_POINTS,
              'fixture_seconds': t_gen, 'db': db, 'checks': []}

    idx = Index(db)
    stat, sec = timed(idx.build, [data], incremental=False,
                      rules_path=os.path.join(PLATFORM, 'rules', 'index',
                                              'derived_default.json'))
    report['build'] = {'seconds': sec, 'objects': stat['objects'],
                       'files': stat['files'], 'errors': stat['errors'],
                       'conditions': stat['conditions'],
                       'db_bytes': stat['db_bytes']}
    print(u'全量建库：%.1f s / %d 对象 / %.1f MB'
          % (sec, stat['objects'], stat['db_bytes'] / 1048576.0))

    stat2, sec2 = timed(idx.build, [data])
    report['incremental'] = {'seconds': sec2, 'parsed': stat2['parsed'],
                             'skipped': stat2['skipped']}
    print(u'增量（无变化）：%.2f s（解析 %d，跳过 %d）'
          % (sec2, stat2['parsed'], stat2['skipped']))

    lat = query_latency(idx, data)
    report['queries'] = lat
    for k, v in lat.items():
        print(u'  检索 %-20s %6.3f s / %d 命中' % (k, v['median_s'], v['hits']))

    res, sec3 = timed(idx.check)
    report['check'] = {'seconds': sec3, 'summary': res['summary']}
    print(u'一致性检查（含哈希）：%.1f s（缺失 %d / 变更 %d）'
          % (sec3, res['summary']['missing'], res['summary']['changed']))

    res4, sec4 = timed(idx.check, hash_changed=False)
    report['check_nohash'] = {'seconds': sec4}

    # 补录：按批量写入（apply=False）+ 一次重放
    t0 = time.time()
    paths = [p for p in iter_files([data])][:1000]
    for i, p in enumerate(paths):
        idx.annotate(p, '样品', 'S%03d' % (i % 50), 'probe', apply=False)
    t_append = round(time.time() - t0, 2)
    ann, sec5 = timed(idx.apply_annotations)
    report['annotations'] = {'written': len(paths), 'append_seconds': t_append,
                             'replay_seconds': sec5, 'active': ann['active'],
                             'file_bytes': os.path.getsize(idx.ann_path)}
    print(u'补录 1000 条：追加 %.1f s / 重放 %.2f s / 文件 %.1f KB'
          % (t_append, sec5, os.path.getsize(idx.ann_path) / 1024.0))

    c = Criteria(anno=[('样品', '=', 'S007')])
    rows, sec6 = timed(idx.search, c)
    report['anno_query'] = {'seconds': sec6, 'hits': len(rows)}
    print(u'  按补录检索：%.3f s / %d 命中' % (sec6, len(rows)))

    bk = os.path.join(root, 'bk')
    man, sec7 = timed(idx.backup, bk, copy_db=False)
    report['backup_seconds'] = sec7
    idx.close()

    t0 = time.time()
    rep = restore(bk, db_path=os.path.join(root, 'rst.db'), overwrite=True)
    sec8 = round(time.time() - t0, 2)
    report['restore'] = {'seconds': sec8, 'ok': rep['ok'],
                         'rebuilt': rep['rebuild'],
                         'compare': rep['compare']}
    print(u'备份 %.2f s / 恢复 %.1f s（ok=%s）'
          % (sec7, sec8, rep['ok']))

    # 判定
    def add(name, ok, detail):
        report['checks'].append({'name': name, 'ok': bool(ok), 'detail': detail})

    add('全量建库 < 300 s', sec < 300, '%.1f s' % sec)
    add('增量（无变化）< 5 s', sec2 < 5, '%.2f s' % sec2)
    add('检索中位 < 1 s', max(v['median_s'] for v in lat.values()) < 1,
        'max %.3f s' % max(v['median_s'] for v in lat.values()))
    # 0 命中的"快"没有意义：判据必须同时要求每条查询真的检出东西
    empty = [k for k, v in lat.items() if v['hits'] == 0]
    add('每条检索都有命中', not empty,
        '全部有命中' if not empty else u'零命中：%s' % ', '.join(empty))
    add('check 不哈希 < 20 s', sec4 < 20, '%.1f s' % sec4)
    add('补录重放 1000 条 < 20 s', sec5 < 20, '%.2f s' % sec5)
    add('恢复后补录一条不少',
        rep['compare']['annotations']['after']
        == rep['compare']['annotations']['before'],
        '%s → %s' % (rep['compare']['annotations']['before'],
                     rep['compare']['annotations']['after']))
    add('恢复后对象数与备份一致',
        rep['compare']['objects']['after'] == rep['compare']['objects']['before'],
        '%s → %s' % (rep['compare']['objects']['before'],
                     rep['compare']['objects']['after']))

    out = os.path.join(HERE, 'p4c_result.json')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    n_ok = sum(1 for c in report['checks'] if c['ok'])
    print(u'\n判据 %d/%d 通过' % (n_ok, len(report['checks'])))
    for c in report['checks']:
        print(u'  [%s] %s  %s' % ('ok' if c['ok'] else 'FAIL',
                                  c['name'], c['detail']))
    print(u'结果：%s' % out)
    print(u'数据目录（可删）：%s' % root)
    return 0 if n_ok == len(report['checks']) else 1


if __name__ == '__main__':
    sys.exit(main())
