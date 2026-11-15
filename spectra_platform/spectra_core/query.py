# -*- coding: utf-8 -*-
"""检索条件 → SQL。**唯一实现**：CLI、批处理、以后的界面都走这里。

设计口径
--------
- 条件全部是"数据自述的属性"，不是仪器概念：轴量/单位/区间/步长/点数、
  度量与 σ 语义、能力与诊断、条件 KV、峰位、大小与路径。
- 缺省只看主数据（排除派生物与 F4 存档）——这是日常检索的期望；
  要看全量加 `--all`。**F4 默认包含**：先存后解的对象必须找得到。
- 不支持裸 SQL。条件由结构化字段拼装，参数化传值。
"""
from dataclasses import dataclass, field

_ROLE_FILTER = {
    # 日常默认只看"数据"：派生物与未解析文件不该排在结果前面
    'default': ("f.role IN ('primary','duplicate')",),
    'all': ("f.role IN ('primary','duplicate','unparsed','derived')",),
    'primary': ("f.role='primary'",),
    'unparsed': ("f.role='unparsed'",),
    'derived': ("f.role='derived'",),
}


@dataclass
class Criteria:
    """检索条件。None / 空列表 = 不限。"""

    fidelity: list = field(default_factory=list)
    state: list = field(default_factory=list)
    axis_quantity: str = None
    axis_unit: str = None
    axis_min: float = None          # 与对象轴区间**重叠**即命中
    axis_max: float = None
    step_max: float = None
    step_min: float = None
    n_min: int = None
    n_max: int = None
    sigma: list = field(default_factory=list)
    capability: list = field(default_factory=list)
    forbid: str = None              # 该能力被禁用（找"因为能力限制不能用"的数据）
    diagnostic: str = None
    conditions: list = field(default_factory=list)   # [(key, op, value)]
    cond_sources: list = field(default_factory=list)  # 限定条件来源：header/meta/manual
    anno: list = field(default_factory=list)          # 人工补录条件 [(key, op, value)]
    anno_missing: str = None        # 缺这个补录字段（找"还没登记"的数据）
    peak: float = None              # 峰位（nm/任意轴单位，开放）
    peak_tol: float = 0.3
    text: str = None
    path_prefix: str = None
    size_min: int = None
    size_max: int = None
    scope: str = 'default'          # default / all / primary / derived
    order: str = 'path'
    limit: int = None


def _cond_clause(key, op, value, sources=None):
    """条件 KV 子句。op: '=' 等值 / '~' 包含 / '!' 不等 / '?' 存在该键。

    `sources` 限定来源（header / meta / manual）。不传就是全都要——
    日常检索不该强迫用户先想"这个字段是仪器报的还是我填的"。
    """
    src = ''
    extra = []
    if sources:
        src = ' AND c.source IN (%s)' % ','.join('?' * len(sources))
        extra = list(sources)
    if op == '?':
        return ('EXISTS (SELECT 1 FROM conditions c WHERE c.object_id=o.id '
                'AND c.key=?%s)' % src, [key] + extra)
    if op == '!':
        return ('NOT EXISTS (SELECT 1 FROM conditions c WHERE c.object_id=o.id '
                'AND c.key=? AND c.value=?%s)' % src, [key, value] + extra)
    if op == '~':
        return ('EXISTS (SELECT 1 FROM conditions c WHERE c.object_id=o.id '
                'AND c.key=? AND c.value LIKE ?%s)' % src,
                [key, '%' + value + '%'] + extra)
    return ('EXISTS (SELECT 1 FROM conditions c WHERE c.object_id=o.id '
            'AND c.key=? AND c.value=?%s)' % src, [key, value] + extra)


def _anno_clause(key, op, value):
    """人工补录子句。查的是 annotations 表（事实源投影），不是 conditions。

    与条件检索分开是有意的：`--cond` 问"数据记录的属性"，
    `--anno` 问"人登记过的属性"。合并成一个通道后，同一个键上
    "仪器报 A、人填 B" 就再也分不出来了。
    """
    if op == '?':
        return ('EXISTS (SELECT 1 FROM annotations a WHERE a.sha256=o.sha256 '
                'AND a.key=?)', [key])
    if op == '!':
        return ('NOT EXISTS (SELECT 1 FROM annotations a WHERE a.sha256=o.sha256 '
                'AND a.key=? AND a.value=?)', [key, value])
    if op == '~':
        return ('EXISTS (SELECT 1 FROM annotations a WHERE a.sha256=o.sha256 '
                'AND a.key=? AND a.value LIKE ?)', [key, '%' + value + '%'])
    return ('EXISTS (SELECT 1 FROM annotations a WHERE a.sha256=o.sha256 '
            'AND a.key=? AND a.value=?)', [key, value])


def build_sql(c):
    """返回 (sql, params)。调用方只执行，不再拼条件。"""
    where, params = [], []

    role_sql = _ROLE_FILTER.get(c.scope, _ROLE_FILTER['default'])[0]
    where.append('EXISTS (SELECT 1 FROM files f WHERE f.object_id=o.id AND %s)'
                 % role_sql)

    if c.fidelity:
        where.append('o.fidelity IN (%s)' % ','.join('?' * len(c.fidelity)))
        params += list(c.fidelity)
    if c.state:
        where.append('o.state IN (%s)' % ','.join('?' * len(c.state)))
        params += list(c.state)
    if c.sigma:
        where.append('o.sigma_origin IN (%s)' % ','.join('?' * len(c.sigma)))
        params += list(c.sigma)
    for k in ('n_min', 'n_max'):
        v = getattr(c, k)
        if v is not None:
            where.append('o.axis_n %s ?' % ('>=' if k == 'n_min' else '<='))
            params.append(v)
    if c.size_min is not None:
        where.append('o.size_bytes >= ?')
        params.append(c.size_min)
    if c.size_max is not None:
        where.append('o.size_bytes <= ?')
        params.append(c.size_max)
    if c.text:
        where.append('o.text LIKE ?')
        params.append('%' + c.text + '%')
    if c.path_prefix:
        where.append('EXISTS (SELECT 1 FROM files f2 WHERE f2.object_id=o.id '
                     'AND f2.abs_path LIKE ?)')
        params.append(c.path_prefix + '%')

    # 轴条件统一走 axes 表：一个对象可能有多个轴，按主轴冗余列查会漏
    ax = []
    if c.axis_quantity:
        ax.append('a.quantity = ?')
        params.append(c.axis_quantity)
    if c.axis_unit:
        ax.append('a.unit = ?')
        params.append(c.axis_unit)
    if c.axis_min is not None:
        ax.append('a.vmax >= ?')
        params.append(c.axis_min)
    if c.axis_max is not None:
        ax.append('a.vmin <= ?')
        params.append(c.axis_max)
    if c.step_max is not None:
        ax.append('a.step > 0 AND a.step <= ?')
        params.append(c.step_max)
    if c.step_min is not None:
        ax.append('a.step >= ?')
        params.append(c.step_min)
    if ax:
        where.append('EXISTS (SELECT 1 FROM axes a WHERE a.object_id=o.id AND %s)'
                     % ' AND '.join(ax))

    for cap in c.capability or []:
        where.append('EXISTS (SELECT 1 FROM capabilities cp WHERE cp.object_id=o.id '
                     'AND cp.capability=? AND cp.forbidden=0)')
        params.append(cap)
    if c.forbid:
        where.append('EXISTS (SELECT 1 FROM capabilities cp WHERE cp.object_id=o.id '
                     'AND cp.capability=? AND cp.forbidden=1)')
        params.append(c.forbid)
    if c.diagnostic:
        where.append('EXISTS (SELECT 1 FROM diagnostics d WHERE d.object_id=o.id '
                     'AND d.code=?)')
        params.append(c.diagnostic)
    for key, op, value in c.conditions or []:
        sql, ps = _cond_clause(key, op, value, c.cond_sources)
        where.append(sql)
        params += ps
    for key, op, value in c.anno or []:
        sql, ps = _anno_clause(key, op, value)
        where.append(sql)
        params += ps
    if c.anno_missing:
        where.append('NOT EXISTS (SELECT 1 FROM annotations a '
                     'WHERE a.sha256=o.sha256 AND a.key=?)')
        params.append(c.anno_missing)
    if c.peak is not None:
        where.append('EXISTS (SELECT 1 FROM peaks p WHERE p.object_id=o.id '
                     'AND p.position BETWEEN ? AND ?)')
        params += [c.peak - float(c.peak_tol), c.peak + float(c.peak_tol)]

    order = {'axis_min': 'o.axis_min', 'axis_max': 'o.axis_max',
             'n': 'o.axis_n', 'size': 'o.size_bytes',
             'time': 'o.indexed_at', 'path': 'o.path'}.get(c.order, 'o.path')
    sql = ('SELECT o.* FROM objects o WHERE %s ORDER BY %s, o.id'
           % (' AND '.join(where), order))
    if c.limit:
        sql += ' LIMIT %d' % int(c.limit)
    return sql, params


def parse_condition(spec):
    """把命令行 `key=value` / `key~value` / `key!=value` / `key?` 解析成三元组。"""
    for op, token in (('!=', '!'), ('~', '~'), ('=', '=')):
        if token in spec:
            key, _, value = spec.partition(token)
            return key.strip(), op, value.strip()
    if spec.endswith('?'):
        return spec[:-1].strip(), '?', ''
    raise ValueError(u'条件写法：key=value / key~value / key!=value / key?')
