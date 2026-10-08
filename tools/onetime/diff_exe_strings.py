# -*- coding: utf-8 -*-
"""差分检查：原版 exe vs 新建 exe 中可提取的字符串
目的：若原版 VI 里有额外逻辑（单位换算、提示语、ini 路径、参数范围），其字符串常量
      可能残留在 exe 里；我们这版没有 → 出现在"仅原版有"的列表里就是线索。
"""
import re, os
from collections import Counter


OLD = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\LAB_src\LAB\寿命测量应用程序新\应用程序.exe"
NEW = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\LAB_work\LAB\builds\寿命测量积分\我的应用程序\寿命测量（积分）.exe"

KW = ['Shamrock', 'Initialize', 'Grating', 'Wavelength', 'Flipper', 'Slit', 'Filter',
      'Turret', 'Shutter', 'nm', 'um', '.ini', '.txt', '.dll', 'SR430', 'GPIB', 'VISA',
      '参数', '波长', '光栅', '狭缝', '摆镜', '滤光片', '初始化', '触发', '门宽', '记录长度',
      '扫描', '保存', '数据', '错误', '失败', '仪器', '光谱仪', '寿命']


def runs(data, minlen=4):
    """提取可打印 ASCII 串"""
    out = Counter()
    for m in re.finditer(rb'[\x20-\x7e]{%d,}' % minlen, data):
        out[m.group().decode('ascii')] += 1
    return out


def cn_runs(data, minlen=2):
    """尝试提取中文（GBK）串"""
    out = Counter()
    for m in re.finditer(rb'(?:[\x81-\xfe][\x40-\xfe]){%d,}' % minlen, data):
        try:
            s = m.group().decode('gbk')
        except Exception:
            continue
        if any('\u4e00' <= ch <= '\u9fff' for ch in s):
            out[s] += 1
    return out


def scan(path):
    d = open(path, 'rb').read()
    a = runs(d)
    c = cn_runs(d)
    return a, c, len(d)


oa, oc, osz = scan(OLD)
na, nc, nsz = scan(NEW)
print(f'原版 exe: {osz:,} B   可提取 ASCII 串 {len(oa)} 种，中文串 {len(oc)} 种')
print(f'新编 exe: {nsz:,} B   可提取 ASCII 串 {len(na)} 种，中文串 {len(nc)} 种')

print('\n=== 关键词命中情况（原版 / 新版 次数） ===')
for k in KW:
    o = sum(v for s, v in oa.items() if k.lower() in s.lower()) + sum(v for s, v in oc.items() if k in s)
    n = sum(v for s, v in na.items() if k.lower() in s.lower()) + sum(v for s, v in nc.items() if k in s)
    if o or n:
        print(f'  {k:12} 原版={o:<5} 新版={n}')

print('\n=== 仅原版有、新版没有的中文串（前 25 条） ===')
only_cn = [s for s in oc if s not in nc]
for s in only_cn[:25]:
    print(f'   {s[0][:60]!r}  ×{oc[s]}')
print(f'   ...共 {len(only_cn)} 种')

print('\n=== 仅原版有、新版没有的 ASCII 串（含关键词的，前 25 条） ===')
only_a = [s for s in oa if s not in na]
hit = [s for s in only_a if any(k.lower() in s.lower() for k in KW)]
for s in hit[:25]:
    print(f'   {s[:80]!r}  ×{oa[s]}')
print(f'   ...共 {len(only_a)} 种仅有，其中含关键词 {len(hit)} 种')
