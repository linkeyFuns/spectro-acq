# -*- coding: utf-8 -*-
"""PoC-3 嵌入式索引规模探针 —— 不是产品实现。

对应 P1技术栈选型评估_20261112.md §7 的 PoC-3：
  对采集快照目录（2721 文件）建索引，做组合条件查询。

判据：完成时间可接受 / 单文件体积可控 / 零重复 / 零"拒绝"终点 / 原始目录哈希不变。

纪律：
  - 只用标准库（sqlite3 / hashlib / re / json），不装任何包；
  - 采集目录全程只读，输出全部落在脚本所在 poc/ 目录；
  - 派生件探测规则存放在数据库表里（可注册），不硬编码在核心逻辑；
  - 保真度分级规则在下方 RULES 显式列出，属验证用启发式，不是产品实现；
  - 任何文件都登记（含无法解析的图/报告 → F4 仅存档），绝不"拒绝"作为终点。
"""
import hashlib
import json
import os
import re
import sqlite3
import time

from poc2_import_probe import SNAP, ROOT, snapshot, digest_of, STATUS_RE

HERE = os.path.dirname(os.path.abspath(__file__))
BASELINE = os.path.join(HERE, 'poc2_snapshot_before.json')
DB = os.path.join(HERE, 'poc3_index.db')
OUT = os.path.join(HERE, 'poc3_result.json')

KINDS = ('spectrum', 'timescan', 'monitor', 'darkbase', 'darkscan',
         'wlcal', 'hgcheck', 'discscan')

RULES = [
    'R1 任何文件都登记；无法解析内容 → F4 仅存档（先存后解、可挂解析器升级），不设"拒绝"终点',
    'R2 派生件规则存于数据库 derived_rules 表，运行时加载正则匹配；命中者 is_derived=1，排除出主数据集合但不删除',
    'R3 按 sha256 去重：内容相同 → 同一逻辑对象，物理位置写入 sources 表（一个逻辑对象可有多个物理表示）',
    'R4 保真度（PoC 简化）：规范命名 CSV 且有 cps_sigma → F0；规范命名 CSV 无 σ → F1；其余 CSV/JSON → F2；图/报告/其他 → F4',
    'R5 kind_label 是开放语义标签，不在 8 类 KINDS 内写 unregistered，不因此降级或拒绝',
    'R6 状态段（aborted/terminated/incomplete/fail）记入 status 字段，只影响 Quality',
    'R7 索引/审计/扩展域分表，体现"逻辑对象与物理表示分离"与"扩展命名空间"',
]

DDL = [
    'DROP TABLE IF EXISTS audit',
    'DROP TABLE IF EXISTS extensions',
    'DROP TABLE IF EXISTS sources',
    'DROP TABLE IF EXISTS derived_rules',
    'DROP TABLE IF EXISTS objects',
    '''CREATE TABLE objects (
        id INTEGER PRIMARY KEY,
        rel_path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        ext TEXT NOT NULL,
        kind_label TEXT NOT NULL,
        fidelity TEXT NOT NULL,
        is_derived INTEGER NOT NULL,
        status TEXT,
        axis_candidate TEXT,
        comment_lang TEXT,
        registered_at TEXT NOT NULL)''',
    '''CREATE TABLE sources (
        id INTEGER PRIMARY KEY,
        object_id INTEGER NOT NULL,
        rel_path TEXT NOT NULL,
        FOREIGN KEY(object_id) REFERENCES objects(id))''',
    '''CREATE TABLE derived_rules (
        id INTEGER PRIMARY KEY,
        pattern TEXT NOT NULL,
        scope TEXT NOT NULL,
        note TEXT)''',
    '''CREATE TABLE extensions (
        id INTEGER PRIMARY KEY,
        object_id INTEGER NOT NULL,
        namespace TEXT NOT NULL,
        schema_version TEXT NOT NULL,
        key TEXT NOT NULL,
        value TEXT)''',
    '''CREATE TABLE audit (
        id INTEGER PRIMARY KEY,
        action TEXT NOT NULL,
        object_id INTEGER,
        ts TEXT NOT NULL)''',
    'CREATE INDEX idx_obj_combo ON objects(is_derived, ext, kind_label, fidelity)',
    'CREATE INDEX idx_obj_sha ON objects(sha256)',
    'CREATE INDEX idx_obj_size ON objects(size_bytes)',
    'CREATE INDEX idx_src_obj ON sources(object_id)',
]

DERIVED_RULES = [
    (u'(?:_excel|_bins|_done|_曲线|_摘要|_光谱图|_报告)(?:_\\d+)?$', 'stem',
     u'派生件后缀白名单（含带数字序号的历史导出件）'),
    (r'\.meta\.json$', 'name', u'结构化元数据派生件'),
    (u'_归档_重复派生件_', 'path', u'归档目录中的重复派生件'),
]

CSV_EXT = ('csv', 'json')


def header_probe(full, ext):
    """只读取列头/注释语言；失败返回空，不抛异常。"""
    if ext not in CSV_EXT:
        return None, None, None
    try:
        with open(full, 'rb') as f:
            head = [next(f, b'') for _ in range(12)]
    except (OSError, IOError):
        return None, None, None
    for enc in ('utf-8', 'gbk'):
        try:
            lines = [ln.decode(enc).rstrip('\r\n') for ln in head if ln]
            break
        except UnicodeDecodeError:
            lines = []
    if not lines:
        return None, None, None
    comments = [ln for ln in lines if ln.lstrip().startswith('#')]
    lang = 'zh' if any(re.search(u'[\u4e00-\u9fff]', c) for c in comments) else (
        'en' if comments else None)
    cols = None
    for ln in lines:
        s = ln.strip()
        if s and not s.startswith('#') and ',' in s:
            cols = [c.strip() for c in s.split(',')]
            break
    return (cols[0] if cols else None), ('cps_sigma' in (cols or [])), lang


def main():
    with open(BASELINE, 'r', encoding='utf-8') as f:
        baseline = json.load(f)
    d_before = baseline['digest']
    before = baseline['files']
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    for stmt in DDL:
        cur.execute(stmt)
    for pat, scope, note in DERIVED_RULES:
        cur.execute('INSERT INTO derived_rules(pattern,scope,note) VALUES(?,?,?)',
                    (pat, scope, note))
    conn.commit()
    compiled = [(re.compile(p), s) for p, s, _n in DERIVED_RULES]

    t0 = time.perf_counter()
    now = '2026-11-12 21:02:44'
    registered = 0
    duplicates = 0
    derived = 0
    f_dist = {}
    status_count = 0
    by_sha = {}
    for rel in sorted(before):
        size, sha = before[rel]
        full = os.path.join(SNAP, rel.replace('/', os.sep))
        name = os.path.basename(rel)
        stem, dot, ext = name.rpartition('.')
        ext = (ext.lower() if dot else '')
        is_derived = 0
        for rx, scope in compiled:
            target = {'stem': stem, 'name': name, 'path': rel}[scope]
            if rx.search(target):
                is_derived = 1
                break
        if is_derived:
            derived += 1
        kind = name.split('_')[0]
        kind_label = kind if kind in KINDS else 'unregistered'
        st = STATUS_RE.search(name)
        status = st.group(0).strip('_') if st else None
        if status:
            status_count += 1
        axis, has_sigma, lang = header_probe(full, ext)
        if ext == 'csv':
            if kind_label != 'unregistered' and has_sigma and not status:
                fidelity = 'F0'
            elif kind_label != 'unregistered' and not status:
                fidelity = 'F1'
            else:
                fidelity = 'F2'
        elif ext == 'json':
            fidelity = 'F2'
        else:
            fidelity = 'F4'
        if sha in by_sha:
            oid = by_sha[sha]
            duplicates += 1
            cur.execute('INSERT INTO sources(object_id,rel_path) VALUES(?,?)',
                        (oid, rel))
            cur.execute('INSERT INTO audit(action,object_id,ts) VALUES(?,?,?)',
                        ('duplicate_source', oid, now))
            continue
        cur.execute('''INSERT INTO objects
            (rel_path,sha256,size_bytes,ext,kind_label,fidelity,is_derived,
             status,axis_candidate,comment_lang,registered_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                    (rel, sha, size, ext, kind_label, fidelity, is_derived,
                     status, axis, lang, now))
        oid = cur.lastrowid
        by_sha[sha] = oid
        cur.execute('INSERT INTO sources(object_id,rel_path) VALUES(?,?)',
                    (oid, rel))
        cur.execute('INSERT INTO audit(action,object_id,ts) VALUES(?,?,?)',
                    ('register', oid, now))
        registered += 1
        # 保真度分布只统计「非派生的逻辑对象」，避免重复文件与派生件混入
        if not is_derived:
            f_dist[fidelity] = f_dist.get(fidelity, 0) + 1
    cur.execute('''INSERT INTO extensions
        (object_id,namespace,schema_version,key,value) VALUES(?,?,?,?,?)''',
                (1, 'poc3', '1', 'probe_note', 'index_only_no_product_logic'))
    conn.commit()
    t_build = time.perf_counter() - t0

    queries = []

    def run(label, sql, params=()):
        t = time.perf_counter()
        rows = cur.execute(sql, params).fetchall()
        ms = (time.perf_counter() - t) * 1000.0
        queries.append({'label': label, 'rows': len(rows), 'ms': round(ms, 3),
                        'sample': [str(r) for r in rows[:3]]})
        return rows

    run('Q1 组合条件：主数据谱 CSV + 保真度 + 大小区间 + 排序',
        '''SELECT rel_path,size_bytes,fidelity,kind_label FROM objects
           WHERE is_derived=0 AND ext='csv' AND kind_label='spectrum'
             AND fidelity IN ('F0','F1','F2') AND size_bytes BETWEEN 1000 AND 2000000
           ORDER BY size_bytes DESC LIMIT 10''')
    run('Q2 重复最多的逻辑对象（按物理表示数）',
        '''SELECT o.sha256,COUNT(s.id) AS n FROM objects o
           JOIN sources s ON s.object_id=o.id
           GROUP BY o.sha256 ORDER BY n DESC LIMIT 5''')
    run('Q3 保真度分布',
        '''SELECT fidelity,COUNT(*) FROM objects GROUP BY fidelity ORDER BY fidelity''')
    run('Q4 派生件 / 主数据 / 状态段计数',
        '''SELECT SUM(is_derived),SUM(CASE WHEN is_derived=0 THEN 1 ELSE 0 END),
                  SUM(CASE WHEN status IS NOT NULL THEN 1 ELSE 0 END) FROM objects''')
    run('Q5 扩展域 + 审计联查',
        '''SELECT e.namespace,e.schema_version,a.action FROM extensions e
           JOIN audit a ON a.object_id=e.object_id LIMIT 5''')
    run('Q6 非规范命名仍可检索',
        '''SELECT kind_label,COUNT(*) FROM objects
           WHERE kind_label='unregistered' GROUP BY kind_label''')

    after = snapshot()
    d_after = digest_of(after)
    changed = [rel for rel in sorted(set(before) | set(after))
               if before.get(rel) != after.get(rel)]

    total_objects = cur.execute('SELECT COUNT(*) FROM objects').fetchone()[0]
    total_sources = cur.execute('SELECT COUNT(*) FROM sources').fetchone()[0]
    conn.close()
    db_bytes = os.path.getsize(DB)

    out = {
        'status': 'ok',
        'poc': 'PoC-3 嵌入式索引规模 + 组合检索',
        'baseline': {
            'files': len(before),
            'total_bytes': sum(v[0] for v in before.values()),
            'digest_before': d_before,
            'digest_after': d_after,
            'identical': d_before == d_after and not changed,
            'changed_files': changed,
        },
        'index': {
            'db_file': os.path.basename(DB),
            'db_bytes': db_bytes,
            'build_ms': round(t_build * 1000.0, 1),
            'registered_files': registered,
            'logical_objects': total_objects,
            'physical_sources': total_sources,
            'duplicate_sources_merged': duplicates,
            'derived_files': derived,
            'fidelity_distribution': f_dist,
            'fidelity_distribution_scope': u'非派生逻辑对象（排除 is_derived=1 与重复物理文件）',
            'zero_rejection': registered + duplicates == len(before),
        },
        'rules': RULES,
        'derived_rule_count': len(DERIVED_RULES),
        'queries': queries,
        'g03_decision': '2026-11-12 21:25: F0 (rebuilt sigma does NOT downgrade); see assessment §13.5',
        'known_simplification': (
            u'PoC-3 的分级仍是按文件名/列头浅判，未同步 21:25 的 σ 重建口径；'
            u'本 PoC 的判据是索引规模/去重/零拒绝，与 σ 口径无关，故不影响结论'),
        'limitations': [
            'PoC 索引是验证用简化模型，不是 P0 契约的完整实现（无能力标签表、无口径注册表、无质量表）',
            '保真度规则按文件名/列头浅判，未实现产品级内容探测与语义绑定',
            '图/报告等资产在 PoC 中落 F4 仅存档；产品实现里应为独立的资产引用 profile',
            '哈希为同进程前后比对，未覆盖外部并发改写',
            '仅验证标准库嵌入式索引这一实现，不否定未来换存储后端',
        ],
    }
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({
        'status': out['status'],
        'baseline': out['baseline'],
        'index': out['index'],
        'queries': [{'label': q['label'], 'rows': q['rows'], 'ms': q['ms']}
                    for q in queries],
    }, ensure_ascii=False))


if __name__ == '__main__':
    main()
