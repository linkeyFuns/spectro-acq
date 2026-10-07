# -*- coding: utf-8 -*-
"""光谱仪程序单实例锁

同一台仪器（单色仪 + SR430）只能被一个程序占用。之前实测：
两个程序同时连，后到的那个会因为设备被占而挂死/连不上。

用法：
    from sp_lock import acquire, release, holder
    if not acquire('gui'):
        print('已有实例在跑:', holder())
"""
import ctypes
import ctypes.wintypes as w
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCK = os.path.join(BASE, '.spectro_lock.json')

PROCESS_SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 258


def _alive(pid):
    """进程是否还活着（不依赖 psutil）"""
    k = ctypes.WinDLL('kernel32.dll')
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.WaitForSingleObject.restype = w.DWORD
    k.CloseHandle.argtypes = [w.HANDLE]
    h = k.OpenProcess(PROCESS_SYNCHRONIZE, False, pid)
    if not h:
        return False
    try:
        return k.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
    finally:
        k.CloseHandle(h)


def holder():
    """返回当前持锁者信息 dict，无锁或已失效返回 None（失效锁自动清理）"""
    try:
        with open(LOCK, 'r', encoding='utf-8') as f:
            info = json.load(f)
    except (OSError, ValueError):
        return None
    pid = int(info.get('pid', 0))
    if pid and _alive(pid):
        return info
    try:
        os.remove(LOCK)
    except OSError:
        pass
    return None


def acquire(owner):
    h = holder()
    if h:
        return False, h
    info = {'pid': os.getpid(), 'owner': owner, 'ppid': os.getppid()}
    try:
        with open(LOCK, 'w', encoding='utf-8') as f:
            json.dump(info, f, ensure_ascii=False)
    except OSError:
        pass
    return True, info


def release():
    try:
        with open(LOCK, 'r', encoding='utf-8') as f:
            info = json.load(f)
        if int(info.get('pid', 0)) == os.getpid():
            os.remove(LOCK)
    except (OSError, ValueError):
        pass


if __name__ == '__main__':
    h = holder()
    print(json.dumps(h, ensure_ascii=False) if h else 'null')
