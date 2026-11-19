# -*- coding: utf-8 -*-
"""判定 A 运行中独占了哪个文件
对产物目录每个文件尝试"独占打开"(dwShareMode=0)：
  - A 未运行时的结果作为基线
  - A 运行后再测一遍，多出来的"打不开"就是 A 独占的文件
"""
import subprocess, time, os, ctypes
from ctypes import wintypes

k32 = ctypes.windll.kernel32
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
GENERIC_READ = 0x80000000
OPEN_EXISTING = 3
INVALID = wintypes.HANDLE(-1).value

DIR = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\LAB_work\LAB\builds\寿命测量积分\我的应用程序"
EXE = os.path.join(DIR, "寿命测量（积分）.exe")


def targets():
    out = []
    for root, dirs, fs in os.walk(DIR):
        for f in fs:
            out.append(os.path.join(root, f))
    return out


def probe(path):
    """返回 True 表示可独占打开（没被别人占），False 表示被占/打不开"""
    h = k32.CreateFileW(path, GENERIC_READ, 0, None, OPEN_EXISTING, 0, None)
    if h == INVALID or h is None:
        return False, k32.GetLastError()
    k32.CloseHandle(h)
    return True, 0


def snapshot(tag):
    res = {}
    for p in targets():
        ok, err = probe(p)
        res[os.path.relpath(p, DIR)] = (ok, err)
    print(f'--- {tag} ---')
    for k, v in res.items():
        print(f'   {"可独占" if v[0] else f"被占用(err={v[1]})"}  {k}')
    return res


base = snapshot('基线：A 未运行')
print()
a = subprocess.Popen([EXE], cwd=DIR)
print(f'启动 A pid={a.pid}，等 10s …')
time.sleep(10)
print(f'A 存活={a.poll() is None}')
live = snapshot('A 运行中')

print('\n=== 差异（A 运行后才变成"被占用"的） ===')
diff = [k for k in live if base[k][0] and not live[k][0]]
for k in diff:
    print(f'   ★ {k}   (err={live[k][1]})')
if not diff:
    print('   （无差异 —— 说明占用的不是这些文件，可能是目录本身或更深层资源）')
print(f'\nA 最终存活={a.poll() is None}')
if a.poll() is None:
    a.terminate(); time.sleep(1)
    if a.poll() is None:
        a.kill()
print('已收尾')
