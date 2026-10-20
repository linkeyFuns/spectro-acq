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
    """尝试占用仪器 → (ok, info)。

    ★ 2026-10-20 修：原来是「读 holder() → open('w') 写」两步，中间没有排他
      （TOCTOU：两个进程可以同时看到"没锁"然后一起写），而且 `except OSError:
      pass` 之后**照样返回 True** —— 目录只读 / 磁盘满 / 权限不足时，
      调用方以为拿到了锁，直接连仪器，然后挂死。
      现在改成 `O_CREAT|O_EXCL` 原子建锁：只有真正创建成功的那个进程算拿到，
      写失败必须返回 False（把原因带回给调用方去报）。
    """
    h = holder(name)
    if h:
        return False, h
    info = {'pid': os.getpid(), 'owner': owner, 'ppid': os.getppid()}
    path = lock_path(name)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        # 极小概率：上一个持锁者刚退出、holder() 还没来得及清掉失效锁
        holder(name)
        return False, holder(name) or {'owner': 'unknown'}
    except OSError as e:
        return False, {'pid': 0, 'owner': 'unknown',
                       'error': '写锁失败：%r（无法确认是否独占仪器）' % (e,)}
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(info, f, ensure_ascii=False)
    except OSError as e:
        try:
            os.remove(path)
        except OSError:
            pass
        return False, {'pid': 0, 'owner': 'unknown',
                       'error': '写锁失败：%r（无法确认是否独占仪器）' % (e,)}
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
