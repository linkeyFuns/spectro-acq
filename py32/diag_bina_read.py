# -*- coding: utf-8 -*-
"""诊断 BINA? 的分块读取：看每次 ibrd 究竟拿到多少字节、在哪里断"""
import ctypes
import re
import time

g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
    getattr(g, fn).restype = ctypes.c_int
g.ibdev.argtypes = [ctypes.c_int] * 6
g.ibdev.restype = ctypes.c_int
g.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibwrt.restype = ctypes.c_int
g.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibrd.restype = ctypes.c_int

ERR = 0x8000
T1S, T10S = 11, 13
ud = g.ibdev(0, 8, 0, T1S, 1, 0)


def w(m=''):
    print(m, flush=True)


def qry(c, timeout=T1S):
    g.ibtmo(ud, timeout)
    if g.ibwrt(ud, c.encode('ascii'), len(c)) & ERR:
        g.ibtmo(ud, T1S)
        return None
    b = ctypes.create_string_buffer(8192)
    r = g.ibrd(ud, b, 8191)
    n = g.ThreadIbcntl()
    g.ibtmo(ud, T1S)
    if r & ERR:
        return None
    return b.raw[:n].decode('latin1').strip()


w('=' * 74)
w(' BINA? 分块读取诊断')
w('=' * 74)
idn = qry('*IDN?')
w(' 设备: %s' % idn)
w()

# --- A. 先看几个小响应的读取是否正常 ---
w(' [A] 小响应读取检查（验证基本读写通道）')
for c in ('BWTH?', 'BREC?', 'SCAN?', 'ERRS?', '*STB?', 'MCSS?'):
    v = qry(c)
    w('     %-7s -> %r' % (c, v))
w()

# --- B. 统计当前 SCAN?（决定记录数）---
sc = qry('SCAN?')
w(' [B] 当前 SCAN? = %s' % sc)
w()

# --- C. BINA? 逐块读，打印每块大小与边界 ---
w(' [C] BINA? 分块读取实况')
g.ibtmo(ud, T10S)
if g.ibwrt(ud, b'BINA?', 5) & ERR:
    w('     ✗ 写 BINA? 失败')
    raise SystemExit(1)

total = b''
for k in range(40):
    buf = ctypes.create_string_buffer(8192)
    r = g.ibrd(ud, buf, 8191)
    n = g.ThreadIbcntl()
    ie = g.ThreadIberr()
    w('     读#%-2d ibsta=0x%04X iberr=%-2d ibcntl=%-6d %s'
      % (k + 1, r & 0xFFFF, ie, n, '[ERR位]' if r & ERR else ''))
    if r & ERR:
        break
    if n <= 0:
        w('        (ibcntl<=0，终止)')
        break
    chunk = buf.raw[:n]
    total += chunk
    w('        头50: %r' % chunk[:50])
    w('        尾30: %r' % chunk[-30:])
    if b'\n' in chunk:
        w('        ★ 本块含换行 -> 数据结束')
        break
g.ibtmo(ud, T1S)

w()
w(' [D] 汇总')
w('     总字节数        = %d' % len(total))
txt = total.decode('latin1')
w('     逗号数          = %d' % txt.count(','))
w('     换行数          = %d' % txt.count('\n'))
nums = [t for t in re.split(r'[,\r\n]+', txt) if t.strip()]
w('     可解析数值个数  = %d' % len(nums))
if nums:
    w('     前8个           = %s' % nums[:8])
    w('     后8个           = %s' % nums[-8:])
    try:
        iv = [int(round(float(x))) for x in nums]
        w('     数值和          = %d' % sum(iv))
    except ValueError as e:
        w('     有非数值 token: %r' % e)
w()
w(' 判读：若逗号数 << 1023 而通道正常，说明 SR430 一次 BINA? 并不返回全部 bin，')
w('       需要按手册 DATA TRANSFER 章节的方式处理（例如分次请求或改变读取策略）。')
w('=' * 74)
