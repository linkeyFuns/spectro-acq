# -*- coding: utf-8 -*-
"""算子与配方的契约实现。

对应主方案 §6「流程与批处理」与 P0《平台数据契约 v1》§3：
  - 算子只认 DataObject，不认文件格式；
  - 输入不可变，输出是新对象，写 derived_from 关系与配方溯源；
  - 配方（recipe）= 有序算子 + 参数 + 版本；结果身份 =
    sha256(输入内容哈希 + 算子清单与版本 + 参数 + 配置哈希)；
  - 同一配方重复运行必须逐值一致（幂等），不得产生重复对象。
"""
import hashlib
import json
import time

from ..model import DataObject, Provenance, Quality

RANK = {'F0': 0, 'F1': 1, 'F2': 2, 'F3': 3, 'F4': 4}


class OperatorError(RuntimeError):
    """算子前置条件不满足：显式失败，不静默降级。"""

    def __init__(self, code, message, detail=None):
        super().__init__(message)
        self.code = code
        self.detail = detail or {}


class Operator:
    """最小处理单元。子类实现 apply()，只读输入，返回新对象。

    能力协商（契约 §4）：
      requires —— 必须声明且未被禁用的能力；
      forbids  —— 一旦对象**显式禁用**该能力即拒绝，并给出禁用理由。
                  与 requires 的差别在诊断：缺能力说"没有"，被禁用说"为什么没有"。
      produces —— 执行后新增的能力（单一来源，算子内不再手工改 capabilities）；
      revokes  —— 执行后失效的能力（例如做过插值就不能再当原始采样）。
    """

    id = 'operator'
    version = '1'
    requires = ()          # 能力标签，不满足则拒绝执行
    forbids = ()           # 被禁用即拒绝（负向能力，带理由）
    produces = ()
    revokes = ()
    params = {}            # 参数名 -> 默认值；未知参数一律报错

    def check(self, obj, **kw):
        forbidden = obj.forbidden_map()
        blocked = [(c, forbidden[c]) for c in self.forbids if c in forbidden]
        if blocked:
            cap, item = blocked[0]
            raise OperatorError(
                'FORBIDDEN_BY_LIMITATION',
                u'算子 %s 需要能力 %s，但该对象已禁用：%s' % (
                    self.id, cap, item.get('reason') or u'未说明'),
                {'object': obj.id, 'capability': cap,
                 'reason': item.get('reason', ''),
                 'evidence': item.get('evidence', ''),
                 'source': item.get('source', ''),
                 'suggestion': item.get('suggestion', '')})
        available = obj.capability_set()
        missing = [c for c in self.requires if c not in available]
        if missing:
            raise OperatorError(
                'MISSING_CAPABILITY',
                u'算子 %s 需要能力 %s，该对象不具备' % (self.id, ','.join(missing)),
                {'object': obj.id, 'missing': missing,
                 'available': sorted(available)})
        unknown = [k for k in kw if k not in self.params]
        if unknown:
            raise OperatorError('UNKNOWN_PARAM',
                                u'未知参数 %s（算子 %s）' % (','.join(unknown), self.id),
                                {'allowed': sorted(self.params)})

    def apply(self, obj, **kw):                      # pragma: no cover - 抽象
        raise NotImplementedError

    def run(self, obj, **kw):
        self.check(obj, **kw)
        conf = dict(self.params)
        conf.update(kw)
        out = self.apply(obj, **conf)
        # 能力的增删只在这里发生：算子里不再手工维护两份列表
        caps = set(out.capabilities) | set(out.quality.capabilities)
        caps |= set(self.produces)
        caps -= set(self.revokes)
        out.capabilities = sorted(caps)
        out.quality.capabilities = list(out.capabilities)
        rev = set(self.revokes)
        if rev:
            out.quality.forbidden = [f for f in out.quality.forbidden
                                     if f.get('capability') not in rev]
        out.provenance.operator = '%s@%s' % (self.id, self.version)
        out.provenance.recipe = {'operator': self.id, 'version': self.version,
                                 'params': conf}
        return out


def derive(src, op_id, params):
    """由输入对象派生一个空壳输出对象（ID、关系、溯源、质量基线）。"""
    h = hashlib.sha256()
    h.update(src.content_sha256.encode('utf-8'))
    h.update(json.dumps({'op': op_id, 'params': params},
                        sort_keys=True, ensure_ascii=False).encode('utf-8'))
    out = DataObject(
        id='der-%s' % h.hexdigest()[:16],
        version=1,
        created_at=time.strftime('%Y-%m-%d %H:%M:%S'),
        content_sha256=h.hexdigest(),
        raw_bytes=0,
        semantic_tags=list(src.semantic_tags),
        capabilities=list(src.capabilities),
        relations=[{'type': 'derived_from', 'target': src.id}],
        schema_version=src.schema_version,
    )
    out.provenance = Provenance(
        source_paths=list(src.provenance.source_paths),
        source_sha256=dict(src.provenance.source_sha256),
        software=dict(src.provenance.software),
        importer=dict(src.provenance.importer),
        recipe={'operator': op_id, 'params': params},
        config_hashes=dict(src.provenance.config_hashes),
    )
    out.quality = Quality(
        fidelity=src.quality.fidelity,
        state=src.quality.state,
        capabilities=list(src.quality.capabilities),
        forbidden=[dict(f) for f in src.quality.forbidden],
        comparability=list(src.quality.comparability),
        missing_intervals=list(src.quality.missing_intervals),
        warnings=list(src.quality.warnings),
        sigma_origin=src.quality.sigma_origin,
    )
    out.extensions = {k: dict(v) if isinstance(v, dict) else v
                      for k, v in src.extensions.items()}
    return out


class Recipe:
    """有序算子链。身份 = 算子清单 + 版本 + 参数 + 输入哈希。"""

    def __init__(self, name, steps, version='1'):
        self.name = name
        self.version = version
        self.steps = [{'op': s[0], 'params': dict(s[1] if len(s) > 1 else {})}
                      for s in steps]

    def identity(self, obj, registry, config_hashes=None):
        payload = {
            'recipe': self.name, 'version': self.version,
            'steps': [{'op': s['op'],
                       'version': registry[s['op']].version,
                       'params': s['params']} for s in self.steps],
            'input': obj.content_sha256,
            'config': config_hashes or {},
        }
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode('utf-8')).hexdigest()

    def preflight(self, obj, registry):
        """空跑检查整条链的能力前置，不执行任何算子。

        按算子声明的 produces/revokes 推演能力流，因此\"第 2 步依赖第 1 步产物\"
        不会被误判为缺能力。批处理可先对全部输入 preflight，一次性拿到计划级报告，
        再决定跑哪些（失败前移，不留下半成品）。
        """
        caps = set(obj.capability_set())
        forbidden = obj.forbidden_map()
        report = []
        for i, step in enumerate(self.steps):
            op = registry[step['op']]
            hit = [c for c in op.forbids if c in forbidden]
            row = {'index': i, 'op': op.id, 'version': op.version,
                   'ok': True, 'code': None, 'message': ''}
            if hit:
                item = forbidden[hit[0]]
                row.update(ok=False, code='FORBIDDEN_BY_LIMITATION',
                           capability=hit[0],
                           message=u'已禁用能力 %s：%s' % (
                               hit[0], item.get('reason') or u'未说明'),
                           evidence=item.get('evidence', ''),
                           suggestion=item.get('suggestion', ''))
            else:
                missing = [c for c in op.requires if c not in caps]
                if missing:
                    row.update(ok=False, code='MISSING_CAPABILITY',
                               missing=missing,
                               message=u'缺能力 %s' % ','.join(missing))
            report.append(row)
            if not row['ok']:
                break                   # 该步不产生能力，后续推演无意义
            caps |= set(op.produces)
            caps -= set(op.revokes)
            for c in op.revokes:
                forbidden.pop(c, None)
        return report

    def run(self, obj, registry, config_hashes=None):
        plan = self.preflight(obj, registry)
        bad = next((r for r in plan if not r['ok']), None)
        if bad:
            raise OperatorError(
                bad['code'],
                u'配方 %s 第 %d 步 %s 不可执行：%s' % (
                    self.name, bad['index'] + 1, bad['op'], bad['message']),
                {'step': bad['index'], 'op': bad['op'],
                 'capability': bad.get('capability'),
                 'missing': bad.get('missing'),
                 'evidence': bad.get('evidence', ''),
                 'suggestion': bad.get('suggestion', ''),
                 'preflight': plan})
        cur = obj
        trace = []
        for step in self.steps:
            op = registry[step['op']]
            cur = op.run(cur, **step['params'])
            trace.append({'op': op.id, 'version': op.version,
                          'params': step['params']})
        cur.provenance.recipe = {
            'recipe': self.name, 'version': self.version, 'steps': trace,
            'identity': self.identity(obj, registry, config_hashes),
        }
        return cur

    def as_dict(self):
        return {'name': self.name, 'version': self.version, 'steps': self.steps}


class BatchRunner:
    """批量执行：单文件失败不中断；同一身份不重复计算（幂等）。

    能力前置在批量层先判：不满足对象记 `blocked`（数据能做什么的问题），
    算子内部异常记 `failed`（程序的问题）。两者不混为一谈。
    """

    def __init__(self, registry, config_hashes=None):
        self.registry = registry
        self.config_hashes = config_hashes or {}
        self._cache = {}

    def run(self, recipe, objects):
        out = []
        for obj in objects:
            ident = recipe.identity(obj, self.registry, self.config_hashes)
            if ident in self._cache:
                out.append({'input': obj.id, 'identity': ident,
                            'status': 'cached', 'output': self._cache[ident]})
                continue
            plan = recipe.preflight(obj, self.registry)
            bad = next((r for r in plan if not r['ok']), None)
            if bad:
                out.append({'input': obj.id, 'identity': ident,
                            'status': 'blocked', 'code': bad['code'],
                            'message': bad['message'],
                            'step': bad['index'], 'op': bad['op'],
                            'capability': bad.get('capability'),
                            'missing': bad.get('missing'),
                            'evidence': bad.get('evidence', '')})
                continue
            try:
                res = recipe.run(obj, self.registry, self.config_hashes)
            except OperatorError as e:
                out.append({'input': obj.id, 'identity': ident,
                            'status': 'failed', 'code': e.code,
                            'message': str(e), 'detail': e.detail})
                continue
            except Exception as e:                          # noqa: BLE001
                out.append({'input': obj.id, 'identity': ident,
                            'status': 'failed', 'code': 'OPERATOR_ERROR',
                            'message': repr(e), 'detail': {}})
                continue
            self._cache[ident] = res
            out.append({'input': obj.id, 'identity': ident,
                        'status': 'ok', 'output': res})
        return out
