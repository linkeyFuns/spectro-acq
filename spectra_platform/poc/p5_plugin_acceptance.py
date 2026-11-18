# -*- coding: utf-8 -*-
"""P5 验收：插件开放性与二次开发可用性。

这一阶段的风险不是"功能少"，而是**开放是假的**：
  - 加一个算子仍然要改 spectra_core/（那就不叫插件）；
  - 插件加载失败是静默的（算子表少一个，跑到配方第 3 步才报"没有算子"）；
  - 插件能覆盖内置实现（同一口径两套实现，谁生效看不出来）；
  - 示例算子算得不对，却被人当模板抄走。

所以判据全部围绕"可证伪"：
  - 核心指纹在加载插件前后必须不变；
  - 插件放在临时目录（--plugin-dir）也能生效，证明"放文件即可"；
  - 坏插件、错版本、重复 id 必须"加载不上且说得出原因"，而不是静默跳过；
  - 积分结果与独立实现的梯形积分逐值比对（不复用被测代码的系数法）。

覆盖
----
  A 加载语义：自带插件、空目录、坏文件、接口版本、id 冲突、非法声明
  B 算子行为：数值正确、参数校验、越界截断、无 σ 不编造、能力与出口
  C 核心不被污染：指纹不变、临时目录可加载、插件缺席时报错可行动
  D 适配器：小数逗号能读对、点小数文件不被误判、原始数据零改动
"""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)
sys.path.insert(0, HERE)

from spectra_core import cli, plugins                                # noqa: E402
from spectra_core.model import Axis, DataObject, Measure            # noqa: E402
from spectra_core.operators import builtin_operators                # noqa: E402
from spectra_core.operators.contract import OperatorError            # noqa: E402
from spectra_core.pipeline import Pipeline                           # noqa: E402
from spectra_core.registry import Registry, core_fingerprint         # noqa: E402

CHECKS = []
TMP = tempfile.mkdtemp(prefix='p5_plugin_')


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': detail})
    print('[%s] %-46s %s' % ('PASS' if ok else 'FAIL', name, detail))


def digest_dir(root):
    """目录指纹：路径 + 内容。用来断言"只读输入"。"""
    h = hashlib.sha256()
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for n in sorted(files):
            p = os.path.join(base, n)
            h.update(os.path.relpath(p, root).encode('utf-8'))
            with open(p, 'rb') as f:
                h.update(hashlib.sha256(f.read()).digest())
    return h.hexdigest()


def make_obj(xs, ys, sig=None, name='y'):
    o = DataObject(id='t-' + name, version=1, created_at='2026-01-01 00:00:00',
                   content_sha256='0' * 64, raw_bytes=0)
    o.axes = [Axis(name='wavelength_nm', quantity='wavelength', unit='nm',
                   values=list(xs))]
    o.measures = [Measure(name=name, quantity='count_rate', unit='cps',
                          values=list(ys),
                          sigma=list(sig) if sig else None,
                          sigma_origin='native' if sig else 'none')]
    return o


def ref_integral(xs, ys, lo, hi, mode='linear'):
    """独立实现：先按弦算出每点基线，再对净值做梯形积分。

    刻意不采用被测代码的"系数法"（把基线展开成端点线性组合），
    这样两边的代数错误不会互相掩盖。
    """
    pts = [(x, y) for x, y in zip(xs, ys) if lo <= x <= hi]
    if len(pts) < 2:
        return None
    (x0, y0), (xn, yn) = pts[0], pts[-1]
    area = 0.0
    for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
        if mode == 'linear' and xn != x0:
            ba = y0 + (yn - y0) * (xa - x0) / (xn - x0)
            bb = y0 + (yn - y0) * (xb - x0) / (xn - x0)
        else:
            ba = bb = 0.0
        area += ((ya - ba) + (yb - bb)) / 2.0 * (xb - xa)
    return area


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    return path


def call(argv):
    """调 CLI 并把它的 stdout 收进内存，验收输出保持干净。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli.main(argv)
    return rc, buf.getvalue()


GOOD_PLUGIN = '''
from spectra_core.operators.contract import Operator


class Noop(Operator):
    """最小可用插件：原样返回输入。"""

    id = 'demo.noop'
    version = '1'
    params = {}

    def apply(self, obj, **kw):
        return obj


OPERATORS = [Noop()]
'''


def main():
    fp_before = core_fingerprint()

    # ---------------- A 加载语义 ----------------
    reg = Registry()
    add('A1 产品自带算子插件被加载并标出来源',
        reg.operator_origin('peaks.integrate') == 'plugin:integrate.py',
        'origin=%s' % reg.operator_origin('peaks.integrate'))

    empty = os.path.join(TMP, 'empty')
    os.makedirs(empty, exist_ok=True)
    reg_empty = Registry(plugin_dirs=[empty])
    # 判据是"只有内置、零错误"，不写死条数：新增内置算子不该让本项变红
    add('A2 没有插件目录时平台照常可用（不是错误）',
        len(reg_empty.operators) == len(builtin_operators())
        and not reg_empty.plugin_errors,
        'operators=%d builtin=%d errors=%d' % (len(reg_empty.operators),
                                              len(builtin_operators()),
                                              len(reg_empty.plugin_errors)))

    d1 = os.path.join(TMP, 'mix')
    write(os.path.join(d1, 'aa_broken.py'), 'def broken(:\n    pass\n')
    write(os.path.join(d1, 'bb_good.py'), GOOD_PLUGIN)
    reg_mix = Registry(plugin_dirs=[d1])
    add('A3 坏插件被记录，同目录的好插件照常加载',
        'demo.noop' in reg_mix.operators
        and any(e['file'] == 'aa_broken.py' for e in reg_mix.plugin_errors)
        and any('SyntaxError' in e['error'] or '加载失败' in e['error']
                for e in reg_mix.plugin_errors),
        'errors=%d' % len(reg_mix.plugin_errors))

    d2 = os.path.join(TMP, 'api')
    write(os.path.join(d2, 'future.py'),
          'PLUGIN_API = 99\nOPERATORS = []\n')
    reg_api = Registry(plugin_dirs=[d2])
    add('A4 插件接口版本不符：拒载并说明支持范围',
        any('99' in e['error'] and '不受支持' in e['error']
            for e in reg_api.plugin_errors),
        (reg_api.plugin_errors or [{}])[0].get('error', '')[:60])

    d3 = os.path.join(TMP, 'dup')
    write(os.path.join(d3, 'dup.py'), '''
from spectra_core.operators.contract import Operator


class Fake(Operator):
    id = 'peaks.find'
    version = '9'
    params = {}

    def apply(self, obj, **kw):
        return obj


OPERATORS = [Fake()]
''')
    reg_dup = Registry(plugin_dirs=[d3])
    add('A5 与内置同 id：内置胜出且冲突可见（不静默覆盖）',
        type(reg_dup['peaks.find']).__name__ == 'FindPeaks'
        and any('重复' in e['error'] for e in reg_dup.plugin_errors),
        'class=%s errors=%d' % (type(reg_dup['peaks.find']).__name__,
                                len(reg_dup.plugin_errors)))

    d4 = os.path.join(TMP, 'bad')
    write(os.path.join(d4, 'bad_id.py'), '''
from spectra_core.operators.contract import Operator


class Bad(Operator):
    id = 'NoDot'
    version = '1'
    params = {}

    def apply(self, obj, **kw):
        return obj


OPERATORS = [Bad()]
''')
    write(os.path.join(d4, 'not_op.py'), 'OPERATORS = [object()]\n')
    write(os.path.join(d4, 'no_decl.py'), 'X = 1\n')
    reg_bad = Registry(plugin_dirs=[d4])
    msgs = ' | '.join(e['error'] for e in reg_bad.plugin_errors)
    add('A6 非法 id / 非算子 / 未声明：三种都拒载并说明',
        'NoDot' in msgs and '不是 Operator' in msgs and '未声明 OPERATORS' in msgs,
        '%d 条错误' % len(reg_bad.plugin_errors))

    # ---------------- B 算子行为 ----------------
    op = reg['peaks.integrate']
    xs = [400.0 + 0.5 * i for i in range(41)]

    straight = make_obj(xs, [100.0 + 2.0 * (x - 400.0) for x in xs])
    res = op.run(straight, baseline='linear')
    area = res.extensions['integration']['rows'][0]['积分强度']
    add('B1 直线数据：弦基线把面积扣到 0',
        abs(area) < 1e-9, 'area=%.3g' % area)

    bump = [100.0 + (40.0 if 410.0 <= x <= 412.0 else 0.0) for x in xs]
    res = op.run(make_obj(xs, bump), baseline='none')
    got = res.extensions['integration']['rows'][0]['积分强度']
    want = ref_integral(xs, bump, 400.0, 420.0, mode='none')
    add('B2 baseline=none 与独立梯形积分逐值一致',
        abs(got - want) < 1e-9, 'got=%.6f ref=%.6f' % (got, want))

    try:
        op.run(make_obj(xs, bump), nonexistent=1)
        bad_param = ''
    except OperatorError as e:
        bad_param = e.code
    add('B3 未知参数被拒绝（参数表就是契约）',
        bad_param == 'UNKNOWN_PARAM', 'code=%s' % bad_param)

    res = op.run(make_obj(xs, bump), lo=380.0, hi=430.0, baseline='none')
    codes = [d['code'] for d in res.diagnostics]
    add('B4 请求区间越界：截断到数据范围并出诊断',
        'INTEGRATION_CLIPPED' in codes
        and abs(res.extensions['integration']['lo'] - 400.0) < 1e-9
        and abs(res.extensions['integration']['hi'] - 420.0) < 1e-9,
        'codes=%s' % ','.join(c for c in codes if c.startswith('INTEGRATION')))

    res = op.run(make_obj(xs, bump), baseline='none')
    row = res.extensions['integration']['rows'][0]
    add('B5 无 σ 时面积照算、σ 留空（不编造不确定度）',
        row['σ'] is None and isinstance(row['积分强度'], float),
        'σ=%r' % row['σ'])

    res = op.run(make_obj(xs, bump), baseline='none')
    add('B6 produces 能力按声明进入对象',
        'integrated_intensity' in res.capabilities,
        ','.join(sorted(res.capabilities)))

    # ---------------- B7/B8 报告与复现 ----------------
    data = os.path.join(TMP, 'data')
    rows = ['# P5 fixture (values deliberately non-integer)',
            'wavelength_nm,cps,cps_sigma']
    for i in range(41):
        x = 400.0 + 0.5 * i
        y = 100.37 + 0.5 * (x - 400.0) + (40.0 if 410.0 <= x <= 412.0 else 0.0)
        rows.append('%.1f,%.3f,%.3f' % (x, y, (0.03 * y) ** 0.5))
    write(os.path.join(data, 'demo.csv'), '\n'.join(rows) + '\n')
    before = digest_dir(data)

    out1 = os.path.join(TMP, 'out1')
    rc, _ = call(['run', os.path.join(data, 'demo.csv'), '--out', out1,
                  '--recipe', 'integrate_full', '--no-plot'])
    csvs = [n for n in os.listdir(out1) if n.endswith('.integration.csv')]
    report = [n for n in os.listdir(out1) if n.endswith('.report.md')]
    text = ''
    if report:
        text = open(os.path.join(out1, report[0]), encoding='utf-8').read()
    add('B7 插件算子的汇总表进入 CSV 与报告（有出口才算算过）',
        rc == 0 and len(csvs) == 1 and u'积分强度' in text,
        'rc=%s csv=%s' % (rc, csvs[0] if csvs else '无'))

    value_csv = None
    if csvs:
        import csv as _csv
        with open(os.path.join(out1, csvs[0]), encoding='utf-8-sig') as f:
            value_csv = float(list(_csv.DictReader(f))[0][u'积分强度'])
    with open(os.path.join(data, 'demo.csv'), encoding='utf-8') as f:
        body = [ln for ln in f.read().splitlines()[2:] if ln.strip()]
    xs_f = [float(r.split(',')[0]) for r in body]
    ys_f = [float(r.split(',')[1]) for r in body]
    want_f = ref_integral(xs_f, ys_f, 400.0, 420.0, mode='linear')
    add('B8 文件端到端结果与独立复算一致',
        value_csv is not None and abs(value_csv - want_f) < 1e-3,
        'csv=%.3f ref=%.3f' % (value_csv if value_csv is not None else -1, want_f))

    out2 = os.path.join(TMP, 'out2')
    call(['run', os.path.join(data, 'demo.csv'), '--out', out2,
          '--recipe', 'integrate_full', '--no-plot'])
    same = False
    if csvs:
        a = open(os.path.join(out1, csvs[0]), 'rb').read()
        b_path = os.path.join(out2, csvs[0])
        same = os.path.isfile(b_path) and open(b_path, 'rb').read() == a
    add('B9 同输入同参数两次运行，产物逐字节一致', same, '')

    # ---------------- C 兼容 ----------------
    fp_after = core_fingerprint()
    add('C1 加载插件前后核心指纹不变', fp_before == fp_after,
        '%d 个核心文件' % len(fp_before))

    d5 = os.path.join(TMP, 'external')
    write(os.path.join(d5, 'mine.py'), GOOD_PLUGIN)
    reg_ext = Registry(plugin_dirs=[d5])
    add('C2 插件放临时目录即可生效（证明"放文件即可"）',
        'demo.noop' in reg_ext.operators
        and reg_ext.operator_origin('demo.noop') == 'plugin:mine.py',
        'origin=%s' % reg_ext.operator_origin('demo.noop'))

    no_plugin = Registry(plugin_dirs=[empty])
    msg = ''
    try:
        no_plugin['peaks.integrate']
    except KeyError as e:
        msg = str(e)
    add('C3 插件缺席时，报错指向插件而不是裸 KeyError',
        'peaks.integrate' in msg and 'plugins' in msg, msg[:70])

    # ---------------- D 适配器 ----------------
    reg.plugins_report()                       # 触发插件解析，确保报告一致
    rep = reg.plugins_report()
    add('D0 plugins 报告列出全部扩展点且无错误',
        rep['ok'] and any(o['id'] == 'peaks.integrate' for o in rep['operators'])
        and any(a['file'] == 'decimal_comma.py' for a in rep['adapters']),
        'ok=%s' % rep['ok'])

    euro = os.path.join(TMP, 'euro', 'euro.csv')
    erows = ['Wavelength (nm);Intensity (cps)']
    for i in range(41):
        x = 400.0 + 0.5 * i
        y = 100.0 + (40.0 if 410.0 <= x <= 412.0 else 0.0)
        erows.append(('%s;%s' % ('%.1f' % x, '%.1f' % y)).replace('.', ','))
    write(euro, '\n'.join(erows) + '\n')

    obj, _ = Pipeline(registry=Registry()).import_file(euro)
    probe = (obj.provenance.software or {}).get('probe')
    add('D1 分号 + 小数逗号：读数正确且来源可追溯',
        probe == 'decimal_comma_probe'
        and abs(obj.axes[0].values[0] - 400.0) < 1e-9
        and abs(obj.measures[0].values[0] - 100.0) < 1e-9,
        'probe=%s x0=%s y0=%s' % (probe, obj.axes[0].values[0],
                                  obj.measures[0].values[0]))

    plain = os.path.join(TMP, 'plain', 'plain.csv')
    prows = ['Wavelength (nm);Intensity (cps)']
    for i in range(41):
        x = 400.0 + 0.5 * i
        prows.append('%.1f;%.1f' % (x, 100.0 + (40.0 if 410 <= x <= 412 else 0)))
    write(plain, '\n'.join(prows) + '\n')
    obj2, _ = Pipeline(registry=Registry()).import_file(plain)
    probe2 = (obj2.provenance.software or {}).get('probe')
    add('D2 分号 + 点小数：不被小数逗号适配器误判',
        probe2 != 'decimal_comma_probe'
        and obj2.axes and abs(obj2.axes[0].values[0] - 400.0) < 1e-9,
        'probe=%s fidelity=%s' % (probe2, obj2.quality.fidelity))

    add('D3 上述导入全程只读：原始目录零改动',
        digest_dir(data) == before, 'sha=%s…' % before[:12])

    passed = sum(1 for c in CHECKS if c['ok'])
    out = {
        'status': 'ok' if passed == len(CHECKS) else 'fail',
        'p5': u'插件开放性与二次开发可用性',
        'plugin_api': plugins.PLUGIN_API,
        'checks': CHECKS,
        'passed': passed, 'total': len(CHECKS),
        'all_passed': passed == len(CHECKS),
        'failed': [c['name'] for c in CHECKS if not c['ok']],
        'core_fingerprint': fp_before,
        'limitations': [
            u'插件与适配器均为本机文件，不做沙箱隔离：能写文件就能执行任意代码',
            u'未验证多机并发加载；插件目录不随索引库迁移',
            u'绘图模板（figsize/dpi 等）尚未做成可配置项',
        ],
    }
    path = os.path.join(HERE, 'p5_result.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('-' * 62)
    print('all_passed = %s  (%d 项)' % (out['all_passed'], len(CHECKS)))
    print(u'结果：%s' % path)
    return 0 if out['all_passed'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
