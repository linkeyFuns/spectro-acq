# -*- coding: utf-8 -*-
"""平台数据契约的最小实现：`DataObject` 及八组信息。

这是 P0《平台数据契约 v1》§3 的第一个实现，也是**口径的唯一来源**；
PoC-1/2/3/6 的分级启发式只是阶段性验证资产，不得作为产品口径来源。

设计约束：
  - 不写死类型、列头、自变量、物理量词表；全部由列映射模板与能力声明驱动。
  - 未知 ≠ 0：缺失语义显式区分。
  - 原始不可变：本文件只描述对象，不写任何采集目录文件。
"""
from dataclasses import dataclass, field, asdict
import hashlib
import os
import time

SCHEMA_VERSION = 'spectra-object/1'

# 缺失语义：unknown / not_measured / masked / invalid / out_of_range / not_applicable
MISSING_KINDS = ('unknown', 'not_measured', 'masked', 'invalid',
                 'out_of_range', 'not_applicable')


@dataclass
class Axis:
    name: str
    quantity: str
    unit: str
    values: list = field(default_factory=list)
    resolution: float | None = None
    monotonic: bool | None = None
    missing_intervals: list = field(default_factory=list)
    interpolated: bool = False


@dataclass
class Measure:
    name: str
    quantity: str
    unit: str
    values: list = field(default_factory=list)
    sigma: list | None = None
    sigma_origin: str = 'none'          # native / rebuilt / none
    missing_semantics: dict = field(default_factory=dict)


@dataclass
class Provenance:
    source_paths: list = field(default_factory=list)
    source_sha256: dict = field(default_factory=dict)
    software: dict = field(default_factory=dict)
    importer: dict = field(default_factory=dict)
    recipe: dict = field(default_factory=dict)
    operator: str | None = None
    config_hashes: dict = field(default_factory=dict)


@dataclass
class Quality:
    fidelity: str = 'F4'                # F0..F4
    state: str = 'complete'             # complete / aborted / failed / incomplete / archived_only
    capabilities: list = field(default_factory=list)
    # 被禁能力：能力名的开放集合 + 理由与证据，供算子前置拒绝时点名（契约 §4「被禁能力」）
    forbidden: list = field(default_factory=list)
    comparability: list = field(default_factory=list)
    missing_intervals: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    sigma_origin: str = 'none'


@dataclass
class Diagnostic:
    code: str                           # 稳定代码，禁止靠中文子串判级别
    level: str                          # blocking / maintenance / info
    object_ref: str
    field_name: str
    evidence: str
    message: str
    suggestion: str

    def as_dict(self):
        return asdict(self)


@dataclass
class DataObject:
    id: str
    version: int
    created_at: str
    content_sha256: str
    raw_bytes: int
    semantic_tags: list = field(default_factory=list)
    axes: list = field(default_factory=list)
    measures: list = field(default_factory=list)
    provenance: Provenance = field(default_factory=Provenance)
    quality: Quality = field(default_factory=Quality)
    capabilities: list = field(default_factory=list)
    relations: list = field(default_factory=list)
    extensions: dict = field(default_factory=dict)
    diagnostics: list = field(default_factory=list)
    schema_version: str = SCHEMA_VERSION

    def as_dict(self):
        d = asdict(self)
        d['schema_version'] = self.schema_version
        return d

    def capability_set(self):
        """对象的全部可用能力（对象级与质量级合并，去重）。

        能力在对象与 Quality 两处镜像存放，历史原因如此；判定只走这一个出口，
        避免出现\"同一规则两份实现\"。
        """
        return set(self.capabilities) | set(self.quality.capabilities)

    def forbidden_map(self):
        """能力名 -> 禁止条目（含理由/证据/来源）。后写覆盖先写。"""
        out = {}
        for item in self.quality.forbidden:
            if isinstance(item, dict) and item.get('capability'):
                out[item['capability']] = item
        return out

    def can(self, capability):
        """能力可用 = 声明了，且未被禁用。"""
        return (capability in self.capability_set()
                and capability not in self.forbidden_map())

    def diag(self, code, level, field_name, evidence, message, suggestion=''):
        self.diagnostics.append(Diagnostic(
            code=code, level=level, object_ref=self.id,
            field_name=field_name, evidence=evidence,
            message=message, suggestion=suggestion).as_dict())
        if level == 'blocking':
            self.quality.warnings.append(code)

    def add_extension(self, namespace, schema_version, fields):
        """扩展命名空间：核心字段只增不改，域内字段自定义。"""
        self.extensions[namespace] = {
            'schema_version': schema_version,
            'fields': fields,
        }


def new_object(path, sha256, raw_bytes, tags=None, discriminator=None):
    """构造逻辑对象。

    `discriminator` 用于"一个文件里有多条谱"的情形（宽表并排列）。
    它参与 id 派生但不参与内容哈希——同一文件的两条谱必须拿到两个不同的
    id，否则后一条会覆盖前一条，且不会有任何报错。
    """
    key = sha256 + path + ('\x00' + discriminator if discriminator else '')
    return DataObject(
        id='obj-' + hashlib.sha256(key.encode('utf-8')).hexdigest()[:16],
        version=1,
        created_at=time.strftime('%Y-%m-%d %H:%M:%S'),
        content_sha256=sha256,
        raw_bytes=raw_bytes,
        semantic_tags=list(tags or []),
    )


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def fingerprint_dir(dir_path):
    """目录内 .py 文件的内容指纹，用于验证『核心零改动』。"""
    out = {}
    for name in sorted(os.listdir(dir_path)):
        if not name.endswith('.py'):
            continue
        p = os.path.join(dir_path, name)
        if os.path.isfile(p):
            out[name] = sha256_file(p)
    return out
