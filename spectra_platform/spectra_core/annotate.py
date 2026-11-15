# -*- coding: utf-8 -*-
"""人工补录字段：**事实源**，不是索引的一部分。

为什么单独一个文件
------------------
索引库是可重建的投影——删了重新扫一遍目录就回来了。但人工补录的字段
（样品名、靶材、气体、功率、气压……）在任何原始文件里都不存在，重建即丢失。
所以补录不能只写在 sqlite 里，必须有一个独立、只追加、人可读的事实源：

    <db>.annotations.jsonl      一行一条 JSON

这个文件才是要备份、要进版本库的东西；sqlite 里的 `annotations` 表只是它的
投影，任何时候都能从这个文件重放出来。

口径
----
- **只追加**，不修改、不删除。撤销用 `op=unset` 追加一条反向记录。
- `who` 必填。没有登记人的补录三个月后无法追责，直接拒绝写入。
- `when` 由程序生成，不接受手填——手填的时间无法作为审计依据。
- 值不做语义解释、不做单位换算、不改写键名。平台不知道"高压"和"HV"是不是
  同一个字段，也不猜。
- 以 `sha256` 为锚点而不是路径：文件改名、移动、目录重排之后补录仍然跟着数据走。
"""
import hashlib
import json
import os
import time

FORMAT = 1
OP_SET = 'set'
OP_UNSET = 'unset'
_MAX_KEY = 60
_MAX_VALUE = 2000
_MAX_WHO = 120
_MAX_NOTE = 1000


def default_path(db_path):
    """补录文件默认跟索引库同名同目录（`x.db` → `x.annotations.jsonl`）。

    换目录重建库时要显式给 `--annotations`，否则补录跟着旧库留在原处——
    这是刻意的：补录不该因为"换个地方建库"就悄悄分裂成两份。
    """
    root, _ = os.path.splitext(os.path.abspath(db_path))
    return root + '.annotations.jsonl'


def _clean(value, limit, field):
    if value is None:
        return ''
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    if len(value) > limit:
        raise ValueError(u'%s 超长：%d > %d' % (field, len(value), limit))
    if '\n' in value or '\r' in value:
        raise ValueError(u'%s 不能含换行（补录是一行一条）' % field)
    return value


def append(path, sha256, key, value='', who='', note='', op=OP_SET,
           when=None):
    """追加一条补录。返回写入的记录。

    `when` 只给测试用；正常路径传 None 由程序取当前时间。
    """
    sha256 = (sha256 or '').strip().lower()
    if len(sha256) != 64:
        raise ValueError(u'sha256 不合法：%r' % (sha256,))
    key = _clean(key, _MAX_KEY, u'key')
    if not key:
        raise ValueError(u'key 不能为空')
    who = _clean(who, _MAX_WHO, u'who')
    if not who:
        raise ValueError(u'who 必填：没有登记人的补录不可追溯')
    if op not in (OP_SET, OP_UNSET):
        raise ValueError(u'op 只能是 set / unset')
    value = _clean(value, _MAX_VALUE, u'value')
    if op == OP_SET and not value:
        raise ValueError(u'value 不能为空（撤销请用 op=unset）')
    note = _clean(note, _MAX_NOTE, u'note')
    rec = {'v': FORMAT, 'sha256': sha256, 'key': key, 'value': value,
           'who': who, 'when': when or time.strftime('%Y-%m-%d %H:%M:%S'),
           'op': op, 'note': note}
    line = json.dumps(rec, ensure_ascii=False, sort_keys=True)

    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    # 只追加：a 模式，写完 flush + fsync。补录是唯一不可重建的数据，
    # 掉电丢一行就等于丢一个字段。
    with open(path, 'a', encoding='utf-8', newline='\n') as f:
        f.write(line + '\n')
        f.flush()
        os.fsync(f.fileno())
    return rec


def load(path):
    """读全部补录。返回 (entries, errors)。坏行收集起来继续读，不中断。"""
    entries, errors = [], []
    if not path or not os.path.isfile(path):
        return entries, errors
    with open(path, 'r', encoding='utf-8') as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError as e:
                errors.append({'line': i, 'error': u'JSON 解析失败：%s' % e,
                               'raw': line[:120]})
                continue
            if not isinstance(rec, dict):
                errors.append({'line': i, 'error': u'不是对象', 'raw': line[:120]})
                continue
            sha = str(rec.get('sha256') or '').strip().lower()
            key = _clean(rec.get('key'), _MAX_KEY, u'key')
            if len(sha) != 64 or not key:
                errors.append({'line': i, 'error': u'缺 sha256 或 key',
                               'raw': line[:120]})
                continue
            if not _clean(rec.get('who'), _MAX_WHO, u'who'):
                errors.append({'line': i, 'error': u'缺 who（登记人）',
                               'raw': line[:120]})
                continue
            rec['sha256'], rec['key'] = sha, key
            rec.setdefault('op', OP_SET)
            rec.setdefault('value', '')
            rec.setdefault('note', '')
            entries.append(rec)
    return entries, errors


def replay(entries):
    """把按时间顺序的记录折叠成当前有效状态：{(sha256, key): record}。

    后写的覆盖先写的；`unset` 直接把该键从有效集合里摘掉，但**历史记录仍在**，
    `load()` 依旧能看到它——"谁在什么时候把什么值撤了"本身就是审计信息。
    """
    state = {}
    for rec in entries:
        k = (rec['sha256'], rec['key'])
        if rec.get('op') == OP_UNSET:
            state.pop(k, None)
        else:
            state[k] = rec
    return state


def by_sha(state):
    """按对象分组：{sha256: {key: record}}。"""
    out = {}
    for (sha, key), rec in state.items():
        out.setdefault(sha, {})[key] = rec
    return out


def apply_to_conditions(state_by_sha):
    """补录 → conditions 投影行（source='manual'）。

    与仪器读回的字段**不合并、不覆盖**：同 key 不同值时两条都留着，
    检索能查到，冲突由索引层单独记。把人填的值顶掉仪器值会毁掉原始记录。
    """
    rows = []
    for sha, items in state_by_sha.items():
        for key, rec in items.items():
            rows.append((sha, key, rec.get('value', ''), 'manual',
                         rec.get('who', ''), rec.get('when', '')))
    return rows


def file_digest(path):
    """补录文件自身的摘要，供备份清单引用。"""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def describe(entries):
    """给人看的一句话摘要。"""
    if not entries:
        return u'无补录'
    keys = {r['key'] for r in entries}
    who = {r['who'] for r in entries}
    state = replay(entries)
    return (u'%d 条记录 / %d 个键 / %d 位登记人 / 当前有效 %d 条'
            % (len(entries), len(keys), len(who), len(state)))
