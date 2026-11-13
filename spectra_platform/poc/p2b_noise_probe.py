# -*- coding: utf-8 -*-
"""探针：这一列到底是 counts 还是 cps？——不靠猜，靠方差-均值关系自证。

原理
----
泊松统计里，若 x 是**计数** N，则 Var(N) = N，即 Var/Mean = 1。
若 x 是**每秒计数** c = N/T（T 为积分时间），则 Var(c) = c/T，即 Var/Mean = 1/T。
两者都呈线性，但**斜率差一个 T**。所以对同一列数据，在不同信号强度处
估计局部噪声方差与局部均值，做 Var=a*Mean+b 的拟合：

- a ≈ 1        → 该列是计数
- a ≈ 1/T      → 该列是 cps，且 T 可反解
- a ≈ 0        → 噪声与信号无关（读出噪声/平滑后数据），泊松模型不适用
- a < 0 或无相关 → 无法判定（不能硬套 sqrt）

为什么必须用局部窗口而不是整列：
一列里信号从几百跨到几千，整列只有一个 Var 和一个 Mean，拟合不了斜率。
窗口内必须有足够强度变化（比如峰的两侧翼），否则 Var 只反映一个点。

本探针只用标准库，输出给人看的实测数字，不做任何自动决策。
"""
import math
import statistics
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from spectra_core import Pipeline                      # noqa: E402


def local_stats(values, win):
    """滑动窗口的 (局部均值, 噪声方差)：返回 [(mean, noise_var), ...]

    噪声方差**必须**用窗口内一阶差分的方差/2 来估，不能用窗口内的样本方差。
    窗口样本方差里混着信号本身的坡度与峰形（结构方差），会把斜率拟合带偏
    （首次实测得到 a=125439 这种荒谬值就是这么来的）。
    一阶差分把缓慢变化的信号消掉，只留白噪声；对 y_i = s_i + e_i，
    Var(y_{i+1}-y_i) = 2*Var(e)，故除以 2。
    """
    out = []
    n = len(values)
    half = win // 2
    for i in range(half, n - half, max(1, win // 2)):
        seg = [v for v in values[i - half:i + half + 1] if v is not None]
        if len(seg) < half + 2:
            continue
        mu = sum(seg) / len(seg)
        d = [seg[k + 1] - seg[k] for k in range(len(seg) - 1)]
        if len(d) < 3:
            continue
        dm = sum(d) / len(d)
        dvar = sum((x - dm) ** 2 for x in d) / (len(d) - 1)
        out.append((mu, dvar / 2.0))
    return out


def fit_slope(pairs):
    """最小二乘 Var = a*Mean + b，返回 (a, b, r2)。"""
    pts = [(m, v) for m, v in pairs if m > 0 and v >= 0]
    if len(pts) < 8:
        return None, None, None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None, None, None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    a = sxy / sxx
    b = my - a * mx
    syy = sum((y - my) ** 2 for y in ys)
    r2 = (sxy * sxy) / (sxx * syy) if syy > 0 else 0.0
    return a, b, r2


def diff_noise(values):
    """一阶差分 MAD → 单点噪声 σ（对峰不敏感）。"""
    d = [values[i + 1] - values[i] for i in range(len(values) - 1)
         if values[i] is not None and values[i + 1] is not None]
    if len(d) < 3:
        return None
    med = statistics.median(d)
    mad = statistics.median([abs(x - med) for x in d])
    return 1.4826 * mad / math.sqrt(2.0)


def main(path):
    p = Pipeline()
    obj, _ = p.import_file(path)
    print('file   %s' % os.path.basename(path))
    print('fid    %s   n_points %d' % (obj.quality.fidelity,
                                       len(obj.axes[0].values)))
    print('')
    print('%-12s %10s %10s %10s %8s %8s' %
          ('measure', 'mean', 'diffSig', 'sqrt(mean)', 'a', 'R2'))
    print('-' * 66)
    for m in obj.measures:
        vals = [v for v in m.values if v is not None]
        if len(vals) < 50:
            continue
        mu = sum(vals) / len(vals)
        ds = diff_noise(vals)
        a, b, r2 = fit_slope(local_stats(vals, 21))
        print('%-12s %10.3f %10.3f %10.3f %8s %8s' % (
            m.name, mu, ds if ds else float('nan'), math.sqrt(mu),
            ('%.4f' % a) if a is not None else 'n/a',
            ('%.3f' % r2) if r2 is not None else 'n/a'))
        if ds and mu:
            print('%-12s 实测σ/√mean = %.3f   若按 sqrt 重建会偏小 %.2f 倍'
                  % ('', ds / math.sqrt(mu), math.sqrt(mu) / ds))
        if a is not None:
            if 0.5 <= a <= 2.0:
                print('%-12s 斜率≈1 ⇒ 这一列更像**计数**' % '')
            elif a > 2.0:
                print('%-12s 斜率=%.3f ⇒ 反解积分时间 T≈%.3f s（若为 cps）'
                      % ('', a, 1.0 / a if a else 0))
            else:
                print('%-12s 斜率=%.4f ⇒ 噪声与信号无关，泊松模型不适用'
                      % ('', a))
        print('')


if __name__ == '__main__':
    target = sys.argv[1] if len(sys.argv) > 1 else \
        '../_tmp_peak/新旧Al靶光谱对比1_原始备份_20261112.xlsx'
    main(target)
