# -*- coding: utf-8 -*-
"""诊断 SR430 GPIB 无响应：分清写失败/读超时，并确认适配器在线。"""
import ctypes
import ctypes.wintypes as wt
import time

g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
    getattr(g, fn).restype = ctypes.c_int
g.ibfindA.argtypes = [ctypes.c_char_p]
g.ibfindA.restype = ctypes.c_int
g.ibdev.argtypes = [ctypes.c_int] * 6
g.ibdev.restype = ctypes.c_int
g.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibwrt.restype = ctypes.c_int
g.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibrd.restype = ctypes.c_int
g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
g.ibclr.argtypes = [ctypes.c_int]
g.ibclr.restype = ctypes.c_int

STA = {0x8000: 'ERR', 0x4000: 'TIMO', 0x2000: 'END', 0x1000: 'SRQI', 0x0800: 'RQS',
       0x0400: 'CMPL', 0x0200: 'LOK', 0x0100: 'REM', 0x0080: 'CIC', 0x0040: 'ATN',
       0x0020: 'TACS', 0x0010: 'LACS', 0x0008: 'DTAS', 0x0004: 'DCAS'}
IBERR = {0: 'EDVR 系统错误/驱动未装', 1: 'ECIC 非系统控制器',
         2: 'ENOL 总线上无听者（仪器没上电/地址不对/线松）',
         3: 'EADR 寻址错误', 4: 'EARG 参数非法', 5: 'ESAC 非系统控制器',
         6: 'EABO 操作被中止（超时）', 7: 'ENEB 板卡不存在（适配器未插/未装）',
         8: 'EOIP 操作进行中', 10: 'ECFG 配置无效', 11: 'ECTL 控制无效',
         12: 'EWMD 写模式错误', 14: 'EPWR 上电失败', 15: 'ERSC 复位失败',
         16: 'ERLC 远程/本地失败', 17: 'EBUS 总线错误'}


def flags(sta):
    return '|'.join(v for k, v in STA.items() if sta & k) or '—'


print('=== 1. GPIB 适配器 ===')
h = g.ibfindA(b'GPIB0')
sta = g.ThreadIbsta()
print('  ibfind("GPIB0") -> ud=%d  sta=0x%04X (%s)  iberr=%d (%s)'
      % (h, sta & 0xFFFF, flags(sta), g.ThreadIberr(),
         IBERR.get(g.ThreadIberr(), '?')))

print()
print('=== 2. 打开设备 板0 地址8 ===')
ud = g.ibdev(0, 8, 0, 11, 1, 0)
sta = g.ThreadIbsta()
print('  ibdev -> ud=%d  sta=0x%04X (%s)  iberr=%d (%s)'
      % (ud, sta & 0xFFFF, flags(sta), g.ThreadIberr(),
         IBERR.get(g.ThreadIberr(), '?')))

print()
print('=== 3. 写 *IDN? ===')
for attempt in range(3):
    sta = g.ibwrt(ud, b'*IDN?', 5)
    print('  第%d次 ibwrt  sta=0x%04X (%s)  iberr=%d (%s)  ibcntl=%d'
          % (attempt + 1, sta & 0xFFFF, flags(sta), g.ThreadIberr(),
             IBERR.get(g.ThreadIberr(), '?'), g.ThreadIbcntl()))
    if not (sta & 0x8000):
        break
    time.sleep(0.5)

print()
print('=== 4. 读响应 ===')
buf = ctypes.create_string_buffer(2048)
sta = g.ibrd(ud, buf, 2047)
cnt = g.ThreadIbcntl()
print('  ibrd  sta=0x%04X (%s)  iberr=%d (%s)  ibcntl=%d'
      % (sta & 0xFFFF, flags(sta), g.ThreadIberr(),
         IBERR.get(g.ThreadIberr(), '?'), cnt))
print('  内容:', repr(buf.raw[:max(cnt, 0)][:120]))

print()
print('=== 5. 设备清除 ibclr（可解某些卡死）===')
sta = g.ibclr(ud)
print('  ibclr sta=0x%04X (%s)  iberr=%d (%s)'
      % (sta & 0xFFFF, flags(sta), g.ThreadIberr(), IBERR.get(g.ThreadIberr(), '?')))

print()
print('=== 6. USB 上 NI GPIB-USB-HS (VID_3923) 是否在线 ===')
setupapi = ctypes.WinDLL('setupapi')


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [('cbSize', wt.DWORD), ('ClassGuid', ctypes.c_byte * 16),
                ('DevInst', wt.DWORD), ('Reserved', ctypes.POINTER(ctypes.c_ulong))]


setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                          ctypes.c_void_p, wt.DWORD]
setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wt.DWORD,
                                           ctypes.POINTER(SP_DEVINFO_DATA)]
setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p,
                                                 ctypes.POINTER(SP_DEVINFO_DATA),
                                                 ctypes.c_wchar_p, wt.DWORD,
                                                 ctypes.POINTER(wt.DWORD)]
hh = setupapi.SetupDiGetClassDevsW(None, None, None, 0x02 | 0x04)
d = SP_DEVINFO_DATA()
d.cbSize = ctypes.sizeof(d)
ids = []
i = 0
while setupapi.SetupDiEnumDeviceInfo(hh, i, ctypes.byref(d)):
    b = ctypes.create_unicode_buffer(512)
    nn = wt.DWORD(512)
    if setupapi.SetupDiGetDeviceInstanceIdW(hh, ctypes.byref(d), b, 512, ctypes.byref(nn)):
        ids.append(b.value)
    i += 1
print('  在线设备总数:', len(ids))
for k in ('VID_3923', 'VID_0403', 'GPIB'):
    hit = [x for x in ids if k.upper() in x.upper()]
    print('  %-9s : %s' % (k, hit if hit else '★ 无'))
