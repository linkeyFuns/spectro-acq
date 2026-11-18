# -*- coding: utf-8 -*-
"""出图样式：把版面尺度从代码里挪出来，成为可替换的配置。

为什么要有这一层：同一份数据投不同期刊，要求的是不同的尺寸/分辨率/字号
（单栏 3.4 in、双栏 7 in、学位论文 A4 宽）。这些是**版式参数**，不是算法，
写死在渲染函数里就只能改代码，且改完无法追溯某张图是用什么规格出的。

设计取舍（有意为之）：
  - 只暴露"整体尺度"，不逐个暴露字号。基号 font_size 一处，注记与图例按
    固定比例派生（0.80 / 0.85）。否则一套样式要填十几个字号，调不动也对不齐。
  - 未知字段一律报错。拼错 `dpi` 为 `dip` 而静默失效，是"不报错但结果错"的
    典型形态：用户以为存了 600 dpi，实际仍是 120。
  - 样式来源必须可查。内置样式可被同名文件覆盖（期刊模板本来就要覆盖默认），
    但覆盖后 origin 会记录文件名，`styles` 子命令能看出来。
"""
import difflib
import json
import os

API_VERSION = 1

# 每个字段的含义与允许区间；越界一律拒绝，不做"自动修正"（自动修正会让人
# 以为自己填对了）。
FIELDS = {
    'figsize': (tuple, '图幅（英寸），[宽, 高]'),
    'dpi': (int, '输出分辨率'),
    'font_size': (float, '正文字号（pt），注记与图例按比例派生'),
    'font_family': (list, '字体族，按顺序回退'),
    'line_width': (float, '曲线线宽（pt）'),
    'band_alpha': (float, '±1σ 误差带透明度 0~1'),
    'ticks': (str, '刻度朝向：in / out'),
}

META = ('plot_style', 'name', 'description')
ALLOWED = set(FIELDS) | set(META)

# 派生的字号比例：只此一处，样式文件里不接受单独指定。
NOTE_RATIO = 0.80       # 图上注记（峰位、缺测标注）
LEGEND_RATIO = 0.85     # 图例

BUILTIN = [
    {
        'plot_style': 1,
        'name': 'nature_1col',
        'description': 'Nature 单栏（3.4 in 宽，300 dpi）',
        'figsize': [3.4, 2.6],
        'dpi': 300,
        'font_size': 7.0,
        'font_family': ['Arial', 'Microsoft YaHei', 'DejaVu Sans'],
        'line_width': 0.9,
        'band_alpha': 0.35,
        'ticks': 'in',
    },
    {
        'plot_style': 1,
        'name': 'nature_2col',
        'description': 'Nature 双栏（7.0 in 宽，300 dpi）',
        'figsize': [7.0, 2.6],
        'dpi': 300,
        'font_size': 7.0,
        'font_family': ['Arial', 'Microsoft YaHei', 'DejaVu Sans'],
        'line_width': 0.9,
        'band_alpha': 0.35,
        'ticks': 'in',
    },
    {
        'plot_style': 1,
        'name': 'thesis_a4',
        'description': '学位论文正文宽（6.0 in，300 dpi，9 pt）',
        'figsize': [6.0, 4.0],
        'dpi': 300,
        'font_size': 9.0,
        'font_family': ['Arial', 'Microsoft YaHei', 'DejaVu Sans'],
        'line_width': 1.0,
        'band_alpha': 0.30,
        'ticks': 'in',
    },
    {
        'plot_style': 1,
        'name': 'screen',
        'description': '屏幕浏览（6.4 in，120 dpi，10 pt）',
        'figsize': [6.4, 4.0],
        'dpi': 120,
        'font_size': 10.0,
        'font_family': ['Arial', 'Microsoft YaHei', 'DejaVu Sans'],
        'line_width': 1.2,
        'band_alpha': 0.35,
        'ticks': 'in',
    },
]

DEFAULT = 'nature_1col'


class PlotStyleError(ValueError):
    """样式不可用；消息里必须给出可用项与最近邻建议。"""

    def __init__(self, msg, code='PLOT_STYLE_INVALID'):
        ValueError.__init__(self, msg)
        self.code = code


# ---------------------------------------------------------------- 校验
def _num(v):
    """只接受真数字；bool 是 int 的子类，必须挡掉（True 当 1 是静默错）。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def check(style, origin='<inline>'):
    """返回 (问题列表, 警告列表)。问题=致命，警告=可用但不合投稿常识。"""
    bad, warn = [], []
    if not isinstance(style, dict):
        return ['%s：样式必须是对象' % origin], warn

    ver = style.get('plot_style', API_VERSION)
    if ver != API_VERSION:
        bad.append('%s：plot_style 版本 %r 不受支持（本机支持 %d）'
                   % (origin, ver, API_VERSION))

    unknown = sorted(set(style) - ALLOWED)
    if unknown:
        near = {u: (difflib.get_close_matches(u, ALLOWED, 1) or [''])[0]
                for u in unknown}
        hint = '；'.join('%s→%s' % (k, v) if v else k for k, v in near.items())
        bad.append('%s：不认识的字段 %s（拼错的字段会被忽略，所以直接拒绝；'
                   '可用字段：%s；猜测：%s）'
                   % (origin, unknown, sorted(ALLOWED), hint))

    name = style.get('name')
    if not isinstance(name, str) or not name.strip():
        bad.append('%s：缺少 name（样式的唯一标识）' % origin)

    fs = style.get('figsize')
    if not (isinstance(fs, (list, tuple)) and len(fs) == 2):
        bad.append('%s：figsize 必须是 [宽, 高] 两个数' % origin)
    else:
        w, h = _num(fs[0]), _num(fs[1])
        if w is None or h is None:
            bad.append('%s：figsize 含非数字' % origin)
        elif not (1.0 <= w <= 20.0 and 1.0 <= h <= 20.0):
            bad.append('%s：figsize 超出 1~20 英寸（%.3g×%.3g）' % (origin, w, h))

    dpi = _num(style.get('dpi'))
    if dpi is None:
        bad.append('%s：dpi 缺失或非数字' % origin)
    elif not (72 <= dpi <= 1200):
        bad.append('%s：dpi 超出 72~1200（%g）' % (origin, dpi))
    elif dpi < 300:
        warn.append('%s：dpi=%g 低于投稿常用的 300，仅供屏幕查看' % (origin, dpi))

    base = _num(style.get('font_size'))
    if base is None:
        bad.append('%s：font_size 缺失或非数字' % origin)
    elif not (4.0 <= base <= 20.0):
        bad.append('%s：font_size 超出 4~20 pt（%g）' % (origin, base))

    fam = style.get('font_family')
    if fam is None:
        bad.append('%s：font_family 缺失' % origin)
    elif not (isinstance(fam, list) and fam
              and all(isinstance(x, str) and x.strip() for x in fam)):
        bad.append('%s：font_family 必须是非空字符串数组' % origin)

    lw = _num(style.get('line_width'))
    if lw is None:
        bad.append('%s：line_width 缺失或非数字' % origin)
    elif not (0.1 <= lw <= 3.0):
        bad.append('%s：line_width 超出 0.1~3.0 pt（%g）' % (origin, lw))

    ba = _num(style.get('band_alpha'))
    if ba is None:
        bad.append('%s：band_alpha 缺失或非数字' % origin)
    elif not (0.0 <= ba <= 1.0):
        bad.append('%s：band_alpha 超出 0~1（%g）' % (origin, ba))

    tk = style.get('ticks')
    if tk not in ('in', 'out'):
        bad.append('%s：ticks 只能是 in 或 out（%r）' % (origin, tk))

    return bad, warn


# ---------------------------------------------------------------- 加载
def builtin():
    out = {}
    for s in BUILTIN:
        d = dict(s)
        d['origin'] = 'builtin'
        out[d['name']] = d
    return out


def _p(level, message, file=''):
    """问题条目：分级用字段，不用文案匹配（文案改一个字就会让判据失效）。"""
    return {'level': level, 'message': message, 'file': file}


def _read_file(path):
    """一个文件可含单个样式对象或样式数组；返回 (样式列表, 问题列表)。"""
    fn = os.path.basename(path)
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            data = json.load(f)
    except Exception as e:                                # noqa: BLE001
        return [], [_p('error', u'读取失败（%s）' % e, fn)]
    items = data if isinstance(data, list) else [data]
    return items, []


def load(dirs=None):
    """加载内置 + 指定目录下的 *.json。返回 (styles, problems)。

    problems 每项是 {'level': 'error'|'warn', 'message', 'file'}。
    致命错误与警告分开，调用方按 level 判断，不靠文案。

    样式加载失败必须可见：否则用户会拿内置默认值出图，却以为用的是自己的模板。
    """
    styles = builtin()
    problems = []
    for d in (dirs or []):
        if not os.path.isdir(d):
            problems.append(_p('error', u'样式目录不存在（已跳过）：%s' % d, d))
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.lower().endswith('.json'):
                continue
            path = os.path.join(d, fn)
            items, errs = _read_file(path)
            problems.extend(errs)
            for it in items:
                bad, warn = check(it, origin=fn)
                problems.extend(_p('error', m, fn) for m in bad)
                problems.extend(_p('warn', m, fn) for m in warn)
                if bad:
                    continue
                name = it['name']
                if name in styles:
                    problems.append(_p(
                        'warn', u'样式 %r 覆盖了 %s 中的同名样式'
                        % (name, styles[name]['origin']), fn))
                s = dict(it)
                s['origin'] = fn
                styles[name] = _normalise(s)
    return styles, problems


def _normalise(style):
    """补齐缺省、统一类型；只做类型归位，不做"猜用户意思"的修正。"""
    s = dict(style)
    s.setdefault('plot_style', API_VERSION)
    s.setdefault('description', '')
    s['figsize'] = [float(s['figsize'][0]), float(s['figsize'][1])]
    s['dpi'] = int(s['dpi'])
    s['font_size'] = float(s['font_size'])
    s['font_family'] = list(s['font_family'])
    s['line_width'] = float(s['line_width'])
    s['band_alpha'] = float(s['band_alpha'])
    s.setdefault('ticks', 'in')
    return s


def resolve(name, styles=None):
    """按名字取样式；name=None 取默认。未知名字报错并给可用项与最近邻。"""
    styles = styles or builtin()
    if name is None:
        name = DEFAULT
    if name in styles:
        return styles[name]
    cands = sorted(styles)
    near = difflib.get_close_matches(str(name), cands, 2)
    msg = '出图样式 %r 不存在。可用：%s' % (name, ', '.join(cands))
    if near:
        msg += '；是不是 %s？' % ' / '.join(near)
    raise PlotStyleError(msg, code='PLOT_STYLE_UNKNOWN')


def derived(style):
    """由基号派生出的其余字号——唯一实现，渲染函数不再自己算。"""
    base = style['font_size']
    return {
        'base': base,
        'note': round(base * NOTE_RATIO, 3),
        'legend': round(base * LEGEND_RATIO, 3),
        'tick': base,
        'label': base,
        'title': base,
    }


def rc(style):
    """样式 → matplotlib rc 字典。所有写入都显式，杜绝"继承默认值"的漂移。"""
    d = derived(style)
    return {
        'font.family': list(style['font_family']),
        'font.size': d['base'],
        'axes.titlesize': d['title'],
        'axes.labelsize': d['label'],
        'xtick.labelsize': d['tick'],
        'ytick.labelsize': d['tick'],
        'legend.fontsize': d['legend'],
        'axes.unicode_minus': False,
        'axes.linewidth': round(style['line_width'] * 0.9, 3),
        'xtick.direction': style['ticks'],
        'ytick.direction': style['ticks'],
        'xtick.top': True,
        'ytick.right': True,
        'xtick.major.width': round(style['line_width'] * 0.8, 3),
        'ytick.major.width': round(style['line_width'] * 0.8, 3),
        'legend.frameon': False,
        'figure.dpi': style['dpi'],
        'savefig.dpi': style['dpi'],
    }


def describe(style):
    """一行摘要：写进报告与日志，保证"这张图用什么规格出的"可追溯。"""
    return '%s（%g×%g in，%d dpi，%g pt，%s）' % (
        style['name'], style['figsize'][0], style['figsize'][1],
        style['dpi'], style['font_size'], style.get('origin', '?'))


def catalog(styles=None):
    """可序列化的清单，供 CLI 打印。"""
    styles = styles or builtin()
    out = []
    for name in sorted(styles):
        s = styles[name]
        d = derived(s)
        out.append({
            'name': name,
            'origin': s.get('origin', ''),
            'description': s.get('description', ''),
            'figsize': list(s['figsize']),
            'dpi': s['dpi'],
            'font_size': s['font_size'],
            'fonts': list(s['font_family']),
            'line_width': s['line_width'],
            'band_alpha': s['band_alpha'],
            'ticks': s['ticks'],
            'derived_fonts': {'note': d['note'], 'legend': d['legend']},
        })
    return out
