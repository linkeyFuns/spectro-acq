# -*- coding: utf-8 -*-
"""P2 批处理验收：混合来源目录 · 分组 · 断点续跑 · 并发一致 · 补模板自动接管。

复现：`spectra_platform/env/Scripts/python.exe poc/p2_batch_acceptance.py`

判据刻意分开写，不合并成一句"通过"：
  B1  混杂目录不中断（含空文件/二进制/纯文本）
  B2  六类分组计数与逐条分类正确
  B3  同内容不同文件名 → duplicate，且只产出一次
  B4  unsupported 的三种原因互不相同（空 / 二进制 / 非表格）
  B5  外部两列 CSV 能拿到 wavelength_axis（来源无关）
  B6  TSV 与空白对齐都能解析（分隔符不绑定）
  B7  表头列数与数据列数不符时不假装看懂（按位置命名并降级）
  B8  断点续跑：第二次全 skipped，产物一个字节没动
  B9  删掉一个产物 → 只重跑该条
  B10 换配方（签名变）→ 全部重跑，且缺能力的条目进 blocked 而不是 failed
  B11 并发 2 与串行 1 的曲线表逐字节一致
  B12 输入文件全程未被修改
  B13 补一个模板后，原 unsupported 自动重试并转为 ok（psig 变）
  B14 报告里的分组数字自洽
"""
import hashlib
import json
import math
import os
import random
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from spectra_core.batch import run_batch                       # noqa: E402
from spectra_core.model import sha256_file                    # noqa: E402
from spectra_core.registry import Registry                     # noqa: E402
import spectra_core.registry as registry_mod                   # noqa: E402

WORK = os.path.join(HERE, '_p2')
CHECKS = []


def add(name, ok, detail=''):
    CHECKS.append({'check': name, 'ok': bool(ok), 'detail': str(detail)})
    print('[%s] %-44s %s' % ('PASS' if ok else 'FAIL', name, detail))


def _spectrum(n=300, x0=400.0, dx=0.5):
    rng = random.Random(20261112)
    rows = []
    for i in range(n):
        lam = x0 + i * dx
        y = 110.0 + 5200.0 * math.exp(-0.5 * ((lam - 515.3) / 0.40) ** 2)
        y += rng.gauss(0.0, 5.0)
        rows.append((lam, max(y, 0.0)))
    return rows


def build_input(d):
    """造一个\"什么都有\"的目录：真实数据 + 三种外部来源 + 三种无法解析的。"""
    os.makedirs(os.path.join(d, 'sub'), exist_ok=True)
    os.makedirs(os.path.join(d, 'raw'), exist_ok=True)
    data = _spectrum()
    files = {}

    # 1) 平台原生口径（有 cps_sigma/total_counts）
    p = os.path.join(d, 'raw', 'native.csv')
    lines = ['# synthetic native export', 'wavelength_nm,cps,cps_sigma,total_counts']
    for lam, y in data:
        lines.append('%.4f,%.3f,%.4f,%d' % (lam, y, math.sqrt(y), round(y)))
    open(p, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
    files['native'] = p

    # 1b) 同一套列名，但用制表符分隔（很多仪器默认导出形态）
    p = os.path.join(d, 'raw', 'native_tab.tsv')
    lines = ['# synthetic native export (tab)', 'wavelength_nm\tcps\tcps_sigma\ttotal_counts']
    for lam, y in data:
        lines.append('%.4f\t%.3f\t%.4f\t%d' % (lam, y, math.sqrt(y), round(y)))
    open(p, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
    files['native_tsv'] = p

    # 1b) 同一套列名，但用制表符分隔（很多仪器默认导出形态）
    p = os.path.join(d, 'raw', 'native_tab.tsv')
    lines = ['# synthetic native export (tab)',
             '\t'.join(['wavelength_nm', 'cps', 'cps_sigma', 'total_counts'])]
    for lam, y in data:
        lines.append('\t'.join(['%.4f' % lam, '%.3f' % y,
                                '%.4f' % math.sqrt(y), '%d' % round(y)]))
    open(p, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
    files['native_tsv'] = p

    # 2) 外部两列 CSV（只有 wl + intensity，无 σ）
    p = os.path.join(d, 'ext_two_col.csv')
    open(p, 'w', encoding='utf-8', newline='\n').write(
        'wl,intensity\n' + '\n'.join('%.3f,%.3f' % r for r in data) + '\n')
    files['two_col'] = p

    # 3) 外部 TSV（带单位写在列名里）
    p = os.path.join(d, 'ext_tab.tsv')
    open(p, 'w', encoding='utf-8', newline='\n').write(
        'Wavelength (nm)\tIntensity (a.u.)\n'
        + '\n'.join('%.3f\t%.3f' % r for r in data) + '\n')
    files['tsv'] = p

    # 4) 无表头、空白对齐
    p = os.path.join(d, 'ext_noheader.dat')
    open(p, 'w', encoding='utf-8', newline='\n').write(
        '\n'.join('%.3f %.3f' % r for r in data) + '\n')
    files['noheader'] = p

    # 5) 表头列数与数据列数不符（导出软件的常见毛病）
    p = os.path.join(d, 'sub', 'header_mismatch.csv')
    open(p, 'w', encoding='utf-8', newline='\n').write(
        'wl,intensity\n' + '\n'.join('%.3f,%.3f,%.3f' % (r[0], r[1], r[1] / 10)
                                     for r in data) + '\n')
    files['mismatch'] = p

    # 6) 空文件
    p = os.path.join(d, 'empty.csv')
    open(p, 'wb').close()
    files['empty'] = p

    # 7) 二进制（含 NUL）
    p = os.path.join(d, 'garbage.bin')
    open(p, 'wb').write(bytes(range(256)) * 4)
    files['binary'] = p

    # 8) 纯文本非表格
    p = os.path.join(d, 'readme.txt')
    open(p, 'w', encoding='utf-8', newline='\n').write(
        'This archive contains raw acquisitions.\nSee the lab notebook.\n')
    files['text'] = p

    # 9) 待补模板的"变体格式"：多一个文本状态列，数值占比不够走通用兜底
    p = os.path.join(d, 'vendor_v2.csv')
    lines = ['# X-EXP v2 export', 'wl_nm, signal, quality']
    for lam, y in data:
        lines.append('%.3f, %.3f, OK' % (lam, y))
    open(p, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
    files['variant'] = p

    # 10) 同内容副本（改名 + 换目录）→ 应判 duplicate
    files['copy'] = os.path.join(d, 'sub', 'native_copy.csv')
    shutil.copyfile(files['native'], files['copy'])

    # 11) 真实数据（存在才加；缺失则跳过并在结果里注明）
    real = os.path.join(os.path.dirname(ROOT), '_tmp_peak',
                        u'新旧Al靶光谱对比1_原始备份_20261112.xlsx')
    files['real'] = real if os.path.isfile(real) else None
    if files['real']:
        shutil.copyfile(real, os.path.join(d, 'real_al_targets.xlsx'))
        files['real'] = os.path.join(d, 'real_al_targets.xlsx')
    return files


def snap_shas(paths):
    return {p: sha256_file(p) for p in paths if p and os.path.isfile(p)}


def main():
    if os.path.isdir(WORK):
        shutil.rmtree(WORK)
    indir = os.path.join(WORK, 'in')
    out1 = os.path.join(WORK, 'out_seq')
    out2 = os.path.join(WORK, 'out_par')
    os.makedirs(indir)

    files = build_input(indir)
    inputs = [v for v in files.values() if v]
    before = snap_shas(inputs)

    reg = Registry()
    n_total = len(inputs)

    # ---- 首次运行 ---------------------------------------------------------
    r1 = run_batch([indir], out1, 'standard_single', registry=reg,
                   workers=1, plot=False)
    s1 = r1['summary']
    rows1 = {os.path.basename(r['path']): r for r in r1['rows']}

    ok_names = {k for k, r in rows1.items() if r['status'] == 'ok'}
    add('B1 混杂目录不中断',
        s1['total'] == n_total and not any(r['status'] == 'pending'
                                          for r in r1['rows']),
        'total=%d/%d' % (s1['total'], n_total))
    # 真实数据文件是**可选的**（_tmp_peak 可能已被清理）：期望值必须跟着输入
    # 走，写死 7 会让"少一个文件"变成"分组计数错了"，把环境问题伪装成逻辑问题。
    expect_ok = 6 + (1 if files.get('real') else 0)
    add('B2 分组计数',
        s1['ok'] == expect_ok and s1['duplicate'] == 1 and s1['unsupported'] == 4
        and s1['failed'] == 0,
        'ok=%d/%d dup=%d unsup=%d failed=%d' % (s1['ok'], expect_ok,
                                                s1['duplicate'],
                                                s1['unsupported'], s1['failed']))
    add('B3 同内容判重且只产出一份',
        rows1['native_copy.csv']['status'] == 'duplicate'
        and len([f for f in os.listdir(os.path.join(out1))
                 if f.endswith('.curves.csv')]) == s1['ok'],
        'curves=%d' % len([f for f in os.listdir(out1)
                           if f.endswith('.curves.csv')]))

    reasons = {rows1[k]['message'] for k in ('empty.csv', 'garbage.bin', 'readme.txt')}
    add('B4 unsupported 三类原因可区分', len(reasons) == 3,
        ' / '.join(sorted(x[:14] for x in reasons)))

    add('B5 外部两列 CSV 拿到 wavelength_axis',
        rows1['ext_two_col.csv']['status'] == 'ok'
        and rows1['ext_two_col.csv']['fidelity'] == 'F2',
        rows1['ext_two_col.csv']['fidelity'])
    add('B6 分隔符不绑定：外部 TSV/空白能解析，原生 TSV 仍走精确路径',
        rows1['ext_tab.tsv']['status'] == 'ok'
        and rows1['ext_noheader.dat']['status'] == 'ok'
        and rows1['native_tab.tsv']['fidelity'] == 'F0',
        'ext_tsv=%s dat=%s native_tsv=%s' % (rows1['ext_tab.tsv']['status'],
                                             rows1['ext_noheader.dat']['status'],
                                             rows1['native_tab.tsv']['fidelity']))
    add('B7 表头列数不符按位置命名降级',
        rows1['header_mismatch.csv']['status'] == 'ok'
        and rows1['header_mismatch.csv']['fidelity'] == 'F2',
        rows1['header_mismatch.csv']['fidelity'])

    produced = sorted(f for f in os.listdir(out1) if f.endswith('.curves.csv'))
    mtime1 = {f: os.path.getmtime(os.path.join(out1, f)) for f in produced}

    # ---- 断点续跑 ---------------------------------------------------------
    r2 = run_batch([indir], out1, 'standard_single', registry=reg,
                   workers=1, plot=False)
    s2 = r2['summary']
    unchanged = all(os.path.getmtime(os.path.join(out1, f)) == mtime1[f]
                    for f in produced)
    reusable = s1['ok'] + s1['unsupported']       # 去重后真正处理过的条目
    add('B8 断点续跑全跳过且产物未重写',
        s2['skipped'] == reusable and s2['ok'] == 0 and unchanged,
        'skipped=%d ok=%d mtime_same=%s' % (s2['skipped'], s2['ok'], unchanged))

    # ---- 删一个产物只重跑该条 ---------------------------------------------
    victim = [f for f in produced if f.startswith('ext_two_col')][0]
    os.remove(os.path.join(out1, victim))
    r3 = run_batch([indir], out1, 'standard_single', registry=reg,
                   workers=1, plot=False)
    s3 = r3['summary']
    add('B9 删产物只重跑该条',
        s3['ok'] == 1 and s3['skipped'] == reusable - 1
        and os.path.isfile(os.path.join(out1, victim)),
        'ok=%d skipped=%d' % (s3['ok'], s3['skipped']))

    # ---- 换配方 -----------------------------------------------------------
    r4 = run_batch([indir], out1, 'al_ar_n_identify', registry=reg,
                   workers=1, plot=False)
    s4 = r4['summary']
    add('B10 换配方全重跑且缺能力进 blocked',
        s4['skipped'] == 0 and s4['blocked'] >= 1 and s4['failed'] == 0,
        'skipped=%d blocked=%d failed=%d' % (s4['skipped'], s4['blocked'],
                                             s4['failed']))

    # ---- 并发一致 ---------------------------------------------------------
    r5 = run_batch([indir], out2, 'standard_single', registry=reg,
                   workers=2, plot=False)
    same = []
    for f in produced:
        a = os.path.join(out1, f)
        b = os.path.join(out2, f)
        if os.path.isfile(a) and os.path.isfile(b):
            same.append(sha256_file(a) == sha256_file(b))
    add('B11 并发 2 与串行 1 曲线表逐字节一致',
        len(same) == len(produced) and all(same),
        '%d/%d 一致' % (sum(same), len(produced)))

    after = snap_shas(inputs)
    add('B12 输入文件未被修改', before == after, '%d 个输入' % len(before))

    # ---- 补模板后自动接管 -------------------------------------------------
    # 关键：state 里记了解析指纹（psig），新模板一进来指纹就变，
    # 原 unsupported 会被自动重试，不需要人记住 `--no-resume`。
    tpl_dir = os.path.join(WORK, 'templates')
    shutil.copytree(os.path.join(ROOT, 'templates'), tpl_dir)
    with open(os.path.join(tpl_dir, 'vendor_v2.json'), 'w', encoding='utf-8') as f:
        json.dump({
            'name': 'vendor_v2', 'version': '1', 'priority': 200,
            'detect': {'comment_prefix': '#',
                       'header_contains': ['wl_nm', 'quality']},
            'columns': {
                'wl_nm': {'role': 'axis', 'quantity': 'wavelength', 'unit': 'nm'},
                'signal': {'role': 'measure', 'quantity': 'intensity', 'unit': 'a.u.'},
                'quality': {'role': 'meta', 'quantity': 'status', 'unit': 'text'},
            },
            'capabilities': ['wavelength_axis', 'peak_detection'],
            'semantic_tags': ['spectrum'],
            'fidelity_base': 'F1',
        }, f, ensure_ascii=False, indent=1)
    old_dir = registry_mod.TEMPLATE_DIR
    registry_mod.TEMPLATE_DIR = tpl_dir
    try:
        reg2 = Registry()
        r6 = run_batch([indir], out1, 'standard_single', registry=reg2,
                       workers=1, plot=False)
    finally:
        registry_mod.TEMPLATE_DIR = old_dir
    rows6 = {os.path.basename(r['path']): r for r in r6['rows']}
    add('B13 补模板后原 unsupported 自动转为 ok',
        rows6['vendor_v2.csv']['status'] == 'ok'
        and rows6['vendor_v2.csv']['fidelity'] == 'F1',
        '%s / %s' % (rows6['vendor_v2.csv']['status'],
                     rows6['vendor_v2.csv']['fidelity']))

    s6 = r6['summary']
    add('B14 分组数字自洽',
        sum(s6[k] for k in ('ok', 'skipped', 'duplicate', 'unsupported',
                            'blocked', 'failed')) == s6['total'],
        'sum=%d total=%d' % (sum(s6[k] for k in ('ok', 'skipped', 'duplicate',
                                                 'unsupported', 'blocked',
                                                 'failed')), s6['total']))

    out = {'all_passed': all(c['ok'] for c in CHECKS), 'checks': CHECKS,
           'first_run': s1, 'resume_run': s2, 'recipe_switch': s4,
           'regression_run': s6,
           'inputs': {os.path.basename(k): v for k, v in files.items()},
           'artifact_dir': out1}
    with open(os.path.join(HERE, 'p2_result.json'), 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('-' * 46)
    print('all_passed = %s  (%d 项)' % (out['all_passed'], len(CHECKS)))
    return 0 if out['all_passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
