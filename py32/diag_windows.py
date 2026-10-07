# -*- coding: utf-8 -*-
"""
诊断正在运行的原版 exe：
  1) 它打开了哪些 VI（LabVIEW exe 的子窗口标题 = VI 名）
  2) 它有没有加载 GPIB / VISA 相关模块（没加载 = 压根没碰 GPIB 链路）
  3) 它的命令行 / 工作目录
纯只读观察，不触碰被诊断的进程。
"""
import ctypes
import ctypes.wintypes as wt

k32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
psapi = ctypes.windll.psapi

TARGETS = ('应用程序.exe', '寿命测量.exe', 'labview.exe')

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010


def find_processes():
    arr = (ctypes.c_ulong * 4096)()
    need = ctypes.c_ulong()
    psapi.EnumProcesses(ctypes.byref(arr), ctypes.sizeof(arr),
                        ctypes.byref(need))
    found = {}
    for i in range(need.value // ctypes.sizeof(ctypes.c_ulong)):
        pid = arr[i]
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ,
                            False, pid)
        if not h:
            continue
        buf = ctypes.create_unicode_buffer(512)
        if psapi.GetModuleBaseNameW(h, buf, 512):
            name = buf.value
            for t in TARGETS:
                if t.lower() in name.lower():
                    found.setdefault(name, []).append(pid)
        k32.CloseHandle(h)
    return found


WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]


def windows_of(pids):
    rows = []

    def child_cb(hwnd, lparam):
        ln = user32.GetWindowTextLengthW(hwnd)
        if ln > 0:
            b = ctypes.create_unicode_buffer(ln + 2)
            user32.GetWindowTextW(hwnd, b, ln + 1)
            rows.append(('    └─ 子', b.value))
        return True

    child_proc = WNDENUMPROC(child_cb)

    def top_cb(hwnd, lparam):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            ln = user32.GetWindowTextLengthW(hwnd)
            b = ctypes.create_unicode_buffer(ln + 2)
            user32.GetWindowTextW(hwnd, b, ln + 1)
            vis = '可见' if user32.IsWindowVisible(hwnd) else '隐藏'
            rows.append(('  顶层[%s]' % vis, b.value or '(无标题)'))
            user32.EnumChildWindows(hwnd, child_proc, 0)
        return True

    user32.EnumWindows(WNDENUMPROC(top_cb), 0)
    return rows


GPIB_KEYS = ('visa', 'gpib', 'ni488', '488', 'lvrt', 'lvanlys')


def modules_of(pid):
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return None, []
    arr = (ctypes.c_ulong * 2048)()
    need = ctypes.c_ulong()
    if not psapi.EnumProcessModules(h, ctypes.byref(arr), ctypes.sizeof(arr),
                                    ctypes.byref(need)):
        k32.CloseHandle(h)
        return None, []
    n = need.value // ctypes.sizeof(ctypes.c_ulong)
    buf = ctypes.create_unicode_buffer(1024)
    mods = []
    for i in range(n):
        if psapi.GetModuleBaseNameW(h, arr[i], buf, 1024):
            mods.append(buf.value)
    k32.CloseHandle(h)
    return n, mods


def main():
    procs = find_processes()
    if not procs:
        print('未发现正在运行的目标进程（应用程序.exe / 寿命测量.exe / LabVIEW）。')
        print('→ 请先启动原版 exe，并保持运行，再跑本脚本。')
        return

    print('=' * 70)
    print(' 运行中的目标进程')
    print('=' * 70)
    for name, pids in procs.items():
        print('\n### %s   PIDs=%s' % (name, pids))
        for pid in pids:
            for kind, title in windows_of([pid]):
                print('%s  %s' % (kind, title))

        for pid in pids:
            n, mods = modules_of(pid)
            if n is None:
                print('   （无法读取模块列表，可能权限不足）')
                continue
            gpib = [m for m in mods
                    if any(k in m.lower() for k in GPIB_KEYS)]
            print('\n  模块总数: %d' % n)
            print('  与仪器通信相关的模块:')
            if gpib:
                for m in sorted(set(gpib)):
                    print('    ✓ %s' % m)
            else:
                print('    ✗ 一个都没有 → 该进程**没有加载** VISA / GPIB 库')

    print()
    print('=' * 70)
    print(' 判读')
    print('=' * 70)
    print(' · 有 visa32/visa 之类模块  → 程序初始化了 VISA，可能已连 SR430')
    print(' · 只有 lvrt/lvanlys        → 只是 LabVIEW 运行引擎，尚未碰仪器')
    print(' · 子窗口标题 = 已打开的 VI 名（如 硬件配置.vi / 数据测试（积分）.vi）')


if __name__ == '__main__':
    main()
