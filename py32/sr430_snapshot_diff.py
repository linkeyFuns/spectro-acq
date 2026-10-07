# -*- coding: utf-8 -*-
"""
SR430 快照 + 差异对比（只读）
用法:
    python sr430_snapshot_diff.py 基线            # 存一份快照到 现场验证_SR430快照/基线.json
    python sr430_snapshot_diff.py 原版exe后        # 存快照并与「基线」逐项 diff
    python sr430_snapshot_diff.py after --vs before  # 与任意标签的快照对比（默认对 基线）

只发送带 ? 的查询命令，不修改 SR430 任何设置或数据。
"""
import ctypes
import json
import os
import sys
import time

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..',
                    '现场验证_SR430快照')
BASE = os.path.normpath(BASE)

BWTH_TBL = {0: '5 ns', 1: '40 ns', 2: '80 ns', 3: '160 ns', 4: '320 ns',
            5: '640 ns', 6: '1.28 us', 7: '2.56 us', 8: '5.12 us',
            9: '10.24 us', 10: '20.48 us', 11: '40.96 us', 12: '81.92 us',
            13: '163.84 us', 14: '327.68 us', 15: '655.36 us',
            16: '1.3107 ms', 17: '2.6214 ms', 18: '5.2429 ms', 19: '10.486 ms'}

CMDS = ['*IDN?', 'OUTP?',
        'TRLV?', 'TRSL?', 'DCLV?', 'DCSL?', 'AUX1?', 'AUX2?',
        'BCLK?', 'BWTH?', 'BREC?', 'RSCN?', 'BOFF?', 'ACMD?', 'TCNT?', 'PTOG?',
        '*STB?', '*ESR?', 'MCSS?', 'ERRS?']


def connect():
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
    ud = gpib.ibdev(0, 8, 0, 11, 1, 0)   # 地址 8, T1s
    if ud < 0:
        raise SystemExit('无法打开 GPIB0::8')
    return gpib, ud


def query(gpib, ud, cmd):
    time.sleep(0.1)
    if gpib.ibwrt(ud, cmd.encode('ascii'), len(cmd)) & 0x8000:
        return None
    buf = ctypes.create_string_buffer(2048)
    if gpib.ibrd(ud, buf, 2047) & 0x8000:
        return None
    return buf.value.decode('latin1').strip()


def human(cmd, v):
    """把原始值翻译成人类可读，便于判断差异是否有意义"""
    if v is None:
        return ''
    try:
        if cmd == 'BWTH?':
            return '= %s' % BWTH_TBL.get(int(v), '?')
        if cmd == 'BREC?':
            return '= %d bins (%dk)' % (int(v) * 1024, int(v))
    except ValueError:
        pass
    if cmd == 'OUTP?':
        return '(1=GPIB)'
    if cmd in ('TRSL?', 'DCSL?'):
        return '(0=上升 1=下降)'
    if cmd == 'BCLK?':
        return '(0=内部)'
    if cmd == 'ACMD?':
        return '(0=加 1=交替 2=外部)'
    return ''


def main():
    args = sys.argv[1:]
    label = '快照'
    for a in args:
        if not a.startswith('--'):
            label = a
            break
    vs = '基线'                                  # 默认对比对象（可 --vs 覆盖）
    if '--vs' in args:
        i = args.index('--vs')
        if i + 1 < len(args):
            vs = args[i + 1]
    os.makedirs(BASE, exist_ok=True)

    print('=' * 68)
    print(' SR430 只读快照  标签: %s' % label)
    print('=' * 68)

    try:
        gpib, ud = connect()
    except SystemExit as e:
        print('[失败]', e)
        print('  → 仪器是否被 LabVIEW / exe 占用？先关掉它们再跑本脚本。')
        raise

    snap = {}
    print('%-8s %-22s %s' % ('命令', '值', '换算'))
    for c in CMDS:
        v = query(gpib, ud, c)
        snap[c] = v
        print('%-8s %-22s %s' % (c, v if v is not None else '(无响应)', human(c, v)))

    out = os.path.join(BASE, '%s.json' % label)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)
    print('\n已保存:', out)

    # ---- 与对比对象 diff ----
    base_path = os.path.join(BASE, '%s.json' % vs)
    if label != vs and os.path.exists(base_path):
        with open(base_path, encoding='utf-8') as f:
            b = json.load(f)
        print()
        print('=' * 68)
        print(' 与「%s」差异' % vs)
        print('=' * 68)
        changed = 0
        print('%-8s %-22s %-22s %s' % ('命令', vs, label, '判定'))
        for c in CMDS:
            ov, nv = b.get(c), snap.get(c)
            if ov != nv:
                changed += 1
                print('%-8s %-22s %-22s %s' % (c, ov, nv, '★ 变了'))
        if changed == 0:
            print('(无差异 —— 程序启动/操作过程中未改动 SR430 任何参数)')
        else:
            print('\n共 %d 项发生变化。' % changed)
            print('判读:')
            print('  · TRLV 变成 -0.2 / BWTH 变成 0 / RSCN 变成 10')
            print('      → 程序确实按参数文件下发，且做了换算（符号/档位/÷1024）')
            print('  · 三项仍是原值')
            print('      → 程序不设这几项，或界面/文件字段另有含义')
    elif label != vs:
        print('\n(未找到对比文件 %s，本次仅记录，不做对比)' % base_path)


if __name__ == '__main__':
    main()
