# -*- coding: utf-8 -*-
"""
仪器在线施工 · 一键脚本（阶段 1 + 阶段 2）

用法：
    py32\\python.exe py32\\field_session.py              # 只做阶段 1（只读，不发任何设置命令）
    py32\\python.exe py32\\field_session.py --motion     # 追加阶段 2（会转动转塔，约 60 秒/次）

产出：
    现场验证_在线施工_YYYYMMDD_HHMM.txt   （含全部读数 + 与标准配置的对照）

设计要点（对应《重构实现约束_实测依据.md》）：
  · 成功码 = 20202，不是 0                                        （C4）
  · SetGrating 返回码不可信 → 一律"动作后回读"判定                 （C5/C6）
  · 先设光栅、再设波长                                            （C8）
  · 狭缝索引 1-based（1 侧入/2 直入/3 侧出/4 直出）                （C15）
  · 摆镜 flipper 索引 1-based（1 入口 / 2 出口，出口用 2！）        （C12）
  · 禁止调用 GetNumberPixels / GetPixelWidth / GetPort            （C27，一调即崩）
"""
import ctypes
import os
import sys
import time
import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_std  # noqa: E402  标准配置单源

SUCCESS = 20202
SHAMROCK_DIR = r'C:\LabVIEW2011\user.lib\ShamrockCIF'
DEV = 0
WITH_MOTION = '--motion' in sys.argv

I32 = ctypes.c_int
PI32 = ctypes.POINTER(ctypes.c_int)
F32 = ctypes.c_float
PF32 = ctypes.POINTER(ctypes.c_float)
CP = ctypes.c_char_p
U32 = ctypes.c_uint32

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAMP = datetime.datetime.now().strftime('%Y%m%d_%H%M')
OUT_TXT = os.path.join(BASE, '现场验证_在线施工_%s.txt' % STAMP)

_lines = []


def w(s=''):
    print(s, flush=True)
    _lines.append(str(s))


def save():
    with open(OUT_TXT, 'w', encoding='utf-8') as f:
        f.write('\n'.join(_lines) + '\n')
    print('\n[已存档] %s' % OUT_TXT, flush=True)


# ---------------------------------------------------------------- 占用检测
def check_busy():
    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    arr = (ctypes.c_ulong * 2048)()
    need = ctypes.c_ulong()
    psapi.EnumProcesses(ctypes.byref(arr), ctypes.sizeof(arr), ctypes.byref(need))
    found = []
    for i in range(need.value // ctypes.sizeof(ctypes.c_ulong)):
        h = k32.OpenProcess(0x1000, False, arr[i])
        if not h:
            continue
        b = ctypes.create_unicode_buffer(260)
        if psapi.GetModuleBaseNameW(h, b, 260):
            n = b.value
            if any(k in n.lower() for k in ('labview', '应用程序', '寿命')):
                found.append(n)
        k32.CloseHandle(h)
    return sorted(set(found))


# ---------------------------------------------------------------- Shamrock
def load_shamrock():
    os.add_dll_directory(SHAMROCK_DIR)
    c = ctypes.WinDLL(os.path.join(SHAMROCK_DIR, 'ShamrockCIF.dll'))
    sig = {
        # 参数个数逐条对照 ShamrockCIF.h 核实，勿凭记忆改
        'ShamrockInitialize': ([CP], U32),
        'ShamrockGetNumberDevices': ([PI32], U32),
        'ShamrockGetSerialNumber': ([I32, CP], U32),
        'ShamrockGetGrating': ([I32, PI32], U32),
        'ShamrockGetWavelength': ([I32, PF32], U32),
        'ShamrockGetWavelengthLimits': ([I32, I32, PF32, PF32], U32),   # 4 参数
        'ShamrockGetTurret': ([I32, PI32], U32),
        'ShamrockGetAutoSlitWidth': ([I32, I32, PF32], U32),
        'ShamrockAutoSlitIsPresent': ([I32, I32, PI32], U32),
        'ShamrockFlipperMirrorIsPresent': ([I32, I32, PI32], U32),
        'ShamrockGetFlipperMirror': ([I32, I32, PI32], U32),
        'ShamrockGetFilter': ([I32, PI32], U32),
        'ShamrockSetGrating': ([I32, I32], U32),
        'ShamrockSetWavelength': ([I32, F32], U32),
        'ShamrockClose': ([], U32),
    }
    for n, (a, r) in sig.items():
        f = getattr(c, n)
        f.argtypes = a
        f.restype = r
    return c


# ---------------------------------------------------------------- SR430 (GPIB)
class SR430:
    """极简只读封装：只发带 ? 的查询命令"""
    def __init__(self):
        self.ok = False
        try:
            g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
            for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
                getattr(g, fn).restype = ctypes.c_int
            g.ibdev.argtypes = [I32] * 6
            g.ibdev.restype = I32
            g.ibwrt.argtypes = [I32, CP, ctypes.c_long]
            g.ibwrt.restype = I32
            g.ibrd.argtypes = [I32, CP, ctypes.c_long]
            g.ibrd.restype = I32
            self.g = g
            self.ud = g.ibdev(0, 8, 0, 11, 1, 0)
            if self.ud < 0:
                return
            g.ibtmo(self.ud, 13)          # 10 s
            self.ok = True
        except Exception:
            self.ok = False

    def q(self, cmd):
        if not self.ok:
            return None
        if self.g.ibwrt(self.ud, cmd.encode(), len(cmd)) & 0x8000:
            return None
        buf = ctypes.create_string_buffer(256)
        time.sleep(0.15)
        self.g.ibrd(self.ud, buf, 255)
        return buf.value.decode('latin1', 'replace').strip()


# ---------------------------------------------------------------- 主流程
w('=' * 74)
w(' 仪器在线施工 · 阶段1(只读)%s' % (' + 阶段2(动作)' if WITH_MOTION else ''))
w(' 时间 %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
w('=' * 74)
w()

# ---- 0 占用检测
w('【0】设备占用检测')
w('-' * 74)
busy = check_busy()
if busy:
    w('  ✗ 检测到占用进程：%s' % busy)
    w('  → 请先退出 LabVIEW / 寿命测量程序，再重跑本脚本（设备独占，不能并行）')
    save()
    sys.exit(1)
w('  ✓ 无占用，设备空闲')
w()

# ---- 1 单色仪
w('【1】单色仪 Shamrock（只读）')
w('-' * 74)
c = load_shamrock()
init = c.ShamrockInitialize(None)
w('  Initialize                 : %d %s' % (init, '✓' if init == SUCCESS else '✗'))
if init != SUCCESS:
    w('  → 初始化失败，检查 USB / 电源 / FTDI 驱动')
    save()
    sys.exit(1)

n = I32(); r = c.ShamrockGetNumberDevices(ctypes.byref(n))
w('  GetNumberDevices           : %d  设备数 = %d' % (r, n.value))
if n.value == 0:
    w('  ✗ 设备数 0 —— 光谱仪未连接（USB 未插或未通电）')
    save()
    sys.exit(1)

sn = ctypes.create_string_buffer(128)
r = c.ShamrockGetSerialNumber(DEV, sn)
w('  序列号                     : %s (%d)' % (sn.value.decode('latin1', 'replace'), r))

g = I32(); r = c.ShamrockGetGrating(DEV, ctypes.byref(g))
w('  当前光栅                   : %d (%d) %s' % (g.value, r, '∈{1,2} ✓' if g.value in (1, 2) else '✗ 空位!'))

wl = F32(); r = c.ShamrockGetWavelength(DEV, ctypes.byref(wl))
w('  当前波长                   : %.2f nm (%d)' % (wl.value, r))

lo, hi = F32(), F32()
r = c.ShamrockGetWavelengthLimits(DEV, g.value, ctypes.byref(lo), ctypes.byref(hi))
w('  波长范围(光栅%d)            : %.1f ~ %.1f nm (%d)' % (g.value, lo.value, hi.value, r))

tur = I32(); r = c.ShamrockGetTurret(DEV, ctypes.byref(tur))
w('  转塔位置                   : %d (%d)' % (tur.value, r))

w('  电动狭缝（索引 1 侧入 / 2 直入 / 3 侧出 / 4 直出）')
w('    ※ API 语义：IsPresent 恒返回 20202，看 present 值(0/1)判存在；Get* 对未装索引返回 20201')
for idx, name in ((1, '侧入'), (2, '直入'), (3, '侧出'), (4, '直出')):
    pr = I32(); rp = c.ShamrockAutoSlitIsPresent(DEV, idx, ctypes.byref(pr))
    wd = F32(); rw = c.ShamrockGetAutoSlitWidth(DEV, idx, ctypes.byref(wd))
    if pr.value:
        w('    %d %s : 在位  宽度 %.1f µm    (IsPresent %d/present=%d, GetWidth %d)'
          % (idx, name, wd.value, rp, pr.value, rw))
    else:
        w('    %d %s : 未装 → 应跳过      (IsPresent %d/present=%d, GetWidth %d)'
          % (idx, name, rp, pr.value, rw))
        w('         ↑ 判据看 present=0，「不是」看返回码；此时不得报错中止')

w('  摆镜（flipper 1-based：1 入口 / 2 出口；port 0 直通 / 1 侧出）')
for fl, name in ((1, '入口'), (2, '出口')):
    pr = I32(); rp = c.ShamrockFlipperMirrorIsPresent(DEV, fl, ctypes.byref(pr))
    pt = I32(); rq = c.ShamrockGetFlipperMirror(DEV, fl, ctypes.byref(pt))
    if pr.value:
        w('    %d %s : 在位  port=%d (%s)   (IsPresent %d/present=%d, GetMirror %d)'
          % (fl, name, pt.value, '侧出' if pt.value == 1 else '直通', rp, pr.value, rq))
    else:
        w('    %d %s : 未装 → 应跳过      (IsPresent %d/present=%d, GetMirror %d)'
          % (fl, name, rp, pr.value, rq))

ft = I32(); r = c.ShamrockGetFilter(DEV, ctypes.byref(ft))
w('  滤光片                     : %d (%d)' % (ft.value, r))
w()

# ---- 2 SR430
w('【2】SR430（GPIB0::8，只读查询）')
w('-' * 74)
sr = SR430()
if not sr.ok:
    w('  ✗ GPIB 通道打开失败（检查 GPIB-USB-HS 是否在线）')
else:
    idn = sr.q('*IDN?')
    w('  *IDN?   : %s' % (idn if idn else '无响应'))
    for label, cmd in (('触发电平 TRLV', 'TRLV?'), ('触发沿 TRSL', 'TRSL?'),
                       ('鉴别器电平 DCLV', 'DCLV?'), ('鉴别器沿 DCSL', 'DCSL?'),
                       ('Bin 宽度 BWTH', 'BWTH?'), ('记录长度 BREC', 'BREC?'),
                       ('扫描次数 RSCN', 'RSCN?'), ('触发偏置 BOFF', 'BOFF?'),
                       ('错误状态 ERRS', 'ERRS?'), ('状态字节 *STB', '*STB?')):
        v = sr.q(cmd)
        w('  %-18s: %s' % (label, v if v is not None else '无响应'))
w()

# ---- 3 标准配置对照
w('【3】标准配置对照（12 项）')
w('-' * 74)
std = [
    ('GPIB 端口可用', True),
    ('SR430 地址 8 响应', bool(sr.ok and sr.q('*IDN?'))),
    ('触发电平 -0.2 V', (sr.q('TRLV?') or '') .startswith('-0.2')),
    ('触发沿 %s' % ('上升沿' if sp_std.TRIG_SLOPE == 0 else '下降沿'),
     (sr.q('TRSL?') or '').strip() == str(sp_std.TRIG_SLOPE)),
    ('鉴别器电平 %s V' % sp_std.disc_v_str(),
     (sr.q('DCLV?') or '').startswith(sp_std.disc_v_str())),
    ('鉴别器沿 下降沿', (sr.q('DCSL?') or '') == '1'),
    ('单色仪设备号 0', n.value == 1),
    ('光栅 1', g.value == 1),
    ('摆镜 侧出', False),
    ('波长 500 nm', abs(wl.value - 500) < 0.5),
    ('狭缝(侧入) 10 µm', False),
    ('filter 1', ft.value == 1),
]
pr = I32(); c.ShamrockFlipperMirrorIsPresent(DEV, 2, ctypes.byref(pr))
if pr.value:
    pt = I32(); c.ShamrockGetFlipperMirror(DEV, 2, ctypes.byref(pt))
    std[8] = ('摆镜 侧出', pt.value == 1)
ps = I32(); c.ShamrockAutoSlitIsPresent(DEV, 1, ctypes.byref(ps))
if ps.value:
    sw = F32(); c.ShamrockGetAutoSlitWidth(DEV, 1, ctypes.byref(sw))
    std[10] = ('狭缝(侧入) 10 µm', abs(sw.value - 10) < 0.5)

okc = 0
for name, good in std:
    w('  %-24s %s' % (name, '✓' if good else '✗'))
    okc += 1 if good else 0
w('  → %d / %d 项一致' % (okc, len(std)))
w()

# ---- 4 阶段2（可选动作）
if WITH_MOTION:
    w('【4】阶段2 · 语义复验（会转动转塔，约 60 秒/次）')
    w('-' * 74)
    w('  判据：以【回读值】为准，不看返回码  ← C5/C6 的现场复验')
    w()

    def move(grating):
        t = time.time()
        r = c.ShamrockSetGrating(DEV, grating)
        dt = time.time() - t
        time.sleep(2)
        gg = I32(); c.ShamrockGetGrating(DEV, ctypes.byref(gg))
        w('  SetGrating(%d) → 返回 %d，耗时 %.1f s，回读 %d %s'
          % (grating, r, dt, gg.value, '✓' if gg.value == grating else '✗ 不一致'))
        if r != SUCCESS and gg.value == grating:
            w('     ↑ 注意：返回码非 20202 但动作已生效 —— 这正是"不能只看返回码"的实证')

    move(2)
    move(1)
    t = time.time()
    r = c.ShamrockSetWavelength(DEV, 500.0)
    dt = time.time() - t
    time.sleep(2)
    ww = F32(); c.ShamrockGetWavelength(DEV, ctypes.byref(ww))
    w('  SetWavelength(500.0) → 返回 %d，耗时 %.1f s，回读 %.2f nm %s'
      % (r, dt, ww.value, '✓' if abs(ww.value - 500) < 0.5 else '✗'))
    w()
    w('  收尾状态：光栅 %d / 波长 %.2f nm（应为 1 / 500.00）' % (gg.value, ww.value))
    w()

c.ShamrockClose()
w('=' * 74)
w(' 完成。下一步：阶段3（LabVIEW 逐个跑重建 VI，对照本文件读数）')
w('=' * 74)
save()
