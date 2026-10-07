import ctypes, sys, time

kernel32 = ctypes.windll.kernel32
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
CREATE_ALWAYS = 2
OPEN_EXISTING = 3
FILE_FLAG_NO_BUFFERING = 0x20000000
FILE_FLAG_WRITE_THROUGH = 0x80000000

# 正确的 64 位函数原型（否则 ctypes 会把指针/尺寸当 32 位截断）
kernel32.VirtualAlloc.restype = ctypes.c_void_p
kernel32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
kernel32.VirtualFree.restype = ctypes.c_int
kernel32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
kernel32.CreateFileW.restype = ctypes.c_void_p
kernel32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong,
                                 ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
kernel32.WriteFile.restype = ctypes.c_int
kernel32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
                               ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
kernel32.ReadFile.restype = ctypes.c_int
kernel32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
                              ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
kernel32.FlushFileBuffers.restype = ctypes.c_int
kernel32.FlushFileBuffers.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = ctypes.c_int
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.DeleteFileW.restype = ctypes.c_int
kernel32.DeleteFileW.argtypes = [ctypes.c_wchar_p]

target = sys.argv[1] if len(sys.argv) > 1 else "E:\\"
if not target.endswith("\\"):
    target += "\\"
path = target + "usb_speed_test.tmp"
SIZE = 512 * 1024 * 1024  # 512 MB

addr = kernel32.VirtualAlloc(0, SIZE + 511, 0x1000, 0x04)  # COMMIT|RESERVE, RW
if not addr:
    raise ctypes.WinError()
aligned = (addr + 511) & ~511

ctypes.memset(ctypes.c_void_p(aligned), 0xAB, SIZE)  # 填固定模式（测速内容无关）

written = ctypes.c_ulong()
readn = ctypes.c_ulong()
chunk = 1024 * 1024  # 1MB，512 对齐

# ---- 真实写入（绕过缓存 + 写透）----
h = kernel32.CreateFileW(path, GENERIC_WRITE, 0, None, CREATE_ALWAYS,
                         FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH, None)
if h == -1 or h is None:
    raise ctypes.WinError()
t0 = time.time()
for off in range(0, SIZE, chunk):
    if not kernel32.WriteFile(h, aligned + off, chunk, ctypes.byref(written), None):
        raise ctypes.WinError()
kernel32.FlushFileBuffers(h)
t1 = time.time()
kernel32.CloseHandle(h)
w = SIZE / (t1 - t0) / 1e6

# ---- 真实读取（绕过缓存）----
h = kernel32.CreateFileW(path, GENERIC_READ, 0, None, OPEN_EXISTING,
                         FILE_FLAG_NO_BUFFERING, None)
if h == -1 or h is None:
    raise ctypes.WinError()
t2 = time.time()
for off in range(0, SIZE, chunk):
    if not kernel32.ReadFile(h, aligned + off, chunk, ctypes.byref(readn), None):
        raise ctypes.WinError()
t3 = time.time()
kernel32.CloseHandle(h)
r = SIZE / (t3 - t2) / 1e6

kernel32.DeleteFileW(path)
kernel32.VirtualFree(addr, 0, 0x8000)  # MEM_RELEASE

print(f"U盘: {target}  测试体积: {SIZE//1024//1024} MB (绕过系统缓存)")
print(f"  顺序写入: {w:.1f} MB/s  ({w/1024:.3f} GB/s)")
print(f"  顺序读取: {r:.1f} MB/s  ({r/1024:.3f} GB/s)")
print("临时文件已删除。")
