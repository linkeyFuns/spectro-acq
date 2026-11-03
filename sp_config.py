# -*- coding: utf-8 -*-
"""本地配置的打包 / 解包 —— 「重装不丢」的那三份文件。

为什么单独成模块（2026-10-08，P2-15）
====================================
这三份都是**实测产出的本地状态**，不是仪器状态：

    光学条件.json        出口手动狭缝刻度、触发/增压方式等（SDK 读不到的项）
    暗本底基线.json      定波长暗本底（遮光测 30 点取均值）
    暗本底扫描基线.csv   逐波长暗本底（遮光扫整段，十几分钟）

重装系统 / 换工控机 / 只是把程序搬到另一个目录，它们就没了 ——
而暗本底必须重测（还得遮一次光）。打包成一个文件就能随身带走。

把这段逻辑放在这里、而不是直接写在界面里，是为了**能脱离 tkinter 被测**：
`py32` 里没有 tkinter（32 位环境 import 不了界面代码），
而配置的正确性恰恰要在"离线自测"里守住。

⚠️ 安全口径：配置包是**外部文件**，只能往 `CONFIG_FILES` 这三个已知名字里写。
   `parse_payload()` 会拒绝任何多余的文件名 —— 否则一个被改过的包
   就能让程序把任意内容写到产品根目录下的任意路径。
"""
import json
import math
import os
import re

import sp_optics  # 原子写唯一实现（同目录、纯标准库，见 sp_optics.atomic_write_text）

CONFIG_FILES = ('光学条件.json', '暗本底基线.json', '暗本底扫描基线.csv')
KIND = 'spectro-console-config'
VERSION = 1
NOTE = ('本文件由「光谱仪控制台」导出：光学条件 + 暗本底基线。'
        '导入请用同一个程序的「导入配置…」。')


def collect(base, names=CONFIG_FILES):
    """读 `base` 下的配置文件 → `(found{文件名: 原文}, bad[问题说明])`。

    读不到的文件直接跳过（不是错误：用户可能从没测过基线）；
    能读到但读坏的，进 `bad` 由调用方明确报出来（不静默）。
    """
    found, bad = {}, []
    for n in names:
        p = os.path.join(base, n)
        if not os.path.isfile(p):
            continue
        try:
            with open(p, 'r', encoding='utf-8') as f:
                found[n] = f.read()
        except (OSError, UnicodeError) as e:
            bad.append('%s(%r)' % (n, e))
    return found, bad


def make_payload(found, when=None):
    """把 `collect()` 的结果装成可 json.dump 的字典。"""
    import time as _t
    return {'kind': KIND,
            'version': VERSION,
            'exported': when or _t.strftime('%Y-%m-%d %H:%M:%S'),
            'note': NOTE,
            'files': dict(found)}


# ★ rc58（安全加固）：配置包是外部文件。以前只验 JSON 语法 ——
#   `hv` 写成字符串会让扫描 `abs(str)` 永久抛异常；出口缝带换行会伪造
#   CSV 条件行。这里对三个文件做**内容 schema**，不合格整包拒绝。
_CTRL_RE = re.compile(u'[\x00-\x1f\x7f]')
_MAX_BYTES = {'光学条件.json': 256 * 1024,
              '暗本底基线.json': 1024 * 1024,
              '暗本底扫描基线.csv': 5 * 1024 * 1024}
_OPTICS_KEYS = {'exit_slit_manual', 'trig_mode', 'hv_mode',
                'hv_manual', 'trig_hz', 'updated', 'note'}


def _safe_text(v, what, limit=200):
    if not isinstance(v, str):
        return '%s 必须是文本' % what
    if len(v) > limit:
        return '%s 太长（%d > %d）' % (what, len(v), limit)
    if _CTRL_RE.search(v):
        return '%s 含控制字符' % what
    return ''


def _finite(v):
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def _validate_optics(obj):
    if not isinstance(obj, dict):
        return '光学条件.json 不是 JSON 对象'
    unknown = sorted(set(obj) - _OPTICS_KEYS)
    if unknown:
        return '光学条件.json 有不认识的字段：%s' % '、'.join(unknown)
    _ok, _t, _h = False, '', ''
    try:
        _ok, _t, _h, _msgs = sp_optics.mode_validate(
            obj.get('trig_mode'), obj.get('hv_mode'))
    except Exception:                       # noqa: BLE001
        _ok = False
    if not _ok:
        return '光学条件.json 的 trig_mode/hv_mode 不合法'
    e = _safe_text(obj.get('exit_slit_manual', ''), 'exit_slit_manual', 40)
    if e:
        return e
    if '=' in obj.get('exit_slit_manual', '') or \
            ',' in obj.get('exit_slit_manual', '') or \
            '#' in obj.get('exit_slit_manual', ''):
        return 'exit_slit_manual 不能含 = , #（它要写进数据文件头）'
    hvm = obj.get('hv_manual', '')
    if hvm not in ('', None):
        if not _finite(hvm):
            return 'hv_manual 不是有限数值'
        if abs(float(hvm)) > sp_optics.AUX2_MAX_V * sp_optics.HV_SCALE + 1:
            return 'hv_manual 超出 PMT 高压上限'
    thz = obj.get('trig_hz', '')
    if thz not in ('', None):
        if not _finite(thz):
            return 'trig_hz 不是有限数值'
        if not (0 <= float(thz) <= sp_optics.TRIG_HZ_MAX):
            return 'trig_hz 必须在 0~%g Hz' % sp_optics.TRIG_HZ_MAX
    for k in ('updated', 'note'):
        e = _safe_text(obj.get(k, ''), k)
        if e:
            return e
    return ''


def _validate_baseline(obj):
    if not isinstance(obj, dict):
        return '暗本底基线.json 不是 JSON 对象'
    for k in ('mean', 'std', 'cv', 'min', 'max'):
        if k in obj and obj[k] is not None and not _finite(obj[k]):
            return '暗本底基线.json 的 %s 不是有限数值' % k
    if 'mean' in obj and _finite(obj['mean']) and float(obj['mean']) <= 0:
        return '暗本底基线.json 的 mean 必须 > 0'
    if 'n' in obj:
        try:
            if int(obj['n']) <= 0:
                return '暗本底基线.json 的 n 必须 > 0'
        except (TypeError, ValueError):
            return '暗本底基线.json 的 n 不是整数'
    if obj.get('hv') is not None and not _finite(obj.get('hv')):
        return '暗本底基线.json 的 hv 不是有限数值'
    if obj.get('hv_ok') is not None and not isinstance(obj.get('hv_ok'), bool):
        return '暗本底基线.json 的 hv_ok 必须是 true/false/null'
    e = _safe_text(obj.get('ts', ''), 'ts', 40)
    if e:
        return e
    cond = obj.get('cond')
    if cond is not None:
        if not isinstance(cond, dict):
            return '暗本底基线.json 的 cond 不是对象'
        for k, v in cond.items():
            if isinstance(v, str):
                e = _safe_text(v, 'cond.%s' % k)
                if e:
                    return e
            elif v is not None and not isinstance(v, (int, float, bool)):
                return '暗本底基线.json 的 cond.%s 类型不支持' % k
    return ''


def _validate_scan_csv(txt):
    if '\x00' in txt:
        return '暗本底扫描基线.csv 含 NUL 字节'
    if len(txt.splitlines()) > 200000:
        return '暗本底扫描基线.csv 行数超过 200000'
    return ''


def parse_payload(obj):
    """校验一份已反序列化的配置包 → `(files|None, err)`。

    `err` 非空表示**整个包被拒绝**（调用方不要让任何一个字节落盘）。
    只做结构与内容校验，不碰磁盘。
    """
    if not isinstance(obj, dict):
        return None, '配置包不是 JSON 对象'
    if obj.get('kind') != KIND:
        return None, '缺少 kind=%s 标记（不是本程序导出的）' % KIND
    files = obj.get('files')
    if not isinstance(files, dict) or not files:
        return None, '配置包里没有任何文件'
    unknown = sorted(k for k in files if k not in CONFIG_FILES)
    if unknown:
        return None, ('有不认识的文件名 %s（本程序只认 %s）'
                      % ('、'.join(unknown), '、'.join(CONFIG_FILES)))
    for n, txt in sorted(files.items()):
        if not isinstance(txt, str):
            return None, '%s 的内容不是文本' % n
        if len(txt.encode('utf-8')) > _MAX_BYTES.get(n, 5 * 1024 * 1024):
            return None, '%s 超过大小上限 %d 字节' % (n, _MAX_BYTES.get(n, 0))
        if n.endswith('.json'):
            try:
                parsed = json.loads(txt)      # 半截 / 损坏 / 过深嵌套都不许落盘
            except (ValueError, RecursionError) as e:
                return None, '%s 不是合法 JSON：%r' % (n, e)
            err = (_validate_optics(parsed) if n == '光学条件.json'
                   else _validate_baseline(parsed))
            if err:
                return None, err
        else:
            err = _validate_scan_csv(txt)
            if err:
                return None, err
    return files, ''


def apply_files(base, files):
    """把 `files` 写进 `base`（覆盖前逐份备份成同名 `.bak`）→ `(ok, bad)`。

    ★ 2026-10-20：落盘改原子写（先备份 → 写临时文件 → os.replace）。
      以前直接 `open(p,'w')`：写一半崩溃就留下半截 JSON，而读侧全是
      `except (OSError, ValueError): return None` ⇒ "配置回默认了"但没人报错。
    """
    ok, bad = [], []
    for n, txt in sorted(files.items()):
        if n not in CONFIG_FILES:        # 双保险：白名单在 parse 里查过一次
            bad.append('%s(不在白名单，已跳过)' % n)
            continue
        p = os.path.join(base, n)
        try:
            if os.path.isfile(p):
                with open(p, 'rb') as src, open(p + '.bak', 'wb') as dst:
                    dst.write(src.read())
            sp_optics.atomic_write_text(p, txt)
            ok.append(n)
        except OSError as e:
            bad.append('%s(%r)' % (n, e))
    return ok, bad
