# -*- coding: utf-8 -*-
"""
高压平台曲线 · 实时计数率监测

用途：配合人工缓慢升压（SR-ASZ-0053 HV Adjustment 电位器，Local 模式），
     每 ~4.5 秒输出一次 PMT 计数率，实时看"计数率 vs 高压"曲线找平台。

★ 本机注意（2026-09-21 实测）：
  · 电源是 Remote 模式时电位器无效 —— 升压前先把 Control Switch 拨到 Local
  · 面板显示只是设定回显，不代表实际输出 —— 判读以计数率为准
  · AUX 触发用 0V -> +5V 上升沿，匹配标准配置 TRSL=0（2026-11-10 起）

安全：
  · 全程入射口遮光（光历史效应 + PMT 光损伤）
  · 缓慢小步升压；一旦计数率暴涨（>10^5 cps 量级）立即降回 0
  · 结束先降压归 0 再动线

用法： python sr430_hv_sweep.py [轮数，默认 60]
      Ctrl+C 可随时中断，中断后自动还原参数。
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

BWTH = 16                      # 16 -> 1.3107 ms/bin
T_BIN = 1.3107e-3
NBINS = 1024
REC_WINDOW = NBINS * T_BIN     # 每条记录开门 ≈ 1.342 s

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
    """BINA? 返回科学计数法浮点（14 字符/值），1024 bin≈14337 字节，需连读多次；
    结束判据 = 收到换行。返回 (vals, complete)。"""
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
    """排空 SR430 残留输出。读取失败/不完整时若不排空，残留会拼进下一轮
    （实测症状：下一轮读到 1041/1024 个值 = 残留 17 + 本轮 1024）。"""
    g.ibtmo(ud, 8)                       # 30 ms 短超时
    buf = ctypes.create_string_buffer(8192)
    for _ in range(10):
        r = g.ibrd(ud, buf, 8191)
        if (r & ERR) or g.ThreadIbcntl() <= 0:
            break
    g.ibtmo(ud, T1S)


def restore():
    try:
        wrt('AUX1 0')
        wrt('PAUS')
        time.sleep(0.2)
        wrt('*CLS')
        wrt('CLRS')
        time.sleep(0.2)
        # ★ 不还原 AUX2：Remote 控压模式下 AUX2 就是高压设定值，
        #   监测结束归零会把高压一起砍掉（2026-09-21 实测踩坑）。
        #   要降压请显式发 AUX2 0。
        for k, v in STD.items():
            if k == 'AUX2':
                continue
            wrt('%s %s' % (k, v))
        time.sleep(0.3)
        w('    已还原到标准配置（BWTH 6 / RSCN 1000 / AUX1 0 ...；AUX2 保持不动）')
    except Exception as e:
        w('    ★ 还原时出错：%r' % e)


MAX_ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 60

w('=' * 74)
w(' 高压平台曲线 · 实时计数率监测')
w(' 时间: %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
w('=' * 74)
w()
w(' 【操作提醒】')
w('  1. 确认入射口已遮光（全程保持到结束）')
w('  2. Control Switch 拨到 Local（Remote 模式下电位器无效）')
w('  3. HV Adjustment 从最低开始，小步缓慢升压；每升一档停 5~10 秒')
w('  4. 我每 ~4.5 秒打印一次计数率 —— 你看着它变化，找"升不动了"的平台')
w('  5. 任何时刻计数率暴涨 -> 立即把电位器旋回 0')
w()

idn = qry('*IDN?')
if not idn:
    w(' ✗ SR430 无响应')
    sys.exit(1)
w(' 设备: %s' % idn)
w()

# --- 参数（RSCN=1：每触发一次自动采满一条并停止，循环最简）---
setup = [('OUTP', '1'), ('BCLK', '0'), ('BWTH', str(BWTH)), ('BREC', '1'),
         ('BOFF', '0'), ('ACMD', '0'), ('DCLV', sp_std.disc_v_str()),
         ('DCSL', str(sp_std.DISC_SLOPE)),
         ('TRLV', '%g' % sp_std.TRIG_LEVEL_V),
         ('TRSL', str(sp_std.TRIG_SLOPE)), ('RSCN', '1'), ('AUX1', '0')]
wrt('*CLS')
wrt('CLRS')
time.sleep(0.2)
for k, v in setup:
    wrt('%s %s' % (k, v))
time.sleep(0.3)
bad = []
for k, v in setup:
    got = qry('%s?' % k)
    try:
        ok = got is not None and abs(float(got) - float(v)) < 1e-6
    except (TypeError, ValueError):
        ok = False
    if not ok:
        bad.append((k, v, got))
if bad:
    w(' ★ 参数未设全: %r' % bad)
    restore()
    sys.exit(1)
w(' 参数就绪: BWTH %d(%.2f ms/bin)  BREC 1  RSCN 1  DCLV %s/下降沿  触发=AUX1 0→+5'
  % (BWTH, T_BIN * 1e3, sp_std.disc_v_str()))
w(' 每条记录开门 %.3f s' % REC_WINDOW)
w()
w(' %s' % '-' * 72)
w('  %-9s  %-10s  %-8s  %s' % ('时刻', '累计(s)', 'cps', '备注'))
w(' %s' % '-' * 72)

TS = datetime.datetime.now().strftime('%Y%m%d_%H%M')
csv_path = os.path.join(OUTDIR, 'hv_sweep_%s.csv' % TS)
csvf = open(csv_path, 'w', encoding='utf-8')
csvf.write('elapsed_s,cps,total_counts\n')

t0 = time.time()
rows = 0
try:
    for rnd in range(MAX_ROUNDS):
        wrt('CLRS')
        time.sleep(0.15)
        wrt('SSCN')
        time.sleep(0.3)
        # 一次触发（波形方向与 sp_std.TRIG_SLOPE 配套：0 → +5 上升沿）
        wrt('AUX1 %g' % sp_std.TRIG_PULSE_PRE)
        time.sleep(0.05)
        wrt('AUX1 %g' % sp_std.TRIG_PULSE_POST)
        # 等记录完成：开门 1.342 s + 余量
        time.sleep(REC_WINDOW + 0.5)
        wrt('PAUS')
        time.sleep(0.2)

        res = read_record(NBINS)
        drain_gpib()
        el = time.time() - t0
        # 失败轮直接丢弃（重读会卡 ~40 s 漏看升压过程）；
        # 实测 8 轮约 7 轮成功，足够画趋势曲线。
        if not res or not res[1] or len(res[0]) != NBINS:
            bad = '读数失败' if not res else '不完整 %d/%d' % (len(res[0]), NBINS)
            w('  %-9s  ✗ 本轮丢弃（%s）' % ('%ds' % int(el), bad))
            continue
        data, complete = res
        tot = sum(data)
        cps = tot / REC_WINDOW
        flag = ''
        if cps > 1e5:
            flag = '★★★ 暴涨！立即降回 0！'
        elif cps > 5000:
            flag = '★ 显著上升'
        stamp = '%ds' % int(el)
        w('  %-9s  %-10.1f  %-8.1f  %s' % (stamp, el, cps, flag))
        csvf.write('%.1f,%d,%d\n' % (el, cps, tot))
        csvf.flush()
        rows += 1
except KeyboardInterrupt:
    w()
    w(' （手动中断）')
finally:
    csvf.close()
    w()
    w('--- 收尾 ---')
    restore()
    w(' 数据已存: %s （%d 轮）' % (csv_path, rows))
    w('=' * 74)
