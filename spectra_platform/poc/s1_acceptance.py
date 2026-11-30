# -*- coding: utf-8 -*-
"""S1 验收：黄金样本 G01-G09 只读导入 + 本次运行前后哈希一致。

对应评估 §8 S1 验收标准：A 组前 9 条期望全中；导入过程不改动任何原始文件。
哈希口径是"本次运行前 vs 运行后"，不是"与某个历史快照一致"——现场实验
仍在往同一目录写数据，历史快照只反映"目录被写过"，不反映"谁写的"。
期望值取自《黄金样本集 v1》（含 21:25 定案后的 G02/G03 F0）。
"""
import json
import math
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
    ('G02', 'spectrum_20260923_1932_hwtest.csv', 'F0', 'poisson'),
    ('G03', 'timescan_20261008_132847_ts132836.csv', 'F0', 'poisson'),
    ('G04', 'discscan_dclv-0.006to0.004V_step0.001V_nrec3_aborted_20261029104716.csv', 'F1', 'poisson'),
    ('G05', 'discscan_dclv-0.006to0.004V_step0.001V_nrec3_fail1_20261029104746.csv', 'F1', 'poisson'),
    ('G06', 'aba_20260923_1013.csv', 'F2', 'none'),
    ('G07', 'baseline_200-1000nm_standard_stitched_20261022.csv', 'F1', 'none'),
    ('G08', 'dark_2A_HVoff_20260921_1434.csv', 'F2', 'none'),
    ('G09', 'spectrum_300-500nm_step1nm_bwth14_20261111102444.meta.json', 'F0', 'none'),
]


def _raw_cols(path, prefix='#'):
    """独立读原始表（不经过平台解析器），用于交叉验证 σ 数值。"""
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        lines = f.read().splitlines()
    data = [ln for ln in lines
            if ln.strip() and not ln.strip().startswith(prefix)]
    if not data:
        return {}
    header = [c.strip() for c in data[0].split(',')]
    cols = {h: [] for h in header}
    for ln in data[1:]:
        parts = [p.strip() for p in ln.split(',')]
        if len(parts) != len(header):
            continue
        for h, p in zip(header, parts):
            cols[h].append(p)
    return cols


def _sigma_max_rel_err(obj, cols):
    """把平台给的 σ 与「cps/√N」独立复算结果逐点比，返回最大相对误差。

    这是交叉验证而不是自证：复算式写在验收脚本里，与被测代码无关。
    没有 total_counts 列（或 σ 不是 poisson）时返回 None。
    """
    for m in obj.measures:
        if m.sigma_origin != 'poisson' or not m.sigma:
            continue
        vals = cols.get('cps') or cols.get(m.name)
        counts = cols.get('total_counts')
        if not vals or not counts:
            continue
        worst = 0.0
        for s, v, n in zip(m.sigma, vals, counts):
            try:
                fv, fn = float(v), float(n)
            except (TypeError, ValueError):
                continue
            if fn <= 0 or fv == 0:
                continue
            expect = fv / math.sqrt(fn)
            worst = max(worst, abs(s - expect) / abs(expect))
        return worst
    return None


def main():
    # 快照必须在本次运行里取两次，才能证明"导入过程是只读的"。
    # 原来跟 poc2_snapshot_before.json 比：那是 11-20 的目录指纹，而现场实验
    # 还在往同一目录写新文件，比出来必然 False —— 报的是"目录被外部进程写过"，
    # 不是"本次导入动了数据"，后者才是这条断言要验的东西。
    # 跨时点的数据完整性由 index check 负责（D1/D2 三类），它的基线长期维护。
    before = snapshot()
    d_before = digest_of(before)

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
            'sigma_max_rel_err': _sigma_max_rel_err(obj, _raw_cols(path)),
        })

    after = snapshot()
    d_after = digest_of(after)
    changed = [r for r in sorted(set(before) | set(after))
               if before.get(r) != after.get(r)]

    out = {
        'status': 'ok',
        'poc': 'S1 acceptance (G01-G09)',
        'hash': {'digest_before': d_before, 'digest_after': d_after,
                 'scope': 'this-run', 'files': len(before),
                 'identical': d_before == d_after and not changed,
                 'changed_files': changed},
        'registry': pipe.registry.summary(),
        'store': pipe.store.summary(),
        'samples': rows,
        'matched': sum(1 for r in rows if r.get('match')),
        'sigma_matched': sum(1 for r in rows if r.get('sigma_match')),
        'sigma_numeric_max_rel_err': max(
            [r['sigma_max_rel_err'] for r in rows
             if r.get('sigma_max_rel_err') is not None] or [None]) if any(
            r.get('sigma_max_rel_err') is not None for r in rows) else None,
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
