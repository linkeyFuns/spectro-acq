# -*- coding: utf-8 -*-
"""自检：不依赖实验室数据、不联网、不写输入目录。

这是"离线机器能跑"的判据——包里的东西必须能自证：
  1. 核心能用标准库导入，注册表（模板/探测器/解析器/规则/配方）全部加载无错
  2. 合成谱走 CLI 全链路：导入 → 配方 → 表/图/报告落盘
  3. 数值可核对：实测峰位落在合成峰位 ±1 个采样点内
  4. 原始文件哈希前后一致（只读断言）
  5. 没有 matplotlib 时只跳过出图，不判失败

只用标准库；输出全为 ASCII，避免不同代码页的控制台出乱码。
用法：python selftest.py [--out 目录] [--keep]
退出码：0 = 全部通过；1 = 有失败项
"""
import argparse
import ctypes
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = HERE if os.path.isdir(os.path.join(HERE, 'spectra_core')) \
    else os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 合成谱：三条已知线 + 常数本底 + 可复现噪声（步长 0.2 nm，400–600 nm）
PEAKS_NM = (435.83, 486.13, 546.07)
STEP_NM = 0.2
X0, X1 = 400.0, 600.0
BACKGROUND_CPS = 100.0


def make_wide_xlsx(path):
    """造一份"元信息行 + 列名行 + 三列强度"的宽表。

    xlsx 适配器走 openpyxl 读，所以文件必须是**结构合法的 OPC 包**：
    `[Content_Types].xml` + 两级 `_rels` + 带 `r:id` 的 `sheet`。只写
    workbook / sharedStrings / sheet1 三份时，旧的自解 XML 读法能凑合，
    但那不是 Excel 认得的文件——夹具不能把"当时的实现读得懂"当成格式契约。

    形态刻意选成"列名上方压一行元信息"：手工汇总表几乎都长这样，而写死
    header_row=0 会把 `sequence` 当成第一列的列名，其后所有列随之错位。
    """
    import zipfile
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    rns = ('http://schemas.openxmlformats.org/officeDocument/2006/'
           'relationships')
    pkg = 'http://schemas.openxmlformats.org/package/2006/relationships'
    ctns = 'http://schemas.openxmlformats.org/package/2006/content-types'
    xs = [400.0 + 0.2 * i for i in range(101)]
    cols = {
        'A': [100.0 + 50.0 * math.exp(-((v - 405.0) / 0.6) ** 2) for v in xs],
        'B': [80.0 + 30.0 * math.exp(-((v - 410.0) / 0.5) ** 2) for v in xs],
        'C': [120.0 + 70.0 * math.exp(-((v - 415.0) / 0.7) ** 2) for v in xs],
    }
    rows = [['sequence', '1', '2', '3'], ['wavelength', 'A', 'B', 'C']]
    for i, v in enumerate(xs):
        rows.append([v, cols['A'][i], cols['B'][i], cols['C'][i]])

    strings, order = [], {}

    def sid(s):
        if s not in order:
            order[s] = len(strings)
            strings.append(s)
        return order[s]

    body = []
    for ri, row in enumerate(rows, 1):
        cells = []
        for ci, v in enumerate(row):
            ref = '%s%d' % (chr(65 + ci), ri)
            if isinstance(v, str):
                cells.append('<c r="%s" t="s"><v>%d</v></c>' % (ref, sid(v)))
            else:
                cells.append('<c r="%s"><v>%.15g</v></c>' % (ref, float(v)))
        body.append('<row r="%d">%s</row>' % (ri, ''.join(cells)))
    sheet = ('<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="%s">'
             '<sheetData>%s</sheetData></worksheet>') % (ns, ''.join(body))
    sst = ('<?xml version="1.0" encoding="UTF-8"?><sst xmlns="%s">%s</sst>'
           % (ns, ''.join('<si><t>%s</t></si>' % s for s in strings)))
    wb = ('<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="%s" '
          'xmlns:r="%s"><sheets><sheet name="Sheet1" sheetId="1" '
          'r:id="rId1"/></sheets></workbook>') % (ns, rns)
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="%s">'
          '<Default Extension="rels" ContentType="application/'
          'vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/workbook.xml" ContentType="application/'
          'vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
          '<Override PartName="/xl/worksheets/sheet1.xml" ContentType='
          '"application/vnd.openxmlformats-officedocument.spreadsheetml.'
          'worksheet+xml"/>'
          '<Override PartName="/xl/sharedStrings.xml" ContentType='
          '"application/vnd.openxmlformats-officedocument.spreadsheetml.'
          'sharedStrings+xml"/></Types>') % ctns
    pkg_rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships '
                'xmlns="%s"><Relationship Id="rId1" Type="%s/officeDocument" '
                'Target="xl/workbook.xml"/></Relationships>') % (pkg, rns)
    wb_rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships '
               'xmlns="%s"><Relationship Id="rId1" Type="%s/worksheet" '
               'Target="worksheets/sheet1.xml"/>'
               '<Relationship Id="rId2" Type="%s/sharedStrings" '
               'Target="sharedStrings.xml"/></Relationships>'
               ) % (pkg, rns, rns)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml', ct)
        z.writestr('_rels/.rels', pkg_rels)
        z.writestr('xl/workbook.xml', wb)
        z.writestr('xl/_rels/workbook.xml.rels', wb_rels)
        z.writestr('xl/sharedStrings.xml', sst)
        z.writestr('xl/worksheets/sheet1.xml', sheet)
    return path


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


def make_sample(path):
    """写一份采集端同格式的合成谱（列头与 native_spectrum 模板一致）。"""
    rng = random.Random(20261112)
    n = int(round((X1 - X0) / STEP_NM)) + 1
    lines = [
        '# synthetic spectrum for release selftest (not lab data)',
        '# wavelength range: %.1f-%.1f nm / step %.1f nm' % (X0, X1, STEP_NM),
        'wavelength_nm,cps,cps_sigma,total_counts',
    ]
    for i in range(n):
        lam = X0 + i * STEP_NM
        y = BACKGROUND_CPS
        for pk in PEAKS_NM:
            y += 8000.0 * math.exp(-0.5 * ((lam - pk) / 0.35) ** 2)
        y += rng.gauss(0.0, 8.0)                      # 确定性种子，可复现
        y = max(y, 0.0)
        lines.append('%.4f,%.3f,%.4f,%d' % (lam, y, math.sqrt(y), round(y)))
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')
    return path


def _ascii(text):
    return str(text).encode('ascii', 'backslashreplace').decode('ascii')


def check(name, ok, detail=''):
    detail = _ascii(detail)
    print('[%s] %-38s %s' % ('PASS' if ok else 'FAIL', name, detail))
    return {'check': name, 'ok': bool(ok), 'detail': detail}


def _batch_summary(out_dir):
    """读批处理结果文件；读不到返回空 dict（判据会失败，不抛异常）。"""
    path = os.path.join(out_dir, 'batch_result.json')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f).get('summary') or {}
    except (OSError, ValueError):
        return {}


def main(argv=None):
    ap = argparse.ArgumentParser()
    # 默认写到系统临时目录：跑自检不能把发布包弄脏（否则清单立刻多出文件）
    ap.add_argument('--out', default=os.path.join(
        tempfile.gettempdir(), 'spectra_selftest'))
    args = ap.parse_args(argv)

    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    sample = os.path.join(out, 'synthetic_spectrum.csv')
    make_sample(sample)
    before = sha256(sample)

    rows = []
    from spectra_core import Pipeline
    from spectra_core.registry import Registry

    reg = Registry()
    rows.append(check('registry loads without errors',
                      not reg.summary()['errors'], str(reg.summary()['errors'])[:120]))
    rows.append(check('recipes present', len(reg.recipes) >= 1,
                      ','.join(r.name for r in reg.recipes)))

    # 插件随包分发：包外自检必须证明"插件在干净环境里也装得上、跑得动"
    preport = reg.plugins_report()
    rows.append(check('operator plugin loaded',
                      'peaks.integrate' in reg.operators, str(sorted(reg.operators))[:120]))
    rows.append(check('plugin report clean (no load errors)', preport['ok'],
                      json.dumps(preport['errors'], ensure_ascii=False)[:140]))

    p = Pipeline(registry=reg)
    obj, _store = p.import_file(sample)
    rows.append(check('import fidelity F0', obj.quality.fidelity == 'F0',
                      obj.quality.fidelity))
    rows.append(check('sigma parsed as native',
                      obj.quality.sigma_origin == 'native',
                      obj.quality.sigma_origin))

    run_dir = os.path.join(out, 'run')
    # 旧产物会让"是否出图"的判据失真（上一轮装了 matplotlib，这一轮没装也会显示有图）
    shutil.rmtree(run_dir, ignore_errors=True)
    cmd = [sys.executable, '-m', 'spectra_core.cli', 'run', sample,
           '--out', run_dir, '--recipe', 'standard_single']
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    rows.append(check('cli run exits 0', proc.returncode == 0,
                      (proc.stdout or proc.stderr).strip().splitlines()[-1:][0]
                      if (proc.stdout or proc.stderr) else ''))

    stem = os.path.join(out, 'run', 'synthetic_spectrum')
    for suffix, label in (('.curves.csv', 'curves table'),
                          ('.peaks.csv', 'peak table'),
                          ('.report.md', 'report')):
        rows.append(check('%s written' % label, os.path.exists(stem + suffix),
                          suffix))

    found = []
    peaks_path = stem + '.peaks.csv'
    if os.path.exists(peaks_path):
        with open(peaks_path, encoding='utf-8-sig') as f:
            head = f.readline().strip().split(',')
            idx = head.index('峰位/nm') if '峰位/nm' in head else 1
            for line in f:
                cells = line.strip().split(',')
                if len(cells) > idx:
                    try:
                        found.append(float(cells[idx]))
                    except ValueError:
                        pass
    tol = STEP_NM * 1.0
    hits = [pk for pk in PEAKS_NM if any(abs(f - pk) <= tol for f in found)]
    rows.append(check('all 3 synthetic peaks found (<=1 step)',
                      len(hits) == len(PEAKS_NM),
                      'hits=%d/%d peaks=%d' % (len(hits), len(PEAKS_NM), len(found))))

    rows.append(check('raw file unchanged', sha256(sample) == before, 'sha256'))

    # 伴随暗谱：同目录同网格的 *.dark.csv 必须被自动找到，并真的扣干净。
    # 这两条合起来才能排除"找到了但没用"和"用了但扣错倍数"两种失败。
    ddir = os.path.join(out, 'darkpair')
    shutil.rmtree(ddir, ignore_errors=True)
    os.makedirs(ddir, exist_ok=True)
    dsample = os.path.join(ddir, 'synthetic_spectrum.csv')
    shutil.copyfile(sample, dsample)
    ndark = int(round((X1 - X0) / STEP_NM)) + 1
    with open(os.path.join(ddir, 'synthetic_spectrum.dark.csv'), 'w',
              encoding='utf-8', newline='\n') as f:
        f.write('# synthetic dark (background only, same grid)\n')
        f.write('wavelength_nm,cps,cps_sigma,total_counts\n')
        for i in range(ndark):
            f.write('%.4f,%.3f,%.4f,%d\n'
                    % (X0 + i * STEP_NM, BACKGROUND_CPS,
                       math.sqrt(BACKGROUND_CPS), round(BACKGROUND_CPS)))
    dproc = subprocess.run([sys.executable, '-m', 'spectra_core.cli', 'darks',
                            ddir], cwd=ROOT, capture_output=True, text=True)
    rows.append(check('dark companion discovered by naming rule',
                      dproc.returncode == 0 and 'synthetic_spectrum.dark.csv'
                      in (dproc.stdout or ''),
                      (dproc.stdout or dproc.stderr).strip()[-120:]))
    dout = os.path.join(out, 'dark_run')
    shutil.rmtree(dout, ignore_errors=True)
    drun = subprocess.run([sys.executable, '-m', 'spectra_core.cli', 'run',
                           dsample, '--out', dout, '--recipe', 'dark_single',
                           '--no-plot'], cwd=ROOT, capture_output=True, text=True)
    dstem = os.path.join(dout, 'synthetic_spectrum')
    dvals = []
    if os.path.exists(dstem + '.curves.csv'):
        import csv
        with open(dstem + '.curves.csv', encoding='utf-8-sig') as f:
            for r in csv.DictReader(f):
                dvals.append(float(r['cps']))
    dmed = sorted(dvals)[len(dvals) // 2] if dvals else None
    rows.append(check('dark subtracted (baseline ~0, peaks kept)',
                      drun.returncode == 0 and dvals
                      and abs(dmed) < 5.0 * 8.0 and max(dvals) > 7000.0,
                      'median=%s max=%s' % (None if dmed is None else round(dmed, 2),
                                            round(max(dvals), 1) if dvals else None)))

    # 出图样式：内置可用、自定义目录被收录、错名字必须报错而不是安静退回默认
    sdir = os.path.join(out, 'styles')
    shutil.rmtree(sdir, ignore_errors=True)
    sproc = subprocess.run([sys.executable, '-m', 'spectra_core.cli', 'styles',
                            '--plot-style-dir', 'plot_styles'],
                           cwd=ROOT, capture_output=True, text=True)
    try:
        scop = json.loads(sproc.stdout)
    except ValueError:
        scop = {}
    snames = [s['name'] for s in scop.get('styles', [])]
    rows.append(check('plot styles listed (builtin + custom dir)',
                      sproc.returncode == 0
                      and 'nature_1col' in snames and 'a4_half' in snames,
                      ','.join(snames) or (sproc.stderr or '')[-120:]))
    badproc = subprocess.run(
        [sys.executable, '-m', 'spectra_core.cli', 'run', sample,
         '--out', sdir, '--no-plot', '--plot-style', 'nope_style'],
        cwd=ROOT, capture_output=True, text=True)
    rows.append(check('unknown plot style rejected (not silently defaulted)',
                      badproc.returncode == 2
                      and 'PLOT_STYLE_UNKNOWN' in (badproc.stdout or ''),
                      'rc=%d' % badproc.returncode))

    # 插件算子端到端：配方 → 汇总表 → 报告，缺任何一环都说明"算完没人看得见"
    iout = os.path.join(out, 'integrate')
    shutil.rmtree(iout, ignore_errors=True)
    iproc = subprocess.run(
        [sys.executable, '-m', 'spectra_core.cli', 'run', sample,
         '--out', iout, '--recipe', 'integrate_full', '--no-plot'],
        cwd=ROOT, capture_output=True, text=True)
    ifiles = os.listdir(iout) if os.path.isdir(iout) else []
    icsv = [n for n in ifiles if n.endswith('.integration.csv')]
    rows.append(check('plugin recipe runs end-to-end',
                      iproc.returncode == 0 and len(icsv) == 1,
                      (iproc.stdout or iproc.stderr).strip()[-120:]))
    ival = None
    if icsv:
        import csv
        with open(os.path.join(iout, icsv[0]), encoding='utf-8-sig') as f:
            ival = float(list(csv.DictReader(f))[0]['积分强度'])
    rows.append(check('plugin integration value is finite and non-zero',
                      ival is not None and math.isfinite(ival) and ival != 0.0,
                      'area=%s' % ival))

    # 峰形拟合：真要算一个非线性最小二乘（scipy）。没装 scipy 就跳过并如实
    # 标记——判失败等于说"包坏了"，而实际是"这台机器缺依赖"，两回事。
    try:
        from scipy.optimize import least_squares       # noqa: F401
        have_scipy = True
    except ImportError:
        have_scipy = False
    if not have_scipy:
        rows.append(check('peak fit skipped (scipy missing)', True, 'SKIPPED'))
    else:
        from spectra_core.operators import builtin_operators
        ops = builtin_operators()
        pkt = ops['peaks.find'].run(obj, k_sigma=5.0)
        ftr = ops['peaks.fit'].run(pkt, model='gaussian')
        good = [r for r in ftr.extensions['fits'] if r['usable']]
        # 合成线真值：486.13 nm / sigma 0.35 -> FWHM 0.8243 nm
        err = ([abs(r['center'] - PEAKS_NM[1]) for r in good] or [None])
        err = min(e for e in err if e is not None) if good else None
        rows.append(check('peak fit recovers line center (<0.05 nm)',
                          err is not None and err < 0.05,
                          'n_usable=%d err=%s' % (len(good), err)))
        fw = [abs(r['fwhm'] - 0.8243) for r in good if r['fwhm']]
        rows.append(check('peak fit FWHM within 0.05 nm of 0.8243',
                          bool(fw) and min(fw) < 0.05,
                          'n=%d best=%s' % (len(fw), min(fw) if fw else None)))
        # 拒绝路径：把半高点数门槛抬到不可能满足，必须一条都不给宽度
        ftr2 = ops['peaks.fit'].run(pkt, model='gaussian', min_half_points=100)
        rows.append(check('undersampled peaks yield no width',
                          all(r['fwhm'] is None for r in ftr2.extensions['fits']),
                          'n=%d' % len(ftr2.extensions['fits'])))

    # 波长标定与尖峰剔除：包内必须能自证"解得出、剔得掉、不误杀"。
    # 详细判据在 poc/p12；这里只保证随包的核心路径没被改坏。
    try:
        from spectra_core.operators import builtin_operators
        ops = builtin_operators()
        ref = [{'wavelength_nm': v} for v in PEAKS_NM]
        base0 = ops['clean.wavelength_calibrate'].run(
            obj, reference=ref, apply=False).extensions['wavelength_calibration']
        moved = ops['clean.wavelength_offset'].run(obj, offset_nm=-0.2)
        capp = ops['clean.wavelength_calibrate'].run(moved, reference=ref,
                                                    apply=True)
        base1 = capp.extensions['wavelength_calibration']
        rows.append(check(
            'calibrate resolves a 0.2 nm axis shift',
            abs((base1['offset_nm'] - base0['offset_nm']) - 0.2) < 0.01,
            '%.4f -> %.4f' % (base0['offset_nm'], base1['offset_nm'])))
        reuse = base1['reusable']['params']
        back = ops['clean.wavelength_offset'].run(moved, **reuse)
        dmax = max(abs(a - b) for a, b in
                   zip(capp.axes[0].values, back.axes[0].values))
        rows.append(check(
            'calibration reusable via wavelength_offset',
            dmax < 1e-6, 'max=%.2e' % dmax))

        spike = ops['clean.wavelength_offset'].run(obj, offset_nm=0.0)
        idx = 500
        spike.measures[0].values[idx] += 5000.0
        dsp = ops['clean.despike'].run(spike)
        hit = [p['index'] for p in dsp.extensions['despike']['points']]
        real_idx = [i for i, v in enumerate(obj.axes[0].values)
                    if any(abs(v - pk) <= 1.5 for pk in PEAKS_NM)]
        rows.append(check('despike finds the injected single spike',
                          idx in hit and len(hit) <= 2, 'hit=%s' % hit))
        rows.append(check('despike leaves real lines alone',
                          not (set(hit) & set(real_idx)),
                          'real_points=%d' % len(real_idx)))
    except Exception as exc:                            # noqa: BLE001
        rows.append(check('calibrate / despike smoke', False,
                          type(exc).__name__))

    # 随包的适配器：分号 + 小数逗号必须读对（读错比读不了更糟）
    euro = os.path.join(out, 'euro.csv')
    with open(euro, 'w', encoding='utf-8', newline='\n') as f:
        f.write('Wavelength (nm);Intensity (cps)\n')
        for i in range(10):
            f.write(('%.1f;%.1f' % (X0 + i * STEP_NM, 100.0)).replace('.', ',') + '\n')
    eobj, _ = p.import_file(euro)
    rows.append(check('decimal-comma adapter reads 400,0 as 400.0',
                      bool(eobj.axes) and abs(eobj.axes[0].values[0] - X0) < 1e-9,
                      str(eobj.axes[0].values[0]) if eobj.axes else 'no axis'))

    # 批处理冒烟：原生 + 外部两列混合目录，跑两次验证分组与断点续跑
    bin_dir = os.path.join(out, 'batch_in')
    os.makedirs(bin_dir, exist_ok=True)
    shutil.copyfile(sample, os.path.join(bin_dir, 'a_native.csv'))
    with open(os.path.join(bin_dir, 'b_external.csv'), 'w',
              encoding='utf-8', newline='\n') as f:
        f.write('wl,intensity\n')
        for i in range(20):
            f.write('%.3f,%.3f\n' % (X0 + i * STEP_NM, 100.0 + i))
    bout = os.path.join(out, 'batch_out')
    # 自检必须可反复跑：上一轮的批处理状态会让这次全变 skipped
    shutil.rmtree(bout, ignore_errors=True)
    cmd = [sys.executable, '-m', 'spectra_core.cli', 'batch', bin_dir,
           '--out', bout, '--recipe', 'standard_single', '--no-plot']
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    rows.append(check('cli batch exits 0', proc.returncode == 0,
                      (proc.stdout or proc.stderr).strip().splitlines()[-1:][0]
                      if (proc.stdout or proc.stderr) else ''))
    first = _batch_summary(bout)
    rows.append(check('batch first pass: 2 ok, 0 failed',
                      first.get('ok') == 2 and first.get('failed') == 0,
                      'ok=%s failed=%s' % (first.get('ok'), first.get('failed'))))
    subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    second = _batch_summary(bout)
    rows.append(check('batch resume skips finished work',
                      second.get('skipped') == 2 and second.get('ok') == 0,
                      'skipped=%s ok=%s' % (second.get('skipped'),
                                            second.get('ok'))))

    # ---- 索引与检索（P4）----
    idb = os.path.join(out, 'idx', 'selftest.db')
    shutil.rmtree(os.path.dirname(idb), ignore_errors=True)
    os.makedirs(os.path.dirname(idb), exist_ok=True)
    cmd = [sys.executable, '-m', 'spectra_core.cli', 'index', 'build', bin_dir,
           '--db', idb]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    try:
        istat = json.loads(proc.stdout)
    except ValueError:
        istat = {}
    rows.append(check('cli index build exits 0', proc.returncode == 0,
                      'files=%s objects=%s' % (istat.get('files'), istat.get('objects'))))
    rows.append(check('index registers both inputs', istat.get('files') == 2,
                      'files=%s' % istat.get('files')))
    proc = subprocess.run([sys.executable, '-m', 'spectra_core.cli', 'find',
                           '--db', idb, '--axis-qty', 'wavelength'],
                          cwd=ROOT, capture_output=True, text=True)
    rows.append(check('cli find works on built index',
                      proc.returncode == 0 and u'命中 2' in (proc.stdout or ''),
                      (proc.stdout or '').strip().splitlines()[:1]))
    proc = subprocess.run([sys.executable, '-m', 'spectra_core.cli', 'index',
                           'check', bin_dir, '--db', idb],
                          cwd=ROOT, capture_output=True, text=True)
    try:
        icheck = json.loads(proc.stdout)
    except ValueError:
        icheck = {}
    rows.append(check('index check reports no drift',
                      icheck.get('missing') == 0 and icheck.get('changed') == 0
                      and icheck.get('orphan') == 0,
                      'missing=%s changed=%s orphan=%s'
                      % (icheck.get('missing'), icheck.get('changed'),
                         icheck.get('orphan'))))

    # ---- 趋势曲线（P13）----
    # 一条能自证的判据链：峰表由 index peaks 建 → trend 只读它 → CSV 的峰高
    # 必须随条件单调上升、峰位必须仍在 500 nm 附近。任何一环重算或取错列，
    # 这两个断言都会破。
    tdir = os.path.join(out, 'trend')
    tdata = os.path.join(tdir, 'data')
    shutil.rmtree(tdir, ignore_errors=True)
    os.makedirs(tdata, exist_ok=True)
    random.seed(5)
    for k, (label, amp) in enumerate((('100 W', 800.0), ('150 W', 1200.0),
                                      ('200 W', 1600.0), ('100-200 W', 900.0))):
        with open(os.path.join(tdata, 't%d.csv' % k), 'w',
                  encoding='ascii', newline='\n') as f:
            f.write('# power=%s\n' % label)
            f.write('wavelength_nm,cps,cps_sigma\n')
            # 必须覆盖到 500 nm 之外：截止在峰顶之前时"最近的峰"会落在
            # 截断边缘，趋势图匹配不到，而症状看着像"窗口给错了"
            for i in range(600):
                x = 480.0 + 0.05 * i
                v = 40.0 + amp * math.exp(-0.5 * ((x - 500.0) / 0.09) ** 2)
                f.write('%.4f,%.3f,%.4f\n'
                        % (x, v + random.gauss(0, math.sqrt(v)), math.sqrt(v)))
    tdb = os.path.join(tdir, 'trend.db')
    tout = os.path.join(tdir, 'out')
    cli = [sys.executable, '-m', 'spectra_core.cli']
    subprocess.run(cli + ['index', 'build', tdata, '--db', tdb],
                   cwd=ROOT, capture_output=True)
    subprocess.run(cli + ['index', 'peaks', '--db', tdb],
                   cwd=ROOT, capture_output=True)
    proc = subprocess.run(cli + ['trend', '--db', tdb, '--x-key', 'power',
                                 '--peak', '500', '--tol', '1.0',
                                 '--strict', '--out', tout],
                          cwd=ROOT, capture_output=True, text=True)
    rows.append(check('cli trend exits 1 with --strict when a condition is '
                      'unparsable', proc.returncode == 1,
                      'rc=%d' % proc.returncode))
    tcsv = os.path.join(tout, 'trend_height_500.0nm.csv')
    trows = []
    if os.path.isfile(tcsv):
        import csv as _csv
        with open(tcsv, encoding='utf-8-sig') as f:
            trows = list(_csv.DictReader(f))
    rows.append(check('trend csv has one row per condition (bad one dropped)',
                      len(trows) == 3
                      and [round(float(r['x'])) for r in trows] == [100, 150, 200],
                      'n=%d x=%s' % (len(trows),
                                     [r['x'] for r in trows])))
    ys = [float(r['y']) for r in trows] if trows else []
    rows.append(check('trend height rises with power',
                      len(ys) == 3 and ys[0] < ys[1] < ys[2],
                      'y=%s' % ['%.0f' % v for v in ys]))
    rows.append(check('trend y carries sigma from the peak index',
                      bool(trows) and all(float(r['y_sigma']) > 0 for r in trows),
                      'sigma=%s' % ([r['y_sigma'] for r in trows][:2])))
    rows.append(check('trend report names the recipe and the exclusions',
                      os.path.isfile(os.path.join(
                          tout, 'trend_height_500.0nm_report.md'))
                      and 'standard_single' in open(os.path.join(
                          tout, 'trend_height_500.0nm_report.md'),
                          encoding='utf-8').read()))

    # ---- 矩量法（P15）----
    # 与上一段同一批数据，换成不假设峰形的算子。判据链：峰位必须落在真值
    # 500 nm 的 ±0.05 nm 内（采样网格本身是 0.05，只有质心能做到这么准），
    # 面积必须随功率单调上升（线性才对得上真值）。
    mdb = os.path.join(tdir, 'moments.db')
    proc = subprocess.run(cli + ['index', 'build', tdata, '--db', mdb],
                          cwd=ROOT, capture_output=True, text=True)
    proc = subprocess.run(cli + ['index', 'peaks', '--db', mdb,
                                 '--recipe', 'standard_moments'],
                          cwd=ROOT, capture_output=True, text=True)
    try:
        mstat = json.loads(proc.stdout)
    except ValueError:
        mstat = {}
    rows.append(check('cli index peaks runs the moments recipe',
                      proc.returncode == 0 and mstat.get('moments', 0) >= 3,
                      'moments=%s rc=%d' % (mstat.get('moments'),
                                            proc.returncode)))
    mout = os.path.join(tdir, 'mom_out')
    proc = subprocess.run(cli + ['trend', '--db', mdb, '--x-key', 'power',
                                 '--peak', '500', '--tol', '1.0',
                                 '--y', 'center_mom', '--out', mout],
                          cwd=ROOT, capture_output=True, text=True)
    mrows = []
    mcsv = os.path.join(mout, 'trend_center_mom_500.0nm.csv')
    if os.path.isfile(mcsv):
        import csv as _csv
        with open(mcsv, encoding='utf-8-sig') as f:
            mrows = list(_csv.DictReader(f))
    centers = [float(r['y']) for r in mrows] if mrows else []
    rows.append(check('moments centroid lands on the true peak (not the grid '
                      'point)',
                      len(centers) == 3
                      and all(abs(c - 500.0) < 0.05 for c in centers),
                      'center=%s' % ['%.3f' % c for c in centers]))
    proc = subprocess.run(cli + ['trend', '--db', mdb, '--x-key', 'power',
                                 '--peak', '500', '--tol', '1.0',
                                 '--y', 'area', '--out', mout],
                          cwd=ROOT, capture_output=True, text=True)
    arows = []
    acsv = os.path.join(mout, 'trend_area_500.0nm.csv')
    if os.path.isfile(acsv):
        import csv as _csv
        with open(acsv, encoding='utf-8-sig') as f:
            arows = list(_csv.DictReader(f))
    areas = [float(r['y']) for r in arows] if arows else []
    rows.append(check('moments area rises with power',
                      len(areas) == 3 and areas[0] < areas[1] < areas[2],
                      'area=%s' % ['%.0f' % a for a in areas]))
    mrep = os.path.join(mout, 'trend_area_500.0nm_report.md')
    rows.append(check('moments report states it does not assume a peak shape',
                      os.path.isfile(mrep)
                      and u'不假设峰形' in open(mrep, encoding='utf-8').read()))

    # ---- 补录与备份恢复（P4 第二阶段）----
    # 这一段必须走命令行而不是直接调 API：包外自检的目的是验证"用户拿到包能不能用"。
    ann_cli = [sys.executable, '-m', 'spectra_core.cli']
    ann_file = os.path.splitext(idb)[0] + '.annotations.jsonl'
    proc = subprocess.run(ann_cli + ['index', 'annotate', bin_dir,
                                     '--set', u'样品=selftest',
                                     '--who', u'selftest', '--db', idb],
                          cwd=ROOT, capture_output=True, text=True)
    try:
        astat = json.loads(proc.stdout)
    except ValueError:
        astat = {}
    rows.append(check('cli annotate writes one record per file',
                      proc.returncode == 0 and astat.get('written') == 2,
                      'written=%s' % astat.get('written')))
    proc = subprocess.run(ann_cli + ['find', '--db', idb,
                                     '--anno', u'样品=selftest'],
                          cwd=ROOT, capture_output=True, text=True)
    rows.append(check('find --anno finds annotated objects',
                      u'命中 2' in (proc.stdout or ''),
                      (proc.stdout or '').strip().splitlines()[:1]))
    proc = subprocess.run(ann_cli + ['index', 'annotate', bin_dir,
                                     '--set', 'x=1', '--who', '',
                                     '--db', idb],
                          cwd=ROOT, capture_output=True, text=True)
    rows.append(check('annotate rejects empty who',
                      proc.returncode != 0,
                      'rc=%s' % proc.returncode))

    bk = os.path.join(out, 'bk')
    shutil.rmtree(bk, ignore_errors=True)
    subprocess.run(ann_cli + ['index', 'backup', '--to', bk, '--db', idb],
                   cwd=ROOT, capture_output=True, text=True)
    # 事故模拟：库与同目录补录一起没了，只剩备份
    for p in (idb, ann_file):
        if os.path.isfile(p):
            os.remove(p)
    proc = subprocess.run(ann_cli + ['index', 'restore', '--from', bk,
                                     '--db', idb],
                          cwd=ROOT, capture_output=True, text=True)
    try:
        rstat = json.loads(proc.stdout)
    except ValueError:
        rstat = {}
    rows.append(check('restore rebuilds index and replays annotations',
                      proc.returncode == 0 and rstat.get('ok') is True
                      and rstat.get('annotations_active') == 2,
                      'ok=%s active=%s' % (rstat.get('ok'),
                                           rstat.get('annotations_active'))))

    # 宽表：一个文件并排多条谱，旧口径会把第 2 条之后的列整列丢掉
    wide_dir = os.path.join(out, 'wide_in')
    shutil.rmtree(wide_dir, ignore_errors=True)
    os.makedirs(wide_dir)
    wide = make_wide_xlsx(os.path.join(wide_dir, 'wide.xlsx'))
    proc = subprocess.run([sys.executable, '-m', 'spectra_core.cli',
                           'import', wide],
                          cwd=ROOT, capture_output=True, text=True)
    try:
        wres = json.loads(proc.stdout)
    except ValueError:
        wres = {}
    wrows = wres.get('rows') or []
    rows.append(check('wide xlsx yields one object per intensity column',
                      proc.returncode == 0 and len(wrows) == 3,
                      'objects=%d' % len(wrows)))
    rows.append(check('wide columns stay F2 (inferred, not native)',
                      bool(wrows) and all(r.get('fidelity') == 'F2'
                                          for r in wrows),
                      ','.join(str(r.get('fidelity')) for r in wrows)))

    # 宽表的第 2..N 条谱在 files 表里没有独立行。峰表若按 files join 取数，
    # 会静默只给第一列建峰——检索与趋势都拿不到其余列，而且不报任何错。
    wdb = os.path.join(out, 'wide_idx', 'w.db')
    shutil.rmtree(os.path.dirname(wdb), ignore_errors=True)
    subprocess.run([sys.executable, '-m', 'spectra_core.cli', 'index', 'build',
                    wide, '--db', wdb], cwd=ROOT, capture_output=True)
    subprocess.run([sys.executable, '-m', 'spectra_core.cli', 'index', 'peaks',
                    '--db', wdb], cwd=ROOT, capture_output=True)
    try:
        from spectra_core.index import Index as _Index
        _i = _Index(wdb)
        ncov = _i.db.execute(
            'SELECT COUNT(DISTINCT object_id) FROM peaks').fetchone()[0]
        _i.close()
    except Exception:                                  # noqa: BLE001
        ncov = -1
    rows.append(check('peak index covers every wide-table column', ncov == 3,
                      'objects_with_peaks=%s' % ncov))

    from spectra_core.table_parts import find_header_row
    hidx, hev = find_header_row([['sequence', '1', '2', '3'],
                                 ['wavelength', 'A', 'B', 'C'],
                                 [400.0, 1.0, 2.0, 3.0],
                                 [400.2, 2.0, 3.0, 4.0]])
    rows.append(check('header row located under metadata row',
                      hidx == 1, hev))

    # ---- 界面层（可选卫星包）：静态资源、离线、核心隔离、服务可起 ----
    # 这一段刻意只用标准库：包里没有浏览器自动化，也不该有。
    try:
        import threading
        import urllib.error
        import urllib.request

        ui_dir = os.path.join(ROOT, 'spectra_ui')
        ui_static = os.path.join(ui_dir, 'static')
        ui_files = ('index.html', 'app.css', 'app.js', 'icons.js')
        rows.append(check('ui package present',
                          all(os.path.isfile(os.path.join(ui_static, n))
                              for n in ui_files),
                          ', '.join(ui_files)))

        external = []
        for name in ui_files:
            with open(os.path.join(ui_static, name), 'r', encoding='utf-8') as f:
                text = f.read().replace('http://www.w3.org/', '')
            if 'http://' in text or 'https://' in text or '//cdn' in text:
                external.append(name)
        rows.append(check('ui works offline (no external refs)', not external,
                          ','.join(external) or 'clean'))

        core_hits = []
        core_dir = os.path.join(ROOT, 'spectra_core')
        for name in sorted(os.listdir(core_dir)):
            if not name.endswith('.py'):
                continue
            with open(os.path.join(core_dir, name), 'r', encoding='utf-8') as f:
                src = f.read()
            if 'spectra_ui' in src or 'http.server' in src or 'tkinter' in src:
                core_hits.append(name)
        rows.append(check('core free of UI/network imports', not core_hits,
                          ','.join(core_hits) or 'clean'))

        from spectra_ui.server import make_server as ui_make_server
        from spectra_ui.session import Session as UiSession

        ui_sess = UiSession(out, outdir=os.path.join(out, 'ui_out'))
        ui_srv, ui_token = ui_make_server(ui_sess)
        threading.Thread(target=ui_srv.serve_forever, daemon=True).start()
        ui_base = 'http://127.0.0.1:%d' % ui_srv.server_address[1]

        def ui_get(path, with_token=True):
            req = urllib.request.Request(ui_base + path)
            if with_token:
                req.add_header('X-Token', ui_token)
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.status, resp.read()
            except urllib.error.HTTPError as exc:
                return exc.code, exc.read()

        code, _body = ui_get('/', with_token=False)
        rows.append(check('ui refuses requests without token', code == 403,
                          'HTTP %d' % code))
        code, body = ui_get('/api/state')
        try:
            ui_state = json.loads(body.decode('utf-8'))
        except ValueError:
            ui_state = {}
        rows.append(check('ui state endpoint responds',
                          code == 200 and 'recipes' in ui_state
                          and 'paths' in ui_state, 'HTTP %d' % code))
        code, body = ui_get('/')
        rows.append(check('ui page injects token', b'__TOKEN__' not in body,
                          '%d bytes' % len(body)))

        code, body = ui_get('/api/about')
        try:
            ui_about = json.loads(body.decode('utf-8'))
        except ValueError:
            ui_about = {}
        rows.append(check('ui about endpoint responds',
                          code == 200 and ui_about.get('version')
                          and 'log' in ui_about, 'HTTP %d v%s'
                          % (code, ui_about.get('version'))))

        code, body = ui_get('/favicon.ico')
        rows.append(check('ui serves the window icon',
                          code == 200 and body[:4] == b'\x00\x00\x01\x00',
                          'HTTP %d %d bytes' % (code, len(body))))

        code, body = ui_get('/api/log')
        try:
            ui_log = json.loads(body.decode('utf-8'))
        except ValueError:
            ui_log = {}
        rows.append(check('ui log endpoint responds',
                          code == 200 and isinstance(ui_log.get('entries'), list),
                          'HTTP %d %d entries'
                          % (code, len(ui_log.get('entries') or []))))

        # 版面结构：菜单栏 + 底部抽屉。这两样是"桌面版"与"网页"的分界，
        # 少了任何一样都不是回归测试能看出来、而用户一眼就能看出来的那种。
        with open(os.path.join(ui_static, 'index.html'), 'r',
                  encoding='utf-8') as f:
            ui_html = f.read()
        ui_panes = set(re.findall(r'id="dpane-([a-z]+)"', ui_html))
        rows.append(check('ui page has menubar and drawer',
                          ui_html.count('class="menu-btn"') == 3
                          and ui_panes == set(['out', 'log', 'prob'])
                          and 'id="pane-result"' not in ui_html,
                          'menus=3 panes=%s' % ','.join(sorted(ui_panes))))

        # app.js 里每一个 $('#id') 都必须在页面里存在。
        # 这条是补一次真实的翻车：改版面时删掉了右栏的 #job，renderJob 拿
        # null 抛异常 → 整个 render() 中断，中间区和抽屉永远是空的，而页面上
        # 只有一个 6px 红点。静态对账能立刻指出是哪个 id。
        with open(os.path.join(ui_static, 'app.js'), 'r',
                  encoding='utf-8') as f:
            ui_js = f.read()
        ui_js = re.sub(r'/\*.*?\*/', '', ui_js, flags=re.S)
        ui_js = re.sub(r'(?m)^\s*//.*$', '', ui_js)
        ui_ids = set(re.findall(r'id="([A-Za-z0-9_-]+)"', ui_html))
        ui_used = set(re.findall(r"\$\('#([A-Za-z0-9_-]+)'", ui_js))
        ui_dynamic = set(['bye', 'csvbox', 'reveal', 'rowbody'])
        ui_missing = sorted(i for i in ui_used
                            if i not in ui_ids and i not in ui_dynamic
                            and not i.endswith('-'))
        rows.append(check('ui js element ids all exist in page',
                          not ui_missing, ','.join(ui_missing) or 'clean'))

        # 菜单上写 Ctrl+O、实际绑 Alt+O：标注和实现各写一份，谁都不会报错，
        # 只有用户按下去才发现"按不出来"。这条把页面上的 <kbd> 与快捷键表对起来。
        ui_kbds = sorted(set(re.findall(r'<kbd>([^<]+)</kbd>', ui_html)))
        ui_ktab = ' '.join(re.findall(r"\['[^']+', '([^']+)'\]", ui_js))
        ui_lying = [k for k in ui_kbds if k not in ui_ktab]
        rows.append(check('ui menu key hints match shortcut table',
                          bool(ui_kbds) and not ui_lying,
                          ','.join(ui_lying) or '%d hints' % len(ui_kbds)))

        # 下拉框里的选项必须是中文。核心用的是英文 id（配方身份哈希不能动），
        # 显示名在 spectra_ui/labels.py 一处给出；漏登记就会露出一个英文选项。
        from spectra_ui import labels as _labels
        from spectra_core import plot_styles as _ps
        _plain = [r.name for r in reg.recipes
                  if not _labels.is_chinese(
                      _labels.recipe(r.name, getattr(r, 'description', '')))]
        _plain += [x['name'] for x in _ps.catalog()
                   if not _labels.is_chinese(
                       _labels.style(x['name'], x.get('description', '')))]
        rows.append(check('ui every catalog entry has a chinese label',
                          not _plain, ','.join(_plain) or 'recipes+styles'))

        # 原生对话框的结构体尺寸：写错字段不会报错，只会"点了没反应"，
        # 所以这里只验尺寸，不真弹窗口（自检不能打扰用户）。
        try:
            from spectra_ui import winpick as _wp
            _wp._check_sizes()
            rows.append(check('ui native dialog struct layout matches SDK',
                              True, 'OPENFILENAMEW=%d' % ctypes.sizeof(
                                  _wp._OPENFILENAMEW)))
        except Exception as exc:                        # noqa: BLE001
            rows.append(check('ui native dialog struct layout matches SDK',
                              False, '%s: %s' % (type(exc).__name__, exc)))

        ui_srv.shutdown()
        ui_srv.server_close()

        # 桌面版是 pythonw 起的，那里 sys.stdout 是 None。旧代码里一句
        # sys.stdout.flush() 会让进程在开窗之前就死掉，而用户看到的是
        # "双击没反应"、任务管理器里也没有进程。这条判据**强制复现**那个
        # 环境，不依赖真的用 pythonw 启动（重定向过的 pythonw 也有 stdout，
        # 反而测不出来）。
        rc_file = os.path.join(out, 'nostdout_rc.txt')
        if os.path.exists(rc_file):
            os.remove(rc_file)
        snippet = (
            'import sys\n'
            'sys.path.insert(0, %r)\n'
            'sys.stdout = None\n'
            'sys.stderr = None\n'
            'from spectra_ui.__main__ import main\n'
            'rc = main(["--check", "1", "--no-browser", "--root", %r,'
            ' "--out", %r])\n'
            'open(%r, "w").write(str(rc))\n'
            % (ROOT, out, os.path.join(out, 'ui_out2'), rc_file))
        proc = subprocess.run([sys.executable, '-c', snippet], cwd=ROOT,
                              capture_output=True, text=True)
        got = ''
        if os.path.isfile(rc_file):
            with open(rc_file, 'r', encoding='utf-8') as f:
                got = f.read().strip()
        rows.append(check('ui starts with no console (stdout is None)',
                          proc.returncode == 0 and got == '0',
                          'rc=%s pid=%s' % (got or 'n/a', proc.returncode)))

        icon = os.path.join(ui_dir, 'assets', 'app.ico')
        rows.append(check('desktop icon present',
                          os.path.isfile(icon) and os.path.getsize(icon) > 1000,
                          '%d bytes' % (os.path.getsize(icon)
                                        if os.path.isfile(icon) else 0)))
        has_bin = os.path.isdir(os.path.join(ROOT, 'bin'))
        rows.append(check('desktop launcher present',
                          (not has_bin) or os.path.isfile(
                              os.path.join(ROOT, 'bin', 'RUN_APP.bat')),
                          'bin/RUN_APP.bat' if has_bin else 'dev tree (no bin/)'))

        # 启动脚本曾经把 --out 指到 %~dp0..\_ui_out，也就是**程序目录里面**。
        # 绿色包解压到用户目录时看不出问题；一旦装到 Program Files，第一次
        # 运行就会 PermissionError，而用户看到的是"双击没反应"。
        # 开发树里没有 bin/，就看即将打进包的 dist/bin/ 原件。
        bat_path = os.path.join(ROOT, 'bin', 'RUN_APP.bat') if has_bin \
            else os.path.join(ROOT, 'dist', 'bin', 'RUN_APP.bat')
        bat = ''
        if os.path.isfile(bat_path):
            with open(bat_path, 'r', encoding='ascii', errors='replace') as f:
                bat = f.read()
        rows.append(check('desktop launcher writes outside program dir',
                          'LOCALAPPDATA' in bat
                          and '--out "%~dp0..' not in bat,
                          'out -> %%LOCALAPPDATA%%' if 'LOCALAPPDATA' in bat
                          else 'writes into program dir'))

        # 安装入口：包里必须有 install_app.py 与 bin\INSTALL_APP.bat。
        # 少任何一个，用户只能自己在文件夹里翻 RUN_APP.bat——而"装到本机"
        # 这件事的前提是有人把入口放在他找得到的地方。
        inst_py = os.path.join(ROOT, 'install_app.py') if has_bin \
            else os.path.join(ROOT, 'dist', 'install_app.py')
        inst_bat = os.path.join(ROOT, 'bin', 'INSTALL_APP.bat') if has_bin \
            else os.path.join(ROOT, 'dist', 'bin', 'INSTALL_APP.bat')
        rows.append(check('desktop installer present',
                          os.path.isfile(inst_py) and os.path.isfile(inst_bat),
                          '%s + %s' % (os.path.basename(inst_py),
                                       os.path.basename(inst_bat))))
    except Exception as exc:                            # noqa: BLE001
        rows.append(check('ui layer usable', False,
                          '%s: %s' % (type(exc).__name__, exc)))

    plot = os.path.exists(stem + '.png')
    print('[INFO] plot %s' % ('produced' if plot
                              else 'skipped (matplotlib not installed)'))

    ok = all(r['ok'] for r in rows)
    print('-' * 62)
    print('selftest %s (%d checks)' % ('PASSED' if ok else 'FAILED', len(rows)))
    print('[INFO] outputs kept at %s' % out)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
