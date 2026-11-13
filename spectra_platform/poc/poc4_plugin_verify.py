# -*- coding: utf-8 -*-
"""PoC-4：新增探测器 + 适配器 + 列映射模板，核心零改动；F4 → F0 升级。

判据（评估 §7 PoC-4）：
  1. 未安装插件时，虚构格式落 F4 仅存档（零拒绝终点）；
  2. 安装插件 = 只往 adapters/ 与 templates/ 放文件，**spectra_core/ 指纹不变**；
  3. 装后直接导入得 F0；旧 F4 对象可升级，旧版本保留、关系双向可追溯；
  4. 单位换算（Å → nm）与 σ 重建（counts）正确；
  5. 采集目录哈希前后一致。
"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
ROOT = os.path.dirname(PLATFORM)
if PLATFORM not in sys.path:
    sys.path.insert(0, PLATFORM)

from spectra_core.pipeline import Pipeline                    # noqa: E402
from spectra_core.registry import Registry, core_fingerprint   # noqa: E402
from poc2_import_probe import snapshot, digest_of              # noqa: E402

SAMPLE = os.path.join(HERE, 'poc4_labx_sample.dat')
PENDING = os.path.join(HERE, 'plugins_pending')
ADAPTERS = os.path.join(PLATFORM, 'adapters')
TEMPLATES = os.path.join(PLATFORM, 'templates')
OUT = os.path.join(HERE, 'poc4_result.json')

SAMPLE_TEXT = (
    u'!LABX-SPEC/1\n'
    u'! synthetic instrument XY-1; wavelength column in Angstrom\n'
    u'! operator=poc4  mode=remote\n'
    u'lambda_A,intensity,counts\n'
    u'4000.0,120.0,40\n'
    u'4001.0,150.0,50\n'
    u'4002.0,90.0,30\n'
    u'4003.0,200.0,80\n'
)


def installed_paths():
    return (os.path.join(ADAPTERS, 'labx.py'),
            os.path.join(TEMPLATES, 'labx.json'))


def reset_plugin():
    """仅移除本脚本自己安装的两个示例插件文件，使演示可重复运行。"""
    for p in installed_paths():
        if os.path.isfile(p):
            os.remove(p)


def install_plugin():
    shutil.copyfile(os.path.join(PENDING, 'labx.py'),
                    os.path.join(ADAPTERS, 'labx.py'))
    shutil.copyfile(os.path.join(PENDING, 'labx.json'),
                    os.path.join(TEMPLATES, 'labx.json'))


def main():
    reset_plugin()
    with open(SAMPLE, 'w', encoding='utf-8') as f:
        f.write(SAMPLE_TEXT)

    with open(os.path.join(HERE, 'poc2_snapshot_before.json'),
              'r', encoding='utf-8') as f:
        baseline = json.load(f)
    d_before = baseline['digest']
    before_files = baseline['files']

    core_before = core_fingerprint()
    reg_before = Registry().summary()

    # --- 阶段 1：无插件，虚构格式先存后解 ---
    pipe = Pipeline(registry=Registry())
    v1, _ = pipe.import_file(SAMPLE)
    stage1 = {
        'fidelity': v1.quality.fidelity,
        'state': v1.quality.state,
        'diagnostics': [d['code'] for d in v1.diagnostics],
        'id': v1.id, 'version': v1.version,
    }

    # --- 安装插件（只写 adapters/ 与 templates/） ---
    install_plugin()
    core_after = core_fingerprint()
    pipe.registry.reload()
    reg_after = pipe.registry.summary()

    # --- 阶段 2：旧对象升级，旧版本保留 ---
    v2 = pipe.upgrade(v1.id)
    stage2 = None
    if v2 is not None:
        stage2 = {
            'fidelity': v2.quality.fidelity,
            'version': v2.version,
            'id': v2.id,
            'sigma_origin': v2.quality.sigma_origin,
            'axis_unit': v2.axes[0].unit if v2.axes else None,
            'axis_first': v2.axes[0].values[0] if v2.axes else None,
            'relations': v2.relations,
            'old_state': v1.quality.state,
            'old_relations': v1.relations,
            'diagnostics': [d['code'] for d in v2.diagnostics],
        }

    # --- 阶段 3：全新实例直接导入 ---
    direct, _ = Pipeline(registry=Registry()).import_file(SAMPLE)
    stage3 = {
        'fidelity': direct.quality.fidelity,
        'sigma_origin': direct.quality.sigma_origin,
        'axis_unit': direct.axes[0].unit if direct.axes else None,
        'axis_first': direct.axes[0].values[0] if direct.axes else None,
        'axis_values': direct.axes[0].values if direct.axes else [],
        'measure_values': direct.measures[0].values if direct.measures else [],
        'sigma_values': direct.measures[0].sigma if direct.measures else None,
        'capabilities': direct.capabilities,
    }

    after_files = snapshot()
    d_after = digest_of(after_files)
    changed = [r for r in sorted(set(before_files) | set(after_files))
               if before_files.get(r) != after_files.get(r)]

    checks = {
        # v0.2 起有了通用数值表兜底：陌生格式不再必然 F4，而是 F2（能读、语义靠猜）。
        # 判据随之改为"不得给 F0，且必须把'这是猜的'说出来"——
        # 论证从"F4→F0"变成"F2 带推断说明 → F0 语义确定"，比原来更强。
        'stage1_degraded': stage1['fidelity'] in ('F2', 'F3', 'F4'),
        'stage1_semantics_flagged': ('SEMANTICS_GUESSED' in stage1['diagnostics']
                                     or 'NO_PROBE_MATCH' in stage1['diagnostics']),
        'stage1_not_trusted': stage1['fidelity'] != 'F0',
        'core_unchanged': core_before == core_after,
        'probe_registered': 'labx_probe' in reg_after['probes'],
        'probe_absent_before': 'labx_probe' not in reg_before['probes'],
        'template_registered': 'labx_v1' in reg_after['templates'],
        'stage2_f0': bool(stage2 and stage2['fidelity'] == 'F0'),
        'stage2_version_2': bool(stage2 and stage2['version'] == 2),
        'stage2_old_retained': bool(stage2 and stage2['old_state'] == 'archived_only'),
        'stage2_relations': bool(stage2 and any(
            r['type'] == 'upgraded_from' for r in stage2['relations'])
            and any(r['type'] == 'superseded_by' for r in stage2['old_relations'])),
        'unit_conversion': bool(stage3['axis_unit'] == 'nm'
                                and stage3['axis_first'] == 400.0),
        # 'rebuilt' 是 v0.2 及更早的旧名，等价于 poisson（见 uncertainty.LEGACY_POISSON）
        'sigma_rebuilt': stage3['sigma_origin'] in ('poisson', 'rebuilt'),
        'sigma_value_ok': bool(stage3['sigma_values']
                               and abs(stage3['sigma_values'][0]
                                       - 120.0 / (40 ** 0.5)) < 1e-6),
        'direct_f0': stage3['fidelity'] == 'F0',
        'hash_identical': d_before == d_after and not changed,
    }
    out = {
        'status': 'ok',
        'poc': 'PoC-4 新增格式零改核心 + F4→F0 升级',
        'core_fingerprint_before': core_before,
        'core_fingerprint_after': core_after,
        'registry_before': {'probes': reg_before['probes'],
                            'templates': reg_before['templates']},
        'registry_after': {'probes': reg_after['probes'],
                           'templates': reg_after['templates']},
        'stage1': stage1, 'stage2': stage2, 'stage3': stage3,
        'checks': checks,
        'all_passed': all(checks.values()),
        'failed_checks': [k for k, v in checks.items() if not v],
        'sample_file': os.path.basename(SAMPLE),
        'installed_files': ['adapters/labx.py', 'templates/labx.json'],
        'snapshot': {'digest_before': d_before, 'digest_after': d_after,
                     'changed_files': changed},
        'limitations': [
            u'虚构格式数据为合成，不触碰任何真实实验文件',
            u'插件安装只写平台目录；核心零改动由 .py 指纹比对证明',
            u'升级演示在内存仓库中完成，未持久化到外部存储',
        ],
    }
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({
        'all_passed': out['all_passed'],
        'failed_checks': out['failed_checks'],
        'stage1': stage1['fidelity'],
        'stage2': stage2['fidelity'] if stage2 else None,
        'stage3': stage3['fidelity'],
        'core_unchanged': checks['core_unchanged'],
        'unit_conversion': checks['unit_conversion'],
        'sigma_rebuilt': checks['sigma_rebuilt'],
    }, ensure_ascii=False))


if __name__ == '__main__':
    # 必须在 finally 里卸载：这个脚本往 adapters/ 与 templates/ 写示例插件，
    # 不清理会把示例插件留在产品目录里（会被打进发布包），
    # 而且下次运行时 stage1 直接命中该插件，"无插件先存档"的判据就失效了。
    try:
        main()
    finally:
        reset_plugin()
