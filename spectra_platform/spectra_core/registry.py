# -*- coding: utf-8 -*-
"""开放注册表：探测器、解析器、列映射模板。

P0《数据导入扩展规范 v1》§2 §7 的实现。扩展方式：
  - 新增格式 = 往 adapters/ 放一个 .py（声明 PROBES / PARSERS）
            或往 templates/ 放一个 .json（列映射模板）
  - **不改 spectra_core/ 任何文件**。core_fingerprint() 用于验证这一点。

信任边界：只扫描平台自有 adapters/ 与 templates/ 目录，不扫描任意外部路径；
加载失败记诊断，不影响其他插件。
"""
import importlib.util
import json
import os
import sys

PLATFORM_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADAPTER_DIR = os.path.join(PLATFORM_DIR, 'adapters')
TEMPLATE_DIR = os.path.join(PLATFORM_DIR, 'templates')
RULE_DIR = os.path.join(PLATFORM_DIR, 'rules')
RECIPE_DIR = os.path.join(PLATFORM_DIR, 'recipes')
CORE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_rules():
    """扫描 rules/*.json：能力禁用规则（能力标注器）。

    规则是声明式的（触发条件 + 被禁能力 + 理由 + 建议），新增一条限制只需加一条
    JSON，不改核心。规则只对\"已解析出结构\"的对象生效，不参与探测与分派。
    """
    out, errors = [], []
    if not os.path.isdir(RULE_DIR):
        return out, errors
    for name in sorted(os.listdir(RULE_DIR)):
        if not name.endswith('.json'):
            continue
        path = os.path.join(RULE_DIR, name)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            errors.append('%s: %s' % (name, e))
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict) or not item.get('id'):
                errors.append('%s: 规则缺 id' % name)
                continue
            if not item.get('capability') or not item.get('match'):
                errors.append('%s: 规则 %s 缺 capability 或 match'
                              % (name, item['id']))
                continue
            item.setdefault('version', '1')
            item.setdefault('severity', 'blocking')
            item['_file'] = name
            out.append(item)
    return out, errors


def load_templates():
    """扫描 templates/*.json；文件可为单模板或模板数组。"""
    out, errors = [], []
    if not os.path.isdir(TEMPLATE_DIR):
        return out, errors
    for name in sorted(os.listdir(TEMPLATE_DIR)):
        if not name.endswith('.json'):
            continue
        path = os.path.join(TEMPLATE_DIR, name)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            items = data if isinstance(data, list) else [data]
            for item in items:
                if not isinstance(item, dict) or 'name' not in item:
                    errors.append('%s: 模板缺 name' % name)
                    continue
                item.setdefault('version', '1')
                item.setdefault('priority', 100)
                item['_file'] = name
                out.append(item)
        except (OSError, ValueError) as e:
            errors.append('%s: %s' % (name, e))
    out.sort(key=lambda t: (-int(t.get('priority', 100)), t['name']))
    return out, errors


def load_adapters():
    """扫描 adapters/*.py，读取模块级 PROBES / PARSERS 声明。"""
    probes, parsers, errors, loaded = [], [], [], []
    if not os.path.isdir(ADAPTER_DIR):
        return probes, parsers, errors, loaded
    for name in sorted(os.listdir(ADAPTER_DIR)):
        if not name.endswith('.py') or name == '__init__.py':
            continue
        path = os.path.join(ADAPTER_DIR, name)
        mod_name = '_spx_adapter_' + name[:-3]
        try:
            spec = importlib.util.spec_from_file_location(mod_name, path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
        except Exception as e:                                  # noqa: BLE001
            errors.append('%s: 加载失败 %r' % (name, e))
            continue
        loaded.append(name)
        for p in getattr(mod, 'PROBES', []) or []:
            p = dict(p)
            p.setdefault('version', '1')
            p.setdefault('priority', 100)
            p['_adapter'] = name
            probes.append(p)
        for p in getattr(mod, 'PARSERS', []) or []:
            p = dict(p)
            p.setdefault('version', '1')
            p['_adapter'] = name
            parsers.append(p)
    probes.sort(key=lambda p: -int(p.get('priority', 100)))
    return probes, parsers, errors, loaded


def core_fingerprint():
    """核心代码指纹：PoC-4 用它证明新增格式未改核心。"""
    try:
        from .model import fingerprint_dir
    except ImportError:                 # 兼容以脚本方式直接运行
        from model import fingerprint_dir
    return fingerprint_dir(CORE_DIR)


def load_recipes():
    """扫描 recipes/*.json：配方 = 有序算子 + 参数 + 版本。

    参数里的 `reference_file` / `bands_file` 是**引用**而不是副本：解析时按平台
    目录读取谱线表，配方文件里不重复录入物理数值（避免同一数据两处维护）。
    """
    from .operators.contract import Recipe       # 延迟导入，避免环
    out, errors = [], []
    if not os.path.isdir(RECIPE_DIR):
        return out, errors
    for name in sorted(os.listdir(RECIPE_DIR)):
        if not name.endswith('.json'):
            continue
        path = os.path.join(RECIPE_DIR, name)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            errors.append('%s: %s' % (name, e))
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            try:
                steps = []
                for step in item.get('steps', []):
                    params = dict(step.get('params') or {})
                    _resolve_refs(params, errors)
                    steps.append((step['op'], params))
                rec = Recipe(item['name'], steps,
                             version=str(item.get('version', '1')))
                rec.description = item.get('description', '')
                rec.source_file = name
                out.append(rec)
            except (KeyError, TypeError, OSError, ValueError) as e:
                errors.append('%s: %s' % (name, e))
    return out, errors


def _resolve_refs(params, errors):
    """把 reference_file / bands_file 就地换成实际数值列表。"""
    ref = params.pop('reference_file', None)
    if ref:
        data = _read_json_rel(ref, errors)
        if data is not None:
            params['reference'] = [{'wavelength_nm': r['wavelength_nm'],
                                    'species': r.get('species', '')}
                                   for r in data.get('lines', [])]
    bands = params.pop('bands_file', None)
    if bands:
        data = _read_json_rel(bands, errors)
        if data is not None:
            params['bands'] = [{'head_nm': b['head_nm'],
                                'transition': b.get('transition', ''),
                                'family': b.get('family', '')}
                               for b in data.get('bands', [])]


def _read_json_rel(rel, errors):
    path = os.path.join(PLATFORM_DIR, rel)
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        errors.append('%s: %s' % (rel, e))
        return None


class Registry:
    def __init__(self):
        self.templates, self.template_errors = load_templates()
        self.probes, self.parsers, self.adapter_errors, self.adapters = load_adapters()
        self.rules, self.rule_errors = load_rules()
        self.recipes, self.recipe_errors = load_recipes()
        self._operators = None
        self._parsers_by_probe = {}
        for p in self.parsers:
            self._parsers_by_probe.setdefault(p.get('probe_id'), []).append(p)

    def reload(self):
        self.__init__()

    @property
    def operators(self):
        """算子表（惰性构建，避免 registry ↔ operators 的导入环）。"""
        if self._operators is None:
            from .operators import builtin_operators
            self._operators = builtin_operators()
        return self._operators

    # 配方与批处理只认 `registry[op_id]`，这里让 Registry 直接可下标
    def __getitem__(self, op_id):
        return self.operators[op_id]

    def __contains__(self, op_id):
        return op_id in self.operators

    def parser_for(self, probe_id):
        return self._parsers_by_probe.get(probe_id, [])

    def recipe(self, name):
        for r in self.recipes:
            if r.name == name:
                return r
        raise KeyError(u'没有配方 %s（现有：%s）'
                       % (name, ', '.join(r.name for r in self.recipes) or u'无'))

    def parser_signature(self):
        """解析侧指纹 = 探测器 / 解析器 / 模板 / 规则 的 id+version。

        用途：批处理判断\"解析能力有没有变\"。补一个模板或升级一个解析器之后，
        之前 `unsupported` 的文件应当自动重试，而不必让人手动 `--no-resume`；
        反过来，什么都没变时不该白白重算一遍。
        """
        import hashlib
        payload = {
            'probes': [[p.get('id'), p.get('version')] for p in self.probes],
            'parsers': [[p.get('id'), p.get('version')] for p in self.parsers],
            'templates': [[t.get('name'), t.get('version')]
                          for t in self.templates],
            'rules': [[r.get('id'), r.get('version')] for r in self.rules],
        }
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode('utf-8')).hexdigest()

    def summary(self):
        return {
            'templates': [t['name'] for t in self.templates],
            'probes': [p['id'] for p in self.probes],
            'parsers': [p['id'] for p in self.parsers],
            'rules': [r['id'] for r in self.rules],
            'recipes': [r.name for r in self.recipes],
            'adapters': self.adapters,
            'errors': (self.template_errors + self.adapter_errors +
                       self.rule_errors + self.recipe_errors),
        }
