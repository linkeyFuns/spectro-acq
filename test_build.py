# -*- coding: utf-8 -*-
"""受控实测：启动新编译的 exe，判断能否正常运行（自动收尾，不留残留进程）"""
import subprocess, time, os, ctypes, ctypes.wintypes as wt

NEW = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\LAB_work\LAB\builds\寿命测量积分\我的应用程序\寿命测量（积分）.exe"
OLD = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\LAB_src\LAB\寿命测量应用程序新\应用程序.exe"

user32 = ctypes.windll.user32

def windows_of(pid):
    res = []
    EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, lparam):
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            cl = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cl, 256)
            res.append((buf.value, cl.value))
        return True
    user32.EnumWindows(EnumProc(cb), 0)
    return res

for tag, exe in (('新编译产物', NEW), ('原版(对照)', OLD)):
    print('=' * 74)
    print(f'{tag}: {os.path.basename(exe)}   ({os.path.getsize(exe):,} 字节)')
    print('=' * 74)
    p = subprocess.Popen([exe], cwd=os.path.dirname(exe))
    print(f'  已启动 PID={p.pid}，等待 12 秒…')
    time.sleep(12)
    rc = p.poll()
    if rc is None:
        wins = windows_of(p.pid)
        print('  ✓ 进程存活')
        for t, c in wins[:5]:
            print(f'      窗口: {t!r}  类={c!r}')
        p.terminate(); time.sleep(2)
        if p.poll() is None:
            p.kill()
        print('  → 已结束测试进程')
    else:
        print(f'  ✗ 进程已退出，返回码 = {rc} (0x{rc & 0xffffffff:08x})')
    print()
