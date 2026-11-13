# -*- coding: utf-8 -*-
"""不确定度语义：σ 从哪来、代表什么。**唯一实现**，别处只许调用。

四档语义（不能互相顶替，因为能下的结论不同）：

  native     文件自带 σ 列 —— 采集方已经算过，平台只核对不重算
  poisson    由真计数按 √N/T 重建 —— 代表"光子统计极限"，可与理论光子数比
  empirical  由数据自身的局部起伏估计 —— 含读出噪声、背景漂移、量化误差，
             只能用于"这个峰是否显著"，不能当成光子统计极限
  none       数据不足，不造 σ

为什么必须分档
--------------
`cps = N/T`（N 为窗口内计数，T 为积分时间），故

    σ_cps = √N / T = cps / √N

注意它**不是** √cps：两者差 √T 倍。T 因文件而异（0.336 s / 1.342 s…），
所以 √cps 的偏差方向都不固定——有的文件高估、有的文件低估约 2 倍。
把这种 σ 拿去跨批次比较，比较的是"积分时间不一样"，不是"光谱不一样"。

分档判断的唯一依据是数据本身：
  - 计数列表里若 ≥99% 是整数，才认定为真计数（浮点计数必然经过了归一化/平均）
  - 没有计数就**不编**泊松 σ，改用实测噪声，并如实标注语义
"""
import math
import statistics

SEM_NATIVE = 'native'
SEM_POISSON = 'poisson'
SEM_EMPIRICAL = 'empirical'
SEM_NONE = 'none'

# 兼容旧值：早期把 poisson 写作 'rebuilt'，历史快照与验收文件里仍是这个串
LEGACY_POISSON = ('rebuilt',)

INTEGER_TOL = 1e-6
COUNT_INT_FRAC = 0.99       # 计数列应几乎全是整数
MIN_POINTS = 30             # 少于这个点数不做噪声估计（20 点的时序估出来全是源波动）
DWELL_REL_SPREAD = 0.05     # 反解出的 T 相对离散超过 5% 视为不可用


def normalise(origin):
    """把历史值收敛到四档语义，未知值原样返回（不假装认识）。"""
    if origin in LEGACY_POISSON:
        return SEM_POISSON
    return origin or SEM_NONE


def count_likeness(values):
    """这一列像不像真计数：返回 (is_count_like, 非整数比例)。

    判据只认整数性。不认列名（列名叫 counts 也可能是 cps，实测见过），
    不认量级（200 个光子是计数，200 万 cps 也是浮点）。
    """
    vals = [v for v in values if v is not None]
    if not vals:
        return False, 1.0
    non_int = sum(1 for v in vals if abs(v - round(v)) > INTEGER_TOL)
    frac = non_int / float(len(vals))
    return (frac <= 1.0 - COUNT_INT_FRAC), frac


def dwell_from(counts, values):
    """从 (计数列, 强度列) 反解积分时间 T = N/x，返回 (T, 相对离散)。

    逐点反解后取中位数：单点比值会被 x≈0 的暗段放大，中位数不受影响。
    相对离散用 MAD/中位数，超过 DWELL_REL_SPREAD 说明两个列不是同一积分窗
    （例如 counts 是峰值 bin 的、x 是整窗 cps），此时 T 不可信。
    """
    pairs = []
    for n, v in zip(counts, values):
        try:
            fn, fv = float(n), float(v)
        except (TypeError, ValueError):
            continue
        if fn > 0 and fv > 0:
            pairs.append(fn / fv)
    if len(pairs) < 3:
        return None, None
    med = statistics.median(pairs)
    if med <= 0:
        return None, None
    mad = statistics.median([abs(p - med) for p in pairs])
    return med, 1.4826 * mad / med


def poisson_sigma(values, counts):
    """σ = x/√N（等价于 √N/T，因为 x = N/T）。

    N≤0（该点没有计数）时给 0.0：0 在这里表示"无信息"，不表示"完全确定"。
    下游找峰遇到 0 会用邻域噪声兜底（见 peaks.find），出图时该点误差带宽度为 0，
    视觉上被忽略——这比伪造一个 σ 诚实。
    """
    out = []
    for v, n in zip(values, counts):
        try:
            fv, fn = float(v), float(n)
        except (TypeError, ValueError):
            out.append(0.0)
            continue
        out.append(fv / math.sqrt(fn) if fn > 0 else 0.0)
    return out


def _diff_mad(seg):
    """一阶差分的中位绝对偏差 → 单点噪声 σ。

    用差分而不是样本标准差：差分抵消信号的缓慢变化（峰形、基线坡度），
    只留高频噪声。样本标准差会把"峰本身"算成噪声——首次实测用窗口方差
    拟合得到斜率 1e5 这种荒谬值，就是这么来的。
    """
    d = [seg[k + 1] - seg[k] for k in range(len(seg) - 1)]
    if len(d) < 3:
        return None
    med = statistics.median(d)
    mad = statistics.median([abs(x - med) for x in d])
    return 1.4826 * mad / math.sqrt(2.0)


def noise_at(values, i, n_half):
    """某点邻域的差分 MAD 噪声。找峰逐点兜底用，与 empirical_sigma 同一算式。"""
    lo, hi = max(1, i - n_half), min(len(values) - 1, i + n_half)
    seg = [v for v in values[lo:hi + 1] if v is not None]
    return _diff_mad(seg) or 0.0


def _sampled_noise(values, window=None, sample=200):
    """整列噪声的**中位数**（采样式，不逐点）。给审计用，O(sample×window)。"""
    vals = list(values)
    n = len(vals)
    if n < MIN_POINTS:
        return None
    w = window or int(min(201, max(21, n // 40)))
    if w > n:
        w = n
    step = max(1, n // sample)
    est = []
    for i in range(0, max(1, n - w + 1), step):
        v = _diff_mad(vals[i:i + w])
        if v:
            est.append(v)
    if not est:
        return None
    est.sort()
    return est[len(est) // 2]


def empirical_sigma(values, window=None):
    """由数据自身估计逐点噪声 σ；返回与 values 等长的列表（全为正值）。

    先在粗网格上算差分 MAD，再线性插值到每点：
      - 网格间距取窗宽的 1/2，计算量 O(n/w × w) 而非 O(n×w)
      - 插值天然平滑，不会出现逐点抖动造成的锯齿
    窗口下限 21 点保证差分样本足以稳定估计 MAD；上限 201 点保证能跟随
    噪声水平随信号强度的变化（泊松型噪声会随信号涨）。
    """
    vals = list(values)
    n = len(vals)
    if n < MIN_POINTS:
        return None
    w = window or int(min(201, max(21, n // 40)))
    if w > n:
        w = n
    half = w // 2
    stride = max(1, half)
    centers, noises = [], []
    for c in range(0, n, stride):
        lo, hi = max(0, c - half), min(n, c + half + 1)
        v = _diff_mad(vals[lo:hi])
        if v:
            centers.append(c)
            noises.append(v)
    if not noises:
        return None
    if len(centers) == 1:
        return [noises[0]] * n
    out, k = [], 0
    for i in range(n):
        while k + 1 < len(centers) and centers[k + 1] < i:
            k += 1
        if i <= centers[0]:
            out.append(noises[0])
            continue
        if k + 1 >= len(centers):
            out.append(noises[-1])
            continue
        c0, c1 = centers[k], centers[k + 1]
        v0, v1 = noises[k], noises[k + 1]
        t = (i - c0) / float(c1 - c0)
        out.append(v0 + (v1 - v0) * t)
    return out


def audit(values, sigma=None, origin=SEM_NONE, window=None, axis_quantity=None):
    """核对一组 σ 与实测噪声是否讲得通。返回可直接写进对象的字典。

    比值 = 实测噪声 / 声明 σ。判读**取决于轴是什么**：

    - 波长/能量/拉曼位移轴：相邻点应是同一个物理状态的重复采样，差分只剩噪声。
      比值 ≈1 一致；≥1.5 σ 偏小（3σ 判据放过假峰）；≤0.5 σ 偏大（漏弱线）。
    - 时间轴：相邻点之间**源本身就在变**（等离子体起伏、灯源漂移），差分里混着
      真实物理变化，拿它当噪声必然得到大比值。此时期望比值没有意义，
      verdict 记为 'source_variation'，只记录不报警——否则每份时序数据都会
      被误报"σ 偏小"（实测一份 20 点 timescan 得到 14.4 倍，纯属源波动）。
    - 轴类型未知：不做判读。
    """
    out = {'origin': normalise(origin), 'axis': axis_quantity,
           'is_count_like': None, 'non_integer_frac': None,
           'ratio': None, 'verdict': 'unknown'}
    is_count, frac = count_likeness(values)
    out['is_count_like'], out['non_integer_frac'] = is_count, round(frac, 4)

    emp = _sampled_noise(values, window)
    if emp is None:
        return out
    out['empirical_sigma_median'] = round(emp, 6)

    sig = [s for s in (sigma or []) if s]
    if not sig:
        return out
    med_sig = statistics.median(sig)
    if not med_sig:
        return out
    ratio = emp / med_sig
    out['ratio'] = round(ratio, 3)
    if axis_quantity and axis_quantity not in ('wavelength', 'energy',
                                                'raman_shift', 'wavenumber'):
        out['verdict'] = 'source_variation'
        return out
    if ratio >= 1.5:
        out['verdict'] = 'understated'
    elif ratio <= 0.5:
        out['verdict'] = 'overstated'
    else:
        out['verdict'] = 'consistent'
    return out
