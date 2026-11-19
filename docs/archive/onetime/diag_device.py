# -*- coding: utf-8 -*-
"""诊断：光谱仪为什么没被检测到"""
import winreg as w, os

def q(root, path, val=None):
    try:
        k = w.OpenKey(root, path)
        return w.QueryValueEx(k, val)[0] if val else True
    except OSError as e:
        return f'(无: err={e.errno})'

print('=== 1. 内存完整性(HVCI) —— 9-17 那次就是它挡了 FTDI 老驱动 ===')
print('   HVCI Enabled =',
      q(w.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity', 'Enabled'),
      '   (1 = 开着 → 2012 年的 FTDI 驱动会被拦)')
print('   VBS 启用 =',
      q(w.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\DeviceGuard', 'EnableVirtualizationBasedSecurity'))

print()
print('=== 2. USB 设备树里有没有这台光谱仪 (VID_0403 = FTDI) ===')
try:
    k = w.OpenKey(w.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Enum\USB')
    n = w.QueryInfoKey(k)[0]
    subs = [w.EnumKey(k, i) for i in range(n)]
    hits = sorted(s for s in subs if s.upper().startswith('VID_0403'))
    print('   VID_0403 相关键:', hits if hits else '★ 一个都没有 → 设备没被系统枚举到（没插好/没通电/USB口故障）')
    for h in hits:
        kk = w.OpenKey(k, h)
        inst = [w.EnumKey(kk, i) for i in range(w.QueryInfoKey(kk)[0])]
        print(f'     {h}')
        for it in inst:
            try:
                k3 = w.OpenKey(kk, it)
                cf = w.QueryValueEx(k3, 'ConfigFlags')[0]
                desc = ''
                try:
                    desc = w.QueryValueEx(k3, 'DeviceDesc')[0]
                except OSError:
                    pass
                print(f'       实例={it}   ConfigFlags={cf}   DeviceDesc={desc}')
            except OSError as e:
                print(f'       实例={it}   (读不到: {e})')
except OSError as e:
    print('   打不开 Enum 下的 USB 键:', e)

print()
print('=== 3. FTDI 驱动服务状态 ===')
print('   FTDIBUS Start =', q(w.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Services\FTDIBUS', 'Start'), '(3=按需)')
print('   FTDIBUS ImagePath =', q(w.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Services\FTDIBUS', 'ImagePath'))
print('   ftdibus.sys 在 drivers 目录 =', os.path.exists(r'C:\Windows\System32\drivers\ftdibus.sys'))
print('   ftd2xx/FTDIBUS 驱动库信息 =', q(w.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Services\FTDIBUS\Parameters', 'SymbolicName'))

print()
print('=== 4. 其他 USB 设备(看 USB 子系统是否正常枚举) ===')
try:
    k = w.OpenKey(w.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Enum\USB')
    n = w.QueryInfoKey(k)[0]
    subs = sorted(w.EnumKey(k, i) for i in range(n))
    print(f'   Enum 下 USB 设备类型总数 = {len(subs)}')
    for s in subs[:12]:
        print('     ', s)
except OSError as e:
    print('   读不到:', e)
