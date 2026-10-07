# -*- coding: utf-8 -*-
"""9 个函数真机基准值表 —— 校验重建 VI 的"标准答案"
原则：只读 + "设回当前值"的安全 Set，**不做任何会移动硬件的动作**（不换光栅、不改波长目标值）。
若 LabVIEW 正在占用设备，本脚本会失败 —— 先关 LabVIEW 里的运行态再跑。
"""
import ctypes, os, sys

DLL_DIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'
SUCCESS = 20202

os.add_dll_directory(DLL_DIR)
cif = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
print(f'dll: {DLL_DIR}\\ShamrockCIF.dll ({os.path.getsize(os.path.join(DLL_DIR,"ShamrockCIF.dll"))} 字节)\n')

def F(name, argtypes):
    f = getattr(cif, name, None)
    if f is None:
        print(f'  !! dll 未导出 {name}')
        return None
    f.argtypes = argtypes
    f.restype = ctypes.c_uint32
    return f

def ok(r):
    return '✓' if r == SUCCESS else f'✗({r})'

I32 = ctypes.c_int
PI32 = ctypes.POINTER(ctypes.c_int)
PF32 = ctypes.POINTER(ctypes.c_float)

results = []

# ① Initialize
f = F('ShamrockInitialize', [ctypes.c_char_p])
r = f(None)
results.append(('① Initialize', r, '—'))
print(f'① ShamrockInitialize(NULL)      → {r}  {ok(r)}')
if r != SUCCESS:
    print('   LabVIEW 可能正在占用设备，或驱动未就绪。')
    sys.exit(1)

# ② GetNumberDevices
f = F('ShamrockGetNumberDevices', [PI32])
n = I32(); r = f(ctypes.byref(n))
results.append(('② GetNumberDevices', r, n.value))
print(f'② ShamrockGetNumberDevices      → {r}  {ok(r)}  设备数 = {n.value}')

# ③ GetSerialNumber（缓冲区 128，与施工单一致）
f = F('ShamrockGetSerialNumber', [I32, ctypes.c_char_p])
buf = ctypes.create_string_buffer(128); r = f(0, buf)
sn = buf.value.decode('ascii', 'replace')
results.append(('③ GetSerialNumber', r, sn))
print(f'③ ShamrockGetSerialNumber(0)    → {r}  {ok(r)}  序列号 = "{sn}"')

# ④ GetGrating
f = F('ShamrockGetGrating', [I32, PI32])
g = I32(); r = f(0, ctypes.byref(g))
cur_grating = g.value
results.append(('④ GetGrating', r, cur_grating))
print(f'④ ShamrockGetGrating(0)         → {r}  {ok(r)}  当前光栅 = {cur_grating}')

# ⑤ GetWavelength
f = F('ShamrockGetWavelength', [I32, PF32])
w = ctypes.c_float(); r = f(0, ctypes.byref(w))
cur_wl = w.value
results.append(('⑤ GetWavelength', r, f'{cur_wl:.2f}'))
print(f'⑤ ShamrockGetWavelength(0)      → {r}  {ok(r)}  当前波长 = {cur_wl:.2f} nm')

# 读当前狭缝宽 / 摆镜（为安全 Set 做准备）
cur_slit, cur_port = None, None
f = F('ShamrockGetAutoSlitWidth', [I32, I32, PF32])
if f:
    sw = ctypes.c_float(); rr = f(0, 1, ctypes.byref(sw))
    if rr == SUCCESS:
        cur_slit = sw.value
        print(f'   [参考] GetAutoSlitWidth(0,1) → {rr} {ok(rr)}  当前缝宽 = {sw.value:.1f} µm')
f = F('ShamrockGetFlipperMirror', [I32, I32, PI32])
if f:
    p = I32(); rr = f(0, 0, ctypes.byref(p))
    if rr == SUCCESS:
        cur_port = p.value
        print(f'   [参考] GetFlipperMirror(0,0) → {rr} {ok(rr)}  当前 port = {p.value} (0=直通 1=侧出)')

print('\n--- 以下 Set 全部"设回当前值"，不移动硬件 ---')

# ⑥ SetWavelength(当前值)
f = F('ShamrockSetWavelength', [I32, ctypes.c_float])
r = f(0, ctypes.c_float(cur_wl))
results.append(('⑥ SetWavelength(当前值)', r, f'{cur_wl:.2f}'))
print(f'⑥ SetWavelength(0,{cur_wl:.2f})      → {r}  {ok(r)}')

# ⑦ SetGrating(当前值)
f = F('ShamrockSetGrating', [I32, I32])
r = f(0, cur_grating)
results.append(('⑦ SetGrating(当前值)', r, cur_grating))
print(f'⑦ SetGrating(0,{cur_grating})            → {r}  {ok(r)}')

# ⑧ SetAutoSlitWidth(当前值)
if cur_slit is not None:
    f = F('ShamrockSetAutoSlitWidth', [I32, I32, ctypes.c_float])
    r = f(0, 1, ctypes.c_float(cur_slit))
    results.append(('⑧ SetAutoSlitWidth(index=1,当前值)', r, f'{cur_slit:.1f}'))
    print(f'⑧ SetAutoSlitWidth(0,1,{cur_slit:.1f})  → {r}  {ok(r)}')
else:
    print('⑧ SetAutoSlitWidth  —— 跳过（读不到当前缝宽，避免误设）')

# ⑨ SetFlipperMirror(当前值)
if cur_port is not None:
    f = F('ShamrockSetFlipperMirror', [I32, I32, I32])
    r = f(0, 0, cur_port)
    results.append(('⑨ SetFlipperMirror(flipper=0,当前port)', r, cur_port))
    print(f'⑨ SetFlipperMirror(0,0,{cur_port})      → {r}  {ok(r)}')
else:
    print('⑨ SetFlipperMirror  —— 跳过（读不到当前 port，避免误设）')

F('ShamrockClose', [])()
print('\n✓ ShamrockClose 已调用，设备释放\n')

print('=' * 62)
print('真机基准值表（重建 VI 的验收标准）')
print('=' * 62)
print(f'{"函数":<34}{"返回码":<10}{"期望值"}')
print('-' * 62)
expect = {
    '① Initialize': '20202',
    '② GetNumberDevices': '1',
    '③ GetSerialNumber': '"SR-2357"',
    '④ GetGrating': '与界面一致',
    '⑤ GetWavelength': '与界面一致(实测 %.2f)' % cur_wl,
    '⑥ SetWavelength(当前值)': '20202',
    '⑦ SetGrating(当前值)': '20202',
    '⑧ SetAutoSlitWidth(index=1,当前值)': '20202',
    '⑨ SetFlipperMirror(flipper=0,当前port)': '20202',
}
for name, r, v in results:
    print(f'{name:<34}{r:<10}{v}   期望:{expect.get(name,"")}')
print('=' * 62)
allok = all(r == SUCCESS for _, r, _ in results)
print('全部返回 20202:', '是 ✓' if allok else '否 —— 有函数配置不对，逐条排查')
