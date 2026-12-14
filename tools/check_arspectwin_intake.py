# -*- coding: utf-8 -*-
"""本地复刻 ArSpecTwin EXP-AR-v1.0.0 的机器校验规则（只读）。

用途：在没有 ArSpecTwin 仓库/依赖的机器上，先确认导出包能不能过 intake。
★ 这不是 ArSpecTwin 本体；规则按 `src/arspectwin/experiment/intake.py` 复刻，
   两者不一致时以 ArSpecTwin 为准。

用法（需要 PyYAML）：
    C:\\...\\Python313\\python.exe tools\\check_arspectwin_intake.py <包目录>
"""
from __future__ import print_function

import csv
import datetime
import hashlib
import io
import math
import os
import re
import sys

try:
    import yaml
except ImportError:
    raise SystemExit('需要 PyYAML：用系统 Python313 跑，不要用 py32')

ROLES = {'sample_spectrum', 'dark_spectrum', 'detector_mask',
         'wavelength_calibration', 'ilsf_calibration',
         'relative_response_calibration'}
REQUIRED = {
    'detector_mask': {'pixel_index', 'saturated', 'bad_pixel', 'cosmic_ray'},
    'wavelength_calibration': {'pixel_index', 'wavelength_m',
                               'wavelength_standard_uncertainty_m'},
    'ilsf_calibration': {'wavelength_m', 'ilsf_fwhm_m', 'ilsf_lorentz_fraction'},
    'relative_response_calibration': {'wavelength_m', 'relative_response',
                                      'relative_standard_uncertainty'},
}
FILE_FIELDS = ('file_id role relative_path sha256 source_name source_version '
               'access_date license_status columns units').split()
OK, BAD = [], []


def ok(msg):
    OK.append(msg)
    print('  ok   %s' % msg)


def bad(msg):
    BAD.append(msg)
    print('  FAIL %s' % msg)


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


def read_csv(path, columns):
    with io.open(path, 'r', encoding='utf-8-sig', newline='') as f:
        r = csv.reader(f)
        try:
            header = next(r)
        except StopIteration:
            raise ValueError('CSV 为空')
        if tuple(header) != tuple(columns):
            raise ValueError('表头与 manifest columns 不一致：%s vs %s'
                             % (header, columns))
        rows = list(r)
    if not rows:
        raise ValueError('CSV 无数据行')
    vals = {c: [] for c in header}
    for i, row in enumerate(rows, 2):
        if len(row) != len(header) or any(v.strip() == '' for v in row):
            raise ValueError('第 %d 行不完整' % i)
        for c, raw in zip(header, row):
            try:
                v = float(raw)
            except ValueError:
                raise ValueError('第 %d 行 %s 非数值' % (i, c))
            if not math.isfinite(v):
                raise ValueError('第 %d 行 %s 非有限' % (i, c))
            vals[c].append(v)
    # 轴与量规则（与 intake.py 同序）
    if 'pixel_index' in vals:
        p = vals['pixel_index']
        if any(v < 0 or not float(v).is_integer() for v in p):
            raise ValueError('pixel_index 必须是非负整数')
        if any(b <= a for a, b in zip(p, p[1:])):
            raise ValueError('pixel_index 必须严格递增')
    if 'wavelength_m' in vals:
        w = vals['wavelength_m']
        if any(v <= 0 for v in w):
            raise ValueError('wavelength_m 必须 >0')
        if any(b <= a for a, b in zip(w, w[1:])):
            raise ValueError('wavelength_m 必须严格递增')
    for c in ('counts', 'wavelength_standard_uncertainty_m',
              'relative_response', 'relative_standard_uncertainty'):
        if c in vals and any(v < 0 for v in vals[c]):
            raise ValueError('%s 必须 >=0' % c)
    if 'ilsf_fwhm_m' in vals and any(v <= 0 for v in vals['ilsf_fwhm_m']):
        raise ValueError('ilsf_fwhm_m 必须 >0')
    if 'ilsf_lorentz_fraction' in vals and any(
            v < 0 or v > 1 for v in vals['ilsf_lorentz_fraction']):
        raise ValueError('ilsf_lorentz_fraction 必须在 [0,1]')
    for c in ('saturated', 'bad_pixel', 'cosmic_ray'):
        if c in vals and any(v not in (0.0, 1.0) for v in vals[c]):
            raise ValueError('%s 只能 0/1' % c)
    return len(rows)


def main():
    if len(sys.argv) != 2:
        raise SystemExit('用法：check_arspectwin_intake.py <包目录>')
    root = os.path.abspath(sys.argv[1])
    mpath = os.path.join(root, 'manifest.yaml')
    with io.open(mpath, 'r', encoding='utf-8') as f:
        m = yaml.safe_load(f)
    print('manifest: %s' % mpath)
    for k in ('schema_version', 'intake_id', 'experiment_protocol_id',
              'instrument_id', 'files', 'calibration_bundles',
              'measurements', 'human_review'):
        if k not in m:
            bad('manifest 缺字段 %s' % k)
    if BAD:
        return finish()

    by_id = {}
    for rec in m['files']:
        for k in FILE_FIELDS:
            if k not in rec:
                bad('文件记录缺 %s' % k)
        fid = rec.get('file_id', '?')
        role = rec.get('role')
        if role not in ROLES:
            bad('%s role 非法：%s' % (fid, role))
        tag = rec.get('sha256', '')
        if not re.match(r'^sha256:[0-9a-f]{64}$', tag):
            bad('%s sha256 格式错' % fid)
        rel = rec.get('relative_path', '')
        if '\\' in rel or rel.startswith('/') or '..' in rel.split('/'):
            bad('%s relative_path 必须是 POSIX 相对路径' % fid)
        path = os.path.join(root, *rel.split('/'))
        if not os.path.isfile(path):
            bad('%s 文件不存在：%s' % (fid, rel))
            continue
        if tag != 'sha256:' + sha(path):
            bad('%s SHA-256 不匹配' % fid)
        cols = rec.get('columns') or []
        need = REQUIRED.get(role)
        if need and not need.issubset(set(cols)):
            bad('%s 缺必需列 %s' % (fid, sorted(need - set(cols))))
        try:
            n = read_csv(path, cols)
            ok('%s %s %d 行' % (fid, role, n))
        except ValueError as e:
            bad('%s %s' % (fid, e))
        by_id[fid] = rec

    for b in m['calibration_bundles']:
        for key, role in (('wavelength_file_id', 'wavelength_calibration'),
                          ('ilsf_file_id', 'ilsf_calibration'),
                          ('relative_response_file_id',
                           'relative_response_calibration')):
            fid = b.get(key)
            rec = by_id.get(fid)
            if not rec:
                bad('calibration_bundle %s 指向不存在的 %s' % (key, fid))
            elif rec.get('role') != role:
                bad('calibration_bundle %s 角色应为 %s' % (key, role))
        if b.get('wavelength_medium') not in ('air', 'vacuum'):
            bad('wavelength_medium 非法')

    for meas in m['measurements']:
        for k in ('measurement_id', 'condition_id', 'replicate_id',
                  'acquired_at', 'dataset_role', 'spectrum_file_id',
                  'dark_file_id', 'calibration_id', 'pressure_Pa',
                  'exposure_s'):
            if k not in meas:
                bad('measurement 缺 %s' % k)
        at = str(meas.get('acquired_at', ''))
        try:
            datetime.datetime.fromisoformat(at)
        except ValueError:
            bad('acquired_at 不是 ISO8601：%s' % at)
        else:
            if at.endswith('Z') or re.search(r'[+-]\d{2}:\d{2}$', at):
                ok('acquired_at 带时区：%s' % at)
            else:
                bad('acquired_at 缺时区：%s' % at)
        if meas.get('dataset_role') not in ('development', 'validation',
                                            'blind_test'):
            bad('dataset_role 非法')
        if not (isinstance(meas.get('pressure_Pa'), (int, float))
                and meas['pressure_Pa'] > 0):
            bad('pressure_Pa 必须 >0')
        if not (isinstance(meas.get('exposure_s'), (int, float))
                and meas['exposure_s'] > 0):
            bad('exposure_s 必须 >0')
        for key in ('spectrum_file_id', 'dark_file_id', 'calibration_id'):
            if key == 'calibration_id':
                continue
            if meas.get(key) not in by_id:
                bad('measurement %s 指向不存在的文件' % key)

    hr = m['human_review']
    if hr.get('status') != 'pending':
        bad('human_review.status 初值应为 pending')
    else:
        ok('human_review.status = pending（等人工签署）')
    return finish()


def finish():
    print('\n== %d 项通过，%d 项失败 ==' % (len(OK), len(BAD)))
    if BAD:
        print('结论：机器校验不通过（FAIL）')
        sys.exit(1)
    print('结论：机器校验等价通过（ready_for_human_review）')
    print('注意：人类复核仍需拒收占位项（relative_response / detector_mask / pressure 语义）')


if __name__ == '__main__':
    main()
