# -*- coding: utf-8 -*-
"""离线冒烟基准表 —— 仪器不在身边时也能验证重建的 VI
原理：无设备时，dll 会对"需要 device 索引"的函数统一返回 SHAMROCK_P1INVALID(20266)，
而 Initialize / GetNumberDevices 不依赖设备索引，仍返回 20202。
用途：建好 VI 后运行，若"返回码符合本表且不崩溃"，说明 CLFN 的参数类型/传递方式没配错
（类型配错通常表现为崩溃或返回随机值）；真值验证等仪器回来再做。
本脚本不移动任何硬件（无设备时 dll 立即报错返回，不会下发指令）。
"""
import ctypes, os, sys

DLL_DIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'
SUCCESS = 20202
P1INVALID = 20266
os.add_dll_directory(DLL_DIR)
cif = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))

def F(name, argtypes):
    f = getattr(cif, name, None)
    assert f is not None, f'dll 未导出 {name}'
    f.argtypes = argtypes
    f.restype = ctypes.c_uint32
    return f

I32 = ctypes.c_int
PI32 = ctypes.POINTER(ctypes.c_int)
PF32 = ctypes.POINTER(ctypes.c_float)

rows = []
def rec(no, name, r, note=''):
    mark = '✓' if r == SUCCESS else ('·' if r == P1INVALID else '✗')
    rows.append((no, name, r, mark, note))
    print(f'{no:<4}{name:<42}{r:<8}{mark}  {note}')

print('离线冒烟基准表（仪器未连接时的预期返回码）\n' + '=' * 78)

rec('①', 'ShamrockInitialize(NULL)', F('ShamrockInitialize', [ctypes.c_char_p])(None), '离线也应为 20202')

n = I32()
rec('②', 'ShamrockGetNumberDevices', F('ShamrockGetNumberDevices', [PI32])(ctypes.byref(n)), f'离线应为 20202 且值=0（实测 {n.value}）')

buf = ctypes.create_string_buffer(128)
rec('③', 'ShamrockGetSerialNumber(0)', F('ShamrockGetSerialNumber', [I32, ctypes.c_char_p])(0, buf), '离线应为 20266')

g = I32()
rec('④', 'ShamrockGetGrating(0)', F('ShamrockGetGrating', [I32, PI32])(0, ctypes.byref(g)), '离线应为 20266')

w = ctypes.c_float()
rec('⑤', 'ShamrockGetWavelength(0)', F('ShamrockGetWavelength', [I32, PF32])(0, ctypes.byref(w)), '离线应为 20266')

rec('⑥', 'ShamrockSetWavelength(0, 300.0)', F('ShamrockSetWavelength', [I32, ctypes.c_float])(0, ctypes.c_float(300.0)), '离线应为 20266，不下发指令')
rec('⑦', 'ShamrockSetGrating(0, 1)', F('ShamrockSetGrating', [I32, I32])(0, 1), '离线应为 20266，不转动转塔')
rec('⑧', 'ShamrockSetAutoSlitWidth(0,1,10.0)', F('ShamrockSetAutoSlitWidth', [I32, I32, ctypes.c_float])(0, 1, ctypes.c_float(10.0)), '离线应为 20266，不动狭缝')
rec('⑨', 'ShamrockSetFlipperMirror(0,0,0)', F('ShamrockSetFlipperMirror', [I32, I32, I32])(0, 0, 0), '离线应为 20266，不动摆镜')

F('ShamrockClose', [])()
print('=' * 78)
print('判读：✓=20202  ·=20266(预期的"无设备")  ✗=其它（异常，需排查）')
print('若某 VI 返回"其它"码或直接崩溃 → CLFN 参数类型/传递方式配错，回去核对施工单参数表。')
