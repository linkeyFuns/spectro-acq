# -*- coding: utf-8 -*-
"""把一条采集谱导出成 ArSpecTwin `EXP-AR-v1.0.0` 接入包（只读原始文件）。

用法（32 位解释器即可，纯标准库）：

    py32\\python.exe tools\\export_arspectwin.py ^
        --spectrum 现场验证_SR430快照\\spectrum_364.8-365.8nm_step0.02nm_bwth14_trigA_20261120224718.csv ^
        --dark 暗本底扫描基线.csv ^
        --out docs\\reports\\2026-12\\arspectwin_intake_20261207 ^
        --pressure-pa 101325

产出（目录自包含）：
    sample.csv    wavelength_m,counts
    dark.csv      wavelength_m,counts
    wlcal.csv     pixel_index,wavelength_m,wavelength_standard_uncertainty_m
    ilsf.csv      wavelength_m,ilsf_fwhm_m,ilsf_lorentz_fraction
    response.csv  wavelength_m,relative_response,relative_standard_uncertainty  ← 占位
    mask.csv      pixel_index,saturated,bad_pixel,cosmic_ray                    ← 占位
    manifest.yaml EXP-AR-v1.0.0
    README.md     接入说明与缺口清单

★ 两条硬约定：
  1. `--pressure-pa` 必须显式给。本工具不猜压力 —— Hg 灯在空气里可用 101325，
     等离子体谱必须用腔压；没有就报错退出。
  2. `relative_response` 与 `detector_mask` 是**占位**，不是实测。manifest 的
     source_name 会写 PLACEHOLDER_*，人类复核必须拒收，除非另行补齐。
"""
from __future__ import print_function

import argparse
import bisect
import csv
import hashlib
import io
import json
import os
import re
import sys

# ----------------------------------------------------------------------------
# 基础读取
# ----------------------------------------------------------------------------

def read_comments_and_table(path, required):
    """读 CSV：返回 (注释行列表, 表头, 行列表)。表头必须含 required 的全部列。"""
    comments, header, rows = [], None, []
    with io.open(path, 'r', encoding='utf-8-sig', newline='') as f:
        for line in f:
            s = line.rstrip('\r\n')
            if not s:
                continue
            if s.startswith('#'):
                comments.append(s)
                continue
            if header is None:
                header = next(csv.reader([s]))
                missing = [c for c in required if c not in header]
                if missing:
                    raise SystemExit('表头缺列 %s：%s' % (missing, path))
                continue
            rows.append(next(csv.reader([s])))
    if header is None:
        raise SystemExit('空文件：%s' % path)
    return comments, header, rows


def parse_window_s(comments, fallback=None):
    """从注释头取 window=0.335544；取不到用 fallback。"""
    for c in comments:
        m = re.search(r'window=([0-9.]+)\s*s', c)
        if m:
            return float(m.group(1))
    if fallback is not None:
        return float(fallback)
    raise SystemExit('注释头里没有 window=…s，请用 --window-s 显式给')


def sha256_tag(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return 'sha256:' + h.hexdigest()


def write_csv(path, header, rows):
    with io.open(path, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(header)
        for r in rows:
            w.writerow(r)


# ----------------------------------------------------------------------------
# 数据准备
# ----------------------------------------------------------------------------

def load_spectrum(path):
    comments, header, rows = read_comments_and_table(
        path, ('wavelength_nm', 'total_counts'))
    iw, ic = header.index('wavelength_nm'), header.index('total_counts')
    ie = header.index('elapsed_s') if 'elapsed_s' in header else None
    pts = {}
    total_s = None
    for r in rows:
        try:
            w = float(r[iw])
            c = int(round(float(r[ic])))
        except (ValueError, IndexError):
            continue
        if c < 0:
            raise SystemExit('total_counts 出现负值（%d）：%s' % (c, path))
        pts[w] = c                      # 同波长重复（续扫）保留最后一条
        if ie is not None:
            try:
                total_s = float(r[ie])
            except (ValueError, IndexError):
                pass
    wls = sorted(pts)
    if len(wls) < 3:
        raise SystemExit('有效点少于 3 个：%s' % path)
    for a, b in zip(wls, wls[1:]):
        if b <= a:
            raise SystemExit('波长非严格递增：%s' % path)
    window = parse_window_s(comments)
    return wls, [pts[w] for w in wls], window, total_s


def load_dark_interp(path, target_wls):
    """暗底 cps 按波长线性插值，再 × 窗口 → counts。"""
    comments, header, rows = read_comments_and_table(path, ('wavelength_nm', 'cps'))
    iw, ic = header.index('wavelength_nm'), header.index('cps')
    dw, dc = [], []
    for r in rows:
        try:
            dw.append(float(r[iw]))
            dc.append(float(r[ic]))
        except (ValueError, IndexError):
            continue
    order = sorted(range(len(dw)), key=lambda k: dw[k])
    dw = [dw[k] for k in order]
    dc = [dc[k] for k in order]
    if len(dw) < 2:
        raise SystemExit('暗底点太少：%s' % path)
    out = []
    for w in target_wls:
        if w < dw[0] - 1e-9 or w > dw[-1] + 1e-9:
            raise SystemExit('样品波长 %.4f nm 超出暗底范围 %.1f~%.1f nm；'
                             '先补该段暗底，不要外推' % (w, dw[0], dw[-1]))
        j = bisect.bisect_left(dw, w)
        if j <= 0:
            cps = dc[0]
        elif j >= len(dw):
            cps = dc[-1]
        else:
            x0, x1, y0, y1 = dw[j - 1], dw[j], dc[j - 1], dc[j]
            cps = y0 if x1 == x0 else y0 + (y1 - y0) * (w - x0) / (x1 - x0)
        out.append(max(0.0, cps))
    return out, comments


def load_meta(path):
    if not path or not os.path.isfile(path):
        return {}
    with io.open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def parse_ilsf(spec):
    """'365.015:0.140,404.656:0.137' → [(nm, fwhm_nm), ...]。"""
    out = []
    for seg in spec.split(','):
        seg = seg.strip()
        if not seg:
            continue
        a, b = seg.split(':')
        w, fw = float(a), float(b)
        if w <= 0 or fw <= 0:
            raise SystemExit('ILSF 点非法：%s' % seg)
        out.append((w, fw))
    out.sort()
    if len(out) < 2:
        raise SystemExit('ILSF 至少要 2 个点')
    return out


# ----------------------------------------------------------------------------
# manifest（手写 YAML，零依赖）
# ----------------------------------------------------------------------------

def yaml_manifest(ctx):
    def file_block(fid, role, rel, tag, src, ver, lic, cols, units):
        return (
            '  - file_id: %s\n'
            '    role: %s\n'
            '    relative_path: %s\n'
            '    sha256: "%s"\n'
            '    source_name: %s\n'
            '    source_version: "%s"\n'
            '    access_date: %s\n'
            '    license_status: %s\n'
            '    columns: [%s]\n'
            '    units: {%s}\n'
            % (fid, role, rel, tag, src, ver, ctx['access_date'], lic,
               ', '.join(cols),
               ', '.join('%s: %s' % (k, v) for k, v in units))
        )

    flags = '\n'.join('      - "%s"' % f for f in ctx['quality_flags'])
    s = io.StringIO()
    s.write('schema_version: "1.0.0"\n')
    s.write('intake_id: %s\n' % ctx['intake_id'])
    s.write('experiment_protocol_id: EXP-AR-v1.0.0\n')
    s.write('instrument_id: %s\n' % ctx['instrument_id'])
    s.write('files:\n')
    s.write(file_block('sample_001', 'sample_spectrum', 'sample.csv',
                       ctx['sha']['sample.csv'], ctx['source_name'],
                       ctx['source_version'], 'restricted',
                       ['wavelength_m', 'counts'],
                       [('wavelength_m', 'm'), ('counts', 'count')]))
    s.write(file_block('dark_001', 'dark_spectrum', 'dark.csv',
                       ctx['sha']['dark.csv'], ctx['source_name'],
                       ctx['source_version'], 'restricted',
                       ['wavelength_m', 'counts'],
                       [('wavelength_m', 'm'), ('counts', 'count')]))
    s.write(file_block('wlcal_001', 'wavelength_calibration', 'wlcal.csv',
                       ctx['sha']['wlcal.csv'], ctx['source_name'],
                       ctx['source_version'], 'restricted',
                       ['pixel_index', 'wavelength_m',
                        'wavelength_standard_uncertainty_m'],
                       [('pixel_index', 'dimensionless'), ('wavelength_m', 'm'),
                        ('wavelength_standard_uncertainty_m', 'm')]))
    s.write(file_block('ilsf_001', 'ilsf_calibration', 'ilsf.csv',
                       ctx['sha']['ilsf.csv'], ctx['source_name'],
                       ctx['source_version'], 'restricted',
                       ['wavelength_m', 'ilsf_fwhm_m', 'ilsf_lorentz_fraction'],
                       [('wavelength_m', 'm'), ('ilsf_fwhm_m', 'm'),
                        ('ilsf_lorentz_fraction', 'dimensionless')]))
    s.write(file_block('resp_001', 'relative_response_calibration', 'response.csv',
                       ctx['sha']['response.csv'], 'PLACEHOLDER_NOT_MEASURED',
                       '0', 'unknown',
                       ['wavelength_m', 'relative_response',
                        'relative_standard_uncertainty'],
                       [('wavelength_m', 'm'), ('relative_response', 'dimensionless'),
                        ('relative_standard_uncertainty', 'dimensionless')]))
    s.write(file_block('mask_001', 'detector_mask', 'mask.csv',
                       ctx['sha']['mask.csv'], 'PLACEHOLDER_SINGLE_CHANNEL_PMT',
                       '0', 'unknown',
                       ['pixel_index', 'saturated', 'bad_pixel', 'cosmic_ray'],
                       [('pixel_index', 'dimensionless'), ('saturated', 'dimensionless'),
                        ('bad_pixel', 'dimensionless'), ('cosmic_ray', 'dimensionless')]))
    s.write('calibration_bundles:\n')
    s.write('  - calibration_id: %s\n' % ctx['calibration_id'])
    s.write('    wavelength_file_id: wlcal_001\n')
    s.write('    ilsf_file_id: ilsf_001\n')
    s.write('    relative_response_file_id: resp_001\n')
    s.write('    wavelength_medium: air\n')
    s.write('measurements:\n')
    s.write('  - measurement_id: M001\n')
    s.write('    condition_id: %s\n' % ctx['condition_id'])
    s.write('    replicate_id: R1\n')
    s.write('    acquired_at: "%s"\n' % ctx['acquired_at'])
    s.write('    dataset_role: %s\n' % ctx['dataset_role'])
    s.write('    spectrum_file_id: sample_001\n')
    s.write('    dark_file_id: dark_001\n')
    s.write('    detector_mask_file_id: mask_001\n')
    s.write('    calibration_id: %s\n' % ctx['calibration_id'])
    s.write('    pressure_Pa: %.3f\n' % ctx['pressure_pa'])
    s.write('    exposure_s: %.6f\n' % ctx['exposure_s'])
    s.write('    quality_flags:\n%s\n' % flags)
    s.write('human_review:\n')
    s.write('  status: pending\n')
    s.write('  reviewer: null\n')
    s.write('  reviewed_at: null\n')
    s.write('  checks:\n')
    s.write('    line_selection_reviewed: false\n')
    s.write('    calibration_provenance_reviewed: false\n')
    s.write('    experimental_conditions_reviewed: false\n')
    s.write('    data_rights_reviewed: false\n')
    s.write('  notes: []\n')
    return s.getvalue()


# ----------------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--spectrum', required=True)
    ap.add_argument('--dark', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--pressure-pa', type=float, required=True,
                    help='必填。环境/腔体压力 Pa；Hg 灯在空气里用 101325')
    ap.add_argument('--ilsf', default='365.015:0.140,404.656:0.137,'
                                      '435.833:0.141,546.074:0.138')
    ap.add_argument('--lorentz', type=float, default=0.0)
    ap.add_argument('--wl-uncertainty-nm', type=float, default=0.06)
    ap.add_argument('--dataset-role', default='development',
                    choices=('development', 'validation', 'blind_test'))
    ap.add_argument('--intake-id', default='ARSPECTWIN-20261207-001')
    ap.add_argument('--calibration-id', default='CAL-SR2357-20261207')
    ap.add_argument('--condition-id', default=None)
    ap.add_argument('--window-s', type=float, default=None)
    args = ap.parse_args()

    if args.pressure_pa <= 0:
        raise SystemExit('--pressure-pa 必须 > 0（ArSpecTwin 的硬校验）')

    wls, counts, window, total_s = load_spectrum(args.spectrum)
    meta = load_meta(os.path.splitext(args.spectrum)[0] + '.meta.json')
    # 注释头的 window 只保留三位小数（0.336）；meta 的 rec_window_s 才是精确值
    _rw = meta.get('software', {}).get('rec_window_s')
    if _rw:
        window = float(_rw)
    if args.window_s:
        window = args.window_s
    dark_cps, _ = load_dark_interp(args.dark, wls)
    dark_counts = [int(round(c * window)) for c in dark_cps]
    ilsf = parse_ilsf(args.ilsf)

    out = args.out
    if not os.path.isdir(out):
        os.makedirs(out)

    write_csv(os.path.join(out, 'sample.csv'),
              ['wavelength_m', 'counts'],
              [('%.9e' % (w * 1e-9), c) for w, c in zip(wls, counts)])
    write_csv(os.path.join(out, 'dark.csv'),
              ['wavelength_m', 'counts'],
              [('%.9e' % (w * 1e-9), c) for w, c in zip(wls, dark_counts)])
    write_csv(os.path.join(out, 'wlcal.csv'),
              ['pixel_index', 'wavelength_m',
               'wavelength_standard_uncertainty_m'],
              [(i, '%.9e' % (w * 1e-9), '%.6e' % (args.wl_uncertainty_nm * 1e-9))
               for i, w in enumerate(wls)])
    write_csv(os.path.join(out, 'ilsf.csv'),
              ['wavelength_m', 'ilsf_fwhm_m', 'ilsf_lorentz_fraction'],
              [('%.9e' % (w * 1e-9), '%.6e' % (fw * 1e-9), '%.3f' % args.lorentz)
               for w, fw in ilsf])
    # 占位：平坦响应，不确定度 1.0（= 完全未知）。人类复核必须拒收。
    write_csv(os.path.join(out, 'response.csv'),
              ['wavelength_m', 'relative_response', 'relative_standard_uncertainty'],
              [('%.9e' % (w * 1e-9), '1.0', '1.0') for w in wls])
    # 占位：单通道 PMT，无像素阵列；全 0 表示"无坏点/无饱和标记"。
    write_csv(os.path.join(out, 'mask.csv'),
              ['pixel_index', 'saturated', 'bad_pixel', 'cosmic_ray'],
              [(i, 0, 0, 0) for i in range(len(wls))])

    sha = {}
    for name in ('sample.csv', 'dark.csv', 'wlcal.csv', 'ilsf.csv',
                 'response.csv', 'mask.csv'):
        sha[name] = sha256_tag(os.path.join(out, name))

    cond = meta.get('conditions', {})
    vstr = str(meta.get('software', {}).get('version', 'unknown'))
    acquired = str(meta.get('written_at', '')).strip()
    if not acquired:
        raise SystemExit('meta.json 里没有 written_at，无法给 acquired_at')
    acquired = acquired.replace(' ', 'T') + '+08:00'

    flags = [
        'mercury_lamp_verification_not_plasma',
        'sequential_scan',
        'total_acquisition_s=%s' % (('%.1f' % total_s) if total_s else 'unknown'),
        'dark_interpolated_from_1nm_baseline',
        'relative_response_placeholder_flat_not_measured',
        'single_channel_pmt_mask_not_applicable',
        'lorentz_fraction_not_measured',
        'ilsf_only_365_546nm',
        'wl_uncertainty_%.2fnm' % args.wl_uncertainty_nm,
        'wl_residual_g1_0.05nm_20261207',
    ]
    if not cond:
        flags.append('missing_condition_snapshot')

    ctx = dict(
        access_date='2026-12-07',
        intake_id=args.intake_id,
        instrument_id=str(meta.get('instrument', {}).get('serial', 'SR-2357')),
        source_name='SpectroConsole',
        source_version=vstr,
        calibration_id=args.calibration_id,
        condition_id=args.condition_id or ('C-%s' % args.intake_id),
        acquired_at=acquired,
        dataset_role=args.dataset_role,
        pressure_pa=args.pressure_pa,
        exposure_s=window,
        quality_flags=flags,
        sha=sha,
    )
    manifest = yaml_manifest(ctx)
    with io.open(os.path.join(out, 'manifest.yaml'), 'w',
                 encoding='utf-8', newline='') as f:
        f.write(manifest)

    readme = u"""# ArSpecTwin EXP-AR 接入包（%s）

> 生成：2026-12-07 · 工具 `tools/export_arspectwin.py`
> 来源谱：`%s`
> 暗底：`%s`

## 这是什么

一条**汞灯验证谱**（不是等离子体样品谱）的 EXP-AR-v1.0.0 格式包，用来打通
ArSpecTwin 的机器校验链路。不是科学结论，不得作为 Ar 等离子体数据使用。

## 内容

| 文件 | 角色 | 真实性 |
|---|---|---|
| `sample.csv` | sample_spectrum | 真实采集（Hg 365 nm 附近，%d 点，窗口 %.6f s） |
| `dark.csv` | dark_spectrum | 真实暗底按波长插值后 × 窗口（原暗底 1 nm 步长） |
| `wlcal.csv` | wavelength_calibration | 真实扫描点 + 常数不确定度 %.2f nm |
| `ilsf.csv` | ilsf_calibration | 真实 FWHM（365/404/435/546，10 µm 缝），Lorentz 分数**未测** |
| `response.csv` | relative_response_calibration | **占位**：平坦 1.0，不确定度 1.0（完全未知） |
| `mask.csv` | detector_mask | **占位**：单通道 PMT，无像素阵列 |

## 人类复核必须注意（这四项不补齐，不得批准）

1. `relative_response` 是占位，不是实测 → 需要标准灯标定；
2. `detector_mask` 语义不适用（扫描式单色仪 + 单通道 PMT）；
3. `pressure_Pa` = %.0f Pa 是**环境大气压**（Hg 灯在空气中），不是等离子体腔压；
4. `ilsf` 只有 365–546 nm，且 Lorentz 分数填 0.0 是"纯 Gaussian 假设"，不是测量值。

## 接入方法

把本目录整体复制到 ArSpecTwin 仓库内（例如 `data/raw/arspectwin_intake_20261207/`），
然后在 ArSpecTwin 根目录跑其 intake 检查（manifest_path / data_root 都用仓库相对路径）。
不要直接对跨仓库绝对路径调用 —— 它的 `_resolve_repo_relative` 会拒绝。
""" % (args.intake_id, os.path.basename(args.spectrum),
       os.path.basename(args.dark), len(wls), window,
       args.wl_uncertainty_nm, args.pressure_pa)
    with io.open(os.path.join(out, 'README.md'), 'w',
                 encoding='utf-8', newline='') as f:
        f.write(readme)

    print('OK  %s' % out)
    print('  sample %d 点  %.3f~%.3f nm  window=%.6f s'
          % (len(wls), wls[0], wls[-1], window))
    print('  dark counts %.0f~%.0f  sample counts %.0f~%.0f'
          % (min(dark_counts), max(dark_counts), min(counts), max(counts)))
    for name in sorted(sha):
        print('  %-12s %s' % (name, sha[name]))
    print('  manifest.yaml 已生成（human_review.status=pending）')


if __name__ == '__main__':
    main()
