# -*- coding: utf-8 -*-
"""诊断 LabVIEW 运行引擎定位失败：验证导入是否生效 + 找残留 + 定位 exe 实际搜索的路径"""
import winreg as w
import os

OLD_NI = 'C:\\National Instruments\\'
OLD_DESK = 'C:\\Users\\15418\\OneDrive\\Desktop\\此电脑\\'
NEW = 'C:\\Program Files (x86)\\National Instruments\\'

print('=' * 94)
print('【1】注册表 RTE Path 现值（验证 reg 是否导入成功）')
print('=' * 94)
for ver in ['9.0', '10.0', '11.0']:
    sub = 'SOFTWARE\\WOW6432Node\\National Instruments\\LabVIEW Run-Time\\' + ver
    try:
        k = w.OpenKey(w.HKEY_LOCAL_MACHINE, sub)
        v = w.QueryValueEx(k, 'Path')[0]
        ok = '✓ 已修' if v.startswith(NEW) else ('✗ 仍是旧值' if v.startswith(OLD_NI) else '? 未知值')
        print('  %-6s Path = %s' % (ver, v))
        print('         %s' % ok)
    except OSError as e:
        print('  %-6s 读不到 (%r)' % (ver, e))

print()
print('=' * 94)
print('【2】NI 目录变量')
print('=' * 94)
for sub, val in [
    ('SOFTWARE\\WOW6432Node\\National Instruments\\Common\\Installer', 'NIDIR'),
    ('SOFTWARE\\WOW6432Node\\National Instruments\\Common\\Installer', 'NISHAREDDIR'),
    ('SOFTWARE\\WOW6432Node\\National Instruments\\Common\\Installer', 'NIERRORSDIR'),
    ('SOFTWARE\\National Instruments\\NI-488.2\\CurrentVersion', 'Path'),
]:
    try:
        k = w.OpenKey(w.HKEY_LOCAL_MACHINE, sub)
        v = w.QueryValueEx(k, val)[0]
        flag = '✓' if v.startswith(NEW) else ('✗ 旧值' if v.startswith(OLD_NI) else '')
        print('  %-14s = %-70s %s' % (val, v[:70], flag))
    except OSError:
        print('  %-14s 读不到' % val)

print()
print('=' * 94)
print('【3】残留扫描（旧 NI 目录 / 旧桌面）')
print('=' * 94)
cnt = {'A': 0, 'B': 0}
samples = {'A': [], 'B': []}


def walk(root, path, depth=0):
    if depth > 8:
        return
    try:
        k = w.OpenKey(root, path)
    except OSError:
        return
    try:
        ns, nv, _ = w.QueryInfoKey(k)
    except OSError:
        return
    for i in range(nv):
        try:
            nm, val, _ = w.EnumValue(k, i)
        except OSError:
            continue
        for it in (val if isinstance(val, list) else [val]):
            s = str(it)
            c = None
            if s.startswith(OLD_NI):
                c = 'A'
            elif s.startswith(OLD_DESK):
                c = 'B'
            if c:
                cnt[c] += 1
                if len(samples[c]) < 5:
                    samples[c].append((path, nm, s))
    for i in range(ns):
        try:
            walk(root, path + '\\' + w.EnumKey(k, i), depth + 1)
        except OSError:
            pass


for st in ['SOFTWARE\\National Instruments', 'SOFTWARE\\WOW6432Node\\National Instruments',
           'SOFTWARE\\Classes\\CLSID', 'SYSTEM\\CurrentControlSet\\Services']:
    walk(w.HKEY_LOCAL_MACHINE, st)
print('  A 类（旧 NI 目录）残留: %d' % cnt['A'])
print('  B 类（旧桌面目录）残留: %d' % cnt['B'])
for c, label in (('A', '旧 NI 目录'), ('B', '旧桌面')):
    for path, nm, s in samples[c]:
        print('    [%s] %s | %s = %s' % (c, path[-50:], nm, s[:70]))

print()
print('=' * 94)
print('【4】lvrt.dll 实际位置')
print('=' * 94)
found = []
for root in ['C:\\Program Files (x86)', 'C:\\Program Files', 'C:\\Windows', 'C:\\LabVIEW2011']:
    for dp, dn, fn in os.walk(root):
        if dp.count('\\') - root.count('\\') > 6:
            dn[:] = []
        if 'lvrt.dll' in fn:
            found.append(os.path.join(dp, 'lvrt.dll'))
for f in found:
    print('  %10d B  %s' % (os.path.getsize(f), f))
if not found:
    print('  ✗ 一个都没找到')

print()
print('=' * 94)
print('【5】exe 实际依赖分析（导入表）')
print('=' * 94)
EXE = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\现场对照\原版exe_积分版_20170406\应用程序.exe'
print('  目标 exe: %s' % EXE)
print('  存在: %s' % os.path.exists(EXE))
try:
    import pefile
    pe = pefile.PE(EXE, fast_load=True)
    pe.parse_data_directories(directories=[
        pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT']])
    print('  依赖的 DLL:')
    for entry in pe.DIRECTORY_ENTRY_IMPORT:
        print('    %s' % entry.dll.decode())
except ImportError:
    print('  (pefile 不在本解释器，用 .venv 重跑)')
except Exception as e:
    print('  解析失败: %r' % e)
