# -*- coding: utf-8 -*-
"""伴随暗谱（dark companion）：发现、导入、装配到样品对象上。

为什么单独成模块：暗谱不是"另一个样品"，它是**同一测量的组成部分**。
当成普通文件处理会得到两份互不相干的产物；当成算子参数又写不进配方
（配方是静态 JSON，而每个文件的暗谱路径都不同）。

三条口径：

1. **发现靠命名约定，只有这一份实现。** 规则顺序固定；命中不止一条就报错，
   绝不"取第一个"——同时存在 `a.dark.csv` 与 `a_dark.csv` 时，选哪个都是猜。
2. **装配走扩展域 `extensions['dark']`，不塞进 measures。** 塞进 measures 会被
   出图、找峰、归一化一并当成数据画出来；它只是输入的一个侧面。
3. **扣不扣由配方决定。** 文件旁边躺着一份暗谱，但配方里没有
   `clean.dark_subtract`，平台不会自作主张扣掉——否则同一份数据在两种配方下
   会给出两组不同的数，且没人说得清差在哪。

命名约定（`stem` 与 `ext` 来自样品文件名，`a.csv` 为例）：

    a.dark.csv          同目录，点号式      ← 推荐
    a_dark.csv          同目录，下划线式
    a-dark.csv          同目录，连字符式
    dark/a.csv          子目录 dark/
    dark/a.dark.csv     子目录 dark/ + 点号式

额外目录（`--dark-dir`）只认两种：`<dir>/a.dark.csv` 与 `<dir>/a.csv`。
"""
import os

from .operators.contract import OperatorError

#: 命名规则（顺序即优先级；**只用于展示**，冲突时一律报错不按优先级取）
RULES = ('stem.dark.ext', 'stem_dark.ext', 'stem-dark.ext',
         'dark/stem.ext', 'dark/stem.dark.ext')


class DarkError(OperatorError):
    """暗谱发现/装配失败。

    继承 OperatorError，是为了让 process 层用同一套 code + `blocked` 口径处理：
    "这份数据缺暗谱"和"这份数据缺能力"是同一类事实（数据不支持的结论），
    不是程序错误。
    """


def _split_ext(name):
    stem, dot, ext = name.rpartition('.')
    if not dot:
        return name, ''
    return stem, '.' + ext


def candidates(path, extra_dirs=None):
    """该文件可能对应的暗谱路径，按规则顺序返回 [(规则名, 绝对路径)]。

    自身路径会被剔除：`a.dark`（无扩展名的点号结尾文件）否则会把自己当暗谱。
    """
    ap = os.path.abspath(path)
    d = os.path.dirname(ap)
    name = os.path.basename(ap)
    stem, ext = _split_ext(name)
    out = [
        ('stem.dark.ext', os.path.join(d, '%s.dark%s' % (stem, ext))),
        ('stem_dark.ext', os.path.join(d, '%s_dark%s' % (stem, ext))),
        ('stem-dark.ext', os.path.join(d, '%s-dark%s' % (stem, ext))),
        ('dark/stem.ext', os.path.join(d, 'dark', name)),
        ('dark/stem.dark.ext', os.path.join(d, 'dark', '%s.dark%s' % (stem, ext))),
    ]
    for extra in extra_dirs or []:
        ed = os.path.abspath(extra)
        if ed == d:
            continue                      # 与样品同目录，上面已经覆盖过
        out += [
            ('dark-dir:stem.dark.ext',
             os.path.join(ed, '%s.dark%s' % (stem, ext))),
            ('dark-dir:stem.ext', os.path.join(ed, name)),
        ]
    own = os.path.normcase(os.path.normpath(ap))
    seen, uniq = set(), []
    for rule, p in out:
        key = os.path.normcase(os.path.normpath(p))
        if key == own or key in seen:
            continue
        seen.add(key)
        uniq.append((rule, p))
    return uniq


def find(path, extra_dirs=None):
    """返回 (规则名, 暗谱路径) 或 None；命中多条抛 DARK_AMBIGUOUS。"""
    hits = [(rule, p) for rule, p in candidates(path, extra_dirs)
            if os.path.isfile(p)]
    if not hits:
        return None
    if len(hits) > 1:
        raise DarkError(
            'DARK_AMBIGUOUS',
            u'%s 同时命中 %d 个暗谱候选，无法判断用哪个：%s'
            % (os.path.basename(path), len(hits),
               '、'.join('%s=%s' % (r, os.path.basename(p)) for r, p in hits)),
            {'candidates': [{'rule': r, 'path': p} for r, p in hits],
             'suggestion': u'只保留一个；或用 --dark 显式指定（单文件），'
                           u'或改用 --dark-dir 统一指定目录'})
    return hits[0]


def sample_of(path):
    """按命名约定反推样品路径；不像暗谱则返回 None。

    只做字面反推，不要求文件存在——`partition` 负责存在性判定。
    """
    ap = os.path.abspath(path)
    d = os.path.dirname(ap)
    name = os.path.basename(ap)
    if os.path.basename(d).lower() == 'dark':
        parent = os.path.dirname(d)
        stem, ext = _split_ext(name)
        if stem.endswith('.dark') and len(stem) > 5:
            return os.path.join(parent, stem[:-5] + ext)
        if stem.endswith('_dark') and len(stem) > 5:
            return os.path.join(parent, stem[:-5] + ext)
        return os.path.join(parent, name)
    stem, ext = _split_ext(name)
    for sep in ('.dark', '_dark', '-dark'):
        if stem.endswith(sep) and len(stem) > len(sep):
            return os.path.join(d, stem[:-len(sep)] + ext)
    return None


def partition(paths, keep=None):
    """把输入列表拆成 (样品, 暗谱伴随件)。

    只有**样品文件确实存在**时，那个 `*_dark.*` 才算伴随件。没有对应样品的
    `x_dark.csv` 照常当样品——不按名字一刀切，否则会把正常样品静默吞掉，
    而"少处理了一个文件"在批处理报告里根本看不出来。

    keep：命令行上**显式点名**的文件，一律不当伴随件。用户写了 `run a.dark.csv`
    就是想看这个文件，悄悄跳过它比多处理一个更糟。
    """
    keep = {os.path.normcase(os.path.abspath(p)) for p in (keep or [])}
    samples, darks = [], []
    for p in paths:
        if os.path.normcase(os.path.abspath(p)) in keep:
            samples.append(p)
            continue
        s = sample_of(p)
        if s and os.path.isfile(s):
            darks.append({'path': p, 'sample': s})
        else:
            samples.append(p)
    return samples, darks


class Spec:
    """暗谱发现参数。`enabled=False` 时完全不看文件旁边的暗谱。"""

    def __init__(self, enabled=True, explicit=None, dirs=None):
        self.enabled = bool(enabled)
        self.explicit = explicit
        self.dirs = [d for d in (dirs or []) if d]

    def as_dict(self):
        return {'enabled': self.enabled, 'explicit': self.explicit,
                'dirs': list(self.dirs)}

    def __repr__(self):
        if not self.enabled:
            return 'Spec(off)'
        if self.explicit:
            return 'Spec(explicit=%s)' % os.path.basename(self.explicit)
        return 'Spec(dirs=%s)' % (self.dirs or [u'同目录'])


def _pick_axis(dark, quantity):
    """暗谱的轴：优先与样品同物理量，否则取第一根；都没有则报错。"""
    if not dark.axes:
        raise DarkError('DARK_NO_AXIS', u'暗谱 %s 没有可用的轴'
                        % os.path.basename(dark.provenance.source_paths[0]
                                           if dark.provenance.source_paths else '?'))
    same = [a for a in dark.axes if a.quantity == quantity]
    if same:
        return same[0]
    return dark.axes[0]


def _pick_measure(dark, want):
    """暗谱的强度列：优先同名，其次唯一一列，多列则拒绝（选错列会扣错数）。"""
    if not dark.measures:
        raise DarkError('DARK_NO_MEASURE', u'暗谱没有强度列，无法相减')
    if len(dark.measures) == 1:
        return dark.measures[0]
    same = [m for m in dark.measures if m.name == want]
    if len(same) == 1:
        return same[0]
    raise DarkError(
        'DARK_MEASURE_AMBIGUOUS',
        u'暗谱有 %d 条强度列（%s），且没有与样品同名的列 "%s"，无法判断扣哪一列'
        % (len(dark.measures), '、'.join(m.name for m in dark.measures), want),
        {'measures': [m.name for m in dark.measures],
         'suggestion': u'暗谱只保留一条强度列，或让它与样品列同名'})


def resolve(sample, sample_path, registry, spec=None):
    """装配暗谱到样品对象，返回 (payload, 说明) 或 (None, None)。

    加载失败、格式不可解析、列有歧义一律抛 DarkError：这些情况硬着头皮往下走
    只会得到"减了一个不相干文件"的结果，而且从产物上看不出来。
    """
    spec = spec or Spec()
    if not spec.enabled:
        return None, None

    if spec.explicit:
        if not os.path.isfile(spec.explicit):
            raise DarkError('DARK_NOT_FOUND',
                            u'指定的暗谱不存在：%s' % spec.explicit)
        rule, dark_path = 'explicit', os.path.abspath(spec.explicit)
    else:
        hit = find(sample_path, spec.dirs)
        if hit is None:
            return None, None
        rule, dark_path = hit

    if os.path.normcase(os.path.normpath(dark_path)) == \
            os.path.normcase(os.path.normpath(os.path.abspath(sample_path))):
        return None, None                # 自己当自己的暗谱：无意义，按没有处理

    from .pipeline import Pipeline
    pipeline = Pipeline(registry=registry)
    dark, _store = pipeline.import_file(dark_path)
    if dark.quality.fidelity == 'F4':
        raise DarkError(
            'DARK_UNPARSED',
            u'暗谱 %s 没有可用解析器（F4 仅存档），不能相减'
            % os.path.basename(dark_path),
            {'path': dark_path,
             'suggestion': u'补模板/适配器后重试；或确认那不是一份暗谱'})
    if not sample.axes:
        raise DarkError('DARK_NO_SAMPLE_AXIS', u'样品对象没有轴，无法与暗谱对齐')

    ax0 = sample.axes[0]
    dax = _pick_axis(dark, ax0.quantity)
    dme = _pick_measure(dark, sample.measures[0].name if sample.measures else '')
    if dax.quantity != ax0.quantity:
        raise DarkError(
            'DARK_AXIS_KIND_MISMATCH',
            u'暗谱的轴是 %s，样品是 %s，不是同一种横轴'
            % (dax.quantity, ax0.quantity),
            {'dark_axis': dax.quantity, 'sample_axis': ax0.quantity,
             'suggestion': u'确认暗谱与样品来自同一类扫描（波长对波长、'
                           u'时间对时间）'})

    acq = (dark.extensions.get('acq') or {})
    payload = {
        'schema_version': '1',
        'source_path': dark_path,
        'source_sha256': dark.content_sha256,
        'object_id': dark.id,
        'fidelity': dark.quality.fidelity,
        'rule': rule,
        'axis_name': dax.name, 'axis_quantity': dax.quantity,
        'axis_unit': dax.unit, 'axis_values': list(dax.values),
        'measure': dme.name, 'unit': dme.unit,
        'values': list(dme.values),
        'sigma': list(dme.sigma) if dme.sigma else None,
        'sigma_origin': dme.sigma_origin,
        'dwell_s': acq.get('dwell_s'),
    }
    note = u'暗谱：%s（%s，%d 点）' % (os.path.basename(dark_path), rule,
                                    len(dax.values))
    return payload, note


def survey(paths, spec=None):
    """批量预检：哪些样品找得到暗谱、哪些没有。给 `darks` 命令与批处理报告用。

    不导入、不计算——这一步只回答"有没有"，跑几千个文件也不该花几秒。
    """
    spec = spec or Spec()
    rows = []
    for p in paths:
        row = {'sample': p, 'dark': None, 'rule': None, 'status': 'missing',
               'message': ''}
        try:
            if spec.explicit:
                row.update(dark=os.path.abspath(spec.explicit), rule='explicit',
                           status='found')
            else:
                hit = find(p, spec.dirs)
                if hit:
                    row.update(dark=hit[1], rule=hit[0], status='found')
        except DarkError as e:
            row.update(status='ambiguous', message=str(e), code=e.code)
        rows.append(row)
    return rows
