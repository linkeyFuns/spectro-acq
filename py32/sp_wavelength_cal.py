# -*- coding: utf-8 -*-
"""Hg 灯波长标定（253.65 nm 谱线）

用法（必须 32 位 Python）：
    py32\\python.exe -u py32\\sp_wavelength_cal.py                # 默认标定 253.65 nm
    py32\\python.exe -u py32\\sp_wavelength_cal.py --center 546.07 --span 1.5 --step 0.05
    py32\\python.exe -u py32\\sp_wavelength_cal.py --dry          # 离线自测（不连仪器）

    扩窗扫宽峰（出口狭缝调宽时用，顺便测 FWHM 反推真实缝宽）：
    py32\\python.exe -u py32\\sp_wavelength_cal.py --center 253.65 --span 4 --step 0.05
        → 报告会给出 FWHM 与「推算出口缝宽」，可用于标定手动出口狭缝

原理：把单色仪波长在标称谱线附近逐点扫描，找到计数率峰值位置，
     与标准谱线真值比较 → 得到该波长处的偏差 Δ，据此修正设定值。
     修正约定：目标波长 W 的设定值应为 (W − Δ)。

     同时算半高全宽 FWHM，并用倒线色散 RLD（由光栅方程算出）换算成「推算出口缝宽」——
     这是在出口缝明显宽于入口像宽时，对缝宽的一种绝对测量（用于标定手动出口狭缝）。

前置条件（脚本会检查并提示）：
  · PMT 高压已在工作点（-1000 V）
  · 光栅 1（1200 l/mm，闪耀 300 nm —— UV 段效率更高）
  · 出口摆镜位 1、狭缝 10 µm、滤光片位 1
  · Hg 灯已点亮并稳定，光纤收光端对准 Hg 灯，环境遮光

  脚本会**强制**把 SR430 的 BWTH 设为 16（记录窗 1.342 s）并读回核对，
  再开始采集；若读回不一致直接放弃，避免 cps 因窗口不符被静默算错。

"""
import argparse
import ctypes
import datetime
import io
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 本文件所在目录
import sp_paths  # noqa: E402  路径唯一来源
import sp_bins  # noqa: E402  1024-bin 读数的唯一实现（与 sp_worker 共用）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_optics  # noqa: E402  原子写唯一实现（根目录模块，见 atomic_write_text）
BASE = sp_paths.BASE                          # ★ 不再写死绝对路径
DLL_DIR = sp_paths.DLL_DIR
OUTDIR = sp_paths.SNAP_DIR

# ★ 2026-10-20：收敛到 sp_optics（AUX2→高压换算的唯一来源）
HV_SCALE = sp_optics.HV_SCALE
T_BIN = 1.3107e-3
NBINS = 1024
REC_WINDOW = NBINS * T_BIN
SHAMROCK_OK = 20202
SETTLE_S = 0.9          # 波长机械到位后的稳定时间

# ★ 2026-10-20 真机复核：各 BWTH 档对应的单 bin 宽度（权威表，与 sp_worker.BIN_WIDTH
#   完全一致，已交叉核对）。此前的 bug：脚本**从不设 BWTH**，却又按 BWTH=16 的窗口
#   （1.342 s）除计数 → 仪器若停在别的档，cps 被按比例算错且静默不报错
#   （停在默认 14 → 窗口 0.336 s → cps 低估 4 倍，记忆里点名的"最危险"那类）。
#   修复：标定前强制设 BWTH 并读回核对；cps 分母一律按"读回档位"的真实窗口算。
BIN_WIDTH = {0: 5e-9, 1: 40e-9, 2: 80e-9, 3: 160e-9, 4: 320e-9, 5: 640e-9,
             6: 1.28e-6, 7: 2.56e-6, 8: 5.12e-6, 9: 10.24e-6, 10: 20.48e-6,
             11: 40.96e-6, 12: 81.92e-6, 13: 163.84e-6, 14: 327.68e-6,
             15: 655.36e-6, 16: 1.31072e-3, 17: 2.62144e-3, 18: 5.24288e-3,
             19: 10.48576e-3}
TARGET_BWTH = 16            # 标定用最长窗（1.342 s）：弱 Hg 线要最大信噪比
TARGET_BREC = 1             # 记录长度 = 1×1024 bins（read_once 按 1024 bin 读数）


def bin_width_s(bwth):
    """单 bin 宽度（秒），按读回的 BWTH 档位换算。"""
    return BIN_WIDTH.get(int(bwth), 1.31072e-3)

os.environ['PATH'] = DLL_DIR + ';' + os.environ.get('PATH', '')
os.add_dll_directory(DLL_DIR)


# ---------------- 峰值定位（可离线测） ----------------
def find_peak(wls, counts, bg=0.0):
    """三点抛物线插值找峰 → (峰位, 峰计数, 是否可信)"""
    y = [c - bg for c in counts]
    if len(y) < 3:
        return None, None, False
    i = max(range(len(y)), key=lambda k: y[k])
    if i == 0 or i == len(y) - 1:
        return wls[i], y[i], False       # 顶点落在边界，不可信
    y0, y1, y2 = y[i - 1], y[i], y[i + 1]
    denom = (y0 - 2 * y1 + y2)
    if abs(denom) < 1e-9:
        return wls[i], y1, False
    delta = 0.5 * (y0 - y2) / denom      # 以步长为单位的偏移
    step = wls[1] - wls[0]
    return wls[i] + delta * step, y1, True


# ---------------- 倒线色散 RLD（由光栅方程算出，绝对量） ----------------
GROOVES = 1200.0        # l/mm（光栅 1）
FOCAL_MM = 500.0        # 单色仪焦距 mm
DIFF_ORDER = 1


def rld_nm_per_mm(lam_nm, grooves=GROOVES, f_mm=FOCAL_MM, m=DIFF_ORDER):
    """倒线色散 dλ/dx（nm/mm）

    光栅方程：sinβ = m·λ·N（λ 用 nm、N 用 l/mm，故乘 1e-6）
    dλ/dx = 1e6 · cosβ / (m · N · f)
    例：N=1200、f=500 → 253.65 nm 处 ≈ 1.59 nm/mm；500 nm 处 ≈ 1.33 nm/mm
    """
    s = m * lam_nm * grooves * 1e-6
    if s >= 1.0:
        return None
    cosb = (1.0 - s * s) ** 0.5
    return 1e6 * cosb / (m * grooves * f_mm)


def fwhm_nm(wls, counts, bg=0.0):
    """半高全宽（线性插值）→ (fwhm_nm, 左半高点, 右半高点, 峰高)，不可算则 None

    以采样最大值为峰高，故 FWHM 略偏小；步长取 FWHM 的 1/10 时误差约 1%。
    任一翼未降到半高（扫描范围不够）则返回 None。
    """
    y = [c - bg for c in counts]
    if len(y) < 5:
        return None
    i = max(range(len(y)), key=lambda k: y[k])
    if i == 0 or i == len(y) - 1:
        return None
    half = y[i] / 2.0
    if half <= 0:
        return None
    step = wls[1] - wls[0]
    j = i
    while j > 0 and y[j] > half:
        j -= 1
    if y[j] > half or y[j + 1] == y[j]:
        return None
    xl = wls[j] + (half - y[j]) / (y[j + 1] - y[j]) * step
    k = i
    while k < len(y) - 1 and y[k] > half:
        k += 1
    if y[k] > half or y[k - 1] == y[k]:
        return None
    xr = wls[k - 1] + (y[k - 1] - half) / (y[k - 1] - y[k]) * step
    return xr - xl, xl, xr, y[i]


def bar(v, vmax, width=40):
    if vmax <= 0:
        return ''
    n = int(round(width * v / vmax))
    return '█' * max(0, min(width, n))


def dry_run(center, span, step):
    """离线自测：合成一条 253.75 nm 处出峰的高斯曲线，验证峰值定位与偏差计算"""
    print('=== 离线自测（--dry，不连仪器）===')
    true_peak = center + 0.10          # 故意把峰放在 +0.1 nm 处
    wls = []
    x = center - span
    while x <= center + span + 1e-9:
        wls.append(round(x, 4))
        x += step
    counts = [int(4000 + 260000 * pow(2.718281828, -((w - true_peak) / 0.18) ** 2))
              for w in wls]
    bg = 4000
    peak_nm, peak_c, ok = find_peak(wls, counts, bg)
    print('  合成峰真值     : %.4f nm' % true_peak)
    print('  定位结果       : %.4f nm（可信=%s，峰计数=%d）' % (peak_nm, ok, peak_c))
    delta = peak_nm - center
    print('  偏差 Δ         : %+.4f nm' % delta)
    print('  修正后设定值   : 目标 %.4f → 设 %.4f nm' % (center, center - delta))
    err = abs(peak_nm - true_peak)
    print('  定位误差       : %.4f nm  %s' % (err, '✅ 通过（<1/4 步长）' if err < step / 4 else '❌ 偏大'))

    # ★ 2026-10-20 真机复核：窗口表自检 + 复现"cps 随档位走"的 bug 修复点
    print('  窗口表自检     :')
    for b in (14, 16):
        print('    BWTH=%2d → 单 bin %.6g s，记录窗 %.4f s'
              % (b, bin_width_s(b), NBINS * bin_width_s(b)))
    assert abs(bin_width_s(16) - 1.31072e-3) < 1e-12
    assert abs(bin_width_s(14) - 327.68e-6) < 1e-12
    tot = 1000.0
    cps14 = tot / (NBINS * bin_width_s(14))
    cps16 = tot / (NBINS * bin_width_s(16))
    print('  同 1000 计数   : 真窗(BWTH=14)=%.1f cps, 旧脚本误用窗(BWTH=16)=%.1f cps'
          % (cps14, cps16))
    print('  → 旧脚本把"14 窗的真实计数"拿去除以 16 的窗 → 仅得真值 %.2f×'
          % (cps16 / cps14))
    print('  → 修复后 read_once 一律按读回档位算分母，停在 14 也不会再低估 4 倍')


# ---------------- 硬件 ----------------
class Rig:
    def __init__(self):
        self.gpib = False
        self.sham = False
        self.g = None
        self.ud = 0
        self.cif = None

    def connect(self):
        try:
            g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
            for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
                getattr(g, fn).restype = ctypes.c_int
            g.ibdev.argtypes = [ctypes.c_int] * 6
            g.ibdev.restype = ctypes.c_int
            g.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
            g.ibwrt.restype = ctypes.c_int
            g.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
            g.ibrd.restype = ctypes.c_int
            g.ibclr.argtypes = [ctypes.c_int]
            ud = g.ibdev(0, 8, 0, 11, 1, 0)
            if not (ud & 0x8000):
                g.ibclr(ud)
                time.sleep(0.2)
                self.g, self.ud = g, ud
                self.gpib = self.qy('*IDN?') is not None
        except OSError:
            self.gpib = False

        try:
            c = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
            c.ShamrockInitialize.argtypes = [ctypes.c_char_p]
            c.ShamrockGetNumberDevices.argtypes = [ctypes.POINTER(ctypes.c_int)]
            c.ShamrockGetGrating.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
            c.ShamrockGetWavelength.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_float)]
            c.ShamrockGetFilter.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
            c.ShamrockGetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int,
                                                   ctypes.POINTER(ctypes.c_int)]
            c.ShamrockGetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int,
                                                   ctypes.POINTER(ctypes.c_float)]
            c.ShamrockSetWavelength.argtypes = [ctypes.c_int, ctypes.c_float]
            c.ShamrockSetWavelength.restype = ctypes.c_int
            c.ShamrockSetGrating.argtypes = [ctypes.c_int, ctypes.c_int]
            c.ShamrockSetGrating.restype = ctypes.c_int
            # ★ 上电后运动轴需复位归位（本 SDK 无 *Home，归位即各 *Reset）
            c.ShamrockWavelengthReset.argtypes = [ctypes.c_int]
            c.ShamrockWavelengthReset.restype = ctypes.c_int
            c.ShamrockAutoSlitReset.argtypes = [ctypes.c_int, ctypes.c_int]
            c.ShamrockAutoSlitReset.restype = ctypes.c_int
            c.ShamrockFlipperMirrorReset.argtypes = [ctypes.c_int, ctypes.c_int]
            c.ShamrockFlipperMirrorReset.restype = ctypes.c_int
            c.ShamrockSetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_float]
            c.ShamrockSetAutoSlitWidth.restype = ctypes.c_int
            c.ShamrockSetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
            c.ShamrockSetFlipperMirror.restype = ctypes.c_int
            c.ShamrockClose.argtypes = []
            if (c.ShamrockInitialize(None) & 0xFFFFFFFF) == SHAMROCK_OK:
                n = ctypes.c_int(0)
                c.ShamrockGetNumberDevices(ctypes.byref(n))
                if n.value > 0:
                    self.cif, self.sham = c, True
        except OSError:
            self.sham = False
        return self.gpib, self.sham

    def wr(self, s):
        return not (self.g.ibwrt(self.ud, s.encode(), len(s)) & 0x8000)

    def qy(self, s):
        if not self.wr(s):
            return None
        b = ctypes.create_string_buffer(2048)
        if self.g.ibrd(self.ud, b, 2047) & 0x8000:
            return None
        t = b.value.decode('latin1').strip()
        return ','.join(t.split(',')[-2:]) if s.startswith('*IDN') else t

    def read_once(self):
        # ★ 先读回实际 BWTH，按"真实窗口"算 cps —— 分母随档位走，永不硬编码偏差
        bw = self.qy('BWTH?')
        try:
            bw = int(bw)
        except (TypeError, ValueError):
            bw = TARGET_BWTH
        rec_window = NBINS * bin_width_s(bw)
        self.wr('CLRS'); time.sleep(0.15)
        self.wr('SSCN'); time.sleep(0.3)
        self.wr('AUX1 5'); time.sleep(0.30)
        self.wr('AUX1 -5'); time.sleep(rec_window + 0.5)
        self.wr('PAUS'); time.sleep(0.2)
        vals = sp_bins.read_ascii_bins(self.g, self.ud, self.wr) or []
        if len(vals) != NBINS:
            return None
        return sum(vals) / rec_window

    def status_report(self):
        print('--- 前置检查 ---')
        if self.gpib:
            a = self.qy('AUX2?')
            try:
                hv = -abs(float(a)) * HV_SCALE
                tag = '工作点 ✅' if abs(abs(hv) - 1000) < 120 else \
                      ('已归零 ⚠（需先升压）' if abs(hv) < 20 else '偏离工作点 ⚠')
                print('  高压        : %.0f V  %s' % (hv, tag))
            except (TypeError, ValueError):
                print('  高压        : 读失败 ⚠')
        else:
            print('  SR430       : 未连接 ❌')
        if self.sham:
            gr = ctypes.c_int(0); rcg = self.cif.ShamrockGetGrating(0, ctypes.byref(gr))
            wl = ctypes.c_float(0); rcw = self.cif.ShamrockGetWavelength(0, ctypes.byref(wl))
            fl = ctypes.c_int(0); rcf = self.cif.ShamrockGetFilter(0, ctypes.byref(fl))
            fp = ctypes.c_int(0); rcp = self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
            sw = ctypes.c_float(0); rcs = self.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))

            def _st(rc, ok, warn):
                rc &= 0xFFFFFFFF
                if rc != SHAMROCK_OK:
                    return '❌（轴未归位 rc=%d，需先 Home）' % rc
                return '✅' if ok else warn
            print('  光栅        : %d %s' % (gr.value, _st(rcg, gr.value == 1, '⚠（UV 段应用光栅 1）')))
            print('  当前波长    : %.2f nm %s' % (wl.value, '' if (rcw & 0xFFFFFFFF) == SHAMROCK_OK else '（读数无效·轴未归位）'))
            print('  滤光片位    : %d %s' % (fl.value, _st(rcf, True, '⚠')))
            print('  出口摆镜    : 位置 %d %s' % (fp.value, _st(rcp, fp.value == 1, '❌（需位置 1）')))
            print('  入缝        : %.1f µm %s' % (sw.value, _st(rcs, abs(sw.value - 10) < 0.5, '⚠（需 10µm）')))
            return ((rcg & 0xFFFFFFFF) == SHAMROCK_OK and gr.value == 1
                    and (rcp & 0xFFFFFFFF) == SHAMROCK_OK and fp.value == 1)
        print('  单色仪      : 未连接 ❌')
        return False

    def set_wl(self, wl):
        r = self.cif.ShamrockSetWavelength(0, ctypes.c_float(wl))
        return (r & 0xFFFFFFFF) == SHAMROCK_OK

    def set_grating(self, g):
        r = self.cif.ShamrockSetGrating(0, ctypes.c_int(int(g)))
        return (r & 0xFFFFFFFF) == SHAMROCK_OK

    def home_shamrock(self):
        """★ 上电后必须归位并设到 UV 段标定就绪态：SR-500i 运动轴（波长/光栅塔、狭缝、摆镜）
        上电后处于未初始化状态（Get 返回 20201），本 SDK 无 *Home，归位靠各 *Reset；
        复位后再显式设 光栅1 / 狭缝10µm / 出口摆镜1。均会驱动电机关键部件，耗时数秒。
        返回 True 表示复位+设就绪态命令全部成功下发。
        """
        if not self.sham:
            return False
        c = self.cif
        t0 = time.time()
        rc = c.ShamrockWavelengthReset(0)
        if (rc & 0xFFFFFFFF) != SHAMROCK_OK:
            print('  ✗ WavelengthReset 失败 rc=%d' % (rc & 0xFFFFFFFF)); return False
        # 归位需数秒：轮询波长轴直到能读到有效位置（rc=20202 且值≥0）
        for _ in range(90):
            wl = ctypes.c_float(0); r = c.ShamrockGetWavelength(0, ctypes.byref(wl))
            if (r & 0xFFFFFFFF) == SHAMROCK_OK and wl.value >= 0:
                break
            time.sleep(1)
        rc = c.ShamrockAutoSlitReset(0, 1)
        if (rc & 0xFFFFFFFF) != SHAMROCK_OK:
            print('  ✗ AutoSlitReset 失败 rc=%d' % (rc & 0xFFFFFFFF)); return False
        time.sleep(2)
        rc = c.ShamrockFlipperMirrorReset(0, 2)
        if (rc & 0xFFFFFFFF) != SHAMROCK_OK:
            print('  ✗ FlipperMirrorReset 失败 rc=%d' % (rc & 0xFFFFFFFF)); return False
        time.sleep(2)
        # 复位后设到 UV 段标定就绪值（光栅1 / 狭缝10µm / 出口摆镜1）
        if not self.set_grating(1):
            print('  ✗ SetGrating(1) 失败'); return False
        rc = c.ShamrockSetAutoSlitWidth(0, 1, ctypes.c_float(10.0))
        if (rc & 0xFFFFFFFF) != SHAMROCK_OK:
            print('  ✗ SetAutoSlitWidth(10µm) 失败 rc=%d' % (rc & 0xFFFFFFFF)); return False
        rc = c.ShamrockSetFlipperMirror(0, 2, ctypes.c_int(1))
        if (rc & 0xFFFFFFFF) != SHAMROCK_OK:
            print('  ✗ SetFlipperMirror(1) 失败 rc=%d' % (rc & 0xFFFFFFFF)); return False
        print('  ✓ 单色仪归位+设就绪态完成（%.1fs）：光栅1 / 狭缝10µm / 出口摆镜1'
              % (time.time() - t0))
        return True

    def set_bwth(self, n):
        """设 bin 宽度档并读回核对；失败返回 None（上层据此判硬错）。"""
        if not self.gpib:
            return None
        if not self.wr('BWTH %d' % int(n)):
            return None
        try:
            return int(self.qy('BWTH?'))
        except (TypeError, ValueError):
            return None

    def set_brec(self, k):
        """设记录长度（×1024 bins）并读回核对；失败返回 None。"""
        if not self.gpib:
            return None
        if not self.wr('BREC %d' % int(k)):
            return None
        try:
            return int(self.qy('BREC?'))
        except (TypeError, ValueError):
            return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--center', type=float, default=253.65,
                    help='标称谱线波长 nm（默认 Hg 253.65）')
    ap.add_argument('--span', type=float, default=2.0, help='半扫描范围 nm（默认 ±2）')
    ap.add_argument('--step', type=float, default=0.1, help='步长 nm（默认 0.1）')
    ap.add_argument('--repeat', type=int, default=1, help='每点重复次数（默认 1）')
    ap.add_argument('--bg-offset', type=float, default=6.0,
                    help='背景点距中心的距离 nm（默认 6）')
    ap.add_argument('--dry', action='store_true', help='离线自测，不连仪器')
    args = ap.parse_args()

    if args.dry:
        dry_run(args.center, args.span, args.step)
        return

    print('=' * 66)
    print('  Hg 灯波长标定   标称 %.2f nm   扫描 %.2f±%.2f nm 步长 %.2f'
          % (args.center, args.center, args.span, args.step))
    print('  时间: %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    print('=' * 66)

    rig = Rig()
    gok, sok = rig.connect()
    if not (gok and sok):
        print('✗ 仪器未就绪：SR430=%s 单色仪=%s —— 先跑 spectro_console.py 的 1 号自检'
              % (gok, sok))
        sys.exit(1)

    # ★ 上电后运动轴必须归位（否则 Get 全返回 20201 且值恒为 0，标定门禁必然拦下）。
    #   Reset 会驱动光栅塔/狭缝/摆镜到机械零位，耗时数秒，属仪器动作。
    print('--- 单色仪归位（Reset 各运动轴）---')
    if not rig.home_shamrock():
        print('✗ 单色仪归位失败，放弃标定。')
        sys.exit(1)

    # ★ 2026-10-20 真机复核：标定前强制把 BWTH/BREC 设到已知档并读回核对，
    #   否则 cps 分母与真实窗口不符 → 静默算错（停在默认 14 会低估 4 倍）。
    bw = rig.set_bwth(TARGET_BWTH)
    if bw != TARGET_BWTH:
        print('✗ BWTH 设 %d 失败（读回=%s）—— cps 口径不可信，放弃'
              % (TARGET_BWTH, bw))
        sys.exit(1)
    brec = rig.set_brec(TARGET_BREC)
    if brec != TARGET_BREC:
        print('✗ BREC 设 %d 失败（读回=%s）—— 1024-bin 读数条件不满足，放弃'
              % (TARGET_BREC, brec))
        sys.exit(1)
    print('  采集窗口      : BWTH=%d → 单 bin %.6g s，记录窗 %.4f s'
          % (bw, bin_width_s(bw), NBINS * bin_width_s(bw)))

    if not rig.status_report():
        print('✗ 前置条件不满足（光栅/摆镜），标定结果不可信。请先修正后再跑。')
        sys.exit(1)
    print('  提示：确认 Hg 灯稳定点亮、光纤对准、环境遮光，然后开始')
    try:
        input('  按 Enter 开始扫描（约 %.0f 秒）…'
              % ((2 * args.span / args.step + 1) * (SETTLE_S + REC_WINDOW + 1.0)))
    except EOFError:
        pass

    # 背景
    bg_wl = args.center - args.span - args.bg_offset
    rig.set_wl(bg_wl)
    time.sleep(1.2)
    bg_vals = [rig.read_once() for _ in range(max(1, args.repeat))]
    bg_vals = [v for v in bg_vals if v is not None]
    bg = statistics.mean(bg_vals) if bg_vals else 0.0
    print('\n  背景点 %.2f nm: %.0f cps' % (bg_wl, bg))

    # 扫描
    wls, counts = [], []
    x = args.center - args.span
    n_point = int(round(2 * args.span / args.step)) + 1
    t0 = time.time()
    while len(wls) < n_point:
        w = round(x, 4)
        if not rig.set_wl(w):
            print('  %.2f nm 设波长失败，跳过' % w)
            x += args.step
            continue
        time.sleep(SETTLE_S)
        vs = [rig.read_once() for _ in range(max(1, args.repeat))]
        vs = [v for v in vs if v is not None]
        if not vs:
            print('  %.2f nm 读数失败，跳过' % w)
        else:
            c = statistics.mean(vs)
            wls.append(w)
            counts.append(c)
            print('  %7.2f nm  %10.0f cps  %s' % (w, c, bar(max(0.0, c - bg), 1)))
        x += args.step

    if len(wls) < 5:
        print('✗ 有效点太少，标定失败')
        sys.exit(1)

    vmax = max(counts) - bg
    print('\n  --- 曲线（扣除背景 %.0f cps）---' % bg)
    for w, c in zip(wls, counts):
        print('  %7.2f  %10.0f  %s' % (w, c, bar(max(0.0, c - bg), max(vmax, 1), 34)))

    peak_nm, peak_c, ok = find_peak(wls, counts, bg)
    delta = peak_nm - args.center
    print('\n' + '=' * 66)
    print('  标称谱线      : %.4f nm' % args.center)
    print('  实测峰位      : %.4f nm  (%s)' % (peak_nm, '可信' if ok else '⚠ 峰在边界/形状异常'))
    print('  峰计数        : %.0f cps（背景 %.0f）' % (peak_c, bg))
    print('  偏差 Δ        : %+.4f nm' % delta)
    print('  修正方法      : 目标波长 W 的设定值改为 (W − Δ)')
    print('                  例：要测 %.2f nm 就设 %.2f nm'
          % (args.center, args.center - delta))

    r = fwhm_nm(wls, counts, bg)
    rld = rld_nm_per_mm(args.center)
    if r is None:
        print('  半高全宽 FWHM : 无法计算（扫描范围不够或曲线不平滑）')
        print('                  → 把 --span 加大到约 4 倍预期 FWHM 再扫一次')
    else:
        print('  半高全宽 FWHM : %.4f nm   （半高点 %.3f / %.3f nm）'
              % (r[0], r[1], r[2]))
        if rld:
            print('  倒线色散 RLD  : %.3f nm/mm  @%.1f nm（光栅 %g l/mm、f=%g mm）'
                  % (rld, args.center, GROOVES, FOCAL_MM))
            print('  推算出口缝宽  : %.1f µm' % (r[0] / rld * 1000.0))
            print('                  仅在出口缝明显宽于入口像宽时成立；')
            print('                  配合刻度读数可标定手动出口狭缝')
    print('=' * 66)

    os.makedirs(OUTDIR, exist_ok=True)
    # ★ 2026-10-20：秒级时间戳 + unique_path。以前是分钟级 + open('w')：
    #   同一 center 一分钟内重跑一次，**静默覆盖**上一份标定原始数据。
    csv_path = sp_paths.unique_path(os.path.join(
        OUTDIR, 'wlcal_%s_%.2fnm.csv' % (sp_paths.stamp(), args.center)))
    _o = io.StringIO()
    _o.write('# Hg 波长标定  nominal_nm=%.4f  span=%.2f  step=%.3f  '
             'slit_um=10  grating=1  bwth=%d  bg_wl=%.2f  bg_cps=%.0f\n'
             % (args.center, args.span, args.step, bw, bg_wl, bg))
    _o.write('wavelength_nm,cps,bg_subtracted\n')
    for w, c in zip(wls, counts):
        _o.write('%.4f,%.0f,%.0f\n' % (w, c, c - bg))
    _o.write('# peak_nm=%.4f  delta_nm=%+.4f  trusted=%d\n' % (peak_nm, delta, int(ok)))
    if r and rld:
        _o.write('# fwhm_nm=%.4f  rld_nm_per_mm=%.4f  implied_exit_slit_um=%.1f\n'
                 % (r[0], rld, r[0] / rld * 1000.0))
    elif r:
        _o.write('# fwhm_nm=%.4f  rld_nm_per_mm=(不可算)  implied_exit_slit_um=(不可算)\n'
                 % (r[0],))
    sp_optics.atomic_write_text(csv_path, _o.getvalue())
    print('  数据已存: %s' % os.path.basename(csv_path))

    try:
        with open(os.path.join(BASE, '操作日志.md'), 'a', encoding='utf-8') as f:
            f.write('- %s  波长标定 %.2f nm：峰位 %.4f，Δ=%+.4f nm\n'
                    % (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                       args.center, peak_nm, delta))
    except OSError as e:
        # ★ 2026-10-08：原来静默 —— 数据存了却没记流水，事后对不上账也不知道
        print('  ⚠ 操作日志写入失败（%s）：%s'
              % (e, os.path.join(BASE, '操作日志.md')))


if __name__ == '__main__':
    main()
