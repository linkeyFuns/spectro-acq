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

★ 现在只收了「高压 + 采集模式」区（P1 试点）。加新区域 = 加字段 + 加一个
  `render_*()`，不要回到"各处直接 configure"的老路上去。
"""
from sp_style import C_OK, C_WARN, C_BAD, C_SUB, sem_fg, marked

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
                 'aux2', 'hv_meas', 'reg_ts')

    def __init__(self, hv_mode='remote', trig_mode='B', hv_disk=None,
                 hv_field_raw='', aux2='', hv_meas=None, reg_ts=''):
        self.hv_mode = (hv_mode or 'remote').strip().lower()
        self.trig_mode = (trig_mode or 'B').strip().upper()
        self.hv_disk = hv_disk           # 盘上登记的实际高压（V，负值）；未登记 = None
        self.hv_field_raw = hv_field_raw or ''   # 「面板实际高压」文本框的原文
        self.aux2 = aux2 or ''           # SR430 AUX2 实测值（字符串，原样显示）
        self.hv_meas = hv_meas           # 后端按 AUX2 换算的高压（V）；None = 还没读过
        self.reg_ts = reg_ts or ''       # 光学条件.json 的 updated（登记时间）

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


# ==================== 内部小工具（纯函数）====================
def _label_of(table, key, fallback):
    """在 ((key, 中文名), ...) 表里查标签。"""
    if not table:
        return fallback
    for k, lab in table:
        if k == key:
            return lab
    return fallback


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
    """「采集模式」页的登记行：触发 / 增压 / 实际高压 / 登记时间。"""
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
        #   藏在别处就等于没登记。
        _hvbit = u'　|　实际高压 = %s' % (
            (u'%.0f V' % st.hv_disk) if st.hv_disk else u'未登记')
    return (u'触发 = %s　|　增压 = %s%s　（登记于 %s）'
            % (_tm, _hm, _hvbit, st.reg_ts or u'—'))


def _mode_note_text(st):
    """「采集模式」页的选择后果说明（触发 / 增压各一条）。"""
    _tn = (u'模式 B 无物理零点 ⇒ 时间轴只能比较相对时间，不能据此下寿命结论'
           if st.trig_mode == 'B' else
           u'⚠ 模式 A 采集路径尚未上机验证 —— 当前只登记，实际采集仍走模式 B')
    _hn = (u'Remote 下高压经 AUX2 设定并可回读核对，数据头里的 HV 可信'
           if st.hv_mode == 'remote' else
           u'Local 下程序读不到真实高压 ⇒ 数据头里的 HV 不可信，高压按钮已置灰')
    return u'· %s\n· %s' % (_tn, _hn)


# ==================== 渲染表 ====================
def render_hv_mode_region(st):
    """「高压 + 采集模式」区 → {控件名: (文本, 前景色, 可用态)}。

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
        out['lbl_aux2'] = ((u'登记值 %.0f V（面板手动）' % st.hv_disk)
                           if st.hv_disk else u'未登记（面板手动）', None, None)
    else:
        out['lbl_aux2'] = (u'%s V → 高压 %.0f V' % (st.aux2 or u'—', st.hv_meas or 0),
                           None, None)

    # ---- ② lbl_hv_warn：高压工作点提醒（★ 自检全绿但高压没开最容易被漏）----
    out['lbl_hv_warn'] = _render_hv_warn(st)

    # ---- ③ lbl_hv_manual：登记值回显 + "文本框改了但没确认"的提醒 ----
    out['lbl_hv_manual'] = _render_hv_manual(st)

    # ---- ④ lbl_hv_mode：增压方式的后果一句话 ----
    if local:
        _v = st.hv_disk
        out['lbl_hv_mode'] = (
            u'⚠ 增压方式 = Local（手动）：程序设不动也读不到高压；'
            + (u'已登记实际高压 %.0f V（写进数据头、参与基线核对）。' % _v if _v else
               u'「尚未登记」实际高压 → 数据头里的 HV 不可信，任务启动时会再问一次。'),
            C_WARN, None)
    else:
        out['lbl_hv_mode'] = (u'增压方式 = Remote（程序控压）：高压经 AUX2 设定，'
                              u'可读回核对。', sem_fg('note'), None)

    # ---- ⑤ lbl_mode_reg / ⑥ lbl_mode_note ----
    out['lbl_mode_reg'] = (marked('reg', _mode_reg_text(st)), None, None)
    out['lbl_mode_note'] = (_mode_note_text(st), None, None)

    # ---- ⑦ 输入行可用态：Remote 下置灰（填了也没用，是假承诺）----
    _s = u'normal' if local else u'disabled'
    out['ent_hv_manual'] = (None, None, _s)
    out['btn_hv_manual'] = (None, None, _s)
    return out


def _render_hv_warn(st):
    """高压提醒。Local 下**不能按 AUX2 判工作点**（那时 AUX2 与高压无关）。"""
    if st.local:
        if st.hv_disk:
            return (u'★ Local（面板手动）：高压以登记值 %.0f V 为准 —— '
                    u'程序读不到实测；面板拧过请先到「采集模式」页改。' % st.hv_disk,
                    C_WARN, None)
        return (u'★ Local（面板手动）：尚未登记实际高压 → 数据头里的 HV 不可信。'
                u'请到「采集模式」页填面板读数后点「确认默认值」。', C_BAD, None)

    if st.hv_meas is None:
        # ★ 还没读过 ⇒ 不置评。"没数据"不等于"高压是 0 V"，别把未读当成未开。
        return (u'', C_SUB, None)
    try:
        v = float(st.hv_meas)
    except (TypeError, ValueError):
        return (u'', C_SUB, None)

    _st, _txt = _wp_state(v)
    if _st == 'off':
        return (u'★ 高压未开（0 V）—— PMT 无增益，现在测到的全是暗噪声。'
                u'扫描前请：电源拨 Remote → AUX2 设 7.24（→ −1000 V）→ 等 ≥1.2 秒',
                C_BAD, None)
    if _st == 'ok':
        return (_txt, C_OK if u'✅' in _txt else C_SUB, None)
    return (u'⚠ ' + _txt, C_BAD, None)


def _render_hv_manual(st):
    """「面板实际高压」输入行的回显。

    ★ 文本框里的值与盘上不一致时必须说"未确认"：否则界面上框里是 −950、
      回显却写"当前登记值 −1000 V"，自相矛盾 —— 而真正写进数据头的是盘上那个值，
      看回显的人会被误导。
    """
    if not st.local:
        return (marked('reg', u'Remote 模式：高压由程序设定并读回，无需手动登记'),
                sem_fg('reg'), None)
    v = st.hv_disk
    _ok, fv, err = hv_field_check(st.hv_field_raw)
    if not _ok:
        # 空 ⇒ 引导去填；非数字 / 超限 ⇒ 把**原因直接写在回显行**上，
        #   不用等点按钮才在日志里看到（以前是瞬时写一句、下一帧就被刷掉）。
        if u'空的' in err:
            return (marked('reg', u'未登记：请填面板实际高压（例 -1000）'
                                  u'后点「确认默认值」'), C_BAD, None)
        return (marked('reg', u'⚠ %s —— 改了再点「确认默认值」' % err), C_BAD, None)
    if v and abs(fv - float(v)) < 1e-6:
        return (marked('reg', u'当前登记值 %.0f V（已落盘，会写进数据头）' % float(v)),
                sem_fg('reg'), None)
    return (marked('reg',
                   u'⚠ 文本框 %.0f V 尚未确认 —— 点「确认默认值」才写盘；'
                   u'现在数据头用的仍是 %s'
                   % (fv, (u'%.0f V' % v) if v else u'（无）')), C_WARN, None)
