# -*- coding: utf-8 -*-
"""S1 验收：黄金样本 G01-G09 只读导入 + 前后哈希断言。

对应评估 §8 S1 验收标准：A 组前 9 条期望全中；原始哈希一致。
期望值取自《黄金样本集 v1》（含 21:25 定案后的 G02/G03 F0）。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
ROOT = os.path.dirname(PLATFORM)
if PLATFORM not in sys.path:
    sys.path.insert(0, PLATFORM)

from spectra_core.pipeline import Pipeline                    # noqa: E402
from spectra_core.registry import Registry                    # noqa: E402
from poc2_import_probe import snapshot, digest_of              # noqa: E402

SNAP = u'现场验证_SR430快照/'
SAMPLES = [
    ('G01', 'spectrum_200-1000nm_step0.1nm_grAuto_bwth14_20261022112443.csv', 'F0', 'native'),
    ('G02', 'spectrum_20260923_1932_hwtest.csv', 'F0', 'rebuilt'),
    ('G03', 'timescan_20261008_132847_ts132836.csv', 'F0', 'rebuilt'),
    ('G04', 'discscan_dclv-0.006to0.004V_step0.001V_nrec3_aborted_20261029104716.csv', 'F1', 'rebuilt'),
    ('G05', 'discscan_dclv-0.006to0.004V_step0.001V_nrec3_fail1_20261029104746.csv', 'F1', 'rebuilt'),
    ('G06', 'aba_20260923_1013.csv', 'F2', 'none'),
    ('G07', 'baseline_200-1000nm_standard_stitched_20261022.csv', 'F1', 'none'),
    ('G08', 'dark_2A_HVoff_20260921_1434.csv', 'F2', 'none'),
    ('G09', 'spectrum_300-500nm_step1nm_bwth14_20261111102444.meta.json', 'F0', 'none'),
]


def main():
    with open(os.path.join(HERE, 'poc2_snapshot_before.json'),
              'r', encoding='utf-8') as f:
        baseline = json.load(f)
    d_before = baseline['digest']
    before = baseline['files']

    pipe = Pipeline(registry=Registry())
    rows = []
    for sid, rel, expect_f, expect_sigma in SAMPLES:
        path = os.path.join(ROOT, SNAP + rel)
        if not os.path.isfile(path):
            rows.append({'id': sid, 'error': 'missing file'})
            continue
        obj, _store = pipe.import_file(path)
        rows.append({
            'id': sid,
            'expect_fidelity': expect_f,
            'observed_fidelity': obj.quality.fidelity,
            'match': obj.quality.fidelity == expect_f,
            'expect_sigma': expect_sigma,
            'observed_sigma': obj.quality.sigma_origin,
            'sigma_match': obj.quality.sigma_origin == expect_sigma,
            'axes': [a.name for a in obj.axes],
            'measures': [m.name for m in obj.measures],
            'diagnostics': [d['code'] for d in obj.diagnostics],
        })

    after = snapshot()
    d_after = digest_of(after)
    changed = [r for r in sorted(set(before) | set(after))
               if before.get(r) != after.get(r)]

    out = {
        'status': 'ok',
        'poc': 'S1 acceptance (G01-G09)',
        'hash': {'digest_before': d_before, 'digest_after': d_after,
                 'identical': d_before == d_after and not changed,
                 'changed_files': changed},
        'registry': pipe.registry.summary(),
        'store': pipe.store.summary(),
        'samples': rows,
        'matched': sum(1 for r in rows if r.get('match')),
        'sigma_matched': sum(1 for r in rows if r.get('sigma_match')),
        'total': len(SAMPLES),
    }
    with open(os.path.join(HERE, 's1_acceptance_result.json'), 'w',
              encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({
        'matched': out['matched'], 'sigma_matched': out['sigma_matched'],
        'total': out['total'], 'hash_identical': out['hash']['identical'],
        'rows': [{k: r[k] for k in ('id', 'expect_fidelity',
                                    'observed_fidelity', 'match',
                                    'observed_sigma', 'sigma_match')}
                 for r in rows],
    }, ensure_ascii=False))


if __name__ == '__main__':
    main()
