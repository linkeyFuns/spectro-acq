# -*- coding: utf-8 -*-
"""
阶段 4 · 光谱仪机械/光学全检 —— Part A 只读（无任何机械动作）

覆盖：转塔/光栅/光栅信息/光栅偏置/波长/波长极限/狭缝/摆镜/滤光片/附件/快门/EEPROM 光学参数
产出：屏幕报告 + 存档 txt
用法： python stage4_optics.py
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


def mark(r, good=(20202,)):
    return 'OK' if r in good else 'code=%d' % r


os.add_dll_directory(DLLDIR)
c = ctypes.WinDLL(os.path.join(DLLDIR, 'ShamrockCIF.dll'))
I32 = ctypes.c_int
PI32 = ctypes.POINTER(I32)
F = ctypes.c_float
PF = ctypes.POINTER(F)

SIG = {
    'ShamrockInitialize': ([ctypes.c_char_p]),
    'ShamrockGetNumberDevices': ([PI32]),
    'ShamrockGetSerialNumber': ([I32, ctypes.c_char_p]),
    'ShamrockGetTurret': ([I32, PI32]),
    'ShamrockGetGrating': ([I32, PI32]),
    'ShamrockGetGratingInfo': ([I32, I32, PF, ctypes.c_char_p, PI32, PI32]),
    'ShamrockGetGratingOffset': ([I32, I32, PI32]),
    'ShamrockGetWavelength': ([I32, PF]),
    'ShamrockGetWavelengthLimits': ([I32, I32, PF, PF]),
    'ShamrockAutoSlitIsPresent': ([I32, I32, PI32]),
    'ShamrockGetAutoSlitWidth': ([I32, I32, PF]),
    'ShamrockFlipperMirrorIsPresent': ([I32, I32, PI32]),
    'ShamrockGetFlipperMirror': ([I32, I32, PI32]),
    'ShamrockGetFilter': ([I32, PI32]),
    'ShamrockGetFilterInfo': ([I32, I32, ctypes.c_char_p]),
    'ShamrockGetAccessoryState': ([I32, I32, PI32]),
    'ShamrockGetShutter': ([I32, PI32]),
    'ShamrockEepromGetOpticalParams': ([I32, PF, PF, PF]),
    'ShamrockClose': ([]),
}
for n, a in SIG.items():
    f = getattr(c, n)
    f.argtypes = a
    f.restype = ctypes.c_uint32

w('=' * 74)
w(' 阶段 4 · 光谱仪机械/光学全检 —— Part A 只读')
w(' 时间: %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
w('=' * 74)

r = c.ShamrockInitialize(None)
w(' Initialize                 -> %s  %s' % (r, mark(r)))
n = I32()
c.ShamrockGetNumberDevices(ctypes.byref(n))
w(' 设备数                     = %d' % n.value)
if not n.value:
    w(' ✗ 无设备，退出')
    raise SystemExit(1)
DEV = 0

sn = ctypes.create_string_buffer(64)
r = c.ShamrockGetSerialNumber(DEV, sn)
w(' 序列号                     = %s   (%s)' % (sn.value.decode('latin1', 'replace').strip(), mark(r)))

w()
w(' ---- 转塔 / 光栅 ----')
t = I32()
r = c.ShamrockGetTurret(DEV, ctypes.byref(t))
w(' 转塔位置 GetTurret         = %d   (%s)   [1~3]' % (t.value, mark(r)))
g = I32()
r = c.ShamrockGetGrating(DEV, ctypes.byref(g))
w(' 当前光栅 GetGrating        = %d   (%s)' % (g.value, mark(r)))

lines = F()
blaze = ctypes.create_string_buffer(64)
home = I32()
off = I32()
for gi in (1, 2, 3):
    r = c.ShamrockGetGratingInfo(DEV, gi, ctypes.byref(lines), blaze,
                                 ctypes.byref(home), ctypes.byref(off))
    if r == 20202:
        w('  光栅 %d: %.0f 线/mm  blaze=%-8s  home=%d  offset=%d'
          % (gi, lines.value, blaze.value.decode('latin1', 'replace').strip() or '(空)',
             home.value, off.value))
    else:
        w('  光栅 %d: 不在位/未装 (code=%d)' % (gi, r))

for gi in (1, 2):
    o = I32()
    r = c.ShamrockGetGratingOffset(DEV, gi, ctypes.byref(o))
    w('  光栅 %d offset (GetGratingOffset) = %d  (%s)' % (gi, o.value, mark(r)))

w()
w(' ---- 波长与极限 ----')
wl = F()
r = c.ShamrockGetWavelength(DEV, ctypes.byref(wl))
w(' 当前波长                   = %.2f nm   (%s)' % (wl.value, mark(r)))
for gi in (1, 2):
    lo, hi = F(), F()
    r = c.ShamrockGetWavelengthLimits(DEV, gi, ctypes.byref(lo), ctypes.byref(hi))
    if r == 20202:
        w('  光栅 %d 波长极限          = %.1f ~ %.1f nm  (%s)' % (gi, lo.value, hi.value, mark(r)))
    else:
        w('  光栅 %d 波长极限          -> code=%d' % (gi, r))

w()
w(' ---- 电动狭缝（index: 1侧入 2直入 3侧出 4直出）----')
for idx, name in ((1, '侧入'), (2, '直入'), (3, '侧出'), (4, '直出')):
    pr = I32()
    rp = c.ShamrockAutoSlitIsPresent(DEV, idx, ctypes.byref(pr))
    if pr.value:
        wd = F()
        rw = c.ShamrockGetAutoSlitWidth(DEV, idx, ctypes.byref(wd))
        w('  %d %s : 在位   宽度 %.1f µm  (%s/%s)' % (idx, name, wd.value, mark(rp), mark(rw)))
    else:
        w('  %d %s : 未装 (IsPresent=%d, %s)   ← present=0 属正常' % (idx, name, pr.value, mark(rp)))

w()
w(' ---- 摆镜（flipper 1=入口 2=出口；port 0直通 1侧出）----')
PORT = {0: '直通', 1: '侧出'}
for fl, name in ((1, '入口'), (2, '出口')):
    pr = I32()
    rp = c.ShamrockFlipperMirrorIsPresent(DEV, fl, ctypes.byref(pr))
    if pr.value:
        p = I32()
        rq = c.ShamrockGetFlipperMirror(DEV, fl, ctypes.byref(p))
        w('  %s(2=%d) : 在位   port=%d (%s)  (%s/%s)'
          % (name, fl, p.value, PORT.get(p.value, '?'), mark(rp), mark(rq)))
    else:
        w('  %s(2=%d) : 未装 (IsPresent=%d, %s)' % (name, fl, pr.value, mark(rp)))

w()
w(' ---- 滤光片轮（1~6 位）----')
ft = I32()
r = c.ShamrockGetFilter(DEV, ctypes.byref(ft))
w(' 当前滤光片 GetFilter       = %d   (%s)' % (ft.value, mark(r)))
for fi in range(1, 7):
    info = ctypes.create_string_buffer(64)
    r = c.ShamrockGetFilterInfo(DEV, fi, info)
    txt = info.value.decode('latin1', 'replace').strip()
    w('  位 %d: %-16s (%s)' % (fi, txt if txt else '(名称未自定义)', mark(r)))

w()
w(' ---- 附件 / 快门 ----')
for acc in (0, 1):
    st = I32()
    r = c.ShamrockGetAccessoryState(DEV, acc, ctypes.byref(st))
    w('  附件 %d 状态               = %d  (%s)' % (acc, st.value, mark(r)))
sh = I32()
r = c.ShamrockGetShutter(DEV, ctypes.byref(sh))
w(' 快门 GetShutter            = %d  (%s)%s' % (sh.value, mark(r),
      '  ← 之前实测：快门不在位' if r != 20202 else ''))

w()
w(' ---- EEPROM 光学参数 ----')
fl, ad, ft2 = F(), F(), F()
r = c.ShamrockEepromGetOpticalParams(DEV, ctypes.byref(fl), ctypes.byref(ad), ctypes.byref(ft2))
w(' 焦距 = %.1f mm   角偏差 = %.3f   focal tilt = %.3f   (%s)'
  % (fl.value, ad.value, ft2.value, mark(r)))

w()
c.ShamrockClose()
w(' Close 完成（只读，未做任何机械动作）')

# 存档
TS = datetime.datetime.now().strftime('%Y%m%d_%H%M')
out = os.path.join(BASE, '现场验证_阶段4_光学只读全检_%s.txt' % TS)
open(out, 'w', encoding='utf-8').write('\n'.join(_log))
w(' 报告: %s' % out)
w('=' * 74)
