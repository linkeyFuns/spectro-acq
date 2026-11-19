# -*- coding: utf-8 -*-
"""SR430 command probe v2 - drains the GPIB buffer after every read.

v1 lesson: BINA? dumps ~14 KB of count data; reading only 255 bytes leaves the
rest queued, so every following query returns leftover garbage. Drain always.
"""
import ctypes

g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
    try:
        getattr(g, fn).restype = ctypes.c_int
    except AttributeError:
        pass
g.ibdev.argtypes = [ctypes.c_int] * 6
g.ibdev.restype = ctypes.c_int
g.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibwrt.restype = ctypes.c_int
g.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibrd.restype = ctypes.c_int
g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
g.ibtmo.restype = ctypes.c_int

ud = g.ibdev(0, 8, 0, 11, 1, 0)
print('GPIB ud =', ud)
TMO_FAST, TMO_NORM = 8, 10          # 8 = 100 ms, 10 = 1 s
g.ibtmo(ud, TMO_NORM)


def _drain(maxn=80):
    """read and discard everything pending"""
    g.ibtmo(ud, TMO_FAST)
    n = 0
    while n < maxn:
        b = ctypes.create_string_buffer(8192)
        g.ibrd(ud, b, 8191)
        if not b.value:
            break
        n += 1
    g.ibtmo(ud, TMO_NORM)
    return n


def ask(cmd, keep=200):
    _drain()
    b = ctypes.create_string_buffer(1024)
    g.ibwrt(ud, cmd.encode('ascii'), len(cmd))
    g.ibrd(ud, b, 1023)
    r = b.value.decode('latin1').strip()
    extra = _drain()
    shown = r[:keep] + (' …(%d chars)' % len(r) if len(r) > keep else '')
    return shown, extra


cmds = ['*IDN?', '*ESR?', '*STB?', 'ACMD?', 'BCLK?', 'BOFF?', 'BREC?',
        'BWTH?', 'DCLV?', 'DCSL?', 'OUTP?', 'RSCN?', 'TRLV?', 'TRSL?',
        'AUX1?', 'AUX2?', 'MCSS?', 'SSCN?', 'GATE?', 'CONF?', 'DSPL?',
        'SCL?', 'CRST?', 'MSKD?', 'THRS?', 'NEWC?', 'BINA?']

print()
print('%-10s %-34s %s' % ('CMD', 'RESPONSE', 'DRAINED'))
print('-' * 62)
for c in cmds:
    r, extra = ask(c)
    print('%-10s %-34s %d chunk(s)' % (c, r if r else '(no response)', extra))

print()
print('--- AUX: alternate query syntax (SR430 manual form) ---')
for c in ['AUXV?1', 'AUXV?2', 'AUXV? 1', 'AUXV?']:
    r, extra = ask(c)
    print('%-10s %-34s %d chunk(s)' % (c, r if r else '(no response)', extra))
