# -*- coding: utf-8 -*-
"""核查 nicont.dll 注册与实际文件位置。"""
import os, winreg as w
from winreg import HKEY_LOCAL_MACHINE as HKLM

BS = chr(92)

print('=== 1. nicont.dll 实际位置 ===')
cands = [
    r'C:\National Instruments\Shared\nicont.dll',
    r'C:\Program Files\National Instruments\Shared\nicont.dll',
    r'C:\Program Files (x86)\National Instruments\Shared\nicont.dll',
    r'C:\Users\15418\OneDrive\Desktop\此电脑\Shared\nicont.dll',
]
for p in cands:
    print('  %-70s %s' % (p, 'OK' if os.path.isfile(p) else 'MISSING'))

print()
print('=== 2. 短路径 PROGRA~1 下的 NATION~1 解析到哪 ===')
for p in [r'C:\PROGRA~1\NATION~1',
          r'C:\PROGRA~1\NATION~1\Shared\nicont.dll',
          r'C:\PROGRA~2\NATION~1\Shared\nicont.dll']:
    print('  %-60s %s' % (p, 'OK' if os.path.exists(p) else 'MISSING'))

print()
print('=== 3. 两个 CLSID 视图里含 nicont 的项 ===')


def scan(path):
    try:
        k = w.OpenKey(HKLM, path)
    except OSError as e:
        print('  打不开 %s (err=%d)' % (path, e.errno))
        return
    found = []
    n = w.QueryInfoKey(k)[0]
    for i in range(n):
        sub = w.EnumKey(k, i)
        try:
            k2 = w.OpenKey(k, sub + BS + 'InprocServer32')
            v = w.QueryValueEx(k2, '')[0]
            if 'nicont' in v.lower() or '此电脑' in v:
                found.append((sub, v))
        except OSError:
            pass
    print('  [%s] 命中 %d' % (path, len(found)))
    for s, v in found:
        print('     %s -> %s' % (s[:44], v[:110]))


scan(r'SOFTWARE\Classes\CLSID')
scan(r'SOFTWARE\Classes\WOW6432Node\CLSID')

print()
print('=== 4. 关键 CLSID {7E985DEE...} 两个视图的完整内容 ===')
for p in [r'SOFTWARE\Classes\CLSID\{7E985DEE-3D20-11D2-A3EA-006008CA119A}\InprocServer32',
          r'SOFTWARE\Classes\WOW6432Node\CLSID\{7E985DEE-3D20-11D2-A3EA-006008CA119A}\InprocServer32']:
    try:
        k = w.OpenKey(HKLM, p)
        n = w.QueryInfoKey(k)[1]
        print('  ' + p)
        for i in range(n):
            nm, val, _ = w.EnumValue(k, i)
            print('      %-14s = %s' % (nm if nm else '(默认)', str(val)[:110]))
    except OSError as e:
        print('  %s  -> 打不开 (err=%d)' % (p, e.errno))

print()
print('=== 5. HKCU 里有 nicont / 此电脑 吗 ===')
try:
    k = w.OpenKey(w.HKEY_CURRENT_USER, r'SOFTWARE\Classes\CLSID')
    print('  HKCU Classes\\CLSID 存在，子键数 =', w.QueryInfoKey(k)[0])
except OSError:
    print('  HKCU Classes\\CLSID 不存在（说明注册全在 HKLM）')
