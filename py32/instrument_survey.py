# -*- coding: utf-8 -*-
"""光谱仪全量只读体检 —— 不动任何硬件（全部 Get* / IsPresent*）
产出：设备信息、光栅、波长与范围、狭缝、滤光片、摆镜、附件、快门、焦距等
用途：① 验证重建 VI 的基准值  ② 说明书待补录项  ③ V2.0 系统事实表
注意：LabVIEW 若在运行并占用设备，本脚本会失败 → 先关掉运行态
"""
import ctypes, os, sys

DLL_DIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'
SUCCESS = 20202
os.add_dll_directory(DLL_DIR)
cif = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))

I32, PF32, PI32 = ctypes.c_int, ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_int)
F32 = ctypes.c_float
PCHAR = ctypes.c_char_p


def fn(name, argtypes):
    f = getattr(cif, name, None)
    if f is None:
        return None
    f.argtypes = argtypes
    f.restype = ctypes.c_uint32
    return f


def call(name, argtypes, *args):
    """返回 (返回码, 结果值or None)。函数不存在返回 (None, None)"""
    f = fn(name, argtypes)
    if f is None:
        return None, None
    try:
        r = f(*args)
    except Exception as e:
        return f'EXC:{e}', None
    return r, None


def mark(r):
    if r is None:
        return 'n/a '
    if r == SUCCESS:
        return ' OK '
    return f'({r})'


print('=' * 78)
print('光谱仪只读体检')
print('=' * 78)

r, _ = call('ShamrockInitialize', [PCHAR], None)
print(f'Initialize                    → {r} {mark(r)}')
if r != SUCCESS:
    print('  ✗ 初始化失败：检查仪器通电/USB；或 LabVIEW 正在占用设备')
    sys.exit(1)

n = I32()
r, _ = call('ShamrockGetNumberDevices', [PI32], ctypes.byref(n))
print(f'GetNumberDevices              → {r} {mark(r)}   设备数 = {n.value}')
if n.value == 0:
    print('  ✗ 未检测到设备（检查通电与 USB）')
    sys.exit(1)
dev = 0

sn = ctypes.create_string_buffer(128)
r, _ = call('ShamrockGetSerialNumber', [I32, PCHAR], dev, sn)
print(f'GetSerialNumber               → {r} {mark(r)}   序列号 = "{sn.value.decode("ascii","replace")}"')

# ---- 光栅 ----
ng = I32()
r, _ = call('ShamrockGetNumberGratings', [I32, PI32], dev, ctypes.byref(ng))
print(f'\nGetNumberGratings             → {r} {mark(r)}   光栅数 = {ng.value}')
g = I32()
r, _ = call('ShamrockGetGrating', [I32, PI32], dev, ctypes.byref(g))
print(f'GetGrating(当前)               → {r} {mark(r)}   当前光栅 = {g.value}')
for i in range(1, (ng.value or 0) + 1):
    lines, blaze, home, off = F32(), ctypes.create_string_buffer(64), I32(), I32()
    r, _ = call('ShamrockGetGratingInfo', [I32, I32, PF32, PCHAR, PI32, PI32],
                dev, i, ctypes.byref(lines), blaze, ctypes.byref(home), ctypes.byref(off))
    lm, lx = F32(), F32()
    r2, _ = call('ShamrockGetWavelengthLimits', [I32, I32, PF32, PF32],
                 dev, i, ctypes.byref(lm), ctypes.byref(lx))
    print(f'  光栅{i}: {lines.value:.0f} lines/mm  闪耀={blaze.value.decode("ascii","replace")} nm  '
          f'home={home.value} offset={off.value}  '
          f'波长范围={lm.value:.1f}~{lx.value:.1f} nm   {mark(r)}{mark(r2)}')

# ---- 波长 ----
w = F32()
r, _ = call('ShamrockGetWavelength', [I32, PF32], dev, ctypes.byref(w))
print(f'\nGetWavelength(当前)            → {r} {mark(r)}   {w.value:.2f} nm')

# ---- 光路/摆镜 ----
for fl, name in ((1, '入口'), (2, '出口')):
    p = I32()
    present = I32()
    rp, _ = call('ShamrockFlipperMirrorIsPresent', [I32, I32, PI32], dev, fl, ctypes.byref(present))
    r, _ = call('ShamrockGetFlipperMirror', [I32, I32, PI32], dev, fl, ctypes.byref(p))
    if r is not None:
        port = {0: '直通', 1: '侧出'}.get(p.value, f'?{p.value}')
        print(f'GetFlipperMirror({name})          → {r} {mark(r)}   port={p.value} ({port})   '
              f'在位={present.value if rp == SUCCESS else "?"}')

# ---- 狭缝 ----
slit_names = {1: '侧入', 2: '直入', 3: '侧出', 4: '直出'}
for idx in range(1, 5):
    pres = I32()
    rp, _ = call('ShamrockAutoSlitIsPresent', [I32, I32, PI32], dev, idx, ctypes.byref(pres))
    sw = F32()
    r, _ = call('ShamrockGetAutoSlitWidth', [I32, I32, PF32], dev, idx, ctypes.byref(sw))
    if r is not None and r == SUCCESS:
        print(f'AutoSlit idx{idx}({slit_names[idx]})         → {r} {mark(r)}   宽度={sw.value:.1f} µm   '
              f'在位={pres.value if rp == SUCCESS else "?"}')
    else:
        print(f'AutoSlit idx{idx}({slit_names[idx]})         → {r} {mark(r)}   (在位={pres.value if rp == SUCCESS else "?"})')

# ---- 滤光片 ----
fp = I32()
rf, _ = call('ShamrockFilterIsPresent', [I32, PI32], dev, ctypes.byref(fp))
f = I32()
r, _ = call('ShamrockGetFilter', [I32, PI32], dev, ctypes.byref(f))
print(f'\nFilterIsPresent               → {rf} {mark(rf)}   在位={fp.value}')
print(f'GetFilter(当前)                → {r} {mark(r)}   当前滤光片位 = {f.value}')
for i in range(1, 7):
    info = ctypes.create_string_buffer(128)
    ri, _ = call('ShamrockGetFilterInfo', [I32, I32, PCHAR], dev, i, info)
    if ri == SUCCESS:
        t = info.value.decode('gbk', 'replace').strip()
        if t:
            print(f'  滤光片位{i}: "{t}"')

# ---- 附件 / 快门 ----
ap, a = I32(), I32()
ra, _ = call('ShamrockAccessoryIsPresent', [I32, PI32], dev, ctypes.byref(ap))
if ra == SUCCESS and ap.value:
    r, _ = call('ShamrockGetAccessoryState', [I32, I32, PI32], dev, 0, ctypes.byref(a))
    print(f'附件在位=是  状态={a.value if r == SUCCESS else "?"}')
sp, sm = I32(), I32()
rs, _ = call('ShamrockShutterIsPresent', [I32, PI32], dev, ctypes.byref(sp))
r2, _ = call('ShamrockGetShutter', [I32, PI32], dev, ctypes.byref(sm))
if rs == SUCCESS:
    print(f'快门在位={sp.value}  模式={sm.value if r2 == SUCCESS else "?"}')

# ---- EEPROM 光学参数（验证焦距）----
fl_, ad, ft = F32(), F32(), F32()
r, _ = call('ShamrockEepromGetOpticalParams', [I32, PF32, PF32, PF32],
            dev, ctypes.byref(fl_), ctypes.byref(ad), ctypes.byref(ft))
if r == SUCCESS:
    print(f'\nEepromGetOpticalParams        → {r} {mark(r)}   焦距={fl_.value:.1f} mm  '
          f'角偏差={ad.value:.3f}  focal tilt={ft.value:.3f}')

call('ShamrockClose', [])
print('\n' + '=' * 78)
print('体检完成（全程只读，未移动任何机械部件），已调用 Close')
