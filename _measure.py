# -*- coding: utf-8 -*-
"""狭缝阶梯测量通用脚本

先通过常驻服务确认 PMT 高压在工作点（否则测到的 0 无意义），再启动监测 N 秒并统计。

用法：
    python _measure.py <标签> [秒数]
"""
import json
import os
import socket
import statistics
import sys
import time

HOST, PORT = '127.0.0.1', 47653
LABEL = sys.argv[1] if len(sys.argv) > 1 else '测量'
SECS = float(sys.argv[2]) if len(sys.argv) > 2 else 42.0
BASE = os.path.dirname(os.path.abspath(__file__))
SNAP = os.path.join(BASE, '现场验证_SR430快照')
os.makedirs(SNAP, exist_ok=True)

lines = []


def say(s):
    lines.append(s)
    print(s, flush=True)


class Conn:
    def __init__(self):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.s.settimeout(5)
        self.s.connect((HOST, PORT))
        self.s.settimeout(0.5)
        self.buf = bytearray()

    def send(self, cmd):
        self.s.sendall((cmd + '\n').encode('utf-8'))

    def read(self):
        while True:
            i = self.buf.find(b'\n')
            if i >= 0:
                line = bytes(self.buf[:i])
                del self.buf[:i + 1]
                return line.decode('utf-8', 'replace')
            try:
                ch = self.s.recv(4096)
            except socket.timeout:
                return ''
            if not ch:
                return None
            self.buf.extend(ch)

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


try:
    c = Conn()
except OSError as e:
    print('无法连接常驻服务：%r' % e)
    sys.exit(2)

c.send('status')
t0 = time.time()
hv = sr = sham = None
while time.time() - t0 < 8:
    line = c.read()
    if not line:
        continue
    try:
        ev = json.loads(line)
    except ValueError:
        continue
    if ev.get('t') == 'status':
        hv, sr, sham = ev.get('hv'), ev.get('sr430'), ev.get('sham')
        if hv is not None:
            break

say('条件核对：高压 = %s V   SR430 = %s   单色仪 = %s' % (hv, sr, sham))
if hv is None or abs(hv) < 500:
    say('')
    say('!! 高压不在工作点（|hv| < 500 V）→ PMT 无增益，测到的低计数是无意义的，已中止。')
    say('   请先升压到 −1000 V 再测。')
    c.close()
    path = os.path.join(SNAP, 'slit_%s_%s_ABORT.txt'
                        % (LABEL.replace(' ', '_'), time.strftime('%Y%m%d_%H%M')))
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    sys.exit(3)

say('')
say('=== %s（监测 %d 秒）===' % (LABEL, SECS))
c.send('mon:start')
t0 = time.time()
vals = []
while time.time() - t0 < SECS:
    line = c.read()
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

try:
    c.send('mon:stop')
except Exception:
    pass
time.sleep(0.8)
c.close()

say('')
if vals:
    avg = statistics.mean(vals)
    say('   ★ %s：平均 %.0f cps   范围 %d ~ %d   点数 %d'
        % (LABEL, avg, min(vals), max(vals), len(vals)))
else:
    say('   (没读到样本)')

path = os.path.join(SNAP, 'slit_%s_%s.txt'
                    % (LABEL.replace(' ', '_'), time.strftime('%Y%m%d_%H%M')))
with open(path, 'w', encoding='utf-8') as f:
    f.write('\n'.join(lines))
say('(已存 %s)' % os.path.basename(path))
