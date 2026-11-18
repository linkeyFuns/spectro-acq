# -*- coding: utf-8 -*-
"""P7 验收：出图样式外置后，规格必须"真生效"，且只动图不动数。

判据分三组：

**A 样式真的落到像素上**
  不看"配置项有没有读到"，而是量 PNG 的实际像素数，与 figsize×dpi 逐位比对。
  配置读到了但没传进 matplotlib，是所有"看起来配好了"里最常见的一种。

**B 错配置必须拦住**
  拼错字段、写错版本、越界、未知名字、目录不存在——五种都必须报错且给可用项。
  静默退回默认值的后果是：用户以为出了 600 dpi 的图，实际是 120 dpi。

**C 换样式不改数**
  同一份数据用两种样式各跑一遍，curves.csv 必须逐字节一致，只有图片变。
  样式属于版式，不属于算法；这一条防止"顺手把处理参数也塞进样式"。

没有任何期望值是从代码里抄来的：像素用 figsize×dpi 现算，字号用 base×比例现算，
字节比对用 hashlib。
"""
import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)

from spectra_core import plot_styles as PS                            # noqa: E402
from spectra_core import plotting                                     # noqa: E402
from spectra_core.model import Axis, DataObject, Measure              # noqa: E402
from spectra_core.operators import builtin_operators                  # noqa: E402
from spectra_core.registry import Registry                            # noqa: E402
from spectra_core import process as process_mod                       # noqa: E402

CHECKS = []
TMP = tempfile.mkdtemp(prefix='p7_plot_style_')


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('[%s] %-50s %s' % ('PASS' if ok else 'FAIL', name, detail))


def png_size(path):
    """读 PNG 的 IHDR，返回 (宽, 高)。不依赖 Pillow。"""
    with open(path, 'rb') as f:
        b = f.read(33)
    if b[:8] != b'\x89PNG\r\n\x1a\n':
        return None
    return struct.unpack('>II', b[16:24])


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        h.update(f.read())
    return h.hexdigest()


def make_obj(n=201):
    wl = [400.0 + 0.1 * i for i in range(n)]
    vals, sig = [], []
    for x in wl:
        y = 100.0 + 400.0 * (abs(x - 405.0) < 0.6)
        vals.append(y)
        sig.append(10.0)
    obj = DataObject(id='p7', version=1, created_at='2026-11-18T00:00:00',
                     content_sha256='0' * 64, raw_bytes=0)
    obj.axes = [Axis(name='wavelength_nm', quantity='wavelength', unit='nm',
                     values=wl)]
    obj.measures = [Measure(name='m', quantity='intensity', unit='cps',
                            values=vals, sigma=sig, sigma_origin='native')]
    obj.capabilities = ['wavelength_axis', 'native_sigma']
    obj.quality.capabilities = list(obj.capabilities)
    return obj


def write_style(name, **kw):
    """写一个样式文件到 TMP；kw 覆盖默认字段，便于构造坏样例。"""
    d = {'plot_style': 1, 'name': name, 'figsize': [3.0, 2.0], 'dpi': 300,
         'font_size': 8.0, 'font_family': ['Arial'],
         'line_width': 0.9, 'band_alpha': 0.3, 'ticks': 'in'}
    d.update(kw)
    d = {k: v for k, v in d.items() if v is not ...}
    path = os.path.join(TMP, 'sty_' + name + '.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False)
    return path


# ---------------------------------------------------------------- A 真的生效
def part_a(obj):
    styles = PS.builtin()
    add('A1 内置样式与默认值齐备',
        set(styles) >= {'nature_1col', 'nature_2col', 'thesis_a4', 'screen'}
        and PS.DEFAULT in styles,
        'n=%d default=%s' % (len(styles), PS.DEFAULT))

    # 逐个样式核对像素：figsize×dpi 现算，不抄代码
    bad = []
    for name in sorted(styles):
        st = styles[name]
        png, _pdf = plotting.render(obj, os.path.join(TMP, 'a_%s' % name),
                                    style=name)
        got = png_size(png)
        want = (int(round(st['figsize'][0] * st['dpi'])),
                int(round(st['figsize'][1] * st['dpi'])))
        if got != want:
            bad.append('%s: %r≠%r' % (name, got, want))
    add('A2 每个样式产出的 PNG 像素 = figsize×dpi', not bad,
        '; '.join(bad) or '全部 %d 个样式吻合' % len(styles))

    # 默认样式：不显式指定时，用的是 DEFAULT 而不是"某个凑巧的默认"
    st = PS.builtin()[PS.DEFAULT]
    png, _ = plotting.render(obj, os.path.join(TMP, 'a_default'))
    add('A3 不指定样式时用 DEFAULT',
        png_size(png) == (int(round(st['figsize'][0] * st['dpi'])),
                          int(round(st['figsize'][1] * st['dpi']))),
        '%s → %r' % (PS.DEFAULT, png_size(png)))

    # 派生字号：闭式解
    st = PS.builtin()['thesis_a4']
    d = PS.derived(st)
    add('A4 派生字号 = 基号×固定比例',
        abs(d['note'] - st['font_size'] * PS.NOTE_RATIO) < 1e-9
        and abs(d['legend'] - st['font_size'] * PS.LEGEND_RATIO) < 1e-9,
        'base=%g note=%g legend=%g' % (st['font_size'], d['note'], d['legend']))

    # rc 必须显式写死每个字号，不能靠 matplotlib 默认（否则改样式只改一半）
    rc = PS.rc(st)
    keys = ['font.size', 'axes.titlesize', 'axes.labelsize', 'xtick.labelsize',
            'ytick.labelsize', 'legend.fontsize', 'figure.dpi', 'savefig.dpi']
    miss = [k for k in keys if k not in rc]
    add('A5 rc 显式给出全部字号与 dpi（不继承默认）', not miss,
        'missing=%s' % miss if miss else 'keys=%d' % len(rc))

    # 散点：rc 里的 dpi 与实际保存一致（savefig 默认 dpi='figure'，怕被改）
    add('A6 rc 的 savefig.dpi 与 figure.dpi 同值（防保存悄悄降分辨率）',
        rc['savefig.dpi'] == rc['figure.dpi'] == st['dpi'],
        '%r / %r' % (rc['savefig.dpi'], rc['figure.dpi']))

    # 自定义目录：真读进来且 origin 可追溯
    write_style('p7_custom', figsize=[2.0, 1.5], dpi=600)
    loaded, problems = PS.load([TMP])
    ok = 'p7_custom' in loaded and loaded['p7_custom']['origin'].startswith('sty_')
    png, _ = plotting.render(obj, os.path.join(TMP, 'a_custom'),
                            style=loaded['p7_custom'])
    add('A7 自定义样式被加载且 origin 指向文件名',
        ok and png_size(png) == (1200, 900),
        'origin=%s png=%r' % (loaded.get('p7_custom', {}).get('origin'),
                              png_size(png)))

    # 一个文件含多个样式（样式包）
    path = os.path.join(TMP, 'pack.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump([{'plot_style': 1, 'name': 'p7_p1', 'figsize': [2, 2],
                    'dpi': 300, 'font_size': 7, 'font_family': ['Arial'],
                    'line_width': 1.0, 'band_alpha': 0.3, 'ticks': 'in'},
                   {'plot_style': 1, 'name': 'p7_p2', 'figsize': [4, 2],
                    'dpi': 300, 'font_size': 7, 'font_family': ['Arial'],
                    'line_width': 1.0, 'band_alpha': 0.3, 'ticks': 'in'}], f)
    loaded, _ = PS.load([TMP])
    add('A8 单个 JSON 可含多个样式', {'p7_p1', 'p7_p2'} <= set(loaded),
        ','.join(sorted(set(loaded) & {'p7_p1', 'p7_p2'})))


# ---------------------------------------------------------------- B 错就拦住
def part_b():
    cases = []

    # 拼错字段：必须报错，且给出猜测
    write_style('p7_typo', dip=600, dpi=...)
    _s, probs = PS.load([TMP])
    msg = ' '.join(p['message'] for p in probs if 'p7_typo' in p['file']
                   or 'dip' in p['message'])
    cases.append(('B1 拼错字段被拒', any(p['level'] == 'error' and 'dip' in p['message']
                                    for p in probs) and 'dpi' in msg))
    cases.append(('B2 报错里给出最近邻建议（dip→dpi）', 'dip→dpi' in msg))

    # 版本不识别
    write_style('p7_v9', plot_style=9)
    _s, probs = PS.load([TMP])
    cases.append(('B3 未知 plot_style 版本被拒',
                  any(p['level'] == 'error' and '版本' in p['message']
                      and 'p7_v9' in p['file'] for p in probs)))

    # 越界与类型
    write_style('p7_big', figsize=[40, 2])
    _s, probs = PS.load([TMP])
    cases.append(('B4 figsize 越界被拒',
                  any(p['level'] == 'error' and '1~20' in p['message']
                      for p in probs)))

    write_style('p7_bool', dpi=True)
    _s, probs = PS.load([TMP])
    cases.append(('B5 bool 冒充数字被拒（True 不等于 1）',
                  any(p['level'] == 'error' and 'dpi' in p['message']
                      and 'p7_bool' in p['file'] for p in probs)))

    write_style('p7_tick', ticks='up')
    _s, probs = PS.load([TMP])
    cases.append(('B6 ticks 非法值被拒',
                  any(p['level'] == 'error' and 'ticks' in p['message']
                      for p in probs)))

    # 低 dpi 只是警告，仍可用
    write_style('p7_low', dpi=96)
    loaded, probs = PS.load([TMP])
    cases.append(('B7 dpi<300 给警告但不拒用',
                  'p7_low' in loaded
                  and any(p['level'] == 'warn' and '300' in p['message']
                          for p in probs)))

    # 同名覆盖：允许，但必须警告并记录来源
    write_style('nature_1col', dpi=600)
    loaded, probs = PS.load([TMP])
    cases.append(('B8 同名覆盖内置样式：警告且 origin 为文件名',
                  loaded['nature_1col']['origin'].startswith('sty_')
                  and any(p['level'] == 'warn' and '覆盖' in p['message']
                          for p in probs)))

    # 未知名字：报错 + 可用项 + 最近邻
    try:
        PS.resolve('natrue_1col')
        unknown_ok = False
    except PS.PlotStyleError as e:
        unknown_ok = ('nature_1col' in str(e)) and ('是不是' in str(e))
    cases.append(('B9 未知样式名报错并给最近邻', unknown_ok))

    # 目录不存在：error 而不是静默跳过
    _s, probs = PS.load([os.path.join(TMP, 'no_such_dir')])
    cases.append(('B10 样式目录不存在报错（不静默）',
                  any(p['level'] == 'error' for p in probs)))

    # 非法样式不许静默退回默认
    bad = {'plot_style': 1, 'name': 'x', 'figsize': [3, 2], 'dpi': 0,
           'font_size': 7, 'font_family': ['Arial'], 'line_width': 1,
           'band_alpha': 0.3, 'ticks': 'in'}
    badmsg, _ = PS.check(bad)
    cases.append(('B11 非法样式在 check() 阶段就被拒（不等到渲染）',
                  bool(badmsg) and any('dpi' in m for m in badmsg)))

    for name, ok in cases:
        add(name, ok)


# ---------------------------------------------------------------- C 只动图不动数
def part_c(obj):
    src = os.path.join(PLATFORM, 'poc', '_p2', 'in', 'ext_two_col.csv')
    if not os.path.isfile(src):
        add('C1 样本缺失，无法比对（跳过并说明）', True, '缺 %s' % src)
        return
    reg = Registry()
    recipe = reg.recipe('standard_single')
    out1 = os.path.join(TMP, 'c_1')
    out2 = os.path.join(TMP, 'c_2')
    out3 = os.path.join(TMP, 'c_3')
    style_a = PS.resolve('nature_1col')
    style_b = PS.load([os.path.join(PLATFORM, 'plot_styles')])[0]['a4_half']

    r1 = process_mod.process_one(src, recipe, reg, out1, stem=os.path.join(out1, 'f'),
                                 plot_style=style_a)
    r2 = process_mod.process_one(src, recipe, reg, out2, stem=os.path.join(out2, 'f'),
                                 plot_style=style_b)
    add('C1 两种样式都能跑通', r1['status'] == 'ok' and r2['status'] == 'ok',
        '%s / %s' % (r1['status'], r2['status']))

    c1 = sha(os.path.join(out1, 'f.curves.csv'))
    c2 = sha(os.path.join(out2, 'f.curves.csv'))
    add('C2 换样式后数据表逐字节一致（样式不碰数）', c1 == c2,
        '%s vs %s' % (c1[:12], c2[:12]))

    p1 = png_size(os.path.join(out1, 'f.png'))
    p2 = png_size(os.path.join(out2, 'f.png'))
    add('C3 换样式后图片确实不同（不是没生效）',
        p1 != p2 and p1 and p2, '%r vs %r' % (p1, p2))

    # 报告里必须写清用的哪个样式：否则"这张图什么规格"无从追溯
    rep = open(os.path.join(out2, 'f.report.md'), encoding='utf-8').read()
    add('C4 报告记录出图样式（含尺寸/dpi/来源）',
        'a4_half' in rep and '600 dpi' in rep and 'a4_half.json' in rep,
        [ln for ln in rep.splitlines() if '出图样式' in ln][:1])

    # --no-plot 与"换了样式"的数据表也必须一致（出图不得影响处理）
    r3 = process_mod.process_one(src, recipe, reg, out3, stem=os.path.join(out3, 'f'),
                                 plot=False)
    c3 = sha(os.path.join(out3, 'f.curves.csv'))
    add('C5 不出图与出图的数据表一致', c3 == c1, '%s vs %s' % (c3[:12], c1[:12]))
    add('C6 不出图时不产生 png', not os.path.isfile(os.path.join(out3, 'f.png')),
        str(os.listdir(out3)))


def main():
    obj = make_obj()
    part_a(obj)
    part_b()
    part_c(obj)

    passed = sum(1 for c in CHECKS if c['ok'])
    print('-' * 62)
    out = {
        'phase': 'P7 出图样式外置',
        'passed': passed,
        'total': len(CHECKS),
        'all_passed': passed == len(CHECKS),
        'failed': [c['name'] for c in CHECKS if not c['ok']],
        'checks': CHECKS,
        'builtin_styles': sorted(PS.builtin()),
        'default': PS.DEFAULT,
        'boundaries': [
            u'样式只暴露整体尺度（figsize/dpi/基号/字体/线宽/透明度/刻度朝向），'
            u'字号由基号派生，不接受逐个指定',
            u'未知字段直接拒绝：拼错的字段被忽略会导致"以为配了 600 dpi"',
            u'样式属于版式不属于算法：换样式不得改变任何数据表（C2/C5 固定此判据）',
            u'界面交互与"拖入→出结论"步骤数实测仍随界面阶段',
        ],
    }
    path = os.path.join(HERE, 'p7_result.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('all_passed = %s  (%d/%d 项)' % (out['all_passed'], passed, len(CHECKS)))
    print(u'结果：%s' % path)
    return 0 if out['all_passed'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
