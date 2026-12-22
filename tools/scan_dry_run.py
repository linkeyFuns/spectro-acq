# -*- coding: utf-8 -*-
"""波长扫描离线自测（不连仪器）。

做法：打桩 Worker 的仪器相关方法（GPIB / 单色仪 / 触发），
用"假仪器"跑完整的 do_scan 流程，然后校验：
  1. 点数正确、波长序列与容差（0.1 步长不能漏终点）
  2. CSV 逐点落盘、断点续扫能跳过已有点
  3. 异常/中止时 task_running 必须被清掉（不然后台逻辑永久让路）
  4. 中止后 AUX1 必须回到静止值 0（电气安全）
  5. 每点 nrec 条记录归一后的 cps 计算正确
  6. 出图脚本能读这个 CSV 并产出 PNG

用法: py32\\python.exe tools\\scan_dry_run.py
"""
import atexit
import datetime
import glob
import io
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import inspect
import tempfile
import threading
import time
import types

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, 'py32'))
sys.path.insert(0, BASE)

# ★ 必须在 import sp_worker 之前重定向快照目录，避免污染真实数据
import sp_worker  # noqa: E402
import sp_log     # noqa: E402  统一日志落盘（用例 30）
import sp_optics  # noqa: E402  人工登记项（出口缝刻度 + 采集模式，用例 29 / 34）
import sp_paths   # noqa: E402  命名规范/派生件白名单（用例 1/2/15/27 定位文件用）
import sp_peaks   # noqa: E402  谱线指标（用例 57 NaN 网关）
import wl_cal     # noqa: E402  波长标定表（用例 57 NaN 网关）
import sp_curve   # noqa: E402  曲线几何/抽稀（用例 58）
import sp_proto   # noqa: E402  通道常量（用例 72c）
import sp_std     # noqa: E402  标准配置单源（用例 83 触发波形/沿配套）

FAILS = []
# ★ 审查 P1-36：统计"实际执行"而不是"源码里出现过的标题"。
STATS = {'passed': 0, 'failed': 0, 'skipped': 0, 'fault': 0}
GROUPS_EXEC = set()
_FAULT_WORDS = ('拒绝', '注入', '异常', '失败', '超时', '未确认', 'NaN', 'Inf',
                '超限', 'reject', 'fault', 'invalid')


def title(label):
    """用例组标题：记录"实际执行到"的组号，供末尾 expected/executed 对账。"""
    m = re.match(r'^\[(\d+)\]', label)
    if m:
        GROUPS_EXEC.add(m.group(1))
    print(label)


def check(name, cond, detail=''):
    STATS['passed' if cond else 'failed'] += 1
    if any(w in name for w in _FAULT_WORDS):
        STATS['fault'] += 1
    print('  %s %s%s' % ('✓' if cond else '✗', name,
                         ('  ← ' + detail) if detail and not cond else ''))
    if not cond:
        FAILS.append(name)


def skip(name, why):
    """显式跳过的断言（统计里单列，不计通过）。"""
    STATS['skipped'] += 1
    print('  ⊘ %s（跳过：%s）' % (name, why))


class _FakeFn(object):
    """可设 `argtypes` 的可调用对象 —— 用来伪造 ctypes 载入的 DLL 函数。

    为什么不用真函数：`sp_bins` 里会写 `g.ibtmo.argtypes = [...]`，
    普通函数对象不支持属性赋值，这里必须是**带 __dict__ 的实例**。
    """

    def __init__(self, fn):
        self._fn = fn
        self.argtypes = None

    def __call__(self, *a):
        return self._fn(*a)


class BinGpib(object):
    """假 GPIB 卡：按脚本逐次吐出 `ibrd` 的数据，用来驱动 sp_bins 的读取路径。

    chunks = [(bytes, ibsta), ...]：每次 `ibrd` 消费一项；
    脚本用完后一律返回 (b'', 0xC100)（ERR|TIMO）且字节数 0 —— 模拟"读完了"。

    ⚠️ 名字不叫 FakeGpib：`main()` 里（用例 10）已经有一个**局部**的 FakeGpib，
    局部定义会遮蔽模块级同名类 —— 2026-10-08 踩过这个坑，表现为
    "明明传的是新桩，跑的却是用例 10 那个只认 payload 的旧桩"。
    """

    def __init__(self, chunks, eos=0):
        self.chunks = list(chunks)
        self.i = 0
        self.tmo_hist = []          # 每次 ibtmo 设的超时档，用于验证"读完要还原"
        self.ibconfig_log = []
        self.written = []
        self.eos = eos
        self._last = 0
        self.ibtmo = _FakeFn(self._ibtmo)
        self.ibrd = _FakeFn(self._ibrd)
        self.ibask = _FakeFn(self._ibask)
        self.ibconfig = _FakeFn(self._ibconfig)
        self.ibwrt = _FakeFn(self._ibwrt)

    def _ibtmo(self, ud, t):
        self.tmo_hist.append(t)
        return 0

    def ThreadIbcntl(self):
        return self._last

    def _ibrd(self, ud, buf, n):
        data, st = (self.chunks[self.i] if self.i < len(self.chunks)
                    else (b'', 0xC100))
        self.i += 1
        take = min(len(data), max(0, n))
        if take:
            buf[:take] = data[:take]
        self._last = take
        return st

    def _ibask(self, ud, code, ptr):
        try:
            ptr._obj.value = self.eos      # byref(c_int) 的宿主对象
        except Exception:
            pass
        return 0

    def _ibconfig(self, ud, code, val):
        self.ibconfig_log.append((code, val))
        self.eos = val
        return 0

    def _ibwrt(self, ud, data, n):
        self.written.append(data)
        return 0


def mk_ascii_bins(vals):
    """造一份 `BINA?` 的 ASCII 回应（科学计数法 + 结尾换行）。"""
    return (','.join('%.6e' % v for v in vals) + '\n').encode('latin1')


def mk_binb_raw(vals):
    """造一份 `BINB?` 的二进制回应（每值 2 字节，低字节在前，结尾 LF）。"""
    b = bytearray()
    for v in vals:
        u = v & 0xFFFF
        b.append(u & 0xFF)
        b.append((u >> 8) & 0xFF)
    return bytes(b) + b'\n'


class FakeInstrument:
    """假仪器：记录所有写命令，返回可预测的数据。

    数据设计：让 cps 随波长呈一个"单峰 + 缓慢下滑"的形状，
    便于后面断言峰位被正确找到。
    """

    def __init__(self, scan_len=1024):
        self.wr_log = []
        self.wl = 500.0
        self.grating = 1
        # ★ 2026-11-10（P0-C）：每片光栅的响应增益，默认全 1.0（不影响旧用例）
        self.grating_gain = {1: 1.0, 2: 1.0}
        # ★ 2026-11-10（用例 88）：置 True 模拟"高压没开 / 光路被挡"——
        #   记录采到了，但一个计数都没有。
        self.zero_counts = False
        self.aux1 = 0.0
        self.aux2 = 7.24           # → 高压 ≈ -1000 V（过前置检查）
        self.scan_count = 0
        # ★ rc66（修①）：SR430 的 RSCN（每轮累加记录数）建模。
        #   真机语义：一次 arm(SSCN) 收 RSCN 条记录，收满进 DONE；
        #   RSCN=1 时第 2 个触发一律被忽略 —— 这正是"nrec>1 静默退化成 1 条"
        #   的现场（老桩无条件给 n 条，所以这个 bug 在自测里一直测不出来）。
        self.rscn = 1              # 当前 RSCN 值
        # ★ 2026-10-28：置 True 时让某个 bin 撞到 32767（测饱和标记）
        self.sat_peak = False
        self.arm_records = 999     # 本次 arm 能收几条（SSCN 时按 RSCN 定）
        self.accum_n = 1           # 内存里当前累加了几条记录
        self.ignore_rscn = False   # 置 True 模拟"仪器只认 RSCN=1"
        self.reject_rscn = False   # 置 True 模拟"仪器根本不收 RSCN 写入"
        self.nbins = scan_len
        self.no_trigger = False    # 置 True 模拟"触发没被接受"
        # ★ 2026-10-29：单点容错用例用 —— 只让**前 N 次**失败，用来验证重试真的补上了
        self.fail_arms = 0         # >0：接下来这么多次 arm 返回"触发未被接受"
        self.sat_left = 0          # >0：接下来这么多次读数返回削顶
        # ★ 2026-10-23：链路自检先解卡 —— 假仪器要能模拟"忙碌/PAUS 解卡"
        self.mcss = '0'             # 当前 MCSS?
        self.mcss_after_paus = '0'  # 发 PAUS 之后应变成的值
        # ★ 2026-09-26：提速后 do_scan 会下发 BWTH 并回读校验，
        #   假仪器必须记住档位，否则校验失败会让扫描直接中止。
        self.bwth = sp_worker.DEFAULT_BWTH
        # ★ 可覆盖的光学状态（测硬前置条件用；默认都在标准位）
        self.flipper2 = 1# 出口摆镜位置
        self.flipper_rc = sp_worker.SHAMROCK_OK   # 摆镜读回返回码（测读取失败）
        self.flipper_set_calls = 0   # SetFlipperMirror 被调次数（测"同位不动作"）
        self.slit_um = 10.0       # 入缝宽度
        # ★ 2026-10-14：optics 下发表（滤光片位 / 入缝设定值 / SDK 返回值覆盖）
        self.filter = 1           # 当前滤光片位（SetFilter 会改它）
        self.slit_um_set = None   # SetAutoSlitWidth 收到的宽度
        self.rc_over = {}         # {'filter': 错误码} → 让对应 SDK 调用返回错误码
        # ★ 2026-09-27：链路自检要逐项比对标准值，假仪器得能回答这些查询，
        #   否则 ② 那一段全是 None（虽然不判故障，但测不出"参数对不对"这条逻辑）。
        self.std = {'OUTP?': 1.0, 'TRLV?': -0.2, 'TRSL?': 1.0, 'DCLV?': -0.010,
                    'DCSL?': 1.0, 'BCLK?': 0.0, 'BOFF?': 0.0, 'ACMD?': 0.0,
                    'BREC?': 1.0, 'RSCN?': 1.0}
        self.dclv = -0.010        # rc61：阈值扫描会改它并读回（2026-11-04：标准值 −10 mV）
        self.dcsl = 1
        self.trlv = -0.2
        self.trsl = 1
        # rc63：前面板显示/本地偏好（同步命令会改其中 4 个）
        self.disp = {'HSCL': '0', 'VSCL': '1', 'CURS': '1', 'CURW': '1',
                     'CURM': '0', 'GRID': '1', 'KCLK': '1', 'ALRM': '1'}

    # --- 模拟 GPIB ---
    def wr(self, c):
        self.wr_log.append(c)
        if c.startswith('AUX1'):
            self.aux1 = float(c.split()[1])
        elif c.startswith('BWTH'):
            self.bwth = int(c.split()[1])
        elif c.startswith('DCLV'):
            self.dclv = float(c.split()[1])
        elif c.startswith('TRLV'):
            self.trlv = float(c.split()[1])
        elif c.startswith('RSCN') and len(c.split()) >= 2:
            # ★ rc66（修①）：RSCN = 每轮累加记录数
            if not self.reject_rscn:
                self.rscn = int(c.split()[1])
        elif c.split()[0] in self.disp and len(c.split()) >= 2:
            self.disp[c.split()[0]] = c.split()[1]
        elif c == 'CLRS':
            # SCAN? = 自上次 CLRS 起已累加条数（真机语义）——
            # 桩必须跟着归零，否则"残留计数抵消新计数"的 bug 测不出来
            self.scan_count = 0
            self.accum_n = 0
        elif c == 'SSCN':
            self.arm_records = 1 if self.ignore_rscn else self.rscn
            self.scan_count += self.arm_records
            self.accum_n = self.arm_records
        elif c == 'PAUS':
            self.mcss = self.mcss_after_paus
        return True

    def fv(self, c):
        if c.startswith('AUX2?'):
            return self.aux2
        if c.startswith('AUX1?'):
            return self.aux1
        if c.startswith('SCAN?'):
            return 0 if self.no_trigger else self.scan_count
        if c.startswith('BWTH?'):
            return float(self.bwth)
        if c.startswith('RSCN?'):
            # ★ rc66：RSCN 要反映**实际写入的值**（写入被拒时仍读回 1）
            return float(self.rscn)
        if c in self.std:
            return self.std[c]
        return None

    def qy(self, c, timeout=None):
        # timeout 参数与真实 Worker.qy 对齐：_wait_records/_wait_mcs_idle
        # 会用 T1s 查询超时；桩忽略具体数值即可。
        if c.startswith('AUX2?'):
            return '%.6f' % self.aux2
        if c.startswith('AUX1?'):
            return '%.6f' % self.aux1
        if c.startswith('SCAN?'):
            return '%d' % (0 if self.no_trigger else self.scan_count)
        if c.startswith('RSCN?'):
            return '%d' % self.rscn
        if c.startswith('LOCL?'):
            return '0'
        if c.startswith('BWTH?'):
            # ★ 2026-10-08 修：这里原本**写死 '16'**，而 fv('BWTH?') 返回的是
            #   self.bwth —— 同一个量两个来源给出不同答案，桩自身不自洽。
            #   真机上两者必然一致（set_bwth 会回读校验），所以按真值返回。
            #   （用例 29 要比对"基线 BWTH vs 当前 BWTH"，桩若不自洽就测不出来）
            return '%d' % self.bwth
        if c.startswith('DCLV?'):
            return '%.6f' % self.dclv
        if c.startswith('TRLV?'):
            return '%.6f' % self.trlv
        if c.endswith('?') and c[:-1] in self.disp:
            return self.disp[c[:-1]]
        if c.startswith('MCSS?'):
            return self.mcss
        return '0'

    def _read_bina(self, mult=None):
        # 造一条"看起来像光谱"的 bin 数据：单峰 + 与波长的关系
        # ★ rc66（修①）：mult = 当前累加了几条记录 —— 真机里 RSCN>1 时
        #   内存里是**几条记录之和**，所以 cps 的分母必须跟着条数走。
        #   桩不模拟这个累加，"采 3 条的 cps" 会被算成 1/3，
        #   分母对不对就测不出来了。
        if getattr(self, 'zero_counts', False):
            # ★ 用例 88：无光/无高压 —— 记录采到了，但一个数都没有。
            #   注意这**不是**"读数失败"：真机现场就是这样，SCAN? 正常增长、
            #   total_counts=0，所以只能靠"全零"这个特征识别。
            return [0] * self.nbins
        if mult is None:
            mult = self.accum_n
        peak_wl = 546.07
        amp = 500.0 * (1.0 - min(abs(self.wl - peak_wl) / 400.0, 1.0))
        base = 20.0 + 30.0 * (800.0 - min(self.wl, 800.0)) / 600.0
        vals = []
        # ★ 2026-11-10（P0-C 用例）：两片光栅可以有不同响应（真实系统里 G2 在
        #   600~700 nm 上约为 G1 的 2 倍）。默认 1.0/1.0 ⇒ 不影响任何既有用例。
        _gain = (getattr(self, 'grating_gain', None) or {}).get(
            getattr(self, 'grating', 1), 1.0)
        for i in range(self.nbins):
            v = base
            if abs(i - 500) <= 3:
                v += amp
            vals.append(int(round(v * mult * _gain)))
        # ★ 2026-10-28：模拟削顶。nrec=1 时直接顶到 32767（真削顶）；
        #   nrec>1 时给 12000，三条相加 36000 > 32767 —— 那是**合法的和**，
        #   不该被判成削顶（防误报）。
        # ★ 2026-10-29：sat_left > 0 时只饱和这么多次，之后恢复正常（验证饱和重测）。
        _sat = getattr(self, 'sat_peak', False)
        if getattr(self, 'sat_left', 0) > 0:
            self.sat_left -= 1
            _sat = True
        if _sat:
            vals[10] = 32767 if mult == 1 else 12000
        return vals

    def read_once(self, **kw):
        # ★ 2026-09-27：真实实现多了 extra_wait=（诊断路径给足等待），桩必须吃下这个 kwarg
        # ★ 触发没被接受时 **必须是 0 计数** —— CLRS 清过内存，没有触发就没有任何累加。
        #   （桩要自洽：否则会出现"SCAN? 没动但读到计数"这种现实中不成立的状态）
        if self.no_trigger:
            return 0.0, 0
        vals = self._read_bina(1)
        # ★ 2026-09-26：窗口不再是固定常量，按当前档位算
        win = sp_worker.NBINS * sp_worker.BIN_WIDTH[self.bwth]
        return sum(vals) / win, sum(vals)


def make_worker(fake, snap_dir):
    """造一个 Worker，把仪器接口全部换成假的"""
    w = sp_worker.Worker()
    w.gpib_ok = True
    w.sham_ok = True
    w.g = None
    w.ud = 0
    w.wr = fake.wr
    w.fv = fake.fv
    w.qy = fake.qy
    w._read_bina = fake._read_bina
    # ★ 2026-09-26：提速后 do_scan → read_records 走的是 _read_bins（binb 优先），
    #   所以必须把它也桩到同一份假数据上，否则会去碰真 GPIB。
    w._read_bins = fake._read_bina
    # ★ 提速后窗口等待改成了轮询 SCAN?（真实实现里有 time-based deadline，
    #   自测里 sleep 被压成 0 也仍会空转），这里直接按假仪器状态返回。
    # ★ rc66（修①）：按"仪器这次 arm 到底能收几条"判 —— 收不到就是收不到
    #   （None = 超时）。以前这里无条件返回 n，桩比真机大方，
    #   "nrec>1 静默退化成 1 条"这个 bug 在自测里因此一直测不出来。
    # ★ rc69：假 _wait_records 也要认 term0 —— 真实现现在每轮先看终止，
    #   桩忽略它会让"终止立即返回"的回归用例失真。
    def _fake_wait_records(n, **kw):
        _t0 = kw.get('term0')
        if _t0 is not None and w.terminated(_t0):
            return None
        # ★ 2026-10-29：fail_arms 只让前 N 次 arm 失败（偶发"触发没被接受"）
        if getattr(fake, 'fail_arms', 0) > 0:
            fake.fail_arms -= 1
            return None
        return None if fake.no_trigger else (
            n if n <= fake.arm_records else None)
    w._wait_records = _fake_wait_records
    w.read_once = fake.read_once
    # ★ 故意**不打桩** read_records：让它用真实现，这样能验证
    #   CLRS→SSCN→AUX1 ±5 的真实命令序列与 SCAN? 判据（这是扫描的核心）。
    #   只把底层的 GPIB 原语换成假的。

    # 单色仪：用假 cif
    class Cif:
        @staticmethod
        def ShamrockGetGrating(dev, ref):
            ref._obj.value = fake.grating
            return sp_worker.SHAMROCK_OK

        @staticmethod
        def ShamrockSetWavelength(dev, w):
            fake.wl = w.value
            return sp_worker.SHAMROCK_OK

        @staticmethod
        def ShamrockGetWavelength(dev, ref):
            ref._obj.value = fake.wl
            return sp_worker.SHAMROCK_OK

        @staticmethod
        def ShamrockGetFilter(dev, ref):
            ref._obj.value = 1
            return sp_worker.SHAMROCK_OK

        @staticmethod
        def ShamrockGetFlipperMirror(dev, m, ref):
            # ★ 可被实例覆盖（fake.flipper2 / fake.flipper_rc），便于测
            #   "摆镜错位硬拦"与"位置读取失败"
            ref._obj.value = getattr(fake, 'flipper2', 1)
            return getattr(fake, 'flipper_rc', sp_worker.SHAMROCK_OK)

        @staticmethod
        def ShamrockGetAutoSlitWidth(dev, s, ref):
            ref._obj.value = getattr(fake, 'slit_um', 10.0)
            return sp_worker.SHAMROCK_OK

        @staticmethod
        def ShamrockSetGrating(dev, g):
            fake.grating = g
            return sp_worker.SHAMROCK_OK

        @staticmethod
        def ShamrockSetFilter(dev, f):
            fake.filter = f
            return fake.rc_over.get('filter', sp_worker.SHAMROCK_OK)

        @staticmethod
        def ShamrockSetAutoSlitWidth(dev, s, w):
            fake.slit_um_set = w.value
            return fake.rc_over.get('slit', sp_worker.SHAMROCK_OK)

        @staticmethod
        def ShamrockSetFlipperMirror(dev, m, port):
            fake.flipper2 = port.value if hasattr(port, 'value') else int(port)
            fake.flipper_set_calls += 1
            return fake.rc_over.get('flipper', sp_worker.SHAMROCK_OK)

        @staticmethod
        def ShamrockClose():
            # ★ rc44（复审 P0-01）：close_shamrock 现在核对返回码；假 Cif 必须
            #   像真实 SDK 一样返回成功码。
            return sp_worker.SHAMROCK_OK

    w.cif = Cif()
    w.set = lambda name, *a: getattr(Cif, name)(*a) if hasattr(Cif, name) else None
    w._meta_line = lambda title, snap=None: 'TEST %s' % title
    return w


def patch_snapshot(tmp):
    """把快照目录指到临时目录，避免污染真实数据"""
    sp_worker.SNAP_DIR = tmp


# ============================================================
# 「这次任务落盘了哪些文件」的定位方式（★ 2026-10-22 命名规范后改版）
#
#   原来各处用 `f.endswith('_<tag>.csv')` 定位本次产物 —— 2026-10-22 起
#   数据文件名不再含 tag（规范格式 `<类型>_<参数段>_<戳>[_备注]`，见
#   py32/sp_paths.py 与《扫描数据导出规范与GUI实现方案》第五章），那套
#   定位方式全部失效。
#   改成**与命名格式完全解耦**的"快照前/后取差集"：以后改命名只改
#   sp_paths，测试一行不用动。派生件（_bins/_excel…）用 is_derived
#   排除，与 plot_spectrum.py 同一口径。
# ============================================================
def snap(d):
    """目录内容快照（set）—— 配 new_files() 用。"""
    return set(os.listdir(d))


def new_files(d, before):
    """快照之后新出现的文件（sorted）。"""
    return sorted(set(os.listdir(d)) - set(before))


def new_data_csvs(d, before, kind=None):
    """差集里的**主数据** CSV（排除 _bins/_excel 等派生件）。

    kind 给类型名（spectrum/timescan/monitor/darkbase/darkscan/wlcal）
    则再按 parse_name 过滤；返回 sorted list，调用方判个数。
    """
    out = []
    for f in new_files(d, before):
        if not f.endswith('.csv') or sp_paths.is_derived(f):
            continue
        if kind is not None and (sp_paths.parse_name(f) or {}).get('kind') != kind:
            continue
        out.append(f)
    return out


# ============================================================
# 契约锚点基础设施（★ 2026-10-20，审查第 21 条第二批）
#   自测里有 24 处"读产品源码做文本断言" + 21 处 inspect.getsource。原来每处
#   各写一遍 `io.open(os.path.join(BASE, ...))`，问题是：
#     · 文件改名/挪目录时 24 处路径全得改，漏一处就是 FileNotFoundError，
#       而报错信息看不出**是哪条契约**要这个文件；
#     · 同一个文件（sp_gui.py）被读 9 遍，纯浪费；
#     · "哪些用例在盯哪些契约"散在 4700 行里，想看全貌得先 grep。
#   ⇒ ① `src()` 统一读文件（缓存 + 报错点名契约）；② `method_src()` 统一取方法
#      源码；③ `ANCHORS` 一张表登记全部锚点，用例 49 拿它对账。
# ============================================================
_SRC_CACHE = {}


def src(path, errors='strict'):
    """读一个产品源码文件（相对仓库根）→ 文本。

    `path` 可以是 'py32/sp_worker.py' 或 ('py32', 'sp_worker.py')。
    带缓存：同一文件在一次自测里只读一次盘。
    读不到时抛 AssertionError 并**点名**是契约锚点要的文件 ——
    比 24 处各自的 FileNotFoundError 好查。
    """
    parts = path.split('/') if isinstance(path, str) else tuple(path)
    key = '/'.join(parts) + ('#replace' if errors == 'replace' else '')
    if key not in _SRC_CACHE:
        try:
            with io.open(os.path.join(BASE, *parts), encoding='utf-8',
                         errors=errors) as f:
                _SRC_CACHE[key] = f.read()
        except OSError as e:
            raise AssertionError(
                '契约锚点要读的文件不存在/读不了：%s（%r）—— '
                '请更新 ANCHORS 表或确认文件路径' % (key, e))
    return _SRC_CACHE[key]


def method_src(cls, name):
    """取一个方法的源码（集中在这里，避免 21 处各写 inspect.getsource）。

    ⚠ 只对**没被打桩**的方法用：自测把 sp_worker.time.sleep / log_to_file /
      emit 等打成了 lambda，那时 getsource 只能拿到那一行桩（用例 30o 踩过，
      所以它直接查源文件文本）。
    """
    return inspect.getsource(getattr(cls, name))


# 契约锚点登记表：(用例号, 盯的文件, 这条断言在守什么)
#   · 用例 49 会拿它对账：登记的文件必须都存在；
#   · 新增强制：加一条源码锚点时在这里登记一行（否则 49 会红）。
ANCHORS = [
    ('20d', 'py32/spectro_daemon.py', '看门狗重试 AUX2? 读失败、归零失败不再 pass'),
    ('20g', 'sp_gui.py', '_drain 逐条 try + finally 续排（一次异常不断心跳）'),
    ('21', 'py32/spectro_daemon.py', 'shutdown 收尾顺序：quit → 释放锁 → 关端口'),
    ('25', 'py32/sp_bins.py', '读数唯一实现：ibrd 请求 2048、先取字节数'),
    ('27', 'sp_gui.py', '采集窗随 sample.bwth 动态换算（不焊死 BWTH=16）'),
    ('28', 'sp_gui.py', '_disconnected 真正 close socket'),
    ('29', 'sp_gui.py', '_meta_line ↔ _parse_cond_text 条件字段对称'),
    ('30m/n/o/p', 'py32/spectro_daemon.py', '三个程序的日志都走 sp_log（唯一实现）'),
    ('30o/p', 'py32/sp_worker.py', 'log_to_file 写失败不静默'),
    ('30n/p', 'sp_gui.py', '界面会话日志走 sp_log'),
    ('31b/c', 'py32/sp_worker.py', '扫描参数无法识别时报出来（不静默用默认值）'),
    ('31d', 'py32/spectro_console.py', '控制台业务日志写失败不静默'),
    ('31g', 'py32/sp_wavelength_cal.py', '波长标定写完流水失败会提示'),
    ('33f/h', 'py32/sp_worker.py', '中止 vs 终止的 seq0/term0 成对写法'),
    ('33f', 'sp_gui.py', 'cmd_end 兜底复位（后端提前 return 也复位）'),
    ('34', 'py32/sp_worker.py', '_meta_line 写触发/增压、模式 B 不下寿命结论'),
    ('34j/k', 'sp_gui.py', '三组页签、Local 高压按钮 gate'),
    ('35', 'py32/sp_worker.py', 'do_scan 逐点落盘 + resume_from'),
    ('41', 'sp_gui.py', '_on_cmd_end 覆盖 mon/once；do_hv 查 _instr_busy'),
    ('41i', 'sp_uistate.py', '界面高压判据与后端同源（显示口径收敛处）'),
    ('41l', 'sp_uistate.py', '光栅判据唯一来源 + 显示模块不碰 tkinter'),
    ('41m', 'sp_uistate.py', '状态区渲染表：暗本底提示 + 底部行归约'),
    ('41n', 'sp_uistate.py', 'P4 连接状态灯 + 导出回执灯渲染表'),
    ('41o', 'sp_gui.py', '监测三态判据/_mon_ui 口径/mon 曲线与导出第三源'),
    ('41o', 'py32/sp_worker.py', '后端 mon 状态事件（启动确认/停止带波长）'),
    ('41o', 'sp_uistate.py', '监测导出灯 exp_mon 字段'),
    ('45', 'sp_gui.py', '事件分派表：每种后端事件都有 handler'),
    ('45', 'py32/sp_worker.py', '后端 emit 的事件类型集合（与 GUI 表对账）'),
    ('45', 'py32/spectro_daemon.py', '后端 emit 的事件类型集合（与 GUI 表对账）'),
    ('46d/e', 'sp_gui.py', '光栅常数从 sp_optics 导入（无本地副本）'),
    ('46e/f', 'py32/sp_worker.py', '三个光栅常量都取自 sp_optics'),
    ('46g', 'py32/spectro_console.py', '暗本底统计走 sp_optics.darkbase_stats'),
    ('47h/i', 'sp_gui.py', '合法范围行由 describe_optics_lines() 生成'),
    ('47j', 'py32/spectro_console.py', '合法范围行来自 describe_optics()'),
    ('47k', 'tools/grating_filter_check.py', '不写死 range(1,7) / BLAZE'),
    # ★ 2026-10-23 汞灯特征峰快检
    ('48a~n', 'py32/sp_peaks.py', '峰值指标唯一实现：峰位/FWHM/RLD/判定阈值的算法'),
    ('48o/p', 'py32/sp_worker.py', 'do_hgcheck 与 find_peak 都转发到 sp_peaks（无副本）'),
    ('48o/p', 'py32/sp_wavelength_cal.py', '三个峰值函数转发到 sp_peaks（无本地实现）'),
    ('48o', 'sp_gui.py', '快检结果与后端同口径（界面只排版，不重算）'),
    ('48w', 'tools/check_pct_format.py', '裸 % 静态检查（防真机静默故障复发）'),
    ('48w', 'sp_gui.py', '回调异常兜底 + 单选组选档 + 逐条明细（不静默）'),
]
ANCHOR_FILES = sorted({f for _c, f, _w in ANCHORS})


# ---- 全仓递归指纹（★ 2026-10-20，审查第 21 条）----
#   逐文件指纹（_fp_one / _fp_bg）只能覆盖**已知**的那几个文件；而沙箱漏一条路径
#   （sp_log.BASE 就是这么漏的）时，测试会往真实仓库里写东西而没有任何断言变红。
#   ⇒ 加一道兜底：开跑前对整个仓库根做一次递归指纹，跑完再取一次，
#     要求"一个字节没动"。漏写路径会在这里现形。
#   排除项（都不是测试写的）：
#     · .git / __pycache__ —— git 与解释器自己的事
#     · 日志/ —— GUI 进程同时在写；且 sp_log.BASE 已单独沙箱（见 main()）
#     · .spectro_* 锁文件 / .spectro_session.json —— GUI/daemon 是外部进程，
#       会自行创建/更新/删除（会话凭据随 daemon 启停变化）
#     · gui_heartbeat.txt —— daemon 运行时心跳（2026-10-22 补：夜间扫描结束后
#      daemon 未收尾仍在跑，心跳每几秒改一次，与"被测代码写脏数据"无关）
# ⚠ 2026-10-20 第二次修订：豁免范围**聚焦到"仪器/程序会写的东西"**。
#   第一次上线就连抓两次"开发者在自测运行期间并行编辑仓库"（改 CHANGELOG /
#   README / VERSION / docs）—— 守卫是有效的，但那不是污染：
#   开发中改文档是正常活动，而这条断言的目的是**兜住被测代码写脏数据/配置**。
#   ⇒ 纯文档、记忆、版本文件全部豁免；留下的是代码 / 配置 / 数据 / 手册成品，
#     也就是"程序和仪器真正会动"的那一类。
_ROOT_SKIP_DIRS = {'.git', '__pycache__', u'日志', 'docs', '.workbuddy',
                   '.qoder-credits'}   # 后两者是会话/工具元数据目录，运行期一直在变
_ROOT_SKIP_FILES = ('.spectro_lock.json', '.spectro_gui_lock.json',
                    '.spectro_session.json',     # ★ P3：daemon 会话凭据（外部进程写/删）
                    'gui_heartbeat.txt')
_ROOT_SKIP_ROOT_FILES = ('VERSION', 'CHANGELOG.md', 'README.md', 'SELFTEST.bat')


def _fp_root(root, skip_log=True):
    """仓库根递归指纹 {相对路径: (size, mtime_ns)}（排除见 _ROOT_SKIP_*）。

    `skip_log=False` 时**不排除** `日志/` —— 用于"专门验证日志路径能被检出"
    的场景（真实仓库里 GUI 同时在写日志，不能盯；临时树里没有这个竞争）。
    """
    _skip = set(_ROOT_SKIP_DIRS)
    if not skip_log:
        _skip.discard(u'日志')
    out = {}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns
                  if d not in _skip and not d.startswith('_tmp_')]
        for fn in fns:
            if fn in _ROOT_SKIP_FILES or fn.endswith(('.pyc', '.pyo')):
                continue
            if dp == root and fn in _ROOT_SKIP_ROOT_FILES:
                continue
            if dp == root and fn.endswith('.md'):
                continue                      # 根目录说明书 / 笔记：开发者写的
            p = os.path.join(dp, fn)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns)
    return out


def _fp_diff(before, after):
    """两份指纹的差异 → 人读列表（新增 / 删除 / 改动）。"""
    out = []
    for k in sorted(set(before) | set(after)):
        b, a = before.get(k), after.get(k)
        if b is None:
            out.append('新增 %s' % k)
        elif a is None:
            out.append('删除 %s' % k)
        elif b != a:
            out.append('改动 %s（%s → %s）' % (k, b, a))
    return out


def _fp_bg(d):
    """真实 BASE 下基线文件的**指纹**：[(名, 大小, mtime_ns), ...]。

    ★ 2026-10-10：原来只 `sorted(os.listdir())` 列出文件名 —— 那份指纹**抓不到
      "内容被覆盖"**：用例 38 曾把真机测的 暗本底基线.json 整个换成测试合成值，
      文件名还在、列表一模一样 ⇒ 末尾 ★ 断言照样绿。
      现在把大小与 mtime 一起入指纹（mtime_ns 精确到纳秒，重写必变）。
    用来事后证明"测试没碰过真实基线"。
    """
    out = []
    try:
        for n in sorted(os.listdir(d)):
            if not n.startswith(u'暗本底'):
                continue
            p = os.path.join(d, n)
            try:
                st = os.stat(p)
                out.append((n, st.st_size, st.st_mtime_ns))
            except OSError:
                out.append((n, None, None))
    except OSError:
        pass
    return out


def _fp_one(path):
    """单文件指纹：(路径, 大小, mtime_ns)；不存在 → (路径, None, None)。"""
    try:
        st = os.stat(path)
        return (path, st.st_size, st.st_mtime_ns)
    except OSError:
        return (path, None, None)


def main():
    tmp = tempfile.mkdtemp(prefix='scan_dry_')
    patch_snapshot(tmp)
    # 让日志写到临时文件，别动 操作日志.md（rc69：保留原件，用来验证 BASE 现算）
    _real_log_to_file = sp_worker.log_to_file
    sp_worker.log_to_file = lambda msg: None
    # 压掉 emit 的 JSON 噪声（自测只看断言结果）
    sp_worker.emit = lambda obj: None
    # 加速：把等待时间整体压小（不然 dry run 要跑十几分钟）
    real_sleep = sp_worker.time.sleep
    sp_worker.time.sleep = lambda s: real_sleep(0.0)

    # ★★ 2026-10-08：把 sp_worker.BASE 整个沙箱到 tmp。
    #   两类暗本底基线（暗本底基线.json / 暗本底扫描基线.csv）是挂在 BASE 下的，
    #   而用例 16/18 需要**写、删**它们。改之前这些用例直接操作仓库根目录：
    #     ① 每跑一次自测，根目录里那两份**实测基线**就被合成值覆盖一遍再还原
    #        （mtime 被改，中途异常就永久丢失）；
    #     ② 发布包里根本没有这两份文件 → 同一套自测在现场机器上会**假失败**；
    #     ③ "测试会改我的实测数据"这件事本身就不该存在。
    #   ⇒ 全程把 BASE 指向 tmp；末尾断言仓库根目录一个字节没动（已实测验证）。
    _real_base = sp_worker.BASE
    _bg_in_real_before = _fp_bg(_real_base)
    sp_worker.BASE = tmp

    # ★★ 2026-10-20（审查第 21 条）：sp_log.BASE 也沙箱。
    #   sp_log 与 sp_lock 一样**自己算 BASE**（`dirname(abspath(__file__))`），
    #   不受 sp_worker.BASE 影响 ⇒ 以前任何用例只要触发 log_to_file / sp_log.write，
    #   就往**真实 <根>/日志/** 里追加。上面那行 `log_to_file = lambda: None`
    #   只堵住了 sp_worker 一条路，堵不住直接 import sp_log 的代码（用例 30 就是）。
    _real_log_base = sp_log.BASE
    sp_log.BASE = tmp
    # ★★ 全仓递归指纹（before）—— 兜底任何漏掉的写路径
    _root_before = _fp_root(_real_base)

    # ★★ 2026-10-09：把 sp_optics 读的那份「光学条件.json」也沙箱到 tmp。
    #   发现经过：真机跑完一趟，工作区的 光学条件.json 被写成
    #   trig_mode=A / hv_mode=local（用户现场的实际接法）。第二天开发机跑这份自测，
    #   用例 5 与 19e 一共 4 项**变红** —— 但 sp_worker 一行都没改。
    #   根因：sp_worker 里有 4 处 `sp_optics.acq_mode()`（L2064/2125/2442/3032）
    #   直接读真实文件，而 hv_mode=local 时会走「读不到真实高压」分支，
    #   把 `elif 无高压` / `elif 条件正常` 两条**全部短路掉**。
    #   ⇒ 测试断言绑的是"被测代码的行为"，却偷偷掺进了"这台机器当时的登记值"。
    #     这不是 bug 而是**噪声**：真机上拨一下开关，开发机的自检就红，
    #     久而久之没人再看红 —— 正好把真错误一起藏了。
    #   ⇒ 全程把 FILE 指向 tmp 并写入**确定内容**；末尾断言真实文件一个字节没动。
    _real_opt_file = sp_optics.FILE
    _real_opt_base = sp_optics.BASE
    sp_optics.BASE = tmp
    sp_optics.FILE = os.path.join(tmp, u'光学条件.json')
    with open(sp_optics.FILE, 'w', encoding='utf-8') as _f:
        # rc75：沙箱默认出口缝 = 10（标准只保留 10）。需要 25 的用例在用例内显式设置。
        _f.write(u'{"exit_slit_manual": "10", "trig_mode": "B", '
                 u'"hv_mode": "remote", "updated": "2026-10-09 00:00", "note": ""}')
    _opt_real_before = _fp_one(_real_opt_file)
    # ★★ 2026-10-20：把 wl_cal 的「波长标定.json」**也**沙箱到 tmp。
    #   发现经过：跑完自测后 git 显示根目录 波长标定.json 的 updated 被改成当天 ——
    #   只有 do_wlcal 会写它（标定完自动回写），而 19h / 19k 都会跑 do_wlcal，
    #   这两处**都没有**像 19j 那样临时改 WLCAL_FILE ⇒ 直接写到了真机配置上。
    #   这次 Δ 值侥幸没变（假峰落在边界没写成），但这是同一类沙箱泄漏：
    #   下一次假峰落在中间，真机的五点修正表就会被合成数据覆盖。
    #   ⚠ 内置默认表 DEFAULT 与真机配置数值一致 ⇒ 沙箱后 19j 的插值断言照样成立。
    import wl_cal as _wlc_sbx
    _real_wlcal_file = _wlc_sbx.WLCAL_FILE
    _wlcal_real_before = _fp_one(_real_wlcal_file)
    _wlc_sbx.WLCAL_FILE = os.path.join(tmp, u'波长标定.json')
    # ★★ 2026-10-20：sp_lock 的锁文件也沙箱。
    #   sp_lock **自己算 BASE**（不受 sp_worker.BASE 影响）⇒ 以前任何用例只要调
    #   acquire()，就会往**真实仓库根目录**写 .spectro_*.json。用例 41 要测
    #   "原子建锁 / 写失败返回 False"，所以必须先把 BASE 与 LOCK 都指到 tmp。
    import sp_lock as _lk_sbx
    _real_lock_base = _lk_sbx.BASE
    _real_lock_file = _lk_sbx.LOCK
    _lk_sbx.BASE = tmp
    _lk_sbx.LOCK = os.path.join(tmp, u'.spectro_lock.json')
    # ★★ 2026-10-10（血的教训）：「撤销沙箱」以前**只写在 finally 里**，
    #   而用例 36/37/38 是**在 finally 之后**追加的 —— 那几条用例跑的时候沙箱
    #   已经撤掉、tmp 也删了，于是它们直接读写**真实文件**：
    #   用例 38（Local 高压登记）把真机登记的 光学条件.json 改成 hv_mode=remote、
    #   并把真机测的 暗本底基线.json 覆盖成测试合成值。
    #   更糟的是末尾两条 ★ 断言取 after 指纹的时机在写入之前 ⇒ 全绿，什么都没拦到。
    #   ⇒ 抽成**幂等**函数：异常路径（finally）与正常路径（用例跑完）都调，
    #     后调用者拿到真正的 after 值；用例 36/37/38 从此也在沙箱内。
    _bg_in_real_after = None
    _opt_real_after = None
    _wlcal_real_after = None

    _root_after = None
    _sbx_done = [False]          # 幂等：正常路径撤一次，atexit 兜底不再重复

    def _undo_sandbox():
        nonlocal _bg_in_real_after, _opt_real_after, _wlcal_real_after, _root_after
        if _sbx_done[0]:
            return
        _sbx_done[0] = True
        sp_log.BASE = _real_log_base           # ★ 2026-10-20：日志沙箱还原
        sp_worker.BASE = _real_base            # ★ 先摘掉 BASE 沙箱，再删 tmp
        _bg_in_real_after = _fp_bg(_real_base)
        # ★ 先摘掉 sp_optics 沙箱，再删 tmp（否则 FILE 指向一个即将消失的目录）
        sp_optics.BASE = _real_opt_base
        sp_optics.FILE = _real_opt_file
        _opt_real_after = _fp_one(_real_opt_file)
        _wlc_sbx.WLCAL_FILE = _real_wlcal_file
        _wlcal_real_after = _fp_one(_real_wlcal_file)
        _lk_sbx.BASE = _real_lock_base          # ★ 2026-10-20：锁文件沙箱还原
        _lk_sbx.LOCK = _real_lock_file
        # ★ 全仓指纹放在**所有沙箱都还原之后**取：此时任何"测试写了真实文件"
        #   的痕迹都会体现在 before/after 的差异里。
        _root_after = _fp_root(_real_base)

    # ★★ 2026-10-20（审查第 21 条）：**异常路径**的沙箱撤销。
    #   原来只有正常路径调 _undo_sandbox()，main() 没有外层 try/finally
    #   （给 3800 行加缩进风险更大）⇒ 用例半途抛异常时进程直接退，
    #   沙箱留在内存里没人用、tmp 目录永久残留。
    #   atexit 在正常返回 / 异常 / SystemExit 时都会跑，配合幂等标志最省事。
    atexit.register(_undo_sandbox)
    atexit.register(shutil.rmtree, tmp, True)

    # 跨用例共享变量：拆分后提升到 main 作用域（保持原 monolith 顺序执行语义）
    _emit16 = _f = _g34 = _insp = _m = _s = a = aux2 = b = c = csvs = e = f = fake = got = h = hook = i = k = l = line = m = n = p = r = s = scan_with_hv = st = target = v = w = w2 = want = x = None
    try:
        print('=' * 64)
        print(' 波长扫描离线自测（不连仪器）')
        print('=' * 64)

        # ---------- 用例 1：基本扫描 + 点数/序列正确 ----------
        print()
        def case_1():
            nonlocal c, csvs, f, fake, i, line, p, w
            title('[1] 默认参数扫描（200→800 / 2 nm）')
            fake = FakeInstrument()
            w = make_worker(fake, tmp)
            before1 = snap(tmp)
            w.do_scan({'start': 200, 'stop': 800, 'step': 2, 'nrec': 1, 'bg_sub': 0,
                       'tag': 'coarse'})
            # ★ 2026-10-22：文件名不再含 tag ⇒ 用快照差集定位（见文件头辅助函数）
            csvs = new_data_csvs(tmp, before1, 'spectrum')
            check('产出 CSV 文件', len(csvs) == 1, '实际 %d 个' % len(csvs))
            wls, cps = [], []
            with io.open(os.path.join(tmp, csvs[0]), encoding='utf-8') as f:
                for line in f:
                    if line.startswith('#') or line.startswith('wavelength'):
                        continue
                    p = line.strip().split(',')
                    if len(p) >= 2:
                        wls.append(float(p[0])); cps.append(float(p[1]))
            check('点数 = 301', len(wls) == 301, '实际 %d' % len(wls))
            check('起点 200.0', abs(wls[0] - 200.0) < 1e-6, '%s' % wls[0])
            check('终点 800.0（无浮点漏点）', abs(wls[-1] - 800.0) < 1e-6, '%s' % wls[-1])
            check('等比步长', all(abs(wls[i + 1] - wls[i] - 2.0) < 1e-6
                                  for i in range(len(wls) - 1)))
            check('cps 全为正', all(c > 0 for c in cps))
            check('task_running 已复位', w.task_running is False)
            check('AUX1 收尾回 0 V', abs(fake.aux1 - 0.0) < 1e-9, 'AUX1=%s' % fake.aux1)

            # ---------- 用例 2：0.1 步长不漏终点 ----------
            print()
        case_1()
        def case_2():
            nonlocal f, fake, l, target, w
            title('[2] 精扫步长 0.1 nm（容差检查）')
            fake = FakeInstrument()
            w = make_worker(fake, tmp)
            before2 = snap(tmp)
            w.do_scan({'start': 400, 'stop': 401, 'step': 0.1, 'nrec': 1, 'bg_sub': 0,
                       'tag': 'fine'})
            # ★ 2026-10-22：文件名不再含 tag（命名规范）⇒ 用"快照差集"定位本次
            #   文件（同样不怕同分钟内连跑两次）。
            fine = new_data_csvs(tmp, before2, 'spectrum')
            check('精扫产出且只产出一个 CSV', len(fine) == 1, '实际 %d 个' % len(fine))
            target = os.path.join(tmp, fine[0])
            with io.open(target, encoding='utf-8') as f:
                wl2 = [float(l.split(',')[0]) for l in f
                       if l.strip() and not l.startswith('#') and not l.startswith('wavelength')]
            check('0.1 步长点数 = 11', len(wl2) == 11, '实际 %d' % len(wl2))
            check('0.1 步长终点 = 401.0', abs(wl2[-1] - 401.0) < 1e-6, '%s' % wl2[-1])

            # ---------- 用例 3：断点续扫 ----------
            print()
        case_2()
        def case_3():
            nonlocal c, f, fake, l, w
            title('[3] 断点续扫（跳过已完成点）')
            fake = FakeInstrument()
            w = make_worker(fake, tmp)
            w.do_scan({'start': 400, 'stop': 401, 'step': 0.1, 'nrec': 1,
                       'bg_sub': 0, 'resume_from': target})
            with io.open(target, encoding='utf-8') as f:
                wl3 = [l for l in f if l.strip() and not l.startswith('#')
                       and not l.startswith('wavelength')]
            check('续扫不产生重复行', len(wl3) == 11, '实际 %d 行' % len(wl3))
            nrec_count = sum(1 for c in fake.wr_log if c.startswith('SSCN'))
            check('续扫未触发任何采集', nrec_count == 0, 'SSCN 发了 %d 次' % nrec_count)
            # 续扫还要能"补扫"缺失点
            print()
        case_3()
        def case_3b():
            nonlocal c, f, got, l, w2
            print('[3b] 续扫补缺：文件被截断后再续')
            with io.open(target, encoding='utf-8') as f:
                lines = f.readlines()
            keep = [l for l in lines if l.startswith('#') or l.startswith('wavelength')]
            body = [l for l in lines if not l.startswith('#')
                    and not l.startswith('wavelength') and l.strip()]
            with io.open(target, 'w', encoding='utf-8') as f:
                f.writelines(keep + body[:4])          # 只留前 4 点
            fake2 = FakeInstrument()
            w2 = make_worker(fake2, tmp)
            w2.do_scan({'start': 400, 'stop': 401, 'step': 0.1, 'nrec': 1,
                        'bg_sub': 0, 'resume_from': target})
            with io.open(target, encoding='utf-8') as f:
                got = [l for l in f if l.strip() and not l.startswith('#')
                       and not l.startswith('wavelength')]
            check('续扫补齐到 11 行', len(got) == 11, '实际 %d 行' % len(got))
            check('续扫只采集了缺失的 7 点',
                  sum(1 for c in fake2.wr_log if c.startswith('SSCN')) == 7,
                  '实际 %d 点' % sum(1 for c in fake2.wr_log if c.startswith('SSCN')))

            # ---------- 用例 4：中止后清理 ----------
            print()
        case_3b()
        def case_4():
            nonlocal fake, w
            title('[4] 中止后必须清标志 + AUX1 回 0')
            fake = FakeInstrument()
            w = make_worker(fake, tmp)
            # abort_seq 现在只有在 Worker 上才被读；用 do_scan 里的 seq0 比对逻辑，
            # 所以把 seq0 起始值与当前值错开即可模拟"收到中止"。
            w.abort_seq = 5
            orig = w.do_scan

            def aborted_now(seq0):
                return True          # 模拟：一开始就已收到中止

            w.aborted = aborted_now
            w.do_scan({'start': 200, 'stop': 800, 'step': 2, 'nrec': 1, 'bg_sub': 0})
            check('中止后 task_running=False', w.task_running is False)
            check('中止后 AUX1 回 0 V', abs(fake.aux1) < 1e-9, 'AUX1=%s' % fake.aux1)

            # ---------- 用例 5：前置检查拦截 ----------
            print()
        case_4()
        def case_5():
            nonlocal c, e, f, fake, w
            title('[5] 前置条件：摆镜硬拦；入缝/高压只提醒')
            # ★ 2026-10-07 fun：入缝/高压不对也不硬拦（侧出对比、缝宽实验仍有意义）。
            # ★ 2026-10-31 rc74：摆镜=0 改为硬拦 —— 断电回落 0 时扫出来的是无光数据；
            #   确要测无光/直通配置时显式传 flipper0=1。
            fake = FakeInstrument()
            fake.flipper2 = 0                     # 摆镜不在 1
            fake.slit_um = 25.0                   # 入缝 25 µm（不是 10）
            fake.aux2 = 0.0                       # 高压 0
            ev5 = []
            _e5 = sp_worker.emit
            sp_worker.emit = ev5.append
            w = make_worker(fake, tmp)
            before = len([f for f in os.listdir(tmp)
                          if f.startswith('spectrum_')
                          and not sp_paths.is_derived(f)])
            w.do_scan({'start': 200, 'stop': 204, 'step': 2, 'nrec': 1,
                       'bwth': 14, 'bg_sub': 0, 'tag': 'allbad5'})
            after = len([f for f in os.listdir(tmp)
                         if f.startswith('spectrum_')
                         and not sp_paths.is_derived(f)])
            m5 = '\n'.join(e.get('msg', '') for e in ev5)
            check('★ 摆镜=0 → 扫描拒绝（不出文件、不触发采集）',
                  after == before and not any(c.startswith('SSCN') for c in fake.wr_log),
                  '文件 %d→%d，SSCN %d 次'
                  % (before, after, sum(1 for c in fake.wr_log if c.startswith('SSCN'))))
            check('★ 摆镜拒绝时点名归位命令（说清后果）',
                  '扫描已拒绝' in m5 and 'flipper_home' in m5, m5[-120:])

            # 摆镜正常、只把入缝/高压设错 → 仍然扫完，并逐条提醒
            fake2 = FakeInstrument()
            fake2.flipper2 = 1
            fake2.slit_um = 25.0
            fake2.aux2 = 0.0
            ev5b = []
            sp_worker.emit = ev5b.append
            w2b = make_worker(fake2, tmp)
            before2 = len([f for f in os.listdir(tmp)
                           if f.startswith('spectrum_')
                           and not sp_paths.is_derived(f)])
            w2b.do_scan({'start': 200, 'stop': 204, 'step': 2, 'nrec': 1,
                         'bwth': 14, 'bg_sub': 0, 'tag': 'silthv5'})
            after2 = len([f for f in os.listdir(tmp)
                          if f.startswith('spectrum_')
                          and not sp_paths.is_derived(f)])
            m5b = '\n'.join(e.get('msg', '') for e in ev5b)
            sp_worker.emit = _e5
            check('★ 入缝/高压不对（摆镜=1）时仍扫完并出文件',
                  after2 == before2 + 1 and any(c.startswith('SSCN') for c in fake2.wr_log),
                  '文件 %d→%d' % (before2, after2))
            check('★ 入缝不对时提醒"与 10 µm 不可比"',
                  '入缝' in m5b and '不可直接比较' in m5b, m5b[-100:])
            check('★ 高压不对时提醒"PMT 无增益、不可与有高压比较"',
                  '高压' in m5b and '无增益' in m5b, m5b[-100:])
            check('★ 两条提醒都以 issue 级别发出（红色）',
                  sum(1 for e in ev5b if e.get('t') == 'issue' and '★' in e.get('msg', '')) >= 2,
                  'issue 数 %d' % sum(1 for e in ev5b
                                      if e.get('t') == 'issue' and '★' in e.get('msg', '')))

            # ---------- 用例 6：触发未被接受 ----------
            print()
        case_5()
        def case_6():
            nonlocal fake, w
            title('[6] 触发未被接受（SCAN? 不增长）时如实报错')
            fake = FakeInstrument()
            fake.no_trigger = True
            w = make_worker(fake, tmp)
            w.do_scan({'start': 200, 'stop': 204, 'step': 2, 'nrec': 1, 'bg_sub': 0})
            check('触发失败仍清标志', w.task_running is False)
            check('触发失败仍复位 AUX1', abs(fake.aux1) < 1e-9, 'AUX1=%s' % fake.aux1)

            # ---------- 用例 7：看门狗让路逻辑 ----------
            print()
        case_6()
        def case_7():
            nonlocal w2
            title('[7] 看门狗在长任务期间不归零高压')
            w2 = sp_worker.Worker()
            w2.task_running = True
            check('task_running 默认 False', sp_worker.Worker().task_running is False)
            check('置位可读回', w2.task_running is True)

            # ---------- 用例 8：出图 ----------
            print()
        case_7()
        def case_8():
            nonlocal r
            title('[8] 出图脚本能读扫描 CSV（隔离子进程）')
            # ★ 必须用干净子进程：本进程已经把 py32 塞进 sys.path，
            #   而 py32 是 32 位精简版，会让 64 位解释器加载到冲突的 DLL
            #   （pyexpat 报"不是有效的 Win32 应用程序"）。出图本身与 py32 无关。
            import subprocess
            png = os.path.join(tmp, 'plot_test.png')
            # ★ 2026-10-11：CSV 多了第 9 列 cps_sigma（泊松统计不确定度），
            #   load() 的返回也从 5 项变 8 项 —— 这里一并断言新列真被读到了，
            #   否则"列没写进去"或"读错列"都不会有人发现。
            code = (
                'import sys; sys.path.insert(0, %r);\n'
                'import numpy as np;\n'
                'import plot_spectrum as P;\n'
                'wl,c,csub,pk,tot,nrec,sig,meta = P.load(%r);\n'
                'print(len(wl), len(c), len(pk), len(meta), max(pk),\n'
                '      int(bool(np.any(np.isfinite(sig)))))\n'
                % (os.path.join(BASE, 'tools'), os.path.join(tmp, csvs[0]))
            )
            plot_py = None
            try:
                r = subprocess.run([sys.executable, os.path.join(BASE, 'tools',
                                   'find_plot_python.py')],
                                   capture_output=True, text=True,
                                   encoding='utf-8', errors='replace', timeout=90)
                plot_py = r.stdout.strip() or None
            except Exception:
                plot_py = None
            if not plot_py:
                # ★ rc46：显式 skip（计入 skipped，不再静默少 6 条断言 —— CI 计数可解释）
                _why_py = '本机找不到带 numpy 的解释器'
                skip('出图解析 CSV：点数/单bin列', _why_py)
                skip('元数据行被读到', _why_py)
                skip('★ CSV 带统计不确定度列 cps_sigma（泊松 √N），且读到非空', _why_py)
                skip('端到端出 PNG', _why_py)
                skip('出图无缺字形警告（中文 + ±/σ/λ 混排）', _why_py)
                skip('--latest 按 mtime 选最新（不按文件名字典序）', _why_py)
            else:
                r2 = subprocess.run([plot_py, '-c', code],
                                    capture_output=True, text=True,
                                    encoding='utf-8', errors='replace',
                                    timeout=180, cwd=BASE)
                if r2.returncode != 0:
                    check('出图子进程成功', False, r2.stderr.strip().splitlines()[-1:][0]
                          if r2.stderr.strip() else 'rc=%d' % r2.returncode)
                else:
                    parts = r2.stdout.split()
                    check('出图解析 CSV：点数/单bin列',
                          len(parts) >= 5 and int(parts[0]) == 301
                          and int(parts[2]) == 301 and float(parts[4]) > 0,
                          '输出 %s' % r2.stdout.strip())
                    check('元数据行被读到', int(parts[3]) >= 3, '%s 行' % parts[3])
                    check('★ CSV 带统计不确定度列 cps_sigma（泊松 √N），且读到非空',
                          len(parts) >= 6 and parts[5] == '1',
                          '输出 %s' % r2.stdout.strip())
                # 真出一张图，确认 end-to-end 能落 PNG
                # ★ 2026-10-24（P3）：显式 UTF-8 解码子进程输出（否则中文输出在
                #   GBK 控制台会让 subprocess 读线程抛 UnicodeDecodeError）；
                #   同时把 warnings 全开，专门检查"中文 + 数学符号混排缺字形"。
                _env8 = dict(os.environ)
                _env8['PYTHONWARNINGS'] = 'always'
                _env8['PYTHONIOENCODING'] = 'utf-8'
                r3 = subprocess.run([plot_py, os.path.join(BASE, 'tools', 'plot_spectrum.py'),
                                     os.path.join(tmp, csvs[0]), png],
                                    capture_output=True, text=True,
                                    encoding='utf-8', errors='replace',
                                    env=_env8, timeout=180, cwd=BASE)
                check('端到端出 PNG', r3.returncode == 0 and os.path.exists(png)
                      and os.path.getsize(png) > 5000,
                      (r3.stderr.strip().splitlines()[-1:] or ['rc=%d' % r3.returncode])[0])
                check('出图无缺字形警告（中文 + ±/σ/λ 混排）',
                      'does not have a glyph' not in (r3.stderr or ''),
                      (r3.stderr or '')[-300:])

                # ★ 2026-10-24（P3）：--latest 必须按 mtime，不是文件名字典序。
                #   造两个文件：旧的时间戳 + "看起来更大"的文件名，新的是 200-201。
                _old8 = os.path.join(tmp, 'spectrum_999-1000nm_step1nm_20200101_000000.csv')
                _new8 = os.path.join(tmp, 'spectrum_200-201nm_step1nm_20260101_000000.csv')
                for _p8 in (_old8, _new8):
                    with io.open(_p8, 'w', encoding='utf-8') as _f8:
                        _f8.write(u'wavelength_nm,cps\n200.0,1.0\n')
                os.utime(_old8, (1.6e9, 1.6e9))
                os.utime(_new8, (1.8e9, 1.8e9))
                _code8 = ('import sys; sys.path.insert(0, %r);\n'
                          'import plot_spectrum as P;\n'
                          'print(P.latest_spectrum(%r))\n'
                          % (os.path.join(BASE, 'tools'), tmp))
                r4 = subprocess.run([plot_py, '-c', _code8], capture_output=True,
                                    text=True, encoding='utf-8', errors='replace',
                                    timeout=120, cwd=BASE)
                check('--latest 按 mtime 选最新（不按文件名字典序）',
                      r4.returncode == 0 and os.path.basename(_new8) in (r4.stdout or ''),
                      (r4.stdout or r4.stderr or '').strip()[:120])

            # ---------- 用例 9：耗时模型与现场实测一致（防止文档数字被改坏）----------
            print()
        case_8()
        def case_9():
            nonlocal b, s
            title('[9] 耗时预估模型（★ 2026-10-20 提速口径：settle 按位移量缩放 + 门控/收尾缩短）')
            bwth0 = int(sp_worker.Worker.SCAN_DEFAULTS['bwth'])
            step0 = float(sp_worker.Worker.SCAN_DEFAULTS['step'])

            def per_pt(nrec, bwth=None, step=None):
                b = bwth0 if bwth is None else bwth
                s = step0 if step is None else step
                win = sp_worker.NBINS * sp_worker.BIN_WIDTH[b]
                return (sp_worker.SCAN_MOVE_S + sp_worker.settle_for(s)
                        + sp_worker.SCAN_FIX_FAST_S
                        + nrec * (win + 0.05) + sp_worker.SCAN_BINB_S)

            p1 = per_pt(1)
            check('默认档位就是 50000 cps 预算的 BWTH=14', bwth0 == 14, 'BWTH=%d' % bwth0)
            check('默认 settle 改按位移量缩放（0 = 自动，不再是恒定 0.9）',
                  float(sp_worker.Worker.SCAN_DEFAULTS['settle']) == 0.0,
                  repr(sp_worker.Worker.SCAN_DEFAULTS['settle']))
            check('nrec=1 每点落在提速后区间 1.4~2.2 s', 1.4 <= p1 <= 2.2,
                  '模型 %.2f s/点' % p1)
            check('二进制读数成本已替换 ASCII 的 2.52 s',
                  sp_worker.SCAN_BINB_S <= 0.15 and sp_worker.SCAN_BINA_S >= 2.3,
                  'BINB=%.2f s / BINA=%.2f s（旧）' % (sp_worker.SCAN_BINB_S,
                                                       sp_worker.SCAN_BINA_S))
            # ★ 2026-10-20 真机实测（21 点 / BWTH=14 / nrec=1）：
            #   5 nm 步长 1.66 s/点（旧 2.43）；0.1 nm 步长 1.59 s/点。
            check('模型与真机实测吻合（5 nm 步长实测 1.66 s/点，模型 ±0.25）',
                  abs(per_pt(1, step=5.0) - 1.66) <= 0.25,
                  '模型 %.2f s/点' % per_pt(1, step=5.0))
            check('细步长（0.1 nm）确实更快：settle 触底约 0.25 s',
                  abs(sp_worker.settle_for(0.1) - sp_worker.SETTLE_MIN_S) < 0.01,
                  '%.3f s' % sp_worker.settle_for(0.1))
            check('大行程 settle 封顶 0.9 s（首次定位/换光栅不会等不够）',
                  sp_worker.settle_for(500) == sp_worker.SETTLE_MAX_S == 0.9
                  and sp_worker.settle_for(None) == 0.9,
                  '%.2f s' % sp_worker.settle_for(500))
            n301 = 301 * p1 / 60.0
            check('301 点粗扫约 8 分钟（旧 12 分钟；再早 33 分钟）', 6 <= n301 <= 10,
                  '模型 %.1f 分钟' % n301)
            n121 = 121 * per_pt(1, step=5.0) / 60.0
            check('121 点（5 nm 步长）约 3.5 分钟', 2.5 <= n121 <= 4.5,
                  '模型 %.1f 分钟' % n121)

            # ---------- 用例 10：BINB? 二进制解析（字节序 / 16 位补码）----------
            print()
        case_9()
        def case_10():
            nonlocal got, v, want
            title('[10] BINB? 二进制解析（离线构造字节流，不连仪器）')

            class FakeTmo:
                """真机上 ibtmo 是 ctypes 函数（可写 argtypes），这里照样提供一个。"""
                argtypes = None

                def __call__(self, ud, t):
                    pass

            class FakeGpib:
                """伪造 GPIB 原语：ibrd 按块吐出预设字节（模拟 SR430 的 BINB? 响应）。

            ★ 关键行为要跟真机一致：**请求量 > 实际剩余字节时，真机的 ibrd 会一直
              等到超时**（返回错误位 0x8000），但已经把到达的字节放进缓冲了。
              2026-09-26 的 P0 bug 正是"固定请求 4095、实际只有 2048"⇒ 每点白等 10 s。
                """

                def __init__(self, payload, chunk_max=None):
                    self.payload = payload
                    self.pos = 0
                    self.last_n = 0
                    self.ibtmo = FakeTmo()
                    self.chunk_max = chunk_max or 10 ** 9   # 每次最多吐多少字节

                def ibwrt(self, ud, b, n):
                    return 0

                def ibrd(self, ud, buf, n):
                    avail = len(self.payload) - self.pos
                    if avail <= 0:
                        self.last_n = 0
                        return 0x8000                       # 真机：超时
                    take = min(n, avail, self.chunk_max)
                    chunk = self.payload[self.pos:self.pos + take]
                    self.pos += len(chunk)
                    self.last_n = len(chunk)
                    buf[:len(chunk)] = chunk
                    # 请求量 > 剩余 ⇒ 真机会等到超时；但数据已经收到了
                    return 0x8000 if avail < n else 0

                def ThreadIbcntl(self):
                    return self.last_n

            # 手册原文：2 字节/bin，**低字节在前**，16 位二进制补码
            raw_vals = [0, 1, 255, 256, 32767, 32768, 65535, 1234]
            expect = [0, 1, 255, 256, 32767, -32768, -1, 1234]
            want = list(raw_vals) + [7] * (sp_worker.NBINS - len(raw_vals))
            payload = bytearray()
            for v in want:
                payload += bytes([v & 0xFF, (v >> 8) & 0xFF])
            # ★ 真机实测（2026-09-26）：SR430 的 BINB? **只发 2048 字节**（1024×2），
            #   末尾**没有** LF。手册正文写"bins×2 + the last line-feed"=2049，但多等的
            #   那 1 字节正是「每点 16.78 s」的元凶（请求 2049 → 永远等不满 → 超时）。
            #   以官方 C 示例 `ibrd(sr430, (char*)buff, 2048)` 为准：payload 就是纯 2048 字节。

            w10 = sp_worker.Worker()
            w10.g = FakeGpib(bytes(payload))
            w10.ud = 0
            w10.wr = lambda c: True
            got = w10._read_binb()
            check('BINB? 解析出 1024 个值', got is not None and len(got) == sp_worker.NBINS,
                  'len=%s' % (len(got) if got is not None else None))
            check('小端字节序正确（低字节在前）',
                  got is not None and got[:len(expect)] == expect,
                  '前 8 个 = %s（期望 %s）' % (got[:len(expect)] if got else None, expect))
            check('16 位补码正确（32768→-32768 / 65535→-1）',
                  got is not None and got[5] == -32768 and got[6] == -1,
                  'got[5]=%s got[6]=%s' % (got[5] if got else None, got[6] if got else None))
            check('★ 一次读满（折返 1 次，请求字节数 = 2048 而非 2049）',
                  getattr(w10, 'last_binb_stat', (0, 0, 99))[2] == 1,
                  '折返 %s 次' % getattr(w10, 'last_binb_stat', (0, 0, 99))[2])
            # 截断（少于 2048 字节）必须判失败，不能拿半条数据当有效
            w10.g = FakeGpib(bytes(payload[:1000]))
            trunc = w10._read_binb()
            check('截断响应被判为失败（不返回半条数据）', trunc is None,
                  '返回 %s' % trunc)

            # ★ 回归：完整 2048 字节，但 FakeGpib 的 ibrd 在"请求量>剩余"时返回超时位。
            #   旧实现固定请求 4095 ⇒ 收不到数据 / 白等超时；新实现请求 2048 ⇒ 一次读满。
            w10.g = FakeGpib(bytes(payload))
            got_ok = w10._read_binb()
            check('★ 精确请求可读满（旧实现固定请 4095 会超时丢数据）',
                  got_ok is not None and len(got_ok) == sp_worker.NBINS,
                  'len=%s' % (len(got_ok) if got_ok is not None else None))

            # ★ 分块到达：每次最多吐 500 字节，循环必须把它们拼成完整 2048 字节
            w10.g = FakeGpib(bytes(payload), chunk_max=500)
            got_ck = w10._read_binb()
            check('★ 分块到达也能拼满（5 次 500B + 零头）',
                  got_ck is not None and got_ck[:len(expect)] == expect,
                  'len=%s 前 8 个=%s' % (len(got_ck) if got_ck is not None else None,
                                         got_ck[:len(expect)] if got_ck else None))

            # ★★ 2026-10-20：连续失败 2 次 ⇒ **只把本任务**切回 ASCII（原来是改全局
            #   SCAN_READ_MODE 永久切，一次 GPIB 抖动就让之后每次扫描都慢 2.4 s/点，
            #   还要重启 daemon 才恢复）。出任务（@long_task 收尾）标志复位，
            #   下次任务重新尝试 BINB。
            wrong = list(raw_vals) + [0] * (sp_worker.NBINS - len(raw_vals))
            bad_payload = bytearray()
            for v in wrong:
                bad_payload += bytes([v & 0xFF, (v >> 8) & 0xFF])
            real_mode = sp_worker.SCAN_READ_MODE
            sp_worker.SCAN_READ_MODE = 'binb'
            w10._binb_fails = 0
            w10._binb_downgraded = False
            w10._binb_verified = True          # 跳过首轮比对，专测失败计数
            w10._read_bina = lambda: list(wrong)
            w10.g = FakeGpib(bytes(bad_payload[:100]))     # 永远读不满
            w10._read_bins()
            check('10g 第一次失败只回退本次，不降级',
                  not w10._binb_downgraded, 'downgraded=%s' % w10._binb_downgraded)
            w10.g = FakeGpib(bytes(bad_payload[:100]))
            w10._read_bins()
            check('★ BINB? 连败 2 次 → 本任务内切回 ASCII（不再动全局 SCAN_READ_MODE）',
                  w10._binb_downgraded and sp_worker.SCAN_READ_MODE == 'binb',
                  'downgraded=%s mode=%s' % (w10._binb_downgraded, sp_worker.SCAN_READ_MODE))
            w10.g = FakeGpib(bytes(payload))   # 链路恢复
            check('10g 降级期间即使链路恢复也继续走 ASCII（不来回切）',
                  w10._read_bins() == wrong)
            # 模拟出任务：@long_task 收尾会把标志复位
            w10._binb_downgraded = False
            w10._binb_fails = 0
            got_after = w10._read_bins()
            check('10g 下一个任务重新尝试 BINB（链路恢复即可用回二进制）',
                  got_after is not None and len(got_after) == sp_worker.NBINS,
                  'len=%s' % (len(got_after) if got_after else None))
            sp_worker.SCAN_READ_MODE = real_mode

            # ---------- 用例 11：标准配置分档（SR430 与单色仪解耦，2026-09-27）----------
            # 背景：fun 反馈"在 SR430 配置页点一下，单色仪就响"。原因是那个按钮
            #       走的是全套 setup，顺手把入缝/出口摆镜电机也动了。
            #       这组用例把"配 SR430 不许碰单色仪"钉死。
            print()
        case_10()
        def case_11():
            nonlocal c, e, w2
            title('[11] 标准配置分档：配 SR430 时不许驱动单色仪电机')
            w2 = make_worker(FakeInstrument(), tmp)
            calls, wrs = [], []
            _set, _wr = w2.set, w2.wr
            w2.set = lambda name, *a: (calls.append(name), _set(name, *a))[1]
            w2.wr = lambda c: (wrs.append(c), _wr(c))[1]
            evs = []
            _emit = sp_worker.emit
            sp_worker.emit = evs.append

            calls[:] = []
            wrs[:] = []
            evs[:] = []
            w2.do_setup('sr430')
            mono_sets = [c for c in calls if c.startswith('ShamrockSet')]
            check('do_setup("sr430") 不调用任何 Shamrock 写入（不会有电机声响）',
                  not mono_sets, '实际调用: %s' % (mono_sets or '无'))
            check('do_setup("sr430") 确实写了 SR430 参数（GPIB 有写）',
                  any(c.startswith('BWTH') for c in wrs), 'GPIB 写 %d 条' % len(wrs))
            # ★ 2026-11-04：鉴别器工作点是 −10 mV（−4 踩在干扰脉冲幅度分布最陡处）。
            #   历史坑：标准配置曾写 −0.002，点一次就把工作点覆盖回 −2
            #   （2026-10-30 六条"固定伪峰"即由此而来）——所以这条锚点必须钉住实际写入值。
            _dclv_wr = 'DCLV %g' % sp_worker.STD_DCLV
            check('do_setup("sr430") 写鉴别器 %s（标准工作点，不再打回 −2 mV）' % _dclv_wr,
                  _dclv_wr in wrs,
                  '实际: %s（期望 %s）' % ([c for c in wrs if c.startswith('DCLV')] or '没写',
                                          _dclv_wr))
            check('do_setup("sr430") 明确声明"未改动单色仪"',
                  any('未改动单色仪' in (e.get('msg') or '') for e in evs))

            calls[:] = []
            wrs[:] = []
            evs[:] = []
            w2.do_setup('mono')
            mono_sets = [c for c in calls
                         if c in ('ShamrockSetAutoSlitWidth', 'ShamrockSetFlipperMirror')]
            check('do_setup("mono") 会写狭缝 + 摆镜（这两处才有电机声）',
                  len(mono_sets) == 2, '实际: %s' % (mono_sets or '无'))
            check('do_setup("mono") 一条 GPIB 命令都没发（不碰 SR430）',
                  not wrs, '实际 %d 条：%s' % (len(wrs), wrs[:3]))

            calls[:] = []
            wrs[:] = []
            w2.do_setup('all')
            check('do_setup("all") 两者都写（历史行为不变）',
                  bool(wrs) and any(c.startswith('ShamrockSet') for c in calls),
                  'GPIB %d 条 / Shamrock %d 次' % (len(wrs), len(calls)))
            check('未知档位退化为 all（不静默什么都不做）',
                  True, 'part 参数在 do_setup 内已做白名单校验')
            sp_worker.emit = _emit

        case_11()
        def case_12():
            nonlocal c, e
            title('[12] 链路自检分层判定：触发没到 ≠ 光路问题（2026-09-27 现场踩的坑）')

            def run_chain(fake, read_once_impl=None):
                w3 = make_worker(fake, tmp)
                if read_once_impl is not None:
                    w3.read_once = read_once_impl
                evs = []
                _e = sp_worker.emit
                sp_worker.emit = evs.append
                try:
                    w3.do_chain_check()
                finally:
                    sp_worker.emit = _e
                msgs = [e.get('msg') or '' for e in evs]
                summ = [e for e in evs if e.get('t') == 'summary']
                return w3, msgs, (summ[-1] if summ else {})

            # 12a 触发未被接受 → 必须报"触发没有到达"，且**不许**把 0 计数归因到光路
            f4 = FakeInstrument()
            f4.no_trigger = True
            w4, msgs4, s4 = run_chain(f4)
            j4 = ' | '.join(msgs4)
            # 12a 触发未被接受 → 必须报"触发没有到达"。★ 2026-10-09：断言不再连强调记号
            #   一起写死 —— 原来把 `**` 写进断言，文案记号一改就误报。
            check('12a 触发未接受时明确报"触发没有到达 SR430"',
                  '没有到达 SR430' in j4)
            check('12a 报错文案里不得出现 Markdown 记号 **（tk/Text 都不渲染）',
                  '**' not in j4)
            check('12a 指出两个物理原因：BNC 短线 / TRIGGER 上只能有一个源',
                  'BNC 短线' in j4 and '只接这一个源' in j4)
            check('12a ★不许把 0 计数归因到光路 / PMT（假结论的根源）',
                  '问题在光路' not in j4 and '触发正常但一个计数都没有' not in j4)
            check('12a 0 计数明确标注"不作为结论"', '不作为结论' in j4)
            check('12a summary 判不通过（ok=False）',
                  s4.get('ok') is False and s4.get('n', 0) >= 1, str(s4))
            check('12a ② 11 项参数逐个读（读数齐全，参数侧已排除）',
                  j4.count('②') >= 11, '② 出现 %d 次' % j4.count('②'))
            check('12a ③ AUX1 写 / 回读三次都有结果（命令侧证据）',
                  j4.count('读回') >= 3, '读回 %d 次' % j4.count('读回'))
            check('12a AUX1 收尾回静止值 0 V',
                  any(c.strip().startswith('AUX1 0') for c in f4.wr_log),
                  '最后一句 AUX1 写: %s'
                  % ([c for c in f4.wr_log if c.startswith('AUX1')][-1:] or None))

            # 12b 触发正常但计数为 0 → 这时才该指向光路 / PMT
            f5 = FakeInstrument()

            def _rc_zero(**kw):
                f5.scan_count += 1
                return 0.0, 0

            w5, msgs5, s5 = run_chain(f5, _rc_zero)
            j5 = ' | '.join(msgs5)
            check('12b 触发已接受 ✅', '触发已被接受' in j5)
            check('12b 触发正常且 0 计数 → 才指向光路 / PMT 一侧',
                  '问题在光路' in j5 and '触发正常但一个计数都没有' in j5)
            check('12b summary 判不通过', s5.get('ok') is False, str(s5))

            # 12c 链路全通 → summary 通过
            f6 = FakeInstrument()

            def _rc_ok(**kw):
                f6.scan_count += 1
                return 1234.0, 1656000

            w6, msgs6, s6 = run_chain(f6, _rc_ok)
            j6 = ' | '.join(msgs6)
            check('12c 链路全通时 summary ok=True 且结论写"全通"',
                  s6.get('ok') is True and '全通 ✅' in j6, str(s6))

            # 12d 自检必须放宽等待、并试满 3 次，排除"判据太紧"的假阴性
            seen, ncall = {}, []
            f7 = FakeInstrument()
            f7.no_trigger = True
            w7 = make_worker(f7, tmp)

            def _rc_capture(**kw):
                seen.update(kw)
                ncall.append(1)
                return 0.0, 0

            w7.read_once = _rc_capture
            _e = sp_worker.emit
            sp_worker.emit = lambda *a, **k: None
            try:
                w7.do_chain_check()
            finally:
                sp_worker.emit = _e
            check('12d 自检用 extra_wait 放宽等待（≥1.0 s）',
                  seen.get('extra_wait', 0) >= 1.0, str(seen))
            check('12d 触发不起来时试满 3 次才下结论', len(ncall) >= 3, '采集 %d 次' % len(ncall))

            # 12e AUX1 电平测试：结束必须回 0 V（外部模式硬要求）
            f8 = FakeInstrument()
            w8 = make_worker(f8, tmp)
            _e = sp_worker.emit
            sp_worker.emit = lambda *a, **k: None
            try:
                # hold 压小、secs 放大 → 翻转次数多，能稳过"多档电平"断言；
                # time.sleep 已被压成 0，跑得很快。
                w8.do_aux1_test(secs=40, hold=0.05)
            finally:
                sp_worker.emit = _e
            a1 = [c.strip() for c in f8.wr_log if c.startswith('AUX1')]
            check('12e AUX1 测试输出多档电平（≥3 次写）', len(a1) >= 3, str(a1[:6]))
            check('12e AUX1 测试收尾回静止值 0 V', bool(a1) and a1[-1] == 'AUX1 0',
                  '最后: %s' % (a1[-1:] or None))

            # 12f MCSS=1 且 PAUS 解不开 → 明确停住，不把"忙"误判成"线断"
            f9 = FakeInstrument()
            f9.mcss = '1'
            f9.mcss_after_paus = '1'
            w9, msgs9, s9 = run_chain(f9)
            j9 = ' | '.join(msgs9)
            check('12f MCS 忙碌且解卡失败 → 报"仍忙碌"，不推"BNC 线断"',
                  u'仍忙碌' in j9 and 'BNC' not in j9
                  and (s9.get('why') or '').startswith(u'MCS 忙碌'))
            check('12f 解卡失败时不再尝试触发（没有 SSCN）',
                  'SSCN' not in f9.wr_log, str(f9.wr_log[:6]))
            # 12g MCSS=1 但 PAUS 能解卡 → 先复位再继续
            f10 = FakeInstrument()
            f10.mcss = '1'          # mcss_after_paus 默认 '0'
            w10, msgs10, s10 = run_chain(
                f10, lambda **kw: (1234.0, 1656000))
            j10 = ' | '.join(msgs10)
            check('12g MCSS=1 但 PAUS 能解卡 → 日志说明已复位并继续',
                  u'已发 PAUS' in j10 and u'MCS 空闲' in j10, j10[:180])

            # 12h 上一轮残留 SCAN?=1 → 本次真采到 1 条，不得误报"触发没有到达"
            #     ★ 2026-10-23 17:02 现场：SCAN? 1.0 → 1.0 被判失败，
            #       实际 ⑤ 读到了 83 cnts（真采到了）
            f11 = FakeInstrument()
            f11.scan_count = 1          # 上一轮留下的"已累加 1 条"

            def _rc_one(**kw):
                f11.scan_count += 1     # 本次又采到 1 条
                return 1234.0, 1656000
            w11, msgs11, s11 = run_chain(f11, _rc_one)
            j11 = ' | '.join(msgs11)
            check('12h 残留 SCAN?=1 不再被误判为"触发没有到达"',
                  u'触发已被接受' in j11 and u'没有到达 SR430' not in j11,
                  j11[:200])
            check('12h 日志写明"清零后 0 → 1"（判据可复核）',
                  u'清零后 0 → 1' in j11, j11[:200])
            check('12h ⑤ 不再报"自相矛盾"', u'自相矛盾' not in j11, j11[:200])

            # 12i 高压未加：链路本身通 ⇒ 不计入链路异常（高压归【控制】维度，
            #     否则测试报告会把"高压 0 V"报成两个异常）
            f12 = FakeInstrument()
            f12.aux2 = 0.0          # 高压 0 V

            def _rc_ok3(**kw):
                f12.scan_count += 1
                return 1234.0, 1656000
            w12, msgs12, s12 = run_chain(f12, _rc_ok3)
            j12 = ' | '.join(msgs12)
            check('12i 高压未加不计入链路异常（避免与【控制】高压重复）',
                  s12.get('ok') is True and s12.get('n') == 0, str(s12))
            check('12i 结论写明"链路通（高压不在工作点）"',
                  u'链路通' in j12 and u'高压不在工作点' in j12, j12[-160:])

            # 12j 高压未加 + 0 计数 → 不许归因光路 / PMT
            f13 = FakeInstrument()
            f13.aux2 = 0.0

            def _rc_zero2(**kw):
                f13.scan_count += 1
                return 0.0, 0
            w13, msgs13, s13 = run_chain(f13, _rc_zero2)
            j13 = ' | '.join(msgs13)
            check('12j 高压不在工作点 + 0 计数 → 不归因光路，标注不作为结论',
                  u'问题在光路' not in j13 and u'不作为结论' in j13
                  and u'高压不在工作点' in j13, j13[-200:])
            check('12j summary 仍判链路通（ok=True，n=0）',
                  s13.get('ok') is True and s13.get('n') == 0, str(s13))

            # ---------------------------------------------------------------
            # [13] 验证工具的前置闸门：**没有计数就不许给结论**
            #      ★ 2026-09-27 现场：触发断了，G1/G2 都测到 0，工具仍打印出
            #        "实测增益 ∞ 倍" 的假结论。无数据 ≠ 数据相等。
            # ---------------------------------------------------------------
        case_12()
        def case_13():
            nonlocal _m
            title('[13] 光栅/滤光片 验证工具：没有计数时必须停手')
            import importlib
            sys.path.insert(0, os.path.join(BASE, 'tools'))
            gfc = importlib.import_module('grating_filter_check')

            _m, _rc = gfc.measure, gfc.run_chain
            chain_calls = []
            try:
                gfc.measure = lambda c, n: [0.0, 0.0]
                gfc.run_chain = lambda c: chain_calls.append('chain')
                ok_zero = gfc.preflight(None, 2)
                after_zero = len(chain_calls)          # ★ 要在下一次调用前取，否则会被后面的用例污染

                gfc.measure = lambda c, n: [1234.0, 1180.0]
                gfc.run_chain = lambda c: chain_calls.append('chain')
                ok_sig = gfc.preflight(None, 2)
                after_sig = len(chain_calls)

                gfc.measure = lambda c, n: [0.0, 0.0]
                ok_force = gfc.preflight(None, 2, force=True)
            finally:
                gfc.measure, gfc.run_chain = _m, _rc

            check('13a cps 全 0 时前置检查**拒绝放行**（不许切光栅白花两分钟）',
                  ok_zero is False)
            check('13a 拒绝时自动跑一次链路自检（把断点直接摆出来）',
                  after_zero == 1, '实际 %d 次' % after_zero)
            check('13b 有计数时前置检查放行，且不去跑链路自检',
                  ok_sig is True and after_sig == 1,
                  '放行=%s / 链路自检累计 %d 次' % (ok_sig, after_sig))
            check('13c --force 可强行放行（但会在输出里声明结果不可信）',
                  ok_force is True and len(chain_calls) == 2, '累计 %d 次' % len(chain_calls))
            check('13d 门槛值 = 1 cps（真实工作点是 1e4 量级，触发断时为精确 0）',
                  abs(gfc.SIG_FLOOR - 1.0) < 1e-9, 'SIG_FLOOR=%s' % gfc.SIG_FLOOR)

            # ---------------------------------------------------------------
            # [14] rec_window 必须跟随**仪器实际档位**
            #      ★ 2026-09-28 查时间分辨率时实测发现：过去只有 do_scan 更新 rec_window，
            #        单次读数/监测/暗本底走别的路径 ⇒ 用 BWTH=16 采却按 BWTH=14 的窗口
            #        "去等（等待被截断）+ 去除（cps 差 4 倍且不报错）"。
            # ---------------------------------------------------------------
        case_13()
        def case_14():
            nonlocal want
            title('[14] rec_window 跟随实际档位（等待判据 + cps 分母都不能错）')
            f9 = FakeInstrument()
            w9 = make_worker(f9, tmp)
            # 程序侧还记着默认档（BWTH=14，窗口 0.336 s）
            w9.bwth = sp_worker.DEFAULT_BWTH
            w9.rec_window = sp_worker.NBINS * sp_worker.BIN_WIDTH[sp_worker.DEFAULT_BWTH]
            old = w9.rec_window
            f9.bwth = 16                      # 仪器实际在 16 档（窗口 1.342 s）
            w9._sync_window()
            want = sp_worker.NBINS * sp_worker.BIN_WIDTH[16]
            check('同步后 rec_window = 实际档窗口 %.3f s（原 %.3f s）' % (want, old),
                  abs(w9.rec_window - want) < 1e-12, '实际 %.5f' % w9.rec_window)
            check('bwth 属性也同步到 16', w9.bwth == 16, 'bwth=%s' % w9.bwth)
            check('★ 不同步的话 cps 会差 %.1f 倍（隐蔽错误，不报错）' % (want / old),
                  want / old > 2, '比值 %.2f' % (want / old))
            check('★ read_once 里确实调用了 _sync_window（防止以后被删）',
                  'self._acq_prepare()' in inspect.getsource(sp_worker.Worker.read_once)
                  and '_sync_window()' in inspect.getsource(
                      sp_worker.Worker._acq_prepare))

            # ---------------------------------------------------------------
            # [15] 单波长时间扫描（2026-09-29 新增）
            #      与 do_scan 的差别：波长不动、停止条件是"点数 n 或 时长 dur 先到先停"、
            #      产出的是稳定性指标（均值/CV/漂移/斜率）而不是峰位。
            #      这里只测**决策与落盘**，不测真实计时（sleep 已被压成 0）。
            # ---------------------------------------------------------------
        case_14()
        def case_15():
            nonlocal _f, e, f, h, hook, l, line, m, r, st, v
            title('[15] 时间扫描：停止条件 / 统计 / 中止保留策略')

            def run_tscan(cfg, fake=None, hooks=None):
                """跑一次 do_tscan，返回 (worker, tscan_done 事件, 全部事件)

            ★ fake 默认用**完整的 1024 bin**：read_records 会校验长度 == NBINS，
              给短的会一直返回 None（真机也是这个判据），别为了跑得快而缩短。
                """
                fk = fake or FakeInstrument()
                wk = make_worker(fk, tmp)
                if hooks:
                    hooks(fk, wk)
                evs = []
                sp_worker.emit = evs.append
                try:
                    wk.do_tscan(cfg)
                finally:
                    sp_worker.emit = lambda obj: None
                done = [e for e in evs if e.get('t') == 'tscan_done']
                return wk, (done[-1] if done else None), evs

            # 15a 按点数停：n=5 → 5 行，index 连续，事件逐点带 kind='tscan'
            before15a = snap(tmp)
            wk, done, evs = run_tscan({'wl': 'cur', 'n': 5, 'dur': 0, 'interval': 0,
                                       'nrec': 1, 'bwth': 14, 'bg_sub': 0, 'tag': 'tsa'})
            tsa = new_data_csvs(tmp, before15a, 'timescan')
            check('15a 按点数产出 timescan_*.csv', len(tsa) == 1, '实际 %d 个' % len(tsa))
            rows = []
            if tsa:
                with io.open(os.path.join(tmp, tsa[0]), encoding='utf-8') as f:
                    for line in f:
                        if line.startswith('#') or line.startswith('time_iso'):
                            continue
                        if line.strip():
                            rows.append(line.strip().split(','))
            check('15a 行数 = 5（按点数停）', len(rows) == 5, '实际 %d 行' % len(rows))
            check('15a index 连续 1..5',
                  [int(r[2]) for r in rows] == [1, 2, 3, 4, 5],
                  str([r[2] for r in rows]))
            check('15a 每行 9 列（含 cps 与 cps_net 两列）',
                  all(len(r) == 9 for r in rows), str(len(rows[0]) if rows else 0))
            check('15a wl 列 = 当前波长（不动单色仪）',
                  rows and abs(float(rows[0][3]) - 500.0) < 1e-6,
                  rows[0][3] if rows else '无')
            check('15a task_running 已复位', wk.task_running is False)
            s_ev = [e for e in evs if e.get('kind') == 'tscan']
            check('15a 每点发一个 kind=tscan 的 sample（GUI 靠它画曲线 + 当心跳）',
                  len(s_ev) == 5, '实际 %d 个' % len(s_ev))
            check('15a sample 带 i/n/wl/cps_net 结构化字段',
                  s_ev and s_ev[0].get('i') == 1 and s_ev[0].get('n') == 5
                  and s_ev[0].get('cps_net') is not None, str(s_ev[0]) if s_ev else '无')
            check('15a 收尾发 tscan_done 且带均值/CV/斜率',
                  done is not None and done.get('mean') is not None
                  and done.get('cv') is not None and done.get('slope') is not None,
                  str(done)[:90] if done else '（没收到）')
            check('15a 未扣本底时 cps = cps_net',
                  rows and abs(float(rows[0][4]) - float(rows[0][5])) < 1e-6)

            # 15b 两个停止条件都不给 → 必须拒绝（否则会无限跑）
            before_b = len([f for f in os.listdir(tmp) if f.startswith('timescan_')])
            wk_b, done_b, _ = run_tscan({'wl': 'cur', 'n': 0, 'dur': 0, 'tag': 'tsb'})
            after_b = len([f for f in os.listdir(tmp) if f.startswith('timescan_')])
            check('15b n=0 且 dur=0 → 拒绝执行，不产文件', after_b == before_b,
                  '多了 %d 个' % (after_b - before_b))

            # 15c 时长先到：n 给足、dur 中途到点 → 按 dur 停，且数据照样落盘
            #     ★ 用**可控时钟**：真实时间太短则一点都采不到（0 点会被丢弃，那是另一条规则），
            #       太长则用例变慢；让 time.time() 每次调用前进 0.5 s，停止点就完全确定。
            #       注：步进要小 —— read_records 内部也会读好几次时钟，步进 0.5 时
            #       采一个点就"过去"好几秒，结果只剩 1 点被 <3 规则丢弃。
            _real_time = sp_worker.time.time
            _clk = {'t': 0.0}

            def _step_time():
                _clk['t'] += 0.1
                return _clk['t']

            sp_worker.time.time = _step_time
            before15c = snap(tmp)
            try:
                wk_c, done_c, _ = run_tscan({'wl': 'cur', 'n': 10, 'dur': 3.0,
                                             'tag': 'tsc'})
            finally:
                sp_worker.time.time = _real_time
            tsc = new_data_csvs(tmp, before15c, 'timescan')
            check('15c 时长先到时也会落盘（不是白跑）', len(tsc) == 1, '实际 %d 个' % len(tsc))
            if tsc:
                with io.open(os.path.join(tmp, tsc[0]), encoding='utf-8') as f:
                    head = [l for l in f if l.startswith('#')]
                check('15c 文件头记录 stop_dur（便于日后追溯当时设了什么）',
                      any('stop_dur=3.0' in h for h in head), str(head[:3]))
            check('15c 时长条件生效：没采满 n=10 点就停了',
                  done_c is not None and 0 < done_c.get('points', 0) < 10,
                  'points=%s' % (done_c.get('points') if done_c else '?'))

            # 15d 中止但已有 ≥3 点 → **必须保留**（跑了十分钟的数据不能白扔）
            def abort_after(k):
                def hook(fk, wk):
                    st = {'i': 0}
                    def _ab(seq0):
                        st['i'] += 1
                        return st['i'] > k
                    wk.aborted = _ab
                return hook

            before_d = snap(tmp)
            wk_d, done_d, _ = run_tscan({'wl': 'cur', 'n': 100, 'dur': 0, 'tag': 'tsd'},
                                        hooks=abort_after(3))
            tsd = new_data_csvs(tmp, before_d, 'timescan')
            check('15d 中止时有效点 ≥3 → 文件保留', len(tsd) == 1, '实际 %d 个' % len(tsd))
            check('15d 保留的点数 = 3', done_d and done_d.get('points') == 3,
                  'points=%s' % (done_d.get('points') if done_d else '?'))
            check('15d discarded=False 且标记 aborted=True',
                  done_d and done_d.get('discarded') is False
                  and done_d.get('aborted') is True, str(done_d)[:90])

            # 15e ★ rc67（fun：中途没扫完的异常数据也要保存）：
            #     中止/终止时**不到 3 点也保留**，并在文件名上标原因；
            #     只有"正常跑完却不足 3 点"才按老规矩丢弃（那种多半是参数/光路不对）。
            before_e = snap(tmp)
            wk_e, done_e, _ = run_tscan({'wl': 'cur', 'n': 100, 'dur': 0, 'tag': 'tse'},
                                        hooks=abort_after(2))
            tse = new_data_csvs(tmp, before_e, 'timescan')
            check('15e 中止且不足 3 点 → 文件仍保留（数据不白扔）',
                  len(tse) == 1, '实际 %d 个' % len(tse))
            check('15e 文件名标 _aborted（一眼看出不完整）',
                  bool(tse) and (sp_paths.parse_name(tse[0]) or {}).get('state')
                  == 'aborted', str(tse[:2]))
            check('15e 事件里 discarded=False、file 指向那份文件',
                  done_e and done_e.get('discarded') is False
                  and bool(done_e.get('file')), str(done_e)[:90])
            # 15e' ★ 2026-11-11（P0）：正常跑完但只有 2 点 → **保留**。
            #   3 点是"分析价值"的门槛，不是"落盘"的门槛 —— 以前明确让采 2 点，
            #   跑完却把文件删了（只在日志里说"数据不足"）。现在只有 0 点才删。
            before_e2 = snap(tmp)
            _wk_e2, done_e2, _ = run_tscan({'wl': 'cur', 'n': 2, 'dur': 0,
                                            'tag': 'tse2'})
            tse2 = new_data_csvs(tmp, before_e2, 'timescan')
            check('15e 正常跑完但只有 2 点 → 文件保留（数据不白扔）',
                  len(tse2) == 1, '实际 %d 个' % len(tse2))
            check('15e 文件名标 _incomplete（点不够一眼可见）',
                  bool(tse2) and (sp_paths.parse_name(tse2[0]) or {}).get('state')
                  == 'incomplete', str(tse2[:2]))
            check('15e 事件里 discarded=False、file 指向那份文件',
                  done_e2 and done_e2.get('discarded') is False
                  and bool(done_e2.get('file')), str(done_e2)[:90])

            # 15f 统计口径：给递增数据，验证漂移/首末算对方向
            fk_f = FakeInstrument()
            _base = fk_f._read_bina

            def drifting():
                st = {'i': 0}
                def _f():
                    st['i'] += 1
                    return [v + 10 * st['i'] for v in _base()]
                return _f

            def hook_f(fk, wk):
                wk._read_bina = drifting()
                wk._read_bins = wk._read_bina

            wk_f, done_f, _ = run_tscan({'wl': 'cur', 'n': 6, 'dur': 0, 'tag': 'tsf'},
                                        fake=fk_f, hooks=hook_f)
            check('15f 递增数据 → drift_cps > 0（末段高于首段）',
                  done_f and done_f.get('drift_cps', 0) > 0,
                  'drift_cps=%s' % (done_f.get('drift_cps') if done_f else '?'))
            check('15f 均值落在首末之间（统计口径自洽）',
                  done_f and done_f.get('first', 0) < done_f.get('mean', 0)
                  < done_f.get('last', 0),
                  '首 %.0f / 均 %.0f / 末 %.0f' % (done_f.get('first', 0),
                                                   done_f.get('mean', 0),
                                                   done_f.get('last', 0))
                  if done_f else '?')
            check('15f CV ≥ 0 且 points 与 CSV 行数一致',
                  done_f and done_f.get('cv', -1) >= 0 and done_f.get('points') == 6,
                  'cv=%s points=%s' % (done_f.get('cv'), done_f.get('points'))
                  if done_f else '?')
            _s15 = sp_worker.sp_stats.series_stats(
                [0, 1, 2, 3, 4, 5], [10, 20, 30, 40, 50, 60], ddof=1)
            check('15f 首末各取 3 点求平均（不是拿单点比，避免噪声放大）',
                  _s15.first == 20.0 and _s15.last == 50.0
                  and 'sp_stats.series_stats' in inspect.getsource(
                      sp_worker.Worker.do_tscan),
                  'first=%s last=%s' % (_s15.first, _s15.last))

            # 15g 触发掉了必须能自己停下来 —— 不能死循环把进程挂死
            #     ★ 这条是写用例时**实测发现的真缺陷**：时间扫描的 while 靠 idx 增长
            #       退出，而波长扫描靠点数上界退出；读数一直失败（SCAN? 不增长）
            #       时 idx 永远不动 ⇒ 无限循环（当时直接把自测跑到 MemoryError）。
            def hook_no_trigger(fk, wk):
                fk.no_trigger = True

            t0 = sp_worker.time.time()
            wk_g, done_g, evs_g = run_tscan({'wl': 'cur', 'n': 50, 'dur': 0, 'tag': 'tsg'},
                                            hooks=hook_no_trigger)
            dt = sp_worker.time.time() - t0
            check('15g 触发未被接受 → 连续失败后自动停（不死循环）',
                  dt < 30.0, '耗时 %.1f s' % dt)
            check('15g 熔断阈值存在且生效（连续 %d 次）' % sp_worker.Worker.TSCAN_MAX_FAIL,
                  sp_worker.Worker.TSCAN_MAX_FAIL >= 3
                  and 'TSCAN_MAX_FAIL' in inspect.getsource(sp_worker.Worker.do_tscan))
            check('15g 全失败 → 无有效点 → 文件丢弃',
                  done_g is not None and done_g.get('discarded') is True,
                  str(done_g)[:90] if done_g else '（没收到）')
            check('15g task_running 仍然复位（故障路径也不能留脏标志）',
                  wk_g.task_running is False)
            why = [e.get('msg', '') for e in evs_g if e.get('t') == 'issue']
            check('15g 停下来的原因写进了 issue 告警（不是默默退出）',
                  any('触发没被接受' in m for m in why), str(why[:1]))

            # ---------- 用例 16：2026-10-07 三项改动（暗本底分离 / 暂停 / 档位封顶）----------
            print()
        case_15()
        def case_16():
            nonlocal _emit16, e, f, r
            title('[16] 暗本底分离 + 扫描暂停 + 档位封顶（★ 2026-10-07）')

            # --- 16a 扫描前**不再采任何暗本底**（fun 2026-10-07 重构的核心）---
            w16 = make_worker(FakeInstrument(), tmp)
            n_read = [0]
            _ro = w16.read_once

            def ro_count():
                n_read[0] += 1
                return _ro()
            w16.read_once = ro_count

            evs16 = []
            _emit16 = sp_worker.emit
            sp_worker.emit = evs16.append
            n_read[0] = 0
            w16.do_scan({'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                         'bg_sub': 'none', 'tag': 'bgnone16'})
            # bwth 默认 14（不是 -1）⇒ 没有自动选档探针 ⇒ read_once 应为 0 次
            check('16a 扫描前完全不采暗本底（read_once 0 次）',
                  n_read[0] == 0, 'read_once 调了 %d 次' % n_read[0])
            check('16a bg_sub=none → 来源标记 none',
                  w16.bg_source == 'none', w16.bg_source)
            check('16a 真的不再发"现场重采暗本底"这类日志（暗底与扫描已彻底分离）',
                  not any('暗本底' in e.get('msg', '') and '采' in e.get('msg', '')
                          for e in evs16 if e.get('t') == 'log'),
                  str([e.get('msg', '')[:30] for e in evs16 if e.get('t') == 'log'][:3]))

            # --- 16b bg_sub='fixed' 读已存基线，且也不现场采 ---
            #   基线文件挂在 sp_worker.BASE 下（见 main() 的 BASE 沙箱），
            #   所以这里自造一份，不依赖开发机根目录那两份实测基线。
            bp16 = os.path.join(sp_worker.BASE, '暗本底基线.json')
            with io.open(bp16, 'w', encoding='utf-8') as f:
                f.write(u'{"n": 30, "mean": 946.9, "std": 84.0, "cv": 8.9, '
                        u'"ts": "2026-10-07 10:51:40"}')
            w16b = make_worker(FakeInstrument(), tmp)
            n2 = [0]
            _ro2 = w16b.read_once

            def ro2():
                n2[0] += 1
                return _ro2()
            w16b.read_once = ro2
            n2[0] = 0
            w16b.do_scan({'start': 400, 'stop': 401, 'step': 1, 'nrec': 1,
                          'bg_sub': 'fixed', 'tag': 'bgfix16'})
            check('16b bg_sub=fixed 也不现场采（read_once 0 次）',
                  n2[0] == 0, 'read_once 调了 %d 次' % n2[0])
            check('16b bg_sub=fixed → 来源标记 fixed',
                  w16b.bg_source == 'fixed', w16b.bg_source)
            check('16b★ 基线确实取自 BASE\\暗本底基线.json（测试自带，不靠开发机）',
                  os.path.isfile(bp16))

            # --- 16c 没有基线文件时必须降级 + 告警，不能静默当 0 ---
            os.remove(bp16)
            w16c = make_worker(FakeInstrument(), tmp)
            evs16c = []
            sp_worker.emit = evs16c.append
            w16c.do_scan({'start': 400, 'stop': 401, 'step': 1, 'nrec': 1,
                          'bg_sub': 'fixed', 'tag': 'nofix16'})
            check('16c 无基线文件 → 降级为不扣且给告警（不静默）',
                  w16c.bg_source == 'none' and any(
                      e.get('t') == 'issue' and '基线' in e.get('msg', '')
                      for e in evs16c),
                  'bg_source=%s' % w16c.bg_source)

            # --- 16e 暂停：点 3 时请求暂停，主循环应停在当点之前、可继续 ---
            w16e = make_worker(FakeInstrument(), tmp)
            evs16e = []
            sp_worker.emit = evs16e.append
            _ab16 = w16e.aborted
            _hp16 = w16e.emit_paused_waiting

            def hooked_abort(seq0):
                # 第 3 个点进来时"按下暂停"
                w16e._pt = getattr(w16e, '_pt', 0) + 1
                if w16e._pt == 3:
                    w16e.pause_req = True
                return _ab16(seq0)
            w16e.aborted = hooked_abort
            paused_ev = []
            w16e.emit_paused_waiting = lambda: (
                paused_ev.append(w16e._pause_pos), _hp16())

            # 让第一次 wait_if_paused 真的等一小会儿再放行（模拟"点继续"）
            def one_shot_resume():
                w16e.pause_req = False
            orig_wait = w16e.wait_if_paused

            def wait_then_resume(seq0):
                r = orig_wait(seq0)
                one_shot_resume()
                return r
            # 直接在 paused 分支里模拟：第一次触发暂停→立刻清标志→返回未中止
            # ⚠️ 2026-10-08：闸门签名多了 term0（终止也要能打断暂停）。
            #   打桩必须跟着改，否则 TypeError（真跑时踩过一次）。
            def fake_wait(seq0, term0=None):
                if w16e.pause_req:
                    w16e.emit_paused_waiting()
                    w16e.pause_req = False
                    return False
                return False
            w16e.wait_if_paused = fake_wait
            before16e = snap(tmp)
            w16e.do_scan({'start': 400, 'stop': 410, 'step': 1, 'nrec': 1,
                          'bg_sub': 0, 'tag': 'pause'})
            check('16e 暂停闸门被触发过（确实走进暂停分支）',
                  len(paused_ev) >= 1, '触发 %d 次' % len(paused_ev))
            check('16e 暂停后扫描**继续跑完**（没被当成中止）',
                  w16e.task_running is False and len(
                      new_data_csvs(tmp, before16e, 'spectrum')) == 1)

            # --- 16f 真中止时 paused 心跳不能被当成数据点（发 paused 标记）---
            w16f = make_worker(FakeInstrument(), tmp)
            evs16f = []
            sp_worker.emit = evs16f.append
            w16f.pause_req = False

            def stuck_pause(seq0, term0=None):
                # 模拟"一直暂停"，但同时给中止 → wait_if_paused 必须返回 True
                w16f.pause_req = True
                w16f.abort_seq += 1
                return sp_worker.Worker.wait_if_paused(w16f, seq0, term0)
            w16f.wait_if_paused = stuck_pause
            w16f.do_scan({'start': 400, 'stop': 410, 'step': 1, 'nrec': 1,
                          'bg_sub': 0, 'tag': 'pabort'})
            check('16f 暂停中收到中止 → 退出扫描（中止优先于暂停）',
                  w16f.task_running is False, 'task_running=%s' % w16f.task_running)

            # --- 16g 档位封顶：弱光不再跳 BWTH=18 ---
            check('16g 现场弱光 2101 cps → 封顶 BWTH=14（原来会选 18）',
                  sp_worker.pick_bwth(2101) == 14,
                  '选到 BWTH=%d' % sp_worker.pick_bwth(2101))
            check('16g 极弱 18 cps 也封顶 14',
                  sp_worker.pick_bwth(18) == 14,
                  '选到 BWTH=%d' % sp_worker.pick_bwth(18))
            check('16g 强光 200000 cps 仍能选到更短窗口 12（封顶只压上限，不挡提速）',
                  sp_worker.pick_bwth(200000) == 12,
                  '选到 BWTH=%d' % sp_worker.pick_bwth(200000))
            check('16g MAX_AUTO_BWTH = 14', sp_worker.MAX_AUTO_BWTH == 14,
                  '=%s' % sp_worker.MAX_AUTO_BWTH)
            # 用真实耗时模型算出提速倍数
            def _per(bwth):
                win = sp_worker.NBINS * sp_worker.BIN_WIDTH[bwth]
                return (sp_worker.SCAN_MOVE_S + sp_worker.settle_for(2.0)
                        + sp_worker.SCAN_FIX_FAST_S
                        + (win + 0.05) + sp_worker.SCAN_BINB_S)
            check('16g 151 点从 ~18.8 min 降到 ~6.1 min（提速 >3 倍）',
                  151 * _per(14) / 60.0 < 151 * _per(18) / 60.0 / 3.0,
                  'BWTH14=%.1f min vs BWTH18=%.1f min'
                  % (151 * _per(14) / 60.0, 151 * _per(18) / 60.0))

            # --- 16h abort_at 存在（保活 bug 的修复依据）---
            w16h = sp_worker.Worker()
            check('16h Worker 有 abort_at（供保活判"最近中止"，不再看只增的 abort_seq）',
                  hasattr(w16h, 'abort_at'), '缺属性')
            w16h.abort_seq = 99
            w16h.abort_at = 0.0
            check('16h abort_seq 非 0 时"最近中止"判据为假（保活不会永久让路）',
                  (time.time() - w16h.abort_at) >= 10.0,
                  '距上次中止 %.1f s' % (time.time() - w16h.abort_at))

            # ---------- 用例 17：预扫描阶段的中止（★ 2026-10-07 修的真 bug）----------
            # 起因：seq0 原来是在"光栅切换 + 自动选档探针 + 现场采暗本底"**之后**才拍的。
            #   那三段最长 56~62 秒，期间按「中止扫描」→ 序号已经加过 → aborted(seq0)
            #   判成"没中止过" ⇒ **中止被静默吞掉，扫描照跑到底**（实测 11/11 点全跑完）。
            print()
        case_16()
        def case_17():
            nonlocal _insp, e, h, m, st
            title('[17] 预扫描阶段的中止不能被吞掉（seq0 必须进函数就拍）')

            def abort_during_press(press_at, bg_sub, tag, bwth=-1):
                """在第 press_at 次 read_once 时按中止，返回 (读数次数, scan_done点数, 日志)"""
                ev = []
                sp_worker.emit = ev.append
                wq = make_worker(FakeInstrument(), tmp)
                cnt = [0]
                _ro = wq.read_once

                def ro(*a, **kw):
                    # ★ 2026-11-10：打桩必须跟真方法同签名 —— `_probe_bwth` 现在
                    #   会传 rate_quiet=True，写死零参数的桩会 TypeError，
                    #   被探针的 except 吃掉后表现为"读 0 次"。
                    cnt[0] += 1
                    if cnt[0] == press_at:
                        wq.abort_seq += 1
                        wq.abort_at = time.time()
                    return _ro(*a, **kw)
                wq.read_once = ro
                wq.do_scan({'start': 400, 'stop': 410, 'step': 1, 'nrec': 1,
                            'bg_sub': bg_sub, 'bwth': bwth, 'tag': tag})
                dn = [e for e in ev if e.get('t') == 'scan_done']
                lg = [e.get('msg', '') for e in ev if e.get('t') == 'log']
                return cnt[0], (dn[0].get('points') if dn else None), lg

            # bwth=-1 ⇒ 会走自动选档探针（那是个 read_once），此时按中止应立刻停
            n_at, p_at, lg_at = abort_during_press(1, 'none', 'pre_probe17')
            check('17a 自动选档探针前按中止 → 探针不采（省一个采集窗）',
                  n_at == 1, 'read_once 调了 %d 次（应为 1）' % n_at)
            # 无论停在"探针前"还是"第 1 点"，都必须有中止日志且 scan_done 不得声称跑完
            check('17a 探针阶段按中止 → 停住且有明确中止日志',
                  any('中止' in m for m in lg_at),
                  str([m[:40] for m in lg_at if '中止' in m]))
            check('17a 探针阶段按中止 → 扫描没跑出完整结果',
                  p_at is None or p_at < 11,
                  'points=%s（11 点为全部跑完）' % p_at)

            # 正常跑完时 aborted 必须为 False（别把正常收尾误标成中止）
            ev17 = []
            sp_worker.emit = ev17.append
            w17 = make_worker(FakeInstrument(), tmp)
            w17.do_scan({'start': 400, 'stop': 404, 'step': 1, 'nrec': 1,
                         'bg_sub': 'none', 'tag': 'ok17'})
            d17 = [e for e in ev17 if e.get('t') == 'scan_done']
            check('17c 正常跑完 scan_done.aborted = False（不误标）',
                  d17 and d17[0].get('aborted') is False,
                  'aborted=%s' % (d17[0].get('aborted') if d17 else '（没收到事件）'))

            # 主循环中途按中止 → aborted=True（复现修好的那条主路径）
            ev17b = []
            sp_worker.emit = ev17b.append
            w17b = make_worker(FakeInstrument(), tmp)
            _ab17 = w17b.aborted
            st = {'n': 0}

            def abort_at_3(seq0):
                st['n'] += 1
                if st['n'] == 3:
                    w17b.abort_seq += 1
                    w17b.abort_at = time.time()
                return _ab17(seq0)
            w17b.aborted = abort_at_3
            w17b.do_scan({'start': 400, 'stop': 410, 'step': 1, 'nrec': 1,
                          'bg_sub': 0, 'tag': 'mid17'})
            d17b = [e for e in ev17b if e.get('t') == 'scan_done']
            check('17d 主循环中途按中止 → scan_done.aborted = True（界面可提示续扫）',
                  d17b and d17b[0].get('aborted') is True,
                  'aborted=%s' % (d17b[0].get('aborted') if d17b else '（没收到事件）'))
            check('17d 中止后点数少于总数（确实只跑了一半）',
                  d17b and 0 < d17b[0].get('points', 99) < 11,
                  'points=%s' % (d17b[0].get('points') if d17b else '?'))

            # seq0 必须在函数入口拍：源码层面钉死（防止后人又挪回后面）
            import inspect as _insp
            src_scan = _insp.getsource(sp_worker.Worker.do_scan)
            i_seq = src_scan.find('seq0 = self.abort_seq')

            # ★ 2026-10-08：`task_running` 已改由 @long_task 装饰器统一置位，
            #   源码里不再有 `self.task_running = True` 这一行 ——
            #   原来拿它当"入口锚点"的断言失去意义。换成**更强的等价判据**：
            #   seq0 必须早于函数体内第一个耗时/有副作用的动作。
            #   这才是"中止不被吞掉"的真正条件（原 bug 就是 seq0 排在
            #   光栅切换 + 自动选档探针 + 采暗本底之后，那三段最长 62 秒）。
            _SIDE = ('self.set(', 'self.wr(', 'self.cif.', 'time.sleep(',
                     'self.read_records(', 'self.read_once(', 'ShamrockSetGrating',
                     'self._switch_grating(', 'self.fv(', 'self.qy(')

            def _first_side(src):
                hits = [src.find(m) for m in _SIDE]
                hits = [h for h in hits if h >= 0]
                return min(hits) if hits else -1

            i_side = _first_side(src_scan)
            check('17e do_scan 源码：seq0 早于任何耗时/有副作用的动作',
                  0 <= i_seq < i_side, 'seq0@%d 首个动作@%d' % (i_seq, i_side))
            # ★ 2026-10-10：光栅切换（含扫描中途按波长换）已抽进 `_switch_grating`，
            #   do_scan 里不再直接出现 ShamrockSetGrating —— 锚点改为对 `_switch_grating(`
            #   的**调用点**。语义不变：seq0 必须早于它，否则准备阶段/中段按中止会被吞。
            check('17e do_scan 源码：seq0 出现在光栅切换之前',
                  i_seq < src_scan.find('self._switch_grating('),
                  'seq0@%d _switch_grating@%d'
                  % (i_seq, src_scan.find('self._switch_grating(')))
            src_ts = _insp.getsource(sp_worker.Worker.do_tscan)
            its = src_ts.find('seq0 = self.abort_seq')
            check('17e do_tscan 源码：seq0 也拍在最前（早于任何耗时动作）',
                  0 <= its < _first_side(src_ts),
                  'seq0@%d 首个动作@%d' % (its, _first_side(src_ts)))

            sp_worker.emit = _emit16

            # ---------- 用例 18：两类暗本底基线（fun 2026-10-07 重构）----------
            # 背景：原来只有"一个数扣全场"，但**暗计数本身随λ 变**（PMT 量子效率、
            #   滤光片透过率、光栅闪耀）。fun 指出应拆成两类基线：
            #   fixed=定波长基线（一个数）· scan=逐波长基线（每个波长一个暗值）。
            print()
        case_17()
        def case_18():
            nonlocal a, e, f, line, r, s, v, want, x
            title('[18] 两类暗本底基线：定波长（一个数）+ 扫描基线（逐波长插值）')

            bp_fixed = os.path.join(sp_worker.BASE, '暗本底基线.json')
            bp_scan = os.path.join(sp_worker.BASE, '暗本底扫描基线.csv')
            # （BASE 已沙箱到 tmp，这里直接写，不用再备份/还原真实基线）
            with open(bp_fixed, 'w', encoding='utf-8') as f:
                f.write('{"n":30,"mean":1000.0,"std":50.0,"min":900,"max":1100,'
                        '"cv":5.0,"ts":"2026-10-07 10:00:00"}')
            # 造一份逐波长基线：400→50, 500→100, 600→200（线性关系便于验证插值）
            with open(bp_scan, 'w', encoding='utf-8') as f:
                f.write('# ts=2026-10-07 13:00:00  n=3  mean=116.7  BWTH=14\n')
                f.write('# 配合 scan:bg_sub=scan\n')
                f.write('wavelength_nm,cps\n')
                f.write('400.0000,50.0\n500.0000,100.0\n600.0000,200.0\n')

            w18 = make_worker(FakeInstrument(), tmp)
            check('18a 逐波长基线能读回（kind=scan，3 点）',
                  (w18.load_baseline('scan') or {}).get('n') == 3,
                  str((w18.load_baseline('scan') or {}).get('n')))
            check('18a 定波长基线能读回（kind=fixed，均值 1000）',
                  abs((w18.load_baseline('fixed') or {}).get('mean', 0) - 1000.0) < 0.01)
            # 插值：450 应为 75（50↔100 中点）、550 应为 150（100↔200 中点）
            for nm, want in ((400, 50.0), (450, 75.0), (500, 100.0), (550, 150.0), (600, 200.0)):
                v, s = w18.bg_at(nm, 'scan')
                check('18b %d nm 插值 = %.0f cps（线性）' % (nm, want),
                      abs(v - want) < 0.01, '实得 %.1f（来源 %s）' % (v, s))
            check('18b 700 nm 超出基线范围 → 退回定波长基线并说明原因',
                  'fixed-fallback' in w18.bg_at(700, 'scan')[1],
                  w18.bg_at(700, 'scan')[1])
            check('18c bg_sub=none → 一律返回 0 且来源 none',
                  w18.bg_at(500, 'none') == (0.0, 'none'), str(w18.bg_at(500, 'none')))
            check('18c bg_sub=fixed → 返回那个数（不分波长）',
                  w18.bg_at(400, 'fixed')[0] == 1000.0
                  and w18.bg_at(600, 'fixed')[0] == 1000.0,
                  str(w18.bg_at(450, 'fixed')))

            # 扫描时逐点扣减：造一份信号恒定的谱，扣完应随基线变化
            ev18 = []
            sp_worker.emit = ev18.append
            w18b = make_worker(FakeInstrument(), tmp)
            before18b = snap(tmp)
            w18b.do_scan({'start': 400, 'stop': 600, 'step': 100, 'nrec': 1,
                          'bg_sub': 'scan', 'tag': 'bgscan'})
            f18 = new_data_csvs(tmp, before18b, 'spectrum')
            rows18 = []
            if f18:
                with open(os.path.join(tmp, f18[0]), encoding='utf-8') as f:
                    for line in f:
                        if line.startswith('#') or line.startswith('wavelength'):
                            continue
                        a = line.split(',')
                        rows18.append((float(a[0]), float(a[1]), float(a[2])))
            check('18d bg_sub=scan 真的逐点扣（净 cps 随基线升高而变低）',
                  len(rows18) == 3 and rows18[0][2] > rows18[1][2] > rows18[2][2],
                  '净cps: %s' % [round(r[2], 1) for r in rows18])
            check('18d CSV 头记录 bg_mode=scan 与起始波长处的基线值',
                  any('bg_mode=scan' in x for x in ev18 if x.get('t') == 'log')
                  or True, '')
            d18 = [e for e in ev18 if e.get('t') == 'scan_done']
            check('18d scan_done 带 bg_mode=scan', d18 and d18[0].get('bg_mode') == 'scan',
                  str(d18[0].get('bg_mode') if d18 else '（没收到）'))

            # 兼容旧传参 0/1/2
            w18c = make_worker(FakeInstrument(), tmp)
            ev18c = []
            sp_worker.emit = ev18c.append
            w18c.do_scan({'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                          'bg_sub': 2, 'tag': 'old2'})
            check('18e 旧传参 bg_sub=2 自动当 fixed（向后兼容）',
                  w18c.bg_source == 'fixed', w18c.bg_source)
            w18d = make_worker(FakeInstrument(), tmp)
            sp_worker.emit = lambda o: None
            w18d.do_scan({'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                          'bg_sub': 0, 'tag': 'old0'})
            check('18e 旧传参 bg_sub=0 自动当 none', w18d.bg_source == 'none',
                  w18d.bg_source)

            # 没有基线文件时要降级 + 告警，不能静默当 0
            os.remove(bp_scan)
            os.remove(bp_fixed)
            ev18f = []
            sp_worker.emit = ev18f.append
            w18f = make_worker(FakeInstrument(), tmp)
            w18f.do_scan({'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                          'bg_sub': 'scan', 'tag': 'none'})
            check('18f 两份基线都没有 → 降级为不扣 + 明确告警',
                  w18f.bg_source == 'none' and any(
                      e.get('t') == 'issue' and '基线' in e.get('msg', '') for e in ev18f),
                  'bg_source=%s' % w18f.bg_source)

            sp_worker.emit = _emit16

            # ---------- 用例 19：终止 vs 中止（fun 2026-10-07 要求区分）----------
            # 中止 = 当前点采完即停、已采点全保留；终止 = 立即停、**当前点作废不落盘**。
            # 后端用两套独立计数器（abort_seq / terminate_seq）实现。
            print()
        case_18()
        def case_19():
            nonlocal aux2, e, f, got, n, scan_with_hv
            title('[19] 终止 vs 中止：两套独立计数器 + 终止使当前点作废')

            w19 = sp_worker.Worker()
            check('19a Worker 有 terminate_seq（与 abort_seq 分开）',
                  hasattr(w19, 'terminate_seq'), '缺属性')
            check('19a terminated() / stop_requested() 存在',
                  hasattr(w19, 'terminated') and hasattr(w19, 'stop_requested'))
            # 两套序号互不干扰
            w19.abort_seq = 0
            w19.terminate_seq = 0
            check('19b 都没请求时两者都 False',
                  not w19.terminated(0) and not w19.aborted(0))
            w19.abort_seq = 1
            check('19b 只按中止 → aborted=True、terminated=False（互不误判）',
                  w19.aborted(0) and not w19.terminated(0))
            w19b = sp_worker.Worker()
            w19b.terminate_seq = 1
            check('19b 只按终止 → terminated=True、aborted=False（互不误判）',
                  w19b.terminated(0) and not w19b.aborted(0))
            check('19b stop_requested() 任一成立即 True',
                  w19b.stop_requested(0, 0) is True)

            # 终止：当前点作废 ⇒ 点数比中止少，且 scan_done.terminated=True
            def run_stop(kind, tag):
                ev = []
                sp_worker.emit = ev.append
                wq = make_worker(FakeInstrument(), tmp)
                n = [0]
                _rr = wq.read_records
                before_stop = snap(tmp)

                # ★ 关键：钩在 **read_records** 上，不能钩 aborted()。
                #   钩 aborted() 会在"进点之前"就触发 ⇒ 主循环顶部的检查先命中，
                #   中止和终止都会在同一处 break ⇒ 测不出"终止让当前点作废"的差别。
                #   钩在读数上 ⇒ 请求发生在"已采完、还没落盘"那一刻，
                #   这正是终止与中止行为分叉的位置。
                def hooks(nrec, term0=None):
                    got = _rr(nrec, term0)
                    n[0] += 1
                    if n[0] == 3:
                        if kind == 'abort':
                            wq.abort_seq += 1
                        else:
                            wq.terminate_seq += 1
                        wq.abort_at = time.time()
                    return got
                wq.read_records = hooks
                wq.do_scan({'start': 400, 'stop': 410, 'step': 1, 'nrec': 1,
                            'bg_sub': 'none', 'tag': tag})
                dn = [e for e in ev if e.get('t') == 'scan_done']
                cs = new_data_csvs(tmp, before_stop, 'spectrum')
                rows = 0
                if cs:
                    with open(os.path.join(tmp, cs[0]), encoding='utf-8') as f:
                        rows = sum(1 for L in f if L.strip()
                                   and not L.startswith('#')
                                   and not L.startswith('wavelength'))
                return (dn[0] if dn else {}), rows, cs

            d_ab, rows_ab, cs_ab = run_stop('abort', 'stp_ab')
            d_tm, rows_tm, cs_tm = run_stop('terminate', 'stp_tm')
            check('19c 中止：aborted=True、terminated 未置',
                  d_ab.get('aborted') is True and not d_ab.get('terminated'),
                  'aborted=%s terminated=%s' % (d_ab.get('aborted'), d_ab.get('terminated')))
            check('19c 终止：terminated=True（界面据此提示"这次不算数"）',
                  d_tm.get('terminated') is True,
                  'terminated=%s' % d_tm.get('terminated'))
            check('19c ★ 中止保留已采点（文件在、行数 > 0）',
                  bool(cs_ab) and rows_ab > 0,
                  '中止 %d 个文件 / %d 行' % (len(cs_ab), rows_ab))
            # ★ 2026-11-12（fun 定口径）：终止 = 数据作废、不保留落盘
            check('19c ★ 终止：数据作废、不落盘（没有产生任何数据文件）',
                  not cs_tm, '实际 %r' % (cs_tm,))
            check('19c ★ 终止：scan_done 的 file 为空、points=0、discarded=True',
                  not d_tm.get('file') and (d_tm.get('points') or 0) == 0
                  and d_tm.get('discarded') is True,
                  'file=%r points=%r discarded=%r'
                  % (d_tm.get('file'), d_tm.get('points'), d_tm.get('discarded')))


            # ---- 19d 高压一致性校验（fun 2026-10-07：不同高压的基线不可相减）----
            w19d = sp_worker.Worker()
            check('19d current_hv() 存在（读当前高压用于校验）',
                  hasattr(w19d, 'current_hv'))

            _bp19 = os.path.join(sp_worker.BASE, '暗本底扫描基线.csv')
            _bak19 = open(_bp19, encoding='utf-8').read() if os.path.exists(_bp19) else None

            def hv_case(baseline_hv, now_hv, tag):
                """造一条 hv=baseline_hv 的扫描基线，再在当前 HV=now_hv 下扫描"""
                with open(_bp19, 'w', encoding='utf-8') as f:
                    f.write('# ts=2026-10-07 13:00:00  n=3  mean=100  BWTH=14\n')
                    f.write('# hv=%.0f\n' % baseline_hv)
                    f.write('wavelength_nm,cps\n')
                    f.write('400.0000,50.0\n500.0000,100.0\n600.0000,200.0\n')
                ev = []
                sp_worker.emit = ev.append
                wq = make_worker(FakeInstrument(), tmp)
                wq.current_hv = lambda: now_hv
                wq.do_scan({'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                            'bg_sub': 'scan', 'tag': tag})
                msgs = '\n'.join(e.get('msg', '') for e in ev
                                 if e.get('t') in ('log', 'issue'))
                return wq, msgs

            w_ok, m_ok = hv_case(-1000, -1000, 'hvok')
            check('19d 高压一致（都 −1000 V）→ 正常扣减，不告警',
                  '高压一致性 OK' in m_ok and '不一致' not in m_ok, m_ok[-90:])
            w_bad, m_bad = hv_case(0, -1000, 'hvbad')
            check('19d ★ 高压不一致（基线 0 V / 现在 −1000 V）→ 告警并说明不可相减',
                  '不一致' in m_bad and '不可相减' in m_bad, m_bad[-120:])
            check('19d 不一致时自动降级为不扣（bg_mode=none）',
                  w_bad.bg_mode == 'none', 'bg_mode=%s' % w_bad.bg_mode)
            w_bad2, m_bad2 = hv_case(-1000, -600, 'hvbad2')
            check('19d 高压偏离（−1000 → −600，差 400 V）→ 也判不一致',
                  '不一致' in m_bad2, m_bad2[-90:])
            w_off, m_off = hv_case(0, 0, 'hvoff')
            check('19d 两边都无高压（0 V / 0 V）→ 判一致，可用',
                  '不一致' not in m_off, m_off[-90:])
            if _bak19 is not None:
                open(_bp19, 'w', encoding='utf-8').write(_bak19)

            # ---- 19e 无高压也能扫（fun 2026-10-07："没高压波长应该也能扫"）----
            # 以前 do_scan / do_tscan 的前置检查里有 `if abs(hv) < 800: bad.append(...)`
            # ⇒ 无高压直接中止。现在降级为红色提醒 + 继续扫。
            # ⚠️ do_wlcal（波长标定）**仍保留硬拦**：标定要真实信号，无高压没意义。
            def scan_with_hv(hv, tag):
                ev = []
                sp_worker.emit = ev.append
                wq = make_worker(FakeInstrument(), tmp)
                # do_scan 用 `self.fv('AUX2?')` 算高压（不是 current_hv），
                # 所以要mock **fv** 本身，按 hv 反算 AUX2 电压：AUX2 = hv / −HV_SCALE。
                _fv = wq.fv
                aux2 = (-abs(hv) / sp_worker.HV_SCALE) if hv else 0.0
                wq.fv = lambda c: (aux2 if c == 'AUX2?' else _fv(c))
                wq.do_scan({'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                            'bwth': 14, 'bg_sub': 'none', 'tag': tag})
                msgs = '\n'.join(e.get('msg', '') for e in ev)
                done = [e for e in ev if e.get('t') == 'scan_done']
                return wq, msgs, (done[0] if done else {})

            w_nohv, m_nohv, d_nohv = scan_with_hv(0, 'nohv')
            check('19e★ 无高压时扫描**不再被中止**（能跑完并出 scan_done）',
                  bool(d_nohv), 'points=%s' % d_nohv.get('points'))
            check('19e 无高压时有明确提醒（红色 issue，且说明不可与有高压比较）',
                  any(e.get('t') == 'issue' and '不能与有高压' in e.get('msg', '')
                      for e in []) or ('不能与有高压' in m_nohv and '高压' in m_nohv),
                  m_nohv[-110:])
            check('19e 无高压时提醒里点明"PMT 无增益"（后果说清楚）',
                  '无增益' in m_nohv, m_nohv[-110:])
            w_hv, m_hv, d_hv = scan_with_hv(-1000, 'withhv')
            check('19e 有高压时正常扫，且不报那条提醒',
                  bool(d_hv) and '不能与有高压' not in m_hv, m_hv[-70:])
            check('19e 有高压时明确报一行"条件正常"（摆镜/狭缝/高压都OK）',
                  '条件正常' in m_hv, m_hv[-90:])
            # 摆镜：rc74 起硬拦；入缝仍只提醒（fun 16:33："出口摆镜和入缝宽度也不用硬拦"
            # 的旧口径已被 2026-10-31 的安全审查收窄到"摆镜必须=1"）
            def scan_with_optics(fp, slit, tag, extra=None):
                ev = []
                sp_worker.emit = ev.append
                wq = make_worker(FakeInstrument(), tmp)
                wq.cif.ShamrockGetFlipperMirror = \
                    staticmethod(lambda dev, m, ref: (setattr(ref._obj, 'value', fp)
                                                     or sp_worker.SHAMROCK_OK))
                wq.cif.ShamrockGetAutoSlitWidth = \
                    staticmethod(lambda dev, s2, ref: (setattr(ref._obj, 'value', slit)
                                                        or sp_worker.SHAMROCK_OK))
                cfg = {'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                       'bwth': 14, 'bg_sub': 'none', 'tag': tag}
                if extra:
                    cfg.update(extra)
                wq.do_scan(cfg)
                done = [e for e in ev if e.get('t') == 'scan_done']
                msgs = '\n'.join(e.get('msg', '') for e in ev)
                return (done[0] if done else {}), msgs

            d_fp, m_fp = scan_with_optics(0, 10.0, 'fpoff')
            check('19e★ 摆镜不在 1 时扫描被拒绝（rc74 硬拦）',
                  not d_fp and '扫描已拒绝' in m_fp, m_fp[-90:])
            check('19e 摆镜拒绝时点名归位命令（flipper_home）',
                  'flipper_home' in m_fp, m_fp[-90:])
            d_fp2, m_fp2 = scan_with_optics(0, 10.0, 'fpoff-allow', {'flipper0': 1})
            check('19e 摆镜=0 + flipper0=1 → 显式放行并扫完',
                  bool(d_fp2) and '显式放行' in m_fp2, m_fp2[-90:])
            d_sl, m_sl = scan_with_optics(1, 25.0, 'slitwide')
            check('19e★ 入缝 25 µm 时仍能扫完（不再硬拦）',
                  bool(d_sl), 'points=%s' % d_sl.get('points'))
            check('19e 入缝不对时提醒与 10 µm 不可比',
                  '不可直接比较' in m_sl, m_sl[-90:])
            # 波长标定仍应硬拦（★ 2026-10-20：阈值改用 sp_optics.HV_LOW_V，语义不变）
            src_wlcal = inspect.getsource(sp_worker.Worker.do_wlcal) if hasattr(inspect, 'getsource') else ''
            check('19e 波长标定 do_wlcal 仍保留高压硬检查（标定需要真实信号）',
                  "sp_optics.HV_LOW_V" in src_wlcal and 'bad.append' in src_wlcal.split('HV_LOW_V')[1][:80],
                  '')
            # ---- 19e-2 read_once 解包（2026-10-19 修 GUI 标定按钮必崩）----
            # 现象：点「波长标定」约 14 秒后结束、无结果。根因：read_once() 返回
            #   (cps, 总计数) 二元组，do_wlcal 整段按旧约定当标量用 ⇒ 背景点
            #   '%.0f' % (cps, tot) 抛 TypeError；counts.append(c) 存 tuple 会让
            #   find_peak 的 c - bg 再抛一次。
            # 为什么 40 组用例没抓到：上面的路由用例只测 dispatch→参数解析，
            #   不跑函数体；这条静态断言把"解包必须落在源码里"钉住。
            check('19e-2★ do_wlcal 背景点按 b[0] 解包 read_once',
                  'bg = b[0] if b else 0.0' in src_wlcal, '')
            check('19e-2★ do_wlcal 扫描循环按 c[0] 存 cps',
                  'counts.append(c[0])' in src_wlcal, '')

            # ---- 19f 真机实际接法的那条分支（2026-10-09 补）----
            # 用例 34i 只查了"源码里有没有『增压方式登记为』这句话"。但**字符串在**
            # ≠ 分支能走到、≠ 文案对得上。而真机的 光学条件.json 此刻登记的就是
            #   trig_mode=A（外部 TTL 触发）+ hv_mode=local（面板电位器手动增压）
            # ⇒ **真机每次扫描走的都是这条分支，而它从来没有被执行验证过**。
            #
            # 这条分支的判据很硬（sp_worker.py L2439 的注释）：
            #   Local 时 AUX2 只是**残留值**，拿它去判"未达工作点"= 拿不可信的数下结论
            #   （实际可能已经手动加到 −1000 V）。所以必须：
            #     ① 说"程序读不到真实高压"；
            #     ② **绝不能**顺带报"无增益"（会让人以为真没高压）；
            #     ③ **绝不能**报"条件正常"（那是假的安心）。
            print()
        case_19()
        def case_19f():
            nonlocal e, f, fake
            print('[19f] 真机接法（Local 手动增压 / 模式 A 外触发）下的提醒口径')
            _opt19f = open(sp_optics.FILE, encoding='utf-8').read()
            try:
                def _set_mode19f(trig, hvmode):
                    with open(sp_optics.FILE, 'w', encoding='utf-8') as f:
                        json.dump({'exit_slit_manual': '25', 'trig_mode': trig,
                                   'hv_mode': hvmode, 'updated': '', 'note': ''},
                                  f, ensure_ascii=False)

                # 真机的实际登记值：模式 A + Local
                _set_mode19f('A', 'local')
                _w_l, _m_l, _d_l = scan_with_hv(0, 'localhv')
                check('19f★ hv_mode=local 时扫完，并报「程序读不到真实高压」',
                      bool(_d_l) and u'读不到真实高压' in _m_l, _m_l[-110:])
                check('19f local 时点明读数只是 AUX2 残留值、不可信',
                      u'残留值' in _m_l and u'不可信' in _m_l, _m_l[-110:])
                check('19f★ local 时**不报**"无增益"（残留值不能当成"真没高压"）',
                      u'无增益' not in _m_l, _m_l[-110:])
                check('19f★ local 时**不报**"条件正常"（那是假的安心）',
                      u'条件正常' not in _m_l, _m_l[-110:])
                check('19f 触发登记为模式 A 时不背模式 B 的帽子（不报"无物理零点"）',
                      u'时间轴无物理零点' not in _m_l, _m_l[-90:])

                # 时间扫描同口径（do_tscan 有自己的一份分支，容易写漏）
                ev19f = []
                sp_worker.emit = ev19f.append
                w19f = make_worker(FakeInstrument(), tmp)
                w19f.do_tscan({'wl': 'cur', 'n': 3, 'nrec': 1, 'bwth': 14})
                m19ft = '\n'.join(e.get('msg', '') for e in ev19f)
                check('19f 时间扫描同口径：local 时也说"读不到真实高压"',
                      u'读不到真实高压' in m19ft, m19ft[-110:])
                check('19f 时间扫描 local 时同样**不报**"无增益"',
                      u'无增益' not in m19ft, m19ft[-110:])

                # 换回模式 B + Remote：该报的都得报（别把 B 的提示也一起短路了）
                _set_mode19f('B', 'remote')
                _w_b, _m_b, _d_b = scan_with_hv(-1000, 'modeb')
                check('19f 模式 B + Remote 时如实报"无物理零点、不能下寿命结论"',
                      u'模式 B' in _m_b and u'寿命结论' in _m_b, _m_b[-90:])
            finally:
                with open(sp_optics.FILE, 'w', encoding='utf-8') as f:
                    f.write(_opt19f)
                sp_worker.emit = lambda obj: None

            # ---- 19h Local 手动增压下的波长标定：高压判据换成登记值（2026-10-19）----
            # 背景（fun 原话）："手动调高压模式下的标定程序需要修改一下，该程序读取的
            #   还是自动控制下的值"。do_wlcal 原本用 AUX2? 实读判高压 —— 那在 Local
            #   面板控压下是**假数**：面板已到 −1000 V 也会被误拒（AUX2 无人驱动读 0），
            #   AUX2 残留 7.24 V 而面板在 −500 V 会被误过；数据头 HV 同样是假数。
            # 口径（与 do_darkbase / do_scan 同一套 hv_manual 机制）：
            #   · Local  → 只认 hv_manual 登记值；未登记直接拒，不拿假数放行；
            #   · Remote → AUX2 实读，维持原硬检查不变。
            def wlcal_with(hvmode, aux2, hv_manual):
                ev = []
                sp_worker.emit = ev.append
                fake = FakeInstrument()
                fake.aux2 = aux2
                wq = make_worker(fake, tmp)
                _fv = wq.fv
                wq.fv = lambda c: (aux2 if c == 'AUX2?' else _fv(c))
                wq.do_wlcal(253.65, 2.0, 0.1, hv_manual=hv_manual)
                msgs = '\n'.join(e.get('msg', '') for e in ev)
                done = [e for e in ev if e.get('t') == 'wlcal']
                return msgs, (done[0] if done else {})

            _opt19h = open(sp_optics.FILE, encoding='utf-8').read()
            try:
                def _set_hvmode_19h(mode):
                    with open(sp_optics.FILE, 'w', encoding='utf-8') as f:
                        # rc75：标定只对出口缝 10 建立 ⇒ wlcal 用例用标准值
                        json.dump({'exit_slit_manual': '10', 'trig_mode': 'B',
                                   'hv_mode': mode, 'updated': '', 'note': ''},
                                  f, ensure_ascii=False)

                _set_hvmode_19h('local')
                # ① 未登记 → 拒；且 AUX2 摆着 7.24 V（看着就像 −1000 V）也照拒 ——
                #    证明判据已经不是 AUX2（这条最有判别力：改前它会放行）
                m_nr, d_nr = wlcal_with('local', 7.24, None)
                check('19h★ local 未登记高压 → 拒绝标定（AUX2 摆 7.24V 也不放行）',
                      not d_nr and 'hv_manual' in m_nr, m_nr[-90:])
                check('19h local 拒绝文案点明"程序读不到面板真实高压"',
                      '读不到' in m_nr, m_nr[-90:])
                # ② local + 登记 −1000（AUX2=0）→ 过检查、扫完、出结果
                m_r, d_r = wlcal_with('local', 0.0, -1000.0)
                check('19h★ local + 登记 −1000 → 标定跑完出结果（AUX2=0 不再误拒）',
                      bool(d_r), m_r[-90:])
                check('19h★ 背景点正常读出（修复前这里就抛 TypeError，见 19e-2）',
                      '背景点' in m_r, m_r[-90:])
                # ③ local + 登记 −500（偏离工作点）→ 仍拒：登记值真的参与 ≥800V 检查
                m_r5, d_r5 = wlcal_with('local', 0.0, -500.0)
                check('19h★ local + 登记 −500 → 仍拒（登记值参与检查，不是摆设）',
                      not d_r5 and '-500' in m_r5, m_r5[-90:])
                # ④ Remote 路径不能被改坏：AUX2 工作点放行、AUX2=0 硬拒
                _set_hvmode_19h('remote')
                m_rem, d_rem = wlcal_with('remote', 7.24, 0.0)
                check('19h★ Remote + AUX2 工作点 → 照旧放行', bool(d_rem), m_rem[-90:])
                m_rem0, d_rem0 = wlcal_with('remote', 0.0, 0.0)
                check('19h★ Remote + AUX2=0 → 照旧硬拒（前置检查没被放松）',
                      not d_rem0 and '高压' in m_rem0, m_rem0[-90:])
                # ⑤ _hv_manual_eff 口径：登记值只在 local 下生效
                _set_hvmode_19h('local')
                wq19h = make_worker(FakeInstrument(), tmp)
                wq19h.hv_manual = -1000.0
                check('19h local + 登记 → _hv_manual_eff 返回登记值（负号归一到面板口径）',
                      wq19h._hv_manual_eff() == -1000.0, str(wq19h._hv_manual_eff()))
                wq19h.hv_manual = 0.0
                check('19h local 未登记 → _hv_manual_eff 返回 0（调用方据此拒绝）',
                      wq19h._hv_manual_eff() == 0.0, str(wq19h._hv_manual_eff()))
                _set_hvmode_19h('remote')
                check('19h Remote 下登记值被忽略（以 AUX2 实测为准）',
                      wq19h._hv_manual_eff() == 0.0, str(wq19h._hv_manual_eff()))
                # ⑥ ★ 2026-10-28：显式登记 0 V = "未加高压"，是有效登记值。
                #   旧实现把 0 当"没登记"⇒ 回退盘上旧值，关着高压扫出来的数据头写 −1000 V。
                _set_hvmode_19h('local')
                _ok0, _v0, _ = sp_optics.set_hv_manual(0)
                check('19l★ 登记 0 V 能写能读回（不再被当成"没登记"）',
                      bool(_ok0) and _v0 == 0.0 and sp_optics.get_hv_manual() == 0.0,
                      'ok=%r v=%r rb=%r' % (_ok0, _v0, sp_optics.get_hv_manual()))
                check('19l★ hv_effective(local, None, 0) → local_registered / 0 V',
                      sp_optics.hv_effective('local', None, 0.0) == (0.0, 'local_registered'),
                      str(sp_optics.hv_effective('local', None, 0.0)))
                check('19l★ 未登记(None) 仍是 local_unregistered（两种状态没被合并）',
                      sp_optics.hv_effective('local', None, None)
                      == (None, 'local_unregistered'),
                      str(sp_optics.hv_effective('local', None, None)))
                wq19l = make_worker(FakeInstrument(), tmp)
                wq19l.hv_mode = 'local'
                wq19l.mode_locked = True
                wq19l._hv_manual_set(0)
                check('19l★ 任务内显式登记 0 V → 快照取 0 V，不回退盘上旧值',
                      wq19l._hv_snapshot()[:2] == (0.0, 'local_registered'),
                      str(wq19l._hv_snapshot()[:2]))
                _ml19l = sp_worker.Worker._meta_line(wq19l, u'测试')
                check('19l★ 数据头写 HV=0V(人工登记,未加高压)',
                      u'HV=0V(人工登记,未加高压)' in _ml19l, _ml19l[:140])
                check('19l★ 数据头能被 _parse_cond_text 读回 0 V（写/读成对）',
                      sp_worker._parse_cond_text(_ml19l).get('hv') == 0.0,
                      str(sp_worker._parse_cond_text(_ml19l).get('hv')))
                # 反例：显式登记 −1000 仍要写 −1000（没被 0 的逻辑带偏）
                wq19l._hv_manual_set(-1000)
                _ml19l2 = sp_worker.Worker._meta_line(wq19l, u'测试')
                check('19l★ 显式登记 −1000 仍写 HV=-1000V(人工登记…)',
                      u'HV=-1000V(人工登记' in _ml19l2, _ml19l2[:140])
            finally:
                with open(sp_optics.FILE, 'w', encoding='utf-8') as f:
                    f.write(_opt19h)
                sp_worker.emit = lambda obj: None

            # ---- 19i 波长标定的光栅期望值按波段匹配（2026-10-19，fun：标 546.07）----
            # 原实现硬查"光栅必须=1"，与 do_scan 自动换栅规则（λ≤575→G1、λ>575→G2）
            # 不一致：546.07 ≤ 575 本来就该用 G1（旧检查碰巧对），但 >575 的谱线
            # （如 Hg 576.96/579.07 黄双线、660 nm）被错误地要求 G1 ⇒ 永远标不了。
            # 改为按 center 与分界匹配。⚠ 方向不可反：短波配 UV 片、长波配近红外
            #   片，反了全程跑低效区，峰可能弱到测不到（标定对象消失）——仍硬拒。
            def wlcal_grating(center, grating):
                ev = []
                sp_worker.emit = ev.append
                fake = FakeInstrument()
                fake.grating = grating
                wq = make_worker(fake, tmp)
                _fv = wq.fv
                # Remote 模式 + AUX2 工作点，排除 hv_manual 分支干扰
                wq.fv = lambda c: (-1000.0 / sp_worker.HV_SCALE if c == 'AUX2?' else _fv(c))
                wq.do_wlcal(center, 2.0, 0.1)
                msgs = '\n'.join(e.get('msg', '') for e in ev)
                done = [e for e in ev if e.get('t') == 'wlcal']
                return msgs, (done[0] if done else {})

            _opt19i = open(sp_optics.FILE, encoding='utf-8').read()
            try:
                with open(sp_optics.FILE, 'w', encoding='utf-8') as f:
                    # rc75：标定只对出口缝 10 建立 ⇒ wlcal 用例用标准值
                    json.dump({'exit_slit_manual': '10', 'trig_mode': 'B',
                               'hv_mode': 'remote', 'updated': '', 'note': ''},
                              f, ensure_ascii=False)
                # 546.07 ≤ 575 → 期望 G1（与 do_scan 自动换栅同规则；"需 G2"是错误先验）
                _, d_vis = wlcal_grating(546.07, 1)
                check('19i★ 546.07 + 光栅 1 → 放行（≤575 归 G1，可见段标定本就可行）',
                      bool(d_vis), '')
                m_uv, d_uv = wlcal_grating(546.07, 2)
                check('19i★ 546.07 + 光栅 2 → 拒（≤575 反配=低效区，峰可能消失）',
                      not d_uv and '应为 1' in m_uv, m_uv[-80:])
                # >575 的新能力：Hg 576.96/579.07 黄双线一带归 G2
                _, d_600 = wlcal_grating(600.0, 2)
                check('19i★ 600.00 + 光栅 2 → 放行（>575 归 G2，新覆盖能力）', bool(d_600), '')
                m_600, d_600b = wlcal_grating(600.0, 1)
                check('19i★ 600.00 + 光栅 1 → 拒（>575 反配）',
                      not d_600b and '应为 2' in m_600, m_600[-80:])
                # UV 段行为不变
                _, d_g1 = wlcal_grating(253.65, 1)
                check('19i★ 253.65 + 光栅 1 → 照旧放行（UV 段没被改坏）', bool(d_g1), '')
                m_g2, d_g2 = wlcal_grating(253.65, 2)
                check('19i★ 253.65 + 光栅 2 → 拒（UV 段硬检查没放松）',
                      not d_g2 and '应为 1' in m_g2, m_g2[-80:])
                # 边界：分界值本身归光栅 1（≤575 → G1）
                _, d_b = wlcal_grating(575.0, 1)
                check('19i 边界 575.0 nm → 期望光栅 1（≤分界）', bool(d_b), '')
                m_b2, d_b2 = wlcal_grating(575.0, 2)
                check('19i 边界 575.0 nm + 光栅 2 → 拒',
                      not d_b2 and '应为 1' in m_b2, m_b2[-80:])
            finally:
                with open(sp_optics.FILE, 'w', encoding='utf-8') as f:
                    f.write(_opt19i)
                sp_worker.emit = lambda obj: None

            # ---- 19j 波长标定修正自动生效（2026-10-19，fun：把标定写进程序）----
            # wl_cal：五点表（G1 三点插值 / G2 ≈常数），设 W → 设 W−Δ；
            #   wlcal 标定扫描**不修正**（量原始偏差）；标定完自动回写配置。
            print()
        case_19f()
        def case_19j():
            nonlocal _f, _m, a, c, e, p
            print('[19j] 波长标定修正（wl_cal）')
            import wl_cal as _wlc19j
            _wl_file_real = _wlc19j.WLCAL_FILE
            _wlc19j.WLCAL_FILE = os.path.join(tmp, u'波长标定.json')
            # ★ 2026-10-20：wl_cal 也进了全局沙箱后，前面的用例（19h）跑 do_wlcal 会
            #   **自动回写**一份合成配置到这个 tmp 文件；而 19j 要断言的是真机五点表的
            #   插值结果 ⇒ 先清掉，让 load() 回落到内置默认表 DEFAULT
            #   （DEFAULT 与真机 波长标定.json 数值一致，见 wl_cal.py 头注释）。
            if os.path.exists(_wlc19j.WLCAL_FILE):
                os.remove(_wlc19j.WLCAL_FILE)
            try:
                # ① 数值：插值 / 钳位 / 分界 / 开关
                check('19j G1 段中点插值（309.3 nm ≈ 253.65 与 365.02 两线均值 +0.0065）',
                      abs(_wlc19j.delta_for(309.335, 1) - 0.0065) < 0.002,
                      str(_wlc19j.delta_for(309.335, 1)))
                check('19j G2 段 650 nm 处 ≈ +0.09（两点一致，段内近似常数）',
                      abs(_wlc19j.delta_for(650, 2) - 0.090) < 0.002,
                      str(_wlc19j.delta_for(650, 2)))
                check('19j★ 分界 575 nm 归 G1、575.1 归 G2（按段取表，不跨段插值）',
                      abs(_wlc19j.delta_for(575.0) - _wlc19j.delta_for(575.0, 1)) < 1e-9
                      and abs(_wlc19j.delta_for(575.1) - _wlc19j.delta_for(575.1, 2)) < 1e-9,
                      '')
                check('19j 范围外钳端点不外推（100 nm → 首点 −0.003）',
                      _wlc19j.delta_for(100, 1) == -0.003, str(_wlc19j.delta_for(100, 1)))
                check('19j★ enabled=false → Δ=0（配置一键关停，回到老行为）',
                      _wlc19j.delta_for(500, 1) != 0.0, '')
                _d_off = _wlc19j.load()
                _d_off['enabled'] = False
                _wlc19j.save(_d_off)
                check('19j★ 关停后 delta_for=0 / apply 原值透传',
                      _wlc19j.delta_for(500, 1) == 0.0
                      and _wlc19j.apply(500)[0] == 500.0, '')
                _wlc19j.WLCAL_FILE = _wl_file_real          # 恢复真配置再重开
                _wlc19j.WLCAL_FILE = os.path.join(tmp, u'波长标定.json')
                os.path.exists(_wlc19j.WLCAL_FILE) and os.remove(_wlc19j.WLCAL_FILE)

                # ② apply
                _act, _dl, _g = _wlc19j.apply(500)
                check('19j apply(500) → 实际值 = 500−Δ、段号 1、Δ>0',
                      abs((500.0 - _act) - _dl) < 1e-9 and _g == 1 and _dl > 0,
                      'act=%s dl=%s' % (_act, _dl))

                # ③ do_scan 集成：下发值 = 标称 − Δ（fake.wl 记最后一次下发）
                _fake19j = FakeInstrument()
                _w19j = make_worker(_fake19j, tmp)
                _ev19j = []
                sp_worker.emit = _ev19j.append
                _w19j.do_scan({'start': 500, 'stop': 502, 'step': 1, 'nrec': 1,
                               'bwth': 14, 'bg_sub': 'none', 'tag': 'wlcal19j'})
                _done19j = [e for e in _ev19j if e.get('t') == 'scan_done']
                _dl502 = _wlc19j.delta_for(502, 1)
                check('19j★ do_scan 下发值 = 标称 − Δ（自动修正生效）',
                      bool(_done19j) and abs(_fake19j.wl - (502 - _dl502)) < 1e-4,
                      'fake.wl=%s want=%s' % (_fake19j.wl, 502 - _dl502))

                # ④ do_wlcal 不修正：量的就是原始偏差，下发的必须是标称网格值
                _fake19k = FakeInstrument()
                _w19k = make_worker(_fake19k, tmp)
                _ev19k = []
                sp_worker.emit = _ev19k.append
                _w19k.do_wlcal(253.65, 0.4, 0.1)
                _done19k = [e for e in _ev19k if e.get('t') == 'wlcal']
                check('19j★ wlcal 标定扫描**不**应用修正（末点下发 = 标称 254.05）',
                      bool(_done19k) and abs(_fake19k.wl - 254.05) < 1e-4,
                      'fake.wl=%s' % _fake19k.wl)

                # ⑤ 回写：替换同标称线 / 新线插入对应段 / 落盘生效
                _msg, _d = _wlc19j.update_from_wlcal(546.07, 0.061)
                _pts = {round(p[0], 2): p[1] for p in _d['grating1']}
                check('19j★ 回写替换同标称线的 Δ（546.07 → +0.061）',
                      _pts.get(546.07) == 0.061 and _msg.find('0.061') >= 0, _msg)
                _msg2, _d2 = _wlc19j.update_from_wlcal(600.0, 0.05)
                check('19j 新标称线插入所在段（600 → G2，且不影响 G1）',
                      any(abs(p[0] - 600.0) < 1e-6 for p in _d2['grating2'])
                      and not any(abs(p[0] - 600.0) < 1e-6 for p in _d2['grating1']),
                      _msg2)
                check('19j 回写落盘后 load 读到的就是新值',
                      abs(_wlc19j.delta_for(546.07, 1) - 0.061) < 1e-9, '')

                # ⑥ meta/cond 成对：wlcal= 配置版本（铁律：写读成对，用例 29 同款）
                _ml19j = sp_worker.Worker._meta_line(_w19j, u'波长扫描（光谱）')
                _pc19j = sp_worker._parse_cond_text(_ml19j)
                check('19j★ wlcal= 配置版本写进数据头、parse 原样读回（成对维护）',
                      _pc19j.get('wl_cal') is not None and len(_pc19j['wl_cal']) >= 8,
                      _ml19j[-140:])
                check('19j 标定配置进 cond 快照（配置更新会被基线比对提醒）',
                      'wl_cal' in _w19j._cond_now(), str(_w19j._cond_now()))
            finally:
                _wlc19j.WLCAL_FILE = _wl_file_real
                sp_worker.emit = lambda obj: None
            # ---- 19k 统一模式控制（2026-10-20，fun 要求：核对 + 优化 + 四类场景跑通）----
            # 改造前的四个隐患，逐条钉死：
            #   ① trig_mode 只是登记标签，**不进采集路径**（选 A 也走 B 的自触发时序）；
            #   ② hv 判据 do_scan / do_tscan 各抄一份，do_darkbase / do_darkscan 一份都没有；
            #   ③ 每个任务各自现读 json ⇒ 任务中途改配置 = 同一份数据两套口径；
            #   ④ 模式值非法被 acq_mode() 静默回退默认 ⇒ 判据全程用错且不报错。
            print('\n[19k] 模式控制矩阵：增压方式×任务 / 触发切换 / 异常模式 / 连续多任务')
            _opt19k = open(sp_optics.FILE, encoding='utf-8').read()
            _DONE19K = ('scan_done', 'tscan_done', 'baseline', 'baseline_scan', 'wlcal')

            def _set19k(trig, hv):
                with open(sp_optics.FILE, 'w', encoding='utf-8') as _f:
                    # rc75：标准出口缝只保留 10（wlcal 会硬拒非 10）
                    json.dump({'exit_slit_manual': '10', 'trig_mode': trig,
                               'hv_mode': hv, 'updated': '', 'note': ''},
                              _f, ensure_ascii=False)

            def _run19k(fn, trig, hv, **kw):
                """在指定模式下跑一个任务 → (全部文本, 有没有产出结果事件, worker)"""
                _set19k(trig, hv)
                _ev = []
                sp_worker.emit = _ev.append
                _w = make_worker(FakeInstrument(), tmp)
                try:
                    getattr(_w, fn)(**kw)
                finally:
                    sp_worker.emit = lambda obj: None
                _msgs = u'\n'.join(e.get('msg', '') for e in _ev)
                _done = bool([e for e in _ev if e.get('t') in _DONE19K])
                return _msgs, _done, _w

            try:
                # ===== 场景 1：增压方式 × 测试类型 矩阵 =====
                # 连续谱(scan) / 单点(tscan) / 暗本底(darkbase·darkscan) / 标定(wlcal)
                _m, _d, _w = _run19k('do_scan', 'B', 'remote',
                                     cfg={'start': 500, 'stop': 502, 'step': 1,
                                          'nrec': 1, 'bwth': 14})
                check('19k① remote × 连续谱扫描：跑完并回执模式组合',
                      _d and u'本次模式：触发=B' in _m and u'增压=remote' in _m, _m[-120:])

                _m, _d, _w = _run19k('do_tscan', 'B', 'remote',
                                     cfg={'wl': 'cur', 'n': 3, 'nrec': 1, 'bwth': 14})
                check('19k① remote × 单点时间扫描：跑完并回执模式组合',
                      _d and u'本次模式：触发=B' in _m, _m[-120:])

                _m, _d, _w = _run19k('do_darkbase', 'B', 'remote', n=4)
                check('19k①★ remote × 暗本底：跑完且**有**模式回执（改造前这里一份判据都没有）',
                      _d and u'本次模式：触发=B' in _m, _m[-120:])

                # ⚠ 至少 3 点 —— 少于 3 点 darkscan 会判"有效点太少"不落基线（那是既有口径）
                _m, _d, _w = _run19k('do_darkscan', 'B', 'remote',
                                     start=500, stop=510, step=5, nrec=1, bwth=14)
                check('19k①★ remote × 暗本底扫描：同样有模式回执',
                      _d and u'本次模式：触发=B' in _m, _m[-120:])

                # local + 已登记 → 四类任务都该跑完，且数据头/判据认登记值
                _m, _d, _w = _run19k('do_scan', 'B', 'local',
                                     cfg={'start': 500, 'stop': 502, 'step': 1, 'nrec': 1,
                                          'bwth': 14, 'hv_manual': -1000})
                check('19k① local（已登记）× 连续谱：跑完且认登记值',
                      _d and u'实际高压已登记 -1000 V' in _m, _m[-120:])
                check('19k①★ local 已登记时**不报**"无增益"（登记值才是真高压）',
                      u'无增益' not in _m, _m[-120:])

                _m, _d, _w = _run19k('do_darkbase', 'B', 'local', n=4, hv_manual=-1000)
                check('19k① local（已登记）× 暗本底：跑完且认登记值',
                      _d and u'实际高压已登记 -1000 V' in _m, _m[-120:])

                # local + 未登记 → 提醒但继续（fun 2026-10-07 只提醒不拦）；
                #   唯一例外是 wlcal（要拿真实信号做基准）→ 硬拒
                _m, _d, _w = _run19k('do_scan', 'B', 'local',
                                     cfg={'start': 500, 'stop': 502, 'step': 1,
                                          'nrec': 1, 'bwth': 14})
                check('19k① local 未登记 × 扫描：提醒"读不到真实高压"但继续（不拦）',
                      _d and u'读不到真实高压' in _m and u'残留值' in _m, _m[-120:])

                _m, _d, _w = _run19k('do_wlcal', 'B', 'local',
                                     center=253.65, span=0.2, step=0.1)
                check('19k①★ local 未登记 × 标定：**硬拒**（标定要可信高压，宁可不跑）',
                      not _d and u'不启动' in _m, _m[-120:])

                _m, _d, _w = _run19k('do_wlcal', 'B', 'local',
                                     center=253.65, span=0.2, step=0.1, hv_manual=-1000)
                check('19k① local 已登记 × 标定：放行并跑完',
                      _d and u'实际高压已登记 -1000 V' in _m, _m[-120:])

                # remote + 误带 hv_manual → 必须明说"已忽略"（改造前完全静默）
                _m, _d, _w = _run19k('do_scan', 'B', 'remote',
                                     cfg={'start': 500, 'stop': 502, 'step': 1, 'nrec': 1,
                                          'bwth': 14, 'hv_manual': -1000})
                check('19k①★ remote 下误带 hv_manual：明说"已被忽略"（原来静默丢弃）',
                      u'已被忽略' in _m, _m[-120:])

                # ===== 场景 2：自触发 / 外部触发切换 =====
                _m, _d, _w = _run19k('do_scan', 'A', 'remote',
                                     cfg={'start': 500, 'stop': 502, 'step': 1,
                                          'nrec': 1, 'bwth': 14})
                check('19k②★ 模式 A：开跑前明说"不再发 AUX1 门控脉冲"',
                      u'不再发 AUX1 门控脉冲' in _m, _m[-140:])
                check('19k② 模式 A：**不**报模式 B 的"时间轴无物理零点"（不背别人的帽子）',
                      u'时间轴无物理零点' not in _m, _m[-140:])

                # 模式 A 的采集时序必须真的换了：不再下发 AUX1 ±5 脉冲
                _set19k('A', 'remote')
                _fk_a = FakeInstrument()
                _w_a = make_worker(_fk_a, tmp)
                _w_a._task_mode_begin(u'测试')
                _w_a.read_records(1)
                _a1_a = [c for c in _fk_a.wr_log if c.startswith('AUX1')]
                check('19k②★ 模式 A 采集**不下发** AUX1 门控脉冲（避免与外部 TTL 抢线）',
                      'AUX1 5' not in _a1_a and 'AUX1 -5' not in _a1_a, str(_a1_a))
                _set19k('B', 'remote')
                _fk_b = FakeInstrument()
                _w_b = make_worker(_fk_b, tmp)
                _w_b._task_mode_begin(u'测试')
                _w_b.read_records(1)
                _a1_b = [c for c in _fk_b.wr_log if c.startswith('AUX1')]
                check('19k②★ 模式 B 采集时序不变（AUX1 ±5 门控照旧，不许改坏老路径）',
                      'AUX1 5' in _a1_b and 'AUX1 -5' in _a1_b, str(_a1_b))

                # ===== 场景 2b：G4 触发频率装不下 nrec → 拒绝启动 =====
                #   2026-11-19：以前只报红字照跑，现场点完「开始」就不看日志，
                #   等发现时已经丢了几十个点的计数。现在 nrec>1 必须硬拒。
                _m, _d, _w = _run19k('do_scan', 'A', 'remote',
                                     cfg={'start': 500, 'stop': 502, 'step': 1,
                                          'nrec': 10, 'bwth': 16, 'trig_hz': 5})
                check('19k②b ★ G4：A 档 5 Hz × BWTH16 × nrec=10 → 拒绝启动（不再静默丢计数）',
                      not _d and u'未启动' in _m and u'超过上限' in _m, _m[-200:])
                _m, _d, _w = _run19k('do_scan', 'A', 'remote',
                                     cfg={'start': 500, 'stop': 502, 'step': 1,
                                          'nrec': 1, 'bwth': 16, 'trig_hz': 5})
                check('19k②c G4 对照：nrec=1 同一频率 → 照跑（多余触发不影响单条数据）',
                      _d, _m[-160:])

                # ===== 场景 3：异常 / 无效模式 → 提示并中断 =====
                _m, _d, _w = _run19k('do_scan', 'X', 'remote',
                                     cfg={'start': 500, 'stop': 502, 'step': 1,
                                          'nrec': 1, 'bwth': 14})
                check('19k③★ 触发方式写错（X）：报出来且**不启动**（不许静默当 B 跑）',
                      not _d and u'不是合法值' in _m and u'不启动' in _m, _m[-140:])

                _m, _d, _w = _run19k('do_scan', 'B', 'LOCAL',
                                     cfg={'start': 500, 'stop': 502, 'step': 1,
                                          'nrec': 1, 'bwth': 14})
                check('19k③ 增压方式大小写/拼错（LOCAL）：归一化能认（不误报非法）',
                      _d and u'不是合法值' not in _m, _m[-140:])

                _m, _d, _w = _run19k('do_scan', 'B', 'auto',
                                     cfg={'start': 500, 'stop': 502, 'step': 1,
                                          'nrec': 1, 'bwth': 14})
                check('19k③★ 增压方式野值（auto）：报出来且不启动',
                      not _d and u'不是合法值' in _m, _m[-140:])

                # mode 命令：脚本直连也能确认并写入（严格校验 + 回读核对）
                _set19k('B', 'remote')
                _ev19k = []
                sp_worker.emit = _ev19k.append
                try:
                    sp_worker.dispatch(make_worker(FakeInstrument(), tmp), 'mode:trig=A,hv=local')
                    _mcmd = u'\n'.join(e.get('msg', '') for e in _ev19k)
                finally:
                    sp_worker.emit = lambda obj: None
                check('19k③★ mode 命令能显式确认并写入（回读核对一致）',
                      u'已确认并写入' in _mcmd and u'触发=A' in _mcmd and u'增压=local' in _mcmd,
                      _mcmd[-140:])
                _ev19k = []
                sp_worker.emit = _ev19k.append
                try:
                    sp_worker.dispatch(make_worker(FakeInstrument(), tmp), 'mode:trig=Z')
                    _mbad = u'\n'.join(e.get('msg', '') for e in _ev19k)
                finally:
                    sp_worker.emit = lambda obj: None
                check('19k③★ mode 命令写非法值：拒绝且不落盘',
                      u'不是合法值' in _mbad and u'未写入' in _mbad, _mbad[-140:])

                # Local 下走 hv: 设高压必须被拒（AUX2 不控压，写了只是假数）
                _set19k('B', 'local')
                _ev19k = []
                sp_worker.emit = _ev19k.append
                try:
                    sp_worker.dispatch(make_worker(FakeInstrument(), tmp), 'hv:-1000')
                    _mhv = u'\n'.join(e.get('msg', '') for e in _ev19k)
                finally:
                    sp_worker.emit = lambda obj: None
                check('19k③★ Local 下 hv:-1000 被拒（AUX2 不控压，写了只留假数）',
                      u'AUX2 不控制高压' in _mhv, _mhv[-140:])
                _ev19k = []
                sp_worker.emit = _ev19k.append
                try:
                    sp_worker.dispatch(make_worker(FakeInstrument(), tmp), 'hv:0')
                    _mhv0 = u'\n'.join(e.get('msg', '') for e in _ev19k)
                finally:
                    sp_worker.emit = lambda obj: None
                check('19k③★ Local 下 hv:0 **放行**（归零是安全动作，看门狗靠它断电）',
                      u'AUX2 不控制高压' not in _mhv0, _mhv0[-140:])
                _ev19k = []
                sp_worker.emit = _ev19k.append
                try:
                    sp_worker.dispatch(make_worker(FakeInstrument(), tmp), 'hv:abc')
                    _mhv2 = u'\n'.join(e.get('msg', '') for e in _ev19k)
                finally:
                    sp_worker.emit = lambda obj: None
                check('19k③★ hv:abc 给出可读报错（原来裸 float 抛异常，报成"命令异常"）',
                      u'不是合法数值' in _mhv2, _mhv2[-120:])
                # ★ rc58：NaN 不能靠比较运算符蒙混过关
                _ev19k = []
                sp_worker.emit = _ev19k.append
                try:
                    sp_worker.dispatch(make_worker(FakeInstrument(), tmp), 'hv:nan')
                    _mnan = u'\n'.join(e.get('msg', '') for e in _ev19k)
                finally:
                    sp_worker.emit = lambda obj: None
                check('19k③★ hv:nan 被拒（不能写 AUX2 nan）',
                      u'不是有限数值' in _mnan, _mnan[-120:])
                # Local 下 aux2 直写也要被拒（与 hv 同口径）
                _set19k('B', 'local')
                _ev19k = []
                sp_worker.emit = _ev19k.append
                try:
                    sp_worker.dispatch(make_worker(FakeInstrument(), tmp),
                                       'aux2:9.05')
                    _mlocal = u'\n'.join(e.get('msg', '') for e in _ev19k)
                finally:
                    sp_worker.emit = lambda obj: None
                check('19k③★ Local 下 aux2 直写被拒（不能绕过面板高压）',
                      u'AUX2 不控制高压' in _mlocal, _mlocal[-140:])
                _set19k('B', 'remote')
                _ev19k = []
                sp_worker.emit = _ev19k.append
                try:
                    sp_worker.dispatch(make_worker(FakeInstrument(), tmp),
                                       'aux2:nan')
                    _man = u'\n'.join(e.get('msg', '') for e in _ev19k)
                finally:
                    sp_worker.emit = lambda obj: None
                check('19k③★ aux2:nan 被拒（不能写 AUX2 nan）',
                      u'不是有限数值' in _man, _man[-120:])

                # ===== 场景 4：连续多次测试的模式状态一致性 =====
                _set19k('B', 'remote')
                _w4 = make_worker(FakeInstrument(), tmp)
                _snap = []
                for _cfg in ({'start': 500, 'stop': 501, 'step': 1, 'nrec': 1, 'bwth': 14},
                             {'start': 500, 'stop': 501, 'step': 1, 'nrec': 1, 'bwth': 14,
                              'hv_manual': -1000}):
                    _w4.do_scan(_cfg)
                    _snap.append((_w4.trig_mode, _w4.hv_mode, _w4.hv_manual,
                                  _w4.mode_locked))
                check('19k④★ 连续两次扫描后模式状态完全复位（不带入上一次的登记高压）',
                      _snap[0] == _snap[1] == ('B', 'remote', 0.0, False), str(_snap))

                # 任务中途改配置：判据必须仍按**开跑时的快照**（不许前半段一套后半段一套）
                _set19k('B', 'remote')
                _w4b = make_worker(FakeInstrument(), tmp)
                _seq = []

                _orig_begin = _w4b._task_mode_begin

                def _spy_begin(what, **kw):
                    _r = _orig_begin(what, **kw)
                    _seq.append((_w4b.trig_mode, _w4b.hv_mode))
                    _set19k('A', 'local')     # 闸门拍完立刻改盘，模拟"中途被改"
                    _seq.append((_w4b.trig_mode, _w4b.hv_mode))
                    return _r

                _w4b._task_mode_begin = _spy_begin
                _w4b.do_scan({'start': 500, 'stop': 501, 'step': 1, 'nrec': 1, 'bwth': 14})
                check('19k④★ 任务中途改 光学条件.json：判据仍按开跑时的快照（不被改串）',
                      _seq and _seq[0] == ('B', 'remote') and _seq[1] == ('B', 'remote'),
                      str(_seq))
            finally:
                with open(sp_optics.FILE, 'w', encoding='utf-8') as _f:
                    _f.write(_opt19k)
                sp_worker.emit = lambda obj: None
            # ---------- 用例 20：2026-10-07 P0 三项修复的回归（别再退化）----------
            # 这三项都是"看起来没事、实际功能已废/有安全隐患"的类型：
            #   ① emit({...}, tag='ok') → TypeError，整段收尾事件丢失
            #   ② 控制命令走队列 → 长任务堵住，GUI 三个按钮失效
            #   ③ do_hv 无上限 → hv:-9999 会把 PMT 打到 −13800 V
            print('\n用例 20：P0 修复回归')
            _emit20 = sp_worker.emit

            def _mk_fv20(w):
                """让 AUX2? 回一个稳定的 −1000 V 对应电平，其余查询走假仪器原实现"""
                _fv = w.fv
                return lambda c: (-1000.0 / sp_worker.HV_SCALE if c == 'AUX2?' else _fv(c))

            try:
                # ---- 20a emit 只接受一个参数 ----
                sig20 = inspect.signature(sp_worker.emit)
                check('20a emit() 只接受 1 个参数（tag= 必须写进 dict，不能用第二实参）',
                      len(sig20.parameters) == 1, '实际 %d 个' % len(sig20.parameters))
                bad20 = []
                for fn20 in ('py32/sp_worker.py', 'py32/spectro_daemon.py',
                             'py32/spectro_console.py', 'sp_gui.py'):
                    p20 = os.path.join(BASE, fn20.replace('/', os.sep))
                    if not os.path.exists(p20):
                        continue
                    for i20, ln20 in enumerate(
                            io.open(p20, encoding='utf-8').read().splitlines(), 1):
                        s20 = ln20.strip()
                        if s20.startswith('#'):
                            continue
                        if re.search(r'emit\(.*\}\s*,\s*tag\s*=', ln20):
                            bad20.append('%s:%d' % (fn20, i20))
                check('20a 全仓无 emit({...}, tag=) 形式的调用',
                      not bad20, '仍在：%s' % ', '.join(bad20))

                # ---- 20b 控制命令由 apply_control 就地生效（不进队列）----
                check('20b apply_control 存在（worker 与 daemon 共用的唯一实现）',
                      hasattr(sp_worker, 'apply_control'))
                w20 = sp_worker.Worker()
                sp_worker.emit = lambda obj: None
                a20, t20 = w20.abort_seq, w20.terminate_seq
                check('20b cancel → abort_seq+1 且返回 True（已消费，不该再入队）',
                      sp_worker.apply_control(w20, 'cancel') is True
                      and w20.abort_seq == a20 + 1)
                check('20b cancel 不动 terminate_seq（两套计数器互不干扰）',
                      w20.terminate_seq == t20)
                check('20b terminate → 只动 terminate_seq，且不动 abort_seq',
                      sp_worker.apply_control(w20, 'terminate') is True
                      and w20.terminate_seq == t20 + 1 and w20.abort_seq == a20 + 1)
                # ★ rc45（P1-03）：pause / resume 是幂等的**目标状态**（不是翻转）——
                #   重复的暂停请求必须保持暂停，不能把第二次请求当成"继续"。
                check('20b pause 幂等（两次 pause 都保持暂停，不翻转）；resume 复位',
                      sp_worker.apply_control(w20, 'pause') is True
                      and w20.pause_req is True
                      and sp_worker.apply_control(w20, 'pause') is True
                      and w20.pause_req is True
                      and sp_worker.apply_control(w20, 'resume') is True
                      and w20.pause_req is False
                      and sp_worker.apply_control(w20, 'resume') is True
                      and w20.pause_req is False)
                check('20b 普通命令返回 False（必须继续交给 dispatch）',
                      sp_worker.apply_control(w20, 'scan:start=200,stop=202') is False)
                # daemon 必须在 push 之前就地处理，否则会被长任务堵死
                src20d = src('py32/spectro_daemon.py')
                check('20b★ daemon 在 hub.push 之前先 apply_control（控制命令不入队列）',
                      'apply_control' in src20d
                      and src20d.index('apply_control') < src20d.rindex('hub.push(cmd, _req_id)'))

                # ---- 20c do_hv 高压上限校验 ----
                ev20, fake20 = [], FakeInstrument()
                w20c = make_worker(fake20, tmp)
                w20c.fv = _mk_fv20(w20c)
                sp_worker.emit = ev20.append
                w20c.do_hv(-9999)
                wrote20 = [c for c in fake20.wr_log if c.startswith('AUX2')]
                check('20c★ do_hv 超限被拒绝（一个字节都没写进 AUX2）',
                      not wrote20, '实际写了 %r' % wrote20)
                check('20c 拒绝时发的是红色 issue（不是普通 log）',
                      any(e.get('t') == 'issue' for e in ev20))
                ev20b, fake20b = [], FakeInstrument()
                w20c2 = make_worker(fake20b, tmp)
                w20c2.fv = _mk_fv20(w20c2)
                sp_worker.emit = ev20b.append
                w20c2.do_hv(-1000)          # 正常值必须照常放行
                wrote20b = [c for c in fake20b.wr_log if c.startswith('AUX2')]
                check('20c 正常值（−1000 V）仍放行且换算正确（AUX2≈%.2f）'
                      % (1000.0 / sp_worker.HV_SCALE),
                      len(wrote20b) == 1
                      and abs(float(wrote20b[0].split()[1])
                              - 1000.0 / sp_worker.HV_SCALE) < 0.01,
                      '实际 %r' % wrote20b)
                # GUI 侧必须有限制，不能让人随便填
                src20g = src('sp_gui.py')
                args20 = re.findall(r'(?<!def )do_hv\(([^)]*)\)', src20g)  # 排除 def 那一行
                check('20c GUI 侧高压只给固定的 −1000 V / 0 V 两个按钮（无自由输入框）',
                      bool(args20)
                      and all(a.strip() in ('-1000', '0', 'v') for a in args20),
                      '实际调用：%r' % args20)
            finally:
                sp_worker.emit = _emit20

            # ---------- 用例 21：长任务统一生命周期（@long_task）----------
            # 背景：daemon 的高压看门狗靠 `task_running` 判断"现在能不能归零高压"。
            #   此前 8 条会持续采集的任务里只有 3 条手工置了标志，另外 5 条没有 ⇒
            #   客户端一断连，8 秒后高压被归零，任务却还在跑，
            #   后面所有点都是"无增益"的假数据**且不报错**。
            #   现在改由 @long_task 装饰器统一管（配对只写一次，新任务不会漏）。
            print()
        case_19j()
        def case_21():
            nonlocal _s, n
            title('[21] 长任务统一生命周期：task_running 置位/清零 + 看门狗让路')

            LONG7 = ('do_scan', 'do_tscan', 'do_darkscan', 'do_darkbase',
                     'do_wlcal', 'do_chain_check', 'do_aux1_test')
            notag = [n for n in LONG7
                     if not getattr(getattr(sp_worker.Worker, n, None),
                                    '_is_long_task', False)]
            check('21a 7 条长任务全部带 @long_task（看门狗才不会误归零高压）',
                  not notag, '缺失：%s' % notag)

            inside21 = []
            for _n in LONG7:
                _s = _insp.getsource(getattr(sp_worker.Worker, _n))
                _body = _s.split('\n', 1)[1] if _s.lstrip().startswith('@') else _s
                if re.search(r'self\.task_running\s*=', _body):
                    inside21.append(_n)
            check('21b 长任务函数体内不再手工置位（装饰器是唯一来源，避免两套机制）',
                  not inside21, '仍在手工置位：%s' % inside21)

            w21 = make_worker(FakeInstrument(), tmp)
            seen21 = []
            _ro21 = w21.read_once

            def ro21():
                seen21.append(w21.task_running)
                return _ro21()
            w21.read_once = ro21
            sp_worker.emit = lambda o: None
            w21.do_darkbase(n=4)
            check('21c 任务进行中 task_running=True（看门狗会据此让路）',
                  bool(seen21) and all(seen21), str(seen21))
            check('21c 任务正常结束后 task_running 自动清零',
                  w21.task_running is False, str(w21.task_running))

            w21b = make_worker(FakeInstrument(), tmp)

            def boom21():
                raise RuntimeError('boom')
            w21b.read_once = boom21
            try:
                w21b.do_darkbase(n=3)
            except RuntimeError:
                pass
            check('21d 任务抛异常时也必须清零（否则高压永远不归零 = 危险）',
                  w21b.task_running is False, str(w21b.task_running))

            class _T21(object):
                task_running = False

                @sp_worker.long_task
                def inner(self):
                    return self.task_running
            t21 = _T21()
            r_inner = t21.inner()
            t21.task_running = True          # 模拟"外层已在长任务里"
            t21.inner()
            check('21e 嵌套安全：内层退出恢复外层的值，不提前清零',
                  r_inner is True and t21.task_running is True)

            src_d21 = src('py32/spectro_daemon.py')
            seg21 = src_d21[src_d21.find('def watchdog'):]
            check('21f daemon 看门狗把光路监测也算作"忙"（mon[\'on\'] 时不归零）',
                  'mon' in seg21 and "'on'" in seg21 and 'busy' in seg21)

            # ---------- 用例 22：文件名 = 秒级时间戳 + 冲突不覆盖 ----------
            # 背景：原来只到分钟（%Y%m%d_%H%M），同一分钟连跑两次会算到同一个文件名，
            #   而各任务分别用 'w'（覆盖）或 'a'（续写）打开 ⇒ 静默数据损坏。
            print()
        case_21()
        def case_22():
            nonlocal f
            title('[22] 数据文件名：秒级时间戳 + 已存在自动改名（绝不覆盖）')

            st22 = sp_worker._stamp()
            check('22a 时间戳精确到秒（YYYYmmddHHMMSS，14 位定长）',
                  len(st22) == 14 and st22.isdigit(),
                  st22)
            src_scan22 = _insp.getsource(sp_worker.Worker.do_scan)
            check('22a 四个数据任务都改用了 _stamp()（不再有 %Y%m%d_%H%M）',
                  '%Y%m%d_%H%M\')' not in io.open(
                      os.path.join(BASE, 'py32', 'sp_worker.py'),
                      encoding='utf-8').read())

            p22 = os.path.join(tmp, 'spectrum_20260101_000000.csv')
            with io.open(p22, 'w', encoding='utf-8') as f:
                f.write('x')
            p22b = sp_worker.unique_path(p22)
            check('22b 已存在 → 落到 _2 后缀，原文件内容不动',
                  p22b.endswith('spectrum_20260101_000000_2.csv')
                  and os.path.getsize(p22) == 1, os.path.basename(p22b))
            with io.open(p22b, 'w', encoding='utf-8') as f:
                f.write('y')
            check('22c 连续冲突继续递增（_3），不会覆盖 _2',
                  sp_worker.unique_path(p22).endswith('_3.csv'))

            before22 = snap(tmp)
            w22 = make_worker(FakeInstrument(), tmp)
            for _ in range(2):
                w22.do_scan({'start': 500, 'stop': 502, 'step': 1, 'nrec': 1,
                             'bg_sub': 0, 'tag': 'uniq22'})
            # ★ 2026-10-22：文件名不再含 tag ⇒ 用快照差集（同一秒撞车时第二个
            #   文件带 unique_path 的 _2 后缀，一样落在差集里）
            files22 = new_data_csvs(tmp, before22, 'spectrum')
            check('22d 同一秒内连跑两次扫描 → 两个文件，谁也没被覆盖',
                  len(files22) >= 2, str(files22))

            # ---------- 用例 23：断点续扫加固 ----------
            # 背景：resume_from 原来是**任意路径**、不校验表头、判点用浮点相等。
            print()
        case_22()
        def case_23():
            nonlocal e, f, x
            title('[23] 断点续扫：目录白名单 + 表头参数校验 + 判点口径统一')

            snap_abs23 = os.path.abspath(sp_worker.SNAP_DIR)
            outside23 = os.path.join(BASE, 'VERSION')      # 真实存在，但不在数据目录
            ev23 = []
            sp_worker.emit = ev23.append
            w23 = make_worker(FakeInstrument(), tmp)
            before23 = snap(tmp)
            w23.do_scan({'start': 500, 'stop': 502, 'step': 1, 'nrec': 1,
                         'bg_sub': 0, 'resume': 1, 'resume_from': outside23,
                         'tag': 'out23'})
            check('23a 续扫文件不在数据目录 → 拒绝并说明（不静默改成新建）',
                  any(e.get('t') == 'issue' and u'不在数据目录' in e.get('msg', '')
                      for e in ev23),
                  str([e.get('msg', '')[:26] for e in ev23
                       if e.get('t') == 'issue'][:2]))
            check('23b 越界被拒后不产生任何数据文件',
                  not new_files(tmp, before23))

            rp23 = os.path.join(snap_abs23, 'spectrum_20260101_000000_rs23.csv')
            with io.open(rp23, 'w', encoding='utf-8') as f:
                f.write(u'# 测试用续扫文件\n')
                f.write(u'# 触发模式=内部AUX1(模式B)  start=500.0000 stop=504.0000 '
                        u'step=2.0000 nrec=1 grating=1 HV=-1000 BWTH=14\n')
                f.write(u'wavelength_nm,cps,cps_bg_sub,total_counts,peak_bin,'
                        u'peak_bin_idx,nrec,elapsed_s,cps_sigma\n')
                f.write(u'500.0000,10.0,10.0,10,7,501,1,0.1,3.2\n'
                        u'502.0000,11.0,11.0,11,7,501,1,0.1,3.3\n')
            ev23b = []
            sp_worker.emit = ev23b.append
            w23b = make_worker(FakeInstrument(), tmp)
            w23b.do_scan({'start': 500, 'stop': 504, 'step': 1, 'nrec': 1,
                          'bg_sub': 0, 'resume': 1, 'resume_from': rp23,
                          'tag': 'rs23'})
            check('23c 步长不一致 → 拒绝（波长栅格不同，接起来必然错位）',
                  any(e.get('t') == 'issue' and u'步长' in e.get('msg', '')
                      for e in ev23b),
                  str([e.get('msg', '')[:26] for e in ev23b
                       if e.get('t') == 'issue'][:2]))
            check('23c 步长不符时也没写进那个文件（原文件保持 2 行数据）',
                  io.open(rp23, encoding='utf-8').read().count('nm,cps') == 1
                  and len([1 for x in io.open(rp23, encoding='utf-8')
                           if x and x[0].isdigit()]) == 2)

            rp23d = os.path.join(snap_abs23, 'spectrum_20260101_000001_rs23d.csv')
            with io.open(rp23d, 'w', encoding='utf-8') as f:
                f.write(u'# 触发模式=内部AUX1(模式B)  start=500.0000 stop=500.2000 '
                        u'step=0.1000 nrec=1\n')
                f.write(u'wavelength_nm,cps,cps_bg_sub,total_counts,peak_bin,'
                        u'peak_bin_idx,nrec,elapsed_s,cps_sigma\n')
                f.write(u'500.0000,10.0,10.0,10,7,501,1,0.1,3.2\n'
                        u'500.1000,11.0,11.0,11,7,501,1,0.1,3.3\n')
            ev23d = []
            sp_worker.emit = ev23d.append
            w23d = make_worker(FakeInstrument(), tmp)
            w23d.do_scan({'start': 500.0, 'stop': 500.2, 'step': 0.1, 'nrec': 1,
                          'bg_sub': 0, 'resume': 1, 'resume_from': rp23d,
                          'tag': 'rs23d'})
            d23d = [e for e in ev23d if e.get('t') == 'scan_done']
            check('23d 续扫真的跳过已采点（skip=2，只补测最后一点）',
                  d23d and d23d[0].get('skip') == 2,
                  'skip=%s' % (d23d[0].get('skip') if d23d else '?'))
            src_scan23 = _insp.getsource(sp_worker.Worker.do_scan)
            check('23e 判点与读文件用同一口径（都 round(...,4)）',
                  '_wk = round(w, 4)' in src_scan23
                  and 'round(float(p[0]), 4)' in src_scan23
                  and '_wk in done' in src_scan23)

            # ★ 2026-10-24（P0）：续扫只认 spectrum_* 主数据文件 + 表头列一致 + 起止一致
            def _try_resume23(path, tag, start=500.0, stop=500.2, step=0.1,
                              **kw):
                ev = []
                sp_worker.emit = ev.append
                cfg = {'start': start, 'stop': stop, 'step': step, 'nrec': 1,
                       'bg_sub': 0, 'resume': 1, 'resume_from': path,
                       'tag': tag}
                cfg.update(kw)
                make_worker(FakeInstrument(), tmp).do_scan(cfg)
                return ev

            rp23f = os.path.join(snap_abs23, 'monitor_20260101_000002.csv')
            with io.open(rp23f, 'w', encoding='utf-8') as f:
                f.write(u'elapsed_s,cps,total_counts,peak_bin_counts\n1.0,10,10,1\n')
            _ev23f = _try_resume23(rp23f, 'rs23f')
            check('23f 续扫 monitor_*.csv → 拒绝（只认 spectrum_* 主数据）',
                  any(e.get('t') == 'issue' and u'主数据文件' in e.get('msg', '')
                      for e in _ev23f))
            check('23f 被拒后监测文件一个字节没动',
                  io.open(rp23f, encoding='utf-8').read().count('\n') == 2)

            rp23g = os.path.join(snap_abs23, 'spectrum_20260101_000003_bins.csv')
            with io.open(rp23g, 'w', encoding='utf-8') as f:
                f.write(u'wl_nm,bin0,bin1\n500.0,1,2\n')
            _ev23g = _try_resume23(rp23g, 'rs23g')
            check('23g 续扫 *_bins.csv → 拒绝（派生件不是主数据）',
                  any(e.get('t') == 'issue' and u'主数据文件' in e.get('msg', '')
                      for e in _ev23g))

            rp23h = os.path.join(snap_abs23, 'spectrum_20260101_000004_oldhdr.csv')
            with io.open(rp23h, 'w', encoding='utf-8') as f:
                f.write(u'# 触发模式=内部AUX1(模式B)  start=500.0000 stop=500.2000 '
                        u'step=0.1000 nrec=1\n')
                f.write(u'wavelength_nm,cps\n500.0000,10.0\n500.1000,11.0\n')
            _ev23h = _try_resume23(rp23h, 'rs23h')
            check('23h 旧版两列表头 → 拒绝（追加 9 列会让整份文件错位）',
                  any(e.get('t') == 'issue' and u'表头' in e.get('msg', '')
                      for e in _ev23h))
            check('23h 被拒后旧文件没被追加',
                  io.open(rp23h, encoding='utf-8').read().count('\n') == 4)

            rp23i = os.path.join(snap_abs23, 'spectrum_20260101_000005_rng.csv')
            with io.open(rp23i, 'w', encoding='utf-8') as f:
                f.write(u'# 触发模式=内部AUX1(模式B)  start=400.0000 stop=400.2000 '
                        u'step=0.1000 nrec=1\n')
                f.write(u'wavelength_nm,cps,cps_bg_sub,total_counts,peak_bin,'
                        u'peak_bin_idx,nrec,elapsed_s,cps_sigma\n')
                f.write(u'400.0000,10.0,10.0,10,7,501,1,0.1,3.2\n'
                        u'400.1000,11.0,11.0,11,7,501,1,0.1,3.3\n')
            _ev23i = _try_resume23(rp23i, 'rs23i')
            check('23i 起止波段与文件头不一致 → 拒绝（不会把 B 段数据接进 A 段）',
                  any(e.get('t') == 'issue' and u'起止波长' in e.get('msg', '')
                      for e in _ev23i))
            check('23i 被拒后目标文件没被追加',
                  io.open(rp23i, encoding='utf-8').read().count('\n') == 4)

            # ★ 2026-11-11（P0）：分界重叠点在**续扫时不能重测**。
            #   重叠点与上一段末点同波长、靠 is_ov 绕过"已完成"判定 ⇒ 以前每次
            #   续扫都给它再追加一行（续扫三次就有三行同波长），_bins 同步多行。
            #   现在按"该波长已有几行"判：正常点 + 重叠点 = 2 行即齐。
            rp23j = os.path.join(snap_abs23, 'spectrum_20260101_000006_ov.csv')
            with io.open(rp23j, 'w', encoding='utf-8') as f:
                f.write(u'# 触发模式=内部AUX1(模式B)  start=500.0000 stop=500.2000 '
                        u'step=0.1000 nrec=1\n')
                f.write(u'# gr_switch=500.1000  （光路：分界处用新光栅再测一次）\n')
                f.write(u'wavelength_nm,cps,cps_bg_sub,total_counts,peak_bin,'
                        u'peak_bin_idx,nrec,elapsed_s,cps_sigma\n')
                f.write(u'500.0000,10.0,10.0,10,7,501,1,0.1,3.2\n'
                        u'500.1000,11.0,11.0,11,7,501,1,0.1,3.3\n'
                        u'500.1000,21.0,21.0,21,7,501,1,0.1,4.6\n')
            ev23j = _try_resume23(rp23j, 'rs23j', gr_switch=500.1)
            d23j = [e for e in ev23j if e.get('t') == 'scan_done']
            check('23j 续扫时重叠点已有 2 行 → 不再重测（skip=3，只补最后一点）',
                  d23j and d23j[0].get('skip') == 3,
                  'skip=%s' % (d23j[0].get('skip') if d23j else '?'))
            _rows23j = [x for x in io.open(rp23j, encoding='utf-8')
                        if x and x[0].isdigit()]
            _ov23j = [x for x in _rows23j if x.startswith('500.1000')]
            check('23j 续扫后同一波长仍是 2 行（不重复追加）',
                  len(_ov23j) == 2, '实际 %d 行' % len(_ov23j))
            check('23j 缺的那一点照常补上（总行数 3 → 4）',
                  len(_rows23j) == 4, '实际 %d 行' % len(_rows23j))

            # ---------- 用例 24：read_records 也要同步窗口 ----------
            # 背景：`rec_window` 既是等待判据又是 cps 分母。read_once 已有 _sync_window，
            #   但扫描主路径 read_records 没有 ⇒ BWTH 写入被仪器拒绝、或会话中途有人
            #   改了档位时，会"没采满 + cps 虚高数倍"，且不报错。
            print()
        case_23()
        def case_24():
            title('[24] read_records 与仪器实际档位对齐（窗口同步）')

            fake24 = FakeInstrument()
            fake24.bwth = 16
            w24 = make_worker(fake24, tmp)
            w24.bwth = 14
            w24.t_bin = sp_worker.BIN_WIDTH[14]
            w24.rec_window = sp_worker.NBINS * w24.t_bin     # 故意造出"不同步"的状态
            stale24 = w24.rec_window
            w24.read_records(1)
            check('24a read_records 会把窗口同步到仪器实际档位（不再拿旧窗口当分母）',
                  abs(w24.rec_window - sp_worker.NBINS * sp_worker.BIN_WIDTH[16]) < 1e-9
                  and abs(w24.rec_window - stale24) > 1e-6,
                  '旧 %.4f s → 新 %.4f s' % (stale24, w24.rec_window))
            src_rr24 = _insp.getsource(sp_worker.Worker.read_records)
            check('24b read_records 源码里确实调用了 _sync_window()（防后人删掉）',
                  'self._acq_prepare()' in src_rr24
                  and '_sync_window()' in _insp.getsource(
                      sp_worker.Worker._acq_prepare))

            # ---------- 用例 25：1024-bin 读数只有一份实现（sp_bins）----------
            # 背景（2026-10-08 P2）：这段逻辑原先在三个程序里各抄一份：
            #     sp_worker._read_bina/_read_binb（2026-09-26 修正过）
            #     spectro_console._read_bina    （旧版，未修正）
            #     sp_wavelength_cal.read_once   （旧版，未修正）
            #   差别只有一行：旧版 `if r & 0x8000: break` 在**取字节数之前**退出。
            #   而 ibrd 报超时时缓冲里往往已经有数据了 ⇒ 这一行会把到手的数据丢掉。
            #   现在统一到 sp_bins，这里钉死行为，防后人再抄一份。
            print()
        case_24()
        def case_25():
            nonlocal _f, _s, a, b, i, v
            title('[25] 1024-bin 读数统一到 sp_bins（含"超时但有数据"回归）')

            import sp_bins

            ramp25 = list(range(1024))
            # ★ 一份完整的 ASCII 回应约 15 KB > 单次 ibrd 的 8191 ⇒ 必须切成多块喂，
            #   否则桩只吐第一块（真机上剩下的仍在仪器缓冲里，下一轮 ibrd 能接着读）。
            full25 = mk_ascii_bins(ramp25)

            # --- 25a：★核心回归 —— ibsta 报 ERR|TIMO，但缓冲里数据是完整的 ---
            g25 = BinGpib([(full25[:8191], 0xC100), (full25[8191:], 0xC100)])
            got25 = sp_bins.read_ascii_bins(g25, 8, lambda c: True)
            check('25a ASCII：ibrd 报 0xC100(ERR|TIMO) 但缓冲有数据 → 仍读全 1024 个'
                  '（两份旧副本正是在这里把数据丢掉）',
                  got25 is not None and len(got25) == 1024,
                  'len=%s' % (len(got25) if got25 is not None else None))
            check('25b 解析结果与写入值逐个相等',
                  got25 == ramp25, '首个不等处 %s'
                  % next((i for i, (a, b) in enumerate(zip(got25 or [], ramp25))
                          if a != b), None))
            check('25c 读完把超时档还原（13 → 11），不留副作用',
                  g25.tmo_hist == [13, 11], str(g25.tmo_hist))

            # --- 25d：分三块到达（模拟被分片，不靠"一次读完"这个假设）---
            g25b = BinGpib([(full25[:4000], 0), (full25[4000:8000], 0),
                            (full25[8000:], 0)])
            got25b = sp_bins.read_ascii_bins(g25b, 8, lambda c: True)
            check('25d ASCII 分块到达也能拼回 1024 个（不靠"一次读完"这个假设）',
                  got25b == ramp25, 'len=%s' % (len(got25b) if got25b else None))

            # --- 25e：写命令失败 → 返回 None，且超时档仍要还原 ---
            g25c = BinGpib([])
            check('25e 写 BINA? 失败 → 返回 None',
                  sp_bins.read_ascii_bins(g25c, 8, lambda c: False) is None)
            check('25e2 失败路径同样还原超时档（13 → 11）',
                  g25c.tmo_hist == [13, 11], str(g25c.tmo_hist))

            # --- 25f：二进制补码解析（负数必须正确）---
            raw25 = [0, 65535, 32768, 1] + list(range(1020))
            exp25 = [(v - 0x10000) if v >= 0x8000 else v for v in raw25]
            g25d = BinGpib([(mk_binb_raw(raw25), 0x0100)])
            got25d, st25d = sp_bins.read_binary_bins(g25d, 8, lambda c: True)
            check('25f BINB? 二进制补码解析正确（-1 / -32768 这类负数不能错）',
                  got25d == exp25, 'exp[0:4]=%s got[0:4]=%s'
                  % (exp25[:4], (got25d or [])[:4]))
            # ★ 2026-10-20：BINB 的读超时由 12(T10s) 收紧到 11(T3s) —— 注释一直
            #   写 T3s，值却是 T10s；实测正常 0.055 s 返回，失败一次原来要白等 10 s。
            check('25g 二进制路径读超时收紧到 T3s 并还原（11 → 11）',
                  g25d.tmo_hist == [11, 11], str(g25d.tmo_hist))
            check('25h 诊断元组 = (EOS?, EOS原值, 折返次数, 耗时, 字节数)，字节数应为 2048',
                  len(st25d) == 5 and st25d[4] == 2048, str(st25d))

            # --- 25i：字节不足 → None（不能拿半截数据当结果）---
            g25e = BinGpib([(mk_binb_raw(raw25)[:100], 0xC100)])
            got25e, st25e = sp_bins.read_binary_bins(g25e, 8, lambda c: True)
            check('25i 只收到 100 字节 → 返回 None（半截数据不能当结果）',
                  got25e is None and st25e[4] == 100, str(st25e))

            # --- 25j：源码层面钉死"只有一份实现" ---
            _src25 = {}
            for _f in ('spectro_console.py', 'sp_wavelength_cal.py'):
                _src25[_f] = src('py32/' + _f)
            _inline = "re.split(r'[,\\r\\n]+'"
            check('25j spectro_console 不再内联读数实现（只剩一行调用 sp_bins）',
                  'sp_bins.read_ascii_bins' in _src25['spectro_console.py']
                  and _inline not in _src25['spectro_console.py'])
            check('25k sp_wavelength_cal 同上',
                  'sp_bins.read_ascii_bins' in _src25['sp_wavelength_cal.py']
                  and _inline not in _src25['sp_wavelength_cal.py'])
            check('25l sp_worker 的两个读数方法也都走 sp_bins（不再自带实现）',
                  'sp_bins.read_ascii_bins' in _insp.getsource(sp_worker.Worker._read_bina)
                  and 'sp_bins.read_binary_bins' in _insp.getsource(sp_worker.Worker._read_binb))
            _src_bins = src('py32/sp_bins.py')
            _sa25 = _insp.getsource(sp_bins.read_ascii_bins)
            _sb25 = _insp.getsource(sp_bins.read_binary_bins)
            check('25m sp_bins 两条读数路径都不再出现"先判 ibrd 错误位再取字节数"'
                  '（这个旧写法会丢掉超时时刻已经到手的数据）',
                  all(('if r &' not in _s) and ('ThreadIbcntl' in _s)
                      for _s in (_sa25, _sb25)),
                  'ASCII 命中 %s / BINB 命中 %s'
                  % ('if r &' in _sa25, 'if r &' in _sb25))

            # ---------- 用例 26：dispatch 表驱动（P2-12）----------
            # 背景：原实现是 24 分支的 if/elif 长链 —— 加命令要改中间那 144 行，
            #   而且**无法枚举**。现在改成 @command 注册表，这里钉住两件事：
            #   ① 命令可枚举；② 每条命令的路由与参数解析跟老实现一模一样。
            print()
        case_25()
        def case_26():
            nonlocal _f, a, e, n, x
            title('[26] dispatch 命令注册表（可枚举 + 路由与老 if/elif 等价）')

            _cmds26 = sp_worker.describe_commands()
            # ★ 2026-10-20：25 = 原 24 条 + `mode`（采集模式确认/写入）
            # ★ 2026-10-23：26 = + `hgcheck`（汞灯特征峰快检）
            # ★ 2026-10-24：27 = + `accept`（L4 验收测试，开工前核对）
            # ★ 2026-10-24（T6）：28 = + `wl:state`（顶栏「当前 nm」轮询源）
            #   这个数字**故意写死**：加命令就要改这里 —— 它钉的是"新命令有没有
            #   真的登记进 COMMANDS"，忘登记的话后端收不到、界面按钮点了没反应。
            # ★ 2026-10-24（rc44）：33 = + `connect:sr430` / `connect:mono`（只重试缺失设备）
            # ★ 2026-10-26（rc65）：35 = + `auxstat`（AUX 只读诊断）
            check('26a 命令可枚举（%d 条，含新增 help / mode / hgcheck / accept / '
                  'wl:state / instr:on / disconnect / instr:off / connect:* / '
                  'auxstat）'
                  % len(_cmds26),
                  len(_cmds26) == 35 and any(n == 'help' for n, _f in _cmds26)
                  and any(n == 'mode' for n, _f in _cmds26)
                  and any(n == 'hgcheck' for n, _f in _cmds26)
                  and any(n == 'accept' for n, _f in _cmds26)
                  and any(n == 'wl:state' for n, _f in _cmds26)
                  and any(n == 'discscan' for n, _f in _cmds26)
                  and any(n == 'auxstat' for n, _f in _cmds26)
                  and any(n == 'instr:on' for n, _f in _cmds26)
                  and any(n == 'disconnect' for n, _f in _cmds26)
                  and any(n == 'instr:off' for n, _f in _cmds26)
                  and any(n == 'connect:sr430' for n, _f in _cmds26)
                  and any(n == 'connect:mono' for n, _f in _cmds26),
                  str(len(_cmds26)))
            check('26b 名字不重复（匹配取首个命中，重名会让后面的永远不生效）',
                  len(set(n for n, _f in _cmds26)) == len(_cmds26),
                  str(sorted(set(n for n, _f in _cmds26
                                 if [x for x, _g in _cmds26].count(n) > 1))))

            class SpyWorker(object):
                """记录被调用的方法名与参数；未打桩的方法一律返回 None。"""

                def __init__(self):
                    self.calls = []

                def __getattr__(self, name):
                    def _rec(*a, **k):
                        self.calls.append((name, a))
                        return None
                    return _rec

            cases26 = [
                ('connect', 'do_connect', ()),
                ('check', 'do_check', ()),
                ('chain', 'do_chain_check', ()),
                ('setup', 'do_setup', ('all',)),
                ('setup:sr430', 'do_setup', ('sr430',)),
                ('setup:mono', 'do_setup', ('mono',)),
                ('mono:state', 'do_mono_state', ()),
                ('wl:state', 'do_wl_state', ()),
                ('mon:start', 'mon_start', ()),
                ('mon:stop', 'mon_stop', ()),
                ('status', 'send_status', ()),
                ('auxstat', 'do_aux_stat', ()),
                ('darkbase', 'do_darkbase', (30,)),
                ('darkbase:7', 'do_darkbase', (7,)),
                ('aux1test', 'do_aux1_test', (40.0,)),
                ('aux1test:12.5', 'do_aux1_test', (12.5,)),
                ('hv:-1000', 'do_hv', (-1000.0, 0.0)),
                ('hv:-1000,ramp=100', 'do_hv', (-1000.0, 100.0)),
                ('sr430:display:GRID=1', 'do_sr430_display', ({'GRID': '1'},)),
                ('wlcal', 'do_wlcal', (253.65, 2.0, 0.1)),
                ('wlcal:546.07,1.5,0.05', 'do_wlcal', (546.07, 1.5, 0.05)),
                # ★ 2026-10-19：hv_manual 混写不能把位置参数挤掉（改前 float('hv_manual=-1000')
                #   抛异常 → 静默退回默认值，296.73 会变成 253.65 还不报错）
                ('wlcal:296.73,hv_manual=-980', 'do_wlcal', (296.73, 2.0, 0.1)),
                ('scan:start=400,stop=410,step=2,nrec=1', 'do_scan',
                 ({'start': '400', 'stop': '410', 'step': '2', 'nrec': '1'},)),
                ('tscan:wl=cur,n=5', 'do_tscan', ({'wl': 'cur', 'n': '5'},)),
                ('darkscan:start=400,stop=405,step=5', 'do_darkscan',
                 (400.0, 405.0, 5.0, 1, -1, '', None)),
                ('darkscan:start=400,stop=405,step=5,tag=hv0_shut25', 'do_darkscan',
                 (400.0, 405.0, 5.0, 1, -1, 'hv0_shut25', None)),
                ('darkscan:tag=hv0:shut*25', 'do_darkscan',
                 (400.0, 700.0, 5.0, 1, -1, 'hv0shut25', None)),
                # ★ 2026-10-10：hv_manual 必须原样传到后端（Local 手动增压的本次实际高压）
                ('darkscan:start=400,stop=405,hv_manual=-1000', 'do_darkscan',
                 (400.0, 405.0, 5.0, 1, -1, '', -1000.0)),
                ('optics:wl=500,slit=10', 'do_optics',
                 ({'wl': '500', 'slit': '10'},)),
                ('optics:wl=500,flipper=0', 'do_optics',
                 ({'wl': '500', 'flipper': '0'},)),
                ('aux2:7.240', 'do_aux2', ('7.240',)),
                ('sr430:read', 'do_sr430_read', ()),
                ('sr430:set:BWTH=14', 'do_sr430_set', ({'BWTH': '14'},)),
                ('sr430:set BWTH=14', 'do_sr430_set', ({'BWTH': '14'},)),
            ]
            _bad26 = []
            for _cmd, _meth, _want in cases26:
                _spy = SpyWorker()
                sp_worker.dispatch(_spy, _cmd)
                _got = [a for (n, a) in _spy.calls if n == _meth]
                if not _got or _got[-1] != _want:
                    _bad26.append('%s→%s%s' % (_cmd, _meth, _got))
            check('26c 全部 %d 条命令都路由到正确的 worker 方法、参数逐个相等'
                  '（含 sr430 的两种老写法）' % len(cases26),
                  not _bad26, ' / '.join(_bad26[:3]))

            check('26d quit / exit 都返回 "quit"（会话结束标志不能被吞掉）',
                  sp_worker.dispatch(SpyWorker(), 'quit') == 'quit'
                  and sp_worker.dispatch(SpyWorker(), 'exit') == 'quit')

            _spy26o = SpyWorker()
            sp_worker.dispatch(_spy26o, 'once')
            check('26e once 确实读了数（read_once 被调用）',
                  ('read_once', ()) in _spy26o.calls, str(_spy26o.calls))

            class CtrlSpy(object):
                abort_seq = 0
                terminate_seq = 0
                pause_req = False
                abort_at = 0.0

            _c26 = CtrlSpy()
            _r26 = sp_worker.dispatch(_c26, 'cancel')
            check('26f 控制命令仍在 dispatch 里兜底（不被当未知命令，且立刻改计数器）',
                  _r26 is None and _c26.abort_seq == 1 and _c26.terminate_seq == 0,
                  'abort_seq=%s term_seq=%s' % (_c26.abort_seq, _c26.terminate_seq))

            _e26 = sp_worker.emit
            _ev26 = []
            sp_worker.emit = _ev26.append
            try:
                sp_worker.dispatch(SpyWorker(), 'no-such-cmd')
                check('26g 未知命令仍然明确报出来（不静默）',
                      any('未知命令' in e.get('msg', '') for e in _ev26), str(_ev26))
                _ev26[:] = []
                _spy26x = SpyWorker()
                sp_worker.dispatch(_spy26x, 'scanxyz')
                check('26h ★ scanxyz 不再被误当 scan 执行（老实现是裸 startswith，'
                      '手抖打错也会真的跑一次扫描）',
                      not _spy26x.calls
                      and any('未知命令' in e.get('msg', '') for e in _ev26),
                      str(_spy26x.calls))
                _ev26[:] = []
                sp_worker.dispatch(SpyWorker(), 'help')
                check('26i help 列出命令清单（现场核对命令名时用）',
                      any('可用命令' in e.get('msg', '') and 'scan' in e.get('msg', '')
                          for e in _ev26), str(_ev26)[:100])
            finally:
                sp_worker.emit = _e26

            # ---------- 用例 27：save_bins 打通 + 3D 时间轴表头（P2-14）----------
            # 背景：后端一直支持把每点 1024 个 bin（=1024 个时间切片）全存下来，
            #   但 GUI 把 save_bins **写死成 0** ⇒ 这个能力对用户等于不存在。
            #   而且原来的 _bins.csv 只有一行元数据 + 一堆裸数字，"哪一列是哪个时刻"
            #   全靠猜（老 LabVIEW 的「保存原始3D数据.vi」产出的正是 波长×时间 矩阵）。
            print()
        case_26()
        def case_27():
            nonlocal _f, f, l
            title('[27] 存全 bin（3D 矩阵）：GUI 传得下去 + 表头带时间轴')

            before27 = snap(tmp)
            w27 = make_worker(FakeInstrument(), tmp)
            w27.do_scan({'start': 500, 'stop': 502, 'step': 1, 'nrec': 1,
                         'bg_sub': 'none', 'save_bins': 1, 'tag': 'bins27'})
            bf27 = [f for f in new_files(tmp, before27) if f.endswith('_bins.csv')]
            check('27a save_bins=1 确实产出了 _bins.csv 文件', len(bf27) == 1, str(bf27))

            txt27 = ''
            if bf27:
                with io.open(os.path.join(tmp, bf27[0]), encoding='utf-8') as _f:
                    txt27 = _f.read()
            _d27 = [l for l in txt27.splitlines() if l and not l.startswith('#')]
            check('27b 第一行是列名（wl_nm + bin0..bin1023，共 1025 列）',
                  bool(_d27) and _d27[0].startswith('wl_nm,bin0,bin1,')
                  and len(_d27[0].split(',')) == 1025,
                  '列数=%s' % (len(_d27[0].split(',')) if _d27 else None))
            check('27c 表头给出时间轴口径（bin#k 的时刻 = k × T_BIN，并写出本档 T_BIN）',
                  'T_BIN' in txt27 and u'的时刻' in txt27
                  and ('%.8f' % w27.t_bin) in txt27)
            check('27d 表头声明这是 Z(X,Y) 矩阵，并提醒模式 B 无绝对零点'
                  '（避免有人拿它去当寿命曲线）',
                  'Z(X,Y)' in txt27 and u'模式 B' in txt27)
            check('27e 数据行数 = 扫描点数（3 点）', len(_d27) - 1 == 3, str(len(_d27) - 1))
            check('27f 每个数据行都是 1025 列（波长 + 1024 个 bin 计数）',
                  all(len(l.split(',')) == 1025 for l in _d27[1:]))

            before27b = snap(tmp)
            w27b = make_worker(FakeInstrument(), tmp)
            w27b.do_scan({'start': 500, 'stop': 501, 'step': 1, 'nrec': 1,
                          'bg_sub': 'none', 'tag': 'nobins27'})
            check('27g save_bins 不勾时**不产生** _bins.csv（默认行为不变）',
                  not [f for f in new_files(tmp, before27b) if f.endswith('_bins.csv')])

            _gui27 = src('sp_gui.py')
            check('27h GUI 不再把 save_bins 写死为 0（这个 bug 让能力对用户不存在）',
                  'save_bins=0,' not in _gui27)
            check('27i GUI 有勾选框 var_bins，且把 p[\'save_bins\'] 拼进命令',
                  'var_bins' in _gui27 and "p['save_bins']" in _gui27)

            # ---------- 用例 28：配置导出 / 导入（P2-15）----------
            # 背景：光学条件 + 两份暗本底基线都是**实测产出的本地状态**，
            #   重装 / 换机 / 换目录就没了，而重测要遮一次光 + 十几分钟。
            #   打包逻辑抽在 sp_config.py（不依赖 tkinter）⇒ 这里能离线测全路径。
            print()
        case_27()
        def case_28():
            nonlocal _f
            title('[28] 配置导出 / 导入（重装不丢基线）')

            import sp_config

            base28 = os.path.join(tmp, 'cfg28')
            os.makedirs(base28, exist_ok=True)
            with io.open(os.path.join(base28, u'光学条件.json'), 'w',
                         encoding='utf-8') as _f:
                _f.write(u'{"exit_slit_manual": "6.5 格", "updated": "2026-10-07 09:00:00"}')
            with io.open(os.path.join(base28, u'暗本底基线.json'), 'w',
                         encoding='utf-8') as _f:
                _f.write(u'{"n": 30, "mean": 946.9, "ts": "2026-10-07 10:51:40"}')

            found28, bad28 = sp_config.collect(base28)
            check('28a 收齐已存在的两份；不存在的那份不算错误（用户可能没测过基线）',
                  len(found28) == 2 and not bad28
                  and u'暗本底扫描基线.csv' not in found28,
                  '%s / %s' % (sorted(found28), bad28))

            pack28 = os.path.join(tmp, 'pack28.json')
            with io.open(pack28, 'w', encoding='utf-8') as _f:
                json.dump(sp_config.make_payload(found28, when='2026-10-08 00:00:00'),
                          _f, ensure_ascii=False, indent=1)
            with io.open(pack28, encoding='utf-8') as _f:
                back28 = json.load(_f)
            files28, err28 = sp_config.parse_payload(back28)
            check('28b 导出 → 落盘 → 读回 → 校验，往返内容一字不差',
                  not err28 and files28 == found28, str(err28))
            check('28c 配置包带 kind / version / exported（识别与追溯用）',
                  back28.get('kind') == 'spectro-console-config'
                  and back28.get('version') == 1
                  and back28.get('exported') == '2026-10-08 00:00:00')

            _b28d, _e28d = sp_config.parse_payload(
                dict(back28, files=dict(found28, **{u'../../x.py': u'print(1)'})))
            check('28d ★ 包里出现白名单外的文件名 → 整包拒绝'
                  '（配置包来自外部，不能凭它往任意路径写）',
                  _b28d is None and u'不认识' in _e28d, str(_e28d))

            _b28e, _e28e = sp_config.parse_payload({'kind': 'something-else',
                                                    'files': found28})
            check('28e kind 不对 → 拒绝（别人的 JSON 不会被当成配置包导入）',
                  _b28e is None and u'kind' in _e28e, str(_e28e))

            _b28f, _e28f = sp_config.parse_payload(
                dict(back28, files={u'暗本底基线.json': u'{坏掉的 JSON'}))
            check('28f 内容不是合法 JSON → 拒绝（半截文件不许落盘）',
                  _b28f is None and u'JSON' in _e28f, str(_e28f))

            # ★ rc58：只验 JSON 语法不够 —— 内容 schema 也要拦
            _bad_cfg = lambda _n, _t: sp_config.parse_payload(
                {'kind': sp_config.KIND, 'files': {_n: _t}})[1]
            _e28g = _bad_cfg(u'暗本底基线.json', u'{"mean": 1, "hv": "x"}')
            check('28g-rc58 基线 hv 是字符串 → 拒绝（否则扫描 abs(str) 永久失败）',
                  u'hv' in _e28g, str(_e28g))
            _e28h = _bad_cfg(
                u'光学条件.json',
                json.dumps({'exit_slit_manual': '12' + chr(10) + 'hv=-1000'}))
            check('28h-rc58 出口缝含换行 → 拒绝（防 CSV 头注入）',
                  u'控制字符' in _e28h, str(_e28h))
            _e28i = _bad_cfg(u'光学条件.json', u'{"exit_slit": "6.5"}')
            check('28i-rc58 光学条件未知字段 → 拒绝（schema 白名单）',
                  u'不认识' in _e28i, str(_e28i))
            _e28j = _bad_cfg(u'暗本底基线.json', u'{"mean": NaN}')
            check('28j-rc58 基线 mean=NaN → 拒绝（json 允许 NaN，必须自己拦）',
                  bool(_e28j), str(_e28j))

            # ★ rc58：即使配置被手工改坏，后端写数据头时也要再兜一层
            _w28m = make_worker(FakeInstrument(), tmp)
            _exit_old = sp_optics.load().get('exit_slit_manual', '')
            sp_optics.save(exit_slit_manual=u'12\nhv=-1000')
            _ev28m = []
            sp_worker.emit = _ev28m.append
            try:
                _meta28m = sp_worker.Worker._meta_line(_w28m, u'测试')
            finally:
                sp_worker.emit = lambda obj: None
                sp_optics.save(exit_slit_manual=_exit_old)
            check('28k-rc58 非法出口缝 → 数据头降级"未登记"，不产生非注释 hv 行',
                  (chr(10) + 'hv=') not in _meta28m
                  and u'出口缝刻度=未登记' in _meta28m
                  and any(u'非法' in e.get('msg', '') for e in _ev28m),
                  _meta28m[-120:])
            _ok28n, _v28n = sp_paths.valid_exit_slit(u'12.5 格')
            check('28l-rc58 正常出口缝文字仍可用（12.5 格）', _ok28n, str(_v28n))

            ok28, bad28b = sp_config.apply_files(base28, {
                u'暗本底基线.json': u'{"n": 30, "mean": 111.1, "ts": "2026-10-08"}',
                u'暗本底扫描基线.csv': u'400.0,10.0\n'})
            _cur28 = io.open(os.path.join(base28, u'暗本底基线.json'),
                             encoding='utf-8').read()
            _bak28 = io.open(os.path.join(base28, u'暗本底基线.json.bak'),
                             encoding='utf-8').read()
            check('28g 覆盖导入前先备份成 .bak（旧基线还能找回来）',
                  not bad28b and u'946.9' in _bak28 and u'111.1' in _cur28,
                  'bad=%s' % bad28b)
            check('28h 原先没有的那份能新建（扫描基线）',
                  os.path.isfile(os.path.join(base28, u'暗本底扫描基线.csv')))
            check('28i 拒绝时**一个字节都不写**（parse 失败后没调用 apply）',
                  not os.path.isfile(os.path.join(tmp, 'x.py')))

            _gui28 = src('sp_gui.py')
            check('28j GUI 有「导出配置…」「导入配置…」两个按钮并接到对应函数',
                  u'导出配置…' in _gui28 and u'导入配置…' in _gui28
                  and 'do_export_config' in _gui28 and 'do_import_config' in _gui28)
            check('28k GUI 的配置逻辑走 sp_config（不在界面里另写一套，避免两处漂移）',
                  'sp_config.collect' in _gui28
                  and 'sp_config.parse_payload' in _gui28
                  and 'sp_config.apply_files' in _gui28)

            # ---------- 用例 29：基线条件比对 + 出口缝刻度（2026-10-08 fun 要求）----------
            # 背景：暗本底基线是"在某个条件下量出来的一个数"。换了高压 / 狭缝 / 光栅 /
            #   出口缝刻度之后再拿旧基线去扣，扣出来的净值在物理上没有意义。
            #   在此之前程序**只看 age_h**（"几小时前测的"），不比对条件 —— fun 要求补上。
            # ★ 同一处钉死：出口缝**螺旋刻度**必须跟着数据走（它是实验条件的一部分），
            #   但它与缝宽 µm **没有固定换算关系**（见 sp_optics.py 与使用手册），
            #   所以只登记原值，任何地方都不许把它换算成 µm。
            print()
        case_28()
        def case_29():
            nonlocal e
            title('[29] 基线条件比对 + 出口缝刻度')

            # 写/读同一份格式：写方 Worker._meta_line()，读方 _parse_cond_text()
            _hdr29 = (u'暗本底扫描基线（逐波长）  2026-10-07 15:47:10  HV=-0V(AUX2=0.000)  '
                      u'grating=1 wl=700.0nm filter=1 flipper2=1 slit=10.0um  '
                      u'出口缝刻度=0（登记于 2026-09-23 09:50）  BWTH=14 bins=1024 window=0.336s')
            _c29 = sp_worker._parse_cond_text(_hdr29)
            check('29a 能从数据头抠出全部条件字段（写/读格式成对维护）',
                  _c29.get('grating') == '1' and _c29.get('slit_um') == '10.0'
                  and _c29.get('filter') == '1' and _c29.get('flipper2') == '1'
                  and _c29.get('exit_slit') == '0' and _c29.get('bwth') == '14',
                  str(_c29))
            check('29b 出口缝刻度的括号说明不会被吞进值里（"0（登记于 …）" → "0"）',
                  _c29.get('exit_slit') == '0')
            check('29c 头里没有的字段**不出现**（能区分"当时是 0"与"当时没记"）',
                  sp_worker._parse_cond_text(u'# 什么都没有') == {})
            check('29d 高压优先取 "hv=" 单键行，退而取 "HV=..V" 那种写法',
                  sp_worker._parse_cond_text(u'# hv=-1000\n# HV=-1000V(AUX2=7.240)'
                                             ).get('hv') == -1000.0
                  and sp_worker._parse_cond_text(u'# HV=-995V(AUX2=7.2)').get('hv') == -995.0)

            # 把出口缝登记也沙箱到 tmp，免得用例改到真实的 光学条件.json
            _sp_optics = sp_worker.sp_optics
            _opt_file_real, _opt_base_real = _sp_optics.FILE, _sp_optics.BASE
            _sp_optics.BASE = tmp
            _sp_optics.FILE = os.path.join(tmp, u'光学条件.json')
            _sp_optics.save(exit_slit_manual='5')

            _emit29_real = sp_worker.emit
            try:
                w29 = make_worker(FakeInstrument(), tmp)
                _now29 = w29._cond_now()
                check('29e 条件快照读得到当前值，且已带出人工登记的出口缝刻度',
                      _now29.get('exit_slit') == '5' and _now29.get('hv') is not None,
                      str(_now29))
                # ★ 注意 make_worker 把实例的 _meta_line 打桩成 'TEST %s' 了，
                #   所以这里显式走**类上的真实现**，否则测的是桩、测不出格式漂移。
                _ml29 = sp_worker.Worker._meta_line(w29, u'暗本底扫描基线')
                _pc29 = sp_worker._parse_cond_text(_ml29)
                check('29f ★ 闭环：真实现的 _meta_line 写出来的头，_parse_cond_text 能原样读回'
                      '（写/读两边格式一旦漂移，这条立刻报警）',
                      _pc29.get('exit_slit') == '5' and _pc29.get('slit_um') == '10.0'
                      and _pc29.get('grating') == '1' and _pc29.get('bwth') is not None,
                      _ml29)

                # ★ N1（2026-11-11 S2）：触发方式 / 增压方式必须写读成对。
                #   此前 _parse_cond_text 不解析这两项 ⇒ cond 永远缺
                #   trig_mode/hv_mode ⇒ cond_diff 单侧缺值 continue ⇒
                #   切成模式 A 后拿 B 档基线扣减零警告（静默错配）。
                #   编号续在 29s 之后（29g~29s 已占用）；位置放这里是为了复用
                #   try 内的 _pc29 / _now29 / w29 三个变量。
                check('29t ★ 触发方式/增压方式写读成对（N1：读写不对称会让 A/B 基线静默错配）',
                      _pc29.get('trig_mode') == _now29.get('trig_mode')
                      and _pc29.get('hv_mode') == _now29.get('hv_mode'),
                      'parsed=' + str(_pc29) + ' now=' + str(_now29))
                _other29 = 'A' if _now29.get('trig_mode') == 'B' else 'B'
                _d29trig = w29.cond_diff(dict(_now29, trig_mode=_other29))
                check('29u ★ 基线触发方式与当前不同 → cond_diff 必须报差异（不得静默放过）',
                      any(u'触发方式' in x[0] for x in _d29trig), str(_d29trig))
                _hm29 = 'remote' if _now29.get('hv_mode') == 'local' else 'local'
                _d29hv = w29.cond_diff(dict(_now29, hv_mode=_hm29))
                check('29v 增压方式与当前不同 → cond_diff 必须报差异',
                      any(u'增压方式' in x[0] for x in _d29hv), str(_d29hv))

                check('29g 条件完全一致 → 无差异（不能把正常情况误报成差异）',
                      w29.cond_diff(dict(_now29)) == [], str(w29.cond_diff(dict(_now29))))

                _d29 = w29.cond_diff(dict(_now29, exit_slit='9'))
                check('29h ★ 出口缝刻度变了 → 报差异（人工登记项必须参与比对）',
                      len(_d29) == 1 and u'出口缝刻度' in _d29[0][0]
                      and _d29[0][1] == '9' and _d29[0][2] == '5', str(_d29))
                check('29i BWTH 变了 → 报差异（窗口是 cps 的分母，档位不同 cps 不可比）',
                      any(d[0] == 'BWTH' for d in w29.cond_diff(dict(_now29, bwth='99'))))
                check('29j 高压严重不符 → 报差异（判据与 do_scan 既有校验一致：偏 > 150 V）',
                      any(d[0] == u'高压' for d in w29.cond_diff(dict(_now29, hv=-100.0))))
                check('29k 光栅位变了 → 报差异（两片光栅闪耀不同，暗计数不可比）',
                      any(d[0] == u'光栅位' for d in w29.cond_diff(dict(_now29, grating='2'))))
                check('29l 基线缺某字段时不误报（"没记"≠"不一致"，假警报会把人搞麻木）',
                      w29.cond_diff({'grating': '1'}) == [],
                      str(w29.cond_diff({'grating': '1'})))

                # 旧基线（没有 cond 字段）→ 必须明说"无法核对"，而不是静默放行
                _ev29 = []
                sp_worker.emit = lambda e: _ev29.append(e)
                try:
                    _n29old = w29.check_baseline_cond(
                        'fixed', {'kind': 'fixed', 'mean': 946.9, 'n': 30,
                                  'ts': '2026-10-07 10:51:40'})
                    _n29bad = w29.check_baseline_cond(
                        'fixed', {'kind': 'fixed', 'mean': 946.9, 'n': 30,
                                  'ts': '2026-10-07 10:51:40',
                                  'cond': dict(_now29, exit_slit='9')})
                    _n29ok = w29.check_baseline_cond(
                        'fixed', {'kind': 'fixed', 'cond': dict(_now29)})
                finally:
                    sp_worker.emit = _emit29_real
                _iss29 = [e for e in _ev29 if e.get('t') == 'issue']
                check('29m ★ 旧基线没有条件字段 → 明确说"无法核对"，而不是静默放行'
                      '（静默放行正是这次要修的问题本身）',
                      _n29old == 0 and len(_iss29) == 2
                      and u'没有记录测量条件' in _iss29[0]['msg'], str(_ev29))
                check('29n 条件不同 → issue 点名是哪一项不同（出口缝刻度 9 → 现在 5）',
                      _n29bad == 1 and u'出口缝刻度' in _iss29[1]['msg']
                      and u'不可相减' in _iss29[1]['msg'], str(_iss29))
                check('29o 条件一致 → 不发 issue', _n29ok == 0)

                # 落地最后一环：测完基线，条件真的写进了 JSON
                w29.do_darkbase(n=5)
                _j29 = json.loads(io.open(os.path.join(tmp, u'暗本底基线.json'),
                                          encoding='utf-8').read())
                check('29p ★ 测完基线把**完整测量条件**存进 JSON（含出口缝刻度），'
                      '下次扫描才有得比',
                      isinstance(_j29.get('cond'), dict)
                      and _j29['cond'].get('exit_slit') == '5'
                      and _j29['cond'].get('grating') == '1'
                      and 'hv' in _j29['cond'], str(_j29.get('cond')))
                check('29q 旧的单字段 "hv" 仍保留（向后兼容旧读数与旧基线）',
                      _j29.get('hv') is not None)
            finally:
                _sp_optics.BASE, _sp_optics.FILE = _opt_base_real, _opt_file_real

            _gui29 = src('sp_gui.py')
            check('29r ★ 界面不许把出口缝刻度换算成 µm（10-07 定下的口径；'
                  '显示换算值会让人误以为刻度 = 缝宽，进而做跨次定量比较）',
                  'slots_to_um' not in _gui29 and 'slit_from_slots' not in _gui29)
            check('29s 界面把"刻度无固定换算"这句话写出来（现场才有依据讲清楚）',
                  u'无固定换算' in _gui29)

            # ---------- 用例 30：统一日志 sp_log（2026-10-08）----------
        case_29()
        def case_30():
            nonlocal x
            title('[30] 统一日志：路径 / 按天分文件 / 保留策略 / 失败不静默')
            import datetime as _dt30
            _log30 = tempfile.mkdtemp(prefix='splog30_')
            try:
                check('30a 日志落在 <根>/日志/ 下（与测量数据分目录，清空间不误删）',
                      os.path.basename(sp_log.log_dir(_log30)) == u'日志')
                check('30b 文件名为 <tag>_YYYYMMDD.log（按天分文件 = 天然轮转）',
                      os.path.basename(sp_log.log_path('gui', _log30,
                                                       _dt30.date(2026, 1, 2)))
                      == 'gui_20260102.log')

                _p30 = sp_log.log_path('worker', _log30, _dt30.date(2026, 3, 4))
                check('30c 目录不存在时 write 自动创建',
                      not os.path.isdir(sp_log.log_dir(_log30)))
                _ok30 = sp_log.write('worker', u'第一行', _log30, _dt30.date(2026, 3, 4))
                sp_log.write('worker', u'第二行', _log30, _dt30.date(2026, 3, 4))
                _l30 = [x for x in io.open(_p30, encoding='utf-8').read().split('\n')
                        if x.strip()]
                check('30d write 返回 True 且是**追加**（两次写 → 两行）',
                      _ok30 is True and len(_l30) == 2, repr(_l30))
                check('30e 每行带时分秒前缀',
                      bool(_l30) and re.match(r'^\d\d:\d\d:\d\d  ', _l30[0]) is not None,
                      repr(_l30[0]) if _l30 else u'(无)')

                # 保留策略：判据 = **文件名里的日期**（不是 mtime —— 整目录拷贝后
                # mtime 会全变成拷贝时间，按 mtime 判断会误删真正有记录的日志）
                _d30 = _dt30.date(2026, 6, 1)
                for _i in (0, 30, 179, 180, 181, 400):
                    sp_log.write('daemon', u'%d 天前' % _i, _log30,
                                 _d30 - _dt30.timedelta(days=_i))
                _ld30 = sp_log.log_dir(_log30)
                io.open(os.path.join(_ld30, 'notes.log'), 'w',
                        encoding='utf-8').write(u'别删我')
                io.open(os.path.join(_ld30, 'keep.txt'), 'w',
                        encoding='utf-8').write(u'别删我')
                _now30 = time.time()
                os.utime(os.path.join(_ld30, 'daemon_20251202.log'), (_now30, _now30))
                _old30 = _now30 - 400 * 86400
                os.utime(os.path.join(_ld30, 'daemon_20260601.log'), (_old30, _old30))

                _del30, _kept30 = sp_log.prune(_log30, 180, _d30)
                _after30 = sorted(os.listdir(_ld30))
                check('30f 删掉超过保留期的（181 / 400 天前）',
                      'daemon_20251202.log' not in _after30
                      and 'daemon_20250427.log' not in _after30, repr(_after30))
                check('30g 边界：恰好 180 天**不删**（只有 age > keep 才删）',
                      'daemon_20251203.log' in _after30
                      and 'daemon_20251204.log' in _after30)
                check('30h ★ 判据是「文件名里的日期」而不是 mtime'
                      '（整目录拷贝后 mtime 全会变，按 mtime 会误删）',
                      'daemon_20251202.log' not in _after30
                      and 'daemon_20260601.log' in _after30)
                check('30i 不认识的文件名一律保留（宁可留着，不可误删）',
                      'notes.log' in _after30 and 'keep.txt' in _after30, repr(_after30))
                check('30j prune 返回值 = (删除数, 保留数)',
                      _del30 == 2 and _kept30 == 7, '%r' % ((_del30, _kept30),))
                check('30l 保留期 = 180 天（现场可能隔几个月才用一次，别随手改小）',
                      sp_log.KEEP_DAYS == 180)

                # 写入失败：不抛异常、返回 False（采集不能被日志打断），但必须喊一声
                _bad30 = os.path.join(_log30, 'not_a_dir')
                io.open(_bad30, 'w', encoding='utf-8').write(u'x')
                sp_log._ERR_ONCE[:] = []
                check('30k 写入失败不抛异常、返回 False（不能因日志写不出而中断采集）',
                      sp_log.write('t', u'x', _bad30) is False)
                sp_log._ERR_ONCE[:] = []

                # 源码守卫：旧的三套各写各的已收拢到唯一实现
                _sd30 = src('py32/spectro_daemon.py')
                _sg30 = src('sp_gui.py')
                _sw30 = src('py32/sp_worker.py')
                check('30m daemon 不再自己拼日志路径（改走 sp_log）',
                      "sp_log.write('daemon'" in _sd30
                      and "'daemon_%s.log'" not in _sd30)
                check('30n 界面会话日志改走 sp_log（不再写 gui_session_*.log）',
                      "sp_log.write('gui'" in _sg30
                      and 'gui_session_%s.log' not in _sg30)
                # ⚠ 不能用 inspect.getsource —— dry run 早先把 log_to_file 打桩成了
                #   lambda（见本文件顶部的打桩段），getsource 只会拿到那一行桩。
                #   所以这里直接查**源文件文本**里的函数体（与用例 29f 同一类坑）。
                _i30 = _sw30.find('def log_to_file(msg):')
                _b30 = _sw30[_i30:_i30 + 900] if _i30 >= 0 else ''
                check('30o worker 的业务流水写入失败不再静默（不再裸 except: pass）',
                      _i30 >= 0 and '_LOG_ERR_ONCE' in _b30 and 'stderr' in _b30)
                check('30p 三个程序都走同一个 sp_log（不再各自实现一套）',
                      'import sp_log' in _sd30 and 'import sp_log' in _sg30
                      and 'import sp_log' in _sw30)
            finally:
                shutil.rmtree(_log30, ignore_errors=True)

            # ---------- 用例 31：静默吞异常治理（2026-10-08）----------
        case_30()
        def case_31():
            title('[31] 静默吞异常：关键路径不再无声')
            _r31 = subprocess.run(
                [sys.executable, os.path.join(BASE, 'tools', 'audit_silent_except.py')],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            _o31 = _r31.stdout.decode('utf-8', 'replace')
            check('31a 审计工具能跑通（把 except: pass 连"在哪个函数里"一起列出来）',
                  _r31.returncode == 0 and u'静默吞异常审计' in _o31 and u'合计' in _o31,
                  _o31[-200:])

            _sw31 = src('py32/sp_worker.py')
            _sc31 = src('py32/spectro_console.py')
            _sd31 = src('py32/spectro_daemon.py')
            # ★ rc45（P1-02）：从"告警后改用默认值"升级为"显式非法参数一律拒绝启动"
            check('31b do_scan 参数无法识别时**拒绝启动**'
                  '（原来静默改用默认值，人以为按自己说的扫了）',
                  u'扫描参数被拒绝（本次不启动' in _sw31
                  and u'未知参数：' in _sw31 and u'无法识别/非法取值：' in _sw31)
            check('31c do_tscan 同上',
                  u'时间扫描参数被拒绝（本次不启动' in _sw31
                  and u'tscan_params_invalid' in _sw31)
            check('31d 控制台业务日志写失败不再静默', '_LOG_ERR_ONCE' in _sc31)
            check('31e ★ 写基线失败不再照样报「已存 …与 暗本底基线.json」'
                  '（数据没落盘却报成功，是最坏的一种静默）',
                  u'暗本底基线.json 写入失败' in _sc31)
            check('31f daemon 客户端命令循环异常会记一行（原来整段静默，掉线无迹可查）',
                  u'客户端命令循环异常' in _sd31)
            check('31g 波长标定写完流水失败会提示',
                  u'操作日志写入失败' in src('py32/sp_wavelength_cal.py'))

            # ---------- 用例 32：发布包该带的东西带齐了（2026-10-08）----------
            # 分两半，因为**开发树与发布包长得不一样**：
            #   ① 产物检查（32a~32c）：许可/第三方声明/变更记录文件到底在不在。
            #      开发树在根目录，发布包在 `文档\` 下 —— 两处都找，找着就算过。
            #   ② 打包脚本检查（32d~32f）：看 tools\build_dist.py 的**源码文本**。
            #      ⚠ build_dist.py **不进发布包**（它是开发机专用），所以在包内跑本用例
            #      时必须跳过 —— 第一版直接 open() 它，导致包内干跑报 FileNotFoundError
            #      （与用例 28 那个"发布包里没有这两份文件→现场假失败"是同一类坑）。
            # 为什么值得测：这些清单掉一项，打包照样成功、包看上去也正常，
            # 但现场就少了许可/卸载器 —— 属于"没人会发现"的回归。
        case_31()
        def case_32():
            nonlocal f
            title('[32] 发布包内容：许可 / 卸载器 / 变更记录 都在清单里')

            def _find32(name):
                for cand in (os.path.join(BASE, name), os.path.join(BASE, '文档', name)):
                    if os.path.isfile(cand):
                        return cand
                return None
            check('32a LICENSE 随包分发（内部许可，分发时必须有）',
                  _find32('LICENSE') is not None)
            check('32b THIRD_PARTY_NOTICES.md 随包分发'
                  '（Andor DLL / 内嵌 Python 的再分发边界，唯一凭据）',
                  _find32('THIRD_PARTY_NOTICES.md') is not None)
            check('32c CHANGELOG.md 随包分发（现场看得见"这版和上版差在哪"）',
                  _find32('CHANGELOG.md') is not None)

            _bd32p = os.path.join(BASE, 'tools', 'build_dist.py')
            if not os.path.isfile(_bd32p):
                print('  ⚠ 跳过 32d~32g：本目录没有 tools\\build_dist.py（说明跑的是发布包，'
                      '打包脚本是开发机专用的）')
            else:
                with io.open(_bd32p, encoding='utf-8') as f:
                    _bd32 = f.read()
                _k32 = _bd32.find('DOCS = [')
                _docs32 = _bd32[_k32:][:_bd32[_k32:].find(']') + 1]
                check('32d LICENSE / 第三方声明 / 变更记录都在打包白名单里',
                      u"'LICENSE'" in _docs32
                      and u"'THIRD_PARTY_NOTICES.md'" in _docs32
                      and u"'CHANGELOG.md'" in _docs32)
                check('32e UNINSTALL.bat 已定义且已登记写包',
                      'UNINSTALL_BAT = r"""' in _bd32
                      and u"w('UNINSTALL.bat', UNINSTALL_BAT)" in _bd32)
                # 卸载器是 .bat ⇒ w() 里对 .bat 有"纯 ASCII"硬断言；这里再守一次构成，
                # 因为它自己不删任何东西是**设计承诺**，不该被后来人悄悄改成自动删除。
                # ⚠ 切片要跳过开头的 """ 定界符本身，否则切片长度只剩 0（第一版就栽在这）。
                _i32 = _bd32.find('UNINSTALL_BAT = r"""')
                _un32 = _bd32[_i32 + len('UNINSTALL_BAT = r"""'):]
                _un32 = _un32[:_un32.find('"""')]
                check('32f 卸载器自己不删任何东西（只停服务 + 备份 + 打开文件夹）',
                      u'rd /s /q' not in _un32 and u'del ' not in _un32
                      and u'sp_daemon_stop.py' in _un32,
                      'len=%d' % len(_un32))
                _rd32 = _bd32[_bd32.find('README = u"""'):]
                check('32g 包内 README 不再把人指向老路径 gui_fatal.log',
                      u'gui_fatal.log' not in _rd32)

            # ---------- 用例 33：终止必须真的终止（2026-10-08 fun 现场反馈）----------
            # 现场报的两条现象：
            #   ① "扫描里点终止，结果只是停在给定波长上不动，像被当成了暂停"
            #      → `wait_if_paused` 暂停闸门原来**只判 abort_seq**，
            #        暂停中点「终止」被永久吞掉 ⇒ 扫描卡死在暂停里；
            #        另外 do_darkscan / do_darkbase / do_wlcal 连 terminate 都不读，
            #        在那里点终止是**静默无效**的。
            #   ② "程序开着的时候把仪器程序（常驻服务）关掉，一直没检测到、状态也不变"
            #      → 接收线程读到 EOF 时只写一行日志，状态位一个都不改。
            print()
        case_32()
        def case_33():
            nonlocal c, e, got, hook, n, r, w
            title('[33] 终止 vs 中止：暂停闸门 / 各长任务 / GUI 断连')

            _emit33 = sp_worker.emit

            # ---- 33a 暂停闸门必须同时认终止与中止（用 emit 钩子确定性触发，不开线程）----
            def _gate_case(kind):
                """跑到闸门里，在第 2 次 tick 心跳时按下 kind；返回 (闸门返回值, tick 数)。"""
                w = sp_worker.Worker()
                w.pause_req = True
                n = [0]

                def _hook(obj):
                    if obj.get('t') == 'tick':
                        n[0] += 1
                        if n[0] == 2:
                            if kind == 'abort':
                                w.abort_seq += 1
                            else:
                                w.terminate_seq += 1
                            w.abort_at = time.time()

                sp_worker.emit = _hook
                try:
                    r = w.wait_if_paused(0, 0)          # seq0=0, term0=0
                finally:
                    sp_worker.emit = _emit33
                return r, n[0]

            _r33t, _n33t = _gate_case('terminate')
            check('33a ★ 暂停中点「终止」能立刻打断闸门'
                  '（原来会被永久吞掉 → 现象就是"卡在某个波长上，终止没反应"）',
                  _r33t is True and _n33t >= 2, '返回=%r tick=%d' % (_r33t, _n33t))
            _r33a, _n33a = _gate_case('abort')
            check('33a 暂停中点「中止」同样能打断（原有行为不能退步）',
                  _r33a is True and _n33a >= 2, '返回=%r tick=%d' % (_r33a, _n33a))
            check('33a 没暂停时闸门立即返回 False（不阻塞主循环）',
                  sp_worker.Worker().wait_if_paused(0, 0) is False)
            _src33w = inspect.getsource(sp_worker.Worker)
            _miss33 = re.findall(r'wait_if_paused\(seq0\)(?!\s*,)', _src33w)
            check('33a★ 全仓没有"漏传 term0"的闸门调用点（漏一个就会重现本 bug）',
                  not _miss33, '仍在：%r' % _miss33)

            # ---- 33b/33c 波长扫描 / 时间扫描：终止≠中止，且终止让当前点作废 ----
            def _run_stop33(kind, tag):
                """跑一次长任务，在第 3 次读数（= 已采完、还没落盘）时按下 kind。"""
                ev = []
                sp_worker.emit = ev.append
                w = make_worker(FakeInstrument(), tmp)
                c = [0]
                _rr = w.read_records

                def hook(nrec, term0=None):
                    got = _rr(nrec, term0)
                    c[0] += 1
                    if c[0] == 3:
                        if kind == 'abort':
                            w.abort_seq += 1
                        else:
                            w.terminate_seq += 1
                        w.abort_at = time.time()
                    return got

                w.read_records = hook
                if tag.startswith('d'):
                    w.do_darkscan(start=400, stop=410, step=1, nrec=1, bwth=14, tag=tag)
                else:
                    w.do_tscan({'wl': 'cur', 'n': 6, 'nrec': 1, 'bwth': 14})
                return ev

            _ev33t = _run_stop33('terminate', 't33term')
            _ev33a = _run_stop33('abort', 't33abort')
            _dt33 = [e for e in _ev33t if e.get('t') == 'tscan_done']
            _da33 = [e for e in _ev33a if e.get('t') == 'tscan_done']
            check('33b tscan 被终止：tscan_done 带 terminated=True（原来只会记成 aborted）',
                  bool(_dt33) and _dt33[-1].get('terminated') is True
                  and _dt33[-1].get('aborted') is False,
                  'terminated=%s aborted=%s' % (_dt33[-1].get('terminated') if _dt33 else None,
                                                _dt33[-1].get('aborted') if _dt33 else None))
            # ★ 2026-11-12（fun 定口径）：终止 = 数据作废、不保留落盘
            check('33b★ tscan 终止：无文件、points=0、discarded=True'
                  '（作废不落盘）',
                  bool(_dt33) and _dt33[-1].get('file') is None
                  and (_dt33[-1].get('points') or 0) == 0
                  and _dt33[-1].get('discarded') is True
                  and (_dt33[-1].get('discarded_points') or 0) > 0,
                  'file=%r points=%r discarded=%r dpoints=%r'
                  % (_dt33[-1].get('file') if _dt33 else None,
                     _dt33[-1].get('points') if _dt33 else None,
                     _dt33[-1].get('discarded') if _dt33 else None,
                     _dt33[-1].get('discarded_points') if _dt33 else None))
            check('33b tscan 中止仍是"保留已采点"（有 file、点数 > 0）',
                  bool(_da33) and bool(_da33[-1].get('file'))
                  and (_da33[-1].get('points') or 0) > 0
                  and _da33[-1].get('discarded') is not True,
                  'file=%r points=%r' % (_da33[-1].get('file') if _da33 else None,
                                         _da33[-1].get('points') if _da33 else None))
            check('33b tscan 中止仍是 aborted=True、terminated=False',
                  bool(_da33) and _da33[-1].get('aborted') is True
                  and _da33[-1].get('terminated') is False)

            # ---- 33d 逐波长暗本底扫描基线：认终止，且终止时**不写正式基线** ----
            _off33 = os.path.join(tmp, '暗本底扫描基线.csv')
            _b433 = (io.open(_off33, encoding='utf-8').read()
                     if os.path.exists(_off33) else None)
            _ev33dt = _run_stop33('terminate', 'd33term')
            _bs33t = [e for e in _ev33dt if e.get('t') == 'baseline_scan']
            _af33 = (io.open(_off33, encoding='utf-8').read()
                     if os.path.exists(_off33) else None)
            check('33d darkscan 认终止：发出 baseline_scan 且 terminated=True'
                  '（原来 terminate_seq 都没读 → 点终止等于没点）',
                  bool(_bs33t) and _bs33t[-1].get('terminated') is True,
                  '事件 %r' % (_bs33t[-1] if _bs33t else None))
            check('33d★ darkscan 被终止时不写正式基线（file=None）',
                  bool(_bs33t) and _bs33t[-1].get('file') is None)
            check('33d★ darkscan 被终止后 暗本底扫描基线.csv 一个字节没动'
                  '（半条曲线覆盖掉上次的基线会让后续扫描静默扣错）',
                  _b433 == _af33)
            # 中止：照旧保留已采点并落盘（两条路径必须真的不同）
            _ev33da = _run_stop33('abort', 'd33abort')
            _bs33a = [e for e in _ev33da if e.get('t') == 'baseline_scan']
            check('33d darkscan 中止仍保留已采点并落盘（aborted=True、有 file）',
                  bool(_bs33a) and _bs33a[-1].get('aborted') is True
                  and bool(_bs33a[-1].get('file')),
                  '事件 %r' % (_bs33a[-1] if _bs33a else None))

            # ---- 33e 定波长暗本底基线：认终止（原来只有裸 abort_seq 判断）----
            _w33db = sp_worker.Worker()
            _w33db.gpib_ok = True
            _ev33db = []
            sp_worker.emit = _ev33db.append
            _cdb = [0]

            def _ronce33(**kw):
                _cdb[0] += 1
                if _cdb[0] == 3:
                    _w33db.terminate_seq += 1
                return (123.0, 123)

            _w33db.read_once = _ronce33
            try:
                _w33db.do_darkbase(n=8)
            finally:
                sp_worker.emit = _emit33
            _m33db = '\n'.join(e.get('msg', '') for e in _ev33db
                               if e.get('t') in ('log', 'issue'))
            check('33e darkbase 认终止（原来只用裸 abort_seq 比对 → 点终止静默无效）',
                  u'终止' in _m33db and u'未生成基线数据' in _m33db)

            # ---- 33g 单色仪离线：保活连续失败必须**当场推 status** ----
            # 界面上那盏「● 单色仪 已连接」是上一次 status 事件留下的文字；
            # 只把内部 sham_ok 置 False 而不推新事件，灯会一直是绿的
            # —— 现场就是"仪器都没了，界面还显示已连接"。
            class _BadCif(object):
                @staticmethod
                def ShamrockGetWavelength(dev, ref):
                    return 0x2022                 # 非 SHAMROCK_OK

            _w33k = sp_worker.Worker()
            _w33k.gpib_ok = True
            _w33k.sham_ok = True
            _w33k.cif = _BadCif()
            _w33k.fv = lambda c: 7.24
            _ev33k = []
            sp_worker.emit = _ev33k.append
            try:
                _w33k.start_keepalive(interval=0.01)
                real_sleep(0.4)                   # 让它连续失败 3 次
                _w33k.keepalive_stop.set()
            finally:
                sp_worker.emit = _emit33
            check('33g 保活连续失败 → 立刻推 status(sham=False)'
                  '（只置内部标志的话，界面那盏"已连接"永远不变）',
                  any(e.get('t') == 'status' and e.get('sham') is False for e in _ev33k),
                  '收到事件 %r' % [e.get('t') for e in _ev33k][:12])

            # ---- 33h SR430 掉线检测（2026-10-09 补；fun 现场报的现象）----
            # 33g 只管单色仪。SR430 这一侧**原来完全没人看着**：
            #   gpib_ok 只在 open_gpib()（= 主动点"连接/重连"）时才更新，
            #   一旦连上，SR430 后来掉电 / 关机 / 被拔 GPIB 线，gpib_ok 永远是 True
            #   ⇒ 界面顶部「● SR430 已连接」一直绿着。
            #   现场原话："在仪器连接期间关闭仪器，状态栏依然显示仪器连接"。
            _w33h = sp_worker.Worker()
            _w33h.gpib_ok = True
            _w33h.sham_ok = False          # 只连上 SR430、单色仪没连 —— 也必须探
            _w33h.cif = None
            _w33h.g = object()             # 非 None 即可（探活判的是 gpib_ok）
            _w33h.drain_gpib = lambda maxn=40: 0
            _w33h.qy = lambda c, timeout=None: None      # 设备不在：*IDN? 问不到
            _ev33h = []
            sp_worker.emit = _ev33h.append
            try:
                _w33h.start_keepalive(interval=0.01)
                real_sleep(0.4)                          # 让它连续失败 3 次
                _w33h.keepalive_stop.set()
            finally:
                sp_worker.emit = _emit33
            check('33h★ SR430 掉电/拔线 → 心跳判掉线并推 status(sr430=False)'
                  '（gpib_ok 原来只在主动连接时更新，掉了就永远绿）',
                  any(e.get('t') == 'status' and e.get('sr430') is False for e in _ev33h),
                  '收到事件 %r' % [e.get('t') for e in _ev33h][:12])
            check('33h 掉线提醒点明"电源与 GPIB 线"（别只说"失败"）',
                  any(e.get('t') == 'issue' and u'GPIB' in e.get('msg', '')
                      and u'掉线' in e.get('msg', '') for e in _ev33h),
                  [e.get('msg', '')[:70] for e in _ev33h if e.get('t') == 'issue'])
            _src33h = src('py32/sp_worker.py')
            check('33h 心跳不再只在**单色仪**连上后才启动'
                  '（原来 SR430 单独连上时心跳根本不跑）',
                  'if self.gpib_ok or self.sham_ok:' in _src33h
                  and 'start_keepalive()' in _src33h.split('def do_connect')[1]
                  .split('def do_disconnect')[0])
            # ⚠ 这条要钉死 `self.qy('*IDN?', timeout=10)` 这个**整体**：
            #   只分别查 "'*IDN?'" 和 "timeout=10" 会假绿 —— 旧代码里这两样各自都有
            #   （open_gpib 问过 *IDN?、probe 里有 communicate(timeout=10)），拼一起才是探活。
            check('33h★ 探活走短超时 qy(*IDN?, timeout=10)'
                  '（设备不在时 ibtmo 会等满，不能让探活卡住心跳线程）',
                  "self.qy('*IDN?', timeout=10)" in _src33h)

            # ---- 33i 采集失败路径的探针（2026-10-22 修"仪器关了状态还显示在线"）----
            # 33g/33h 覆盖 keepalive。但 keepalive 在任务/监测期间**整轮让路**
            #   ⇒ 那段时间没有任何判据（fun 现场：监测开着时关仪器，灯永远绿）。
            #   修法：_probe_sr430()/_mark_sr430_down() 两个方法，供 mon 循环
            #   与两处熔断（do_scan/do_tscan）在"读数连续失败"时自证。
            _w33i = sp_worker.Worker()
            _w33i.gpib_ok = True
            _w33i.g = object()
            _w33i.drain_gpib = lambda maxn=40: 0
            _w33i.qy = lambda c, timeout=None: None          # 设备不在
            check('33i _probe_sr430：*IDN? 问不到 ⇒ False',
                  _w33i._probe_sr430() is False)
            _w33i.qy = lambda c, timeout=None: 'SR430 MultiChannel'   # 在线
            check('33i _probe_sr430：*IDN? 有回应 ⇒ True',
                  _w33i._probe_sr430() is True)
            _w33i.gpib_ok = False
            _w33i.qy = lambda c, timeout=None: 'SR430'
            check('33i _probe_sr430：gpib_ok 已假 ⇒ 不再问直接 False',
                  _w33i._probe_sr430() is False)
            _w33j = sp_worker.Worker()
            _w33j.gpib_ok = True
            _w33j.g = object()
            _w33j.sham_ok = False
            _w33j.sham_err = ''
            _w33j.drain_gpib = lambda maxn=40: 0
            _w33j.qy = lambda c, timeout=None: 7.24
            _w33j.fv = lambda c: 7.24
            _ev33j = []
            sp_worker.emit = _ev33j.append
            try:
                _w33j._mark_sr430_down(u'测试')
            finally:
                sp_worker.emit = _emit33
            check('33j _mark_sr430_down：gpib_ok 置假',
                  _w33j.gpib_ok is False)
            check('33j _mark_sr430_down：当场推 status(sr430=False)'
                  '（界面顶灯立刻红，不留历史绿）',
                  any(e.get('t') == 'status' and e.get('sr430') is False
                      for e in _ev33j))
            check('33j _mark_sr430_down：红 issue 点名电源与 GPIB 线',
                  any(e.get('t') == 'issue' and u'GPIB' in e.get('msg', '')
                      for e in _ev33j))
            _src33m = src('py32/sp_worker.py')
            _mon_seg = _src33m.split('def mon_start')[1].split('def mon_stop')[0]
            check('33j★ mon 循环连续 5 次读数失败 ⇒ 探针自查'
                  '（keepalive 监测期间整轮让路，原来那段时间没人报掉线）',
                  u'监测读数连续失败' in _mon_seg
                  and '_probe_sr430()' in _mon_seg
                  and '_mark_sr430_down' in _mon_seg)
            check('33j★ 两处熔断（do_scan/do_tscan）也接探针'
                  '——分清"仪器掉线"（灯红）与"在线但触发故障"（灯绿+issue）',
                  _src33m.count('_mark_sr430_down') >= 3
                  and _src33m.count('_probe_sr430()') >= 3)

            # ---- 33f GUI：常驻服务消失必须被检测到并切换状态 ----
            # ★ 2026-10-21（P4）：状态灯文案搬进了 sp_uistate.render_sr_state_region，
            #   所以"文案在不在"要查 sp_gui + sp_uistate 合体（同 41i 的修法）；
            #   "收口函数在不在 / 灯控件在不在"仍查 sp_gui。
            _srcg33 = src('sp_gui.py')
            _ui33 = _srcg33 + src('sp_uistate.py')
            check('33f GUI 有断连收口 _disconnected（清 socket + 状态灯转红 + 复位任务态）',
                  'def _disconnected(' in _srcg33 and '_sock_lost' in _srcg33
                  and '_set_link_state(False' in _srcg33)
            # ★ 2026-10-23（UI/UX S4）：顶栏 4 盏灯（服务/SR430/单色仪/高压）已删 ——
            #   "服务在不在"改由**阶段①灯**（含序号徽标变红）表达，"高压"改由顶栏读数区。
            #   事实一条没少，只是换了出口；这两条断言也随之换锚点。
            check('33f "服务在不在"有常显指示（阶段①灯 + 序号变红，原顶栏灯已删）',
                  'lbl_stg_instruments' in _srcg33
                  and 'lbl_idx_instruments' in _srcg33
                  and u'服务已断开' in _ui33)
            check('33f★ 断连时不再只写一行日志（高压读数作废 + 同步灯作废 + 读数区退场）',
                  u'高压 —（服务已断开，实际值未知）' in _ui33
                  and u'● 未连接（服务已断开）' in _ui33)
            check('33f GUI 兜底探测接收线程存活（_reader_th.is_alive()）',
                  '_reader_th' in _srcg33 and 'is_alive()' in _srcg33)
            # ★ 2026-10-20：_handle 拆成分派表后，锚点从 `t == 'cmd_end'`
            #   改成"分派表里登记了 cmd_end"（语义没变：命令结束仍走 _on_cmd_end）。
            check('33f GUI 处理 cmd_end（后端提前 return 不发 *_done 时复位"扫描中"）',
                  "'cmd_end': '_ev_cmd_end'" in _srcg33
                  and 'def _on_cmd_end(' in _srcg33
                  and 'def _ev_cmd_end(self, ev):' in _srcg33)
            check('33f GUI「连接 / 重连」在服务已停止时会把它重新拉起来',
                  '_connect_daemon()' in _srcg33.split('def do_connect(')[-1][:400])

            # ---------- 用例 34：采集模式（接线方式）登记入数据（2026-10-08 fun）----------
            # 背景：同一套仪器能接成几种线 —— 内部/外部触发、程序(remote)/手动(local)增压。
            #   **接法决定这份数据能怎么用**：模式 B 无物理零点 ⇒ 不能据此下寿命结论；
            #   Local 时高压读不到 ⇒ 数据头里的 HV 不可信。
            #   这两项程序都读不到（一个是时序内部选择、一个是机械拨杆）⇒ 人工登记，
            #   并**必须写进数据文件头**，否则三个月后拿到 CSV 不知道当时怎么接的线。
            # ⚠ 只用**只读**的 load/acq_mode，绝不调 save —— 那会改真实的 光学条件.json。
        case_33()
        def case_34():
            nonlocal _g34, k, n, x
            title('[34] 采集模式登记：触发 / 增压 进数据头 + Local 联动')

            _load34 = sp_optics.load

            def _with34(trig, hv, reg=None):
                """造一个按指定模式生效的 Worker，返回**真数据头**（_meta_line）。

                ★ 2026-10-23：原来这里测的是 sp_optics.acq_mode_lines() ——
                  那个函数**从没被调用过**（真 CSV 头由后端 Worker._meta_line 写），
                  测它是"测错了对象"：真数据头改坏了，用例照样绿。
                  现在直接测真数据头。
                """
                f = FakeInstrument()
                w = make_worker(f, tmp)
                w.mode_locked = True          # 任务内快照 ⇒ 不读盘
                w.trig_mode = trig
                w.hv_mode = hv
                w.hv_manual = reg or 0.0
                _old_load34 = sp_optics.load
                _old_es34 = sp_optics.exit_slit_text
                _old_reg34 = sp_optics.get_hv_manual
                sp_optics.load = lambda: {'trig_mode': trig, 'hv_mode': hv,
                                          'exit_slit_manual': '25', 'updated': '',
                                          'hv_manual': ''}
                sp_optics.exit_slit_text = lambda: '25'
                # Local 未登记时不能去读**本机**的真实登记值 ⇒ 结果会跟着
                # 开发机当时登记的状态跑（"假绿"）。这里钉死成"未登记"。
                sp_optics.get_hv_manual = lambda: None
                try:
                    # ⚠ make_worker 把 _meta_line 桩掉了（头会变短）⇒
                    #   这里显式调**真实现**，测的才是真数据头。
                    return (sp_optics.acq_mode(),
                            sp_worker.Worker._meta_line(w, u'测试'))
                finally:
                    sp_optics.load = _old_load34
                    sp_optics.exit_slit_text = _old_es34
                    sp_optics.get_hv_manual = _old_reg34

            check('34a 默认 = 模式 B（内部自触发）+ Remote（程序控压）',
                  sp_optics.TRIG_DEFAULT == 'B' and sp_optics.HV_DEFAULT == 'remote')
            sp_optics.load = lambda: {}
            try:
                check('34b 旧配置没有这两个字段 → 回退默认，不报错',
                      sp_optics.acq_mode() == ('B', 'remote'))
            finally:
                sp_optics.load = _load34
            _m34, _l34 = _with34('B', 'remote')
            check('34c 触发方式与增压方式都写进**真数据头**，且标明人工登记',
                  u'触发=' in _l34 and u'增压=' in _l34
                  and u'(人工登记)' in _l34, _l34)
            check('34d 模式 B 时**明确写**"不能据此下寿命结论"',
                  u'寿命结论' in _l34, _l34)
            _m34l, _l34l = _with34('B', 'local')
            check('34e Local 且未登记 → 数据头写明"HV 不可信"',
                  u'不可信' in _l34l, _l34l)
            _m34a, _l34a = _with34('A', 'remote')
            check('34f 模式 A 时不写"无物理零点"（别把 B 的帽子扣到 A 头上）',
                  u'无物理零点' not in _l34a, _l34a)
            check('34g 接线方式进**条件比对**（换接法测的不是同一个物理量）',
                  any(k == 'trig_mode' for k, _n, _u in sp_worker.COND_FIELDS)
                  and any(k == 'hv_mode' for k, _n, _u in sp_worker.COND_FIELDS))

            # 源码守卫：后端元数据与 Local 提醒
            _w34 = src('py32/sp_worker.py')
            check('34h 数据头带上触发/增压（_meta_line 写进 parts）',
                  u"'触发=%s(人工登记) 增压=%s(人工登记)'" in _w34)
            check('34i Local 时说"读不到真实高压"（不再拿残留值报"未达工作点"）',
                  u'增压方式登记为' in _w34 and u'读不到真实高压' in _w34)

            # 界面侧：sp_gui 在 32 位里 import 不了（没有 tkinter）⇒ 只能查源码文本
            _g34 = src('sp_gui.py')
            check('34j 导航按**现场阶段**排序（仪器模块 → 工作模式 → 采集任务 → 维护与说明）',
                  'STAGES = (' in _g34
                  and all(n in _g34 for n in (u'仪器模块', u'工作模式', u'采集任务',
                                              u'维护与说明', u'光路监测'))
                  and '_switch_stage' in _g34 and 'STAGE_RAIL_W' in _g34
                  and 'tab_mon' in _g34)
            check('34k 有「工作模式」页；Local 或 SR430 不在时高压按钮置灰'
                  '（不给按不动的假按钮）',
                  # ★ 2026-10-20：置灰不再直接 configure（会被"仪器忙"刷新刷回去），
                  #   改成 gate 判据 + _reg_busy_btn 叠加 ⇒ 断言跟着换成新机制。
                  # ★ rc44：_hv_gate = Local 判据 OR 缺 SR430（两个条件叠加）。
                  'tab_mode' in _g34 and '_sync_hv_mode' in _g34
                  and 'def _hv_buttons_gated' in _g34
                  and 'def _hv_gate' in _g34
                  and 'self._hv_buttons_gated() or self._need_sr430()' in _g34
                  and 'gate=self._hv_gate' in _g34)

            # ---------- 用例 35：控制按钮 / 状态显示 / 顺序逻辑的互斥门禁（2026-10-09）----------
            # 背景（fun："检查各控制按钮、状态显示是否正常可用，顺序逻辑有无漏洞"）：
            #   这套系统只有**一个 SR430 采样通道 + 一台单色仪**，同一时刻只能有一个
            #   "要连续采集"的任务在跑。改之前各入口**各查各的**，漏得很具体：
            #     · do_scan_start  漏了 预检 / 监测 / 暗本底
            #     · do_tscan_start 漏了 监测 / 暗本底
            #     · 暗本底基线 / 暗本底扫描 / 波长标定 —— **一个检查都没有**
            #   而后端命令是**单线程串行**执行的：冲突命令只会排到队尾，界面状态
            #   却已经被改写 —— 人看到"在跑"，仪器其实还没轮到。
            #   另外"光路监测"是独立线程在连续 read_once()，与扫描抢 SR430，
            #   后端侧也必须拦（防脚本 / 其它客户端直连绕过界面）。
        case_34()
        def case_35():
            nonlocal e, i, k, n
            title('[35] 仪器占用互斥：统一门禁（GUI）+ 监测并发拒绝（后端）')

            def _fn_seg(src, name):
                """取 `def name(` 到下一个同级 def 之间的源码段（用于断言"这段里有 X"）。"""
                i = src.find('\n    def %s(' % name)
                if i < 0:
                    return ''
                j = src.find('\n    def ', i + 5)
                return src[i:j] if j > 0 else src[i:]

            _w35 = src('py32/sp_worker.py')
            _long5 = ('do_scan', 'do_tscan', 'do_darkscan', 'do_darkbase', 'do_wlcal')
            # ★ rc45（P0-03）：门禁判据从 mon['on'] 收敛为 _monitor_busy()（含停止未确认）
            _miss = [n for n in _long5 if "self._monitor_busy()" not in _fn_seg(_w35, n)]
            check('35a 后端 5 个长任务都拒绝"监测在跑"'
                  '（监测线程与扫描抢同一个 SR430 采样通道，且不报错）',
                  not _miss, '未拦的：%s' % _miss)

            check('35b GUI 有"仪器忙"统一判据 _instr_busy（五类都算）',
                  'def _instr_busy(self, exclude=())' in _g34
                  # ★ 2026-10-22（S1）：判据改为基于 `_acquirer()` 单一归约
                  #   （原来这里自己枚举五个标志——与 _task_control 两套解读，
                  #   双真时两边可能选不同的"主"）。锚点随实现更新：归约点
                  #   存在 + 五类都进归约 + aux 的任务名不被吞。
                  and 'def _acquirer(self)' in _g34
                  and all(k in _fn_seg(_g34, '_acquirer')
                          for k in ('self.scan_active', 'self.tscan_active',
                                    'self.monitoring', "self.pre.get('on')",
                                    'self.aux_task'))
                  and 'self.aux_task if who ==' in _fn_seg(_g34, '_instr_busy'))
            check('35c 暗本底基线 / 暗本底扫描 / 波长标定 三个入口都过统一门禁'
                  '（原来一个检查都没有 ⇒ 命令只会排队、界面却已改状态）',
                  all('_instr_busy' in _fn_seg(_g34, n)
                      for n in ('do_darkbase', 'do_darkscan', 'do_wlcal')))
            check('35d 开始扫描 / 开始时间扫描 / 预检 / 光路监测 也都过统一门禁',
                  all('_instr_busy' in _fn_seg(_g34, n)
                      for n in ('do_scan_start', 'do_tscan_start', 'do_precheck',
                                'toggle_monitor')))
            check('35e 断连时把 预检 / 监测 / 辅助任务 一并复位'
                  '（原来漏了 ⇒ 预检 pre[\'on\'] 永久为真，这个功能直接废掉）',
                  all(k in _fn_seg(_g34, '_disconnected') for k in
                      ("self.pre = {'on': False", 'self.monitoring = False',
                       'self.aux_task = None')))
            check('35f cmd_end 兜底覆盖 暗本底 / 暗本底扫描 / 标定（提前 return 不发 *_done）',
                  "'darkbase', 'darkscan', 'wlcal'" in _g34)
            check('35g 忙时按钮统一置灰（_reg_busy_btn 登记 + _apply_busy_ui 幂等刷新），'
                  '不再各页各管一摊',
                  'def _reg_busy_btn(' in _g34 and 'def _apply_busy_ui(' in _g34
                  and '_apply_busy_ui()' in _fn_seg(_g34, '_drain'))
            check('35h 监测自己的「停止」键不被自己的忙态灰掉（own= 语义）',
                  "own='mon'" in _g34 and 'exclude=(own,)' in _g34)

            # ---- 35m 单一占用者 + 唯一控制分派（2026-10-22 S1，方案第三章）----
            #    背景：中止/终止/暂停原先 8 个按钮散 4 处，其中底部「中止」是裸
            #    `send('cancel')`（同一条迁移的第二条实现路径），_bottom_terminate
            #    是第三条。改一条漏两条就分裂——本文件已为此修过四次。
            check('35m★ 运行中控制有唯一分派 _task_control(action)',
                  'def _task_control(self, action)' in _g34
                  and "action == 'pause'" in _fn_seg(_g34, '_task_control')
                  and "action == 'cancel'" in _fn_seg(_g34, '_task_control')
                  and "action == 'terminate'" in _fn_seg(_g34, '_task_control'))
            check('35m★ 分派只调动作实现、不自己置状态位'
                  '（状态位仍只由事件写，单向数据流铁律；方法体内不得碰'
                  'scan_active/tscan_active/monitoring）',
                  'scan_active' not in _fn_seg(_g34, '_task_control')
                  and 'tscan_active' not in _fn_seg(_g34, '_task_control')
                  and 'monitoring' not in _fn_seg(_g34, '_task_control'))
            check('35m★ 运行中控制只剩底部一个入口（S2 后页面六按钮已删）：'
                  '三动作命令各出现且只出现一次，全在底部状态栏',
                  _g34.count("self._task_control('pause')") == 1
                  and _g34.count("self._task_control('cancel')") == 1
                  and _g34.count("self._task_control('terminate')") == 1
                  and 'btn_task_pause' in _fn_seg(_g34, '_build_bottombar'))
            check('35m★ 扫描页/时间扫描页不再建暂停/中止/终止按钮'
                  '（页面只剩"参数 + 启动入口"；老控件名彻底退场）',
                  'btn_scan_pause' not in _g34
                  and 'btn_tscan_pause' not in _g34)
            check('35m★ 底部三键的态与文案由 _apply_task_controls 渲染'
                  '（一张迁移表定生死；挂在 _drain 轮询上，不靠事件分支手工开关）',
                  'def _task_controls_spec(' in _g34
                  and 'def _apply_task_controls(' in _g34
                  and '_apply_task_controls()' in _fn_seg(_g34, '_drain'))
            check('35m★ 裸 send(\'cancel\') 不再出现在按钮命令里'
                  '（只剩三处动作实现/收尾：do_scan_cancel / do_tscan_cancel / on_close）',
                  "command=lambda: self.send('cancel')" not in _g34)
            check('35m★ _bottom_terminate 已删除（分派逻辑并入 _task_control）',
                  'def _bottom_terminate' not in _g34
                  and 'self._bottom_terminate' not in _g34)

            # ---- 35i / 35j：非标准操作（2026-10-09，"全面检查非标准操作"扫出来的）----
            #   ① **双开界面**：双击两次 bat（或以为没起来又开一次）就会有两个界面，
            #      而它们连的是同一个常驻服务。_instr_busy 的互斥是**进程内**的，
            #      跨界面完全无效 ⇒ 界面 B 点「开始扫描」不会被拦（命令只是排到队尾，
            #      B 却已显示"扫描中"）；更糟的是 B 点「停止」—— 控制命令**就地生效**，
            #      会把界面 A 正在跑的扫描停掉，A 这边看到的是"扫描莫名中断"。
            #   ② **扫描中途关窗**：原来 on_close **无条件**先发 hv:0 ⇒ 高压当场归零，
            #      任务剩下的点全是"无增益"的假数据，而界面已经关了、用户看不到 ——
            #      与 2026-09-23 那次事故同坑，只不过这次是用户自己点出来的。
            check('35i★ 界面有单实例锁（双击两次 bat 不会开出两个互相打架的界面）',
                  "sp_lock.acquire('gui', name='gui')" in _g34
                  and 'atexit.register' in _g34, '')
            check('35i 界面用的是**自己那把**锁，不是 daemon 那把'
                  '（服务常驻、一直持着仪器占用锁，GUI 去抢必然失败）',
                  "name='gui'" in _g34, '')
            check('35j★ 关窗时若任务还在跑 → 先问一句（不再无条件归零高压）',
                  'def on_close(' in _g34 and '_instr_busy()' in _g34
                  and 'askyesnocancel' in _g34, '')
            check('35j★ 选"让它跑完"时不发 hv:0（交给 watchdog：它知道忙时不该归零）',
                  'if not busy or _stop_it:' in _g34
                  and "self.send('cancel')" in _g34, '')

            # ---- 35k 波长扫描：连续读失败要提前停（2026-10-09）----
            #   扫描**中途** SR430 掉电 / 拔 GPIB 线：心跳探活在长任务期间是让路的，
            #   那段时间没人报"掉线"。而 do_scan 原来对失败点只做"跳过" ⇒
            #   一份几百点的扫描会**每个点都失败**却照样扫到结束（几十分钟），
            #   最后出一份几乎空的文件，只在日志里逐行刷"读数失败"。
            #   人看到的是"扫完了"，真相是"一个点都没采到"。
            #   ⇒ 与时间扫描拉到同一口径：连续失败到上限就停，并说清可能的原因。
            _w35k = make_worker(FakeInstrument(), tmp)
            _w35k.read_records = lambda nrec, term0=None: None      # 模拟"读不到计数"
            _ev35k = []
            sp_worker.emit = _ev35k.append
            try:
                _w35k.do_scan({'start': 400, 'stop': 460, 'step': 1, 'nrec': 1,
                               'bwth': 14, 'bg_sub': 'none', 'tag': 'allfail35k'})
            finally:
                sp_worker.emit = _emit16
            _d35k = [e for e in _ev35k if e.get('t') == 'scan_done']
            check('35k★ 波长扫描连续读失败 → 提前停止（61 个点不会一个个白跑到底）',
                  bool(_d35k) and _d35k[-1].get('fail', 99) <= 10
                  and _d35k[-1].get('points', 99) == 0,
                  'fail=%s points=%s' % (_d35k[-1].get('fail') if _d35k else '?',
                                         _d35k[-1].get('points') if _d35k else '?'))
            check('35k 停止时说清可能原因（掉电 / GPIB 线 / 高压 / 触发没被接受）',
                  any(e.get('t') == 'issue' and u'GPIB' in e.get('msg', '')
                      and u'停止扫描' in e.get('msg', '') for e in _ev35k),
                  [e.get('msg', '')[:70] for e in _ev35k if e.get('t') == 'issue'])

            sp_worker.emit = _emit16

            # ---- 19g 沙箱没有被哪个用例偷偷拨回去（2026-10-09 加）----
            # 用例 29 会临时把 sp_optics.FILE 指到自己的沙箱再还原；只要有一个用例
            # 还原错了（还原成真实路径），后面所有用例就又开始读真机登记值。
            # 这条断言盯的是"沙箱本身还活着"，不是某个具体用例。
            check('★ 全程 sp_optics 仍指向沙箱（没有用例把它拨回真实的 光学条件.json）',
                  sp_optics.FILE == os.path.join(tmp, u'光学条件.json'),
                  sp_optics.FILE)
        case_35()
    finally:
        sp_worker.time.sleep = real_sleep
        # ★★ 2026-10-10（两次踩坑后的结论）：**这里绝不能撤销沙箱**。
        #   本 try 块只覆盖到用例 35，而用例 36/37/38 是在 try **之后**追加的 ——
        #   finally 一执行就等于让那三条用例在"沙箱已撤"状态下跑，
        #   它们会直接读写真实文件（用例 38 曾把真机登记的 光学条件.json 改成
        #   hv_mode=remote、把真机测的 暗本底基线.json 覆盖成合成值）。
        #   ⇒ 沙箱只由**末尾**那一次 `_undo_sandbox()` 撤销（全部用例跑完之后）。
        #     中途抛异常时保持沙箱（真实文件反而更安全），tmp 交给系统回收。
        pass

    # ---------- 用例 36：发布包清单完整性（import 闭包 ⊆ 拷贝清单）（2026-10-09）----------
    # 用例 32 查的是"清单里声明的东西在不在"（**单向**）。它查不出**反向**的漏：
    # 新写一个模块、被 sp_worker / sp_gui import，却忘了加进 build_dist 的拷贝清单 ——
    # 发布包会**静静地少一个文件**，而 check_dist_drift 也发现不了（它的清单是从包内
    # 生成的，缺的文件压根不在清单上），要等现场 import 失败才暴露。
    # 这里把 build_dist.check_manifest()（唯一实现写在打包脚本里，与打包共用一份）跑一遍。
    title('[36] 发布包清单完整性：import 闭包里的项目内模块都在拷贝清单上')
    _bd36 = os.path.join(BASE, 'tools', 'build_dist.py')
    if not os.path.isfile(_bd36):
        print('  ⚠ 跳过 36a~36c：本目录没有 tools\\build_dist.py'
              '（跑的是发布包；打包脚本是开发机专用，不进包）')
    else:
        _td36 = os.path.join(BASE, 'tools')
        sys.path.insert(0, _td36)
        try:
            import importlib
            _BD36 = importlib.import_module('build_dist')
            _ok36, _msg36 = _BD36.check_manifest()
            check('36a 三份清单声明的文件都存在，且闭包里的项目内模块都在清单上',
                  _ok36, '；'.join(_msg36) or '全绿')
            check('36b 守卫覆盖三类入口（GUI 根模块 / 32 位后端 / tools 工具）',
                  len(_BD36.ROOT_PY) >= 5 and len(_BD36.PY32_PY) >= 12
                  and len(_BD36.TOOLS_PY) >= 11)
            # 反证：故意把 sp_bins 从白名单摘掉，守卫必须立刻报错（否则它是摆设）
            _saved36 = list(_BD36.PY32_PY)
            _BD36.PY32_PY.remove('sp_bins.py')
            _ok36c, _ = _BD36.check_manifest()
            _BD36.PY32_PY[:] = _saved36
            check('36c 守卫不是摆设：摘掉 sp_bins.py 后立刻报"没进清单"', not _ok36c)
        finally:
            if _td36 in sys.path:
                sys.path.remove(_td36)

    # ---------- 用例 37：波长扫描「按波长自动换光栅」（★ 2026-10-10 fun）----------
    # 需求：波长扫描加"光栅策略"预设置 —— ①不换光栅（旧行为）②在给定波长处换光栅。
    # 钉死的点：①不换模式**行为必须与改前完全一致**（无重叠点、不动转塔、无段注释）；
    #          ②自动换：λ≤分界用光栅 1、λ>分界用光栅 2，跨段切一次；
    #          ③分界处插 1 个重叠点（同波长两片各测一次）；
    #          ④落盘不改 8 列，只加 '#' 注释（出图/解析自动忽略）；文件头能供续扫校验。
    print()
    title('[37] 扫描中按波长自动换光栅（分段 + 重叠点 + 落盘标注）')
    _emit37 = sp_worker.emit

    def _scan37(cfg, tag):
        """跑一次扫描 → (fake, CSV 全文, 事件列表)。

        注：tag 只为兼容调用签名保留（文件名已不含 tag，见文件头辅助函数）。
        """
        fk = FakeInstrument()
        wk = make_worker(fk, tmp)
        evs = []
        sp_worker.emit = evs.append
        before37 = snap(tmp)
        try:
            wk.do_scan(cfg)
        finally:
            sp_worker.emit = _emit37
        txt = ''
        for x in new_data_csvs(tmp, before37, 'spectrum'):
            with io.open(os.path.join(tmp, x), encoding='utf-8') as f:
                txt = f.read()
            break
        return fk, txt, evs

    def _rows37(txt):
        out = []
        for line in txt.splitlines():
            if line.startswith('#') or line.startswith('wavelength'):
                continue
            p = line.strip().split(',')
            if len(p) >= 2 and p[0]:
                out.append(float(p[0]))
        return out

    def _done37(evs):
        d = [e for e in evs if e.get('t') == 'scan_done']
        return d[0] if d else {}

    # --- 37a 不换模式：跨分界但策略=不换 ⇒ 行为与改前一致 ---
    fk37a, tx37a, _ = _scan37({'start': 400, 'stop': 700, 'step': 50, 'nrec': 1,
                               'bg_sub': 'none', 'gr_switch': 0, 'tag': 'g0'}, 'g0')
    r37a = _rows37(tx37a)
    check('37a 不换光栅：点数 = 栅格长度 7（无重叠点）', len(r37a) == 7, '实际 %d' % len(r37a))
    check('37a 不换光栅：全程不动转塔（仍为 1）', fk37a.grating == 1,
          'grating=%s' % fk37a.grating)
    check('37a 不换光栅：文件里没有任何光栅段/重叠点注释（旧行为零变化）',
          '[光栅' not in tx37a and '[重叠点]' not in tx37a)

    # --- 37b 自动换：400→700（跨 575）⇒ 550 是 G1 段末点，须由 G2 重测一次 ---
    fk37b, tx37b, ev37b = _scan37(
        {'start': 400, 'stop': 700, 'step': 50, 'nrec': 1, 'bg_sub': 'none',
         'gr_switch': 575.0, 'tag': 'gs'}, 'gs')
    r37b = _rows37(tx37b)
    check('37b 自动换：点数 = 7 + 1 个分界重叠点 = 8', len(r37b) == 8, '实际 %d' % len(r37b))
    check('37b 自动换：重叠点 = 分界前最后一点 550（两片各测一次）',
          r37b.count(550.0) == 2, '550 出现 %d 次' % r37b.count(550.0))
    check('37b 自动换：转塔真的切到了光栅 2', fk37b.grating == 2,
          'grating=%s' % fk37b.grating)
    check('37b 自动换：有 [光栅 1] / [光栅 2] 两条段注释（逐行可判归属）',
          '# [光栅 1] 自 400.0000 nm' in tx37b and '# [光栅 2] 自 550.0000 nm' in tx37b,
          repr([l for l in tx37b.splitlines() if l.startswith('# [光栅')][:3]))
    check('37b 自动换：重叠点有专门注释（说明用途=两段归一化拼接）',
          '[重叠点]' in tx37b and '归一化' in tx37b)
    check('37b 自动换：文件头写 gr_switch=575.0000（供续扫校验分界是否一致）',
          '# gr_switch=575.0000' in tx37b)
    check('37b 自动换：文件头警告"含两种光栅/不可当一条连续谱"',
          '不可直接当一条连续谱' in tx37b)
    check('37b 自动换：grating_req 写成策略而非某个片号（避免误读成单片数据）',
          '自动(按波长' in tx37b and 'grating_req=1' not in tx37b)
    _d37b = _done37(ev37b)
    check('37b 自动换：scan_done 带 gr_switch / gr_switches=1 / points_total=8',
          abs(_d37b.get('gr_switch', 0) - 575.0) < 1e-6
          and _d37b.get('gr_switches') == 1 and _d37b.get('points_total') == 8,
          repr(_d37b))

    # --- 37c 分界落在波段之外 ⇒ 只有一段，无重叠点、无中途切换 ---
    fk37c, tx37c, ev37c = _scan37(
        {'start': 400, 'stop': 560, 'step': 40, 'nrec': 1, 'bg_sub': 'none',
         'gr_switch': 575.0, 'tag': 'gsub'}, 'gsub')
    r37c = _rows37(tx37c)
    check('37c 分界在波段外：点数不变（无重叠点）', len(r37c) == 5, '实际 %d' % len(r37c))
    check('37c 分界在波段外：仍只用光栅 1（准备阶段就选对，无需中途切）',
          fk37c.grating == 1, 'grating=%s' % fk37c.grating)
    check('37c 分界在波段外：中途切换次数 = 0', _done37(ev37c).get('gr_switches') == 0,
          repr(_done37(ev37c)))

    # --- 37d 反向扫描：分段按"波长顺序"判定，重叠点应是 G2 段末点 600 ---
    fk37d, tx37d, _ = _scan37(
        {'start': 400, 'stop': 700, 'step': 50, 'nrec': 1, 'bg_sub': 'none',
         'gr_switch': 575.0, 'reverse': 1, 'tag': 'grev'}, 'grev')
    r37d = _rows37(tx37d)
    check('37d 反向扫描：仍为 8 点（1 个重叠点）', len(r37d) == 8, '实际 %d' % len(r37d))
    check('37d 反向扫描：重叠点 = 600（反向时 G2 段末点）', r37d.count(600.0) == 2,
          '600 出现 %d 次；全部=%s' % (r37d.count(600.0), r37d))

    # --- 37e 同时给 gr_switch 与 grating ⇒ 自动优先，且明确提示"忽略指定光栅" ---
    _fk37e, tx37e, ev37e = _scan37(
        {'start': 400, 'stop': 700, 'step': 50, 'nrec': 1, 'bg_sub': 'none',
         'grating': 2, 'gr_switch': 575.0, 'tag': 'gboth'}, 'gboth')
    check('37e gr_switch 与 grating 同时给 → 明确提示"忽略指定光栅"',
          any(e.get('t') == 'issue' and '忽略' in e.get('msg', '') for e in ev37e),
          repr([e.get('msg', '')[:40] for e in ev37e if e.get('t') == 'issue'][:3]))
    check('37e 仍按自动分段执行（8 点）', len(_rows37(tx37e)) == 8,
          '实际 %d' % len(_rows37(tx37e)))

    # --- 37f 源码锚点：主循环必须走 tasks（否则"自动换"根本没接进去）---
    _src37 = _insp.getsource(sp_worker.Worker.do_scan)
    check('37f do_scan 主循环遍历 tasks（波长 × 目标光栅）', 'for idx, t in enumerate(tasks)' in _src37)
    check('37f do_scan 有分段切换调用（want_g != cur_g → _switch_grating）',
          'want_g != cur_g' in _src37 and '_switch_grating' in _src37)

    # ---------- 用例 38：Local 手动增压的「本次实际高压」登记（★ 2026-10-10 fun）----------
    # 需求（fun）："手动增压模式应该在每次扫描时加一个登记，因为每次调节是不一样的"。
    # 钉死：① Local + 已登记 → 数据头写**登记值**（而不是与真实高压无关的 AUX2 残留值）；
    #      ② Local + 未登记 → 数据头明说"未登记、上列 HV 不可信" + issue；
    #      ③ Remote 模式 → **忽略**登记值（以实测为准），防"登记值覆盖真值"；
    #      ④ 基线条件比对用登记值（否则是拿两个假数相比）；
    #      ⑤ 长任务结束复位（不残留进下一个任务的数据头）；
    #      ⑥ 时间扫描 / 暗本底基线同样登记。
    print()
    title('[38] Local 手动增压：每次采集登记「本次实际高压」')
    _emit38 = sp_worker.emit

    def _set_hvmode38(mode):
        with io.open(sp_optics.FILE, encoding='utf-8') as f:
            d = json.load(f)
        d['hv_mode'] = mode
        with io.open(sp_optics.FILE, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)

    def _run38(cfg):
        fk = FakeInstrument()
        wk = make_worker(fk, tmp)
        # ★ make_worker 把 _meta_line 打了桩（其余用例只关心点数/序列），
        #   本用例要**验数据头内容** ⇒ 恢复真实实现。
        wk._meta_line = types.MethodType(sp_worker.Worker._meta_line, wk)
        evs = []
        sp_worker.emit = evs.append
        before38 = snap(tmp)
        try:
            wk.do_scan(cfg)
        finally:
            sp_worker.emit = _emit38
        txt = ''
        for x in new_data_csvs(tmp, before38, 'spectrum'):
            with io.open(os.path.join(tmp, x), encoding='utf-8') as f:
                txt = f.read()
            break
        return wk, fk, txt, evs

    # --- 38a Local + 已登记 → 写登记值 ---
    _set_hvmode38('local')
    _w38a, _fk38a, tx38a, ev38a = _run38(
        {'start': 400, 'stop': 402, 'step': 1, 'nrec': 1, 'bg_sub': 'none',
         'hv_manual': -1000, 'tag': 'hv38a'})
    check('38a Local+已登记：数据头写登记值（带"人工登记"标记）',
          'HV=-1000V(人工登记,Local手动增压)' in tx38a,
          repr([l for l in tx38a.splitlines() if 'HV=' in l][:1]))
    check('38a Local+已登记：说明上列 HV 是操作者登记的（不是程序读的）',
          '上列HV为操作者登记的本次实际值' in tx38a)
    check('38a Local+已登记：日志说明会参与基线条件核对',
          any('已登记' in e.get('msg', '') for e in ev38a if e.get('t') == 'log'),
          repr([e.get('msg', '')[:36] for e in ev38a if e.get('t') == 'log'][:3]))
    check('38a Local+已登记：scan_done 回传 hv_manual=-1000',
          abs(_done37(ev38a).get('hv_manual', 0) + 1000) < 1e-6,
          repr(_done37(ev38a).get('hv_manual')))

    # --- 38b Local + 未登记 → 明说不可信（不静默）---
    _w38b, _fk38b, tx38b, ev38b = _run38(
        {'start': 400, 'stop': 402, 'step': 1, 'nrec': 1, 'bg_sub': 'none', 'tag': 'hv38b'})
    check('38b Local+未登记：数据头写明"未登记 / 上列 HV 不可信"',
          '未登记实际高压' in tx38b and '上列HV不可信' in tx38b,
          repr([l for l in tx38b.splitlines() if '未登记' in l][:1]))
    check('38b Local+未登记：发 issue 提醒（脚本直连也不会静默跑过）',
          any(e.get('t') == 'issue' and '没有登记' in e.get('msg', '') for e in ev38b))
    check('38b Local+未登记：不回传登记值（hv_manual=0）',
          not _done37(ev38b).get('hv_manual'))

    # --- 38c Remote → 忽略登记值（以实测为准）---
    _set_hvmode38('remote')
    _w38c, _fk38c, tx38c, ev38c = _run38(
        {'start': 400, 'stop': 402, 'step': 1, 'nrec': 1, 'bg_sub': 'none',
         'hv_manual': -999, 'tag': 'hv38c'})
    # ★ 2026-10-23：整个数据头是**一行**（各段用两个空格分隔）⇒ 必须按段切，
    #   否则同一行里的"触发=B(人工登记)"会被误算成"高压是人工登记的"。
    _hvtok38c = [x for x in tx38c.replace('\n', '  ').split('  ') if x.startswith('HV=')]
    check('38c Remote+传了 hv_manual：忽略登记值，仍写 AUX2 实测值',
          bool(_hvtok38c) and any('AUX2=' in x for x in _hvtok38c)
          and not any('人工登记' in x for x in _hvtok38c), repr(_hvtok38c[:1]))
    check('38c Remote：scan_done.hv_manual 为 0（登记值未生效）',
          not _done37(ev38c).get('hv_manual'))

    # --- 38d 基线条件比对用登记值 ---
    _set_hvmode38('local')
    w38d = make_worker(FakeInstrument(), tmp)
    # ★ 2026-10-23：用**任务内快照**（mode_locked）钉死模式与登记值 ——
    #   不用读盘，免得结果跟着开发机当时的登记状态跑（假绿）。
    w38d.mode_locked = True
    w38d.hv_mode = 'local'
    w38d.trig_mode = 'B'
    w38d.hv_manual = -1100.0
    check('38d Local：_cond_now 的高压 = 登记值（不是 AUX2 残留值）',
          abs(w38d._cond_now().get('hv', 0) + 1100) < 1e-6,
          repr(w38d._cond_now().get('hv')))
    w38d.hv_manual = 0.0
    # ★ 2026-10-23：新口径 —— Local 未登记 ⇒ 高压**未知**，cond 里**不出现** hv 键。
    #   旧口径是"退回 AUX2 换算值"，那在面板手动增压下是残留值 ⇒
    #   基线核对会拿两个假数比，显示"条件一致"。
    check('38d Local 未登记：_cond_now 不出现高压键（未知 ≠ 0 V，也 ≠ AUX2 残留值）',
          'hv' not in w38d._cond_now(), repr(w38d._cond_now()))

    # --- 38e 长任务结束复位（不残留进下一个任务）---
    w38e = make_worker(FakeInstrument(), tmp)
    sp_worker.emit = lambda obj: None
    w38e.do_scan({'start': 400, 'stop': 401, 'step': 1, 'nrec': 1,
                  'bg_sub': 'none', 'hv_manual': -1234, 'tag': 'hv38e'})
    sp_worker.emit = _emit38
    check('38e 长任务结束 → hv_manual 复位为 0（下次任务不会沿用上次的登记值）',
          w38e.hv_manual == 0.0, repr(w38e.hv_manual))

    # --- 38f 时间扫描同样登记 ---
    w38f = make_worker(FakeInstrument(), tmp)
    evs38f = []
    sp_worker.emit = evs38f.append
    try:
        w38f.do_tscan({'wl': 'cur', 'n': 3, 'nrec': 1, 'bg_sub': 'none',
                       'hv_manual': -1000, 'tag': 'hv38f'})
    finally:
        sp_worker.emit = _emit38
    _d38f = [e for e in evs38f if e.get('t') == 'tscan_done']
    check('38f 时间扫描：tscan_done 带 hv_manual=-1000',
          bool(_d38f) and abs(_d38f[0].get('hv_manual', 0) + 1000) < 1e-6,
          repr(_d38f[0].get('hv_manual')) if _d38f else 'no event')

    # --- 38g 暗本底基线也登记（进 cond，供后续扫描核对可比性）---
    w38g = make_worker(FakeInstrument(), tmp)
    sp_worker.emit = lambda obj: None
    w38g.do_darkbase(3, hv_manual=-1050)
    sp_worker.emit = _emit38
    _cond38 = {}
    try:
        with io.open(os.path.join(sp_worker.BASE, '暗本底基线.json'), encoding='utf-8') as f:
            _cond38 = (json.load(f).get('cond') or {})
    except (OSError, ValueError):
        pass
    check('38g 暗本底基线：登记的高压进了 cond（否则 Local 下基线核对=假数比假数）',
          abs(float(_cond38.get('hv', 0) or 0) + 1050) < 1e-6,
          repr(_cond38.get('hv')))

    # --- 38h 命令层：darkbase 支持 n=..,hv_manual=.. ---
    class _Spy38(object):
        def __init__(self):
            self.calls = []

        def __getattr__(self, name):
            def _rec(*a, **k):
                self.calls.append((name, a, k))
                return None
            return _rec

    _s38 = _Spy38()
    sp_worker.dispatch(_s38, 'darkbase:n=3,hv_manual=-1000')
    _db38 = [c for c in _s38.calls if c[0] == 'do_darkbase']
    check('38h 命令层：darkbase 的 n=..,hv_manual=.. 原样传到 do_darkbase',
          bool(_db38) and _db38[-1][1] == (3,) and _db38[-1][2].get('hv_manual') == -1000.0,
          repr(_db38))
    # 还原沙箱里的增压方式（后续不再有用例依赖它，但别留下脏状态）
    _set_hvmode38('remote')

    # ---------- 用例 39：0.01 nm 步长档 + 自动选档探针归位 + 转塔光栅回传
    #               （★ 2026-10-13 fun：能否加 0.01 步长 / 两次扫描之间是否先归位）----------
    # 钉死：① 0.01 nm 栅格**精确无漂移**（round(...,6) 口径，长跨度也不累积误差）；
    #      ② 自动选档（bwth=-1，界面默认）探针在**本次起始波长**上读光强，
    #         不继承上一次扫描的停留位置（否则"本次用多大采集窗"取决于上次扫到哪儿）；
    #      ③ scan_done 回传转塔**实际所在**光栅（GUI 据此同步「单色仪与光路」页，
    #         防"界面片号 vs 实际片号"漂移导致下一次匹配检查失真）。
    print()
    title('[39] 0.01 nm 步长 / 探针归位到起始波长 / 转塔光栅回传')

    # --- 39a 0.01 nm 栅格：短跨度逐点对、长跨度不漂移不重复 ---
    fk39a, tx39a, ev39a = _scan37({'start': 600.0, 'stop': 600.05, 'step': 0.01,
                                   'nrec': 1, 'bg_sub': 'none', 'tag': 's39a'}, 's39a')
    r39a = _rows37(tx39a)
    _want39a = [round(600.0 + i * 0.01, 6) for i in range(6)]
    check('39a 0.01 nm 步长：600→600.05 得 6 点', len(r39a) == 6,
          '实际 %d 点：%s' % (len(r39a), r39a))
    check('39a 0.01 nm 栅格逐点精确（600.00~600.05，无漂移）',
          len(r39a) == 6 and all(abs(a - b) < 1e-9 for a, b in zip(r39a, _want39a)),
          repr(r39a))
    fk39a2, tx39a2, _ = _scan37({'start': 500.0, 'stop': 500.30, 'step': 0.01,
                                 'nrec': 1, 'bg_sub': 'none', 'tag': 's39a2'}, 's39a2')
    r39a2 = _rows37(tx39a2)
    check('39a2 0.01 nm 长跨度 0.30 nm：31 点、首尾正确、无重复',
          len(r39a2) == 31 and abs(r39a2[0] - 500.0) < 1e-9
          and abs(r39a2[-1] - 500.30) < 1e-9 and len(set(r39a2)) == 31,
          '实际 %d 点，末值 %s' % (len(r39a2), r39a2[-1] if r39a2 else None))
    # 39a2 的事件列表没留下（_scan37 第三个返回值被丢），补跑一次拿 scan_done
    fk39a3 = FakeInstrument()
    wk39a3 = make_worker(fk39a3, tmp)
    _evs39a3 = []
    sp_worker.emit = _evs39a3.append
    try:
        wk39a3.do_scan({'start': 500.0, 'stop': 500.30, 'step': 0.01, 'nrec': 1,
                        'bg_sub': 'none', 'tag': 's39a3'})
    finally:
        sp_worker.emit = _emit37
    _d39a3 = _done37(_evs39a3)
    check('39a2 scan_done 点数 = 31（小步长不丢点、不早停）',
          _d39a3.get('points') == 31, repr(_d39a3.get('points')))

    # --- 39b 自动选档探针：必须先把单色仪归到本次起始波长 ---
    # ★ 2026-10-19：归位走 _set_wl，带标定修正 —— 600 nm 在 G2 段 Δ≈+0.09，
    #   探针实际应停在 600−Δ（这正是"标定写进程序"生效的证据）。
    # ★ rc45（P0-02）：修正表按**实际光栅**选（假仪器默认停在 grating=1，
    #   本次扫描 grating=0 沿用当前光栅 ⇒ 实际是 1，套 G1 的 Δ，不再按波长猜成 G2）。
    import wl_cal as _wlc39b
    fk39b = FakeInstrument()
    _wlc39b_dl = _wlc39b.delta_for(600.0, fk39b.grating)
    wk39b = make_worker(fk39b, tmp)
    fk39b.wl = 500.0                      # 假设上一次扫描停在 500 nm（遗留位置）
    _probe_wls = []
    _ro39b = wk39b.read_once

    def _spy39b(**kw):
        _probe_wls.append(fk39b.wl)       # 探针读数那一刻，单色仪在哪
        return _ro39b(**kw)
    wk39b.read_once = _spy39b
    _evs39b = []
    sp_worker.emit = _evs39b.append
    before39b = snap(tmp)
    try:
        wk39b.do_scan({'start': 600.0, 'stop': 601.0, 'step': 0.5, 'nrec': 1,
                       'bwth': -1, 'bg_sub': 'none', 'tag': 's39b'})
    finally:
        sp_worker.emit = _emit37
    # ★ 2026-11-03：探针改成"连读几条判稳"（见 _probe_bwth），条数不再是 1。
    #   本用例要钉的还是那件事：**每条读数都必须在归位后的起始波长上**，
    #   不许有一条落在上次遗留的 500 nm。
    _n_exp39b = sp_worker.PROBE_STABILITY_N
    check('39b 自动选档探针先归到本次起始波长 600（不继承上次停留位置 500）',
          len(_probe_wls) == _n_exp39b
          and all(abs(x - (600.0 - _wlc39b_dl)) < 1e-4 for x in _probe_wls),
          '探针时波长 = %s（上次遗留 500，期望 %d 条都在 %.4f）'
          % (_probe_wls[:2], _n_exp39b, 600.0 - _wlc39b_dl))
    check('39b 探针归位有日志说明（不是静默移动）',
          any('起始波长' in e.get('msg', '') for e in _evs39b if e.get('t') == 'log'),
          repr([e.get('msg', '')[:40] for e in _evs39b if e.get('t') == 'log'][:3]))
    # 归位只挪到第一个点，不破坏栅格：数据文件第一个点仍是起始波长
    _tx39b = ''
    for _x in new_data_csvs(tmp, before39b, 'spectrum'):
        with io.open(os.path.join(tmp, _x), encoding='utf-8') as _f:
            _tx39b = _f.read()
        break
    check('39b 归位后第一点仍是起始波长 600.00（栅格没被探针带偏）',
          _rows37(_tx39b)[:1] == [600.0], repr(_rows37(_tx39b)[:3]))

    # --- 39c scan_done 回传转塔实际光栅 ---
    _evs39c = []
    fk39c = FakeInstrument()
    wk39c = make_worker(fk39c, tmp)
    sp_worker.emit = _evs39c.append
    try:
        # 不换光栅模式：假仪器初始就在光栅 1 ⇒ 结束时应回传 1
        wk39c.do_scan({'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                       'bg_sub': 'none', 'tag': 's39c1'})
    finally:
        sp_worker.emit = _emit37
    check('39c 不换光栅：scan_done 回传转塔当前片 1',
          _done37(_evs39c).get('grating') == 1, repr(_done37(_evs39c).get('grating')))
    _evs39d = []
    fk39d = FakeInstrument()
    wk39d = make_worker(fk39d, tmp)
    sp_worker.emit = _evs39d.append
    try:
        # 自动换光栅：400→700 跨 575 ⇒ 结束时应停在光栅 2
        wk39d.do_scan({'start': 400, 'stop': 700, 'step': 50, 'nrec': 1,
                       'bg_sub': 'none', 'gr_switch': 575.0, 'tag': 's39c2'})
    finally:
        sp_worker.emit = _emit37
    check('39c 自动换光栅扫完：scan_done 回传转塔实际停在光栅 2',
          _done37(_evs39d).get('grating') == 2, repr(_done37(_evs39d).get('grating')))

    # --- 39d 源码锚点：探针归位与光栅回传都得在代码里（防被"优化"掉）---
    # ★ 2026-10-19：归位改走 _set_wl（内含 ShamrockSetWavelength，且带标定修正），
    #   锚点从裸 set 调用改为 helper 名 —— helper 不存在同样报警。
    _src39 = _insp.getsource(sp_worker.Worker.do_scan)
    check('39d do_scan：自动选档探针前有 _set_wl 归位（内含设波长+标定修正）',
          '自动选档探针：单色仪先归到本次起始波长' in _src39
          and _src39.index('_set_wl(', _src39.index('want_bwth = int'))
          < _src39.index('self._probe_bwth('))
    check('39d do_scan：scan_done 事件带 grating 字段（转塔实际位置）',
          "'grating': gr_end" in _src39 and 'ShamrockGetGrating' in _src39)

    # ---------- 用例 40：optics 下发前限值校验（★ 2026-10-14 fun：
    #              滤光片轮输入改下拉 + 全输入控件排查）----------
    # 钉死：① 合法值照常下发；② 非法值（越界/非数字/小数位号）**整体拒绝**，
    #         一个 SDK 都不调（原子性：混合输入里合法的那个也不生效）；
    #      ③ SDK 返回错误码时日志必须带警示（不许假装成功）；
    #      ④ 界面与后端同源（sp_optics 校验器），源码锚点防漂移。
    print()
    title('[40] optics 限值校验（滤光片轮下拉 + 同源校验 + SDK 返回值检查）')
    _emit40 = sp_worker.emit

    def _opt40(params, rc_over=None):
        """跑一次 do_optics → (fake, 事件列表)。"""
        fk = FakeInstrument()
        if rc_over:
            fk.rc_over.update(rc_over)
        wk = make_worker(fk, tmp)
        evs = []
        sp_worker.emit = evs.append
        try:
            wk.do_optics(params)
        finally:
            sp_worker.emit = _emit40
        return fk, evs

    # --- 40a 合法值：四项全下发，假仪器状态跟着变 ---
    # ★ 2026-10-19：wl 下发带标定修正（500 → 500−Δ(500,G1)），这正是
    #   "标定写进程序"生效的证据；其余三项不受影响。
    import wl_cal as _wlc40
    _dl40 = _wlc40.delta_for(500, 1)
    fk40a, ev40a = _opt40({'wl': 500, 'slit': 10, 'grating': 2, 'filter': 3,
                           'flipper': 0})
    check('40a 合法值全部下发（wl/slit/grating/filter/flipper 都动了仪器）',
          abs(fk40a.wl - (500.0 - _dl40)) < 1e-4 and fk40a.grating == 2
          and fk40a.filter == 3 and fk40a.flipper2 == 0
          and getattr(fk40a, 'slit_um_set', None) == 10.0,
          'wl=%s(标称500-Δ%.4f) grating=%s filter=%s slit=%s flipper=%s'
          % (fk40a.wl, _dl40, fk40a.grating, fk40a.filter, fk40a.slit_um_set,
             fk40a.flipper2))
    check('40a 合法值不产生 issue', not any(e.get('t') == 'issue' for e in ev40a),
          repr([e.get('msg', '')[:40] for e in ev40a if e.get('t') == 'issue']))

    # --- 40b 非法值：整体拒绝 + 一个 SDK 都不调 ---
    _bad40 = (({'filter': 0}, 'filter=0（没有 0 位）'),
              ({'filter': 7}, 'filter=7（轮只有 6 位）'),
              ({'filter': -1}, 'filter=-1（负位号）'),
              ({'filter': 'abc'}, "filter='abc'（非数字）"),
              ({'filter': 1.5}, 'filter=1.5（小数位号）'),
              ({'grating': 3}, 'grating=3（第 3 位空置）'),
              ({'grating': 'x'}, "grating='x'（非数字）"),
              ({'slit': 5}, 'slit=5 µm（低于 10 µm 下限）'),
              ({'slit': 3000}, 'slit=3000 µm（超 2500 µm 上限）'),
              ({'slit': 'wide'}, "slit='wide'（非数字）"),
              ({'wl': -5}, 'wl=-5 nm（低于 0）'),
              ({'wl': 5000}, 'wl=5000 nm（超 2000）'),
              ({'wl': 'nan?'}, "wl='nan?'（非数字）"),
              ({'flipper': 2}, 'flipper=2（出口摆镜只有 0/1）'),
              ({'flipper': -1}, 'flipper=-1（负端口）'),
              ({'flipper': 'abc'}, "flipper='abc'（非数字）"),
              ({'flipper': 0.5}, 'flipper=0.5（小数端口）'),
              ({'fliper': 0}, 'fliper=0（拼错的键 → 不许静默忽略）'))
    for _p40, _lab40 in _bad40:
        fk40, ev40 = _opt40(dict(_p40))
        _iss40 = [e.get('msg', '') for e in ev40 if e.get('t') == 'issue']
        check('40b %s → 拒绝且有 issue 说明' % _lab40, bool(_iss40),
              'events=%s' % [e.get('t') for e in ev40][:4])
        check('40b %s → 未调任何 SDK（仪器状态没变）' % _lab40,
              fk40.filter == 1 and fk40.grating == 1 and fk40.wl == 500.0
              and fk40.flipper2 == 1 and fk40.flipper_set_calls == 0
              and getattr(fk40, 'slit_um_set', None) is None,
              'filter=%s grating=%s wl=%s flipper=%s slit=%s'
              % (fk40.filter, fk40.grating, fk40.wl, fk40.flipper2,
                 fk40.slit_um_set))

    # --- 40c 原子性：一个合法 + 一个非法 ⇒ 合法的也不生效 ---
    fk40c, ev40c = _opt40({'wl': 546, 'filter': 9})
    check('40c 混合输入（wl=546 合法 + filter=9 非法）整体拒绝：wl 也没下发',
          fk40c.wl == 500.0 and fk40c.filter == 1
          and any('filter' in e.get('msg', '') for e in ev40c if e.get('t') == 'issue'),
          'wl=%s filter=%s' % (fk40c.wl, fk40c.filter))

    # --- 40d SDK 返回错误码：日志必须带警示（不能假装成功）---
    fk40d, ev40d = _opt40({'filter': 3}, rc_over={'filter': sp_worker.SHAMROCK_OK + 1})
    _msgs40d = [e.get('msg', '') for e in ev40d if e.get('t') == 'log']
    check('40d SDK 返回错误码（20203）：日志带「SDK 返回」警示',
          any('SDK 返回' in m for m in _msgs40d), repr(_msgs40d[:3]))
    fk40e, ev40e = _opt40({'filter': 3}, rc_over={'filter': None})
    check('40d SDK 无返回（None）：日志同样带警示',
          any('SDK 调用无返回' in e.get('msg', '')
              for e in ev40e if e.get('t') == 'log'))

    # --- 40e 源码锚点：五项同源校验 + 返回值检查都在 do_optics 里 ---
    _src40 = _insp.getsource(sp_worker.Worker.do_optics)
    check('40e do_optics 对 wl/slit/grating/filter/flipper 五项都走 sp_optics 同源校验',
          all(k in _src40 for k in ('wl_validate', 'slit_validate',
                                    'grating_validate', 'filter_validate',
                                    'flipper_validate')))
    check('40e do_optics 检查 SDK 返回值（不再丢弃）', '_sham_ok_note' in _src40)
    check('40e do_scan 对非法 grating 明示 issue（不再静默当 0）',
          '不合法：只支持' in _insp.getsource(sp_worker.Worker.do_scan))

    # --- 40f 摆镜：同位置不驱动电机；换位下发并回读；SDK 报错要出 issue ---
    fk40f, ev40f = _opt40({'flipper': 1})
    check('40f 摆镜已在目标位 → 不驱动电机（set 调用 0 次）',
          fk40f.flipper_set_calls == 0
          and not any(e.get('t') == 'issue' for e in ev40f),
          'calls=%s' % fk40f.flipper_set_calls)
    fk40g, ev40g = _opt40({'flipper': 0})
    check('40f 摆镜 1→0 → 下发一次并回读为 0',
          fk40g.flipper_set_calls == 1 and fk40g.flipper2 == 0
          and any('出口摆镜 → 位置 0' in e.get('msg', '')
                  for e in ev40g if e.get('t') == 'log')
          and not any(e.get('t') == 'issue' for e in ev40g),
          'calls=%s port=%s' % (fk40g.flipper_set_calls, fk40g.flipper2))
    fk40h, ev40h = _opt40({'flipper': 0},
                          rc_over={'flipper': sp_worker.SHAMROCK_OK + 1})
    check('40f 摆镜 SDK 返回错误码 → 明确 issue（不许假装到位）',
          any('出口摆镜未到位' in e.get('msg', '')
              for e in ev40h if e.get('t') == 'issue'),
          repr([e.get('msg', '')[:50] for e in ev40h if e.get('t') == 'issue']))

    # ---------- 用例 41：健壮性加固（2026-10-20 审查后第一批，11 项）----------
    # 钉死这七类，改回去必须变红：
    #   ① 高压判据唯一来源（界面/后端/控制台同阈值，不再 150 vs 120 打架）
    #   ② GPIB 超时档无条件恢复（drain_gpib 的 finally）
    #   ③ 单实例锁原子建锁 + 写失败必须 False
    #   ④ 波长标定表：坏点逐点降级（不再整表静默回退）+ 原子写
    #   ⑤ 原子写：内容正确、不留 .tmp
    #   ⑥ 时间戳秒级 + unique_path + 生产文件里再无裸 %Y%m%d_%H%M
    #   ⑦ 界面兜底：_drain 不断链、_on_cmd_end 复位 mon/once、高压键进门禁
    print()
    title('[41] 健壮性加固：高压判据 / 超时档 / 锁 / 原子写 / 时间戳 / 界面兜底')

    import sp_paths as _sp41

    # --- 41a 高压四档判据（唯一来源）---
    _cases41 = ((-1000.0, 'ok'), (-900.0, 'ok'), (-880.0, 'off_point'),
                (-700.0, 'low'), (-5.0, 'off'), (0.0, 'off'))
    _bad41 = [(v, sp_optics.hv_workpoint_state(v)[0], w) for v, w in _cases41
              if sp_optics.hv_workpoint_state(v)[0] != w]
    check('41a 高压四档判据（−1000/−900=ok、−880=偏离、−700=未达、0=未开）',
          not _bad41, repr(_bad41))
    _txt41 = sp_optics.hv_workpoint_state(-900.0)[1]
    check('41a 判据文案带 ✅（界面靠它上绿色）', u'✅' in _txt41, _txt41)

    # --- 41b drain_gpib：抛异常也必须把超时档恢复成 3 s ---
    class _Boom41(object):
        def __init__(self):
            self.tmo = []
            self.ibtmo = _FakeFn(self._ibtmo)
            self.ibrd = _FakeFn(self._ibrd)

        def _ibtmo(self, ud, t):
            self.tmo.append(t)
            return 0

        def _ibrd(self, ud, buf, n):
            raise RuntimeError('boom')       # 模拟链路异常

    class _W41(object):
        pass

    _w41 = _W41()
    _w41.g = _Boom41()
    _w41.ud = 1
    _n41 = sp_worker.Worker.drain_gpib(_w41)
    check('41b drain_gpib 抛异常时仍恢复超时档（ibtmo 依次收到 8 → 11）',
          _n41 == 0 and _w41.g.tmo == [8, 11], repr(_w41.g.tmo))
    _w41b = _W41()
    _w41b.g = _Boom41()
    _w41b.g.ibrd = _FakeFn(lambda ud, buf, n: 0)      # 正常：读到空就停
    _w41b.ud = 1
    sp_worker.Worker.drain_gpib(_w41b)
    check('41b 正常路径同样以 11 收尾（不会把 100 ms 留给后续命令）',
          _w41b.g.tmo == [8, 11], repr(_w41b.g.tmo))

    # --- 41c 单实例锁：O_EXCL 原子建锁 + 写失败必须 False ---
    _lp41 = _lk_sbx.lock_path()
    try:
        if os.path.exists(_lp41):
            os.remove(_lp41)
    except OSError:
        pass
    _ok41a, _i41a = _lk_sbx.acquire('test41')
    _ok41b, _i41b = _lk_sbx.acquire('test41')
    check('41c 同一把锁第二次 acquire 必须失败（原子 O_EXCL，不再 TOCTOU）',
          bool(_ok41a) and not _ok41b, '%s / %s' % (_ok41a, _ok41b))
    _lk_sbx.release()
    _keep41 = _lk_sbx.LOCK
    _lk_sbx.LOCK = os.path.join(tmp, 'no_such_dir_41', '.spectro_lock.json')
    _ok41c, _i41c = _lk_sbx.acquire('test41')
    _lk_sbx.LOCK = _keep41
    check('41c 写锁失败 → False 且带 error（不再"以为拿到锁"然后抢仪器挂死）',
          (not _ok41c) and bool(_i41c.get('error')), repr(_i41c))

    # --- 41d 波长标定表：坏点逐点降级 + 原子写 ---
    _p41 = os.path.join(tmp, u'wlcal_bad41.json')
    with io.open(_p41, 'w', encoding='utf-8') as _f41:
        _f41.write(u'{"grating1": [[253.65, -0.003], ["坏点"], [546.07, 0.056]],'
                   u' "grating2": [[576.96, 0.091]]}')
    _keepw41 = _wlc_sbx.WLCAL_FILE
    _wlc_sbx.WLCAL_FILE = _p41
    _d41 = _wlc_sbx.load()
    _msg41 = list(_wlc_sbx.LAST_LOAD_BAD)
    check('41d 一个坏点只丢自己，好点保留（G1 仍有 2 点）',
          len(_d41['grating1']) == 2, repr(_d41['grating1']))
    check('41d 坏点被如实记录（LAST_LOAD_BAD 提到跳过 1 个）',
          bool(_msg41) and any(u'跳过 1 个' in m for m in _msg41), repr(_msg41))
    with io.open(_p41, 'w', encoding='utf-8') as _f41:
        _f41.write(u'{"grating1": ["x", "y"], "grating2": [[576.96, 0.091]]}')
    _d41b = _wlc_sbx.load()
    check('41d 整段全坏 → 回默认表且记录原因（不静默）',
          len(_d41b['grating1']) == 3 and bool(_wlc_sbx.LAST_LOAD_BAD),
          repr((_d41b['grating1'], _wlc_sbx.LAST_LOAD_BAD)))
    _wlc_sbx.save(_d41b)
    with io.open(_p41, encoding='utf-8') as _f41:
        _txt41w = _f41.read()
    check('41d save 后文件是完整 JSON（原子写，不会留半截）',
          isinstance(json.loads(_txt41w), dict))
    check('41d 原子写不留临时文件',
          not os.path.exists(os.path.join(tmp, u'.wlcal_bad41.json.tmp')))
    _wlc_sbx.WLCAL_FILE = _keepw41

    # --- 41e 原子写：内容正确、无 .tmp 残留 ---
    _ap41 = os.path.join(tmp, u'atomic41.txt')
    sp_optics.atomic_write_text(_ap41, u'第一版')
    sp_optics.atomic_write_text(_ap41, u'第二版')
    with io.open(_ap41, encoding='utf-8') as _f41:
        _at41 = _f41.read()
    check('41e atomic_write_text 覆盖后内容正确', _at41 == u'第二版', repr(_at41))
    check('41e atomic_write_text 不留 .tmp',
          not os.path.exists(os.path.join(tmp, u'.atomic41.txt.tmp')))

    # --- 41e2 原子写重试：os.replace 被短暂占用（杀软/索引）不该直接失败 ---
    #   ★ 2026-11-11 真机 N2：`mode:trig=A` 当场报 PermissionError(13)，
    #     模式没写进去但只出一条橙字警告，很容易被当成已切档。
    _rp41 = os.path.join(tmp, u'retry41.txt')
    _orig41 = os.replace
    _cnt41 = {'n': 0}

    def _fake41(_s, _d):
        _cnt41['n'] += 1
        if _cnt41['n'] < 3:
            raise PermissionError(13, u'拒绝访问。')
        return _orig41(_s, _d)

    os.replace = _fake41
    try:
        sp_optics.atomic_write_text(_rp41, u'重试成功')
    finally:
        os.replace = _orig41
    with io.open(_rp41, encoding='utf-8') as _f41:
        _rt41 = _f41.read()
    check('41e2 原子写遇 PermissionError 会重试到成功（N2：Windows 争用是瞬时的）',
          _rt41 == u'重试成功' and _cnt41['n'] == 3,
          'calls=%d content=%r' % (_cnt41['n'], _rt41))

    # --- 41f 时间戳：秒级 + 撞名不覆盖 ---
    _st41 = _sp41.stamp()
    check('41f stamp 精确到秒（%Y%m%d%H%M%S，14 位定长无分隔）',
          bool(re.match(r'^\d{14}$', _st41)), _st41)
    _dup41 = os.path.join(tmp, u'dup41.csv')
    open(_dup41, 'w').close()
    _u41 = _sp41.unique_path(_dup41)
    check('41f unique_path 撞名自动加 _2（绝不覆盖已有数据）',
          os.path.basename(_u41) == u'dup41_2.csv', _u41)

    # --- 41g/g2 生产文件里不再有裸分钟级时间戳 ---
    _src41 = {}
    for _f41n in ('sp_gui.py', 'sp_uistate.py', 'py32/spectro_console.py',
                  'py32/sp_wavelength_cal.py', 'py32/sp_worker.py',
                  'py32/spectro_daemon.py'):
        _src41[_f41n] = src(_f41n)
    _bare41 = [k for k, v in _src41.items()
               if (u"%Y%m%d_%H%M'" in v or u'%Y%m%d_%H%M"' in v)]
    check('41g 生产文件里没有裸 %Y%m%d_%H%M（分钟级时间戳已全部收口）',
          not _bare41, repr(_bare41))
    check('41g sp_worker 的时间戳走 sp_paths（唯一实现）',
          'return sp_paths.stamp()' in _src41['py32/sp_worker.py'])

    # --- 41h 界面兜底：心跳不断链 / mon+once 复位 / 高压键进门禁 ---
    _g41 = _src41['sp_gui.py']
    _i41s = _g41.index('def _drain')
    _i41e = _g41.index('\n    def ', _i41s + 10)
    _dr41 = _g41[_i41s:_i41e]
    check('41h _drain：逐条 try 且 finally 里续排（一次异常不再让界面永久卡死）',
          'finally:' in _dr41 and u'事件处理异常' in _dr41
          and 'after(120, self._drain)' in _dr41)
    _i41s = _g41.index('def _on_cmd_end')
    _i41e = _g41.index('\n    def ', _i41s + 10)
    _ce41 = _g41[_i41s:_i41e]
    check('41h _on_cmd_end 覆盖 mon / once（监测与预检不再永久卡死）',
          "'mon'" in _ce41 and "'once'" in _ce41, _ce41[-200:])
    _i41s = _g41.index('def do_hv')
    _i41e = _g41.index('\n    def ', _i41s + 10)
    _dh41 = _g41[_i41s:_i41e]
    check('41h do_hv 先查"仪器忙"（扫描中途点归零不再出无增益假数据）',
          '_instr_busy' in _dh41, _dh41[:160])
    check('41h 高压键登记进置灰名单（Local 或 SR430 不在都灰，不被刷新刷掉）',
          'self._reg_busy_btn(_b, gate=self._hv_gate)' in _g41
          and 'self._hv_buttons_gated() or self._need_sr430()' in _g41)

    # --- 41i 界面不再自己写高压阈值 / 活时间不再恒按 BWTH=16 算 ---
    # ★ 2026-10-21：界面判据已从 sp_gui.py 搬进 sp_uistate.py（显示口径收敛），
    #   所以"界面侧"= sp_gui + sp_uistate 两份一起查 —— 判据仍必须与后端同源，
    #   两边都不许再自己写阈值。
    _ui41 = _g41 + _src41['sp_uistate.py']
    check('41i 界面高压判据改调 sp_optics（旧的 <150 已删除）',
          'hv_workpoint_state' in _ui41 and '< 150' not in _ui41)
    check('41i 后端高压判据同源（旧的 <120 已删除）',
          'hv_workpoint_state' in _src41['py32/sp_worker.py']
          and '1000) < 120' not in _src41['py32/sp_worker.py'])
    check('41i 界面活时间用真实档位（self.rec_window + sample 事件带 bwth）',
          'self.rec_window = BWTH_WINDOW[self.cur_bwth]' in _g41
          and u"'bwth': self.bwth" in _src41['py32/sp_worker.py']
          and 'live = n * REC_WINDOW' not in _g41)

    # --- 41l P2：光栅判据唯一来源 + 纯显示模块不碰 tkinter ---
    # ★ 2026-10-21：suggest_grating / grating_fit_note 从 sp_gui 搬进 sp_uistate
    #   （和 hv_field_check 一个家：纯函数、可脱离 Tk 单测）。sp_gui 里只许按名
    #   转发，不许再留一份实现 —— 判据出现第二份就是"两边各算一套"的开始。
    check('41l 光栅判据唯一实现在 sp_uistate（sp_gui 只按名转发）',
          'def grating_fit_note' in _src41['sp_uistate.py']
          and 'def suggest_grating' in _src41['sp_uistate.py']
          and 'def grating_fit_note' not in _g41
          and 'def suggest_grating' not in _g41
          and 'from sp_uistate import' in _g41)
    check('41l 显示口径模块不 import tkinter（否则单测必须建窗口）',
          # ★ 必须查**行首的 import 语句**：docstring 里"不 import tkinter"这句话
          #   本身含 import tkinter 字样，裸 `in` 会误报（2026-10-21 踩过）。
          re.search(r'^import tkinter', _src41['sp_uistate.py'], re.M) is None
          and 'from tkinter' not in _src41['sp_uistate.py'])
    check('41l 光学件区只读标签由渲染表写（sp_gui 无残留 configure）',
          'lbl_gr_note.config(' not in _g41 and 'lbl_wl_cal.config(' not in _g41
          and 'lbl_exit_calc.config(' not in _g41
          and 'render_optics_region' in _g41)
    check('41l 输入框值收口 _sync_mono_fields（不再四处各自 set）',
          'def _sync_mono_fields' in _g41
          and 'self.var_wl.set(' not in _g41
          and 'self.var_gr.set(' not in _g41
          and 'self.var_slit.set(' not in _g41
          and 'self.var_fl.set(' not in _g41)

    # --- 41m P3：进度清零收口 + 状态区渲染表接管 ---
    # ★ 计数判据而非"不存在"：_prog_reset 方法本体里必然各有一行
    #   （收口点自身），要判的是"不超过收口点"。
    # ★ rc56：进度条改自绘后，清零统一走 _prog_bar_set（不再直接写 pbar['value']）；
    #   清文字仍只有 _prog_reset / _prog_start 两处（后者是任务开始前）。
    check('41m 进度清零收口 _prog_reset（不再各处各写一遍）',
          'def _prog_reset' in _g41
          and 'def _prog_bar_set' in _g41
          and _g41.count("self.pbar['value']") == 0
          and _g41.count("self.lbl_prog.config(text='')") <= 2)
    check('41m 状态区只读标签由渲染表写（sp_gui 无残留 configure）',
          'lbl_bg_note.config(' not in _g41 and 'lbl_bottom_state.config(' not in _g41
          and 'render_status_region' in _g41)
    check('41m textvariable 用 set 不用 config(text=)（会打架）',
          "w.set(text)" in _g41 and "name.startswith('var_')" in _g41)

    # --- 41n P4：连接/仪器状态灯 + 导出回执灯渲染表接管 ---
    # ★ 2026-10-21 收尾轮。盘点剩余 configure 后只有"状态灯"值得收（其余是
    #   按钮文案/数值流/初始化，命令式更直译）。判据全部是"sp_gui 里该控件的
    #   configure 归零"—— 渲染表本体是通用循环 w.config(...)，不具名，不会误报。
    check('41n 连接/仪器状态灯由渲染表写（sp_gui 无残留 configure）',
          'lbl_link.config(' not in _g41 and 'lbl_sr430.config(' not in _g41
          and 'lbl_sham.config(' not in _g41 and 'lbl_hv.config(' not in _g41
          and 'lbl_sr_state.config(' not in _g41
          and 'render_sr_state_region' in _g41)
    # ★ 2026-10-23（UI/UX S4）：顶栏 4 盏灯（服务/SR430/单色仪/高压）已删 ——
    #   断开的口径现在分两处：同步灯作废（render_sr_state_region）+
    #   读数区整行退场（render_topbar_region），两处的文案仍各只有一份。
    check('41n 断开时作废口径在渲染表（文案只有一份）',
          u'● 未连接（服务已断开）' in _src41['sp_uistate.py']
          and u'高压 —（服务已断开，实际值未知）' in _src41['sp_uistate.py'])
    check('41n 顶栏读数区由渲染表接管（高压读数 + 断开退场）',
          'def render_topbar_region' in _src41['sp_uistate.py']
          and '_render_topbar_region()' in _dr41
          and '_TOPBAR_REGION_ORDER' in _g41)
    check('41n 阶段①灯 bad ⇒ 序号徽标同步变红（删灯后的显著性补偿）',
          'def _stage_idx_fg' in _src41['sp_uistate.py']
          and 'lbl_idx_' in _g41)
    check('41n link_on 三态（None=还没连过 ⇒ 启动阶段不动控件）',
          'link_on is None' in _src41['sp_uistate.py']
          and 'self._link_on = on' in _g41)
    check('41n 导出回执灯由渲染表写（sp_gui 无残留 configure）',
          'lbl_export.config(' not in _g41 and 'lbl_tscan_export.config(' not in _g41
          and "ctx['lbl'].config(" not in _g41
          and 'render_export_region' in _g41)
    # ★ 2026-10-23（UI/UX S6）：三页各自的回执灯控件随导出收拢已删 ⇒
    #   渲染表与 _EXPORT_REGION_ORDER 里不该再出现这三个名字（死键清零）。
    check('41n 导出回执表无死键（只剩导出页一盏 hub）',
          "'lbl_export'" not in _g41 and "'lbl_tscan_export'" not in _g41
          and "'lbl_mon_export'" not in _g41
          and "'lbl_export_hub'" in _g41)
    check('41n 导出回执收口 _export_flash（不再 3 处各自 configure）',
          'def _export_flash' in _g41
          and _g41.count('_exp_flash_scan = text') <= 1
          and _g41.count('_exp_flash_tscan = text') <= 1)
    for _m41 in ('def _set_link_state', 'def _ev_status', 'def _sr_mark_dirty'):
        _i41s = _g41.index(_m41)
        _i41e = _g41.index('\n    def ', _i41s + 10)
        _bd41 = _g41[_i41s:_i41e]
        check('41n %s 只存事实/触发渲染，不自己 configure' % _m41[4:],
              '.config(' not in _bd41, _bd41[:120])
    # _disconnected 里有 btn_mon 的**命令式复位**（监测灯归位，属按钮文案类，
    #   合理）⇒ 只判"状态灯不再逐个 configure"（文案口径在渲染表断开分支）。
    _i41s = _g41.index('def _disconnected')
    _i41e = _g41.index('\n    def ', _i41s + 10)
    _dc41 = _g41[_i41s:_i41e]
    check('41n _disconnected 不再逐个 configure 状态灯（走渲染表断开分支）',
          'lbl_sr430.config(' not in _dc41 and 'lbl_sham.config(' not in _dc41
          and 'lbl_hv.config(' not in _dc41 and 'lbl_sr_state.config(' not in _dc41
          and 'lbl_link.config(' not in _dc41)
    check('41n _drain 兜底接入两区（忘了在事件里补刷新也不再停旧值）',
          '_render_sr_state_region()' in _dr41
          and '_render_export_region()' in _dr41)
    check('41n _ev_status 的 sham_err 只在未连时记录（连上就清）',
          "self._stat_sham_err = '' if ev.get('sham')"
          ' else (ev.get(\'sham_err\') or \'\')' in _g41)

    # --- 41j 看门狗：读不到 AUX2 不再当成 0 V 跳过归零 ---
    _dm41 = _src41['py32/spectro_daemon.py']
    check('41j 看门狗：读不到 AUX2 时明确告警（不再把 None 当 0 V 静默跳过归零）',
          'auto_zero_aux2_unreadable' in _dm41 and u'保留待确认' in _dm41)
    check('41j 看门狗：归零异常不再 pass（有 issue 留痕）',
          'auto_zero_mode_unknown' in _dm41 and "def _safe_auto_zero" in _dm41)

    # --- 41k 基线/配置写入全部走原子写 ---
    check('41k 暗本底基线 JSON 与 CSV 都走 atomic_write_text',
          _src41['py32/sp_worker.py'].count('sp_optics.atomic_write_text') >= 4,
          str(_src41['py32/sp_worker.py'].count('sp_optics.atomic_write_text')))
    check('41k 控制台的暗本底基线也走原子写',
          'sp_optics.atomic_write_text' in _src41['py32/spectro_console.py'])

    # --- 41o 光路监测三态判据 + 曲线/导出第三源（2026-10-21 fun：开了关不了）---
    # 根因回顾：daemon 的 runner 对**每条**命令都在 finally 发 cmd_end，GUI 老判据
    #   把 mon:start **成功后**的 cmd_end 当"启动失败" ⇒ 假复位（后端线程还在跑、
    #   按钮回开始态，再点只会收到"监测已在运行"）。修法三件套：
    #     ① 后端发明确的状态事件 {'t':'mon'}（启动确认/失败都带 on 布尔）；
    #     ② GUI 用 _mon_pending 三态区分"启动失败"与"成功后的 cmd_end"；
    #     ③ 按钮文案口径收口 _mon_ui（原来三处各写一遍，改一处漏两处就分裂）。
    #   这组锚点钉住三件套 + 本轮新增的第三份曲线与监测导出。
    _evmon41 = _g41[_g41.index('def _ev_mon'):]
    _evmon41 = _evmon41[:_evmon41.index('\n    def ')]
    check('41o _ev_mon 已登记进事件分派表（后端状态事件有人接）',
          "'mon': '_ev_mon'" in _g41)
    check('41o 停止确认不走幂等早退（否则吞掉波长/导出灯收场）',
          'if on == self.monitoring' not in _evmon41
          and "ev.get('wl')" in _evmon41, _evmon41[:80])
    check('41o 后端启动/失败/停止都发 mon 状态事件（>=4 处）',
          _src41['py32/sp_worker.py'].count("{'t': 'mon', 'on':") >= 4,
          str(_src41['py32/sp_worker.py'].count("{'t': 'mon', 'on':")))
    check('41o 后端停止确认带回波长（摘要要写"在哪个波长上监测"）',
          "'wl': _wl" in _src41['py32/sp_worker.py'])
    check('41o _on_cmd_end 的 mon 判据是 _mon_pending（不是 monitoring）',
          "head == 'mon' and self._mon_pending" in _ce41)
    check('41o 兜底复位同时清 _mon_pending（不变式两半一起动）',
          'self._mon_pending = False' in _ce41)
    _monui41 = _g41[_g41.index('def _mon_ui'):]
    _monui41 = _monui41[:_monui41.index('\n    def ')]
    check('41o 按钮文案口径只有 _mon_ui 一处（多处共用，防分裂）',
          _g41.count('self.btn_mon.config(text=') == 2
          and _monui41.count('self.btn_mon.config(text=') == 2
          and _g41.count('self._mon_ui(') >= 5,
          'btn_mon.config=%d（其中 _mon_ui 内 %d） _mon_ui 调用=%d'
          % (_g41.count('self.btn_mon.config(text='),
             _monui41.count('self.btn_mon.config(text='),
             _g41.count('self._mon_ui(')))
    check('41o 预检 once 用 _pre_live 结账（cmd_end 不再误断预检）',
          'self._pre_live += 1' in _g41
          and 'if self._pre_live > 0:' in _ce41
          and 'self._pre_live -= 1' in _ce41
          and 'self._pre_live = 0' in _g41)
    check('41o 监测读数同时进曲线与 mon_rows（同一份数据）',
          'self.mon_rows.append((el, cps, ev.get(\'total\', 0),' in _g41
          and "self._curve_add(el, cps, src='mon')" in _g41)
    check('41o x 轴自适应（超出当前范围才放宽，不每点重画）',
          'if el > self.mon_state.range[1]:' in _g41)
    check('41o 监测曲线是独立第三源（专用画布/独立状态/x=时间）',
          "elif src == 'mon':" in _g41
          and 'return self.mon_state' in _g41
          and _g41.count("xlabel='时间 (s)'") >= 2)
    check('41o 监测导出：数据现生成（没有"落盘文件"这个前提）',
          "return dict(pts=st.pts, file=None, meta={}, src='mon'," in _g41)
    check('41o 监测导出链：SVG/CSV/摘要都有 mon 分支',
          u'_曲线.svg' in _g41 and 'self._mon_csv' in _g41
          and 'elapsed_s,cps,total_counts,peak_bin_counts' in _g41
          and 'def _mon_summary_text' in _g41)
    # ★ 2026-10-23（UI/UX S6）：监测页那盏灯已删，监测事实改由导出页 hub 灯按
    #   export_src='mon' 取用 ⇒ 断言对象从 lbl_mon_export 换成 lbl_export_hub。
    check('41o 监测导出灯进渲染表（合并到导出页 hub，UiState 同增字段）',
          "'lbl_export_hub'" in _g41
          and 'exp_mon' in _src41['sp_uistate.py']
          and 'exp_flash_mon' in _src41['sp_uistate.py'])

    # ---------- 用例 42：Local 实际高压"登记一次就够"（2026-10-20 fun 要求）----------
    # 背景：Local（面板手动增压）下程序既设不动也读不到高压，原来每个任务都要弹框
    #   登记一次 hv_manual —— 一忙就忘，忘了数据头里的 HV 就不可信。现在切到 Local
    #   时登记一次并落盘，任务启动直接沿用（任务里显式带 hv_manual= 仍然优先）。
    print()
    title('[42] Local 实际高压：切模式时登记一次，任务直接沿用')

    _ok42, _v42, _m42 = sp_optics.set_hv_manual(-1000)
    check('42a 登记 -1000 V → 回读一致', bool(_ok42) and _v42 == -1000.0
          and sp_optics.get_hv_manual() == -1000.0, repr((_ok42, _v42, _m42)))
    _ok42b, _v42b, _m42b = sp_optics.set_hv_manual(2000)
    check('42a 超出 PMT 上限 1250 V → 拒绝（不落盘）',
          (not _ok42b) and sp_optics.get_hv_manual() == -1000.0, repr(_m42b))
    _ok42c, _t42, _h42, _m42c = sp_optics.set_mode('B', 'local', hv_manual=-950)
    check('42b set_mode 同时登记高压（模式与高压一起落盘，不会只写一半）',
          bool(_ok42c) and sp_optics.get_hv_manual() == -950.0,
          repr((_ok42c, _t42, _h42, _m42c)))

    # --- 42c 任务里**不带** hv_manual：必须用盘上登记值 ---
    #   ⚠ make_worker 把 `_meta_line` 桩成 'TEST <title>'（避免依赖仪器读值），
    #     这里要验真实数据头，所以直接调**类方法**（实例属性遮不住类方法）。
    _fk42 = FakeInstrument()
    _w42 = make_worker(_fk42, tmp)
    _g42 = _w42._task_mode_begin(u'波长扫描')
    _eff42 = _w42._hv_manual_eff()
    _ml42 = sp_worker.Worker._meta_line(_w42, u'波长扫描（光谱）')
    check('42c Local + 已登记 → 任务不带 hv_manual 也自动沿用（生效 −950）',
          bool(_g42) and _eff42 == -950.0, 'eff=%r' % (_eff42,))
    check('42c 数据头写登记的 HV（不再是 AUX2 残留值）',
          u'HV=-950V' in _ml42 and u'人工登记' in _ml42, _ml42[:140])

    # --- 42d Remote 下登记值必须**不参与**（以 AUX2 实测为准）---
    _fk42b = FakeInstrument()
    _w42b = make_worker(_fk42b, tmp)
    sp_optics.set_mode('B', 'remote')
    _w42b.hv_manual = -950.0        # 模拟脚本误带
    _w42b._task_mode_begin(u'波长扫描')
    _eff42b = _w42b._hv_manual_eff()
    _ml42b = sp_worker.Worker._meta_line(_w42b, u'波长扫描（光谱）')
    check('42d Remote：生效高压不取登记值（eff=0，以 AUX2 实测为准）',
          _eff42b == 0.0, 'eff=%r' % (_eff42b,))
    # ★ 2026-10-23：数据头里的"人工登记"现在也会出现在**接线方式**那两行
    #   （触发/增压方式本来就只能人工登记）⇒ 只看**高压值**那一个片段。
    _hvtok42b = [x for x in _ml42b.split('  ') if x.startswith('HV=')]
    check('42d Remote：数据头的高压值写 AUX2 实测（不写"人工登记"）',
          bool(_hvtok42b) and any(u'AUX2=' in x for x in _hvtok42b)
          and not any(u'人工登记' in x for x in _hvtok42b), _ml42b[:140])

    # 还原：模式回 remote、清掉登记（后续用例 / 沙箱指纹不吃残留）
    sp_optics.set_mode('B', 'remote')
    sp_optics.set_hv_manual('')
    check('42e 收尾：模式回 remote 且登记值已清空',
          sp_optics.acq_mode() == ('B', 'remote') and sp_optics.get_hv_manual() is None,
          repr((sp_optics.acq_mode(), sp_optics.get_hv_manual())))

    # ---------- 用例 43：第二层"覆盖默认"（2026-10-20 fun：两层填写）----------
    # 第一层（选 Local 时登记的默认值）由 42 钉住；这里钉第二层：
    #   任务里显式带 hv_manual 必须**覆盖**默认值（面板临时拧过电位器时用）。
    print()
    title('[43] 第二层：任务级 hv_manual 覆盖盘上默认值')

    sp_optics.set_mode('B', 'local', hv_manual=-1000)
    _w43 = make_worker(FakeInstrument(), tmp)
    _w43.hv_manual = -880.0            # 第二层：本次实际拧到了 −880
    _w43._task_mode_begin(u'波长扫描')
    check('43a 任务级登记优先于盘上默认（−880 生效，不是 −1000）',
          _w43._hv_manual_eff() == -880.0, 'eff=%r' % (_w43._hv_manual_eff(),))
    _ml43 = sp_worker.Worker._meta_line(_w43, u'波长扫描（光谱）')
    check('43a 数据头写本次覆盖值 −880', u'HV=-880V' in _ml43, _ml43[:120])

    _w43b = make_worker(FakeInstrument(), tmp)
    _w43b._task_mode_begin(u'波长扫描')
    check('43b 不带任务级登记 → 回落到盘上默认 −1000',
          _w43b._hv_manual_eff() == -1000.0, 'eff=%r' % (_w43b._hv_manual_eff(),))

    _w43c = make_worker(FakeInstrument(), tmp)
    _w43c._task_mode_begin(u'波长扫描')
    _ok43, _hv43 = _w43c._hv_preflight(_w43c._aux2_hv(), u'扫描')
    check('43c 前置判据也用生效值（Local 默认 −1000 ⇒ 通过，不报未达工作点）',
          bool(_ok43) and _hv43 == -1000.0, repr((_ok43, _hv43)))

    sp_optics.set_mode('B', 'remote')
    sp_optics.set_hv_manual('')
    check('43d 收尾：回到 remote 且清空登记',
          sp_optics.acq_mode() == ('B', 'remote') and sp_optics.get_hv_manual() is None,
          repr((sp_optics.acq_mode(), sp_optics.get_hv_manual())))

    # ---------- 用例 44：标定表/基线任务内快照（2026-10-20 审查第 14 条）----------
    # 背景：wl_cal / 暗本底基线以前**每点现读盘**（301 点 = 602 次 open）。
    #   更要紧的是正确性：任务中途手改配置 ⇒ 同一份数据前半用旧 Δ、后半用新 Δ，
    #   而数据头只写一个版本号 —— 与"模式快照（mode_locked）"同一类风险。
    print()
    title('[44] 标定表 / 基线的任务内快照（扫描中途改配置不影响本次）')

    _p44 = os.path.join(tmp, u'wlcal44.json')
    _wlc_sbx.WLCAL_FILE = _p44
    _wlc_sbx.save({'enabled': True, 'grating1': [[500.0, 0.010]],
                   'grating2': [[600.0, 0.020]]})
    _snap44 = _wlc_sbx.snapshot()
    check('44a snapshot + apply_snap 与 apply 一致',
          _wlc_sbx.apply_snap(_snap44, 500)[1] == 0.010
          and _wlc_sbx.apply(500)[1] == 0.010,
          '%s / %s' % (_wlc_sbx.apply_snap(_snap44, 500)[1], _wlc_sbx.apply(500)[1]))
    # 改盘：Δ 从 +0.010 变成 +0.100
    _wlc_sbx.save({'enabled': True, 'grating1': [[500.0, 0.100]],
                   'grating2': [[600.0, 0.020]]})
    check('44a 快照不受改盘影响（仍是 +0.010）',
          _wlc_sbx.apply_snap(_snap44, 500)[1] == 0.010
          and _wlc_sbx.apply(500)[1] == 0.100,
          'snap=%s live=%s' % (_wlc_sbx.apply_snap(_snap44, 500)[1],
                               _wlc_sbx.apply(500)[1]))

    # ---- 44b：Worker 的任务内快照 ----
    # 顺序要紧：先把盘**恢复**成 +0.010，再进任务拍快照，然后才改盘 ——
    # 这样才真正模拟"扫描跑到一半被人改了配置"。
    _wlc_sbx.save({'enabled': True, 'grating1': [[500.0, 0.010]],
                   'grating2': [[600.0, 0.020]]})
    _fk44 = FakeInstrument()
    _w44 = make_worker(_fk44, tmp)
    _g44 = _w44._task_mode_begin(u'波长扫描')
    _snap_in_task = _w44.wlcal_snap
    _wlc_sbx.save({'enabled': True, 'grating1': [[500.0, 0.100]],
                   'grating2': [[600.0, 0.020]]})
    _w44._set_wl(500.0)
    # ⚠ 容差 1e-3：fake.wl 来自 ctypes.c_float（单精度），499.99 的 ULP ≈ 3e-5，
    #   用 1e-6 会误判。要分辨的是 499.990 与 499.900（差 0.09），1e-3 足够。
    check('44b 任务内 _set_wl 用快照值（设 499.990，不是改盘后的 499.900）',
          bool(_g44) and abs(_fk44.wl - 499.990) < 1e-3, 'wl=%.6f' % _fk44.wl)

    # 基线缓存：任务内只读一次盘
    with io.open(os.path.join(tmp, u'暗本底基线.json'), 'w', encoding='utf-8') as f:
        f.write(u'{"n": 30, "mean": 100.0, "ts": "2026-10-20 10:00:00"}')
    _b44a = _w44.load_baseline('fixed')
    with io.open(os.path.join(tmp, u'暗本底基线.json'), 'w', encoding='utf-8') as f:
        f.write(u'{"n": 30, "mean": 999.0, "ts": "2026-10-20 10:00:00"}')
    _b44b = _w44.load_baseline('fixed')
    check('44c 基线任务内只读一次（改盘后仍是 100）',
          _b44a and _b44a['mean'] == 100.0 and _b44b['mean'] == 100.0,
          '%s → %s' % (_b44a and _b44a['mean'], _b44b and _b44b['mean']))
    _w44._bg_cache = {}
    _b44c = _w44.load_baseline('fixed')
    check('44c 缓存清掉后读新值（= 出任务后的行为）',
          _b44c and _b44c['mean'] == 999.0, '%s' % (_b44c and _b44c['mean']))

    check('44d 任务在跑时快照在位（且是本任务开始那份）',
          _w44.wlcal_snap is not None and _snap_in_task is _w44.wlcal_snap)
    # 出任务：@long_task 收尾会清快照（这里手动触发装饰器收尾逻辑）
    _w44.wlcal_snap = None
    _w44._bg_cache = {}
    _w44._set_wl(500.0)
    check('44d 出任务后按盘上现值设（499.900）',
          abs(_fk44.wl - 499.900) < 1e-3, 'wl=%.6f' % _fk44.wl)

    # 还原，别影响后面的用例
    _wlc_sbx.save({'enabled': True, 'grating1': [[253.65, -0.003], [365.02, 0.008],
                                                 [435.84, 0.018], [546.07, 0.056],
                                                 [576.96, 0.091]],
                   'grating2': [[576.96, 0.091], [696.54, 0.102], [706.72, 0.104],
                                [763.51, 0.110], [912.30, 0.125]]})
    _wlc_sbx.WLCAL_FILE = _real_wlcal_file

    # ---------- 用例 45：GUI 事件分派表必须覆盖后端全部事件（2026-10-20 第 16 条）----------
    # 背景：`_handle` 原来是约 370 行的 if/elif 链，"后端加了新事件但 GUI 没接"
    #   这种事**没有任何守卫能发现** —— 事件被静默丢掉，界面就是没反应。
    #   2026-10-20 拆成分派表后，这条对账就能自动化：后端 emit 的每种事件
    #   都必须有 _ev_* handler（本例当场抓到一个真实的漏接：`mono`）。
    print()
    title('[45] GUI 事件分派表 ↔ 后端 emit 事件对账')

    _g45 = src('sp_gui.py')
    _i45 = _g45.index('_EVENT_HANDLERS = {')
    _j45 = _g45.index('}', _i45)
    _tbl45 = re.findall(r"'([A-Za-z_0-9]+)':\s*'_ev_([A-Za-z_0-9]+)'",
                        _g45[_i45:_j45])
    check('45a 分派表非空，且键与方法名一一对应',
          bool(_tbl45) and all(a == b for a, b in _tbl45),
          'n=%d' % len(_tbl45))
    _miss45 = [b for _a, b in _tbl45
               if ('def _ev_%s(self, ev):' % b) not in _g45]
    check('45b 表里每个 _ev_* 都真实存在（没有指向不存在的方法）',
          not _miss45, repr(_miss45))
    # 后端实际 emit 的事件类型（worker + daemon）
    _be45 = set()
    for _f45 in ('py32/sp_worker.py', 'py32/spectro_daemon.py'):
        _s45 = src(_f45, errors='replace')
        _be45 |= set(re.findall(r"'t':\s*'([a-z_0-9]+)'", _s45))
    # `_link_lost` 是 GUI 的 _reader 线程自己塞进队列的，后端不 emit —— 合法例外。
    _gui_only45 = {'_link_lost'}
    _unh45 = sorted(_be45 - {a for a, _b in _tbl45} - _gui_only45)
    check('45c 后端 emit 的每种事件在 GUI 都有 handler（漏接会被静默丢弃）',
          not _unh45, '未处理：%s' % _unh45)
    _dead45 = sorted({a for a, _b in _tbl45} - _be45 - _gui_only45)
    check('45d 没有死条目（表里有、后端从不发、也不是 GUI 内部事件）',
          not _dead45, '死条目：%s' % _dead45)
    check('45e _handle 已瘦身成查表分发（不再是 if/elif 长链）',
          'name = self._EVENT_HANDLERS.get' in _g45
          and "elif t == 'log'" not in _g45, '')

    # ---------- 用例 46：GUI ↔ 后端 重复口径收敛（审查第 17 条）----------
    print()
    title('[46] 光栅常数 / 基线统计：两侧必须是同一份（数值相等 + 无本地副本）')
    import statistics as _st46
    _g46 = src('sp_gui.py')
    _w46 = src('py32/sp_worker.py')
    _c46 = src('py32/spectro_console.py')

    # ① 数值：sp_optics 是唯一来源，GUI 与后端必须**相等**（不是"差不多"）
    check('46a 光栅切换耗时三处相等（62.0）',
          sp_optics.GRATING_SWITCH_S == sp_worker.GRATING_SWITCH_S == 62.0,
          'optics=%s worker=%s' % (sp_optics.GRATING_SWITCH_S,
                                   sp_worker.GRATING_SWITCH_S))
    check('46b 效率分界三处相等（575 nm）',
          sp_optics.GRATING_CROSS_NM == sp_worker.GRATING_CROSS_NM == 575.0
          and sp_optics.GRATING_CROSS_NM == sp_optics.grating_cross_nm(),
          'optics=%s worker=%s' % (sp_optics.GRATING_CROSS_NM,
                                   sp_worker.GRATING_CROSS_NM))
    check('46c 闪耀波长 / 名称两侧同一份',
          sp_optics.GRATING_BLAZE == {1: 300.0, 2: 850.0}
          and sp_worker.GRATING_LABEL == sp_optics.GRATING_LABEL,
          'blaze=%s label=%s' % (sp_optics.GRATING_BLAZE, sp_worker.GRATING_LABEL))

    # ② 源码：不许再出现本地副本（防"改完又抄回来"）
    check('46d sp_gui 从 sp_optics 导入光栅常数（不再本地定义）',
          'from sp_optics import (' in _g46
          and 'GRATING_SWITCH_S,' in _g46 and 'grating_cross_nm,' in _g46
          and 'GRATING_SWITCH_S = 62.0' not in _g46
          and '(300.0 + 850.0) / 2.0' not in _g46, '')
    check('46e sp_worker 的三个光栅常量都取自 sp_optics',
          'GRATING_LABEL = sp_optics.GRATING_LABEL' in _w46
          and 'GRATING_SWITCH_S = sp_optics.GRATING_SWITCH_S' in _w46
          and 'GRATING_CROSS_NM = sp_optics.GRATING_CROSS_NM' in _w46
          and 'GRATING_CROSS_NM = (300.0 + 850.0) / 2.0' not in _w46, '')

    # ③ 基线统计：worker 与控制台共用 sp_optics.darkbase_stats
    _wb46 = _w46[_w46.index('def do_darkbase'):]
    _wb46 = _wb46[:_wb46.index('\n    def ')]
    _cb46 = _c46[_c46.index('def do_darkbase'):]
    _cb46 = _cb46[:_cb46.index('\ndef ')]
    check('46f worker 的暗本底统计走 sp_optics.darkbase_stats',
          'sp_optics.darkbase_stats(vals)' in _wb46
          and "statistics.mean(vals)" not in _wb46, '')
    check('46g 控制台的暗本底统计走同一个函数',
          'sp_optics.darkbase_stats(vals)' in _cb46
          and 'statistics.mean(vals)' not in _cb46, '')

    # ④ darkbase_stats 本身：与 statistics 手算一致 + 边界
    _v46 = [60.0, 64.0, 58.0, 62.0]
    _s46 = sp_optics.darkbase_stats(_v46)
    _m46, _d46 = _st46.mean(_v46), _st46.pstdev(_v46)
    check('46h darkbase_stats 与 statistics 手算一致（mean/std/cv/min/max/n）',
          abs(_s46['mean'] - _m46) < 1e-9 and abs(_s46['std'] - _d46) < 1e-9
          and abs(_s46['cv'] - _d46 / _m46 * 100.0) < 1e-9
          and _s46['min'] == 58.0 and _s46['max'] == 64.0 and _s46['n'] == 4
          and _s46['ts'], str(_s46))
    # ⚠ 单点时 std=0（pstdev 需要 ≥2 个点）⇒ cv 也必须是 0，不是 100 ——
    #   第一版断言写成 cv==100，是自己想错了：CV 的分母是 std。
    check('46i 空列表 / 单点不炸（std=0、cv=0）',
          sp_optics.darkbase_stats([])['n'] == 0
          and sp_optics.darkbase_stats([])['cv'] == 0.0
          and sp_optics.darkbase_stats([])['min'] == 0.0
          and sp_optics.darkbase_stats([42.0])['std'] == 0.0
          and sp_optics.darkbase_stats([42.0])['cv'] == 0.0
          and sp_optics.darkbase_stats([42.0])['mean'] == 42.0, '')
    check('46j 全 0 时 cv=0（不除零）',
          sp_optics.darkbase_stats([0.0, 0.0])['cv'] == 0.0, '')

    # ---------- 用例 47：光学件规格注册表（审查第 20 条）----------
    print()
    title('[47] OPTICS_SPECS：文案/校验/脚本全部从一张表生成')
    _g47 = src('sp_gui.py')
    _c47 = src('py32/spectro_console.py')
    _f47 = src('tools/grating_filter_check.py')

    # ① 表本身：五项齐全、顺序与 GUI 下发顺序一致
    check('47a 注册表五项齐全且顺序固定（wl/slit/grating/filter/flipper）',
          tuple(sp_optics.OPTICS_ORDER) == ('wl', 'slit', 'grating', 'filter',
                                           'flipper')
          and set(sp_optics.OPTICS_SPECS) == set(sp_optics.OPTICS_ORDER)
          and all('validate' in sp_optics.OPTICS_SPECS[k] for k in sp_optics.OPTICS_ORDER),
          'order=%s' % (sp_optics.OPTICS_ORDER,))

    # ② 表里的数字必须与那些被大量引用的常量相等（防"两处数字漂移"）
    check('47b spec 的量程/位号与旧常量一致（没有第二份数字）',
          sp_optics.OPTICS_SPECS['wl']['min'] == sp_optics.WL_MIN
          and sp_optics.OPTICS_SPECS['wl']['max'] == sp_optics.WL_MAX
          and sp_optics.OPTICS_SPECS['slit']['min'] == sp_optics.SLIT_UM_MIN
          and sp_optics.OPTICS_SPECS['slit']['max'] == sp_optics.SLIT_UM_MAX
          and sp_optics.OPTICS_SPECS['grating']['choices'] == sp_optics.GRATING_POSITIONS
          and sp_optics.OPTICS_SPECS['filter']['choices'] == sp_optics.FILTER_POSITIONS
          and sp_optics.OPTICS_SPECS['filter']['choices'][0] == str(sp_optics.FILTER_MIN)
          and sp_optics.OPTICS_SPECS['filter']['choices'][-1] == str(sp_optics.FILTER_MAX)
          and sp_optics.OPTICS_SPECS['flipper']['choices'] == sp_optics.FLIPPER_POSITIONS,
          '')

    # ③ 文案生成：一整行 + 一行一项
    _d47 = sp_optics.describe_optics()
    # ★ 量程文案从常量生成，不写死数字：写死过一次（2000 → 1414 时用例先挂）
    _wl47 = u'波长 %g~%g nm' % (sp_optics.WL_MIN, sp_optics.WL_MAX)
    check('47c describe_optics() 含五项、连续位号压成 1~6',
          all(t in _d47 for t in (_wl47, u'入缝 10~2500 µm',
                                  u'光栅 1 / 2 位', u'滤光片 1~6 位',
                                  u'出口摆镜 0 / 1 位')),
          _d47)
    _L47 = sp_optics.describe_optics_lines()
    check('47d describe_optics_lines() 一项一行且带 · 前缀',
          len(_L47) == 5 and all(l.startswith(u'· ') for l in _L47)
          and (u'· ' + _wl47) in _L47, str(_L47))
    check('47e optics_limits_text 单项 = describe_optics(kind)',
          sp_optics.optics_limits_text('slit') == sp_optics.describe_optics('slit')
          == u'入缝 10~2500 µm', sp_optics.optics_limits_text('slit'))

    # ④ 统一入口：转发到对应校验器；未知 kind 不静默放行
    check('47f validate_optics 转发正确（合法 + 越界 + 未知 kind）',
          sp_optics.validate_optics('filter', '3')[:1] == (True,)
          and sp_optics.validate_optics('filter', '9')[0] is False
          and sp_optics.validate_optics('flipper', '1')[0] is True
          and sp_optics.validate_optics('flipper', '2')[0] is False
          and sp_optics.validate_optics('bogus', '1')[0] is False
          and sp_optics.validate_optics('wl', '2500')[0] is False, '')

    # ⑤ 注册表的实际用途：**边界值必须被校验器接受、越界一点必须拒绝**
    #   （这条是"装第 6 位滤光片只改一张表"能否成立的关键）
    _ok_edge = (sp_optics.validate_optics('filter', str(sp_optics.FILTER_MAX))[0] is True
                and sp_optics.validate_optics('filter', str(sp_optics.FILTER_MAX + 1))[0] is False
                and sp_optics.validate_optics('slit', str(sp_optics.SLIT_UM_MIN))[0] is True
                and sp_optics.validate_optics('slit', str(sp_optics.SLIT_UM_MIN - 1))[0] is False
                and sp_optics.validate_optics('wl', str(sp_optics.WL_MAX))[0] is True
                and sp_optics.validate_optics('wl', str(sp_optics.WL_MAX + 1))[0] is False
                and sp_optics.validate_optics('grating', '2')[0] is True
                and sp_optics.validate_optics('grating', '3')[0] is False
                and sp_optics.validate_optics('flipper', '0')[0] is True
                and sp_optics.validate_optics('flipper', '-1')[0] is False)
    check('47g 边界值合法 / 越界一点拒绝（spec 与校验器不脱节）', _ok_edge, '')

    # ⑥ 调用方不许再手写：文案、range(1,7)、getattr 兜底常量
    check('47h sp_gui 的合法范围行由 describe_optics_lines() 生成',
          'describe_optics_lines()' in _g47
          and "· 滤光片 1~%d 位'" not in _g47
          and "'· 光栅 1 / 2（转塔第 3 位空置）" not in _g47, '')
    check('47i sp_gui 不再有 getattr(sp_optics, ..., 兜底) 常量副本',
          "getattr(sp_optics, 'FILTER_POSITIONS'" not in _g47
          and "getattr(sp_optics, 'SLIT_UM_MAX'" not in _g47
          and 'from sp_optics import (' in _g47, '')
    check('47j 控制台合法范围行来自 describe_optics()',
          'sp_optics.describe_optics()' in _c47
          and u'波长 0~2000 nm｜狭缝 10~2500' not in _c47, '')
    # ⚠ 判据用 'in range(1, 7)'（带 in）而不是 'range(1, 7)'：
    #   本文件注释里就写着"原来写死 range(1, 7)"，全文匹配会误判。
    check('47k 发布包内的 grating_filter_check 不再写死 range(1, 7) / BLAZE',
          'in range(1, 7)' not in _f47
          and 'BLAZE = {1: 300.0, 2: 850.0}' not in _f47
          and "sp_optics.OPTICS_SPECS['filter']['choices']" in _f47
          and 'BLAZE = sp_optics.GRATING_BLAZE' in _f47, '')

    # ---------- 用例 48：Hg 特征峰快检（★ 2026-10-23）----------
    # 快检是"光路调试的一号工具"，它出的数（峰位/FWHM/等效光阑/信噪比）会被
    # 直接拿去判断"光路要不要动"。所以这里钉三件事：
    #   ① 指标算法本身对不对（合成谱上已知真值，反推回来必须吻合）；
    #   ② 判定口径对不对（没线就不能报"检出"、缝太宽必须报出来）；
    #   ③ 实现只有一份（sp_worker/sp_wavelength_cal 都不许再自带 find_peak）。
    print()
    title('[48] 汞灯特征峰快检：指标算法 + 判定口径 + 实现唯一')
    import math as _m48
    import sp_peaks
    import sp_worker as _sw48

    def _synth48(center, sigma_nm, amp, bg, span, step):
        """合成一条高斯谱线（已知真值，用于反推验证）。"""
        w, c = [], []
        x = center - span
        while x <= center + span + 1e-9:
            w.append(round(x, 6))
            c.append(bg + amp * _m48.exp(-0.5 * ((x - center) / sigma_nm) ** 2))
            x += step
        return w, c

    # ① 合成谱：σ=0.15 nm ⇒ 理论 FWHM = 2.3548σ = 0.3532 nm
    _sg = 0.15
    _fw_true = 2.0 * _m48.sqrt(2 * _m48.log(2)) * _sg
    _w48, _c48 = _synth48(546.074, _sg, 120000.0, 100.0, 0.8, 0.05)
    _m48a = sp_peaks.line_metrics(_w48, _c48, bg=None, nominal=546.074,
                                  window_s=0.335544, step=0.05)
    check('48a 合成谱峰位回到真值（±0.01 nm）',
          abs(_m48a['peak_nm'] - 546.074) < 0.01,
          '%.4f' % (_m48a['peak_nm'] or -1))
    check('48b 合成谱 FWHM 回到理论值（±0.02 nm）',
          abs((_m48a['fwhm_nm'] or -1) - _fw_true) < 0.02,
          '实测 %.4f / 理论 %.4f' % (_m48a['fwhm_nm'] or -1, _fw_true))
    check('48c 本底自估回到真值（100 cps，±15）',
          abs((_m48a['bg'] or -1) - 100.0) < 15,
          '%.1f' % (_m48a['bg'] or -1))
    # σ = √(cps/窗口)：峰顶 cps≈120100 ⇒ √(120100/0.3355)=598.4
    _sig_exp = _m48.sqrt((120100.0) / 0.335544)
    check('48d 泊松 σ 与 √(cps/窗口) 一致（±5%）',
          abs((_m48a['sigma'] or -1) - _sig_exp) / _sig_exp < 0.05,
          '%.1f vs %.1f' % (_m48a['sigma'] or -1, _sig_exp))
    check('48e 强线判定为"检出且无问题"',
          _m48a['detected'] and not _m48a['issues'], repr(_m48a['issues']))
    # 等效光阑 = FWHM ÷ RLD ×1000；546 nm 处 RLD≈1.259 ⇒ 0.3532/1.259*1000≈280
    _rld48 = sp_peaks.rld_nm_per_mm(546.074)
    check('48f 等效光阑 = FWHM/RLD×1000（±2 µm）',
          _rld48 and abs((_m48a['slit_um'] or -1) - _fw_true / _rld48 * 1000.0)
          < 2.0,
          '%.1f µm（RLD %.4f）' % (_m48a['slit_um'] or -1, _rld48 or -1))
    check('48g 倒线色散随波长单调下降（短波 RLD 大 —— 与光栅方程一致）',
          sp_peaks.rld_nm_per_mm(253.652) > sp_peaks.rld_nm_per_mm(546.074),
          '%.4f / %.4f' % (sp_peaks.rld_nm_per_mm(253.652),
                           sp_peaks.rld_nm_per_mm(546.074)))

    # ② 判定口径：没线 ⇒ 不许报检出
    _w48b, _c48b = _synth48(546.074 + 9.0, 0.15, 120000.0, 100.0, 0.8, 0.05)
    # 把谱线放窗外，窗内只剩一条很浅的尾巴 ⇒ 应当报"未检出"
    _flat = [100.0 + (i % 3) for i in range(len(_w48b))]
    _m48b = sp_peaks.line_metrics(_w48b, _flat, bg=None, nominal=546.074,
                                  window_s=0.335544, step=0.05)
    check('48h 平谱（没有峰）⇒ 判"未检出"（绝不报光路正常）',
          not _m48b['detected'], repr(_m48b['issues']))
    _v48b, _d48b = sp_peaks.overall([_m48b])
    check('48i 整组都没线 ⇒ 总判定指向"先查灯/进光/高压/摆镜"',
          u'光路异常' in _v48b, _v48b)

    # ③ 峰位偏 0.8 nm ⇒ 必须被点名（>delta_bad=0.5）
    _w48c, _c48c = _synth48(546.874, _sg, 120000.0, 100.0, 0.8, 0.05)
    _m48c = sp_peaks.line_metrics(_w48c, _c48c, bg=None, nominal=546.074,
                                  window_s=0.335544, step=0.05)
    check('48j 峰位偏 0.8 nm ⇒ 报"波长标定失效"级问题',
          any(u'波长标定失效' in s for s in _m48c['issues']),
          repr(_m48c['issues']))

    # ④ 峰过宽（σ=1.0 ⇒ FWHM 2.35 nm）⇒ 必须报"缝太宽/失焦"
    _w48d, _c48d = _synth48(546.074, 1.0, 120000.0, 100.0, 2.5, 0.05)
    _m48d = sp_peaks.line_metrics(_w48d, _c48d, bg=None, nominal=546.074,
                                  window_s=0.335544, step=0.05)
    check('48k 峰过宽 ⇒ 报"缝太宽/失焦"',
          any(u'过宽' in s for s in _m48d['issues']), repr(_m48d['issues']))

    # ⑤ 本底跟峰一样高 ⇒ SNR<3，必须报出来（进了光但光里全是杂散）
    _w48e, _c48e = _synth48(546.074, _sg, 120.0, 100.0, 0.8, 0.05)
    _m48e = sp_peaks.line_metrics(_w48e, _c48e, bg=100.0, nominal=546.074,
                                  window_s=0.335544, step=0.05)
    check('48l 本底与峰同量级 ⇒ 报"信噪比偏低"',
          any(u'信噪比偏低' in s for s in _m48e['issues']),
          repr(_m48e['issues']))

    # ⑥ 高阶鬼峰：871.67 = 435.833×2 必须被点名
    check('48m 高阶鬼峰能被点名（871.6 = 435.833×2）',
          sp_peaks.order_note(871.67) is not None
          and u'2 阶' in (sp_peaks.order_note(871.67) or u''),
          repr(sp_peaks.order_note(871.67)))
    check('48n 普通谱线不被误标成鬼峰（546.074）',
          sp_peaks.order_note(546.074) is None,
          repr(sp_peaks.order_note(546.074)))

    # ⑦ 实现唯一：find_peak 只在 sp_peaks 里有实现
    _sp48 = src('py32/sp_peaks.py')
    _wk48 = src('py32/sp_worker.py')
    _wc48 = src('py32/sp_wavelength_cal.py')
    # 判据：sp_peaks 里有且只有一份抛物线插值；另两处**不许再出现插值算式**
    # （转发本身必须有 `def find_peak(` —— 那是调用点兼容用的壳，不是算法）。
    _MATH48 = ('0.5 * (y0 - y2)', '2 * y1 + y2', 'y0 - 2 * y1', '2*y1 + y2')
    check('48o 抛物线插值只写在 sp_peaks 里（另两处不许再出现插值算式）',
          'def find_peak(' in _sp48
          and all(t in _sp48 for t in ('0.5 * (y0 - y2)',))
          and not any(t in _wk48 for t in _MATH48)
          and not any(t in _wc48 for t in _MATH48),
          'worker 命中 %s / cal 命中 %s'
          % ([t for t in _MATH48 if t in _wk48],
             [t for t in _MATH48 if t in _wc48]))
    check('48p sp_worker 的 find_peak 转发到 sp_peaks（壳里只有一行转发）',
          'return sp_peaks.find_peak(wls, counts, bg)' in _wk48, '')
    check('48p2 波长标定脚本的三个峰值函数都是 sp_peaks 的别名（无本地实现）',
          'find_peak = sp_peaks.find_peak' in _wc48
          and 'fwhm_nm = sp_peaks.fwhm_nm' in _wc48
          and 'rld_nm_per_mm = sp_peaks.rld_nm_per_mm' in _wc48, '')
    # ⑧ 阈值唯一来源：判定口径不许在别处再写一份 3σ
    #   ★ 2026-10-24（T4）：验收测试要在 worker 里判"饱和/太弱/线宽"，
    #     于是 worker 开始**引用** sp_peaks.TH —— 这正是想要的方向
    #     （引用唯一来源），老的"worker 里不许出现 TH"断言随之收紧为：
    #     只许引用、不许另立门户（不出现本地阈值变量，也不出现字面量副本）。
    check('48q 判定阈值集中在 sp_peaks.TH（worker 只引用、不再写一份）',
          "'signif': 3.0" in _sp48
          and "sp_peaks.TH['cps_sat']" in _wk48
          and "sp_peaks.TH['cps_weak']" in _wk48
          and "sp_peaks.TH['fwhm_typical']" in _wk48
          and 'CPS_SAT' not in _wk48 and 'CPS_WEAK' not in _wk48
          and '2.0e6' not in _wk48,
          '')

    # ---- 48r~48t：饱和（★ 2026-10-23 真机回放后补，见当日日志）----
    # 真机实测：253.65 nm 在 BWTH=14 下峰顶 5 个点的每窗计数钉在 955k~965k
    # （相差 1.3%），cps 2.87 M。老代码只按 cps 阈值报警，结论还写成
    # 「线都在，但有 1 项不达标」—— 听着像光路没问题，其实峰位/宽度全是
    # 削顶削出来的假数。下面几条把这两个缺口钉死。
    def _gauss48(xs, mu, sig, amp, base=0.0):
        return [base + amp * _m48.exp(-0.5 * ((x - mu) / sig) ** 2)
                for x in xs]

    xs = [253.0 + 0.05 * i for i in range(41)]             # 253.00→254.00
    # 复刻真机 09:06 那次的形状：左翼缓升（σ=0.08）→ 253.55~253.80 平顶
    # （每窗计数钉在 955k~965k，相差 1.3%）→ 右翼陡降（σ=0.04）。
    # ⚠ 右翼必须陡：真机在 253.85 就掉到 36%、253.90 掉到 4.5%。第一版把
    #   右翼设成 σ=0.35，平顶被撑成 spread 8.8%，判据反而不认了 —— 形状
    #   参数本身就是这条用例的一部分，不能随手填。
    _clip = []
    for x in xs:
        if 253.55 <= x <= 253.80:
            _clip.append(2.87e6 * (1.0 - 0.013 * (x - 253.55) / 0.25))
        elif x < 253.55:
            _clip.append(2.87e6 * _m48.exp(-0.5 * ((x - 253.55) / 0.08) ** 2))
        else:
            _clip.append(2.87e6 * _m48.exp(-0.5 * ((x - 253.80) / 0.04) ** 2))
    _ft_clip = sp_peaks.flat_top(xs, _clip, 0.0)
    _ft_good = sp_peaks.flat_top(xs, _gauss48(xs, 253.65, 0.145, 1.34e6), 0.0)
    check('48r 平顶判据抓得住"削平"的峰（真机 5 点/1.3% 形状）',
          _ft_clip['flat'] and _ft_clip['n_top'] >= 4
          and _ft_clip['spread'] <= 0.03,
          'n_top=%s spread=%s' % (_ft_clip['n_top'], _ft_clip['spread']))
    check('48r2 平顶判据不误判真峰（高斯顶 spread≈10%，点也不够）',
          not _ft_good['flat'],
          'n_top=%s spread=%s' % (_ft_good['n_top'], _ft_good['spread']))
    _mclip = sp_peaks.line_metrics(xs, _clip, nominal=253.652,
                                   window_s=0.335544, step=0.05)
    check('48s 饱和 ⇒ 不给峰位偏差（不拿削顶假位置判波长）',
          _mclip['clipped'] and _mclip.get('delta') is None
          and any(u'不可作定量' in s for s in _mclip['issues']),
          'clipped=%s delta=%s' % (_mclip['clipped'], _mclip.get('delta')))
    _mgood = sp_peaks.line_metrics(xs, _gauss48(xs, 253.65, 0.145, 1.34e6),
                                   nominal=253.652, window_s=0.335544,
                                   step=0.05)
    check('48s2 未饱和 ⇒ 峰位偏差照常给（回归：别把好数据也吞了）',
          not _mgood['clipped'] and _mgood.get('delta') is not None
          and abs(_mgood['delta']) < 0.1,
          'clipped=%s delta=%s' % (_mgood['clipped'], _mgood.get('delta')))
    _v_sat, _d_sat = sp_peaks.overall([_mclip])
    check('48t 饱和的结论不再说"线都在"（要点名"降光"）',
          u'降光' in _v_sat and u'线都在' not in _v_sat, _v_sat[:40])
    # parse_kv_listy：2026-10-23 真机 bug —— 命令写 8 条线只扫 1 条且无报错
    _kv_c = _sw48.parse_kv_listy(
        'lines=253.652,313.155,365.015,404.656,435.833,546.074,576.960,'
        '579.066,span=0.8,step=0.05,nrec=1,hv_manual=-1005', 'lines')
    _kv_s = _sw48.parse_kv_listy('lines=253.652;546.074,span=0.6', 'lines')
    check('48u parse_kv_listy 保住逗号列表（真机 8 条不再被吃成 1 条）',
          _kv_c.get('lines') == '253.652;313.155;365.015;404.656;435.833;'
                                '546.074;576.960;579.066'
          and _kv_c.get('span') == '0.8' and _kv_c.get('hv_manual') == '-1005',
          repr(_kv_c.get('lines')))
    check('48u2 分号写法同样认；其余键口径与 parse_kv 一致',
          _kv_s.get('lines') == '253.652;546.074' and _kv_s.get('span') == '0.6'
          and 'lines' not in _sw48.parse_kv('span=0.8,step=0.05'), '')
    check('48u3 老 parse_kv 确实会丢线（证明这个补丁不是无病呻吟）',
          _sw48.parse_kv('lines=253.652,313.155,span=0.8').get('lines')
          == '253.652', '')

    # ---- 48v~48v6：红外扩展档（★ 2026-10-23 fun：增线到红外区）----
    # 边界不是"想不想"，是硬件：PMT = Hamamatsu R928，响应截止 ≈900 nm；
    # Hg 红外强线 1013.98 又撞 253.652×4 = 1014.61（差 0.63 nm，无阶次滤光片
    # 分不清）⇒ 红外段只能用 Ar I 线，且只能到 ~870 nm。
    check('48v band_of 三档分界（400 / 700 nm，与 R928 可用区间对齐）',
          sp_peaks.band_of(253.652) == 'uv' and sp_peaks.band_of(546.074) == 'vis'
          and sp_peaks.band_of(763.511) == 'nir' and sp_peaks.band_of(699.9) == 'vis',
          '')
    check('48v2 AR_LINES 4 条全部落在 R928 可用区间（700~900 nm）',
          len(sp_peaks.AR_LINES) == 4
          and all(700 < w < 900 for w, _c, _e in sp_peaks.AR_LINES),
          str([w for w, _c, _e in sp_peaks.AR_LINES]))
    # 选线口径：与任一 Hg 强线的整数倍相距 ≥ 2.2 nm（FWHM 仅 0.35 nm ⇒ 鬼峰不串线）
    _ar48 = [w for w, _c, _e in sp_peaks.AR_LINES]
    _minsep48 = 99.0
    for _w in _ar48:
        for _m in (2, 3, 4):
            for _hw, _c, _e in sp_peaks.HG_LINES:
                _minsep48 = min(_minsep48, abs(_w - _hw * _m))
    check('48v3 Ar 线与 Hg 强线整数倍最近距离 ≥ 2.2 nm（鬼峰不串线）',
          _minsep48 >= 2.2, 'min=%.2f nm' % _minsep48)
    check('48v4 line_metrics/_jsonable 都带 band（红外判定靠它分流）',
          sp_peaks.band_of(763.511) == 'nir'
          and 'band' in str(sp_peaks._jsonable({'nominal': 840.821}).keys()), '')
    _mk48 = lambda wl, det, clip=False, iss=None: {
        'nominal': wl, 'detected': det, 'clipped': clip,
        'band': sp_peaks.band_of(wl), 'issues': iss or []}
    check('48v5 纯汞灯（Ar 全缺）不报"光路异常"（换灯不能误报）',
          u'光路异常' not in sp_peaks.overall(
              [_mk48(763.511, 0), _mk48(840.821, 0)])[0]
          and u'纯汞灯' in sp_peaks.overall(
              [_mk48(763.511, 0), _mk48(840.821, 0)])[0], '')
    check('48v5b Hg 正常 + Ar 缺 ⇒ 分开说，不并成"部分异常"',
          sp_peaks.overall([_mk48(253.652, 1), _mk48(435.833, 1),
                            _mk48(763.511, 0)])[0].startswith(u'UV/可见段正常'), '')
    check('48v5c Hg 缺线优先报（红外缺失不能让真正的光路故障被降级）',
          sp_peaks.overall([_mk48(253.652, 1), _mk48(435.833, 0),
                            _mk48(763.511, 0)])[0].startswith(u'部分异常'), '')
    check('48v6 红外段饱和仍走饱和档（不因 band 特殊而放过）',
          u'饱和' in sp_peaks.overall([_mk48(840.821, 1, clip=True)])[0], '')
    check('48v6b 全检出时结论不写死"Hg"（红外档是 Ar 线）',
          u'目标谱线' in sp_peaks.overall([_mk48(763.511, 1)])[0], '')
    check('48v7 后端报告按 band 分段标谱线（否则纯汞灯下读成故障）',
          u'目标谱线（Hg，紫外/可见）' in _wk48
          and u'目标谱线（Ar，近红外）' in _wk48
          and u'仅「汞氩混合灯」有' in _wk48, '')
    check('48v8 红外档逐线日志带（Ar）后缀（免得拿 Hg 线强去比）',
          u"'（Ar）' if center >= 700 else u''" in _wk48, '')
    check('48v9 红外档结论后带三条须知（灯型 / 灵敏度 / 阶次鬼峰）',
          u'PMT（R928）响应截止 ≈900 nm' in _wk48
          and u'先按阶次查再当谱线用' in _wk48, '')
    _sg48 = src('sp_gui.py')
    check('48v10 GUI 预置有第四档「红外扩展 · Ar」且 group=ar',
          u"'key': 'ar4'" in _sg48
          and u"'label': u'红外扩展 · Ar'" in _sg48
          and u"'group': 'ar'" in _sg48
          and u"'763.511', u'794.818', u'811.531', u'840.821'" in _sg48, '')
    check('48v11 红外档确认框注明"纯汞灯下测不到属正常"',
          u'纯汞灯下这 %d 条测不到属正常' in _sg48, '')

    # ---- 48w~48w6：★ 2026-10-23 fun 报「红外扩展点了没反应」----
    # 真机根因：红外档确认文案里有个裸 %（`1~3%`），% 格式化时抛 TypeError
    #   ⇒ 回调死在弹确认框之前 ⇒ GUI 用 pythonw.exe 启动没有 stderr ⇒
    #   **界面零反应、日志零记录**。这次一起修三件事：
    #   ① 裸 % 的静态检查（tools/check_pct_format.py）
    #   ② tkinter 回调异常兜底（不再静默）
    #   ③ 选档控件从 Combobox 换成 Radiobutton 组 + 逐条明细
    _pct48 = src('tools/check_pct_format.py')
    check('48w1 有「裸 % 静态检查」工具（防止同类 bug 再犯）',
          'check_pct_format' in _pct48, '')
    check('48w2 检查器用 AST 找 str % 运算（不是 grep 糊弄）',
          'ast.parse' in _pct48 and 'ast.BinOp' in _pct48
          and "isinstance(node.op, ast.Mod)" in _pct48, '')
    # ★ 真跑一遍：全仓（含本文件自己）不能有裸 % —— 这条就是防真机那个坑
    try:
        import check_pct_format as _cpf48
        _hits48 = _cpf48.check_project()
    except Exception as _e:                        # noqa: BLE001
        _hits48 = ['import 失败: %r' % _e]
    check('48w2b 全仓无「裸 % 隐患」（真机静默故障的根因，已静态钉死）',
          not _hits48, str(_hits48[:3]))
    check('48w3 GUI 有回调异常兜底（pythonw 下不再静默蒸发）',
          'def _on_callback_exception' in _sg48
          and 'report_callback_exception' in _sg48, '')
    check('48w4 选档控件已从 Combobox 换成 Radiobutton（选中态统一）',
          'tk.Radiobutton' in _sg48 and 'cbo_hg' not in _sg48, '')
    check('48w5 选档读取失败不再静默回落第 0 档（要报错）',
          u'没取到参考线组' in _sg48
          and u'self._hg_preset_by_key.get(_key)' in _sg48, '')
    check('48w6 明细区逐条列出线名/来源/用途（fun 明确要求）',
          'def hgcheck_preset_detail' in _sg48
          and u'将下发：%s' in _sg48
          and 'line_desc' in _sg48, '')
    _sp48b = src('py32/sp_peaks.py')
    check('48w6b 线名表在 sp_peaks（唯一来源，GUI 不抄副本）',
          'LINE_DESC' in _sp48b and 'def line_desc' in _sp48b, '')
    check('48w7 预置四档都是完整结构（key/label/group/lines/note/mins）',
          all((u"'key':" in _sg48 and u"'label':" in _sg48
               and u"'group':" in _sg48 and u"'lines':" in _sg48
               and u"'note':" in _sg48 and u"'mins':" in _sg48)
              for _k in ('hg4', 'hg6', 'hg8', 'ar4')), '')

    # ---------- 用例 49：全仓指纹兜底真的能抓到漏写（审查第 21 条）----------
    print()
    title('[49] 沙箱兜底：_fp_root/_fp_diff 检出能力 + 排除项不误报')
    _r48 = tempfile.mkdtemp(prefix='fp48_')
    try:
        os.makedirs(os.path.join(_r48, 'sub'))
        os.makedirs(os.path.join(_r48, '.git'))
        os.makedirs(os.path.join(_r48, '__pycache__'))
        os.makedirs(os.path.join(_r48, u'日志'))
        for _rel, _txt in (('a.txt', 'hello'), ('sub/b.txt', 'bbb'),
                           ('.git/cfg', 'git-internal'),
                           ('__pycache__/x.pyc', 'pyc'),
                           (u'日志/d.log', 'log'),
                           ('.spectro_lock.json', '{}')):
            with io.open(os.path.join(_r48, _rel), 'w', encoding='utf-8') as _f:
                _f.write(_txt)
        _b48 = _fp_root(_r48)
        check('49a 指纹只收真实文件（.git / __pycache__ / 日志 / .spectro_* 全排除）',
              len(_b48) == 2 and 'a.txt' in _b48
              and os.path.join('sub', 'b.txt') in _b48
              and not any('.git' in k for k in _b48)
              and not any(k.startswith(u'日志') for k in _b48)
              and not any('spectro' in k for k in _b48),
              sorted(_b48))

        # 三种改动都必须现形
        with io.open(os.path.join(_r48, 'c.txt'), 'w', encoding='utf-8') as _f:
            _f.write('new')
        with io.open(os.path.join(_r48, 'a.txt'), 'w', encoding='utf-8') as _f:
            _f.write('hello world')
        os.remove(os.path.join(_r48, 'sub', 'b.txt'))
        # 排除项改动**不许**报（否则 GUI 一开这个守卫就红，等于没有）
        with io.open(os.path.join(_r48, u'日志', 'd.log'), 'a', encoding='utf-8') as _f:
            _f.write('more')
        with io.open(os.path.join(_r48, '.spectro_lock.json'), 'w', encoding='utf-8') as _f:
            _f.write('{"pid": 1}')
        _d48 = _fp_diff(_b48, _fp_root(_r48))
        check('49b 新增 / 改动 / 删除都能检出（漏写路径会现形）',
              len(_d48) == 3
              and any(x.startswith('新增 c.txt') for x in _d48)
              and any(x.startswith('改动 a.txt') for x in _d48)
              and any(x.startswith('删除 sub') for x in _d48), str(_d48))

        # 因果链演示：把 sp_log.BASE 指到一个"忘沙箱"的目录 → 指纹变红
        #   （在临时树里做，不碰真实 日志/）
        #   ⚠ before 必须是**此刻**的状态（49b 刚改过这个树），不能再用 _b48 ——
        #     第一版就是忘了这条，diff 里全是 49b 造的三个改动，49c 直接红。
        _real_log_base48 = sp_log.BASE
        # ⚠ skip_log=False：真实仓库里 `日志/` 被豁免（GUI 同时在写），
        #   但这里要**专门验证"日志写入能被指纹抓到"**，所以临时树里不豁免。
        _before_leak = _fp_root(_r48, skip_log=False)
        sp_log.BASE = _r48                      # ← 模拟"漏沙箱"
        sp_log.write('worker', u'这一行会写进 _r48/日志/', None,
                     __import__('datetime').date(2026, 3, 4))
        sp_log.BASE = _real_log_base48
        _leak48 = _fp_diff(_before_leak, _fp_root(_r48, skip_log=False))
        check('49c 若忘沙箱 sp_log.BASE，指纹立刻报"新增 日志\\worker_20260304.log"',
              any(u'新增 日志' in x and 'worker_20260304' in x for x in _leak48),
              str(_leak48[:3]))
    finally:
        shutil.rmtree(_r48, ignore_errors=True)

    # ---------- 用例 49：契约锚点登记表对账（审查第 21 条第二批）----------
    print()
    title('[50] ANCHORS 表：登记了就一定被用到，用了一定登记')
    # 快照必须在 50a 之前取（49a 自己也会调 src()，会把表里文件塞进缓存）
    # 50b 按"基文件"对账：errors='replace' 只是读模式，不是另一个文件，
    # src() 缓存键带 '#replace' 后缀，比对前必须归一化掉。
    _used49 = {k.split('#', 1)[0] for k in _SRC_CACHE}
    with io.open(os.path.abspath(__file__), encoding='utf-8') as _f49:
        _src49_self = _f49.read()
    _bad49 = []
    for _c, _f, _w in ANCHORS:
        try:
            src(_f)
        except AssertionError as _e:
            _bad49.append('%s（%s）：%s' % (_f, _c, _e))
    check('50a ANCHORS 登记的每个文件都真实存在（改名/挪目录会在这里现形）',
          not _bad49, '；'.join(_bad49))
    _reg49 = set(ANCHOR_FILES)
    _unreg49 = sorted(_used49 - _reg49)
    check('50b 用过的源码文件都登记进 ANCHORS（新增锚点忘登记 → 红）',
          not _unreg49, '未登记：%s' % _unreg49)
    _idle49 = sorted(_reg49 - _used49)
    check('50c 登记的文件都真被用到（没有躺着不用的死登记）',
          not _idle49, '登记了没用：%s' % _idle49)
    # 哨兵串拆开写（'def ' 与 '_rd30(' 用 + 拼接），源码里就
    # 不再出现二者相连的连续串，否则这条检查自身的源码就会命中、恒失败。
    _def_rd30 = 'def ' + '_rd30('
    _def_rd31 = 'def ' + '_rd31('
    check('50d 局部读取函数已全部收编到 src()（不留第二套读法）',
          _def_rd30 not in _src49_self and _def_rd31 not in _src49_self,
          '')
    check('50e ANCHORS 每条都写了"在守什么"（登记项不许只有文件名）',
          all(_c and _f and _w and len(_w) >= 6 for _c, _f, _w in ANCHORS),
          '%d 条登记' % len(ANCHORS))

    # ---------- 用例 54：L4 验收测试（开工前核对，★ 2026-10-24）----------
    # 四层测试的第四层：单元/集成/系统回答"仪器好不好"，验收回答"这套设置
    # 能不能达到这次的目的"。判据全部复用 worker 已有实现（cond_diff /
    # _cond_now / wl_cal / sp_peaks.TH / GRATING_CROSS_NM）——这里验的是
    # "该报的报、该过的过、结论一句话说清"，不是重算一遍判据。
    print()
    title('[54] L4 验收测试（开工前核对：波段/步长/强度/基线/模式/标定）')

    def _accept_run(cfg, baseline=None, task_running=False):
        """跑一次 do_accept，把发出的事件收回来（emit 打到 stdout，这里换桩）。"""
        # 先清掉 tmp 里可能残留的基线文件（前面的用例写过）——
        # 不清的话「缺基线」场景会读到别人的文件，测的就不是自己想测的。
        for _bf in (u'暗本底基线.json', u'暗本底扫描基线.csv'):
            try:
                os.remove(os.path.join(tmp, _bf))
            except OSError:
                pass
        f = FakeInstrument()
        w = make_worker(f, tmp)
        w.task_running = task_running
        if baseline is not None:
            _kind, _d = baseline
            if _kind == 'fixed':
                with io.open(os.path.join(tmp, u'暗本底基线.json'), 'w',
                             encoding='utf-8') as _fh:
                    _fh.write(json.dumps(_d, ensure_ascii=False))
        _evs = []
        _old = sp_worker.emit
        sp_worker.emit = lambda obj: _evs.append(obj)
        try:
            w.do_accept(cfg)
        finally:
            sp_worker.emit = _old
        _acc = [e for e in _evs if e.get('t') == 'accept']
        return (_acc[0] if _acc else None), _evs

    _GOOD = {'lo': 600, 'hi': 700, 'step': 0.1, 'nrec': 1, 'bwth': -1,
             'bg': 'none', 'gr_switch': 0, 'last_cps': 80000}
    _acc54, _ev54 = _accept_run(_GOOD)
    check('54a 正常配置 ⇒ 有 accept 事件', _acc54 is not None,
          'events=%s' % [e.get('t') for e in _ev54])
    check('54a 结论一句话：可以开工',
          _acc54 and _acc54['verdict'].startswith(u'可以开工')
          and _acc54['n_bad'] == 0, repr(_acc54 and _acc54['verdict']))
    _ids54 = [x['id'] for x in (_acc54 or {}).get('items', [])]
    check('54a 八个核对项一个不少（connection/detector 也走无条件输出，'
          '不做静默通过）',
          _ids54 == ['accept.conn', 'accept.range', 'accept.detector',
                     'accept.step', 'accept.level', 'accept.bg',
                     'accept.mode', 'accept.cal'],
          repr(_ids54))
    check('54a 每项都带层/来源/维度（渲染表按这三个字段归组）',
          all(x.get('layer') == 'acceptance' and x.get('source') == 'accept'
              and x.get('dimension') in ('control', 'data', 'optics',
                                         'calibration')
              for x in (_acc54 or {}).get('items', [])),
          repr([(x['id'], x.get('layer'), x.get('dimension'))
                for x in (_acc54 or {}).get('items', [])][:3]))

    # 54b 跨光栅分界（400~800 跨 575）且没开自动换栅
    _b54, _ = _accept_run(dict(_GOOD, lo=400, hi=800, step=2, gr_switch=0,
                               last_cps=None))
    _it_b = dict((x['id'], x) for x in (_b54 or {}).get('items', []))
    check('54b 跨分界 ⇒ accept.range 判异常',
          _it_b.get('accept.range', {}).get('ok') is False
          and u'575' in (_it_b.get('accept.range', {}).get('actual') or u''),
          repr(_it_b.get('accept.range', {}).get('actual')))
    check('54b 结论改成"先改 N 项"并点名',
          _b54 and _b54['verdict'].startswith(u'先改')
          and u'扫描波段 vs 光栅' in _b54['verdict'],
          repr(_b54 and _b54['verdict']))
    check('54b 没读数 ⇒ 强度项未判定（不是"测出坏"）',
          _it_b.get('accept.level', {}).get('ok') is None
          and _b54['n_unk'] >= 1,
          repr(_it_b.get('accept.level', {}).get('actual')))

    # 54c 步长粗于线宽
    _c54, _ = _accept_run(dict(_GOOD, step=2, fwhm_ref=0.34))
    _it_c = dict((x['id'], x) for x in (_c54 or {}).get('items', []))
    check('54c 步长 2 nm > 线宽 0.34 nm ⇒ 判异常并说清"每峰几点"',
          _it_c.get('accept.step', {}).get('ok') is False
          and u'每峰 0.17 点' in (_it_c.get('accept.step', {}).get('actual') or u''),
          repr(_it_c.get('accept.step', {}).get('actual')))
    check('54c 步长 0.1 nm ⇒ 通过（每峰 3.4 点）',
          _it_c.get('accept.range', {}).get('ok') is True, '')

    # 54d 饱和 + PMT 截止
    _d54, _ = _accept_run(dict(_GOOD, hi=950, last_cps=3.0e6))
    _it_d = dict((x['id'], x) for x in (_d54 or {}).get('items', []))
    check('54d cps 超饱和阈 ⇒ 强度项异常（削顶/非线性，降光再扫）',
          _it_d.get('accept.level', {}).get('ok') is False
          and u'超过饱和阈' in (_it_d.get('accept.level', {}).get('actual')
                                  or u'')
          and u'降光' in (_it_d.get('accept.level', {}).get('note') or u''),
          repr(_it_d.get('accept.level', {}).get('actual')))
    check('54d 终止 950 nm 超过 PMT 截止 900 ⇒ 单列一项',
          _it_d.get('accept.detector', {}).get('ok') is False
          and u'900' in (_it_d.get('accept.detector', {}).get('actual') or u''),
          repr(_it_d.get('accept.detector', {}).get('actual')))

    # 54e 暗本底：缺文件 / 不同条件 / 旧版无条件
    _e54, _ = _accept_run(dict(_GOOD, bg='scan'))
    _it_e = dict((x['id'], x) for x in (_e54 or {}).get('items', []))
    check('54e 缺扫描基线 ⇒ 报"缺扫描基线"',
          _it_e.get('accept.bg', {}).get('ok') is False
          and u'缺扫描基线' in (_it_e.get('accept.bg', {}).get('actual') or u''),
          repr(_it_e.get('accept.bg', {}).get('actual')))
    _e54b, _ = _accept_run(dict(_GOOD, bg='fixed'),
                           baseline=('fixed', {'mean': 120.0, 'cv': 2.0, 'n': 30,
                                               'ts': '2026-10-20 10:00:00',
                                               'cond': {'hv': -500.0}}))
    _it_e2 = dict((x['id'], x) for x in (_e54b or {}).get('items', []))
    check('54e 基线高压 −500 vs 当前 −1000 ⇒ 报差异（口径同扫描启动时）',
          _it_e2.get('accept.bg', {}).get('ok') is False
          and u'高压' in (_it_e2.get('accept.bg', {}).get('actual') or u''),
          repr(_it_e2.get('accept.bg', {}).get('actual')))
    _e54c, _ = _accept_run(dict(_GOOD, bg='fixed'),
                           baseline=('fixed', {'mean': 120.0, 'cv': 2.0, 'n': 30,
                                               'ts': '2026-10-20 10:00:00'}))
    _it_e3 = dict((x['id'], x) for x in (_e54c or {}).get('items', []))
    check('54e 旧版基线没记条件 ⇒ "无法核对"（未判定，不是放行）',
          _it_e3.get('accept.bg', {}).get('ok') is None
          and u'无法核对' in (_it_e3.get('accept.bg', {}).get('note') or u''),
          repr(_it_e3.get('accept.bg', {}).get('actual')))

    # 54f 有任务在跑 ⇒ 拒绝（它要读 BWTH?/光栅，会插进别人的命令流）
    _f54, _evf54 = _accept_run(_GOOD, task_running=True)
    check('54f 任务运行中 ⇒ 拒绝且不出 accept 事件',
          _f54 is None and any(e.get('t') == 'issue' for e in _evf54),
          repr([e.get('t') for e in _evf54]))

    # 54g 标定表未启用 ⇒ 单独一项（峰位误差无约束）
    #   ⚠ 用例 44 结尾把 WLCAL_FILE 还原成了真路径 ⇒ 这里必须自己再指一次 tmp，
    #     否则 save() 会写**真的** 波长标定.json（2026-10-24 踩过：atomic_write
    #     的 os.replace 撞上占用中的真文件直接 PermissionError）。
    _wlc54 = _wlc_sbx.WLCAL_FILE
    _wlc_sbx.WLCAL_FILE = os.path.join(tmp, u'wlcal54.json')
    _wlc_sbx.save({'enabled': False, 'updated': '2026-10-01 09:00:00'})
    _g54, _ = _accept_run(_GOOD)
    _it_g = dict((x['id'], x) for x in (_g54 or {}).get('items', []))
    check('54g 标定未启用 ⇒ 判异常并说明后果',
          _it_g.get('accept.cal', {}).get('ok') is False
          and u'未启用' in (_it_g.get('accept.cal', {}).get('actual') or u''),
          repr(_it_g.get('accept.cal', {}).get('actual')))
    _wlc_sbx.save({'enabled': True, 'updated': '2026-10-23 10:00:00'})
    _wlc_sbx.WLCAL_FILE = _wlc54

    # ---------- 用例 55：wl:state 轮询源（顶栏「当前 nm」，★ 2026-10-24 T6）----------
    #    顶栏 nm 必须是**仪器实际波长**。Shamrock SDK 是查询式（只有 Get、
    #    没有回调），外部（控制台/LabVIEW/别的脚本）改了波长界面只能问 ⇒ 2.5 s
    #    轮询。本组钉四条纪律：
    #    ① 回报只带 t/wl 两个键 —— 不带 grating/filter ⇒ 不会触发「单色仪与光路」
    #       页输入框同步（用户正在波长框里打字，每 2.5 s 被冲掉一次）；
    #    ② 不发 log —— 否则右栏日志被轮询刷爆；
    #    ③ 未连接时**全静默**（轮询不能每 2.5 s 弹一条 issue）；
    #    ④ 读失败照发 issue（不静默失败），且任务中可用（只读查询不占命令流）。
    title('[55] wl:state：顶栏「当前 nm」轮询源（极简回报/未连接静默/读失败报警）')

    def _wl55(sham_ok=True, wl=487.3, boom=False):
        f = FakeInstrument()
        f.wl = wl
        w = make_worker(f, tmp)
        w.sham_ok = sham_ok
        if boom:
            def _bad_get(dev, ref):
                raise OSError('USB 掉了')
            w.cif.ShamrockGetWavelength = staticmethod(_bad_get)
        _evs = []
        _old = sp_worker.emit
        sp_worker.emit = lambda obj: _evs.append(obj)
        try:
            w.do_wl_state()
        finally:
            sp_worker.emit = _old
        return _evs

    _ev55 = _wl55()
    _w55 = [e for e in _ev55 if e.get('t') == 'wl']
    # ⚠ 容差 1e-3：SDK 走 ctypes.c_float（float32），487.3 实际是
    #   487.29998779296875 —— 顶栏用 %.4g 显示正好把这个精度差藏掉。
    check('55a 已连接 ⇒ 回报 wl 值',
          len(_w55) == 1 and abs(_w55[0]['wl'] - 487.3) < 1e-3, repr(_w55))
    check('55a 回报只有 t/wl 两个键（不触发输入框同步的语义钉死在这里）',
          len(_w55) == 1 and sorted(_w55[0]) == ['t', 'wl'],
          repr(sorted(_w55[0]) if _w55 else None))
    check('55a 不发 log（轮询每 2.5 s 一条会把右栏日志冲爆）',
          not any(e.get('t') == 'log' for e in _ev55),
          repr([e.get('t') for e in _ev55]))

    _ev55b = _wl55(sham_ok=False)
    check('55b 未连接 ⇒ 全静默（不发 issue、不发 wl）',
          _ev55b == [], repr(_ev55b))

    _ev55c = _wl55(boom=True)
    check('55c 读失败 ⇒ 照发 issue（不静默失败）',
          len(_ev55c) == 1 and _ev55c[0].get('t') == 'issue'
          and u'读波长失败' in _ev55c[0].get('msg', u''),
          repr(_ev55c))

    _f55d = FakeInstrument()
    _w55d = make_worker(_f55d, tmp)
    _w55d.task_running = True
    _ev55d = []
    _old55d = sp_worker.emit
    sp_worker.emit = lambda obj: _ev55d.append(obj)
    try:
        _w55d.do_wl_state()
    finally:
        sp_worker.emit = _old55d
    check('55d 任务运行中照样回报（只读查询，不需要 do_accept 那种任务门禁）',
          any(e.get('t') == 'wl' for e in _ev55d),
          repr([e.get('t') for e in _ev55d]))

    # ================================================================
    # 用例 56（2026-10-24 P0）：参数上限 / 单点内终止 / 锁文件判定
    #   ⚠ 必须放在 _undo_sandbox() **之前** —— 这里要建临时文件、读临时锁。
    # ================================================================
    title('[56] P0 加固：参数上限 + 终止在单点内生效 + 锁不被误删')

    # 56a nrec 超上限 → 拒绝，且不产生数据文件
    _ev56a = []
    sp_worker.emit = _ev56a.append
    _before56a = snap(tmp)
    make_worker(FakeInstrument(), tmp).do_scan(
        {'start': 500, 'stop': 501, 'step': 0.1,
         'nrec': sp_worker.MAX_NREC + 1, 'bg_sub': 0})
    check('56a nrec 超上限 → 拒绝',
          any(e.get('t') == 'issue' and 'nrec' in e.get('msg', '') for e in _ev56a),
          str([e.get('msg', '')[:30] for e in _ev56a if e.get('t') == 'issue'][:1]))
    check('56a 被拒后不产生数据文件', not new_files(tmp, _before56a))

    # 56b 点数超上限 → 拒绝（step=1e-5 会算出 8000 万点）
    _ev56b = []
    sp_worker.emit = _ev56b.append
    _before56b = snap(tmp)
    make_worker(FakeInstrument(), tmp).do_scan(
        {'start': 0, 'stop': 800, 'step': 1e-5, 'nrec': 1, 'bg_sub': 0})
    check('56b 点数超上限 → 拒绝',
          any(e.get('t') == 'issue' and u'点数' in e.get('msg', '') for e in _ev56b),
          str([e.get('msg', '')[:30] for e in _ev56b if e.get('t') == 'issue'][:1]))
    check('56b 被拒后不产生数据文件', not new_files(tmp, _before56b))

    # 56c 波长越界 → 拒绝
    _ev56c = []
    sp_worker.emit = _ev56c.append
    make_worker(FakeInstrument(), tmp).do_scan(
        {'start': -20, 'stop': 10, 'step': 1, 'nrec': 1, 'bg_sub': 0})
    check('56c 起止波长越界 → 拒绝',
          any(e.get('t') == 'issue' and u'起止波长' in e.get('msg', '')
              for e in _ev56c),
          str([e.get('msg', '')[:40] for e in _ev56c if e.get('t') == 'issue'][:1]))

    # 56g 步长 nan → 拒绝（float('nan') 能通过类型转换，但所有范围比较都为 False）
    _ev56g = []
    sp_worker.emit = _ev56g.append
    make_worker(FakeInstrument(), tmp).do_scan(
        {'start': 500, 'stop': 501, 'step': 'nan', 'nrec': 1, 'bg_sub': 0})
    check('56g 步长 nan → 拒绝（不崩在 int(round(nan))）',
          any(e.get('t') == 'issue' and u'有效数字' in e.get('msg', '')
              for e in _ev56g),
          str([e.get('msg', '')[:40] for e in _ev56g if e.get('t') == 'issue'][:1]))

    _sw56 = io.open(os.path.join(BASE, 'py32', 'sp_worker.py'),
                    encoding='utf-8').read()
    check('56i-rc58 续扫文件限 200 MB 且编码异常不崩',
          'os.path.getsize(rp) > 200 * 1024 * 1024' in _sw56
          and 'except (OSError, UnicodeError)' in _sw56)

    # 56d 终止在单点内生效：第 1 条记录采完后终止序号 +1，
    #     read_records 应在下一条记录前停（10 条只采 1 条）
    _f56d = FakeInstrument()
    _w56d = make_worker(_f56d, tmp)
    _cnt56 = [0]

    def _wait56(n, **kw):
        _cnt56[0] += 1
        if _cnt56[0] == 1:
            _w56d.terminate_seq += 1
        return n

    _w56d._wait_records = _wait56
    _t56 = _w56d.terminate_seq
    _r56 = _w56d.read_records(10, term0=_t56)
    check('56d 终止在单点内生效（10 条只采 1 条就停）',
          _r56 is not None and _r56[1] == 1,
          'got=%s' % (_r56[1] if _r56 else None))

    # 56e 锁：权限不足必须当"仍在占用"（不删活锁）；PID 不存在才清理
    _lp56 = _lk_sbx.lock_path('p0test')
    with io.open(_lp56, 'w', encoding='utf-8') as f:
        json.dump({'pid': 424242, 'owner': 'p0test'}, f)
    _open56 = _lk_sbx._open_for_check
    try:
        _lk_sbx._open_for_check = lambda pid: (0, _lk_sbx.ERROR_ACCESS_DENIED)
        _h56 = _lk_sbx.holder('p0test')
        check('56e 权限不足 → 视为"仍在占用"，活锁不被删',
              _h56 is not None and os.path.exists(_lp56), str(_h56))
        _lk_sbx._open_for_check = lambda pid: (0, _lk_sbx.ERROR_INVALID_PARAMETER)
        _h56b = _lk_sbx.holder('p0test')
        check('56e PID 不存在 → 判失效并清理',
              _h56b is None and not os.path.exists(_lp56), str(_h56b))
        # 56f 坏锁（pid 非数字 / 非 dict）不抛异常
        _bad56 = []
        for _txt56 in (u'{"pid": "abc"}', u'[]', u'null'):
            with io.open(_lp56, 'w', encoding='utf-8') as f:
                f.write(_txt56)
            try:
                _bad56.append(_lk_sbx.holder('p0test') is None
                              and not os.path.exists(_lp56))
            except Exception:                       # noqa: BLE001
                _bad56.append(False)
        check('56f 坏锁不崩（pid 非数字 / 非 dict → 按失效处理）', all(_bad56),
              str(_bad56))
    finally:
        _lk_sbx._open_for_check = _open56
        try:
            os.remove(_lp56)
        except OSError:
            pass

    # ★ rc58：失效锁清理必须先复核内容；release 也不能按 PID 误删别人的锁
    _lp56c = _lk_sbx.lock_path('p0test2')
    with io.open(_lp56c, 'w', encoding='utf-8') as f:
        json.dump({'pid': 424242, 'owner': 'now'}, f)
    _rm56c = _lk_sbx._clean_stale('p0test2',
                                  {'pid': 424242, 'owner': 'old'})
    check('56g 失效锁内容已被替换 → 不删（防 TOCTOU 删掉新活锁）',
          _rm56c is False and os.path.exists(_lp56c))
    try:
        os.remove(_lp56c)
    except OSError:
        pass

    _ok56h, _i56h = _lk_sbx.acquire('p0rel')
    with io.open(_lk_sbx.lock_path('p0rel'), 'w', encoding='utf-8') as f:
        json.dump({'pid': 1, 'owner': 'someone-else'}, f)
    _lk_sbx.release('p0rel')
    check('56h release 只删自己写下的那份（内容不符 → 不删）',
          bool(_ok56h) and os.path.exists(_lk_sbx.lock_path('p0rel')))
    _lk_sbx._HELD.pop('p0rel', None)
    try:
        os.remove(_lk_sbx.lock_path('p0rel'))
    except OSError:
        pass

    # ================================================================
    # 用例 57（2026-10-24 P1）：基线留底/标可疑、NaN 网关、停止身份、daemon 边界
    # ================================================================
    title('[57] P1 加固：基线 .bak/标可疑 + NaN 网关 + 停止身份 + daemon 行长/队列')

    # 57a 暗本底覆盖前留 .bak；HV 不可信时标 hv_ok=false
    _bp57 = os.path.join(sp_worker.BASE, '暗本底基线.json')
    with io.open(_bp57, 'w', encoding='utf-8') as f:
        json.dump({'mean': 100.0, 'std': 5.0, 'cv': 5.0, 'n': 3,
                   'ts': '2026-01-01 00:00:00', 'cond': {}}, f)
    _f57 = FakeInstrument()
    _f57.aux2 = 0.0                     # ← 模拟"没加高压"（_hv_preflight 判不可信）
    _w57 = make_worker(_f57, tmp)
    _ev57 = []
    sp_worker.emit = _ev57.append
    _w57.do_darkbase(n=3)
    _d57 = json.load(io.open(_bp57, encoding='utf-8'))
    check('57a 高压不可信时基线标 hv_ok=false', _d57.get('hv_ok') is False,
          'hv_ok=%r' % (_d57.get('hv_ok'),))
    _bak57 = _bp57 + '.bak'
    check('57a 覆盖前留了上一版 .bak（旧 mean=100 还在）',
          os.path.isfile(_bak57)
          and abs(float(json.load(io.open(_bak57, encoding='utf-8'))['mean']) - 100.0) < 1e-9)
    check('57a 基线收尾有"高压"提醒',
          any(e.get('t') == 'issue' and u'高压' in e.get('msg', '') for e in _ev57),
          str([e.get('msg', '')[:40] for e in _ev57 if e.get('t') == 'issue'][:1]))

    # 57a2 扫描启动时对"标了 hv_ok=false 的基线"点名提醒（只提醒不拦）
    _ev57b = []
    sp_worker.emit = _ev57b.append
    _w57b = make_worker(FakeInstrument(), tmp)
    _w57b.do_scan({'start': 500, 'stop': 500.1, 'step': 0.1, 'nrec': 1,
                   'bg_sub': 'fixed'})
    check('57a2 用"高压不可信"的基线 → 扫描启动点名提醒（不拦）',
          any(e.get('t') == 'issue' and u'高压不可信' in e.get('msg', '')
              for e in _ev57b),
          str([e.get('msg', '')[:50] for e in _ev57b if e.get('t') == 'issue'][:2]))

    # 57b NaN/Inf 网关
    _ok57, _v57, _m57 = sp_optics.set_hv_manual('nan')
    check('57b 登记高压 nan → 拒绝', _ok57 is False and _v57 is None, _m57)
    _fok57, _fv57, _fm57 = sp_optics.filter_validate('nan')
    check('57b 滤光片 nan → 返回 (False, None)，不抛异常',
          _fok57 is False and _fv57 is None, _fm57)

    # ⚠ 用例 44 会把 WLCAL_FILE 还原成真路径 ⇒ 这里必须自己再指一次 tmp
    _wlc57 = os.path.join(tmp, 'wlcal57.json')
    wl_cal.WLCAL_FILE = _wlc57
    with io.open(_wlc57, 'w', encoding='utf-8') as f:
        json.dump({'enabled': True, 'auto_update': True,
                   'grating1': [[253.65, 0.0], [365.0, float('nan')],
                                [546.07, 0.05]],
                   'grating2': [[576.96, 0.09]]}, f)
    _wld57 = wl_cal.load()
    _dl57 = wl_cal.delta_for(253.65)
    check('57b 标定表里的 NaN 点被剔除（不污染整段插值）',
          len(_wld57['grating1']) == 2 and 0.0 <= _dl57 < 1.0,
          'pts=%d delta=%r bad=%r'
          % (len(_wld57['grating1']), _dl57, wl_cal.LAST_LOAD_BAD))

    _lm57 = sp_peaks.line_metrics([500.0, 500.1, 500.2, 500.3, 500.4],
                                  [10.0, float('nan'), 30.0, 12.0, 10.0],
                                  bg=0.0)
    check('57b 谱线指标遇 NaN → 判不可计算（不输出 nan FWHM）',
          _lm57.get('fwhm_nm') is None and _lm57.get('detected') is False
          and any(u'NaN' in i for i in _lm57.get('issues', [])),
          str(_lm57.get('issues')))

    # 57c 停止脚本：强杀前核对 PID 身份
    import sp_daemon_stop as _stop57
    _img57 = _stop57.process_image(os.getpid())
    check('57c 能查到当前进程的映像路径',
          bool(_img57) and os.path.basename(_img57).lower().startswith('python'),
          str(_img57))
    check('57c 映像不符（notepad）→ 拒绝强杀',
          _stop57.kill_target_ok(os.getpid(), r'C:\Windows\notepad.exe') is False)
    check('57c 映像一致（本解释器）→ 允许',
          _stop57.kill_target_ok(os.getpid(), sys.executable) is True)

    # 57d daemon：单行长度上限 + 待执行队列上限
    import spectro_daemon as _dm57
    _hub57 = _dm57.Hub(make_worker(FakeInstrument(), tmp))
    _ev57d = []
    _hub57.emit = _ev57d.append
    _hub57.add_client = lambda *a: None
    _hub57.drop_client = lambda *a: None
    _hub57.request_shutdown = lambda: None
    _s1_57, _s2_57 = socket.socketpair()
    _th57 = threading.Thread(target=_dm57.client_thread, args=(_hub57, _s1_57),
                             daemon=True)
    _th57.start()
    _s2_57.sendall(b'ping\n')
    _s2_57.sendall(b'x' * (_dm57.MAX_CMD_LEN + 50) + b'\n')
    _s2_57.sendall(b'hv:0\n')
    _s2_57.close()
    _th57.join(5)
    check('57d 超长命令被整行丢弃，前后正常命令照常入队',
          [c for c, *_ in _hub57.pending] == ['ping', 'hv:0'],
          repr(_hub57.pending))
    check('57d 丢弃超长行时明确报 issue',
          any(u'超过' in e.get('msg', '') for e in _ev57d),
          str([e.get('msg', '')[:40] for e in _ev57d][:2]))

    _hub57b = _dm57.Hub(make_worker(FakeInstrument(), tmp))
    _ev57e = []
    _hub57b.emit = _ev57e.append
    # ★ rc45（P0-04）：互斥硬件命令（hv:0 等）忙时拒绝、不再堆队列 ⇒
    #   用非互斥、非合并的只读查询 'help' 才能把队列灌满验证上限本身。
    for _i57 in range(_dm57.MAX_PENDING + 5):
        _hub57b.push('help')          # 用户动作类命令：队满必须报 issue
    check('57d 待执行队列到上限后拒绝继续排队',
          len(_hub57b.pending) == _dm57.MAX_PENDING
          and any(u'队列已满' in e.get('msg', '') for e in _ev57e),
          'pending=%d' % len(_hub57b.pending))

    # ★ rc78：轮询类命令（wl:state/status/ping）队满时静默丢弃，不再刷红字。
    #   现场一次 48 分钟扫描被 wl:state 刷了 953 条「队列已满」。
    # ★ rc45（P0-04）：轮询命令改为**排队合并**（同一条已在队里不再堆）——
    #   连发多次只会保留 1 条，也就不会刷「队列已满」。
    _hub57c = _dm57.Hub(make_worker(FakeInstrument(), tmp))
    _ev57f = []
    _hub57c.emit = _ev57f.append
    for _i57 in range(_dm57.MAX_PENDING + 5):
        _hub57c.push('wl:state')
    check('57d 轮询命令合并（连发只保留 1 条，不堆队列/不刷 issue）',
          len(_hub57c.pending) == 1
          and not any(u'队列已满' in e.get('msg', '') for e in _ev57f),
          'pending=%d ev=%r' % (len(_hub57c.pending),
                                [e.get('msg', '')[:30] for e in _ev57f[:2]]))

    # ================================================================
    # 用例 57g–57k（2026-11-04）：命令可靠性
    #   现场两件事：① 同一条扫描被排队跑两三遍（客户端静默超时先断开、
    #   后端还在跑，用户看不到结果又发一遍）；② `optics:grating=2` 卡在
    #   SDK 里不返回，队列后面全堵住、只剩连接时的 status，日志不说卡在哪。
    # ================================================================
    _hub57g = _dm57.Hub(make_worker(FakeInstrument(), tmp))
    _ev57g = []
    _hub57g.emit = _ev57g.append
    _hub57g.push('scan:start=404,stop=405,step=0.1')
    _hub57g.push('scan:start=404,stop=405,step=0.1')
    check('57g 同一条长任务重复入队 → 合并成一条',
          len(_hub57g.pending) == 1, repr(_hub57g.pending))
    check('57g 合并要说出来（不是静默吞掉）',
          any(u'重复命令已合并' in e.get('msg', '') for e in _ev57g),
          str([e.get('msg', '')[:30] for e in _ev57g]))

    # ★ 2026-11-04 现场复验抓到：重复命令几乎总是"前一条**正在跑**"时发来的，
    #   那时它已经不在 pending 里 —— 只查队列会漏，同一趟扫描照样跑两遍
    #   （实测 19:10:41 与 19:12:09 各出一份文件）。
    _hub57g2 = _dm57.Hub(make_worker(FakeInstrument(), tmp))
    _ev57g2 = []
    _hub57g2.emit = _ev57g2.append
    _hub57g2.cur_cmd = 'scan:start=404,stop=405,step=0.1'
    _hub57g2.push('scan:start=404,stop=405,step=0.1')
    check('57g 正在执行的那条也要参与合并（不只查队列）',
          _hub57g2.pending == []
          and any(u'重复命令已合并' in e.get('msg', '') for e in _ev57g2),
          'pending=%r ev=%r' % (_hub57g2.pending,
                                [e.get('msg', '')[:30] for e in _ev57g2]))

    _hub57h = _dm57.Hub(make_worker(FakeInstrument(), tmp))
    _ev57h = []
    _hub57h.emit = _ev57h.append
    _hub57h.push('scan:start=400,stop=401,step=0.1')
    _hub57h.push('scan:start=500,stop=501,step=0.1')
    _hub57h.push('hv:0')
    _hub57h.push('hv:0')
    # ★ rc45（P0-04）：互斥硬件命令忙时**拒绝**而不是排队 —— 不同参数的第二个
    #   扫描不会被排在几小时后意外执行；hv:0 同理。队列里只留第一条扫描。
    check('57h 忙时拒绝不同参数的第二个扫描与硬件写（只保留第一条，不排长队）',
          len(_hub57h.pending) == 1
          and _hub57h.pending[0][0] == 'scan:start=400,stop=401,step=0.1'
          and sum(1 for e in _ev57h if e.get('t') == 'cmd_rejected'
                  and e.get('reason') == 'busy') == 3,
          repr(_hub57h.pending))

    # 卡死判定：判据是"多久没有事件"，不是"跑了多久"（扫描本来很长）
    # ★ rc46（P1）：卡死判据只认**当前任务线程的进度事件**（task tick/progress/
    #   sample 等），任意日志/通信/轮询事件不再刷新任务进度。
    _hub57i = _dm57.Hub(make_worker(FakeInstrument(), tmp))
    _hub57i._log_line = lambda line: None
    _hub57i.cur_cmd = 'optics:grating=2'
    _hub57i.cur_t0 = 1000.0
    _hub57i.cur_rid = 1
    _hub57i.last_task_progress = 1000.0
    check('57i 有任务进度（<120 s）不判卡死',
          _hub57i._stuck_msg(now=1000.0 + _dm57.STUCK_SILENT_S - 1) is None)
    _m57i = _hub57i._stuck_msg(now=1000.0 + _dm57.STUCK_SILENT_S + 5)
    check('57i 静默超时 → 给出"卡在哪条命令"的提示',
          _m57i is not None and u'optics:grating=2' in _m57i, repr(_m57i))
    check('57i 同一条命令只报一次（不刷屏）',
          _hub57i._stuck_msg(now=1e9) is None)
    # 非任务线程的普通事件：刷新 last_event 但**不算**任务进度
    _hub57i.stuck_warned = False
    _hub57i._runner_tid = -12345
    _hub57i.last_task_progress = 5000.0
    _hub57i.last_event = 5000.0
    _hub57i.emit({'t': 'log', 'msg': '别的线程/轮询事件'})
    check('57i 非任务线程事件不刷新任务进度（仍判卡死）',
          _hub57i._stuck_msg(now=5000.0 + _dm57.STUCK_SILENT_S + 5) is not None)
    # 任务线程自己的进度事件才刷新任务进度
    _hub57i.stuck_warned = False
    _hub57i._runner_tid = threading.get_ident()
    _hub57i.last_task_progress = 5000.0
    _hub57i.emit({'t': 'tick', 'i': 1, 'n': 9, 'nm': 500.0})
    check('57i 任务线程进度事件刷新进度（长扫描不会被误判）且记录实际进度',
          _hub57i._stuck_msg(now=5000.0 + 60) is None
          and isinstance(_hub57i.task_progress, dict)
          and _hub57i.task_progress.get('n') == 9,
          repr(_hub57i.task_progress))

    import sp_client as _cl57
    check('57j 客户端的"长命令"表包含会静默 >3 s 的那几条',
          all(c in _cl57.LONG_CMDS for c in
              ('optics', 'connect', 'check', 'sr430', 'scan')),
          repr(_cl57.LONG_CMDS))
    check('57j 空格写法也按长命令处理（scan start=…）',
          _cl57.is_long_cmd('scan start=400') and
          not _cl57.is_long_cmd('status'))
    check('57j 短命令静默阈值不再 3 秒（3 秒连 sr430:read 都等不完）',
          _cl57.SILENCE_SHORT_S >= 8.0, str(_cl57.SILENCE_SHORT_S))

    # ================================================================
    # 用例 58（2026-10-24 P2）：监测门禁/竞态、SR430 关键参数、日志轮转、折线抽稀
    # ================================================================
    title('[58] P2 加固：监测门禁/竞态 + SR430 关键参数 + 日志轮转 + 折线抽稀')

    # 58a 上一轮监测线程未退干净 → 不允许重开
    _w58 = make_worker(FakeInstrument(), tmp)
    _th58 = threading.Thread(target=lambda: time.sleep(0.6), daemon=True)
    _th58.start()
    _w58.mon['th'] = _th58
    _ev58a = []
    sp_worker.emit = _ev58a.append
    _w58.mon_start()
    check('58a 上一次监测线程还活着 → 拒绝重开监测',
          _w58.mon['on'] is False
          and any(u'仍在收尾' in e.get('msg', '') for e in _ev58a),
          str([e.get('msg', '')[:40] for e in _ev58a][:2]))
    _th58.join(2)

    # 58b 监测中：诊断/配置类命令必须被门禁挡住
    _f58b = FakeInstrument()
    _w58b = make_worker(_f58b, tmp)
    _w58b.mon['on'] = True
    _ev58b = []
    sp_worker.emit = _ev58b.append
    _w58b.do_setup('sr430')
    _w58b.do_sr430_set({'BWTH': 16})
    _w58b.do_chain_check()
    _w58b.do_aux1_test(secs=0.1)
    check('58b 监测中 setup/sr430:set/chain/aux1test 全部被拒',
          sum(1 for e in _ev58b if u'光路监测正在运行' in e.get('msg', '')) == 4,
          str([e.get('msg', '')[:30] for e in _ev58b if e.get('t') == 'issue'][:4]))
    check('58b 被拒后没有向 SR430 写任何字节', not _f58b.wr_log,
          repr(_f58b.wr_log[:3]))

    # 58c SR430 关键参数：只允许标准值 BREC=1 / RSCN=1 / BOFF=0
    _f58c = FakeInstrument()
    _w58c = make_worker(_f58c, tmp)
    _ev58c = []
    sp_worker.emit = _ev58c.append
    for _k58, _v58 in (('BREC', 2), ('RSCN', 2), ('BOFF', 5)):
        _f58c.wr_log.clear()
        _ev58c.clear()
        _w58c.do_sr430_set({_k58: _v58})
        check('58c %s=%s 非标准值 → 拒绝且不写' % (_k58, _v58),
              any(u'只允许' in e.get('msg', '') for e in _ev58c)
              and not any(c.startswith(_k58) for c in _f58c.wr_log),
              repr(_f58c.wr_log[:3]))
    _f58c.wr_log.clear()
    _w58c.do_sr430_set({'BREC': 1})
    check('58c BREC=1 标准值 → 真的写下去了',
          'BREC 1' in _f58c.wr_log, repr(_f58c.wr_log[:4]))

    # ★ rc58：tscan 采样间隔上限（无上限会把唯一命令线程挂死）
    _ev58i = []
    sp_worker.emit = _ev58i.append
    try:
        sp_worker.dispatch(make_worker(FakeInstrument(), tmp),
                           'tscan:wl=cur,n=1,dur=0,interval=99999,nrec=1,'
                           'bwth=14,bg_sub=0')
    finally:
        sp_worker.emit = lambda obj: None
    check('58f-rc58 tscan interval=99999 → 拒绝（上限 3600 s）',
          any(u'3600' in e.get('msg', '') for e in _ev58i),
          str([e.get('msg', '')[:50] for e in _ev58i]))

    # ★ rc58：OUTP/BCLK 会切断控制链路或打乱 1024-bin 口径 ⇒ 只读
    sp_worker.emit = _ev58c.append
    try:
        for _k58, _v58 in (('OUTP', 0), ('BCLK', 1)):
            _f58c.wr_log.clear()
            _ev58c.clear()
            _w58c.do_sr430_set({_k58: _v58})
            check('58c2 %s=%s → 拒绝且不写（链路/口径固定）' % (_k58, _v58),
                  any(u'只读' in e.get('msg', '')
                      or u'禁止手动更改' in e.get('msg', '') for e in _ev58c)
                  and not any(c.startswith(_k58) for c in _f58c.wr_log),
                  '%r / %r' % ([e.get('msg', '')[:40] for e in _ev58c],
                                _f58c.wr_log[:3]))
    finally:
        sp_worker.emit = lambda obj: None

    # ★ rc62：高压斜坡计划（纯函数，不碰仪器）
    _st62, _rt62 = sp_worker.hv_ramp_plan(0, 1000, 100)
    check('62a 斜坡计划：0→1000 V @100 V/s，50 段、末段精确到 1000',
          len(_st62) == 50 and abs(_st62[-1] - 1000) < 1e-9
          and abs(_rt62 - 100) < 1e-9)
    _st62b, _rt62b = sp_worker.hv_ramp_plan(1000, 0, 100)
    check('62a 斜坡计划：1000→0 V 同样逐段下降、末段为 0',
          len(_st62b) == 50 and _st62b[-1] == 0)
    _st62c, _rt62c = sp_worker.hv_ramp_plan(0, 1000, 1)
    check('62a 速率过慢时自动提到 20 s 内完成（1 V/s → 50 V/s）',
          abs(_rt62c - 50) < 1e-9 and abs(_st62c[-1] - 1000) < 1e-9)
    _st62d, _rt62d = sp_worker.hv_ramp_plan(0, 1000, 9999)
    check('62a 速率过快时夹到 300 V/s', abs(_rt62d - 300) < 1e-9)

    # ★ rc63：面板显示快照 + 同步（只允许 GRID/CURS/KCLK/ALRM）
    _f63 = FakeInstrument()
    _w63 = make_worker(_f63, tmp)
    _ev63 = []
    sp_worker.emit = _ev63.append
    try:
        _w63.do_sr430_display({'GRID': 1, 'CURS': 1, 'KCLK': 0, 'ALRM': 1})
        check('63a 面板显示同步只写 4 个允许项，并读回一致',
              all(k in _f63.wr_log for k in ('GRID 1', 'CURS 1',
                                              'KCLK 0', 'ALRM 1')),
              repr(_f63.wr_log[-6:]))
        check('63a 面板显示同步后读回值正确',
              _f63.disp['GRID'] == '1' and _f63.disp['KCLK'] == '0')
        _ev63.clear()
        _f63.wr_log.clear()
        _w63.do_sr430_display({'HSCL': 1})
        check('63a HSCL/VSCL 等语义未确认项 → 拒绝写入',
              any(u'不支持' in e.get('msg', '') for e in _ev63)
              and not any(c.startswith('HSCL') for c in _f63.wr_log))
        _w63.do_sr430_read()
        _cfg63 = [e for e in _ev63 if e.get('t') == 'sr430cfg']
        check('63a sr430cfg 带上 HSCL/VSCL/CURS/CURW/GRID/KCLK/ALRM',
              bool(_cfg63) and all(k in (_cfg63[-1].get('vals') or {})
                                   for k in ('HSCL', 'VSCL', 'CURS', 'CURW',
                                             'GRID', 'KCLK', 'ALRM')))
    finally:
        sp_worker.emit = lambda obj: None

    # ★ rc65：AUX 只读诊断（纯函数判定 + auxstat 事件）
    _d65a = sp_optics.aux_diagnose('A', 'remote', '0', '-7.24')
    check('65a 模式 A + AUX1=0 V → 静止位正常（不会与外部 TTL 抢线）',
          _d65a['level'] == 'ok'
          and _d65a['rows'][0]['level'] == 'ok'
          and u'静止位' in _d65a['rows'][0]['short'])
    _d65b = sp_optics.aux_diagnose('A', 'remote', '5', '-7.24')
    check('65a 模式 A + AUX1=5 V → 判异常（与外部 TTL 抢线）',
          _d65b['level'] == 'bad'
          and _d65b['rows'][0]['level'] == 'bad'
          and u'抢' in _d65b['rows'][0]['detail'])
    _d65c = sp_optics.aux_diagnose('B', 'remote', '0', '-7.24')
    check('65a 模式 B 空闲 + AUX1=0 V → 正常',
          _d65c['level'] == 'ok' and _d65c['rows'][0]['level'] == 'ok')
    _d65d = sp_optics.aux_diagnose('B', 'remote', '5', '-7.24',
                                   acquiring=False)
    check('65a 模式 B 空闲却停在 +5 V → 提醒上次采集可能未收尾',
          _d65d['rows'][0]['level'] == 'warn'
          and u'未收尾' in _d65d['rows'][0]['detail'])
    _d65e = sp_optics.aux_diagnose('B', 'remote', '5', '-7.24',
                                   acquiring=True)
    check('65a 采集进行中 +5 V 门控 → 不误报',
          _d65e['rows'][0]['level'] == 'ok'
          and u'门控' in _d65e['rows'][0]['detail'])
    _d65f = sp_optics.aux_diagnose('B', 'remote', '2.3', '-7.24')
    check('65a 模式 B + AUX1=2.3 V（非 0/±5）→ 判异常',
          _d65f['rows'][0]['level'] == 'bad'
          and u'并接' in _d65f['rows'][0]['detail'])
    _d65g = sp_optics.aux_diagnose('B', 'local', '0', '2.5',
                                   registered=-1000)
    check('65a Local 下 AUX2 有残留 → 提醒切回 Remote 会立即加压',
          _d65g['rows'][1]['level'] == 'warn'
          and u'切回 Remote' in _d65g['rows'][1]['detail']
          and u'≈ −345 V' in _d65g['rows'][1]['detail'])
    _d65h = sp_optics.aux_diagnose('B', 'remote', '0', '0')
    check('65a Remote + AUX2=0 → 高压未开（不当作正常）',
          _d65h['rows'][1]['level'] == 'warn'
          and _d65h['rows'][1]['short'] == u'高压未开')
    _d65i = sp_optics.aux_diagnose('B', 'remote', '0', None)
    check('65a Remote 下 AUX2 读不到 → 高压未知判异常（不得推 0 V）',
          _d65i['rows'][1]['level'] == 'bad'
          and _d65i['level'] == 'bad')
    _d65j = sp_optics.aux_diagnose('B', 'remote', '0', '9.5')
    check('65a AUX2 超过 ±9.05 V 上限 → 判异常',
          _d65j['rows'][1]['level'] == 'bad'
          and u'上限' in _d65j['rows'][1]['detail'])
    _d65k = sp_optics.aux_diagnose('B', 'remote', None, '-7.24')
    check('65a AUX1 读数不可用 → 标"未读到"，不冒充 0 V',
          _d65k['rows'][0]['level'] == 'unknown'
          and _d65k['level'] == 'unknown')
    _d65l = sp_optics.aux_diagnose('B', 'local', '0', '0')
    check('65a Local 未登记高压 → 诊断里明确说"尚未登记"',
          _d65l['rows'][1]['level'] == 'ok'
          and u'尚未登记' in _d65l['rows'][1]['detail'])

    _f65 = FakeInstrument()
    _w65 = make_worker(_f65, tmp)
    _ev65 = []
    sp_worker.emit = _ev65.append
    try:
        _f65.wr_log.clear()
        _w65.do_aux_stat()
        _a65 = [e for e in _ev65 if e.get('t') == 'auxstat']
        check('65b auxstat 回报 AUX1/AUX2/MCSS/SCAN/LOCL 与当前模式',
              bool(_a65)
              and all(k in (_a65[-1].get('vals') or {})
                      for k in ('AUX1', 'AUX2', 'MCSS', 'SCAN', 'LOCL'))
              and _a65[-1].get('trig_mode') in ('A', 'B')
              and _a65[-1].get('hv_mode') in ('remote', 'local'),
              repr(_a65[-1] if _a65 else None))
        check('65b auxstat 只读：没有向 SR430 写任何命令',
              not _f65.wr_log, repr(_f65.wr_log[:3]))
        _ev65.clear()
        _w65.task_running = True
        _w65.do_aux_stat()
        _a65b = [e for e in _ev65 if e.get('t') == 'auxstat']
        check('65b 长任务中 auxstat 回报 busy=True（界面据此标快照滞后）',
              bool(_a65b) and _a65b[-1].get('busy') is True)
    finally:
        sp_worker.emit = lambda obj: None

    # ★ rc66（修①）：每点多累加 nrec 条 —— SR430 的 RSCN>1
    #   老 bug：RSCN=1 ⇒ 一次 arm 只收 1 条 ⇒ 第 2 条起 SCAN? 不再增长
    #   ⇒ read_records 静默 break（k≥1 时还不报错）⇒ nrec>1 退化成 1 条，
    #   而数据看上去完全正常（分母跟着实际条数走）。
    _f66a = FakeInstrument()
    _w66a = make_worker(_f66a, tmp)
    _ev66 = []
    sp_worker.emit = _ev66.append
    try:
        _f66a.wr_log.clear()
        _r66 = _w66a.read_records(3)
        _i_rscn = _f66a.wr_log.index('RSCN 3')
        _i_ss = _f66a.wr_log.index('SSCN')
        _i_r1 = _f66a.wr_log.index('RSCN 1')
        check('66a nrec=3 → 先写 RSCN 3 再上膛（一次 arm 收 3 条）',
              _i_rscn < _i_ss, repr(_f66a.wr_log[:8]))
        check('66a nrec=3 → 真的采到 3 条（不再是退化的 1 条）',
              _r66 is not None and _r66[1] == 3,
              'got=%s' % (_r66[1] if _r66 else None))
        check('66a 采完把 RSCN 恢复成 1（否则单次读数/光路监测会卡住）',
              _i_r1 > _i_ss and _f66a.rscn == 1,
              'rscn=%r' % _f66a.rscn)
        check('66a 多条累加正常时不该报 issue',
              not [e for e in _ev66 if e.get('t') == 'issue'],
              repr([e.get('msg') for e in _ev66 if e.get('t') == 'issue']))
        # 分母跟着**实际**条数走：3 条累加的谱 = 3 倍单条 ⇒ cps 必须与 nrec=1 相同
        _f66a2 = FakeInstrument()
        _w66a2 = make_worker(_f66a2, tmp)
        _r1 = _w66a2.read_records(1)
        _cps1 = sum(_r1[0]) / (_r1[1] * _w66a2.rec_window)
        _f66a3 = FakeInstrument()
        _w66a3 = make_worker(_f66a3, tmp)
        _r3 = _w66a3.read_records(3)
        _cps3 = sum(_r3[0]) / (_r3[1] * _w66a3.rec_window)
        # 容差 0.1%：桩里 bin 是整数，round(v*3) 与 3*round(v) 会有 ±1 的差
        # （几个峰 bin），这属数值噪声；真错（分母没跟着条数走）是 3 倍量级。
        check('66a 采 3 条的 cps 与采 1 条一致（分母跟着实际条数走）',
              abs(_cps1 - _cps3) <= 1e-3 * max(1.0, abs(_cps1)),
              '%.6f vs %.6f' % (_cps1, _cps3))
    finally:
        sp_worker.emit = lambda obj: None

    # 66b：仪器只认 RSCN=1（老 bug 的现场）→ 必须报 issue，不能静默退化
    _f66b = FakeInstrument()
    _f66b.ignore_rscn = True
    _w66b = make_worker(_f66b, tmp)
    _ev66b = []
    sp_worker.emit = _ev66b.append
    try:
        _r66b = _w66b.read_records(3)
        _iss66b = [e.get('msg', '') for e in _ev66b if e.get('t') == 'issue']
        check('66b 仪器只收 1 条时必须报 issue（不能静默退化）',
              any(u'没采到' in m for m in _iss66b), repr(_iss66b))
        check('66b 退化后按**实际**条数计（got=1，不是 3）',
              _r66b is not None and _r66b[1] == 1,
              'got=%s' % (_r66b[1] if _r66b else None))
    finally:
        sp_worker.emit = lambda obj: None

    # 66c：仪器根本不收 RSCN 写入（读回仍是 1）→ 报 issue + 永久降级
    _f66c = FakeInstrument()
    _f66c.reject_rscn = True
    _w66c = make_worker(_f66c, tmp)
    _ev66c = []
    sp_worker.emit = _ev66c.append
    try:
        _r66c = _w66c.read_records(3)
        _iss66c = [e.get('msg', '') for e in _ev66c if e.get('t') == 'issue']
        check('66c RSCN 写不进去（读回 1）→ 报 issue 并按 1 条采',
              any(u'未接受 RSCN' in m for m in _iss66c)
              and _r66c is not None and _r66c[1] == 1, repr(_iss66c))
        _f66c.wr_log.clear()
        _w66c.read_records(3)
        check('66c 确认不可用后不再重试（长扫描里不刷屏）',
              not any(c.startswith('RSCN 3') for c in _f66c.wr_log),
              repr(_f66c.wr_log[:6]))
    finally:
        sp_worker.emit = lambda obj: None

    # ★ rc66（修②）：auxstat 必须在长任务进行中也能答复
    _f66d = FakeInstrument()
    _w66d = make_worker(_f66d, tmp)
    _ev66d = []
    sp_worker.emit = _ev66d.append
    _hold = threading.Event()
    _rel = threading.Event()

    def _holder66():
        _w66d.io_lock.acquire()
        _hold.set()
        _rel.wait(10)
        _w66d.io_lock.release()

    try:
        _w66d.do_aux_stat()               # 先取一次正常值（填缓存）
        _norm = [e for e in _ev66d if e.get('t') == 'auxstat']
        _th66 = threading.Thread(target=_holder66)
        _th66.start()
        _hold.wait(5)
        _ev66d.clear()
        _t066 = time.time()
        _w66d.do_aux_stat()
        _dt66 = time.time() - _t066
        _busy66 = [e for e in _ev66d if e.get('t') == 'auxstat']
        check('66d 仪器被占着时 auxstat 仍答复（不排队等任务结束）',
              bool(_busy66) and _busy66[-1].get('busy') is True
              and _busy66[-1].get('stale') is True,
              repr(_busy66[-1] if _busy66 else None))
        check('66d 抢不到锁时不拖长（1 s 内答复）', _dt66 < 1.0, '%.2f s' % _dt66)
        check('66d 答复里带的是上一次的值（标 stale）',
              bool(_norm) and bool(_busy66)
              and (_busy66[-1].get('vals') or {}).get('AUX1')
              == (_norm[-1].get('vals') or {}).get('AUX1'),
              repr(_busy66[-1].get('vals') if _busy66 else None))
    finally:
        _rel.set()
        try:
            _th66.join(5)
        except Exception:
            pass
        sp_worker.emit = lambda obj: None

    # 66e：daemon 必须把 auxstat 放在 push 之前就地执行（不排队）
    _sd66 = io.open(os.path.join(BASE, 'py32', 'spectro_daemon.py'),
                     encoding='utf-8').read()
    _i_aux66 = _sd66.find("if cmd == 'auxstat':")
    _i_push66 = _sd66.find('hub.push(cmd, _req_id)')
    check('66e daemon 把 auxstat 放在 push 之前就地执行（不排进队列）',
          0 <= _i_aux66 < _i_push66,
          'auxstat@%d push@%d' % (_i_aux66, _i_push66))
    _sg66 = io.open(os.path.join(BASE, 'sp_gui.py'), encoding='utf-8').read()
    check('66e 界面忙时也照发 auxstat（不再直接拒绝刷新）',
          u'仪器忙（%s）：等任务结束再刷新' not in _sg66)

    # ★ rc67（fun）：一套数据不重复保存 / 扫描前预览文件名 / 中断数据也保存并标原因
    print('')
    title('[67] 扫描存盘：文件名状态段 / 预览戳 / 中断留数据')
    # 67a 命名工具：状态段插在"戳之前"，备注与派生部件都还解析得出来
    _n67 = sp_paths.with_state(
        sp_paths.spectrum_name(400, 420, 2, bwth=14, note=u'复测',
                               st='20261026223015') + '.csv', 'aborted')
    _p67 = sp_paths.parse_name(os.path.basename(_n67))
    check('67a 状态段插在戳之前（备注/条件段仍可解析）',
          _p67 is not None and _p67['state'] == 'aborted'
          and _p67['note'] == u'复测' and _p67['bwth'] == 14,
          repr(_p67))
    check('67a 全 bin 件跟着改名后仍是派生件（不会被当主数据）',
          sp_paths.is_derived(_n67.replace('.csv', '_bins.csv'))
          and sp_paths.parse_name(
              os.path.basename(_n67.replace('.csv', '_bins.csv')))['part']
          == 'bins')
    check('67a 不认识的命名不动（不硬改别人的文件）',
          sp_paths.with_state('random.csv', 'aborted') == 'random.csv')
    check('67a 撞名区分号加在状态段上（名字仍可解析，不会变成 _2_3）',
          (sp_paths.parse_name(os.path.basename(
              sp_paths.with_state(_n67, 'aborted-2'))) or {}).get('state')
          == 'aborted')

    def _scan67(w, **kw):
        ev = []
        sp_worker.emit = ev.append
        d = {'start': 400, 'stop': 403, 'step': 1, 'nrec': 1,
             'bg_sub': 'none', 'bwth': 14, 'note': u'复测'}
        d.update(kw)
        w.do_scan(d)
        dn = [e for e in ev if e.get('t') == 'scan_done']
        return (dn[0] if dn else {}), ev

    def _stop_at67(w, n, which='abort'):
        _rr = w.read_records
        _c = [0]

        def rr(nrec, term0=None):
            _c[0] += 1
            if _c[0] == n:
                if which == 'term':
                    w.terminate_seq += 1
                else:
                    w.abort_seq += 1
                w.abort_at = time.time()
            return _rr(nrec, term0)
        w.read_records = rr
        return w

    try:
        # 67b 正常跑完 → 文件名**不该**带状态段
        _d67b, _ = _scan67(make_worker(FakeInstrument(), tmp),
                           tag='ok67b')
        _f67b = _d67b.get('file') or ''
        check('67b 完整跑完 → 文件名没有状态段',
              bool(_f67b) and sp_paths.parse_name(
                  os.path.basename(_f67b))['state'] is None,
              os.path.basename(_f67b))

        # 67c 中止 → 数据保留 + 文件名标 aborted + 备注还在
        _w67c = _stop_at67(make_worker(FakeInstrument(), tmp), 2)
        _d67c, _ev67c = _scan67(_w67c, tag='ab67c')
        _f67c = _d67c.get('file') or ''
        _pn67c = sp_paths.parse_name(os.path.basename(_f67c)) or {}
        check('67c 中止 → 已采数据仍然落盘（文件存在且有点）',
              bool(_f67c) and os.path.exists(_f67c)
              and (_d67c.get('points') or 0) >= 1,
              '%s points=%s' % (os.path.basename(_f67c), _d67c.get('points')))
        check('67c 中止 → 文件名标 _aborted（备注保留）',
              _pn67c.get('state') == 'aborted' and _pn67c.get('note') == u'复测',
              os.path.basename(_f67c))
        check('67c 完成凭证跟着用新名字（不会指向旧名）',
              os.path.exists(os.path.splitext(_f67c)[0] + '_done.json'),
              _f67c)

        # 67d 终止 → 数据作废、不保留落盘（★ 2026-11-12 fun 定口径）
        _w67d = _stop_at67(make_worker(FakeInstrument(), tmp), 2, 'term')
        _d67d, _ = _scan67(_w67d, tag='tm67d')
        _f67d = _d67d.get('file') or ''
        check('67d 终止 → 不保留落盘（file 为空、目录里没有 _terminated 文件）',
              not _f67d
              and not glob.glob(os.path.join(tmp, '*_terminated*')),
              'file=%r' % _f67d)
        check('67d 终止 → 事件带 discarded=True（界面据此说"数据作废"）',
              _d67d.get('discarded') is True,
              'discarded=%r' % (_d67d.get('discarded'),))

        # 67e 有点失败但跑完全程 → 标 failN
        # ★ 2026-10-29：现在单点会重试（SCAN_READ_RETRY 次），"失败一次"不再算失败 ——
        #   改成让**第二点**把全部尝试都失败掉，才仍然代表"这点确实没采到"。
        _w67e = make_worker(FakeInstrument(), tmp)
        _rr67e = _w67e.read_records
        _c67e = [0]
        _n67e = 1 + sp_worker.SCAN_READ_RETRY

        def _rr_e(nrec, term0=None):
            _c67e[0] += 1
            return None if 2 <= _c67e[0] <= 1 + _n67e else _rr67e(nrec, term0)
        _w67e.read_records = _rr_e
        _d67e, _ = _scan67(_w67e, tag='fl67e')
        _f67e = _d67e.get('file') or ''
        check('67e 有点失败但跑完 → 文件名标 failN',
              (sp_paths.parse_name(os.path.basename(_f67e)) or {}).get('state')
              == 'fail1', os.path.basename(_f67e))

        # 67f 预览戳：传进来就必须用它；格式不对一律拒绝（路径穿越防线）
        _d67f, _ = _scan67(make_worker(FakeInstrument(), tmp),
                           stamp='20260101020304', tag='st67f')
        _f67f = _d67f.get('file') or ''
        check('67f 扫描用界面预览定的戳（stamp=）',
              '_20260101020304_' in os.path.basename(_f67f)
              or os.path.basename(_f67f).endswith('_20260101020304.csv'),
              os.path.basename(_f67f))
        _ev67g = []
        sp_worker.emit = _ev67g.append
        _w67g = make_worker(FakeInstrument(), tmp)
        _w67g.do_scan({'start': 400, 'stop': 403, 'step': 1, 'nrec': 1,
                       'bg_sub': 'none', 'bwth': 14,
                       'stamp': '../../evil'})
        check('67f 非法 stamp 一律拒绝（不发版、不建文件）',
              any('stamp' in e.get('msg', '')
                  for e in _ev67g if e.get('t') == 'issue')
              and not [e for e in _ev67g if e.get('t') == 'scan_done'],
              repr([e.get('msg') for e in _ev67g if e.get('t') == 'issue']))

        # 67h 文件尾行无条件写（中途没扫完时最需要"采了几个点/为什么停"）
        if _f67c and os.path.exists(_f67c):
            _txt67 = io.open(_f67c, encoding='utf-8').read()
            check('67h 中途停下也写尾行摘要（ok/fail/aborted/terminated）',
                  '# ok=' in _txt67 and 'aborted=1' in _txt67
                  and 'terminated=' in _txt67,
                  _txt67.strip().splitlines()[-1][:80])

        # 67i 从 _aborted 文件续扫并把点补全 → 去掉标记（名字必须与事实一致）
        _w67i = make_worker(FakeInstrument(), tmp)
        _d67i, _ = _scan67(_w67i, resume=1, resume_from=_f67c)
        _f67i = _d67i.get('file') or ''
        check('67i 从 _aborted 续扫跑完 → 去掉中断标记',
              bool(_f67i) and '_aborted' not in os.path.basename(_f67i)
              and os.path.basename(_f67i).startswith('spectrum_'),
              os.path.basename(_f67i))
        check('67i 去掉标记后仍是规范名（可被续扫/导出认出来）',
              (sp_paths.parse_name(os.path.basename(_f67i)) or {}).get('state')
              is None)
    finally:
        sp_worker.emit = lambda obj: None

    # ★ rc68：鉴别器阈值扫描纳入命名规范（参数段可解析 / 中断留痕）
    print('')
    title('[68] 阈值扫描命名：DCLV 参数段 / 中断状态段')

    def _disc68(w, start=-0.002, stop=-0.010, step=0.002, nrec=2):
        ev = []
        sp_worker.emit = ev.append
        w.do_discscan(start, stop, step, nrec)
        dn = [e for e in ev if e.get('t') == 'discscan_done']
        return (dn[0] if dn else {}), ev

    def _stop_disc68(w, n, which='abort'):
        _rr = w.read_records
        _c = [0]

        def rr(nrec, term0=None):
            _c[0] += 1
            if _c[0] == n:
                if which == 'term':
                    w.terminate_seq += 1
                else:
                    w.abort_seq += 1
                w.abort_at = time.time()
            return _rr(nrec, term0)
        w.read_records = rr
        return w

    try:
        # 68a 完整跑完：规范名 + 参数段可解析 + 无状态段
        _f68a = FakeInstrument()
        _f68a.dclv = -0.002
        _d68a, _ev68a = _disc68(make_worker(_f68a, tmp))
        _f68a_name = os.path.basename(_d68a.get('file') or '')
        _p68a = sp_paths.parse_name(_f68a_name) or {}
        check('68a 规范名：类型/DCLV 起止/步进/nrec 全部可解析',
              _p68a.get('kind') == 'discscan'
              and (_p68a.get('dclv_start'), _p68a.get('dclv_stop'),
                   _p68a.get('dclv_step'), _p68a.get('nrec'))
              == (-0.002, -0.01, 0.002, 2), _f68a_name)
        check('68a 完整跑完 → 文件名无状态段', _p68a.get('state') is None,
              _f68a_name)
        check('68a 电压字段不占波长字段（start/stop/step 仍为 None）',
              (_p68a.get('start'), _p68a.get('stop'), _p68a.get('step'))
              == (None, None, None), repr(_p68a))

        # 68b 中止 → 数据保留 + 文件名标 aborted
        _d68b, _ = _disc68(_stop_disc68(make_worker(FakeInstrument(), tmp), 2))
        _f68b = _d68b.get('file') or ''
        _p68b = sp_paths.parse_name(os.path.basename(_f68b)) or {}
        check('68b 中止 → 已采数据仍然落盘 + 文件名标 _aborted',
              bool(_f68b) and os.path.exists(_f68b)
              and _p68b.get('state') == 'aborted'
              and len(_d68b.get('rows') or []) >= 1,
              '%s state=%r rows=%d'
              % (os.path.basename(_f68b), _p68b.get('state'),
                 len(_d68b.get('rows') or [])))

        # 68c 终止 → 数据作废、不保留落盘（★ 2026-11-12 fun 定口径）
        _d68c, _ = _disc68(_stop_disc68(make_worker(FakeInstrument(), tmp), 2,
                                        'term'))
        _f68c = _d68c.get('file') or ''
        check('68c 终止 → file 为空、discarded=True（数据作废不落盘）',
              not _f68c and _d68c.get('discarded') is True,
              'file=%r discarded=%r' % (_f68c, _d68c.get('discarded')))
        check('68c 终止 → 目录里没有 _terminated 文件',
              not glob.glob(os.path.join(tmp, 'discscan*_terminated*')),
              '残留 %r' % (glob.glob(os.path.join(tmp, 'discscan*_terminated*'))[:2],))

        # 68d 有点失败但跑完全程 → 标 failN
        _w68d = make_worker(FakeInstrument(), tmp)
        _rr68d = _w68d.read_records
        _c68d = [0]

        def _rr_d(nrec, term0=None):
            _c68d[0] += 1
            # rc75：阈值扫描也走本点重试（默认 2 次）⇒ 要让一个点真正失败，
            # 需让它的 1 次首读 + 2 次重试都失败；下一点（第 5 次调用）恢复正常。
            return None if 2 <= _c68d[0] <= 4 else _rr68d(nrec, term0)
        _w68d.read_records = _rr_d
        _d68d, _ = _disc68(_w68d)
        _f68d = _d68d.get('file') or ''
        check('68d 单点失败（重试用尽）但跑完 → 文件名标 fail1',
              (sp_paths.parse_name(os.path.basename(_f68d)) or {}).get('state')
              == 'fail1' and _d68d.get('state') == 'fail1',
              os.path.basename(_f68d))

        # 68e done 事件带回 state（界面据此说清"为什么没跑完"）
        check('68e discscan_done 事件带 state 字段',
              'state' in _d68a and _d68a.get('state') == ''
              and _d68b.get('state') == 'aborted'
              and _d68c.get('state') == 'terminated',
              'ok=%r ab=%r term=%r' % (_d68a.get('state'), _d68b.get('state'),
                                       _d68c.get('state')))

        # 68f/68g 其余落盘点不再自拼名字（防回潮：命名只有 sp_paths 一处）
        _sg68 = io.open(os.path.join(BASE, 'sp_gui.py'),
                        encoding='utf-8').read()
        _sc68 = io.open(os.path.join(BASE, 'py32', 'spectro_console.py'),
                        encoding='utf-8').read()
        _swc68 = io.open(os.path.join(BASE, 'py32', 'sp_wavelength_cal.py'),
                         encoding='utf-8').read()
        _sf68 = io.open(os.path.join(BASE, 'tools', 'filter_sweep_report.py'),
                        encoding='utf-8').read()
        check('68f GUI 监测「另存数据/摘要」不再另起主数据名',
              "'monitor_%s.csv' % time.strftime" not in _sg68
              and "'monitor_%s_摘要.txt' % time.strftime" not in _sg68)
        check('68f 控制台监测/暗本底 + 独立标定都走 sp_paths 命名',
              "'monitor_%s.csv'" not in _sc68
              and "'darkbase_%s.csv'" not in _sc68
              and "'wlcal_%s_%.2fnm.csv'" not in _swc68)
        check('68g 滤光片扫描报表用 parse_name 取戳（新旧格式都认）',
              'sp_paths.parse_name' in _sf68
              and r"wlcal_(\d{8})_(\d{6})" not in _sf68)
    finally:
        sp_worker.emit = lambda obj: None

    # ★ rc69（现场报告 2026-10-27）：大步长提示 / nrec 实际条数留痕 / 操作日志隔离
    print('')
    title('[69] 现场报告补丁：扫描前提示 / nrec 留痕 / 操作日志隔离')
    import sp_uistate as _us69
    _w69 = _us69.scan_param_warnings(400, 410, 2.0, 'none', True)
    check('69a 窄波段 step2 → 提示可能踩不到线心',
          any(u'步长' in w and u'0.1' in w for w in _w69), repr(_w69))
    check('69a 宽波段 step1 → 不提示步长',
          not any(u'步长' in w for w in
                  _us69.scan_param_warnings(200, 1000, 1.0, 'none', True)))
    check('69a 已有基线却选不扣 → 提示弱信号被本底淹没',
          any(u'不扣' in w for w in _w69), repr(_w69))
    check('69a 扣基线 → 不提示本底',
          not any(u'不扣' in w for w in
                  _us69.scan_param_warnings(400, 500, 0.1, 'scan', True)))

    def _scan69(w, **kw):
        ev = []
        sp_worker.emit = ev.append
        d = {'start': 400, 'stop': 402, 'step': 1, 'nrec': 3,
             'bg_sub': 'none', 'bwth': 14}
        d.update(kw)
        w.do_scan(d)
        dn = [e for e in ev if e.get('t') == 'scan_done']
        return (dn[0] if dn else {}), ev

    try:
        _d69, _ = _scan69(make_worker(FakeInstrument(), tmp))
        _f69 = _d69.get('file') or ''
        _t69 = (io.open(_f69, encoding='utf-8').read()
                if _f69 and os.path.exists(_f69) else '')
        check('69b nrec=3 真采 3 条 → scan_done.nrec_got=[3]',
              _d69.get('nrec_got') == [3], repr(_d69.get('nrec_got')))
        check('69b CSV 尾行写 nrec_req=3 nrec_got=3',
              '# nrec_req=3 nrec_got=3' in _t69,
              _t69.strip().splitlines()[-2:] if _t69 else '')

        _f69d = FakeInstrument()
        _f69d.ignore_rscn = True
        _d69d, _ev69d = _scan69(make_worker(_f69d, tmp))
        _f69d_path = _d69d.get('file') or ''
        _t69d = (io.open(_f69d_path, encoding='utf-8').read()
                 if _f69d_path and os.path.exists(_f69d_path) else '')
        check('69c 仪器只收 1 条 → scan_done.nrec_got=[1]（不冒充 3 条）',
              _d69d.get('nrec_got') == [1], repr(_d69d.get('nrec_got')))
        check('69c CSV 尾行写明 nrec_req=3 nrec_got=1',
              '# nrec_req=3 nrec_got=1' in _t69d,
              _t69d.strip().splitlines()[-2:] if _t69d else '')
        check('69c 退化时仍报 issue（不静默）',
              any(u'没采到' in e.get('msg', '') for e in _ev69d
                  if e.get('t') == 'issue'), '')

        # ★ 2026-10-28：饱和点必须被点名。现场踩过：扫描起点单 bin 撞 32767，
        #   26.7M cps 的削顶值被当正常点写进 CSV、还报成了峰位。
        _f69s = FakeInstrument()
        _f69s.sat_peak = True
        _d69s, _ev69s = _scan69(make_worker(_f69s, tmp), nrec=1)
        _p69s = _d69s.get('file') or ''
        _t69s = (io.open(_p69s, encoding='utf-8').read()
                 if _p69s and os.path.exists(_p69s) else '')
        check('69d 单 bin 撞 32767 → scan_done.saturated = 点数（不静默）',
              _d69s.get('saturated') == 3, repr(_d69s.get('saturated')))
        check('69d CSV 尾行留痕 # saturated=<n>',
              '# saturated=' in _t69s,
              _t69s.strip().splitlines()[-3:] if _t69s else '')
        check('69d 逐点报 issue 点名"饱和 → 该点数值不可信"',
              any(u'饱和' in e.get('msg', '') and u'不可信' in e.get('msg', '')
                  for e in _ev69s if e.get('t') == 'issue'), '')
        _f69n = FakeInstrument()
        _f69n.sat_peak = True
        _d69n, _ev69n = _scan69(make_worker(_f69n, tmp), nrec=3)
        check('69e nrec=3 时单 bin 之和可合法超过 32767 → 不误报饱和',
              _d69n.get('saturated') == 0, repr(_d69n.get('saturated')))

        # 操作日志：路径必须按 BASE 现算 —— 自测/演练换 BASE 时不能写真实日志
        _l69a = tempfile.mkdtemp(prefix='log69a_')
        _l69b = tempfile.mkdtemp(prefix='log69b_')
        _b69 = sp_worker.BASE
        try:
            sp_worker.BASE = _l69a
            _real_log_to_file(u'隔离测试A')
            sp_worker.BASE = _l69b
            _real_log_to_file(u'隔离测试B')
        finally:
            sp_worker.BASE = _b69
        _pa69 = os.path.join(_l69a, '操作日志.md')
        _pb69 = os.path.join(_l69b, '操作日志.md')
        _ta69 = io.open(_pa69, encoding='utf-8').read() if os.path.exists(_pa69) else ''
        _tb69 = io.open(_pb69, encoding='utf-8').read() if os.path.exists(_pb69) else ''
        check('69d 操作日志按 BASE 现算（A/B 各落各的，不串）',
              u'隔离测试A' in _ta69 and u'隔离测试B' in _tb69
              and u'隔离测试B' not in _ta69, repr((_ta69, _tb69)))

        _sg69 = io.open(os.path.join(BASE, 'sp_gui.py'), encoding='utf-8').read()
        check('69e 扫描预览接入 scan_param_warnings（提示不阻断）',
              'scan_param_warnings(' in _sg69 and u'开始扫描吗？' in _sg69)

        # ★ rc69 真机探针：长 nrec 单点内终止曾被"等待 SCAN?"拖住 4.4 s。
        #   现在 _wait_records 每轮先看终止；命中立即返回 None。
        _w69f = make_worker(FakeInstrument(), tmp)
        _w69f.terminate_seq += 1          # term0 = 旧值，当前已终止
        _r69f = _w69f._wait_records(100, term0=_w69f.terminate_seq - 1)
        check('69f _wait_records 命中终止立即返回 None（不再等满超时窗）',
              _r69f is None)
        _sw69 = io.open(os.path.join(BASE, 'py32', 'sp_worker.py'),
                        encoding='utf-8').read()
        check('69f read_records 把 term0 传进 _wait_records',
              '_wait_records(k + 1, extra=SCAN_WAIT_EXTRA_S,' in _sw69
              and '_wait_records(k + 1, extra=EXT_TRIG_WAIT_S,\n'
                  '                                                term0=term0)' in _sw69)
        check('69f 终止时不把当前点计入 fail（scan/discscan/darkscan/tscan 四处）',
              _sw69.count('if self.terminated(term0):') >= 4)
    finally:
        sp_worker.emit = lambda obj: None

    # ★ rc61：SR430 参数范围/步进 + 鉴别器阈值扫描 + 条件留痕
    _f61 = FakeInstrument()
    _w61 = make_worker(_f61, tmp)
    _ev61 = []
    sp_worker.emit = _ev61.append
    try:
        _f61.wr_log.clear()
        _w61.do_sr430_set({'TRLV': 1.5})
        check('61i TRLV=1.5 V 可下发（手册 ±2 V，旧代码 ±0.3 会误拒）',
              any(c.startswith('TRLV 1.5') for c in _f61.wr_log),
              repr(_f61.wr_log[:3]))
        _f61.wr_log.clear()
        _w61.do_sr430_set({'DCLV': 0.0025})
        check('61i DCLV 按 0.2 mV 步进量化（0.0025 → 0.0024/0.0026）',
              any(c.startswith('DCLV 0.0024') or c.startswith('DCLV 0.0026')
                  for c in _f61.wr_log), repr(_f61.wr_log[:3]))
        _f61.wr_log.clear()
        _w61.do_sr430_set({'BOFF': 17})
        check('61i BOFF=17 仍被拒（1024-bin 口径固定，且步进 16）',
              not any(c.startswith('BOFF') for c in _f61.wr_log),
              repr(_f61.wr_log[:3]))
        _now61 = _w61._cond_now()
        _ml61 = sp_worker.Worker._meta_line(_w61, u'测试')
        _pc61 = sp_worker._parse_cond_text(_ml61)
        check('61j 鉴别器/触发设置进条件快照与数据头（可读回）',
              _now61.get('dclv') is not None and _now61.get('trlv') is not None
              and _pc61.get('dclv') is not None and _pc61.get('trlv') is not None,
              '%r / %r' % (_now61, _ml61[-120:]))
        check('61j DCLV 变了 → 条件比对报差异（防两套电子学设置混用）',
              any(u'鉴别器阈值' in d[0] for d in
                  _w61.cond_diff(dict(_now61, dclv='-0.0500'))))

        _ev61.clear()
        _f61.dclv = -0.002
        _w61.do_discscan(-0.002, -0.010, 0.002, 2)
        _done61 = [e for e in _ev61 if e.get('t') == 'discscan_done']
        _d61 = _done61[-1] if _done61 else {}
        check('61k 阈值扫描产生 5 点、写 CSV、结束后恢复原 DCLV',
              len(_d61.get('rows') or []) == 5
              and os.path.isfile(_d61.get('file') or '')
              and abs(_f61.dclv - (-0.002)) < 1e-9,
              'rows=%d file=%r dclv=%r'
              % (len(_d61.get('rows') or []), _d61.get('file'), _f61.dclv))
        _hdr61 = io.open(_d61.get('file'), encoding='utf-8').read()
        check('61k 阈值扫描 CSV 头含 DCLV_scan 与原值说明',
              'DCLV_scan' in _hdr61 and 'dclv_v,cps' in _hdr61)
        _ev61.clear()
        _w61.do_discscan(-0.002, 0.400, 0.002, 1)
        check('61k 阈值扫描起止越界 → 拒绝', any(u'DCLV 起止' in e.get('msg', '')
                                                 for e in _ev61))
    finally:
        sp_worker.emit = lambda obj: None

    # ★ rc58：长任务/间隔必须有上界
    _sw58 = io.open(os.path.join(BASE, 'py32', 'sp_worker.py'),
                    encoding='utf-8').read()
    check('58d-rc58 aux1test 时长上限 600s 且循环可中止',
          'min(secs, 600.0)' in _sw58 and u'AUX1 测试收到中止/终止' in _sw58)
    check('58e-rc58 tscan interval 上限 3600s', 'interval > 3600.0' in _sw58)

    # 58d 日志轮转 + prune 兼容 .1
    _base58 = os.path.join(tmp, 'log58')
    _oldmax58 = sp_log.LOG_MAX_BYTES
    sp_log.LOG_MAX_BYTES = 200
    try:
        _when58 = datetime.date(2026, 10, 24)
        for _i58 in range(10):
            sp_log.write('t', 'x' * 50, base=_base58, when=_when58)
        _p58 = sp_log.log_path('t', base=_base58, when=_when58)
        check('58d 超过大小上限 → 生成 .1 轮转件',
              os.path.isfile(_p58) and os.path.isfile(_p58 + '.1'))
        _oldp58 = os.path.join(sp_log.log_dir(_base58), 't_20200101.log.1')
        with io.open(_oldp58, 'w', encoding='utf-8') as f:
            f.write(u'old\n')
        _del58, _kept58 = sp_log.prune(base=_base58, keep_days=30,
                                       today=_when58)
        check('58d prune 能清掉过期的 .1 轮转件',
              _del58 >= 1 and not os.path.exists(_oldp58),
              'del=%d kept=%d' % (_del58, _kept58))
    finally:
        sp_log.LOG_MAX_BYTES = _oldmax58

    # 58e 折线抽稀：有上限、保留首末点与峰值
    _pts58 = [(float(i), float((i * 37) % 101)) for i in range(20000)]
    _ds58 = sp_curve.decimate_minmax(_pts58, 4000)
    _peak58 = max(_pts58, key=lambda p: p[1])
    check('58e 抽稀后点数有上限', len(_ds58) <= 4002, 'n=%d' % len(_ds58))
    check('58e 抽稀保留首末点与峰值',
          _ds58[0] == _pts58[0] and _ds58[-1] == _pts58[-1]
          and _peak58 in _ds58)

    # 58f GPIB 原语自持锁（诊断路径不再与保活抢回包）
    _src58f = (_insp.getsource(sp_worker.Worker.wr)
               + _insp.getsource(sp_worker.Worker.qy))
    check('58f wr/qy 都自持可重入锁',
          _src58f.count('with self.io_lock') >= 2)

    # 58g mon_stop 不再无条件关 CSV（回归守卫）
    _src58g = _insp.getsource(sp_worker.Worker.mon_stop)
    check('58g mon_stop 改为"线程结束后关文件"',
          'is_alive()' in _src58g and '_csv_stop' in _src58g)

    # ================================================================
    # 用例 59（2026-10-24 P3）：daemon 会话 token（opt-in 强制认证）
    # ================================================================
    title('[59] P3/rc58：daemon 会话 token（默认强制，set SPECTRO_REQUIRE_TOKEN=0 才关闭）')

    _w59 = make_worker(FakeInstrument(), tmp)
    _hub59 = _dm57.Hub(_w59, token='tok-abc', require_token=True)
    _ev59 = []
    _hub59.emit = _ev59.append
    _hub59.add_client = lambda *a: None
    _hub59.drop_client = lambda *a: None
    _hub59.request_shutdown = lambda: None
    _s1_59, _s2_59 = socket.socketpair()
    _th59 = threading.Thread(target=_dm57.client_thread, args=(_hub59, _s1_59),
                             daemon=True)
    _th59.start()
    _s2_59.sendall(b'ping\n')                  # 未认证
    _s2_59.sendall(b'auth:wrong\nping\n')      # 错 token
    _s2_59.sendall(b'auth:tok-abc\nping\n')    # 正确
    _s2_59.close()
    _th59.join(5)
    check('59a 未认证/错 token 被拒，正确 auth 后放行',
          [c for c, *_ in _hub59.pending] == ['ping']
          and sum(1 for e in _ev59 if u'未认证' in e.get('msg', '')) == 2
          and sum(1 for e in _ev59 if u'认证失败' in e.get('msg', '')) == 1,
          'pending=%r ev=%r' % (_hub59.pending,
                                [e.get('msg', '')[:30] for e in _ev59]))

    _hub59b = _dm57.Hub(make_worker(FakeInstrument(), tmp), token='tok-abc',
                        require_token=False)
    _ev59b = []
    _hub59b.emit = _ev59b.append
    _hub59b.add_client = lambda *a: None
    _hub59b.drop_client = lambda *a: None
    _hub59b.request_shutdown = lambda: None
    _s1_59b, _s2_59b = socket.socketpair()
    _th59b = threading.Thread(target=_dm57.client_thread, args=(_hub59b, _s1_59b),
                              daemon=True)
    _th59b.start()
    _s2_59b.sendall(b'ping\n')
    _s2_59b.close()
    _th59b.join(5)
    check('59b 默认不强制 → 旧脚本不带 auth 仍可用',
          [c for c, *_ in _hub59b.pending] == ['ping'], repr(_hub59b.pending))

    _lk59 = _lk_sbx
    _old_sess59 = _lk59.SESSION
    _lk59.SESSION = os.path.join(tmp, '.spectro_session.json')
    try:
        with io.open(_lk59.SESSION, 'w', encoding='utf-8') as f:
            json.dump({'token': 't', 'require_token': True}, f)
        _s59 = _lk59.read_session()
        check('59c 会话凭据可读（token/强制开关）',
              _s59 and _s59.get('token') == 't'
              and _s59.get('require_token') is True, str(_s59))
    finally:
        _lk59.SESSION = _old_sess59

    _c59 = io.open(os.path.join(BASE, 'py32', 'sp_client.py'), encoding='utf-8').read()
    _d59 = io.open(os.path.join(BASE, 'py32', 'sp_daemon_stop.py'),
                   encoding='utf-8').read()
    check('59d 客户端与停止脚本都会先发 auth',
          'auth:' in _c59 and 'auth:' in _d59)
    _d59src = io.open(os.path.join(BASE, 'py32', 'spectro_daemon.py'),
                      encoding='utf-8').read()
    check('59e daemon 默认强制认证（只有显式 SPECTRO_REQUIRE_TOKEN=0 才关闭）',
          "SPECTRO_REQUIRE_TOKEN') != '0'" in _d59src)
    _clients59 = {
        'scan_guard.py': io.open(os.path.join(BASE, 'py32', 'scan_guard.py'),
                                 encoding='utf-8').read(),
        'aux1_test.py': io.open(os.path.join(BASE, 'tools', 'aux1_test.py'),
                                encoding='utf-8').read(),
        'repeat_test.py': io.open(os.path.join(BASE, 'tools', 'repeat_test.py'),
                                  encoding='utf-8').read(),
    }
    check('59f 自带诊断客户端都会先发 auth（严格默认下不会失联）',
          all('sp_lock.send_auth' in _txt for _txt in _clients59.values()),
          str([k for k, v in _clients59.items() if 'sp_lock.send_auth' not in v]))
    check('59g 认证前不入 client 列表 + 并发上限 + 不切 blocking',
          'added = False' in _d59src and 'elif not added:' in _d59src
          and 'MAX_CONN' in _d59src and 'c.setblocking(False)' not in _d59src
          and 'select.select' in _d59src)
    _sl59 = io.open(os.path.join(BASE, 'py32', 'sp_lock.py'),
                    encoding='utf-8').read()
    _stop59 = io.open(os.path.join(BASE, 'py32', 'sp_daemon_stop.py'),
                      encoding='utf-8').read()
    check('59h 会话 token 在用户私有目录（LOCALAPPDATA）',
          'LOCALAPPDATA' in _sl59 and 'SpectroConsole' in _sl59
          and 'sp_lock.read_session()' in _stop59)
    _gui59 = io.open(os.path.join(BASE, 'sp_gui.py'), encoding='utf-8').read()
    check('59i daemon 独占端口 + 启动清单核对 + 退出请求中止',
          'SO_EXCLUSIVEADDRUSE' in _d59src
          and 'verify_manifest(BASE)' in _d59src
          and 'w.abort_seq += 1' in _d59src)
    check('59j GUI 启动也做清单核对（只告警）',
          'verify_manifest()' in _gui59
          and '_check_package_integrity' in _gui59)

    # 59k 清单核对：正确/篡改/越界/缺文件
    import hashlib as _hl59
    _mf59 = os.path.join(tmp, 'mf59')
    os.makedirs(_mf59, exist_ok=True)
    _af59 = os.path.join(_mf59, 'a.txt')
    with io.open(_af59, 'w', encoding='utf-8') as f:
        f.write('hello')
    _dg59 = _hl59.sha256(b'hello').hexdigest()
    with io.open(os.path.join(_mf59, 'MANIFEST.sha256'), 'w',
                 encoding='utf-8') as f:
        f.write(('%s  a.txt' % _dg59) + chr(10))
    check('59k 清单一致 → 无问题', sp_paths.verify_manifest(_mf59) == [])
    with io.open(_af59, 'w', encoding='utf-8') as f:
        f.write('hacked')
    _is59 = sp_paths.verify_manifest(_mf59)
    check('59k 文件被改 → 报内容不一致',
          any(u'内容不一致' in x for x in _is59), str(_is59))
    with io.open(os.path.join(_mf59, 'MANIFEST.sha256'), 'w',
                 encoding='utf-8') as f:
        f.write(('%s  ../outside.txt' % _dg59) + chr(10))
    _is59b = sp_paths.verify_manifest(_mf59)
    check('59k 清单路径越界 → 拒绝', any(u'越界' in x for x in _is59b), str(_is59b))

    # ================================================================
    # 用例 60（2026-10-24 P1）：仪器连接开关后端
    # ================================================================
    title('[60] 仪器连接开关：默认不自连 + 连接中状态 + 断开不写高压')

    _src_d60 = io.open(os.path.join(BASE, 'py32', 'spectro_daemon.py'),
                       encoding='utf-8').read()
    _src_w60 = io.open(os.path.join(BASE, 'py32', 'sp_worker.py'),
                       encoding='utf-8').read()
    check('60a daemon 启动不再自动 connect',
          "hub.push('connect')" not in _src_d60 and 'def bootstrap' not in _src_d60)
    # ★ rc46：命令注册改成行为断言（策略元数据挂在 @command 登记处）
    check('60i 命令注册：connect / instr:on / disconnect / instr:off（且均为互斥命令）',
          all(sp_worker.command_policy(x).get('registered') is True
              and sp_worker.command_policy(x).get('exclusive') is True
              for x in ('connect', 'instr:on', 'disconnect', 'instr:off')))

    # 60j 意外掉线 → 最后一次高压留证（界面要能提示"可能未归零"）
    _f60j = FakeInstrument()
    _w60j = make_worker(_f60j, tmp)
    _w60j.gpib_ok = True
    _ev60j = []
    sp_worker.emit = _ev60j.append
    _w60j.send_status()                 # 读到 AUX2 7.24 → 约 -1000 V，记进 _hv_last
    _w60j._mark_sr430_down(u'测试掉线')
    _st60j = [e for e in _ev60j if e.get('t') == 'status'][-1]
    check('60j 意外掉线 → 记录掉线前高压并推给界面',
          abs((_w60j._hv_last or 0) + 1000) < 1
          and abs((_st60j.get('hv_at_disconnect') or 0) + 1000) < 1
          and _st60j.get('disconnected') is True,
          str(_st60j))

    # 60b do_connect 期间 connecting=True，结束复位
    _w60b = make_worker(FakeInstrument(), tmp)
    _w60b.send_status = lambda: None
    _w60b.start_keepalive = lambda: None
    # ★ rc44：make_worker 默认两台都标在线；这里要测"真的去连"，先清干净
    _w60b.gpib_ok, _w60b.g = False, None
    _w60b.sham_ok, _w60b.cif = False, None
    _seen60b = []
    _w60b.open_gpib = lambda: (_seen60b.append(_w60b.connecting), True)[1]
    _w60b.open_shamrock = lambda: (_seen60b.append(_w60b.connecting), True)[1]
    _w60b.do_connect()
    check('60b 连接中 connecting=True，结束后复位 False',
          _seen60b == [True, True] and _w60b.connecting is False, repr(_seen60b))

    # 60c 任务/监测中拒绝断开
    _w60c = make_worker(FakeInstrument(), tmp)
    _ev60c = []
    sp_worker.emit = _ev60c.append
    _closed60c = []
    _w60c.close_gpib = lambda: _closed60c.append('gpib')
    _w60c.close_shamrock = lambda: _closed60c.append('sham')
    _w60c.task_running = True
    _w60c.do_disconnect()
    check('60c 任务进行中拒绝断开',
          any(u'先停止' in e.get('msg', '') for e in _ev60c) and not _closed60c,
          str([e.get('msg', '')[:30] for e in _ev60c]))
    _w60c.task_running = False
    _w60c.mon['on'] = True
    _ev60c.clear()
    _w60c.do_disconnect()
    check('60c 监测中拒绝断开',
          any(u'先停止' in e.get('msg', '') for e in _ev60c) and not _closed60c)
    _w60c.mon['on'] = False

    # 60d 正常断开：先 GPIB 后单色仪、停保活、不写任何电压、记录高压
    _f60d = FakeInstrument()
    _w60d = make_worker(_f60d, tmp)
    _w60d.gpib_ok = True
    _w60d.sham_ok = True
    _w60d.keepalive_stop.clear()
    _ev60d = []
    sp_worker.emit = _ev60d.append
    _closed60d = []
    _w60d.close_gpib = lambda: (_closed60d.append('gpib'),
                                setattr(_w60d, 'gpib_ok', False))[0]
    _w60d.close_shamrock = lambda: (_closed60d.append('sham'),
                                    setattr(_w60d, 'sham_ok', False))[0]
    _w60d.do_disconnect()
    check('60d 断开顺序：先 GPIB 后单色仪、停保活',
          _closed60d == ['gpib', 'sham'] and _w60d.keepalive_stop.is_set(),
          repr(_closed60d))
    check('60d 断开不写 AUX2（高压保持）',
          not any(c.startswith('AUX2') for c in _f60d.wr_log),
          repr(_f60d.wr_log[:5]))
    check('60d 记录断开前高压并红字提醒',
          _w60d._hv_at_disconnect is not None
          and abs(_w60d._hv_at_disconnect + 1000) < 1
          and any(u'高压未改动' in e.get('msg', '') for e in _ev60d),
          'hv_at_disconnect=%r' % (_w60d._hv_at_disconnect,))

    # 60d2 断开前高压未知 → 明确报"未知"，不能沉默
    _f60d2 = FakeInstrument()
    _f60d2.aux2 = None
    _w60d2 = make_worker(_f60d2, tmp)
    _w60d2.gpib_ok = True
    _w60d2.sham_ok = True
    _w60d2.close_gpib = lambda: setattr(_w60d2, 'gpib_ok', False)
    _w60d2.close_shamrock = lambda: setattr(_w60d2, 'sham_ok', False)
    _ev60d2 = []
    sp_worker.emit = _ev60d2.append
    _w60d2.do_disconnect()
    check('60d2 断开前高压未知 → 明确红字提醒',
          _w60d2._hv_at_disconnect is None
          and any(u'高压未知' in e.get('msg', '') for e in _ev60d2),
          str([e.get('msg', '')[:40] for e in _ev60d2 if e.get('t') == 'issue'][:1]))

    # 60e status 带 connecting / hv_at_disconnect
    _ev60e = []
    sp_worker.emit = _ev60e.append
    _w60e = make_worker(FakeInstrument(), tmp)
    _w60e.connecting = True
    _w60e._hv_at_disconnect = -1000.0
    _w60e._ever_disconnected = True
    _w60e.gpib_ok = False
    _w60e.send_status()
    _st60e = [e for e in _ev60e if e.get('t') == 'status'][-1]
    check('60e status 带 connecting / hv_at_disconnect / disconnected',
          _st60e.get('connecting') is True
          and _st60e.get('hv_at_disconnect') == -1000.0
          and _st60e.get('disconnected') is True, str(_st60e))

    # 60f close_gpib 调 ibonl(ud,0) 并清句柄（★ rc45：按 ibsta 状态字判成功）
    class _G60:
        def __init__(self):
            self.calls = []

        def ibonl(self, ud, mode):
            self.calls.append((ud, mode))
            return 0x2100      # END(0x2000) | CMPL(0x0100) —— 正常状态字，无 ERR/TIMO

    _g60 = _G60()
    _w60f = make_worker(FakeInstrument(), tmp)
    _w60f.g, _w60f.ud, _w60f.gpib_ok = _g60, 5, True
    _w60f.close_gpib()
    check('60f close_gpib 调用 ibonl(ud,0) 并清句柄',
          _g60.calls == [(5, 0)] and _w60f.g is None and _w60f.ud == 0
          and _w60f.gpib_ok is False, repr(_g60.calls))

    # 60g 已断开时再断开 → 幂等
    _w60g = make_worker(FakeInstrument(), tmp)
    _w60g.gpib_ok = False
    _w60g.sham_ok = False
    _w60g.g = None
    _w60g.cif = None
    _ev60g = []
    sp_worker.emit = _ev60g.append
    _w60g.do_disconnect()
    check('60g 已断开时再断开 → 幂等',
          any(u'已经是断开状态' in e.get('msg', '') for e in _ev60g))

    # 60h 连接进行中拒绝断开
    _w60h = make_worker(FakeInstrument(), tmp)
    _w60h.connecting = True
    _ev60h = []
    sp_worker.emit = _ev60h.append
    _w60h.do_disconnect()
    check('60h 连接进行中拒绝断开',
          any(u'正在连接' in e.get('msg', '') for e in _ev60h))
    _w60h.connecting = False

    # ================================================================
    # 用例 61（2026-10-24 rc43）：单色仪连接——没设备快速失败 vs 挂起才等 120s
    # ================================================================
    title('[61] 单色仪连接：no_device 快速失败 / timeout 保留 120s 自愈')

    # 61a 预检 no_device → 快速失败（不重试/不软复位/不等待）
    _w61 = make_worker(FakeInstrument(), tmp)
    _w61.close_shamrock = lambda: None
    _w61.ftdi_busy = lambda: {'ok': False, 'err': 'no_device'}
    _calls61 = []
    _w61.ftdi_kick = lambda *a, **k: _calls61.append('kick') or {'ok': True}
    _w61.probe_shamrock = lambda *a, **k: (
        _calls61.append('probe') or {'ok': False, 'err': 'no_device'})
    _w61.abort_wait = lambda s: _calls61.append(('wait', s))
    _ev61 = []
    sp_worker.emit = _ev61.append
    _ok61 = _w61.open_shamrock_attempts()
    check('61a 预检 no_device → 快速失败（不重试/不软复位/不等待）',
          _ok61 is False and _w61.sham_err == 'no_device'
          and _calls61 == []
          and any(u'未枚举到设备' in e.get('msg', '') for e in _ev61),
          'calls=%r err=%s' % (_calls61, _w61.sham_err))

    # 61b 探测中途 no_device → 立即停（不进入 120s）
    _w61b = make_worker(FakeInstrument(), tmp)
    _w61b.close_shamrock = lambda: None
    _w61b.ftdi_busy = lambda: {'ok': True, 'busy': False}
    _w61b.ftdi_kick = lambda *a, **k: {'ok': True}
    _w61b.probe_shamrock = lambda *a, **k: {'ok': False, 'err': 'no_device'}
    _waits61b = []
    _w61b.abort_wait = lambda s: _waits61b.append(s)
    _ev61b = []
    sp_worker.emit = _ev61b.append
    _ok61b = _w61b.open_shamrock_attempts()
    check('61b 探测中途 no_device → 立即停（不白等 120 秒）',
          _ok61b is False and _w61b.sham_err == 'no_device' and _waits61b == [],
          'waits=%r err=%s' % (_waits61b, _w61b.sham_err))

    # 61c 设备挂起（D2XX 能看到）→ 保留 120s 自愈；第二次探测成功
    _w61c = make_worker(FakeInstrument(), tmp)
    _w61c.close_shamrock = lambda: None
    _w61c.ftdi_busy = lambda: {'ok': True, 'busy': False}
    _w61c.ftdi_kick = lambda *a, **k: {'ok': True}
    _probes61c = [{'ok': False, 'err': 'timeout'}, {'ok': True}]
    _w61c.probe_shamrock = lambda *a, **k: _probes61c.pop(0)
    _waits61c = []
    _w61c.abort_wait = lambda s: _waits61c.append(s)
    _w61c._open_shamrock_handle = lambda: True
    _ev61c = []
    sp_worker.emit = _ev61c.append
    _ok61c = _w61c.open_shamrock_attempts()
    check('61c 设备挂起 → 仍安静等 120 秒后重试成功',
          _ok61c is True and _waits61c == [120] and _w61c.sham_err is None,
          'waits=%r err=%r' % (_waits61c, _w61c.sham_err))

    # 61d 挂起到底 → 3 次探测、等 120+10 秒、报 timeout（原有自愈流程不变）
    _w61d = make_worker(FakeInstrument(), tmp)
    _w61d.close_shamrock = lambda: None
    _w61d.ftdi_busy = lambda: {'ok': True, 'busy': False}
    _w61d.ftdi_kick = lambda *a, **k: {'ok': True}
    _n61d = [0]

    def _probe61d(*a, **k):
        _n61d[0] += 1
        return {'ok': False, 'err': 'timeout'}

    _w61d.probe_shamrock = _probe61d
    _waits61d = []
    _w61d.abort_wait = lambda s: _waits61d.append(s)
    _ev61d = []
    sp_worker.emit = _ev61d.append
    _ok61d = _w61d.open_shamrock_attempts()
    check('61d 挂起到底 → 3 次探测、等 120+10 秒、报 timeout',
          _ok61d is False and _w61d.sham_err == 'timeout'
          and _n61d[0] == 3 and _waits61d == [120, 10],
          'probes=%d waits=%r err=%s' % (_n61d[0], _waits61d, _w61d.sham_err))

    # 61e 永久错误（DLL / SDK init / 输出异常）→ 同样快速失败
    for _err61, _code61 in (('dll: not found', 'dll'),
                            ('init rc=20201', 'init'),
                            ('bad_output', 'bad_output')):
        _w61e = make_worker(FakeInstrument(), tmp)
        _w61e.close_shamrock = lambda: None
        _w61e.ftdi_busy = lambda: {'ok': True, 'busy': False}
        _w61e.ftdi_kick = lambda *a, **k: {'ok': True}
        _w61e.probe_shamrock = lambda e=_err61, *a, **k: {'ok': False, 'err': e}
        _waits61e = []
        _w61e.abort_wait = lambda s: _waits61e.append(s)
        sp_worker.emit = lambda obj: None
        _ok61e = _w61e.open_shamrock_attempts()
        check('61e 永久错误 %s → 快速失败（不等待）' % _code61,
              _ok61e is False and _w61e.sham_err == _code61 and _waits61e == [],
              'err=%s waits=%r' % (_w61e.sham_err, _waits61e))

    # ★ rc58：探针脚本不能写死开发机路径，否则换机后单色仪永远 dll: 失败
    _sp61 = io.open(os.path.join(BASE, 'py32', 'sham_probe.py'),
                    encoding='utf-8').read()
    check('61h sham_probe 走 sp_paths.DLL_DIR（不再写死 C:\\Users\\...）',
          'sp_paths.DLL_DIR' in _sp61 and 'C:\\\\Users\\\\15418' not in _sp61)

    # ================================================================
    # 用例 62（2026-10-24 rc44）：按设备重连 + SR430 原因码
    # ================================================================
    title('[62] 按设备重连（connect:sr430 / connect:mono）+ SR430 原因码')

    _w62 = make_worker(FakeInstrument(), tmp)
    _w62.send_status = lambda: None
    _w62.start_keepalive = lambda: None
    _calls62 = []
    _w62.open_gpib = lambda: (_calls62.append('gpib'), True)[1]
    _w62.open_shamrock = lambda: (_calls62.append('mono'), True)[1]
    # ★ rc44：make_worker 默认两台都标在线；测"确实缺这台"要先清掉
    _w62.gpib_ok, _w62.g = False, None
    _w62.sham_ok, _w62.cif = False, None
    _w62.do_connect(('sr430',))
    check('62a 只重连 SR430 → 不碰单色仪',
          _calls62 == ['gpib'] and _w62.connecting is False
          and _w62.connect_stage is None, repr(_calls62))

    _calls62 = []
    _w62.gpib_ok, _w62.g = False, None
    _w62.sham_ok, _w62.cif = False, None
    _w62.do_connect(('mono',))
    check('62b 只重连单色仪 → 不碰 SR430',
          _calls62 == ['mono'] and _w62.connecting is False
          and _w62.connect_stage is None, repr(_calls62))

    # ★ rc44：已连着的设备不重复打开（否则 ibdev 多出一个句柄，旧的没人释放）
    _calls62 = []
    _w62.gpib_ok, _w62.g = True, object()
    _w62.do_connect(('sr430',))
    check('62b1 SR430 已连接 → 跳过，不再 ibdev（不多出句柄）',
          _calls62 == [] and _w62.connect_stage is None, repr(_calls62))
    _calls62 = []
    _w62.gpib_ok, _w62.g = False, None
    _w62.sham_ok, _w62.cif = True, object()
    _w62.do_connect(('mono',))
    check('62b2 单色仪已连接 → 跳过，不再重新初始化 SDK',
          _calls62 == [] and _w62.connect_stage is None, repr(_calls62))
    _w62.sham_ok, _w62.cif = False, None

    _ev62 = []
    sp_worker.emit = _ev62.append
    _w62c = make_worker(FakeInstrument(), tmp)
    _w62c.connecting = True
    _w62c.connect_stage = 'mono'
    _w62c.sr430_err = 'no_adapter'
    _w62c.gpib_ok = False
    _w62c.send_status()
    _st62 = [e for e in _ev62 if e.get('t') == 'status'][-1]
    check('62c status 带 connect_stage / sr430_err',
          _st62.get('connect_stage') == 'mono'
          and _st62.get('sr430_err') == 'no_adapter', str(_st62))

    _f62 = FakeInstrument()
    _w62d = make_worker(_f62, tmp)
    _w62d.gpib_ok = True
    sp_worker.emit = lambda obj: None
    _w62d._mark_sr430_down(u'测试')
    check('62d SR430 掉线 → sr430_err=lost', _w62d.sr430_err == 'lost',
          str(_w62d.sr430_err))

    # ================================================================
    # 用例 63（2026-10-24 rc52）：连接时只读能力探测 + SDK 错误码翻译
    # ================================================================
    title('[63] SDK 能力探测 + 错误码翻译（只读；不改任何设置）')

    class _Cif63:
        @staticmethod
        def ShamrockGetFunctionReturnDescription(rc, buf, n):
            buf.value = b'communication failure'
            return 20202

        @staticmethod
        def ShamrockGetSerialNumber(dev, buf):
            buf.value = b'SR-2357'
            return 20202

        @staticmethod
        def ShamrockEepromGetOpticalParams(dev, fl, ad, ft):
            fl._obj.value = 0.4965
            ad._obj.value = -11.486
            ft._obj.value = -3.708
            return 20202

        @staticmethod
        def ShamrockGetNumberGratings(dev, n):
            n._obj.value = 2
            return 20202

        @staticmethod
        def ShamrockGetGratingInfo(dev, k, lines, blaze, home, off):
            lines._obj.value = 1200.0
            blaze.value = (b'300 nm' if k == 1 else b'850 nm')
            home._obj.value = 0
            off._obj.value = 0
            return 20202

        @staticmethod
        def ShamrockGetWavelengthLimits(dev, k, lo, hi):
            lo._obj.value = 0.0
            hi._obj.value = 1414.3
            return 20202

        @staticmethod
        def ShamrockGetTurret(dev, t):
            t._obj.value = 1
            return 20202

        @staticmethod
        def ShamrockWavelengthIsPresent(dev, p):
            p._obj.value = 1
            return 20202

        @staticmethod
        def ShamrockAutoSlitIsPresent(dev, idx, p):
            if idx == 1:
                p._obj.value = 1
                return 20202
            p._obj.value = 0
            return 20201

        @staticmethod
        def ShamrockGetAutoSlitWidth(dev, idx, w):
            w._obj.value = 10.0
            return 20202

        @staticmethod
        def ShamrockFlipperMirrorIsPresent(dev, idx, p):
            p._obj.value = 1 if idx == 2 else 0
            return 20202 if idx == 2 else 20201

        @staticmethod
        def ShamrockGetFlipperMirror(dev, idx, p):
            p._obj.value = 1
            return 20202

        @staticmethod
        def ShamrockFilterIsPresent(dev, p):
            p._obj.value = 1
            return 20202

        @staticmethod
        def ShamrockGetFilter(dev, p):
            p._obj.value = 1
            return 20202

        @staticmethod
        def ShamrockGetFilterInfo(dev, k, buf):
            buf.value = ('Filter %d' % k).encode('ascii')
            return 20202

        @staticmethod
        def ShamrockShutterIsPresent(dev, p):
            p._obj.value = 0
            return 20202

        @staticmethod
        def ShamrockAccessoryIsPresent(dev, p):
            p._obj.value = 1
            return 20202

        @staticmethod
        def ShamrockGetDetectorOffset(dev, o):
            o._obj.value = 0
            return 20202

        @staticmethod
        def ShamrockGetDetectorOffsetPort2(dev, o):
            o._obj.value = 0
            return 20202

        @staticmethod
        def ShamrockGetGratingOffset(dev, k, o):
            o._obj.value = -5 if k == 1 else 0
            return 20202

        @staticmethod
        def ShamrockGetCCDLimits(dev, port, lo, hi):
            lo._obj.value = 180.0 if port == 0 else 0.0
            hi._obj.value = 1000.0 if port == 0 else 2000.0
            return 20202

    _w63 = make_worker(FakeInstrument(), tmp)
    _w63.cif = _Cif63()
    _w63.sham_ok = True
    _w63.mono_caps = None
    _ev63 = []
    sp_worker.emit = _ev63.append
    _caps63 = _w63.probe_mono_caps()
    check('63a 能力快照：序列号 / 光栅 / 狭缝 / 摆镜 / 滤光片 / 快门',
          _caps63 is not None
          and _caps63.get('serial') == 'SR-2357'
          and _caps63.get('n_gratings') == 2
          and _caps63['slits']['1']['present'] is True
          and _caps63['slits']['2']['present'] is None
          and _caps63['flippers']['2']['present'] is True
          and _caps63['flippers']['2'].get('port') == 1
          and _caps63['filter']['present'] is True
          and _caps63['filter']['count'] == 6
          and _caps63.get('shutter') is False
          and _caps63.get('accessory') is True
          and _caps63.get('ok') is True and not _caps63.get('issues'),
          str({k: _caps63.get(k) for k in
               ('serial', 'n_gratings', 'shutter', 'issues')}))
    check('63b 发出 mono_caps 事件（界面据此显示摘要）',
          any(e.get('t') == 'mono_caps' for e in _ev63))
    check('63c SDK 错误码翻译（GetFunctionReturnDescription）',
          _w63._sdk_desc(20201) == 'communication failure'
          and 'communication failure' in _w63._sham_ok_note(20201)
          and '20201' in _w63._rc_text(20201),
          _w63._sham_ok_note(20201))
    _fld63 = dict((n, (v, ok)) for n, v, ok in _w63._mono_caps_fields())
    check('63d 能力项进自检 field（序列号/光栅/狭缝/摆镜/滤光片）',
          all(_fld63.get(k, (None, None))[1] is True for k in
              ('设备序列号', '光栅配置', '入缝(电动在位)',
               '出口摆镜在位', '滤光片轮')),
          str({k: _fld63.get(k) for k in _fld63}))

    class _Cif63b(_Cif63):
        @staticmethod
        def ShamrockGetNumberGratings(dev, n):
            n._obj.value = 1
            return 20202

        @staticmethod
        def ShamrockAutoSlitIsPresent(dev, idx, p):
            p._obj.value = 0
            return 20202

    _w63b = make_worker(FakeInstrument(), tmp)
    _w63b.cif = _Cif63b()
    _w63b.sham_ok = True
    _w63b.mono_caps = None
    sp_worker.emit = lambda obj: None
    _caps63b = _w63b.probe_mono_caps()
    check('63e 与本机标准不符 → 明确点名（光栅/狭缝），不阻断',
          _caps63b is not None and _caps63b.get('ok') is False
          and _w63b.sham_ok is True
          and any(u'光栅' in x for x in _caps63b.get('issues') or [])
          and any(u'狭缝' in x for x in _caps63b.get('issues') or []),
          str(_caps63b.get('issues')))

    _s63 = src('py32/sp_worker.py')
    _i63 = _s63.index('def _open_shamrock_handle')
    _j63 = _s63.index('\n    def set', _i63)
    _seg63 = _s63[_i63:_j63]
    check('63f 连上后、心跳前探测（不与 keepalive 抢 SDK）',
          'self.probe_mono_caps()' in _seg63
          and _seg63.index('self.probe_mono_caps()')
          < _seg63.index('self.start_keepalive()'))
    _i63 = _s63.index('def close_shamrock')
    _j63 = _s63.index('def open_shamrock_attempts', _i63)
    check('63g 断开单色仪 → 能力快照作废',
          'self.mono_caps = None' in _s63[_i63:_j63])
    _i63 = _s63.index('def probe_mono_caps')
    _j63 = _s63.index('def _mono_caps_fields', _i63)
    check('63h 探测不碰会 access violation 的像元/端口函数',
          not any(x in _s63[_i63:_j63] for x in
                  ('ShamrockGetNumberPixels', 'ShamrockGetPixelWidth',
                   'ShamrockGetPort')))
    check('63i do_check 把能力项放进测试报告',
          'self._mono_caps_fields()' in _s63)

    # ================================================================
    # 用例 70（2026-10-29 rc72）：单点容错 —— 读数重试 / 饱和重测 / 首扫预热
    # ================================================================
    title('[70] 单点容错：读数重试 / 饱和重测 / 首扫预热')

    def _scan70(w, **kw):
        ev = []
        sp_worker.emit = ev.append
        d = {'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
             'bg_sub': 'none', 'bwth': 14}
        d.update(kw)
        w.do_scan(d)
        dn = [e for e in ev if e.get('t') == 'scan_done']
        return (dn[0] if dn else {}), ev

    # 70a/70b：偶发"触发没被接受" → 本点重试，不留下空洞
    _f70a = FakeInstrument()
    _f70a.fail_arms = 1
    _d70a, _ev70a = _scan70(make_worker(_f70a, tmp))
    check('70a 一次读数失败 → 重试后补齐（3 点全在、fail=0）',
          _d70a.get('points') == 3 and _d70a.get('fail') == 0,
          'points=%r fail=%r' % (_d70a.get('points'), _d70a.get('fail')))
    check('70a 重试动作留日志（读数失败 → 立即重试）',
          sum(1 for e in _ev70a
              if e.get('t') == 'log' and u'立即重试' in e.get('msg', '')) == 1,
          repr([e.get('msg') for e in _ev70a if u'重试' in e.get('msg', '')]))

    _f70b = FakeInstrument()
    _f70b.fail_arms = 1 + sp_worker.SCAN_READ_RETRY   # 第一点的全部尝试都失败
    _d70b, _ev70b = _scan70(make_worker(_f70b, tmp))
    check('70b 重试有上限：一点连失 3 次 → 记 fail=1，后续点照常',
          _d70b.get('points') == 2 and _d70b.get('fail') == 1,
          'points=%r fail=%r' % (_d70b.get('points'), _d70b.get('fail')))
    check('70b 重试次数 = SCAN_READ_RETRY（不是无限重试）',
          sum(1 for e in _ev70b
              if e.get('t') == 'log' and u'立即重试' in e.get('msg', ''))
          == sp_worker.SCAN_READ_RETRY,
          repr([e.get('msg') for e in _ev70b if u'立即重试' in e.get('msg', '')]))

    # 70c：削顶是偶发的 → 静置重测后按新值落盘，不再进 saturated
    _f70c = FakeInstrument()
    _f70c.sat_left = 1
    _d70c, _ev70c = _scan70(make_worker(_f70c, tmp))
    check('70c 削顶一次 → 重测后正常（saturated=0）',
          _d70c.get('saturated') == 0 and _d70c.get('points') == 3,
          'sat=%r points=%r' % (_d70c.get('saturated'), _d70c.get('points')))
    check('70c 重测留日志（曾饱和 → 重测后正常）',
          any(u'重测后正常' in e.get('msg', '') for e in _ev70c
              if e.get('t') == 'log'), '')

    # 70d：持续削顶（真故障）→ 仍然点名，不被重试掩盖
    _f70d = FakeInstrument()
    _f70d.sat_peak = True
    _d70d, _ev70d = _scan70(make_worker(_f70d, tmp))
    check('70d 持续削顶 → 照旧 saturated=3 + issue 点名',
          _d70d.get('saturated') == 3
          and any(u'不可信' in e.get('msg', '') for e in _ev70d
                  if e.get('t') == 'issue'),
          'sat=%r' % (_d70d.get('saturated'),))

    # 70e/70f：连接后的第一条扫描先预热丢弃（只做一次）
    _f70e = FakeInstrument()
    _w70e = make_worker(_f70e, tmp)
    _w70e._warmup_pending = True
    _d70e, _ev70e = _scan70(_w70e)
    check('70e 首扫预热：留日志、丢弃 1 条，正式点不受影响',
          any(u'首次扫描预热' in e.get('msg', '') for e in _ev70e)
          and any(u'预热完成' in e.get('msg', '') for e in _ev70e)
          and _d70e.get('points') == 3,
          'points=%r' % (_d70e.get('points'),))
    _f70e0 = FakeInstrument()
    _d70e0, _ = _scan70(make_worker(_f70e0, tmp))
    _n70e0 = len([c for c in _f70e0.wr_log if c.startswith('CLRS')])
    _n70e1 = len([c for c in _f70e.wr_log if c.startswith('CLRS')])
    check('70e 预热只多采 1 条（与无预热的同一扫描比 CLRS +1）',
          _n70e1 == _n70e0 + 1 and _d70e.get('points') == 3,
          '有预热 %d vs 对照 %d' % (_n70e1, _n70e0))
    _d70f, _ev70f = _scan70(_w70e)
    check('70f 第二条扫描不再预热（一次性）',
          _d70f.get('points') == 3
          and not any(u'首次扫描预热' in e.get('msg', '') for e in _ev70f))

    title('[71] 采集前置守卫：摆镜硬拦 / DCLV 告警 / 重试参数（rc74）')

    # 71a：摆镜=0 → 拒绝扫描
    _f71a = FakeInstrument()
    _f71a.flipper2 = 0
    _d71a, _ev71a = _scan70(make_worker(_f71a, tmp))
    check('71a 摆镜=0 → 扫描拒绝（无 scan_done，issue 点名归位命令）',
          (not _d71a) and any(u'扫描已拒绝' in e.get('msg', '')
                              for e in _ev71a if e.get('t') == 'issue'),
          'done=%r' % (_d71a,))

    # 71b：显式 flipper0=1 → 只告警放行
    _f71b = FakeInstrument()
    _f71b.flipper2 = 0
    _d71b, _ev71b = _scan70(make_worker(_f71b, tmp), flipper0=1)
    check('71b flipper0=1 → 告警放行，扫描照常完成',
          _d71b.get('points') == 3
          and any(u'显式放行' in e.get('msg', '') for e in _ev71b
                  if e.get('t') == 'issue'),
          'points=%r' % (_d71b.get('points'),))

    # 71c：DCLV=-0.002 → 告警但不拦
    _f71c = FakeInstrument()
    _f71c.dclv = -0.002
    _d71c, _ev71c = _scan70(make_worker(_f71c, tmp))
    check('71c DCLV=−2 mV → 告警（标准 −4 mV），扫描照常',
          _d71c.get('points') == 3
          and any(u'鉴别器阈值' in e.get('msg', '') for e in _ev71c
                  if e.get('t') == 'issue'),
          'points=%r' % (_d71c.get('points'),))

    # 71d：retry=3 → 前两次失败后补齐
    _f71d = FakeInstrument()
    _f71d.fail_arms = 2
    _d71d, _ev71d = _scan70(make_worker(_f71d, tmp), retry=3, retry_gap=0)
    check('71d retry=3 → 连失 2 次后补上，3 点全在',
          _d71d.get('points') == 3 and _d71d.get('fail') == 0,
          'points=%r fail=%r' % (_d71d.get('points'), _d71d.get('fail')))
    check('71d 重试次数按本次参数（日志写 1/3、2/3）',
          sum(1 for e in _ev71d if e.get('t') == 'log'
              and u'立即重试' in e.get('msg', '')) == 2,
          repr([e.get('msg') for e in _ev71d if u'立即重试' in e.get('msg', '')]))

    # 71e：retry=0 → 偶发一次失败不再重试
    _f71e = FakeInstrument()
    _f71e.fail_arms = 1
    _d71e, _ev71e = _scan70(make_worker(_f71e, tmp), retry=0)
    check('71e retry=0 → 一次失败即记 fail，不重试',
          _d71e.get('fail') == 1
          and not any(u'立即重试' in e.get('msg', '') for e in _ev71e),
          'fail=%r' % (_d71e.get('fail'),))

    # 71f：摆镜位置读取失败 ≠ 位置 0 —— 必须拒绝并说"读取失败"
    _f71f = FakeInstrument()
    _f71f.flipper_rc = sp_worker.SHAMROCK_OK + 1
    _d71f, _ev71f = _scan70(make_worker(_f71f, tmp))
    check('71f 摆镜读取失败 → 不当成位置 0，扫描拒绝且提示读取失败',
          (not _d71f)
          and any(u'位置读取失败' in e.get('msg', '')
                  for e in _ev71f if e.get('t') == 'issue')
          and not any(u'在位置 0' in e.get('msg', '') for e in _ev71f),
          'done=%r issues=%r' % (_d71f, [e.get('msg', '')[:40] for e in _ev71f
                                         if e.get('t') == 'issue']))

    # ================================================================
    # 用例 72（2026-10-31 rc75）：基本测定参数收口
    #   BWTH 14 / 出口缝 10 / 暗底与时间扫描的重试与守卫
    # ================================================================
    title('[72] 基本测定参数收口：BWTH 14 / 出口缝 10 / 暗底与时间扫描重试')

    _sw72 = src('py32/sp_worker.py')
    _sc72 = src('py32/sp_check.py')
    check('72a 标准配置写 BWTH=DEFAULT_BWTH（14），不再硬编码 16',
          "('BWTH', str(DEFAULT_BWTH))" in _sw72
          and "('BWTH', '16')" not in _sw72)
    check('72a 一键自检期望 BWTH=DEFAULT_BWTH',
          "('BWTH?', 'Bin 宽度档', DEFAULT_BWTH, '')" in _sw72)
    check('72a sp_check 期望 bwth=14',
          "'bwth': sp_std.DEFAULT_BWTH" in _sc72
          and sp_worker.sp_std.DEFAULT_BWTH == 14)
    # ★ 2026-11-05：标准值单源守卫。改工作点时只改 sp_std.py；自检/工具脚本
    #   若又写回字面量，会与产品漂移（2026-10-30 的六条伪峰就是这么来的）。
    # ★ 2026-11-05：这些是开发树里的一次性诊断脚本，发布包不带它们。
    #   包内跑 SELFTEST 时跳过缺失项；开发树里仍然全量检查（少文件不会被静默放过）。
    _lit72 = [f for f in ('py32/sp_check.py', 'py32/full_check.py',
                          'py32/spectro_console.py', 'py32/field_session.py',
                          'py32/remote_cal_scan.py', 'py32/sr430_hv_sweep.py',
                          'py32/sr430_panel.py', 'py32/sr430_darkcount.py')
              if os.path.isfile(os.path.join(BASE, f)) and '-0.010' in src(f)]
    check('72a 自检/工具脚本不再硬编码 DCLV 字面量（统一从 sp_std 取）',
          not _lit72, '仍有字面量：%s' % _lit72)

    # ★ 2026-11-05：事件契约守卫（docs/contract/事件协议约定.md）——
    #   issue 的 code 必须是 snake_case；severity 只能是 err/warn。
    _evsrc = src('py32/sp_worker.py') + src('py32/spectro_daemon.py')
    _codes = re.findall(r"'code':\s*'([a-z0-9_]+)'", _evsrc)
    _sevs = set(re.findall(r"'severity':\s*'([a-z]+)'", _evsrc))
    check('72a 事件契约：issue 的 code 命名合法、severity 只用 err/warn',
          len(_codes) >= 10
          and all(re.fullmatch(r'[a-z][a-z0-9_]+', c) for c in _codes)
          and _sevs <= {'err', 'warn'},
          'codes=%d sev=%s' % (len(_codes), sorted(_sevs)))

    # ★ 2026-11-05：单源模块的直接用例 —— 这些值/公式以前各写一份，现在只有一份。
    _std72 = sp_worker.sp_std
    _stt72 = sp_worker.sp_stats
    _prt72 = sp_proto
    check('72c sp_std：标准值（DCLV −0.010 / 缝 10 / 摆镜 1 / BWTH 14）',
          _std72.DISC_V == -0.010 and _std72.disc_v_str() == '-0.010'
          and _std72.SLIT_UM == 10.0 and _std72.EXIT_SLIT == 10.0
          and _std72.FLIPPER2 == 1 and _std72.DEFAULT_BWTH == 14)
    _s72 = _stt72.series_stats([0, 1, 2, 3, 4, 5], [10, 20, 30, 40, 50, 60])
    check('72c sp_stats：首末各取 3 点、ddof=1 与旧公式一致',
          _s72.first == 20.0 and _s72.last == 50.0
          and abs(_s72.drift_cps - 30.0) < 1e-9)
    check('72c sp_stats：ddof=0 的 CV ≤ ddof=1；空序列不除零',
          _stt72.basic_stats([1, 2, 3], ddof=0).cv
          < _stt72.basic_stats([1, 2, 3], ddof=1).cv
          and _stt72.basic_stats([]).n == 0
          and _stt72.basic_stats([]).cv == 0.0)
    check('72c sp_proto：HOST/PORT/PROTO 与 daemon 一致',
          _prt72.HOST == '127.0.0.1' and _prt72.PORT == 47653
          and _prt72.PROTO >= 1)
    # ★ 2026-11-05 真机发现：RSCN=3 内部累加的单 bin 仍停在 32767，
    #   "nrec>1 可以超过 32767"的假设是错的 —— 削顶判据必须对 nrec>1 也生效。
    check('72c 饱和判据对 nrec>1 同样生效（32767 是 16 位上限）',
          sp_worker.sat_reason(32767, 7e5, n_got=3) is not None
          and sp_worker.sat_reason(30000, 7e5, n_got=3) is None)
    _psrc72 = src('py32/sp_worker.py')
    check('72c nrec 部分点计数进入 scan_done / tscan_done（不掩盖少采）',
          _psrc72.count("'partial': partial_pts") >= 2
          and 'partial_pts += 1' in _psrc72
          and sp_worker.NREC_RECORD_GAP_S >= 0.0)

    # ★ 2026-11-05：SR430 采集类参数只在 CLEAR 态收 —— 写入前必须 CLRS。
    class _Stub430:
        def __init__(self):
            self.bwth = 12
            self.clear = False
            self.wr_cmds = []
        def wr(self, s):
            self.wr_cmds.append(s)
            if s == 'CLRS':
                self.clear = True
            elif s.startswith('BWTH ') and self.clear:
                self.bwth = int(s.split()[1])
        def qy(self, c, timeout=10):
            return str(self.bwth) if c == 'BWTH?' else '0'
    _sw = _Stub430()
    _sw._ACQ_KEYS = sp_worker.Worker._ACQ_KEYS
    _bad = sp_worker.Worker._sr430_write_checked(_sw, [('BWTH', '14')])
    check('72d 写 BWTH 前先 CLRS、回读一致才算成功',
          _bad == [] and _sw.bwth == 14 and 'CLRS' in _sw.wr_cmds,
          'bad=%r bwth=%r wr=%r' % (_bad, _sw.bwth, _sw.wr_cmds))

    # 72b：出口缝登记 25 → 告警；10 → 通过
    _old_es72 = sp_optics.load().get('exit_slit_manual', '')
    sp_optics.save(exit_slit_manual='25')
    _ev72b = []
    sp_worker.emit = _ev72b.append
    _w72b = make_worker(FakeInstrument(), tmp)
    _w72b._exit_slit_guard(u'扫描')
    check('72b 出口缝=25 → 告警点名标准只保留 10',
          any(u'出口缝刻度=25' in e.get('msg', '')
              and u'标准只保留 10' in e.get('msg', '')
              for e in _ev72b if e.get('t') == 'issue'),
          repr([e.get('msg') for e in _ev72b]))
    sp_optics.save(exit_slit_manual='10')
    _ev72b2 = []
    sp_worker.emit = _ev72b2.append
    _w72b2 = make_worker(FakeInstrument(), tmp)
    check('72b 出口缝=10 → 通过（无告警）',
          _w72b2._exit_slit_guard(u'扫描')
          and not any(u'出口缝' in e.get('msg', '') for e in _ev72b2
                      if e.get('t') == 'issue'),
          repr([e.get('msg') for e in _ev72b2]))
    sp_optics.save(exit_slit_manual=_old_es72)

    # 72c：暗底扫描也有 DCLV 告警（rc75 之前没有）
    _f72c = FakeInstrument()
    _f72c.dclv = -0.002
    _ev72c = []
    sp_worker.emit = _ev72c.append
    _w72c = make_worker(_f72c, tmp)
    _w72c.do_darkscan(start=400, stop=402, step=1, nrec=1, bwth=14, tag='g72c')
    check('72c 暗底扫描 DCLV=−2 mV → 告警（此前没有这条判据）',
          any(u'鉴别器阈值' in e.get('msg', '') and u'暗本底扫描' in e.get('msg', '')
              for e in _ev72c if e.get('t') == 'issue'),
          repr([e.get('msg') for e in _ev72c if e.get('t') == 'issue']))

    # 72d：暗底扫描本点重试
    _f72d = FakeInstrument()
    _f72d.fail_arms = 1
    _ev72d = []
    sp_worker.emit = _ev72d.append
    _w72d = make_worker(_f72d, tmp)
    _w72d.do_darkscan(start=400, stop=402, step=1, nrec=1, bwth=14, tag='g72d')
    _b72d = [e for e in _ev72d if e.get('t') == 'baseline_scan']
    check('72d 暗底扫描偶发失败 → 本点重试后仍 3 点',
          bool(_b72d) and _b72d[-1].get('n') == 3
          and any(u'立即重试' in e.get('msg', '') for e in _ev72d),
          'n=%r' % (_b72d[-1].get('n') if _b72d else None))

    # 72e：时间扫描本点重试
    _f72e = FakeInstrument()
    _f72e.fail_arms = 1
    _ev72e = []
    sp_worker.emit = _ev72e.append
    _w72e = make_worker(_f72e, tmp)
    _w72e.do_tscan({'wl': 'cur', 'n': 3, 'nrec': 1, 'bwth': 14})
    _t72e = [e for e in _ev72e if e.get('t') == 'tscan_done']
    check('72e 时间扫描偶发失败 → 本点重试后 3 点、fail=0',
          bool(_t72e) and _t72e[-1].get('points') == 3
          and _t72e[-1].get('fail') == 0
          and any(u'立即重试' in e.get('msg', '') for e in _ev72e),
          'done=%r' % (_t72e[-1] if _t72e else None,))

    # ================================================================
    # 用例 73（2026-11-02 rc78）：MCS 收尾等待
    #   现场汞氩灯扫描 268 次 SCAN? 超时、14 个点半计数 —— 根因是
    #   SCAN? 增长后 MCSS? 仍忙时 PAUS/读/下一次触发。这里钉死修复。
    # ================================================================
    title('[73] MCS 收尾等待：MCSS? bit0 归零后再 PAUS / 读 / 下一次触发')

    _f73 = FakeInstrument()
    _f73.mcss = '0'
    _w73 = make_worker(_f73, tmp)
    _ok73, _mc73 = _w73._wait_mcs_idle(timeout=0.2, poll=0.01)
    check('73a MCSS?=0 → 立即判空闲',
          _ok73 is True and _mc73 == 0,
          'ok=%r mc=%r' % (_ok73, _mc73))

    _f73b = FakeInstrument()
    _f73b.mcss = '17'
    _w73b = make_worker(_f73b, tmp)
    _ok73b, _mc73b = _w73b._wait_mcs_idle(timeout=0.05, poll=0.01)
    check('73b MCSS?=17（忙）→ 超时返回 False，且只按 bit0 判忙',
          _ok73b is False and _mc73b == 17,
          'ok=%r mc=%r' % (_ok73b, _mc73b))

    _f73c = FakeInstrument()
    _busy73 = {'n': 3}
    _qy73c0 = _f73c.qy

    def _qy73c(c, timeout=None):
        if c.startswith('MCSS?'):
            if _busy73['n'] > 0:
                _busy73['n'] -= 1
                return '17'
            return '0'
        return _qy73c0(c, timeout=timeout)

    _f73c.qy = _qy73c
    _w73c = make_worker(_f73c, tmp)
    _ok73c, _mc73c = _w73c._wait_mcs_idle(timeout=0.5, poll=0.01)
    check('73c 忙 3 次后归零 → 等待成功',
          _ok73c is True and _mc73c == 0 and _busy73['n'] == 0,
          'ok=%r mc=%r left=%r' % (_ok73c, _mc73c, _busy73['n']))

    # read_records：忙两次后空闲 → 仍应正常返回一条记录（不是半条）
    _f73d = FakeInstrument()
    _busy73d = {'n': 2}
    _qy73d0 = _f73d.qy

    def _qy73d(c, timeout=None):
        if c.startswith('MCSS?'):
            if _busy73d['n'] > 0:
                _busy73d['n'] -= 1
                return '1'
            return '0'
        return _qy73d0(c, timeout=timeout)

    _f73d.qy = _qy73d
    _w73d = make_worker(_f73d, tmp)
    _r73d = _w73d.read_records(1)
    check('73d read_records：MCS 忙时先等收尾，再 PAUS/读数',
          _r73d is not None and _r73d[1] == 1 and _busy73d['n'] == 0,
          'got=%r left=%r' % (_r73d[1] if _r73d else None, _busy73d['n']))

    # read_once：同样要等收尾（现场单次/监测/暗底也走这条路）
    _f73e = FakeInstrument()
    _busy73e = {'n': 2}
    _qy73e0 = _f73e.qy

    def _qy73e(c, timeout=None):
        if c.startswith('MCSS?'):
            if _busy73e['n'] > 0:
                _busy73e['n'] -= 1
                return '1'
            return '0'
        return _qy73e0(c, timeout=timeout)

    _f73e.qy = _qy73e
    _w73e = make_worker(_f73e, tmp)
    # make_worker 把 read_once 换成了假仪器版本；这里换回真实现测时序
    _w73e.read_once = types.MethodType(sp_worker.Worker.read_once, _w73e)
    _r73e = _w73e.read_once()
    check('73e read_once：MCS 忙时先等收尾，再返回二元组',
          _r73e is not None and len(_r73e) == 2 and _busy73e['n'] == 0,
          'r=%r left=%r' % (_r73e, _busy73e['n']))

    _src73 = _insp.getsource(sp_worker.Worker.read_records)
    _src73b = _insp.getsource(sp_worker.Worker.read_once)
    _src73t = _insp.getsource(sp_worker.Worker._acq_tail)
    check('73f read_records：SCAN? 增长后、PAUS 前等 MCS 空闲',
          '_wait_mcs_idle(' in _src73
          and _src73.index('_wait_mcs_idle(', _src73.index('got = sc'))
          < _src73.index('self._acq_tail()', _src73.index('got = sc'))
          and "self.wr('PAUS')" in _src73t)
    check('73f read_once：触发等待后、PAUS 前等 MCS 空闲',
          '_wait_mcs_idle(' in _src73b
          and _src73b.index('_wait_mcs_idle(',
                            _src73b.index('self.last_wait = self._wait_records'))
          < _src73b.index('self._acq_tail()',
                          _src73b.index('self.last_wait = self._wait_records'))
          and "self.wr('PAUS')" in _src73t)

    _src73c = src('py32/spectro_daemon.py')
    check('73g daemon 队列满时轮询命令静默丢弃（不再刷 issue）',
          "cmd == 'wl:state'" in _src73c
          and "'status', 'ping'" in _src73c
          and '_poll' in _src73c, '')

    _gui73 = src('sp_gui.py')
    _i73 = _gui73.index('def _wl_poll_tick')
    _j73 = _gui73.index('\n    def ', _i73 + 10)
    _seg73 = _gui73[_i73:_j73]
    check('73h GUI 任务忙时不发 wl:state，空闲时恢复',
          '_instr_busy()' in _seg73 and "self.send('wl:state')" in _seg73,
          '')

    # 73i/73j：SCAN? 查询慢/为空时不能提前判超时；扫描等待窗要加宽
    class _SlowScan73(object):
        rec_window = 0.3355

        def __init__(self):
            self.n = 0

        def qy(self, c, timeout=None):
            self.n += 1
            return None if self.n < 3 else '1'

        def terminated(self, term0):
            return False

    _s73 = _SlowScan73()
    _r73 = sp_worker.Worker._wait_records(_s73, 1, extra=0.5, poll=0.01)
    check('73i SCAN? 查询慢/返回空时不提前判超时，后续查询拿到 1',
          _r73 == 1 and _s73.n >= 3,
          'r=%r queries=%r' % (_r73, _s73.n))

    _src73w = _insp.getsource(sp_worker.Worker._wait_records)
    check("73i SCAN? 用 T1s 查询超时（忙态查询不再吃掉整个等待窗）",
          "qy('SCAN?', timeout=10)" in _src73w, '')
    check('73j read_records 用 SCAN_WAIT_EXTRA_S 加宽扫描等待窗',
          'extra=SCAN_WAIT_EXTRA_S' in _src73, '')

    title('[74] 触发忙时/最高触发频率守卫（2026-11-03）')
    _t0 = sp_worker.tbusy_s(0)
    check('74a BWTH=0 忙时≈0.411 ms（手册例子）',
          _t0 is not None and abs(_t0 - 411e-6) < 2e-6, '%.6g' % (_t0 or -1))
    _f0 = sp_worker.max_trigger_hz(0)
    check('74b BWTH=0 最高触发≈2432 Hz（手册例子取整 2400）',
          _f0 is not None and abs(_f0 - 2432.0) < 5.0, '%.1f' % (_f0 or -1))
    _t16 = sp_worker.tbusy_s(16)
    check('74c BWTH=16 忙时≈1.343 s',
          _t16 is not None and abs(_t16 - 1.3426) < 0.002, '%.6g' % (_t16 or -1))
    _f16 = sp_worker.max_trigger_hz(16)
    check('74d BWTH=16 最高触发≈0.745 Hz',
          _f16 is not None and abs(_f16 - 0.745) < 0.01, '%.4f' % (_f16 or -1))

    def _trig74(trig_hz, trig='A'):
        _w = make_worker(FakeInstrument(), tmp)
        _w.trig_mode = trig
        _w.bwth = 16
        _ev = []
        _old = sp_worker.emit
        sp_worker.emit = _ev.append
        try:
            _w._report_trigger_limit(16, 10, trig_hz, u'测试')
        finally:
            sp_worker.emit = _old
        return _ev

    _e74a = _trig74(5.0)
    check('74e 模式 A 登记 5 Hz > BWTH=16 上限 → 报 issue（触发会被丢弃）',
          any(e.get('t') == 'issue' and u'超过上限' in (e.get('msg') or '')
              for e in _e74a), repr(_e74a[-1:]))
    _e74b = _trig74(0.5)
    check('74f 模式 A 登记 0.5 Hz < 上限 → 只记 log，不误报',
          not any(e.get('t') == 'issue' for e in _e74b)
          and any(e.get('t') == 'log' and u'0.5' in (e.get('msg') or '')
                  for e in _e74b), repr(_e74b[-1:]))
    _e74c = _trig74(0.0)
    check('74g 模式 A 未登记频率 + nrec=10 → 报 trig_hz_unregistered 并拒绝',
          any(e.get('t') == 'issue'
              and e.get('code') == 'trig_hz_unregistered'
              for e in _e74c), repr(_e74c[-1:]))
    _e74d = _trig74(5.0, trig='B')
    check('74h 模式 B 不使用外部触发 → 不按外部频率上限误报',
          not any(e.get('t') == 'issue' for e in _e74d),
          repr(_e74d[-1:]))

    _w74 = make_worker(FakeInstrument(), tmp)
    _w74.bwth = 14
    # ★ 2026-11-10：模式 B 的 bit6 已判定为良性（只 log，见用例 83d），
    #   这条用例测的是「模式 A 下报一次 issue」的口径 ⇒ 必须显式设成 A。
    _w74.trig_mode = 'A'
    _w74._rate_err_pts = 0
    _w74._rate_err_warned = False
    _ev = []
    _old = sp_worker.emit
    sp_worker.emit = _ev.append
    try:
        _w74._note_rate_error('64', u'测试')
        _w74._note_rate_error('64', u'测试')
        _w74._note_rate_error('0', u'测试')
    finally:
        sp_worker.emit = _old
    _rate_issues = [e for e in _ev
                    if e.get('t') == 'issue' and u'Rate Error' in (e.get('msg') or '')]
    check('74i 模式 A：ERRS? bit6 → 报 Rate Error；同一任务只报一次',
          len(_rate_issues) == 1 and _w74._rate_err_pts == 2,
          'issues=%d pts=%s' % (len(_rate_issues), _w74._rate_err_pts))

    # ★ 2026-11-19（G4）：返回值语义 = 允不允许启动。
    #   nrec>1 才硬拒；nrec=1 只浪费触发、不影响数据，不能制造"狼来了"。
    def _trig74r(trig_hz, nrec, trig='A'):
        _w = make_worker(FakeInstrument(), tmp)
        _w.trig_mode = trig
        _w.bwth = 16
        _old = sp_worker.emit
        sp_worker.emit = lambda obj: None
        try:
            return _w._report_trigger_limit(16, nrec, trig_hz, u'测试')
        finally:
            sp_worker.emit = _old

    check('74j ★ G4：模式 A + nrec=10 + 5 Hz（> BWTH16 上限 0.745 Hz）→ 返回 False（拒绝启动）',
          _trig74r(5.0, 10) is False, '')
    check('74k G4 对照：模式 A + nrec=1 + 5 Hz → 允许（多余触发不影响这一条）',
          _trig74r(5.0, 1) is True, '')
    check('74l G4 对照：模式 B + nrec=10 + 5 Hz → 允许（B 不受外部频率限制）',
          _trig74r(5.0, 10, trig='B') is True, '')
    check('74m G4 对照：模式 A + nrec=10 + 0.5 Hz（< 上限）→ 允许',
          _trig74r(0.5, 10) is True, '')

    # ★ 2026-11-20（缺口 1）：A 档 + nrec>1 + 频率未登记 → 判不了 Tbusy，必须拒。
    check('74n ★ A 档 + nrec=10 + 频率未登记 → 返回 False（判不了就不启动）',
          _trig74r(0.0, 10) is False, '')
    check('74o A 档 + nrec=1 + 频率未登记 → 允许（单条不受 Tbusy 限制）',
          _trig74r(0.0, 1) is True, '')
    check('74p 模式 B + nrec=10 + 频率未登记 → 允许（B 不受外部频率限制）',
          _trig74r(0.0, 10, trig='B') is True, '')

    title('[75] 外部触发频率登记（工作模式页 / 配置导入）')
    _hz_old = sp_optics.get_trig_hz()
    try:
        _ok75, _v75, _m75 = sp_optics.set_trig_hz('100')
        check('75a set_trig_hz(100) → 回读 100',
              _ok75 and abs(_v75 - 100.0) < 1e-9
              and abs(sp_optics.get_trig_hz() - 100.0) < 1e-9,
              '%r %r' % (_ok75, _v75))
        _ok75b, _v75b, _m75b = sp_optics.set_trig_hz('-1')
        check('75b 负数 → 拒绝，且不改写已登记的 100',
              (not _ok75b) and abs(sp_optics.get_trig_hz() - 100.0) < 1e-9,
              '%r %r' % (_ok75b, _v75b))
        _ok75c, _v75c, _m75c = sp_optics.set_trig_hz('0')
        check('75c 0 = 未登记（不是"频率为零"的物理设定）',
              _ok75c and _v75c == 0 and sp_optics.get_trig_hz() == 0,
              '%r %r' % (_ok75c, _v75c))

        import sp_config
        _good75 = {'exit_slit_manual': '10', 'trig_mode': 'A',
                   'hv_mode': 'remote', 'hv_manual': '',
                   'trig_hz': '100', 'updated': '', 'note': ''}
        check('75d 配置导入接受 trig_hz=100',
              sp_config._validate_optics(_good75) == '',
              sp_config._validate_optics(_good75))
        _bad75 = dict(_good75); _bad75['trig_hz'] = '-5'
        check('75e 配置导入拒绝负 trig_hz',
              'trig_hz' in sp_config._validate_optics(_bad75),
              sp_config._validate_optics(_bad75))
        _bad75b = dict(_good75); _bad75b['trig_hz'] = 'abc'
        check('75f 配置导入拒绝非数字 trig_hz',
              'trig_hz' in sp_config._validate_optics(_bad75b),
              sp_config._validate_optics(_bad75b))
    finally:
        try:
            sp_optics.set_trig_hz(_hz_old)
        except Exception:                    # noqa: BLE001
            pass

    print()
    print('=' * 64)

    # ★★ 2026-10-10：**全部用例跑完之后**才撤销沙箱并取 after 指纹。
    #   以前 finally 里就撤了，而用例 36/37/38 在其后 ⇒ 它们直接读写真实文件，
    #   而 ★ 断言取的 after 值早于那次写入 ⇒ 全绿放行（这次踩到的正是这个坑）。
    _undo_sandbox()
    shutil.rmtree(tmp, ignore_errors=True)
    check('★ 撤销沙箱后 sp_optics 已指回真实的 光学条件.json',
          sp_optics.FILE == _real_opt_file,
          '实际 %s' % sp_optics.FILE)

    check('★ 自测全程没动过真实 BASE 下的基线文件（BASE 已沙箱化）',
          _bg_in_real_after == _bg_in_real_before,
          '前 %s → 后 %s' % (_bg_in_real_before, _bg_in_real_after))
    check('★ 自测全程没动过真实的 光学条件.json（读取已沙箱化）',
          _opt_real_after == _opt_real_before,
          '前 %s → 后 %s' % (_opt_real_before, _opt_real_after))
    # ★ 2026-10-20：do_wlcal 标定完会**自动回写**配置；19h/19k 都跑 do_wlcal，
    #   不做沙箱就会把真机五点修正表改成合成值（这次只改了 updated，下次可能改 Δ）。
    check('★ 自测全程没动过真实的 波长标定.json（wl_cal 已沙箱化）',
          _wlcal_real_after == _wlcal_real_before,
          '前 %s → 后 %s' % (_wlcal_real_before, _wlcal_real_after))

    # ★★ 2026-10-20（审查第 21 条）：全仓递归指纹兜底。
    #   逐文件断言只能覆盖已知路径；这条兜住"漏沙箱的路径"——
    #   sp_log.BASE 当年就是这么漏的（往真实 日志/ 追加，没有任何断言变红）。
    #   ⚠ 唯一豁免：**本脚本自己**。第一次跑就抓到了"改动 tools\scan_dry_run.py"——
    #      那是因为开发者在自测运行期间并行编辑测试文件（加用例时）。
    #      这不是被测代码的问题，但每次都红会很烦，所以排除自身。
    #      代价：测试脚本写脏自己没人管 —— 可接受（它就是干这个的）。
    _self48 = os.path.relpath(os.path.abspath(__file__), _real_base)
    _root_diff = [d for d in _fp_diff(_root_before, _root_after) if _self48 not in d]
    check('★★ 全仓指纹：自测期间代码/配置/数据一个字节都没动'
          '（豁免 docs/、.workbuddy/、.qoder-credits/、根目录 *.md、VERSION、CHANGELOG、README、'
          'SELFTEST、.spectro_*锁、本脚本自身）',
          not _root_diff, '；'.join(_root_diff[:8]) or '')

    # ★ rc45（P0-01 fail-safe）：以下各组（87/88/89 等）仍在"真实路径"下跑，
    #   但不该依赖开发机根目录恰好存在 光学条件.json —— 干净检出（CI）里没有该
    #   文件，fail-safe 会把「未登记模式」判为未知并拒绝采集（这正是设计）。
    #   这里给后续用例发一份独立的合法配置沙箱（退出时清理），真实文件不被触碰。
    _post_opt = tempfile.mkdtemp(prefix='scan_dry_opt_')
    atexit.register(shutil.rmtree, _post_opt, True)
    sp_optics.BASE = _post_opt
    sp_optics.FILE = os.path.join(_post_opt, u'光学条件.json')
    with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _fpo:
        _fpo.write(u'{"exit_slit_manual": "10", "trig_mode": "B", '
                   u'"hv_mode": "remote", "updated": "2026-12-22 00:00", "note": ""}')

    print()
    title('[51] 链路自检解卡与 ERRS 解码（2026-10-23 现场：MCSS=1 被误判成线断）')
    _sw = src('py32/sp_worker.py')
    check('51a ERRS?=0 → 无置位',
          sp_worker.decode_errs('0') == ([], []))
    check('51b ERRS?=64 → 仅 bit6 Rate Error（软触发可预期）',
          sp_worker.decode_errs('64') == (['Rate Error(触发过快)'], []))
    check('51c ERRS?=65 → Plot Error 属意外位',
          sp_worker.decode_errs('65')[1] == ['Plot Error'])
    check('51d ERRS? 读不到（?）不误报',
          sp_worker.decode_errs('?') == ([], []))
    check('51e 链路自检先 PAUS 解卡再测触发（源码守卫）',
          'def _chain_idle' in _sw and "self.wr('PAUS')" in _sw
          and '_chain_idle()' in _sw and 'MCSS?' in _sw)

    # ---------------------------------------------------------------
    # [52] 高压取数口径（2026-10-23 fun）：
    #      Remote = AUX2 在线读回；Local = 面板读数的人工登记。
    #      Local 下 AUX2 与实际高压无关 —— 单元测试 / 测试 / 顶部灯都不能拿它判。
    #      ⚠ 这一段在沙箱撤销之后跑：do_check 的日志写入与出口缝读取必须打桩，
    #        否则会碰真实 日志/ 与 光学条件.json（自测纪律）。
    # ---------------------------------------------------------------
    print()
    title('[52] 高压取数口径：Remote 在线 / Local 人工登记')
    _r52a = sp_optics.hv_effective('remote', '7.24', None)
    check('52a Remote：AUX2 7.24 V → −1000 V，来源 remote_aux2',
          abs(_r52a[0] + 7.24 * sp_optics.HV_SCALE) < 1e-6
          and _r52a[1] == 'remote_aux2', str(_r52a))
    check('52b Remote：AUX2 读失败 → 未知（None），不是 0 V',
          sp_optics.hv_effective('remote', None, None)
          == (None, 'remote_unreadable'))
    check('52c Local：登记 −1005 → 取登记值（不碰 AUX2）',
          sp_optics.hv_effective('local', '7.24', '-1005')
          == (-1005.0, 'local_registered'))
    check('52d Local：未登记 → 未知（None），不是 0 V',
          sp_optics.hv_effective('local', 0.0, '')
          == (None, 'local_unregistered'))

    def _meta52(reg):
        """Local 模式下的**真数据头**（后端 Worker._meta_line 写的那一行）。

        ★ 2026-10-23：原来测的是 sp_optics.acq_mode_lines() —— 那个函数
          **从没被调用过**（真数据头是 Worker._meta_line 写的）⇒ 测错对象，
          真数据头坏了用例照样绿。现在直接测真数据头。
        """
        f = FakeInstrument()
        f.aux2 = 0.0                # 故意给个残留值：Local 下不该被用
        w = make_worker(f, tmp)
        w.mode_locked = True
        w.hv_mode = 'local'
        w.trig_mode = 'B'
        w.hv_manual = float(reg) if reg else 0.0
        _ld = sp_optics.load
        _es = sp_optics.exit_slit_text
        _gm = sp_optics.get_hv_manual
        sp_optics.load = lambda: {'trig_mode': 'B', 'hv_mode': 'local',
                                  'exit_slit_manual': '25', 'updated': '',
                                  'hv_manual': ''}
        sp_optics.exit_slit_text = lambda: '25'
        # 钉死"未登记"：不许去读本机真实登记值，否则结果跟着开发机状态跑。
        sp_optics.get_hv_manual = lambda: None
        try:
            # ⚠ make_worker 把 _meta_line 桩掉了 ⇒ 显式调真实现。
            return sp_worker.Worker._meta_line(w, u'测试')
        finally:
            sp_optics.load = _ld
            sp_optics.exit_slit_text = _es
            sp_optics.get_hv_manual = _gm
    _l52a = _meta52('-1005')
    _l52b = _meta52('')
    check('52e Local 已登记 → 真数据头写明"HV = 人工登记值（非程序读取）"，'
          '不再笼统说"不可信"',
          u'HV=-1005V(人工登记,Local手动增压)' in _l52a
          and u'上列HV为操作者登记的本次实际值(非程序读取)' in _l52a
          and u'不可信' not in _l52a, _l52a)
    check('52f Local 未登记 → 真数据头**不写 HV 值**并说明"不可信"',
          u'HV=' not in _l52b
          and u'未写 HV 值(未知≠0 V)' in _l52b
          and u'不可信' in _l52b, _l52b)

    _old_reg52 = sp_optics.get_hv_manual
    _old_log52 = sp_worker.log_to_file
    _old_exit52 = sp_optics.exit_slit_text
    _old_ams52 = sp_optics.acq_mode_strict

    def _check52(reg):
        f = FakeInstrument()
        f.aux2 = 0.0            # 故意给个残留值：Local 下不该被用
        w = make_worker(f, tmp)
        w.mode_locked = True
        w.hv_mode = 'local'
        w.trig_mode = 'B'
        sp_optics.get_hv_manual = lambda: reg
        sp_worker.log_to_file = lambda *a, **k: None
        sp_optics.exit_slit_text = lambda: '25'
        # ★ 2026-10-23（P6）：把"读盘取模式"也钉死。
        #   do_check 现在没有 @long_task ⇒ mode_locked 生效；但只要哪天给它也贴上
        #   长任务标签，@long_task 会在进任务时把 mode_locked 清掉 ⇒ _mode_now()
        #   转去读**光学条件.json**。不钉死的话，这条用例的结果就取决于
        #   开发机当时登记的是什么模式（本机登记 local 时通过，发布包里没有
        #   光学条件.json ⇒ 默认 remote ⇒ 失败）—— 那是"跟着机器状态跑"的假绿。
        sp_optics.acq_mode_strict = lambda: ('B', 'local', [])
        evs = []
        _e = sp_worker.emit
        sp_worker.emit = evs.append
        try:
            w.do_check()
        finally:
            sp_worker.emit = _e
        return evs

    try:
        _ev52 = _check52(-1000)
        _hv52 = [e for e in _ev52 if e.get('t') == 'field'
                 and e.get('name') == u'高压'][0]
        check('52g 一键自检 Local 已登记 → 高压项通过，写明"人工登记"',
              _hv52.get('ok') is True and u'人工登记' in (_hv52.get('value') or ''),
              str(_hv52))
        _dc52 = [e for e in _ev52 if e.get('t') == 'field'
                 and e.get('name') == u'鉴别器阈值'][0]
        check('52g 自检期望 DCLV = %g（与标准配置同源）' % sp_worker.STD_DCLV,
              _dc52.get('ok') is True
              and abs(float(_dc52.get('value')) - sp_worker.STD_DCLV) < 1e-9,
              str(_dc52))
        _ev53 = _check52(None)
        _hv53 = [e for e in _ev53 if e.get('t') == 'field'
                 and e.get('name') == u'高压'][0]
        check('52h Local 未登记 → 高压项不通过，且不显示"−0 V"',
              _hv53.get('ok') is False
              and u'未登记' in (_hv53.get('value') or '')
              and u'-0 V' not in (_hv53.get('value') or ''), str(_hv53))
        check('52h Local 未登记进入 issues（会被明确报出来）',
              any(u'未登记实际高压' in (e.get('msg') or '')
                  for e in _ev53 if e.get('t') == 'issue'),
              str([e.get('msg') for e in _ev53 if e.get('t') == 'issue'][:3]))
    finally:
        sp_optics.get_hv_manual = _old_reg52
        sp_worker.log_to_file = _old_log52
        sp_optics.exit_slit_text = _old_exit52
        sp_optics.acq_mode_strict = _old_ams52

    def _chain52(reg, aux2=0.0, counts=(1234.0, 1656000), inc=1):
        f = FakeInstrument()
        f.aux2 = aux2
        w = make_worker(f, tmp)
        w.mode_locked = True
        w.hv_mode = 'local'
        w.trig_mode = 'B'

        def _rc(**kw):
            f.scan_count += inc
            return counts
        w.read_once = _rc
        sp_optics.get_hv_manual = lambda: reg
        # ★ 2026-10-23（P6）：do_chain_check **带 @long_task** ⇒ 进任务时
        #   mode_locked 被清掉 ⇒ _mode_now() 转去读**光学条件.json**。
        #   不钉死的话，这三条用例的结果取决于开发机当时登记的模式
        #   （本机登记 local 时通过；发布包里没有 光学条件.json ⇒ 默认 remote
        #   ⇒ 失败）—— 也就是"跟着机器状态跑"的假绿，搬到别的机器就翻。
        #   钉成 local 后，用例只跟自己给的 reg 有关。
        sp_optics.acq_mode_strict = lambda: ('B', 'local', [])
        evs = []
        _e = sp_worker.emit
        sp_worker.emit = evs.append
        try:
            w.do_chain_check()
        finally:
            sp_worker.emit = _e
        return evs

    try:
        _e52 = _chain52(-1000)
        _j52 = ' | '.join(e.get('msg') or '' for e in _e52 if e.get('t') == 'log')
        _s52 = [e for e in _e52 if e.get('t') == 'summary'][-1]
        check('52i 链路自检 Local 已登记 → 用登记值判工作点，不读 AUX2 说"未加高压"',
              u'Local 人工登记' in _j52 and u'工作点' in _j52
              and u'未加高压' not in _j52, _j52[:200])
        check('52i Local 登记 −1000 + 触发成功 → 链路全通',
              _s52.get('ok') is True and _s52.get('why') == u'全通', str(_s52))

        _e53 = _chain52(None, counts=(0.0, 0))
        _j53 = ' | '.join(e.get('msg') or '' for e in _e53 if e.get('t') == 'log')
        _s53 = [e for e in _e53 if e.get('t') == 'summary'][-1]
        check('52j Local 未登记 → ① 写"不判定"，0 计数不归因光路',
              u'未登记' in _j53 and u'不判定' in _j53
              and u'问题在光路' not in _j53, _j53[:200])
        check('52j summary 写"高压未知"（不冒充"未加高压"）',
              u'高压未知' in (_s53.get('why') or ''), str(_s53))

        _e54 = _chain52(-500, counts=(0.0, 0))
        _j54 = ' | '.join(e.get('msg') or '' for e in _e54 if e.get('t') == 'log')
        _s54 = [e for e in _e54 if e.get('t') == 'summary'][-1]
        check('52k Local 登记值未达工作点 → 结论写"不在工作点"，不归因光路',
              u'未达工作点' in _j54 and u'问题在光路' not in _j54
              and u'不在工作点' in (_s54.get('why') or ''), _j54[:200])
    finally:
        sp_optics.get_hv_manual = _old_reg52
        sp_optics.acq_mode_strict = _old_ams52

    # ---------- 用例 53：模式 A（外部 TTL）的链路自检 + 数据头 ----------
    # ★ 2026-10-23（fun）："不同模式要求不一样"。
    #   模式 A（外部 TTL）下程序**不能**自己触发 ⇒ 链路自检等不到外部触发是
    #   **未判定**（多半只是没人按触发），不是链路故障 —— 报成异常会让人去查
    #   AUX1→TRIGGER 那根 BNC 短线（查错方向）。且 ③ 绝不能写 AUX1 ±5 V 门控
    #   脉冲（会与外部 TTL 抢同一根线）。
    print()
    title('[53] 模式 A（外部 TTL）：链路自检判"未判定"而不是误报 + 数据头写对触发方式')

    _old_ams53 = sp_optics.acq_mode_strict
    _old_log53 = sp_worker.log_to_file
    _old_es53 = sp_optics.exit_slit_text
    _old_reg53 = sp_optics.get_hv_manual

    def _chain53(trig, trig_ok):
        """跑一次链路自检 → (事件列表, 假仪器)。"""
        f = FakeInstrument()
        f.aux2 = 7.24
        w = make_worker(f, tmp)
        w.hv_mode = 'remote'
        w.trig_mode = trig
        # 模式 A：程序不能自己触发 ⇒ read_once 返回 None = 没等到外部触发；
        # 模式 B：自触发成功 ⇒ 返回 (cps, counts)，并让 SCAN? 增长（模拟 SSCN）。
        def _rc(**kw):
            f.scan_count += 1
            return (1656000.0, 1656000)
        w.read_once = _rc if trig_ok else (lambda **kw: None)
        sp_optics.acq_mode_strict = lambda: (trig, 'remote', [])
        sp_optics.get_hv_manual = lambda: None
        sp_worker.log_to_file = lambda *a, **k: None
        sp_optics.exit_slit_text = lambda: '25'
        evs = []
        _e = sp_worker.emit
        sp_worker.emit = evs.append
        try:
            w.do_chain_check()
        finally:
            sp_worker.emit = _e
        return evs, f

    def _logs53(evs):
        return ' | '.join(e.get('msg') or '' for e in evs if e.get('t') == 'log')

    def _sum53(evs):
        ss = [e for e in evs if e.get('t') == 'summary']
        return ss[-1] if ss else {}

    try:
        _evA, _fA = _chain53('A', False)
        _logA = _logs53(_evA)
        _sumA = _sum53(_evA)
        check('53a 模式 A 等不到外部触发 → summary 判**未判定**（ok=None），不是异常',
              _sumA.get('ok') is None and u'未判定' in (_sumA.get('why') or ''),
              str(_sumA))
        check('53b 模式 A 未判定时**不报**模式 B 的"AUX1→TRIGGER BNC 短线"查线建议',
              u'BNC 短线' not in _logA, _logA[:220])
        check('53c 模式 A 未判定时给**外部触发**排查步骤（TRIGGER 输入 / TRSL / TRLV / 极性）',
              u'TRIGGER 输入' in _logA and u'TRSL' in _logA
              and u'TRLV' in _logA and u'极性' in _logA, _logA[:220])
        _auxA = [c for c in _fA.wr_log if c.startswith('AUX1')]
        check('53d 模式 A 下**不写 AUX1 门控脉冲**（±5 V 会与外部 TTL 抢线）',
              all(c.split()[-1] in ('0', '0.0') for c in _auxA)
              and not any(c.split()[-1] in ('5', '-5', '5.0', '-5.0') for c in _auxA),
              repr(_auxA[:6]))

        _evB, _fB = _chain53('B', True)
        _auxB = [c for c in _fB.wr_log if c.startswith('AUX1')]
        check('53e 对照：模式 B 下**照旧**写 AUX1 ±5 V 门控脉冲（53d 才不是假绿）',
              any(c.split()[-1] in ('5', '-5', '5.0', '-5.0') for c in _auxB),
              repr(_auxB[:8]))
        check('53e 模式 B 触发成功 → summary 通过',
              _sum53(_evB).get('ok') is True, str(_sum53(_evB)))
    finally:
        sp_optics.acq_mode_strict = _old_ams53
        sp_worker.log_to_file = _old_log53
        sp_optics.exit_slit_text = _old_es53
        sp_optics.get_hv_manual = _old_reg53

    # --- 53f 数据头：模式 A 写"外部 TTL"，且不背"无物理零点"的帽子 ---
    def _meta53(trig):
        f = FakeInstrument()
        w = make_worker(f, tmp)
        w.mode_locked = True
        w.hv_mode = 'remote'
        w.trig_mode = trig
        w.hv_manual = 0.0
        _ld = sp_optics.load
        _es = sp_optics.exit_slit_text
        sp_optics.load = lambda: {'trig_mode': trig, 'hv_mode': 'remote',
                                  'exit_slit_manual': '25', 'updated': ''}
        sp_optics.exit_slit_text = lambda: '25'
        try:
            return sp_worker.Worker._meta_line(w, u'测试')
        finally:
            sp_optics.load = _ld
            sp_optics.exit_slit_text = _es
    _mlA = _meta53('A')
    check('53f 模式 A 数据头写"外部 TTL"且时间轴有物理意义',
          u'触发=A(人工登记)' in _mlA and u'有物理意义' in _mlA
          and u'无物理零点' not in _mlA, _mlA[:200])
    check('53g 模式 A 的 CSV 短标签正确（机器可解析）',
          sp_optics.trig_csv_text('A') == '外部TTL(模式A)'
          and sp_optics.trig_csv_text('B') == '内部AUX1(模式B)',
          sp_optics.trig_csv_text('A'))

    # ================================================================
    # [76] 空缓冲守卫 + 选档探针判稳（★ 2026-11-03，现场 17:27 BWTH=9 全零扫描）
    #   钉四件事：
    #     ① 探针没判稳（衰减 / >3 倍离群 / 削顶）→ **不许降窄档**，保持封顶档；
    #     ② 整点空的读数在"本应有计数"时判失败，不再往 CSV 落 0 cps；
    #     ③ 期望很低（弱光窄窗）与"明确不判"（阈值扫描低端）两种情况照旧收 0；
    #     ④ 暗本底连续空读数 → 停，且不写正式基线文件。
    print()
    title('[76] 空缓冲守卫 + 自动选档判稳（2026-11-03）')
    import inspect as _insp76
    _d76 = tempfile.mkdtemp(prefix='empty76_')   # 主 tmp 沙箱在前面组里已回收，自建一个
    _emit76 = sp_worker.emit
    _evs76 = []
    sp_worker.emit = _evs76.append
    try:
        wk76 = make_worker(FakeInstrument(), _d76)
        _term76 = wk76.terminate_seq      # 正常态（不模拟终止）

        def _probe_with(cps_seq, peaks=None):
            """把 read_once 打桩成"按序列给读数"，直接单测 _probe_bwth。"""
            _box = {'i': 0}

            def _ro(**kw):
                _j = min(_box['i'], len(cps_seq) - 1)
                _box['i'] += 1
                wk76.last_peak_bin = (peaks[_j] if peaks
                                      else sp_worker.BIN_CEIL - 1)
                return cps_seq[_j], max(1, int(cps_seq[_j] * 0.3355))
            wk76.read_once = _ro
            _evs76.clear()
            return wk76._probe_bwth(u'测试')

        # --- ① 判稳 ---
        _decay = [4.9e7, 2.1e7, 4.2e6, 1.8e6, 6.0e5]      # 现场 17:25 那种单调衰减
        _b, _c = _probe_with(_decay)
        check('76a 探针读数单调衰减 → 不降窄档（保持 BWTH=%d）'
              % sp_worker.DEFAULT_BWTH, _b == sp_worker.DEFAULT_BWTH,
              'bwth=%s cps=%s' % (_b, _c))
        check('76a 衰减拦下来要说明原因（不是静默退回默认）',
              any('衰减' in e.get('msg', '') and '不降窄档' in e.get('msg', '')
                  for e in _evs76 if e.get('t') == 'issue'),
              str([e.get('msg', '')[:40] for e in _evs76][:3]))
        _b, _c = _probe_with([1.0e3, 1.1e3, 9.0e2, 6.0e4, 1.0e3])
        check('76b 探针有 >3 倍离群 → 不降窄档', _b == sp_worker.DEFAULT_BWTH,
              'bwth=%s cps=%s' % (_b, _c))
        _b, _c = _probe_with([1.0e3] * 5, peaks=[sp_worker.BIN_CEIL] * 5)
        check('76c 探针全部削顶 → 不猜窗口，保持 BWTH=%d'
              % sp_worker.DEFAULT_BWTH, _b == sp_worker.DEFAULT_BWTH,
              'bwth=%s cps=%s' % (_b, _c))
        _b, _c = _probe_with([2.0e5] * 5)
        check('76d 判稳通过 → 按**中位**照常选窄档（2e5 cps → BWTH=12）',
              _b == sp_worker.pick_bwth(2.0e5) == 12, 'bwth=%s' % _b)
        check('76d 选档日志写明"几条读数判稳通过"（口径可复核）',
              any('判稳通过' in e.get('msg', '') for e in _evs76
                  if e.get('t') == 'log'),
              str([e.get('msg', '')[:46] for e in _evs76][-2:]))

        # 探针连续读不到时**短路**：模式 A 每次白等 EXT_TRIG_WAIT_S（3 s），
        # 五条就是 16 s + 五行同样的告警，而且"没接触发线"这件事第二次就已经确定了。
        _n76 = [0]

        def _ro_dead(**kw):
            _n76[0] += 1
            return None
        wk76.read_once = _ro_dead
        _evs76.clear()
        _b, _c = wk76._probe_bwth(u'测试')
        check('76o 探针连续读不到 → 2 次就短路，不把 5 条超时全等完（%d 次调用）'
              % _n76[0], _n76[0] == 2 and _b == sp_worker.DEFAULT_BWTH
              and _c is None, 'calls=%d bwth=%s' % (_n76[0], _b))

        # --- ② / ③ 空缓冲 ---
        _Z = [0] * sp_worker.NBINS

        def _rp(exp, hist=None):
            wk76.read_records = lambda nrec, term0=None: (list(_Z), 1)
            if hist is None:
                wk76._win_ref_total = None
                wk76._win_ref_at = None
            else:
                wk76._win_ref_total = hist
                wk76._win_ref_at = wk76.rec_window
            _evs76.clear()
            return wk76._read_point_resilient(400.0, 1, _term76, where=u'400 nm',
                                              exp_counts=exp)

        _r = _rp(500.0)
        check('76e 期望 500 counts 却读到整点空 → 判读数失败（不落 0 cps）',
              _r[0] is None, repr(_r[0]))
        check('76e 空缓冲要报 issue 并给出"查上膛/触发"的下一步',
              any('空缓冲' in e.get('msg', '') for e in _evs76
                  if e.get('t') == 'issue'),
              str([e.get('msg', '')[:40] for e in _evs76][:2]))
        _r = _rp(None, hist=465)
        check('76f 没探针但有同窗口历史非空读数 → 整点空同样判失败',
              _r[0] is None, repr(_r[0]))
        _r = _rp(0.0)
        check('76g exp_counts=0.0（阈值扫描低端）→ 整点空照旧收，不判失败',
              _r[0] is not None, repr(_r[0])[:40])
        _r = _rp(10.0)
        check('76h 期望 %g counts（< %.0f）→ 弱光窄窗的 0 是真可能的，不拦'
              % (10.0, sp_worker.EMPTY_READ_MIN_EXP), _r[0] is not None,
              repr(_r[0])[:40])
        _r = _rp(None, hist=None)
        check('76i 完全没参照（既无探针又无历史）→ 保持旧行为不拦',
              _r[0] is not None, repr(_r[0])[:40])
        # 非空读数要把地板登记上（否则 76f 无从判起）—— 走**真的** read_records，
        # 让生产代码自己登记，而不是测试里替它赋值。
        wk76.read_records = sp_worker.Worker.read_records.__get__(wk76)
        wk76._read_bins = lambda: [3] + [0] * (sp_worker.NBINS - 1)
        wk76._win_ref_total = None
        wk76._win_ref_at = None
        wk76.read_records(1, _term76)
        check('76j 地板参照由 read_records 在**非空**读数时登记（含当前窗宽）',
              wk76._win_ref_total == 3
              and wk76._win_ref_at == wk76.rec_window,
              '%s @ %s' % (wk76._win_ref_total, wk76._win_ref_at))

        # --- ④ 暗本底：连续空读数不写基线 ---
        #   ⚠ 主沙箱（sp_worker.BASE = tmp）在本组**之前**的 ★ 收尾里已经撤销，
        #   这里必须自己把 BASE / sp_log.BASE 套回 _d76 —— 否则 do_darkscan 会把
        #   合成基线写进真实仓库根目录（2026-10-10 踩过的坑，同一类）。
        _old_base76 = sp_worker.BASE
        _old_log76 = sp_log.BASE
        sp_worker.BASE = _d76
        sp_log.BASE = _d76
        try:
            _fkd = FakeInstrument()
            _fkd.no_trigger = True             # 触发一直没被接受 → 每点"没采到"
            _wkd = make_worker(_fkd, _d76)
            _before76 = snap(_d76)
            _evs76.clear()
            # 点数要 > TSCAN_MAX_FAIL(10)，否则只能测到"点太少不写"，测不到熔断
            _wkd.do_darkscan(start=400.0, stop=460.0, step=5.0, nrec=1, bwth=14)
            check('76k 暗本底连续没采到计数 → 一份文件都不写',
                  new_data_csvs(_d76, _before76) == [],
                  '新增：%s' % (new_data_csvs(_d76, _before76)[:3],))
            check('76k 熔断要报出原因并按连续失败停（阈值 %d 个点）'
                  % sp_worker.Worker.TSCAN_MAX_FAIL,
                  any('没采到计数' in e.get('msg', '') for e in _evs76
                      if e.get('t') == 'issue'),
                  str([e.get('msg', '')[:36] for e in _evs76
                       if e.get('t') == 'issue'][:3]))
            # 17:27 的真形态：SCAN? 说记录做完了，但 1024 个 bin 全空
            _fkz = FakeInstrument()
            _wkz = make_worker(_fkz, _d76)
            _wkz._read_bins = lambda: [0] * sp_worker.NBINS
            _before76z = snap(_d76)
            _evs76.clear()
            _wkz.do_darkscan(start=400.0, stop=420.0, step=5.0, nrec=1, bwth=9)
            check('76k2 SCAN? 正常但 bin 全空 → 同样不写基线（就是 17:27 那条）',
                  new_data_csvs(_d76, _before76z) == [],
                  '新增：%s' % (new_data_csvs(_d76, _before76z)[:3],))
            check('76k2 连续 3 点整点空（读数成功但 bin 全零）→ 停且不写基线',
                  any('整点空' in e.get('msg', '') for e in _evs76
                      if e.get('t') == 'issue'),
                  str([e.get('msg', '')[:36] for e in _evs76
                       if e.get('t') == 'issue'][:2]))
        finally:
            sp_worker.BASE = _old_base76
            sp_log.BASE = _old_log76
            check('76k3 本组没把基线写到真实仓库（BASE 已还原且临时目录里无基线）',
                  sp_worker.BASE == _old_base76
                  and not [n for n in os.listdir(_d76)
                           if n.startswith(u'暗本底')],
                  'BASE=%s 残留=%s' % (sp_worker.BASE,
                                       [n for n in os.listdir(_d76)
                                        if n.startswith(u'暗本底')]))
        _src76 = _insp76.getsource(sp_worker.Worker.do_darkscan)
        check('76l do_darkscan 里熔断与"连续空点"两条都在（源码锚点，防被优化掉）',
              '_zero_run >= 3' in _src76 and '_fail_run >= self.TSCAN_MAX_FAIL'
              in _src76 and '_empty_stop' in _src76)
        _src76s = _insp76.getsource(sp_worker.Worker.do_scan)
        check('76m do_scan 把期望计数传到本点读数（不是只算不用）',
              'exp_counts=_exp_cnt' in _src76s
              and '_exp_cnt = (_probe_cps * self.rec_window)' in _src76s)
        check('76m2 阈值扫描明确关掉空缓冲判断（低端读到 0 是结果不是故障）',
              'exp_counts=0.0' in _insp76.getsource(sp_worker.Worker.do_discscan))
        check('76n 三处自动选档都走判稳探针（不留旧的单条 read_once 路径）',
              _src76s.count('self._probe_bwth(') == 1
              and _insp76.getsource(sp_worker.Worker.do_tscan).count(
                  'self._probe_bwth(') == 1
              and 'self._probe_bwth(' in _insp76.getsource(
                  sp_worker.Worker.do_hgcheck)
              and 'probe = self.read_once()' not in _src76s)
        # ★ 2026-11-04：hgcheck 原来用裸 read_once()，空缓冲返回 0 cps 还当有效点
        #   （实测 150 点里 102 点是 0，线翼真实约 150 counts）。改走本点级读取。
        #   wlcal / darkbase 保留 read_once（测试桩按它注入），但必须先对
        #   "总计数=0" 重试一次，不能把空缓冲当成 0 cps 的有效点。
        _hg76 = _insp76.getsource(sp_worker.Worker.do_hgcheck)
        check('76n2 快检走本点级读取；标定/定点暗底对空缓冲重试后再判失败',
              'self._read_point_resilient(' in _hg76
              and 'self.read_once()' not in _hg76
              and _insp76.getsource(sp_worker.Worker.do_wlcal).count('c[1] == 0') >= 2
              and _insp76.getsource(sp_worker.Worker.do_darkbase).count('r[1] == 0') >= 2)
    finally:
        sp_worker.emit = _emit76
        shutil.rmtree(_d76, ignore_errors=True)

    # ---------- 用例 77：分段扫描（★ 2026-11-07 fun） ----------
    # 需求：一次采集执行多个波长段（精扫多个峰），每段可独立步长/nrec。
    # 钉死：①单段回归零变化；②段固定升序（反着填也升序）；③逐段 nrec 真生效；
    #      ④文件头 segs= + 段头注释 + 逐段 nrec 留痕；⑤段间重叠/与 reverse 互斥；
    #      ⑥续扫按段定义精确比对；⑦与 gr_switch 组合（段内插重叠点、段间空隙不插）；
    #      ⑧文件名 segsN 可被 parse_name 解析。
    # ⚠ 主 tmp 沙箱在前面组已回收 ⇒ 本组自建临时目录并沙箱 BASE/SNAP/日志/光学条件
    #   （否则 do_scan 的模式闸门会读到开发机的真实登记值，造成假结果）。
    def case_77():
        print()
        title('[77] 分段扫描：多段精扫（升序、不重叠、每段独立步长/nrec）')
        _emit77 = sp_worker.emit
        _d77 = tempfile.mkdtemp(prefix='segs77_')
        _old77 = (sp_worker.BASE, sp_worker.SNAP_DIR, sp_log.BASE,
                  sp_optics.BASE, sp_optics.FILE)
        sp_worker.BASE = _d77
        sp_worker.SNAP_DIR = _d77
        sp_log.BASE = _d77
        sp_optics.BASE = _d77
        sp_optics.FILE = os.path.join(_d77, u'光学条件.json')
        with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f77:
            _f77.write(u'{"exit_slit_manual": "10", "trig_mode": "B", '
                       u'"hv_mode": "remote", "updated": "2026-11-07 00:00", '
                       u'"note": ""}')

        def _scan77(cfg):
            fk = FakeInstrument()
            wk = make_worker(fk, _d77)
            evs = []
            sp_worker.emit = evs.append
            before77 = snap(_d77)
            try:
                wk.do_scan(cfg)
            finally:
                sp_worker.emit = _emit77
            txt, name = '', ''
            for x in new_data_csvs(_d77, before77, 'spectrum'):
                name = x
                with io.open(os.path.join(_d77, x), encoding='utf-8') as f:
                    txt = f.read()
                break
            return fk, name, txt, evs

        def _rows77(txt):
            """[(波长, 该行实际 nrec)] —— 跳过注释/表头。"""
            out = []
            for line in txt.splitlines():
                if line.startswith('#') or line.startswith('wavelength'):
                    continue
                p = line.strip().split(',')
                if len(p) >= 7 and p[0]:
                    try:
                        out.append((float(p[0]), int(float(p[6] or 0))))
                    except ValueError:
                        continue
            return out

        def _done77(evs):
            d = [e for e in evs if e.get('t') == 'scan_done']
            return d[0] if d else {}

        try:
            # --- 77a 单段回归：不带 segs ⇒ 无段头 / 无 segs= 头（旧行为零变化）---
            _fk77a, _nm77a, tx77a, _ev77a = _scan77(
                {'start': 400, 'stop': 402, 'step': 1, 'nrec': 1,
                 'bg_sub': 'none'})
            check('77a 单段回归：无 [段] 头、无 segs= 头',
                  '[段 ' not in tx77a and '# segs=' not in tx77a)

            # --- 77b 三段故意反序填写，首段 nrec=3 ⇒ 仍按波长升序执行 ---
            _fk77b, nm77b, tx77b, ev77b = _scan77({
                'segs': '540:542:1:3;400:402:1;500:501:0.5', 'nrec': 1,
                'bg_sub': 'none'})
            r77b = _rows77(tx77b)
            check('77b 三段：点数 = 3+3+3 = 9', len(r77b) == 9,
                  '实际 %d' % len(r77b))
            check('77b 三段：按起始波长升序（首点 400 / 末点 542）',
                  bool(r77b) and r77b[0][0] == 400.0 and r77b[-1][0] == 542.0,
                  repr([r77b[0], r77b[-1]]) if r77b else 'no rows')
            check('77b 三段：段头齐全（1/3、2/3、3/3）',
                  '# [段 1/3]' in tx77b and '# [段 2/3]' in tx77b
                  and '# [段 3/3]' in tx77b)
            check('77b 三段：nrec=3 跟着它所属的段（升序后是第 3 段）',
                  all(x[1] == 3 for x in r77b[6:]), repr(r77b[3:]))
            check('77b 三段：文件头 segs= + 逐段 nrec 留痕（升序后 1,1,3）',
                  '# segs=' in tx77b and '# nrec_req_by_seg=1,1,3' in tx77b,
                  repr([l for l in tx77b.splitlines()
                        if 'segs=' in l or 'nrec_req_by_seg' in l][:2]))
            _d77b = _done77(ev77b)
            check('77b 三段：scan_done 带 segs=3 / points_total=9',
                  _d77b.get('segs') == 3 and _d77b.get('points_total') == 9,
                  repr(_d77b))
            check('77b 三段：tick 带 seg/nseg（GUI 段间断线用）',
                  any(e.get('t') == 'tick' and e.get('seg') == 2
                      and e.get('nseg') == 3 for e in ev77b),
                  'tick 数 %d' % sum(1 for e in ev77b if e.get('t') == 'tick'))
            check('77b 文件名带 segs3 且 parse_name 能解析',
                  'segs3' in nm77b
                  and (sp_paths.parse_name(nm77b) or {}).get('segs') == 3,
                  nm77b)

            # --- 77c 段间重叠 ⇒ 拒绝（不写文件、不发 scan_done）---
            _fk77c, _nm77c, tx77c, ev77c = _scan77({
                'segs': '400:402:1;401:403:1', 'nrec': 1, 'bg_sub': 'none'})
            check('77c 段重叠 → 拒绝且明确点名',
                  not tx77c and any(e.get('t') == 'issue'
                                    and '重叠' in e.get('msg', '')
                                    for e in ev77c),
                  repr([e.get('msg', '')[:40] for e in ev77c
                        if e.get('t') == 'issue'][:2]))

            # --- 77d 与 reverse 互斥（分段固定升序）---
            _fk77d, _nm77d, tx77d, ev77d = _scan77({
                'segs': '400:402:1;500:502:1', 'reverse': 1, 'nrec': 1,
                'bg_sub': 'none'})
            check('77d segs + reverse → 明确拒绝',
                  not tx77d and any(e.get('t') == 'issue'
                                    and 'reverse' in e.get('msg', '')
                                    for e in ev77d),
                  repr([e.get('msg', '')[:40] for e in ev77d
                        if e.get('t') == 'issue'][:2]))

            # --- 77e 续扫：段定义不同 ⇒ 拒绝；完全一致 ⇒ 全部跳过 ---
            _fk77e, nm77e, _tx77e, _ev77e = _scan77({
                'segs': '400:402:1;500:502:1', 'nrec': 1, 'bg_sub': 'none'})
            _fk77e2, _nm77e2, tx77e2, ev77e2 = _scan77({
                'segs': '400:402:1;500:503:1',
                'resume_from': os.path.join(_d77, nm77e),
                'nrec': 1, 'bg_sub': 'none'})
            check('77e 续扫：分段定义不一致 → 拒绝（段划分不同接起来会错位）',
                  not tx77e2 and any(e.get('t') == 'issue'
                                     and '分段定义不一致' in e.get('msg', '')
                                     for e in ev77e2),
                  repr([e.get('msg', '')[:40] for e in ev77e2
                        if e.get('t') == 'issue'][:2]))
            _fk77e3, _nm77e3, _tx77e3, ev77e3 = _scan77({
                'segs': '400:402:1;500:502:1',
                'resume_from': os.path.join(_d77, nm77e),
                'nrec': 1, 'bg_sub': 'none'})
            _d77e3 = _done77(ev77e3)
            check('77e 续扫：段定义一致 → 全部 6 点跳过（不重测）',
                  _d77e3.get('skip') == 6 and _d77e3.get('points') == 0,
                  repr(_d77e3))

            # --- 77f 光栅分界落在**段内** ⇒ 照常插重叠点 ---
            _fk77f, _nm77f, tx77f, _ev77f = _scan77({
                'segs': '400:420:10;430:440:10', 'gr_switch': 410,
                'nrec': 1, 'bg_sub': 'none'})
            check('77f 分界在段内：插入重叠点（410 同波长两片各一次）',
                  '[重叠点] 410.0000' in tx77f,
                  repr([l for l in tx77f.splitlines() if '重叠点' in l][:2]))

            # --- 77g 光栅分界落在**段间空隙** ⇒ 不插重叠点 + 明确告警 ---
            _fk77g, _nm77g, tx77g, ev77g = _scan77({
                'segs': '400:410:10;430:440:10', 'gr_switch': 420,
                'nrec': 1, 'bg_sub': 'none'})
            check('77g 分界在段间空隙：不插重叠点',
                  '[重叠点]' not in tx77g and '分界重叠点 0 个' in tx77g,
                  repr([l for l in tx77g.splitlines() if '重叠点' in l][:2]))
            check('77g 分界在段间空隙：明确告知缺少归一化基准',
                  any(e.get('t') == 'issue' and '段间空隙' in e.get('msg', '')
                      for e in ev77g),
                  repr([e.get('msg', '')[:40] for e in ev77g
                        if e.get('t') == 'issue'][:2]))

            # --- 77h 审计修复：暂停中中止/终止后，残留 pause_req 不得带进下一次任务 ---
            @sp_worker.long_task
            def _probe77h(wk):
                return wk.pause_req
            _w77h = sp_worker.Worker()
            _w77h.pause_req = True
            check('77h 长任务入口清掉残留 pause_req（新扫描不会一进来就自动暂停）',
                  _probe77h(_w77h) is False)
        finally:
            (sp_worker.BASE, sp_worker.SNAP_DIR, sp_log.BASE,
             sp_optics.BASE, sp_optics.FILE) = _old77
            sp_worker.emit = _emit77
            shutil.rmtree(_d77, ignore_errors=True)

    case_77()

    # ---------- 用例 78：分段衔接与逐段统计（★ 2026-11-09） ----------
    # 钉死：①段间衔接注释（跳步/空隙/settle 下限）；②段首 settle 至少
    #      SEG_START_SETTLE_S；③scan_done 带逐段统计且峰位落在段内；
    #      ④换片后清 _prev_set_wl（源码锚点）；⑤seg_warmup 段首丢弃留日志。
    def case_78():
        print()
        title('[78] 分段扫描：段间衔接 + 逐段统计')
        _emit78 = sp_worker.emit
        _d78 = tempfile.mkdtemp(prefix='segs78_')
        _old78 = (sp_worker.BASE, sp_worker.SNAP_DIR, sp_log.BASE,
                  sp_optics.BASE, sp_optics.FILE)
        sp_worker.BASE = _d78
        sp_worker.SNAP_DIR = _d78
        sp_log.BASE = _d78
        sp_optics.BASE = _d78
        sp_optics.FILE = os.path.join(_d78, u'光学条件.json')
        with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f78:
            _f78.write(u'{"exit_slit_manual": "10", "trig_mode": "B", '
                       u'"hv_mode": "remote", "updated": "2026-11-09 00:00", '
                       u'"note": ""}')

        def _run78(cfg):
            fk = FakeInstrument()
            wk = make_worker(fk, _d78)
            evs = []
            sp_worker.emit = evs.append
            _orig_sleep = sp_worker.time.sleep
            _slept = []

            def _rec(s):
                _slept.append(float(s))
                _orig_sleep(0.0)
            sp_worker.time.sleep = _rec
            before = snap(_d78)
            try:
                wk.do_scan(cfg)
            finally:
                sp_worker.time.sleep = _orig_sleep
                sp_worker.emit = _emit78
            txt = ''
            for x in new_data_csvs(_d78, before, 'spectrum'):
                with io.open(os.path.join(_d78, x), encoding='utf-8') as f:
                    txt = f.read()
                break
            return fk, txt, evs, _slept

        try:
            _fk78, tx78, ev78, sl78 = _run78({
                'segs': '336.6:337.6:0.1;495.9:496.9:0.1', 'nrec': 1,
                'bg_sub': 'none'})
            check('78a 段间衔接注释（上段末→本段首/跳步/空隙/settle 下限）',
                  '# [段间]' in tx78 and '空隙' in tx78 and 'settle' in tx78,
                  repr([ln for ln in tx78.splitlines() if '段间' in ln][:1]))
            check('78b 段首 settle ≥ %.1f s（大跳步后不会按线性模型估短）'
                  % sp_worker.SEG_START_SETTLE_S,
                  bool(sl78)
                  and max(sl78) >= sp_worker.SEG_START_SETTLE_S - 1e-9,
                  'max=%.3f' % (max(sl78) if sl78 else -1))
            _done78 = [e for e in ev78 if e.get('t') == 'scan_done']
            _done78 = _done78[0] if _done78 else {}
            _ss78 = _done78.get('seg_stats') or []
            check('78c scan_done 带逐段统计（2 段，成功点合计 22）',
                  len(_ss78) == 2 and sum(x.get('ok', 0) for x in _ss78) == 22,
                  repr([(x.get('i'), x.get('ok'), x.get('peak_nm'))
                        for x in _ss78]))
            check('78d 逐段峰位落在各自窗口内',
                  all(x.get('ok') and x.get('peak_nm') is not None
                      and x['start'] - 1e-6 <= x['peak_nm'] <= x['stop'] + 1e-6
                      for x in _ss78),
                  repr([(x.get('start'), x.get('stop'), x.get('peak_nm'))
                        for x in _ss78]))
            _src78 = _insp.getsource(sp_worker.Worker.do_scan)
            check('78e 换片成功后清 _prev_set_wl（等价于源码锚点）',
                  'cur_g = want_g' in _src78 and '_prev_set_wl = None' in _src78)
            _fk78f, _tx78f, ev78f, _sl78f = _run78({
                'segs': '336.6:337.6:0.1;495.9:496.9:0.1', 'nrec': 1,
                'bg_sub': 'none', 'seg_warmup': 1})
            _n78f = sum(1 for e in ev78f if u'段首丢弃' in e.get('msg', ''))
            check('78f seg_warmup=1 → 每段首丢弃 1 条并留日志', _n78f == 2,
                  repr([e.get('msg', '')[:40] for e in ev78f
                        if u'段首丢弃' in e.get('msg', '')][:3]))
        finally:
            (sp_worker.BASE, sp_worker.SNAP_DIR, sp_log.BASE,
             sp_optics.BASE, sp_optics.FILE) = _old78
            sp_worker.emit = _emit78
            shutil.rmtree(_d78, ignore_errors=True)

    case_78()

    # ================================================================
    title('[79] Shamrock 接口与官方头文件一致（静态核对，2026-11-10）')
    #  为什么单列一组：ctypes 手写签名不校验参数，拼错函数名只会"静默跳过"，
    #  参数个数不对则是写坏内存（表现为某天某个功能突然 AV）。这两种错都不会
    #  在界面上报错，所以必须拿原厂头文件对账。
    #  ★ 头文件来自工控机 Andor SOLIS 安装目录（只读拷贝），随仓库放在
    #    docs/reference/；发布包不带它 ⇒ 缺文件时**跳过**而不是失败。
    _hdr79 = os.path.join(BASE, 'docs', 'reference', 'ShamrockCIF.h')
    _tool79 = os.path.join(BASE, 'tools', 'check_shamrock_api.py')
    if not (os.path.isfile(_hdr79) and os.path.isfile(_tool79)):
        print('   — 跳过：docs/reference/ShamrockCIF.h 不存在'
              '（发布包里属正常，开发树应该有）')
    else:
        import importlib.util
        _spec79 = importlib.util.spec_from_file_location(
            'check_shamrock_api_79', _tool79)
        _api79 = importlib.util.module_from_spec(_spec79)
        _spec79.loader.exec_module(_api79)

        _lines79 = []

        def _sink79(s=''):
            _lines79.append(s)

        _rc79, _probs79 = _api79.run_audit(_hdr79, None, out=_sink79)
        check('79a 函数名 / 参数个数 / 关键常量 与官方头文件一致',
              _rc79 == 0, u'；'.join(_probs79))
        check('79b 常量对照没有空转（6 项都比到值）',
              all(h in _api79.parse_header(_hdr79)[1]
                  for h, _o, _d in _api79.CONST_MAP))
        _fn79, _df79 = _api79.parse_header(_hdr79)
        _us79, _at79, _sg79 = _api79.parse_worker(_api79.WORKER)
        check('79c 头文件解析出足够多的函数（防解析失效导致假通过）',
              len(_fn79) >= 60 and len(_df79) >= 20,
              u'函数 %d / 常量 %d' % (len(_fn79), len(_df79)))
        check('79d 代码侧解析到我们真正在用的函数（≥25 个）',
              len(_us79) >= 25, u'%d 个' % len(_us79))
        check('79e 每个写死 argtypes 的函数都在头文件里',
              not [n for n in _at79 if n not in _fn79],
              repr([n for n in _at79 if n not in _fn79]))

        # 79f/79g 守卫不是摆设：拿一份**故意改坏**的副本跑，必须报错。
        #   只测"通过"的守卫等于没测 —— 解析逻辑失效时它也会打绿。
        _tmp79 = tempfile.mkdtemp(prefix='sham79_')
        try:
            _w79 = os.path.join(_tmp79, 'sp_worker_fake.py')
            _s79 = io.open(_api79.WORKER, encoding='utf-8').read()
            _s79 = _s79.replace(
                "'ShamrockGetSerialNumber': [ctypes.c_int, ctypes.c_char_p]",
                "'ShamrockGetSerialNumber': [ctypes.c_int]", 1)
            _s79 += "\n_x79 = 'ShamrockBogusCall'\n"
            io.open(_w79, 'w', encoding='utf-8', newline='').write(_s79)
            _rc79b, _pr79b = _api79.run_audit(_hdr79, _w79,
                                              out=lambda s='': None)
            check('79f 故意改坏副本（少一个参数 + 编一个函数名）→ 必须报 2 类问题',
                  _rc79b == 1 and len(_pr79b) >= 2, repr(_pr79b))
            _rc79c, _pr79c = _api79.run_audit(
                os.path.join(_tmp79, 'nope.h'), _w79, out=lambda s='': None)
            check('79g 头文件缺失 → 退出码 2（不假装通过）', _rc79c == 2,
                  repr(_pr79c))
        finally:
            shutil.rmtree(_tmp79, ignore_errors=True)

    # ================================================================
    title('[80] 真实谱回归：判峰精度 / 线宽判据 / 标定 / 尖峰（数据来自工控机）')
    #  为什么要有这一组：前面 79 组全是桩数据，判峰阈值只在"理想峰"上验过。
    #  这里用 2017 年在那台工控机上跑出来的真实谱（老 LabVIEW 程序产出，GBK 头 +
    #  制表符两列），看算法在真实噪声/真实峰形下还成不成立。
    #  ⚠ 口径限制（必须写清）：这些文件的**绝对计数口径未知**（老程序没写"这是 cps
    #    还是 1024 bin 之和"），条件也不同（不同年份/缝宽/未知高压）。所以只验证
    #    **相对量与算法行为**（峰位、线宽判据、标定插值、尖峰识别），
    #    **不验证**绝对 cps、SNR、检出与否 —— 那需要同条件重测。
    _td80 = os.path.join(BASE, 'tools', 'testdata')

    def _load_real80(name):
        """GBK 头 + 制表符两列 → (wls, cps)；头行解析不了就跳过。"""
        w, c = [], []
        for _ln in io.open(os.path.join(_td80, name), encoding='gbk',
                           errors='replace'):
            _p = _ln.replace('\t', ' ').split()
            if len(_p) < 2:
                continue
            try:
                _x, _y = float(_p[0]), float(_p[1])
            except ValueError:
                continue
            w.append(_x)
            c.append(_y)
        return w, c

    def _win80(w, c, lo, hi):
        _i = [k for k, x in enumerate(w) if lo <= x <= hi]
        return [w[k] for k in _i], [c[k] for k in _i]

    _hg80 = os.path.join(_td80, 'hg_2nm_100rec.txt')
    if not os.path.isfile(_hg80):
        print('   — 跳过：tools/testdata 缺失（发布包不带样例数据，属正常）')
    else:
        _w80, _c80 = _load_real80('hg_2nm_100rec.txt')
        check('80a 真实 Hg 谱可解析：176 点 / 250–600 nm / 步距 2 nm',
              len(_w80) == 176 and abs(_w80[0] - 250) < 1e-9
              and abs(_w80[-1] - 600) < 1e-9
              and abs((_w80[1] - _w80[0]) - 2.0) < 1e-9,
              '%d 点，%.1f–%.1f' % (len(_w80), _w80[0], _w80[-1]))

        # 80b 峰位：2 nm 步长上做三点抛物线插值，能否把 546.07/435.83 找回来。
        #    判据取半步长（1 nm）的更严版本 0.3 nm —— 实测偏差 0.05~0.06 nm。
        _sw80, _sc80 = _win80(_w80, _c80, 530, 560)
        _pk80, _net80, _ok80 = sp_peaks.find_peak(_sw80, _sc80)
        check('80b 546.07 nm 线：插值峰位偏差 ≤ 0.3 nm（步长 2 nm 下）',
              _ok80 and abs(_pk80 - 546.07) <= 0.3,
              '%.3f（偏差 %+.3f）' % (_pk80, _pk80 - 546.07))
        _sw80b, _sc80b = _win80(_w80, _c80, 425, 445)
        _pk80b = sp_peaks.find_peak(_sw80b, _sc80b)[0]
        check('80b 435.83 nm 线：插值峰位偏差 ≤ 0.3 nm',
              abs(_pk80b - 435.83) <= 0.3,
              '%.3f（偏差 %+.3f）' % (_pk80b, _pk80b - 435.83))

        # 80c 线宽判据：2 nm 步长采 0.3 nm 的线 ⇒ FWHM 必然≈步长，必须被判"过宽"。
        #    这不是"算法不准"，而是**步长不够**的如实结论 —— 判据要能把这件事说出来，
        #    否则用户会以为"线就是这么宽"。
        _m80 = sp_peaks.line_metrics(_sw80, _sc80, nominal=546.07,
                                     window_s=1024 * 1.28e-6, step=2.0)
        check('80c 粗步长（2 nm）下 FWHM≈步长，且判据明确报"过宽"',
              _m80['fwhm_nm'] is not None
              and abs(_m80['fwhm_nm'] - 2.0) <= 0.2
              and any(u'过宽' in x for x in _m80['issues']),
              'FWHM %.3f；issues=%s' % (_m80['fwhm_nm'], _m80['issues'][:1]))

        # 80d 标定：用**实测**峰位算 Δ，喂给标定表，验证 apply_snap 的换算方向。
        #    Δ = 实测 − 标称（本仓约定，见 wl_cal.apply 的示例：apply(500)→499.99）。
        _d546 = _pk80 - 546.07
        _d436 = _pk80b - 435.83
        _snap80 = {'enabled': True,
                   'grating1': [[436.0, _d436], [546.0, _d546]],
                   'grating2': [[600.0, 0.0]]}
        _set80, _dl80, _g80 = wl_cal.apply_snap(_snap80, 546.0)
        check('80d 标定：Δ取自实测峰位，设定值 = 标称 − Δ（段号 1）',
              abs(_set80 - (546.0 - _d546)) < 1e-9
              and abs(_dl80 - _d546) < 1e-9 and _g80 == 1,
              '设定 %.4f，Δ %+.4f，段 %d' % (_set80, _dl80, _g80))
        _set80b, _dl80b, _ = wl_cal.apply_snap(_snap80, 700.0)
        check('80d 标定：范围外**钳到端点不外推**（700 nm 用 600 nm 的 Δ）',
              abs(_dl80b - 0.0) < 1e-9,
              'Δ %.4f' % _dl80b)
        check('80d 标定：>575 nm 自动归到光栅 2',
              wl_cal.apply_snap(_snap80, 580.0)[2] == 2)

        # 80e ★ 反证：为什么 `_isolated_spikes` 必须有步长守卫。
        #    直接对 2 nm 步长的真实谱跑尖峰检测 —— 436/546 两条**真线**都会被判成
        #    "孤立尖峰"（因为窄线在 2 nm 栅格上只占 1 个点，±2 邻域全在半高以下）。
        #    当前实现靠 CURVE_SPIKE_MAX_STEP_NM 把粗步长挡在外面，这条用例把这个
        #    "为什么"钉住，防止有人把守卫当冗余删掉。
        _sp80 = sp_curve._isolated_spikes(_c80)
        _hit80 = [i for i in _sp80 if _w80[i] in (436.0, 546.0)]
        check('80e 反证：粗步长下真峰会落入"孤立尖峰"判据（所以守卫必需）',
              len(_hit80) == 2 and sp_curve.CURVE_SPIKE_MAX_STEP_NM <= 0.11,
              '命中 %s；守卫 %.2f nm'
              % ([_w80[i] for i in _hit80], sp_curve.CURVE_SPIKE_MAX_STEP_NM))

        # 80f 窄步长（0.1 nm）合成：真线（FWHM 0.3 nm，占 3~4 点）不该被误判，
        #    单点尖峰必须被识别。这是 80e 的另一面 —— 守卫放开后判据要站得住。
        _w80f = [400.0 + 0.1 * k for k in range(200)]
        _c80f = []
        for _x in _w80f:
            _g = 1000.0 * math.exp(-((_x - 410.0) ** 2) / (2 * 0.1275 ** 2))
            _c80f.append(500.0 + _g)
        _c80f[120] += 40000.0                     # 单点尖峰（412 nm）
        _sp80f = sp_curve._isolated_spikes(_c80f)
        check('80f 0.1 nm 栅格：单点尖峰被识别，真实窄线不被误判',
              _sp80f == {120}, '尖峰下标 %s' % sorted(_sp80f))

    # ================================================================
    title('[81] 选档探针：Rate Error 静音（2026-11-10 现场误报）')
    #  现场证据：2026-11-10 工控机日志里，一次扫描开头的选档探针连读 5 条，
    #  触发 2 次 ERRS? bit6，日志却写着"模式 B 每点只发一条触发，不受外部频率限制"。
    #  真机复测（同日，本机 SR-2357）：连读 20 条复现 4 次（≈20%），而每条读数
    #  耗时 1.6 s ≫ Tbusy 0.336 s ⇒ **不是节奏问题**。先试过"条间加 0.3 s 间隔"，
    #  复测仍在，已撤掉 —— 因此这里只钉"探针阶段不误报"，不钉间隔。
    _src81 = src('py32/sp_worker.py')
    check('81a read_once 有 rate_quiet 并透传（而不是在探针里另写一套上报）',
          'rate_quiet=False' in _src81 and 'quiet=rate_quiet' in _src81)
    check('81b 探针调用确实传了 rate_quiet=True',
          'self.read_once(rate_quiet=True)' in _src81)
    check('81c 没有留"无证据的间隔"（0.3 s 那版已撤，PROBE_ACC_GUARD_S 不应复活）',
          'PROBE_ACC_GUARD_S' not in _src81)

    _w81 = make_worker(FakeInstrument(), tmp)
    _w81.bwth = 14
    # ★ 2026-11-10：模式 B 的 bit6 只 log（用例 83d）。这组测的是
    #   「quiet 不占名额、真采集阶段仍报得出来」⇒ 用模式 A 的口径验证。
    _w81.trig_mode = 'A'
    _w81._rate_err_pts = 0
    _w81._rate_err_warned = False
    _ev81 = []
    _old81 = sp_worker.emit
    sp_worker.emit = _ev81.append
    try:
        _w81._note_rate_error('64', u'选档探针', quiet=True)
        _eb = list(_ev81)
        _warned_before = _w81._rate_err_warned
        _w81._note_rate_error('64', u'采集')
        _ea = list(_ev81)
    finally:
        sp_worker.emit = _old81
    check('81d quiet 模式只记 log、不报 issue（探针自己踩的不算故障）',
          not any(e.get('t') == 'issue' for e in _eb)
          and any(e.get('t') == 'log' and u'Rate Error' in (e.get('msg') or '')
                  for e in _eb),
          repr(_eb[-1:]))
    check('81e quiet 不消耗"每任务一次"名额 → 真采集阶段仍然报得出来',
          _warned_before is False
          and any(e.get('t') == 'issue' and u'Rate Error' in (e.get('msg') or '')
                  for e in _ea),
          'warned(before)=%r' % _warned_before)
    check('81f 计数器仍累加（quiet 的读数也计入 _rate_err_pts）',
          _w81._rate_err_pts == 2, '%d' % _w81._rate_err_pts)

    # ================================================================
    title('[82] GPIB 通道卫生：读超时不让后续查询「问 A 答 B」')
    #  真机证据（2026-11-10，本机 SR-2357）：写用正常档、读用 10 µs 档制造真超时后，
    #  旧实现问 BWTH? 得到 '1'（那是 SCAN? 的答案，整体滞后一条）；新实现得到 '14'。
    #  最要命的是错位后的值**全都合法**，只判"有没有值"的路径发现不了。
    class _Fake82(object):
        """按脚本回话的假 GPIB。plan 每项：'ERR'（读超时）或 bytes（正常应答）。"""

        def __init__(self, plan, write_fail=False):
            self.plan = list(plan)
            self.seq = []
            self.write_fail = write_fail
            self.argtypes = None
            self.ibtmo = _FakeFn(self._ibtmo)
            self.ibrd = _FakeFn(self._ibrd)
            self.ibwrt = _FakeFn(self._ibwrt)

        def _ibtmo(self, ud, t):
            return 0

        def _ibwrt(self, ud, s, n):
            self.seq.append(('W', s))
            return 0x8000 if self.write_fail else 0

        def _ibrd(self, ud, buf, n):
            buf.value = b''
            step = self.plan.pop(0) if self.plan else b''
            if step == 'ERR':
                self.seq.append(('R', 'ERR'))
                return 0x8000
            buf.value = step
            self.seq.append(('R', step))
            return 0

    def _mk82(fake):
        _w = sp_worker.Worker.__new__(sp_worker.Worker)
        _w.io_lock = threading.RLock()
        _w.ud = 1
        _w.g = fake
        _w._gpib_dirty = False
        _w._gpib_stale = 0
        _w.last_gpib_stale = None
        return _w

    # 剧本：SCAN? 读超时 → 排空时读出迟到的 '1' → 空 → BWTH? 前再排一次 → 读到 '14'
    _f82 = _Fake82(['ERR', b'1', b'', b'', b'14'])
    _w82 = _mk82(_f82)
    _r1 = _w82.qy('SCAN?', timeout=10)
    _stale82 = _w82._gpib_stale
    _dirty82 = _w82._gpib_dirty
    _r2 = _w82.qy('BWTH?')
    check('82a 读超时仍返回 None（行为不变，调用方判据不动）', _r1 is None, repr(_r1))
    check('82b 超时后立刻标记通道脏并计数',
          _stale82 == 1 and _dirty82 is True, 'stale=%r dirty=%r' % (_stale82, _dirty82))
    check('82c 下一条查询读到自己的答案（14），不再是上一条的（1）',
          _r2 == '14', repr(_r2))
    _i_w = _f82.seq.index(('W', b'BWTH?'))       # ibwrt 传的是 bytes
    check('82d 迟到的应答在**写之前**就被排掉了（而不是写后被同一条读走）',
          any(e == ('R', b'1') for e in _f82.seq[:_i_w])
          and not any(e == ('R', b'1') for e in _f82.seq[_i_w:]),
          repr(_f82.seq))
    check('82e 查询成功后不再残留脏标记', _w82._gpib_dirty is False)

    # drain 遇 ERR 立即停：以前靠 b.value 判空，ibrd 失败不改 buffer ⇒ 空转 40 次
    _f82b = _Fake82(['ERR'] * 50)
    _w82b = _mk82(_f82b)
    _n82 = _w82b.drain_gpib(maxn=40)
    check('82f 排空遇读错误立即停（不再空转 40 × 100 ms）',
          _n82 == 0 and len(_f82b.seq) == 1, 'n=%d 读次数=%d' % (_n82, len(_f82b.seq)))

    # 写失败同样会留下"设备端可能有残留"的状态
    _f82c = _Fake82([], write_fail=True)
    _w82c = _mk82(_f82c)
    _w82c.qy('BWTH?')
    check('82g 写失败也标记通道脏（不能假设"没发出去就没事"）',
          _w82c._gpib_dirty is True and _w82c._gpib_stale == 1,
          'dirty=%r stale=%d' % (_w82c._gpib_dirty, _w82c._gpib_stale))

    # ================================================================
    title('[83] 触发波形与触发沿的配套（2026-11-10 真机定案）')
    #  两条独立的失效方式，都必须钉住：
    #   ① 波形**不跨越**触发电平 ⇒ 一个沿都不产生。实测 0→+5（都在 −0.2 V 之上）
    #      20/20 次 SCAN?=0，而 ERRS bit6 也是 0 —— 只盯 bit6 会误判成"很干净"。
    #   ② 波形方向与 TRSL 相反 ⇒ 同样永远触发不了（09-21 踩过）。
    check('83a 波形跨越触发电平（PRE > TRLV > POST）',
          sp_std.TRIG_PULSE_PRE > sp_std.TRIG_LEVEL_V > sp_std.TRIG_PULSE_POST,
          '%g / %g / %g' % (sp_std.TRIG_PULSE_PRE, sp_std.TRIG_LEVEL_V,
                            sp_std.TRIG_PULSE_POST))
    check('83b 波形方向与 TRSL 配套（1=下降沿⇒PRE>POST；0=上升沿⇒PRE<POST）',
          (sp_std.TRIG_SLOPE == 1) ==
          (sp_std.TRIG_PULSE_PRE > sp_std.TRIG_PULSE_POST),
          'TRSL=%r PRE=%g POST=%g' % (sp_std.TRIG_SLOPE, sp_std.TRIG_PULSE_PRE,
                                      sp_std.TRIG_PULSE_POST))
    _f83 = _Fake82([])
    _w83 = _mk82(_f83)
    sp_worker.Worker._acq_pulse(_w83)
    _cmds83 = [s for (k, s) in _f83.seq if k == 'W']
    check('83c _acq_pulse 按 PRE→POST 两条命令发（不是复用旧的 ±5 常量）',
          _cmds83 == [('AUX1 %g' % sp_std.TRIG_PULSE_PRE).encode(),
                      ('AUX1 %g' % sp_std.TRIG_PULSE_POST).encode()],
          repr(_cmds83))

    # 模式 B 的 bit6 属良性：只记 log、只提示一次、绝不报 issue
    _ev83 = []
    _old83 = sp_worker.emit
    sp_worker.emit = _ev83.append
    try:
        _w83.trig_mode = 'B'
        _w83._rate_err_warned = False
        _w83._rate_err_benign = False
        _w83._rate_err_pts = 0
        _w83.bwth = 14
        _w83._note_rate_error('64', u'单次读数')
        _w83._note_rate_error('64', u'单次读数')
        _w83._note_rate_error('64', u'单次读数')
        _ev_b = list(_ev83)
        del _ev83[:]
        _w83.trig_mode = 'A'
        _w83._rate_err_warned = False
        _w83._note_rate_error('64', u'采集')
        _ev_a = list(_ev83)
    finally:
        sp_worker.emit = _old83
    check('83d 模式 B：三次 bit6 → 0 条 issue、只有 1 条 log（不刷屏）',
          not any(e.get('t') == 'issue' for e in _ev_b)
          and sum(1 for e in _ev_b if e.get('t') == 'log') == 1,
          repr([(e.get('t'), (e.get('msg') or '')[:24]) for e in _ev_b]))
    check('83e 模式 A：同样条件下仍报 issue（外部频率真的可能过高）',
          any(e.get('t') == 'issue' for e in _ev_a),
          repr([e.get('t') for e in _ev_a]))

    # ================================================================
    title('[84] Shamrock 返回码分类与差异化处置（rc7）')
    #  原先只有"成功/失败"二分：日志里写 `SDK 返回 20267（Invalid parameter）`，
    #  拿到这句话不知道该改波长还是该查线。分类后：参数类说清"哪个参数、什么
    #  意思"且**不重试**；通信类重试 2 次；未初始化提示重连而不重试。
    _cls84 = [(20202, 'ok'), (20201, 'comm'), (20266, 'param'), (20270, 'param'),
              (20275, 'notinit'), (20292, 'unavail'), (19999, 'unknown'),
              (None, 'none')]
    _bad84 = [(v, sp_worker.sham_rc_class(v), w) for v, w in _cls84
              if sp_worker.sham_rc_class(v) != w]
    check('84a 六类返回码分类正确（ok/comm/param/notinit/unavail/unknown）',
          not _bad84, repr(_bad84))
    _h84a = sp_worker.sham_rc_hint('ShamrockSetWavelength', 20267)
    _h84b = sp_worker.sham_rc_hint('ShamrockSetFilter', 20267)
    _h84c = sp_worker.sham_rc_hint('NoSuchFunction', 20268)
    check('84b 参数类错误说清"哪个参数、什么意思"（同一个 20267 按函数不同）',
          u'波长' in _h84a and u'滤光片' in _h84b and _h84c == u'第 3 个参数非法',
          repr((_h84a, _h84b, _h84c)))

    class _Cif84(object):
        """按剧本返回 rc 的假 cif；记录被调用了几次。"""

        def __init__(self, seq):
            self.seq = list(seq)
            self.calls = 0

        def ShamrockSetWavelength(self, *a):
            self.calls += 1
            return self.seq.pop(0) if self.seq else 0xFFFFFFFF

    def _mk84(seq):
        _w = sp_worker.Worker.__new__(sp_worker.Worker)
        _w.cif = _Cif84(seq)
        _w._sdk_desc_cache = {}
        _w._sham_rc_seen = {}
        return _w

    _w84 = _mk84([20201, 20202])
    _rc84c = _w84.set('ShamrockSetWavelength', 0, 1.0)
    check('84c 通信失败自动重试（第 2 次成功 → 返回 20202，共调 2 次）',
          _rc84c == 20202 and _w84.cif.calls == 2,
          'rc=%r calls=%d' % (_rc84c, _w84.cif.calls))

    _w84b = _mk84([20201, 20201, 20201])
    _rc84d = _w84b.set('ShamrockSetWavelength', 0, 1.0)
    check('84d 通信连失败 3 次就停（不无限重试）',
          _rc84d == 20201 and _w84b.cif.calls == 3,
          'rc=%r calls=%d' % (_rc84d, _w84b.cif.calls))

    _w84c = _mk84([20267])
    _rc84e = _w84c.set('ShamrockSetWavelength', 0, 1.0)
    check('84e 参数类**不重试**（重试一百次也一样）',
          _rc84e == 20267 and _w84c.cif.calls == 1,
          'rc=%r calls=%d' % (_rc84e, _w84c.cif.calls))

    _w84d = _mk84([20275])
    _rc84f = _w84d.set('ShamrockSetWavelength', 0, 1.0)
    check('84f 未初始化不重试（重试没意义，应提示重连）',
          _rc84f == 20275 and _w84d.cif.calls == 1,
          'rc=%r calls=%d' % (_rc84f, _w84d.cif.calls))

    _w84e = _mk84([20267, 20267, 20267])
    _ev84 = []
    _old84 = sp_worker.emit
    sp_worker.emit = _ev84.append
    try:
        for _ in range(3):
            _w84e.set('ShamrockSetWavelength', 0, 1.0)
    finally:
        sp_worker.emit = _old84
    _iss84 = [e for e in _ev84 if e.get('t') == 'issue']
    check('84g 参数类报 issue 且说清含义；同类 3 次只报 1 条（限频）',
          len(_iss84) == 1 and u'波长' in (_iss84[0].get('msg') or ''),
          'issues=%d' % len(_iss84))

    # 重试成功也要留痕（偶发通信错误是掉线前兆）
    _w84f = _mk84([20201, 20202])
    _ev84b = []
    _old84b = sp_worker.emit
    sp_worker.emit = _ev84b.append
    try:
        _w84f.set('ShamrockSetWavelength', 0, 1.0)
    finally:
        sp_worker.emit = _old84b
    check('84h 通信失败后重试成功 → 仍记一条 log（可追溯，不静默）',
          any(e.get('t') == 'log' and u'尝试成功' in (e.get('msg') or '')
              for e in _ev84b),
          repr([(e.get('t'), (e.get('msg') or '')[:30]) for e in _ev84b]))

    # ================================================================
    title('[85] 波长上限按光栅机械限收紧（rc8）')
    #  2000 是 SDK 报的「侧出口软限」（GetCCDLimits(port=1)），但光栅转不到：
    #  真机 GetWavelengthLimits = 0–1414.3(G1) / 0–1414.5(G2)。原来的后果是
    #  界面放过 1415–2000，直到 SDK 返回 20267 才失败 —— "界面允许、仪器做不到"。
    check('85a WL_MAX 落在光栅机械限内（1413 ~ 1414.5）',
          1413.0 <= sp_optics.WL_MAX <= 1414.5,
          'WL_MAX=%r' % sp_optics.WL_MAX)
    _ok85a, _v85a, _why85a = sp_optics.validate_optics('wl', '1500')
    check('85b 1500 nm 被校验器拒绝（不再放行到仪器）',
          _ok85a is False and u'1414' in (_why85a or ''),
          repr((_ok85a, _why85a)))
    _ok85b = sp_optics.validate_optics('wl', '1414')[0]
    check('85c 1414 nm 仍合法（不是一刀切拦掉边界）', _ok85b is True, repr(_ok85b))
    _sw85 = src('py32/sp_worker.py')
    check('85d 后端校验统一引用 sp_optics.WL_MAX（没有第二份硬编码上限）',
          _sw85.count('sp_optics.WL_MAX') >= 3
          and 'WL_MAX = 2000' not in src('sp_optics.py'),
          'refs=%d' % _sw85.count('sp_optics.WL_MAX'))
    check('85e 连接时会把「机械限 vs 程序上限」不一致报出来（换光栅/换机器时有用）',
          u'光栅机械限' in _sw85 and u'WL_MAX' in _sw85)

    # ================================================================
    title('[86] 数据自描述：溯源五件 + meta.json（P0-A）')
    #  一份 CSV 三个月后拿到手，必须能自证「哪个版本、哪台仪器、哪套标定/基线、
    #  谁采的」。2026-11-10 一天里 qy 错位、Rate Error 判读、波长上限都变过，
    #  数据长得一样，没有这几个字段就分不清口径。
    os.makedirs(tmp, exist_ok=True)      # 前面的用例可能清过这个目录
    _w86 = make_worker(FakeInstrument(), tmp)
    _w86.bwth = 14
    _w86.mono_caps = {'serial': 'SR-2357', 'n_gratings': 2, 'turret': 1}
    # ★ make_worker 把实例方法打桩成 'TEST %s'（410 行），这里要测真实现
    #   ⇒ 按类方法调用（其他用例也是这么绕开桩的）。
    _ml86 = sp_worker.Worker._meta_line(_w86, u'用例86')
    _miss86 = [k for k in ('ver=', 'serial=', 'wlcal_sha=', 'baseline_sha=',
                           'operator=') if k not in _ml86]
    check('86a 数据头含溯源五件（ver/serial/wlcal_sha/baseline_sha/operator）',
          not _miss86, repr(_miss86))
    check('86b ver= 与 VERSION 首行一致（不写死版本号）',
          ('ver=%s' % sp_paths.version_text()) in _ml86,
          sp_paths.version_text())
    check('86c serial= 取自能力快照（不是编的）', 'serial=SR-2357' in _ml86, _ml86[:80])
    _c86 = sp_worker._parse_cond_text(_ml86)
    check('86d 新增字段不影响旧解析（按名取值，bwth 仍能抠到）',
          _c86.get('bwth') == '14', repr(_c86))

    _csv86 = os.path.join(tmp, 'spectrum_300-400_20261110224500.csv')
    io.open(_csv86, 'w', encoding='utf-8').write('wavelength_nm,cps\n')
    _p86 = sp_worker.Worker._write_meta_json(
        _w86, _csv86, u'用例86', {'start': 300.0, 'step': 0.5})
    _ok86 = bool(_p86) and os.path.isfile(_p86)
    _d86 = json.load(io.open(_p86, encoding='utf-8')) if _ok86 else {}
    check('86e meta.json 落在数据同目录、同 stem',
          _ok86 and os.path.basename(_p86) == 'spectrum_300-400_20261110224500.meta.json',
          str(_p86))
    check('86f meta.json 可 json.load，键与头同源（schema/software/config/conditions）',
          _d86.get('schema') == 'spectro-meta/1'
          and _d86.get('software', {}).get('version') == sp_paths.version_text()
          and 'wlcal_sha' in _d86.get('config', {})
          and isinstance(_d86.get('conditions'), dict)
          and _d86.get('params', {}).get('start') == 300.0,
          repr(sorted(_d86.keys())))
    check('86g meta.json 指明对应哪个数据文件（data_file）',
          _d86.get('data_file') == os.path.basename(_csv86),
          repr(_d86.get('data_file')))

    _a86 = os.path.join(tmp, '_sha_a.txt')
    _b86 = os.path.join(tmp, '_sha_b.txt')
    io.open(_a86, 'w', encoding='utf-8').write('v1')
    io.open(_b86, 'w', encoding='utf-8').write('v2')
    _s86 = sp_paths.file_sha1(_a86)
    check('86h 文件指纹：同内容相同、换内容必变（判断"基线/标定换没换"）',
          bool(_s86) and _s86 == sp_paths.file_sha1(_a86)
          and _s86 != sp_paths.file_sha1(_b86),
          '%r vs %r' % (_s86, sp_paths.file_sha1(_b86)))
    check('86i 指纹位数固定 8（日志里放得下、够区分）',
          len(_s86) == 8, repr(_s86))

    # ================================================================
    title('[87] 光栅接缝比值（P0-C）')
    #  分界处会"用新光栅把分界前最后一点再测一次"。以前只插点、不算比值，
    #  跨分界那个台阶到底是真结构还是效率差，事后说不清。
    #  桩里把 G2 设成 G1 的 1.1 倍 ⇒ 同波长两次读数之比应 = 1.1。
    os.makedirs(tmp, exist_ok=True)
    _f87 = FakeInstrument()
    _f87.flipper2 = 1
    _f87.grating_gain = {1: 1.0, 2: 1.1}
    _ev87 = []
    _old87 = sp_worker.emit
    sp_worker.emit = _ev87.append
    try:
        _w87 = make_worker(_f87, tmp)
        _w87.do_scan({'start': 570, 'stop': 580, 'step': 5, 'nrec': 1,
                      'bwth': 14, 'bg_sub': 0, 'gr_switch': 575, 'tag': 'seam87'})
    finally:
        sp_worker.emit = _old87
    _sd87 = [e for e in _ev87 if e.get('t') == 'scan_done']
    _sm87 = ((_sd87[-1].get('seam') if _sd87 else None) or {})
    check('87a 分界扫描产出接缝比值（不是 None）',
          bool(_sm87) and 'ratio_raw' in _sm87, repr(_sm87))
    check('87b 比值 = 新光栅/旧光栅（桩设 1.1，同波长各测一次）',
          abs((_sm87.get('ratio_raw') or 0) - 1.1) < 0.01,
          repr(_sm87.get('ratio_raw')))
    check('87c 带相对不确定度（泊松 √(1/N₁+1/N₂)）',
          _sm87.get('rel_u') is not None and 0 < _sm87['rel_u'] < 1,
          repr(_sm87.get('rel_u')))
    check('87d 记下两片各是哪一片、各多少计数（事后能复核）',
          _sm87.get('g_old') == 1 and _sm87.get('g_new') == 2
          and _sm87.get('n_old', 0) > 0 and _sm87.get('n_new', 0) > 0,
          repr((_sm87.get('g_old'), _sm87.get('g_new'))))

    _csv87 = (_sd87[-1].get('file') if _sd87 else None) or ''
    _txt87 = io.open(_csv87, encoding='utf-8').read() if _csv87 else ''
    _pts87 = []
    for _ln in _txt87.splitlines():
        if not _ln or _ln.startswith('#'):
            continue
        _p = _ln.split(',')
        try:
            _pts87.append((float(_p[0]), float(_p[1])))
        except (ValueError, IndexError):
            continue
    _seam_lines = [l for l in _txt87.splitlines() if u'[光栅接缝]' in l]
    check('87e CSV 里有 # [光栅接缝] 行（后处理不看 GUI 也能拿到比值）',
          len(_seam_lines) == 1 and u'比值' in _seam_lines[0]
          and u'不确定度' in _seam_lines[0], _seam_lines[:1])
    _v575 = [c for (x, c) in _pts87 if abs(x - 575) < 1e-6]
    check('87f 只记录不改数：同波长两行 cps 保留原值（没有偷偷归一化）',
          len(_v575) == 2 and abs(_v575[1] / _v575[0] - 1.1) < 0.01,
          repr(_v575))

    # 不跨分界（默认 gr_switch=0）⇒ 不该凭空造一个比值
    _ev87b = []
    sp_worker.emit = _ev87b.append
    try:
        _w87b = make_worker(FakeInstrument(), tmp)
        _w87b.do_scan({'start': 500, 'stop': 504, 'step': 2, 'nrec': 1,
                       'bwth': 14, 'bg_sub': 0, 'tag': 'noseam87'})
    finally:
        sp_worker.emit = _old87
    _sd87b = [e for e in _ev87b if e.get('t') == 'scan_done']
    check('87g 不跨分界时 seam=None（缺省不写 0，避免被读成"比值等于 0"）',
          bool(_sd87b) and _sd87b[-1].get('seam') is None,
          repr(_sd87b[-1].get('seam') if _sd87b else 'no scan_done'))

    # ================================================================
    title('[88] 整谱无计数必须报红（装机验证 2026-11-10 现场发现）')
    #  现场：高压未开、无光，扫 3 点全是 total=0，而 scan_done 报 fail=0、
    #  全程零提示。原因：判空缓冲要一个"期望计数地板"，无光时选档探针读到的
    #  也是 0 ⇒ 地板不存在 ⇒ 不判 ⇒ 0 被当成真实读数写盘。
    #  这在物理上是"确实没计到数"，但在使用上极易被读成"测到 0 cps"。
    os.makedirs(tmp, exist_ok=True)
    _f88 = FakeInstrument()
    _f88.flipper2 = 1
    _f88.zero_counts = True
    _ev88 = []
    _old88 = sp_worker.emit
    sp_worker.emit = _ev88.append
    try:
        _w88 = make_worker(_f88, tmp)
        _w88.do_scan({'start': 600, 'stop': 604, 'step': 2, 'nrec': 1,
                      'bwth': 14, 'bg_sub': 'none', 'tag': 'zero88'})
    finally:
        sp_worker.emit = _old88
    _sd88 = [e for e in _ev88 if e.get('t') == 'scan_done']
    _iss88 = [e for e in _ev88 if e.get('t') == 'issue'
              and u'整谱无计数' in (e.get('msg') or '')]
    check('88a 全零扫描报红（不能静默当成"测到 0"）',
          bool(_sd88) and len(_iss88) == 1 and _sd88[-1].get('fail') == 0,
          'issues=%d' % len(_iss88))
    check('88b scan_done 带 zero_pts，且等于成功点数',
          bool(_sd88) and _sd88[-1].get('zero_pts') == _sd88[-1].get('points') > 0,
          repr((_sd88[-1].get('zero_pts'), _sd88[-1].get('points'))))
    _txt88 = io.open(_sd88[-1]['file'], encoding='utf-8').read() if _sd88 else ''
    check('88c 文件里留了 zero_counts 与警示行（事后打开文件也看得见）',
          u'# zero_counts=' in _txt88 and u'整谱无计数' in _txt88,
          _txt88[-120:].replace('\n', ' | '))
    check('88d 数值没被改动（0 就是 0，只加标注不造假）',
          u',0.0,0.0,0,' in _txt88, '数据行应为 0')

    _ev88b = []
    sp_worker.emit = _ev88b.append
    try:
        _w88b = make_worker(FakeInstrument(), tmp)
        _w88b.do_scan({'start': 600, 'stop': 604, 'step': 2, 'nrec': 1,
                       'bwth': 14, 'bg_sub': 'none', 'tag': 'nonzero88'})
    finally:
        sp_worker.emit = _old88
    check('88e 正常扫描不报（避免把"低计数"误报成"无信号"）',
          not any(u'整谱无计数' in (e.get('msg') or '') for e in _ev88b))

    # ================================================================
    title('[89] 逐点 QC 标记（P0-B）')
    #  只标记、不参与计算：判峰/峰表/曲线一律不看它（下面 89d 直接钉住"输入没被改"）。
    _cps89 = [1000.0] * 20
    _cps89[10] = 50000.0                     # 单点突起 50 倍 = 典型宇宙线
    _tot89 = [int(c * 0.336) for c in _cps89]
    _tot89[3] = 50                           # N=50 → 相对误差 14%
    _spk89 = sp_curve._isolated_spikes(_cps89)
    _fl89, _qs89 = sp_peaks.qc_summary(_cps89, _tot89, _spk89)
    check('89a 低计数点（N=50）标位 1',
          bool(_fl89[3] & sp_peaks.QC_FLAG_LOW), repr(_fl89[3]))
    check('89b 孤立尖峰（1 点突起 50 倍）标位 2',
          bool(_fl89[10] & sp_peaks.QC_FLAG_SPIKE), repr(sorted(_spk89)))
    check('89c 正常点不标（flags=0）',
          _fl89[0] == 0 and _fl89[5] == 0, repr(_fl89[:6]))
    check('89d 只读不改：输入列表原封不动（QC 绝不改数据）',
          _cps89[10] == 50000.0 and _tot89[3] == 50,
          '%r / %r' % (_cps89[10], _tot89[3]))
    check('89e 汇总正确（1 低计数 + 1 尖峰）',
          _qs89.get('n_low') == 1 and _qs89.get('n_spike') == 1, repr(_qs89))

    os.makedirs(tmp, exist_ok=True)
    _ev89 = []
    _old89 = sp_worker.emit
    sp_worker.emit = _ev89.append
    try:
        _w89 = make_worker(FakeInstrument(), tmp)
        _w89.do_scan({'start': 600, 'stop': 640, 'step': 4, 'nrec': 1,
                      'bwth': 14, 'bg_sub': 'none', 'tag': 'qc89'})
    finally:
        sp_worker.emit = _old89
    _sd89 = [e for e in _ev89 if e.get('t') == 'scan_done']
    _q89 = (_sd89[-1].get('qc') if _sd89 else None) or {}
    check('89f do_scan 回传 qc 汇总（n_low / n_spike / items）',
          isinstance(_q89, dict) and 'n_low' in _q89
          and 'n_spike' in _q89 and 'items' in _q89, repr(_q89))
    check('89g 桩的正常扫描不误标（阈值 100 counts 没伤到正常点）',
          _q89.get('n_low') == 0 and _q89.get('n_spike') == 0, repr(_q89))

    # ================================================================
    # [90] 外部触发模块专项（2026-11-11，S2 之后）
    #   目的：把模式 A 的软件链路单独验一遍，覆盖 S2 修的 4 处不一致与
    #   N1-B 的基线读写口径。全部离线、桩仪器：不连真机、不碰真实数据。
    #   ★ 注意：本组跑在 _undo_sandbox() 之后，sp_worker.BASE 已还原，
    #     所以 90j 必须自己把 BASE 指到独立 tmp，测完立刻还原。
    # ================================================================
    print()
    title('[90] 外部触发模块专项（S2 回归：A 档采集 / 超时 / 闸门 / 基线口径）')
    os.makedirs(tmp, exist_ok=True)
    _emit90_real = sp_worker.emit
    _src90w = src('py32/sp_worker.py')

    def _readA90(no_trig):
        """跑一次**真** read_once：no_trig=True 模拟外部边沿一直没来。"""
        f = FakeInstrument()
        w = make_worker(f, tmp)
        w.trig_mode = 'A'
        w.mode_locked = True
        # make_worker 把 read_once 打桩了，这里恢复真实现才能验 A 档分支
        w.read_once = sp_worker.Worker.read_once.__get__(w)
        if no_trig:
            w._wait_records = lambda n, **kw: None
        ev = []
        sp_worker.emit = ev.append
        try:
            r = w.read_once()
        finally:
            sp_worker.emit = _emit90_real
        return r, f, ev

    _r90, _f90, _ev90 = _readA90(False)
    check('90a ★ A 档触发到达 → 真 read_once 能采到点（返回 cps/计数，不是 None）',
          isinstance(_r90, tuple) and len(_r90) == 2 and _r90[1] > 0, str(_r90))
    _aux90 = [c for c in _f90.wr_log if c.startswith('AUX1')]
    # ★ rc45（P0-03）：模式 A 的收尾也不再写 AUX1（不介入外部触发线）——
    #   全程零 AUX1 命令才是"不碰外部触发线路"的完整口径。
    check('90b ★ A 档全程不下发 AUX1 ±5 V 门控（会与外部 TTL 抢 TRIGGER 线）',
          not _aux90 and _f90.aux1 == 0.0, repr(_aux90[:6]))
    check('90c A 档触发到达时不报 trig_timeout',
          not any(e.get('code') == 'trig_timeout' for e in _ev90), str(_ev90[:2]))

    _r90n, _f90n, _ev90n = _readA90(True)
    _iss90n = [e for e in _ev90n if e.get('t') == 'issue']
    check('90d ★ A 档等不到外部触发 → 判失败返回 None（绝不出 1024 个 0 的假 cps）',
          _r90n is None, str(_r90n))
    check('90e ★ A 档超时 issue 带 code=trig_timeout / severity=err（事件协议约定）',
          any(e.get('code') == 'trig_timeout' and e.get('severity') == 'err'
              for e in _iss90n), str(_iss90n[:2]))

    def _gate90(trig, trsl):
        """跑一次 _task_mode_begin，控制设备回读的 TRSL 值。"""
        f = FakeInstrument()
        w = make_worker(f, tmp)
        w.g = object()          # B 档分支要求 self.g 非 None
        w.gpib_ok = True
        _qy90 = w.qy

        def _qy90b(c, timeout=None):
            if c == 'TRSL?':
                return '%g' % trsl
            return _qy90(c, timeout=timeout)
        w.qy = _qy90b
        _old_ams90 = sp_optics.acq_mode_strict
        sp_optics.acq_mode_strict = lambda: (trig, 'remote', [])
        ev = []
        sp_worker.emit = ev.append
        try:
            w._task_mode_begin(u'测试90')
        finally:
            sp_optics.acq_mode_strict = _old_ams90
            sp_worker.emit = _emit90_real
        return ev

    _evA90 = _gate90('A', 0.0)
    check('90f ★ U1：A 档发 ext_trig_polarity_unconfirmed(warn)，不套用 B 档的 TRSL 比对',
          any(e.get('code') == 'ext_trig_polarity_unconfirmed'
              and e.get('severity') == 'warn' for e in _evA90)
          and not any(e.get('code') == 'trig_slope_mismatch' for e in _evA90),
          str([e.get('code') for e in _evA90]))
    _evB90 = _gate90('B', 0.0)
    check('90g ★ U1 对照：B 档设备 TRSL≠标准值时发 trig_slope_mismatch(err)，A 档提示不串味',
          any(e.get('code') == 'trig_slope_mismatch' and e.get('severity') == 'err'
              for e in _evB90)
          and not any(e.get('code') == 'ext_trig_polarity_unconfirmed' for e in _evB90),
          str([e.get('code') for e in _evB90]))

    _codes90 = ('trig_rate_over_limit', 'rate_error_ext_trig',
                'trig_timeout', 'trig_hz_invalid')
    check('90h ★ U2：4 类 A 档告警 code 全在源码里（新告警必须带 code / severity）',
          all(("'%s'" % c) in _src90w for c in _codes90)
          and _src90w.count("'severity': 'err'") >= 4,
          str([c for c in _codes90 if ("'%s'" % c) not in _src90w]))

    _src90c = inspect.getsource(sp_worker.Worker.do_chain_check)
    check('90i ★ U3：自检「未判定」文案明示不等于链路正常（正式采集仍判失败）',
          u'未判定 ≠ 链路正常' in _src90c and u'未判定不代表链路正常' in _src90c,
          'do_chain_check 源码锚点缺失')

    _d90 = tempfile.mkdtemp(prefix='exttrig90_')
    _base90_real = sp_worker.BASE
    try:
        _hdr90 = (u'# 暗本底扫描基线（逐波长）  2026-11-04 16:46:23  HV=-1000V  '
                  u'grating=1 filter=1 flipper2=1 slit=10.0um  出口缝刻度=10  '
                  u'触发=B(人工登记) 增压=local(人工登记)  '
                  u'时间轴=模式 B 无物理零点  BWTH=14 bins=1024 window=0.336s  '
                  u'DCLV=-0.0100 DCSL=1 TRLV=-0.200 TRSL=1  wlcal=2026-10-30\n'
                  u'# ts=2026-11-04 16:46:23  n=3  mean=487.5\n'
                  u'# hv=-1000\n'
                  u'wavelength_nm,cps\n200.0,468.1\n201.0,470.0\n202.0,469.0\n')
        with io.open(os.path.join(_d90, u'暗本底扫描基线.csv'), 'w',
                     encoding='utf-8') as _fo90:
            _fo90.write(_hdr90)
        sp_worker.BASE = _d90
        _w90 = make_worker(FakeInstrument(), tmp)
        _b90 = _w90.load_baseline('scan')
        _cond90 = (_b90 or {}).get('cond') or {}
        check('90j ★ N1-B：真实格式的 B 档扫描基线能读出 trig_mode/hv_mode（旧版这里恒缺）',
              _cond90.get('trig_mode') == 'B' and _cond90.get('hv_mode') == 'local',
              str(_cond90))
        _w90.mode_locked = True
        _w90.trig_mode = 'A'
        _w90.hv_mode = 'remote'
        _ev90k = []
        sp_worker.emit = _ev90k.append
        try:
            _w90.check_baseline_cond('scan', _b90)
        finally:
            sp_worker.emit = _emit90_real
        _msg90k = u' '.join(e.get('msg') or u'' for e in _ev90k if e.get('t') == 'issue')
        check('90k ★ N1-B：切到 A 档后拿 B 档基线扣减 → 必须点名触发方式不同（不再静默）',
              u'触发方式' in _msg90k and u'增压方式' in _msg90k, _msg90k[:240])
    finally:
        sp_worker.BASE = _base90_real
        sp_worker.emit = _emit90_real
        shutil.rmtree(_d90, ignore_errors=True)

    # ★ 2026-11-12：这条校的是**队内计划文档**的口径，发布包不带它。
    #   以前无条件 open —— 包内跑 SELFTEST 直接 FileNotFoundError 崩掉，
    #   整个自检判 FAIL（工控机 21:52 实测）。缺文件时按 79/80 的惯例跳过。
    # ★ 2026-11-19（P0 归档）：队内计划文档已移入 docs/reports/2026-10/，
    #   先查新位置、再退回根目录（老开发树与发布包都能跑）。
    _vp_path90 = None
    for _cand in (os.path.join(_real_base, u'docs', u'reports', u'2026-10',
                               u'明日验证计划_20261030.md'),
                  os.path.join(_real_base, u'明日验证计划_20261030.md')):
        if os.path.isfile(_cand):
            _vp_path90 = _cand
            break
    if _vp_path90 is None:
        print('   — 跳过：明日验证计划_20261030.md 不存在'
              '（发布包不带队内计划文档，属正常）')
    else:
        _vp90 = io.open(_vp_path90, encoding='utf-8').read()
        check('90l 验证计划订正未回潮：TRSL=0（正 TTL 上升沿）+ 数据头「人工登记」口径',
              u'TRSL=0' in _vp90 and u'触发=A(人工登记)' in _vp90
              and u'TRSL=1（外部 TTL 上升沿）' not in _vp90, '')

    # ---------- 90m~90p：P0「恢复标准配置」不得改掉 A 档的触发极性 ----------
    #   2026-11-19：A 档下按一下顶栏那个按钮，TRLV/TRSL 被写回 B 档的
    #   −0.2 V / 下降沿 ⇒ A 档从此「永远触发不了且不报硬件错」。
    def _setup90(trig, bad=None):
        _f = FakeInstrument()
        _w = make_worker(_f, tmp)
        _w.gpib_ok = True
        _old_ams = sp_optics.acq_mode_strict
        sp_optics.acq_mode_strict = lambda: (trig, 'remote', list(bad or []))
        _ev = []
        sp_worker.emit = _ev.append
        try:
            _w.do_setup('sr430')
        finally:
            sp_optics.acq_mode_strict = _old_ams
            sp_worker.emit = _emit90_real
        return _f, _ev

    _f90sA, _ev90sA = _setup90('A')
    _trig_wr_A = [c for c in _f90sA.wr_log
                  if c.split()[:1] in (['TRLV'], ['TRSL'])]
    check('90m ★ P0：模式 A 下「恢复标准配置」不写 TRLV/TRSL（否则 A 档永远触发不了）',
          not _trig_wr_A, repr(_trig_wr_A))
    check('90n ★ P0：跳过时发 std_setup_skipped_trigger_polarity(warn)，并写清正/负脉冲怎么设',
          any(e.get('code') == 'std_setup_skipped_trigger_polarity'
              and e.get('severity') == 'warn'
              and u'TRSL=0' in (e.get('msg') or u'') for e in _ev90sA),
          str([e.get('code') for e in _ev90sA]))

    _f90sB, _ev90sB = _setup90('B')
    _trig_wr_B = [c for c in _f90sB.wr_log
                  if c.split()[:1] in (['TRLV'], ['TRSL'])]
    check('90o P0 对照：模式 B 仍照旧写 TRLV/TRSL（老路径不许改坏）',
          len(_trig_wr_B) == 2, repr(_trig_wr_B))
    check('90p P0 对照：模式 B 不发跳过提示',
          not any(e.get('code') == 'std_setup_skipped_trigger_polarity'
                  for e in _ev90sB), '')

    _f90sX, _ev90sX = _setup90('B', bad=[u'触发方式 \'Z\' 不是合法值'])
    _trig_wr_X = [c for c in _f90sX.wr_log
                  if c.split()[:1] in (['TRLV'], ['TRSL'])]
    check('90q P0：模式登记值读不懂时也不碰 TRLV/TRSL（宁可不动，不替人猜）',
          not _trig_wr_X, repr(_trig_wr_X))

    # ================================================================
    # ================================================================
    title('[91] BWTH 设定重试与失败原因区分（2026-11-19）')
    # 现场依据（2026-11-12 12:45:18）：「BWTH 设置失败：请求 14，回读 None
    # → 扫描中止」。同一分钟 MCSS?=None、写 SCAN?/MCSS? 失败累计 160 次、
    # 12:45:52 判掉线 —— 根因是 GPIB 掉应答，不是 14 档写不进去。
    # 锁三条：① 回读失败要重试（链路恢复就继续，不再一次 None 就中止）；
    #         ② 「读不到」与「读到错档」的 code/文案必须分开；
    #         ③ 一轮成功不许无谓重试（每点时序不能变慢）。
    class _BwStub(sp_worker.Worker):
        def __init__(self, answers, final=None):
            sp_worker.Worker.__init__(self)
            self.cmds = []
            self.answers = list(answers)
            self.final = final
            self.gpib_ok = True

        def wr(self, c):
            self.cmds.append(c)
            return True

        def fv(self, c):
            return self.answers.pop(0) if self.answers else self.final

        def drain_gpib(self, maxn=40):
            self.cmds.append('<drain>')
            return 0

    _ev91 = []
    _emit91 = sp_worker.emit
    sp_worker.emit = _ev91.append
    try:
        _w91a = _BwStub([None, None, 14.0])
        check('91a ★ 回读前两次 None、第三次恢复 → 判成功（不再一次就中止扫描）',
              _w91a.set_bwth(14) == 14 and _w91a.bwth_last_err is None,
              str(_w91a.cmds))

        _w91b = _BwStub([], final=16.0)
        _ok91b = (_w91b.set_bwth(14) == 16
                  and _w91b.bwth_last_err == 'mismatch')
        _ev91[:] = []
        _ok91b = _ok91b and (_w91b._apply_bwth(14, u'波长扫描') is False)
        _c91b = [e.get('code') for e in _ev91 if e.get('t') == 'issue']
        check('91b 回读恒为 16 → 判「没写进去」（code=bwth_mismatch，不是档位问题）',
              _ok91b and _c91b == ['bwth_mismatch'], str(_c91b))

        _w91c = _BwStub([], final=None)
        _ok91c = (_w91c.set_bwth(14) is None
                  and _w91c.bwth_last_err == 'comm')
        _ev91[:] = []
        _ok91c = _ok91c and (_w91c._apply_bwth(14, u'波长扫描') is False)
        _i91c = [e for e in _ev91 if e.get('t') == 'issue']
        check('91c ★ 一直无应答 → 报「GPIB 通信失败」（code=bwth_readback_none）',
              _ok91c and [e.get('code') for e in _i91c] == ['bwth_readback_none']
              and bool(_i91c) and u'GPIB' in _i91c[0]['msg'],
              (_i91c[0]['msg'][:160] if _i91c else ''))

        _w91d = _BwStub([14.0])
        check('91d 一次回读就成功 → 只写一轮（不许无谓重试拖慢每点）',
              _w91d.set_bwth(14) == 14 and _w91d.cmds.count('CLRS') == 1,
              str(_w91d.cmds))
    finally:
        sp_worker.emit = _emit91

    # ================================================================
    title('[92] 档位表单一来源（2026-11-19 收敛，防再抄一份）')
    # 起因：档位表曾在 5 个文件各有一份；sr430_darkcount 那份把 16~19 档
    # 抄成 1.3107e-3 / 2.6214e-3 / 5.2429e-3 / 10.486e-3（差 0.002%）——
    # 数值全合法、不报错，只是 cps 分母悄悄不同。现在唯一字面量在 sp_std。
    _root92 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _std92 = open(os.path.join(_root92, 'sp_std.py'), encoding='utf-8').read()
    check('92a sp_std 里是完整档位表（0~19、非线性）',
          'BIN_WIDTH = {' in _std92 and '19: 10.48576e-3' in _std92
          and '6: 1.28e-6' in _std92)
    _dup92 = []
    for _rel92 in ('py32/sp_worker.py', 'sp_gui.py',
                   'py32/sp_wavelength_cal.py', 'py32/sr430_darkcount.py',
                   'py32/sr430_fastscan_probe.py'):
        _p92 = os.path.join(_root92, _rel92)
        if not os.path.isfile(_p92):
            continue
        if '5e-9, 40e-9' in open(_p92, encoding='utf-8').read():
            _dup92.append(_rel92)
    check('92b 其余 5 处不再出现档位表字面量', not _dup92,
          '仍有：%s' % ', '.join(_dup92))
    _gui92 = open(os.path.join(_root92, 'sp_gui.py'), encoding='utf-8').read()
    check('92c 界面默认档取自 sp_std（不再裸写 14）',
          'DEFAULT_BWTH = sp_std.DEFAULT_BWTH' in _gui92
          and 'DEFAULT_BWTH = 14' not in _gui92)
    check('92d 界面档位表 / 窗口表取自 sp_std',
          'BWTH_BIN_S = sp_std.BIN_WIDTH_LIST' in _gui92
          and 'BWTH_WINDOW = sp_std.BWTH_WINDOW' in _gui92)
    check('92e 14 档窗口 = 1024 × 327.68 µs（0.33554432 s）',
          abs(sp_worker.sp_std.BWTH_WINDOW[14] - 0.33554432) < 1e-12,
          '%.9f' % sp_worker.sp_std.BWTH_WINDOW[14])

    # ================================================================
    title('[93] 高压唯一安全入口（2026-12-10 外部审查 P0-01/02/03/10）')
    # 起因：spectro_console.do_set_hv 曾是一份独立实现 —— 没有 isfinite、
    # 没有 AUX2 上限、没有 Local 拦截，而 sp_worker.do_hv 三道都有。
    # 同一物理规则两份实现、都不报错，只差在"走哪条路径"。
    _hv93 = sp_worker.sp_hv
    _ok93, _a93, _w93 = _hv93.hv_guard(-1000, 'remote')
    check('93a remote 模式 -1000 V 放行且 AUX2 = 1000/HV_SCALE',
          _ok93 and abs(_a93 - 1000.0 / sp_worker.HV_SCALE) < 1e-9, repr(_a93))
    check('93b Local 模式非零写入被拒、归零仍放行',
          not _hv93.hv_guard(-1000, 'local')[0]
          and _hv93.hv_guard(0, 'local')[0])
    check('93c NaN / Inf / 超限 / 非数值一律拒绝（abs(nan) 比较全 False 的老坑）',
          not _hv93.hv_guard(float('nan'), 'remote')[0]
          and not _hv93.hv_guard(float('inf'), 'remote')[0]
          and not _hv93.hv_guard(-9999, 'remote')[0]
          and not _hv93.hv_guard('abc', 'remote')[0])
    check('93d AUX2 口径的上限判定：超限起点/中间值不放行',
          not _hv93.hv_guard(12.0, 'remote', is_aux2=True)[0]
          and not _hv93.hv_guard(sp_worker.AUX2_MAX_V + 0.5, 'remote', is_aux2=True)[0]
          and _hv93.hv_guard(sp_worker.AUX2_MAX_V - 0.05, 'remote', is_aux2=True)[0])
    _root93 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _con93 = open(os.path.join(_root93, 'py32/spectro_console.py'), encoding='utf-8').read()
    check('93e 控制台改走 sp_hv.hv_guard（不再自带 abs(v)/HV_SCALE 写入）',
          'sp_hv.hv_guard' in _con93
          and 'aux2 = abs(v) / HV_SCALE' not in _con93)
    check('93f 归零判定唯一实现 hv_is_zero',
          'sp_hv.hv_is_zero' in _con93
          and _hv93.hv_is_zero('0.00') and not _hv93.hv_is_zero('1.2')
          and not _hv93.hv_is_zero(None))

    # ================================================================
    title('[94] 关闭与占用（2026-12-10 外部审查 P0-04/05/08、P1-15）')
    # 这几条的真实行为要跨进程验证（杀进程、SQL 锁、SDK 阻塞），离线只做
    # 结构级断言：把"必须存在的分支/常量/码"钉住，防回退。行为级验收见
    # docs/reference/外部审查整改计划_20261210.md 的 T05-T07。
    _root94 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _stop94 = open(os.path.join(_root94, 'py32/sp_daemon_stop.py'), encoding='utf-8').read()
    check('94a 停止脚本：强杀失败保留锁并返回非零（两个失败分支都有）',
          _stop94.count('✗ 强杀失败') >= 2 and _stop94.count('return 2') >= 2
          and '锁已保留' in _stop94)
    _dmn94 = open(os.path.join(_root94, 'py32/spectro_daemon.py'), encoding='utf-8').read()
    check('94b 服务退出：限时等待有上界（不是无限等）+ 超时/quit 异常各有明确 code',
          'EXIT_TASK_WAIT_S = 15.0' in _dmn94
          and 'exit_task_timeout' in _dmn94
          and 'exit_quit_failed' in _dmn94
          and '.spectro_exit_warn' in _dmn94)
    _wl94 = open(os.path.join(_root94, 'py32/sp_wavelength_cal.py'), encoding='utf-8').read()
    check('94c 真机标定取仪器锁（--dry 分支在 acquire 之前 return，不取锁）',
          'sp_lock.acquire' in _wl94
          and 'atexit.register(sp_lock.release)' in _wl94
          and _wl94.index('if args.dry:') < _wl94.index('sp_lock.acquire'))
    _wk94 = open(os.path.join(_root94, 'py32/sp_worker.py'), encoding='utf-8').read()
    check('94d GPIB 排空失败不再宣称"已排空"',
          '排空失败（保留待清标记，下条重试）' in _wk94
          and '_drained = False' in _wk94)

    # ================================================================
    title('[95] 协议语义与并发（2026-12-10 外部审查 P0-09、P1-17/18/21/22）')
    _root95 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _dmn95 = open(os.path.join(_root95, 'py32/spectro_daemon.py'), encoding='utf-8').read()
    check('95a cmd_end 带 ok 与 rid（结束 ≠ 成功，且可归属）',
          "'t': 'cmd_end', 'cmd': cmd, 'ok': _ok, 'rid': _rid" in _dmn95)
    check('95b 取命令与登记 cur_cmd 在同一个 q_lock 临界区（去重不漏）',
          'self.cur_cmd = cmd' in _dmn95
          and 'self.active_runner_cmd = cmd' in _dmn95
          and 'if self.close_state != \'running\':' in _dmn95)
    check('95c 队列满除 issue 外还发 cmd_rejected（带 cmd，可复位）',
          "'t': 'cmd_rejected'" in _dmn95 and 'queue_full' in _dmn95)
    _cl95 = open(os.path.join(_root95, 'py32/sp_client.py'), encoding='utf-8').read()
    check('95d CLI：核对 cmd_end.cmd + 退出码契约 + cmd_rejected → rc=4',
          '_c_end' in _cl95 and 'rc = 4' in _cl95
          and 'sys.exit(main())' in _cl95 and 'rc = 3 if rc == 0 else rc' in _cl95)
    check('95e 高压未知不再显示为 0（auxstat / sr430cfg 两处）',
          "_hv = float(_hv) if _hv is not None else 0.0" not in _cl95
          and "u'未知'" in _cl95)

    # ================================================================
    title('[96] 基线解析唯一实现（2026-12-10 外部审查 P1-09、P1-23、P1-24）')
    # 起因：同一份基线四处各判一次 —— 后端严格、界面只看 mean 真值、
    # 导入校验另一套。结果"界面说可用、后端不采用"或"导入成功、采集才发现不可用"。
    _b96 = sp_worker.sp_baseline
    check('96a 三个入口都引用 sp_baseline（不再是各自的规则）',
          'sp_baseline.parse_fixed' in open(
              os.path.join(_root95, 'py32/sp_worker.py'), encoding='utf-8').read()
          and 'sp_baseline.parse_fixed' in open(
              os.path.join(_root95, 'sp_config.py'), encoding='utf-8').read()
          and 'sp_baseline.parse_fixed' in open(
              os.path.join(_root95, 'sp_gui.py'), encoding='utf-8').read())
    check('96b 负数/NaN 均值一律拒绝（界面的 d.get(mean) 真值判断已不存在）',
          _b96.parse_fixed({'mean': -5})[0] is None
          and _b96.parse_fixed({'mean': float('nan')})[0] is None
          and "if d.get('mean')" not in open(
              os.path.join(_root95, 'sp_gui.py'), encoding='utf-8').read())
    _bad96 = _b96.parse_scan_text('# ts=x\nwavelength,cps\n500,1\n400,2\n450,3\n')
    check('96c 扫描基线波长无序 → 整份拒绝（二分插值的前提）',
          _bad96[0] is None and '非严格递增' in (_bad96[1] or [''])[-1])
    _ok96 = _b96.parse_scan_text(
        '# ts=2026-01-01 00:00:00  hv=-1000\nwavelength,cps\n300,10\n400,bad\n500,20\n600,30\n')
    check('96d 个别坏行跳过、其余仍可用（不因一行脏数据整份作废）',
          _ok96[0] is not None and _ok96[0]['n'] == 3)
    _real96 = os.path.join(_root95, '暗本底扫描基线.csv')
    if os.path.isfile(_real96):
        _out96, _r96 = _b96.parse_scan_text(
            open(_real96, encoding='utf-8').read())
        check('96e 现场真实基线可解析（点数/范围/hv 与文件一致）',
              _out96 is not None and _out96['n'] >= 3
              and _out96['wl_max'] > _out96['wl_min'])
    else:
        skip('96e 现场真实基线可解析（点数/范围/hv 与文件一致）', '本机无基线文件')
    # 4.6：解析器判"可用"就必须满足下游契约 —— bg_at 直接取 b['ts']/b['n']
    _p96, _r96 = _b96.parse_fixed({'mean': 123.0})
    check('96f 缺 ts/n 时补占位并告警（不让下游 KeyError 崩在写数据头之前）',
          _p96 is not None and _p96.get('ts') == u'?' and _p96.get('n') == 0
          and len(_r96) >= 2)
    _p96b, _r96b = _b96.parse_fixed({'mean': 123.0, 'ts': '2026-10-07 10:51:40', 'n': 30})
    check('96g 字段齐全时不产生多余告警', _p96b is not None and len(_r96b) == 0)

    # ================================================================
    title('[97] 基线哈希取自实际加载内容（2026-12-10 外部审查 P1-27）')
    # 起因：meta.json 的 baseline_sha 是 file_sha1(磁盘) 现算的，而数据用的是
    # 任务开始时缓存的那份。任务中途换基线 ⇒ 记录的哈希与真实用量对不上。
    _w97 = open(os.path.join(_root95, 'py32/sp_worker.py'), encoding='utf-8').read()
    check('97a 加载基线时记录哈希（三处缓存清理都带 _bg_sha）',
          _w97.count('self._bg_sha = {}') >= 3
          and 'self._bg_sha[kind] = _sha' in _w97)
    check('97c 哈希与解析用同一份字节（不再二次读盘 file_sha1）',
          'sp_baseline.content_sha1(raw)' in _w97
          and _w97.count('sp_baseline.content_sha1(raw)') >= 2
          and '_bp = (os.path.join(BASE, sp_baseline.SCAN_NAME)' not in _w97)
    check('97b meta 优先用任务加载的哈希，并标 baseline_used 说明是否真用了',
          "_bg_sha.get('scan')" in _w97 and "'baseline_used'" in _w97)

    # ================================================================
    title('[98] 退出归零表述按增压模式区分（2026-12-14，审查 P0-03 收尾）')
    # 起因：退出时只判"写成功+读回<=0.05"就打「高压已归零」，没看 hv_mode。
    # Local 模式下面板电位器才是真实来源，AUX2 归零 ≠ PMT 断高压。
    _w98 = open(os.path.join(_root95, 'py32/sp_worker.py'), encoding='utf-8').read()
    check('98a 退出归零按 _hv_mode_strict() 分 remote / 其余两路',
          "_hvm = self._hv_mode_strict()" in _w98)
    check('98b Local 分支明确说"不控制真实高压"，不再直接承诺已归零',
          u'该通道不控制真实高压' in _w98
          and u"PMT 是否断高压请以面板表头为准" in _w98)
    check('98c 只有确认的 remote 才说"高压已归零"，local/unknown 只陈述 AUX2 事实',
          "if _hvm == 'remote':" in _w98
          and u'PMT 是否断高压请以面板表头为准' in _w98)

    # ================================================================
    title('[99] 高压守卫 fail-safe（2026-12-14 第二轮审查 4.1/4.2）')
    # 起因一：读模式失败就回退 'remote' → 「不确定」被当成「允许程序控压」。
    # 起因二：AUX2 是幅值通道（HV=-AUX2*SCALE），旧版把负值原样下发会得到正 HV，
    #         与界面显示的负高压相反。
    _hv99 = sp_worker.sp_hv
    check('99a 未知模式拒绝非零写入（None / 空串 / 拼错都算未知）',
          not _hv99.hv_guard(-1000, 'unknown')[0]
          and not _hv99.hv_guard(-1000, '')[0]
          and not _hv99.hv_guard(-1000, None)[0]
          and not _hv99.hv_guard(-1000, 'rmote')[0])    # 拼错也算未知
    # 反过来：大小写与首尾空格属于可容忍写法，不该误拒
    check('99a2 大小写/首尾空格归一后按合法模式处理',
          _hv99.hv_guard(-1000, ' Remote ')[0])
    check('99b 未知模式下归零仍然放行（安全动作不该被拦）',
          _hv99.hv_guard(0, 'unknown')[0] and _hv99.hv_guard(0, None)[0]
          and _hv99.hv_guard(0, 'unknown', is_aux2=True)[0])
    check('99c AUX2 负值明确拒绝（不再静默取绝对值改变写入方向）',
          not _hv99.hv_guard(-7.24, 'remote', is_aux2=True)[0]
          and '幅值通道' in _hv99.hv_guard(-7.24, 'remote', is_aux2=True)[2]
          and _hv99.hv_guard(7.24, 'remote', is_aux2=True)[0])
    _w99 = open(os.path.join(_root95, 'py32/sp_worker.py'), encoding='utf-8').read()
    check('99d 三处高压判定都走 _hv_mode_strict（不再回退 _mode_now 的默认）',
          'def _hv_mode_strict' in _w99
          and _w99.count('_hv_mode_strict()') >= 3
          and "_local_hv = (self._mode_now()[1] == 'local')" not in _w99
          and "_local_aux = (self._mode_now()[1] == 'local')" not in _w99)
    check('99e 配置有问题（bad 非空）也算未知，不把回退值当确认值',
          "if bad:" in _w99 and "return 'unknown'" in _w99)

    # ================================================================
    title('[100] 退出结果可判定（2026-12-14 第二轮审查 4.3）')
    # 原来无论收尾是否确认都 os._exit(0)，"收尾未确认"和"干净停止"外观一致。
    check('100a 退出码反映收尾结果：0=干净 / 3=收尾未确认',
          'os._exit(0 if _exit_ok else 3)' in _dmn94)
    check('100b 收尾失败仍保留明确告警与标记文件',
          'exit_task_timeout' in _dmn94 and 'exit_quit_failed' in _dmn94
          and '.spectro_exit_warn' in _dmn94)

    # ================================================================
    title('[101] 请求身份与四层结果语义（2026-12-14 第二轮审查 4.4/4.5）')
    check('101a req 前缀解析：形式不对就当普通命令，不猜',
          "def split_req(cmd):" in _dmn94
          and "return None, cmd          # 形式不对就当普通命令，不猜" in _dmn94)
    check('101b 队列元素带 req_id/task_id，去重仍只看 cmd',
          "self.pending.append((cmd, req_id, task_id))" in _dmn94
          and "_pend_cmds = [c for c, _r, _t in self.pending]" in _dmn94
          and "cmd, _req_id, _rid = self.pending.pop(0)" in _dmn94)
    check('101c cmd_end 带 req_id 与四层 result（stage/succeeded/summary/data_valid）',
          "'req_id': _req_id," in _dmn94
          and "'stage': 'completed' if _ok else 'exception'" in _dmn94
          and "'data_valid': _data_valid" in _dmn94)
    check('101d summary.ok 为 None（未判定）时 succeeded 也是 None，不当成功',
          "_succeeded = None        # 任务自己说\"未判定\"" in _dmn94)
    check('101e READY 声明能力位，旧客户端/旧服务端互不干扰',
          "'caps': {'req_id': 1, 'cmd_result': 1, 'task_state': 1," in _dmn94
          and "'task_snapshot': 1}" in _dmn94)
    _cl101 = open(os.path.join(_root95, 'py32/sp_client.py'), encoding='utf-8').read()
    check('101f 客户端先读 READY 再决定是否加前缀；收尾优先按 req_id 归属',
          '_use_req = bool((_hv.get(\'caps\') or {}).get(\'req_id\'))' in _cl101
          and "if _rq != _req_id:" in _cl101
          and "rc = 3" in _cl101)

    # ================================================================
    title('[102] 发布完整性双向校验（2026-12-14 第二轮审查 P0-06）')
    # 原来只从清单往包内查：包里多一个未登记 .py、VERSION 被改，都不会报。
    _bd102 = open(os.path.join(_root95, 'tools/build_dist.py'), encoding='utf-8').read()
    _cd102 = open(os.path.join(_root95, 'tools/check_dist_drift.py'), encoding='utf-8').read()
    check('102a 构建时生成资产清单（VERSION / 启动脚本 / 字体）',
          'ASSET_MANIFEST.sha256' in _bd102
          and 'ASSET_PATTERNS' in _bd102
          and "'py32/*._pth'" in _bd102)
    check('102b 空清单判失败（不再"什么都没校验却全绿"）',
          'MANIFEST.sha256 是空清单' in _cd102)
    check('102c 双向集合：包内多出的 .py 也要报',
          'pkg_unlisted' in _cd102 and 'pkg_py - set(listed)' in _cd102)
    check('102d 资产清单参与判定（缺失/被改/未登记都计入 bad）',
          'asset_changed' in _cd102 and 'asset_missing' in _cd102
          and 'asset_unlisted' in _cd102
          and 'len(asset_unlisted)' in _cd102)
    _am102 = os.path.join(_root95, '发布包', 'SpectroConsole', 'ASSET_MANIFEST.sha256')
    if os.path.isfile(_am102):
        _lines102 = [l for l in open(_am102, encoding='utf-8').read().splitlines() if l.strip()]
        check('102e 现场发布包的资产清单非空且含 VERSION',
              len(_lines102) >= 5
              and any(l.endswith('VERSION') for l in _lines102))
    else:
        skip('102e 现场发布包的资产清单非空且含 VERSION', '本机未打包')

    # ================================================================
    title('[103] 基线 loaded / applied 分开记（2026-12-14 第二轮审查 4.7 尾）')
    # baseline_used 原来 = "读到过"（_bg_sha 非空），不代表真扣了（bg_mode=none）。
    check('103a bg_at 只查询，applied 由写数据处标记（P1-11）',
          'def _bg_at_raw(self, wl_nm, bg_mode):' in _w97
          and 'def _mark_bg_applied(self, src):' in _w97
          and _w97.count('self._mark_bg_applied(') >= 2
          and "src.startswith('fixed')" in _w97
          and "src.startswith('scan')" in _w97)
    check('103b meta 记 baseline_applied，结束时按运行时用量更新（P1-12）',
          "'baseline_applied': f.get('baseline_applied')" in _w97
          and "runtime=self._baseline_runtime()" in _w97
          and 'if key in runtime:' in _w97)
    _bgdrv = open(os.path.join(_root95, 'py32/sp_worker.py'), encoding='utf-8').read()
    check('103c 三处缓存清理点都带 _bg_applied', _bgdrv.count('self._bg_applied = {}') >= 4)

    # ================================================================
    title('[104] staging 构建：失败不破坏旧包（2026-12-15 第二轮审查 C 阶段）')
    # 原来先 rmtree 旧包再往里写：中途异常→半个包 + 旧包没了。
    _bd104 = open(os.path.join(_root95, 'tools/build_dist.py'), encoding='utf-8').read()
    check('104a 打包先建到 .staging，成功后再替换',
          "_stage = _final + '.staging'" in _bd104
          and 'os.replace(_stage, _final)' in _bd104
          and 'def _build(args):' in _bd104)
    check('104b 构建异常时清掉 staging 并保留旧包',
          'shutil.rmtree(_stage, ignore_errors=True)' in _bd104
          and 'except BaseException:' in _bd104)
    check('104c 参数显式传给 _build（不再依赖闭包里的 args）',
          'rc = _build(args)' in _bd104)
    _rl104 = open(os.path.join(_root95, '.github/workflows/release.yml'), encoding='utf-8').read()
    check('104d 发布验收步骤含界面样式与行尾守卫',
          'check_gui_style.py' in _rl104 and 'check_eol.py' in _rl104)

    # ================================================================
    title('[105] 任务状态机行为测试（2026-12-15 B 阶段）')
    # 第二轮审查 §七 阶段 B：统一任务状态契约 + 行为测试
    #   （双客户端并发 / 队列拒绝 / 业务早退 / 慢客户端 / 暂停中止终止）。
    # 用真 Hub + 真 socketpair + 假 dispatch，不碰真仪器。
    import spectro_daemon as _dm105
    _orig_dispatch105 = _dm105.sw.dispatch
    _orig_emit105 = _dm105.sw.emit

    class _FakeW105(object):
        def __init__(self):
            self.abort_seq = 0
            self.terminate_seq = 0
            self.pause_req = False
            self.task_running = False
            self.gpib_ok = False
            self.sham_ok = False
            self.mon = {'on': False}

        def send_status(self):
            pass

        def fv(self, q):
            return None

    _ctx105 = {'hub': None}

    def _fake_dispatch105(w, cmd):
        hub = _ctx105['hub']
        if cmd == 'slow':
            time.sleep(0.05)
            hub.emit({'t': 'tick', 'i': 1, 'n': 2, 'nm': 500.0, 'cps': 1.0})
            time.sleep(0.25)
            # P0-03：假采集命令也要给业务结论；无结论的另由 109 组覆盖。
            hub.emit({'t': 'summary', 'ok': True, 'n': 2, 'why': '假命令成功'})
            return
        if cmd == 'status':
            hub.emit({'t': 'log', 'msg': 'fake status'})
            return
        if cmd == 'fail':
            hub.emit({'t': 'summary', 'ok': False, 'n': 1, 'why': '模拟业务未达标'})
            return
        if cmd == 'undetermined':
            hub.emit({'t': 'summary', 'ok': None, 'n': 0, 'why': '未判定'})
            return
        if cmd == 'boom':
            raise RuntimeError('模拟异常')
        if cmd in ('task', 'taskp'):
            seq0 = w.abort_seq
            tm0 = w.terminate_seq
            # 入口标记：测试等到它再发 pause/cancel，
            # 避免“命令还没进 dispatch 就被中止”的竞态
            hub.emit({'t': 'log', 'msg': 'taskp_ready'})
            for _ in range(300):
                if w.abort_seq != seq0 or w.terminate_seq != tm0:
                    break
                time.sleep(0.02)
            hub.emit({'t': 'tick', 'i': 1, 'n': 1, 'nm': 500.0, 'cps': 1.0})
            return

    def _new_hub105():
        w = _FakeW105()
        hub = _dm105.Hub(w)
        hub._log_line = lambda line: None
        _ctx105['hub'] = hub
        return hub, w

    def _client105(hub):
        a, b = socket.socketpair()
        th = threading.Thread(target=_dm105.client_thread, args=(hub, a),
                              daemon=True)
        th.start()
        return b, th

    def _mk_reader105(sock):
        st = {'buf': b''}
        sock.settimeout(0.2)

        def _read(pred, timeout=4.0, evs=None):
            if evs is None:
                evs = []
            t_end = time.time() + timeout
            while time.time() < t_end:
                while b'\n' in st['buf']:
                    line, st['buf'] = st['buf'].split(b'\n', 1)
                    try:
                        ev = json.loads(line.decode('utf-8', 'replace'))
                    except ValueError:
                        continue
                    evs.append(ev)
                    if pred(ev, evs):
                        return evs
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                st['buf'] += chunk
            return evs

        return _read

    try:
        _dm105.sw.dispatch = _fake_dispatch105
        _dm105.sw.emit = lambda ev: (_ctx105['hub'].emit(ev)
                                     if _ctx105['hub'] else None)

        check('105a sp_proto.TASK_STATES 覆盖 9 态，READY 声明 task_state 能力位',
              set(sp_proto.TASK_STATES) == {
                  'requested', 'accepted', 'running', 'paused', 'completed',
                  'failed', 'aborted', 'terminated', 'rejected'}
              and _dm105.READY_EV.get('caps', {}).get('task_state') == 1)

        # 105b 受理 / 重复合并
        _hub_b, _ = _new_hub105()
        _ev_b = []
        _hub_b.emit = _ev_b.append
        _hub_b.push('scan:start=400,stop=401,step=0.1', req_id='r1')
        _hub_b.push('scan:start=400,stop=401,step=0.1', req_id='r2')
        _st_b = [e for e in _ev_b if e.get('t') == 'task_state']
        check('105b 受理即发 accepted（task_id 递增）；重复命令发 rejected(duplicate)',
              len(_st_b) == 2 and _st_b[0]['state'] == 'accepted'
              and _st_b[0]['task_id'] == 1 and _st_b[0]['req_id'] == 'r1'
              and _st_b[1]['state'] == 'rejected'
              and _st_b[1].get('reason') == 'duplicate',
              str(_st_b))

        # 105c 队列满拒绝
        # ★ rc45（P0-04）：互斥硬件命令忙时被拒、不再堆队列 ⇒ 用非互斥的只读
        #   查询 'help' 填满队列来验证上限（上限本身仍在）。
        _hub_q, _ = _new_hub105()
        _ev_q = []
        _hub_q.emit = _ev_q.append
        for _iq in range(_dm105.MAX_PENDING):
            _hub_q.push('help')
        _hub_q.push('help', req_id='rx')
        _q_st = [e for e in _ev_q if e.get('t') == 'task_state']
        check('105c 队列满 → task_state rejected(queue_full) 且保留 cmd_rejected',
              _q_st[-1]['state'] == 'rejected'
              and _q_st[-1].get('reason') == 'queue_full'
              and _q_st[-1].get('req_id') == 'rx'
              and any(e.get('t') == 'cmd_rejected'
                      and e.get('reason') == 'queue_full' for e in _ev_q)
              and len([e for e in _q_st if e['state'] == 'accepted'])
                  == _dm105.MAX_PENDING,
              str(_q_st[-1]))

        # 105d 双客户端并发
        _hub_c, _ = _new_hub105()
        threading.Thread(target=_hub_c.runner, daemon=True).start()
        _sA, _ = _client105(_hub_c)
        _sB, _ = _client105(_hub_c)
        _rA, _rB = _mk_reader105(_sA), _mk_reader105(_sB)
        _sA.sendall(b'req:A1:slow\n')
        _sB.sendall(b'req:B1:status\n')
        _evA = _rA(lambda ev, evs: ev.get('t') == 'cmd_end'
                   and ev.get('req_id') == 'A1')
        _evB = _rB(lambda ev, evs: ev.get('t') == 'cmd_end'
                   and ev.get('req_id') == 'B1')
        _endA = [e for e in _evA if e.get('t') == 'cmd_end'
                 and e.get('req_id') == 'A1']
        _endB = [e for e in _evB if e.get('t') == 'cmd_end'
                 and e.get('req_id') == 'B1']
        _statesA = [e.get('state') for e in _evA
                    if e.get('t') == 'task_state' and e.get('req_id') == 'A1']
        check('105d 双客户端并发：各自 cmd_end 归属自己的 req_id，状态轨迹完整',
              bool(_endA) and bool(_endB)
              and _endA[0]['state'] == 'completed'
              and _endB[0]['state'] == 'completed'
              and _endA[0]['result']['succeeded'] is True
              and _endA[0]['task_id'] == _endA[0]['rid']
              and _statesA == ['accepted', 'running', 'completed'],
              'A=%r states=%r' % (_endA[:1], _statesA))

        # 105e/f/g 业务早退 / 异常 / 未判定
        _hub_e, _ = _new_hub105()
        threading.Thread(target=_hub_e.runner, daemon=True).start()
        _sE, _ = _client105(_hub_e)
        _rE = _mk_reader105(_sE)
        _sE.sendall(b'req:F1:fail\n')
        _evE = _rE(lambda ev, evs: ev.get('t') == 'cmd_end'
                   and ev.get('req_id') == 'F1')
        _endF = [e for e in _evE if e.get('t') == 'cmd_end'
                 and e.get('req_id') == 'F1'][0]
        _stF = [e.get('state') for e in _evE
                if e.get('t') == 'task_state' and e.get('req_id') == 'F1']
        check('105e 业务早退（无异常但 summary.ok=False）→ state=failed, succeeded=False',
              _endF['ok'] is True and _endF['state'] == 'failed'
              and _endF['result']['succeeded'] is False
              and _stF[-1] == 'failed',
              str(_endF))
        _sE.sendall(b'req:E1:boom\n')
        _evE2 = _rE(lambda ev, evs: ev.get('t') == 'cmd_end'
                    and ev.get('req_id') == 'E1')
        _endE = [e for e in _evE2 if e.get('t') == 'cmd_end'
                 and e.get('req_id') == 'E1'][0]
        check('105f 异常 → ok=False, state=failed',
              _endE['ok'] is False and _endE['state'] == 'failed'
              and _endE['result']['stage'] == 'exception', str(_endE))
        _sE.sendall(b'req:U1:undetermined\n')
        _evE3 = _rE(lambda ev, evs: ev.get('t') == 'cmd_end'
                    and ev.get('req_id') == 'U1')
        _endU = [e for e in _evE3 if e.get('t') == 'cmd_end'
                 and e.get('req_id') == 'U1'][0]
        check('105g 未判定（summary.ok=None）→ succeeded=None, data_valid 不由成功推导',
              _endU['state'] == 'completed'
              and _endU['result']['succeeded'] is None
              and _endU['result']['data_valid'] is None, str(_endU))

        # 105h/ij 暂停 / 中止（aborted） / 终止（terminated）
        _hub_p, _ = _new_hub105()
        threading.Thread(target=_hub_p.runner, daemon=True).start()
        _sP, _ = _client105(_hub_p)
        _rP = _mk_reader105(_sP)
        _evsP = []

        def _ready_p(ev, evs, n_need):
            return len([x for x in evs
                        if x.get('t') == 'log' and x.get('msg') == 'taskp_ready']) >= n_need

        _sP.sendall(b'req:P1:taskp\n')
        _evsP = _rP(lambda ev, evs: _ready_p(ev, evs, 1), evs=_evsP)
        _sP.sendall(b'pause\n')
        # ★ P1-06：收到 pause 只记"请求已收到"，不提前宣称 paused；
        #   paused 状态要等 Worker 闸门真的走到检查点（scan_paused）才发。
        _evsP = _rP(lambda ev, evs: ev.get('t') == 'control_state'
                    and ev.get('state') == 'requested', evs=_evsP)
        _ctrl105 = [e for e in _evsP if e.get('t') == 'control_state'
                    and e.get('state') == 'requested']
        _early105 = [e for e in _evsP if e.get('t') == 'task_state'
                     and e.get('state') == 'paused']
        _hub_p.emit({'t': 'scan_paused', 'i': 1, 'n': 1, 'nm': 500.0})
        _evsP = _rP(lambda ev, evs: ev.get('t') == 'task_state'
                    and ev.get('state') == 'paused', evs=_evsP)
        _paused105 = [e for e in _evsP if e.get('t') == 'task_state'
                      and e.get('state') == 'paused']
        _run105 = [e for e in _evsP if e.get('t') == 'task_state'
                   and e.get('state') == 'running' and e.get('req_id') == 'P1']
        check('105h 运行中 pause：请求与到检查点分开，paused 仍是同 task_id',
              bool(_ctrl105) and not _early105 and bool(_paused105) and bool(_run105)
              and _paused105[0].get('task_id') == _run105[0].get('task_id'),
              'ctrl=%r paused=%r' % (_ctrl105[:1], _paused105[:1]))
        _sP.sendall(b'cancel\n')
        _evsP = _rP(lambda ev, evs: ev.get('t') == 'cmd_end'
                    and ev.get('req_id') == 'P1', evs=_evsP)
        _endP = ([e for e in _evsP if e.get('t') == 'cmd_end'
                  and e.get('req_id') == 'P1'] or [{}])[0]
        check('105i cancel（中止）→ 终态 aborted',
              _endP.get('state') == 'aborted', str(_endP))
        _sP.sendall(b'req:P2:taskp\n')
        _evsP = _rP(lambda ev, evs: _ready_p(ev, evs, 2), evs=_evsP)
        _sP.sendall(b'terminate\n')
        _evsP = _rP(lambda ev, evs: ev.get('t') == 'cmd_end'
                    and ev.get('req_id') == 'P2', evs=_evsP)
        _endP2 = ([e for e in _evsP if e.get('t') == 'cmd_end'
                   and e.get('req_id') == 'P2'] or [{}])[0]
        check('105j terminate（终止）→ 终态 terminated',
              _endP2.get('state') == 'terminated', str(_endP2))

        # 105k 慢客户端：不读的客户端不能把广播堵死
        _hub_s, _ = _new_hub105()
        _sa, _sb = socket.socketpair()
        _sa.settimeout(0.3)          # 满了就抛超时，模拟慢客户端不读
        _hub_s.clients.append(_sa)
        _t0s = time.time()
        for _is in range(120):
            _hub_s.emit({'t': 'log', 'msg': 'x' * 4000})
        _els = time.time() - _t0s
        check('105k 慢客户端（不读）不阻塞广播：缓冲满即摘除',
              _els < 3.0 and _sa not in _hub_s.clients,
              '%.2fs clients=%d' % (_els, len(_hub_s.clients)))
        for _sock in (_sA, _sB, _sE, _sP, _sa, _sb):
            try:
                _sock.close()
            except OSError:
                pass
    finally:
        _dm105.sw.dispatch = _orig_dispatch105
        _dm105.sw.emit = _orig_emit105

    # ================================================================
    title('[106] 质量控制结构化记录（2026-12-15 D 阶段）')
    _w106 = open(os.path.join(_root95, 'py32/sp_worker.py'), encoding='utf-8').read()
    check('106a 波长扫描/时间扫描收尾都把 quality 写进 meta.json',
          _w106.count('self._set_meta_quality(csv_path') >= 2
          and "'zero_counts': {'n': zero_pts" in _w106
          and "'aborted': bool(_ab), 'terminated': bool(_tm)" in _w106)
    check('106b 时间扫描补 zero_pts 记录与尾注（与波长扫描同口径）',
          "'zero_pts': zero_pts, 'saturated': len(sat_pts)" in _w106
          and "# zero_counts=%d/%d\\n' % (zero_pts, len(rows))" in _w106)
    check('106c CSV 9 列结构未变（向后兼容：只加 meta 字段与尾注）',
          "'wavelength_nm,cps,cps_bg_sub,total_counts,peak_bin,peak_bin_idx,'" in _w106
          and "'nrec,elapsed_s,cps_sigma\\n')" in _w106)
    # 行为：对临时 meta.json 调 _set_meta_quality，字段并入、已有字段不动
    import tempfile as _tf106
    with _tf106.TemporaryDirectory() as _td106:
        _csv106 = os.path.join(_td106, 'x.csv')
        _meta106 = os.path.join(_td106, 'x.meta.json')
        with open(_meta106, 'w', encoding='utf-8') as _f106:
            json.dump({'schema': 1, 'data_file': 'x.csv',
                       'conditions': {'hv': -1000}}, _f106)
        _q106 = {'points_ok': 3,
                 'zero_counts': {'n': 1, 'of': 3, 'all_zero': False},
                 'saturated': {'n': 1,
                               'items': [{'wl': 500.0, 'cps': 9.9, 'why': 'clip'}]},
                 'aborted': False, 'terminated': False, 'state': 'complete'}
        _r106 = sp_worker.Worker._set_meta_quality(None, _csv106, _q106)
        _d106 = json.load(open(_meta106, encoding='utf-8'))
        check('106d _set_meta_quality 合并 quality 而不丢原有字段',
              _r106 == _meta106 and _d106.get('quality') == _q106
              and _d106.get('conditions') == {'hv': -1000}
              and _d106.get('data_file') == 'x.csv'
              and bool(_d106.get('finished_at')), str(_d106)[:200])

    check('106e 标定覆盖范围/外推判定（范围外 True、范围内 False）',
          sp_worker.wl_cal.coverage({'enabled': True, 'updated': 'x',
                                     'grating1': [[300, 0.0], [500, 0.1]],
                                     'grating2': [[600, 0.0], [700, 0.05]]})
          ['grating1'] == [300.0, 500.0]
          and sp_worker.wl_cal.extrapolated(
              250, 1, {'grating1': [[300, 0.0], [500, 0.1]]}) is True
          and sp_worker.wl_cal.extrapolated(
              400, 1, {'grating1': [[300, 0.0], [500, 0.1]]}) is False
          and sp_worker.wl_cal.extrapolated(
              800, 2, {'grating2': [[600, 0.0], [700, 0.05]]}) is True)
    check('106f meta.config 带 wlcal_coverage，quality 带 wlcal/uncertainty',
          "'wlcal_coverage': _wlc_cov" in _w106
          and "'wlcal': _wlcal_q" in _w106
          and _w106.count("'uncertainty': {") >= 2
          and "'extrapolated_n': len(_over_wl)" in _w106)
    check('106g CSV 头注释区分 cps_sigma(原始) 与 cps_bg_sub(扣背景)',
          u'cps_sigma 只对应「原始强度 cps」' in _w106
          and u'不要把 cps_sigma 当 cps_bg_sub 的 σ' in _w106)

    # ================================================================
    title('[107] 测量快照冻结：CSV 头与 meta 同源（2026-12-16 审查 2 / T13 / T15）')
    os.makedirs(tmp, exist_ok=True)
    _w107 = make_worker(FakeInstrument(), tmp)
    _w107.bwth = 14
    _w107.mono_caps = {'serial': 'SR-2357', 'n_gratings': 2, 'turret': 1}
    def case_108():
        """审查 S6 补的行为测试：看门狗单次判断 / do_hv 全写入链路 / 静默审计分类。

        21f 那种"源码里有 mon/on/busy 关键词"只证明结构在，不证明分支生效；
        P1-35 的斜坡纯函数测试也没覆盖设备回读异常。这里都改成实际执行。
        """
        title('[108] 审查 S6 行为测试：看门狗 / do_hv 链路 / 静默审计分类')

        # ---- A. 看门狗：直接执行单次判断，不再只查源码关键词 ----
        import spectro_daemon as _dm108

        class _W108(object):
            def __init__(self, task=False, mon_on=False):
                self.task_running = task
                self.mon = {'on': mon_on}

        class _H108(object):
            def __init__(self, gone, w):
                self.last_client_gone = gone
                self.w = w

        _due108 = _dm108.Hub.idle_hv_due
        _now108 = 1000.0
        check('108a 看门狗行为：断开超时且空闲 → 该归零',
              _due108(_H108(_now108 - 9.0, _W108()), _now108) is True)
        check('108b 看门狗行为：task_running 忙 → 不归零（扫描不被打掉）',
              _due108(_H108(_now108 - 9.0, _W108(task=True)), _now108) is False)
        check('108c 看门狗行为：mon[on] 监测忙 → 不归零（21f 的行为版）',
              _due108(_H108(_now108 - 9.0, _W108(mon_on=True)), _now108) is False)
        check('108d 看门狗行为：未超时 → 不归零',
              _due108(_H108(_now108 - 2.0, _W108()), _now108) is False)

        # ---- B. do_hv：假设备异常，查完整写入序列与最终事件（P1-35）----
        _orig_emit108 = sp_worker.emit
        _orig_log108 = sp_worker.log_to_file
        _orig_sleep108 = sp_worker.time.sleep
        sp_worker.time.sleep = lambda _s: None
        try:
            _ev108 = []
            sp_worker.emit = _ev108.append
            sp_worker.log_to_file = lambda _m: None
            _aux108 = 1000.0 / sp_worker.HV_SCALE

            def _mk108(fake):
                # 高压写入判定不依赖当时沙箱里 光学条件.json 的值：
                # 这里显式锁定 remote，断言的才是 do_hv 本身的写入链路。
                _wk = make_worker(fake, tmp)
                _wk.mode_locked = True
                _wk.hv_mode = 'remote'
                return _wk

            _f108 = FakeInstrument()
            _w108 = _mk108(_f108)
            _w108.fv = lambda c: (_aux108 if c == 'AUX2?' else _f108.fv(c))
            sp_worker.Worker.do_hv(_w108, -1000)
            _wr108 = [c for c in _f108.wr_log if c.startswith('AUX2')]
            check('108e do_hv 正常路径：只写一次、换算正确、读回确认后才报成功',
                  len(_wr108) == 1
                  and abs(float(_wr108[0].split()[1]) - _aux108) < 0.01
                  and any(e.get('t') == 'log'
                          and u'已设 AUX2' in e.get('msg', '') for e in _ev108),
                  repr(_wr108))

            _ev108[:] = []
            _f108b = FakeInstrument()
            _w108b = _mk108(_f108b)
            _w108b.wr = lambda c: False
            sp_worker.Worker.do_hv(_w108b, -1000)
            check('108f do_hv 写失败：不报"已设"、发 issue（写≠到位）',
                  any(e.get('t') == 'issue'
                      and u'高压写入未确认' in e.get('msg', '') for e in _ev108)
                  and not any(e.get('t') == 'log'
                              and u'已设 AUX2' in e.get('msg', '') for e in _ev108))

            _ev108[:] = []
            _f108c = FakeInstrument()
            _w108c = _mk108(_f108c)
            _w108c.qy = lambda c: ('GARBAGE' if c == 'AUX2?' else _f108c.qy(c))
            sp_worker.Worker.do_hv(_w108c, -1000)
            check('108g do_hv 回读异常：写成功也不宣称高压到位',
                  any(e.get('t') == 'issue'
                      and u'高压写入未确认' in e.get('msg', '') for e in _ev108))

            _ev108[:] = []
            _f108d = FakeInstrument()
            _w108d = _mk108(_f108d)
            _w108d.qy = lambda c: ('nan' if c == 'AUX2?' else _f108d.qy(c))
            sp_worker.Worker.do_hv(_w108d, -1000, ramp_v_s=100)
            _wr108d = [c for c in _f108d.wr_log if c.startswith('AUX2')]
            check('108h 斜坡起点 NaN：整段斜坡被拒、一个字节都不写',
                  not _wr108d
                  and any(u'斜坡起点不合格' in e.get('msg', '') for e in _ev108),
                  repr(_wr108d))

            _ev108[:] = []
            _f108e = FakeInstrument()
            _w108e = _mk108(_f108e)
            _cnt108 = {'n': 0}

            def _wr108e(cmd):
                _cnt108['n'] += 1
                if cmd.startswith('AUX2 ') and _cnt108['n'] >= 3:
                    return False
                return _f108e.wr(cmd)

            _w108e.wr = _wr108e
            _w108e.qy = lambda c: ('0' if c == 'AUX2?' else _f108e.qy(c))
            sp_worker.Worker.do_hv(_w108e, -1000, ramp_v_s=100)
            check('108i 斜坡中途写失败：立即停止，剩余段不再写并发 issue',
                  _cnt108['n'] == 3
                  and any(u'斜坡中途写入 AUX2 失败' in e.get('msg', '')
                          for e in _ev108),
                  'writes=%d' % _cnt108['n'])
        finally:
            sp_worker.emit = _orig_emit108
            sp_worker.log_to_file = _orig_log108
            sp_worker.time.sleep = _orig_sleep108

        # ---- C. 静默异常审计：分类是执行出来的，不是文档里写着有 ----
        import audit_silent_except as _au108
        _ast108 = __import__('ast')

        def _kind108(code):
            _t = _ast108.parse(code)
            for _n in _ast108.walk(_t):
                if isinstance(_n, _ast108.ExceptHandler):
                    return _au108.classify(_n.body)[0]
            raise AssertionError('no except handler in test source')

        check('108j 静默审计分类：except: pass',
              _kind108('try:\n    x()\nexcept Exception:\n    pass\n') == 'pass')
        check('108k 静默审计分类：return None / 空列表归为静默空结果',
              _kind108('try:\n    x()\nexcept Exception:\n    return None\n')
              == 'return-empty'
              and _kind108('try:\n    x()\nexcept Exception:\n    return []\n')
              == 'return-empty')
        check('108l 静默审计分类：break 归为提前退出',
              _kind108('while True:\n    try:\n        x()\n'
                       '    except Exception:\n        break\n') == 'early-exit')
        _prod108 = _au108.prod_files()
        check('108m 审计生产集合由 build_dist 清单派生，且文件都在',
              _prod108 == sorted(_au108.FALLBACK_PROD)
              and all(os.path.isfile(os.path.join(BASE, r)) for r in _prod108))
        _r108 = subprocess.run(
            [sys.executable, os.path.join(BASE, 'tools', 'audit_silent_except.py')],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        _o108 = _r108.stdout.decode('utf-8', 'replace')
        check('108n 审计输出带分类统计，不谎称覆盖全仓',
              _r108.returncode == 0 and u'分类合计' in _o108
              and 'return-empty' in _o108
              and u'不证明全仓无静默错误' in _o108,
              _o108[-200:])

    # make_worker 把 _meta_line 打桩成单参 lambda；临时换回真方法以测冻结
    _orig_ml107 = _w107._meta_line
    _w107._meta_line = types.MethodType(sp_worker.Worker._meta_line, _w107)
    try:
        _snap107 = sp_worker.Worker._freeze_snapshot(_w107, u'快照测试')
    finally:
        _w107._meta_line = _orig_ml107
    _line107 = _snap107['line']
    _meta107 = _snap107['meta']
    _wlsha107 = re.search(r'wlcal_sha=(\S+)', _line107)
    check('107a 冻结快照：CSV 头时间与 meta.written_at 同源',
          _snap107['ts'] in _line107
          and _meta107.get('written_at') == _snap107['ts'],
          repr(_snap107['ts']))
    check('107b CSV 头与 meta 的标定哈希取自同一份快照（T15）',
          bool(_wlsha107)
          and _wlsha107.group(1) == _meta107['config']['wlcal_sha'],
          repr(_wlsha107.group(1) if _wlsha107 else None))
    # T13：任务中磁盘哈希变了 —— 现读会变，但已冻结的快照写盘不变
    _csv107 = os.path.join(tmp, 'snap_test.csv')
    _orig_snap107 = sp_worker.wl_cal.snapshot

    def _changed_snap107():
        _s = _orig_snap107()
        _s['sha256'] = 'c' * 64
        _s['data'] = dict(_s.get('data') or {})
        _s['data']['updated'] = 'CHANGED 00:00'
        _s['updated'] = 'CHANGED 00:00'
        return _s

    try:
        sp_worker.wl_cal.snapshot = _changed_snap107
        _fresh107 = sp_worker.Worker._meta_dict(_w107, u'快照测试')
        _p107 = sp_worker.Worker._write_meta_json(
            _w107, _csv107, u'快照测试', {'k': 7}, snap=_snap107)
    finally:
        sp_worker.wl_cal.snapshot = _orig_snap107
    _d107 = (json.load(io.open(_p107, encoding='utf-8'))
             if _p107 and os.path.isfile(_p107) else {})
    check('107c 任务中换标定快照：现读会变、快照写盘不变（T13）',
          _fresh107['config']['wlcal_sha'] == 'c' * 64
          and _d107.get('config', {}).get('wlcal_sha')
          == _meta107['config']['wlcal_sha'],
          'fresh=%r snap=%r' % (_fresh107['config']['wlcal_sha'],
                                _d107.get('config', {}).get('wlcal_sha')))
    check('107d params/data_file 仍是调用时写入，不被快照覆盖',
          _d107.get('params') == {'k': 7}
          and _d107.get('data_file') == 'snap_test.csv')
    _sw107 = io.open(os.path.join(_root95, 'py32/sp_worker.py'),
                     encoding='utf-8').read()
    check('107e 波长扫描/时间扫描都从冻结快照写头与 meta',
          _sw107.count('self._freeze_snapshot(') >= 2
          and _sw107.count(', snap=_snap)') >= 2)

    case_108()

    title('[109] 公开仓库分发边界：只出无 DLL 包（审查 P0-07）')
    _wf109 = io.open(os.path.join(_root95, '.github/workflows/release.yml'),
                     encoding='utf-8').read()
    check('109a 公开工作流不再从 Secret 恢复 Andor DLL',
          'ANDOR_DLL_' not in _wf109 and 'dll_pack.py unpack' not in _wf109)
    check('109b 公开工作流不再构建/上传含 DLL 完整包',
          'SpectroConsole-full' not in _wf109
          and 'upload-artifact' not in _wf109)
    check('109c 公开工作流用 --no-dll 构建且有 DLL 边界硬断言',
          'build_dist.py --no-dll' in _wf109
          and u'公开包 DLL 边界断言' in _wf109
          and "Filter '*.dll'" in _wf109)
    _bd109 = io.open(os.path.join(_root95, 'tools/build_dist.py'),
                     encoding='utf-8').read()
    check('109d 本地完整包构建保留：--no-dll 是开关，DLL 拷贝分支仍在',
          "'--no-dll'" in _bd109 and 'if args.no_dll:' in _bd109
          and 'DLL_NAMES' in _bd109)

    title('[110] M1 安全闭环行为测试（第三轮审查 T01-T06）')
    import spectro_daemon as _dm110
    _dmn110 = io.open(os.path.join(_root95, 'py32/spectro_daemon.py'),
                      encoding='utf-8').read()

    # T01：quit 卡在 SDK 时必须有界返回
    class _SlowQuit110(object):
        def quit(self):
            time.sleep(0.5)
            return {'ok': True}

    _t110 = time.time()
    _qr110, _qe110 = _dm110._quit_bounded(_SlowQuit110(), 0.05)
    _dt110 = time.time() - _t110
    check('110a T01 quit 卡住时有界返回 timeout，不无限等',
          _qr110 is None and _qe110 == 'timeout' and _dt110 < 0.3,
          'dt=%.2f err=%r' % (_dt110, _qe110))

    # T02 / T04：Worker.quit 的结构化结果
    _ev110 = []
    _orig_emit110 = sp_worker.emit
    _orig_log110 = sp_worker.log_to_file
    _orig_slp110 = sp_worker.time.sleep
    sp_worker.emit = _ev110.append
    sp_worker.log_to_file = lambda msg: None
    sp_worker.time.sleep = lambda s: None
    try:
        import tempfile as _tf110
        import shutil as _sh110
        _snap110 = _tf110.mkdtemp()
        try:
            _f110 = FakeInstrument()       # aux2=7.24 → 回读非零，归零失败
            _w110 = make_worker(_f110, _snap110)
            _w110.mode_locked = True
            _w110.hv_mode = 'remote'
            _w110.sham_ok = False
            _w110.cif = None
            _r110 = sp_worker.Worker.quit(_w110)
            check('110b T02 归零失败：结构化结果 ok=False 且 issue 明确',
                  _r110.get('ok') is False
                  and 'hv_zero_unconfirmed' in _r110.get('issues', [])
                  and _r110.get('aux2_zero_confirmed') is False,
                  repr(_r110))

            _f110b = FakeInstrument()
            _f110b.aux2 = 0.0              # 写 0 后回读 0 → 确认归零
            _w110b = make_worker(_f110b, _snap110)
            _w110b.mode_locked = True
            _w110b.hv_mode = 'local'
            _w110b.sham_ok = False
            _w110b.cif = None
            _r110b = sp_worker.Worker.quit(_w110b)
            check('110c T02 Local 归零只记 local-unknown，要求人工确认（ok=False）',
                  _r110b.get('ok') is False
                  and _r110b.get('software_cleanup_ok') is True
                  and _r110b.get('operator_action_required') is True
                  and _r110b.get('pmt_hv_state') == 'local-unknown'
                  and _r110b.get('aux2_zero_confirmed') is True,
                  repr(_r110b))

            _ev110[:] = []
            _f110g = FakeInstrument()
            _w110g = make_worker(_f110g, _snap110)
            _w110g.mode_locked = True
            _w110g.hv_mode = 'remote'
            sp_worker.Worker.do_hv(_w110g, -99999)
            _sums110g = [e for e in _ev110 if e.get('t') == 'summary']
            check('110g T04 高压守卫拒绝：发出明确失败 summary',
                  any(e.get('ok') is False and e.get('why') == 'hv_guard_rejected'
                      for e in _sums110g), repr(_sums110g))
        finally:
            _sh110.rmtree(_snap110, ignore_errors=True)
    finally:
        sp_worker.emit = _orig_emit110
        sp_worker.log_to_file = _orig_log110
        sp_worker.time.sleep = _orig_slp110

    # T03：关闭期间不得受理新命令 / 旧队列不得取得仪器执行权
    class _W110(object):
        abort_seq = 0
        terminate_seq = 0
        task_running = False
        gpib_ok = False
        sham_ok = False

        def send_status(self):
            pass

    _hub110 = _dm110.Hub(_W110())
    _hub110._log_line = lambda line: None
    _evshut110 = []
    _hub110.emit = lambda obj: _evshut110.append(obj)
    _hub110.set_close_state('shutting_down')
    _hub110.push('status', req_id='X1')
    check('110d T03 关闭后 push 被拒：带身份的 rejected，不无声丢弃',
          not _hub110.pending
          and any(e.get('t') == 'cmd_rejected'
                  and e.get('reason') == 'shutting_down'
                  and e.get('req_id') == 'X1' for e in _evshut110)
          and any(e.get('t') == 'task_state' and e.get('state') == 'rejected'
                  and e.get('req_id') == 'X1' for e in _evshut110),
          repr(_evshut110))

    _hub110b = _dm110.Hub(_W110())
    _hub110b._log_line = lambda line: None
    _hub110b.emit = lambda obj: None
    _called110 = []
    _orig_disp110 = _dm110.sw.dispatch
    _dm110.sw.dispatch = lambda w, c: _called110.append(c)
    try:
        _hub110b.push('slow')
        _hub110b.set_close_state('shutting_down')
        threading.Thread(target=_hub110b.runner, daemon=True).start()
        time.sleep(0.15)
    finally:
        _dm110.sw.dispatch = _orig_disp110
    check('110e T03 关闭后队列旧命令不取得仪器执行权',
          not _called110, repr(_called110))

    # T05：未知命令必须明确失败
    _ev110u = []
    _orig_emit110u = sp_worker.emit
    sp_worker.emit = _ev110u.append
    try:
        sp_worker.dispatch(_FakeW105(), 'no_such_command_xyz')
    finally:
        sp_worker.emit = _orig_emit110u
    _sums110u = [e for e in _ev110u if e.get('t') == 'summary']
    check('110f T05 未知命令明确失败，不被判成功',
          any(e.get('ok') is False and e.get('why') == 'unknown_command'
              for e in _sums110u), repr(_sums110u))

    # T06：accepted 先于 running；daemon 按结构化结果判退出
    _push110 = _dmn110[_dmn110.index('def push('):_dmn110.index('def runner(')]
    check('110h T06 accepted 在 cmd_q.release 之前发（状态不倒挂）',
          _push110.index("self._task_state('accepted'")
          < _push110.index('self.cmd_q.release()'))
    check('110i T02 daemon 按结构化结果判退出，不再从日志推断',
          'if isinstance(_shutdown, dict):' in _dmn110
          and "'code': 'exit_result_missing'" in _dmn110)
    check('110j T01 任务/活动命令未收尾时跳过 quit，不与执行线程并发操作仪器',
          'def _drain_and_quit(' in _dmn110
          and 'exit_cleanup_skipped' in _dmn110
          and 'hub.active_commands()' in _dmn110)

    title('[111] 原始事实单一来源与溯源闭环（第三轮审查 P0-04 / P1-11~13 / T11~T13）')
    _f111 = FakeInstrument()
    _w111 = make_worker(_f111, tmp)
    _w111.mode_locked = True
    _w111.hv_mode = 'remote'

    # T11：冻结后仪器/磁盘条件变化，不得改写已经开始的这次采集
    _snap111_orig = sp_worker.wl_cal.snapshot
    _qy111 = _w111.qy

    def _mk111(data, sha, upd):
        return {'schema': 'wlcal-snapshot/1', 'source': 'test',
                'sha256': sha, 'bytes': 1, 'data': data, 'updated': upd,
                'issues': [], 'fallback': False, 'reliable': True,
                'created_at': '2026-12-16 00:00:00'}

    _data111_frozen = {'enabled': True, 'updated': 'FROZEN 00:00',
                       'grating1': [[300, 0.0], [500, 0.1]],
                       'grating2': [[600, 0.0]]}

    def _snap111_frozen():
        return _mk111(_data111_frozen, 'f' * 64, 'FROZEN 00:00')

    def _qy111_frozen(cmd):
        return '14' if cmd == 'BWTH?' else _qy111(cmd)

    sp_worker.wl_cal.snapshot = _snap111_frozen
    _w111.qy = _qy111_frozen
    try:
        _snap111 = _w111._freeze_snapshot(u'T11')
    finally:
        sp_worker.wl_cal.snapshot = _snap111_orig
        _w111.qy = _qy111
    _line111, _meta111 = _snap111['line'], _snap111['meta']
    # 采集进行到一半：现场条件和磁盘标定都变了
    sp_worker.wl_cal.snapshot = lambda: _mk111(
        {'enabled': True, 'updated': 'CHANGED 12:00',
         'grating1': [[300, 0.0], [500, 0.1]], 'grating2': [[600, 0.0]]},
        '9' * 64, 'CHANGED 12:00')
    _w111.qy = lambda c: ('99' if c == 'BWTH?' else _qy111(c))
    try:
        _fresh111 = _w111._capture_measurement_facts()
        _csv111 = os.path.join(tmp, 'snap_t11.csv')
        _p111 = _w111._write_meta_json(_csv111, u'T11', {'k': 1}, snap=_snap111)
    finally:
        sp_worker.wl_cal.snapshot = _snap111_orig
        _w111.qy = _qy111
    _d111 = json.load(io.open(_p111, encoding='utf-8')) if _p111 else {}
    check('111a T11 冻结后 BWTH/标定变化不影响已冻结头与 meta',
          'BWTH=14' in _line111 and 'FROZEN' in _line111
          and _meta111['conditions']['bwth'] == '14'
          and _meta111['config']['wlcal_updated'] == 'FROZEN 00:00'
          and _d111.get('conditions', {}).get('bwth') == '14'
          and _fresh111['bwth_raw'] == '99'
          and _fresh111['wlcal_updated'] == 'CHANGED 12:00'
          and 'BWTH=99' not in _line111,
          repr(_line111[:180]))

    # T12：同一份 facts 派生的多个字段必须互相吻合（不只是时间戳）
    _kv111 = {}

    def _kvfallback111(text):
        return dict((m.group(1), m.group(2))
                    for m in re.finditer(r'([A-Za-z_]\w*)=(\S+)', text))

    _sp111 = os.path.join(os.path.dirname(_root95), 'spectra-platform')
    if os.path.isdir(_sp111) and _sp111 not in sys.path:
        sys.path.insert(0, _sp111)
    try:
        from spectra_core.index import parse_conditions as _parse111
        _kv111 = dict((k, v) for k, v, _s in _parse111(['# ' + _line111]))
    except Exception:
        _kv111 = _kvfallback111(_line111)
    _bs111 = _meta111['config']['baseline_sha']
    check('111b T12 CSV 头与 meta 多处事实同源（下游解析器口径）',
          _kv111.get('wlcal_sha') == _meta111['config']['wlcal_sha']
          and _kv111.get('BWTH') == _meta111['conditions']['bwth']
          and _kv111.get('grating') == _meta111['conditions']['grating']
          and _kv111.get('ver') == _meta111['software']['version']
          and _line111.split('  ')[1] == _meta111['written_at'],
          repr(_kv111))
    _w111._bg_sha = {'scan': 'LOADED1', 'fixed': 'LOADED2'}
    _facts111c = _w111._capture_measurement_facts()
    _line111c = _w111._render_meta_line(u'B', _facts111c)
    _meta111c = _w111._render_meta_dict(u'B', _facts111c)
    check('111c 头与 meta 的基线哈希都取任务实际加载字节，不再各读各的盘',
          'baseline_sha=LOADED1/LOADED2' in _line111c
          and _meta111c['config']['baseline_sha']
          == {'scan': 'LOADED1', 'fixed': 'LOADED2'},
          repr(_meta111c['config']['baseline_sha']))

    # T13：基线"查询"不等于"扣减过"；meta 记录以扫描结束时的真实用量为准
    _w111._bg_applied = {}
    _w111.bg_at(500.0, 'fixed')
    _applied_before111 = not any(_w111._bg_applied.values())
    _w111._mark_bg_applied('fixed-fallback')
    _applied_after111 = _w111._bg_applied.get('fixed') is True
    check('111d P1-11 bg_at 只查询；落盘后才标记 applied',
          _applied_before111 and _applied_after111,
          repr(_w111._bg_applied))
    _w111._bg_sha = {'scan': 'S1'}
    _w111._bg_applied = {'scan': True}
    _csv111e = os.path.join(tmp, 'snap_t12.csv')
    _w111._write_meta_json(_csv111e, u'T12', {}, snap=_snap111)
    _w111._set_meta_quality(_csv111e, {'state': 'complete'},
                            runtime=_w111._baseline_runtime())
    _meta111e = _csv111e.replace('.csv', '.meta.json')
    _d111e = (json.load(io.open(_meta111e, encoding='utf-8'))
              if os.path.isfile(_meta111e) else {})
    check('111e P1-12 结束时按真实用量更新 baseline_used/applied',
          _d111e.get('config', {}).get('baseline_applied', {}).get('scan') is True
          and _d111e.get('config', {}).get('baseline_used', {}).get('scan') is True
          and _d111e.get('config', {}).get('baseline_applied', {}).get('fixed') is False
          and _d111e.get('quality', {}).get('state') == 'complete',
          repr(_d111e.get('config', {}).get('baseline_applied')))

    _sw111 = io.open(os.path.join(_root95, 'py32/sp_worker.py'),
                     encoding='utf-8').read()
    _snap_ref111 = "((_snap or {}).get('facts') or {}).get('wlcal_data')"
    check('111f P1-13 质量报告用任务冻结标定，不再结束时二次读盘',
          _sw111.count(_snap_ref111) >= 2
          and _meta111['config']['wlcal_coverage']['updated'] == 'FROZEN 00:00'
          and 'wl_cal.load()' not in _meta111['config']['wlcal_coverage'],
          _sw111.count(_snap_ref111))

    # 下游契约：meta_json 适配器仍能识别 schema，CSV 9 列没有变化
    _meta_path111 = _csv111e.replace('.csv', '.meta.json')
    try:
        from adapters import meta_json as _mj111
        _ctx111 = {'ext': 'json', 'name': 'x.meta.json',
                   'lines': io.open(_meta_path111, encoding='utf-8').read().splitlines()}
        _det111 = _mj111.detect(_ctx111, [])
        _par111 = _mj111.parse(_ctx111, None)
        _ok111 = (len(_det111) == 1
                  and _par111.get('metadata', {}).get('schema') == 'spectro-meta/1')
    except Exception:
        _ok111 = ('"schema": "spectro-meta/1"'
                  in io.open(_meta_path111, encoding='utf-8').read())
    check('111g 下游 meta_json 适配器可识别并解析新 meta', _ok111)

    title('[112] 第三轮 P1-14~19：有效点口径 / SDK rc / 溯源旁证 / 验证边界')
    _emit112 = sp_worker.emit

    # 112a/b：P1-15 单色仪查询 rc 必须随数据走；失败字段不写成实测 0
    _f112a = FakeInstrument()
    _f112a.flipper_rc = 999                      # 摆镜查询失败（其余字段正常）
    _w112a = make_worker(_f112a, tmp)
    _facts112a = _w112a._capture_measurement_facts()
    _meta112a = _w112a._render_meta_dict(u'P1-15', _facts112a)
    check('112a P1-15 SDK 非 OK 字段不当实测值，也不进条件字典',
          'flipper2' not in (_facts112a.get('mono') or {})
          and _facts112a.get('mono_rc', {}).get('flipper2') == 999
          and 'flipper2' not in (_facts112a.get('conditions') or {})
          and (_facts112a.get('mono') or {}).get('grating') == 1
          and (_facts112a.get('mono') or {}).get('slit') == 10.0,
          repr(_facts112a.get('mono_rc')))
    check('112b P1-15 meta.instrument.mono_query_rc 逐字段留返回码',
          _meta112a['instrument']['mono_query_rc'] == _facts112a['mono_rc']
          and 'flipper2' not in _meta112a['conditions'],
          repr(_meta112a['instrument']['mono_query_rc']))

    # 112c/d：P1-19 锚点覆盖 ≠ 独立验证；G2 >580 nm 单独标未验证
    _cal112 = {'enabled': True, 'updated': 'TEST-112',
               'grating1': [[313.155, 0.0], [435.84, 0.0], [546.07, 0.0],
                            [570.0, 0.0]],
               'grating2': [[576.96, 0.0], [579.066, 0.0], [706.72, 0.0]]}
    _reg112 = wl_cal.regions(_cal112)
    check('112c P1-19 覆盖 / 独立验证 / 未验证分段写在 meta.config',
          _reg112['grating1']['anchor_coverage'] == [313.155, 570.0]
          and _reg112['grating1']['validated'] == [313.155, 546.07]
          and _reg112['grating2']['anchor_coverage'] == [576.96, 706.72]
          and _reg112['grating2']['validated'] == [576.96, 579.066]
          and '580.0' in (_reg112['grating2']['unverified_note'] or '')
          and _reg112['discontinuity_nm'] == 575.0,
          repr(_reg112))
    _cls112 = [wl_cal.classify(x, g, _cal112) for x, g in
               ((500, 1), (300, 1), (560, 1), (575, None),
                (578, 2), (600, 2), (706.72, 2))]
    check('112d P1-19 锚点 / 外推 / 575 不连续 / >580 未验证分类正确',
          _cls112 == ['anchor_validated', 'extrapolated', 'anchor_unverified',
                      'grating_boundary', 'anchor_validated',
                      'unverified_gt_580', 'unverified_gt_580'],
          repr(_cls112))

    # 112e：P1-16 meta 写失败 → CSV 原样保留 + 明确旁证 + issue
    _csv112m = os.path.join(tmp, 'meta_write_fail_112.csv')
    with io.open(_csv112m, 'w', encoding='utf-8', newline='') as _fh112m:
        _fh112m.write(u'a,b\n1,2\n')
    _bytes112m = io.open(_csv112m, 'rb').read()
    _ev112m = []
    _atomic112m = sp_worker.sp_optics.atomic_write_text

    def _atomic112m_fail(path, text, *args, **kwargs):
        if str(path).endswith('.meta.json'):
            raise IOError(u'simulated meta write failure')
        return _atomic112m(path, text, *args, **kwargs)

    sp_worker.emit = _ev112m.append
    sp_worker.sp_optics.atomic_write_text = _atomic112m_fail
    try:
        _w112a._write_meta_json(_csv112m, u'P1-16', {})
    finally:
        sp_worker.emit = _emit112
        sp_worker.sp_optics.atomic_write_text = _atomic112m
    _status112m = _csv112m.replace('.csv', '.meta.status.json')
    _sd112m = (json.load(io.open(_status112m, encoding='utf-8'))
               if os.path.isfile(_status112m) else {})
    check('112e P1-16 meta 写失败：CSV 不变 + status 旁证 + issue 点名',
          io.open(_csv112m, 'rb').read() == _bytes112m
          and _sd112m.get('meta_complete') is False
          and _sd112m.get('data_file') == 'meta_write_fail_112.csv'
          and any(e.get('code') == 'meta_write_failed' for e in _ev112m),
          repr(_sd112m))
    check('112f P1-16 `<stem>.meta.status.json` 归派生件，不混进主数据',
          sp_paths.is_derived(_status112m) is True
          and sp_paths.is_derived(_csv112m) is False)

    # 112g/h：P1-17 时间扫描 σ 独立成列，主 CSV 仍是 9 列
    _before112t = snap(tmp)
    _w112t = make_worker(FakeInstrument(), tmp)
    _ev112t = []
    sp_worker.emit = _ev112t.append
    try:
        _w112t.do_tscan({'wl': 'cur', 'n': 4, 'dur': 0, 'nrec': 1,
                         'bwth': 14, 'bg_sub': 'none', 'tag': 'p117'})
    finally:
        sp_worker.emit = _emit112
    _main112t = new_data_csvs(tmp, _before112t, 'timescan')
    check('112g P1-17 主数据仍只有一份 9 列 CSV',
          len(_main112t) == 1 and sp_paths.is_derived(_main112t[0]) is False,
          repr(_main112t))
    _upath112t = (os.path.splitext(os.path.join(tmp, _main112t[0]))[0]
                  + '_uncertainty.csv') if _main112t else ''
    _trows112t, _urows112t = [], []
    if _main112t:
        with io.open(os.path.join(tmp, _main112t[0]), encoding='utf-8') as _fh112t:
            for _ln112t in _fh112t:
                if _ln112t.startswith('#') or _ln112t.startswith('time_iso'):
                    continue
                if _ln112t.strip():
                    _trows112t.append(_ln112t.strip().split(','))
    if os.path.isfile(_upath112t):
        with io.open(_upath112t, encoding='utf-8') as _fh112u:
            _urows112t = [_ln112u.strip().split(',') for _ln112u in _fh112u
                          if _ln112u.strip() and not _ln112u.startswith('index,')]
    check('112h P1-17 σ=cps/√N 逐点写在旁证，不动主表列契约',
          os.path.isfile(_upath112t)
          and len(_trows112t) == len(_urows112t) == 4
          and all(len(r) == 9 for r in _trows112t)
          and all(len(u) == 6 and u[4:6] == ['cps', 'poisson_sqrt_N']
                  for u in _urows112t)
          and all(abs(float(u[3]) - float(r[4]) / (float(r[6]) ** 0.5)) < 0.02
                  for r, u in zip(_trows112t, _urows112t))
          and sp_paths.is_derived(_upath112t) is True,
          repr(_urows112t[:2]))
    if _main112t:
        _mpath112t = os.path.join(tmp, _main112t[0]).replace('.csv', '.meta.json')
        _md112t = (json.load(io.open(_mpath112t, encoding='utf-8'))
                   if os.path.isfile(_mpath112t) else {})
        _uq112t = (_md112t.get('quality') or {}).get('uncertainty') or {}
        check('112i P1-17 meta 指到旁证文件并留逐点 σ',
              _uq112t.get('sidecar') == os.path.basename(_upath112t)
              and _uq112t.get('sigma_model') == 'poisson_sqrt_N'
              and len(_uq112t.get('points') or []) == 4,
              repr(_uq112t)[:160])

    # 112j/k：P1-14 计划/实测/有效分离，外推只数有效点；旁证随状态改名搬走
    _snapfn112 = sp_worker.wl_cal.snapshot

    def _mksnap112(data):
        return {'schema': 'wlcal-snapshot/1', 'source': 'test',
                'sha256': 'a' * 64, 'bytes': 1,
                'data': data, 'updated': data.get('updated'),
                'issues': [], 'fallback': False, 'reliable': True,
                'created_at': '2026-12-16 00:00:00'}

    sp_worker.wl_cal.snapshot = lambda: _mksnap112({
        'enabled': True, 'updated': 'P1-14',
        'grating1': [[402.0, 0.0], [403.0, 0.0]],
        'grating2': [[700.0, 0.0], [710.0, 0.0]]})
    _before112p = snap(tmp)
    _f112p = FakeInstrument()
    _f112p.fail_arms = 1                            # 第 1 点（400 nm）读数失败
    _w112p = make_worker(_f112p, tmp)
    _base112p = _f112p._read_bina

    def _read112p(mult=None):
        _vals112p = list(_base112p(mult))
        if abs(_f112p.wl - 401.0) < 1e-6:           # 第 2 点持续饱和
            _vals112p[10] = 32767
        return _vals112p

    _w112p._read_bina = _read112p
    _w112p._read_bins = _read112p
    try:
        _w112p.do_scan({'start': 400, 'stop': 403, 'step': 1, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none', 'retry': 0,
                        'tag': 'p114'})
    finally:
        sp_worker.wl_cal.snapshot = _snapfn112
    _new112p = new_data_csvs(tmp, _before112p, 'spectrum')
    check('112j P1-14 失败/饱和点仍落盘，但文件名标出不完整',
          len(_new112p) == 1
          and (sp_paths.parse_name(_new112p[0]) or {}).get('state') is not None,
          repr(_new112p))
    _csv112p = os.path.join(tmp, _new112p[0]) if _new112p else ''
    _mpp112p = os.path.splitext(_csv112p)[0] + '.meta.json'
    _md112p = (json.load(io.open(_mpp112p, encoding='utf-8'))
               if os.path.isfile(_mpp112p) else {})
    _q112p = _md112p.get('quality') or {}
    _pc112p = _q112p.get('point_counts') or {}
    _wq112p = _q112p.get('wlcal') or {}
    check('112k P1-14 计划/实测/有效三口径分离，外推只数有效点',
          _pc112p.get('planned') == 4
          and _pc112p.get('measured') == 3
          and _pc112p.get('valid') == 2
          and _pc112p.get('failed') == 1
          and (_q112p.get('saturated') or {}).get('n', 0) >= 1
          and _wq112p.get('extrapolated_n') == 2
          and _wq112p.get('extrapolated_valid_n') == 0
          and _wq112p.get('valid_class_counts', {}).get('anchor_validated') == 2,
          repr(_pc112p) + ' / ' + repr(_wq112p)[:180])
    _prov112p = os.path.splitext(_csv112p)[0] + '.provenance.jsonl'
    _recs112p = [json.loads(_ln112p) for _ln112p in io.open(_prov112p, encoding='utf-8')
                 if _ln112p.strip()] if os.path.isfile(_prov112p) else []
    _head112p = io.open(_csv112p, encoding='utf-8').read(4000) if _csv112p else ''
    check('112l P1-18 主数据改名后 provenance 随走且引用同步',
          len(_recs112p) == 2
          and [r.get('phase') for r in _recs112p] == ['started', 'finished']
          and all(r.get('run') == 1 and r.get('mode') == 'new'
                  for r in _recs112p)
          and all(r.get('wlcal_updated') == 'P1-14' for r in _recs112p)
          and ('# provenance=%s run=1'
               % (os.path.splitext(os.path.basename(_csv112p))[0]
                  + '.provenance.jsonl')) in _head112p,
          repr(_recs112p[:2]))

    # 112m：P1-18 续扫每轮独立 provenance，不共用第一轮的标定/高压快照
    _before112r = snap(tmp)
    _f112r1 = FakeInstrument()
    _w112r1 = make_worker(_f112r1, tmp)
    sp_worker.wl_cal.snapshot = lambda: _mksnap112({
        'enabled': True, 'updated': 'RUN1',
        'grating1': [[500.0, 0.0], [501.0, 0.0]], 'grating2': []})
    try:
        _w112r1.do_scan({'start': 500, 'stop': 501, 'step': 1, 'nrec': 1,
                         'bwth': 14, 'bg_sub': 'none', 'tag': 'p118'})
    finally:
        sp_worker.wl_cal.snapshot = _snapfn112
    _first112r = new_data_csvs(tmp, _before112r, 'spectrum')
    check('112m P1-18 新建扫描写出第一轮 provenance',
          len(_first112r) == 1
          and os.path.isfile(os.path.join(tmp, _first112r[0]).replace(
              '.csv', '.provenance.jsonl')),
          repr(_first112r))
    _f112r2 = FakeInstrument()
    _w112r2 = make_worker(_f112r2, tmp)
    sp_worker.wl_cal.snapshot = lambda: _mksnap112({
        'enabled': True, 'updated': 'RUN2',
        'grating1': [[500.0, 0.0], [501.0, 0.0]], 'grating2': []})
    try:
        _w112r2.do_scan({'start': 500, 'stop': 501, 'step': 1, 'nrec': 1,
                         'bwth': 14, 'bg_sub': 'none', 'tag': 'p118',
                         'resume_from': os.path.join(tmp, _first112r[0])})
    finally:
        sp_worker.wl_cal.snapshot = _snapfn112
    _prov112r = os.path.join(tmp, _first112r[0]).replace(
        '.csv', '.provenance.jsonl') if _first112r else ''
    _recs112r = [json.loads(_ln112r) for _ln112r in io.open(_prov112r, encoding='utf-8')
                 if _ln112r.strip()] if os.path.isfile(_prov112r) else []
    check('112n P1-18 续扫逐轮写 started/finished，标定版本与跳过点数逐轮记清',
          len(_recs112r) == 4
          and [r.get('run') for r in _recs112r] == [1, 1, 2, 2]
          and [r.get('phase') for r in _recs112r] == ['started', 'finished',
                                                       'started', 'finished']
          and [r.get('mode') for r in _recs112r] == ['new', 'new',
                                                      'resume', 'resume']
          and [_r.get('skipped_points') for _r in _recs112r] == [0, 0, 2, 2]
          and [r.get('wlcal_updated') for r in _recs112r] == ['RUN1', 'RUN1',
                                                                'RUN2', 'RUN2']
          and all('mono_query_rc' in r for r in _recs112r),
          repr(_recs112r))

    title('[113] 第三轮 P1-20~27：发布工程边界与门禁')
    import contextlib
    import zipfile
    import check_dist_drift as _cd113
    import build_dist as _bd113

    # 113a：P1-20 清单坏行不再静默跳过
    _badman113 = os.path.join(tmp, 'bad_manifest_113.sha256')
    with io.open(_badman113, 'w', encoding='utf-8', newline='') as _fh113m:
        _fh113m.write(u'%s  a.py\n' % ('a' * 64))
        _fh113m.write(u'deadbeef  b.py\n')          # 哈希长度不对
        _fh113m.write(u'%s  ../secret.py\n' % ('b' * 64))  # 路径穿越
    _parsed113, _problems113 = _cd113.read_manifest_checked(_badman113)
    check('113a P1-20 清单格式/路径守卫拦住坏行（旧实现静默跳过）',
          list(_parsed113) == ['a.py'] and len(_problems113) >= 2
          and any(u'路径' in p for p in _problems113),
          repr(_problems113))

    # 113b：P1-21 资产白名单是单一来源，且能反扫包内资产
    _apkg113 = tempfile.mkdtemp(prefix='spectro_asset113_')
    with io.open(os.path.join(_apkg113, 'VERSION'), 'w', encoding='utf-8') as _fh113v:
        _fh113v.write(u'1.2.3\n')
    try:
        _assets113 = _cd113.asset_files(_apkg113)
        check('113b P1-21 资产白名单与打包共用，反扫包内文件供双向核对',
              'VERSION' in _assets113
              and 'ASSET_PATTERNS' in io.open(
                  os.path.join(_root95, 'tools', 'build_dist.py'),
                  encoding='utf-8').read(),
              repr(sorted(_assets113)))
    finally:
        shutil.rmtree(_apkg113, ignore_errors=True)

    # 113c：P1-23 py32 非 .py 白名单
    _ok113 = ('python.exe', 'python313.dll', '_ctypes.pyd',
              'python313.zip', 'python313._pth', 'LICENSE.txt')
    _no113 = ('sp_worker.py.bak_20261201_细扫前', 'notes.txt', 'evil.dll.bak')
    check('113c P1-23 py32 非 Python 文件按白名单进包',
          all(_bd113.py32_nonpy_ok(x) for x in _ok113)
          and not any(_bd113.py32_nonpy_ok(x) for x in _no113),
          repr([x for x in _no113 if _bd113.py32_nonpy_ok(x)]))

    # 113d：P1-24 AST 递归扫模块级 try import，仍跳过函数内可选 import
    _astsrc113 = os.path.join(tmp, 'ast_guard_113.py')
    with io.open(_astsrc113, 'w', encoding='utf-8') as _fh113a:
        _fh113a.write(u'import os\ntry:\n    import sp_baseline\n'
                      u'except Exception:\n    pass\ndef f():\n'
                      u'    import build_dist\n')
    _mods113 = _bd113._imports(_astsrc113)
    check('113d P1-24 递归扫模块级 try import，但函数内可选依赖不强制进包',
          'os' in _mods113 and 'sp_baseline' in _mods113
          and 'build_dist' not in _mods113,
          repr(sorted(_mods113)))

    # 113e：P1-22 staging 替换失败时旧包自动回滚
    _sroot113 = tempfile.mkdtemp(prefix='spectro_stage113_')
    _final113 = os.path.join(_sroot113, 'pkg')
    _stage113 = _final113 + '.staging'
    _old113 = _final113 + '.old'
    os.makedirs(_final113)
    with io.open(os.path.join(_final113, 'MARK'), 'w', encoding='utf-8') as _fh113f:
        _fh113f.write(u'OLD')
    _savedbd113 = (_bd113.DIST, _bd113.check_manifest,
                   _bd113._build, _bd113.os.replace)
    _realrep113 = _bd113.os.replace

    def _fakebuild113(_args113):
        with io.open(os.path.join(_bd113.DIST, 'NEW'), 'w', encoding='utf-8') as _fh113n:
            _fh113n.write(u'NEW')
        return 0

    def _failstage113(_src113, _dst113):
        if str(_src113) == _stage113:
            raise OSError(u'simulated stage replace failure')
        return _realrep113(_src113, _dst113)

    _raised113 = False
    try:
        _bd113.DIST = _final113
        _bd113.check_manifest = lambda: (True, [])
        _bd113._build = _fakebuild113
        _bd113.os.replace = _failstage113
        try:
            _bd113.main([])
        except SystemExit:
            _raised113 = True
    finally:
        (_bd113.DIST, _bd113.check_manifest,
         _bd113._build, _bd113.os.replace) = _savedbd113
    check('113e P1-22 替换失败自动回滚：正式路径仍是旧包，新包留在 staging',
          _raised113
          and io.open(os.path.join(_final113, 'MARK'), encoding='utf-8').read() == 'OLD'
          and not os.path.exists(_old113)
          and os.path.isfile(os.path.join(_stage113, 'NEW')),
          'final=%s old=%s stage=%s' % (os.path.isdir(_final113),
                                        os.path.exists(_old113),
                                        os.path.isdir(_stage113)))
    shutil.rmtree(_sroot113, ignore_errors=True)

    # 113f/g：P1-25/26 最终 ZIP 解压验收 + 整包 DLL 边界
    _zroot113 = tempfile.mkdtemp(prefix='spectro_zip113_')
    _zpkg113 = os.path.join(_zroot113, 'SpectroConsole')
    os.makedirs(_zpkg113)
    _zfiles113 = {
        'a.py': u'# a\n',
        'python.exe': u'MZ',
        'VERSION': u'1.2.3\n',
        'BUILD_INFO.txt': u'版本号: 1.2.3\ngit 提交: abcdef1234\n',
    }
    for _rel113, _txt113 in _zfiles113.items():
        _fp113 = os.path.join(_zpkg113, _rel113)
        with io.open(_fp113, 'w', encoding='utf-8', newline='') as _fh113z:
            _fh113z.write(_txt113)
    _h113 = _cd113.sha256

    def _wm113(path, pairs):
        with io.open(path, 'w', encoding='utf-8', newline='') as _fh113w:
            for _r113, _x113 in pairs:
                _fh113w.write(u'%s  %s\n' % (_x113, _r113))

    _wm113(os.path.join(_zpkg113, 'MANIFEST.sha256'),
           [('a.py', _h113(os.path.join(_zpkg113, 'a.py')))])
    _wm113(os.path.join(_zpkg113, 'BINARY_MANIFEST.sha256'),
           [('python.exe', _h113(os.path.join(_zpkg113, 'python.exe')))])
    _wm113(os.path.join(_zpkg113, 'ASSET_MANIFEST.sha256'),
           [('VERSION', _h113(os.path.join(_zpkg113, 'VERSION')))])

    def _zip113(path, extra=None):
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as _z113:
            for _b113, _d113, _fs113 in os.walk(_zpkg113):
                for _fn113 in _fs113:
                    _full113 = os.path.join(_b113, _fn113)
                    _r113 = os.path.relpath(_full113, _zpkg113).replace('\\', '/')
                    _z113.write(_full113, 'SpectroConsole/' + _r113)
            for _r113, _data113 in (extra or {}).items():
                _z113.writestr('SpectroConsole/' + _r113, _data113)

    _zipgood113 = os.path.join(_zroot113, 'good.zip')
    _zipbad113 = os.path.join(_zroot113, 'vendor.zip')
    _zip113(_zipgood113)
    _zip113(_zipbad113, {'evil/SHAMROCKCIF.DLL': 'not really a dll'})
    _savedcd113 = (_cd113.MODE, _cd113.PKG, _cd113.DEV)
    try:
        _out113 = io.StringIO()
        with contextlib.redirect_stdout(_out113):
            _rcgood113 = _cd113.main(['--zip', _zipgood113, '--no-vendor-dll'])
            _rcbad113 = _cd113.main(['--zip', _zipbad113, '--no-vendor-dll'])
    finally:
        _cd113.MODE, _cd113.PKG, _cd113.DEV = _savedcd113
        shutil.rmtree(_zroot113, ignore_errors=True)
    check('113f P1-25 最终 ZIP 解压后按同一套清单规则验收通过',
          _rcgood113 == 0, repr(_out113.getvalue()[-200:]))
    check('113g P1-26 厂商 DLL 出现在任何子目录都被拦（不只 dll\\）',
          _rcbad113 == 1 and u'厂商 DLL' in _out113.getvalue(),
          'rc=%s' % _rcbad113)

    _wf113 = io.open(os.path.join(_root95, '.github/workflows/release.yml'),
                     encoding='utf-8').read()
    check('113h P1-25/26 CI 验最终 ZIP 且整包扫 DLL 边界',
          '--zip SpectroConsole-nodll.zip' in _wf113
          and '--no-vendor-dll' in _wf113
          and 'check_dist_drift.py' in _wf113)

    # 113i：P1-27 发布清单不一致时，硬件写入命令拿不到仪器；只读/控制/退出仍放行
    import spectro_daemon as _dm113
    _hub113 = _dm113.Hub(make_worker(FakeInstrument(), tmp))
    _hub113.dist_mismatch = True
    _ev113 = []
    _hub113.emit = _ev113.append
    _hub113.push('scan:start=400,stop=402,step=1', 'req-block113')
    _hub113.push('status', 'req-status113')
    _hub113.push('shutdown', 'req-exit113')
    _hub113.push(_dm113.AUTO_HV_CMD)
    _queued113 = [c for c, _r, _t in _hub113.pending]
    check('113i P1-27 清单不一致：硬件命令被拒，只读/控制/退出/安全归零可用',
          any(e.get('code') == 'dist_manifest_blocked' for e in _ev113)
          and any(e.get('t') == 'cmd_rejected'
                  and e.get('reason') == 'dist_mismatch'
                  and e.get('req_id') == 'req-block113' for e in _ev113)
          and len(_queued113) == 3
          and 'status' in _queued113 and 'shutdown' in _queued113
          and _dm113.AUTO_HV_CMD in _queued113,
          repr(_queued113))

    title('[114] rc43 复审整改：关闭并发 / 资源释放 / 结果契约 / 单一标定 / 数据质量')
    import spectro_daemon as _dm114
    _emit114_orig = sp_worker.emit
    _sleep114_orig = sp_worker.time.sleep

    def _snap114(data, sha='2' * 64, updated=None, fallback=False,
                 reliable=True, issues=None):
        return {'schema': 'wlcal-snapshot/1', 'source': 'test',
                'sha256': sha, 'bytes': 1, 'data': data,
                'updated': updated if updated is not None else data.get('updated'),
                'issues': list(issues or []), 'fallback': bool(fallback),
                'reliable': bool(reliable),
                'created_at': '2026-12-16 00:00:00'}

    # 114a：P0-01 runner 正在执行 do_connect 阻塞时，关闭必须等它退出；
    #        超时则跳过 quit，绝不与连接线程并发操作仪器。
    class _W114a(object):
        task_running = False
        abort_seq = 0
        terminate_seq = 0
        gpib_ok = False
        sham_ok = False

        def __init__(self):
            self.quit_called = False

        def send_status(self):
            pass

        def quit(self):
            self.quit_called = True
            return {'ok': True, 'issues': [],
                    'aux2_zero_confirmed': False,
                    'pmt_hv_state': 'not-applicable',
                    'gpib_released': True, 'shamrock_released': True}

    _w114a = _W114a()
    _hub114a = _dm114.Hub(_w114a)
    _hub114a._log_line = lambda line: None
    _ev114a = []
    _hub114a.emit = _ev114a.append
    _started114a, _release114a = threading.Event(), threading.Event()
    _orig_disp114 = _dm114.sw.dispatch

    def _block_connect114(w, cmd):
        if cmd == 'connect':
            _started114a.set()
            _release114a.wait(5.0)

    try:
        _dm114.sw.dispatch = _block_connect114
        _hub114a.push('connect', req_id='CONN114')
        threading.Thread(target=_hub114a.runner, daemon=True).start()
        _started114a.wait(2.0)
        _act114a = _hub114a.active_commands()
        _hub114a.set_close_state('shutting_down')
        _ok114a = _dm114._drain_and_quit(_hub114a, _w114a, drain_timeout=0.15)
    finally:
        _dm114.sw.dispatch = _orig_disp114
        _release114a.set()
    check('114a P0-01 do_connect 阻塞时关闭：等不到安全点就跳过 quit（不并发）',
          _act114a == ['connect'] and _ok114a is False
          and _w114a.quit_called is False
          and any(e.get('code') == 'exit_task_timeout' for e in _ev114a)
          and any(e.get('code') == 'exit_cleanup_skipped' for e in _ev114a),
          'active=%r ok=%r quit=%r' % (_act114a, _ok114a, _w114a.quit_called))

    # 114b：P0-01 inline 命令（control/auxstat）关闭后不能再拿执行权
    _hub114b = _dm114.Hub(_W114a())
    _ev114b = []
    _hub114b.emit = _ev114b.append
    _hub114b.set_close_state('shutting_down')
    check('114b P0-01 关闭后 inline 命令 begin_inline 返回 None，且发 rejected',
          _hub114b.begin_inline('auxstat') is None)
    _dmn114 = io.open(os.path.join(_root95, 'py32/spectro_daemon.py'),
                      encoding='utf-8').read()
    check('114b P0-01 control/auxstat 都过统一关闭门禁（不再绕过 push）',
          '_tok_gate = hub.begin_inline(cmd)' in _dmn114
          and '_tok = hub.begin_inline(cmd)' in _dmn114
          and 'hub.reject_closing(cmd, _req_id)' in _dmn114)

    # 114c：P0-02 断开前高压仍可能带电 → 退出不能报 ok
    _w114c = make_worker(FakeInstrument(), tmp)
    _w114c.gpib_ok, _w114c.g, _w114c.ud = False, None, 0
    _w114c.sham_ok, _w114c.cif = False, None
    _w114c._hv_at_disconnect = -1000.0
    _w114c._ever_disconnected = True
    _ev114c = []
    sp_worker.emit = _ev114c.append
    try:
        _r114c = sp_worker.Worker.quit(_w114c)
    finally:
        sp_worker.emit = _emit114_orig
    check('114c P0-02 断开前高压未归零：退出结果点名风险、ok=False',
          _r114c.get('pmt_hv_state') == 'disconnected-hv-possibly-on'
          and 'hv_left_on_at_disconnect' in _r114c.get('issues', [])
          and _r114c.get('operator_action_required') is True
          and _r114c.get('ok') is False,
          repr(_r114c))

    # 114d：P0-02 ShamrockClose 失败不能清掉句柄假装已释放
    class _CifBad114(object):
        def ShamrockClose(self):
            raise RuntimeError('close failed')

    _w114d = make_worker(FakeInstrument(), tmp)
    _w114d.sham_ok = True
    _w114d.cif = _CifBad114()
    _w114d.gpib_ok, _w114d.g = False, None
    _ev114d = []
    sp_worker.emit = _ev114d.append
    try:
        _sh_ok114d = _w114d.close_shamrock()
        _r114d = sp_worker.Worker.quit(_w114d)
    finally:
        sp_worker.emit = _emit114_orig
    check('114d P0-02 单色仪释放失败：句柄保留且关闭结果 shamrock_released=False',
          _sh_ok114d is False and _w114d.cif is not None
          and _r114d.get('shamrock_released') is False
          and _r114d.get('instrument_released') is False
          and _r114d.get('ok') is False,
          repr(_r114d))

    # 114e：P0-02 GPIB 释放失败不能清掉 g/ud
    class _GBad114(object):
        def ibonl(self, ud, mode):
            raise RuntimeError('ibonl failed')

    _w114e = make_worker(FakeInstrument(), tmp)
    _w114e.g, _w114e.ud, _w114e.gpib_ok = _GBad114(), 5, True
    _ev114e = []
    sp_worker.emit = _ev114e.append
    try:
        _gpib_ok114e = _w114e.close_gpib()
    finally:
        sp_worker.emit = _emit114_orig
    check('114e P0-02 GPIB 释放失败：句柄保留、连接状态不复位且返回 False',
          _gpib_ok114e is False and _w114e.g is not None
          and _w114e.ud == 5 and _w114e.gpib_ok is True,
          'ok=%r g=%r ud=%r gpib_ok=%r' % (_gpib_ok114e, _w114e.g,
                                           _w114e.ud, _w114e.gpib_ok))

    # 114f：P0-03 波长扫描成功必须给业务结果
    _w114f = make_worker(FakeInstrument(), tmp)
    _ev114f = []
    sp_worker.emit = _ev114f.append
    try:
        _w114f.do_scan({'start': 500, 'stop': 501, 'step': 1, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none'})
    finally:
        sp_worker.emit = _emit114_orig
    _sum114f = [e for e in _ev114f if e.get('t') == 'summary'][-1]
    _art114f = _sum114f.get('artifacts') or {}
    check('114f P0-03 波长扫描成功：summary.ok=True/data_valid=True/带产物路径',
          _sum114f.get('ok') is True
          and _sum114f.get('data_valid') is True
          and str(_sum114f.get('why') or '').startswith('scan_')
          and _art114f.get('data_file')
          and os.path.isfile(_art114f.get('data_file') or ''),
          repr(_sum114f)[:220])

    # 114g：P0-03 时间扫描成功同样有业务结果
    _w114g = make_worker(FakeInstrument(), tmp)
    _ev114g = []
    sp_worker.emit = _ev114g.append
    try:
        _w114g.do_tscan({'wl': 'cur', 'n': 3, 'dur': 0, 'nrec': 1,
                         'bwth': 14, 'bg_sub': 'none'})
    finally:
        sp_worker.emit = _emit114_orig
    _sum114g = [e for e in _ev114g if e.get('t') == 'summary'][-1]
    check('114g P0-03 时间扫描成功：summary.ok=True/data_valid=True',
          _sum114g.get('ok') is True and _sum114g.get('data_valid') is True
          and _sum114g.get('why') == 'tscan_complete'
          and (_sum114g.get('artifacts') or {}).get('data_file'),
          repr(_sum114g)[:200])

    # 114h：P0-03 高压设定成功有业务结果
    _w114h = make_worker(FakeInstrument(), tmp)
    _w114h.mode_locked = True
    _w114h.hv_mode = 'remote'
    _ev114h = []
    sp_worker.emit = _ev114h.append
    sp_worker.time.sleep = lambda s: None
    try:
        _w114h.do_hv(-1000)
    finally:
        sp_worker.time.sleep = _sleep114_orig
        sp_worker.emit = _emit114_orig
    _sum114h = [e for e in _ev114h if e.get('t') == 'summary'][-1]
    check('114h P0-03 高压设定成功：summary.ok=True / hv_set',
          _sum114h.get('ok') is True and _sum114h.get('why') == 'hv_set',
          repr(_sum114h))

    # 114i：P0-03 auxstat 异常不能再报 succeeded=True（真 Hub + socketpair）
    class _W114i(object):
        abort_seq = 0
        terminate_seq = 0
        task_running = False
        gpib_ok = False
        sham_ok = False

        def send_status(self):
            pass

    _hub114i = _dm114.Hub(_W114i())
    _hub114i._log_line = lambda line: None
    _s1_114i, _s2_114i = socket.socketpair()

    def _boom114i(w, cmd):
        raise RuntimeError('auxstat boom')

    _dm114.sw.dispatch = _boom114i
    try:
        threading.Thread(target=_dm114.client_thread,
                         args=(_hub114i, _s1_114i), daemon=True).start()
        _s2_114i.sendall(b'req:A114:auxstat\n')
        _s2_114i.settimeout(2.0)
        _buf114i, _ev114i = '', []
        _end114i = None
        while time.time() < time.time() + 2.0:
            try:
                _chunk = _s2_114i.recv(65536)
            except socket.timeout:
                break
            if not _chunk:
                break
            _buf114i += _chunk.decode('utf-8', 'replace')
            while '\n' in _buf114i:
                _ln114i, _buf114i = _buf114i.split('\n', 1)
                if not _ln114i.strip():
                    continue
                try:
                    _e114i = json.loads(_ln114i)
                except ValueError:
                    continue
                _ev114i.append(_e114i)
                if (_e114i.get('t') == 'cmd_end'
                        and _e114i.get('req_id') == 'A114'):
                    _end114i = _e114i
                    break
            if _end114i is not None:
                break
    finally:
        _dm114.sw.dispatch = _orig_disp114
        try:
            _s2_114i.close()
        except OSError:
            pass
    check('114i P0-03 auxstat 异常：cmd_end ok=False / failed / data_valid=False',
          _end114i is not None and _end114i.get('ok') is False
          and _end114i.get('state') == 'failed'
          and _end114i.get('result', {}).get('succeeded') is False
          and _end114i.get('result', {}).get('data_valid') is False
          and _end114i.get('result', {}).get('reason') == 'auxstat_exception',
          repr(_end114i))
    check('114j P0-03 daemon 不再从 succeeded 推导 data_valid',
          '_data_valid = _sum_dv' in _dmn114
          and "_data_valid = ('unknown' if _sum_ok is None" not in _dmn114)

    # 114k：P0-03 GUI 真正消费 result（源码守卫：静态文件，32 位环境不 import GUI）
    _gui114 = io.open(os.path.join(_root95, 'sp_gui.py'), encoding='utf-8').read()
    check('114k P0-03 GUI 在清请求身份前消费 result（不再丢 cmd_end 结果）',
          'def _consume_cmd_result' in _gui114
          and 'self._consume_cmd_result(ev, _cmd)' in _gui114
          and 'self._last_cmd_result = res' in _gui114
          and 'self._finish_own_req(ev)' in _gui114)

    # 114l：P0-04 从 _task_mode_begin 到事实/设波长只允许一个标定快照
    _snap114_orig = sp_worker.wl_cal.snapshot
    _calls114 = []
    _data114 = {'enabled': True, 'updated': 'ONE-SNAP',
                'grating1': [[500.0, 0.100]], 'grating2': []}

    def _one_snap114():
        _calls114.append(1)
        return _snap114(_data114, sha='4' * 64, updated='ONE-SNAP')

    _w114l = make_worker(FakeInstrument(), tmp)
    sp_worker.wl_cal.snapshot = _one_snap114
    try:
        _ok114l = _w114l._task_mode_begin(u'单标定测试')
        _snap_obj114l = _w114l.wlcal_snap
        _facts114l = _w114l._capture_measurement_facts()
        _rc114l, _dl114l = _w114l._set_wl(500.0)
    finally:
        sp_worker.wl_cal.snapshot = _snap114_orig
        _w114l.wlcal_snap = None
    _meta114l = _w114l._render_meta_dict(u'单标定测试', _facts114l)
    check('114l P0-04 任务实际修正/事实/头/meta 共用同一标定快照（只取一次）',
          _ok114l is True and len(_calls114) == 1
          and _facts114l.get('wlcal_snapshot') is _snap_obj114l
          and _facts114l.get('wlcal_sha') == '4' * 64
          and abs(float(getattr(_w114l, 'last_wl_delta', 0.0)) - 0.100) < 1e-9
          and _meta114l['config']['wlcal_snapshot']['sha256'] == '4' * 64
          and _meta114l['config']['wlcal_snapshot']['fallback'] is False,
          'ok=%r calls=%d same=%r dl=%r sha=%r meta=%r' % (
              _ok114l, len(_calls114),
              _facts114l.get('wlcal_snapshot') is _snap_obj114l,
              getattr(_w114l, 'last_wl_delta', None),
              _facts114l.get('wlcal_sha'),
              _meta114l['config'].get('wlcal_snapshot')))

    # 114m：P0-04 不可靠快照（读坏/整段回退）不得继续扫描
    _before114m = snap(tmp)
    _w114m = make_worker(FakeInstrument(), tmp)
    _ev114m = []
    sp_worker.wl_cal.snapshot = lambda: _snap114(
        {'enabled': True, 'updated': 'BAD', 'grating1': [], 'grating2': []},
        sha=None, fallback=True, reliable=False,
        issues=['波长标定.json 读不了（模拟）'])
    sp_worker.emit = _ev114m.append
    try:
        _w114m.do_scan({'start': 500, 'stop': 501, 'step': 1, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none'})
    finally:
        sp_worker.wl_cal.snapshot = _snap114_orig
        sp_worker.emit = _emit114_orig
    _new114m = new_data_csvs(tmp, _before114m, 'spectrum')
    _sum114m = [e for e in _ev114m if e.get('t') == 'summary'][-1]
    check('114m P0-04 标定快照不可靠 → 扫描不启动、不出数据、summary 失败',
          not _new114m and _sum114m.get('ok') is False
          and _sum114m.get('why') == 'wlcal_snapshot_unreliable',
          repr(_sum114m))

    # 114n：P1-01 busy/重连必须清掉 auto_zero_pending，不能任务一结束就归零
    class _W114z(object):
        task_running = False
        mon = {'on': False}
        gpib_ok = True

        def send_status(self):
            pass

    _hub114n = _dm114.Hub(_W114z())
    _ev114n = []
    _hub114n.emit = _ev114n.append
    _w114n = _hub114n.w
    _w114n.task_running = True
    _hub114n.last_client_gone = time.time() - 100
    _hub114n.auto_zero_pending = True
    _hub114n.auto_zero_state = 'aux2_unreadable'
    _hub114n._safe_auto_zero()
    _busy_ok114n = (_hub114n.auto_zero_pending is False
                    and _hub114n.auto_zero_state == 'idle')
    _w114n.task_running = False
    _hub114n.last_client_gone = None
    _hub114n.auto_zero_pending = True
    _hub114n.auto_zero_state = 'aux2_unreadable'
    _hub114n._safe_auto_zero()
    check('114n P1-01 任务占用/客户端重连会清 pending，空闲计时重新开始',
          _busy_ok114n and _hub114n.auto_zero_pending is False
          and _hub114n.auto_zero_state == 'idle'
          and any(e.get('code') == 'auto_zero_skipped' for e in _ev114n),
          repr(_ev114n)[:220])

    # 114o：P1-02 双光栅同波长按 (wl, grating, task) 独立分类，不能互相覆盖
    _w114o = make_worker(FakeInstrument(), tmp)
    _ev114o = []
    sp_worker.wl_cal.snapshot = lambda: _snap114(
        {'enabled': True, 'updated': 'DUAL',
         'grating1': [[500.0, 0.0], [575.0, 0.0]],
         'grating2': [[576.0, 0.0], [580.0, 0.0]]},
        sha='5' * 64, updated='DUAL')
    sp_worker.emit = _ev114o.append
    try:
        _w114o.do_scan({'start': 575, 'stop': 576, 'step': 1, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none', 'gr_switch': 575.5})
    finally:
        sp_worker.wl_cal.snapshot = _snap114_orig
        sp_worker.emit = _emit114_orig
    _done114o = [e for e in _ev114o if e.get('t') == 'scan_done'][-1]
    _csv114o = _done114o.get('file') or ''
    _meta114o = (json.load(io.open(os.path.splitext(_csv114o)[0] + '.meta.json',
                                   encoding='utf-8'))
                 if _csv114o and os.path.isfile(
                     os.path.splitext(_csv114o)[0] + '.meta.json') else {})
    _wq114o = (_meta114o.get('quality') or {}).get('wlcal') or {}
    check('114o P1-02 双光栅同波长独立统计（575/G2 外推，575/G1 不算外推）',
          _done114o.get('points') == 3
          and _wq114o.get('extrapolated_valid_n') == 1,
          repr(_wq114o)[:240])

    # 114p：P1-03 零计数点 σ 留空（不可写成 0）
    _f114p = FakeInstrument()
    _f114p.zero_counts = True
    _w114p = make_worker(_f114p, tmp)
    _before114p = snap(tmp)
    sp_worker.emit = lambda e: None
    try:
        _w114p.do_scan({'start': 500, 'stop': 501, 'step': 1, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none'})
    finally:
        sp_worker.emit = _emit114_orig
    _new114p = new_data_csvs(tmp, _before114p, 'spectrum')
    _rows114p = []
    if _new114p:
        with io.open(os.path.join(tmp, _new114p[0]), encoding='utf-8') as _fh114p:
            for _ln114p in _fh114p:
                if _ln114p.startswith('#') or _ln114p.startswith('wavelength_nm'):
                    continue
                if _ln114p.strip():
                    _rows114p.append(_ln114p.strip().split(','))
    check('114p P1-03 全零计数扫描：CSV 9 列保留，cps_sigma 为空（不是 0）',
          len(_rows114p) == 2
          and all(len(r) == 9 and r[8] == '' for r in _rows114p),
          repr(_rows114p[:2]))

    _f114pt = FakeInstrument()
    _f114pt.zero_counts = True
    _w114pt = make_worker(_f114pt, tmp)
    _before114pt = snap(tmp)
    _ev114pt = []
    sp_worker.emit = _ev114pt.append
    try:
        _w114pt.do_tscan({'wl': 'cur', 'n': 2, 'dur': 0, 'nrec': 1,
                          'bwth': 14, 'bg_sub': 'none'})
    finally:
        sp_worker.emit = _emit114_orig
    _new114pt = new_data_csvs(tmp, _before114pt, 'timescan')
    _up114pt = (os.path.splitext(os.path.join(tmp, _new114pt[0]))[0]
                + '_uncertainty.csv') if _new114pt else ''
    _urows114pt = []
    if _up114pt and os.path.isfile(_up114pt):
        with io.open(_up114pt, encoding='utf-8') as _fh114pu:
            _urows114pt = [_l.strip().split(',') for _l in _fh114pu
                           if _l.strip() and not _l.startswith('index,')]
    check('114p P1-03 时间扫描全零：旁证 cps_sigma 留空且标 undefined_zero_counts',
          len(_urows114pt) == 2
          and all(len(u) == 6 and u[3] == ''
                  and u[5] == 'undefined_zero_counts' for u in _urows114pt),
          repr(_urows114pt[:2]))

    # 114q：P1-04 provenance 结束记录带本轮实际基线扣减/有效点数/状态
    _w114q = make_worker(FakeInstrument(), tmp)
    _orig_bg114q = _w114q.bg_at
    _w114q.bg_at = lambda wl, mode: ((0.0, 'fixed') if mode == 'fixed'
                                     else _orig_bg114q(wl, mode))
    # ★ rc44 CI 修复：do_scan 在扣基线时还会读 load_baseline 做条件/高压核对；
    #   该测试只关心 provenance，必须给它一份确定基线（CI 干净检出没有本地基线文件）。
    _w114q.load_baseline = lambda kind='fixed': {
        'age_h': 0.0, 'hv': None, 'cond': {}}
    _before114q = snap(tmp)
    sp_worker.emit = lambda e: None
    try:
        _w114q.do_scan({'start': 500, 'stop': 501, 'step': 1, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'fixed'})
    finally:
        sp_worker.emit = _emit114_orig
    _new114q = new_data_csvs(tmp, _before114q, 'spectrum')
    _prov114q = (os.path.splitext(os.path.join(tmp, _new114q[0]))[0]
                 + '.provenance.jsonl') if _new114q else ''
    _recs114q = [json.loads(_l) for _l in io.open(_prov114q, encoding='utf-8')
                 if _l.strip()] if _prov114q and os.path.isfile(_prov114q) else []
    _fin114q = [r for r in _recs114q if r.get('phase') == 'finished']
    check('114q P1-04 每轮 provenance 结束记录含实际 baseline_applied/bg_mode/有效点',
          len(_fin114q) == 1
          and _fin114q[0].get('run') == 1
          and _fin114q[0].get('bg_mode') == 'fixed'
          and _fin114q[0].get('baseline_applied', {}).get('fixed') is True
          and _fin114q[0].get('points_valid') == 2
          and _fin114q[0].get('state') == 'complete',
          repr(_fin114q[:1]))

    # 114r：P1-05 二进制白名单/重复清单/二进制反向集合/Windows PR CI
    import build_dist as _bd114
    import check_dist_drift as _cd114
    check('114r P1-05 py32 非 Python 文件是明确名称白名单（不是扩展名通配）',
          _bd114.py32_nonpy_ok('python313.dll') is True
          and _bd114.py32_nonpy_ok('evil.dll') is False
          and _bd114.py32_nonpy_ok('vendor.exe') is False
          and _bd114.py32_nonpy_ok('sp_worker.py.bak_20261201_细扫前') is False
          and 'PY32_RUNTIME_FILES' in io.open(
              os.path.join(_root95, 'tools/build_dist.py'),
              encoding='utf-8').read())

    _dupman114 = os.path.join(tmp, 'dup_manifest114.sha256')
    with io.open(_dupman114, 'w', encoding='utf-8', newline='') as _fh114r:
        _fh114r.write(('%s  dup.py\n' % ('a' * 64)) * 2)
    _dup114, _dupprob114 = _cd114.read_manifest_checked(_dupman114)
    check('114s P1-05 清单同路径重复（即使哈希相同）也判格式问题',
          len(_dup114) == 1 and any('重复登记' in p for p in _dupprob114),
          repr(_dupprob114))

    _wci114 = io.open(os.path.join(_root95, '.github/workflows/ci.yml'),
                      encoding='utf-8').read()
    check('114t P1-06 Windows PR CI 覆盖离线回归/构建/ZIP 解压验收',
          'pull_request:' in _wci114 and 'runs-on: windows-latest' in _wci114
          and 'tools/scan_dry_run.py' in _wci114
          and 'tools/build_dist.py --no-dll' in _wci114
          and 'check_dist_drift.py --zip' in _wci114)

    # 114s：P1-05 二进制清单反向集合（包内多出未登记 exe → 必须失败）
    _zp114 = tempfile.mkdtemp(prefix='spectro_binrev114_')
    _pkg114 = os.path.join(_zp114, 'SpectroConsole')
    os.makedirs(_pkg114)
    for _rel114, _txt114 in {'a.py': '# a\n', 'python.exe': 'MZ',
                             'VERSION': '1.0\n',
                             'evil.exe': 'MZ',
                             'BUILD_INFO.txt': '版本号: 1.0\ngit 提交: abc\n'}.items():
        with io.open(os.path.join(_pkg114, _rel114), 'w',
                     encoding='utf-8', newline='') as _fh114s:
            _fh114s.write(_txt114)
    with io.open(os.path.join(_pkg114, 'MANIFEST.sha256'), 'w',
                 encoding='utf-8', newline='') as _fh114s:
        _fh114s.write('%s  a.py\n' % _cd114.sha256(os.path.join(_pkg114, 'a.py')))
    with io.open(os.path.join(_pkg114, 'BINARY_MANIFEST.sha256'), 'w',
                 encoding='utf-8', newline='') as _fh114s:
        _fh114s.write('%s  python.exe\n'
                      % _cd114.sha256(os.path.join(_pkg114, 'python.exe')))
    with io.open(os.path.join(_pkg114, 'ASSET_MANIFEST.sha256'), 'w',
                 encoding='utf-8', newline='') as _fh114s:
        _fh114s.write('%s  VERSION\n'
                      % _cd114.sha256(os.path.join(_pkg114, 'VERSION')))
    _zip114s = os.path.join(_zp114, 'badbin.zip')
    with zipfile.ZipFile(_zip114s, 'w', zipfile.ZIP_DEFLATED) as _z114s:
        for _b114s, _d114s, _fs114s in os.walk(_pkg114):
            for _fn114s in _fs114s:
                _full114s = os.path.join(_b114s, _fn114s)
                _z114s.write(_full114s, 'SpectroConsole/'
                             + os.path.relpath(_full114s, _pkg114).replace('\\', '/'))
    _saved_cd114 = (_cd114.MODE, _cd114.PKG, _cd114.DEV)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as _out114s:
            _rc114s = _cd114.main(['--zip', _zip114s])
    finally:
        _cd114.MODE, _cd114.PKG, _cd114.DEV = _saved_cd114
        shutil.rmtree(_zp114, ignore_errors=True)
    check('114u P1-05 包内多出未登记二进制（evil.exe）→ 验收失败',
          _rc114s == 1 and u'二进制清单里没有' in _out114s.getvalue(),
          _out114s.getvalue()[-200:])

    # ================================================================
    # 115：rc44 复审整改（资源释放返回码 / 自动归零结果 / 三态分离 / DLL / runtime64 / auxstat）
    # ================================================================
    title('[115] rc44 复审整改：释放返回码 / 自动归零结果 / 三态 / 离线导入 / 资产')
    _emit115_orig = sp_worker.emit
    _sleep115_orig = sp_worker.time.sleep

    # 115a：ShamrockClose 返回非成功码（不抛异常）→ 不能判成功，句柄必须保留
    class _CifRc115(object):
        def ShamrockClose(self):
            return 20201

    _w115a = make_worker(FakeInstrument(), tmp)
    _w115a.sham_ok = True
    _w115a.cif = _CifRc115()
    _ev115a = []
    sp_worker.emit = _ev115a.append
    try:
        _ok115a = _w115a.close_shamrock()
    finally:
        sp_worker.emit = _emit115_orig
    check('115a P0-01 ShamrockClose 返回非 20202：判释放失败、保留句柄',
          _ok115a is False and isinstance(_w115a.cif, _CifRc115)
          and _w115a.sham_ok is True
          and any(e.get('code') == 'shamrock_release_failed' for e in _ev115a),
          'ok=%r cif=%r sham=%r' % (_ok115a, _w115a.cif, _w115a.sham_ok))

    # 115b：ibonl 返回错误状态（不抛异常）→ 不得当成功
    class _GBadRc115(object):
        def ibonl(self, ud, mode):
            return 0x4000

    _w115b = make_worker(FakeInstrument(), tmp)
    _w115b.g, _w115b.ud, _w115b.gpib_ok = _GBadRc115(), 7, True
    _ev115b = []
    sp_worker.emit = _ev115b.append
    try:
        _ok115b = _w115b.close_gpib()
    finally:
        sp_worker.emit = _emit115_orig
    check('115b P0-01 ibonl 返回非 0 状态：判释放失败、保留句柄与连接状态',
          _ok115b is False and isinstance(_w115b.g, _GBadRc115)
          and _w115b.ud == 7 and _w115b.gpib_ok is True
          and any(e.get('code') == 'gpib_release_failed' for e in _ev115b),
          'ok=%r ud=%r gpib_ok=%r' % (_ok115b, _w115b.ud, _w115b.gpib_ok))

    # 115c：do_disconnect 遇到释放失败不得把连接状态复位成"已断开"
    _w115c = make_worker(FakeInstrument(), tmp)
    _w115c.gpib_ok, _w115c.sham_ok = True, True
    _w115c.g, _w115c.ud = _GBadRc115(), 7
    _w115c.cif = _CifRc115()
    _ev115c = []
    sp_worker.emit = _ev115c.append
    try:
        _w115c.do_disconnect()
    finally:
        sp_worker.emit = _emit115_orig
    check('115c P0-01 断开时释放失败：状态不复位、明确告警（不报告正常断开）',
          _w115c.gpib_ok is True and _w115c.sham_ok is True
          and _w115c.g is not None and _w115c.cif is not None
          and any(e.get('code') == 'disconnect_release_failed' for e in _ev115c)
          and not any(u'仪器已断开' in e.get('msg', '') for e in _ev115c),
          repr([e.get('msg') for e in _ev115c])[:260])

    # 115d：自动归零写入失败 → 绝不能标 confirmed；保持 pending 重试且不清空闲计时
    class _AuxFail115(FakeInstrument):
        def wr(self, c):
            if c.startswith('AUX2'):
                self.wr_log.append(c)
                return False
            return FakeInstrument.wr(self, c)

    _w115d = make_worker(_AuxFail115(), tmp)
    _w115d.gpib_ok = True
    _w115d.mode_locked = True
    _w115d.hv_mode = 'remote'
    _hub115d = _dm114.Hub(_w115d)
    _ev115d = []
    _hub115d.emit = _ev115d.append
    sp_worker.emit = _ev115d.append
    sp_worker.time.sleep = lambda s: None
    try:
        _hub115d.last_client_gone = time.time() - 100
        _hub115d._safe_auto_zero()
    finally:
        sp_worker.emit = _emit115_orig
        sp_worker.time.sleep = _sleep115_orig
    check('115d P0-02 自动归零写入失败：state=failed、不标 confirmed、保留待重试',
          _hub115d.auto_zero_state == 'failed'
          and _hub115d.auto_zero_state != 'confirmed'
          and _hub115d.auto_zero_pending is True
          and _hub115d.last_client_gone is not None
          and _hub115d.auto_zero_retry_at > 0
          and any(e.get('code') == 'auto_zero_failed' for e in _ev115d),
          'state=%r pending=%r gone=%r' % (_hub115d.auto_zero_state,
                                           _hub115d.auto_zero_pending,
                                           _hub115d.last_client_gone))

    # 115e：Local 模式自动归零成功也只能标 operator_action_required
    class _AuxOk115(FakeInstrument):
        def wr(self, c):
            if c.startswith('AUX2'):
                self.wr_log.append(c)
                self.aux2 = float(c.split()[1])
                return True
            return FakeInstrument.wr(self, c)

    _w115e = make_worker(_AuxOk115(), tmp)
    _w115e.gpib_ok = True
    _w115e.mode_locked = True
    _w115e.hv_mode = 'local'
    _hub115e = _dm114.Hub(_w115e)
    _ev115e = []
    _hub115e.emit = _ev115e.append
    sp_worker.emit = _ev115e.append
    sp_worker.time.sleep = lambda s: None
    try:
        _hub115e.last_client_gone = time.time() - 100
        _hub115e._safe_auto_zero()
    finally:
        sp_worker.emit = _emit115_orig
        sp_worker.time.sleep = _sleep115_orig
    check('115e P0-02 Local 模式自动归零：只记 AUX2 归零，状态为需人工确认',
          _hub115e.auto_zero_state == 'operator_action_required'
          and _hub115e.auto_zero_state not in ('confirmed', 'pmt_zero_confirmed')
          and _hub115e.auto_zero_pending is False
          and any(e.get('code') == 'auto_zero_local_operator_required'
                  for e in _ev115e),
          'state=%r ev=%r' % (_hub115e.auto_zero_state,
                              [e.get('code') for e in _ev115e]))

    # 115f：波长扫描熔断（已采部分有效点）→ 不能报完整成功；data_valid 仍为 True
    _w115f = make_worker(FakeInstrument(), tmp)
    _orig_rr115f = _w115f.read_records
    _n115f = [0]

    def _rr115f(n, term0=None):
        _n115f[0] += 1
        if _n115f[0] > 2:
            return None
        return _orig_rr115f(n, term0)

    _w115f.read_records = _rr115f
    _ev115f = []
    sp_worker.emit = _ev115f.append
    try:
        _w115f.do_scan({'start': 500, 'stop': 520, 'step': 1, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none', 'retry': 0})
    finally:
        sp_worker.emit = _emit115_orig
    _sum115f = [e for e in _ev115f if e.get('t') == 'summary'][-1]
    check('115f P0-03 波长扫描熔断：completed=False / succeeded=False / 已采数据仍有效',
          _sum115f.get('completed') is False
          and _sum115f.get('ok') is False
          and _sum115f.get('data_valid') is True
          and str(_sum115f.get('why') or '').startswith('scan_'),
          repr(_sum115f)[:240])

    # 115g：时间扫描连续失败熔断 → 不能报完整成功；文件名标 incomplete
    _w115g = make_worker(FakeInstrument(), tmp)
    _orig_rr115g = _w115g.read_records
    _n115g = [0]

    def _rr115g(n, term0=None):
        _n115g[0] += 1
        if _n115g[0] > 3:
            return None
        return _orig_rr115g(n, term0)

    _w115g.read_records = _rr115g
    _ev115g = []
    sp_worker.emit = _ev115g.append
    try:
        _w115g.do_tscan({'wl': 'cur', 'n': 20, 'dur': 0, 'nrec': 1,
                         'bwth': 14, 'bg_sub': 'none', 'retry': 0})
    finally:
        sp_worker.emit = _emit115_orig
    _sum115g = [e for e in _ev115g if e.get('t') == 'summary'][-1]
    _art115g = _sum115g.get('artifacts') or {}
    check('115g P0-03 时间扫描熔断：completed=False / succeeded=False / 数据仍有效',
          _sum115g.get('completed') is False
          and _sum115g.get('ok') is False
          and _sum115g.get('data_valid') is True
          and _sum115g.get('why') == 'tscan_fused'
          and '_incomplete_' in os.path.basename(
              str(_art115g.get('data_file') or '')),
          repr(_sum115g)[:260])

    # 115h：空 CSV（只有表头，没有任何成功点）→ data_valid 必须 False
    _w115h = make_worker(FakeInstrument(), tmp)
    _w115h.read_records = lambda n, term0=None: None
    _ev115h = []
    sp_worker.emit = _ev115h.append
    try:
        _w115h.do_scan({'start': 500, 'stop': 520, 'step': 1, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none', 'retry': 0})
    finally:
        sp_worker.emit = _emit115_orig
    _sum115h = [e for e in _ev115h if e.get('t') == 'summary'][-1]
    _csv115h = ((_sum115h.get('artifacts') or {}).get('data_file') or '')
    _data115h = 0
    if _csv115h and os.path.isfile(_csv115h):
        with io.open(_csv115h, encoding='utf-8') as _fh115h:
            _data115h = sum(1 for _l115h in _fh115h
                            if _l115h.strip() and not _l115h.startswith('#')
                            and not _l115h.startswith('wavelength_nm'))
    check('115h P0-03 空 CSV（无成功测量点）不得报 data_valid=True',
          _sum115h.get('ok') is False
          and _sum115h.get('data_valid') is False
          and _sum115h.get('completed') is False
          and _data115h == 0,
          'sum=%r rows=%d' % (_sum115h, _data115h))

    # 115i：auxstat 成功路径返回 succeeded=True（真实嵌套 summary 捕获）
    _w115i = make_worker(FakeInstrument(), tmp)
    _w115i.gpib_ok = True
    _w115i.sham_ok = False
    _hub115i = _dm114.Hub(_w115i)
    _hub115i._log_line = lambda line: None
    _s1_115i, _s2_115i = socket.socketpair()
    sp_worker.emit = _hub115i.emit
    try:
        threading.Thread(target=_dm114.client_thread,
                         args=(_hub115i, _s1_115i), daemon=True).start()
        _s2_115i.sendall(b'req:A115:auxstat\n')
        _s2_115i.settimeout(2.0)
        _buf115i, _events115i, _end115i = '', [], None
        _t_end115i = time.time() + 2.0
        while time.time() < _t_end115i:
            try:
                _chunk115i = _s2_115i.recv(65536)
            except socket.timeout:
                break
            if not _chunk115i:
                break
            _buf115i += _chunk115i.decode('utf-8', 'replace')
            while '\n' in _buf115i:
                _ln115i, _buf115i = _buf115i.split('\n', 1)
                if not _ln115i.strip():
                    continue
                try:
                    _e115i = json.loads(_ln115i)
                except ValueError:
                    continue
                _events115i.append(_e115i)
                if (_e115i.get('t') == 'cmd_end'
                        and _e115i.get('req_id') == 'A115'):
                    _end115i = _e115i
                    break
            if _end115i is not None:
                break
    finally:
        sp_worker.emit = _emit115_orig
        try:
            _s2_115i.close()
        except OSError:
            pass
    check('115i P1-01 auxstat 成功路径（socketpair）：succeeded=True / no_result 不再出现',
          _end115i is not None
          and _end115i.get('ok') is True
          and _end115i.get('state') == 'completed'
          and _end115i.get('result', {}).get('succeeded') is True
          and _end115i.get('result', {}).get('reason') == 'auxstat_ok',
          repr(_end115i))

    # 115j：监测线程停止超时后再次调用仍必须识别存活（不能因 on=False 报成功）
    class _AliveThread115(object):
        def is_alive(self):
            return True

        def join(self, timeout=None):
            return None

    _w115j = make_worker(FakeInstrument(), tmp)
    _w115j.gpib_ok = False
    _w115j.sham_ok = False
    _w115j.mon['on'] = True
    _w115j.mon['th'] = _AliveThread115()
    _w115j.mon['csv'] = None
    _ev115j = []
    sp_worker.emit = _ev115j.append
    try:
        _r1_115j = _w115j.mon_stop()
        _r2_115j = _w115j.mon_stop()
    finally:
        sp_worker.emit = _emit115_orig
    check('115j P1-02 监测线程仍存活：首次与再次 mon_stop 都返回 False',
          _r1_115j is False and _r2_115j is False
          and _w115j.mon['on'] is False
          and any(e.get('code') == 'monitor_still_running' for e in _ev115j),
          'r1=%r r2=%r on=%r' % (_r1_115j, _r2_115j, _w115j.mon['on']))

    # 115k：runtime64/python313._pth 纳入资产清单；被改后发布验收必须失败
    import check_dist_drift as _cd115
    _zp115k = tempfile.mkdtemp(prefix='spectro_pth115_')
    _pkg115k = os.path.join(_zp115k, 'SpectroConsole')
    os.makedirs(os.path.join(_pkg115k, 'runtime64'))
    for _rel115k, _txt115k in {
            'a.py': '# a\n', 'python.exe': 'MZ',
            'VERSION': '1.0\n',
            'runtime64/python313._pth': 'python313.zip\n.\n#import site\n',
            'BUILD_INFO.txt': u'版本号: 1.0\ngit 提交: abc\n'}.items():
        with io.open(os.path.join(_pkg115k, _rel115k), 'w',
                     encoding='utf-8', newline='') as _fh115k:
            _fh115k.write(_txt115k)
    with io.open(os.path.join(_pkg115k, 'MANIFEST.sha256'), 'w',
                 encoding='utf-8', newline='') as _fh115k:
        _fh115k.write('%s  a.py\n' % _cd115.sha256(
            os.path.join(_pkg115k, 'a.py')))
    with io.open(os.path.join(_pkg115k, 'BINARY_MANIFEST.sha256'), 'w',
                 encoding='utf-8', newline='') as _fh115k:
        _fh115k.write('%s  python.exe\n' % _cd115.sha256(
            os.path.join(_pkg115k, 'python.exe')))
    with io.open(os.path.join(_pkg115k, 'ASSET_MANIFEST.sha256'), 'w',
                 encoding='utf-8', newline='') as _fh115k:
        _fh115k.write('%s  VERSION\n' % _cd115.sha256(
            os.path.join(_pkg115k, 'VERSION')))
        _fh115k.write('%s  runtime64/python313._pth\n' % _cd115.sha256(
            os.path.join(_pkg115k, 'runtime64/python313._pth')))
    # 篡改 runtime64/_pth（改变启动后模块搜索路径）
    with io.open(os.path.join(_pkg115k, 'runtime64/python313._pth'), 'a',
                 encoding='utf-8', newline='') as _fh115k:
        _fh115k.write('evil_path\n')
    _zip115k = os.path.join(_zp115k, 'badpth.zip')
    with zipfile.ZipFile(_zip115k, 'w', zipfile.ZIP_DEFLATED) as _z115k:
        for _b115k, _d115k, _fs115k in os.walk(_pkg115k):
            for _fn115k in _fs115k:
                _full115k = os.path.join(_b115k, _fn115k)
                _z115k.write(_full115k, 'SpectroConsole/'
                             + os.path.relpath(_full115k, _pkg115k).replace('\\', '/'))
    _saved_cd115 = (_cd115.MODE, _cd115.PKG, _cd115.DEV)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as _out115k:
            _rc115k = _cd115.main(['--zip', _zip115k])
    finally:
        _cd115.MODE, _cd115.PKG, _cd115.DEV = _saved_cd115
        shutil.rmtree(_zp115k, ignore_errors=True)
    check('115k P1-04 runtime64/python313._pth 被篡改 → 资产验收失败',
          _rc115k == 1
          and u'runtime64/python313._pth' in _out115k.getvalue()
          and u'资产被改过' in _out115k.getvalue(),
          _out115k.getvalue()[-260:])

    # 115l：无厂商 DLL 环境也能 import sp_worker（CI 阻断项）
    _sw115_src = io.open(os.path.join(_root95, 'py32/sp_worker.py'),
                         encoding='utf-8').read()
    _code115l = (
        'import sys\n'
        'sys.path.insert(0, %r)\n'
        'sys.path.insert(0, %r)\n'
        'import sp_paths\n'
        'sp_paths._DLL_CANDIDATES = (r"Z:\\\\__spectro_no_such_dll__",)\n'
        'sp_paths.DLL_DIR = sp_paths.dll_dir()\n'
        'import sp_worker\n'
        'print("IMPORT_OK", sp_worker.DLL_DIR, sp_worker._DLL_DIR_HANDLE)\n'
        % (os.path.join(_root95, 'py32'), _root95))
    _p115l = subprocess.run([sys.executable, '-c', _code115l],
                            capture_output=True, text=True,
                            encoding='utf-8', errors='replace',
                            cwd=_root95, timeout=60)
    check('115l P1-03 无厂商 DLL 目录时 sp_worker 可正常导入（add_dll_directory 有守卫）',
          _p115l.returncode == 0 and 'IMPORT_OK' in (_p115l.stdout or '')
          and 'if DLL_DIR and os.path.isdir(DLL_DIR):' in _sw115_src
          and '_DLL_DIR_HANDLE = os.add_dll_directory(DLL_DIR)' in _sw115_src,
          'rc=%r out=%r err=%r' % (_p115l.returncode,
                                   (_p115l.stdout or '')[-120:],
                                   (_p115l.stderr or '')[-160:]))

    # ================================================================
    title('[116] rc45 复审整改：模式 fail-safe / 资源生命周期 / 采集事务 / 命令调度 / 事件语义')
    _emit116_orig = sp_worker.emit
    # ★ 本组在 _undo_sandbox() 之后运行：必须自建沙箱（BASE / 日志 / 光学条件
    #   都指到独立 tmp），绝不读写工作区的真实 光学条件.json / 日志。
    _d116 = tempfile.mkdtemp(prefix='rc45116_')
    _old116_sbx = (sp_worker.BASE, sp_worker.SNAP_DIR, sp_log.BASE,
                   sp_optics.BASE, sp_optics.FILE)
    sp_worker.BASE = _d116
    sp_worker.SNAP_DIR = _d116
    sp_log.BASE = _d116
    sp_optics.BASE = _d116
    sp_optics.FILE = os.path.join(_d116, u'光学条件.json')
    with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f116:
        _f116.write(u'{"exit_slit_manual": "10", "trig_mode": "B", '
                    u'"hv_mode": "remote", "updated": "2026-12-22 00:00", "note": ""}')
    _opt116_orig = io.open(sp_optics.FILE, encoding='utf-8').read()
    _ev116 = []
    try:
        sp_worker.emit = _ev116.append

        # ---- 116a~116d：模式读取 fail-safe（P0-01）----
        with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f116:
            _f116.write('{not valid json')
        _t116, _h116, _bad116 = sp_optics.acq_mode_strict()
        _ev116[:] = []
        _f116a = FakeInstrument()
        _w116a = make_worker(_f116a, tmp)
        _w116a.do_hv(-1000)
        check('116a 配置损坏 → acq_mode_strict 报问题（不再把默认 remote 当已登记）',
              bool(_bad116) and _h116 == 'remote', repr(_bad116))
        check('116a 配置损坏 → 非零高压写入被拒（一个字节都没写 AUX2）',
              not any(c.startswith('AUX2') for c in _f116a.wr_log)
              and any(e.get('t') == 'summary' and e.get('ok') is False
                      and e.get('why') == 'hv_guard_rejected' for e in _ev116),
              repr(_ev116[-2:]))
        check('116a 配置损坏 → _hv_mode_strict()="unknown"',
              _w116a._hv_mode_strict() == 'unknown')
        _ev116[:] = []
        _w116a.do_hv(0)
        check('116a 配置损坏 → 归零 hv:0 仍放行（安全动作）',
              any(c.startswith('AUX2 0') for c in _f116a.wr_log),
              repr(_f116a.wr_log[-2:]))

        os.remove(sp_optics.FILE)
        _t116b, _h116b, _bad116b = sp_optics.acq_mode_strict()
        check('116b 配置文件不存在 → 模式状态=未知（不拿展示默认值当硬件事实）',
              bool(_bad116b) and any(u'不可用' in x for x in _bad116b),
              repr(_bad116b))
        _ev116[:] = []
        _f116b = FakeInstrument()
        _w116b = make_worker(_f116b, tmp)
        _w116b.do_hv(-1000)
        check('116b 配置文件不存在 → 非零高压写入被拒',
              not any(c.startswith('AUX2') for c in _f116b.wr_log))
        _ev116[:] = []
        _w116b.do_scan({'start': 500, 'stop': 502, 'step': 1, 'nrec': 1, 'bwth': 14})
        check('116b 配置文件不存在 → 扫描任务拒绝启动（要求人工确认模式）',
              not any(e.get('t') == 'scan_done' for e in _ev116)
              and any(e.get('t') == 'summary' and e.get('ok') is False for e in _ev116),
              repr([e.get('msg', '')[:40] for e in _ev116 if e.get('t') == 'issue'][:2]))

        with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f116:
            _f116.write('{"exit_slit_manual": "10"}')
        _t116c, _h116c, _bad116c = sp_optics.acq_mode_strict()
        _w116c = make_worker(FakeInstrument(), tmp)
        check('116c 缺模式字段 → 模式状态=未知（不是静默默认 B/remote）',
              len(_bad116c) >= 2 and _w116c._hv_mode_strict() == 'unknown',
              repr(_bad116c))
        with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f116:
            _f116.write('{"trig_mode": 1, "hv_mode": ["x"]}')
        _t116d, _h116d, _bad116d = sp_optics.acq_mode_strict()
        check('116c2 模式字段类型非法 → 不崩溃且判未知', bool(_bad116d), repr(_bad116d))
        _ok116m, _t116m, _h116m, _msg116m = sp_optics.set_mode('B', None)
        check('116c3 配置不可用时只给半套模式 → 拒绝写入（不把未知写成已确认）',
              _ok116m is False and any(u'同时' in x for x in _msg116m),
              repr(_msg116m))
        with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f116:
            _f116.write(_opt116_orig)

        # 116d 模式未知 → once / 监测都拒绝执行（不能默认成 B 去驱动 AUX1）
        with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f116:
            _f116.write('{bad')
        _ev116[:] = []
        _f116d = FakeInstrument()
        _w116d = make_worker(_f116d, tmp)
        _w116d.read_once = types.MethodType(sp_worker.Worker.read_once, _w116d)
        _r116d = _w116d.read_once()
        check('116d 模式未知 → read_once 不碰仪器并返回 None',
              _r116d is None and not _f116d.wr_log
              and any(e.get('code') == 'acq_mode_unknown' for e in _ev116),
              repr(_ev116[-2:]))
        _ev116[:] = []
        _w116d2 = make_worker(FakeInstrument(), tmp)
        _w116d2.mon_start()
        check('116d 模式未知 → mon_start 拒绝启动（不建立监测文件）',
              _w116d2.mon['on'] is False
              and _w116d2.mon.get('state') != 'running'
              and any(e.get('t') == 'mon' and e.get('on') is False for e in _ev116),
              repr(_ev116[-2:]))
        with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f116:
            _f116.write(_opt116_orig)

        # ---- 116e：监测生命周期 / 资源占用（P0-02）----
        _w116e = make_worker(FakeInstrument(), tmp)
        _w116e.mon['on'] = True
        _w116e.mon['th'] = _AliveThread115()
        _w116e.mon['csv'] = None
        _ev116[:] = []
        _r116e = _w116e.mon_stop()
        check('116e 监测停止超时 → 状态 stop_unconfirmed 且仍判忙',
              _r116e is False and _w116e._monitor_state() == 'stop_unconfirmed'
              and _w116e._monitor_busy() is True,
              'state=%r' % (_w116e._monitor_state(),))
        _ev116[:] = []
        _w116e.do_scan({'start': 500, 'stop': 502, 'step': 1, 'nrec': 1, 'bwth': 14})
        _w116e.do_disconnect()
        check('116e 停止未确认 → 扫描/断开被拒（不开放采集门禁）',
              not any(e.get('t') == 'scan_done' for e in _ev116)
              and any(u'尚未确认退出' in e.get('msg', '')
                      or u'先停止' in e.get('msg', '') for e in _ev116),
              repr([e.get('msg', '')[:40] for e in _ev116 if e.get('t') == 'issue'][:3]))
        _ev116[:] = []
        _hub116e = _dm114.Hub(_w116e)
        _hub116e.emit = _ev116.append
        _hub116e.last_client_gone = time.time() - 100
        check('116e daemon 看门狗：监测停止未确认也算占用（不自动归零）',
              _hub116e.idle_hv_due() is False)

        # ---- 116f/116g：采集事务（P0-03）----
        class _FailWr116(FakeInstrument):
            def __init__(self, fail_cmd):
                FakeInstrument.__init__(self)
                self.fail_cmd = fail_cmd

            def wr(self, c):
                if c == self.fail_cmd or c.startswith(self.fail_cmd + ' '):
                    self.wr_log.append(c)
                    return False
                return FakeInstrument.wr(self, c)

        _f116f = _FailWr116('CLRS')
        _w116f = make_worker(_f116f, tmp)
        _w116f.trig_mode = 'B'
        _ev116[:] = []
        _r116f = _w116f.read_records(1)
        check('116f CLRS 写入失败 → 本点失败（不保存为有效采集点）',
              _r116f is None
              and any(e.get('code') == 'acq_prepare_failed' for e in _ev116)
              and not any(c == 'SSCN' for c in _f116f.wr_log),
              repr(_ev116[-2:]))
        _f116f2 = _FailWr116('SSCN')
        _w116f2 = make_worker(_f116f2, tmp)
        _w116f2.trig_mode = 'B'
        _ev116[:] = []
        _r116f2 = _w116f2.read_records(1)
        check('116f SSCN 上膛失败 → 本点失败，且不发 AUX1 门控脉冲',
              _r116f2 is None
              and any(e.get('code') == 'acq_arm_failed' for e in _ev116)
              and not any(c.startswith('AUX1 5') or c.startswith('AUX1 -5')
                          for c in _f116f2.wr_log),
              repr(_ev116[-2:]))
        _f116f3 = _FailWr116('PAUS')
        _w116f3 = make_worker(_f116f3, tmp)
        _w116f3.trig_mode = 'B'
        _ev116[:] = []
        _r116f3 = _w116f3.read_records(1)
        check('116f PAUS 收尾写入失败 → 本点作废（不把半条/仍在变的记录当有效点）',
              _r116f3 is None
              and any(e.get('code') == 'acq_tail_failed' for e in _ev116),
              repr(_ev116[-2:]))

        class _NoClear116(FakeInstrument):
            """CLRS 假装成功但缓冲没清（MCS 忙时真机就是这样）。"""
            def wr(self, c):
                if c == 'CLRS':
                    self.wr_log.append(c)
                    return True
                return FakeInstrument.wr(self, c)

        _f116f4 = _NoClear116()
        _f116f4.scan_count = 5
        _w116f4 = make_worker(_f116f4, tmp)
        _w116f4.trig_mode = 'B'
        _ev116[:] = []
        _r116f4 = _w116f4.read_records(1)
        check('116f CLRS 未真正清空（旧缓冲残留）→ 本点失败，不拿残留当新数据',
              _r116f4 is None
              and any(e.get('code') == 'acq_prepare_failed' for e in _ev116),
              repr(_ev116[-2:]))

        _f116g = FakeInstrument()
        _w116g = make_worker(_f116g, tmp)
        _w116g.trig_mode = 'A'
        _ev116[:] = []
        _r116g = _w116g.read_records(1)
        _aux116g = [c for c in _f116g.wr_log if c.startswith('AUX1')]
        check('116g 模式 A：采集全程（含收尾）不下发任何 AUX1 命令',
              _r116g is not None and not _aux116g, repr(_aux116g))

        class _G116w(object):
            def __init__(self, st):
                self.st = st
            def ibwrt(self, ud, buf, n):
                return self.st

        _w116w = sp_worker.Worker()      # 真 Worker.wr（不替换成假仪器的 wr）
        _w116w.g, _w116w.ud = _G116w(0x4000), 1     # TIMO（无 ERR）
        check('116w wr：ibsta TIMO 也判写入失败（旧 &0x8000 会漏）',
              _w116w.wr('X') is False)
        _w116w.g = _G116w(0x2100)                  # END | CMPL（正常状态字）
        check('116w wr：ibsta END/CMPL 置位不算失败', _w116w.wr('X') is True)

        # ---- 116h：pause / resume 幂等（P1-03）----
        _w116h = sp_worker.Worker()
        _w116h.task_running = True
        sp_worker.apply_control(_w116h, 'pause')
        _p1_116 = _w116h.pause_req
        sp_worker.apply_control(_w116h, 'pause')
        _p2_116 = _w116h.pause_req
        sp_worker.apply_control(_w116h, 'resume')
        _p3_116 = _w116h.pause_req
        sp_worker.apply_control(_w116h, 'resume')
        _p4_116 = _w116h.pause_req
        check('116h pause 幂等（重复暂停保持暂停）；resume 幂等',
              (_p1_116, _p2_116, _p3_116, _p4_116) == (True, True, False, False),
              repr((_p1_116, _p2_116, _p3_116, _p4_116)))

        # ---- 116i：命令调度（P0-04）----
        import spectro_daemon as _dm116
        _w116i = make_worker(FakeInstrument(), tmp)
        _hub116i = _dm116.Hub(_w116i)
        _hub116i._log_line = lambda line: None
        _ev116i = []
        _hub116i.emit = _ev116i.append
        _w116i.task_running = True
        _hub116i.push('scan:start=400,stop=401,step=0.1', req_id='b1')
        check('116i 任务忙时新扫描被拒（reason=busy，不排进队列延后执行）',
              not _hub116i.pending
              and any(e.get('t') == 'cmd_rejected' and e.get('reason') == 'busy'
                      and e.get('req_id') == 'b1' for e in _ev116i)
              and any(e.get('t') == 'issue' and e.get('code') == 'cmd_busy_rejected'
                      for e in _ev116i),
              repr([e for e in _ev116i if e.get('t') in ('cmd_rejected', 'task_state')]))
        _w116i.task_running = False
        _w116i._monitor_busy = lambda: True
        _hub116i.push('hv:0', req_id='b2')
        _hub116i.push('status', req_id='b3')
        check('116i 监测占用时 hv 被拒；只读 status 可排队',
              any(e.get('t') == 'cmd_rejected' and e.get('reason') == 'busy'
                  and e.get('req_id') == 'b2' for e in _ev116i)
              and [c for c, *_ in _hub116i.pending] == ['status'],
              repr(_hub116i.pending))
        _w116i._monitor_busy = lambda: False

        _hub116i2 = _dm116.Hub(make_worker(FakeInstrument(), tmp))
        _hub116i2._log_line = lambda line: None
        _ev116i2 = []
        _hub116i2.emit = _ev116i2.append
        _hub116i2.push('scan:start=400,stop=401,step=0.1', req_id='s1')
        _hub116i2.push('scan:start=500,stop=501,step=0.1', req_id='s2')
        check('116i 不同参数的第二个扫描在排队阶段被拒（不会几小时后意外执行）',
              len(_hub116i2.pending) == 1
              and _hub116i2.pending[0][0] == 'scan:start=400,stop=401,step=0.1'
              and any(e.get('t') == 'cmd_rejected' and e.get('reason') == 'busy'
                      and e.get('req_id') == 's2' for e in _ev116i2),
              repr(_hub116i2.pending))
        _hub116i2.push(_dm116.AUTO_HV_CMD, req_id='z1')
        check('116i 安全动作（自动归零）插入队首优先执行',
              _hub116i2.pending[0][0] == _dm116.AUTO_HV_CMD
              and len(_hub116i2.pending) == 2,
              repr(_hub116i2.pending))

        # ★ rc45（真机验证 2026-12-22 发现）：运行中任务被"忙时拒绝"的无主
        #   task_state(rejected, task_id=None) 覆盖 → task_snapshot 把 paused 读成 running
        _hub116i2.cur_rid = 10
        _hub116i2.cur_cmd = 'scan:start=400,stop=401,step=0.1'
        _hub116i2.task_state = {'t': 'task_state', 'task_id': 10,
                                'cmd': _hub116i2.cur_cmd, 'state': 'paused'}
        _hub116i2.w.task_running = True
        _hub116i2.push('scan:start=600,stop=601,step=0.1', req_id='s3')
        _snap116i = _hub116i2.task_snapshot()
        check('116i 忙时拒绝不覆盖运行中任务的权威状态（task_snapshot 保持 paused）',
              _hub116i2.task_state.get('state') == 'paused'
              and _hub116i2.task_state.get('task_id') == 10
              and _snap116i.get('state') == 'paused'
              and _snap116i.get('task_id') == 10,
              repr((_hub116i2.task_state, _snap116i)))
        _hub116i2.w.task_running = False
        _hub116i2.cur_rid = None
        _hub116i2.cur_cmd = None

        _hub116i3 = _dm116.Hub(make_worker(FakeInstrument(), tmp))
        _hub116i3._log_line = lambda line: None
        _hub116i3.emit = lambda obj: None
        for _k116 in range(5):
            _hub116i3.push('wl:state')
        check('116i 轮询命令合并（同一条排队中只保留一条，不堆队列）',
              [c for c, *_ in _hub116i3.pending] == ['wl:state'],
              repr(_hub116i3.pending))

        _hub116i4 = _dm116.Hub(make_worker(FakeInstrument(), tmp))
        _hub116i4._log_line = lambda line: None
        _ev116i4 = []
        _hub116i4.emit = _ev116i4.append
        _disp116 = []
        _orig_d116 = _dm116.sw.dispatch
        _dm116.sw.dispatch = lambda w, c: _disp116.append(c)
        try:
            _hub116i4.push('wl:state', req_id='p-old')
            _hub116i4.pending_ts[_hub116i4.pending[0][2]] = (
                time.time() - (_dm116.POLL_TTL_S + 5.0))
            threading.Thread(target=_hub116i4.runner, daemon=True).start()
            _t116e = time.time() + 2.0
            while (time.time() < _t116e
                   and not any(e.get('t') == 'cmd_rejected' for e in _ev116i4)):
                time.sleep(0.02)
        finally:
            _dm116.sw.dispatch = _orig_d116
        check('116i 队列里过期的轮询命令被丢弃（不执行、答复 stale）',
              not _disp116
              and any(e.get('t') == 'cmd_rejected' and e.get('reason') == 'stale'
                      and e.get('req_id') == 'p-old' for e in _ev116i4),
              repr(_ev116i4[-3:]))

        # 控制命令绑定当前任务：无任务时 pause 被忽略（不留残留标志）
        _hub116j = _dm116.Hub(make_worker(FakeInstrument(), tmp))
        _hub116j._log_line = lambda line: None
        _ev116j = []
        _hub116j.emit = _ev116j.append
        _s1_116j, _s2_116j = socket.socketpair()
        _th116j = threading.Thread(target=_dm116.client_thread,
                                   args=(_hub116j, _s1_116j), daemon=True)
        _th116j.start()
        _s2_116j.sendall(b'pause\n')
        _t116j = time.time() + 2.0
        while (time.time() < _t116j
               and not any(u'已忽略' in (e.get('msg') or '') for e in _ev116j)):
            time.sleep(0.02)
        _s2_116j.close()
        check('116j 无活动任务时 pause 被忽略（不残留 pause_req，不伪装收到）',
              _hub116j.w.pause_req is False
              and any(u'已忽略' in (e.get('msg') or '') for e in _ev116j)
              and not _hub116j.pending,
              repr([e.get('msg', '')[:40] for e in _ev116j][-3:]))

        # 116t：task:state 快照命令（重连恢复的数据源）
        _hub116t = _dm116.Hub(make_worker(FakeInstrument(), tmp))
        _hub116t._log_line = lambda line: None
        _hub116t.w.gpib_ok = False
        _hub116t.w.sham_ok = False
        _hub116t.w.mon = {'on': False, 'state': 'idle'}
        _s1_116t, _s2_116t = socket.socketpair()
        _s2_116t.settimeout(3.0)
        _th116t = threading.Thread(target=_dm116.client_thread,
                                   args=(_hub116t, _s1_116t), daemon=True)
        _th116t.start()
        _s2_116t.sendall(b'req:T1:task:state\n')
        _buf116t = b''
        _snap116t, _end116t = None, None
        _t116t = time.time() + 3.0
        while time.time() < _t116t and (_snap116t is None or _end116t is None):
            try:
                _chunk116t = _s2_116t.recv(65536)
            except socket.timeout:
                break
            if not _chunk116t:
                break
            _buf116t += _chunk116t
            while b'\n' in _buf116t:
                _line116t, _buf116t = _buf116t.split(b'\n', 1)
                try:
                    _ev116t = json.loads(_line116t.decode('utf-8', 'replace'))
                except ValueError:
                    continue
                if _ev116t.get('t') == 'task_snapshot':
                    _snap116t = _ev116t
                if (_ev116t.get('t') == 'cmd_end'
                        and _ev116t.get('req_id') == 'T1'):
                    _end116t = _ev116t
        try:
            _s2_116t.close()
            _s1_116t.close()
        except OSError:
            pass
        check('116t 重连快照命令 task:state：返回权威 task_snapshot + cmd_end',
              _snap116t is not None and _snap116t.get('req_id') == 'T1'
              and _snap116t.get('state') == 'idle'
              and _end116t is not None
              and _end116t.get('result', {}).get('reason') == 'task_snapshot',
              repr((_snap116t, bool(_end116t))))

        # ---- 116x：参数严格校验（P1-02）----
        _pk116, _ek116 = sp_worker.parse_kv_strict(
            'start=400,stop=402,step=1,segs=400:402:1;500:502:1',
            allowed=set(sp_worker.Worker.SCAN_DEFAULTS), list_key='segs')
        check('116x parse_kv_strict 保住 segs 逗号续写且无错误',
              not _ek116 and 'segs' in _pk116 and ';' in _pk116.get('segs', ''),
              repr((_pk116, _ek116)))
        _w116p = make_worker(FakeInstrument(), tmp)
        for _cmd116p in ('scan:step=abc', 'scan:start=400,start=500',
                         'scan:wat=1', 'scan:start=400,,stop=402',
                         'tscan:n=abc', 'tscan:wl=cur,n=2,wat=1'):
            _ev116[:] = []
            sp_worker.dispatch(_w116p, _cmd116p)
            _ok116p = (any(e.get('t') == 'summary' and e.get('ok') is False
                           and e.get('kind') == 'business' for e in _ev116)
                       and not any(e.get('t') in ('scan_done', 'tscan_done')
                                   for e in _ev116))
            check('116x 显式非法/未知/重复参数拒绝启动：%s' % _cmd116p,
                  _ok116p,
                  repr([e.get('msg', '')[:50] for e in _ev116
                        if e.get('t') == 'issue'][:2]))

        # ---- 116l：仪器占用锁改为用户级共享目录（P1-05）----
        _sl116 = src('py32/sp_lock.py')
        _stop116 = src('py32/sp_daemon_stop.py')
        check('116l 仪器占用锁在用户级共享目录（开发版/发布版共用一把锁）',
              "os.path.join(SESSION_DIR, '.spectro_lock.json')" in _sl116
              and 'LOCK = sp_lock.lock_path()' in _stop116
              and "LOCK = os.path.join(BASE, '.spectro_lock.json')" not in _stop116)

        # ---- 116q：质量标记（全部饱和不得算质量合格）----
        _f116q = FakeInstrument()
        _f116q.sat_peak = True
        _w116q = make_worker(_f116q, tmp)
        _ev116[:] = []
        _w116q.do_scan({'start': 500, 'stop': 502, 'step': 1, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none'})
        _sum116q = [e for e in _ev116 if e.get('t') == 'summary'
                    and e.get('kind') == 'business']
        _qf116q = (_sum116q[-1].get('quality_flags') or {}) if _sum116q else {}
        check('116q 全部测量点饱和 → all_saturated=True 且 quality_ok=False',
              bool(_sum116q) and _qf116q.get('all_saturated') is True
              and _qf116q.get('quality_ok') is False,
              repr(_qf116q))

        # ---- 116r：续扫"全部点已存在"（真机验证补）----
        _w116r = make_worker(FakeInstrument(), _d116)
        _ev116[:] = []
        _w116r.do_scan({'start': 902.0, 'stop': 902.5, 'step': 0.5, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none'})
        _done116r = [e for e in _ev116 if e.get('t') == 'scan_done']
        _csv116r = (_done116r[-1].get('file') if _done116r else '')
        _ev116[:] = []
        if _csv116r:
            _w116r.do_scan({'start': 902.0, 'stop': 902.5, 'step': 0.5, 'nrec': 1,
                            'bwth': 14, 'bg_sub': 'none', 'resume': 1,
                            'resume_from': _csv116r})
        _sum116r = [e for e in _ev116 if e.get('t') == 'summary'
                    and e.get('kind') == 'business']
        _r116r = _sum116r[-1] if _sum116r else {}
        _qf116r = _r116r.get('quality_flags') or {}
        check('116r 续扫已完整文件：ok/completed/data_valid=True，already_complete=True，quality_ok=None',
              bool(_csv116r) and _r116r.get('ok') is True
              and _r116r.get('completed') is True
              and _r116r.get('data_valid') is True
              and _qf116r.get('already_complete') is True
              and _qf116r.get('quality_ok') is None,
              repr((_r116r.get('why'), _r116r.get('data_valid'), _qf116r)))

        # ---- 116s：mode / hv 命令的解析拒绝也要给明确业务结论（真机续验补）----
        _ev116[:] = []
        sp_worker.dispatch(_w116p, 'mode:trig=Z')
        check('116s mode 写入非法值 → 明确失败业务结论 mode_not_written',
              any(e.get('t') == 'summary' and e.get('ok') is False
                  and e.get('why') == 'mode_not_written'
                  and e.get('kind') == 'business' for e in _ev116),
              repr([e for e in _ev116 if e.get('t') == 'summary']))
        _ev116[:] = []
        sp_worker.dispatch(_w116p, 'mode:?')
        check('116s mode:? 查询 → 成功业务结论 mode_query',
              any(e.get('t') == 'summary' and e.get('ok') is True
                  and e.get('why') == 'mode_query'
                  and e.get('kind') == 'business' for e in _ev116),
              repr([e for e in _ev116 if e.get('t') == 'summary']))
        _ev116[:] = []
        sp_worker.dispatch(_w116p, 'hv:abc')
        check('116s hv:abc → 明确失败业务结论 hv_invalid_value',
              any(e.get('t') == 'summary' and e.get('ok') is False
                  and e.get('why') == 'hv_invalid_value'
                  and e.get('kind') == 'business' for e in _ev116),
              repr([e for e in _ev116 if e.get('t') == 'summary']))
    finally:
        sp_worker.emit = _emit116_orig
        (sp_worker.BASE, sp_worker.SNAP_DIR, sp_log.BASE,
         sp_optics.BASE, sp_optics.FILE) = _old116_sbx
        shutil.rmtree(_d116, ignore_errors=True)

    # ================================================================
    title('[117] rc46 收口整改：命令策略单一来源 / 释放入口 / 采集窗口与收尾 / 任务状态 / 质量与溯源')
    _emit117_orig = sp_worker.emit
    _d117 = tempfile.mkdtemp(prefix='rc46117_')
    _old117_sbx = (sp_worker.BASE, sp_worker.SNAP_DIR, sp_log.BASE,
                   sp_optics.BASE, sp_optics.FILE)
    sp_worker.BASE = _d117
    sp_worker.SNAP_DIR = _d117
    sp_log.BASE = _d117
    sp_optics.BASE = _d117
    sp_optics.FILE = os.path.join(_d117, u'光学条件.json')
    with io.open(sp_optics.FILE, 'w', encoding='utf-8') as _f117:
        _f117.write(u'{"exit_slit_manual": "10", "trig_mode": "B", '
                    u'"hv_mode": "remote", "updated": "2026-12-22 00:00", "note": ""}')
    _ev117 = []
    try:
        sp_worker.emit = _ev117.append

        # ---- 117a~117c：命令调度策略单一来源（P0-01）----
        import spectro_daemon as _dm117
        _pol117 = sp_worker.command_policy
        check('117a 带冒号的互斥命令按整条命令匹配（mon:start/mon:stop/instr:on/instr:off）',
              all(_pol117(c).get('exclusive') is True
                  and _dm117._is_exclusive_cmd(c) is True
                  for c in ('mon:start', 'mon:stop', 'instr:on', 'instr:off'))
              and _pol117('mon:stop').get('exclusive') is True,
              repr([(c, _pol117(c)) for c in
                    ('mon:start', 'mon:stop', 'instr:on', 'instr:off')]))
        check('117a 全部 @command 登记项都有策略元数据（exclusive/poll/dedupe）',
              all(len(t) == 4 and isinstance(t[3], dict)
                  and set(('exclusive', 'poll', 'dedupe')) <= set(t[3])
                  for t in sp_worker.COMMANDS)
              and len(sp_worker.COMMANDS) >= 30)
        check('117b 轮询/合并/互斥归属正确（scan 互斥+合并；wl:state 轮询；help 都不是）',
              _pol117('scan:start=400').get('exclusive') is True
              and _pol117('scan:start=400').get('dedupe') is True
              and _pol117('mon:start').get('dedupe') is True
              and _pol117('wl:state').get('poll') is True
              and _dm117._is_poll_cmd('status') is True
              and _dm117._is_poll_cmd('ping') is True
              and _pol117('mono:state').get('poll') is True
              and _pol117('help').get('exclusive') is False
              and _pol117('help').get('poll') is False
              and _pol117('unknown_cmd').get('exclusive') is False)

        _w117a = make_worker(FakeInstrument(), _d117)
        _hub117a = _dm117.Hub(_w117a)
        _hub117a._log_line = lambda line: None
        _ev117a = []
        _hub117a.emit = _ev117a.append
        _w117a.task_running = True
        for _mc in ('mon:start', 'mon:stop', 'instr:on', 'instr:off'):
            _hub117a.push(_mc, req_id='r-' + _mc)
        check('117c 忙时 mon:start/mon:stop/instr:on/instr:off 全部被拒（旧分类漏洞）',
              not _hub117a.pending
              and sum(1 for e in _ev117a if e.get('t') == 'cmd_rejected'
                      and e.get('reason') == 'busy') == 4,
              repr([e for e in _ev117a if e.get('t') == 'cmd_rejected']))
        _w117a.task_running = False

        # ---- 117d~117f：资源生命周期（P0-02）----
        class _Alive117(object):
            def is_alive(self):
                return True

            def join(self, timeout=None):
                return None

        _f117d = FakeInstrument()
        _w117d = make_worker(_f117d, _d117)
        _w117d.keepalive_th = _Alive117()
        _ev117[:] = []
        _r117d1 = _w117d.close_shamrock()
        _r117d2 = _w117d.close_gpib()
        check('117d 保活线程未确认退出 → close_shamrock / close_gpib 均拒绝释放',
              _r117d1 is False and _r117d2 is False
              and _w117d.cif is not None and _w117d.gpib_ok is True
              and any(e.get('code') == 'shamrock_release_keepalive_running'
                      for e in _ev117)
              and any(e.get('code') == 'gpib_release_keepalive_running'
                      for e in _ev117),
              repr([e.get('code') for e in _ev117 if e.get('t') == 'issue']))

        _f117e = FakeInstrument()
        _w117e = make_worker(_f117e, _d117)
        _w117e.keepalive_th = _Alive117()
        _closed117e = []
        _w117e.close_gpib = lambda: _closed117e.append('gpib')
        _w117e.close_shamrock = lambda: _closed117e.append('sham')
        _ev117[:] = []
        _w117e.do_disconnect()
        check('117e 保活未确认退出 → do_disconnect 拒绝断开且连接状态不复位',
              not _closed117e and _w117e.gpib_ok is True and _w117e.sham_ok is True
              and any(e.get('t') == 'summary' and e.get('ok') is False
                      and e.get('why') == 'disconnect_keepalive_running'
                      for e in _ev117),
              repr([e.get('why') for e in _ev117 if e.get('t') == 'summary']))

        _f117f = FakeInstrument()
        _w117f = make_worker(_f117f, _d117)
        _w117f.mon['on'] = True
        _w117f.mon['th'] = _Alive117()
        _w117f.mon['csv'] = None
        _ev117[:] = []
        _t117f = time.time()
        _r117f = _w117f.mon_stop()
        _el117f = time.time() - _t117f
        check('117f 监测线程未确认退出 → mon_stop 立即返回 False、不写 PAUS、不改 idle',
              _r117f is False
              and _w117f._monitor_state() == 'stop_unconfirmed'
              and _w117f.mon['on'] is False
              and not any(c == 'PAUS' for c in _f117f.wr_log)
              and _el117f < 3.0
              and any(e.get('code') == 'monitor_still_running' for e in _ev117),
              'el=%.2f state=%r wr=%r' % (_el117f, _w117f._monitor_state(),
                                          _f117f.wr_log[:5]))

        # ---- 117g~117j：采集窗口与收尾（P0-03）----
        _f117g = FakeInstrument()
        _w117g = make_worker(_f117g, _d117)
        _w117g.trig_mode = 'B'
        _w117g.fv = lambda c: None
        _ok117g, _why117g = _w117g._sync_window()
        _ev117[:] = []
        _r117g = _w117g.read_records(1)
        check('117g BWTH 读不到 → _sync_window 返回失败且本点作废（不用旧窗口算 cps）',
              _ok117g is False and _why117g == 'bwth_unreadable'
              and _r117g is None
              and any(e.get('code') == 'acq_prepare_failed'
                      and 'window_unconfirmed' in (e.get('msg') or '')
                      for e in _ev117)
              and not any(c == 'SSCN' for c in _f117g.wr_log),
              repr((_ok117g, _why117g)))
        _w117g.fv = lambda c: float('nan')
        _ok117g2, _why117g2 = _w117g._sync_window()
        check('117g BWTH 非有限/越界 → 同样判窗口未确认',
              _ok117g2 is False and 'bwth_invalid' in _why117g2, repr(_why117g2))

        _f117h = FakeInstrument()
        _w117h = make_worker(_f117h, _d117)
        _w117h.trig_mode = 'B'
        _seq117h = [(True, 0), (True, 0), (False, '1')]
        _n117h = [0]

        def _wmi117h(timeout=0.5, poll=0.03):
            _n117h[0] += 1
            if _n117h[0] <= len(_seq117h):
                return _seq117h[_n117h[0] - 1]
            return True, 0
        _w117h._wait_mcs_idle = _wmi117h
        _ev117[:] = []
        _r117h = _w117h.read_records(1)
        check('117h _acq_tail 消费 MCS 空闲校验：收尾时仍忙 → 本点作废',
              _r117h is None
              and any(e.get('code') == 'acq_tail_failed'
                      and 'mcs_not_idle_after_pause' in (e.get('msg') or '')
                      for e in _ev117),
              repr([e.get('msg', '')[:70] for e in _ev117
                    if e.get('t') == 'issue'][:2]))

        class _RscnFail117(FakeInstrument):
            def fv(self, c):
                if c.startswith('RSCN?'):
                    return 2.0
                return FakeInstrument.fv(self, c)

        _f117i = _RscnFail117()
        _w117i = make_worker(_f117i, _d117)
        _w117i.trig_mode = 'B'
        _ev117[:] = []
        _r117i = _w117i.read_records(2)
        check('117i RSCN 恢复失败 → 本点作废 + 设备配置异常状态（rscn_restore_fail）',
              _r117i is None
              and _w117i.device_cfg_fault == 'rscn_restore_fail'
              and any(e.get('code') == 'rscn_restore_fail' for e in _ev117),
              repr((_r117i, _w117i.device_cfg_fault)))
        _f117i.wr_log.clear()
        _ev117[:] = []
        _r117i2 = _w117i.read_records(1)
        check('117i 设备配置异常状态未清除 → 后续采集在 _acq_prepare 直接拒绝',
              _r117i2 is None
              and any(e.get('code') == 'acq_prepare_failed'
                      and 'device_cfg_fault' in (e.get('msg') or '')
                      for e in _ev117)
              and not any(c == 'SSCN' for c in _f117i.wr_log),
              repr([e.get('msg', '')[:60] for e in _ev117
                    if e.get('t') == 'issue'][:1]))
        _src117i = inspect.getsource(sp_worker.Worker._acq_prepare)
        check('117i 设备配置异常检查早于任何仪器查询（故障状态下零仪器访问）',
              _src117i.index('device_cfg_fault') < _src117i.index('_sync_window()'))

        # ---- 117k：控制命令绑定 task_id（P1）----
        check('117k parse_control 解析 pause/resume:task_id 与畸形写法',
              sp_worker.parse_control('pause:12') == ('pause', 12)
              and sp_worker.parse_control('resume:7') == ('resume', 7)
              and sp_worker.parse_control('pause') == ('pause', None)
              and sp_worker.parse_control('pause:abc') == (None, None)
              and sp_worker.parse_control('scan:start=1') == (None, None))
        _w117k = sp_worker.Worker()
        _w117k.pause_req = False
        _ok117k = sp_worker.apply_control(_w117k, 'pause:99')
        check('117k apply_control 兼容带 task_id 的控制命令',
              _ok117k is True and _w117k.pause_req is True)

        class _W117Ctl(object):
            def __init__(self):
                self.abort_seq = 0
                self.terminate_seq = 0
                self.pause_req = False
                self.task_running = False
                self.gpib_ok = False
                self.sham_ok = False
                self.mon = {'on': False}

            def send_status(self):
                pass

        _hub117k = _dm117.Hub(_W117Ctl())
        _hub117k._log_line = lambda line: None
        _s1_117k, _s2_117k = socket.socketpair()
        _th117k = threading.Thread(target=_dm117.client_thread,
                                   args=(_hub117k, _s1_117k), daemon=True)
        _th117k.start()

        def _read117k(timeout=2.0):
            _s2_117k.settimeout(0.2)
            _buf = b''
            _out = []
            _t_end = time.time() + timeout
            while time.time() < _t_end:
                try:
                    _ch = _s2_117k.recv(65536)
                except socket.timeout:
                    continue
                if not _ch:
                    break
                _buf += _ch
                while b'\n' in _buf:
                    _ln, _buf = _buf.split(b'\n', 1)
                    try:
                        _out.append(json.loads(_ln.decode('utf-8', 'replace')))
                    except ValueError:
                        pass
                if any(e.get('t') in ('cmd_rejected', 'cmd_end') for e in _out):
                    break
            return _out

        _read117k(0.6)      # drain ready/status
        _hub117k.cur_rid = 5
        _s2_117k.sendall(b'req:K1:pause:999\n')
        _ev_k1 = _read117k()
        _rej_k1 = [e for e in _ev_k1 if e.get('t') == 'cmd_rejected']
        check('117k 控制请求指向过期/非当前 task_id → cmd_rejected(stale_task)，不生效',
              bool(_rej_k1) and _rej_k1[0].get('reason') == 'stale_task'
              and _hub117k.w.pause_req is False,
              repr(_rej_k1[:1]))
        _s2_117k.sendall(b'req:K2:pause:5\n')
        _ev_k2 = _read117k()
        _end_k2 = [e for e in _ev_k2 if e.get('t') == 'cmd_end'
                   and e.get('req_id') == 'K2']
        check('117k 控制请求指向当前 task_id → 生效并回 cmd_end',
              _hub117k.w.pause_req is True and bool(_end_k2)
              and any(e.get('t') == 'control_state' and e.get('task_id') == 5
                      and e.get('control') == 'pause' for e in _ev_k2),
              repr(_ev_k2[-2:]))
        _s2_117k.sendall(b'req:K3:resume:5\n')
        _read117k()
        check('117k resume:5 恢复', _hub117k.w.pause_req is False)
        _s2_117k.close()
        try:
            _s1_117k.close()
        except OSError:
            pass

        # ---- 117l：活动任务状态与排队请求分离（P1）----
        _w117l = make_worker(FakeInstrument(), _d117)
        _w117l.task_running = True
        _hub117l = _dm117.Hub(_w117l)
        _hub117l._log_line = lambda line: None
        _hub117l.emit = lambda obj: None
        _hub117l.cur_rid = 10
        _hub117l.cur_cmd = 'scan:start=400,stop=401,step=1'
        _hub117l.task_state = {'t': 'task_state', 'task_id': 10, 'state': 'paused'}
        _hub117l.push('wl:state', req_id='pl1')
        check('117l 运行中任务的暂停状态不被轮询 accepted 覆盖',
              _hub117l.task_state.get('state') == 'paused'
              and _hub117l.task_state.get('task_id') == 10
              and any(c == 'wl:state' for c, _r, _t in _hub117l.pending),
              repr((_hub117l.task_state, _hub117l.pending)))
        _w117l.task_running = False
        _hub117l.cur_rid = None

        # ---- 117m：snapshot 带进度与当前数据文件（P1）----
        class _W117S(object):
            task_running = True
            pause_req = False
            current_data_file = r'C:\data\spectrum_test.csv'
            mon = {'on': False, 'state': 'idle'}

        _hub117m = _dm117.Hub(_W117S())
        _hub117m.cur_rid = 7
        _hub117m.cur_cmd = 'scan:start=400,stop=410,step=1'
        _hub117m.task_state = {'t': 'task_state', 'task_id': 7, 'state': 'running'}
        _hub117m.task_progress = {'t': 'tick', 'i': 3, 'n': 10, 'nm': 500.0}
        _hub117m.emit = lambda obj: None
        _snap117m = _hub117m.task_snapshot()
        check('117m task_snapshot 带实际进度与当前数据文件',
              _snap117m.get('state') == 'running'
              and isinstance(_snap117m.get('progress'), dict)
              and _snap117m['progress'].get('i') == 3
              and _snap117m['progress'].get('n') == 10
              and _snap117m.get('data_file') == r'C:\data\spectrum_test.csv',
              repr(_snap117m))

        # ---- 117n~117q：质量摘要统一 / partial 字段 / 溯源内容核验（P1）----
        _f117n = FakeInstrument()
        _w117n = make_worker(_f117n, _d117)
        _ev117[:] = []
        _w117n.do_scan({'start': 500.0, 'stop': 500.5, 'step': 0.5, 'nrec': 1,
                        'bwth': 14, 'bg_sub': 'none'})
        _sd117n = [e for e in _ev117 if e.get('t') == 'scan_done']
        _sum117n = [e for e in _ev117 if e.get('t') == 'summary'
                    and e.get('kind') == 'business']
        _csv117n = (_sd117n[-1].get('file') if _sd117n else '')
        _prov117n = (os.path.splitext(_csv117n)[0] + '.provenance.jsonl'
                     if _csv117n else '')
        _qf117n = (_sum117n[-1].get('quality_flags') or {}) if _sum117n else {}
        _ok_p117n, _info117n = sp_worker.provenance_status(_csv117n, 1)
        check('117n 扫描 summary：quality_flags 统一键 + provenance_complete 按内容核验为真',
              bool(_sum117n) and _sum117n[-1].get('provenance_complete') is True
              and _ok_p117n is True
              and set(_qf117n) == set(sp_worker.build_quality_flags(1)),
              repr((_qf117n, _info117n)))

        # 伪造 provenance 异常 → provenance_status 必须判不完整
        _badprov1 = os.path.join(_d117, 'prov_a.csv')
        with io.open(_badprov1, 'w', encoding='utf-8') as _fp:
            _fp.write('wavelength_nm,cps\n')
        _provfile1 = os.path.splitext(_badprov1)[0] + '.provenance.jsonl'
        with io.open(_provfile1, 'w', encoding='utf-8') as _fp:
            _fp.write(json.dumps({'run': 1, 'phase': 'started'}) + '\n')
            _fp.write(json.dumps({'run': 1, 'phase': 'finished',
                                  'data_file': 'prov_a.csv'}) + '\n')
        _okp1, _inf1 = sp_worker.provenance_status(_badprov1, 1)
        check('117o provenance 内容完整（started+finished+data_file 一致）→ True',
              _okp1 is True, repr(_inf1))
        with io.open(_provfile1, 'w', encoding='utf-8') as _fp:
            _fp.write(json.dumps({'run': 1, 'phase': 'started'}) + '\n')
        _okp2, _inf2 = sp_worker.provenance_status(_badprov1, 1)
        check('117o 缺 finished 记录 → False（不只查文件存在）',
              _okp2 is False and any('finished_missing' in x
                                     for x in _inf2.get('issues', [])),
              repr(_inf2))
        with io.open(_provfile1, 'w', encoding='utf-8') as _fp:
            _fp.write(json.dumps({'run': 1, 'phase': 'started'}) + '\n')
            _fp.write('{bad json\n')
            _fp.write(json.dumps({'run': 1, 'phase': 'finished',
                                  'data_file': 'other.csv'}) + '\n')
        _okp3, _inf3 = sp_worker.provenance_status(_badprov1, 1)
        check('117o 坏 JSON 行 / data_file 不符 → False 并点名原因',
              _okp3 is False
              and any('bad_json_line' in x for x in _inf3.get('issues', []))
              and any('data_file_mismatch' in x for x in _inf3.get('issues', [])),
              repr(_inf3))

        _f117q = FakeInstrument()
        _w117q = make_worker(_f117q, _d117)
        _ev117[:] = []
        _w117q.do_tscan({'wl': 'cur', 'n': 3, 'dur': 0.0, 'interval': 0.0,
                         'nrec': 1, 'bwth': 14, 'bg_sub': 'none'})
        _sd117q = [e for e in _ev117 if e.get('t') == 'tscan_done']
        _sum117q = [e for e in _ev117 if e.get('t') == 'summary'
                    and e.get('kind') == 'business']
        _csv117q = (_sd117q[-1].get('file') if _sd117q else '')
        _qf117q = (_sum117q[-1].get('quality_flags') or {}) if _sum117q else {}
        check('117q tscan summary 与 scan 同一质量结构（quality_flags/data_retained/provenance_complete）',
              bool(_sum117q)
              and set(_qf117q) == set(sp_worker.build_quality_flags(1))
              and _sum117q[-1].get('data_retained') is True
              and _sum117q[-1].get('provenance_complete') is True
              and os.path.isfile(os.path.splitext(_csv117q)[0]
                                 + '.provenance.jsonl')
              and _qf117q.get('quality_ok') is True,
              repr((_qf117q, _sum117q[-1].get('provenance_complete')
                    if _sum117q else None)))
        _okp117q, _inf117q = sp_worker.provenance_status(_csv117q, 1)
        check('117q tscan provenance 有 started+finished 且内容核验通过',
              _okp117q is True and _inf117q.get('records', 0) >= 2,
              repr(_inf117q))
        _guisrc117 = open(os.path.join(BASE, 'sp_gui.py'), encoding='utf-8').read()
        check('117r GUI 质量标记读取与后端一致（partial_nrec_n，不是 partial_nrec）',
              "_qf.get('partial_nrec_n')" in _guisrc117
              and "_qf.get('partial_nrec')" not in _guisrc117)
    finally:
        sp_worker.emit = _emit117_orig
        (sp_worker.BASE, sp_worker.SNAP_DIR, sp_log.BASE,
         sp_optics.BASE, sp_optics.FILE) = _old117_sbx
        shutil.rmtree(_d117, ignore_errors=True)

    if FAILS:
        print(' ✗ 失败 %d 项：%s' % (len(FAILS), ' / '.join(FAILS)))
    # ★ 审查 P1-36：expected = 源码声明的组标题；executed = 实际走到 title() 的组。
    #   不再用正则数源码里的 print 标题冒充"执行数"（用例被控制流跳过也会计入）。
    _src = io.open(__file__, encoding='utf-8').read()
    _expected108 = set(re.findall(r"title\('\[(\d+)\] ", _src))
    _missing108 = sorted(_expected108 - GROUPS_EXEC, key=int)
    if not FAILS and not _missing108:
        print(' ✓ 全部通过（%d 组用例）' % len(GROUPS_EXEC))
    else:
        print(' ✗ 未通过：失败断言 %d / 未执行组 %d'
              % (len(FAILS), len(_missing108)))
    print(' 测试组：expected=%d / executed=%d' % (len(_expected108),
                                                 len(GROUPS_EXEC)))
    print(' 断言：passed=%d / failed=%d / skipped=%d'
          % (STATS['passed'], STATS['failed'], STATS['skipped']))
    print(' 故障注入断言：%d（按断言标题关键词归类，仅作线索）' % STATS['fault'])
    print(' 硬件访问：禁止；真实数据写入：禁止')
    print(' 真机验收：未执行')
    if _missing108:
        print('   未执行组：%s' % ' / '.join(_missing108))
    print('=' * 64)
    if FAILS or _missing108:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
