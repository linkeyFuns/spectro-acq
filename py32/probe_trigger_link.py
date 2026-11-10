# -*- coding: utf-8 -*-
"""
触发链路探测（轻量、不改采集参数）

用途：开工前 30 秒内确认
  1) SR430 是否在线可用
  2) AUX1 -> TRIGGER 那根 BNC 线是否还在原位（软触发唯一触发源）
  3) 当前参数快照（供人工核对）

★ 关键点：AUX 摆幅用 ±5V，并按 TRSL 自动选边沿方向。
   原因：波形方向与触发沿必须配套，反了就永远戳不中（09-21 踩过）。
   2026-11-10 起标准配置为 TRLV=-0.2V / **TRSL=0（上升沿）**，
   正式采集路径用 AUX1 0 -> +5；本脚本仍用 ±5 摆幅，穿透力更强。
   ±5V 摆动可穿透 -2V~+2V 内任意 TRLV。

不改动任何采集模式参数；只在最后把 AUX1 归 0。
副作用：CLRS 会清掉 SR430 内未保存数据（SCAN? 归零）。

用法： python probe_trigger_link.py
"""
import ctypes
import time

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
T1S = 11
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


w('=' * 72)
w(' 触发链路探测')
w('=' * 72)

# --- 1. 在线？ ---
idn = qry('*IDN?')
if not idn:
    w(' [x] SR430 无响应（GPIB 链路或仪器未上电）')
    raise SystemExit(1)
w(' [1] 设备      : %s' % idn)

# --- 2. 参数快照 ---
w()
w(' [2] 当前参数快照（不改动）')
for c in ['OUTP?', 'TRLV?', 'TRSL?', 'DCLV?', 'DCSL?', 'BWTH?', 'BREC?', 'RSCN?',
          'BOFF?', 'ACMD?', 'BCLK?', 'AUX1?', 'AUX2?', 'MCSS?', 'ERRS?', 'SCAN?']:
    w('      %-7s = %s' % (c, qry(c)))

# --- 3. 按 TRSL 选边沿方向 ---
trsl = qry('TRSL?')
trsl_i = 1
try:
    trsl_i = int(float(trsl))
except (TypeError, ValueError):
    pass
# 下降沿(1)：先高后低；上升沿(0)：先低后高。摆幅 ±5V 保证穿透任意 TRLV
if trsl_i == 1:
    pre, post = 5.0, -5.0
    edge_txt = '下降沿 (+5V -> -5V)'
else:
    pre, post = -5.0, 5.0
    edge_txt = '上升沿 (-5V -> +5V)'

w()
w(' [3] 触发链路测试')
w('      TRSL = %s  ->  采用 %s' % (trsl, edge_txt))
w('      （说明：波形方向必须与 TRSL 一致；2026-11-10 起标准配置为 TRSL=0 上升沿）')
w()

wrt('*CLS')
wrt('CLRS')
time.sleep(0.3)
w('      CLRS 后 SCAN? = %s' % qry('SCAN?'))
wrt('SSCN')
time.sleep(0.4)

N_PULSE = 8
for i in range(N_PULSE):
    wrt('AUX1 %.3f' % pre)
    time.sleep(0.30)                 # > T_busy(1.72 ms @ BWTH6/RSCN1000)
    wrt('AUX1 %.3f' % post)
    time.sleep(0.30)
    sc = qry('SCAN?')
    w('      第 %d 次  AUX1 %.0f -> %.0f    SCAN? = %s' % (i + 1, pre, post, sc))

# AUX1 实际是否在动？读回确认命令生效
w()
w('      读回验证：AUX1? = %s  （刚才最后设为 %.0f）' % (qry('AUX1?'), post))

wrt('AUX1 0')
wrt('PAUS')
time.sleep(0.3)
final = qry('SCAN?')
try:
    n = int(float(final)) if final is not None else -1
except (TypeError, ValueError):
    n = -1

w()
w(' [4] 判定')
if n >= 1:
    w('      ✅ 触发链路正常：AUX1 -> TRIGGER 线在位，收到 %d 条记录' % n)
    w('         （%d 次脉冲只累加 %d 条属正常——AUX 输出建立时间所致；' % (N_PULSE, n))
    w('           阶段 1 实测驻留 30 ms 时接受率 96~100%）')
else:
    w('      ✗ 未收到任何触发（SCAN? = %s）' % final)
    w('        依次排查：')
    w('          ① AUX1(后面板) -> TRIGGER(前面板) 的 BNC 线是否插好、是否被误拔')
    w('          ② 该线是否错插到 SIGNAL INPUT（那里不会触发）')
    w('          ③ TRLV 是否在 AUX 摆幅范围内（本脚本已用 ±5V 覆盖 ±2V 全程）')

w()
w(' 说明：本脚本未改动任何采集模式参数；AUX1 已归 0。')
w('=' * 72)
