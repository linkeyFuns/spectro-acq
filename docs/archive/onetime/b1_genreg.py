# -*- coding: utf-8 -*-
"""
B1 · 生成施工文件
  apply_b1.reg        —— 导入即完成 16 项注册表改写（不含 WinSock）
  move_ni.bat         —— 纯 ASCII，搬目录（robocopy）
  del_desktop_leftover.py —— 删桌面残骸（含中文路径，故用 Python 而非 bat）
同时做替换前校验：确认每条都真的发生了替换。
"""
import json
import os

OUT = os.path.dirname(os.path.abspath(__file__))
BAK = os.path.join(OUT, 'B1备份')

OLD = 'C:\\Users\\15418\\OneDrive\\Desktop\\此电脑\\'
OLD_DESKTOP = 'C:\\Users\\15418\\OneDrive\\Desktop\\'
NEW_NI = 'C:\\Program Files (x86)\\National Instruments\\'
NEW_LV = 'C:\\LabVIEW2011\\'

with open(os.path.join(BAK, 'registry_backup.json'), encoding='utf-8') as f:
    backup = json.load(f)

print('=' * 78)
print(' B1 · 生成 apply_b1.reg（逐项校验替换）')
print('=' * 78)

lines = ['Windows Registry Editor Version 5.00', '']
report = []
for rec in backup:
    if rec['kind'] == 'winsock-BACKUP-ONLY':
        continue
    if not rec.get('ok'):
        report.append((rec['value'][:34], 'SKIP 备份失败', ''))
        continue
    old = str(rec['data'])

    if rec['kind'] == 'labview':
        # LabVIEW 安装路径 → C:\LabVIEW2011\（与 LabVIEW\11.0 子键一致）
        new = NEW_LV
        note = 'LabVIEW 安装路径'
    else:
        if OLD not in old:
            report.append((rec['value'][:34], '★ 未匹配 OLD 前缀', old[:60]))
            continue
        new = old.replace(OLD, NEW_NI)
        note = 'NI 组件路径'

    report.append((rec['value'][:34], 'OK', new[:78]))

    key = 'HKEY_LOCAL_MACHINE\\' + rec['subkey']
    lines.append('[%s]' % key)
    # .reg 字符串值转义：反斜杠 → \\ ，双引号 → \"（值内含引号的项必须转义，否则 regedit 会跳过整条）
    s = new.replace('\\', '\\\\').replace('"', '\\"')
    lines.append('"%s"="%s"' % (rec['value'], s))
    lines.append('')

print('%-36s %-22s %s' % ('值名', '结果', '新值'))
print('-' * 78)
for nm, st, nv in report:
    print('%-36s %-22s %s' % (nm, st, nv))

reg_path = os.path.join(BAK, 'apply_b1.reg')
with open(reg_path, 'w', encoding='utf-16', newline='') as f:   # utf-16 会写 BOM(FFFE)
    f.write('\r\n'.join(lines))
n_ok = sum(1 for _, st, _ in report if st == 'OK')
print()
print('  → 已生成 %s （%d 项生效）' % (reg_path, n_ok))
if any(st != 'OK' for _, st, _ in report):
    print('  ⚠️ 有项未通过校验，请先处理再导入')

# ---- move_ni.bat（纯 ASCII，避免 cmd 代码页问题） ----
bat = '\r\n'.join([
    '@echo off',
    'setlocal',
    'echo ==================================================',
    'echo  B1 Step 2 : Move NI components to standard path',
    'echo ==================================================',
    'echo.',
    'net session >nul 2>&1',
    'if errorlevel 1 (',
    '  echo [ERROR] Please run as Administrator.',
    '  pause & exit /b 1',
    ')',
    'if not exist "C:\\National Instruments" (',
    '  echo [ERROR] Source not found: C:\\National Instruments',
    '  pause & exit /b 1',
    ')',
    'echo Source file count (before):',
    'dir /s /b "C:\\National Instruments" | find /c /v ""',
    'echo.',
    'echo Moving ...',
    'robocopy "C:\\National Instruments" "C:\\Program Files (x86)\\National Instruments" /E /COPYALL /MOVE /R:1 /W:1 /NFL /NDL /NP',
    'echo.',
    'echo robocopy exit code: %ERRORLEVEL%   (0-7 = success)',
    'echo.',
    'echo Target file count (after):',
    'dir /s /b "C:\\Program Files (x86)\\National Instruments" | find /c /v ""',
    'echo.',
    'echo If the two counts match, import apply_b1.reg next.',
    'pause',
])
with open(os.path.join(BAK, 'move_ni.bat'), 'w', encoding='ascii', newline='') as f:
    f.write(bat)

# ---- 删桌面残骸的 Python 脚本 ----
py = '''# -*- coding: utf-8 -*-
"""B1 第 4 步：删除桌面残骸（先备份到工作区，再删）"""
import os, shutil, sys
SRC = r'C:\\Users\\15418\\OneDrive\\Desktop\\此电脑'
BAKDIR = r'C:\\Users\\15418\\WorkBuddy\\2026-09-09-10-02-24\\B1备份\\desktop_leftover'
if not os.path.isdir(SRC):
    print('目录不存在，无需删除:', SRC); sys.exit(0)
# 1) 先备份
os.makedirs(BAKDIR, exist_ok=True)
n = 0
for dp, dn, fn in os.walk(SRC):
    rel = os.path.relpath(dp, SRC)
    dst = os.path.join(BAKDIR, rel) if rel != '.' else BAKDIR
    os.makedirs(dst, exist_ok=True)
    for f in fn:
        shutil.copy2(os.path.join(dp, f), os.path.join(dst, f)); n += 1
print('已备份 %d 个文件到 %s' % (n, BAKDIR))
ans = input('确认删除 %s ？(y/N) ' % SRC)
if ans.strip().lower() != 'y':
    print('已取消'); sys.exit(0)
# 2) 自底向上删除
for dp, dn, fn in os.walk(SRC, topdown=False):
    for f in fn: os.remove(os.path.join(dp, f))
    for d in dn: os.rmdir(os.path.join(dp, d))
os.rmdir(SRC)
print('已删除:', SRC)
'''
with open(os.path.join(BAK, 'del_desktop_leftover.py'), 'w', encoding='utf-8') as f:
    f.write(py)

print()
print('=' * 78)
print(' 已生成 3 个施工文件（都在 B1备份\\ 下）：')
print('   apply_b1.reg              —— 右键"合并"或 reg import（需管理员）')
print('   move_ni.bat               —— 右键"以管理员身份运行"')
print('   del_desktop_leftover.py   —— 最后一步，会先备份再删')
print('=' * 78)
