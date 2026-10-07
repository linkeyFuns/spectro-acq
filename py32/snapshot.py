# -*- coding: utf-8 -*-
"""仪器状态快照 —— 供"原版 vs 新版"对照实验使用
读一次仪器状态，追加一行到 现场验证记录.csv
用法:  python.exe snapshot.py <标签>
例:    snapshot.py 原版_动作前
       snapshot.py 原版_设波长500后
注意: 与 LabVIEW / exe 不能同时占用设备 —— 读之前先把界面的程序关掉
"""
import ctypes, os, sys, csv, time

DLL_DIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'
CSV = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '现场验证记录.csv')
SUCCESS = 20202
label = sys.argv[1] if len(sys.argv) > 1 else '(未命名)'

os.add_dll_directory(DLL_DIR)
cif = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
I32, F32 = ctypes.c_int, ctypes.c_float
PI32, PF32, PCHAR = ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_float), ctypes.c_char_p


def F(name, argtypes):
    f = getattr(cif, name, None)
    if f is None:
        return None
    f.argtypes = argtypes
    f.restype = ctypes.c_uint32
    return f


init = F('ShamrockInitialize', [PCHAR])
if init(None) != SUCCESS:
    print('初始化失败（仪器未连接，或界面的程序正占用设备）')
    sys.exit(1)

n = I32(); F('ShamrockGetNumberDevices', [PI32])(ctypes.byref(n))
if n.value == 0:
    print('未检测到设备')
    sys.exit(1)

dev = 0
g = I32(); F('ShamrockGetGrating', [I32, PI32])(dev, ctypes.byref(g))
w = F32(); F('ShamrockGetWavelength', [I32, PF32])(dev, ctypes.byref(w))
slits = []
for idx in range(1, 5):
    s = F32()
    r = F('ShamrockGetAutoSlitWidth', [I32, I32, PF32])(dev, idx, ctypes.byref(s))
    slits.append(f'{s.value:.1f}' if r == SUCCESS else 'n/a')
ports = []
for fl in (1, 2):
    p = I32()
    r = F('ShamrockGetFlipperMirror', [I32, I32, PI32])(dev, fl, ctypes.byref(p))
    ports.append(str(p.value) if r == SUCCESS else 'n/a')
fi = I32(); F('ShamrockGetFilter', [I32, PI32])(dev, ctypes.byref(fi))
F('ShamrockClose', [])()

row = [time.strftime('%Y-%m-%d %H:%M:%S'), label, g.value, f'{w.value:.2f}',
       slits[0], slits[1], slits[2], slits[3], ports[0], ports[1], fi.value]
header = ['时间', '标签', '光栅', '波长nm', '狭缝1侧入', '狭缝2直入', '狭缝3侧出', '狭缝4直出',
          '摆镜1入口port', '摆镜2出口port', '滤光片位']

new = not os.path.exists(CSV)
with open(CSV, 'a', newline='', encoding='utf-8-sig') as f:
    wr = csv.writer(f)
    if new:
        wr.writerow(header)
    wr.writerow(row)

print('已记录:', ' | '.join(f'{k}={v}' for k, v in zip(header, row)))
print('文件:', CSV)
