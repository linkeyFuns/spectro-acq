# -*- coding: utf-8 -*-
"""P4 索引与检索验收：能不能在几千文件里**准确**找到想要的数据。

判据设计原则：每条都能证伪，且**不复用被测代码的判断**。
例如"按轴范围检索对不对"不是看它返回了几条，而是拿 SQL 结果与
遍历 axes 表独立算出的集合逐一对齐。

覆盖
----
  A 全量建库：文件/对象计数、零拒绝、条件入库、原始目录哈希不变
  B 检索：轴区间重叠语义、组合条件、峰位、默认作用域
  C 增量：第二轮全跳过、改一个只重解析一个
  D 一致性：缺失/内容变化/未登记三类各就各位，且不删任何文件
  E 闭环：检索结果 → 批处理清单 → 实际跑通
  F 规则包可替换：换一套规则，role 变化但对象不变（核心零改动）
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
ROOT = os.path.dirname(PLATFORM)
sys.path.insert(0, PLATFORM)
sys.path.insert(0, HERE)

from poc2_import_probe import digest_of, snapshot                    # noqa: E402
from spectra_core import cli                                        # noqa: E402
from spectra_core.index import Index                                # noqa: E402
from spectra_core.query import Criteria                             # noqa: E402

SNAP = os.path.join(ROOT, u'现场验证_SR430快照')
RULES = os.path.join(PLATFORM, 'rules', 'index', 'derived_default.json')
CHECKS = []


def add(name, ok, detail=''):
    CHECKS.append({'check': name, 'ok': bool(ok), 'detail': str(detail)})
    print('[%s] %-48s %s' % ('PASS' if ok else 'FAIL', name, detail))


def _ids(idx, criteria):
    return {r['id'] for r in idx.search(criteria)}


def _sql_ids(idx, sql, params=()):
    return {r[0] for r in idx.db.execute(sql, params)}


def main():
    tmp = tempfile.mkdtemp(prefix='spectra_p4_')
    db = os.path.join(tmp, 'snap.db')
    try:
        # ---------------- A 全量建库 ----------------
        before = snapshot()
        digest_before = digest_of(before)
        # 期望值一律从磁盘独立复算，不写死数字。
        # 原来这三条断言把 2721/2222/499 钉死，结果验的不再是索引能力，
        # 而是"这一批实验有没有再往目录里写文件"——11-20 之后现场继续跑，
        # 三个数字就一起失效了。判据要能被证伪，但不能被无关变量左右。
        n_disk = len(before)
        n_content = len({v[1] for v in before.values()})
        t0 = time.time()
        idx = Index(db)
        stat = idx.build([SNAP], incremental=False, rules_path=RULES)
        build_s = time.time() - t0
        add('A1 磁盘文件全部登记、零错误',
            stat['seen'] == n_disk and stat['files'] == n_disk
            and stat['errors'] == 0,
            'seen=%d files=%d 磁盘=%d errors=%d %.1fs'
            % (stat['seen'], stat['files'], n_disk, stat['errors'], build_s))
        # "零拒绝"不是"没有 F4"：F4 正是要收进来的那一档（先存后解、可挂解析器
        # 升级）。所以验的是 F4 对象确实落在 objects 表、且 files 表里以
        # role='unparsed' 登记了它们，而不是查 unparsed 计数为 0。
        n_unparsed_role = idx.db.execute(
            "SELECT COUNT(*) FROM files WHERE role='unparsed'").fetchone()[0]
        add('A2 零拒绝：F4 也进库（可检索、可升级）',
            stat['fidelity'].get('F4', 0) > 0
            and stat['errors'] == 0 and n_unparsed_role > 0,
            'F4 对象=%d；其中 %d 个文件按 unparsed 首次登记（其余是'
            '与已有内容重复，files 表记 duplicate）；errors=%d'
            % (stat['fidelity'].get('F4', 0), n_unparsed_role,
               stat['errors']))
        add('A3 同内容多路径合并为同一对象',
            stat['objects'] == n_content,
            'objects=%d 内容去重=%d 重复路径=%d'
            % (stat['objects'], n_content, n_disk - n_content))
        add('A4 条件入库（不是"有列头没内容"）',
            stat['conditions'] > 20000,
            'conditions=%d' % stat['conditions'])
        keys = {r[0] for r in idx.db.execute('SELECT DISTINCT key FROM conditions')}
        add('A5 条件键是字段名，不是整句注释',
            all(' ' not in k for k in keys) and len(keys) >= 50,
            'keys=%d' % len(keys))
        bwth = [r[0] for r in idx.db.execute(
            "SELECT value FROM conditions WHERE key='BWTH' GROUP BY value LIMIT 6")]
        add('A6 BWTH 值未被说明文字污染', all(len(v) <= 6 for v in bwth),
            'values=%s' % bwth)
        after = snapshot()
        add('A7 原始目录哈希前后一致（只读）',
            digest_of(after) == digest_before,
            'digest=%s…' % digest_before[:16])

        # ---------------- B 检索 ----------------
        # B1 轴区间"重叠"语义：与独立遍历 axes 表的集合逐一对齐
        c = Criteria(axis_quantity='wavelength', axis_min=600, axis_max=700)
        got = _ids(idx, c)
        exp = _sql_ids(idx,
                       "SELECT DISTINCT o.id FROM objects o JOIN axes a ON a.object_id=o.id "
                       "JOIN files f ON f.object_id=o.id "
                       "WHERE a.quantity='wavelength' AND a.vmax>=600 AND a.vmin<=700 "
                       "AND f.role IN ('primary','duplicate')")
        add('B1 轴区间检索与独立复算一致',
            got == exp and len(got) > 0, 'n=%d 差集=%d' % (len(got), len(got ^ exp)))

        # B2 组合条件：三个条件同时成立
        c2 = Criteria(fidelity=['F0'], sigma=['poisson'],
                      axis_quantity='wavelength', axis_min=600, axis_max=700)
        got2 = _ids(idx, c2)
        exp2 = _sql_ids(idx,
                        "SELECT DISTINCT o.id FROM objects o JOIN axes a ON a.object_id=o.id "
                        "JOIN files f ON f.object_id=o.id "
                        "WHERE o.fidelity='F0' AND o.sigma_origin='poisson' "
                        "AND a.quantity='wavelength' AND a.vmax>=600 AND a.vmin<=700 "
                        "AND f.role IN ('primary','duplicate')")
        add('B2 组合条件（保真度+σ档+轴区间）一致',
            got2 == exp2 and len(got2) > 0, 'n=%d' % len(got2))

        # B3 条件 KV 等值与包含
        c3 = Criteria(conditions=[('BWTH', '=', '14')])
        got3 = _ids(idx, c3)
        c3b = Criteria(conditions=[('BWTH', '~', '14')])
        got3b = _ids(idx, c3b)
        add('B3 条件检索：等值命中且不超过包含口径',
            0 < len(got3) <= len(got3b), 'eq=%d like=%d' % (len(got3), len(got3b)))

        # B4 峰位检索：先在样本上建峰位索引，再用已知峰位反查
        pk = idx.build_peaks(axis_quantity='wavelength')
        if pk['peaks'] == 0:
            add('B4 峰位检索命中', False, 'peaks=0')
        else:
            pos = idx.db.execute('SELECT position, object_id FROM peaks LIMIT 1').fetchone()
            got4 = _ids(idx, Criteria(peak=pos[0], peak_tol=0.05))
            add('B4 峰位检索命中对应文件', pos[1] in got4,
                'peak=%.3f n=%d' % (pos[0], len(got4)))

        # B5 默认作用域不含派生件与 F4
        default_ids = _ids(idx, Criteria())
        all_ids = _ids(idx, Criteria(scope='all'))
        bad = _sql_ids(idx,
                       "SELECT object_id FROM files GROUP BY object_id "
                       "HAVING SUM(CASE WHEN role IN ('primary','duplicate') "
                       "THEN 1 ELSE 0 END)=0")
        add('B5 默认只返回主数据，--all 才含派生/未解析',
            default_ids < all_ids and not (default_ids & bad),
            'default=%d all=%d 越界=%d'
            % (len(default_ids), len(all_ids), len(default_ids & bad)))
        idx.close()

        # ---------------- C 增量 ----------------
        sub = os.path.join(tmp, 'inc')
        os.makedirs(sub)
        src = os.path.join(PLATFORM, 'poc', '_p2', 'in', 'raw')
        picked = ['native.csv', 'native_tab.tsv']
        for n in picked:
            shutil.copy2(os.path.join(src, n), os.path.join(sub, n))
        db2 = os.path.join(tmp, 'inc.db')
        i2 = Index(db2)
        s1 = i2.build([sub], incremental=False, rules_path=RULES)
        s2 = i2.build([sub], incremental=True, rules_path=RULES)
        add('C1 第二轮全部跳过（增量不是"再跑一遍"）',
            s2['skipped'] == s1['seen'] and s2['parsed'] == 0,
            'skipped=%d parsed=%d' % (s2['skipped'], s2['parsed']))
        time.sleep(0.01)
        with open(os.path.join(sub, picked[0]), 'a', encoding='utf-8') as f:
            f.write('\n')
        s3 = i2.build([sub], incremental=True, rules_path=RULES)
        add('C2 只重解析被改的那一个', s3['parsed'] == 1 and s3['skipped'] == 1,
            'parsed=%d skipped=%d' % (s3['parsed'], s3['skipped']))
        i2.close()

        # ---------------- D 一致性 ----------------
        d = os.path.join(tmp, 'chk')
        os.makedirs(d)
        d_src = [os.path.join(src, 'native.csv'),
                 os.path.join(PLATFORM, 'poc', '_p2', 'in', 'ext_tab.tsv'),
                 os.path.join(PLATFORM, 'poc', '_p2', 'in', 'ext_two_col.csv')]
        for p in d_src:
            shutil.copy2(p, os.path.join(d, os.path.basename(p)))
        db3 = os.path.join(tmp, 'chk.db')
        i3 = Index(db3)
        i3.build([d], incremental=False, rules_path=RULES)
        with open(os.path.join(d, 'ext_tab.tsv'), 'a', encoding='utf-8') as f:
            f.write('\n')
        os.remove(os.path.join(d, 'ext_two_col.csv'))
        shutil.copy2(os.path.join(src, 'native_tab.tsv'), os.path.join(d, 'new.tsv'))
        # 只改 mtime 不改内容
        os.utime(os.path.join(d, 'native.csv'), (time.time() + 5, time.time() + 5))
        rep = i3.check([d])
        add('D1 缺失/内容变化/未登记三类分开报',
            len(rep['missing']) == 1 and len(rep['changed']) == 2
            and len(rep['orphan']) == 1,
            'missing=%d changed=%d orphan=%d'
            % (len(rep['missing']), len(rep['changed']), len(rep['orphan'])))
        notes = ' '.join(x['note'] for x in rep['changed'])
        add('D2 仅时间戳变化与内容变化能区分',
            u'仅时间戳' in notes and u'内容已变' in notes, notes[:60])
        add('D3 检查不删除、不移动任何文件',
            os.path.isfile(os.path.join(d, 'ext_tab.tsv'))
            and os.path.isfile(os.path.join(d, 'new.tsv'))
            and os.path.isfile(os.path.join(d, 'native.csv')),
            '三个仍在磁盘上的文件都还在（唯一缺失的那个是测试自己删的）')
        i3.close()

        # ---------------- E 闭环 ----------------
        db4 = os.path.join(tmp, 'snap2.db')
        i4 = Index(db4)
        i4.build([SNAP], incremental=False, rules_path=RULES)
        list_path = os.path.join(tmp, 'pick.txt')
        out_dir = os.path.join(tmp, 'out')
        rc1 = cli.main(['find', '--db', db4, '--fidelity', 'F0', '--n-min', '100',
                        '--limit', '3', '--files', list_path, '--quiet'])
        n_lines = sum(1 for ln in open(list_path, encoding='utf-8') if ln.strip())
        rc2 = cli.main(['batch', '@' + list_path, '--out', out_dir, '--no-plot'])
        ok_files = os.path.isdir(out_dir) and any(
            f.endswith('.curves.csv') for f in os.listdir(out_dir))
        add('E1 检索结果可直接作为批处理输入',
            rc1 == 0 and rc2 == 0 and 0 < n_lines <= 3 and ok_files,
            'files=%d rc=%s/%s' % (n_lines, rc1, rc2))
        i4.close()

        # ---------------- F 规则包可替换 ----------------
        empty_rules = os.path.join(tmp, 'empty_rules.json')
        with open(empty_rules, 'w', encoding='utf-8') as f:
            json.dump({'name': 'empty', 'version': '1', 'derived': []}, f)
        db5 = os.path.join(tmp, 'norule.db')
        i5 = Index(db5)
        s5 = i5.build([os.path.join(PLATFORM, 'poc', '_p2')],
                      incremental=False, rules_path=empty_rules)
        obj_with = Index(os.path.join(tmp, 'withrule.db'))
        s6 = obj_with.build([os.path.join(PLATFORM, 'poc', '_p2')],
                            incremental=False, rules_path=RULES)
        add('F1 换规则包：role 变，对象数不变（核心不掺和）',
            s5['objects'] == s6['objects']
            and s5['roles'].get('derived', 0) == 0
            and s6['roles'].get('derived', 0) > 0,
            'objects=%d 规则包 derived=%d / 空规则 derived=%d'
            % (s5['objects'], s6['roles'].get('derived', 0),
               s5['roles'].get('derived', 0)))
        obj_with.close()
        i5.close()

        out = {'poc': 'P4 index & query', 'all_passed': all(c['ok'] for c in CHECKS),
               'checks': CHECKS,
               'metrics': {'files': stat['files'], 'objects': stat['objects'],
                           'conditions': stat['conditions'], 'peaks': pk['peaks'],
                           'build_s': round(build_s, 2),
                           'db_bytes': os.path.getsize(db)}}
        with open(os.path.join(HERE, 'p4_result.json'), 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print('-' * 64)
        print('all_passed = %s  (%d 项)' % (out['all_passed'], len(CHECKS)))
        return 0 if out['all_passed'] else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
