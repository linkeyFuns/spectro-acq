# -*- coding: utf-8 -*-
"""
B1 规范化 · 第 0 步备份
  1) 导出所有将被修改的注册表项（原值 + 类型）到 JSON
  2) 生成可一键回滚的 .reg 文件（UTF-16LE，regedit 标准）
  3) 记录 C:\\National Instruments 的文件清单（数量 + 体积 + 顶层目录）
只读操作，不修改任何东西。
"""
import json
import os
import winreg as w

OLD_PREFIX = r'C:\Users\15418\OneDrive\Desktop\此电脑'
NEW_PREFIX = r'C:\Program Files (x86)\National Instruments'
OUT = os.path.dirname(os.path.abspath(__file__))
BAK = os.path.join(OUT, 'B1备份')
os.makedirs(BAK, exist_ok=True)

# ---- 待修改项清单：(hive, 子键路径, 值名) ----
SERVICES = ['mxssvr', 'NIApplicationWebServer', 'NIDomainService', 'NILM License Manager',
            'nimDNSResponder', 'NINetworkDiscovery', 'niSvcLoc', 'NITaggerService']
EVENTLOG = ['NI Configuration Manager', 'NI Portable Configuration', 'niZeroconfService']
FW_GUIDS = ['{CD4A55A3-AC69-4910-B11D-11764353D2A1}', '{E9F3CA92-CAD3-46F6-BDA4-C9D733553497}',
            '{C69F21DD-182D-4010-85EE-914B16648CDD}', '{FB79AEA1-7879-40F8-9CE2-B5A785AA5280}']
WINSOCK = r'SYSTEM\CurrentControlSet\Services\WinSock2\Parameters\NameSpace_Catalog5\Catalog_Entries\000000000006'

HKLM = w.HKEY_LOCAL_MACHINE
targets = []
for s in SERVICES:
    targets.append((HKLM, r'SYSTEM\CurrentControlSet\Services' + '\\' + s, 'ImagePath', 'service'))
for e in EVENTLOG:
    targets.append((HKLM, r'SYSTEM\CurrentControlSet\Services\EventLog\Application' + '\\' + e,
                    'EventMessageFile', 'eventlog'))
for g in FW_GUIDS:
    targets.append((HKLM, r'SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules',
                    g, 'firewall'))
targets.append((HKLM, r'SOFTWARE\WOW6432Node\National Instruments\LabVIEW\CurrentVersion',
                'Path', 'labview'))
# WinSock 只备份不改（按用户决定跳过）
targets.append((HKLM, WINSOCK, 'LibraryPath', 'winsock-BACKUP-ONLY'))

TYPE_NAME = {1: 'REG_SZ', 2: 'REG_EXPAND_SZ', 3: 'REG_BINARY', 4: 'REG_DWORD',
             7: 'REG_MULTI_SZ', 0: 'REG_NONE'}

backup = []
print('=' * 74)
print(' B1 第 0 步 · 注册表备份')
print('=' * 74)
for hive, sub, val, kind in targets:
    rec = {'kind': kind, 'hive': 'HKLM', 'subkey': sub, 'value': val}
    try:
        k = w.OpenKey(hive, sub)
        try:
            data, typ = w.QueryValueEx(k, val)
            rec['type'] = TYPE_NAME.get(typ, str(typ))
            rec['type_num'] = typ
            rec['data'] = data if isinstance(data, (str, int)) else repr(data)
            rec['ok'] = True
        except OSError as e:
            rec['ok'] = False
            rec['err'] = '取值失败 %r' % e
        w.CloseKey(k)
    except OSError as e:
        rec['ok'] = False
        rec['err'] = '开键失败 %r' % e
    backup.append(rec)
    mark = '✓' if rec.get('ok') else '✗'
    print('  %s [%-9s] %-30s %s' % (mark, kind, val[:30], str(rec.get('data', rec.get('err')))[:70]))

with open(os.path.join(BAK, 'registry_backup.json'), 'w', encoding='utf-8') as f:
    json.dump(backup, f, ensure_ascii=False, indent=2, default=str)
print('\n  → 已存 B1备份\\registry_backup.json')

# ---- 生成可回滚 .reg（只含 16 个待改项，不含 WinSock） ----
lines = ['Windows Registry Editor Version 5.00', '']
for rec in backup:
    if rec['kind'] == 'winsock-BACKUP-ONLY' or not rec.get('ok'):
        continue
    key = 'HKEY_LOCAL_MACHINE\\' + rec['subkey']
    val = rec['value']
    lines.append('[%s]' % key)
    if rec['type'] == 'REG_EXPAND_SZ':
        lines.append('"%s"=hex(2):' % val)
        # REG_EXPAND_SZ 在 .reg 里以 hex(2) 表示，字节序为 UTF-16LE + 结尾 00 00
        b = (str(rec['data']) + '\x00').encode('utf-16-le')
        lines[-1] += ','.join('%02x' % x for x in b)
    else:
        s = str(rec['data']).replace('\\', '\\\\')
        lines.append('"%s"="%s"' % (val, s))
    lines.append('')

reg_path = os.path.join(BAK, 'rollback_b1.reg')
with open(reg_path, 'w', encoding='utf-16', newline='') as f:   # utf-16 会写 BOM(FFFE)
    f.write('\r\n'.join(lines))
print('  → 已生成可回滚 B1备份\\rollback_b1.reg（%d 项）' % sum(1 for r in backup if r.get('ok') and r['kind'] != 'winsock-BACKUP-ONLY'))

# ---- 目录清单 ----
print()
print('=' * 74)
print(' 目录清单（迁移前）')
print('=' * 74)
src = r'C:\National Instruments'
cnt = 0
size = 0
tops = []
for dp, dn, fn in os.walk(src):
    if dp == src:
        tops = sorted(dn)
    for f in fn:
        try:
            size += os.path.getsize(os.path.join(dp, f)); cnt += 1
        except OSError:
            pass
manifest = {'source': src, 'files': cnt, 'bytes': size,
            'gb': round(size / 1024**3, 3), 'top_dirs': tops}
with open(os.path.join(BAK, 'manifest_before.json'), 'w', encoding='utf-8') as f:
    json.dump(manifest, f, ensure_ascii=False, indent=2)
print('  源目录     : %s' % src)
print('  文件总数   : %d' % cnt)
print('  总体积     : %.3f GB' % (size / 1024**3))
print('  顶层目录   : %s' % ', '.join(tops))
print('  → 已存 B1备份\\manifest_before.json')
print()
print('=' * 74)
print(' 第 0 步完成。接下来由你执行：搬目录（第 2 步）→ 导入 .reg（第 3 步）')
print('=' * 74)
