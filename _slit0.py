import os
import re
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
PY32 = os.path.join(BASE, 'py32', 'python.exe')
CLIENT = os.path.join(BASE, 'py32', 'sp_client.py')
SNAP = os.path.join(BASE, '现场验证_SR430快照')
os.makedirs(SNAP, exist_ok=True)

lines = []


def say(s):
    lines.append(s)
    print(s, flush=True)


def client(args, timeout=90):
    r = subprocess.run([PY32, '-u', CLIENT] + args, capture_output=True,
                       text=True, encoding='utf-8', errors='replace',
                       cwd=BASE, timeout=timeout)
    return (r.stdout or '') + (r.stderr or '')


say('=== ① 仪器状态 ===')
out = client(['status'], timeout=40)
for l in out.strip().splitlines():
    say('   ' + l.strip())

m = re.search(r'高压=([-\d.]+)', out)
hv = float(m.group(1)) if m else None
say('   解析：高压 = %s V' % (hv,))
m2 = re.search(r'SR430=(\w+)\s+单色仪=(\w+)', out)
sr, sham = (m2.group(1), m2.group(2)) if m2 else ('?', '?')
say('   SR430=%s  单色仪=%s' % (sr, sham))

if hv is None:
    say('')
    say('!! 读不到高压，无法判断 —— 请确认常驻服务在运行')
    sys.exit(0)

if abs(hv) < 500:
    say('')
    say('!! 当前高压只有 %.0f V，PMT 没有增益，测不出光信号。' % hv)
    say('   光路测试需要 PMT 在 −1000 V 工作点。')
else:
    say('')
    say('=== ② 20 秒计数率监测（狭缝当前：0 小格）===')
    t0 = time.time()
    out2 = client(['watch', '20'], timeout=120)
    vals = []
    for l in out2.strip().splitlines():
        s = l.strip()
        if not s:
            continue
        say('   ' + s)
        mm = re.search(r'计数率\s+(\d+)\s+cps', s)
        if mm:
            vals.append(int(mm.group(1)))
    if vals:
        import statistics
        say('')
        say('   小格 0 位置：平均 %.0f cps   范围 %d ~ %d   点数 %d   用时 %.1f s'
            % (statistics.mean(vals), min(vals), max(vals), len(vals),
               time.time() - t0))
    else:
        say('   (没读到样本)')

path = os.path.join(SNAP, 'slit_zero_%s.txt' % time.strftime('%Y%m%d_%H%M'))
with open(path, 'w', encoding='utf-8') as f:
    f.write('\n'.join(lines))
say('')
say('(已存 %s)' % os.path.basename(path))
