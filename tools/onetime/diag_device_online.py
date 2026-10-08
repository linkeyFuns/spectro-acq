# -*- coding: utf-8 -*-
"""用 SetupAPI 枚举"当前在线"的 USB 设备，判断光谱仪现在是否真的插着"""
import ctypes
from ctypes import wintypes

setupapi = ctypes.windll.setupapi
DIGCF_PRESENT = 0x2
DIGCF_ALLCLASSES = 0x4
SPDRP_HARDWAREID = 0x00000000
SPDRP_FRIENDLYNAME = 0x0000000C
SPDRP_DEVICEDESC = 0x00000000 + 0
INVALID = ctypes.c_void_p(-1).value

setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

SP_DEVINFO_DATA_SIZE = 32


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('ClassGuid', ctypes.c_byte * 16),
                ('DevInst', wintypes.DWORD), ('Reserved', ctypes.c_void_p)]


def get_prop(h, devinfo, prop):
    buf = ctypes.create_unicode_buffer(1024)
    need = wintypes.DWORD()
    ok = setupapi.SetupDiGetDeviceRegistryPropertyW(
        h, ctypes.byref(devinfo), prop, None, buf, ctypes.sizeof(buf), ctypes.byref(need))
    return buf.value if ok else ''


h = setupapi.SetupDiGetClassDevsW(None, 'USB', None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
if h in (None, INVALID):
    print('SetupDiGetClassDevs 失败, err=', ctypes.get_last_error())
    raise SystemExit(1)

found = []
i = 0
while True:
    d = SP_DEVINFO_DATA()
    d.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
    if not setupapi.SetupDiEnumDeviceInfo(h, i, ctypes.byref(d)):
        break
    hwid = get_prop(h, d, SPDRP_HARDWAREID)
    desc = get_prop(h, d, SPDRP_DEVICEDESC)
    fname = get_prop(h, d, SPDRP_FRIENDLYNAME)
    if 'VID_0403' in hwid.upper() or 'SHAMROCK' in (desc + fname).upper():
        found.append((hwid, desc, fname))
    i += 1

setupapi.SetupDiDestroyDeviceInfoList(h)

print(f'当前在线 USB 设备数: {i}')
print()
if found:
    print('★ 找到 FTDI/Shamrock 相关设备:')
    for hwid, desc, fname in found:
        print(f'   HWID   = {hwid}')
        print(f'   描述   = {desc}')
        print(f'   友好名 = {fname}')
else:
    print('★★ 当前在线设备里没有 VID_0403 / Shamrock → 设备现在没插上（或没通电，或用了坏的线/口）')
