# -*- coding: utf-8 -*-
"""
精确扫描断链注册表项，并按【是否影响功能】分级，只生成关键级的修复文件。

背景：B 方案把 C:\\National Instruments 搬到 C:\\Program Files (x86)\\National Instruments，
      但当时匹配模式转义写错，只修了 16 项，实际有 2500+ 项引用旧路径。
      其中大部分（卸载信息/SharedDLLs/App Paths）不影响运行，只需修功能性的。

分级依据：
  一级·关键  = 直接影响程序能否启动/能否找到文件的引用
                · LabVIEW Run-Time 的 Path（→ 就是本次 exe 报错的原因）
                · COM 组件的 LocalServer32 / InprocServer32 / ToolboxBitmap32
                · NI 自己目录下的 Path（NI-488.2 / MAX / DataSocket / License Manager…）
                · 服务 ImagePath
  二级·次要  = 卸载信息、SharedDLLs、App Paths、TypeLib 等，只列清单不修改
"""
import winreg as w
import os
from collections import Counter

OLD_NI = 'C:\\National Instruments\\'
OLD_NI_BARE = 'C:\\National Instruments'
OLD_DESKTOP = 'C:\\Users\\15418\\OneDrive\\Desktop\\此电脑\\'
OLD_DESKTOP_BARE = 'C:\\Users\\15418\\OneDrive\\Desktop\\此电脑'
NEW = 'C:\\Program Files (x86)\\National Instruments\\'

BASE = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\B1备份'
os.makedirs(BASE, exist_ok=True)

REG_SZ, REG_EXPAND_SZ, REG_MULTI_SZ = 1, 2, 7
hits = []


def classify(s):
    if s.startswith(OLD_NI) or s.rstrip('\\') == OLD_NI_BARE:
        return 'A'
    if s.startswith(OLD_DESKTOP) or s.rstrip('\\') == OLD_DESKTOP_BARE:
        return 'B'
    return None


COM_VALUES = ('localserver32', 'inprocserver32', 'toolboxbitmap32', 'inprochandler32')


def is_critical(h):
    sub = h['subkey'].lower()
    val = h['value'].lower()
    # ① LabVIEW 运行引擎（本次 exe 起不来的直接原因）
    if 'labview run-time' in sub:
        return True
    # ② COM 组件注册
    if 'clsid' in sub and val in COM_VALUES:
        return True
    # ③ NI 自己目录下的配置
    if sub.startswith('software\\national instruments') or sub.startswith('software\\wow6432node\\national instruments'):
        return True
    if 'national instruments' in sub and val in ('path', 'imagepath', 'librarypath'):
        return True
    # ④ 服务
    if '\\services\\' in sub and val == 'imagepath':
        return True
    # ⑤ FLEXlm / License Manager
    if 'flexlm' in sub or 'license manager' in sub:
        return True
    return False


def walk(root, rootname, path, depth=0):
    if depth > 10:
        return
    try:
        k = w.OpenKey(root, path)
    except OSError:
        return
    try:
        n_sub, n_val, _ = w.QueryInfoKey(k)
    except OSError:
        return
    for i in range(n_val):
        try:
            nm, val, typ = w.EnumValue(k, i)
        except OSError:
            continue
        items = val if isinstance(val, list) else [val]
        for it in items:
            s = str(it)
            c = classify(s)
            if c:
                hits.append(dict(root=rootname, subkey=path, value=nm, typ=typ, old=s, cls=c))
    for i in range(n_sub):
        try:
            sub = w.EnumKey(k, i)
        except OSError:
            continue
        walk(root, rootname, path + '\\' + sub, depth + 1)


for root, rn in [(w.HKEY_LOCAL_MACHINE, 'HKLM'), (w.HKEY_CURRENT_USER, 'HKCU')]:
    for st in [r'SOFTWARE', r'SYSTEM\CurrentControlSet\Services', r'SYSTEM\CurrentControlSet\Control']:
        walk(root, rn, st)

crit = [h for h in hits if is_critical(h)]
minor = [h for h in hits if not is_critical(h)]

print('=' * 98)
print('分级结果')
print('=' * 98)
print('  命中总数        : %d' % len(hits))
print('    一级·关键     : %d   ← 只修这些' % len(crit))
print('    二级·次要     : %d   （卸载信息/SharedDLLs/App Paths/TypeLib，不动）' % len(minor))
print()
print('  二级里占比最大的键（确认确实无害）:')
c2 = Counter()
for h in minor:
    parts = h['subkey'].split('\\')
    c2['\\'.join(parts[:5])] += 1
for k, n in c2.most_common(8):
    print('    %-70s %d' % (k[:70], n))
print()

print('=' * 98)
print('★ 一级·关键项明细（将写入修复文件）')
print('=' * 98)
for h in crit:
    print('  [%s] %s' % (h['cls'], h['subkey']))
    print('        %s = %s' % (h['value'], h['old'][:104]))


def esc(v):
    return v.replace('\\', '\\\\').replace('"', '\\"')


def new_of(s):
    n = s.replace(OLD_NI, NEW).replace(OLD_DESKTOP, NEW)
    if n == s:
        n = s.rstrip('\\').replace(OLD_NI_BARE, NEW.rstrip('\\')).replace(
            OLD_DESKTOP_BARE, NEW.rstrip('\\'))
    return n


fix = ['Windows Registry Editor Version 5.00', '']
n_fix = 0
skip_multi = 0
for h in crit:
    if h['typ'] == REG_MULTI_SZ:
        skip_multi += 1
        continue
    nv = new_of(h['old'])
    if nv == h['old']:
        continue
    n_fix += 1
    fix.append('[%s\\%s]' % (h['root'], h['subkey']))
    fix.append('"%s"="%s"' % (h['value'], esc(nv)))
    fix.append('')
fix_path = os.path.join(BASE, 'fix_stale_ni_paths.reg')
with open(fix_path, 'w', encoding='utf-16') as f:
    f.write('\r\n'.join(fix))

rb = ['Windows Registry Editor Version 5.00', '']
for h in crit:
    if h['typ'] == REG_MULTI_SZ:
        continue
    rb.append('[%s\\%s]' % (h['root'], h['subkey']))
    rb.append('"%s"="%s"' % (h['value'], esc(h['old'])))
    rb.append('')
rb_path = os.path.join(BASE, 'rollback_stale_ni_paths.reg')
with open(rb_path, 'w', encoding='utf-16') as f:
    f.write('\r\n'.join(rb))

# 次要项清单（供参考，不改）
lst = os.path.join(BASE, '次要断链项清单.txt')
with open(lst, 'w', encoding='utf-8') as f:
    f.write('# 二级·次要断链项（不影响运行，未修改）\n')
    f.write('# 如需清理，可参考本清单逐项处理\n')
    f.write('# 替换规则: %s -> %s\n\n' % (OLD_NI, NEW))
    for h in minor:
        f.write('[%s\\%s]\n    %s = %s\n' % (h['root'], h['subkey'], h['value'], h['old']))

print()
print('=' * 98)
print('生成文件')
print('=' * 98)
print('  修复(导入这个): %s   %d 项' % (fix_path, n_fix))
print('  回滚:           %s' % rb_path)
print('  次要清单:       %s   %d 项' % (lst, len(minor)))
if skip_multi:
    print('  ⚠ MULTI_SZ 跳过 %d 项' % skip_multi)
print()
print('  替换:')
print('    %s  →  %s' % (OLD_NI, NEW))
print('    %s  →  %s' % (OLD_DESKTOP, NEW))
print()
print('=' * 98)
print('关键文件核对（应全部 ✓）')
print('=' * 98)
for f in [r'C:\Program Files (x86)\National Instruments\Shared\LabVIEW Run-Time\2011\lvrt.dll',
          r'C:\Program Files (x86)\National Instruments\Shared\LabVIEW Run-Time\2010\lvrt.dll',
          r'C:\Program Files (x86)\National Instruments\Shared\LabVIEW Run-Time\2009\lvrt.dll',
          r'C:\Program Files (x86)\National Instruments\NI-488.2\Bin\gpib-32.dll']:
    print('  %s  %s' % ('✓' if os.path.exists(f) else '✗ 缺', f))
