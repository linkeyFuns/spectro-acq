# -*- coding: utf-8 -*-
"""时间序列的统计口径（纯函数，唯一实现）。

★ 为什么单独成模块：同一套"均值 / CV / 首末漂移 / 最小二乘斜率"原先在
  `sp_worker.do_tscan` 与 `sp_gui._mon_summary_text` 各写一遍；进光预检又
  用总体方差 (/n) 算了一个**同名** CV，和摘要的样本方差 (/(n-1)) 不可比
  （n=5 时差约 12%）。现在三处都调用这里，ddof 在调用处显式写出来。

★ ddof 约定：
  · 1 = 样本标准差 —— 时间扫描 / 光路监测摘要（与历史数据一致）
  · 0 = 总体标准差 —— 进光预检（门禁的历史口径；未上机验证前不改判据）
  空序列 / 单个点：std = 0，cv = 0，不除零。

★ 依赖：零（纯标准库）。64 位界面与 32 位后端都可 import。
"""
from collections import namedtuple

BasicStats = namedtuple('BasicStats', 'n mean std cv')
SeriesStats = namedtuple(
    'SeriesStats',
    'n mean std cv min max first last drift_cps drift_pct slope')


def basic_stats(values: list[float], ddof: int = 1) -> BasicStats:
    """均值 / 标准差 / CV（百分比）。空序列返回全 0。"""
    ys = [float(v) for v in values]
    n = len(ys)
    if n == 0:
        return BasicStats(0, 0.0, 0.0, 0.0)
    mean = sum(ys) / n
    var = (sum((y - mean) ** 2 for y in ys) / (n - ddof)) if n > ddof else 0.0
    std = var ** 0.5
    cv = (std / mean * 100.0) if abs(mean) > 1e-9 else 0.0
    return BasicStats(n, mean, std, cv)


def series_stats(xs: list[float], ys: list[float], ddof: int = 1,
                 first_n: int = 3) -> SeriesStats:
    """时间序列摘要：均值 / CV / 首末（各取 first_n 点）/ 漂移 / 最小二乘斜率。

    xs、ys 必须等长；时间基准与单位由调用方保证（秒、cps）。
    空序列返回全 0（调用方应先判"有效点不足"）。
    """
    xs = [float(x) for x in xs]
    ys = [float(y) for y in ys]
    n = len(ys)
    if n == 0:
        return SeriesStats(0, 0.0, 0.0, 0.0, 0.0, 0.0,
                           0.0, 0.0, 0.0, 0.0, 0.0)
    base = basic_stats(ys, ddof=ddof)
    k = min(first_n, n)
    first = sum(ys[:k]) / k
    last = sum(ys[-k:]) / k
    drift = last - first
    drift_pct = (drift / first * 100.0) if abs(first) > 1e-9 else 0.0
    sx = sum(xs)
    sy = sum(ys)
    sxx = sum(x * x for x in xs)
    sxy = sum(x * y for x, y in zip(xs, ys))
    den = n * sxx - sx * sx
    slope = ((n * sxy - sx * sy) / den) if abs(den) > 1e-12 else 0.0
    return SeriesStats(n, base.mean, base.std, base.cv, min(ys), max(ys),
                       first, last, drift, drift_pct, slope)
