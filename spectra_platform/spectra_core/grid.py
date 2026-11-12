# -*- coding: utf-8 -*-
"""采样网格几何：步长、断裂、分段。**唯一实现**，别处只许调用。

缺测段与跨光栅段的判定边界全在这里。判定用"中位步长的倍数"而不是写死 nm 值，
因为同一台仪器在不同步长/不同光栅下都可能有断裂。
"""
import statistics


def step_of(values):
    """中位正步长；空/单点/无正增量/非数值轴时返回 0.0（调用方须自己判 0）。"""
    try:
        diffs = [round(values[i + 1] - values[i], 9)
                 for i in range(len(values) - 1)]
    except TypeError:              # 时间/类别轴（字符串）没有"步长"，不是错误
        return 0.0
    diffs = [d for d in diffs if d > 0]
    return statistics.median(diffs) if diffs else 0.0


def gaps(values, step=None, factor=1.5):
    """网格断裂区间 [(lo, hi), ...]：相邻点间距超过 factor 倍步长即为断。"""
    step = step if step is not None else step_of(values)
    if not step:
        return []
    return [(values[i], values[i + 1]) for i in range(len(values) - 1)
            if (values[i + 1] - values[i]) > step * factor]


def segments(values, step=None, factor=1.5):
    """按断裂切段，返回 [[i0, i1), ...]；用于阻止滑窗跨段取数。"""
    if not values:
        return []
    step = step if step is not None else step_of(values)
    segs, start = [], 0
    for i in range(len(values) - 1):
        if step and (values[i + 1] - values[i]) > step * factor:
            segs.append((start, i + 1))
            start = i + 1
    segs.append((start, len(values)))
    return segs
