# -*- coding: utf-8 -*-
"""S4 回退演练：证明"去掉一层，契约仍成立"不是口号。

四步回退（对应《P1 选型评估》§5.2），每步都用**真实数据**跑同一条配方，
拿产出的数值表逐字节对账：

  L0 基线      平台环境（numpy/scipy/matplotlib 齐备）
  L1 去界面    屏蔽 tkinter —— P1 无界面，核心不得依赖任何 GUI 工具包
  L2 去出图    屏蔽 matplotlib —— 表与报告照常，图跳过且报告写明原因
  L3 去数值库  屏蔽 numpy/scipy —— 核心本就是标准库，数值必须逐字节不变
  L4 去索引    屏蔽 sqlite3 —— 核心无嵌入式索引，PoC-3 的库不属产品路径

判据（不合并成一句"通过"）：
  A1 每一级 CLI 退出码 0
  A2 L1/L3/L4 的 curves.csv 与 peaks.csv 与 L0 **逐字节一致**
  A3 L2 的表与 L0 一致，且不出 png、报告含"未安装 matplotlib"
  A4 核心源码无 GUI 依赖（静态扫描 + 运行时 sys.modules 都不含 tkinter/Qt/wx）
  A5 全程原始文件 SHA256 不变
"""
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
WORKSPACE = os.path.dirname(PLATFORM)
PY = os.path.join(PLATFORM, 'env', 'Scripts', 'python.exe')
LAUNCH = os.path.join(HERE, '_drill_launch.py')
OUT = os.path.join(HERE, '_drill_out')
RAW = os.path.join(WORKSPACE, '_tmp_peak',
                   '新旧Al靶光谱对比1_原始备份_20261112.xlsx')
RESULT = os.path.join(HERE, 's4_result.json')
RECIPE = 'standard_single'

LEVELS = [
    ('L0', 'baseline', []),
    ('L1', 'no-gui', ['tkinter', 'PyQt5', 'PySide6', 'wx']),
    ('L2', 'no-matplotlib', ['matplotlib']),
    ('L3', 'no-numpy', ['numpy', 'scipy']),
    ('L4', 'no-sqlite', ['sqlite3']),
]


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


def run_level(code, block, outdir):
    args = ['run', RAW, '--out', outdir, '--recipe', RECIPE,
            '--measure', 'target_1']
    cmd = [PY, LAUNCH, ','.join(block), '--'] + args if block else \
        [PY, '-m', 'spectra_core.cli'] + args
    proc = subprocess.run(cmd, cwd=PLATFORM, capture_output=True, text=True,
                          encoding='utf-8', errors='replace')
    stem = os.path.join(outdir, os.path.splitext(os.path.basename(RAW))[0])
    files = {}
    for ext in ('.curves.csv', '.peaks.csv', '.report.md', '.png'):
        p = stem + ext
        files[ext] = {'exists': os.path.exists(p),
                      'sha256': sha(p) if os.path.exists(p) else None}
    report = ''
    if os.path.exists(stem + '.report.md'):
        with open(stem + '.report.md', encoding='utf-8') as f:
            report = f.read()
    return {
        'level': code, 'blocked': block, 'exit': proc.returncode,
        'files': files,
        'plot_note': u'未安装 matplotlib' in report,
        'stdout_tail': (proc.stdout or '').strip().splitlines()[-2:],
        'stderr_tail': (proc.stderr or '').strip().splitlines()[-3:],
    }


def static_gui_scan():
    """核心与适配器源码里不得出现 GUI 工具包导入。"""
    hits = []
    for top in ('spectra_core', 'adapters'):
        base = os.path.join(PLATFORM, top)
        for root, _dirs, names in os.walk(base):
            for name in names:
                if not name.endswith('.py'):
                    continue
                path = os.path.join(root, name)
                with open(path, encoding='utf-8') as f:
                    for i, line in enumerate(f, 1):
                        s = line.strip()
                        if s.startswith(('import ', 'from ')) and any(
                                k in s for k in ('tkinter', 'PyQt', 'PySide', 'wx')):
                            hits.append('%s:%d %s' % (
                                os.path.relpath(path, PLATFORM), i, s))
    return hits


def main():
    if not os.path.exists(PY):
        print('缺少平台环境：%s' % PY)
        return 2
    if not os.path.exists(RAW):
        print('缺少演练数据：%s' % RAW)
        return 2
    os.makedirs(OUT, exist_ok=True)
    raw_before = sha(RAW)

    results = []
    for code, label, block in LEVELS:
        outdir = os.path.join(OUT, code)
        os.makedirs(outdir, exist_ok=True)
        row = run_level(code, block, outdir)
        row['label'] = label
        results.append(row)
        print('[%s] exit=%d png=%s plot_note=%s' % (
            code, row['exit'], row['files']['.png']['exists'],
            row['plot_note']))

    base = results[0]
    checks = []

    def add(name, ok, detail=''):
        checks.append({'check': name, 'ok': bool(ok), 'detail': detail})

    add('A0 基线可用（L0 退出 0 且出图）',
        base['exit'] == 0 and base['files']['.png']['exists'])
    add('A1 每级 CLI 退出码 0',
        all(r['exit'] == 0 for r in results),
        ','.join('%s=%d' % (r['level'], r['exit']) for r in results))
    for r in results[1:]:
        same = all(r['files'][e]['sha256'] == base['files'][e]['sha256']
                   for e in ('.curves.csv', '.peaks.csv'))
        add('A2 %s 表与基线逐字节一致' % r['level'], same)
        if r['level'] in ('L2', 'L3'):
            # 没 matplotlib 就不出图；没 numpy 时 matplotlib 自己也起不来
            add('A3 %s 不出图且报告写明原因' % r['level'],
                not r['files']['.png']['exists'] and r['plot_note'])
    hits = static_gui_scan()
    add('A4 核心无 GUI 依赖（静态扫描）', not hits, ';'.join(hits)[:200])
    add('A5 原始文件哈希不变', sha(RAW) == raw_before, sha(RAW)[:16])

    ok = all(c['ok'] for c in checks)
    payload = {
        'drill': 'S4 rollback',
        'when': __import__('time').strftime('%Y-%m-%d %H:%M:%S'),
        'input': os.path.basename(RAW),
        'recipe': RECIPE,
        'levels': results,
        'checks': checks,
        'all_passed': ok,
    }
    with open(RESULT, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print('-' * 60)
    for c in checks:
        print('%-6s %s %s' % ('PASS' if c['ok'] else 'FAIL', c['check'],
                              c['detail']))
    print('all_passed = %s' % ok)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
