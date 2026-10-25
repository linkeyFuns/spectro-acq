# -*- coding: utf-8 -*-
"""单色仪 USB 单次探测（给上层带超时调用）

输出一行 JSON：{"ok":true,"devices":1,"grating":1,"wl":500.0,"filter":1,
                "flipper2":1,"slit":10.0}
失败/超时由上层判定（本脚本自己不带超时逻辑）。
"""
import ctypes
import datetime
import json
import os
import sys
import time

LOGF = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..',
                    'sham_probe.log')


def _log(stage, extra=''):
    try:
        with open(LOGF, 'a', encoding='utf-8') as f:
            f.write('%s  pid=%d  %s  %s\n'
                    % (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                       os.getpid(), stage, extra))
    except OSError:
        pass

# ★ rc58：不再写死开发机路径 —— 发布包/换目录后必须仍能找到 DLL。
#   与 sp_worker 共用 sp_paths.DLL_DIR（环境变量 → <根>/dll → 开发工作区）。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sp_paths  # noqa: E402

DLL_DIR = sp_paths.DLL_DIR
if os.path.isdir(DLL_DIR):
    os.environ['PATH'] = DLL_DIR + ';' + os.environ.get('PATH', '')
    os.add_dll_directory(DLL_DIR)


def main():
    t0 = time.time()
    _log('start')
    try:
        c = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
    except OSError as e:
        _log('dll_fail', repr(e))
        print(json.dumps({'ok': False, 'err': 'dll: %r' % e}))
        return
    c.ShamrockInitialize.argtypes = [ctypes.c_char_p]
    c.ShamrockGetNumberDevices.argtypes = [ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetGrating.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetWavelength.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_float)]
    c.ShamrockGetFilter.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int,
                                           ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int,
                                           ctypes.POINTER(ctypes.c_float)]
    c.ShamrockClose.argtypes = []

    _log('init_call')
    rc = c.ShamrockInitialize(None) & 0xFFFFFFFF
    _log('init_done', 'rc=%d  %.2fs' % (rc, time.time() - t0))
    if rc != 20202:
        print(json.dumps({'ok': False, 'err': 'init rc=%d' % rc}))
        return
    n = ctypes.c_int(0)
    c.ShamrockGetNumberDevices(ctypes.byref(n))
    if n.value == 0:
        print(json.dumps({'ok': False, 'err': 'no_device'}))
        return
    gr = ctypes.c_int(0); c.ShamrockGetGrating(0, ctypes.byref(gr))
    wl = ctypes.c_float(0); c.ShamrockGetWavelength(0, ctypes.byref(wl))
    fl = ctypes.c_int(0); c.ShamrockGetFilter(0, ctypes.byref(fl))
    fp = ctypes.c_int(0); c.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
    sw = ctypes.c_float(0); c.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
    _log('probe_ok', '%.2fs' % (time.time() - t0))
    print(json.dumps({'ok': True, 'devices': n.value, 'grating': gr.value,
                      'wl': wl.value, 'filter': fl.value,
                      'flipper2': fp.value, 'slit': sw.value}))
    c.ShamrockClose()


if __name__ == '__main__':
    main()
