# -*- coding: utf-8 -*-
"""出口摆镜归位 + 入口狭缝关闭（32 位，直连 ShamrockCIF.dll）

为什么必须单独一个 32 位脚本、而且必须在 daemon 停止之后跑：
  · ShamrockCIF.dll 只有 32 位 → 只能用 py32\\python.exe 加载；
  · 常驻 daemon 全程独占单色仪 USB（FTDI 互斥）→ 它在跑的时候
    ShamrockInitialize 必然失败。这同时是一道**安全闸门**：
    Initialize 成功 ⟺ 此刻没有任何程序握着单色仪 ⟺ 不可能有扫描在跑。

动作顺序（与安全收尾约定一致：先挡光、再断光路）：
  ① --slit 给出宽度时：先把入口狭缝（索引 1，侧入）打到该宽度
     （默认 10 µm = 合法下限，见 sp_optics.SLIT_UM_MIN），回读验证；
  ② 再把出口摆镜（索引 2）打到指定端口（默认 0 = 直通，即"归位"——
     单色仪掉电后的自然回落位；侧出口才是 PMT 光纤，port 0 时
     分散光不去侧出口，PMT 不受照），回读验证。

stdout 只打印一行 JSON（给父进程 scan_guard.py 解析）；诊断信息走 stderr。

用法：
  py32\\python.exe -u py32\\flipper_home.py [--port 0] [--slit 10] [--retries 3]
"""
import argparse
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

SUCCESS = 20202          # Shamrock CIF 成功返回码（与 sp_worker.SHAMROCK_OK 一致）
SLIT_INDEX_INPUT = 1     # 入口狭缝（侧入）
FLIPPER_INDEX_OUTPUT = 2  # 出口摆镜


def _emit(obj):
    """stdout 只出这一行 JSON"""
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=0,
                    help='出口摆镜目标端口：0=直通(归位/不掉 PMT) 1=侧出(→PMT)')
    ap.add_argument('--slit', type=float, default=10.0,
                    help='入口狭缝目标宽度 µm（默认 10=合法下限；传 -1 表示不设狭缝）')
    ap.add_argument('--retries', type=int, default=3,
                    help='ShamrockInitialize 重试次数（daemon 刚释放 USB 时可能要等）')
    args = ap.parse_args()

    t0 = time.time()
    out = {'ok': False, 'stage': 'init', 'attempts': 0,
           'port_target': args.port, 'port_read': None,
           'slit_target': (None if args.slit is not None and args.slit < 0 else args.slit),
           'slit_read': None, 'elapsed_s': None}
    do_slit = out['slit_target'] is not None

    # ---- 加载 DLL ----
    try:
        os.environ['PATH'] = DLL_DIR + ';' + os.environ.get('PATH', '')
        os.add_dll_directory(DLL_DIR)
        c = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
    except OSError as e:
        out['err'] = 'dll_load: %r' % (e,)
        out['elapsed_s'] = round(time.time() - t0, 2)
        _emit(out)
        return 1

    c.ShamrockInitialize.argtypes = [ctypes.c_char_p]
    c.ShamrockGetNumberDevices.argtypes = [ctypes.POINTER(ctypes.c_int)]
    c.ShamrockAutoSlitIsPresent.argtypes = [ctypes.c_int, ctypes.c_int,
                                            ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int,
                                           ctypes.POINTER(ctypes.c_float)]
    c.ShamrockSetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_float]
    c.ShamrockGetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int,
                                           ctypes.POINTER(ctypes.c_int)]
    c.ShamrockSetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
    c.ShamrockClose.argtypes = []

    # ---- Initialize（带重试；daemon 退出后 FTDI 释放可能有几秒延迟）----
    rc = None
    for attempt in range(1, max(1, args.retries) + 1):
        out['attempts'] = attempt
        rc = c.ShamrockInitialize(None) & 0xFFFFFFFF
        if rc == SUCCESS:
            break
        sys.stderr.write('ShamrockInitialize 第 %d 次失败 rc=%d（3 s 后重试）\n'
                         % (attempt, rc))
        sys.stderr.flush()
        time.sleep(3)
    if rc != SUCCESS:
        # Initialize 失败 = USB 仍被别的程序持有（很可能有程序在跑）→ 什么都不动
        out['err'] = ('init rc=%s（USB 可能仍被 daemon/其它程序持有，'
                      '为避免干扰运行中的程序，未执行任何动作）' % rc)
        out['elapsed_s'] = round(time.time() - t0, 2)
        _emit(out)
        return 1

    n = ctypes.c_int(0)
    c.ShamrockGetNumberDevices(ctypes.byref(n))
    if n.value < 1:
        out['stage'] = 'devices'
        out['err'] = 'GetNumberDevices=%d（无设备）' % n.value
        out['elapsed_s'] = round(time.time() - t0, 2)
        c.ShamrockClose()
        _emit(out)
        return 1

    # ---- ① 入口狭缝 ----
    if do_slit:
        out['stage'] = 'slit'
        pr = ctypes.c_int(0)
        c.ShamrockAutoSlitIsPresent(0, SLIT_INDEX_INPUT, ctypes.byref(pr))
        out['slit_present'] = pr.value
        if pr.value != 1:
            out['slit_err'] = '入口狭缝未安装（present=%d）→ 跳过设宽' % pr.value
        else:
            rc_s = c.ShamrockSetAutoSlitWidth(0, SLIT_INDEX_INPUT,
                                              ctypes.c_float(out['slit_target'])) & 0xFFFFFFFF
            out['rc_slit'] = rc_s
            time.sleep(0.6)                      # 电机走完
            sw = ctypes.c_float(0.0)
            c.ShamrockGetAutoSlitWidth(0, SLIT_INDEX_INPUT, ctypes.byref(sw))
            out['slit_read'] = round(sw.value, 2)
            if rc_s != SUCCESS:
                out['slit_err'] = 'SetAutoSlitWidth rc=%d' % rc_s
            elif abs(sw.value - out['slit_target']) > 0.5:
                out['slit_err'] = '回读 %.1f µm ≠ 目标 %.1f µm' % (sw.value,
                                                                out['slit_target'])

    # ---- ② 出口摆镜归位 ----
    out['stage'] = 'flipper'
    rc_f = c.ShamrockSetFlipperMirror(0, FLIPPER_INDEX_OUTPUT,
                                      ctypes.c_int(args.port)) & 0xFFFFFFFF
    out['rc_flipper'] = rc_f
    time.sleep(0.8)                              # 摆镜电机走完
    fp = ctypes.c_int(-1)
    rc_g = c.ShamrockGetFlipperMirror(0, FLIPPER_INDEX_OUTPUT,
                                      ctypes.byref(fp)) & 0xFFFFFFFF
    out['rc_get'] = rc_g
    out['port_read'] = fp.value
    if rc_f != SUCCESS:
        out['flipper_err'] = 'SetFlipperMirror rc=%d' % rc_f
    elif rc_g != SUCCESS:
        out['flipper_err'] = 'GetFlipperMirror rc=%d' % rc_g
    elif fp.value != args.port:
        out['flipper_err'] = '回读 port=%d ≠ 目标 %d' % (fp.value, args.port)

    # ---- 收尾 ----
    # 无论成败都再读一次狭缝，供报告记录"最终状态"
    if do_slit:
        sw2 = ctypes.c_float(-1.0)
        c.ShamrockGetAutoSlitWidth(0, SLIT_INDEX_INPUT, ctypes.byref(sw2))
        out['slit_read_final'] = round(sw2.value, 2)
    c.ShamrockClose()

    out['ok'] = (not out.get('slit_err') and not out.get('flipper_err')
                 and (not do_slit or out['slit_present'] == 1))
    out['elapsed_s'] = round(time.time() - t0, 2)
    _emit(out)
    return 0 if out['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
