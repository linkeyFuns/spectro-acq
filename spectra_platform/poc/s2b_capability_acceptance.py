# -*- coding: utf-8 -*-
"""S2b 能力协商与算子前置拒绝验收（只读真实文件）。

验证四件事，全部用现场真实文件：
  1. 能力标注器把文件头里的自由文本升级为结构化的\"被禁能力\"；
  2. 算子前置拒绝：被禁能力 → FORBIDDEN_BY_LIMITATION（带理由与证据）；
  3. 缺能力 → MISSING_CAPABILITY（不是同一条诊断，不混为一谈）；
  4. 配方 preflight 在**执行任何算子之前**给出计划级结论；BatchRunner 区分
     blocked / failed；派生对象继承被禁能力；原始文件字节不变。

参考算子（ref.*）不属于内置算子：平台不预置寿命拟合或跨段积分算法，
这里只用一个声明了 contracts 的第三方算子来验证闸门本身。
"""
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
if PLATFORM not in sys.path:
    sys.path.insert(0, PLATFORM)

from spectra_core import Pipeline                                   # noqa: E402
from spectra_core.operators import Operator, OperatorError, Recipe  # noqa: E402
from spectra_core.operators.contract import BatchRunner             # noqa: E402
from spectra_core.operators import builtin_operators                # noqa: E402

ROOT = os.path.dirname(PLATFORM)
SNAP = os.path.join(ROOT, '现场验证_SR430快照')
FILES = {
    'G01': os.path.join(SNAP, 'spectrum_200-1000nm_step0.1nm_grAuto_bwth14_20261022112443.csv'),
    'G03': os.path.join(SNAP, 'timescan_20261008_132847_ts132836.csv'),
    'G04': os.path.join(SNAP, 'discscan_dclv-0.006to0.004V_step0.001V_nrec3_aborted_20261029104716.csv'),
    'G07': os.path.join(SNAP, 'baseline_200-1000nm_standard_stitched_20261022.csv'),
}


class LifetimeFit(Operator):
    """参考第三方算子：寿命拟合。算法不在平台内置范围，本类只声明契约。"""

    id = 'ref.lifetime_fit'
    version = '1'
    requires = ('time_axis',)
    forbids = ('lifetime_conclusion',)
    params = {'window': 10}

    def apply(self, obj, window=10):
        raise AssertionError(u'前置检查未拦住，算子被执行了')      # pragma: no cover


class StitchIntegral(Operator):
    """参考第三方算子：跨段积分。跨光栅台阶上积分在物理上不成立。"""

    id = 'ref.stitch_integral'
    version = '1'
    requires = ('wavelength_axis', 'quantitative_intensity')
    forbids = ('continuous_spectrum',)
    params = {'lo_nm': 0.0, 'hi_nm': 0.0}

    def apply(self, obj, lo_nm=0.0, hi_nm=0.0):
        raise AssertionError(u'前置检查未拦住，算子被执行了')      # pragma: no cover


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    before = {k: sha(p) for k, p in FILES.items()}
    checks = {}

    pipe = Pipeline()
    objs = {}
    for k, p in FILES.items():
        objs[k], _ = pipe.import_file(p)

    # ---- 1. 能力标注（来自真实文件头） ----
    ann = {}
    for k, o in objs.items():
        ann[k] = {
            'fidelity': o.quality.fidelity,
            'capabilities': list(o.capabilities),
            'forbidden': [{'capability': f['capability'],
                           'evidence': f['evidence'],
                           'source': f['source']} for f in o.quality.forbidden],
            'segments': (o.extensions.get('segments') or {}).get('count'),
            'codes': sorted({d['code'] for d in o.diagnostics}),
        }
    checks['G01_forbids_continuum'] = (
        any(f['capability'] == 'continuous_spectrum' for f in objs['G01'].quality.forbidden)
        and ann['G01']['segments'] == 2)
    checks['G03_forbids_lifetime'] = any(
        f['capability'] == 'lifetime_conclusion' for f in objs['G03'].quality.forbidden)
    checks['G04_forbids_lifetime_by_header'] = any(
        f['capability'] == 'lifetime_conclusion' for f in objs['G04'].quality.forbidden)
    checks['G07_no_false_positive'] = not objs['G07'].quality.forbidden
    checks['capability_forbidden_diag'] = all(
        'CAPABILITY_FORBIDDEN' in ann[k]['codes'] for k in ('G01', 'G03', 'G04'))

    # ---- 2. 被禁能力 → FORBIDDEN_BY_LIMITATION ----
    reg = dict(builtin_operators())
    reg.update({LifetimeFit.id: LifetimeFit(), StitchIntegral.id: StitchIntegral()})

    def expect_block(obj, op_id, code, **params):
        try:
            reg[op_id].run(obj, **params)
        except OperatorError as e:
            return {'blocked': True, 'code': e.code, 'message': str(e),
                    'detail': e.detail,
                    'code_ok': e.code == code}
        return {'blocked': False, 'code': None, 'code_ok': False}

    life = expect_block(objs['G03'], 'ref.lifetime_fit', 'FORBIDDEN_BY_LIMITATION')
    checks['lifetime_gate_blocks'] = life['blocked'] and life['code_ok']
    checks['lifetime_gate_names_reason'] = bool(
        life['blocked'] and life['detail'].get('reason')
        and life['detail'].get('source') == 'rule:mode_b_no_time_zero@1')

    st = expect_block(objs['G01'], 'ref.stitch_integral', 'FORBIDDEN_BY_LIMITATION',
                      lo_nm=200.0, hi_nm=1000.0)
    checks['continuous_gate_blocks'] = st['blocked'] and st['code_ok']
    checks['continuous_gate_evidence'] = bool(
        st['blocked'] and 'segment_count=2' == st['detail'].get('evidence'))

    # ---- 3. 缺能力 → MISSING_CAPABILITY（与上面不是一条诊断） ----
    ref = json.load(open(os.path.join(PLATFORM, 'reference',
                                      'lines_ar_al_n_20261112.json'), encoding='utf-8'))
    ident_params = {'reference': ref['lines'], 'offset_nm': 0.226,
                    'window_nm': 0.20, 'group_window_nm': 0.25}
    miss = expect_block(objs['G04'], 'peaks.identify', 'MISSING_CAPABILITY', **ident_params)
    checks['missing_capability_blocks'] = miss['blocked'] and miss['code_ok']
    checks['missing_capability_names_field'] = bool(
        miss['blocked'] and 'wavelength_axis' in miss['detail'].get('missing', []))

    # 对照：同一算子在同一参考库下对真光谱必须放行
    ok_obj = reg['peaks.identify'].run(objs['G01'], **ident_params)
    checks['control_spectrum_allowed'] = len(ok_obj.extensions.get('identification', [])) > 0
    checks['derived_keeps_forbidden'] = any(
        f['capability'] == 'continuous_spectrum' for f in ok_obj.quality.forbidden)
    checks['derived_keeps_capabilities'] = 'peak_identification' in ok_obj.capabilities

    # ---- 4. preflight：执行前给结论；批量区分 blocked / failed ----
    rec = Recipe('s2b_probe', [('clean.baseline_median', {'half_width_nm': 1.5}),
                               ('peaks.identify', ident_params),
                               ('ref.lifetime_fit', {'window': 10})])
    plan = rec.preflight(objs['G03'], reg)
    checks['preflight_stops_at_step'] = (
        [r['ok'] for r in plan] == [True, False]
        and plan[1]['code'] == 'MISSING_CAPABILITY'
        and plan[1]['index'] == 1)
    plan2 = rec.preflight(objs['G01'], reg)
    checks['preflight_reaches_forbidden_step'] = (
        [r['ok'] for r in plan2] == [True, True, False]
        and plan2[2]['code'] == 'FORBIDDEN_BY_LIMITATION')
    try:
        rec.run(objs['G03'], reg)
        raised = False
    except OperatorError as e:
        raised = (e.code == 'MISSING_CAPABILITY'
                  and e.detail.get('step') == 1)
    checks['recipe_run_fails_before_execute'] = raised

    batch_rec = Recipe('s2b_batch', [('clean.baseline_median', {'half_width_nm': 1.5}),
                                     ('peaks.identify', ident_params)])
    batch = BatchRunner(reg).run(batch_rec, [objs['G01'], objs['G04'], objs['G03']])
    status = [b['status'] for b in batch]
    checks['batch_marks_blocked'] = (status == ['ok', 'blocked', 'blocked'])
    checks['batch_records_step_and_code'] = all(
        b.get('code') == 'MISSING_CAPABILITY' and b.get('step') == 1
        for b in batch[1:])
    checks['batch_idempotent_reuse'] = (
        BatchRunner(reg).run(batch_rec, [objs['G01'], objs['G01']])[1]['status'] == 'cached')

    # ---- 5. 原始文件字节不变 ----
    after = {k: sha(p) for k, p in FILES.items()}
    checks['raw_unchanged'] = before == after

    result = {
        'checks': checks,
        'all_passed': all(checks.values()),
        'annotation': ann,
        'gates': {'lifetime': life, 'continuous': st, 'missing': miss},
        'preflight_g01': plan2,
        'batch_status': status,
        'hashes': {'before': before, 'after': after},
    }
    out = os.path.join(HERE, 's2b_capability_result.json')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    for k, v in checks.items():
        print('%-34s %s' % (k, 'PASS' if v else 'FAIL'))
    print('-' * 46)
    print('all_passed =', result['all_passed'])
    return 0 if result['all_passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
