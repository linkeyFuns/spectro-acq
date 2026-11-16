# -*- coding: utf-8 -*-
"""算子插件：往 plugins/operators/ 放一个 .py 就能加算子，不改核心。

为什么单独成模块：适配器（adapters/）与模板（templates/）早就可插拔，算子却一直
写死在 spectra_core/operators/__init__.py 的 BUILTIN 里。结果"加一个算子"必然
改核心文件，core_fingerprint 也就无法证明扩展未污染核心。

插件契约（v1，见 docs/contract/插件接口_v1.md）：

    PLUGIN_API = 1                 # 可选；缺省按 1 处理
    OPERATORS = [MyOp()]           # 必须是 Operator 实例的列表，不要传类

三件事不允许静默：
  - 文件加载异常 → 记 errors，跳过该文件，其余算子照常可用；
  - 缺少 OPERATORS / 类型不对 / id 非法 → 记 errors，跳过该算子；
  - id 与已加载实现重复 → 记 errors，**先加载者胜**（内置永远最先），绝不覆盖。

版本策略：PLUGIN_API 是整数而不是 semver。插件写 1，平台只认 SUPPORTED_API
里的值；平台未来若做破坏性改动，就把 1 换成 2，并明确拒绝 1 —— 让老插件
"加载不上并说明原因"，好过"能加载但行为变了"。
"""
import importlib.util
import os
import re
import sys

PLATFORM_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_DIR = os.path.join(PLATFORM_DIR, 'plugins', 'operators')

PLUGIN_API = 1
SUPPORTED_API = (1,)

# 命名空间式 id：至少两段，小写，点分。单个单词的 id 留给未来核心保留。
_ID_RE = re.compile(r'^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$')
_SKIP = {'__init__.py'}


def _ensure_path():
    """插件里 `import spectra_core` 必须可用：不依赖调用者的 cwd。"""
    if PLATFORM_DIR not in sys.path:
        sys.path.insert(0, PLATFORM_DIR)


def default_dirs():
    return [PLUGIN_DIR]


def load_operators(dirs=None):
    """扫描目录，返回 (ops, errors, files)。

    ops     [(Operator 实例, 来源文件名)] —— 顺序稳定（文件名排序 + 文件内顺序）
    errors  [{'file': 文件名, 'error': 一句话原因}]
    files   实际加载成功的文件名
    """
    from .operators.contract import Operator      # 延迟导入，避免 registry 环

    targets = default_dirs() if dirs is None else [os.path.abspath(d) for d in dirs]
    _ensure_path()

    ops, errors, loaded = [], [], []
    seen = {}                                     # id -> 来源，用于查重

    for root in targets:
        if not os.path.isdir(root):
            # 没有插件目录是正常状态，不是错误：干净安装就该能跑。
            continue
        for name in sorted(os.listdir(root)):
            if not name.endswith('.py') or name in _SKIP or name.startswith('_'):
                continue
            path = os.path.join(root, name)
            mod_name = '_spx_plugin_%s_%s' % (
                re.sub(r'\W', '_', os.path.basename(root)), name[:-3])
            try:
                spec = importlib.util.spec_from_file_location(mod_name, path)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)
            except Exception as e:                            # noqa: BLE001
                errors.append({'file': name,
                               'error': u'加载失败：%s: %s' % (type(e).__name__, e)})
                continue

            api = getattr(mod, 'PLUGIN_API', PLUGIN_API)
            if api not in SUPPORTED_API:
                errors.append({
                    'file': name,
                    'error': u'插件接口版本 %r 不受支持（本平台支持 %s）；'
                             u'该文件未加载' % (api, list(SUPPORTED_API)),
                })
                continue

            declared = getattr(mod, 'OPERATORS', None)
            if declared is None:
                errors.append({'file': name,
                               'error': u'未声明 OPERATORS（应为 Operator 实例列表）'})
                continue
            if not isinstance(declared, (list, tuple)):
                errors.append({'file': name, 'error': u'OPERATORS 必须是列表'})
                continue

            file_ok = 0
            for i, op in enumerate(declared):
                if not isinstance(op, Operator):
                    errors.append({'file': name,
                                   'error': u'OPERATORS[%d] 不是 Operator 实例（%s）'
                                            % (i, type(op).__name__)})
                    continue
                op_id = str(getattr(op, 'id', '') or '')
                if not _ID_RE.match(op_id):
                    errors.append({
                        'file': name,
                        'error': u'OPERATORS[%d] 的 id 不合法：%r（要求两段以上小写点分，'
                                 u'如 custom.integrate）' % (i, op_id)})
                    continue
                if op_id in seen:
                    # 先加载者胜。内置最先加载，所以"插件想替换内置算子"永远失败，
                    # 且失败是可见的——这比悄悄覆盖好，也比让两套实现并存好。
                    errors.append({
                        'file': name,
                        'error': u'算子 id 重复：%s（已被 %s 占用，本文件该算子未加载）'
                                 % (op_id, seen[op_id])})
                    continue
                if not str(getattr(op, 'version', '') or ''):
                    op.version = '1'
                seen[op_id] = name
                ops.append((op, name))
                file_ok += 1
            if file_ok:
                loaded.append(name)
    return ops, errors, loaded
