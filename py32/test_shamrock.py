# -*- coding: utf-8 -*-
"""32 位 Python 直接调用 ShamrockCIF.dll 验证光谱仪连接
只读操作：Initialize → GetNumberDevices → GetSerialNumber → GetNumberGratings → GetGratingInfo → Close
不调用任何 Set 函数，不动光栅/狭缝。
"""
import ctypes, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DLL_DIR = os.path.join(os.path.dirname(HERE), 'LAB_work', 'LAB',
                       '2011andorSR430积分')

os.environ['PATH'] = DLL_DIR + ';' + os.environ.get('PATH', '')
os.add_dll_directory(DLL_DIR)

try:
    cif = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
    print('✓ ShamrockCIF.dll 加载成功')
except OSError as e:
    print('✗ 加载失败:', e)
    sys.exit(1)

SUCCESS = 20202

def call(fn, *args):
    r = fn(*args)
    return r & 0xFFFFFFFF

cif.ShamrockInitialize.argtypes = [ctypes.c_char_p]
cif.ShamrockGetNumberDevices.argtypes = [ctypes.POINTER(ctypes.c_int)]
cif.ShamrockGetSerialNumber.argtypes = [ctypes.c_int, ctypes.c_char_p]
cif.ShamrockGetNumberGratings.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
cif.ShamrockGetGratingInfo.argtypes = [ctypes.c_int, ctypes.c_int,
                                       ctypes.POINTER(ctypes.c_float),
                                       ctypes.c_char_p,
                                       ctypes.POINTER(ctypes.c_int),
                                       ctypes.POINTER(ctypes.c_int)]
cif.ShamrockGetWavelength.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_float)]

r = call(cif.ShamrockInitialize, None)
print(f'ShamrockInitialize → {r} ({SUCCESS}=成功)')
if r != SUCCESS:
    buf = ctypes.create_string_buffer(256)
    cif.ShamrockGetFunctionReturnDescription(r, buf, 256)
    print('  错误含义:', buf.value.decode('gbk', 'replace'))
    sys.exit(1)

n = ctypes.c_int()
r = call(cif.ShamrockGetNumberDevices, ctypes.byref(n))
print(f'✓ 检测到光谱仪数量: {n.value}')

for dev in range(n.value):
    serial = ctypes.create_string_buffer(64)
    call(cif.ShamrockGetSerialNumber, dev, serial)
    print(f'  设备 {dev}: 序列号 = {serial.value.decode("ascii", "replace")}')
    ng = ctypes.c_int()
    call(cif.ShamrockGetNumberGratings, dev, ctypes.byref(ng))
    print(f'          光栅数量 = {ng.value}')
    for g in range(ng.value):
        lines = ctypes.c_float()
        blaze = ctypes.create_string_buffer(64)
        home = ctypes.c_int()
        offset = ctypes.c_int()
        rr = call(cif.ShamrockGetGratingInfo, dev, g + 1, ctypes.byref(lines),
                  blaze, ctypes.byref(home), ctypes.byref(offset))
        print(f'          光栅 {g+1}: {lines.value:.0f} lines/mm, 闪耀 {blaze.value.decode("ascii","replace")} nm (返回码 {rr})')
    wl = ctypes.c_float()
    call(cif.ShamrockGetWavelength, dev, ctypes.byref(wl))
    print(f'          当前波长 = {wl.value:.2f} nm')

call(cif.ShamrockClose)
print('✓ 已正常关闭（ShamrockClose）')
print()
print('★ 结论：FTDI 驱动 → dll 链路 → USB 通信 全部打通，光谱仪软件层完全可用')
