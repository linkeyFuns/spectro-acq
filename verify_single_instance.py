# -*- coding: utf-8 -*-
"""单一实例保护 —— 自动验收脚本
逻辑：启动实例 A → 等它起来 → 再启动实例 B → 观察 B 是否自己退出
  做完 P1-1 保护后：B 应在几秒内退出（被拦）→ PASS
  还没做      ：A、B 都活着 → FAIL（基线）
跑完自动收尾，不留残留进程。
"""
import subprocess, time, os, ctypes, ctypes.wintypes as wt

EXE = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\LAB_work\LAB\builds\寿命测量积分\我的应用程序\寿命测量（积分）.exe"
WAIT_A = 12   # 给实例 A 的启动时间
WAIT_B = 10   # 观察窗口：B 在这段时间内应自己退出

k32 = ctypes.windll.kernel32
psapi = ctypes.windll.psapi
user32 = ctypes.windll.user32


def pids_named(fragment):
    arr = (ctypes.c_ulong * 2048)()
    need = ctypes.c_ulong()
    psapi.EnumProcesses(ctypes.byref(arr), ctypes.sizeof(arr), ctypes.byref(need))
    out = []
    for i in range(need.value // ctypes.sizeof(ctypes.c_ulong)):
        h = k32.OpenProcess(0x1000, False, arr[i])
        if not h:
            continue
        buf = ctypes.create_unicode_buffer(260)
        if psapi.GetModuleBaseNameW(h, buf, 260) and fragment in buf.value:
            out.append(arr[i])
        k32.CloseHandle(h)
    return out


def visible_windows(pid):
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


def cleanup(procs):
    for p in procs:
        try:
            if p.poll() is None:
                p.terminate(); time.sleep(1.5)
                if p.poll() is None:
                    p.kill()
        except Exception:
            pass


print('=' * 74)
print('单一实例保护 自动验收')
print('=' * 74)
print(f'目标: {os.path.basename(EXE)}')
print(f'基线进程: {pids_named(os.path.basename(EXE)[:6])}')

# --- 实例 A ---
a = subprocess.Popen([EXE], cwd=os.path.dirname(EXE))
print(f'\n[1] 启动实例 A  PID={a.pid}  等待 {WAIT_A}s …')
time.sleep(WAIT_A)
a_alive = a.poll() is None
print(f'    实例 A {"存活 ✓" if a_alive else "已退出 ✗"}')
if a_alive:
    for t, c in visible_windows(a.pid)[:3]:
        print(f'      窗口: {t!r} 类={c!r}')

# --- 实例 B ---
b = subprocess.Popen([EXE], cwd=os.path.dirname(EXE))
print(f'\n[2] 启动实例 B  PID={b.pid}  观察 {WAIT_B}s …')
time.sleep(WAIT_B)
b_alive = b.poll() is None
rc = b.poll()

print(f'\n[3] 判定')
print(f'    实例 B {"仍存活" if b_alive else "已自动退出"}  (返回码={rc})')
if b_alive:
    print('    → 结论：FAIL —— 保护尚未生效，第二个实例没被拦住')
else:
    print('    → 结论：PASS —— 第二个实例被成功拦截')

cleanup([a, b])
print('\n[4] 测试进程已全部收尾')
print('=' * 74)
