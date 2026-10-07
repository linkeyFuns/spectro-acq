# -*- coding: utf-8 -*-
"""本机资源体检：内存压力 + 高占用进程 + 磁盘。仅用标准库/ctypes。"""
import ctypes, os, sys, time

def memory():
    class MEM(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MEM()
    m.dwLength = ctypes.sizeof(MEM)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    GB = 1024**3
    print("=== 物理内存 ===")
    print("  总: %.1f GB   可用: %.1f GB   占用: %.1f%%"
          % (m.ullTotalPhys/GB, m.ullAvailPhys/GB, 100-m.ullAvailPhys*100.0/m.ullTotalPhys))

def top_procs(n=12):
    try:
        import psutil
    except ImportError:
        print("（无 psutil，改用 tasklist 快照请见 Bash 输出）")
        return
    print("=== 内存占用 Top %d 进程 ===" % n)
    procs = []
    for p in psutil.process_iter(['name', 'memory_info', 'cpu_percent']):
        try:
            mi = p.info['memory_info']
            procs.append((p.info['name'], mi.rss, p.info['cpu_percent']))
        except Exception:
            pass
    procs.sort(key=lambda x: x[1], reverse=True)
    MB = 1024**2
    for name, rss, cpu in procs[:n]:
        print("  %-28s %7.0f MB  cpu~%.1f%%" % (name, rss/MB, cpu or 0))
    print("=== CPU 总体占用 ===")
    t0 = psutil.cpu_percent(interval=1.5)
    print("  采样 1.5s: %.1f%% (逻辑核 %d)" % (t0, psutil.cpu_count()))

def disk():
    GB = 1024**3
    for d in ('C:\\', 'D:\\'):
        try:
            ft = ctypes.create_string_buffer(16)
            free = ctypes.c_ulonglong(); total = ctypes.c_ulonglong(); avail = ctypes.c_ulonglong()
            if ctypes.windll.kernel32.GetDiskFreeSpaceExW(d, ctypes.byref(free),
                    ctypes.byref(total), ctypes.byref(avail)):
                print("  %s 总 %.0f GB 可用 %.0f GB (%.0f%%)" % (d, total.value/GB, avail.value/GB, avail.value*100.0/total.value))
        except Exception as e:
            print("  %s 查询失败: %s" % (d, e))

if __name__ == '__main__':
    memory()
    print()
    disk()
    print()
    top_procs()
