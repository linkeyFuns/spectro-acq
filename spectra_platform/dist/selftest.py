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
import hashlib
import json
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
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
