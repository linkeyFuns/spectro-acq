# -*- coding: utf-8 -*-
"""阶段 3 收尾：验证光栅 2 也可用，并恢复到参数文件配置（光栅 1 / 500 nm）
转塔动作慢，已用 -u 免缓冲 + 长超时运行
"""
import ctypes, os, sys, time

DLL_DIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'
SUCCESS = 20202
os.add_dll_directory(DLL_DIR)
cif = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
I32, F32, PCHAR = ctypes.c_int, ctypes.c_float, ctypes.c_char_p
PI32, PF32 = ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_float)


def F(n, a):
    f = getattr(cif, n); f.argtypes = a; f.restype = ctypes.c_uint32; return f


INIT = F('ShamrockInitialize', [PCHAR]); CLOSE = F('ShamrockClose', [])
GETG = F('ShamrockGetGrating', [I32, PI32]); SETG = F('ShamrockSetGrating', [I32, I32])
GETW = F('ShamrockGetWavelength', [I32, PF32]); SETW = F('ShamrockSetWavelength', [I32, F32])
DEV = 0


def g():
    v = I32(); r = GETG(DEV, ctypes.byref(v)); return v.value, r


def w():
    v = F32(); r = GETW(DEV, ctypes.byref(v)); return v.value, r


print('Initialize', INIT(None), flush=True)
print('起始状态: 光栅=%d 波长=%.2f' % (g()[0], w()[0]), flush=True)

print('\n[1] SetGrating(2) …', flush=True)
t = time.time(); r = SETG(DEV, 2); print(f'    返回 {r}  耗时 {time.time()-t:.1f}s', flush=True)
time.sleep(2)
gg, rr = g(); print(f'    GetGrating = {gg} ({rr})  {"✓" if gg == 2 else "✗"}', flush=True)

print('\n[2] SetGrating(1) …', flush=True)
t = time.time(); r = SETG(DEV, 1); print(f'    返回 {r}  耗时 {time.time()-t:.1f}s', flush=True)
time.sleep(2)
gg, rr = g(); print(f'    GetGrating = {gg} ({rr})  {"✓ 回到光栅 1" if gg == 1 else "✗"}', flush=True)

print('\n[3] SetWavelength(500.0) …', flush=True)
t = time.time(); r = SETW(DEV, 500.0); print(f'    返回 {r}  耗时 {time.time()-t:.1f}s', flush=True)
time.sleep(2)
ww, rr = w(); print(f'    GetWavelength = {ww:.2f} nm ({rr})  {"✓" if abs(ww-500) < 0.5 else "✗"}', flush=True)

print('\n【最终状态】光栅=%d  波长=%.2f nm' % (g()[0], w()[0]), flush=True)
CLOSE()
print('已 Close，设备释放', flush=True)
