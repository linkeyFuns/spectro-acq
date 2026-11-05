# -*- coding: utf-8 -*-
"""
摸清 AUX1 触发方式的【接受率】与【驻留时间】的关系。

做法：对每组驻留时间，清空 → 开始 → 发 100 个触发周期 → 读 SCAN? 看被接受几个。
同时抽查 AUX1? 确认电平命令确实生效（排除"命令被丢"）。

会临时改参数，结束时恢复。
"""
import ctypes
import json
import os
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAPDIR = os.path.join(BASE, '现场验证_SR430快照')
BASELINE = os.path.join(SNAPDIR, 'golden_baseline_20260921_1048.json')

g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
    getattr(g, fn).restype = ctypes.c_int
g.ibdev.argtypes = [ctypes.c_int] * 6
g.ibdev.restype = ctypes.c_int
g.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibwrt.restype = ctypes.c_int
g.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibrd.restype = ctypes.c_int

ERR = 0x8000
ud = g.ibdev(0, 8, 0, 11, 1, 0)


def wrt(c):
    return not (g.ibwrt(ud, c.encode('ascii'), len(c)) & ERR)


def qry(c):
    if g.ibwrt(ud, c.encode('ascii'), len(c)) & ERR:
        return None
    b = ctypes.create_string_buffer(1024)
    if g.ibrd(ud, b, 1023) & ERR:
        return None
    return b.value.decode('latin1').strip()


def num(c, d=None):
    v = qry(c)
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


print('=' * 74)
print(' AUX1 触发接受率 vs 驻留时间')
print('=' * 74)
print(' 设备:', qry('*IDN?'))
print()

# --- 设基线参数 ---
for k, v in [('OUTP', '1'), ('TRLV', '0.5'), ('TRSL', '0'), ('DCLV', '-0.300'),
             ('DCSL', '1'), ('BCLK', '0'), ('BWTH', '0'), ('BREC', '1'),
             ('BOFF', '0'), ('ACMD', '0')]:
    wrt('%s %s' % (k, v))
wrt('RSCN 0')          # free run：不因攒满而停，方便数接受率
time.sleep(0.3)
print(' 参数: TRLV=%s TRSL=%s DCLV=%s BWTH=%s BREC=%s RSCN=%s'
      % (qry('TRLV?'), qry('TRSL?'), qry('DCLV?'), qry('BWTH?'),
         qry('BREC?'), qry('RSCN?')))
print()
print(' 先确认 AUX1 命令确实生效（连发 5 次，每次读回）：')
wrt('AUX1 0')
time.sleep(0.3)
for i in range(5):
    wrt('AUX1 5')
    time.sleep(0.2)
    print('   第%d次 设 AUX1 5 -> 读回 %s' % (i + 1, qry('AUX1?')))
    wrt('AUX1 0')
    time.sleep(0.2)
    print('          设 AUX1 0 -> 读回 %s' % qry('AUX1?'))
print()

CYCLES = 100
results = []
for dwell in (0.003, 0.03, 0.1):
    wrt('AUX1 0')
    time.sleep(0.3)
    wrt('CLRS')
    time.sleep(0.3)
    wrt('SSCN')
    time.sleep(0.3)
    t0 = time.time()
    for i in range(CYCLES):
        wrt('AUX1 0')
        time.sleep(dwell)
        wrt('AUX1 5')
        time.sleep(dwell)
    dt = time.time() - t0
    sc = num('SCAN?', -1)
    wrt('PAUS')
    time.sleep(0.2)
    acc = int(sc) if sc and sc > 0 else 0
    rate = acc / CYCLES
    results.append((dwell, acc, rate, dt))
    print(' 驻留 %5.0f ms/半周期 : 发 %d 次触发, 被接受 %3d 条 (%.1f%%), 耗时 %.1f s'
          % (dwell * 1000, CYCLES, acc, rate * 100, dt))

print()
print(' 结论：')
best = max(results, key=lambda r: r[2])
print('   最高接受率 %.1f%% （驻留 %.0f ms）' % (best[2] * 100, best[0] * 1000))
if results[-1][2] > results[0][2] * 1.5:
    print('   → 接受率随驻留时间显著上升 = AUX 输出需要更长的建立/复位时间')
else:
    print('   → 接受率对驻留时间不敏感 = 限制来自 SR430 自身的触发再武装，而非 AUX 建立时间')

# --- 恢复基线 ---
print()
print('--- 恢复参数 ---')
try:
    bl = json.load(open(BASELINE, encoding='utf-8'))
except Exception:
    bl = {}
wrt('CLRS')
time.sleep(0.2)
for k in ['TRLV', 'TRSL', 'DCLV', 'DCSL', 'AUX1', 'AUX2', 'BCLK', 'BWTH',
          'BREC', 'RSCN', 'BOFF', 'ACMD', 'TCNT', 'PTOG']:
    v = bl.get(k + '?')
    if v in (None, ''):
        continue
    wrt('%s %s' % (k, v))
wrt('PAUS')
time.sleep(0.2)
for k in ['TRLV', 'TRSL', 'DCLV', 'DCSL', 'AUX1', 'BWTH', 'BREC', 'RSCN']:
    print('   %-5s = %s' % (k, qry(k + '?')))
print()
print(' 完成。')
