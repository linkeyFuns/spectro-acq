# -*- coding: utf-8 -*-
"""
阶段 4 · Part B 机械动作验证（已获用户批准 2026-09-21 15:51）

1. 波长多点扫描: 300 -> 800 -> 1200 -> 还原 500 nm（光栅转动）
2. 滤光片轮询:   1 -> 2 -> 回 1（轮转动）
3. 狭缝宽度:     10 -> 25 -> 回 10 µm（狭缝电机）
4. 光栅切换:     1 -> 2 -> 回 1（转塔，每次约 60 s）
5. 摆镜:         出口设为侧出 port=1 并回读（恢复标准配置）

判读铁律：以回读值为准，返回码仅记录（SetGrating 曾返回 20201 但动作生效）。
"""
import ctypes
import datetime
import os
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DLLDIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'

_log = []


def w(m=''):
    print(m, flush=True)
    _log.append(m)


os.add_dll_directory(DLLDIR)
c = ctypes.WinDLL(os.path.join(DLLDIR, 'ShamrockCIF.dll'))
I32 = ctypes.c_int
PI32 = ctypes.POINTER(I32)
F = ctypes.c_float
PF = ctypes.POINTER(F)

SIG = {
    'ShamrockInitialize': ([ctypes.c_char_p]),
    'ShamrockGetNumberDevices': ([PI32]),
    'ShamrockSetWavelength': ([I32, F]),
    'ShamrockGetWavelength': ([I32, PF]),
    'ShamrockSetFilter': ([I32, I32]),
    'ShamrockGetFilter': ([I32, PI32]),
    'ShamrockSetAutoSlitWidth': ([I32, I32, F]),
    'ShamrockGetAutoSlitWidth': ([I32, I32, PF]),
    'ShamrockSetGrating': ([I32, I32]),
    'ShamrockGetGrating': ([I32, PI32]),
    'ShamrockSetFlipperMirror': ([I32, I32, I32]),
    'ShamrockGetFlipperMirror': ([I32, I32, PI32]),
    'ShamrockClose': ([]),
}
for n, a in SIG.items():
    f = getattr(c, n)
    f.argtypes = a
    f.restype = ctypes.c_uint32

w('=' * 74)
w(' 阶段 4 · Part B 机械动作验证')
w(' 时间: %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
w('=' * 74)

r = c.ShamrockInitialize(None)
n = I32()
c.ShamrockGetNumberDevices(ctypes.byref(n))
w(' Initialize=%s  设备数=%d' % (mark_init := r, n.value))
if not n.value:
    w(' ✗ 无设备')
    raise SystemExit(1)
DEV = 0
results = []


def judge(name, cmd, action_ret, readback, expect, unit=''):
    """回读判定：回读==expect 为准，返回码仅记录"""
    ok = (readback == expect)
    results.append((name, cmd, action_ret, readback, expect, ok))
    w('  %-28s cmd=%-12s 返回码=%-6s 回读=%-8s 期望=%-7s  %s'
      % (name, cmd, action_ret, readback, expect, '✓' if ok else '✗'))


t00 = time.time()

# ---------- 1. 波长多点扫描 ----------
w()
w(' [1] 波长多点扫描（光栅 1，当前在位）')
wrt_rc = None
for target in (300.0, 800.0, 1200.0):
    t0 = time.time()
    rc = c.ShamrockSetWavelength(DEV, F(target))
    v = F()
    rr = c.ShamrockGetWavelength(DEV, ctypes.byref(v))
    judge('SetWavelength %.0f' % target, 'SetWav', rc, round(v.value, 2), target, 'nm')
    w('       耗时 %.1f s' % (time.time() - t0))
w('  还原 500 nm...')
rc = c.ShamrockSetWavelength(DEV, F(500.0))
v = F()
c.ShamrockGetWavelength(DEV, ctypes.byref(v))
w('  当前波长 = %.2f nm (返回码 %s)' % (v.value, rc))

# ---------- 2. 滤光片轮询 ----------
w()
w(' [2] 滤光片轮询')
for target, back in ((2, 1),):
    rc = c.ShamrockSetFilter(DEV, I32(target))
    time.sleep(0.5)
    v = I32()
    c.ShamrockGetFilter(DEV, ctypes.byref(v))
    judge('SetFilter %d' % target, 'SetFil', rc, v.value, target)
rc = c.ShamrockSetFilter(DEV, I32(back))
time.sleep(0.5)
v = I32()
c.ShamrockGetFilter(DEV, ctypes.byref(v))
w('  还原滤光片 = %d (返回码 %s)' % (v.value, rc))

# ---------- 3. 狭缝宽度 ----------
w()
w(' [3] 狭缝宽度（index 1 侧入）')
for target, back in ((25.0, 10.0),):
    rc = c.ShamrockSetAutoSlitWidth(DEV, 1, F(target))
    time.sleep(0.5)
    v = F()
    c.ShamrockGetAutoSlitWidth(DEV, 1, ctypes.byref(v))
    judge('SetAutoSlitWidth %.0f' % target, 'SetSlit', rc, round(v.value, 1), target, 'µm')
rc = c.ShamrockSetAutoSlitWidth(DEV, 1, F(back))
time.sleep(0.5)
v = F()
c.ShamrockGetAutoSlitWidth(DEV, 1, ctypes.byref(v))
w('  还原狭缝 = %.1f µm (返回码 %s)' % (v.value, rc))

# ---------- 4. 光栅切换（转塔，每次约 60 s）----------
w()
w(' [4] 光栅切换（转塔机械动作，每次约 60 s，请耐心）')
for target, back in ((2, 1),):
    t0 = time.time()
    rc = c.ShamrockSetGrating(DEV, I32(target))
    dt = time.time() - t0
    v = I32()
    rr = c.ShamrockGetGrating(DEV, ctypes.byref(v))
    judge('SetGrating %d' % target, 'SetGrat', rc, v.value, target)
    w('       耗时 %.1f s   %s' % (dt, '（返回码与动作不一致的已知现象，以回读为准）'
                               if rc != 20202 else ''))
w('  还原光栅 = 1 ...')
t0 = time.time()
rc = c.ShamrockSetGrating(DEV, I32(back))
dt = time.time() - t0
v = I32()
c.ShamrockGetGrating(DEV, ctypes.byref(v))
w('  当前光栅 = %d (返回码 %s, 耗时 %.1f s)' % (v.value, rc, dt))

# ---------- 5. 摆镜 -> 侧出（恢复标准配置）----------
w()
w(' [5] 出口摆镜 -> 侧出（port=1，恢复标准配置）')
rc = c.ShamrockSetFlipperMirror(DEV, I32(2), I32(1))
time.sleep(0.5)
v = I32()
c.ShamrockGetFlipperMirror(DEV, 2, ctypes.byref(v))
judge('SetFlipperMirror(2,1) 侧出', 'SetFlip', rc, v.value, 1)

# ---------- 汇总 ----------
w()
w('=' * 74)
w(' 汇总（判读以回读为准）')
w('=' * 74)
nok = 0
for name, cmd, arc, rb, exp, ok in results:
    nok += 1 if ok else 0
    w('  %-30s 返回码=%-6s 回读=%-8s 期望=%-7s  %s' % (name, arc, rb, exp, '✓' if ok else '✗'))
w('  通过 %d / %d' % (nok, len(results)))

c.ShamrockClose()
w()
w(' Close 完成')

TS = datetime.datetime.now().strftime('%Y%m%d_%H%M')
out = os.path.join(BASE, '现场验证_阶段4_PartB_机械动作_%s.txt' % TS)
open(out, 'w', encoding='utf-8').write('\n'.join(_log))
w(' 报告: %s' % out)
w(' 总耗时 %.0f s' % (time.time() - t00))
w('=' * 74)
