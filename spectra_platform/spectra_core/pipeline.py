# -*- coding: utf-8 -*-
"""七阶段导入管线（S1 最小实现，无界面、无网络、无仪器）。

阶段：发现 → 探测 → 协商 → 解析 → 语义绑定 → 校验 → 登记。
依据：《数据导入扩展规范 v1》§2 §5 §8；21:25 定案的 σ 重建口径在此为唯一实现。

保真度规则（RULES）是产品口径的唯一来源；PoC 探针不再作为口径依据。
"""
import math
import os
import re
import time

from .grid import gaps
from .table_parts import sniff_delimiter, split_row
from .model import (Axis, Measure, Provenance, Quality, new_object,
                    sha256_file, Diagnostic, SCHEMA_VERSION)
from .registry import Registry
from .uncertainty import (SEM_NATIVE, SEM_NONE, SEM_POISSON, audit,
                          normalise, poisson_sigma)
from .store import ObjectStore, empty_for

STATUS_RE = re.compile(r'_(?:aborted|terminated|incomplete|fail\d*)(?:-\d+)?_')
STAMP_RE = re.compile(r'_(?:\d{14}|\d{8}_\d{4,6})(?:_|\.)')
CJK_RE = re.compile(u'[\u4e00-\u9fff]')
UNKNOWN_RE = re.compile(u'\u672a\u767b\u8bb0|\u672a\u77e5|\\?|\u672a\u586b')

RULES = [
    'R1 无探测器命中 → F4 仅存档（字节+哈希已登记、可检索、可升级），零拒绝终点',
    'R2 以列映射模板的 fidelity_base 为起点；不靠文件名/类型白名单判定',
    'R3 状态段（aborted/terminated/incomplete/fail）→ 降到 F1 并记 Quality',
    'R4 语义靠推测（模板 guessed=true）→ 降到 F2；缺注释上下文且无可解析时间戳 → 降到 F2',
    'R5 σ 由 total_counts / counts 重建 → **不降级**（21:25 定案 F0），强制标 sigma_origin=rebuilt 并出诊断',
    'R6 unknown ≠ 0：条件头出现 未登记/未知/? 时只记诊断，绝不填 0',
    'R7 升级生成新版本，旧版本保留并写 upgraded_from / superseded_by 关系',
]

_IMPORTER = {'name': 'spectra_core.pipeline', 'version': '1', 'schema': SCHEMA_VERSION}


def read_context(path, head_lines=40):
    """只读采集上下文：前 N 行、编码、注释前缀、表头、列。"""
    raw = []
    with open(path, 'rb') as f:
        for _ in range(head_lines):
            line = f.readline()
            if not line:
                break
            raw.append(line)
    lines, encoding = [], 'replace'
    for enc in ('utf-8', 'gbk'):
        try:
            lines = [b.decode(enc).rstrip('\r\n') for b in raw]
            encoding = enc
            break
        except UnicodeDecodeError:
            continue
    if not lines:
        lines = [b.decode('utf-8', errors='replace').rstrip('\r\n') for b in raw]
    first = next((ln.strip() for ln in lines if ln.strip()), '')
    prefix = first[0] if first and first[0] in ('#', '!', ';', '%') else ''
    # prefix 为空表示没有注释语法；此时不把数据行误当作上下文
    comments = [ln for ln in lines
                if ln.strip() and prefix and ln.lstrip().startswith(prefix)]
    header, columns = None, []
    # 表头按内容嗅探分隔符再切：仪器导出默认用制表符的并不少见，
    # 写死逗号会让同一套列名在 TSV 里全部失配、被迫走低保真兜底。
    delim, n_fields = sniff_delimiter(lines, prefix)
    if n_fields:
        for ln in lines:
            s = ln.strip()
            if not s or (prefix and s.startswith(prefix)):
                continue
            parts = split_row(s, delim)
            if len(parts) == n_fields:
                header = s
                columns = parts
                break
    name = os.path.basename(path)
    stem, dot, ext = name.rpartition('.')
    return {
        'path': path, 'name': name, 'stem': stem if dot else name,
        'ext': ext.lower() if dot else '',
        'encoding': encoding, 'lines': lines, 'prefix': prefix,
        'comments': comments, 'has_context': bool(comments),
        'header': header, 'columns': columns,
        'has_stamp': bool(STAMP_RE.search(name)),
        'status': bool(STATUS_RE.search(name)),
        'has_cjk_header': bool(CJK_RE.search(''.join(comments))),
        'magic': next((ln.strip() for ln in lines
                       if ln.strip() and not ln.lstrip().startswith(prefix or '\0')), ''),
    }


def probe(ctx, registry):
    """阶段 2：所有探测器投票，返回候选列表。"""
    out = []
    for p in registry.probes:
        try:
            res = p['detect'](ctx, registry.templates) or []
        except Exception as e:                                 # noqa: BLE001
            out.append({'code': 'PROBE_ERROR', 'probe_id': p['id'],
                        'evidence': repr(e), 'confidence': 0})
            continue
        if isinstance(res, dict):
            res = [res]
        for r in res:
            r = dict(r)
            r['probe_id'] = p['id']
            r.setdefault('confidence', 50)
            r.setdefault('priority', p.get('priority', 100))
            r.setdefault('evidence', '')
            out.append(r)
    out.sort(key=lambda r: (-int(r.get('confidence', 0)),
                            -int(r.get('priority', 100))))
    return out


def negotiate(ctx, candidates, obj):
    """阶段 3：多候选不猜 —— 取最高分；并列时记诊断并取最保守者。"""
    usable = [c for c in candidates if 'template' in c or 'parser' in c]
    if not usable:
        return None
    top = usable[0]
    ties = [c for c in usable[1:]
            if int(c.get('confidence', 0)) == int(top.get('confidence', 0))]
    if ties:
        obj.diag('MULTI_CANDIDATE', 'maintenance', 'probe',
                 'confidence tie: %s' % [c['probe_id'] for c in usable],
                 u'多个探测器置信度相同，取优先级最高者并记录候选',
                 u'可显式声明导入模板消除歧义')
    return top


def parse(ctx, chosen, registry):
    """阶段 4：调用命中的解析器，返回草案。"""
    pid = chosen['probe_id']
    parsers = registry.parser_for(pid)
    if not parsers:
        return None
    return parsers[0]['parse'](ctx, chosen)


def _rebuild_sigma(values, counts):
    """σ = x/√N（等价于 √N/T）。唯一实现在 uncertainty.poisson_sigma。"""
    return poisson_sigma(values, counts)


def bind(ctx, chosen, draft, obj, rules=None):
    """阶段 5：语义绑定 —— 轴/量/单位/σ/能力/扩展域/保真度。"""
    specs = draft.get('column_specs', {})
    cols = draft.get('columns', {})
    template = chosen.get('template') or {}
    guessed = bool(draft.get('guessed') or template.get('guessed'))

    axis_specs = [(c, s) for c, s in specs.items() if s.get('role') == 'axis']
    measure_specs = [(c, s) for c, s in specs.items() if s.get('role') == 'measure']
    sigma_specs = [(c, s) for c, s in specs.items() if s.get('role') == 'sigma']
    counts_specs = [(c, s) for c, s in specs.items() if s.get('role') == 'counts']

    for col, spec in axis_specs:
        vals = cols.get(col, [])
        factor = spec.get('factor')
        if factor:
            try:
                vals = [float(v) * float(factor) for v in vals]
            except (TypeError, ValueError):
                pass
        obj.axes.append(Axis(name=col, quantity=spec.get('quantity', col),
                             unit=spec.get('convert_to') or spec.get('unit', ''),
                             values=vals,
                             resolution=spec.get('resolution'),
                             interpolated=bool(spec.get('interpolated'))))

    for col, spec in measure_specs:
        vals = cols.get(col, [])
        sigma, origin = None, 'none'
        native_sigma = (sigma_specs[0][0] if sigma_specs else None)
        # 模板声明了 σ 列不等于文件里真有该列：必须检查数据是否存在。
        # counts 列同理——漏检会得到 sigma=[] 却标 origin=poisson 的空壳。
        counts_col = counts_specs[0][0] if counts_specs else None
        if native_sigma is not None and cols.get(native_sigma):
            sigma = cols[native_sigma]
            origin = SEM_NATIVE
        elif counts_col and len(cols.get(counts_col) or []) == len(vals):
            # 长度必须逐点对齐：zip 会在短的那边静默截断，留下比数据短的 σ
            sigma = _rebuild_sigma(vals, cols.get(counts_col, []))
            origin = SEM_POISSON
        else:
            # 只有 cps 但有积分时间，同样能还原泊松 σ：σ = √(x/T)。
            # 这是"外部来源也能定量"的入口——不必有计数列，只要有 dwell。
            dwell = spec.get('dwell_s') or template.get('dwell_s')
            if dwell:
                try:
                    sigma = [math.sqrt(v / float(dwell)) if v and v > 0 else 0.0
                             for v in vals]
                    origin = SEM_POISSON
                except (TypeError, ValueError):
                    sigma, origin = None, SEM_NONE
        obj.measures.append(Measure(
            name=spec.get('label', col), quantity=spec.get('quantity', col),
            unit=spec.get('unit', ''), values=vals,
            sigma=sigma, sigma_origin=origin))
        obj.quality.sigma_origin = origin

    obj.capabilities = list(draft.get('capabilities')
                            or template.get('capabilities', []))
    obj.semantic_tags = list(draft.get('semantic_tags') or [])
    obj.provenance = Provenance(
        source_paths=[ctx['path']],
        source_sha256={ctx['path']: obj.content_sha256},
        software={'importer': _IMPORTER, 'template': template.get('name'),
                  'probe': chosen.get('probe_id')},
        importer=dict(_IMPORTER),
        recipe={}, operator=None, config_hashes={})
    if ctx['comments']:
        obj.add_extension('raw_header', '1', {
            'lines': ctx['comments'][:20],
            'language': 'zh' if ctx['has_cjk_header'] else 'en',
        })

    fidelity = template.get('fidelity_base', draft.get('fidelity_base', 'F0'))
    rank = {'F0': 0, 'F1': 1, 'F2': 2, 'F3': 3, 'F4': 4}

    def lower(target):
        nonlocal fidelity
        if rank.get(fidelity, 4) < rank[target]:
            fidelity = target

    if ctx['status']:
        lower('F1')
    if guessed:
        lower('F2')
        # 推断出来的语义必须让人看得见：F2 的含义就是"能读进来，但轴/单位/σ 是猜的"。
        # 只降保真度不写说明，用户拿到的就是一个看不出问题的对象。
        notes = [n for n in (draft.get('notes') or []) if n]
        if notes:
            obj.extensions['import_notes'] = list(notes)
            obj.diag('SEMANTICS_GUESSED', 'maintenance', 'columns',
                     '; '.join(notes[:3]),
                     u'列语义由通用规则推断（非模板声明），共 %d 条依据；'
                     u'轴单位/σ 口径可能不准，定量或出图前须人工核对'
                     % len(notes))
    no_ctx_ok = bool(draft.get('no_context_required')
                     or template.get('no_context_required'))
    if not ctx['has_context'] and not ctx['has_stamp'] and not no_ctx_ok:
        lower('F2')
    obj.quality.fidelity = fidelity
    obj.quality.state = 'incomplete' if ctx['status'] else 'complete'
    obj.quality.capabilities = list(obj.capabilities)
    apply_limitations(ctx, draft, obj, rules)
    return obj


def _match_condition(cond, text, segment_count):
    """单条件匹配；命中返回证据字符串，否则 None。"""
    phrases = cond.get('comment_contains_any') or []
    for p in phrases:
        if p and p in text:
            return p
    need = cond.get('segment_count_gte')
    if need is not None and segment_count >= int(need):
        return 'segment_count=%d' % segment_count
    if cond.get('header_contains_any'):
        return None                     # 表头类条件由模板负责，这里不重复实现
    return None


def apply_limitations(ctx, draft, obj, rules):
    """能力标注器：按声明式规则把\"被禁能力\"挂到对象上。

    规则来自 rules/*.json，新增一条限制不改核心。只标注、不删数据：
    对象仍然可检索、可看图、可做允许的算子；被禁能力只在算子执行前拦截。
    """
    text = ' '.join(ctx['comments'])
    segment_count = int(draft.get('segment_count') or 0)
    for rule in rules or []:
        match = rule.get('match') or {}
        conds = match.get('any_of') or [match]
        evidence = None
        for cond in conds:
            evidence = _match_condition(cond, text, segment_count)
            if evidence:
                break
        if not evidence:
            continue
        cap = rule['capability']
        obj.quality.forbidden.append({
            'capability': cap,
            'reason': rule.get('reason', ''),
            'evidence': evidence,
            'source': 'rule:%s@%s' % (rule['id'], rule.get('version', '1')),
            'suggestion': rule.get('suggestion', ''),
            'severity': rule.get('severity', 'blocking'),
        })
        level = {'blocking': 'blocking', 'maintenance': 'maintenance'}.get(
            rule.get('severity', 'blocking'), 'info')
        obj.diag('CAPABILITY_FORBIDDEN', level, cap, evidence,
                 u'禁用能力 %s：%s' % (cap, rule.get('reason', '')),
                 rule.get('suggestion', ''))
    if segment_count >= 2:
        obj.extensions['segments'] = {
            'count': segment_count,
            'declared': list(draft.get('segments_declared') or []),
        }
    return obj


def validate(ctx, obj):
    """阶段 6：未知≠0、σ 标记、状态、残缺、无 σ —— 全部落稳定代码。"""
    text = ' '.join(ctx['comments'])
    if UNKNOWN_RE.search(text):
        obj.diag('UNKNOWN_NOT_ZERO', 'maintenance', 'conditions',
                 text[:120], u'条件头含 未登记/未知/?，已按未知处理，未填 0')
    if ctx['status']:
        obj.diag('STATUS_SEGMENT', 'info', 'name', ctx['name'],
                 u'残缺状态：可见可检索，默认不进入正式统计')
    if normalise(obj.quality.sigma_origin) == SEM_POISSON:
        obj.diag('SIGMA_REBUILT', 'info', 'sigma',
                 'counts/total_counts', u'σ 由计数重建（21:25 定案不降级）；'
                 u'出图/报数须标注，跨批次定量比较前须核对窗长/nrec/BWTH 与标定基线')
    elif obj.quality.sigma_origin == 'none' and obj.measures:
        obj.diag('SIGMA_UNAVAILABLE', 'maintenance', 'sigma',
                 'no sigma/counts column', u'无不确定度且不伪造；出图不画误差带')
    if obj.quality.fidelity == 'F4':
        obj.diag('ARCHIVED_ONLY', 'info', 'fidelity',
                 'no probe match', u'仅存档：可挂解析器后升级重解析')
    for ax in obj.axes:
        # 缺测段在导入阶段就登记（数据本身的属性，不依赖任何算子）
        holes = gaps(ax.values)
        if holes:
            ax.missing_intervals = holes
            if not obj.quality.missing_intervals:
                obj.quality.missing_intervals = list(holes)
            obj.diag('MISSING_INTERVAL', 'maintenance', 'axis',
                     ';'.join('%.3f-%.3f' % (a, b) for a, b in holes),
                     u'采样网格断裂 %d 处：该段不插值、不参与比较，出图断开'
                     % len(holes))
    for mi, m in enumerate(obj.measures):
        origin = normalise(m.sigma_origin)
        if origin == SEM_NATIVE:
            obj.diag('SIGMA_NATIVE', 'info', 'sigma', m.name,
                     u'原生不确定度列')
        # 口径审计在**导入阶段**就做：不确定度能不能用，不取决于后面跑哪个算子
        ax_q = (obj.axes[mi].quantity if mi < len(obj.axes)
                else (obj.axes[0].quantity if obj.axes else None))
        rep = audit(m.values, m.sigma, origin=origin, axis_quantity=ax_q)
        obj.extensions.setdefault('uncertainty', {})[m.name] = rep
        if rep['verdict'] == 'understated':
            obj.diag('SIGMA_UNDERSTATED', 'maintenance', 'sigma', m.name,
                     'ratio=%.2f' % rep['ratio'],
                     u'“%s”的实测噪声是声明 σ 的 %.1f 倍：按 %.0fσ 判峰会放过假峰。'
                     u'σ 语义=%s；核对积分时间/计数口径，或改用实测噪声'
                     % (m.name, rep['ratio'], 3.0, origin))
        elif rep['verdict'] == 'overstated':
            obj.diag('SIGMA_OVERSTATED', 'maintenance', 'sigma', m.name,
                     'ratio=%.2f' % rep['ratio'],
                     u'“%s”的实测噪声只有声明 σ 的 %.2f 倍：判据偏严，弱线会被漏掉'
                     % (m.name, rep['ratio']))


class Pipeline:
    def __init__(self, registry=None, store=None):
        self.registry = registry or Registry()
        self.store = store or ObjectStore()

    def import_file(self, path):
        """七阶段全流程；只读输入，产物只在内存中。"""
        path = os.path.abspath(path)
        sha = sha256_file(path)
        size = os.path.getsize(path)
        existing = self.store.by_hash.get(sha)
        if existing:
            obj = self.store.get(existing)
            obj.diag('DUPLICATE_SOURCE', 'info', 'path', path,
                     u'内容哈希相同，复用已有逻辑对象')
            return obj, self.store

        # 统一从 F4 存档对象起步：state / capabilities / provenance 只有一处定义
        ctx = read_context(path)
        obj = empty_for(path, sha, size)

        candidates = probe(ctx, self.registry)          # 2 探测
        chosen = negotiate(ctx, candidates, obj)        # 3 协商
        if chosen is None:
            obj.diag('NO_PROBE_MATCH', 'info', 'probe',
                     ';'.join(c.get('probe_id', '?') for c in candidates) or 'none',
                     u'暂无解析器：按 F4 先存后解，不拒绝',
                     u'在 adapters/ 或 templates/ 新增注册项后可升级')
            validate(ctx, obj)
            self.store.register(obj)
            return obj, self.store

        draft = parse(ctx, chosen, self.registry)       # 4 解析
        if not draft:
            obj.diag('NO_PARSER', 'maintenance', 'probe', chosen['probe_id'],
                     u'探测器命中但无解析器，按 F4 存档')
            validate(ctx, obj)
            self.store.register(obj)
            return obj, self.store

        bind(ctx, chosen, draft, obj, self.registry.rules)   # 5 绑定
        validate(ctx, obj)                             # 6 校验
        obj, _created = self.store.register(obj)       # 7 登记
        return obj, self.store

    def upgrade(self, old_id):
        """挂上新解析器后重解析：旧版本保留，生成新版本。"""
        old = self.store.get(old_id)
        if old is None:
            raise KeyError(old_id)
        path = old.provenance.source_paths[0]
        ctx = read_context(path)
        candidates = probe(ctx, self.registry)
        chosen = negotiate(ctx, candidates, old)
        if chosen is None:
            return None
        draft = parse(ctx, chosen, self.registry)
        if not draft:
            return None
        fresh = new_object(path, old.content_sha256, old.raw_bytes)
        fresh.provenance.source_paths = [path]
        fresh.provenance.source_sha256 = {path: old.content_sha256}
        bind(ctx, chosen, draft, fresh, self.registry.rules)
        validate(ctx, fresh)
        return self.store.upgrade(old_id, fresh)

    def summary(self):
        return {'registry': self.registry.summary(), 'store': self.store.summary(),
                'rules': RULES}
