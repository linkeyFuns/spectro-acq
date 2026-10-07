# -*- coding: utf-8 -*-
"""规格补全：只读读取剩余可查项（光栅位在位情况、转塔、各类偏移、CCD 限制、零级状态）"""
import ctypes, os

DLL_DIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'
S = 20202
os.add_dll_directory(DLL_DIR)
c = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
I32, F32, PCHAR = ctypes.c_int, ctypes.c_float, ctypes.c_char_p
PI32, PF32 = ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_float)


def get(n, a):
    f = getattr(c, n, None)
    if f is None:
        return None
    f.argtypes = a; f.restype = ctypes.c_uint32
    return f


def show(label, name, argtypes, *args, fmt=lambda v: v):
    f = get(name, argtypes)
    if f is None:
        print(f'{label:34}  (dll 未导出)')
        return
    try:
        r = f(*args)
    except Exception as e:
        print(f'{label:34}  异常 {e}')
        return
    print(f'{label:34}  → {r}  {"" if r == S else "(非成功)"}')


get('ShamrockInitialize', [PCHAR])(None)
dev = 0

print('=== 光栅在位情况（该函数无索引参数，2 个参数）===')
p = I32()
r = get('ShamrockGratingIsPresent', [I32, PI32])(dev, ctypes.byref(p))
print(f'  当前光栅位是否有光栅: 在位={p.value}  返回码={r}')

print('\n=== 转塔 ===')
t = I32(); r = get('ShamrockGetTurret', [I32, PI32])(dev, ctypes.byref(t))
print(f'  当前转塔位 = {t.value}  返回码={r}')

print('\n=== 零级 ===')
z = I32(); r = get('ShamrockAtZeroOrder', [I32, PI32])(dev, ctypes.byref(z))
print(f'  是否在零级 = {z.value}  返回码={r}')
p = I32(); r = get('ShamrockWavelengthIsPresent', [I32, PI32])(dev, ctypes.byref(p))
print(f'  波长机构在位 = {p.value}  返回码={r}')

print('\n=== 各类偏移 ===')
o = I32(); r = get('ShamrockGetDetectorOffset', [I32, PI32])(dev, ctypes.byref(o))
print(f'  探测器偏移 = {o.value}  返回码={r}')
o2 = I32(); r = get('ShamrockGetDetectorOffsetPort2', [I32, PI32])(dev, ctypes.byref(o2))
print(f'  探测器偏移(Port2) = {o2.value}  返回码={r}')
for g in (1, 2):
    go = I32(); r = get('ShamrockGetGratingOffset', [I32, I32, PI32])(dev, g, ctypes.byref(go))
    print(f'  光栅{g} 偏移 = {go.value}  返回码={r}')

print('\n=== CCD 限制（每光路波长软限） ===')
for port in (0, 1):
    lo, hi = F32(), F32()
    r = get('ShamrockGetCCDLimits', [I32, I32, PF32, PF32])(dev, port, ctypes.byref(lo), ctypes.byref(hi))
    nm = {0: '直通', 1: '侧出'}[port]
    print(f'  port{port}({nm}): {lo.value:.1f} ~ {hi.value:.1f} nm  返回码={r}')

print('\n=== 附件 ===')
acc = I32(); pres = I32()
r = get('ShamrockAccessoryIsPresent', [I32, PI32])(dev, ctypes.byref(pres))
st = I32()
r2 = get('ShamrockGetAccessoryState', [I32, I32, PI32])(dev, 0, ctypes.byref(st))
print(f'  附件在位={pres.value}({r})  状态={st.value}({r2})')

print('\n=== 滤光片轮 ===')
pres = I32(); r = get('ShamrockFilterIsPresent', [I32, PI32])(dev, ctypes.byref(pres))
print(f'  在位={pres.value}  返回码={r}')

get('ShamrockClose', [])()
print('\n已 Close')
