# -*- coding: utf-8 -*-
"""列出所有可见窗口及其所属进程名（用于找到用户实际启动的程序）"""
import ctypes
import ctypes.wintypes as wt

k32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
psapi = ctypes.windll.psapi

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010


def proc_name(pid):
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
        if not h:
            return '?'
    buf = ctypes.create_unicode_buffer(512)
    ok = psapi.GetModuleBaseNameW(h, buf, 512)
    k32.CloseHandle(h)
    return buf.value if ok else '?'


WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]

rows = []


def child_cb(hwnd, lparam):
    ln = user32.GetWindowTextLengthW(hwnd)
    if ln > 0:
        b = ctypes.create_unicode_buffer(ln + 2)
        user32.GetWindowTextW(hwnd, b, ln + 1)
        if b.value:
            rows.append((None, '    └─ ' + b.value, True))
    return True


child_proc = WNDENUMPROC(child_cb)


def top_cb(hwnd, lparam):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    ln = user32.GetWindowTextLengthW(hwnd)
    if ln > 0:
        b = ctypes.create_unicode_buffer(ln + 2)
        user32.GetWindowTextW(hwnd, b, ln + 1)
        vis = user32.IsWindowVisible(hwnd)
        rows.append((pid.value, b.value, vis))
        if vis:
            user32.EnumChildWindows(hwnd, child_proc, 0)
    return True


user32.EnumWindows(WNDENUMPROC(top_cb), 0)

print('=' * 76)
print(' 所有有标题的窗口（PID / 进程名 / 可见 / 标题）')
print('=' * 76)
pids_seen = {}
for pid, title, vis in rows:
    if pid is None:
        print('        %s' % title)
        continue
    if pid not in pids_seen:
        pids_seen[pid] = proc_name(pid)
    mark = '●' if vis else '○'
    print('%s %-6s %-22s %s' % (mark, pid, pids_seen[pid], title))

print()
print('=' * 76)
print(' 含关键词的进程')
print('=' * 76)
kw = ('寿命', '应用', 'labview', 'labview')
for pid, name in sorted(pids_seen.items()):
    if any(k.lower() in name.lower() for k in kw):
        print('  PID %-6s %s' % (pid, name))
