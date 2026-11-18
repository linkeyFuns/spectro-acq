# -*- coding: utf-8 -*-
"""峰形数学：模型、FWHM、解析面积、采样充分性。

**唯一实现**。算子 `peaks.fit` 只做编排（选窗口、拼权重、判可信），
峰形公式不得在别处再写一遍。

四条口径：

1. **面积用解析式**。Lorentzian 的长尾让「窗口内数值积分」系统性偏小，
   偏多少取决于窗口取多宽（±4 FWHM 只积到 97.4%）——这是最隐蔽的一类
   系统性误差，图上看不出、算出来还"很像"。
2. **Voigt 的 FWHM 用 Olivero & Longbothum (1977) 近似**（相对误差 <2e-4），
   不数值求根；面积用 `wofz` 的闭式，不做积分。两处都有闭式解，没必要
   引入数值误差。
3. **自变量一律取相对窗口中心的 t = x - x_ref**。直接用 nm 值（400 量级）
   会让斜率项的量纲与截距差 10^4 级，协方差矩阵条件数崩掉——拟合照样
   收敛、参数照样"合理"，但协方差全是垃圾，且不报错。
4. **采样充分性只在这里判**（`estimate_fwhm` 返回半高内点数）。阈值由
   调用方给，本模块不写死。
"""
import math

import numpy as np

# Gaussian 的 FWHM / σ 换算：2√(2ln2)
FWHM_PER_SIGMA = 2.0 * math.sqrt(2.0 * math.log(2.0))      # 2.3548200
_LN2_4 = 4.0 * math.log(2.0)

MODELS = ('gaussian', 'lorentzian', 'voigt')

# 参数向量的顺序是公开契约：外部脚本按名字取，不按下标猜
PARAM_NAMES = {
    'gaussian': ('center', 'height', 'fwhm', 'base', 'slope'),
    'lorentzian': ('center', 'height', 'fwhm', 'base', 'slope'),
    'voigt': ('center', 'height', 'sigma_g', 'gamma', 'base', 'slope'),
}

MODEL_ZH = {'gaussian': u'高斯', 'lorentzian': u'洛伦兹', 'voigt': u'福伊格特'}


def n_params(model):
    return len(PARAM_NAMES[model])


def _check(model):
    if model not in MODELS:
        raise ValueError('未知峰形：%r（支持 %s）' % (model, '/'.join(MODELS)))


def _voigt_unit(t, sg, gl):
    """峰值归一化到 1 的 Voigt 剖面（t 相对中心）。

    V(t) = Re[w(z)] / Re[w(z0)]，z = (t + iγ)/(σ_g√2)，z0 = iγ/(σ_g√2)。
    z0 为纯虚数，w(i·a) = exp(a²)·erfc(a) 是实数，所以峰值精确为 1。
    """
    from scipy.special import wofz
    k = 1.0 / (sg * math.sqrt(2.0))
    z0 = 1j * gl * k
    peak = wofz(z0).real
    if peak <= 0:
        return np.zeros_like(t)
    return (wofz((t + 1j * gl) * k) / peak).real


def shape(model, t, p):
    """峰形 + 残余基线。t 为相对窗口中心的偏移（nm），p 见 PARAM_NAMES。"""
    _check(model)
    t = np.asarray(t, dtype=float)
    if model in ('gaussian', 'lorentzian'):
        c, A, w, b0, b1 = (float(v) for v in p[:5])
        u = (t - c) / w
        prof = np.exp(-_LN2_4 * u * u) if model == 'gaussian' \
            else 1.0 / (1.0 + 4.0 * u * u)
        return A * prof + b0 + b1 * t
    c, A, sg, gl, b0, b1 = (float(v) for v in p[:6])
    return A * _voigt_unit(t - c, sg, gl) + b0 + b1 * t


def fwhm_of(model, p):
    """半高全宽。Voigt 用 Olivero-Longbothum 近似（不是数值求根）。"""
    _check(model)
    if model in ('gaussian', 'lorentzian'):
        return float(p[2])
    sg, gl = float(p[2]), float(p[3])
    fg = FWHM_PER_SIGMA * sg
    fl = 2.0 * gl
    return 0.5346 * fl + math.sqrt(0.2166 * fl * fl + fg * fg)


def area_of(model, p):
    """全空间解析积分（不含基线项）。

    基线是线性的：窗口内对 b0 + b1·t 积分为 b0·W + b1·(t 上下限对称时为 0)。
    只扣峰形部分，与「峰面积」的物理含义一致。
    """
    _check(model)
    if model == 'gaussian':
        return float(p[1]) * float(p[2]) * math.sqrt(math.pi / _LN2_4)
    if model == 'lorentzian':
        return float(p[1]) * float(p[2]) * math.pi / 2.0
    from scipy.special import wofz
    A, sg, gl = float(p[1]), float(p[2]), float(p[3])
    peak = wofz(1j * gl / (sg * math.sqrt(2.0))).real
    if peak <= 0:
        return float('nan')
    return A * math.sqrt(2.0 * math.pi) * sg / peak


def numeric_grad(fn, p, rel=1e-6):
    """中心差分梯度；用于把参数协方差传播到面积的函数。"""
    g = []
    for k in range(len(p)):
        h = rel * max(abs(p[k]), 1e-9)
        pp = list(p)
        pm = list(p)
        pp[k] += h
        pm[k] -= h
        g.append((fn(pp) - fn(pm)) / (2.0 * h))
    return g


def propagate(fn, p, cov):
    """u² = gᵀ·C·g。协方差里已经含了单位，所以结果与参数的量纲一致。"""
    if cov is None:
        return None
    g = np.asarray(numeric_grad(fn, p), dtype=float)
    c = np.asarray(cov, dtype=float)
    if g.shape[0] != c.shape[0]:
        return None
    v = float(g @ c @ g)
    return math.sqrt(v) if v > 0 else None


def initial_guess(model, t, y, i, fwhm_guess, base=None):
    """初值。返回参数向量或 None（模型需要而数据给不出）。"""
    _check(model)
    hi = float(np.max(y)) if len(y) else 0.0
    lo = float(np.min(y)) if len(y) else 0.0
    b0 = 0.0 if base is None else float(base)
    span = float(np.max(t) - np.min(t)) if len(t) > 1 else 1.0
    A = max(float(y[i]) - b0, 1e-12)
    w = max(float(fwhm_guess), 1e-9)
    if model in ('gaussian', 'lorentzian'):
        return [0.0, A, w, b0, 0.0]
    # Voigt 初值让初始 FWHM ≈ 估计值：σ_g 占 0.7、γ 占 0.3（Olivero 近似下
    # 0.32f + 0.75f ≈ 1.07f）
    return [0.0, A, 0.7 * w / FWHM_PER_SIGMA, 0.15 * w, b0, 0.0]


def bounds(model, t_span, y_scale):
    """参数边界。中心限定在窗口内，宽度不超过窗口，基线与斜率按数据幅度缩放。

    宽度的上界取**窗口宽度**而不是更大：FWHM 超过窗口就说明这个窗口根本
    框不住这条峰，此时拟合出来的宽度只是"顶到边界的数"，不撞边界也得不出
    真值。让边界本身成为判据（见算子的 active_mask 检查）。

    边界不是为了"防跑飞"摆设：撞上边界本身就是一个结论（FIT_BOUNDARY），
    说明数据不支持这个模型。
    """
    _check(model)
    half = max(float(t_span) / 2.0, 1e-9)
    amp = max(abs(float(y_scale)), 1e-12)
    w_lo, w_hi = 1e-6 * half, 2.0 * half
    base_lo, base_hi = -10.0 * amp, 10.0 * amp
    slope_lo, slope_hi = -10.0 * amp / half, 10.0 * amp / half
    if model in ('gaussian', 'lorentzian'):
        return ([-half, 0.0, w_lo, base_lo, slope_lo],
                [half, 10.0 * amp, w_hi, base_hi, slope_hi])
    return ([-half, 0.0, w_lo, w_lo, base_lo, slope_lo],
            [half, 10.0 * amp, w_hi, w_hi, base_hi, slope_hi])


def estimate_fwhm(x, y, i, base=0.0):
    """从数据直接量半高宽，并数出半高以内的采样点数。

    返回 (fwhm, n_half, complete)：
      - `n_half` 是**严格高于半高**的采样点数。它就是"这个峰被几个点定住"，
        也是能否拟出宽度的唯一判据（1~2 点约束不出 FWHM）。
      - `complete=False` 表示峰翼没降到半高以下（撞到窗口/数据边界）：
        此时 fwhm 只能当**下界**用，不能当测量值。
    """
    n = len(y)
    if i <= 0 or i >= n - 1:
        return None, 0, False
    hi = y[i]
    if hi is None or hi <= base:
        return None, 0, False
    half = base + 0.5 * (hi - base)

    n_half = 0
    for k in range(i, -1, -1):
        v = y[k]
        if v is None or v <= half:
            break
        n_half += 1
    for k in range(i + 1, n):
        v = y[k]
        if v is None or v <= half:
            break
        n_half += 1

    def cross_left():
        k = i
        while k > 0:
            y0, y1 = y[k - 1], y[k]
            if y0 is None or y1 is None:
                return None
            if y0 <= half:
                if y1 == y0:
                    return x[k - 1]
                f = (half - y0) / (y1 - y0)
                return x[k - 1] + f * (x[k] - x[k - 1])
            k -= 1
        return None

    def cross_right():
        k = i
        while k < n - 1:
            y0, y1 = y[k], y[k + 1]
            if y0 is None or y1 is None:
                return None
            if y1 <= half:
                if y1 == y0:
                    return x[k + 1]
                f = (y0 - half) / (y0 - y1)
                return x[k] + f * (x[k + 1] - x[k])
            k += 1
        return None

    left, right = cross_left(), cross_right()
    if left is None or right is None:
        # 只给得出单侧下界：宽度至少是"从峰顶到那一侧半高点"的两倍
        one = (x[i] - right) if right is not None else \
            ((left - x[i]) if left is not None else None)
        return (2.0 * one if one else None), n_half, False
    return (right - left), n_half, True


def parabolic_center(x, y, i):
    """三点抛物线顶点（等距网格）：欠采样时唯一还能用的峰位估计。

    返回 (center, ok)。顶点落在相邻区间之外（|d|>1）说明三点构不成一个
    单峰，插值没有意义，返回 False 而不是硬给一个数。
    """
    if i <= 0 or i >= len(y) - 1:
        return None, False
    y0, y1, y2 = y[i - 1], y[i], y[i + 1]
    if y0 is None or y1 is None or y2 is None:
        return None, False
    den = y0 - 2.0 * y1 + y2
    if den == 0:
        return None, False
    d = 0.5 * (y0 - y2) / den
    if abs(d) > 1.0:
        return None, False
    step = (x[i + 1] - x[i - 1]) / 2.0
    return x[i] + d * step, True
