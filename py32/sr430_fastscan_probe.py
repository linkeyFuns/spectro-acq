# -*- coding: utf-8 -*-
"""
明天上机的【决定性实验】：快速波长扫描走哪条读数路径。

回答三个问题（每点 6.7 s 里，读数就占 2.52 s）：
  A. 读数方式：BINA?(现状,ASCII) / SPAR?2(只要总和) / BINB?(二进制) —— 各自耗时与数值是否一致？
  B. 扫完标志：能不能用 MCSS?/*STB? 轮询代替现在的 "+0.5 s" 死等？
  C. 短积分：把 BWTH 从 16 档(1.342 s) 降到 12 档(83.9 ms) 能省多少？计数掉多少？

安全约定：
  - 结束后必恢复 AUX1=0、PAUS、并把 BWTH 还原成进入时的值。
  - 只改 BWTH；不动 BREC / RSCN / 电平 / 鉴别器。
  - 全程打印，便于人眼判读。

用法（必须在 py32 解释器下跑，且先启动守护/或直接独占 GPIB）：
    py32\\python.exe -u py32\\sr430_fastscan_probe.py
    py32\\python.exe -u py32\\sr430_fastscan_probe.py --bwth 12      # 只跑 C 项的某档
    py32\\python.exe -u py32\\sr430_fastscan_probe.py --skip-binb    # 跳过 BINB?
"""
import ctypes
import sys
import time

PAD = 8
ERR = 0x8000
NBINS = 1024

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

ud = gpib.ibdev(0, PAD, 0, 11, 1, 0)

BWTH_TBL = {0: 5e-9, 1: 40e-9, 2: 80e-9, 3: 160e-9, 4: 320e-9,
            5: 640e-9, 6: 1.28e-6, 7: 2.56e-6, 8: 5.12e-6,
            9: 10.24e-6, 10: 20.48e-6, 11: 40.96e-6, 12: 81.92e-6,
            13: 163.84e-6, 14: 327.68e-6, 15: 655.36e-6,
            16: 1.31072e-3, 17: 2.62144e-3, 18: 5.24288e-3, 19: 10.48576e-3}


def wr(cmd):
    if isinstance(cmd, str):
        cmd = cmd.encode('ascii')
    return not (gpib.ibwrt(ud, cmd, len(cmd)) & ERR)


def query(cmd, nbytes=2047):
    if not wr(cmd):
        return None
    buf = ctypes.create_string_buffer(nbytes + 1)
    if gpib.ibrd(ud, buf, nbytes) & ERR:
        return None
    return buf.value.decode('latin1').strip()


def rd_raw(total, stop_on_newline=False):
    """读 total 字节；stop_on_newline=True 时遇 \\n 提前收工（ASCII 用）。"""
    out = b''
    buf = ctypes.create_string_buffer(8192)
    while len(out) < total:
        r = gpib.ibrd(ud, buf, 8191)
        if r & ERR:
            break
        n = gpib.ThreadIbcntl()
        if n <= 0:
            break
        out += buf.raw[:n]
        if stop_on_newline and b'\n' in out:
            break
    return out


def arm_and_trigger():
    """一次采集：CLRS -> SSCN -> AUX1 +5 -> −5（下降沿触发）。

    ★ 波形是 +5 -> −5（下降沿），要求设备 TRSL=1；且必须**跨越** TRLV(−0.2 V)
      才有边沿 —— 只从 0 跳到 +5 是穿不过阈值的（2026-11-10 实测：20/20 次没触发）。
    """
    wr('CLRS'); time.sleep(0.15)
    wr('SSCN'); time.sleep(0.30)
    wr('AUX1 5'); time.sleep(0.30)
    wr('AUX1 -5')
    return time.time()


def finish():
    wr('PAUS'); time.sleep(0.20)
    wr('AUX1 0'); time.sleep(0.10)


def read_bina():
    t0 = time.time()
    if not wr('BINA?'):
        return None, time.time() - t0
    raw = rd_raw(20000, stop_on_newline=True)
    vals = []
    for tok in raw.replace(b'\r', b',').replace(b'\n', b',').split(b','):
        tok = tok.strip()
        if tok:
            try:
                vals.append(int(round(float(tok))))
            except ValueError:
                pass
    return vals, time.time() - t0


def read_spar():
    """SPAR? 2 —— 期望返回"全部 bin 的总计数"（area）。若不是，本实验会当场暴露。"""
    t0 = time.time()
    v = query('SPAR? 2')
    return v, time.time() - t0


def read_binb():
    """BINB? —— 二进制，1024 bin × 2 B = 2048 B。两种字节序都算，谁对看和值。"""
    t0 = time.time()
    if not wr('BINB?'):
        return None, time.time() - t0
    raw = rd_raw(2048)
    dt = time.time() - t0
    if len(raw) < 2048:
        return ('short:%d' % len(raw)), dt
    be = [int.from_bytes(raw[i * 2:i * 2 + 2], 'big') for i in range(NBINS)]
    le = [int.from_bytes(raw[i * 2:i * 2 + 2], 'little') for i in range(NBINS)]
    return {'be': be, 'le': le, 'nbytes': len(raw)}, dt


def poll_done(win, budget=3.0):
    """轮询 MCSS?/*STB? 看"扫完"标志何时翻转。返回(耗时, 采样轨迹)。"""
    t0 = time.time()
    trace = []
    while time.time() - t0 < budget:
        m = query('MCSS?')
        s = query('*STB?')
        trace.append((round(time.time() - t0, 2), m, s))
        if m is not None and m.strip() not in ('', '0'):
            break
        time.sleep(0.05)
    return time.time() - t0, trace


def main():
    args = sys.argv[1:]
    bwth_c = 12
    if '--bwth' in args:
        bwth_c = int(args[args.index('--bwth') + 1])
    skip_binb = '--skip-binb' in args

    print('=' * 74)
    print(' SR430 快速扫描决定性实验   GPIB0::%d' % PAD)
    print('=' * 74)
    idn = query('*IDN?')
    print(' *IDN? -> %s' % (idn or '(无响应 — 先查 GPIB/拔插)'))
    if not idn:
        print('\n!! 仪器不应答。请按既有经验拔插 GPIB-USB-HS 后重试。')
        return 1

    orig = {}
    for c in ('BWTH?', 'BREC?', 'RSCN?', 'AUX1?', 'MCSS?'):
        orig[c] = query(c)
    print(' 进入时: ' + '  '.join('%s=%s' % (k.rstrip('?'), v) for k, v in orig.items()))

    bw0 = int(orig['BWTH?']) if orig['BWTH?'] and orig['BWTH?'].isdigit() else 16
    win0 = NBINS * BWTH_TBL.get(bw0, 1.31072e-3)
    print(' 当前门宽档 BWTH=%d -> T_BIN=%.6g s, 记录窗=%.3f s' % (bw0, BWTH_TBL.get(bw0, 0), win0))

    def one_cycle(readfn, wait_mode='sleep'):
        arm_and_trigger()
        if wait_mode == 'sleep':
            time.sleep(win0 + 0.5)
        else:
            poll_done(win0)
        v, dt = readfn()
        finish()
        return v, dt

    print('\n' + '-' * 74)
    print(' [A] 读数方式对比（同一条件，各 2 次）')
    print('-' * 74)
    res = {}
    for name, fn in (('BINA?', read_bina), ('SPAR?2', read_spar),
                     *(([] if skip_binb else [('BINB?', read_binb)]))):
        for i in range(2):
            v, dt = one_cycle(fn)
            if name == 'BINA?':
                tot = sum(v) if v else None
                shown = 'Σ=%s (%d bins)' % (tot, len(v) if v else 0)
            elif name == 'SPAR?2':
                shown = '返回=%r' % (v,)
            else:
                if isinstance(v, dict):
                    shown = 'n=%d  Σ(big)=%d  Σ(little)=%d' % (
                        v['nbytes'], sum(v['be']), sum(v['le']))
                else:
                    shown = '%r' % (v,)
            print('  %-7s #%d  耗时 %.3f s   %s' % (name, i + 1, dt, shown))
            res.setdefault(name, []).append(dt)

    print('\n' + '-' * 74)
    print(' [B] 扫完标志轮询（MCSS? / *STB? 轨迹，前 8 个采样）')
    print('-' * 74)
    arm_and_trigger()
    dt, trace = poll_done(win0)
    finish()
    print('  轮询耗时 %.3f s（固定死等是 %.3f s）' % (dt, win0 + 0.5))
    for t, m, s in trace[:8]:
        print('    t=%.2f s  MCSS?=%s  *STB?=%s' % (t, m, s))

    print('\n' + '-' * 74)
    print(' [C] 短积分试算：BWTH %d -> %d' % (bw0, bwth_c))
    print('-' * 74)
    wr('BWTH %d' % bwth_c)
    time.sleep(0.2)
    bw_now = query('BWTH?')
    winc = NBINS * BWTH_TBL.get(bwth_c, 0)
    print('  已设 BWTH=%s -> 记录窗=%.3f s（原 %.3f s）' % (bw_now, winc, win0))
    arm_and_trigger()
    time.sleep(winc + 0.3)
    v, dt = read_bina()
    finish()
    tot = sum(v) if v else None
    print('  BINA? 耗时 %.3f s  Σ=%s' % (dt, tot))
    print('  ⇒ 每点可省积分等待约 %.2f s' % ((win0 + 0.5) - (winc + 0.3)))

    print('\n' + '-' * 74)
    print(' 恢复现场')
    print('-' * 74)
    wr('BWTH %d' % bw0)
    time.sleep(0.2)
    finish()
    print('  BWTH? -> %s (原始 %s)' % (query('BWTH?'), orig['BWTH?']))
    print('  AUX1? -> %s' % query('AUX1?'))
    print('\n判读要点：')
    print('  1) SPAR?2 的返回 == BINA? 的 Σ ⇒ 读数可换成 SPAR?2，省下 BINA 那 2.5 s。')
    print('  2) BINB? 的 Σ(big) 或 Σ(little) 谁等于 BINA? 的 Σ ⇒ 那个就是正确字节序。')
    print('  3) MCSS? 轨迹里出现翻转的时刻 ≈ 积分结束 ⇒ 可用轮询替掉 +0.5 s 死等。')
    print('  4) [C] 的 Σ 若仍远大于暗本底(18 cps × 窗长)，说明短积分够用，可放心提速。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
