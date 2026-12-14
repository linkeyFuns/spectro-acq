# -*- coding: utf-8 -*-
"""光谱仪控制台 —— 全链路验证 + 一键标准配置 + 光路监测 + 一键断开

必须用 32 位 Python 运行（DLL 是 32 位的）：
    py32\\python.exe spectro_console.py

菜单：
  1 一键自检        2 一键标准配置    3 升压到工作点(-1000V)
  4 高压归零        5 读一次计数率    6 开启光路监测（回车停止）
  7 设波长/狭缝      8 设 PMT 电压      0 一键断开并退出
"""
import ctypes
import datetime
import io
import json
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 本文件所在目录
import sp_paths  # noqa: E402  路径唯一来源：根目录/DLL 目录都由它反推
BASE = sp_paths.BASE                          # ★ 不再写死绝对路径
sys.path.insert(0, os.path.join(BASE, 'py32'))
import sp_lock  # noqa: E402  单实例锁：同一台仪器只能被一个程序占用
import sp_bins  # noqa: E402  1024-bin 读数的唯一实现（与 sp_worker 共用）
sys.path.insert(0, BASE)                   # sp_optics 在根目录
import sp_optics  # noqa: E402  光学件合法取值表 + 校验器（GUI/后端/控制台同源）
import sp_hv  # noqa: E402  高压写入唯一安全入口（审查 P0-01，与 sp_worker 同实现）
import sp_std  # noqa: E402  标准测量配置单源（DCLV/TRLV/缝宽…）
DLL_DIR = sp_paths.DLL_DIR
LOG_PATH = sp_paths.LOG_PATH
SNAP_DIR = sp_paths.SNAP_DIR

# ---- 实测常数（2026-09-21）----
# ★ 2026-10-20：收敛到 sp_optics（界面 / 后端 / 本控制台同源，不再各写一份）
HV_SCALE = sp_optics.HV_SCALE   # Remote 控压标定：V/AUX2
WORK_HV = -1000.0         # 平台曲线确定的工作点
T_BIN = sp_std.BIN_WIDTH[sp_std.DEFAULT_BWTH]   # ★ 2026-11-19：档位表收到 sp_std
NBINS = 1024
REC_WINDOW = NBINS * T_BIN  # ≈0.3355 s
SHAMROCK_OK = 20202

STD_SLIT = 10.0
STD_GRATING = 1
STD_FILTER = 1
STD_FLIPPER = 1
STD_WAVELENGTH = 500.0

os.environ['PATH'] = DLL_DIR + ';' + os.environ.get('PATH', '')
os.add_dll_directory(DLL_DIR)

# ---------- 基础 IO ----------
_busy = threading.Lock()
_busy_flag = {'on': False}
_LOG_ERR_ONCE = []          # 业务日志写入失败只喊一次，避免刷屏


def log(msg):
    """打日志：屏幕 + 操作日志.md

    ★ 2026-10-08：写失败不再静默。磁盘满 / 目录只读时日志会凭空消失，
      而"日志写不出来"恰恰是最需要知道的事。
    """
    stamp = datetime.datetime.now().strftime('%H:%M:%S')
    print('[%s] %s' % (stamp, msg))
    try:
        line = '- %s  %s\n' % (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), msg)
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(line)
    except OSError as e:
        if not _LOG_ERR_ONCE:
            _LOG_ERR_ONCE.append(1)
            print('  ⚠ 操作日志写入失败（%s）：%s' % (e, LOG_PATH))


def info(msg):
    print(msg)


# ★ 2026-11-19（P3）：控制台没有 A 档的完整采集时序（不等 MCSS 收尾、没有
#   "等不到触发就判失败"这套判据），硬跑只会拿到 None 或半条记录。
#   与其装作能采，不如在入口就说清楚。
_A_WARNED = [False]


def _console_trig_a():
    """当前登记是否模式 A。读盘失败按 B 处理（与控制台其余口径一致）。"""
    try:
        return sp_optics.acq_mode()[0] == 'A'
    except Exception:                            # noqa: BLE001
        return False


def _console_refuse_a(what):
    """A 档下拒绝一个会连续采数的功能，并指到正确的入口。"""
    info('\n   ✗ %s 未启动：当前登记为模式 A（外部 TTL）。' % what)
    info('     控制台不等待 TRIGGER 边沿，也没有 A 档的超时判失败语义，')
    info('     在这里跑只会得到空数据。请改用界面 RUN_SPECTRO_GUI.bat，')
    info('     或先到「工作模式」页切回模式 B。')


class Instruments:
    def __init__(self):
        self.gpib_ok = False
        self.sham_ok = False
        self.sham_err = None
        self.last_peak_bin = 0        # 最近一次采样里「单 bin 计数的最大值」
        self.ud = 0
        self.g = None
        self.cif = None

    # ---------- GPIB / SR430 ----------
    def open_gpib(self):
        try:
            g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
        except OSError:
            return False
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
        if ud & 0x8000:
            self.gpib_ok = False
            return False
        g.ibclr(ud)
        time.sleep(0.2)
        self.g, self.ud, self.gpib_ok = g, ud, True
        return True

    def wr(self, c):
        return not (self.g.ibwrt(self.ud, c.encode(), len(c)) & 0x8000)

    def qy(self, c, timeout=None):
        if timeout is not None and hasattr(self.g, 'ibtmo'):
            self.g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
            self.g.ibtmo(self.ud, timeout)
        if not self.wr(c):
            if timeout is not None:
                self.g.ibtmo(self.ud, 11)
            return None
        b = ctypes.create_string_buffer(4096)
        r = self.g.ibrd(self.ud, b, 4095)
        if timeout is not None:
            self.g.ibtmo(self.ud, 11)
        if r & 0x8000:
            return None
        s = b.value.decode('latin1').strip()
        return ','.join(s.split(',')[-2:]) if c.startswith('*IDN') else s

    def fv(self, c):
        try:
            return float(self.qy(c))
        except (TypeError, ValueError):
            return None

    # ---------- Shamrock ----------
    def probe_shamrock(self, timeout=120):
        """带硬超时的探测：子进程隔离，USB/驱动挂死也不会冻住控制台

        超时取 120 秒的依据（2026-09-23 实测）：冷态（隔夜后首次连接）
        SDK Initialize 可长达 36.5 秒，加读参数共 64.7 秒；原 12/70 秒
        都会把"正在唤醒"误判成"挂死"。
        """
        probe = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sham_probe.py')
        try:
            r = subprocess.run([sys.executable, '-u', probe], capture_output=True,
                               text=True, encoding='utf-8', errors='replace',
                               timeout=timeout, cwd=BASE,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            lines = [x for x in (r.stdout or '').strip().splitlines() if x.strip()]
            return json.loads(lines[-1]) if lines else {'ok': False, 'err': 'no_output'}
        except subprocess.TimeoutExpired:
            return {'ok': False, 'err': 'timeout'}
        except Exception as e:
            return {'ok': False, 'err': repr(e)}

    def ftdi_kick(self, cycle=False):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ftdi_kick.py')
        try:
            cmd = [sys.executable, '-u', script] + (['cycle'] if cycle else [])
            r = subprocess.run(cmd, capture_output=True,
                               text=True, encoding='utf-8', errors='replace',
                               timeout=20, cwd=BASE,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            lines = [x for x in (r.stdout or '').strip().splitlines() if x.strip()]
            return json.loads(lines[-1]) if lines else {'ok': False, 'err': 'no_output'}
        except subprocess.TimeoutExpired:
            return {'ok': False, 'err': 'timeout'}
        except Exception as e:
            return {'ok': False, 'err': repr(e)}

    def open_shamrock(self):
        # 前置软拔插（FT_CyclePort）：让被上次会话留下脏状态的设备回到可初始化状态
        self.ftdi_kick(cycle=True)
        pr = self.probe_shamrock()
        if not pr.get('ok'):
            info('   单色仪首探失败（%s）→ 尝试 FTDI 软复位（不用拔线）…' % pr.get('err'))
            kr = self.ftdi_kick()
            info('   软复位%s' % ('完成：' + str(kr.get('serial')) if kr.get('ok')
                                else '未成功：%s' % kr.get('err')))
            time.sleep(1.0)
            pr = self.probe_shamrock()
        self.sham_err = None if pr.get('ok') else pr.get('err', 'unknown')
        if not pr.get('ok'):
            self.sham_ok = False
            return False
        try:
            c = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
        except OSError:
            return False
        c.ShamrockInitialize.argtypes = [ctypes.c_char_p]
        c.ShamrockGetNumberDevices.argtypes = [ctypes.POINTER(ctypes.c_int)]
        c.ShamrockClose.argtypes = []
        try:
            if (c.ShamrockInitialize(None) & 0xFFFFFFFF) != SHAMROCK_OK:
                return False
        except OSError:
            return False
        n = ctypes.c_int(0)
        c.ShamrockGetNumberDevices(ctypes.byref(n))
        if n.value == 0:
            self.cif = c
            self.sham_ok = False
            return False
        # 写操作用到的签名
        for name in ('ShamrockSetAutoSlitWidth', 'ShamrockSetFlipperMirror',
                     'ShamrockSetGrating', 'ShamrockSetFilter', 'ShamrockSetWavelength'):
            fn = getattr(c, name, None)
            if fn:
                fn.restype = ctypes.c_int
        c.ShamrockGetGrating.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        c.ShamrockGetWavelength.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_float)]
        c.ShamrockGetFilter.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        c.ShamrockGetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int,
                                               ctypes.POINTER(ctypes.c_int)]
        c.ShamrockGetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int,
                                               ctypes.POINTER(ctypes.c_float)]
        c.ShamrockSetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_float]
        c.ShamrockSetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        c.ShamrockSetWavelength.argtypes = [ctypes.c_int, ctypes.c_float]
        c.ShamrockSetGrating.argtypes = [ctypes.c_int, ctypes.c_int]
        c.ShamrockSetFilter.argtypes = [ctypes.c_int, ctypes.c_int]
        self.cif, self.sham_ok = c, True
        return True

    def sham(self, name, *args):
        fn = getattr(self.cif, name, None)
        if fn is None:
            return None
        try:
            return fn(*args) & 0xFFFFFFFF
        except Exception:
            return None

    # ---------- 计数 ----------
    def read_once(self):
        """触发一次并读回一条记录 → (cps, total)"""
        if not self.gpib_ok:
            return None
        # ★ 2026-11-19（P3）：A 档下这里原本会照发 AUX1 ±5 V 脉冲 —— 既与
        #   外部 TTL 抢线，又因为等不到边沿而返回空数据。控制台不实现 A 档时序。
        if _console_trig_a():
            if not _A_WARNED[0]:
                _A_WARNED[0] = True
                info('   ✗ 模式 A（外部 TTL）：控制台不产生触发，单次读数会一直等不到边沿。')
                info('     时间分辨/外部触发采集请用界面或 daemon 的 once 命令。')
            return None
        self.wr('CLRS')
        time.sleep(0.15)
        self.wr('SSCN')
        time.sleep(0.3)
        self.wr('AUX1 %g' % sp_std.TRIG_PULSE_PRE)
        time.sleep(0.05)
        self.wr('AUX1 %g' % sp_std.TRIG_PULSE_POST)
        time.sleep(REC_WINDOW + 0.5)
        self.wr('PAUS')
        time.sleep(0.2)
        vals = self._read_bina()
        if not vals or len(vals) != NBINS:
            return None
        tot = sum(vals)
        # 单 bin 峰值计数 = SR430 面板上那根最高柱（面板 y = cnts/Div 的数）：
        # cps_bin = peak_bin ÷ (RSCN × T_BIN)
        self.last_peak_bin = max(vals)
        return tot / REC_WINDOW, tot

    def _read_bina(self):
        """ASCII 路径（`BINA?`）读 1024 个 bin。

        ★ 2026-10-08：实现收进 `sp_bins.read_ascii_bins`。这里过去是**未修正的
        旧版本**（先判 ibrd 错误位再取字节数 ⇒ 超时时丢掉已到手的数据）。
        三个程序共用一份后，不会再出现"修了一处漏了两处"。
        """
        return sp_bins.read_ascii_bins(self.g, self.ud, self.wr)

    # ---------- 收尾 ----------
    def disconnect(self, hv_to_zero=True):
        notes = []
        try:
            if self.gpib_ok:
                self.wr('PAUS')
                if hv_to_zero:
                    # ★ 2026-12-10（审查 P0-03）：三态分开 —— 写入成功 / 回读确认 /
                    #   真实高压是否可知。Local 模式下 AUX2 归零 ≠ PMT 断高压。
                    _w0 = self.wr('AUX2 0')
                    time.sleep(1.2)
                    v = self.fv('AUX2?')
                    try:
                        _hm = sp_optics.acq_mode()[1]
                    except Exception:                # noqa: BLE001
                        _hm = 'local'
                    if _w0 and sp_hv.hv_is_zero(v):
                        if _hm == 'local':
                            notes.append('AUX2 已归零（读回 %s）—— Local 模式下它不控制'
                                         '真实高压，PMT 请以面板为准' % v)
                        else:
                            notes.append('高压已归零（AUX2 读回 %s）' % v)
                    else:
                        notes.append('⚠ 高压归零未确认（写%s，读回 %s）—— 请人工确认面板'
                                     % ('成功' if _w0 else '失败', v))
                self.wr('AUX1 0')
                self.wr('*CLS')
                self.wr('CLRS')
                notes.append('SR430 已停止采集')
        except Exception as e:
            notes.append('SR430 收尾异常: %r' % e)
        try:
            if self.cif is not None:
                self.cif.ShamrockClose()
                notes.append('单色仪连接已释放')
        except Exception:
            pass
        self.cif, self.sham_ok = None, False
        self.gpib_ok = self.sham_ok = False
        return notes


INS = Instruments()


# ---------- 功能 ----------
def do_connect():
    info('\n正在连接…')
    ok_g = INS.open_gpib()
    info('  SR430 (GPIB0::8)   : %s' % ('已连接' if ok_g else '未连接 / 未开机'))
    info('  正在探测单色仪 USB（热态约 8 秒 / 冷态可达 65 秒，请稍候）…')
    ok_s = INS.open_shamrock()
    if ok_s:
        info('  单色仪 (USB)       : 已连接')
    elif INS.sham_err == 'timeout':
        info('  单色仪 (USB)       : ⚠ USB 假死 → 拔掉 USB 线重插，再选 8 重连')
        info('                       重插后务必检查"出口摆镜"是否为位置 1')
    elif INS.sham_err == 'no_device':
        info('  单色仪 (USB)       : ⚠ 未枚举到设备 → 查控制器电源/USB 线')
    else:
        info('  单色仪 (USB)       : ⚠ 连接失败（%s）' % INS.sham_err)
    if ok_g:
        idn = INS.qy('*IDN?')
        info('  仪器身份           : %s' % (idn or '(无响应)'))
        INS.gpib_ok = idn is not None
    return INS.gpib_ok, INS.sham_ok


def do_selfcheck():
    """一键自检：只读，输出体检报告"""
    issues = []
    info('\n' + '=' * 60)
    info('  一键自检（只读，不改任何设置）')
    info('=' * 60)
    if INS.gpib_ok:
        aux2 = INS.fv('AUX2?')
        if aux2 is not None:
            hv = -abs(aux2) * HV_SCALE
            # ★ 2026-10-20：判据与文案统一走 sp_optics.hv_workpoint_state
            _st, _txt = sp_optics.hv_workpoint_state(hv)
            tag = {'off': '已归零', 'ok': '工作点 ✅',
                   'low': '未达工作点', 'off_point': '偏离工作点'}[_st]
            info('  高压      : AUX2 %.3f → %.0f V  [%s]' % (aux2, hv, tag))
        else:
            issues.append('AUX2 读失败')
        for cmd, name, want in (('DCLV?', '鉴别器阈值', sp_std.DISC_V),
                                ('DCSL?', '鉴别器沿', sp_std.DISC_SLOPE),
                                ('TRLV?', '触发电平', sp_std.TRIG_LEVEL_V),
                                ('TRSL?', '触发沿', sp_std.TRIG_SLOPE),
                                ('BWTH?', 'Bin 宽度档', sp_std.DEFAULT_BWTH),
                                ('BREC?', '记录长度(K)', 1),
                                ('RSCN?', '每轮记录数', 1), ('OUTP?', '输出接口', 1)):
            v = INS.fv(cmd)
            if v is None:
                issues.append('%s 读失败' % name)
                continue
            flag = '' if abs(v - want) < 1e-6 else '  ← 期望 %s' % want
            info('  %-10s: %s%s' % (name, v, flag))
            if abs(v - want) > 1e-6:
                issues.append('%s 偏离标准配置' % name)
    else:
        issues.append('SR430 未连接')

    if INS.sham_ok:
        gr = ctypes.c_int(0); INS.cif.ShamrockGetGrating(0, ctypes.byref(gr))
        wl = ctypes.c_float(0); INS.cif.ShamrockGetWavelength(0, ctypes.byref(wl))
        fl = ctypes.c_int(0); INS.cif.ShamrockGetFilter(0, ctypes.byref(fl))
        fp = ctypes.c_int(0); INS.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
        sw = ctypes.c_float(0); INS.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
        info('  %-10s: %d' % ('光栅', gr.value))
        info('  %-10s: %.1f nm' % ('波长', wl.value))
        info('  %-10s: 第 %d 位' % ('滤光片', fl.value))
        info('  %-10s: 位置 %d %s' % ('出口摆镜', fp.value,
                                   '(→PMT ✅)' if fp.value == 1 else '(❌ 光到不了 PMT)'))
        info('  %-10s: %.1f µm' % ('入缝', sw.value))
        if fp.value != STD_FLIPPER:
            issues.append('「出口摆镜位置错误（=%d，应=1）」 → 光到不了 PMT' % fp.value)
        if abs(sw.value - STD_SLIT) > 0.5:
            issues.append('入缝 %.1f µm（工作态 %.1f µm）' % (sw.value, STD_SLIT))
    else:
        issues.append('单色仪未连接')

    info('-' * 60)
    if issues:
        info('  ⚠  %d 项需要注意：' % len(issues))
        for i, s in enumerate(issues, 1):
            info('     %d) %s' % (i, s))
    else:
        info('  ✅ 全绿，可以开工')
    info('=' * 60)
    log('自检：%s' % ('全绿' if not issues else '%d 项告警' % len(issues)))
    return issues


def do_standard_setup():
    """一键标准配置"""
    info('\n正在写入标准配置…')
    if INS.gpib_ok:
        # ★★ 2026-11-19（P3 / 与 do_setup 同口径）：模式 A 下不写 TRLV/TRSL。
        #   这两项由外部触发源极性决定（正脉冲 TRSL=0/+1~+2 V；负脉冲
        #   TRSL=1/−0.2 V），控制台读不到源是哪种。写回 B 档值会让 A 档
        #   「永远触发不了，且不报硬件错」。
        _skip_trig = _console_trig_a()
        setup = [('OUTP', '1'), ('BCLK', '0'), ('BWTH', str(sp_std.DEFAULT_BWTH)),
                 ('BREC', '1'),
                 ('BOFF', '0'), ('ACMD', '0'), ('DCLV', sp_std.disc_v_str()),
                 ('DCSL', str(sp_std.DISC_SLOPE))]
        if not _skip_trig:
            setup += [('TRLV', '%g' % sp_std.TRIG_LEVEL_V),
                      ('TRSL', str(sp_std.TRIG_SLOPE))]
        setup += [('RSCN', '1'), ('AUX1', '0')]
        ok = True
        for k, v in setup:
            if not INS.wr('%s %s' % (k, v)):
                ok = False
                info('   ✗ %s %s 写入失败' % (k, v))
        time.sleep(0.4)
        INS.wr('*CLS'); INS.wr('CLRS')
        info('   SR430 参数: %s' % ('全部写入 ✅' if ok else '部分失败'))
        if _skip_trig:
            info('   模式 A：TRLV/TRSL 保持原值未动 —— 触发沿与电平必须与外部源极性配套')
    else:
        info('   SR430 未连接，跳过')

    if INS.sham_ok:
        r1 = INS.sham('ShamrockSetAutoSlitWidth', 0, 1, ctypes.c_float(STD_SLIT))
        time.sleep(0.5)
        r2 = INS.sham('ShamrockSetFlipperMirror', 0, 2, STD_FLIPPER)
        time.sleep(0.5)
        sw = ctypes.c_float(0); INS.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
        fp = ctypes.c_int(0); INS.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
        info('   狭缝 → %.1f µm  摆镜 → 位置 %d' % (sw.value, fp.value))
        if fp.value != STD_FLIPPER or abs(sw.value - STD_SLIT) > 0.5:
            info('   ⚠ 校验未通过，重插 USB 后重试')
        else:
            info('   单色仪: ✅（光栅/波长未改动）')
    else:
        info('   单色仪未连接，跳过')
    INS.wr('PAUS') if INS.gpib_ok else None
    log('已应用标准配置')
    info('   注：高压保持当前值不变（要升压用菜单 3）')


def do_set_hv(v):
    """菜单 3/4：设定工作高压 / 归零。

    ★ 2026-12-10（审查 P0-01）：判定统一走 sp_hv.hv_guard —— 与 sp_worker.do_hv
      同一实现。这里原来只有 abs(v)/HV_SCALE，缺 isfinite、缺 AUX2 上限、
      缺 Local 拦截；菜单只发 WORK_HV 与 0 不等于底层规则可以薄。
    """
    # \u2605 2026-12-14\uff08\u7b2c\u4e8c\u8f6e\u5ba1\u67e5 4.1\uff09\uff1a\u6539\u7528\u4e25\u683c\u63a5\u53e3 \u2014\u2014 `acq_mode()` \u4f1a\u9759\u9ed8\u56de\u9000\u9ed8\u8ba4\u6a21\u5f0f\uff0c
    #   \u53e3\u5f84\u5e94\u4e0e\u540e\u7aef\u4e00\u81f4\uff1a\u914d\u7f6e\u6709\u95ee\u9898\uff08bad \u975e\u7a7a\uff09\u6216\u8bfb\u4e0d\u5230 \u2192 'unknown'\uff0c
    #   \u7531 hv_guard \u62d2\u7edd\u975e\u96f6\u5199\u5165\uff08\u5f52\u96f6\u4ecd\u653e\u884c\uff09\u3002
    try:
        _t, _h, _bad = sp_optics.acq_mode_strict()
        _hv_mode = 'unknown' if _bad else _h
    except Exception:                            # noqa: BLE001
        _hv_mode = 'unknown'
    ok, aux2, why = sp_hv.hv_guard(v, _hv_mode)
    if not ok:
        for _ln in why.splitlines():
            info('   ✗ ' + _ln)
        log('高压设定被拒绝：%s' % why.splitlines()[0])
        return
    if not INS.wr('AUX2 %.3f' % aux2):
        info('   ✗ 写入失败（AUX2 %.3f）' % aux2)
        log('高压写入失败 AUX2 %.3f' % aux2)
        return
    time.sleep(1.5)
    back = INS.fv('AUX2?')
    try:
        _rb = abs(float(back) - aux2) <= 0.05
    except (TypeError, ValueError):
        _rb = False
    info('   已设 AUX2 %.3f → 约 %.0f V（读回 %s）%s'
         % (aux2, v, back, '' if _rb else ' ⚠ 回读不一致'))
    if _hv_mode == 'local':
        info('   注：增压方式 = Local，AUX2 不控制真实高压，面板读数才准')
    log('高压设定 → %.0f V%s' % (v, '' if _rb else '（回读不一致）'))


def do_monitor():
    """光路监测：回车停止"""
    if not INS.gpib_ok:
        info('   SR430 未连接')
        return
    if _console_trig_a():
        _console_refuse_a(u'光路监测')
        return
    info('\n开始光路监测（每 ~6 秒一个点，按 Enter 停止）')
    info('  提示：想验证光路，用手电直照光纤纤芯（不是照缝口），连照 3 次\n')
    stop = {'v': False}
    rows = []
    t0 = time.time()
    os.makedirs(SNAP_DIR, exist_ok=True)
    # ★ rc68：统一走 sp_paths.monitor_name（与后端/GUI 同一份命名实现）
    csv_path = sp_paths.unique_path(os.path.join(
        SNAP_DIR, sp_paths.monitor_name(None, st=sp_paths.stamp()) + '.csv'))
    f = open(csv_path, 'w', encoding='utf-8')
    f.write('elapsed_s,cps,total_counts,peak_bin_counts\n')

    def worker():
        while not stop['v']:
            res = INS.read_once()
            el = time.time() - t0
            if res is None:
                info('   %6.1fs   读数失败(丢)' % el)
            else:
                cps, tot = res
                flag = ''
                if cps > 1e7:
                    flag = '  ★★ 过量，注意保护 PMT'
                elif cps > 5e4:
                    flag = '  ★ 明显有光'
                info('   %6.1fs   %10.0f cps   %8d cnts   单bin峰 %4d%s'
                     % (el, cps, tot, INS.last_peak_bin, flag))
                f.write('%.1f,%d,%d,%d\n' % (el, cps, tot, INS.last_peak_bin))
                f.flush()
                rows.append((el, cps))
            time.sleep(0.2)

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    input('   >>> 监测中… 按 Enter 停止 <<<\n')
    stop['v'] = True
    th.join(timeout=15)
    f.close()
    INS.wr('PAUS')
    info('   已停止，数据：%s（%d 点）' % (os.path.basename(csv_path), len(rows)))
    if rows:
        vals = [c for _, c in rows]
        info('   区间 %.0f ~ %.0f cps，均值 %.0f'
             % (min(vals), max(vals), sum(vals) / len(vals)))
    log('光路监测 %d 点，峰值 %.0f cps' % (len(rows), max([c for _, c in rows]) if rows else 0))


def do_optics():
    if not INS.sham_ok:
        info('   单色仪未连接')
        return
    # ★ 2026-10-20：合法范围由 sp_optics.describe_optics() 生成（与界面同源）
    info(u'\n留空=不改。合法范围：%s' % sp_optics.describe_optics())
    wl = input('   波长 nm (当前见自检): ').strip()
    sl = input('   狭缝 µm: ').strip()
    gr = input('   光栅 (1/2，1=1200l/mm@300nm): ').strip()
    fl = input('   滤光片位 (1-6): ').strip()
    fp = input('   出口摆镜 (1=侧出→PMT / 0=直通，回车不改): ').strip()
    # ★ 2026-10-14（fun）：与 GUI / 后端同源校验（sp_optics）—— 非法值一律不动仪器。
    #   改之前这里裸 float()/int()：填 abc 直接 traceback；填 99 位 SDK 报错却看不出来。
    vals, bad = {}, []
    for key, text, fn in (('wl', wl, sp_optics.wl_validate),
                          ('slit', sl, sp_optics.slit_validate),
                          ('grating', gr, sp_optics.grating_validate),
                          ('filter', fl, sp_optics.filter_validate),
                          ('flipper', fp, sp_optics.flipper_validate)):
        if not text:
            continue
        ok, v, why = fn(text)
        if ok:
            vals[key] = v
        else:
            bad.append('%s：%s' % (key, why))
    if bad:
        for b in bad:
            info('   ✗ %s' % b)
        info('   已阻止下发（一个参数都没改）。合法范围见上方首行。')
        return
    if 'wl' in vals:
        r = INS.sham('ShamrockSetWavelength', 0, ctypes.c_float(vals['wl']))
        info('   波长 → %g nm (rc=%s)' % (vals['wl'], r))
    if 'slit' in vals:
        INS.sham('ShamrockSetAutoSlitWidth', 0, 1, ctypes.c_float(vals['slit']))
        time.sleep(0.4)
        sw = ctypes.c_float(0); INS.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
        info('   狭缝 → %.1f µm' % sw.value)
    if 'grating' in vals:
        r = INS.sham('ShamrockSetGrating', 0, int(vals['grating']))
        time.sleep(0.3)
        info('   光栅 → %d (rc=%s)' % (vals['grating'], r))
    if 'filter' in vals:
        r = INS.sham('ShamrockSetFilter', 0, int(vals['filter']))
        time.sleep(0.3)
        info('   滤光片 → 第 %d 位 (rc=%s)' % (vals['filter'], r))
    if 'flipper' in vals:
        _want = int(vals['flipper'])
        _cur = ctypes.c_int(-1)
        INS.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(_cur))
        if _cur.value == _want:
            info('   出口摆镜已是位置 %d（未动作）' % _want)
        else:
            r = INS.sham('ShamrockSetFlipperMirror', 0, 2, _want)
            time.sleep(0.8)
            _fp = ctypes.c_int(-1)
            INS.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(_fp))
            info('   出口摆镜 → 位置 %d (rc=%s，读回 %d)' % (_want, r, _fp.value))
            if _fp.value != _want:
                info('   ✗ 摆镜未到位（目标 %d，读回 %d）→ 检查机械/供电' % (_want, _fp.value))
    log('光学参数调整 wl=%s slit=%s grating=%s filter=%s flipper=%s'
        % (wl or '-', sl or '-', gr or '-', fl or '-', fp or '-'))



def do_wlcal():
    """波长标定：调用独立标定脚本并实时透传输出"""
    if not (INS.gpib_ok and INS.sham_ok):
        info('   需要 SR430 与单色仪都在线才能标定')
        return
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sp_wavelength_cal.py')
    info('\n启动波长标定（Hg 253.65 nm，约 2 分钟）')
    info('   开始前确认：Hg 灯稳定点亮 / 光纤对准 / 室内荧光灯关闭')
    try:
        p = subprocess.Popen([sys.executable, '-u', script], cwd=BASE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding='utf-8', errors='replace')
    except Exception as e:
        info('   启动失败: %r' % e)
        return
    for line in p.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
    p.wait()
    info('   标定脚本结束（返回码 %d）—— Δ 见上方输出，已存 CSV 并写入日志' % p.returncode)
    log('波长标定脚本执行完毕')


def do_darkbase(n=30):
    """暗本底基线：均值/标准差/CV，落 CSV + JSON"""
    if not INS.gpib_ok:
        info('   SR430 未连接')
        return
    if _console_trig_a():
        _console_refuse_a(u'暗本底基线')
        return
    info('\n采 %d 点暗本底（约 %.0f 秒）—— 请遮光、关灯' % (n, n * 2.3))
    vals = []
    for i in range(n):
        r = INS.read_once()
        if r:
            vals.append(r[0])
            if (i + 1) % 5 == 0 or i == n - 1:
                info('   第 %d/%d 点  %.0f cps' % (i + 1, n, r[0]))
        else:
            info('   第 %d 点读数失败（丢弃）' % (i + 1))
        time.sleep(0.2)
    if len(vals) < 3:
        info('   有效点太少，基线测量失败')
        return
    # ★ 2026-10-20（审查第 17 条）：统计口径与后端 sp_worker.do_darkbase 同一实现
    #   （sp_optics.darkbase_stats）—— 以前两份各自算，控制台那份还没有 min/max。
    st = sp_optics.darkbase_stats(vals)
    mean, std, cv = st['mean'], st['std'], st['cv']
    info('=' * 58)
    info('   暗本底基线：%.0f ± %.0f cps    CV %.1f%%    n=%d' % (mean, std, cv, st['n']))
    info('   范围 %.0f ~ %.0f cps' % (st['min'], st['max']))
    info('=' * 58)
    os.makedirs(SNAP_DIR, exist_ok=True)
    # ★ rc68：命名走 sp_paths（参数段记实际有效点数，与后端 do_darkbase 同口径）
    path = sp_paths.unique_path(os.path.join(
        SNAP_DIR, sp_paths.darkbase_name(None, n=len(vals),
                                         st=sp_paths.stamp()) + '.csv'))
    _o = io.StringIO()
    _o.write('# 暗本底基线 %s  n=%d  mean=%.1f std=%.1f cv=%.2f%%\n'
             % (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                len(vals), mean, std, cv))
    _o.write('index,cps\n')
    for i, v in enumerate(vals):
        _o.write('%d,%.0f\n' % (i, v))
    sp_optics.atomic_write_text(path, _o.getvalue())
    # ★ 2026-10-08：原来写失败是 pass，紧接着照样打印"已存 … 与 暗本底基线.json"
    #   —— **数据没落盘却报成功**，是最坏的一种静默。
    try:
        # ★ 2026-10-20：改原子写（半截 JSON 会被读侧静默吞成"无基线"）
        sp_optics.atomic_write_text(
            os.path.join(BASE, '暗本底基线.json'),
            json.dumps({'n': st['n'], 'mean': mean, 'std': std, 'cv': cv,
                        'ts': st['ts']},
                       ensure_ascii=False, indent=1))
        info('   已存 %s 与 暗本底基线.json' % os.path.basename(path))
    except OSError as e:
        info('   已存 %s' % os.path.basename(path))
        info('   ⚠ 暗本底基线.json 写入失败：%s（下次扫描将无基线可用）' % e)
    log('暗本底基线 %.0f cps (CV %.1f%%)' % (mean, cv))


def status_line():
    """菜单顶部的一行实时状态（尽量轻量）"""
    parts = []
    parts.append('SR430 %s' % ('已连接' if INS.gpib_ok else '未连接'))
    parts.append('单色仪 %s' % ('已连接' if INS.sham_ok else '未连接'))
    if INS.gpib_ok:
        try:
            aux2 = INS.fv('AUX2?')
            if aux2 is None:
                hv_txt = '高压 ?'
            else:
                hv = -abs(aux2) * HV_SCALE
                hv_txt = ('高压 %.0f V' % hv) if abs(hv) >= 20 else '高压 已归零'
        except Exception:
            hv_txt = '高压 ?'
        parts.append(hv_txt)
    return '  '.join(parts)


MENU_ROWS = [
    ('1', '一键自检', '只读体检：逐项检查高压/鉴别器/触发/光栅/波长/摆镜/狭缝，列出异常项，不改任何设置'),
    ('2', '一键标准配置', '把 SR430 参数全部复位到标准值，狭缝设 10 µm、摆镜设位 1（不动高压、不动波长）'),
    ('3', '升到工作点', '升压到 −1000 V（自动按 138.1 V/V 换算），等 ~1.5 s 电源响应后读回确认'),
    ('4', '高压归零', '把高压降到 0，读回确认。收工/换工况时最常用的一步'),
    ('5', '读一次计数率', '单次采样 1.3 秒，立刻给一个 cps 值 —— 快速判断状态用'),
    ('6', '开启光路监测', '每 ~6 秒刷一行计数率，按 Enter 停止；数据自动存 CSV 到 现场验证_SR430快照'),
    ('7', '设光学参数', '改波长 / 狭缝 / 光栅 / 滤光片 / 出口摆镜，直接回车留空表示不改'),
    ('8', '重连仪器', 'USB 重插后、或 SR430 刚上电后用它重新建立连接'),
    ('9', '波长标定（Hg 253.65）', '调 sp_wavelength_cal.py 扫描 253.65 nm；自动算偏差 Δ，'
                                '结果存 CSV 并写日志。前置条件不符会拒绝执行'),
    ('10', '暗本底基线', '采 30 点暗本底（约 70 秒，先遮光），给出均值/标准差/CV，'
                        '存 CSV 与 暗本底基线.json'),
    ('0', '一键断开并退出', '停采集 → 高压归零 → 释放连接。关电源前必选'),
]


def build_menu():
    lines = ['\n' + '=' * 62,
             '  光谱仪控制台     %s' % status_line(),
             '=' * 62]
    for k, name, desc in MENU_ROWS:
        lines.append('  %s  %s' % (k, name))
        lines.append('     └ %s' % desc)
    lines.append('-' * 62)
    return '\n'.join(lines)


def main():
    print('\n光谱仪控制台 v1.0   32-bit    %s'
          % datetime.datetime.now().strftime('%Y-%m-%d %H:%M'))
    ok_lock, holder = sp_lock.acquire('console')
    if not ok_lock:
        if holder.get('error'):
            print('\n[!] %s' % holder['error'])
            print('    仪器占用状态无法确认 —— 为避免两个程序同时抢仪器，本次退出。')
            sys.exit(3)
        owner = holder.get('owner')
        print('\n[!] 仪器已被占用（pid=%s，持有者：%s）' % (holder.get('pid'), owner))
        if owner == 'daemon':
            print('    常驻服务正在运行并独占仪器 —— 这是推荐状态（仪器保持连接）。')
            print('    要用控制台请二选一：① 直接双击 RUN_SPECTRO_GUI.bat 用图形界面；')
            print('                        ② 关掉常驻服务窗口后再运行本程序。')
        else:
            print('    同一台仪器只能被一个程序使用，请先关掉那个窗口（图形界面/控制台）。')
            print('    若那个程序已异常退出，重跑本程序会自动清理失效锁。')
        sys.exit(3)
    try:
        do_connect()
        _loop()
    finally:
        sp_lock.release()


def _loop():
    while True:
        print(build_menu())
        try:
            cmd = input('  选择 > ').strip()
        except (EOFError, KeyboardInterrupt):
            cmd = '0'
        try:
            if cmd == '1':
                do_selfcheck()
            elif cmd == '2':
                do_standard_setup()
            elif cmd == '3':
                do_set_hv(WORK_HV)
            elif cmd == '4':
                do_set_hv(0.0)
            elif cmd == '5':
                res = INS.read_once()
                if res:
                    info('   %.0f cps    %d cnts    单 bin 峰 %d'
                         % (res[0], res[1], INS.last_peak_bin))
                else:
                    info('   读数失败')
            elif cmd == '6':
                do_monitor()
            elif cmd == '7':
                do_optics()
            elif cmd == '9':
                do_wlcal()
            elif cmd == '10':
                do_darkbase()
            elif cmd == '8':
                try:
                    INS.disconnect(hv_to_zero=False)
                except Exception:
                    pass
                do_connect()
            elif cmd == '0':
                info('\n正在安全断开…')
                for n in INS.disconnect(hv_to_zero=True):
                    info('   ' + n)
                log('会话结束')
                _hv_unconf = any(('未确认' in n) or ('Local' in n) for n in notes)
                if _hv_unconf:
                    info('   ✓ 已断开 —— 高压状态未确认，请以面板表头为准后再关电源')
                else:
                    info('   ✓ 已断开，可以关电源了')
                break
            else:
                info('   没这个选项')
        except KeyboardInterrupt:
            info('   (已取消)')
        except Exception as e:
            info('   出错: %r' % e)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        try:
            INS.disconnect(hv_to_zero=True)
        except Exception:
            pass
    sys.exit(0)
