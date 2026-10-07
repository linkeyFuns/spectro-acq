import os
import re
import statistics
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


def client(args, timeout=120):
    r = subprocess.run([PY32, '-u', CLIENT] + args, capture_output=True,
                       text=True, encoding='utf-8', errors='replace',
                       cwd=BASE, timeout=timeout)
    return (r.stdout or '') + (r.stderr or '')


def hv_of(text):
    m = re.search(r'高压=([-\d.]+)', text)
    return float(m.group(1)) if m else None


say('=== ① 升压到 −1000 V ===')
out = client(['hv:-1000'], timeout=60)
for l in out.strip().splitlines()[-3:]:
    say('   ' + l.strip())
time.sleep(6)

out = client(['status'], timeout=40)
hv = hv_of(out)
say('   升压后高压 = %s V' % hv)
if hv is None or abs(hv) < 500:
    say('   !! 升压未生效，中止')
    sys.exit(1)

say('')
say('=== ② 0 位（狭缝全关）计数率监测 ===')
t0 = time.time()
out2 = client(['watch', '36'], timeout=180)
vals = []
for l in out2.strip().splitlines():
    s = l.strip()
    if not s:
        continue
    say('   ' + s)
    mm = re.search(r'计数率\s+(\d+)\s+cps', s)
    if mm:
        vals.append(int(mm.group(1)))

say('')
if vals:
    avg = statistics.mean(vals)
    say('   ★ 0 位读数：平均 %.0f cps   范围 %d ~ %d   点数 %d'
        % (avg, min(vals), max(vals), len(vals)))
    say('')
    say('   对比参考（2026-09-22 18:19，狭缝 25 小格、手电未照时）：基线 4420 ~ 4839 cps')
    if avg < 800:
        say('   ⇒ 关到 0 后计数率大幅下降 ⇒ 狭缝关断有效，'
            '原先的 4600 cps 主要来自**进入单色仪的光**')
    elif avg < 3000:
        say('   ⇒ 关到 0 后计数率明显下降但未归零 ⇒ 有部分漏光，其余为 PMT 暗计数')
    else:
        say('   ⇒ 关到 0 后计数率仍接近原基线 ⇒ **主要不是狭缝透过的光**：'
            '应是 PMT 固有暗计数（R928 多碱、室温本就偏高）+ 鉴别器阈值偏低')
else:
    say('   (没读到样本)')

path = os.path.join(SNAP, 'slit_zero_pos_%s.txt' % time.strftime('%Y%m%d_%H%M'))
with open(path, 'w', encoding='utf-8') as f:
    f.write('\n'.join(lines))
say('')
say('(已存 %s)' % os.path.basename(path))
