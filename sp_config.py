# -*- coding: utf-8 -*-
"""本地配置的打包 / 解包 —— 「重装不丢」的那三份文件。

为什么单独成模块（2026-10-08，P2-15）
====================================
这三份都是**实测产出的本地状态**，不是仪器状态：

    光学条件.json        出口手动狭缝刻度、摆镜位置等（SDK 读不到的项）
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
import os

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
        if n.endswith('.json'):
            try:
                json.loads(txt)          # 半截 / 损坏的 JSON 不许落盘
            except ValueError as e:
                return None, '%s 不是合法 JSON：%r' % (n, e)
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
