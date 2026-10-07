# -*- coding: utf-8 -*-
"""
把卡在"扫描中"的 SR430 恢复成就绪。

场景：原 LabVIEW 程序启动扫描后卡死（忙等 *STB?），SR430 被留在扫描状态。
本脚本只做两件"停止类"动作，不碰任何设置参数、不清数据：

    1) PAUS    —— 停止扫描（等价面板 [PAUSE]，我们自己的采集流程收尾也用它）
    2) AUX1 0  —— 触发同步输出回静止值 0 V

随后回读 *STB? / MCSS? / AUX1? 确认已回到就绪。

前提（否则会失败或抢占总线）：
    · LabVIEW 与原程序已**完全退出**
    · 我们的常驻守护已停止（STOP_SPECTRO_DAEMON.bat）
"""
import ctypes
import sys
import time

PAD = 8
ERR = 0x8000

TBL = {0: '就绪', 1: '就绪'}
STATE = {0: '空闲', 1: '忙碌/扫描中'}


def open_gpib():
    gpib = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
    for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
        getattr(gpib, fn).restype = ctypes.c_int
    gpib.ibfindA.argtypes = [ctypes.c_char_p]
    gpib.ibfindA.restype = ctypes.c_int
    gpib.ibdev.argtypes = [ctypes.c_int] * 6
    gpib.ibdev.restype = ctypes.c_int
    gpib.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
    gpib.ibwrt.restype = ctypes.c_int
    gpib.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
    gpib.ibrd.restype = ctypes.c_int
    if gpib.ibfindA(b'GPIB0') < 0:
        raise SystemExit('GPIB0 接口不可用')
    ud = gpib.ibdev(0, PAD, 0, 11, 1, 0)
    if ud < 0:
        raise SystemExit('无法打开 GPIB0::%d' % PAD)
    return gpib, ud


def wr(gpib, ud, cmd):
    time.sleep(0.1)
    return not (gpib.ibwrt(ud, cmd.encode('ascii'), len(cmd)) & ERR)


def query(gpib, ud, cmd):
    if not wr(gpib, ud, cmd):
        return None
    buf = ctypes.create_string_buffer(2048)
    if gpib.ibrd(ud, buf, 2047) & ERR:
        return None
    return buf.value.decode('latin1').strip()


def show(io, tag):
    g, u = io
    stb = query(g, u, '*STB?')
    mcss = query(g, u, 'MCSS?')
    aux1 = query(g, u, 'AUX1?')
    print('  %-6s *STB?=%-6s MCSS?=%-4s AUX1?=%s' % (tag, stb, mcss, aux1))
    return stb, mcss


def run(io, verbose=True):
    if verbose:
        print('=' * 66)
        print(' SR430 解卡：PAUS 停扫 + AUX1 回 0')
        print('=' * 66)
        print(' *IDN? -> %s' % (query(io[0], io[1], '*IDN?') or '(无响应)'))
    show(io, '之前')

    if verbose:
        print('\n 发送 PAUS  …')
    ok1 = wr(io[0], io[1], 'PAUS')
    time.sleep(0.4)
    if verbose:
        print(' 发送 AUX1 0 …')
    ok2 = wr(io[0], io[1], 'AUX1 0')
    time.sleep(0.2)

    stb, mcss = show(io, '之后')
    if verbose:
        print('\n PAUS %s / AUX1 0 %s' % ('OK' if ok1 else '失败',
                                          'OK' if ok2 else '失败'))
        if mcss == '0' and stb is not None and stb.strip() == '1':
            print(' ⇒ 已回到空闲且接口就绪，可以正常使用。')
        else:
            print(' ⇒ 仍未完全就绪（MCSS=%s, *STB?=%s）。' % (mcss, stb))
            print('    请确认原程序/守护已完全退出，然后重跑本脚本一次。')
    return stb, mcss


def main():
    io = open_gpib()
    run(io)
    return 0


if __name__ == '__main__':
    sys.exit(main())
