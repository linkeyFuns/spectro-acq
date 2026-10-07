# -*- coding: utf-8 -*-
"""
针对正在运行的原版 exe：确认它 ①是哪个文件 ②加载了哪些与仪器通信相关的模块。
模块列表能直接回答"程序到底有没有初始化 GPIB/VISA"。
"""
import ctypes
import ctypes.wintypes as wt

k32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
psapi = ctypes.windll.psapi

WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]

pids = {}


def cb(hwnd, lparam):
    ln = user32.GetWindowTextLengthW(hwnd)
    if ln > 0:
        b = ctypes.create_unicode_buffer(ln + 2)
        user32.GetWindowTextW(hwnd, b, ln + 1)
        t = b.value
        if ('寿命测量' in t) or ('应用程序' in t and 'GDI' not in t):
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.setdefault(pid.value, []).append(t)
    return True


user32.EnumWindows(WNDENUMPROC(cb), 0)

if not pids:
    print('未找到窗口标题含「寿命测量 / 应用程序」的进程。')
    raise SystemExit(0)

k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD,
                                           ctypes.c_wchar_p,
                                           ctypes.POINTER(wt.DWORD)]
k32.QueryFullProcessImageNameW.restype = wt.BOOL
psapi.EnumProcessModulesEx.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD,
                                       ctypes.POINTER(wt.DWORD), wt.DWORD]
psapi.EnumProcessModulesEx.restype = wt.BOOL

ACCESS = 0x1000 | 0x0010 | 0x0400     # QUERY_LIMITED | VM_READ | QUERY_INFO
LIST_MODULES_ALL = 0x03

KEYS = ('visa', 'gpib', 'ni488', '488', 'lvrt', 'lvanlys', 'niVi', 'nipal',
        'serpdrv', 'visa32', 'mcc', 'cbw', 'gpib-32')

for pid, titles in pids.items():
    print('=' * 74)
    print('PID %d   窗口: %s' % (pid, ' | '.join(dict.fromkeys(titles))))
    print('=' * 74)

    h = k32.OpenProcess(ACCESS, False, pid)
    if not h:
        print('  OpenProcess 失败 (err=%d)，试只读查询权限…' % k32.GetLastError())
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            print('  仍失败 (err=%d)' % k32.GetLastError())
            continue

    # --- 可执行文件路径 ---
    buf = ctypes.create_unicode_buffer(1024)
    size = wt.DWORD(1024)
    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
        print('  可执行文件: %s' % buf.value)
    else:
        print('  可执行文件: (读取失败 err=%d)' % k32.GetLastError())

    # --- 模块列表 ---
    arr = (ctypes.c_ulong * 4096)()
    need = wt.DWORD()
    ok = psapi.EnumProcessModulesEx(h, ctypes.byref(arr), ctypes.sizeof(arr),
                                    ctypes.byref(need), LIST_MODULES_ALL)
    if not ok:
        print('  EnumProcessModulesEx 失败 (err=%d)' % k32.GetLastError())
        k32.CloseHandle(h)
        continue

    n = need.value // ctypes.sizeof(ctypes.c_ulong)
    mbuf = ctypes.create_unicode_buffer(1024)
    mods = []
    for i in range(n):
        if psapi.GetModuleBaseNameW(h, arr[i], mbuf, 1024):
            mods.append(mbuf.value)
    k32.CloseHandle(h)

    print('  已加载模块数: %d' % n)
    hits = sorted(set(m for m in mods
                      if any(k.lower() in m.lower() for k in KEYS)))
    print()
    print('  ★ 与仪器通信/运行引擎相关的模块:')
    if hits:
        for m in hits:
            print('      %s' % m)
    else:
        print('      (无)')

    print()
    print('  全部模块:')
    for m in sorted(set(mods)):
        print('      %s' % m)
    break

print()
print('=' * 74)
print(' 判读')
print('=' * 74)
print(' · 有 visa32.dll / visa 类  → 程序初始化了 VISA,可能已连 SR430')
print(' · 有 gpib-32.dll           → 直接用了 NI-488.2')
print(' · 只有 lvrt.dll / lvanlys   → 只是 LabVIEW 运行时,尚未碰仪器')
