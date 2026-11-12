# -*- coding: utf-8 -*-
"""内置算子注册表：新增算子只在本文件登记，核心管线不感知具体算子。"""
from .contract import (Operator, OperatorError, Recipe, BatchRunner,
                       derive, RANK)
from .cleaning import BaselineMedian, WavelengthOffset, SigmaFromCounts
from .peaks import FindPeaks, IdentifyLines, BandHeads
from .normalize import GainFromReference, NormalizeRatios

BUILTIN = (BaselineMedian(), WavelengthOffset(), SigmaFromCounts(),
           FindPeaks(), IdentifyLines(), BandHeads(),
           GainFromReference(), NormalizeRatios())


def builtin_operators():
    """返回 {id: Operator}；同名算子重复注册即为错误（不静默覆盖）。"""
    out = {}
    for op in BUILTIN:
        if op.id in out:
            raise RuntimeError('算子重复注册：%s' % op.id)
        out[op.id] = op
    return out


def operator_catalog():
    return [{'id': op.id, 'version': op.version,
             'requires': list(op.requires),
             'forbids': list(op.forbids),
             'produces': list(op.produces),
             'params': op.params,
             'description': (op.__doc__ or '').strip().split('\n')[0]}
            for op in BUILTIN]


__all__ = ['Operator', 'OperatorError', 'Recipe', 'BatchRunner', 'derive',
           'RANK', 'builtin_operators', 'operator_catalog']
