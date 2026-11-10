# -*- coding: utf-8 -*-
"""
R2 · Remote 控压标定扫描
AUX2 从 0 -> 7 V 步进 0.5 V，每点测计数率（AUX1 触发采集）。
预期曲线重现 Local 平台形状：本底 -> 跳变 -> 平台。
结束停在 6.67 V（预期 ≈ -1000 V 工作点）。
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

BWTH = 16
T_BIN = 1.3107e-3
NBINS = 1024
N_REC = 2                      # 每点 2 条记录
OPEN_S = N_REC * NBINS * T_BIN # ≈ 2.684 s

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


w('=' * 72)
w(' R2 · Remote 控压标定扫描（AUX2 0 -> 7 V）')
w(' 时间: %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
w('=' * 72)

idn = qry('*IDN?')
if not idn:
    w(' ✗ SR430 无响应')
    sys.exit(1)
w(' 设备: %s' % idn)

setup = [('OUTP', '1'), ('BCLK', '0'), ('BWTH', str(BWTH)), ('BREC', '1'),
         ('BOFF', '0'), ('ACMD', '0'), ('DCLV', sp_std.disc_v_str()), ('DCSL', '1'),
         ('TRLV', '%g' % sp_std.TRIG_LEVEL_V), ('TRSL', str(sp_std.TRIG_SLOPE)),
         ('RSCN', str(N_REC)), ('AUX1', '0')]
wrt('*CLS')
wrt('CLRS')
time.sleep(0.2)
for k, v in setup:
    wrt('%s %s' % (k, v))
time.sleep(0.3)
w(' 参数就绪: BWTH %d × %d bins × %d 条 = 每点开门 %.2f s' % (BWTH, NBINS, N_REC, OPEN_S))
w()

TS = datetime.datetime.now().strftime('%Y%m%d_%H%M')
csvp = os.path.join(OUTDIR, 'remote_cal_%s.csv' % TS)
csvf = open(csvp, 'w', encoding='utf-8')
csvf.write('aux2_v,total,cps\n')

w(' %-8s  %-9s  %s' % ('AUX2(V)', 'cps', '备注'))
w(' ' + '-' * 56)

points = [round(0.5 * i, 1) for i in range(15)]   # 0.0 ... 7.0
prev_cps = None
jump_at = None
try:
    for aux in points:
        wrt('AUX2 %.3f' % aux)
        time.sleep(1.2)                # 电源响应
        # 采 N_REC 条（AUX1 0 → +5 上升沿触发，波形方向与 sp_std.TRIG_SLOPE 配套）
        wrt('CLRS')
        time.sleep(0.15)
        wrt('SSCN')
        time.sleep(0.3)
        for _ in range(N_REC):
            wrt('AUX1 %g' % sp_std.TRIG_PULSE_PRE)
            time.sleep(0.05)
            wrt('AUX1 %g' % sp_std.TRIG_PULSE_POST)
            time.sleep(REC_WINDOW := NBINS * T_BIN + 0.5)
        wrt('PAUS')
        time.sleep(0.2)
        res = read_record(NBINS)
        drain_gpib()
        if not res or not res[1] or len(res[0]) != NBINS:
            w(' %-8.1f  ✗ 读数失败（本轮跳过）' % aux)
            continue
        tot = sum(res[0])
        cps = tot / (N_REC * NBINS * T_BIN)
        flag = ''
        if prev_cps is not None and cps > prev_cps * 5 and cps > 500:
            flag = '★ 跳变！'
            jump_at = aux
        elif cps > 1e5:
            flag = '★★★ 暴涨！AUX2 0！'
        w(' %-8.1f  %-9.1f  %s' % (aux, cps, flag))
        csvf.write('%.2f,%d,%.1f\n' % (aux, tot, cps))
        csvf.flush()
        prev_cps = cps
    # 停在工作点 6.67 V（预期 ≈ -1000 V）
    wrt('AUX2 6.670')
    time.sleep(1.0)
    w()
    w(' 已停在工作点 AUX2 = 6.67 V（请读面板显示并报我）')
except KeyboardInterrupt:
    w(' （中断）')
    wrt('AUX2 0')
finally:
    csvf.close()

w()
if jump_at is not None:
    w(' 跳变发生在 AUX2 = %.1f V' % jump_at)
    w(' 若跳变对应 PMT 阈值电压（平台曲线起点），可反推标定系数')
w(' 数据: %s' % csvp)
w('=' * 72)
