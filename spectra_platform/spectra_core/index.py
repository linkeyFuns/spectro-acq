# -*- coding: utf-8 -*-
"""持久索引层：把散落的文件变成可检索的数据资产（P4 第一阶段）。

口径（与 P0 契约一致，且**不绑定任何仪器**）
------------------------------------------------
1. 索引只是 `DataObject` 的**投影**，不是真相源。写进去的每个字段都来自导入管线，
   核心不认识"光栅""高压""积分时间"这些词——它们若存在，只是条件表里的普通 KV。
2. 一个逻辑对象（内容哈希）可有多个物理路径；重复文件不重复登记，但仍可被找到。
3. 零"拒绝"终点：读不出结构的文件同样登记（F4），可检索、可等解析器升级后重解析。
4. 原始文件只读；`check()` 只出清单，不移动、不删除、不"修复"。

为什么不全量重扫
----------------
日常是"几千个文件、每次新增几十个"，全量哈希与全量解析都不是瓶颈的写法。
`build(incremental=True)` 以 (size, mtime) 为快速判据、内容哈希为最终判据；
解析能力指纹（探测器/解析器/模板/规则）变了则全量重解析，避免拿旧语义的新数据。
"""
import json
import os
import re
import shutil
import sqlite3
import time

from . import annotate
from .grid import step_of
from .model import sha256_file
from .pipeline import Pipeline, read_context
from .registry import Registry
from .uncertainty import normalise

SCHEMA = 'spectra-index/1'
INDEX_VERSION = '2'
DEFAULT_DB = 'spectra_index.db'
DEFAULT_RULES = 'rules/index/derived_default.json'

_SKIP_DIRS = {'__pycache__', '.git', '.idea', '.vscode', '.venv', 'env'}
# 注释里的 KV 分隔：先用逗号分，再把"没有等号"的片段并回上一段的值，
# 这样 `a=1, b=2` 与 `气体=Ar, N2` 两种写法都不丢信息。
_COMMENT_PREFIX = '#!;%'
_MAX_TEXT = 2000
# 键名形状：ASCII 标识符（含 . - _）或短中文词。判据是"像不像一个字段名"，
# 不是"有没有等号"——注释里 `2026-10-07 自动选档封顶 BWTH< 14）` 这种句子
# 也含 `<`/`:`，无条件收下会让条件检索变成一堆乱码键。
_KEY_ASCII = re.compile(r'^[A-Za-z_][A-Za-z0-9_.\-]{0,23}$')
_KEY_CJK = re.compile(u'^[\\u4e00-\\u9fff][\\u4e00-\\u9fffA-Za-z0-9_\\-]{0,11}$')


def _looks_like_key(key):
    key = key.strip()
    if not key or ' ' in key or u'\u3000' in key:
        return False
    return bool(_KEY_ASCII.match(key) or _KEY_CJK.match(key))


# --------------------------------------------------------------------------
# 文件枚举（run / batch / index 共用同一口径）
# --------------------------------------------------------------------------

def iter_files(paths, skip_dirs=None):
    """展开输入：目录递归、跳过缓存目录、`@file.txt` 读清单（每行一个路径）。

    清单里的相对路径按清单文件所在目录解析——批处理产物直接当输入用时，
    相对路径才有意义。
    """
    skip = _SKIP_DIRS if skip_dirs is None else skip_dirs
    out = []
    for p in paths:
        if isinstance(p, str) and p.startswith('@'):
            out.extend(_read_list(p[1:], skip))
        elif os.path.isdir(p):
            for base, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs
                                 if d not in skip and not d.startswith('.'))
                for name in sorted(files):
                    out.append(os.path.join(base, name))
        elif os.path.isfile(p):
            out.append(p)
    return out


def _read_list(path, skip):
    base = os.path.dirname(os.path.abspath(path))
    items = []
    with open(path, 'r', encoding='utf-8-sig') as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith('#'):
                continue
            items.append(s if os.path.isabs(s) else os.path.join(base, s))
    return iter_files(items, skip) if any(os.path.isdir(i) for i in items) else [
        i for i in items if os.path.isfile(i)]


# --------------------------------------------------------------------------
# 条件与文本
# --------------------------------------------------------------------------

def parse_conditions(comments):
    """从注释行抽开放 KV。不做语义解释、不做单位换算、不改写键名。

    一行里常有多个键值（`BWTH=12 read_mode=binb bg_mode=none`），所以按
    "键名起点"逐个扫描，而不是只取每行第一个等号——只取第一个会把后面的
    字段全部吞进前一个值里，检索时看着有值、其实查不到。
    返回 [(key, value, source)]；source 固定 'header'（meta.json 由调用方补）。
    """
    out = []
    for line in comments or []:
        body = line.lstrip(_COMMENT_PREFIX).strip()
        if not body:
            continue
        out.extend(_scan_kv(body))
    return out


# 键名必须出现在行首、空白后或分隔符后，避免从句子中间抠出"键"
_KEY_AT = re.compile(
    r'(?:^|[\s,;；、|])'
    r'([A-Za-z_][A-Za-z0-9_.\-]{0,23}|[\u4e00-\u9fff]{1,12})\s*([=:：])\s*')
_NEXT_KEY = re.compile(r'\s+[A-Za-z_\u4e00-\u9fff][^=:：\s]{0,23}\s*[=:：]')
_CJK_RE = re.compile(u'[\u4e00-\u9fff]')


def _scan_kv(text):
    out, pos, n = [], 0, len(text)
    while pos < n:
        m = _KEY_AT.search(text, pos)
        if not m:
            break
        key, sep = m.group(1).strip(), m.group(2)
        start = m.end()
        rest = text[start:]
        nxt = _NEXT_KEY.search(rest)
        end = start + (nxt.start() if nxt else len(rest))
        val = text[start:end].strip(' ,;；、|')
        # 值里常跟一段中文补充说明（"12（提速后按光强选窗口）"），截在括号前
        j = val.find(u'（')
        if j > 0:
            val = val[:j].rstrip()
        # 全角逗号后面通常接说明（"14，采样窗 0.3355"）或下一个字段，
        # 保留完整值会让 `--cond BWTH=14` 查不到
        j = val.find(u'，')
        if j > 0:
            val = val[:j].rstrip()
        # 全角冒号 + 中文键 + 中文值 = 说明句（"提速：二进制读数"），不是字段；
        # 而"高压来源：Remote(AUX2)"值不含中文，仍按字段收下。
        if sep == u'\uff1a' and _CJK_RE.search(key) and _CJK_RE.search(val or ''):
            pos = end if nxt else n
            continue
        if _looks_like_key(key) and val and len(val) <= 200:
            out.append((key, val, 'header'))
        pos = end if nxt else n
    return out


def _meta_conditions(path):
    """同名旁的 `.meta.json`（或 `.meta.json` 后缀文件）里的扁平 KV。

    只取标量字段，嵌套结构整体忽略——那是别人的 schema，平台不解释。
    """
    stem = os.path.splitext(path)[0]
    for cand in (stem + '.meta.json', path + '.meta.json'):
        if not os.path.isfile(cand):
            continue
        try:
            with open(cand, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return [], cand
        if not isinstance(data, dict):
            return [], cand
        out = []
        for k, v in data.items():
            if isinstance(v, (str, int, float, bool)):
                out.append((str(k), str(v), 'meta'))
        return out, cand
    return [], None


def load_rules(path=None, allow_missing=True):
    """派生件规则包（可替换）。返回 (rules, note, errors)。

    规则包只影响 `role` 标注，不影响数据本身；不能因为规则缺失就拒绝建库。
    平台核心**不含**任何文件名后缀假设——默认包里那些后缀是给历史数据准备的，
    换数据集请用 --rules 指向自己的规则包。
    """
    path = path or DEFAULT_RULES
    if not os.path.isfile(path):
        if allow_missing:
            return [], u'未加载规则包（不标注派生件）', []
        return [], '', [u'规则包不存在：%s' % path]
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return [], '', [u'规则包读取失败：%s' % e]
    items = data.get('derived') if isinstance(data, dict) else None
    out, errors = [], []
    for i, item in enumerate(items or []):
        pat = item.get('regex') if isinstance(item, dict) else None
        if not pat:
            errors.append(u'第 %d 条规则缺 regex' % (i + 1))
            continue
        try:
            out.append({'regex': re.compile(pat),
                        'scope': item.get('scope', 'name'),
                        'note': item.get('note', '')})
        except re.error as e:
            errors.append(u'第 %d 条正则无效：%s' % (i + 1, e))
    return out, (data.get('note') or ''), errors


def _role_of(rel_path, rules):
    name = os.path.basename(rel_path)
    for r in rules:
        target = rel_path if r['scope'] == 'path' else name
        if r['regex'].search(target):
            return 'derived', r.get('note', '')
    return None, ''


# --------------------------------------------------------------------------
# 索引
# --------------------------------------------------------------------------

_DDL = [
    '''CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)''',
    '''CREATE TABLE IF NOT EXISTS objects (
        id TEXT PRIMARY KEY,
        sha256 TEXT NOT NULL UNIQUE,
        path TEXT,
        size_bytes INTEGER NOT NULL,
        fidelity TEXT NOT NULL,
        state TEXT NOT NULL,
        axis_quantity TEXT,
        axis_unit TEXT,
        axis_min REAL,
        axis_max REAL,
        axis_n INTEGER,
        axis_step REAL,
        axis_gaps INTEGER DEFAULT 0,
        sigma_origin TEXT,
        n_measures INTEGER DEFAULT 0,
        text TEXT,
        parse_sig TEXT,
        indexed_at TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS axes (
        object_id TEXT NOT NULL,
        ord INTEGER NOT NULL,
        name TEXT,
        quantity TEXT,
        unit TEXT,
        vmin REAL,
        vmax REAL,
        n INTEGER,
        step REAL,
        resolution REAL,
        gaps INTEGER DEFAULT 0,
        PRIMARY KEY (object_id, ord))''',
    '''CREATE TABLE IF NOT EXISTS measures (
        object_id TEXT NOT NULL,
        ord INTEGER NOT NULL,
        name TEXT,
        quantity TEXT,
        unit TEXT,
        sigma_origin TEXT,
        sigma_median REAL,
        vmin REAL,
        vmax REAL,
        PRIMARY KEY (object_id, ord))''',
    '''CREATE TABLE IF NOT EXISTS conditions (
        object_id TEXT NOT NULL,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        source TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS capabilities (
        object_id TEXT NOT NULL,
        capability TEXT NOT NULL,
        forbidden INTEGER NOT NULL DEFAULT 0)''',
    '''CREATE TABLE IF NOT EXISTS diagnostics (
        object_id TEXT NOT NULL,
        code TEXT NOT NULL,
        level TEXT NOT NULL)''',
    # 峰表。sigma / pos_u 是峰高的噪声与峰位的半步长——趋势曲线要靠它们
    # 画误差棒；没有这两列就只能画光秃秃的点，等于丢掉"这数有多准"。
    '''CREATE TABLE IF NOT EXISTS peaks (
        object_id TEXT NOT NULL,
        position REAL NOT NULL,
        height REAL,
        sigma REAL,
        pos_u REAL,
        snr REAL,
        label TEXT,
        fwhm REAL,
        fwhm_u REAL,
        area REAL,
        area_u REAL,
        center_u REAL,
        fit_status TEXT,
        fit_model TEXT,
        chi2_red REAL,
        mom_center REAL,
        mom_center_u REAL,
        mom_asym REAL)''',
    '''CREATE TABLE IF NOT EXISTS files (
        abs_path TEXT PRIMARY KEY,
        rel_path TEXT,
        root TEXT,
        sha256 TEXT,
        size_bytes INTEGER,
        mtime REAL,
        object_id TEXT,
        role TEXT,
        note TEXT,
        indexed_at TEXT)''',
    '''CREATE TABLE IF NOT EXISTS conflicts (
        object_id TEXT,
        key TEXT,
        value_text TEXT,
        note TEXT,
        kind TEXT DEFAULT '')''',
    # 人工补录的投影。主键用 sha256 而不是 object_id：允许"先补录、后建库"
    # （新数据到手先登记样品名再扫目录是正常顺序），也允许对象暂时不在库里。
    '''CREATE TABLE IF NOT EXISTS annotations (
        sha256 TEXT NOT NULL,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        who TEXT NOT NULL,
        when_ts TEXT NOT NULL,
        note TEXT,
        object_id TEXT,
        PRIMARY KEY (sha256, key))''',
    'CREATE INDEX IF NOT EXISTS ix_ann_kv ON annotations(key, value)',
    'CREATE INDEX IF NOT EXISTS ix_obj_fid ON objects(fidelity, state)',
    'CREATE INDEX IF NOT EXISTS ix_obj_axis ON objects(axis_quantity, axis_unit, axis_min, axis_max)',
    'CREATE INDEX IF NOT EXISTS ix_obj_path ON objects(path)',
    'CREATE INDEX IF NOT EXISTS ix_axes_q ON axes(quantity, unit)',
    # 复合索引：EXISTS 子查询按 object_id 定位后还要读 quantity/unit 判断，
    # 单列索引会让 SQLite 回表再过滤；用 (quantity,unit) 前缀找又会退化成
    # "每个对象扫一遍候选集"——万级库上这两种都慢到十几秒。
    'CREATE INDEX IF NOT EXISTS ix_axes_objq ON axes(object_id, quantity, unit)',
    'CREATE INDEX IF NOT EXISTS ix_cond_kv ON conditions(key, value)',
    'CREATE INDEX IF NOT EXISTS ix_cond_objkv ON conditions(object_id, key, value)',
    'CREATE INDEX IF NOT EXISTS ix_cap ON capabilities(capability, forbidden)',
    'CREATE INDEX IF NOT EXISTS ix_cap_objcap ON capabilities(object_id, capability, forbidden)',
    'CREATE INDEX IF NOT EXISTS ix_diag_objcode ON diagnostics(object_id, code)',
    'CREATE INDEX IF NOT EXISTS ix_peak ON peaks(position)',
    'CREATE INDEX IF NOT EXISTS ix_peak_obj ON peaks(object_id)',
    'CREATE INDEX IF NOT EXISTS ix_files_obj ON files(object_id)',
]


def _num(v):
    return v if isinstance(v, (int, float)) else None


def _limits(values):
    vals = [v for v in (values or []) if isinstance(v, (int, float))]
    if not vals:
        return None, None
    return min(vals), max(vals)


def _median(values):
    vals = sorted(v for v in (values or []) if isinstance(v, (int, float)))
    if not vals:
        return None
    return vals[len(vals) // 2]


class Index:
    """SQLite 索引。只用标准库；连接不跨线程共享。"""

    def __init__(self, db_path=DEFAULT_DB, ann_path=None):
        self.path = os.path.abspath(db_path)
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(';\n'.join(_DDL))
        self._migrate()
        self.db.commit()
        # 补录事实源。默认与库同名同目录；独立给路径是为了"库可换、补录不分裂"。
        self.ann_path = os.path.abspath(ann_path) if ann_path else \
            annotate.default_path(self.path)
        self.rules, self.rules_note, self.rule_errors = [], '', []

    def _migrate(self):
        """旧库就地升级。只加列，不改类型、不搬数据。

        `conflicts.kind` 用来区分"条件头与 meta 互相矛盾"和"人工补录与仪器记录
        不一致"——前者不该被重放覆盖，后者每次重放都要重建。
        """
        cols = {r['name'] for r in self.db.execute('PRAGMA table_info(conflicts)')}
        if 'kind' not in cols:
            self.db.execute("ALTER TABLE conflicts ADD COLUMN kind TEXT DEFAULT ''")
        # 峰表加指标列：0.14.0 加不确定度，0.16.0 加拟合宽度/面积。
        # 旧库就地加列，旧行留 NULL——"这一行的值不知道"必须与"值是 0"分开，
        # 趋势命令遇到全表 NULL 会明确要求重跑 index peaks，而不是画无误差棒的点。
        # 拟合列不一定有值（配方里没有 peaks.fit 时整列 NULL），fit_status
        # 逐峰记着原因（ok / undersampled / edge / flat_top / low_snr / no_width）。
        pcols = {r['name'] for r in self.db.execute('PRAGMA table_info(peaks)')}
        for col, typ in (('sigma', 'REAL'), ('pos_u', 'REAL'),
                         ('fwhm', 'REAL'), ('fwhm_u', 'REAL'),
                         ('area', 'REAL'), ('area_u', 'REAL'),
                         ('center_u', 'REAL'), ('fit_status', 'TEXT'),
                         ('fit_model', 'TEXT'), ('chi2_red', 'REAL'),
                         # 矩量法列（0.17.0）：与拟合列并存而不是复用。
                         # 同一份数据两条路给出的数不同，混在一列里就再也
                         # 分不清某个值是拟合的还是积分的。
                         ('mom_center', 'REAL'), ('mom_center_u', 'REAL'),
                         ('mom_asym', 'REAL')):
            if col not in pcols:
                self.db.execute('ALTER TABLE peaks ADD COLUMN %s %s' % (col, typ))
        # 单列 object_id 索引被复合索引取代（单列是复合前缀，留着只是白占空间）
        for stale in ('ix_cond_obj', 'ix_axes_obj', 'ix_cap_obj', 'ix_diag_obj'):
            self.db.execute('DROP INDEX IF EXISTS %s' % stale)

    # -- 人工补录 -----------------------------------------------------
    def _sha_of(self, target):
        """路径或 sha256 → sha256。路径优先查索引（免哈希），查不到才现算。"""
        t = (target or '').strip()
        if len(t) == 64 and all(c in '0123456789abcdef' for c in t.lower()):
            return t.lower()
        p = os.path.abspath(t)
        row = self.db.execute(
            'SELECT sha256 FROM files WHERE abs_path=? AND sha256 IS NOT NULL',
            (p,)).fetchone()
        if row:
            return row['sha256']
        row = self.db.execute('SELECT sha256 FROM objects WHERE path=?',
                              (p,)).fetchone()
        if row:
            return row['sha256']
        if not os.path.isfile(p):
            raise FileNotFoundError(u'文件不存在且不是 sha256：%s' % p)
        return sha256_file(p)

    def annotate(self, target, key, value, who, note='', op=annotate.OP_SET,
                 apply=True):
        """写一条补录并投影。返回 (record, 是否已入库)。

        写入顺序固定：先追加事实源，再更新投影。宁可投影晚一步，
        不能让"库里有、文件里没有"。

        批量导入时传 `apply=False`，最后统一调一次 `apply_annotations()`——
        每条都全量重放会把 O(n) 变成 O(n²)。
        """
        sha = self._sha_of(target)
        rec = annotate.append(self.ann_path, sha, key, value, who, note, op)
        if apply:
            self.apply_annotations()
        row = self.db.execute('SELECT id FROM objects WHERE sha256=?',
                              (sha,)).fetchone()
        return rec, bool(row)

    def annotation_state(self):
        """读事实源并折叠：({sha256: {key: rec}}, 坏行, 总记录数)。"""
        entries, errors = annotate.load(self.ann_path)
        return annotate.by_sha(annotate.replay(entries)), errors, len(entries)

    def apply_annotations(self):
        """把事实源重放成投影。可随时、可重复调用（幂等）。

        重放范围：annotations 表全量重建；conditions 里 `source='manual'` 的行
        全删重插；`kind='annotation'` 的冲突全删重建。其余一概不碰。
        """
        state, errors, total = self.annotation_state()
        obj_of = {r['sha256']: r['id'] for r in
                  self.db.execute('SELECT sha256, id FROM objects')}
        # 非补录条件先读进内存再对照：逐条 SELECT 在千级补录下会变成 N² 次查询
        instr = {}
        for r in self.db.execute(
                "SELECT object_id, key, value FROM conditions "
                "WHERE source!='manual'"):
            instr.setdefault((r['object_id'], r['key']), set()).add(r['value'])

        self.db.execute('DELETE FROM annotations')
        self.db.execute("DELETE FROM conditions WHERE source='manual'")
        self.db.execute("DELETE FROM conflicts WHERE kind='annotation'")

        ann_rows, cond_rows, conf_rows = [], [], []
        for sha, items in state.items():
            oid = obj_of.get(sha)
            for key, rec in items.items():
                ann_rows.append((sha, key, rec.get('value', ''), rec.get('who', ''),
                                 rec.get('when', ''), rec.get('note', ''), oid))
                if not oid:
                    continue          # 对象还没入库：补录留着，等建库后自动挂上
                cond_rows.append((oid, key, rec.get('value', ''), 'manual'))
                # 与仪器读回的值对照。同值不算冲突；不同值两条都留，只记录。
                seen = instr.get((oid, key)) or set()
                diff = sorted({v for v in seen if v != rec.get('value', '')})
                if diff:
                    conf_rows.append((oid, key, ' | '.join(diff),
                                      u'人工补录与仪器记录不一致（补录：%s，登记人：%s，时间：%s）'
                                      % (rec.get('value', ''), rec.get('who', ''),
                                         rec.get('when', '')), 'annotation'))
        if ann_rows:
            self.db.executemany(
                'INSERT OR REPLACE INTO annotations(sha256,key,value,who,when_ts,note,object_id) VALUES(?,?,?,?,?,?,?)', ann_rows)
        if cond_rows:
            self.db.executemany(
                'INSERT INTO conditions(object_id,key,value,source) VALUES(?,?,?,?)', cond_rows)
        if conf_rows:
            self.db.executemany(
                'INSERT INTO conflicts(object_id,key,value_text,note,kind) VALUES(?,?,?,?,?)', conf_rows)
        self.db.commit()
        return {'records': total, 'active': sum(len(v) for v in state.values()),
                'objects': len(state), 'errors': errors}

    def annotations(self, only_verified=False):
        """列补录（投影）。`verified` = 该对象已在库里。"""
        rows = self.db.execute(
            'SELECT a.sha256, a.key, a.value, a.who, a.when_ts, a.note, '
            'a.object_id, o.path FROM annotations a '
            'LEFT JOIN objects o ON o.id=a.object_id '
            'ORDER BY a.key, a.sha256').fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item['verified'] = bool(r['object_id'])
            if only_verified and not item['verified']:
                continue
            out.append(item)
        return out

    def unannotated(self, key, scope='default'):
        """找出"库里还没有某个补录字段"的对象。返回对象行（同 search 结构）。"""
        role_sql = ("f.role IN ('primary','duplicate')" if scope == 'default'
                    else "f.role IN ('primary','duplicate','unparsed','derived')")
        rows = self.db.execute(
            'SELECT o.* FROM objects o WHERE '
            'EXISTS (SELECT 1 FROM files f WHERE f.object_id=o.id AND %s) '
            'AND NOT EXISTS (SELECT 1 FROM annotations a WHERE a.sha256=o.sha256 '
            'AND a.key=?) ORDER BY o.path' % role_sql, (key,)).fetchall()
        return [self._row_item(r) for r in rows]

    # -- 元信息 -------------------------------------------------------
    def meta(self, key, default=None):
        row = self.db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return row['value'] if row else default

    def set_meta(self, key, value):
        self.db.execute('INSERT INTO meta(key,value) VALUES(?,?) '
                        'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                        (key, str(value)))

    def close(self):
        try:
            self.db.commit()
            self.db.close()
        except sqlite3.Error:
            pass

    # -- 写入 ---------------------------------------------------------
    def build(self, paths, incremental=True, registry=None, rules=None,
              rules_path=DEFAULT_RULES, progress=None):
        """建库/增量更新。返回统计摘要（不含每文件明细）。"""
        registry = registry or Registry()
        self.rules, self.rules_note, self.rule_errors = (
            load_rules(rules_path) if rules is None else (rules, '', []))
        sig = registry.parser_signature()
        old_sig = self.meta('parse_sig')
        if old_sig and old_sig != sig:
            incremental = False       # 解析能力变了：旧语义不可信，全量重解析
            self.set_meta('rebuild_reason', 'parser_signature_changed')
        self.set_meta('schema', SCHEMA)
        self.set_meta('index_version', INDEX_VERSION)
        self.set_meta('parse_sig', sig)
        self.set_meta('rules_path', os.path.abspath(rules_path))
        self.set_meta('rules_note', self.rules_note)
        self.set_meta('built_at', time.strftime('%Y-%m-%d %H:%M:%S'))
        # 记下建库时的源路径：恢复时要照着重新扫一遍，否则"备份"只是备份了个空壳。
        self.set_meta('source_roots', json.dumps(
            [os.path.abspath(p) for p in paths], ensure_ascii=False))

        files = iter_files(paths)
        known = {}
        if incremental:
            for row in self.db.execute('SELECT abs_path, size_bytes, mtime, object_id '
                                       'FROM files'):
                known[row['abs_path']] = (row['size_bytes'], row['mtime'],
                                          row['object_id'])

        pipeline = Pipeline(registry=registry)
        t0 = time.time()
        stat = {'seen': 0, 'parsed': 0, 'skipped': 0, 'duplicate': 0,
                'derived': 0, 'unparsed': 0, 'missing': 0, 'errors': 0,
                'errors_detail': []}
        for i, path in enumerate(files):
            # 统一绝对路径：files 表按绝对路径做主键，增量判据必须与它对齐，
            # 否则传入相对目录时"全部跳过"会失效（每轮都全量重解析）
            path = os.path.abspath(path)
            stat['seen'] += 1
            if progress and (i % 200 == 0):
                progress(i, len(files))
            try:
                st = os.stat(path)
            except OSError:
                stat['missing'] += 1
                continue
            if incremental:
                prev = known.get(path)
                if prev and prev[0] == st.st_size and abs(prev[1] - st.st_mtime) < 1e-6:
                    self._touch_file(path, prev[2], st)
                    stat['skipped'] += 1
                    continue
            try:
                objs = pipeline.import_paths(path)
            except Exception as e:                              # noqa: BLE001
                stat['errors'] += 1
                if len(stat['errors_detail']) < 20:
                    stat['errors_detail'].append('%s: %r' % (os.path.basename(path), e))
                continue
            roles = []
            for k, obj in enumerate(objs):
                # files 表是一行一个文件，宽表的其余对象只进 objects 表
                roles.append(self.add(obj, path, st, primary=(k == 0)))
            stat['parsed'] += len(objs)
            stat['duplicate'] += sum(1 for r in roles if r == 'duplicate')
            stat['derived'] += sum(1 for r in roles if r == 'derived')
            stat['unparsed'] += sum(1 for r in roles if r == 'unparsed')
        self.db.commit()
        # 补录投影必须在建库之后重放：新入库的对象此前没有 object_id，
        # 补录行挂着 sha256 但没挂到 conditions 上——不重放就等于"填了查不到"。
        ann = self.apply_annotations()
        stat['elapsed_ms'] = round((time.time() - t0) * 1000.0, 1)
        stat['annotations'] = ann['active']
        stat.update(self.stats())
        return stat

    def _touch_file(self, path, object_id, st):
        self.db.execute('UPDATE files SET size_bytes=?, mtime=? WHERE abs_path=?',
                        (st.st_size, st.st_mtime, path))

    def add(self, obj, abs_path, st=None, primary=True):
        """把一个已导入对象写进索引，返回该文件的角色。

        角色：duplicate（内容已存在）/ derived（规则包命中）/ unparsed（F4）/
              primary（可解析的主数据）。

        `primary=False`：只写 objects 侧，不覆盖 files 行——宽表一个文件出
        多条谱，files 表仍应一行代表这一个文件。
        """
        abs_path = os.path.abspath(abs_path)
        st = st or os.stat(abs_path)
        # 两个哈希不能混用：objects.sha256 是**对象**唯一键（宽表每条谱一个），
        # files.sha256 是**文件**字节指纹（宽表所有谱共用）。混用会让 objects 的
        # UNIQUE 冲突，INSERT OR REPLACE 静默覆盖——8 条谱进库只剩最后一条。
        sha = obj.content_sha256
        sha_file = obj.provenance.source_sha256.get(abs_path) or sha
        exists = self.db.execute('SELECT id FROM objects WHERE id=?',
                                 (obj.id,)).fetchone()
        role, note = _role_of(abs_path, self.rules)
        if exists:
            role = 'duplicate'
        elif role is None:
            role = 'unparsed' if obj.quality.fidelity == 'F4' else 'primary'

        if primary:
            self._insert_file(abs_path, sha_file, st, obj.id, role, note)
        if exists:
            return 'duplicate'

        now = time.strftime('%Y-%m-%d %H:%M:%S')

        def ins(table, query, rows):
            if rows:
                self.db.executemany(query, rows)

        conds = parse_conditions(obj.extensions.get('raw_header', {})
                                 .get('fields', {}).get('lines')) or []
        meta_c, meta_file = _meta_conditions(abs_path)
        conds = conds + meta_c
        if meta_file:
            self._insert_file(os.path.abspath(meta_file), None,
                              os.stat(meta_file), obj.id, 'derived',
                              u'条件来源（meta.json）')
        # 冲突：同 key 不同值。不合并、不猜哪个对，只记录下来等人看。
        by_key = {}
        for k, v, s in conds:
            by_key.setdefault(k, []).append((v, s))
        for k, vs in by_key.items():
            distinct = sorted({v for v, _ in vs})
            if len(distinct) > 1:
                # 显式列名：conflicts 表带 kind 列，写死 `VALUES(?,?,?,?)`
                # 在加列之后会整行失败，而失败会被 build 记成"解析错误"——
                # 表现为"文件明明能读却进不了库"，且不报具体原因。
                ins('conflicts',
                    'INSERT INTO conflicts(object_id,key,value_text,note,kind) '
                    'VALUES(?,?,?,?,?)',
                    [(obj.id, k, ' | '.join(distinct),
                      u'来源：' + ','.join(sorted({s for _, s in vs})),
                      'condition')])
        # 相同 key+value+来源只留一条。**来源必须参与去重**：人填的值恰好等于
        # 仪器值时，若按 (key,value) 去重会只剩 header 那条，补录来源凭空消失。
        uniq, seen = [], set()
        for k, v, s in conds:
            if (k, v, s) in seen:
                continue
            seen.add((k, v, s))
            uniq.append((obj.id, k, v, s))

        ax0 = obj.axes[0] if obj.axes else None
        m0 = obj.measures[0] if obj.measures else None
        steps = [step_of(a.values) for a in obj.axes if a.values]
        gaps = sum(len(a.missing_intervals or []) for a in obj.axes)
        text = ' '.join(obj.extensions.get('raw_header', {})
                        .get('fields', {}).get('lines') or [])[:_MAX_TEXT]

        self.db.execute(
            'INSERT OR REPLACE INTO objects(id,sha256,path,size_bytes,fidelity,state,axis_quantity,axis_unit,axis_min,axis_max,axis_n,axis_step,axis_gaps,sigma_origin,n_measures,text,parse_sig,indexed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (obj.id, sha, abs_path, obj.raw_bytes,
             obj.quality.fidelity, obj.quality.state,
             ax0.quantity if ax0 else None, ax0.unit if ax0 else None,
             _limits(ax0.values)[0] if ax0 else None,
             _limits(ax0.values)[1] if ax0 else None,
             len(ax0.values) if ax0 else None,
             steps[0] if steps else None, gaps,
             normalise(obj.quality.sigma_origin), len(obj.measures),
             text, self.meta('parse_sig'), now))

        axis_rows = []
        for i, a in enumerate(obj.axes):
            lo, hi = _limits(a.values)
            axis_rows.append((obj.id, i, a.name, a.quantity, a.unit, lo, hi,
                              len(a.values), step_of(a.values), a.resolution,
                              len(a.missing_intervals or [])))
        ins('axes', 'INSERT OR REPLACE INTO axes(object_id,ord,name,quantity,unit,vmin,vmax,n,step,resolution,gaps) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            axis_rows)

        m_rows = []
        for i, m in enumerate(obj.measures):
            lo, hi = _limits(m.values)
            m_rows.append((obj.id, i, m.name, m.quantity, m.unit,
                           normalise(m.sigma_origin), _median(m.sigma), lo, hi))
        ins('measures', 'INSERT OR REPLACE INTO measures(object_id,ord,name,quantity,unit,sigma_origin,sigma_median,vmin,vmax) VALUES(?,?,?,?,?,?,?,?,?)',
            m_rows)

        ins('conditions', 'INSERT INTO conditions(object_id,key,value,source) VALUES(?,?,?,?)', uniq)

        cap_rows = [(obj.id, c, 0) for c in sorted(obj.capability_set())]
        cap_rows += [(obj.id, c, 1) for c in sorted(obj.forbidden_map())]
        ins('capabilities', 'INSERT OR IGNORE INTO capabilities(object_id,capability,forbidden) VALUES(?,?,?)', cap_rows)

        diag_rows = sorted({(obj.id, d.get('code', '?'), d.get('level', 'info'))
                            for d in obj.diagnostics})
        ins('diagnostics', 'INSERT OR IGNORE INTO diagnostics(object_id,code,level) VALUES(?,?,?)', diag_rows)
        return role

    def _insert_file(self, abs_path, sha, st, object_id, role, note=''):
        self.db.execute(
            'INSERT OR REPLACE INTO files(abs_path,rel_path,root,sha256,size_bytes,mtime,object_id,role,note,indexed_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
            (abs_path, os.path.basename(abs_path), self._root_of(abs_path),
             sha, st.st_size, st.st_mtime, object_id, role, note,
             time.strftime('%Y-%m-%d %H:%M:%S')))

    @staticmethod
    def _root_of(path):
        return os.path.dirname(path)

    # -- 峰位 ---------------------------------------------------------
    def build_peaks(self, recipe='standard_single', registry=None, limit=None,
                    overwrite=True, axis_quantity='wavelength'):
        """给主数据建峰位索引（供"按峰位检索"）。返回写入条数。

        单独一个命令而不是建库时顺手跑：找峰比导入贵一个量级，
        日常只想检索轴范围的人不该为它买单。

        `axis_quantity` 指定"在哪个轴上找峰"（默认 wavelength）。不指定时全部轴都找，
        但时间轴上的"峰"是源波动、不是谱线，检索出来没有意义——所以默认收窄。
        """
        registry = registry or Registry()
        pipeline = Pipeline(registry=registry)
        # 取数从 **objects** 出发，不从 files 出发：宽表（xlsx 一列一条谱）里
        # 只有第一条对象在 files 表有一行，按 files join 会让第 2 条之后的谱
        # 静默拿不到峰表——与 0.10.0 那次"8 条谱进库只剩 1 条"同源。
        # 派生件（role='derived'，如平台自己的产物）仍然排除：在它们上面建峰
        # 等于把自己的输出当实验数据。
        _base = ('SELECT o.id AS object_id, '
                 'COALESCE((SELECT f.abs_path FROM files f '
                 '          WHERE f.object_id=o.id '
                 '          ORDER BY CASE f.role WHEN \'primary\' THEN 0 '
                 '                   ELSE 1 END LIMIT 1), o.path) AS abs_path '
                 'FROM objects o JOIN axes a ON a.object_id=o.id ')
        _skip = ("AND NOT EXISTS (SELECT 1 FROM files f "
                 "WHERE f.object_id=o.id AND f.role='derived') "
                 "GROUP BY o.id ORDER BY abs_path")
        if axis_quantity:
            rows = self.db.execute(
                _base + 'WHERE a.quantity=? ' + _skip,
                (axis_quantity,)).fetchall()
        else:
            rows = self.db.execute(_base + 'WHERE 1=1 ' + _skip).fetchall()
        if limit:
            rows = rows[:int(limit)]
        # 必须跑完整配方再取峰：直接调 peaks.find 是在**未扣底**的原始强度上判 3σ，
        # 而基线水平本身往往就高于 3σ —— 一条 8000 点的谱会报出 2000+ 个"峰"。
        # 配方里先扣底再判峰才是平台对外的口径。
        try:
            recipe = registry.recipe(recipe)
        except KeyError:
            raise RuntimeError(u'配方不存在：%s' % recipe)
        if not any(s['op'] == 'peaks.find' for s in recipe.steps):
            raise RuntimeError(u'配方 %s 不含找峰步骤，无法建峰位索引' % recipe.name)
        # 配方里有没有拟合步骤决定这张表能不能支持 --y fwhm|area。
        # 记进 meta 而不是让下游猜：整列 NULL 时 trend 要能说清"是没有拟合
        # 这一步"还是"拟合了但全部失败"，两种情况的补救办法不一样。
        fit_model = ''
        for s in recipe.steps:
            if s['op'] == 'peaks.fit':
                fit_model = (s.get('params') or {}).get('model') or 'gaussian'
            elif s['op'] == 'peaks.moments':
                # 矩量法不拟合峰形，宽度/面积由积分与半高插值给出。
                # 记成 'moments' 而不是空串：下游报告要能说清这个数的来历。
                fit_model = 'moments'
        if overwrite:
            ids = [r['object_id'] for r in rows]
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                self.db.execute(
                    'DELETE FROM peaks WHERE object_id IN (%s)'
                    % ','.join('?' * len(chunk)), chunk)
        n_obj, n_peak, skipped, n_fit, n_merged, n_mom = 0, 0, 0, 0, 0, 0
        for r in rows:
            try:
                objs = pipeline.import_paths(r['abs_path'])
                obj = next((o for o in objs if o.id == r['object_id']), None)
                if obj is None or obj.quality.fidelity == 'F4':
                    skipped += 1
                    continue
                out = recipe.run(obj, registry)
                peaks = out.extensions.get('peaks') or []
                fits = out.extensions.get('fits') or []
            except Exception:                                  # noqa: BLE001
                skipped += 1
                continue
            # 拟合结果按 (曲线名, 峰位) 配回找峰结果。
            # 不能按下标配：宽度不可定的峰会被 _fit_one 返回但 status 非 ok，
            # 它仍在 fits 里占位（这是有意的，要知道为什么没宽度）；而
            # peaks.find 与 peaks.fit 遍历同一条 peaks 表，条数一致但**顺序**
            # 由配方保证，不该依赖。位置是这两份数据唯一的共同键。
            # 精度不同：peaks.find 记 4 位小数，拟合记 6 位——按 4 位对齐。
            fmap = {}
            merged_of = {}
            for f in fits:
                lam = f.get('lam_obs')
                if lam is None:
                    continue
                fmap[(f.get('measure'), round(float(lam), 4))] = f
                # peaks.fit 是**按归组**出结果的：间距小于 1×FWHM 的候选峰
                # （噪声把一条宽峰顶打成几个局部极大）只留最强的当代表，
                # 其余挂在这个代表的 merged_lam 里，不单独出记录。
                # 反查出来标 merged —— 否则它们看起来像"没拟合过"，
                # 而真相是"不构成独立的一条线"，两件事的补救办法不同。
                for m in (f.get('merged_lam') or []):
                    merged_of[(f.get('measure'), round(float(m), 4))] = f
            if peaks:
                rows_ins = []
                for p in peaks:
                    key = (p.get('measure'), round(p.get('lam') or 0.0, 4))
                    # 峰记录自带宽度/面积（peaks.moments）时直接取。
                    # 矩量法不产生 fits 表，也没有归组丢失，配回逻辑对它无意义；
                    # 硬走 fmap 会得到整列 NULL，看起来像"没跑过"。
                    # 判据用 mom_status 是否存在，而不是"数值是否非空"：
                    # 被矩量法排除的峰（触窗/多峰）也要把原因写进 fit_status，
                    # 否则下游只能看到 status=NULL 与"没跑过拟合"混在一起。
                    if p.get('mom_status'):
                        f = {'fwhm': p.get('fwhm'),
                             'fwhm_u': p.get('fwhm_u'),
                             'area': p.get('area'),
                             'area_u': p.get('area_u'),
                             'center_u': None,
                             'status': p.get('mom_status'),
                             'model': 'moments', 'chi2_red': None}
                        n_mom += 1
                    else:
                        f = fmap.get(key)
                        if f is None:
                            host = merged_of.get(key)
                            if host is not None:
                                f = {'status': 'merged',
                                     'model': host.get('model')}
                                n_merged += 1
                            else:
                                f = {}
                        else:
                            n_fit += 1
                    rows_ins.append((
                        r['object_id'], p.get('lam'), p.get('net'),
                        p.get('sigma'), p.get('pos_u'), p.get('snr'),
                        p.get('measure'),
                        f.get('fwhm'), f.get('fwhm_u'), f.get('area'),
                        f.get('area_u'), f.get('center_u'),
                        f.get('status'), f.get('model'), f.get('chi2_red'),
                        p.get('mom_center'), p.get('mom_center_u'),
                        p.get('mom_asym')))
                self.db.executemany(
                    'INSERT INTO peaks(object_id,position,height,sigma,pos_u,'
                    'snr,label,fwhm,fwhm_u,area,area_u,center_u,'
                    'fit_status,fit_model,chi2_red,'
                    'mom_center,mom_center_u,mom_asym) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', rows_ins)
                n_obj += 1
                n_peak += len(peaks)
        self.db.commit()
        # 峰表出自哪个配方、建在哪根轴上、什么时候建的，必须记下来：
        # 趋势曲线会引用这张表，而"这些峰是标准配方扣底后判的"与"是去尖峰后判的"
        # 不是同一批数。不记就等于让下游无法核对来源。
        self.set_meta('peaks_recipe', recipe.name)
        self.set_meta('peaks_axis', axis_quantity or '')
        self.set_meta('peaks_built_at', time.strftime('%Y-%m-%d %H:%M:%S'))
        self.set_meta('peaks_fit', fit_model)
        self.db.commit()
        return {'objects': n_obj, 'peaks': n_peak, 'skipped': skipped,
                'fits': n_fit, 'merged': n_merged, 'moments': n_mom,
                'fit_model': fit_model}

    def peak_rows(self):
        """峰表全量 + 每个峰所属对象的路径/条件，供趋势曲线使用。

        路径取 `objects.path` 而**不是** `files.abs_path`：宽表一个文件出 N 条
        对象，files 表只留第一行，靠它 join 会让第 2 条之后的谱静默消失
        ——正是 0.10.0 那次"8 条谱进库只剩 1 条"的同一类错误。

        返回 (rows, meta)。rows 每项是一个峰；meta 说明这批峰是谁建的，
        因为"标准配方扣底后判的峰"与"去尖峰后判的峰"不是同一批数。
        """
        meta = {
            'recipe': self.meta('peaks_recipe'),
            'axis': self.meta('peaks_axis'),
            'built_at': self.meta('peaks_built_at'),
            'fit': self.meta('peaks_fit'),
        }
        objs = {r['id']: dict(r) for r in self.db.execute(
            'SELECT id, path, fidelity, axis_quantity, axis_unit, state '
            'FROM objects')}
        meta['objects'] = len(objs)

        measures = {}
        conds, sources = {}, {}
        ids = list(objs)
        # SQLite 变量上限 32766（3.32+）；按 500 分批既安全又都走索引
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            ph = ','.join('?' * len(chunk))
            for r in self.db.execute(
                    'SELECT object_id, name, unit FROM measures '
                    'WHERE object_id IN (%s)' % ph, chunk):
                measures[(r['object_id'], r['name'] or '')] = r['unit'] or ''
            for r in self.db.execute(
                    'SELECT object_id, key, value, source FROM conditions '
                    'WHERE object_id IN (%s)' % ph, chunk):
                oid = r['object_id']
                # 人工补录覆盖仪器值：补录是"人核对过"的修正，不是另一个说法
                if r['source'] == 'manual' or r['key'] not in conds.get(oid, {}):
                    conds.setdefault(oid, {})[r['key']] = r['value']
                    sources.setdefault(oid, {})[r['key']] = r['source']

        peaks = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            ph = ','.join('?' * len(chunk))
            for r in self.db.execute(
                    'SELECT object_id, position, height, sigma, pos_u, snr, label, '
                    'fwhm, fwhm_u, area, area_u, center_u, '
                    'fit_status, fit_model, chi2_red, '
                    'mom_center, mom_center_u, mom_asym '
                    'FROM peaks WHERE object_id IN (%s) '
                    'ORDER BY object_id, label, position' % ph, chunk):
                peaks.setdefault(r['object_id'], []).append(dict(r))

        rows = []
        for oid, plist in peaks.items():
            o = objs.get(oid) or {}
            for p in plist:
                label = p['label'] or ''
                rows.append({
                    'object_id': oid,
                    'path': o.get('path') or '',
                    'fidelity': o.get('fidelity') or '',
                    'state': o.get('state') or '',
                    'axis_quantity': o.get('axis_quantity') or '',
                    'axis_unit': o.get('axis_unit') or '',
                    'measure': label,
                    'unit': measures.get((oid, label), ''),
                    'position': p['position'],
                    'height': p['height'],
                    'sigma': p['sigma'],
                    'pos_u': p['pos_u'],
                    'snr': p['snr'],
                    # 拟合列可能整列 NULL（配方没有 peaks.fit）。NULL 不是 0：
                    # 下游要能区分"没拟合"与"拟合出 0 宽度"。
                    'fwhm': p['fwhm'],
                    'fwhm_u': p['fwhm_u'],
                    'area': p['area'],
                    'area_u': p['area_u'],
                    'center_u': p['center_u'],
                    'fit_status': p['fit_status'],
                    'fit_model': p['fit_model'],
                    'chi2_red': p['chi2_red'],
                    # 矩量法列：只有 peaks.moments 跑过才有值。与拟合列分开，
                    # 是因为同一个峰两条路给的宽度/面积本来就不同。
                    'mom_center': p['mom_center'],
                    'mom_center_u': p['mom_center_u'],
                    'mom_asym': p['mom_asym'],
                    'conds': conds.get(oid, {}),
                    'cond_sources': sources.get(oid, {}),
                })
        meta['with_peaks'] = len(peaks)
        return rows, meta

    # -- 检索 ---------------------------------------------------------
    def search(self, criteria):
        """按 `query.Criteria` 查询，返回对象行（含物理路径与条件）。

        路径与条件**批量取**，不逐行查。逐行查是 N+1：10000 个命中对象
        会触发 30000 次查询，单次检索从毫秒级变成几十秒——而 SQL 本身很快，
        慢的全是这个循环。
        """
        from .query import build_sql
        sql, params = build_sql(criteria)
        rows = self.db.execute(sql, params).fetchall()
        ids = [r['id'] for r in rows]
        paths = {}
        conds = {}
        manual = {}
        # SQLite 默认 SQLITE_MAX_VARIABLE_NUMBER=32766（3.32+），按 500 分批
        # 既安全又能让每次 IN 查询走索引。
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            ph = ','.join('?' * len(chunk))
            for r in self.db.execute(
                    'SELECT object_id, abs_path FROM files WHERE object_id IN (%s) '
                    "AND role!='derived' ORDER BY abs_path" % ph, chunk):
                paths.setdefault(r['object_id'], []).append(r['abs_path'])
            for r in self.db.execute(
                    'SELECT object_id, key, value, source FROM conditions '
                    'WHERE object_id IN (%s) ORDER BY object_id, key' % ph, chunk):
                target = manual if r['source'] == 'manual' else conds
                target.setdefault(r['object_id'], {})[r['key']] = r['value']
        out = []
        for r in rows:
            item = dict(r)
            item['paths'] = paths.get(r['id'], [])
            item['conditions'] = conds.get(r['id'], {})
            item['manual'] = manual.get(r['id'], {})
            out.append(item)
        return out

    def _row_item(self, r):
        """单个对象行（`unannotated` 等小结果集用）。大结果集走 `search` 的批量路径。"""
        item = dict(r)
        item['paths'] = [f['abs_path'] for f in self.db.execute(
            'SELECT abs_path FROM files WHERE object_id=? '
            "AND role!='derived' ORDER BY abs_path", (r['id'],))]
        # 条件带来源：仪器报的与人填的必须能分开看（P4 验收标准）
        item['conditions'] = {
            c['key']: c['value'] for c in self.db.execute(
                'SELECT key,value FROM conditions WHERE object_id=? '
                "AND source!='manual' ORDER BY key", (r['id'],))}
        item['manual'] = {
            c['key']: c['value'] for c in self.db.execute(
                "SELECT key,value FROM conditions WHERE object_id=? "
                "AND source='manual' ORDER BY key", (r['id'],))}
        return item

    # -- 一致性 -------------------------------------------------------
    def check(self, roots=None, hash_changed=True, progress=None):
        """对照磁盘：缺失 / 内容变了 / 未登记 / 重复路径。只出清单，不修复。"""
        roots = [os.path.abspath(r) for r in (roots or [])]
        missing, changed, orphan = [], [], []
        known = {r['abs_path']: r for r in self.db.execute('SELECT * FROM files')}
        for p, r in known.items():
            if not os.path.isfile(p):
                missing.append({'path': p, 'object_id': r['object_id'],
                                'role': r['role'],
                                'note': u'索引有、磁盘无（文件被移动或删除）'})
                continue
            st = os.stat(p)
            if st.st_size != r['size_bytes'] or abs(st.st_mtime - r['mtime']) > 1e-6:
                if hash_changed:
                    if sha256_file(p) == r['sha256']:
                        changed.append({'path': p, 'object_id': r['object_id'],
                                        'note': u'仅时间戳/元数据变化，内容未变'})
                    else:
                        changed.append({'path': p, 'object_id': r['object_id'],
                                        'note': u'内容已变：索引里的解析结果已失效'})
                else:
                    changed.append({'path': p, 'object_id': r['object_id'],
                                    'note': u'大小或时间戳变化（未复核哈希）'})
        if roots:
            for base in roots:
                for p in iter_files([base]):
                    if os.path.abspath(p) not in known:
                        orphan.append({'path': p,
                                       'note': u'磁盘有、索引无（新增或索引后被放入）'})
        return {'missing': missing, 'changed': changed, 'orphan': orphan,
                'summary': {'missing': len(missing), 'changed': len(changed),
                            'orphan': len(orphan), 'indexed_files': len(known)}}

    # -- 统计 ---------------------------------------------------------
    def stats(self):
        q = lambda sql, *a: self.db.execute(sql, a).fetchone()[0]     # noqa: E731
        fid = {r['fidelity']: r['n'] for r in self.db.execute(
            'SELECT fidelity, COUNT(*) n FROM objects GROUP BY fidelity')}
        sig = {r['sigma_origin']: r['n'] for r in self.db.execute(
            'SELECT sigma_origin, COUNT(*) n FROM objects GROUP BY sigma_origin')}
        roles = {r['role']: r['n'] for r in self.db.execute(
            'SELECT role, COUNT(*) n FROM files GROUP BY role')}
        # 拟合状态分布：一眼看出"这张峰表能不能给宽度"。
        # 没有拟合（整列 NULL）时这个字典是空的，不是全 0。
        pfit = {r['fit_status']: r['n'] for r in self.db.execute(
            'SELECT fit_status, COUNT(*) n FROM peaks '
            'WHERE fit_status IS NOT NULL GROUP BY fit_status')}
        return {
            'db': self.path,
            'db_bytes': os.path.getsize(self.path) if os.path.isfile(self.path) else 0,
            'annotations_file': self.ann_path,
            'annotations_bytes': (os.path.getsize(self.ann_path)
                                  if os.path.isfile(self.ann_path) else 0),
            'files': q('SELECT COUNT(*) FROM files'),
            'objects': q('SELECT COUNT(*) FROM objects'),
            'fidelity': fid, 'sigma': sig, 'roles': roles,
            'conditions': q('SELECT COUNT(*) FROM conditions'),
            'manual_conditions': q("SELECT COUNT(*) FROM conditions "
                                   "WHERE source='manual'"),
            'annotations': q('SELECT COUNT(*) FROM annotations'),
            'peaks': q('SELECT COUNT(*) FROM peaks'),
            'peaks_fit': pfit,
            'conflicts': q('SELECT COUNT(*) FROM conflicts'),
        }

    # -- 备份与恢复 ---------------------------------------------------
    def backup(self, to_dir, copy_db=True):
        """备份到目录。**补录文件是主体**，db 只是可选附带。

        真要恢复的东西只有两样：补录事实源，和"当初扫了哪些目录"。
        其余（对象、条件、峰位）都能重新扫出来——备份一个 7 MB 的投影没有意义，
        但为了"恢复后逐字节一致"的可核对性，默认还是把 db 一起带走。

        返回写入的清单（也是 `restore` 的唯一输入）。
        """
        to_dir = os.path.abspath(to_dir)
        os.makedirs(to_dir, exist_ok=True)
        stats = self.stats()
        manifest = {
            'format': annotate.FORMAT,
            'schema': SCHEMA,
            'index_version': INDEX_VERSION,
            'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'parse_sig': self.meta('parse_sig'),
            'built_at': self.meta('built_at'),
            'source_roots': json.loads(self.meta('source_roots') or '[]'),
            'stats': {k: v for k, v in stats.items()
                      if isinstance(v, (int, float, str))},
            'annotations_file': None,
            'annotations_sha256': None,
            'db_file': None,
            'db_sha256': None,
        }
        if os.path.isfile(self.ann_path):
            name = 'annotations.jsonl'
            shutil.copy2(self.ann_path, os.path.join(to_dir, name))
            manifest['annotations_file'] = name
            manifest['annotations_sha256'] = annotate.file_digest(
                os.path.join(to_dir, name))
        if copy_db and os.path.isfile(self.path):
            name = os.path.basename(self.path)
            self.db.commit()
            shutil.copy2(self.path, os.path.join(to_dir, name))
            manifest['db_file'] = name
            manifest['db_sha256'] = annotate.file_digest(
                os.path.join(to_dir, name))
        with open(os.path.join(to_dir, 'backup.json'), 'w',
                  encoding='utf-8', newline='\n') as f:
            json.dump(manifest, f, ensure_ascii=False, indent=1, sort_keys=True)
        return manifest


def restore(from_dir, db_path=DEFAULT_DB, ann_path=None, rebuild=True,
            overwrite=False, registry=None, rules_path=DEFAULT_RULES,
            progress=None):
    """从备份目录恢复。返回报告；不删除任何原始数据。

    恢复的真实内容只有补录（任何原始文件里都不存在的字段）。索引库是投影，
    正常路径是"照着 `source_roots` 重新扫一遍"，而不是把旧库拷回来——
    拷回来的旧库可能带着已经过时的解析语义。只有在源目录不可访问时才退回到
    拷贝旧库，并在报告里明确标注"库是旧的、解析语义未复核"。
    """
    from_dir = os.path.abspath(from_dir)
    man_path = os.path.join(from_dir, 'backup.json')
    if not os.path.isfile(man_path):
        raise FileNotFoundError(u'不是备份目录（缺 backup.json）：%s' % from_dir)
    with open(man_path, 'r', encoding='utf-8') as f:
        man = json.load(f)

    db_path = os.path.abspath(db_path)
    if os.path.isfile(db_path):
        if not overwrite:
            raise FileExistsError(
                u'目标库已存在：%s（确认覆盖需显式指定 overwrite）' % db_path)
        for suffix in ('', '-wal', '-shm'):
            if os.path.isfile(db_path + suffix):
                os.remove(db_path + suffix)

    ann_src = None
    if man.get('annotations_file'):
        ann_src = os.path.join(from_dir, man['annotations_file'])
        if not os.path.isfile(ann_src):
            raise FileNotFoundError(u'备份里的补录文件缺失：%s' % ann_src)
        want = man.get('annotations_sha256')
        if want and annotate.file_digest(ann_src) != want:
            raise ValueError(u'补录文件校验失败（SHA256 与清单不符）')

    target_ann = os.path.abspath(ann_path) if ann_path else \
        annotate.default_path(db_path)
    if ann_src and os.path.abspath(ann_src) != target_ann:
        os.makedirs(os.path.dirname(target_ann) or '.', exist_ok=True)
        shutil.copy2(ann_src, target_ann)

    roots = [r for r in (man.get('source_roots') or []) if os.path.isdir(r)]
    missing_roots = [r for r in (man.get('source_roots') or [])
                     if not os.path.isdir(r)]
    idx = Index(db_path, ann_path=target_ann)
    report = {'from': from_dir, 'db': db_path, 'annotations': target_ann,
              'rebuild': False, 'missing_roots': missing_roots,
              'copied_db': False, 'compare': {}, 'ok': True, 'notes': []}
    try:
        if rebuild and roots:
            idx.build(roots, incremental=False, registry=registry,
                      rules_path=rules_path, progress=progress)
            report['rebuild'] = True
        elif man.get('db_file') and os.path.isfile(
                os.path.join(from_dir, man['db_file'])):
            src = os.path.join(from_dir, man['db_file'])
            if man.get('db_sha256') and annotate.file_digest(src) != man['db_sha256']:
                raise ValueError(u'库文件校验失败（SHA256 与清单不符）')
            idx.close()
            shutil.copy2(src, db_path)
            idx = Index(db_path, ann_path=target_ann)
            report['copied_db'] = True
            # 两种原因要分开说：用户要求不重扫 vs 源目录没了。
            # 混成一句会让人以为数据丢了。
            if not rebuild:
                report['notes'].append(
                    u'按要求未重扫源目录，库是从备份直接拷回的（补录已重放）')
            else:
                report['notes'].append(
                    u'源目录不可访问，库是从备份直接拷回的：解析语义未按当前版本复核')
        ann = idx.apply_annotations()
        now = idx.stats()
        before = man.get('stats') or {}
        fields = ('files', 'objects', 'conditions', 'annotations', 'manual_conditions')
        cmp = {k: {'before': before.get(k), 'after': now.get(k)} for k in fields}
        cmp['annotations_active'] = {'before': before.get('annotations'),
                                     'after': ann['active']}
        report['compare'] = cmp
        report['peaks_before'] = before.get('peaks')
        report['peaks_after'] = now.get('peaks')
        if (before.get('peaks') or 0) and not (now.get('peaks') or 0):
            report['notes'].append(
                u'峰位索引未随恢复重建（它由数据算出，不是备份内容）：'
                u'需要按峰位检索请重跑 index peaks')
        # 判据只认"不可重建的东西"：补录一条都不能少；对象数允许因源目录变动而不同
        if ann['active'] < (before.get('annotations') or 0):
            report['ok'] = False
            report['notes'].append(u'补录条数少于备份记录，恢复不完整')
        for chk in ann.get('errors') or []:
            report['ok'] = False
            report['notes'].append(u'补录第 %s 行无法解析：%s'
                                   % (chk.get('line'), chk.get('error')))
        report['annotations_active'] = ann['active']
        return report
    finally:
        idx.close()
