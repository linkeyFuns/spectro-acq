# -*- coding: utf-8 -*-
"""FTDI D2XX 软复位（不解 Andor SDK，只把 USB 端点清干净）

背景（2026-09-22 实测）：
  Andor SDK 挂死时，FTDI D2XX 层往往正常（能枚举、设备 MCU 会应答），
  只需在 D2XX 层做一次 open→purge→close，SDK 即恢复正常，无需拔插 USB。

用法：python ftdi_kick.py [序列号]      # 不给序列号则自动取第一个设备
输出：一行 JSON {"ok":true,"serial":"SR-2357",...}
"""
import ctypes
import ctypes.wintypes as w
import json
import sys
import time


class FT(ctypes.Structure):
    _fields_ = [('Flags', w.DWORD), ('Type', w.DWORD), ('ID', w.DWORD), ('LocId', w.DWORD),
                ('SerialNumber', ctypes.c_char * 16), ('Description', ctypes.c_char * 64),
                ('ftHandle', ctypes.c_void_p)]


def main():
    args = [a for a in sys.argv[1:]]
    check_only = 'check' in args
    do_cycle = 'cycle' in args
    args = [a for a in args if a not in ('check', 'cycle')]
    want = args[0] if args else None
    try:
        d = ctypes.WinDLL('ftd2xx.dll')
    except OSError as e:
        print(json.dumps({'ok': False, 'err': 'load: %r' % e}))
        return
    d.FT_CreateDeviceInfoList.argtypes = [ctypes.POINTER(w.DWORD)]
    d.FT_GetDeviceInfoList.argtypes = [ctypes.POINTER(FT), ctypes.POINTER(w.DWORD)]
    d.FT_OpenEx.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
    d.FT_Close.argtypes = [w.DWORD]
    d.FT_Purge.argtypes = [w.DWORD, w.DWORD]
    d.FT_SetTimeouts.argtypes = [w.DWORD, w.DWORD, w.DWORD]
    d.FT_ResetDevice.argtypes = [w.DWORD]
    d.FT_CyclePort.argtypes = [w.DWORD]
    d.FT_CyclePort.restype = w.ULONG

    n = w.DWORD(0)
    if d.FT_CreateDeviceInfoList(ctypes.byref(n)) != 0 or n.value == 0:
        print(json.dumps({'ok': False, 'err': 'no_device'}))
        return
    arr = (FT * n.value)()
    d.FT_GetDeviceInfoList(arr, ctypes.byref(n))

    idx = 0
    if want:
        idx = -1
        for i in range(n.value):
            if arr[i].SerialNumber.decode(errors='replace').strip() == want:
                idx = i
                break
        if idx < 0:
            print(json.dumps({'ok': False, 'err': 'serial_not_found',
                              'found': [arr[i].SerialNumber.decode(errors='replace').strip()
                                        for i in range(n.value)]}))
            return
    serial = arr[idx].SerialNumber.decode(errors='replace').strip()
    desc = arr[idx].Description.decode(errors='replace').strip()

    h = w.DWORD(0)
    rc = d.FT_OpenEx(ctypes.c_char_p(serial.encode()), 1, ctypes.byref(h))
    if rc != 0:
        print(json.dumps({'ok': False, 'err': 'open rc=%d' % rc, 'serial': serial,
                          'busy': rc in (3, 4, 5),
                          'note': '设备被别的进程占用或 USB 异常'}))
        return
    if check_only:
        d.FT_Close(h)
        print(json.dumps({'ok': True, 'busy': False, 'serial': serial,
                          'note': '设备空闲，可安全连接'}))
        return
    d.FT_SetTimeouts(h, 500, 500)
    d.FT_Purge(h, 3)          # 清收 + 清发
    d.FT_Purge(h, 1)
    ok_reset = d.FT_ResetDevice(h)   # 端点软复位
    d.FT_Close(h)
    cyc = None
    if do_cycle:
        # 端口级循环复位：等效软拔插，设备会重新枚举（约 2~3 秒）
        h2 = w.DWORD(0)
        if d.FT_OpenEx(ctypes.c_char_p(serial.encode()), 1, ctypes.byref(h2)) == 0:
            cyc = d.FT_CyclePort(h2)
            try:
                d.FT_Close(h2)
            except Exception:
                pass
            time.sleep(3.0)          # 等它重新枚举
    print(json.dumps({'ok': True, 'serial': serial, 'desc': desc,
                      'reset_rc': ok_reset, 'cycle_rc': cyc}))


if __name__ == '__main__':
    main()
