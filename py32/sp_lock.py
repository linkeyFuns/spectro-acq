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


def lock_path(name=None):
    """锁文件路径。

    ⚠ `name=None` → 默认的**仪器占用锁**：daemon / worker / console 共用一把，
      它们互斥是有意的（同一台仪器只能被一个程序握着）。
      传 `name` → 另一把独立的锁（互不干扰）。2026-10-09 加，给 64 位 GUI 用：
      界面不能去抢 daemon 那把（服务常驻、一直持锁），但它自己也该防双开。
    """
    if not name:
        return LOCK
    return os.path.join(BASE, '.spectro_%s_lock.json' % name)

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


def holder(name=None):
    """返回当前持锁者信息 dict，无锁或已失效返回 None（失效锁自动清理）"""
    try:
        with open(lock_path(name), 'r', encoding='utf-8') as f:
            info = json.load(f)
    except (OSError, ValueError):
        return None
    pid = int(info.get('pid', 0))
    if pid and _alive(pid):
        return info
    try:
        os.remove(lock_path(name))
    except OSError:
        pass
    return None


def acquire(owner, name=None):
    h = holder(name)
    if h:
        return False, h
    info = {'pid': os.getpid(), 'owner': owner, 'ppid': os.getppid()}
    try:
        with open(lock_path(name), 'w', encoding='utf-8') as f:
            json.dump(info, f, ensure_ascii=False)
    except OSError:
        pass
    return True, info


def release(name=None):
    p = lock_path(name)
    try:
        with open(p, 'r', encoding='utf-8') as f:
            info = json.load(f)
        if int(info.get('pid', 0)) == os.getpid():
            os.remove(p)
    except (OSError, ValueError):
        pass


if __name__ == '__main__':
    h = holder()
    print(json.dumps(h, ensure_ascii=False) if h else 'null')
