# -*- coding: utf-8 -*-
"""
SR430 完整参数快照（只读）
GPIB0 地址 8。仅发送带 ? 的查询命令；绝不发送设置类命令
（严禁 CLRS / SSCN / TRLV x / DCLV x / OUTP x 等）。
"""
import ctypes
import time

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

ERR = 0x8000
PAD = 8


def mkdev(timeout):
    return gpib.ibdev(0, PAD, 0, timeout, 1, 0)


ud = mkdev(11)          # T1s
print('GPIB0::%d  ud=%d' % (PAD, ud))


def query(cmd, timeout=11):
    """只读查询；超时的命令单独用短超时，避免整体拖慢"""
    global ud
    time.sleep(0.1)
    w = gpib.ibwrt(ud, cmd.encode('ascii'), len(cmd))
    if w & ERR:
        return None
    buf = ctypes.create_string_buffer(2048)
    r = gpib.ibrd(ud, buf, 2047)
    if r & ERR:
        return None
    return buf.value.decode('latin1').strip()


# BWTH 档位表（官方手册）
BWTH_TBL = {0: '5 ns', 1: '40 ns', 2: '80 ns', 3: '160 ns', 4: '320 ns',
            5: '640 ns', 6: '1.28 us', 7: '2.56 us', 8: '5.12 us',
            9: '10.24 us', 10: '20.48 us', 11: '40.96 us', 12: '81.92 us',
            13: '163.84 us', 14: '327.68 us', 15: '655.36 us',
            16: '1.3107 ms', 17: '2.6214 ms', 18: '5.2429 ms', 19: '10.486 ms'}

print()
print('=' * 74)
print(' SR430 参数快照   (只读查询, 未修改任何设置)')
print(' 序列号: SR430 s/n01108  ver111   GPIB0::8')
print('=' * 74)

groups = [
    ('识别/接口', ['*IDN?', 'OUTP?']),
    ('电平 (LEVELS)', ['TRLV?', 'TRSL?', 'DCLV?', 'DCSL?', 'AUX1?', 'AUX2?']),
    ('模式 (MODE)', ['BCLK?', 'BWTH?', 'BREC?', 'RSCN?', 'BOFF?', 'ACMD?',
                     'TCNT?', 'PTOG?']),
    ('显示 (DISPLAY)', ['HSCL?', 'VSCL?', 'CURS?', 'CURW?', 'CURM?', 'GRID?']),
    ('设置 (SETUP)', ['KCLK?', 'ALRM?']),
    ('状态', ['*STB?', '*ESR?', 'MCSS?', 'ERRS?']),
]

snap = {}
for gname, cmds in groups:
    print('\n--- %s ---' % gname)
    for c in cmds:
        v = query(c)
        snap[c] = v
        extra = ''
        if c == 'BWTH?' and v not in (None, ''):
            try:
                extra = '   -> %s' % BWTH_TBL.get(int(v), '?')
            except ValueError:
                pass
        if c == 'BREC?' and v not in (None, ''):
            try:
                extra = '   -> %d bins (%dk)' % (int(v) * 1024, int(v))
            except ValueError:
                pass
        if c == 'OUTP?':
            extra = '   (1=GPIB, 0=RS232)'
        if c == 'TRSL?' or c == 'DCSL?':
            extra = '   (0=上升, 1=下降)'
        if c == 'BCLK?':
            extra = '   (0=内部, 1=外部)'
        print('  %-9s -> %-18s%s' % (c, v if v is not None else '(无响应)', extra))

print()
print('=' * 74)
print(' 与《初始化寿命测量参数文件》逐项对照')
print('=' * 74)
rows = [
    ('触发阈值电平', '参数文件: 0.2 V', 'TRLV?', 'V (直接数值)'),
    ('触发沿',       '参数文件: 下降沿', 'TRSL?', '1=下降'),
    ('鉴别器电平',   '参数文件: -0.002 V', 'DCLV?', 'V (直接数值)'),
    ('鉴别器沿',     '参数文件: 下降沿', 'DCSL?', '1=下降'),
    ('门宽(Bin Width)', '参数文件: 5 ns', 'BWTH?', '档位->查上表'),
    ('记录长度',     '参数文件: 1K', 'BREC?', 'i*1024 bins'),
    ('扫描次数',     '参数文件: 10', 'RSCN?', 'records/scan'),
    ('触发偏置',     '参数文件: 0', 'BOFF?', '0~16320 步进16'),
]
print('  %-16s %-18s %-10s %s' % ('参数项', '参数文件记载', '命令', '实测值'))
for name, expect, cmd, note in rows:
    print('  %-16s %-18s %-10s %s' % (name, expect, cmd, snap.get(cmd, '(无)')))

print()
print('=' * 74)
print(' 全部为查询命令, SR430 设置与数据未发生任何改变。')
print('=' * 74)
