# -*- coding: utf-8 -*-
"""本机演练：模拟旧安装 → 跑 update_helper → 核对留档/恢复/凭据。"""
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, '_rehearsal')
PY32 = os.path.join(os.path.dirname(HERE), 'py32', 'python.exe')

if os.path.exists(R):
    shutil.rmtree(R)
old = os.path.join(R, 'SpectroConsole')
os.makedirs(os.path.join(old, '现场验证_SR430快照'))
os.makedirs(os.path.join(old, '日志'))
files = {
    'BUILD_INFO.txt': '版本号    : 1.20.0-rc11\ngit 提交  : 62b720e000\n',
    '光学条件.json': '{"exit_slit_manual": "10", "trig_mode": "B"}',
    '暗本底基线.json': '{"mean": 487.5}',
    '暗本底扫描基线.csv': 'wavelength_nm,cps\n400,480\n',
    'gui_prefs.json': '{"geometry": "1280x678"}',
    '操作日志.md': '# 旧业务流水\n',
    '现场验证_SR430快照/spectrum_old.csv': 'wavelength_nm,cps\n500,123\n',
    '日志/daemon_20261106.log': 'old log line\n',
}
for rel, content in files.items():
    p = os.path.join(old, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(content)

pkg = os.path.join(R, 'pkg')
with zipfile.ZipFile(os.path.join(HERE, 'update.zip')) as z:
    z.extractall(pkg)

report = os.path.join(R, 'report.txt')
cmd = [PY32, os.path.join(HERE, 'update_helper.py'),
       '--pkg', pkg, '--target', old, '--archive-parent', R,
       '--report', report, '--skip-busy-check', '--skip-checks']
p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
out = p.stdout.decode('utf-8', 'replace')
print(out)
print('helper rc =', p.returncode)

# 核对
checks = []
new_bi = open(os.path.join(old, 'BUILD_INFO.txt'), encoding='utf-8').read()
checks.append(('新凭据就位', '1.22.0-rc1' in new_bi and '6a7988a' in new_bi))
archives = [d for d in os.listdir(R) if d.startswith('SpectroConsole_old_')]
checks.append(('旧目录留档', len(archives) == 1))
if archives:
    arc = os.path.join(R, archives[0])
    checks.append(('留档里旧凭据还在',
                   '1.20.0-rc11' in open(os.path.join(arc, 'BUILD_INFO.txt'),
                                         encoding='utf-8').read()))
for rel in files:
    if rel == 'BUILD_INFO.txt':
        continue
    checks.append(('恢复 ' + rel, os.path.isfile(os.path.join(old, rel))))
checks.append(('旧数据内容未变',
               open(os.path.join(old, '现场验证_SR430快照/spectrum_old.csv'),
                    encoding='utf-8').read() == files['现场验证_SR430快照/spectrum_old.csv']))
checks.append(('pkg 已移走（不残留）', not os.path.exists(pkg)))
bad = [n for n, c in checks if not c]
for n, c in checks:
    print(('  OK ' if c else '  FAIL ') + n)
print('REHEARSAL', 'PASS' if not bad and p.returncode == 0 else 'FAIL')
shutil.rmtree(R, ignore_errors=True)
sys.exit(0 if not bad and p.returncode == 0 else 1)
