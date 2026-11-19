# -*- coding: utf-8 -*-
"""细粒度诊断：第二个实例到底经历了什么？
每 500ms 采样一次：B 是否还活着、有没有出现过窗口（含对话框）、何时退出
"""
import subprocess, time, os, ctypes, ctypes.wintypes as wt

EXE = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\LAB_work\LAB\builds\寿命测量积分\我的应用程序\寿命测量（积分）.exe"

k32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32


def windows_of(pid):
    res = []
    EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, lparam):
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            b = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, b, n + 1)
            c = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, c, 256)
            res.append((b.value, c.value))
        return True
    user32.EnumWindows(EnumProc(cb), 0)
    return res


a = subprocess.Popen([EXE], cwd=os.path.dirname(EXE))
print(f'实例 A PID={a.pid} 启动，等 12s 让它完全就绪 …')
time.sleep(12)
print(f'  A 存活={a.poll() is None}')
for t, c in windows_of(a.pid)[:4]:
    print(f'    A 窗口: {t!r} 类={c!r}')

print('\n启动实例 B，每 500ms 采样，最多 15s：')
b = subprocess.Popen([EXE], cwd=os.path.dirname(EXE))
seen = []
t0 = time.time()
while time.time() - t0 < 15:
    alive = b.poll() is None
    wins = windows_of(b.pid) if alive else []
    tag = '存活' if alive else f'已退出(码={b.poll()})'
    wtxt = ' | '.join(f'{t!r}/{c}' for t, c in wins) if wins else '无窗口'
    line = f'  t={time.time()-t0:4.1f}s  {tag}  {wtxt}'
    if line not in seen:
        seen.append(line)
        print(line)
    if not alive:
        break
    time.sleep(0.5)

print('\nA 是否还活着:', a.poll() is None)
for p in (a, b):
    if p.poll() is None:
        p.terminate(); time.sleep(1)
        if p.poll() is None:
            p.kill()
print('已收尾')
