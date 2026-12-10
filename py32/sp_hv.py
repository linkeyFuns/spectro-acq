# -*- coding: utf-8 -*-
"""高压写入的唯一安全入口（32 位侧共享，只做判定，不碰 GPIB）

为什么单独一个文件（2026-12-10）：
    外部审查发现 `spectro_console.py` 有一份**独立的高压写入实现**
    （`do_set_hv()`），只有 `abs(v)/HV_SCALE` + 写 + 读回；
    而 `sp_worker.do_hv()` 有 isfinite、AUX2 上限、Local 模式拦截三道守卫。
    同一个物理事实两份规则、且都不报错 —— 正是本仓历史上最贵的 bug 类型
    （见 CONTRIBUTING 铁律 12「不许新增第二份实现」）。

    这里只做**纯判定**：不 import ctypes、不碰句柄、不写文件，
    所以 `sp_worker`（daemon 内）与 `spectro_console`（独立程序）都能安全 import。

对外只有 hv_guard()，判定顺序固定（任何一步不过即整笔拒绝，不留部分执行）：

    ① 能转成 float          —— 'abc' / None / 空串
    ② 有限数值              —— NaN / ±Inf。`abs(nan) > 1e-9` 与 `> 上限`
                               都是 False，历史上 NaN 曾一路写到 GPIB
    ③ Local 模式非零        —— 面板电位器才是真实高压源，写 AUX2 只会留下
                               与真实高压无关的残留值（**归零永远放行**，
                               daemon 看门狗的"无客户端自动归零"走这条）
    ④ 上限                  —— 由 PMT 1250 V 反推的 AUX2_MAX_V；
                               写错一格就是烧管子，不是"报个错"

单位约定（两种调用口径，别混）：
    hv_guard(volts)            volts 是 **PMT 高压**（负值或正值都按幅值处理）
    hv_guard(aux2, is_aux2=1)  aux2 是 **AUX2 输出电压**（直接与 ±AUX2_MAX_V 比）

返回值：`(ok, aux2, reason)`
    ok=False 时 aux2 恒 0.0；**调用方必须把 reason 原样报给用户/日志**，
    静默丢弃就退化成"按了没反应"，比报错更难查。
"""
import math

import sp_optics

HV_SCALE = sp_optics.HV_SCALE            # HV = −AUX2 × HV_SCALE（≈138.1）
AUX2_MAX_V = sp_optics.AUX2_MAX_V        # ≈ 9.05 V（PMT 1250 V 上限反推）

_ZERO_EPS = 1e-9                         # 与 sp_worker.do_hv 的"非零"判据一致


def hv_guard(value, hv_mode, is_aux2=False):
    """→ (ok, aux2, reason)。见模块 docstring 的判定顺序与单位约定。"""
    try:
        v = float(value if value is not None else 0)
    except (TypeError, ValueError):
        return False, 0.0, u'高压设定 %r 不是合法数值' % (value,)

    if not math.isfinite(v):
        return False, 0.0, u'高压设定 %r 不是有限数值（NaN/Inf），已拒绝' % (value,)

    mag = abs(v)

    if hv_mode == 'local' and mag > _ZERO_EPS:
        return False, 0.0, (
            u'增压方式 = Local（面板电位器手动）：AUX2 不控制高压，'
            u'写它只会留下一个与真实高压无关的残留值。\n'
            u'   请直接调电源面板电位器，并在采集时登记 hv_manual=<面板读数>；\n'
            u'   要改回程序控压：mode:hv=remote。')

    if is_aux2:
        if mag > AUX2_MAX_V:
            return False, 0.0, (
                u'AUX2 %.3f V 超限（上限 ±%.2f V，对应 PMT %.0f V），已拒绝'
                % (mag, AUX2_MAX_V, AUX2_MAX_V * HV_SCALE))
        return True, mag, ''

    if mag > AUX2_MAX_V * HV_SCALE:
        return False, 0.0, (
            u'★ 高压 %.0f V 超限，已拒绝（上限 %.0f V，对应 AUX2 ±%.2f V，'
            u'按 HV_SCALE=%.1f 反推）'
            % (-mag, -AUX2_MAX_V * HV_SCALE, AUX2_MAX_V, HV_SCALE))
    return True, mag / HV_SCALE, ''


def hv_is_zero(aux2_readback, tol=0.05):
    """AUX2 回读是否可判为"已归零" → bool。读不回/非有限值一律 False。

    ★ 注意语义边界：这只证明 **AUX2 寄存器**为 0，
      Local 模式下**不**等于 PMT 面板高压已断开（见 sp_worker 的归零三态文案）。
    """
    try:
        return abs(float(aux2_readback)) <= tol
    except (TypeError, ValueError):
        return False
