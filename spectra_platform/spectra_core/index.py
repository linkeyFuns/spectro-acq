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
import sqlite3
import time

from .grid import step_of
from .model import sha256_file
from .pipeline import Pipeline, read_context
from .registry import Registry
from .uncertainty import normalise

SCHEMA = 'spectra-index/1'
INDEX_VERSION = '1'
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
    '''CREATE TABLE IF NOT EXISTS peaks (
        object_id TEXT NOT NULL,
        position REAL NOT NULL,
        height REAL,
        snr REAL,
        label TEXT)''',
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
        note TEXT)''',
    'CREATE INDEX IF NOT EXISTS ix_obj_fid ON objects(fidelity, state)',
    'CREATE INDEX IF NOT EXISTS ix_obj_axis ON objects(axis_quantity, axis_unit, axis_min, axis_max)',
    'CREATE INDEX IF NOT EXISTS ix_axes_q ON axes(quantity, unit)',
    'CREATE INDEX IF NOT EXISTS ix_cond_kv ON conditions(key, value)',
    'CREATE INDEX IF NOT EXISTS ix_cap ON capabilities(capability, forbidden)',
    'CREATE INDEX IF NOT EXISTS ix_peak ON peaks(position)',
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

    def __init__(self, db_path=DEFAULT_DB):
        self.path = os.path.abspath(db_path)
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(';\n'.join(_DDL))
        self.db.commit()
        self.rules, self.rules_note, self.rule_errors = [], '', []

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
                obj, _ = pipeline.import_file(path)
                role = self.add(obj, path, st)
            except Exception as e:                              # noqa: BLE001
                stat['errors'] += 1
                if len(stat['errors_detail']) < 20:
                    stat['errors_detail'].append('%s: %r' % (os.path.basename(path), e))
                continue
            stat['parsed'] += 1
            stat['duplicate'] += 1 if role == 'duplicate' else 0
            stat['derived'] += 1 if role == 'derived' else 0
            stat['unparsed'] += 1 if role == 'unparsed' else 0
        self.db.commit()
        stat['elapsed_ms'] = round((time.time() - t0) * 1000.0, 1)
        stat.update(self.stats())
        return stat

    def _touch_file(self, path, object_id, st):
        self.db.execute('UPDATE files SET size_bytes=?, mtime=? WHERE abs_path=?',
                        (st.st_size, st.st_mtime, path))

    def add(self, obj, abs_path, st=None):
        """把一个已导入对象写进索引，返回该文件的角色。

        角色：duplicate（内容已存在）/ derived（规则包命中）/ unparsed（F4）/
              primary（可解析的主数据）。
        """
        abs_path = os.path.abspath(abs_path)
        st = st or os.stat(abs_path)
        sha = obj.content_sha256
        exists = self.db.execute('SELECT id FROM objects WHERE id=?',
                                 (obj.id,)).fetchone()
        role, note = _role_of(abs_path, self.rules)
        if exists:
            role = 'duplicate'
        elif role is None:
            role = 'unparsed' if obj.quality.fidelity == 'F4' else 'primary'

        self._insert_file(abs_path, sha, st, obj.id, role, note)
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
                ins('conflicts',
                    'INSERT INTO conflicts VALUES(?,?,?,?)',
                    [(obj.id, k, ' | '.join(distinct),
                      u'来源：' + ','.join(sorted({s for _, s in vs})))])
        # 相同 key+value 只留一条（header 与 meta 重复时标注双来源）
        uniq, seen = [], set()
        for k, v, s in conds:
            if (k, v) in seen:
                continue
            seen.add((k, v))
            uniq.append((obj.id, k, v, s))

        ax0 = obj.axes[0] if obj.axes else None
        m0 = obj.measures[0] if obj.measures else None
        steps = [step_of(a.values) for a in obj.axes if a.values]
        gaps = sum(len(a.missing_intervals or []) for a in obj.axes)
        text = ' '.join(obj.extensions.get('raw_header', {})
                        .get('fields', {}).get('lines') or [])[:_MAX_TEXT]

        self.db.execute(
            'INSERT OR REPLACE INTO objects VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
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
        ins('axes', 'INSERT OR REPLACE INTO axes VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            axis_rows)

        m_rows = []
        for i, m in enumerate(obj.measures):
            lo, hi = _limits(m.values)
            m_rows.append((obj.id, i, m.name, m.quantity, m.unit,
                           normalise(m.sigma_origin), _median(m.sigma), lo, hi))
        ins('measures', 'INSERT OR REPLACE INTO measures VALUES(?,?,?,?,?,?,?,?,?)',
            m_rows)

        ins('conditions', 'INSERT INTO conditions VALUES(?,?,?,?)', uniq)

        cap_rows = [(obj.id, c, 0) for c in sorted(obj.capability_set())]
        cap_rows += [(obj.id, c, 1) for c in sorted(obj.forbidden_map())]
        ins('capabilities', 'INSERT OR IGNORE INTO capabilities VALUES(?,?,?)', cap_rows)

        diag_rows = sorted({(obj.id, d.get('code', '?'), d.get('level', 'info'))
                            for d in obj.diagnostics})
        ins('diagnostics', 'INSERT OR IGNORE INTO diagnostics VALUES(?,?,?)', diag_rows)
        return role

    def _insert_file(self, abs_path, sha, st, object_id, role, note=''):
        self.db.execute(
            'INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?,?,?)',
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
        if axis_quantity:
            rows = self.db.execute(
                "SELECT DISTINCT f.abs_path, f.object_id FROM files f "
                "JOIN axes a ON a.object_id=f.object_id "
                "WHERE f.role='primary' AND a.quantity=? "
                "GROUP BY f.object_id ORDER BY f.abs_path",
                (axis_quantity,)).fetchall()
        else:
            rows = self.db.execute(
                "SELECT DISTINCT abs_path, object_id FROM files "
                "WHERE role='primary' AND object_id IS NOT NULL "
                "ORDER BY abs_path").fetchall()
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
        if overwrite:
            ids = [r['object_id'] for r in rows]
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                self.db.execute(
                    'DELETE FROM peaks WHERE object_id IN (%s)'
                    % ','.join('?' * len(chunk)), chunk)
        n_obj, n_peak, skipped = 0, 0, 0
        for r in rows:
            try:
                obj, _ = pipeline.import_file(r['abs_path'])
                if obj.quality.fidelity == 'F4':
                    skipped += 1
                    continue
                out = recipe.run(obj, registry)
                peaks = out.extensions.get('peaks') or []
            except Exception:                                  # noqa: BLE001
                skipped += 1
                continue
            if peaks:
                self.db.executemany(
                    'INSERT INTO peaks VALUES(?,?,?,?,?)',
                    [(r['object_id'], p.get('lam'), p.get('net'),
                      p.get('snr'), p.get('measure')) for p in peaks])
                n_obj += 1
                n_peak += len(peaks)
        self.db.commit()
        return {'objects': n_obj, 'peaks': n_peak, 'skipped': skipped}

    # -- 检索 ---------------------------------------------------------
    def search(self, criteria):
        """按 `query.Criteria` 查询，返回对象行（含物理路径与条件）。"""
        from .query import build_sql
        sql, params = build_sql(criteria)
        rows = self.db.execute(sql, params).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item['paths'] = [f['abs_path'] for f in self.db.execute(
                'SELECT abs_path FROM files WHERE object_id=? '
                "AND role!='derived' ORDER BY abs_path", (r['id'],))]
            item['conditions'] = {
                c['key']: c['value'] for c in self.db.execute(
                    'SELECT key,value FROM conditions WHERE object_id=? '
                    'ORDER BY key', (r['id'],))}
            out.append(item)
        return out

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
        return {
            'db': self.path,
            'db_bytes': os.path.getsize(self.path) if os.path.isfile(self.path) else 0,
            'files': q('SELECT COUNT(*) FROM files'),
            'objects': q('SELECT COUNT(*) FROM objects'),
            'fidelity': fid, 'sigma': sig, 'roles': roles,
            'conditions': q('SELECT COUNT(*) FROM conditions'),
            'peaks': q('SELECT COUNT(*) FROM peaks'),
            'conflicts': q('SELECT COUNT(*) FROM conflicts'),
        }
