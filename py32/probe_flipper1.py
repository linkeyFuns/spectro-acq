# -*- coding: utf-8 -*-
"""只读探针：查询单色仪入口(1)/出口(2)摆镜是否在位。

为什么单独成脚本：常驻 daemon 已独占握着 Shamrock 的 USB（FTDI 互斥），
本脚本必须在 daemon 优雅停止、释放 USB 之后才能跑，否则 ShamrockInitialize 会失败。

只调用 *IsPresent（永远返回 20202，答案在 present 参数），对未装部件安全；
对 present=1 的再调 GetFlipperMirror 读端口（0=直通 / 1=侧出）。
不驱动任何电机、不改任何状态。
"""
import ctypes
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    import sp_paths
    DLL_DIR = sp_paths.DLL_DIR
except Exception:
    DLL_DIR = os.path.join(os.path.dirname(HERE), 'LAB_work', 'LAB',
                           '2011andorSR430积分')


def main():
    t0 = time.time()
    out = {'ok': False}
    try:
        os.environ['PATH'] = DLL_DIR + ';' + os.environ.get('PATH', '')
        os.add_dll_directory(DLL_DIR)
        c = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
    except OSError as e:
        out['err'] = 'dll_load: %r' % e
        print(json.dumps(out))
        return

    c.ShamrockInitialize.argtypes = [ctypes.c_char_p]
    c.ShamrockGetNumberDevices.argtypes = [ctypes.POINTER(ctypes.c_int)]
    c.ShamrockFlipperMirrorIsPresent.argtypes = [ctypes.c_int, ctypes.c_int,
                                                ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int,
                                           ctypes.POINTER(ctypes.c_int)]
    c.ShamrockClose.argtypes = []

    rc = c.ShamrockInitialize(None) & 0xFFFFFFFF
    if rc != 20202:
        out['err'] = 'init rc=%d (expected 20202)' % rc
        print(json.dumps(out))
        return

    n = ctypes.c_int(0)
    c.ShamrockGetNumberDevices(ctypes.byref(n))

    res = {}
    for flipper, name in ((1, 'entry(入口/INPUT)'), (2, 'exit(出口/OUTPUT)')):
        present = ctypes.c_int(-1)
        rpc = c.ShamrockFlipperMirrorIsPresent(0, flipper, ctypes.byref(present)) & 0xFFFFFFFF
        info = {'rc': rpc, 'present': present.value, 'port': None}
        if present.value == 1:
            port = ctypes.c_int(-1)
            gpc = c.ShamrockGetFlipperMirror(0, flipper, ctypes.byref(port)) & 0xFFFFFFFF
            info['get_rc'] = gpc
            info['port'] = port.value
        res['flipper%d' % flipper] = info
        res['flipper%d_name' % flipper] = name

    out = {
        'ok': True,
        'devices': n.value,
        'flipper1_present': res['flipper1']['present'],
        'flipper2_present': res['flipper2']['present'],
        'flipper2_port': res['flipper2']['port'],
        'detail': res,
        'elapsed_s': round(time.time() - t0, 2),
    }
    # 直白判语（给人工看）
    out['verdict'] = (
        '入口摆镜=在位(present=1) → 入光口那颗螺丝就是它的运输锁紧螺钉，'
        '上电/命令摆镜前必须拆掉'
        if res['flipper1']['present'] == 1 else
        '入口摆镜=未装(present=0) → 入光口那颗螺丝是结构/法兰螺钉，不要拆')
    c.ShamrockClose()
    print(json.dumps(out, ensure_ascii=False))


if __name__ == '__main__':
    main()
