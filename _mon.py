import json
import os
import socket
import statistics
import sys
import time

HOST, PORT = '127.0.0.1', 47653
SECS = float(sys.argv[1]) if len(sys.argv) > 1 else 40.0
LABEL = sys.argv[2] if len(sys.argv) > 2 else '测量'
BASE = os.path.dirname(os.path.abspath(__file__))
SNAP = os.path.join(BASE, '现场验证_SR430快照')
os.makedirs(SNAP, exist_ok=True)

lines = []


def say(s):
    lines.append(s)
    print(s, flush=True)


try:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect((HOST, PORT))
    s.settimeout(0.5)
except OSError as e:
    print('无法连接常驻服务：%r' % e)
    sys.exit(2)

buf = bytearray()


def send(cmd):
    s.sendall((cmd + '\n').encode('utf-8'))


def read_line():
    while True:
        i = buf.find(b'\n')
        if i >= 0:
            line = bytes(buf[:i])
            del buf[:i + 1]
            return line.decode('utf-8', 'replace')
        try:
            ch = s.recv(4096)
        except socket.timeout:
            return ''
        if not ch:
            return None
        buf.extend(ch)


send('mon:start')
say('=== %s（%d 秒监测）===' % (LABEL, SECS))
t0 = time.time()
vals = []
while time.time() - t0 < SECS:
    line = read_line()
    if line is None:
        say('(与服务断开)')
        break
    if not line:
        continue
    try:
        ev = json.loads(line)
    except ValueError:
        continue
    t = ev.get('t')
    if t == 'sample':
        cps = ev.get('cps', 0)
        vals.append(cps)
        say('   %5.1fs  %.0f cps' % (time.time() - t0, cps))
    elif t == 'issue':
        say('   ⚠ %s' % ev.get('msg', ''))
    elif t == 'baseline':
        say('   (服务返回了基线事件)')

try:
    send('mon:stop')
except Exception:
    pass
time.sleep(0.8)
try:
    s.close()
except Exception:
    pass

say('')
if vals:
    avg = statistics.mean(vals)
    say('   ★ %s：平均 %.0f cps   范围 %d ~ %d   点数 %d'
        % (LABEL, avg, min(vals), max(vals), len(vals)))
else:
    say('   (没读到样本)')

path = os.path.join(SNAP, 'mon_%s_%s.txt'
                    % (LABEL.replace(' ', '_'), time.strftime('%Y%m%d_%H%M')))
with open(path, 'w', encoding='utf-8') as f:
    f.write('\n'.join(lines))
say('(已存 %s)' % os.path.basename(path))
