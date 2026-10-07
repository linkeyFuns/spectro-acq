# -*- coding: utf-8 -*-
"""
仪器在线状态速查（只读，毫秒级）

检查三样：
  1) 光谱仪（Shamrock SR-500i，USB/FTDI —— 期望 USB 实例名里带 SR-2357）
  2) NI GPIB-USB-HS 适配器（USB VID_3923&PID_709B）
  3) GPIB0 板卡是否可用（ibfind）
"""
import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import sys

BASE = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24'
DLLDIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'


def usb_ids_once():
    s = ctypes.WinDLL('setupapi')

    class D(ctypes.Structure):
        _fields_ = [('cbSize', wt.DWORD), ('ClassGuid', ctypes.c_byte * 16),
                    ('DevInst', wt.DWORD), ('Reserved', ctypes.POINTER(ctypes.c_ulong))]

    s.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    s.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                       ctypes.c_void_p, wt.DWORD]
    s.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.POINTER(D)]
    s.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p, ctypes.POINTER(D),
                                              ctypes.c_wchar_p, wt.DWORD,
                                              ctypes.POINTER(wt.DWORD)]
    h = s.SetupDiGetClassDevsW(None, None, None, 0x02 | 0x04)
    d = D()
    d.cbSize = ctypes.sizeof(d)
    out = []
    i = 0
    while s.SetupDiEnumDeviceInfo(h, i, ctypes.byref(d)):
        b = ctypes.create_unicode_buffer(512)
        n = wt.DWORD(512)
        if s.SetupDiGetDeviceInstanceIdW(h, ctypes.byref(d), b, 512, ctypes.byref(n)):
            out.append(b.value)
        i += 1
    return out


def usb_ids(rounds=4):
    """枚举有抖动（实测同一机器两次差 1~2 个），多轮取并集降低假阴性。"""
    acc = set()
    counts = []
    for _ in range(rounds):
        r = usb_ids_once()
        counts.append(len(r))
        acc |= set(r)
    return sorted(acc), counts


IS64 = ctypes.sizeof(ctypes.c_void_p) == 8

print('=' * 76)
print(' 仪器在线状态速查    (Python %s)' % ('64 位' if IS64 else '32 位'))
print('=' * 76)
print()
if IS64:
    print('  ⚠️ 当前是 64 位 Python —— ShamrockCIF.dll / gpib-32.dll 是 32 位的，')
    print('     下面第 2、3 项查不了。请用 py32\\python.exe 运行本脚本。')
    print()

ids, counts = usb_ids()
print('  USB 枚举：4 轮分别为 %s，并集 %d 个实例'
      % (counts, len(ids)))
if len(set(counts)) > 1:
    print('  （各轮不一致 —— 枚举有抖动，已取并集）')
print()

# --- 1. GPIB-USB-HS ---
gpib_usb = [x for x in ids if 'VID_3923' in x.upper()]
print('[1] NI GPIB-USB-HS  (USB VID_3923&PID_709B)')
if gpib_usb:
    print('    ✅ 在线：%s' % gpib_usb[0])
else:
    print('    ❌ 不在线 —— 多轮枚举都找不到该适配器')
print()

# --- 2. 光谱仪 ---
sham_usb = [x for x in ids if 'VID_0403' in x.upper()]
print('[2] 光谱仪 Shamrock SR-500i  (FTDI USB VID_0403&PID_D493, 实例名 SR-2357)')
if sham_usb:
    for x in sham_usb:
        print('    ✅ USB 层在线：%s' % x)
else:
    print('    ❌ USB 层不在线 —— 多轮枚举都找不到 FTDI 设备')

n_dev = None
if not IS64 and os.path.isdir(DLLDIR):
    # 放进子进程 + 超时：设备状态异常时 Initialize 可能长时间阻塞，不能让它拖死整个检查
    probe = os.path.join(BASE, 'py32', '_shamrock_probe.py')
    try:
        r = subprocess.run([sys.executable, probe], capture_output=True,
                           text=True, timeout=90, encoding='utf-8', errors='replace')
        out = (r.stdout or '') + (r.stderr or '')
        line = ''
        for ln in out.splitlines():
            if ln.startswith('RESULT') or ln.startswith('ERROR'):
                line = ln.strip()
                break
        if line.startswith('RESULT'):
            parts = dict(kv.split('=') for kv in line.split()[1:])
            n_dev = int(parts.get('devices', 0))
            print('    SDK 层：Initialize=%s  GetNumberDevices=%s  设备数=%d  %s'
                  % (parts.get('init'), parts.get('getnum'), n_dev,
                     '✅' if n_dev else '❌'))
        elif line.startswith('ERROR'):
            print('    SDK 层：调用失败 %s' % line)
        else:
            print('    SDK 层：无输出（子进程返回码 %s）' % r.returncode)
    except subprocess.TimeoutExpired:
        print('    ⚠️ SDK 层：探测超时 90 s 未返回 —— 设备可能处于异常状态')
    except Exception as e:
        print('    SDK 层：调用失败 %r' % e)
print()

# --- 3. GPIB 板卡 ---
print('[3] GPIB0 板卡  (ibfind)')
if IS64:
    print('    (64 位 Python 跳过)')
else:
    try:
        g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
        g.ibfindA.argtypes = [ctypes.c_char_p]
        g.ibfindA.restype = ctypes.c_int
        g.ThreadIbsta.restype = ctypes.c_int
        g.ThreadIberr.restype = ctypes.c_int
        h = g.ibfindA(b'GPIB0')
        ie = g.ThreadIberr()
        tbl = {0: 'EDVR 系统错误', 1: 'ECIC 非系统控制器',
               2: 'ENOL 总线上无听者', 3: 'EADR 寻址错误', 4: 'EARG 参数非法',
               6: 'EABO 操作被中止', 7: 'ENEB 板卡不存在（适配器未插/未装）',
               10: 'ECFG 配置无效', 11: 'ECTL 控制无效'}
        if h >= 0:
            print('    ✅ GPIB0 可用，ud=%d' % h)
        else:
            print('    ❌ ibfind("GPIB0") 失败  ud=%d  iberr=%d (%s)'
                  % (h, ie, tbl.get(ie, '?')))
    except Exception as e:
        print('    ❌ 调用失败 %r' % e)
print()

# --- 结论 ---
print('=' * 76)
if gpib_usb and sham_usb and (n_dev or 0) > 0:
    print(' 结论：两台仪器都在线 ✅ —— 可以做 SR430 黄金自检')
else:
    print(' 结论：有设备缺席 ——')
    if not gpib_usb:
        print('   · ❌ GPIB-USB-HS 未插（USB 线）→ SR430 无法通信')
    if not sham_usb:
        print('   · ❌ 光谱仪 USB 未插（或未通电）')
    elif n_dev == 0:
        print('   · ⚠️ 光谱仪 USB 在位但 SDK 读到 0 台设备')
    print('   请检查：USB 线是否插好 / 仪器是否上电 / USB Hub 是否被拔')
print('=' * 76)
