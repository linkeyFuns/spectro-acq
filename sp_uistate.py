# -*- coding: utf-8 -*-
"""界面事实快照与显示口径（纯标准库，**不 import tkinter**）。

★ 为什么单独成模块、且不碰 tkinter：显示口径本质上是**纯函数**
  （事实 → 文本 / 颜色 / 可用态）。只有纯函数才能被直接单测断言，
  不必真的建出一个 Tk 窗口。曲线几何收敛在 `sp_curve.py` 是同一个道理。

★ 要解决的问题（2026-10-21 盘点）：`sp_gui.py` 有 92 处散落的 `.configure()`，
  同一个事实（例如"当前高压到底是多少"）在三四个地方各算一遍、各写一次控件 ——
  于是会出现"这边按 Local 显示、那边按 Remote 判"的自相矛盾。
  2026-10-20 那个 Local 假高压 bug（面板 −1000 V 被显示成"高压 0 V"、
  还误报"高压未开，现在测到的全是暗噪声"）就是活例。

★ 框架（单向数据流）：
    事实源（后端事件 / 盘上 sp_optics / 用户输入）
      → `UiState` 快照（**在 sp_gui 里归约一次**，口径唯一）
      → `render_*()` 纯映射（控件名 → 文本 / 颜色 / 可用态）
      → 调用方按**差异缓存**写控件（只在变化时动手，幂等）

  触发方式沿用 `_apply_busy_ui` 已验证的那一套：`_drain` 里每 120 ms 兜底刷一次，
  状态变化处再立刻调一次 —— "忘了在某个事件里补一句刷新"不会再让界面停在旧值上。

★ 现在收了五个区：
    P1「高压 + 工作模式」8 控件（render_hv_mode_region）
    P2「单色仪与光路」+ 扫描页光栅提示（render_optics_region）
    P3 状态区：暗本底基线提示 + 底部统一状态行（render_status_region）
    P4 连接/仪器状态灯区（render_link_region）+ 两页导出回执灯（render_export_region）

  加新区域 = 加字段 + 加一个 `render_*()`，不要回到"各处直接 configure"的老路上去。

★ P2 的边界（与 P1 有个本质区别，2026-10-21）：
    · **只读标签**（lbl_gr_note / lbl_wl_cal / lbl_exit_calc）→ 进渲染表，
      由 120 ms 轮询兜底。这顺手修掉一个真漏刷：光栅下拉 `var_gr` 没有 trace，
      用户在「单色仪与光路」页换片后，扫描页的匹配提示停在旧值上。
    · **可编辑输入框的值**（var_wl / var_slit / var_gr / var_fl / var_exit）→
      **不进渲染表**。轮询覆盖会打断用户正在进行的输入（打一半被刷回旧值）。
      这些值由 `_sync_mono_fields()`（sp_gui）在"仪器实际值回报"的时刻收口同步 ——
      以前有 4 处各自 `set()`，格式还各写各的。

★ P3 的边界（与 P1/P2 又不同，2026-10-21）：
    · 进度条 `pbar` / `lbl_prog` **不进渲染表** —— 它是数值流（每点都变，
      差异缓存省不下东西），且更新只有 `_ev_progress` 一处。真正的问题是
      **14 处重复的清零代码**（`pbar['value']=0` + `lbl_prog.config(text='')`），
      收口成 `App._prog_reset()` 一个方法即可，不用框架。
    · 底部状态行、暗本底提示是"事实 → 文本/颜色"的纯映射 ⇒ 进渲染表。
      var_bottom_mode 仍是 **textvariable**（调用方用 `.set()`），但 **rc55 起
      界面不再单列模式名** —— 状态行已含"扫描中 / 时间扫描中"，页签也写着；
      再列一次是同一事实两处，还会挤掉底栏的"剩余时间"。变量保留给页签归约与测试。

★ P4 的边界（2026-10-21，收尾轮）：
    · 盘点剩余 69 处 configure 后，**只有"状态灯"这一类值得再收** ——
      它们是只读标签、取值是有限枚举，正是渲染表的菜。两类：
        连接/仪器状态灯（lbl_link/lbl_sr430/lbl_sham/lbl_hv/lbl_sr_state）
        → `render_link_region`；断开时仪器灯全部作废（显示的是"上次连接时"
          的历史值，不擦掉会让人以为服务还在，2026-10-08 _disconnected 的由来）。
        导出回执灯 → `render_export_region`；状态与"点过导出"的瞬时回执叠在同一控件上，
          回执优先、被状态推进覆盖。★ 2026-10-23（UI/UX S6）：三页各自的灯
          （lbl_export/lbl_tscan_export/lbl_mon_export）随导出收拢已删，
          只剩导出页一盏 lbl_export_hub（按选中类型取对应那条事实）。
    · **不收**的（盘点后确认命令式/流式，保持原样更直译）：
        按钮文案（开始/暂停/继续/监测）、忙态表 _apply_busy_ui、一次性初始化样式、
        实时数值流（lbl_cps/lbl_sub/pbar/lbl_prog）、参数派生流（lbl_scan_est/
        lbl_step_time/lbl_tscan_est，trace 即时刷新，进渲染表反而多 120 ms 延迟）。
"""
from sp_style import (C_OK, C_WARN, C_BAD, C_SUB, C_TEXT, C_TEXT2, C_IDLE,
                      C_MUTED, sem_fg, marked)
# ★ 2026-11-10：界面说明文字的**唯一来源**（分层 + 生命周期，见交接书§2）。
#   本模块只引用 ID，不写字面量 —— 否则同一条文案会在这里和 sp_gui 各存一份。
import sp_uitext as T
# ★ 2026-11-30：阶段灯从字符（●○⚠—）换成图标字体字形。
#   放在这一层而不是 sp_gui：灯显示什么是**显示口径**，归约点就在这里。
#   字体不可用时 lamp_char() 原样返回字符 —— 本模块的契约不变，仍是不 import
#   tkinter 的纯函数（sp_icons 只在 available() 里延迟 import tkinter）。
import sp_icons

try:                                    # noqa: SIM105  导入失败时降级（见 _wp_state）
    import sp_optics
except Exception:                       # noqa: BLE001
    sp_optics = None


# ==================== 事实快照 ====================
class UiState(object):
    """界面事实快照。**只装事实，不做显示决策**（决策全在 `render_*` 里）。

    为什么事实与显示要分开：同一个事实（比如"盘上登记了 −1000 V"）会在好几个
    控件上有不同说法（回显、告警、登记行……）。事实只有一份，说法才不会打架。
    """

    __slots__ = ('hv_mode', 'trig_mode', 'hv_disk', 'hv_field_raw',
                 'aux2', 'hv_meas', 'reg_ts',
                 # ---- P2「单色仪与光路」+ 扫描页光栅提示 ----
                 'gr_raw', 'scan_start', 'scan_stop', 'gr_switch',
                 'wl_cal_state', 'wl_cal_err', 'exit_raw', 'exit_reg_ts',
                 # ---- P3 状态区：暗本底提示 + 底部统一状态行 ----
                 'bg_sub', 'bg_fixed', 'bg_scan',
                 'scan_state_text', 'tscan_state_text', 'mon_state_text',
                 'bottom_tab',
                 # ---- P4 连接/仪器状态灯区 ----
                 'link_on', 'link_note', 'sr430_on', 'sham_on', 'sham_err',
                 'hv_live', 'hv_known', 'sr_dirty', 'sr_synced',
                 # ---- 2026-10-24 连接开关（P2）----
                 'connecting', 'connect_stage', 'sr430_err',
                 'hv_at_disconnect', 'disconnected',
                 # ---- P4 三页导出回执灯 ----
                 'exp_scan', 'exp_flash_scan', 'exp_tscan', 'exp_flash_tscan',
                 'exp_mon', 'exp_flash_mon', 'export_src',
                 # ---- P3 阶段灯 ----
                 'data_avail', 'scan_active', 'tscan_active', 'mon_on',
                 'active_stage',
                 # ---- P4 测试 ----
                 'health_items', 'health_ts', 'health_check', 'health_chain',
                 'health_hg', 'health_accept')

    def __init__(self, hv_mode='remote', trig_mode='B', hv_disk=None,
                 hv_field_raw='', aux2='', hv_meas=None, reg_ts='',
                 gr_raw='', scan_start=None, scan_stop=None, gr_switch=0.0,
                 wl_cal_state=None, wl_cal_err='', exit_raw='', exit_reg_ts='',
                 bg_sub='none', bg_fixed=None, bg_scan=None,
                 scan_state_text='', tscan_state_text='', mon_state_text='',
                 bottom_tab='scan',
                 link_on=None, link_note='', sr430_on=False, sham_on=False,
                 sham_err='', hv_live=None, hv_known=False,
                 sr_dirty=False, sr_synced=False,
                 connecting=False, connect_stage=None, sr430_err=None,
                 hv_at_disconnect=None, disconnected=False,
                 exp_scan=None, exp_flash_scan='',
                 exp_tscan=None, exp_flash_tscan='',
                 exp_mon=None, exp_flash_mon='', export_src='scan',
                 data_avail=None, scan_active=False, tscan_active=False,
                 mon_on=False, active_stage='instruments',
                 health_items=None, health_ts=None, health_check=None,
                 health_chain=None, health_hg=None, health_accept=None):
        self.hv_mode = (hv_mode or 'remote').strip().lower()
        self.trig_mode = (trig_mode or 'B').strip().upper()
        self.hv_disk = hv_disk           # 盘上登记的实际高压（V，负值）；未登记 = None
        self.hv_field_raw = hv_field_raw or ''   # 「面板实际高压」文本框的原文
        self.aux2 = aux2 or ''           # SR430 AUX2 实测值（字符串，原样显示）
        self.hv_meas = hv_meas           # 后端按 AUX2 换算的高压（V）；None = 还没读过
        self.reg_ts = reg_ts or ''       # 光学条件.json 的 updated（登记时间）
        # ---- P2 ----
        self.gr_raw = str(gr_raw or '')         # 「单色仪与光路」页光栅下拉的当前值
        self.scan_start = scan_start      # 扫描起始波长（None = 参数没填好）
        self.scan_stop = scan_stop        # 扫描终止波长（None = 参数没填好）
        self.gr_switch = gr_switch or 0.0       # 「按波长自动换」分界（0 = 不自动换）
        self.wl_cal_state = wl_cal_state  # wl_cal.load() 的结果（None = 还没读过）
        self.wl_cal_err = wl_cal_err or ''      # 读失败的原因（有它就不看 state）
        self.exit_raw = exit_raw or ''    # 出口缝登记框原文（刻度）
        self.exit_reg_ts = exit_reg_ts or ''    # 出口缝上次登记时间
        # ---- P3 ----
        self.bg_sub = bg_sub or 'none'    # 暗本底模式（none/fixed/scan）
        self.bg_fixed = bg_fixed          # 定波长基线 dict（None = 还没有）
        self.bg_scan = bg_scan            # 扫描基线 dict（None = 还没有）
        self.scan_state_text = scan_state_text or ''   # 波长扫描状态流水（原样）
        self.tscan_state_text = tscan_state_text or ''  # 时间扫描状态流水（原样）
        self.mon_state_text = mon_state_text or ''      # 光路监测状态（P2 独立页）
        self.bottom_tab = bottom_tab or 'scan'          # 底部状态行跟哪条流水
        # ---- P4 连接/仪器状态灯 ----
        # link_on：None = 还没连过（启动阶段，保持页面初始文案）；
        #          False = 断开（仪器灯全部作废）；True = 连着。
        self.link_on = link_on
        self.link_note = link_note or ''    # 断开原因（展示在连接灯上）
        self.sr430_on = bool(sr430_on)      # 后端状态推来的 SR430 连接态
        self.sham_on = bool(sham_on)        # 单色仪连接态
        self.sham_err = sham_err or ''      # 未连原因（timeout = USB 假死）
        self.hv_live = hv_live              # 顶部高压灯的实时值（V）；None = 没推过
        # hv_known：后端**报告过**高压状态（2026-10-22）。用来区分两种 None：
        #   没推过（保持初始文案「高压 —」）vs 推了但 AUX2? 读失败（显示
        #   "读数失败"）—— 后者绝不显示成"已归零"，那会把未知说成事实。
        self.hv_known = bool(hv_known)
        self.sr_dirty = bool(sr_dirty)      # SR430 面板有改动未应用
        self.sr_synced = bool(sr_synced)    # 已读取过并与仪器同步（否则"未读取"）
        # ---- 2026-10-24：仪器连接开关（P2）----
        self.connecting = bool(connecting)          # 后端正在阻塞式连接
        self.connect_stage = connect_stage          # 'sr430' / 'mono' / None
        self.sr430_err = sr430_err                  # no_adapter/no_response/lost
        self.hv_at_disconnect = hv_at_disconnect    # 断开瞬间的高压（None=未知）
        self.disconnected = bool(disconnected)      # 是否发生过"手动断开"
        # ---- P4 导出回执灯 ----
        # 状态 None/'run'/'ok'/'insufficient'；flash = 最近一次导出的回执（优先显示）
        self.exp_scan = exp_scan
        self.exp_flash_scan = exp_flash_scan or ''
        self.exp_tscan = exp_tscan
        self.exp_flash_tscan = exp_flash_tscan or ''
        self.exp_mon = exp_mon            # 光路监测页导出灯（2026-10-21 新增）
        self.exp_flash_mon = exp_flash_mon or ''
        # 导出页选中的数据类型（只用于显示对应回执；非法值回落 scan）
        self.export_src = (export_src if export_src in ('scan', 'tscan', 'mon')
                           else 'scan')
        # ---- P3 阶段灯 ----
        self.data_avail = dict(data_avail or {})   # {'scan':bool,'tscan':bool,'mon':bool}
        self.scan_active = bool(scan_active)
        self.tscan_active = bool(tscan_active)
        self.mon_on = bool(mon_on)
        self.active_stage = active_stage or 'instruments'
        # ---- P4 测试 ----
        self.health_items = list(health_items or [])
        self.health_ts = dict(health_ts or {})
        self.health_check = health_check
        self.health_chain = health_chain
        self.health_hg = health_hg
        # ★ 2026-10-24（T4）：L4 验收测试结果 —— {'verdict','items','ts'}。
        #   items 由**后端**判好随事件带来（判据在 worker 里已有实现，见
        #   Worker.do_accept）；这里只透传，不重算（重算必有两套口径）。
        self.health_accept = health_accept

    @property
    def local(self):
        """增压方式是不是 Local（面板电位器手动）—— **唯一的显示口径判据**。

        ★ 以前各处自己拼 `var_hvmode.get() == 'local'`，漏一处就会自相矛盾。
          Local 下 AUX2 与实际高压无关（AUX2 是 PMT 高压控制线，Local 时不起作用），
          所以 `aux2` / `hv_meas` 在 Local 下一律不可信，显示只能走 `hv_disk`。
        """
        return self.hv_mode == 'local'

    def key(self):
        """事实指纹（用于差异缓存 / 测试断言）。"""
        return (self.hv_mode, self.trig_mode, self.hv_disk, self.hv_field_raw,
                self.aux2, self.hv_meas, self.reg_ts)


# ==================== 校验（纯函数，可单测）====================
def hv_field_check(raw):
    """「面板实际高压」文本框 → (ok, 值 V, 错误串)。

    ★ 校验规则的**唯一来源**：「确认默认值」按钮、切 Local 时的登记、每次采集
      启动前的取值，都必须问这一个函数。以前各写一份 `float()` 转换加判断，
      漏改一处就会出现"这边拒了、那边收了"的自相矛盾。

    高压恒为负（−1000 V），所以统一返回 `-abs(v)` —— 填 1000 也按 −1000 记。
    """
    s = str(raw if raw is not None else '').strip()
    if not s:
        return False, 0.0, u'文本框是空的'
    try:
        fv = float(s)
    except (TypeError, ValueError):
        return False, 0.0, u'填的不是数字（%s）' % s
    try:
        vmax = float(getattr(sp_optics, 'PMT_V_MAX', 1250.0))
    except (TypeError, ValueError):
        vmax = 1250.0
    if abs(fv) > vmax:
        return False, 0.0, u'超出 PMT 上限 ±%.0f V' % vmax
    return True, -abs(fv), u''


# ==================== 光栅匹配判据（纯函数，可单测）====================
def _grating_blaze():
    """闪耀波长表（唯一来源 sp_optics.GRATING_BLAZE；取不到时用同口径常量）。"""
    if sp_optics is not None:
        try:
            return dict(sp_optics.GRATING_BLAZE)
        except Exception:                # noqa: BLE001
            pass
    return {1: 300.0, 2: 850.0}


def grating_cross_nm():
    """两片光栅效率相等的分界波长 = 两个闪耀波长的算术中值（= 575 nm）。

    ★ 2026-10-21 从 sp_optics 收敛到此：sp_gui 的 suggest_grating 调它、
      sp_optics 自己也导出一份常量 GRATING_CROSS_NM。判据只留一处实现，
      两边都问这里（sp_optics 的常量仍是唯一"盘上"值，本函数只是它的纯函数镜像）。
    """
    b = _grating_blaze()
    return (b.get(1, 300.0) + b.get(2, 850.0)) / 2.0


def suggest_grating(nm0, nm1):
    """按波段建议光栅号 → (号 或 None, 说明文字)。

    返回 None 表示**波段跨过分界**：没有单一最优片，两端都会掉效率，建议分段扫。
    """
    lo, hi = (nm0, nm1) if nm0 <= nm1 else (nm1, nm0)
    cross = grating_cross_nm()
    if hi <= cross:
        return 1, (u'%.0f~%.0f nm 落在光栅 1（闪耀 300 nm）高效区' % (lo, hi))
    if lo >= cross:
        return 2, (u'%.0f~%.0f nm 落在光栅 2（闪耀 850 nm）高效区' % (lo, hi))
    return None, (u'%.0f~%.0f nm 跨过 %.0f nm 分界：单一光栅两端都会掉效率 —— '
                  u'建议分段扫（≤%.0f nm 用光栅 1，≥%.0f nm 用光栅 2）'
                  % (lo, hi, cross, cross, cross))


def grating_fit_note(g, nm0, nm1):
    """手选的光栅配不配这个波段 → (是否匹配, 说明)。"""
    lo, hi = (nm0, nm1) if nm0 <= nm1 else (nm1, nm0)
    want, why = suggest_grating(lo, hi)
    if want is None:
        return True, why                    # 跨段本身无解，不再额外告警
    if g == want:
        return True, why
    return False, (u'⚠ 光栅 %d（闪耀 %g nm）与 %.0f~%.0f nm 不匹配：%s'
                   % (g, _grating_blaze().get(g, 0), lo, hi, why))


def scan_param_warnings(start, stop, step, bg_sub='none', has_baseline=False):
    """扫描启动前的风险提示（**只提示、不阻断**）→ [中文提示, ...]。

    ★ 2026-10-27（现场报告）：两个"看着像没光"的坑必须在开始前说清：
      ① 窄波段找线/标定用大步长 —— 谱线落在采样点之间，量到的是斜坡不是峰；
      ② 已有暗本底却选「不扣」—— 弱信号（几百 cps）会被几百 cps 的本底淹没。
    纯函数、不碰 tkinter；阈值口径集中在这里，GUI 只负责显示。
    """
    out = []
    try:
        _span = abs(float(stop) - float(start))
        _step = abs(float(step))
    except (TypeError, ValueError):
        return out
    # 铁律：找线/标定 step ≤ 0.1 nm。全谱粗扫（跨度 >100 nm）不受此限。
    if _step > 0.1 + 1e-12 and _span <= 100.0:
        out.append(u'⚠ 步长 %g nm 偏大：窄波段找线/标定建议 step ≤ 0.1 nm，'
                   u'否则谱线可能落在采样点之间（看着像没光）' % _step)
    if str(bg_sub) == 'none' and has_baseline:
        out.append(u'⚠ 已有暗本底基线，但本次选了「不扣」：'
                   u'弱信号会被本底淹没')
    return out


# ==================== 内部小工具（纯函数）====================
def _label_of(table, key, fallback):
    """在 ((key, 中文名), ...) 表里查标签。"""
    if not table:
        return fallback
    for k, lab in table:
        if k == key:
            return lab
    return fallback


def _ts_short(ts, fallback=u'—'):
    """登记时间 → `MM-DD HH:MM`（状态行只放得下这个长度）。

    输入是 光学条件.json 的 `updated`，形如 `2026-11-09 14:20:31`。
    认不出来就原样返回（或给 fallback），**绝不编一个时间** ——
    没有时间的登记值会被当成实测值（见交接书 §7.4）。
    """
    s = (ts or u'').strip()
    if len(s) >= 16 and s[4:5] == '-' and s[10:11] == ' ':
        return s[5:16]
    return s or fallback


def _wp_state(v):
    """高压工作点判据（Remote 用）→ (状态, 文本)。

    ★ 判据必须取自 `sp_optics.hv_workpoint_state`（与后端同源）。以前界面用
      ±150 V 容差、后端用 ±120 V —— 实测 −880 V 时界面打「在工作点 ✅」、
      后端判「偏离工作点」并在数据头标红，用户按绿灯往下扫，出来的数据不可比。
    """
    if sp_optics is not None:
        try:
            return sp_optics.hv_workpoint_state(v)
        except Exception:                # noqa: BLE001
            pass
    # 极端降级（sp_optics 不可用）：保持与后端一致的档位口径
    if abs(v) < 20:
        return 'off', u'高压 %.0f V' % v
    if abs(abs(v) - 1000) < 120:
        return 'ok', u'高压 %.0f V' % v
    return 'off_point', u'高压 %.0f V' % v


def _mode_reg_text(st):
    """「工作模式」页的登记行：触发 / 增压 / 实际高压 / 登记时间。"""
    if sp_optics is not None:
        _tm = _label_of(getattr(sp_optics, 'TRIG_MODES', ()), st.trig_mode,
                        u'模式 B · 内部自触发（AUX1）')
        _hm = _label_of(getattr(sp_optics, 'HV_MODES', ()), st.hv_mode,
                        u'Remote · 程序控压（AUX2）')
    else:
        _tm = (u'模式 B · 内部自触发（AUX1）' if st.trig_mode == 'B'
               else u'模式 A · 外部 TTL 边沿触发')
        _hm = (u'Remote · 程序控压（AUX2）' if st.hv_mode == 'remote'
               else u'Local · 面板电位器手动')
    _hvbit = u''
    if st.local:
        # ★ Local 时把**登记的实际高压**一并显示 —— 它是数据头 HV 的来源，
        #   藏在别处就等于没登记。来源必须写明：人工输入，不是在线读数。
        if st.hv_disk is None:
            _hvval = u'未登记（程序读不到）'
        elif not st.hv_disk:
            _hvval = u'0 V（未加高压，人工输入）'
        else:
            _hvval = u'%.0f V（人工输入，非在线读取）' % st.hv_disk
        _hvbit = u'　|　实际高压 = %s' % _hvval
    return (u'触发 = %s　|　增压 = %s%s　（登记于 %s）'
            % (_tm, _hm, _hvbit, st.reg_ts or u'—'))


def _workmode_line(st):
    """测试报告的"工作模式"行：说明高压等项的判据来自哪里（在线 / 人工登记）。"""
    if sp_optics is not None:
        _tm = _label_of(getattr(sp_optics, 'TRIG_MODES', ()), st.trig_mode,
                        u'模式 B · 内部自触发（AUX1）')
        _hm = _label_of(getattr(sp_optics, 'HV_MODES', ()), st.hv_mode,
                        u'Remote · 程序控压（AUX2）')
    else:
        _tm = (u'模式 B · 内部自触发（AUX1）' if st.trig_mode == 'B'
               else u'模式 A · 外部 TTL 边沿触发')
        _hm = (u'Remote · 程序控压（AUX2）' if st.hv_mode == 'remote'
               else u'Local · 面板电位器手动')
    _extra = u''
    if st.local:
        if st.hv_disk is None:
            _extra = u'；实际高压未登记（程序读不到）'
        elif not st.hv_disk:
            _extra = u'；实际高压 = 0 V（未加高压）'
        else:
            _extra = u'；实际高压 = %.0f V（人工输入，非在线读取）' % st.hv_disk
    return u'工作模式：%s｜%s%s' % (_tm, _hm, _extra)


def _mode_note_text(st):
    """「工作模式」页的选择后果说明 —— 只留**别处没有**的那条。

    ★ 2026-10-23（UI/UX S7）去重：原先「连接与高压」页还有一条
      `lbl_hv_mode` 说同一件事（Local 下程序读不到高压 ⇒ 数据头 HV 不可信）。
      rc4 起 `lbl_hv_mode` 已删除：那条事实的唯一出口是连接页的 L2 状态行
      （`hv.state.local_*`），本页只说**时间轴**这条后果。
    ★ 2026-11-09：连"见连接页"的交叉引用也去掉 —— 阶段①就在上一页，
      页面导航本身已经说明了去哪看。
    ★ 2026-11-10：文案改引用 `sp_uitext`（L2，≤40 字）。
    """
    if st.trig_mode == 'B':
        return u'· %s' % T.short('mode.note.B')
    return u'· %s' % T.short('mode.note.A')


# ==================== 渲染表 ====================
def render_hv_mode_region(st):
    """「高压 + 工作模式」区 → {控件名: (文本, 前景色, 可用态)}。

    未涉及的维度给 `None`，调用方只写非 None 的 —— 这样一个渲染表能同时管
    纯文本标签（`lbl_*`）和输入控件（`ent_*` / `btn_*` 的 state）。

    返回 dict 可直接当差异缓存的签名（值都是可比较的标量）。
    """
    local = st.local
    out = {}

    # ---- ① lbl_aux2：AUX2 实测 → 高压 ----
    #   Remote：AUX2 × HV_SCALE 就是高压，可显示换算值。
    #   Local ：AUX2 与实际高压无关 ⇒ 只报登记值，否则会显示一个"根本不存在的高压"。
    if local:
        if st.hv_disk is None:
            _a2txt = u'未登记（面板手动）'
        elif not st.hv_disk:
            _a2txt = u'登记值 0 V（未加高压，面板手动）'
        else:
            _a2txt = u'登记值 %.0f V（面板手动）' % st.hv_disk
        out['lbl_aux2'] = (_a2txt, None, None)
    else:
        # ★ 2026-10-22：hv_meas=None = AUX2? 读失败 ⇒ 显示"—"而不是 0 V
        #   （"读不到"不等于"没高压"，同 _render_hv_lamp 口径）。
        _hv_txt = (u'高压 %.0f V' % st.hv_meas) if st.hv_meas is not None \
            else u'高压 —（读数失败）'
        out['lbl_aux2'] = (u'%s V → %s' % (st.aux2 or u'—', _hv_txt),
                           None, None)

    # ---- ② lbl_hv_state：本分区**唯一**的 L2 状态（工作点 / Local 登记值）----
    #   ★ 2026-11-10：原 `lbl_hv_warn` 改名 —— 它装的不只是"警告"，而是本区
    #     唯一的动态事实（`_state` 后缀是 L2 容器的命名口径，守卫按它统计）。
    #     同时删掉 `lbl_hv_mode`：那条"增压方式后果"与这里说的是同一事实，
    #     一个分区两条同义长句正是 fun 说的"臃肿"。
    out['lbl_hv_state'] = _render_hv_warn(st)

    # ---- ③ lbl_hv_manual：登记值回显 + "文本框改了但没确认"的提醒 ----
    out['lbl_hv_manual'] = _render_hv_manual(st)

    # ---- ④ lbl_mode_reg / ⑤ lbl_mode_note ----
    out['lbl_mode_reg'] = (marked('reg', _mode_reg_text(st)), None, None)
    out['lbl_mode_note'] = (_mode_note_text(st), None, None)

    # ---- ⑦ 输入行可用态：Remote 下置灰（填了也没用，是假承诺）----
    _s = u'normal' if local else u'disabled'
    out['ent_hv_manual'] = (None, None, _s)
    out['btn_hv_manual'] = (None, None, _s)
    return out


# ==================== P2 渲染表：「单色仪与光路」+ 扫描页光栅提示 ====================
def render_optics_region(st):
    """光学件区 → {控件名: (文本, 前景色, 可用态)}。

    只涉及三个**只读标签**（可编辑输入框的值不走这里，见模块头部 P2 边界说明）：
      lbl_gr_note  扫描页的光栅匹配 / 自动换提示
      lbl_wl_cal   「单色仪与光路」页的波长标定修正状态行
      lbl_exit_calc 出口缝登记框旁的刻度提示
    """
    return {
        'lbl_gr_note': _render_gr_note(st),
        'lbl_wl_cal': _render_wl_cal(st),
        'lbl_exit_calc': _render_exit_calc(st),
    }


def _render_gr_note(st):
    """扫描页光栅提示：不匹配就黄字明说（不硬拦，但要让操作者看见）。"""
    # ---- 「按波长自动换」开着 ⇒ 不再报"不匹配"，改说分界在哪、会不会切 ----
    if st.gr_switch and st.gr_switch > 0 and st.scan_start is not None \
            and st.scan_stop is not None:
        _sw = st.gr_switch
        _lo, _hi = min(st.scan_start, st.scan_stop), max(st.scan_start, st.scan_stop)
        if _lo < _sw < _hi:
            return (u'光栅策略：按波长自动换（分界 %.1f nm）— 扫描中途切 1 次'
                    u'（+56~62 s），分界处插重叠点；跨分界不可当一条连续谱' % _sw,
                    C_WARN, None)
        _which = 1 if _hi <= _sw else 2
        return (u'光栅策略：按波长自动换（分界 %.1f nm）— 本波段均落在'
                u'光栅 %d 高效区，不跨分界' % (_sw, _which), C_OK, None)
    # ---- 手选光栅 vs 波段匹配检查 ----
    try:
        g = int(float(st.gr_raw))
    except (TypeError, ValueError):
        g = 0
    if g not in (1, 2) or st.scan_start is None or st.scan_stop is None:
        return (u'', sem_fg('note'), None)     # 读不到/未选/参数没填好 ⇒ 不拦也不提示
    fit, why = grating_fit_note(g, st.scan_start, st.scan_stop)
    if fit:
        return (u'光栅（在「单色仪与光路」模块选的）：%s ｜ %s ✅'
                % (_grating_name(g), why or u'匹配'), C_OK, None)
    # why 已经是一句完整的判定（含片名与原因），别再包一层"…不匹配"，否则重复
    return (u'%s —— 换片请到「单色仪与光路」模块（切换需 56~62 s）' % why,
            C_WARN, None)


def _grating_name(g):
    """光栅中文名（唯一来源 sp_optics.GRATING_NAMES）。"""
    if sp_optics is not None:
        try:
            return sp_optics.GRATING_NAMES.get(g, u'光栅 %s' % g)
        except Exception:                    # noqa: BLE001
            pass
    return u'光栅 %s' % g


def _render_wl_cal(st):
    """「波长标定修正」状态行：已启用（常态）/ 未启用（黄）/ 读取失败（红）。"""
    if st.wl_cal_err:
        return (u'波长标定修正状态读取失败：%s' % st.wl_cal_err, C_BAD, None)
    d = st.wl_cal_state
    if not d:
        return (u'', C_SUB, None)            # 还没读过（页面还没建起来）
    if not d.get('enabled', True):
        return (u'⚠ 波长标定修正未启用：设波长按标称原值下发'
                u'（要恢复就把 波长标定.json 的 enabled 改回 true）', C_WARN, None)
    try:
        g1, g2 = d['grating1'], d['grating2']
    except (KeyError, TypeError):
        return (u'波长标定修正状态读取失败：五点表缺 grating1/grating2', C_BAD, None)
    return (u'波长标定修正已启用（配置 %s）：设 W 自动设 W−Δ；'
            u'光栅 1（≤575 nm）Δ %+.3f ~ %+.3f nm；'
            u'光栅 2（>575 nm）Δ ≈ %+.3f nm'
            % (d.get('updated', '?'), g1[0][1], g1[-1][1], g2[0][1]), C_TEXT, None)


def _render_exit_calc(st):
    """出口缝登记框旁的提示。

    ★ 只显示"刻度 / 满量程"与登记时间，**不显示 µm 换算** —— 出口狭缝没有固定
      换算关系（fun 2026-10-07 明确），显示换算值会让人误以为刻度 = 缝宽 µm，
      进而拿它做跨次定量比较。判的始终是**刻度**，仍不换算。
    """
    v = (st.exit_raw or '').strip()
    if sp_optics is not None:
        try:
            stt, hint = sp_optics.exit_slot_validate(v)
        except Exception:                    # noqa: BLE001
            stt, hint = ('empty', u'未登记') if not v else ('ok', v)
    else:
        stt, hint = ('empty', u'未登记') if not v else ('ok', v)
    if stt == 'empty':
        return (u'未登记', C_WARN, None)
    if stt == 'out':
        return (hint, C_BAD, None)
    tail = (u'（上次登记 %s）' % st.exit_reg_ts) if st.exit_reg_ts else ''
    # ② reg：登记值正常态用登记类样式（深色），比说明文字更醒目、一看就是"人填的值"
    return (hint + tail, sem_fg('reg'), None)


# ==================== P3 渲染表：暗本底提示 + 底部统一状态行 ====================
def render_status_region(st):
    """状态区 → {控件名: (文本, 前景色, 可用态)}。

    三个目标：
      lbl_bg_note        「波长扫描」页暗本底模式旁的提示（基线有没有、测于何时）
      lbl_bottom_state   底部统一状态行（跟当前页签对应的那条流水）
      var_bottom_mode    模式名（**textvariable** ⇒ 调用方用 .set()）；rc55 起不上屏，
                         状态行已含模式，保留给页签归约与测试
    """
    return {
        'lbl_bg_note': _render_bg_note(st),
        'lbl_bottom_state': _render_bottom_state(st),
        'var_bottom_mode': (_render_bottom_mode(st), None, None),
    }


def _render_bg_note(st):
    """暗本底模式旁的提示：两类基线各自有没有、测于何时。

    ★ 与后端同源的只有"口径"：这里只读本地基线文件做提示文字，真取值在后端做。
    """
    fb, sb = st.bg_fixed, st.bg_scan
    if st.bg_sub == 'none':
        return (u'不扣：cps_bg_sub 写 0', C_SUB, None)
    if st.bg_sub == 'fixed':
        if fb:
            # ★ 2026-10-23：阶段列占宽后本行只剩 ~380 px，换成"·"短分隔；
            #   全量信息（n / 时刻）仍在，删掉的只有重复的单位说明。
            return (u'定波长基线 %.0f cps · CV %.1f%% · n=%d · 登记于 %s'
                    % (fb.get('mean', 0), fb.get('cv', 0), fb.get('n', 0),
                       fb.get('ts', '?')), C_SUB, None)
        return (u'还没有定波长基线 → 请到校准页点「暗本底基线（30 点）」', C_WARN, None)
    # bg_sub == 'scan'
    if not sb:
        return (u'还没有扫描基线 → 请点「暗本底扫描基线」；没有它会退回定波长基线',
                C_WARN, None)
    txt = (u'扫描基线 %d 点（%.0f~%.0f nm）· 登记于 %s'
           % (sb['n'], sb['lo'], sb['hi'], sb['ts']))
    if fb:
        txt += u'　｜定波长 %.0f cps' % fb.get('mean', 0)
    return (txt, C_SUB, None)


# ★ rc56：状态行按**严重程度**着色（正常灰、暂停/中止橙、失联/失败红）。
#   判据只看文字本身（状态行是唯一出口），不靠调用方另传级别 —— 各事件分支
#   在写 var_scan_state 时已经用了 ★ / ⚠ / "未通过" 这些约定记号。
_STATE_ERR = (u'失联', u'失败', u'未通过', u'错误', u'异常',
              u'未生成', u'不足', u'没有回报', u'已复位')
# ★ rc57：不要写"已请求"——「已请求继续」是正常动作，不是警告；
#   「已请求暂停」仍会命中下面的「暂停」变橙。
_STATE_WARN = (u'暂停', u'中止', u'终止', u'作废')


def state_level(text):
    """状态文字 → 'err' / 'warn' / 'ok' / 'idle'（纯函数，单测可直接断言）。"""
    t = (text or u'').strip()
    if not t:
        return 'idle'
    if t.startswith(u'★') or any(k in t for k in _STATE_ERR):
        return 'err'
    if t.startswith(u'⚠') or any(k in t for k in _STATE_WARN):
        return 'warn'
    return 'ok'


def _state_fg(text):
    _lv = state_level(text)
    return C_BAD if _lv == 'err' else (C_WARN if _lv == 'warn' else C_SUB)


def _render_bottom_state(st):
    """底部统一状态行：跟当前页签对应的那条流水，没话说时给兜底默认值。

    ★ 2026-10-07（fun 指出"两种模式互换时底部状态没同步"）：波长扫描与时间扫描
      各有自己的状态行，切页时底部不能还留着上一页的字。
    ★ rc56：同时给出严重程度色（正常灰 / 暂停橙 / 失联红）。
    """
    if st.bottom_tab == 'tscan':
        t = st.tscan_state_text or u'未开始'
        return (t, _state_fg(t), None)
    if st.bottom_tab == 'mon':
        t = st.mon_state_text or u'未监测'
        return (t, _state_fg(t), None)
    if st.bottom_tab == 'none':
        # 非采集页：底部状态行留空，不拿"波长扫描"张冠李戴
        return (u'', None, None)
    t = st.scan_state_text or u'未扫描'
    return (t, _state_fg(t), None)


def _render_bottom_mode(st):
    """模式名（跟着页签走）。rc55 起不上屏 —— 状态行已含模式，见 render_status_region。"""
    return {'tscan': u'时间扫描', 'mon': u'光路监测',
            'none': u''}.get(st.bottom_tab, u'波长扫描')


def _render_hv_warn(st):
    """高压提醒。Local 下**不能按 AUX2 判工作点**（那时 AUX2 与高压无关）。"""
    if st.local:
        if st.hv_disk:
            # 登记值在工作点 ⇒ 只是"人工来源"的说明，不必用告警色；
            # 不在工作点才需要醒目（与测试高压项的 ok/异常同口径）
            _st, _ = _wp_state(st.hv_disk)
            # ★ 2026-11-10（说明文字分层 P0）：这条原来是"事实 + 定义 + 操作指引"
            #   揉在一起的一句话（见交接_UI说明文字系统整改）。现在只留**事实**：
            #   登记值 + 「非实测」+ 登记时间。定义与指引去 tooltip / 说明页。
            _txt = T.short('hv.state.local_registered', v=st.hv_disk,
                           ts=_ts_short(st.reg_ts))
            return ((u'★ ' + _txt) if _st != 'ok' else _txt,
                    C_WARN if _st != 'ok' else C_SUB, None)
        return (T.short('hv.state.local_unregistered'), C_BAD, None)

    if st.hv_meas is None:
        # ★ 还没读过 ⇒ 不置评。"没数据"不等于"高压是 0 V"，别把未读当成未开。
        # ★ 2026-10-23：但不留空行 —— 空标签会在"PMT 高压"区留一条看不见的
        #   空白，看着像排版坏了。给一句中性事实，同时保持"未读取 ≠ 未开"。
        return (T.short('hv.state.unread'), C_SUB, None)
    try:
        v = float(st.hv_meas)
    except (TypeError, ValueError):
        return (u'', C_SUB, None)

    _st, _txt = _wp_state(v)
    if _st == 'off':
        return (T.short('hv.state.off'), C_BAD, None)
    if _st == 'ok':
        return (_txt, C_OK if u'✅' in _txt else C_SUB, None)
    return (u'⚠ ' + _txt, C_BAD, None)


def _render_hv_manual(st):
    """「面板实际高压」输入行的回显。

    ★ 文本框里的值与盘上不一致时必须说"未确认"：否则界面上框里是 −950、
      回显却写"当前登记值 −1000 V"，自相矛盾 —— 而真正写进数据头的是盘上那个值，
      看回显的人会被误导。
    ★ 2026-11-10：文案改为引用 `sp_uitext`（唯一来源），本函数只负责**选哪一条**
      + 填值 + 定色，不再自己拼句子。
    """
    if not st.local:
        return (marked('reg', T.short('hv.manual.remote')),
                sem_fg('reg'), None)
    v = st.hv_disk
    _ok, fv, err = hv_field_check(st.hv_field_raw)
    if not _ok:
        # 空 ⇒ 引导去填；非数字 / 超限 ⇒ 把**原因直接写在回显行**上，
        #   不用等点按钮才在日志里看到（以前是瞬时写一句、下一帧就被刷掉）。
        if u'空的' in err:
            return (marked('reg', T.short('hv.manual.empty')), C_BAD, None)
        return (marked('reg', T.short('hv.manual.invalid', err=err)), C_BAD, None)
    if v and abs(fv - float(v)) < 1e-6:
        return (marked('reg', T.short('hv.manual.ok', v=float(v))),
                sem_fg('reg'), None)
    return (marked('reg',
                   T.short('hv.manual.pending', f=fv,
                           v=(u'%.0f V' % v) if v else u'（无）')), C_WARN, None)


# ==================== P4 渲染表：连接/仪器状态灯 ====================
def render_sr_state_region(st):
    """「SR430 配置」页同步灯 → {控件名: (文本, 前景色, 可用态)}。

    ★★ 2026-10-23（UI/UX S4）改名并瘦身：本表原名 `render_link_region`，管的是
      顶栏 4 盏状态灯 + 本灯。顶栏那 4 盏（服务 / SR430 / 单色仪 / 高压）与
      **阶段①灯同源**（都读 UiState 的 link_on / sr430_on / sham_on / hv_live），
      属同一事实的两个出口 ⇒ 顶栏灯已随 S4 删除，本表只剩 SR430 配置页这一盏。
      ⚠ 那 4 个事实不是丢了，是换了出口：
        · 连接三态（含"还没连过"、USB 假死、指名哪个没连）→ 阶段①灯
          `_stage_instruments`，文案比原来的灯更具体；
        · 高压数值 → `render_topbar_region` 的 `lbl_hv_read`（它是实时读数，不是灯）。
    ★ 断开（link_on=False）时本灯作废：显示的是"上次连接时"服务推来的历史值，
      不擦掉会让人以为服务还在。
    ★ link_on=None（还没连过）⇒ 返回空表，调用方一个控件都不写。
    """
    if st.link_on is None:                 # 启动阶段：保持初始文案
        return {}
    if not st.link_on:
        return {'lbl_sr_state': (u'● 未连接（服务已断开）', C_BAD, None)}
    return {'lbl_sr_state': _render_sr_state(st)}


_SR430_ERR_TEXT = {
    'no_adapter': u'GPIB 适配器未找到',
    'no_response': u'无响应（未开机 / 线松）',
    'lost': u'运行中掉线',
}
_MONO_ERR_TEXT = {
    'busy': u'被其他程序占用',
    'timeout': u'USB 假死',
    'no_device': u'未枚举到设备',
    'dll': u'SDK 加载失败',
    'init': u'SDK 初始化失败',
    'bad_output': u'探测输出异常',
    'keepalive': u'运行中掉线',
}


def _err_text(err, table):
    if not err:
        return u''
    return table.get(err, str(err))


def render_instr_switch(st):
    """「仪器连接」开关 + 状态行 + 断开高压提示。

    返回 {控件名: (文本, 前景色, 可用态)}，另含特殊键 `var_instr_on`（bool）。
    ★ 开关 ON/OFF **由实际连接态推导**，不单独存"用户意愿" —— 否则连接失败时
      开关会骗人。connecting 期间 ON；部分连接也算 ON（有一台连着）。
    ★ 控件可用态不在这里写（None）：仪器忙/连接中由 `_apply_busy_ui` 的 gate 统一管。
    ★ rc44：分别给出 SR430 / 单色仪的失败原因；连接中显示当前在等哪台。
    """
    if st.link_on is None:
        return {}
    if not st.link_on:
        return {'chk_instr': (u'仪器连接', C_IDLE, None),
                # ★ 2026-11-10：状态行只报事实（12 字内）；"打开开关会先拉起服务"
                #   属操作指引，已在开关的 tooltip（conn.close.help）里。
                'lbl_instr_state': (u'服务未连接 · 开则拉起服务',
                                    C_BAD, None),
                'lbl_instr_hv_note': (u'', C_BAD, None),
                'var_instr_on': False}
    if st.connecting:
        if st.connect_stage == 'mono':
            _txt = u'连接中：单色仪 USB（冷态可能需要数分钟，请等它结束）'
        elif st.connect_stage == 'sr430':
            _txt = u'连接中：SR430（GPIB）…'
        else:
            _txt = u'连接中…（请等它结束）'
        return {'chk_instr': (u'仪器连接', C_TEXT, None),
                'lbl_instr_state': (_txt, C_WARN, None),
                'lbl_instr_hv_note': (u'', C_BAD, None),
                'var_instr_on': True}
    _sr_why = _err_text(st.sr430_err, _SR430_ERR_TEXT)
    _mo_why = _err_text(st.sham_err, _MONO_ERR_TEXT)
    if st.sr430_on and st.sham_on:
        txt, fg, on = u'已连接（SR430 + 单色仪）', C_OK, True
    elif st.sr430_on or st.sham_on:
        _sr_txt = u'SR430 ✓' if st.sr430_on else (
            u'SR430 ✗' + (u'（%s）' % _sr_why if _sr_why else u''))
        _mo_txt = u'单色仪 ✓' if st.sham_on else (
            u'单色仪 ✗' + (u'（%s）' % _mo_why if _mo_why else u''))
        txt, fg, on = (u'部分连接：' + _sr_txt + u' / ' + _mo_txt), C_WARN, True
    else:
        txt, fg, on = u'未连接', C_MUTED, False
        _whys = []
        if _sr_why:
            _whys.append(u'SR430：' + _sr_why)
        if _mo_why:
            _whys.append(u'单色仪：' + _mo_why)
        if _whys:
            txt += u'（' + u'；'.join(_whys) + u'）'
    note = u''
    if not st.sr430_on and not st.sham_on and st.disconnected:
        # ★ 2026-11-10：安全提示也进注册表 —— 它是"L2 一句话"，不是随手写的日志文案。
        if st.hv_at_disconnect is None:
            note = T.short('conn.hv_disconnect.unknown')
        elif abs(st.hv_at_disconnect) > 20:
            note = T.short('conn.hv_disconnect.notzero', v=st.hv_at_disconnect)
    return {'chk_instr': (u'仪器连接', C_TEXT, None),
            'lbl_instr_state': (txt, fg, None),
            'lbl_instr_hv_note': (note, C_BAD, None),
            'var_instr_on': bool(on)}


def render_mono_caps(caps):
    """单色仪能力快照 → (文本, 前景色)。

    caps 由后端 `probe_mono_caps()` 生成；None/空 = 还没读过。
    只做排版，不重算"在不在位"；issues 原样点名（最多显示 3 条）。
    """
    if not caps:
        return (u'设备能力：未读取（连接单色仪后自动读取）', C_IDLE)
    # ★ 一行摘要：连接页在 678 高度下已经比较满，多一行会切掉「暗本底测量」。
    #   焦距等细节放测试报告（_mono_caps_fields）。
    _bits = [str(caps.get('serial') or u'设备?')]
    _gs = caps.get('gratings') or []
    _bits.append(u'光栅 %d 片' % len(_gs))
    _slits = caps.get('slits') or {}
    try:
        _sp = any(bool(v.get('present')) for v in _slits.values())
    except AttributeError:
        _sp = False
    _bits.append(u'狭缝 #1' if _sp else u'狭缝未在位')
    _fl = caps.get('flippers') or {}
    try:
        _fo = _fl.get(2) or _fl.get('2') or {}
        _fpresent = bool(_fo.get('present'))
        _fport = _fo.get('port')
    except AttributeError:
        _fpresent, _fport = False, None
    if not _fpresent:
        _bits.append(u'出口摆镜未在位')
    elif _fport == 1:
        _bits.append(u'出口摆镜 1（侧出）')
    elif _fport == 0:
        # ★ 2026-11-02：只显示"在位"会让掉电回落 0 的摆镜看着一切正常；
        #   位置是这条摘要里最该一眼看见的事（0 = 光到不了 PMT）。
        _bits.append(u'出口摆镜 0（直通）')
    else:
        _bits.append(u'出口摆镜（位置未知）')
    _fw = caps.get('filter') or {}
    if _fw.get('present'):
        _cnt = int(_fw.get('count') or 0)
        _bits.append((u'滤光片轮 %d 位' % _cnt) if _cnt else u'滤光片轮')
    else:
        _bits.append(u'滤光片轮未在位')
    _bits.append(u'快门在位' if caps.get('shutter') else u'快门未装')
    _txt = u'设备：' + u' · '.join(_bits)
    _issues = caps.get('issues') or []
    if _issues:
        _txt += u' ⚠ %d 项不符（见测试报告）' % len(_issues)
        return (_txt, C_WARN)
    return (_txt, sem_fg('note'))


def render_topbar_region(st):
    """顶栏读数区 → {控件名: (文本, 前景色, 可用态)}。

    ★★ 2026-10-23（UI/UX S4）：顶栏从"4 盏状态灯 + 读数"改成**纯读数**。
      cps / 峰值是采集时的核心读数，与阶段灯的"就绪状态"是两类信息，
      顶栏必须保留；4 盏灯删掉（与阶段①同源重复，见 render_sr_state_region）。
    ★ 2026-10-24（T6）：再瘦身 + 新增「当前 nm」——
      · 删 lbl_read（物理量小字行：CNTS/单 bin 均峰/窗口/活时间）——那是
        "换算说明"不是读数，说明书 §5.5 与 CSV 数据头有，顶栏不复述；
      · 新增 lbl_wl：仪器实际波长（四路喂入见 App._topbar_wl）；
      · 高压挪到行尾（本表只写 fg 与文案，顺序由 _TOPBAR_REGION_ORDER 定）。
    ★ 服务断开 ⇒ 读数区整行退场（灰字）：补偿删灯后"断开"的显著性下降
      （原来是 12pt 红字一眼可见；现在由"整条读数区退场" + 阶段①序号变红承担）。
      ⚠ 灰用 C_IDLE 而不是 C_DISABLED：C_DISABLED(#eeeeee) 是输入框底色，
        放在白色卡片上当前景色几乎看不见 —— "退场"要看得见是灰，不是看不见。
    ★ 只写 fg、不动 text：cps/峰值/nm 是实时数值流（命令式写），不进渲染表。
    """
    if st.link_on is None:                 # 启动阶段：保持初始文案
        return {}
    if not st.link_on:
        return {
            'lbl_hv_read': (u'高压 —（服务已断开，实际值未知）', C_IDLE, None),
            'lbl_cps': (None, C_IDLE, None),
            'lbl_sub': (None, C_IDLE, None),
            'lbl_wl': (None, C_IDLE, None),
        }
    # ★ 2026-10-24（连接开关 P2）：仪器未连接（开关 OFF）时读数退场；
    #   高压文案区分"启动即 OFF"与"手动断开且未归零"，后者必须显眼。
    if not st.sr430_on and not st.sham_on:
        if (st.disconnected and st.hv_at_disconnect is not None
                and abs(st.hv_at_disconnect) > 20):
            _txt = (u'高压 —（已断开；断开前 %.0f V，未归零）'
                    % st.hv_at_disconnect)
            _fg = C_BAD
        elif st.disconnected:
            _txt, _fg = u'高压 —（已断开；断开前未知）', C_BAD
        else:
            _txt, _fg = u'高压 —（仪器未连接）', C_IDLE
        return {
            'lbl_hv_read': (_txt, _fg, None),
            'lbl_cps': (None, C_IDLE, None),
            'lbl_sub': (None, C_IDLE, None),
            'lbl_wl': (None, C_IDLE, None),
        }
    # SR430 没连上时高压读不到（单色仪单独连上也算部分连接）
    if not st.sr430_on:
        _hv_txt, _hv_fg = u'高压 —（SR430 未连接，无法读取）', C_IDLE
    else:
        _hv_txt, _hv_fg, _ = _render_hv_lamp(st)
    return {
        'lbl_hv_read': (_hv_txt, _hv_fg, None),
        'lbl_cps': (None, sem_fg('readout_big'), None),
        'lbl_sub': (None, C_MUTED, None),
        'lbl_wl': (None, C_MUTED, None),
    }


def _render_sham_lamp(st):
    """单色仪连接灯：USB 假死（timeout）单独一档，提示重插 USB。"""
    if not st.sham_on and st.sham_err == 'timeout':
        return (u'● 单色仪 USB 假死（重插 USB）', C_BAD, None)
    return (u'● 单色仪 %s' % (u'已连接' if st.sham_on else u'未连接'),
            C_OK if st.sham_on else C_BAD, None)


def _render_hv_lamp(st):
    """顶部高压灯：hv_live = 后端状态推来的高压（V，负值）；None = 还没推过。

    ★ 与「高压 + 工作模式」区的分工：那边讲 AUX2/登记值口径与工作点判据，
      这里只报"现在高压是多少"这一个事实，判据只有 |hv|<20 算已归零。
    ★ 2026-10-22：hv_known=True 而 hv_live=None = 后端报告过但 AUX2? 读失败
      ⇒ 显示"—（读数失败）"（黄色）。绝不能显示"已归零"：读不到 ≠ 归零。
    ★ 2026-10-23（fun）：Local（面板手动）下高压不是读来的 —— 顶部灯只报
      登记值并注明"非在线"，未登记就报"未登记"；绝不按 AUX2 说"已归零"。
    """
    if st.local:
        if st.hv_disk:
            return (u'高压 手动 · 登记 %.0f V（非在线）' % st.hv_disk,
                    C_TEXT2, None)
        return (u'高压 手动 · 未登记', C_WARN, None)
    if st.hv_live is None:
        if st.hv_known:
            return (u'高压 —（AUX2? 读数失败）', C_WARN, None)
        # ★ 2026-10-23：写中性事实，**不能返回 None 保留旧值** ——
        #   断线时灯是"高压 —（服务已断开…）"，重连后若这里不写，
        #   那句"服务已断开"会一直挂着（截图复核时抓到的自相矛盾）。
        return (u'高压 —（未读取）', C_IDLE, None)
    try:
        fv = float(st.hv_live)
    except (TypeError, ValueError):
        return (None, None, None)
    if abs(fv) < 20:
        return (u'高压 已归零', C_IDLE, None)
    return (u'高压 %.0f V' % fv, C_TEXT2, None)


def _render_sr_state(st):
    """「SR430 配置」页同步灯：有改动未应用 / 已与仪器同步 / 还没读取过。"""
    if st.sr_dirty:
        return (u'● 有改动（未应用）', C_WARN, None)
    if st.sr_synced:
        return (u'● 已与仪器同步', C_OK, None)
    return (u'● 未读取', C_IDLE, None)


# ==================== P4 渲染表：三页导出回执灯 ====================
def render_export_region(st):
    """导出回执灯 → {控件名: (文本, 前景色, 可用态)}。

    ★ 回执灯有两种事实叠在同一个控件上：
        状态（扫描中 / 可导出 / 数据不足）—— 由任务生命周期推进；
        回执（已导出曲线图…）—— 用户点导出按钮的瞬时结果。
      回执优先显示，被下一次状态推进自然覆盖 —— 语义就是"刚才导出过"。

    ★★ 2026-10-23（UI/UX S6）：原来这里有 `lbl_export` / `lbl_tscan_export` /
      `lbl_mon_export` 三个键，对应扫描页/时间扫描页/监测页各自的回执灯；
      导出收拢到独立「导出」页后那三个控件已不存在，只剩导出页一盏 `lbl_export_hub`
      （按选中的数据类型取对应那条事实）。三个死键已删，断言同步改到 hub 上。
    """
    _src = {'scan': (st.exp_scan, st.exp_flash_scan, u'扫描中…'),
            'tscan': (st.exp_tscan, st.exp_flash_tscan, u'时间扫描中…'),
            'mon': (st.exp_mon, st.exp_flash_mon, u'监测中…')}
    _sel = _src.get(st.export_src, _src['scan'])
    _hub_state = _sel[0]
    # ★ 2026-10-23：没有导出事件、但盘上/内存里确实有可导数据 ⇒ 回执照也要亮，
    #   否则阶段灯写"可导出"、导出页却写"暂无导出记录"（同一事实两种说法）。
    if _hub_state is None and (st.data_avail or {}).get(st.export_src):
        _hub_state = 'ok'
    _type_note = {
        'scan': u'波长扫描：主 CSV（9 列）+ 曲线 / 摘要 / Excel 三件',
        'tscan': u'时间扫描：主 CSV + 曲线 / 摘要 / Excel 三件',
        'mon': u'光路监测：无主文件；三件由本次监测数据生成，跟后端记录同 stem',
    }
    return {
        # ★ 2026-10-23 P5：导出页一盏合并回执灯（按选中的数据类型取对应事实）。
        #   一个事实一个出口：三页各自的灯随导出收拢已删，本表只留这一盏。
        'lbl_export_hub': _render_export_lamp(_hub_state, _sel[1], _sel[2]),
        'lbl_export_type_note': (_type_note.get(st.export_src,
                                                _type_note['scan']),
                                 sem_fg('note'), None),
    }


def _render_export_lamp(state, flash, run_txt):
    if flash:
        return (flash, C_OK, None)
    if state == 'run':
        return (run_txt, sem_fg('note'), None)
    if state == 'insufficient':
        return (u'数据不足，未生成文件', C_WARN, None)
    if state == 'ok':
        return (u'可导出（曲线图 / 数据 / 摘要）', C_OK, None)
    return (None, None, None)              # 还没跑过 ⇒ 保持页面初始文案


# ==================== P3 渲染表：阶段列状态灯 ====================
# ★ 只依据 UiState 的事实，不读盘、不发命令、不猜。
# ★ 五档灯：ok=●绿 / bad=●红 / warn=⚠橙 / idle=○灰 / none=—灰（无"就绪"概念）
_STAGE_LAMP = {
    'ok':   ('●', C_OK),
    'bad':  ('●', C_BAD),
    'warn': ('⚠', C_WARN),
    'idle': ('○', C_IDLE),
    'none': ('—', C_IDLE),
}


def _avail_names(av):
    """数据可用性 dict → ['波长扫描', ...]（顺序固定，便于差异缓存）。"""
    out = []
    if (av or {}).get('scan'):
        out.append(u'波长扫描')
    if (av or {}).get('tscan'):
        out.append(u'时间扫描')
    if (av or {}).get('mon'):
        out.append(u'光路监测')
    return out


def _stage_instruments(st):
    """仪器模块：只报**连接事实**（服务推来的），未连/断开都要说清。"""
    if st.link_on is None:
        return ('idle', u'○ 服务未连接（还没连过）')
    if not st.link_on:
        _n = (u'（%s）' % st.link_note) if st.link_note else u''
        return ('bad', u'● 服务已断开%s' % _n)
    if st.sham_err == 'timeout':
        return ('bad', u'● 单色仪 USB 假死（重插 USB）')
    if st.sr430_on and st.sham_on:
        return ('ok', u'● SR430 / 单色仪 均已连接')
    _miss = []
    if not st.sr430_on:
        _miss.append(u'SR430')
    if not st.sham_on:
        _miss.append(u'单色仪')
    return ('bad', u'● %s 未连接' % u' / '.join(_miss))


def _stage_workmode(st):
    """工作模式：报**登记事实**（盘上 光学条件.json），不是连接状态。

    ★ 服务断开时登记值仍然有效（它是盘上的），所以灯不擦；detail 里补一句
      "服务断开"，避免把"已登记"误读成"现在能采"。
    """
    if st.local and st.hv_disk is None:
        return ('warn', u'⚠ Local 未登记实际高压')
    if st.reg_ts or st.hv_disk:
        _txt = (u'● 工作模式 已登记（%s / %s）'
                % (st.trig_mode or '?', st.hv_mode or '?'))
        if st.local and st.hv_disk:
            _txt += u' · 登记 %.0f V' % st.hv_disk
        if st.link_on is False:
            _txt += u'　·　服务断开（采集不可用）'
        return ('ok', _txt)
    return ('idle', u'○ 工作模式 未登记（用默认 %s / %s）'
            % (st.trig_mode or '?', st.hv_mode or '?'))


def _stage_acquire(st):
    """采集任务：**进行中** > **有数据** > 暂无。

    ★ 断线时 running 标志可能是上一次连接的残留，不能当"进行中"；
      数据可用性来自盘/内存，与服务无关，照实显示。
    """
    _av = _avail_names(st.data_avail)
    _running = None
    if st.scan_active:
        _running = u'波长扫描'
    elif st.tscan_active:
        _running = u'时间扫描'
    elif st.mon_on:
        _running = u'光路监测'
    if _running and st.link_on is not False:
        return ('ok', u'● 采集进行中：%s' % _running)
    if _av:
        _txt = u'● 有数据可导出（%s）' % u' / '.join(_av)
        if st.link_on is False:
            _txt += u'　·　服务断开'
        return ('ok', _txt)
    if st.link_on is False:
        return ('idle', u'○ 暂无数据（服务断开）')
    return ('idle', u'○ 暂无数据')


def _stage_export(st):
    """导出数据：只看**数据是否可导**（导出本来就是本地操作，不依赖服务）。"""
    _av = _avail_names(st.data_avail)
    if _av:
        return ('ok', u'● 可导出：%s' % u' / '.join(_av))
    return ('idle', u'○ 暂无可导出数据')


def _stage_maintain(st):
    """维护与说明：常驻可进入，没有"就绪"概念 —— 显示 —，不装灯。"""
    return ('none', u'常驻：与采集流程分开')


# ==================== P4 测试：统一检查项结构 ====================
DIMENSIONS = ('control', 'data', 'optics', 'calibration')
DIMENSION_LABEL = {
    'control': u'控制',
    'data': u'数据',
    'optics': u'光路',
    'calibration': u'校准',
}

# 后端 check 的 field 里这些名字归“光路”，其余归“控制”
_OPTICS_FIELDS = (u'光栅', u'波长', u'滤光片', u'出口摆镜', u'入缝',
                  u'出口缝')


# ---- 测试四层（★ 2026-10-24 T2）----
# 借鉴软件测试的单元/集成/系统/验收，但按本系统适配：
#   这里的"层"同时也是**耗时与代价**的梯度（秒级 → 十秒级 → 3~7 分钟 → 秒级），
#   所以一键只跑前两层，越往下越"接管全局"、越需要单独点。
LAYERS = (('unit', u'单元'), ('integration', u'集成'),
          ('system', u'系统'), ('acceptance', u'验收'))
# 来源 → 层（一对一；新增来源时在这里登记，别在各构造处散写）
LAYER_BY_SOURCE = {'check': 'unit', 'chain': 'integration',
                   'hgcheck': 'system', 'cal': 'unit',
                   'accept': 'acceptance'}
# 层 → 该层的"跑没跑过"时间戳键（health_ts 里的键；验收层 T4 接入）
TS_KEY_OF_LAYER = {'unit': 'check', 'integration': 'chain',
                   'system': 'hgcheck', 'acceptance': 'accept'}


class CheckItem(object):
    """单个检查项。字段名是渲染层/报告的取值契约，不要随手改。

    ★ 2026-10-24（测试分层 T2）：新增 `layer`（测到多深），与 `dimension`
      （测什么）**正交** —— 层管流程与入口（单元/集成/系统/验收），
      维度管报告切面（控制/数据/光路/校准）。两个都要，不是互相替代。
    """

    __slots__ = ('id', 'dimension', 'name', 'expect', 'actual', 'ok',
                 'severity', 'note', 'source', 'layer')

    def __init__(self, id, dimension, name, expect='', actual='', ok=None,
                 severity='info', note='', source='', layer=None):
        self.id = id
        self.dimension = dimension
        self.name = name
        self.expect = expect
        self.actual = actual
        self.ok = ok                    # True / False / None（未判定）
        self.severity = severity        # critical / warn / info
        self.note = note
        self.source = source            # check / chain / hgcheck / cal
        # 没显式给就按来源推 —— 来源与层的对应是**一对一**的，不该各处重复写
        self.layer = layer or LAYER_BY_SOURCE.get(source, 'unit')

    def as_dict(self):
        return dict((k, getattr(self, k)) for k in self.__slots__)


def check_item(name, value, ok, source='check', note='', state=None):
    """后端 check 的一条 field → 统一 CheckItem（dict）。

    ★ 期望值后端**没有发**（field 事件只有 name/value/ok）⇒ expect 留空，
      报告里显示“—（后端未提供）”，不伪造期望值。
    ★ 高压（2026-10-23 fun）：必须按**增压方式**判 ——
      Remote 是 AUX2 在线读回；Local 是人工登记值（程序读不到）。
      后端在 field 事件里带 `state` 说明来源，这里直接按它定 ok，
      不再从显示文本里猜。Local 未登记 = 数据头不可信（warn），
      而不是"高压 0 V"（那是拿 AUX2 残留值冒充实际值）。
    ★ BWTH=14 是扫描默认档，后端 value 里自带“属正常”说明 ⇒ 不记异常。
    """
    name = name or ''
    value = value or ''
    dim = ('optics' if name.startswith(_OPTICS_FIELDS) else 'control')
    note = note or ''
    if name == u'高压':
        _src = state or ''
        if _src == 'local_registered_ok':
            ok = True
            note = note or u'Local 手动增压：程序读不到，按人工登记值判定（非在线读取）'
        elif _src == 'local_registered_bad':
            ok = False
            note = note or u'Local 手动增压：人工登记值不在工作点（不阻断采集）'
        elif _src == 'local_unregistered':
            ok = False
            note = note or (u'Local 手动增压未登记实际高压 → 数据头 HV 不可信；'
                            u'请到「工作模式」页登记面板读数')
        elif _src == 'remote_unreadable':
            ok = None
            note = note or u'AUX2 在线读数失败 → 高压未知（“读不到”≠“没高压”）'
        elif _src == 'ok':
            ok = True
            note = note or u'来源：AUX2 在线读回'
        elif _src in ('off', 'low', 'off_point'):
            ok = False
            note = note or {
                'off': u'高压 0 V（已归零）—— PMT 无增益，计数无意义（不阻断采集）',
                'low': u'高压未达工作点 —— PMT 增益不足（不阻断采集）',
                'off_point': u'高压偏离工作点 —— 计数率与其他次不可比（不阻断采集）',
            }[_src]
        else:
            # 旧后端没有 state：退回文本判据（"未达工作点"含"工作点"，
            # 所以必须连 ✅ 一起看，否则 500 V 会被误判为通过）。
            # 0 V（已归零）在测试里也算异常 —— 它回答的是"能不能采"，
            # "安全口径"（后端 field ok=True）不该让测试变绿。
            if not (u'工作点' in value and u'✅' in value):
                ok = False
                note = note or u'高压不在工作点（不阻断采集）'
    sev = 'warn' if ok is False else 'info'
    if name == u'Bin 宽度档' and u'属正常' in value:
        ok = True
        sev = 'info'
        note = note or u'扫描默认档，属正常'
    return CheckItem('check:%s' % name, dim, name, u'', value, ok, sev,
                     note, source).as_dict()


def calibration_items(st):
    """校准维度：波长标定表 + 暗本底基线（全部取自 UiState 缓存，不读盘）。"""
    out = []
    # ① 波长标定表
    if st.wl_cal_err:
        out.append(CheckItem(
            'cal.wl_table', 'calibration', u'波长标定表', u'可读取',
            u'读取失败：%s' % st.wl_cal_err, False, 'warn',
            u'波长修正表不可信', 'cal').as_dict())
    elif st.wl_cal_state is None:
        out.append(CheckItem(
            'cal.wl_table', 'calibration', u'波长标定表', u'可读取',
            u'未读取', None, 'info', u'', 'cal').as_dict())
    else:
        _d = st.wl_cal_state
        _en = bool(_d.get('enabled', True))
        _upd = _d.get('updated') or u'?'
        out.append(CheckItem(
            'cal.wl_table', 'calibration', u'波长标定表', u'已启用',
            u'%s（配置 %s）' % (u'已启用' if _en else u'未启用', _upd),
            _en, 'info' if _en else 'warn',
            u'' if _en else u'未启用 ⇒ 按标称值下发，不应用 Δ 修正',
            'cal').as_dict())
    # ② 暗本底基线（按当前选择检查）
    if st.bg_sub == 'none':
        out.append(CheckItem(
            'cal.bg', 'calibration', u'暗本底基线', u'按需',
            u'本次不扣暗本底', True, 'info',
            u'cps_bg_sub 写 0；要用扣减请先去扫描页选基线', 'cal').as_dict())
    elif st.bg_sub == 'fixed':
        if st.bg_fixed:
            _fb = st.bg_fixed
            out.append(CheckItem(
                'cal.bg', 'calibration', u'暗本底基线', u'存在',
                u'定波长 %.0f cps · CV %.1f%% · n=%d · %s'
                % (_fb.get('mean', 0), _fb.get('cv', 0), _fb.get('n', 0),
                   _fb.get('ts', u'?')), True, 'info',
                u'基线条件是否与本次一致需人工核对', 'cal').as_dict())
        else:
            out.append(CheckItem(
                'cal.bg', 'calibration', u'暗本底基线', u'存在',
                u'缺定波长基线', False, 'warn',
                u'请到扫描页点「暗本底基线（30 点）」', 'cal').as_dict())
    else:                                   # bg_sub == 'scan'
        if st.bg_scan:
            _sb = st.bg_scan
            out.append(CheckItem(
                'cal.bg', 'calibration', u'暗本底基线', u'存在',
                u'扫描基线 %d 点（%.0f~%.0f nm）· 登记于 %s'
                % (_sb.get('n', 0), _sb.get('lo', 0), _sb.get('hi', 0),
                   _sb.get('ts', u'?')), True, 'info',
                u'基线覆盖范围与本次扫描是否一致需人工核对', 'cal').as_dict())
        else:
            out.append(CheckItem(
                'cal.bg', 'calibration', u'暗本底基线', u'存在',
                u'缺扫描基线', False, 'warn',
                u'请到扫描页点「暗本底扫描基线」', 'cal').as_dict())
    return out


def _chain_item(st):
    if not getattr(st, 'health_chain', None):
        return None
    _c = st.health_chain
    # ★ 2026-10-23：ok 是**三态**（True 通过 / False 异常 / None 未判定）。
    #   模式 A（外部 TTL）等不到外部触发时判"未判定" —— 那是"没测到"，
    #   不是"测出坏"。bool(None)=False 会把它渲染成异常，用户去查错方向。
    _raw = _c.get('ok')
    _ok = None if _raw is None else bool(_raw)
    _n = int(_c.get('n') or 0)
    _why = _c.get('why') or u''
    _note = u'明细来自链路自检文本日志（本期未结构化）'
    if _why and _why != u'全通':
        # 通过时 why 可能是"链路通；高压未加"这类说明 —— 别写成"原因"
        if _ok is None:
            _note = u'说明：%s；%s' % (_why, _note)
        else:
            _note = (u'说明：%s；%s' if _ok else u'原因：%s；%s') % (_why, _note)
    if _ok is None:
        _actual, _sev = u'未判定', 'warn'
    elif _ok:
        _actual, _sev = u'全通', 'info'
    else:
        _actual, _sev = u'%d 项异常' % _n, 'warn'
    return CheckItem(
        'data.chain', 'data', u'集成测试（触发链路）', u'全通',
        _actual, _ok, _sev, _note, 'chain').as_dict()


def _hg_item(st):
    if not getattr(st, 'health_hg', None):
        return None
    _h = st.health_hg
    _lines = _h.get('lines') or []
    _tot = len(_lines)
    _det = sum(1 for m in _lines if m.get('peak_nm') is not None) if _tot else 0
    _pre = _h.get('pre') or []
    _detail = _h.get('detail') or []
    _verdict = _h.get('verdict') or u'（无结论）'
    _good = not _detail and not _pre
    _actual = _verdict + ((u'（检出 %d/%d 线）' % (_det, _tot)) if _tot else u'')
    _note = u''
    if _pre:
        _note = u'前置条件不满足，结果不可信：' + u'；'.join(str(x) for x in _pre[:2])
    elif _detail:
        _note = u'；'.join(str(x) for x in _detail[:2])
    return CheckItem('optics.hgcheck', 'optics', u'系统测试（光路快检）', u'光路正常',
                     _actual, _good, 'info' if _good else 'warn', _note,
                     'hgcheck').as_dict()


def _accept_items(st):
    """L4 验收测试的检查项（★ 2026-10-24 T4）。

    ★ 项是**后端判好**随事件带来的（Worker.do_accept）—— 判据（基线条件
      比对 / 标定表 / 光栅分界 / 饱和阈）在 worker 里都已有实现，界面重写
      一遍必然两套口径。这里只补默认字段后透传。
    """
    _a = getattr(st, 'health_accept', None)
    if not _a:
        return []
    out = []
    for it in (_a.get('items') or []):
        d = dict(it)
        d.setdefault('layer', 'acceptance')
        d.setdefault('source', 'accept')
        d.setdefault('dimension', 'control')
        out.append(d)
    return out


def _all_health_items(st):
    items = list(getattr(st, 'health_items', None) or [])
    items += calibration_items(st)
    _c = _chain_item(st)
    if _c:
        items.append(_c)
    _h = _hg_item(st)
    if _h:
        items.append(_h)
    items += _accept_items(st)
    return items


def build_health_report(items):
    """items → 按维度分组的报告结构（纯函数，可单测）。"""
    by = dict((d, []) for d in DIMENSIONS)
    for it in items:
        _d = it.get('dimension') or 'control'
        by.setdefault(_d, []).append(it)
    counts = {}
    total_bad = total_unk = 0
    for d in DIMENSIONS:
        arr = by.get(d, [])
        _bad = [x for x in arr if x.get('ok') is False]
        _unk = [x for x in arr if x.get('ok') is None]
        counts[d] = {'n': len(arr), 'bad': len(_bad), 'unknown': len(_unk),
                     'ok': len(arr) - len(_bad) - len(_unk)}
        total_bad += len(_bad)
        total_unk += len(_unk)
    if total_bad:
        verdict = u'%d 项异常（不阻断采集，仅提示）' % total_bad
    elif total_unk:
        verdict = u'%d 项未判定（不阻断采集，仅提示）' % total_unk
    elif items:
        verdict = u'全通过'
    else:
        verdict = u'未运行'
    return {'by_dim': by, 'counts': counts, 'verdict': verdict,
            'bad': total_bad, 'unknown': total_unk}


def _health_ran(st):
    _ts = getattr(st, 'health_ts', None) or {}
    return any(_ts.get(k) for k in ('check', 'chain', 'hgcheck', 'accept'))


def _dim_line(items, dim):
    arr = [it for it in items if it.get('dimension') == dim]
    _lab = DIMENSION_LABEL[dim]
    if not arr:
        return (u'%s：未运行' % _lab, C_IDLE)
    _bad = [x for x in arr if x.get('ok') is False]
    _unk = [x for x in arr if x.get('ok') is None]
    if _bad:
        return (u'%s：%d 项 · %d 项异常' % (_lab, len(arr), len(_bad)), C_WARN)
    if _unk:
        return (u'%s：%d 项 · %d 项未判定' % (_lab, len(arr), len(_unk)), C_WARN)
    return (u'%s：%d 项 · 全通过' % (_lab, len(arr)), C_OK)


def _layer_progress(items, ts=None):
    """四层进度 → (文本, 前景色)：L1 单元 ✅ / L2 集成 ⚠ / L3 系统 — / L4 验收 —

    ★ 2026-10-24（测试分层 T2）：层是**流程轴**，一眼看出"测到哪一层了"，
      与按维度分组的明细互补（维度回答"哪一类有问题"，层回答"哪一深度没跑/没过"）。
    ★★ "—" 的判据是**这一层跑没跑过**（按该层的运行时间戳），不是"有没有条目"：
      标定项（source='cal'）本来就归单元层，若按"有没有条目"判，会出现
      "单元测试根本没跑、L1 却显示 ⚠" —— 那是把缓存事实冒充成测试结果。
      标定状态照旧在维度四格与报告里显示，这里只是不算它。
    ★ 符号口径与阶段灯一致：全通过 ✅ / 有异常 ⚠ / 有未判定 ? / 没跑过 —。
    """
    ts = ts or {}
    _parts = []
    _fg = C_IDLE
    for _i, (key, lab) in enumerate(LAYERS):
        if not ts.get(TS_KEY_OF_LAYER.get(key)):
            _parts.append(u'L%d %s —' % (_i + 1, lab))
            continue
        arr = [x for x in items if (x.get('layer') or 'unit') == key]
        if not arr:
            _parts.append(u'L%d %s —' % (_i + 1, lab))
            continue
        _bad = [x for x in arr if x.get('ok') is False]
        _unk = [x for x in arr if x.get('ok') is None]
        if _bad:
            _sym, _c = u'⚠', C_WARN
        elif _unk:
            _sym, _c = u'?', C_WARN
        else:
            _sym, _c = u'✅', C_OK
        if _c is C_WARN:
            _fg = C_WARN
        elif _fg is C_IDLE and _c is C_OK:
            _fg = C_OK
        _parts.append(u'L%d %s %s' % (_i + 1, lab, _sym))
    return (u'层进度：' + u'  /  '.join(_parts), _fg)


def _health_overall(items, ran):
    _bad = [x for x in items if x.get('ok') is False]
    if _bad:
        if not ran:
            return (u'测试未运行；校准有 %d 项需注意（不阻断）' % len(_bad),
                    C_WARN)
        return (u'测试结论：%d 项异常（不阻断采集，仅提示）' % len(_bad), C_WARN)
    _unk = [x for x in items if x.get('ok') is None]
    if _unk:
        if not ran:
            return (u'测试未运行；校准有 %d 项未判定' % len(_unk), C_WARN)
        return (u'测试结论：%d 项未判定（不阻断采集）' % len(_unk), C_WARN)
    if ran:
        return (u'测试结论：全通过', C_OK)
    return (u'测试未运行（点上方「跑前两层」）', C_IDLE)


def _format_report(st, items, rep):
    _ts = getattr(st, 'health_ts', None) or {}
    _all = [v for v in _ts.values() if v]
    _latest = max(_all) if _all else u'（未运行）'
    _sum_txt, _ = _health_overall(items, _health_ran(st))
    _verdict = _sum_txt
    if _verdict.startswith(u'测试结论：'):
        _verdict = _verdict[len(u'测试结论：'):]
    lines = [u'测试报告  %s' % _latest,
             u'结论：%s' % _verdict,
             _workmode_line(st)]
    _hc = getattr(st, 'health_check', None)
    if _hc:
        # 只读单元测试 ≠ 集成测试：不写清楚，读者会以为"全通"与下面的
        # 【数据】异常互相矛盾（2026-10-23 17:02 现场报告即如此）
        lines.append(u'单元测试（只读）：%s · 集成测试（触发链路）见【数据】'
                     % (u'全通' if _hc.get('ok')
                        else u'%d 项（明细见每项判定）' % int(_hc.get('n') or 0)))
    lines.append(u'')
    for dim in DIMENSIONS:
        arr = rep['by_dim'].get(dim, [])
        lab = DIMENSION_LABEL[dim]
        if not arr:
            lines.append(u'【%s】未运行' % lab)
            lines.append(u'')
            continue
        c = rep['counts'][dim]
        if c['bad']:
            _st = u'%d 项异常' % c['bad']
        elif c['unknown']:
            _st = u'%d 项未判定' % c['unknown']
        else:
            _st = u'全通过'
        lines.append(u'【%s】%d 项 · %s' % (lab, c['n'], _st))
        for it in arr:
            # ★ 等宽字体没有 ✅/⚠ 字形（会显示方块）⇒ 用 ASCII 记号
            _mk = (u'[OK]' if it.get('ok') is True else
                   (u'[!]' if it.get('ok') is False else u'[--]'))
            _exp = it.get('expect') or u'—（后端未提供）'
            _ln = u'  %s %-14s 实测 %s   期望 %s' % (
                _mk, it.get('name') or u'', it.get('actual') or u'', _exp)
            if it.get('note'):
                _ln += u'   注：' + str(it['note'])
            lines.append(_ln)
        lines.append(u'')
    if not any(it.get('source') == 'hgcheck' for it in items):
        lines.append(u'注：系统测试未运行（可选，3~7 分钟；点上方「系统测试」）')
    lines.append(u'测试只出报告，不阻断采集。')
    return chr(10).join(lines)


def render_health_region(st):
    """测试结果模型 → {字段名: (文本, 前景色, 可用态)}。

    ★ 2026-11-02：页面上的「测试结果」分区已删除 —— 逐项结果统一写右侧日志。
      本函数保留为**纯结果模型**（供测试/后续导出复用）；GUI 只取
      `lbl_hlt_last`（「上次：…」一行），其余键不再有对应控件。
    ★ 不改变任何控件的可用态 —— 测试不拦。
    """
    items = _all_health_items(st)
    ran = _health_ran(st)
    rep = build_health_report(items)
    out = {}
    for dim in DIMENSIONS:
        _txt, _fg = _dim_line(items, dim)
        out['lbl_hlt_%s' % dim] = (_txt, _fg, None)
    _sum_txt, _sum_fg = _health_overall(items, ran)
    out['lbl_hlt_sum'] = (_sum_txt, _sum_fg, None)
    _ts = getattr(st, 'health_ts', None) or {}
    # ★ 2026-10-24（T2）：层进度（流程轴）—— 与上面按维度的明细互补
    _lay_txt, _lay_fg = _layer_progress(items, _ts)
    out['lbl_hlt_layers'] = (_lay_txt, _lay_fg, None)
    _when = []
    for k, lab in (('check', u'单元'), ('chain', u'集成'),
                   ('hgcheck', u'系统'), ('accept', u'验收')):
        if _ts.get(k):
            _when.append(u'%s %s' % (lab, str(_ts[k])[-8:]))
    out['lbl_hlt_last'] = (u'上次：' + (u' · '.join(_when) if _when
                                        else u'未运行'),
                           sem_fg('note'), None)
    out['txt_health'] = (_format_report(st, items, rep), None, None)
    return out


def _stage_health(st):
    """测试阶段灯：有异常 → 橙（不阻断）；跑过且全通过 → 绿；没跑 → 灰。"""
    items = _all_health_items(st)
    ran = _health_ran(st)
    _bad = [x for x in items if x.get('ok') is False]
    if _bad:
        if ran:
            return ('warn', u'⚠ 测试 %d 项异常（不阻断）' % len(_bad))
        return ('warn', u'⚠ 测试未运行；校准有 %d 项需注意' % len(_bad))
    _unk = [x for x in items if x.get('ok') is None]
    if ran and _unk:
        return ('warn', u'⚠ 测试 %d 项未判定（不阻断）' % len(_unk))
    if ran:
        return ('ok', u'● 测试 全通过')
    return ('idle', u'○ 测试 未运行')


_STAGE_FN = (
    ('instruments', _stage_instruments),
    ('workmode', _stage_workmode),
    ('health', _stage_health),
    ('acquire', _stage_acquire),
    ('export', _stage_export),
    ('maintain', _stage_maintain),
)


def _detail_fg(kind):
    return {'ok': C_OK, 'bad': C_BAD, 'warn': C_WARN}.get(kind, sem_fg('note'))


def render_stage_region(st):
    """阶段列状态灯 → {控件名: (文本, 前景色, 可用态)}。

    ★ 灯只写符号（●○⚠—），详细一句话写在当前阶段的 lbl_stage_detail；
      两者都只依据 UiState 的事实，不在这里读文件/发命令。
    ★ link_on=None（还没连过）不擦任何一个控件：仪器的 idle 分支给"还没连过"，
      不是"未连接"（A9）。
    ★ 断线口径见各 _stage_* 的注释：连接类事实作废，盘上登记/数据照实显示。
    """
    out = {}
    for key, fn in _STAGE_FN:
        kind, txt = fn(st)
        lamp, fg = _STAGE_LAMP[kind]
        # ★ 2026-11-30：**按 kind 取图标**（ok=对勾 / bad=叉 / warn=三角 / idle=空心圆）。
        #   不能按字符取：_STAGE_LAMP 里 ok 与 bad 都是 ●，只差颜色，
        #   按字符映射会把红灯画成"红色对勾"（语义反了，目视对比图抓到过）。
        #   字体不可用时 lamp_char 原样返回 symbol，调用方与测试都不需要分支。
        out['lbl_stg_%s' % key] = (sp_icons.lamp_char(kind, lamp), fg, None)
        # ★ 2026-10-23（UI/UX S4）：阶段灯 bad ⇒ **序号徽标也变红** ——
        #   顶栏 4 盏状态灯删掉后，"服务断开 / 仪器没连"这类坏状态需要一个
        #   一眼可见的落点（原来靠顶栏 12pt 红字，现在靠阶段列）。
        #   ⚠ 序号的常态色（选中/未选中）也一并交给本表：_switch_stage 已不再
        #     自己设 fg —— 两套颜色写同一个控件会互相覆盖（命令式改完、渲染表
        #     因差异缓存跳过 ⇒ 红色被刷掉）。
        out['lbl_idx_%s' % key] = (None,
                                   _stage_idx_fg(kind, key == st.active_stage),
                                   None)
        if key == st.active_stage:
            out['lbl_stage_detail'] = (txt, _detail_fg(kind), None)
    return out


def _stage_idx_fg(kind, active):
    """阶段序号徽标色：bad 优先（红）> 当前阶段（主文字色）> 其它（灰）。"""
    if kind == 'bad':
        return C_BAD
    return C_TEXT if active else C_MUTED
