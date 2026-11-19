# -*- coding: utf-8 -*-
"""
确保 C:\\National Instruments 是一个指向
C:\\Program Files (x86)\\National Instruments 的目录联接（junction）。

· junction 不需要 SeCreateSymbolicLinkPrivilege，只要父目录可写 —— 本机 C:\\ 根目录默认可写
· 本机沙箱里 os.symlink 会"假成功"（返回成功但只建出空目录），所以走 DeviceIoControl
· 本脚本是【幂等】的：已存在且可用就直接跳过，可以反复运行
"""
import os, sys, struct, ctypes
from ctypes import wintypes

LINK   = r'C:\National Instruments'
TARGET = r'C:\Program Files (x86)\National Instruments'

GENERIC_WRITE                = 0x40000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 0x1, 0x2
OPEN_EXISTING                = 3
FILE_FLAG_BACKUP_SEMANTICS   = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FSCTL_SET_REPARSE_POINT      = 0x000900A4
IO_REPARSE_TAG_MOUNT_POINT   = 0xA0000003

CHECKS = [
    r'Shared\LabVIEW Run-Time\2011\lvrt.dll',
    r'Shared\LabVIEW Run-Time\2010\lvrt.dll',
    r'Shared\LabVIEW Run-Time\2009\lvrt.dll',
    r'MAX\NIMax.exe',
    r'Shared\License Manager\Bin\lmgrd.exe',
    r'Shared\nicont.dll',
]


def w(m):
    print(m, flush=True)


def verify():
    ok = bad = 0
    for rel in CHECKS:
        p = os.path.join(LINK, rel)
        if os.path.isfile(p):
            w('    OK    %-48s %d B' % (rel, os.path.getsize(p)))
            ok += 1
        else:
            w('    MISS  %s' % rel)
            bad += 1
    return ok, bad


def make_junction(link, target):
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)

    CreateFileW = k32.CreateFileW
    CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                            wintypes.HANDLE]
    CreateFileW.restype = wintypes.HANDLE

    DeviceIoControl = k32.DeviceIoControl
    DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    DeviceIoControl.restype = wintypes.BOOL

    CloseHandle = k32.CloseHandle

    os.mkdir(link)

    sub_b = ('\\??\\' + target).encode('utf-16-le')
    prn_b = target.encode('utf-16-le')
    path_buf = sub_b + b'\x00\x00' + prn_b + b'\x00\x00'
    rd = struct.pack('<HHHH', 0, len(sub_b), len(sub_b) + 2, len(prn_b)) + path_buf
    buf = struct.pack('<IHH', IO_REPARSE_TAG_MOUNT_POINT, len(rd), 0) + rd

    h = CreateFileW(link, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                    None, OPEN_EXISTING,
                    FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, None)
    if not h or h == ctypes.c_void_p(-1).value:
        raise OSError('CreateFileW 失败 GetLastError=%d' % ctypes.get_last_error())

    ret = wintypes.DWORD(0)
    arr = ctypes.create_string_buffer(buf, len(buf))
    ok = DeviceIoControl(h, FSCTL_SET_REPARSE_POINT, arr, len(buf), None, 0,
                         ctypes.byref(ret), None)
    err = ctypes.get_last_error()
    CloseHandle(h)
    if not ok:
        raise OSError('DeviceIoControl 失败 GetLastError=%d' % err)


w('=== 检查 %s ===' % LINK)
w('')

need_create = False
if os.path.isdir(LINK):
    usable = os.path.isfile(os.path.join(LINK, CHECKS[0]))
    if usable:
        w('[0] 旧路径已存在且可用 → 跳过创建')
    else:
        n = 0
        try:
            n = len(os.listdir(LINK))
        except OSError:
            n = -1
        if n == 0:
            os.rmdir(LINK)
            w('[0] 旧路径是空目录，已删除，准备重建')
            need_create = True
        else:
            w('[0] 旧路径是【非空真实目录】（%d 项），不动它，仅做验证' % n)
else:
    w('[0] 旧路径不存在 → 准备创建')
    need_create = True

if need_create:
    if not os.path.isdir(TARGET):
        w('[!] 目标目录不存在，中止: %s' % TARGET)
        sys.exit(1)
    try:
        make_junction(LINK, TARGET)
        w('[1] junction 创建成功')
    except Exception as e:
        w('[1] junction 创建失败: %r' % e)
        sys.exit(1)

w('')
w('=== 通过旧路径验证关键文件 ===')
ok, bad = verify()
w('')
w('    reachable=%d  missing=%d' % (ok, bad))
w('')
w('============ %s ============' % ('SUCCESS' if bad == 0 else 'WARNING'))
