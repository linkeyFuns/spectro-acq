# -*- coding: utf-8 -*-
"""对象仓库：登记、去重、版本、升级、关系、审计。

对应 P0《平台数据契约 v1》§5 与《数据导入扩展规范 v1》§5：
  - 一个逻辑对象可有多个物理表示（同哈希多路径）
  - 升级生成新版本，旧版本保留、关系可追溯
  - 零"拒绝"终点：F4 对象同样登记
S1 为内存仓库 + 可导出 JSON 快照；存储后端是接口，未来可替换。
"""
import json
import os
import time

from .model import new_object


class ObjectStore:
    def __init__(self):
        self.objects = {}          # id -> DataObject
        self.by_hash = {}          # 内容 sha256 -> object_id
        # 文件 sha256 -> [object_id]。宽表一个文件出多个对象，内容哈希各不相同，
        # 只靠 by_hash 查不出"这份文件已经导过了"。
        self.by_source = {}
        self.audit = []

    def _log(self, action, object_id, note=''):
        self.audit.append({
            'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
            'action': action, 'object_id': object_id, 'note': note,
        })

    def register(self, obj):
        """登记；内容哈希相同视为同一逻辑对象，只追加物理来源。"""
        existing = self.by_hash.get(obj.content_sha256)
        if existing:
            old = self.objects[existing]
            for p in obj.provenance.source_paths:
                if p not in old.provenance.source_paths:
                    old.provenance.source_paths.append(p)
            old.provenance.source_sha256.update(obj.provenance.source_sha256)
            self._log('duplicate_source', old.id, obj.provenance.source_paths[0])
            return old, False
        self.objects[obj.id] = obj
        self.by_hash[obj.content_sha256] = obj.id
        for sha in sorted(set(obj.provenance.source_sha256.values())):
            ids = self.by_source.setdefault(sha, [])
            if obj.id not in ids:
                ids.append(obj.id)
        self._log('register', obj.id, 'fidelity=%s' % obj.quality.fidelity)
        return obj, True

    def objects_of_source(self, file_sha):
        """这份文件已经产出的全部对象（宽表会返回多条）。"""
        return [self.objects[i] for i in self.by_source.get(file_sha, [])
                if i in self.objects]

    def upgrade(self, old_id, new_obj):
        """F4 → F0 等升级：旧版本保留，双方写关系。"""
        old = self.objects.get(old_id)
        if old is None:
            raise KeyError(old_id)
        new_obj.version = old.version + 1
        new_obj.id = '%s-v%d' % (old.id, new_obj.version)
        new_obj.provenance.source_paths = list(old.provenance.source_paths)
        new_obj.provenance.source_sha256 = dict(old.provenance.source_sha256)
        new_obj.relations.append({'type': 'upgraded_from', 'target': old.id})
        old.relations.append({'type': 'superseded_by', 'target': new_obj.id})
        old.quality.state = 'archived_only'
        self.objects[new_obj.id] = new_obj
        self.by_hash[new_obj.content_sha256] = new_obj.id
        self._log('upgrade', new_obj.id, 'from=%s %s->%s' % (
            old.id, old.quality.fidelity, new_obj.quality.fidelity))
        return new_obj

    def get(self, object_id):
        return self.objects.get(object_id)

    def list_objects(self, fidelity=None):
        return [o for o in self.objects.values()
                if fidelity is None or o.quality.fidelity == fidelity]

    def snapshot(self, path):
        data = {
            'schema': 'spectra-store/1',
            'written_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'objects': [o.as_dict() for o in self.objects.values()],
            'audit': self.audit,
        }
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        return path

    def summary(self):
        dist = {}
        for o in self.objects.values():
            dist[o.quality.fidelity] = dist.get(o.quality.fidelity, 0) + 1
        return {'objects': len(self.objects), 'fidelity': dist,
                'audit_events': len(self.audit)}


def empty_for(path, sha, size, tags=None, discriminator=None):
    """F4 仅存档对象：字节与哈希已登记，可检索、可升级。

    `discriminator` 只用于宽表——同一文件的第 N 条谱需要独立 id。
    """
    obj = new_object(path, sha, size, tags=tags or ['unparsed'],
                     discriminator=discriminator)
    obj.quality.fidelity = 'F4'
    obj.quality.state = 'archived_only'
    obj.provenance.source_paths = [path]
    obj.provenance.source_sha256 = {path: sha}
    obj.capabilities = ['archive', 'trace']
    return obj
