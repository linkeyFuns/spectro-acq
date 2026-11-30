# -*- coding: utf-8 -*-
"""内置算子注册表：新增算子只在本文件登记，核心管线不感知具体算子。"""
from .contract import (Operator, OperatorError, Recipe, BatchRunner,
                       derive, RANK)
from .cleaning import (BaselineMedian, WavelengthOffset, WavelengthCalibrate,
                       SigmaFromCounts, DarkSubtract, Despike)
from .peaks import FindPeaks, PeakMoments, IdentifyLines, BandHeads
from .fitting import FitPeaks
from .normalize import GainFromReference, NormalizeRatios

BUILTIN = (BaselineMedian(), WavelengthOffset(), WavelengthCalibrate(),
           SigmaFromCounts(), DarkSubtract(), Despike(),
           FindPeaks(), PeakMoments(), IdentifyLines(), BandHeads(), FitPeaks(),
           GainFromReference(), NormalizeRatios())


def builtin_operators():
    """返回 {id: Operator}；同名算子重复注册即为错误（不静默覆盖）。"""
    out = {}
    for op in BUILTIN:
        if op.id in out:
            raise RuntimeError('算子重复注册：%s' % op.id)
        out[op.id] = op
    return out


def operator_catalog(registry=None):
    """算子清单。给 registry 时含插件算子并标出来源，否则只列内置。

    留这个可选的 registry 参数，是为了让 `operators` 命令能如实列出插件算子，
    同时 Poc 脚本仍可用 `operator_catalog()` 只看内置基线。
    """
    if registry is None:
        items = [(op, 'builtin') for op in BUILTIN]
    else:
        items = [(registry[op_id], registry.operator_origin(op_id))
                 for op_id in registry.operators]
    return [{'id': op.id, 'version': op.version,
             'origin': origin,
             'requires': list(op.requires),
             'forbids': list(op.forbids),
             'produces': list(op.produces),
             'revokes': list(op.revokes),
             'params': op.params,
             'description': (op.__doc__ or '').strip().split('\n')[0]}
            for op, origin in items]


__all__ = ['Operator', 'OperatorError', 'Recipe', 'BatchRunner', 'derive',
           'RANK', 'builtin_operators', 'operator_catalog']
