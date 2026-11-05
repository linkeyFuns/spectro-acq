# -*- coding: utf-8 -*-
"""
SR430 黄金自检（TEST 输出 → SIGNAL 输入；AUX1 → TRIGGER）

目的：用一个【已知答案】验证 判别器 → 计数 → 分 bin → 累加 → GPIB 读数 整条链。

硬件接线（用户已接好）：
    后面板 TEST   → 前面板 SIGNAL INPUT   （50 MHz NIM，与 BIN CLK 同步）
    后面板 AUX1   → 前面板 TRIGGER        （软件交替 0 / 5 V 产生触发边沿）

期望（手册 Quick Performance Check 原文）：
    BWTH=0(5 ns)、BREC=1(1024 bins)、RSCN=1000
    → 每第 4 个 bin 一个计数，采满 1000 条记录后该 bin ≈ 1000 counts，其余 ≈ 0

本脚本会：
  1) 先做【只读】基线快照并存盘
  2) 先把 SR430 里现有的数据记录读出来存盘（CLRS 会清掉它）
  3) CLRS → 设自检参数 → 回读确认 → SSCN → 用 AUX1 触发 1000 次
  4) 读回数据、判读、存盘
  5) 把参数【恢复】到第 1 步的基线值

用法：python sr430_golden_selftest.py
"""
import ctypes
import datetime
import json
import os
import re
import sys
import time

# ---------------- 路径 ----------------
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAPDIR = os.path.join(BASE, '现场验证_SR430快照')
os.makedirs(SNAPDIR, exist_ok=True)
TS = datetime.datetime.now().strftime('%Y%m%d_%H%M')
REPORT = os.path.join(BASE, '现场验证_SR430黄金自检_%s.txt' % TS)
_out = []


def w(msg=''):
    print(msg, flush=True)
    _out.append(msg)


# ---------------- GPIB ----------------
gpib = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
    getattr(gpib, fn).restype = ctypes.c_int
gpib.ibdev.argtypes = [ctypes.c_int] * 6
gpib.ibdev.restype = ctypes.c_int
gpib.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
gpib.ibwrt.restype = ctypes.c_int
gpib.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
gpib.ibrd.restype = ctypes.c_int

ERR = 0x8000
T1S, T10S = 11, 13
PAD = 8
ud = gpib.ibdev(0, PAD, 0, T1S, 1, 0)


def wrt(cmd):
    """只写（设置类命令无响应）"""
    return not (gpib.ibwrt(ud, cmd.encode('ascii'), len(cmd)) & ERR)


def qry(cmd, timeout=T1S):
    gpib.ibtmo(ud, timeout)
    if gpib.ibwrt(ud, cmd.encode('ascii'), len(cmd)) & ERR:
        gpib.ibtmo(ud, T1S)
        return None
    buf = ctypes.create_string_buffer(4096)
    r = gpib.ibrd(ud, buf, 4095)
    gpib.ibtmo(ud, T1S)
    if r & ERR:
        return None
    return buf.value.decode('latin1').strip()


def num(cmd, default=None):
    v = qry(cmd)
    if v is None:
        return default
    try:
        return float(v)
    except ValueError:
        return default


BWTH_TBL = {0: '5 ns', 1: '40 ns', 2: '80 ns', 3: '160 ns', 4: '320 ns',
            5: '640 ns', 6: '1.28 us', 7: '2.56 us', 8: '5.12 us',
            9: '10.24 us', 10: '20.48 us', 11: '40.96 us', 12: '81.92 us',
            13: '163.84 us', 14: '327.68 us', 15: '655.36 us',
            16: '1.3107 ms', 17: '2.6214 ms', 18: '5.2429 ms', 19: '10.486 ms'}

SNAP_CMDS = ['*IDN?', 'OUTP?', 'TRLV?', 'TRSL?', 'DCLV?', 'DCSL?', 'AUX1?', 'AUX2?',
             'BCLK?', 'BWTH?', 'BREC?', 'RSCN?', 'BOFF?', 'ACMD?', 'TCNT?', 'PTOG?',
             '*STB?', '*ESR?', 'MCSS?', 'ERRS?']

GOLDEN = {'TRLV': '0.5', 'TRSL': '0', 'DCLV': '-0.300', 'DCSL': '1',
          'BCLK': '0', 'BWTH': '0', 'BREC': '1', 'RSCN': '1000',
          'BOFF': '0', 'ACMD': '0'}
RESTORE_KEYS = ['TRLV', 'TRSL', 'DCLV', 'DCSL', 'AUX1', 'AUX2',
                'BCLK', 'BWTH', 'BREC', 'RSCN', 'BOFF', 'ACMD', 'TCNT', 'PTOG']

N_REC = 1000          # 触发次数
NBINS = 1024          # BREC=1 → 1024 bins
# AUX 输出的建立/复位时间是瓶颈（实测：3ms→21% 被接受，30ms→96%，100ms→158%）
# 30 ms 是"每周期恰好约 1 次触发"的稳点；触发总会有丢失，所以判据一律以 SCAN? 为准
SAFE_GAP = 0.030


# ---------------- 数据读取 ----------------
def read_record(nbins):
    """BINA? 整条读取：逗号分隔，最后一个数据点后跟换行。"""
    gpib.ibtmo(ud, T10S)
    if gpib.ibwrt(ud, b'BINA?', 5) & ERR:
        gpib.ibtmo(ud, T1S)
        return None
    chunks = []
    commas = 0
    buf = ctypes.create_string_buffer(8192)
    for _ in range(60):
        r = gpib.ibrd(ud, buf, 8191)
        if r & ERR:
            break
        n = gpib.ThreadIbcntl()
        if n <= 0:
            break
        s = buf.raw[:n].decode('latin1')
        chunks.append(s)
        commas += s.count(',')
        if commas >= nbins - 1:
            break
    gpib.ibtmo(ud, T1S)
    text = ''.join(chunks)
    vals = []
    for tok in re.split(r'[,\r\n]+', text):
        tok = tok.strip()
        if not tok:
            continue
        try:
            vals.append(int(round(float(tok))))
        except ValueError:
            pass
    return vals


# ================= 主流程 =================
w('=' * 76)
w(' SR430 黄金自检  (TEST→SIGNAL,  AUX1→TRIGGER)')
w(' 时间: %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
w('=' * 76)
w()

idn = qry('*IDN?')
w('[0] 设备识别        : %s' % idn)
if not idn:
    w('    ✗ 无响应 —— 检查 SR430 电源 / GPIB 线 / 是否被别的程序占用')
    open(REPORT, 'w', encoding='utf-8').write('\n'.join(_out))
    sys.exit(1)

errs0 = num('ERRS?', -1)
w('    初始 ERRS?      : %s' % errs0)

# ---------- 1. 只读基线快照 ----------
w()
w('--- 1. 只读基线快照 ---')
baseline = {}
for c in SNAP_CMDS:
    baseline[c] = qry(c)
    extra = ''
    if c == 'BWTH?' and baseline[c]:
        try:
            extra = '  (%s)' % BWTH_TBL.get(int(float(baseline[c])), '?')
        except ValueError:
            pass
    if c == 'BREC?' and baseline[c]:
        try:
            extra = '  (%d bins)' % (int(float(baseline[c])) * 1024)
        except ValueError:
            pass
    w('    %-8s = %-14s%s' % (c, baseline[c], extra))
bpath = os.path.join(SNAPDIR, 'golden_baseline_%s.json' % TS)
json.dump(baseline, open(bpath, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
w('    已存: %s' % bpath)

# ---------- 2. 抢救现有数据 ----------
w()
w('--- 2. 读取现有数据记录（CLRS 会清掉它）---')
pre = read_record(NBINS)
if pre:
    pre_path = os.path.join(SNAPDIR, 'golden_pre_data_%s.csv' % TS)
    with open(pre_path, 'w', encoding='utf-8') as f:
        f.write('bin,count\n')
        for i, v in enumerate(pre):
            f.write('%d,%d\n' % (i, v))
    nz = sum(1 for v in pre if v)
    w('    读到 %d 个 bin，非零 %d 个，总计数 %d' % (len(pre), nz, sum(pre)))
    w('    已存: %s' % pre_path)
else:
    w('    (未读到数据)')

# ---------- 3. 设自检参数 ----------
w()
w('--- 3. 设置黄金自检参数 ---')
wrt('*CLS')          # 清掉历史错误位，保证判据④是新产生的
time.sleep(0.2)
if not wrt('CLRS'):
    w('    ✗ CLRS 失败')
wrt('OUTP 1')
for k, v in GOLDEN.items():
    ok = wrt('%s %s' % (k, v))
    w('    %-5s %-8s  %s' % (k, v, 'ok' if ok else '✗ 写失败'))

w()
w('    回读确认:')
verify_ok = True
for k, v in GOLDEN.items():
    got = num('%s?' % k)
    want = float(v)
    ok = (got is not None and abs(got - want) < 1e-6)
    if not ok:
        verify_ok = False
    w('      %-5s 期望 %-8s 实读 %-10s %s' % (k, v, got, 'OK' if ok else '★ 不符'))
if not verify_ok:
    w()
    w('    ★ 有参数没设进去，中止（先排查再重跑）')
    open(REPORT, 'w', encoding='utf-8').write('\n'.join(_out))
    sys.exit(1)

# ---------- 4. 采集 ----------
w()
w('--- 4. 采集：AUX1 交替 0/5 V 触发 %d 次 ---' % N_REC)
wrt('AUX1 0')
time.sleep(0.2)
wrt('CLRS')
time.sleep(0.2)
wrt('SSCN')
time.sleep(0.3)

t0 = time.time()
last_scan = None
for i in range(N_REC):
    wrt('AUX1 0')
    time.sleep(SAFE_GAP)
    wrt('AUX1 5')
    time.sleep(SAFE_GAP)
    if (i + 1) % 50 == 0:
        sc = num('SCAN?', -1)
        w('    触发 %4d 次  ->  SCAN? = %-8s (%.1f s)' % (i + 1, sc, time.time() - t0))
        last_scan = sc
        if i + 1 >= 100 and (sc is None or sc <= 0):
            w()
            w('    ★★ 触发 100 次后已累加记录数仍为 %s —— 触发没进去，提前中止' % sc)
            w('        AUX1? = %s   TRLV? = %s   TRSL? = %s   ERRS? = %s   MCSS? = %s'
              % (qry('AUX1?'), qry('TRLV?'), qry('TRSL?'), qry('ERRS?'), qry('MCSS?')))
            w('        请检查：AUX1(后面板) → TRIGGER(前面板) 这根线是否接对')
            break
wrt('AUX1 0')

w()
w('    稳定数据：PAUS 后读回')
wrt('PAUS')
time.sleep(0.8)
w('    SCAN? = %s   累计耗时 %.1f s'
  % (num('SCAN?'), time.time() - t0))

# ---------- 5. 读回与判读 ----------
w()
w('--- 5. 读回数据并判读 ---')
data = read_record(NBINS)
if not data:
    w('    ✗ 未能读回数据')
    open(REPORT, 'w', encoding='utf-8').write('\n'.join(_out))
    sys.exit(1)
w('    读到 %d 个 bin' % len(data))

n = len(data)
nrec = num('SCAN?', -1)
nrec = int(nrec) if nrec and nrec > 0 else 0
w('    实际累加记录数 SCAN? = %d' % nrec)

# --- 判据 1：梳状周期必须是 4 ---
mx = max(data) if data else 0
peaks = [i for i, v in enumerate(data) if v >= 0.5 * mx and v > 0]
gaps = [peaks[k + 1] - peaks[k] for k in range(len(peaks) - 1)]
from collections import Counter
gapcnt = Counter(gaps)
gap_mode = gapcnt.most_common(1)[0][0] if gapcnt else 0
mean_peak = (sum(data[i] for i in peaks) / len(peaks)) if peaks else 0

# --- 判据 2：总计数 ~= 记录数 x 256（256 = 5.12us 窗 / 20ns 周期）---
total = sum(data)
expect_total = nrec * 256

# --- 判据 3：错误状态 ---
# 手册 p.94 ERROR STATUS BYTE: bit6=Rate Error(触发到来时上条记录还在采集/累加)
# 用 AUX 软触发时必然偶发（AUX 建立过程会产生额外阈值穿越），属预期；其余位必须为 0
errs = num('ERRS?', -1)
errs_i = int(errs) if errs is not None else -1
ERR_BITS = {0: 'Plot Error', 1: 'Print Error', 2: 'Memory Error', 3: 'Disk Error',
            4: 'Unused', 5: 'Clock Unlock', 6: 'Rate Error(触发过快)', 7: 'Overflow'}
set_bits = [ERR_BITS[b] for b in range(8) if errs_i >= 0 and (errs_i >> b) & 1]
unexpected = [ERR_BITS[b] for b in range(8)
              if b != 6 and errs_i >= 0 and (errs_i >> b) & 1]

w()
w('    峰个数 = %d   峰间距众数 = %d (应为 4)   峰高均值 = %.1f' % (len(peaks), gap_mode, mean_peak))
w('    总计数 = %d   理论 = 记录数 %d x 256 = %d' % (total, nrec, expect_total))

r1 = (gap_mode == 4)
r2 = (nrec > 0 and 0.85 <= mean_peak / nrec <= 1.15)
r3 = (expect_total > 0 and 0.85 <= total / expect_total <= 1.15)
r4 = (errs_i >= 0 and not unexpected)

w()
w('    ---- 判据 ----')
w('      ① 梳状周期 = 4                        : %s  (实测 %d)'
  % ('OK' if r1 else '★ 不符', gap_mode))
w('      ② 峰高 / 累加记录数 ~ 1 (0.85~1.15)     : %s  (%.3f)'
  % ('OK' if r2 else '★ 不符', (mean_peak / nrec) if nrec else 0))
w('      ③ 总计数/(记录数x256) ~ 1 (0.85~1.15)   : %s  (%.3f)'
  % ('OK' if r3 else '★ 不符', (total / expect_total) if expect_total else 0))
w('      ④ ERRS? 无意外错误位                   : %s  (ERRS?=%s, 置位: %s)'
  % ('OK' if r4 else '★ 不符', errs_i,
     ', '.join(set_bits) if set_bits else '无'))
if 'Rate Error(触发过快)' in set_bits:
    w('         (含 bit6 Rate Error —— 软触发的固有副作用，属预期，不算失败)')
w()
w('    ================= %s ================='
  % ('PASS · SR430 计数链完好' if (r1 and r2 and r3 and r4) else 'FAIL · 见上面不符项'))
w()
w('    注：峰位会在相邻两个 bin 间摆动（实测 mod4 只出现 2 个相邻余类）——')
w('        手册明确：SYNC/BUSY 相对触发有 2.5 ns 不确定度，记录起点因此有 2.5 ns 抖动，')
w('        在 5 ns 的 bin 下表现为 ±1 bin 的相位摆动。属正常，不算错误。')

# 存数据
dpath = os.path.join(SNAPDIR, 'golden_data_%s.csv' % TS)
with open(dpath, 'w', encoding='utf-8') as f:
    f.write('bin,count\n')
    for i, v in enumerate(data):
        f.write('%d,%d\n' % (i, v))
w('    数据已存: %s' % dpath)

# 前 40 个 bin 打个样，方便肉眼看梳状
w()
w('    前 40 个 bin（看梳状）:')
w('      ' + ' '.join('%d' % v for v in data[:40]))

# ---------- 6. 恢复参数 ----------
w()
w('--- 6. 恢复参数到基线值 ---')
wrt('CLRS')
time.sleep(0.2)
for k in RESTORE_KEYS:
    bv = baseline.get('%s?' % k)
    if bv is None or bv == '':
        continue
    ok = wrt('%s %s' % (k, bv))
    got = num('%s?' % k)
    w('    %-5s 恢复为 %-10s 实读 %-10s %s' % (k, bv, got, 'ok' if ok else '✗'))

w()
w('=' * 76)
w(' 报告已存: %s' % REPORT)
w('=' * 76)

open(REPORT, 'w', encoding='utf-8').write('\n'.join(_out))
