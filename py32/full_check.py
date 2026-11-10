# -*- coding: utf-8 -*-
"""
光谱仪器系统总检（只读）
  1) 链路与环境：进程占用、GPIB 适配器、FTDI 光谱仪
  2) 单色仪 Shamrock SR-500i（ShamrockCIF.dll）
  3) 多道定标器 SR430（GPIB0::8）
  4) 与《标准配置》逐项对照
全程只读：不发送任何设置类命令。
"""
import ctypes
import ctypes.wintypes as wt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_std  # noqa: E402  标准配置单源

SUCCESS = 20202
SHAMROCK_DIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'
I32 = ctypes.c_int
PI32 = ctypes.POINTER(ctypes.c_int)
F32 = ctypes.c_float
PF32 = ctypes.POINTER(ctypes.c_float)
CHARP = ctypes.c_char_p

out = []
def w(s=''):
    print(s)
    out.append(s)


# ============================ 1. 环境 ============================
w('=' * 72)
w(' 光谱仪器系统总检报告（只读）')
w('=' * 72)
w()
w('【一】链路与环境')
w('-' * 72)

k32 = ctypes.windll.kernel32
psapi = ctypes.windll.psapi
setupapi = ctypes.WinDLL('setupapi')
DIGCF_PRESENT, DIGCF_ALLCLASSES = 0x02, 0x04


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("ClassGuid", ctypes.c_byte * 16),
                ("DevInst", wt.DWORD), ("Reserved", ctypes.POINTER(ctypes.c_ulong))]


setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                          ctypes.c_void_p, wt.DWORD]
setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wt.DWORD,
                                           ctypes.POINTER(SP_DEVINFO_DATA)]
setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p,
                                                 ctypes.POINTER(SP_DEVINFO_DATA),
                                                 ctypes.c_wchar_p, wt.DWORD,
                                                 ctypes.POINTER(wt.DWORD)]

h = setupapi.SetupDiGetClassDevsW(None, None, None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
d = SP_DEVINFO_DATA(); d.cbSize = ctypes.sizeof(d)
devs, i = [], 0
while setupapi.SetupDiEnumDeviceInfo(h, i, ctypes.byref(d)):
    b = ctypes.create_unicode_buffer(512); n = wt.DWORD()
    if setupapi.SetupDiGetDeviceInstanceIdW(h, ctypes.byref(d), b, 512, ctypes.byref(n)):
        devs.append(b.value)
    i += 1

ftdi = [x for x in devs if 'VID_0403' in x.upper()]
gpib = [x for x in devs if 'VID_3923' in x.upper() or 'GPIB' in x.upper()]
w('  在线设备总数            : %d' % len(devs))
w('  光谱仪 USB(FTDI VID_0403): %s' % (ftdi if ftdi else '★ 未检测到'))
w('  GPIB-USB-HS(VID_3923)   : %s' % (gpib if gpib else '★ 未检测到'))

# 进程占用
arr = (ctypes.c_ulong * 4096)(); need = ctypes.c_ulong()
psapi.EnumProcesses(ctypes.byref(arr), ctypes.sizeof(arr), ctypes.byref(need))
busy = []
for j in range(need.value // ctypes.sizeof(ctypes.c_ulong)):
    hp = k32.OpenProcess(0x1000, False, arr[j])
    if hp:
        b = ctypes.create_unicode_buffer(260)
        if psapi.GetModuleBaseNameW(hp, b, 260):
            if '应用程序' in b.value or 'labview' in b.value.lower():
                busy.append(b.value)
        k32.CloseHandle(hp)
w('  仪器占用程序            : %s' % (set(busy) if busy else '无（空闲）'))
w()

# ============================ 2. 单色仪 ============================
w('【二】单色仪 Andor Shamrock SR-500i')
w('-' * 72)
os.add_dll_directory(SHAMROCK_DIR)
cif = ctypes.WinDLL(os.path.join(SHAMROCK_DIR, 'ShamrockCIF.dll'))
SIG = {
    'ShamrockInitialize': [CHARP],
    'ShamrockClose': [],
    'ShamrockGetNumberDevices': [PI32],
    'ShamrockGetSerialNumber': [I32, CHARP],
    'ShamrockEepromGetOpticalParams': [I32, PF32, PF32, PF32],
    'ShamrockGetNumberGratings': [I32, PI32],
    'ShamrockGetGratingInfo': [I32, I32, PF32, CHARP, PI32, PI32],
    'ShamrockGetGrating': [I32, PI32],
    'ShamrockGetTurret': [I32, PI32],
    'ShamrockGetWavelength': [I32, PF32],
    'ShamrockGetWavelengthLimits': [I32, I32, PF32, PF32],
    'ShamrockAtZeroOrder': [I32, PI32],
    'ShamrockWavelengthIsPresent': [I32, PI32],
    'ShamrockGetAutoSlitWidth': [I32, I32, PF32],
    'ShamrockAutoSlitIsPresent': [I32, I32, PI32],
    'ShamrockGetFlipperMirror': [I32, I32, PI32],
    'ShamrockFlipperMirrorIsPresent': [I32, I32, PI32],
    'ShamrockGetFilter': [I32, PI32],
    'ShamrockGetFilterInfo': [I32, I32, CHARP],
    'ShamrockFilterIsPresent': [I32, PI32],
    'ShamrockGetShutter': [I32, PI32],
    'ShamrockShutterIsPresent': [I32, PI32],
    'ShamrockAccessoryIsPresent': [I32, PI32],
    'ShamrockGetDetectorOffset': [I32, PI32],
    'ShamrockGetDetectorOffsetPort2': [I32, PI32],
    'ShamrockGetGratingOffset': [I32, I32, PI32],
    'ShamrockGetCCDLimits': [I32, I32, PF32, PF32],
    'ShamrockGetPort': [I32, PI32],
    'ShamrockGetNumberPixels': [I32, PI32],
    'ShamrockGetPixelWidth': [I32, PF32],
}
for nm, a in SIG.items():
    f = getattr(cif, nm); f.argtypes = a; f.restype = ctypes.c_uint32

DEV = 0
w('  Initialize              : %d %s' % (cif.ShamrockInitialize(None),
                                          '(成功)' if cif.ShamrockInitialize(None) == SUCCESS else ''))

nd = I32(); r = cif.ShamrockGetNumberDevices(ctypes.byref(nd))
w('  设备数                  : %d (码 %d)' % (nd.value, r))

if nd.value > 0:
    buf = ctypes.create_string_buffer(128)
    r = cif.ShamrockGetSerialNumber(DEV, buf)
    w('  序列号                  : %s (码 %d)' % (buf.value.decode('latin1', 'replace'), r))

    fl, ad, ft_ = F32(), F32(), F32()
    r = cif.ShamrockEepromGetOpticalParams(DEV, ctypes.byref(fl), ctypes.byref(ad), ctypes.byref(ft_))
    w('  焦距                    : %.4f m  (码 %d)' % (fl.value, r))
    w('  EEPROM 角偏差/倾斜      : %.3f / %.3f' % (ad.value, ft_.value))

    ng = I32(); cif.ShamrockGetNumberGratings(DEV, ctypes.byref(ng))
    w('  装片数                  : %d' % ng.value)
    for k in range(1, (ng.value or 0) + 1):
        lines = F32(); blaze = ctypes.create_string_buffer(64)
        home = I32(); off = I32()
        r = cif.ShamrockGetGratingInfo(DEV, k, ctypes.byref(lines), blaze,
                                       ctypes.byref(home), ctypes.byref(off))
        mn, mx = F32(), F32()
        cif.ShamrockGetWavelengthLimits(DEV, k, ctypes.byref(mn), ctypes.byref(mx))
        w('    光栅%d: %.0f 线/mm  闪耀=%s  范围=%.1f~%.1f nm  home=%d offset=%d (码 %d)'
          % (k, lines.value, blaze.value.decode('latin1', 'replace'),
             mn.value, mx.value, home.value, off.value, r))

    g = I32(); cif.ShamrockGetGrating(DEV, ctypes.byref(g))
    t = I32(); cif.ShamrockGetTurret(DEV, ctypes.byref(t))
    wl = F32(); cif.ShamrockGetWavelength(DEV, ctypes.byref(wl))
    zo = I32(); cif.ShamrockAtZeroOrder(DEV, ctypes.byref(zo))
    wp = I32(); cif.ShamrockWavelengthIsPresent(DEV, ctypes.byref(wp))
    w('  当前光栅 / 转塔位       : %d / %d' % (g.value, t.value))
    w('  当前波长                : %.2f nm' % wl.value)
    w('  在零级 / 波长机构在位   : %d / %d' % (zo.value, wp.value))

    w('  --- 电动狭缝（索引: 1侧入 2直入 3侧出 4直出）---')
    for idx in range(1, 5):
        pr = I32(); rp = cif.ShamrockAutoSlitIsPresent(DEV, idx, ctypes.byref(pr))
        sw = F32(); r  = cif.ShamrockGetAutoSlitWidth(DEV, idx, ctypes.byref(sw))
        w('    索引%d: 在位=%d (码%d)   宽度=%s (码%d)'
          % (idx, pr.value, rp, ('%.1f um' % sw.value) if r == SUCCESS else '—', r))

    w('  --- 摆镜（flipper 1-based: 1入口 2出口；port 0直通 1侧出）---')
    PORT = {0: '直通', 1: '侧出'}
    for flp, nm in ((1, '入口'), (2, '出口')):
        pr = I32(); rp = cif.ShamrockFlipperMirrorIsPresent(DEV, flp, ctypes.byref(pr))
        p  = I32(); r  = cif.ShamrockGetFlipperMirror(DEV, flp, ctypes.byref(p))
        w('    %s(flipper=%d): 在位=%d (码%d)   port=%s (码%d)'
          % (nm, flp, pr.value, rp, PORT.get(p.value, '?%d' % p.value) if r == SUCCESS else '—', r))

    w('  --- 滤光片轮 ---')
    fp = I32(); cif.ShamrockFilterIsPresent(DEV, ctypes.byref(fp))
    fv = I32(); r = cif.ShamrockGetFilter(DEV, ctypes.byref(fv))
    w('    在位=%d   当前位置=%d (码%d)' % (fp.value, fv.value, r))
    names = []
    for k in range(1, 7):
        ib = ctypes.create_string_buffer(64)
        if cif.ShamrockGetFilterInfo(DEV, k, ib) == SUCCESS:
            names.append('%d:%s' % (k, ib.value.decode('gbk', 'replace').strip()))
    w('    各位名称                : %s' % (', '.join(names) if names else '(读取失败)'))

    sp = I32(); cif.ShamrockShutterIsPresent(DEV, ctypes.byref(sp))
    w('  快门                    : 在位=%d' % sp.value)
    ap = I32(); cif.ShamrockAccessoryIsPresent(DEV, ctypes.byref(ap))
    w('  附件(Accessory)         : 在位=%d' % ap.value)

    o1 = I32(); cif.ShamrockGetDetectorOffset(DEV, ctypes.byref(o1))
    o2 = I32(); cif.ShamrockGetDetectorOffsetPort2(DEV, ctypes.byref(o2))
    w('  探测器偏移 Port1/Port2  : %d / %d' % (o1.value, o2.value))

    go1 = I32(); go2 = I32()
    cif.ShamrockGetGratingOffset(DEV, 1, ctypes.byref(go1))
    cif.ShamrockGetGratingOffset(DEV, 2, ctypes.byref(go2))
    w('  光栅 offset(1/2)        : %d / %d' % (go1.value, go2.value))

    for port, nm in ((0, '直通口'), (1, '侧出口')):
        lo, hi = F32(), F32()
        if cif.ShamrockGetCCDLimits(DEV, port, ctypes.byref(lo), ctypes.byref(hi)) == SUCCESS:
            w('  CCD 软限(%s)         : %.0f ~ %.0f nm' % (nm, lo.value, hi.value))

    # 注: ShamrockGetNumberPixels / ShamrockGetPixelWidth / ShamrockGetPort
    #     在本 Zolix 定制 dll 上调用会触发 access violation（可能需先 SetNumberPixels），
    #     且非本系统必要项，故跳过。

    cif.ShamrockClose()
w()

# ============================ 3. SR430 ============================
w('【三】多道定标器 Stanford Research SR430（GPIB0::8）')
w('-' * 72)
BWTH_TBL = {0: '5 ns', 1: '40 ns', 2: '80 ns', 3: '160 ns', 4: '320 ns', 5: '640 ns',
            6: '1.28 us', 7: '2.56 us', 8: '5.12 us', 9: '10.24 us', 10: '20.48 us',
            11: '40.96 us', 12: '81.92 us', 13: '163.84 us', 14: '327.68 us',
            15: '655.36 us', 16: '1.3107 ms', 17: '2.6214 ms', 18: '5.2429 ms',
            19: '10.486 ms'}
SR430 = {}
try:
    gp = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
    for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
        getattr(gp, fn).restype = ctypes.c_int
    gp.ibfindA.argtypes = [CHARP]; gp.ibfindA.restype = ctypes.c_int
    gp.ibdev.argtypes = [I32] * 6; gp.ibdev.restype = ctypes.c_int
    gp.ibwrt.argtypes = [I32, CHARP, ctypes.c_long]
    gp.ibrd.argtypes = [I32, CHARP, ctypes.c_long]
    if gp.ibfindA(b'GPIB0') < 0:
        w('  ★ GPIB0 接口不可用')
    else:
        ud = gp.ibdev(0, 8, 0, 11, 1, 0)
        if ud < 0:
            w('  ★ 无法打开 GPIB0::8')
        else:
            def q(cmd):
                import time; time.sleep(0.1)
                if gp.ibwrt(ud, cmd.encode(), len(cmd)) & 0x8000:
                    return None
                b = ctypes.create_string_buffer(2048)
                if gp.ibrd(ud, b, 2047) & 0x8000:
                    return None
                return b.value.decode('latin1').strip()
            idn = q('*IDN?')
            SR430['*IDN?'] = idn
            w('  识别                    : %s' % idn)
            for cmd, note in [
                ('OUTP?', '输出接口 (1=GPIB)'), ('TRLV?', '触发电平 V'),
                ('TRSL?', '触发沿 (0上升/1下降)'), ('DCLV?', '鉴别器电平 V'),
                ('DCSL?', '鉴别器沿 (0上升/1下降)'), ('BCLK?', 'Bin时钟 (0内/1外)'),
                ('BWTH?', 'Bin宽度档位'), ('BREC?', '记录长度 (x1024 bins)'),
                ('RSCN?', '每轮记录数'), ('BOFF?', '触发偏置'),
                ('ACMD?', '累加模式 (0加/1交替/2外部)'), ('TCNT?', '交替计数'),
                ('PTOG?', '交替暂停'), ('*STB?', '状态字节'), ('*ESR?', '事件寄存器'),
                ('ERRS?', '错误状态'), ('MCSS?', 'MCS 状态'),
            ]:
                v = q(cmd)
                SR430[cmd] = v
                extra = ''
                if cmd == 'BWTH?' and v:
                    extra = ' -> %s' % BWTH_TBL.get(int(v), '?')
                if cmd == 'BREC?' and v:
                    extra = ' -> %d bins (%dk)' % (int(v) * 1024, int(v))
                w('  %-8s %-24s %s%s' % (cmd, note, v if v is not None else '(无响应)', extra))
except Exception as e:
    w('  ★ SR430 读取异常: %r' % e)
w()

# ============================ 4. 标准配置对照 ============================
w('【四】与《标准配置》逐项对照')
w('-' * 72)
srlv = SR430.get('TRLV?')
def fnum(s):
    try: return float(s)
    except (TypeError, ValueError): return None

checks = [
    ('GPIB 端口与资源名', 'GPIB0::8::INSTR', 'GPIB0 可用且 SR430@8 有响应'
     if SR430.get('*IDN?') else '★ 未响应'),
    ('触发沿', {'0': '上升沿', '1': '下降沿'}.get(str(sp_std.TRIG_SLOPE), '?'),
     {'1': '下降沿', '0': '上升沿'}.get(SR430.get('TRSL?', ''), '?')),
    ('鉴别器电平', '%.3f V' % sp_std.DISC_V, '%s V' % SR430.get('DCLV?')),
    ('鉴别器触发沿', '下降沿', {'1': '下降沿', '0': '上升沿'}.get(SR430.get('DCSL?', ''), '?')),
    ('触发阈值电平', '-0.2 V', '%s V' % srlv),
]
w('  %-20s %-18s %s' % ('项', '标准值', '实测'))
w('  ' + '-' * 60)
for nm, std, act in checks:
    w('  %-20s %-18s %s' % (nm, std, act))

w()
w('  【单色仪侧】关键项（详值见【二】）')
w('  %-20s %-18s %s' % ('光栅', '1', str(SR430.get('_grating', '见【二】'))))
w('  波长 / 摆镜 / 狭缝 / filter 的实测值见【二】')
w()
w('  【链路侧】')
w('  光谱仪 USB(FTDI)        : %s' % ('在线' if ftdi else '★ 离线'))
w('  GPIB-USB-HS             : %s' % ('在线' if gpib else '★ 离线'))
w('  仪器占用                : %s' % ('空闲' if not busy else '被占用 %s' % busy))

w()
w('=' * 72)
w(' 总检完成')
w('=' * 72)

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..',
                       '总检原始输出.txt'), 'w', encoding='utf-8') as fp:
    fp.write('\n'.join(out))
print('\n[原始输出已存: 总检原始输出.txt]')
