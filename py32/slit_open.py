# -*- coding: utf-8 -*-
"""光路导通测试辅助：临时开大入缝（侧入, 索引1），测完可复位
用法:
  python slit_open.py get            # 只读当前宽度
  python slit_open.py set 1000       # 设为 1000 µm
  python slit_open.py set 10         # 复位回 10 µm
"""
import ctypes, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DLL_DIR = os.path.join(os.path.dirname(HERE), 'LAB_work', 'LAB',
                       '2011andorSR430积分')
os.environ['PATH'] = DLL_DIR + ';' + os.environ.get('PATH', '')
os.add_dll_directory(DLL_DIR)

cif = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
SUCCESS = 20202

cif.ShamrockInitialize.argtypes = [ctypes.c_char_p]
cif.ShamrockGetNumberDevices.argtypes = [ctypes.POINTER(ctypes.c_int)]
cif.ShamrockAutoSlitIsPresent.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
cif.ShamrockGetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_float)]
cif.ShamrockSetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_float]
cif.ShamrockClose.argtypes = []

r = cif.ShamrockInitialize(None)
assert r & 0xFFFFFFFF == SUCCESS, f'Initialize fail {r}'
n = ctypes.c_int(0)
cif.ShamrockGetNumberDevices(ctypes.byref(n))
DEV = 0 if n.value > 0 else -1
assert DEV == 0, '无设备'

SLIT = 1  # 侧入
pr = ctypes.c_int(0)
cif.ShamrockAutoSlitIsPresent(DEV, SLIT, ctypes.byref(pr))
print(f'侧入狭缝存在 = {pr.value}')

def get_width():
    w = ctypes.c_float(0)
    cif.ShamrockGetAutoSlitWidth(DEV, SLIT, ctypes.byref(w))
    return w.value

cmd = sys.argv[1] if len(sys.argv) > 1 else 'get'
if cmd == 'get':
    print(f'当前宽度 = {get_width():.1f} µm')
elif cmd == 'set':
    target = float(sys.argv[2])
    r = cif.ShamrockSetAutoSlitWidth(DEV, SLIT, ctypes.c_float(target)) & 0xFFFFFFFF
    print(f'SetAutoSlitWidth({target}) → 返回码 {r} ({"OK" if r == SUCCESS else "FAIL"})')
    print(f'读回宽度 = {get_width():.1f} µm')

cif.ShamrockClose()
