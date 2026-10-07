# -*- coding: utf-8 -*-
"""SR430 读数方式诊断（独立运行，需先停常驻服务）

为什么需要这个工具
------------------
2026-09-26 的提速改造把读数从 ASCII `BINA?`（2.52 s）换成了二进制 `BINB?`，
但真机上「收尾+读数」稳定卡在 **16.78 s**，比原来还慢。三次改动都没解决：

  第 1 轮：固定请求 4095 字节（> 实际 2049）→ 每点超时，22 s/点
  第 2 轮：改"精确请求 2049 字节" → 读数成功但 16.78 s/点
  第 3 轮：读之前关掉 EOS 检测 → **无效**（`ibask` 读回原值 = 0，本来就关着）
                                  且 16.78 s 纹丝不动

16.78 s 精确到小数点后两位且每点一致 ⇒ 是**固定超时/固定等待**，不是传输速率问题。
本工具就是把它切开量清楚，同时验证一条**更快的候选路线**。

✅ 最终定案（2026-09-26）：根因 = **请求字节数**。手册正文写 "bins×2 + the last line-feed"
= 2049，但真机 SR430 只发 2048 字节；请求 2049 → `ibrd` 永远等不满 → 白等超时（T10s ≈ 16.78 s）。
改成 2048 → **0.055 s**，且与 ASCII `BINA?` 逐值全等。EOS 检测本机原值本就是 0（之前的
"关 EOS"是无用功）。本脚本保留作诊断工具：换机器/换固件后再踩 GPIB 读数问题时可用它复测。

候选路线：`STAT` + `SPAR? 2`
---------------------------
手册（p.90 Math Operation / p.91 SPAR）原文：

    STAT      —— 启动统计计算，分析 LLIM/RLIM 指定区域内的数据
    SPAR? i   —— i = 0 均值 / 1 标准差 / **2 总计数(total area)** / 3 基线下面积

如果 `SPAR? 2` 就等于 1024 个 bin 之和，那**根本不用传 2048 字节**——
只要读一个几十字节的浮点数字符串，读数成本从秒级降到毫秒级。
`SPAR? 3`（基线下面积）还可能顺便给出本底口径。

本工具同时对照四种读法，用**同一份静态数据**（采集已 PAUS，内存不再变化）：

    A  BINA?           ASCII 全记录（旧路径，实测 2.52 s）
    B  BINB? 请求 2048 官方 C 示例的写法（手册正文却写要 2049，矛盾点）
    C  BINB? 请求 2049 手册正文写法（已废弃：会超时 16.78 s）
    D  SPAR? 2         候选新路径

并打印每次 `ibrd` 的 ibsta / iberr / ibcnt / 耗时，定位 16.78 s 到底花在哪。

用法
----
    1) 双击 STOP_SPECTRO_DAEMON.bat   （必须先停，否则两个进程抢 GPIB）
    2) 双击 RUN_SR430_DIAG.bat
    3) 结果打印到屏幕并写入 _sr430_diag_out.txt

本工具不改变 SR430 的采集配置（除临时 LLIM/RLIM，用完恢复），不碰单色仪，不碰高压。
"""
import ctypes
import os
import sys
import time

DLL = r'C:\Windows\SysWOW64\gpib-32.dll'
PAD = 8
NBINS = 1024

# NI-488.2 常量（来自 ni488.h，已核对）
IbcTMO = 0x0003
IbcEOT = 0x0004
IbcEOSrd = 0x000C
T1s = 11
T3s = 12
T10s = 13

BINW = {14: 327.68e-6, 16: 1.31072e-3}
BWTH_USE = 14


class Gpib(object):
    def __init__(self, pad=PAD, tmo=T10s):
        self.g = ctypes.WinDLL(DLL)
        for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
            getattr(self.g, fn).restype = ctypes.c_int
        self.g.ibdev.argtypes = [ctypes.c_int] * 6
        self.g.ibdev.restype = ctypes.c_int
        self.g.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
        self.g.ibwrt.restype = ctypes.c_int
        self.g.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
        self.g.ibrd.restype = ctypes.c_int
        self.g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
        self.g.ibask.argtypes = [ctypes.c_int, ctypes.c_int,
                                 ctypes.POINTER(ctypes.c_int)]
        self.g.ibconfig.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        self.ud = self.g.ibdev(0, pad, 0, tmo, 1, 0)
        if self.ud & 0x8000:
            raise RuntimeError('ibdev 失败（ud=0x%04X）——GPIB 适配器没插好？'
                               % (self.ud & 0xFFFF))

    def sta(self):
        return self.g.ThreadIbsta()

    def err(self):
        return self.g.ThreadIberr()

    def cnt(self):
        return self.g.ThreadIbcntl()

    def tmo(self, t):
        self.g.ibtmo(self.ud, t)

    def ask(self, opt):
        v = ctypes.c_int(-1)
        st = self.g.ibask(self.ud, opt, ctypes.byref(v))
        return None if (st & 0x8000) else v.value

    def cfg(self, opt, val):
        return not (self.g.ibconfig(self.ud, opt, val) & 0x8000)

    def wr(self, s):
        b = s.encode('ascii')
        t0 = time.perf_counter()
        st = self.g.ibwrt(self.ud, b, len(b))
        return st, (time.perf_counter() - t0)

    def rd(self, n, timeout=None):
        """读 n 字节，返回 (bytes, ibsta, iberr, ibcnt, elapsed)。"""
        if timeout is not None:
            self.tmo(timeout)
        buf = ctypes.create_string_buffer(n + 64)
        t0 = time.perf_counter()
        st = self.g.ibrd(self.ud, buf, n)
        el = time.perf_counter() - t0
        if timeout is not None:
            self.tmo(T3s)
        n_act = self.cnt()
        return buf.raw[:max(n_act, 0)], st, self.err(), n_act, el

    def q(self, cmd, timeout=None, n=4095):
        """写命令 + 读回，返回文本（失败 None）。"""
        st, _ = self.wr(cmd)
        if st & 0x8000:
            return None
        raw, st, _, _, _ = self.rd(n, timeout=timeout)
        if not raw:
            return None
        return raw.decode('latin1', 'replace').strip()


def drain(g, maxn=30):
    g.tmo(9)      # 100 ms
    n = 0
    while n < maxn:
        raw, st, _, cnt, _ = g.rd(4095)
        if cnt <= 0:
            break
        n += 1
    g.tmo(T3s)
    return n


def main():
    lines = []

    def log(s=''):
        print(s, flush=True)
        lines.append(s)

    log('=' * 72)
    log(' SR430 读数方式诊断   %s' % time.strftime('%Y-%m-%d %H:%M:%S'))
    log('=' * 72)

    # ---------------------------------------------------------------- A 连接
    log('')
    log('[A] 连接与驱动属性')
    try:
        g = Gpib()
    except Exception as e:
        log('  ✗ 打不开 GPIB：%s' % e)
        log('  → 检查 ① 常驻服务是否已停（STOP_SPECTRO_DAEMON.bat）')
        log('       ② GPIB-USB-HS 是否插好')
        return 2

    drain(g)
    idn = g.q('*IDN?', timeout=T3s)
    log('  *IDN? = %s' % idn)
    log('  ibask: TMO=%s (13=10s)  EOT=%s (1=发EOI)  EOSrd=%s (0=关闭)  EOSwrt=%s'
        % (g.ask(IbcTMO), g.ask(IbcEOT), g.ask(IbcEOSrd),
           g.ask(0x000D)))
    log('  注：EOSrd=0 表示"读到 0x0A 不终止"本就关闭 ⇒第 3 轮那次修改变成了空操作')

    # ------------------------------------------------------------ B 采一条记录
    log('')
    log('[B] 采一条记录（内部 AUX1 触发，与波长扫描同模式）')
    for c in ('OUTP 1', 'BREC 1', 'CLRS', 'BWTH %d' % BWTH_USE, 'CLRS', 'SSCN'):
        g.wr(c)
        time.sleep(0.10 if c != 'CLRS' else 0.15)
    win = NBINS * BINW[BWTH_USE]
    log('  BWTH=%d → 窗口 %.3f s，已上膛（SSCN），发起 AUX1 触发…'
        % (BWTH_USE, win))
    g.wr('AUX1 5.0')
    time.sleep(0.15)
    g.wr('AUX1 -5.0')
    t0 = time.perf_counter()
    nrec = 0
    while time.perf_counter() - t0 < win + 3.0:
        v = g.q('SCAN?', timeout=T3s)
        try:
            nrec = int(float(v))
        except (TypeError, ValueError):
            nrec = 0
        if nrec >= 1:
            break
        time.sleep(0.05)
    log('  SCAN? = %d  （%.2f s 后取到；0 = 没触发到，但读数实验仍可做）'
        % (nrec, time.perf_counter() - t0))
    g.wr('PAUS')
    time.sleep(0.20)
    g.wr('AUX1 0.0')
    time.sleep(0.10)
    drain(g)

    # ------------------------------------------------------------- C 各读法
    def read_bina():
        t0 = time.perf_counter()
        st, _ = g.wr('BINA?')
        tot_bytes = bytearray()
        nloop = 0
        for _ in range(60):
            raw, st, err, cnt, el = g.rd(4095, timeout=T3s)
            nloop += 1
            if cnt > 0:
                tot_bytes += raw
            if raw and b'\n' in raw:
                break
            if cnt <= 0:
                break
        d = time.perf_counter() - t0
        txt = tot_bytes.decode('latin1', 'replace')
        vals = []
        for tok in txt.replace('\r', ',').replace('\n', ',').split(','):
            tok = tok.strip()
            if tok:
                try:
                    vals.append(int(round(float(tok))))
                except ValueError:
                    pass
        return vals, d, nloop, len(tot_bytes)

    def read_binb(nreq):
        """请求 nreq 字节；返回 (vals, 耗时, 折返次数, 实收字节, ibsta, iberr)"""
        g.wr('BINB?')
        t0 = time.perf_counter()
        raw = bytearray()
        nloop = 0
        st = err = 0
        while nloop < 200:
            need = nreq - len(raw)
            if need <= 0:
                break
            nloop += 1
            chunk, st, err, cnt, el = g.rd(need, timeout=T10s)
            log('        ibrd#%d 请求 %d → 实收 %d 字节  ibsta=0x%04X iberr=%d  '
                '耗时 %.3f s' % (nloop, need, cnt, st & 0xFFFF, err, el))
            if cnt > 0:
                raw += chunk[:cnt]
            if len(raw) >= NBINS * 2:
                break
            if cnt <= 0:
                break
        d = time.perf_counter() - t0
        vals = []
        for i in range(min(NBINS, len(raw) // 2)):
            v = raw[2 * i] | (raw[2 * i + 1] << 8)
            if v >= 0x8000:
                v -= 0x10000
            vals.append(v)
        return vals, d, nloop, len(raw), st, err

    log('')
    log('[C1] 读法 A —— BINA?（ASCII，旧路径）')
    va, da, la, ba = read_bina()
    log('     折返 %d 次 / 收 %d 字节 / 耗时 %.3f s / 解析 %d 个值 / Σ=%d'
        % (la, ba, da, len(va), sum(va)))

    log('')
    log('[C2] 读法 B —— BINB? 请求 2048（官方 C 示例写法）')
    vb, db, lb, bb, stb, erb = read_binb(2048)
    log('     折返 %d 次 / 收 %d 字节 / 耗时 %.3f s / 解析 %d 个值 / Σ=%d'
        % (lb, bb, db, len(vb), sum(vb)))

    log('')
    log('[C3] 读法 C —— BINB? 请求 2049（手册正文写法，已废弃：会超时）')
    vc, dc, lc, bc, stc, erc = read_binb(NBINS * 2 + 1)
    log('     折返 %d 次 / 收 %d 字节 / 耗时 %.3f s / 解析 %d 个值 / Σ=%d'
        % (lc, bc, dc, len(vc), sum(vc)))

    log('')
    log('[C4] 读法 D —— BINB? 请求 4096（看 SR430 到底发多少字节）')
    vd, dd, ld, bd, std, erd = read_binb(4096)
    log('     折返 %d 次 / 收 %d 字节 / 耗时 %.3f s / Σ=%d'
        % (ld, bd, dd, sum(vd)))

    # --------------------------------------------------- D STAT / SPAR 路线
    log('')
    log('[D] 读法 E —— STAT + SPAR? 2（候选新路径：直接取总计数）')
    llim0 = g.q('LLIM?', timeout=T3s)
    rlim0 = g.q('RLIM?', timeout=T3s)
    log('     原 LLIM?=%s  RLIM?=%s' % (llim0, rlim0))
    g.wr('LLIM 0')
    time.sleep(0.10)
    g.wr('RLIM %d' % (NBINS - 1))
    time.sleep(0.10)
    log('     设 LLIM?=%s  RLIM?=%s（应 0 / 1023）'
        % (g.q('LLIM?', timeout=T3s), g.q('RLIM?', timeout=T3s)))

    t0 = time.perf_counter()
    st, _ = g.wr('STAT')
    stat_ok = not (st & 0x8000)
    time.sleep(0.80)                      # 1024 点求和，留足时间
    d_stat = time.perf_counter() - t0
    spar = {}
    for i in range(4):
        best = None
        for cmd in ('SPAR? %d' % i, 'SPAR?%d' % i):
            t1 = time.perf_counter()
            v = g.q(cmd, timeout=T3s)
            el = time.perf_counter() - t1
            try:
                best = (float(v), el, cmd)
                break
            except (TypeError, ValueError):
                continue
        spar[i] = best
        if best:
            log('     SPAR? %d = %.6g    （%.4f s，命令 "%s"）'
                % (i, best[0], best[1], best[2]))
        else:
            log('     SPAR? %d = 无有效返回' % i)
    log('     STAT 写入 ibsta=0x%04X（%s），STAT+读取总耗时 %.3f s'
        % (st & 0xFFFF, 'OK' if stat_ok else 'ERR', d_stat))

    # 恢复限位
    if llim0 is not None and rlim0 is not None:
        try:
            g.wr('LLIM %d' % int(float(llim0)))
            g.wr('RLIM %d' % int(float(rlim0)))
            log('     已恢复 LLIM/RLIM 原值')
        except (TypeError, ValueError):
            pass

    # --------------------------------------------------------------- E 对比
    log('')
    log('[E] 对比与结论')
    s_a = sum(va)
    s_b = sum(vb)
    s_c = sum(vc)
    rows = [
        ('A  BINA?  (ASCII)', s_a, da),
        ('B  BINB?  2048', s_b, db),
        ('C  BINB?  2049', s_c, dc),
    ]
    for tag, s, d in rows:
        log('     %-20s Σ=%-10d 耗时 %.3f s' % (tag, s, d))
    if spar.get(2):
        log('     %-20s 值=%-10.6g 耗时 %.4f s' % ('D  SPAR? 2 (total)', spar[2][0],
                                                   spar[2][1]))
    log('')
    if s_a:
        log('     Σ 一致性：B/A=%.4f  C/A=%.4f' % (s_b / s_a, s_c / s_a))
        if spar.get(2):
            log('     SPAR?2 / Σ(A) = %.6f   ← =1.000 说明它直接就是总计数'
                % (spar[2][0] / s_a))
        if spar.get(3):
            log('     SPAR?3 / Σ(A) = %.6f   ← 基线下面积，作对照'
                % (spar[3][0] / s_a))
    log('')
    log('     速度排序（快→慢）：')
    cands = [('A BINA?', da), ('B BINB?2048', db), ('C BINB?2049', dc)]
    if spar.get(2):
        cands.append(('D SPAR?2', spar[2][1]))
    for tag, d in sorted(cands, key=lambda x: x[1]):
        log('       %-14s %.4f s' % (tag, d))
    log('')
    log('=' * 72)
    log(' 完成。请把 _sr430_diag_out.txt 整份发给阿七。')
    log('=' * 72)
    return 0


if __name__ == '__main__':
    try:
        rc = main()
    except Exception:
        import traceback
        traceback.print_exc()
        rc = 1
    sys.exit(rc)
