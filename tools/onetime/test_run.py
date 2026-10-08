# -*- coding: utf-8 -*-
"""受控实测：启动原程序，判断能否正常运行（自动收尾，不留残留进程）"""
import subprocess, time, os, ctypes, ctypes.wintypes as wt

W = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24"
TARGETS = [
    os.path.join(W, r"LAB_src\LAB\寿命测量应用程序新\应用程序.exe"),
    os.path.join(W, r"寿命测量_pkg\寿命测量\寿命测量.exe"),
]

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
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            res.append((buf.value, cls.value))
        return True
    user32.EnumWindows(EnumProc(cb), 0)
    return res

for exe in TARGETS:
    if not os.path.exists(exe):
        print(f"✗ 不存在: {exe}"); continue
    print("=" * 74)
    print(f"测试启动: {os.path.basename(exe)}   ({os.path.getsize(exe):,} 字节)")
    print("=" * 74)
    try:
        p = subprocess.Popen([exe], cwd=os.path.dirname(exe))
    except Exception as e:
        print("  ✗ 启动失败:", e); continue
    print(f"  已启动，PID={p.pid}，等待 12 秒…")
    time.sleep(12)
    rc = p.poll()
    if rc is None:
        wins = windows_of(p.pid)
        print(f"  ✓ 进程存活（未退出）")
        if wins:
            for t, c in wins[:5]:
                print(f"      窗口: 标题={t!r}  类={c!r}")
        else:
            print("      未见可见窗口（可能仍在初始化或窗口未显示）")
        # 收尾
        p.terminate()
        time.sleep(2)
        if p.poll() is None:
            p.kill()
        print("  → 已结束测试进程")
    else:
        print(f"  ✗ 进程已退出，返回码 = {rc} (0x{rc & 0xffffffff:08x})")
    print()
