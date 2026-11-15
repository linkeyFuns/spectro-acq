# -*- coding: utf-8 -*-
"""P4 第二阶段验收：人工补录与备份恢复。

这一阶段的真正风险不是"功能没做"，而是**静默丢信息**：
补录只活在可重建的索引里（重建即丢）、人填的值顶掉仪器值（原始记录被改写）、
备份"看起来成功"但恢复后少一批字段。所以判据全部围绕"少没少、混没混"。

判据设计原则与第一阶段一致：能证伪，且**不复用被测代码的判断**。
"恢复后一致"不是看 restore 自己报 ok，而是独立开 sqlite 逐条比对三张表。

覆盖
----
  A 补录事实源：只追加、who 必填、时间由程序生成、撤销留痕
  B 来源分离：人工值与仪器值并存、不覆盖、冲突可点名、检索可分来源
  C 时序无关：先补录后建库也能挂上（新数据先登记样品是正常顺序）
  D 备份恢复：删库后恢复，补录/条件/冲突逐条一致；原始目录零改动
  E 恢复的拒绝路径：目标库已存在、备份被篡改、源目录缺失
"""
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
ROOT = os.path.dirname(PLATFORM)
sys.path.insert(0, PLATFORM)
sys.path.insert(0, HERE)

from spectra_core import annotate, cli                               # noqa: E402
from spectra_core.index import Index, restore                        # noqa: E402
from spectra_core.query import Criteria                              # noqa: E402

RULES = os.path.join(PLATFORM, 'rules', 'index', 'derived_default.json')
CHECKS = []


def digest_of(root):
    """目录指纹：路径 + 内容哈希。用来断言"恢复只读不写"。"""
    h = hashlib.sha256()
    entries = []
    for base, _dirs, files in os.walk(root):
        for name in files:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, root).replace('\\', '/')
            with open(full, 'rb') as f:
                entries.append((rel, hashlib.sha256(f.read()).hexdigest()))
    for rel, sha in sorted(entries):
        h.update(('%s:%s\n' % (rel, sha)).encode('utf-8'))
    return h.hexdigest()


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': detail})
    print(u'[%s] %-46s %s' % ('PASS' if ok else 'FAIL', name, detail))


def dump(db_path):
    """独立读库：不经过 Index 的任何方法，避免"用被测代码验证被测代码"。"""
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    out = {}
    for tag, sql in (
            ('conditions',
             'SELECT object_id,key,value,source FROM conditions ORDER BY 1,2,3,4'),
            ('conflicts',
             'SELECT object_id,key,value_text,kind FROM conflicts ORDER BY 1,2,3'),
            ('annotations',
             'SELECT sha256,key,value,who,when_ts FROM annotations ORDER BY 1,2'),
            ('objects', 'SELECT id,sha256 FROM objects ORDER BY id')):
        out[tag] = [tuple(r) for r in db.execute(sql)]
    db.close()
    return out


def _sha_of_copy(src, dst):
    """复制一份再算哈希：证明锚点只看内容，与路径无关。"""
    shutil.copy2(src, dst)
    with open(dst, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def make_fixture(root):
    """两个谱：一个有 KV 头（可与补录冲突），一个没有。"""
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, 'with_header.csv'), 'w',
              encoding='utf-8', newline='\n') as f:
        f.write('# BWTH=12 hv=-1000 gas=Ar\n')
        f.write('wavelength_nm,cps\n')
        f.write('\n'.join('%.1f,%.1f' % (400 + i, 100 + (i * 7) % 50)
                          for i in range(120)))
        f.write('\n')
    with open(os.path.join(root, 'plain.csv'), 'w',
              encoding='utf-8', newline='\n') as f:
        f.write('wavelength_nm,cps\n')
        f.write('\n'.join('%.1f,%.1f' % (500 + i, 80 + (i * 11) % 40)
                          for i in range(120)))
        f.write('\n')
    return ['with_header.csv', 'plain.csv']


def run(tmp):
    data = os.path.join(tmp, 'data')
    names = make_fixture(data)
    before = digest_of(data)

    # ---------------- A 事实源 ----------------
    db = os.path.join(tmp, 'a.db')
    ann = os.path.join(tmp, 'a.annotations.jsonl')
    idx = Index(db, ann_path=ann)
    idx.build([data], incremental=False, rules_path=RULES)
    for n in names:
        idx.annotate(os.path.join(data, n), u'样品', u'靶1-A', u'阿七',
                     note=u'手工登记')
    n_lines = sum(1 for ln in open(ann, encoding='utf-8') if ln.strip())
    add('A1 补录落 append-only 文件，一行一条',
        n_lines == 2 and os.path.isfile(ann), 'lines=%d' % n_lines)

    rec = json.loads(open(ann, encoding='utf-8').readline())
    add('A2 记录带登记人与程序生成的时间',
        rec.get('who') == u'阿七' and len(rec.get('when', '')) == 19
        and rec.get('sha256') and rec.get('v') == 1,
        '%s / %s' % (rec.get('who'), rec.get('when')))

    try:
        annotate.append(ann, rec['sha256'], u'样品', u'X', who=u'')
        ok_who = False
        detail_who = u'空 who 竟然写进去了'
    except ValueError as e:
        ok_who = u'who' in str(e)
        detail_who = str(e)[:40]
    add('A3 没有登记人直接拒绝写入', ok_who, detail_who)

    idx.annotate(os.path.join(data, 'plain.csv'), u'样品', u'靶1-A', u'阿七',
                 op=annotate.OP_UNSET)
    state = idx.annotation_state()[0]
    still = sum(len(v) for v in state.values())
    n_lines2 = sum(1 for ln in open(ann, encoding='utf-8') if ln.strip())
    add('A4 撤销生效但历史保留（记 3 条、有效 1 条）',
        n_lines2 == 3 and still == 1, 'records=%d active=%d' % (n_lines2, still))

    # ---------------- B 来源分离 ----------------
    idx.annotate(os.path.join(data, 'with_header.csv'), u'hv', u'-900', u'阿七',
                 note=u'面板读数复核')
    rows = idx.search(Criteria(conditions=[('hv', '=', '-900')],
                               cond_sources=['manual']))
    hdr = idx.search(Criteria(conditions=[('hv', '=', '-1000')],
                              cond_sources=['header']))
    both = idx.search(Criteria(conditions=[('hv', '?', '')]))
    add('B1 人工值与仪器值并存，不互相覆盖',
        len(rows) == 1 and len(hdr) == 1 and len(both) == 1,
        'manual=%d header=%d 有该键=%d' % (len(rows), len(hdr), len(both)))

    d = dump(db)
    kinds = [c[3] for c in d['conflicts']]
    add('B2 冲突被点名为补录冲突，不是静默吞掉',
        'annotation' in kinds and 'condition' not in [
            k for k in kinds if k not in ('annotation', 'condition')],
        'kinds=%s' % sorted(set(kinds)))

    man = [r for r in d['annotations'] if r[1] == 'hv']
    add('B3 补录记录保留 who/time，可追溯到人',
        len(man) == 1 and man[0][3] == u'阿七' and man[0][4],
        '%s @ %s' % (man[0][3], man[0][4]) if man else u'缺失')

    c = Criteria(conditions=[('hv', '=', '-1000')], cond_sources=['manual'])
    add('B4 按来源过滤能区分"仪器报的"和"人填的"',
        len(idx.search(c)) == 0,
        '以 header 值查 manual 来源 = 0 命中')

    idx.close()

    # ---------------- C 先补录后建库 ----------------
    db2 = os.path.join(tmp, 'c.db')
    ann2 = os.path.join(tmp, 'c.annotations.jsonl')
    i2 = Index(db2, ann_path=ann2)
    sha_plain = i2._sha_of(os.path.join(data, 'plain.csv'))
    i2.annotate(os.path.join(data, 'plain.csv'), u'样品', u'先填后建', u'阿七')
    pre = i2.annotations()
    i2.build([data], incremental=False, rules_path=RULES)
    post = i2.search(Criteria(anno=[(u'样品', '=', u'先填后建')]))
    add('C1 先补录后建库：建库后自动挂上',
        len(pre) == 1 and not pre[0]['verified'] and len(post) == 1,
        '建库前 verified=%s，建库后命中 %d'
        % (pre[0]['verified'] if pre else '?', len(post)))
    add('C2 补录锚点是内容哈希，不是路径',
        sha_plain != i2._sha_of(os.path.join(data, 'with_header.csv'))
        and sha_plain == _sha_of_copy(os.path.join(data, 'plain.csv'),
                                     os.path.join(tmp, 'copy.csv')),
        '同内容异路径哈希相同、异内容哈希不同（%s…）' % sha_plain[:12])
    missing = i2.unannotated(u'样品')
    add('C3 能查"还没登记样品"的数据（本次应为 1 条）',
        len(missing) == 1, '未登记=%d' % len(missing))
    i2.close()

    # ---------------- D 备份恢复 ----------------
    bk = os.path.join(tmp, 'bk')
    i3 = Index(os.path.join(tmp, 'd.db'),
               ann_path=os.path.join(tmp, 'd.annotations.jsonl'))
    i3.build([data], incremental=False, rules_path=RULES)
    for n in names:
        i3.annotate(os.path.join(data, n), u'样品', u'靶2', u'阿七')
    i3.annotate(os.path.join(data, 'with_header.csv'), u'hv', u'-900', u'阿七')
    man_d = i3.backup(bk, copy_db=False)
    ref = dump(i3.path)
    n_before = {k: len(v) for k, v in ref.items()}
    i3.close()

    # 模拟事故：库与同目录补录一起没了
    os.remove(os.path.join(tmp, 'd.db'))
    rep = restore(bk, db_path=os.path.join(tmp, 'd.db'),
                  ann_path=os.path.join(tmp, 'd.annotations.jsonl'))
    got = dump(os.path.join(tmp, 'd.db'))
    same = {k: ref[k] == got[k] for k in ref}
    add('D1 删库后恢复：三张表逐条一致',
        all(same.values()) and rep['ok'],
        '状况=%s ok=%s' % ({k: v for k, v in same.items() if not v} or '全一致',
                           rep['ok']))
    add('D2 备份只带补录也能恢复（库是投影）',
        man_d['annotations_file'] and not man_d['db_file']
        and rep['rebuild'] and not rep['copied_db'],
        'rebuild=%s copied_db=%s' % (rep['rebuild'], rep['copied_db']))
    add('D3 恢复只重扫，原始数据目录零改动',
        digest_of(data) == before, '目录哈希前后一致')
    add('D4 补录条数与备份清单对得上',
        n_before['annotations'] == len(got['annotations']) == 3,
        '备份 %d / 恢复 %d（两份样品 + 一条 hv）'
        % (n_before['annotations'], len(got['annotations'])))

    # ---------------- E 拒绝路径 ----------------
    try:
        restore(bk, db_path=os.path.join(tmp, 'd.db'),
                ann_path=os.path.join(tmp, 'd.annotations.jsonl'))
        ok_exist, det_exist = False, u'目标库已存在却允许覆盖'
    except FileExistsError as e:
        ok_exist, det_exist = True, str(e)[:40]
    add('E1 目标库已存在时拒绝恢复（不擅自覆盖）', ok_exist, det_exist)

    bk2 = os.path.join(tmp, 'bk_bad')
    shutil.copytree(bk, bk2)
    with open(os.path.join(bk2, 'annotations.jsonl'), 'a',
              encoding='utf-8', newline='\n') as f:
        f.write('{"v":1,"sha256":"%s","key":"样品","value":"篡改",'
                '"who":"x","when":"2026-01-01 00:00:00","op":"set","note":""}\n'
                % ('0' * 64))
    try:
        restore(bk2, db_path=os.path.join(tmp, 'bad.db'), overwrite=True)
        ok_tamper, det_tamper = False, u'被篡改的备份竟然通过了'
    except ValueError as e:
        ok_tamper, det_tamper = True, str(e)[:40]
    add('E2 备份被篡改时校验失败，不恢复一半', ok_tamper, det_tamper)

    # 源目录不可访问：退回拷库，且要明说"语义未复核"
    bk3 = os.path.join(tmp, 'bk_withdb')
    i4 = Index(os.path.join(tmp, 'e.db'),
               ann_path=os.path.join(tmp, 'e.annotations.jsonl'))
    i4.build([data], incremental=False, rules_path=RULES)
    i4.annotate(os.path.join(data, 'plain.csv'), u'样品', u'S9', u'阿七')
    i4.backup(bk3, copy_db=True)
    i4.close()
    moved = os.path.join(tmp, 'moved_away')
    shutil.move(data, moved)
    rep3 = restore(bk3, db_path=os.path.join(tmp, 'e2.db'), overwrite=True)
    add('E3 源目录不可用时退回拷库，并明确标注语义未复核',
        rep3['copied_db'] and any(u'未按当前版本复核' in n
                                  for n in rep3['notes'])
        and len(dump(os.path.join(tmp, 'e2.db'))['annotations']) == 1,
        'copied_db=%s notes=%d' % (rep3['copied_db'], len(rep3['notes'])))
    shutil.move(moved, data)

    # CLI 层冒烟：命令行参数确实接到了这些能力
    rc = cli.main(['index', 'annotations', '--db', os.path.join(tmp, 'd.db'),
                   '--annotations', os.path.join(tmp, 'd.annotations.jsonl'),
                   '--key', u'样品'])
    add('E4 命令行能列出按键过滤的补录', rc == 0, 'rc=%d' % rc)


def main():
    tmp = tempfile.mkdtemp(prefix='spectra_p4b_')
    print(u'沙箱：%s' % tmp)
    try:
        run(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    n_ok = sum(1 for c in CHECKS if c['ok'])
    out = os.path.join(HERE, 'p4b_result.json')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump({'checks': CHECKS, 'passed': n_ok, 'total': len(CHECKS)},
                  f, ensure_ascii=False, indent=1)
    print('-' * 64)
    print('all_passed = %s  (%d 项)' % (n_ok == len(CHECKS), len(CHECKS)))
    print(u'结果：%s' % out)
    return 0 if n_ok == len(CHECKS) else 1


if __name__ == '__main__':
    sys.exit(main())
