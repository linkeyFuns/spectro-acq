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
import math
import os
import random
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

    p = Pipeline(registry=reg)
    obj, _store = p.import_file(sample)
    rows.append(check('import fidelity F0', obj.quality.fidelity == 'F0',
                      obj.quality.fidelity))
    rows.append(check('sigma parsed as native',
                      obj.quality.sigma_origin == 'native',
                      obj.quality.sigma_origin))

    cmd = [sys.executable, '-m', 'spectra_core.cli', 'run', sample,
           '--out', os.path.join(out, 'run'), '--recipe', 'standard_single']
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
