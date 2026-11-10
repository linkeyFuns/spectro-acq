# -*- coding: utf-8 -*-
"""
鉴别器阈值扫描（固定 PMT 高压 −1000 V 不动，只改 SR430 的 DCLV）

目的：找"计数率 vs 阈值"曲线的肩膀 ——
  · 低阈值段：噪声主导，计数率高
  · 阈值升高 → 计数率下降
  · 信号脉冲幅度所在处 → 曲线出现拐点/肩膀
  · 最佳阈值 = 高于噪声底、仍在信号脉冲高度分布内（手册 Plateauing 章节）

安全：不碰高压；全程遮光由人保证；结束自动还原标准配置（DCLV 回 sp_std.DISC_V）。

用法： python sr430_threshold_scan.py
"""
import ctypes
import datetime
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_std  # noqa: E402  标准配置单源

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTDIR = os.path.join(BASE, '现场验证_SR430快照')
os.makedirs(OUTDIR, exist_ok=True)

BWTH = 14                      # 14 -> 327.68 µs/bin
T_BIN = 327.68e-6
NBINS = 1024
N_REC = 8                      # 每点 8 条记录
OPEN_S = N_REC * NBINS * T_BIN # 每点开门 ≈ 2.684 s

THRESHOLDS = ['-0.002', '-0.004', '-0.006', '-0.008', '-0.010', '-0.015',
              '-0.020', '-0.030', '-0.050', '-0.100', '-0.200', '-0.300']

STD = {'TRLV': '%g' % sp_std.TRIG_LEVEL_V, 'TRSL': str(sp_std.TRIG_SLOPE),
       'DCLV': sp_std.disc_v_str(), 'DCSL': str(sp_std.DISC_SLOPE),
       'AUX1': '0', 'AUX2': '0', 'BCLK': '0', 'BWTH': '6', 'BREC': '1',
       'RSCN': '1000', 'BOFF': '0', 'ACMD': '0'}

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
T1S, T10S = 11, 13
ud = g.ibdev(0, 8, 0, T1S, 1, 0)


def w(m=''):
    print(m, flush=True)


def wrt(c):
    return not (g.ibwrt(ud, c.encode('ascii'), len(c)) & ERR)


def qry(c, timeout=T1S):
    g.ibtmo(ud, timeout)
    if g.ibwrt(ud, c.encode('ascii'), len(c)) & ERR:
        g.ibtmo(ud, T1S)
        return None
    b = ctypes.create_string_buffer(2048)
    r = g.ibrd(ud, b, 2047)
    g.ibtmo(ud, T1S)
    if r & ERR:
        return None
    return b.value.decode('latin1').strip()


def read_record(nbins):
    g.ibtmo(ud, T10S)
    if g.ibwrt(ud, b'BINA?', 5) & ERR:
        g.ibtmo(ud, T1S)
        return None
    chunks, complete = [], False
    buf = ctypes.create_string_buffer(8192)
    for _ in range(60):
        r = g.ibrd(ud, buf, 8191)
        if r & ERR:
            break
        n = g.ThreadIbcntl()
        if n <= 0:
            break
        s = buf.raw[:n].decode('latin1')
        chunks.append(s)
        if '\n' in s:
            complete = True
            break
    g.ibtmo(ud, T1S)
    vals = []
    for tok in re.split(r'[,\r\n]+', ''.join(chunks)):
        tok = tok.strip()
        if tok:
            try:
                vals.append(int(round(float(tok))))
            except ValueError:
                pass
    return vals, complete


def drain_gpib():
    g.ibtmo(ud, 8)
    buf = ctypes.create_string_buffer(8192)
    for _ in range(10):
        r = g.ibrd(ud, buf, 8191)
        if (r & ERR) or g.ThreadIbcntl() <= 0:
            break
    g.ibtmo(ud, T1S)


def measure_one(dclv):
    """设一个阈值，采 N_REC 条，返回 (total, complete)"""
    wrt('PAUS')
    time.sleep(0.1)
    wrt('DCLV %s' % dclv)
    time.sleep(0.2)
    got = qry('DCLV?')
    if got is None or abs(float(got) - float(dclv)) > 1e-6:
        w('      ★ DCLV 设定失败：期望 %s 实读 %s' % (dclv, got))
        return None
    wrt('CLRS')
    time.sleep(0.15)
    wrt('SSCN')
    time.sleep(0.3)
    for _ in range(N_REC):
        # 波形方向与 sp_std.TRIG_SLOPE 配套（2026-11-10 起 = 0→+5 上升沿）
        wrt('AUX1 %g' % sp_std.TRIG_PULSE_PRE)
        time.sleep(0.05)
        wrt('AUX1 %g' % sp_std.TRIG_PULSE_POST)
        time.sleep(max(REC_WINDOW_FACTOR, 0.35))   # > T_busy
    time.sleep(0.3)
    wrt('PAUS')
    time.sleep(0.2)
    res = read_record(NBINS)
    drain_gpib()
    return res


REC_WINDOW_FACTOR = NBINS * T_BIN   # 单条开门时间，作触发间隔下限

w('=' * 74)
w(' 鉴别器阈值扫描（DCLV）   HV 固定 -1000V 不动')
w(' 时间: %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
w('=' * 74)
w()
w(' 【提醒】全程遮光保持；高压不动；脚本只改 DCLV，结束自动还原 %s'
  % sp_std.disc_v_str())
w()

idn = qry('*IDN?')
if not idn:
    w(' ✗ SR430 无响应')
    sys.exit(1)
w(' 设备: %s' % idn)

# 基础参数（DCLV 由循环逐点设）
base_setup = [('OUTP', '1'), ('BCLK', '0'), ('BWTH', str(BWTH)), ('BREC', '1'),
              ('BOFF', '0'), ('ACMD', '0'), ('DCSL', '1'),
              ('TRLV', '%g' % sp_std.TRIG_LEVEL_V),
              ('TRSL', str(sp_std.TRIG_SLOPE)), ('RSCN', str(N_REC)), ('AUX1', '0'),
              ('DCLV', THRESHOLDS[0])]
wrt('*CLS')
wrt('CLRS')
time.sleep(0.2)
for k, v in base_setup:
    wrt('%s %s' % (k, v))
time.sleep(0.3)
w()
w(' 参数: BWTH %d(%.1f µs/bin) × %d bins × %d 条 = 每点开门 %.2f s'
  % (BWTH, T_BIN * 1e6, NBINS, N_REC, OPEN_S))
w()

TS = datetime.datetime.now().strftime('%Y%m%d_%H%M')
csvp = os.path.join(OUTDIR, 'dclv_scan_%s.csv' % TS)
csvf = open(csvp, 'w', encoding='utf-8')
csvf.write('dclv_v,total,cps,complete\n')

results = []
w(' %-10s  %-10s  %-10s  %s' % ('DCLV(V)', '总计数', 'cps', '备注'))
w(' ' + '-' * 60)
for dclv in THRESHOLDS:
    res = measure_one(dclv)
    if not res or not res[1] or len(res[0]) != NBINS:
        # 重试一次
        drain_gpib()
        res = measure_one(dclv)
    if not res or not res[1] or len(res[0]) != NBINS:
        w(' %-10s  ✗ 读数失败，跳过' % dclv)
        continue
    data = res[0]
    tot = sum(data)
    cps = tot / OPEN_S
    results.append((float(dclv), cps, tot))
    csvf.write('%s,%d,%.1f,%s\n' % (dclv, tot, cps, res[1]))
    csvf.flush()
    w(' %-10s  %-10d  %-10.1f  %s' % (dclv, tot, cps, ''))
wrt('DCLV %s' % sp_std.disc_v_str())

w()
w(' --- 还原标准配置 ---')
wrt('PAUS')
time.sleep(0.1)
wrt('*CLS')
wrt('CLRS')
time.sleep(0.2)
for k, v in STD.items():
    wrt('%s %s' % (k, v))
time.sleep(0.3)
for k in ('DCLV', 'BWTH', 'RSCN', 'AUX1'):
    w('    %-5s = %s' % (k, qry(k + '?')))
csvf.close()

w()
w(' === 判读指引 ===')
w('  · 曲线高位平坦段 = 噪声+信号全收（阈值低于噪声底）')
w('  · 开始骤降的位置 ≈ 噪声脉冲幅度的上沿')
w('  · 骤降后若出现"缓慢下降的台阶" = 单光子脉冲幅度分布所在')
w('  · 最佳阈值 = 台阶的上沿（压掉噪声、保住信号）')
w('  · 若一路陡降无台阶 -> 单光子脉冲幅度低于阈值范围，需前置放大器')
w(' 数据: %s' % csvp)
w('=' * 74)
