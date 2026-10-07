# -*- coding: utf-8 -*-
"""阶段 3：语义疑点实测（会移动机械：转塔 + 波长）
验证：① SetWavelength 的 20201 是否由"转塔停在空位"引起
      ② 光栅索引基数（1-based？1/2 都有效？）
      ③ 波长单位与驱动是否真动作（500 → 600）
最终停在：光栅 1 + 500.00 nm（参数文件记载的配置）
"""
import ctypes, os, sys, time

DLL_DIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'
SUCCESS = 20202
os.add_dll_directory(DLL_DIR)
cif = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
I32, F32 = ctypes.c_int, ctypes.c_float
PI32, PF32, PCHAR = ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_float), ctypes.c_char_p


def F(name, argtypes):
    f = getattr(cif, name, None)
    f.argtypes = argtypes
    f.restype = ctypes.c_uint32
    return f


INIT = F('ShamrockInitialize', [PCHAR])
GETG = F('ShamrockGetGrating', [I32, PI32])
SETG = F('ShamrockSetGrating', [I32, I32])
GETW = F('ShamrockGetWavelength', [I32, PF32])
SETW = F('ShamrockSetWavelength', [I32, F32])
CLOSE = F('ShamrockClose', [])
DEV = 0


def mark(r):
    return 'OK' if r == SUCCESS else f'({r})'


def cur_grating():
    v = I32(); r = GETG(DEV, ctypes.byref(v)); return r, v.value


def cur_wl():
    v = F32(); r = GETW(DEV, ctypes.byref(v)); return r, v.value


print('=' * 74)
print('阶段 3：语义疑点实测')
print('=' * 74)
r = INIT(None)
print(f'Initialize → {r} {mark(r)}')
if r != SUCCESS:
    sys.exit(1)

r, g0 = cur_grating(); r2, w0 = cur_wl()
print(f'\n【动作前】光栅={g0}  波长={w0:.2f} nm')

print('\n--- 测试 1：把转塔设到光栅 1 ---')
t0 = time.time(); r = SETG(DEV, 1); dt = time.time() - t0
rg, g = cur_grating()
print(f'SetGrating(1) → {r} {mark(r)}   耗时 {dt:.1f}s')
print(f'GetGrating    → {rg}   读回 = {g}   {"✓ 1-based 成立" if g == 1 else "✗ 与预期不符"}')

print('\n--- 测试 2：现在能不能设波长（验证 20201 的成因）---')
t0 = time.time(); r = SETW(DEV, 500.0); dt = time.time() - t0
rw, w = cur_wl()
print(f'SetWavelength(500.0) → {r} {mark(r)}   耗时 {dt:.1f}s')
print(f'GetWavelength        → {rw}   读回 = {w:.2f} nm   {"✓ 单位=nmm，驱动正常" if abs(w-500) < 0.5 else "✗"}')
if r == SUCCESS:
    print('   → 结论：之前 20201 确实是"转塔停在空位"导致，仪器本身没问题')
else:
    print('   → 结论：换到有效光栅位后仍失败 → 需要进一步排查（不是简单的位置问题）')

print('\n--- 测试 3：波长是否真的会动（500 → 600）---')
r = SETW(DEV, 600.0)
rw, w = cur_wl()
print(f'SetWavelength(600.0) → {r} {mark(r)}   读回 = {w:.2f} nm   '
      f'{"✓ 真动作" if abs(w-600) < 0.5 else "✗ 读回与设定不符"}')

print('\n--- 测试 4：光栅 2 是否也能用（验证 1/2 都有效）---')
t0 = time.time(); r = SETG(DEV, 2); dt = time.time() - t0
rg, g = cur_grating()
print(f'SetGrating(2) → {r} {mark(r)}   耗时 {dt:.1f}s   读回 = {g}   '
      f'{"✓" if g == 2 else "✗"}')
t0 = time.time(); r = SETG(DEV, 1); dt = time.time() - t0
rg, g = cur_grating()
print(f'SetGrating(1) → {r} {mark(r)}   耗时 {dt:.1f}s   读回 = {g}   {"✓ 已回到光栅 1" if g == 1 else "✗"}')

print('\n--- 收尾：恢复成参数文件记载的配置（光栅 1 / 500 nm）---')
r = SETW(DEV, 500.0)
rw, w = cur_wl()
rg, g = cur_grating()
print(f'SetWavelength(500.0) → {r} {mark(r)}')
print(f'\n【最终状态】光栅 = {g}   波长 = {w:.2f} nm')

CLOSE()
print('\n' + '=' * 74)
print('阶段 3 完成（已 Close，设备已释放）')
