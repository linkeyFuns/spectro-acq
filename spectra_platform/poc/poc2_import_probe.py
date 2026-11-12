# -*- coding: utf-8 -*-
"""PoC-2 只读导入探针 —— 不是产品实现。

对应 P1技术栈选型评估_20261112.md §7 的 PoC-2：
  用黄金样本集 G01-G08 做只读导入 + 前后哈希快照。

判据：
  1. 采集目录哈希前后完全一致（原始一个字节没动）；
  2. 每个样本能被只读解析出客观特征，并落到期望保真度；
  3. 全程不写、不移、不改名、不删除采集目录中的任何文件。

纪律：
  - 只用只读方式打开；输出全部落在脚本所在 poc/ 目录；
  - 保真度判定规则在下方 RULES 里显式列出，属验证用启发式，
    不是《数据导入扩展规范 v1》的产品实现；
  - 不 import 采集端任何模块，不解析仪器，不联网。
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SNAP = os.path.join(ROOT, u'现场验证_SR430快照')

KINDS = ('spectrum', 'timescan', 'monitor', 'darkbase', 'darkscan',
         'wlcal', 'hgcheck', 'discscan')
STATUS_RE = re.compile(r'_(?:aborted|terminated|incomplete|fail\d*)(?:-\d+)?_')
CJK_RE = re.compile(u'[\u4e00-\u9fff]')

# 黄金样本集 v1 的 G01-G08；expect 为样本集原文所定期望等级
SAMPLES = [
    ('G01', u'现场验证_SR430快照/spectrum_200-1000nm_step0.1nm_grAuto_bwth14_20261022112443.csv', 'F0'),
    ('G02', u'现场验证_SR430快照/spectrum_20260923_1932_hwtest.csv', 'F0'),
    ('G03', u'现场验证_SR430快照/timescan_20261008_132847_ts132836.csv', 'F0'),
    ('G04', u'现场验证_SR430快照/discscan_dclv-0.006to0.004V_step0.001V_nrec3_aborted_20261029104716.csv', 'F1'),
    ('G05', u'现场验证_SR430快照/discscan_dclv-0.006to0.004V_step0.001V_nrec3_fail1_20261029104746.csv', 'F1'),
    ('G06', u'现场验证_SR430快照/aba_20260923_1013.csv', 'F2/F3'),
    ('G07', u'现场验证_SR430快照/baseline_200-1000nm_standard_stitched_20261022.csv', 'F1'),
    ('G08', u'现场验证_SR430快照/dark_2A_HVoff_20260921_1434.csv', 'F2'),
]

# 验证用分级规则（显式列出，避免"自己定规则自己验"的黑箱）
# ★ 第二版修订：第一版把"可识别轴"写死成波长/时间那套词表，把 G08 的
#   `bin,count`（1024-bin 原始计数）误判为 F3 —— 正是契约禁止写死自变量的坑；
#   同时第一版按"文件名是否在 KINDS 白名单"降级，违反"内容优先于名字"公理。
#   改为：按轴名是否自描述 + 是否有上下文判定，而不是按名字判定。
RULES = [
    'R1 轴分三档：自描述轴（wavelength_nm / wl_nm / dclv_v / time_iso / bin 等，含 *_nm / *_v 后缀）→ 不需模板；需模板轴（abs_time / step / index 等）→ F2；不可识别 → F3',
    'R2 有 cps_sigma → 不确定度原生完整；否则有 total_counts → 按 cps/√N 重建。**21:25 定案：重建不降级**，但须标"重建"、不得当原生不确定度',
    'R3 降级依据是"语义是否真的靠推测"，不是文件名：非规范命名但列头自描述 + 有注释上下文 → 仍可 F1；无任何上下文 → F2',
    'R4 状态段（aborted/terminated/incomplete/fail）只影响 Quality，不改保真度等级',
    'R5 综合（21:25 定案后）：自描述轴+规范命名+(原生σ或重建σ)+无状态→F0；状态段→F1；非规范命名+有上下文→F1；非规范命名+无上下文→F2；需模板轴→F2；仅数值块→F3',
    'R6 bin 索引是平台合法自变量（配 T_BIN 可换算时间轴），不得因"不是波长"判 F3',
    'R7 老格式命名（`_YYYYMMDD_HHMM`，2026-10-22 前）只记为"溯源不全"客观特征，由 Quality 标记，**不降保真度** —— 与 G01（同期文件、期望 F0）同口径；不得再造一条无契约依据的降级规则',
]

SELF_DESCRIBING_AXES = ('wavelength_nm', 'wl_nm', 'dclv_v', 'time_iso', 'bin')
TEMPLATE_AXES = ('abs_time', 'elapsed_s', 'step', 'index', 'time', 'wl')
LEGACY_RE = re.compile(r'_\d{8}_\d{4,6}(?:_|$)')
NEW_STAMP_RE = re.compile(r'_\d{14}(?:_|\.)')


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def snapshot():
    """只读遍历采集目录，返回 {相对路径: [字节数, sha256]}。"""
    out = {}
    for base, _dirs, files in os.walk(SNAP):
        for name in files:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, SNAP).replace('\\', '/')
            out[rel] = [os.path.getsize(full), sha256_of(full)]
    return out


def digest_of(snap):
    """对排序后的 路径:哈希 串再取一次摘要，作为整目录指纹。"""
    h = hashlib.sha256()
    for rel in sorted(snap):
        h.update(('%s:%s\n' % (rel, snap[rel][1])).encode('utf-8'))
    return h.hexdigest()


def decode_head(path, n=40):
    """只读前 n 行文本；返回 (行列表, 编码)。"""
    lines = []
    with open(path, 'rb') as f:
        for _i, raw in enumerate(f):
            if _i >= n:
                break
            lines.append(raw)
    for enc in ('utf-8', 'gbk'):
        try:
            return [ln.decode(enc).rstrip('\r\n') for ln in lines], enc
        except UnicodeDecodeError:
            continue
    return [ln.decode('utf-8', errors='replace').rstrip('\r\n') for ln in lines], 'replace'


def probe(rel):
    """只读提取客观特征 + 按 RULES 推导等级。不写任何文件。"""
    full = os.path.join(ROOT, rel)
    item = {'path': rel, 'exists': os.path.isfile(full)}
    if not item['exists']:
        item['observed'] = None
        item['diagnostics'] = ['文件不存在——黄金样本集路径需回填']
        return item
    head, enc = decode_head(full)
    item['encoding'] = enc
    item['bytes'] = os.path.getsize(full)
    comments = [ln for ln in head if ln.lstrip().startswith('#')]
    item['comment_lines_in_head'] = len(comments)
    item['comment_has_cjk'] = bool(CJK_RE.search(''.join(comments)))
    header = None
    for ln in head:
        s = ln.strip()
        if s and not s.startswith('#') and ',' in s:
            header = s
            break
    cols = [c.strip() for c in header.split(',')] if header else []
    item['header'] = header
    item['columns'] = cols
    item['n_columns'] = len(cols)
    item['axis_candidate'] = cols[0] if cols else None
    item['has_cps_sigma'] = 'cps_sigma' in cols
    item['has_total_counts'] = 'total_counts' in cols
    item['has_total_only'] = ('total' in cols and 'total_counts' not in cols)
    name = os.path.basename(rel)
    item['kind_known'] = any(name.startswith(k + '_') for k in KINDS)
    item['status_segment'] = bool(STATUS_RE.search(name))
    item['legacy_name'] = bool(LEGACY_RE.search(name)) and not bool(NEW_STAMP_RE.search(name))

    # 数据行数（表头之后的非注释行；整文件只读计数）
    data_rows = 0
    with open(full, 'rb') as f:
        for raw in f:
            s = raw.strip()
            if not s or s.startswith(b'#'):
                continue
            if b',' in s:
                data_rows += 1
    item['comma_rows_total'] = data_rows

    axis0 = cols[0] if cols else None
    axis_self = bool(axis0) and (axis0 in SELF_DESCRIBING_AXES or
                                 axis0.endswith('_nm') or axis0.endswith('_v'))
    axis_template = bool(axis0) and axis0 in TEMPLATE_AXES
    has_context = item['comment_lines_in_head'] > 0
    sigma_native = item['has_cps_sigma']
    sigma_rebuild = item['has_total_counts']
    diag = []
    if sigma_rebuild and not sigma_native:
        diag.append(u'无 cps_sigma 列，按 total_counts 重建 σ；21:25 定案：重建不降级，仍可 F0，但须标"重建"、不得当原生不确定度')
    if item['status_segment']:
        diag.append('状态段：残缺数据可见可检索，不进正式统计')
    if item['legacy_name']:
        diag.append(u'老格式命名（2026-10-22 前）：溯源四件套缺失，记入 Quality，不降保真度')
    if axis_self:
        if (item['kind_known'] and (sigma_native or sigma_rebuild)
                and not item['status_segment']):
            observed = 'F0'
        elif item['kind_known']:
            observed = 'F1'
        elif has_context:
            observed = 'F1'
            diag.append('非规范命名但列头自描述 + 注释上下文：语义不靠推测')
        else:
            observed = 'F2'
            diag.append('非规范命名且无注释上下文：条件与溯源未知')
    elif axis_template:
        observed = 'F2'
        diag.append('轴名需模板/推测（%s）：推测项须逐项标待确认' % axis0)
    else:
        observed = 'F3'
        diag.append('列头第一列不是可识别自变量：仅数值块可用')
    if axis0 == 'bin':
        diag.append('bin 索引为平台合法自变量（配 T_BIN 可换算时间轴），不得因不是波长判 F3')
    if not sigma_native and not sigma_rebuild:
        diag.append('无 σ 列且无 total_counts：不得伪造不确定度')
    if not item['comment_has_cjk'] and comments:
        diag.append('注释头为英文自由文本：需按头格式分派解析器')
    item['observed'] = observed
    item['diagnostics'] = diag
    return item


def main():
    if not os.path.isdir(SNAP):
        print(json.dumps({'status': 'error', 'msg': 'snapshot dir missing'},
                         ensure_ascii=False))
        return
    before = snapshot()
    d_before = digest_of(before)
    with open(os.path.join(HERE, 'poc2_snapshot_before.json'), 'w',
              encoding='utf-8') as f:
        json.dump({'root': u'现场验证_SR430快照', 'digest': d_before,
                   'files': before}, f, ensure_ascii=False, indent=1)

    results = []
    for sid, rel, expect in SAMPLES:
        p = probe(rel)
        p['id'] = sid
        p['expect'] = expect
        if expect and p['observed']:
            if '/' in expect:
                p['match'] = p['observed'] in expect.split('/')
            else:
                p['match'] = (p['observed'] == expect)
        else:
            p['match'] = None
        results.append(p)

    after = snapshot()
    d_after = digest_of(after)
    changed = []
    for rel in sorted(set(before) | set(after)):
        if before.get(rel) != after.get(rel):
            changed.append(rel)

    findings = []
    for p in results:
        if p['match'] is False:
            findings.append('%s 期望 %s，实测 %s：%s' %
                            (p['id'], p['expect'], p['observed'],
                             '；'.join(p['diagnostics']) or '无诊断'))
        if p['match'] is None:
            findings.append('%s 样本集未定义保真度等级（需回填）' % p['id'])

    out = {
        'status': 'ok',
        'poc': 'PoC-2 只读导入 + 前后哈希断言',
        'snapshot': {
            'files': len(before),
            'total_bytes': sum(v[0] for v in before.values()),
            'digest_before': d_before,
            'digest_after': d_after,
            'identical': d_before == d_after and not changed,
            'changed_files': changed,
        },
        'rules': RULES,
        'samples': results,
        'findings': findings,
        'limitations': [
            '探针的分级规则是验证用启发式，不是产品导入器实现；产品规则待 P1 S1 落地并用全样本回归',
            '仅覆盖 G01-G08；G09-G16 与 B/C 组注入用例未跑',
            '哈希断言为同进程前后两次独立计算，未覆盖"外部进程同时改写"的场景',
        ],
    }
    with open(os.path.join(HERE, 'poc2_result.json'), 'w',
              encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({
        'status': out['status'],
        'snapshot': out['snapshot'],
        'samples': [{'id': p['id'], 'expect': p['expect'],
                     'observed': p['observed'], 'match': p['match'],
                     'columns': p.get('n_columns'),
                     'has_cps_sigma': p.get('has_cps_sigma')}
                    for p in results],
        'findings': findings,
    }, ensure_ascii=False))


if __name__ == '__main__':
    main()
