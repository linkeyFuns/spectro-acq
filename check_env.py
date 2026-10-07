# -*- coding: utf-8 -*-
"""重组工作环境体检：LabVIEW + NI 驱动链 + VC 运行库"""
import os, winreg, glob

def hdr(t):
    print("\n" + "=" * 72); print(t); print("=" * 72)

def ls(p):
    try:
        return sorted(os.listdir(p))
    except Exception as e:
        return None

# ---------------- 1. LabVIEW 本体 ----------------
hdr("1. LabVIEW 安装情况")
for base in [r"C:\Program Files (x86)\National Instruments",
             r"C:\Program Files\National Instruments"]:
    print(f"\n[{base}]")
    items = ls(base)
    if items is None:
        print("   不存在")
        continue
    for it in items:
        full = os.path.join(base, it)
        if os.path.isdir(full) and "LabVIEW" in it:
            print(f"   ★ {it}")
            for sub in ls(full):
                if sub.lower() in ("labview.exe", "resource", "appbuilder", "project", "examples", "help"):
                    print(f"        - {sub}")
            # 找 LabVIEW.exe 版本
            exe = os.path.join(full, "LabVIEW.exe")
            if os.path.exists(exe):
                try:
                    import pefile
                    pe = pefile.PE(exe, fast_load=True)
                    arch = {0x14c: "32 位", 0x8664: "64 位"}.get(pe.FILE_HEADER.Machine, hex(pe.FILE_HEADER.Machine))
                    print(f"        LabVIEW.exe: {arch}, {os.path.getsize(exe):,} 字节")
                except Exception as e:
                    print("        版本读取失败:", e)
        else:
            print(f"     {it}")

# ---------------- 2. 注册表 LabVIEW ----------------
hdr("2. 注册表 LabVIEW 版本记录")
for root, path, tag in [
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\National Instruments\LabVIEW", "HKLM\\WOW6432Node"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\National Instruments\LabVIEW", "HKLM"),
    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\National Instruments\LabVIEW", "HKCU"),
]:
    try:
        with winreg.OpenKey(root, path) as k:
            subs = [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
            print(f"  {tag}: {subs}")
            for s in subs:
                try:
                    with winreg.OpenKey(k, s) as kk:
                        vals = {}
                        for i in range(winreg.QueryInfoKey(kk)[1]):
                            n, v, _ = winreg.EnumValue(kk, i)
                            if n in ("Path", "Version", "Executable", "Company", "ProductName"):
                                vals[n] = v
                        if vals:
                            print(f"      {s}: {vals}")
                except Exception:
                    pass
    except FileNotFoundError:
        print(f"  {tag}: 无")
    except Exception as e:
        print(f"  {tag}: {e}")

# ---------------- 3. NI 驱动链 ----------------
hdr("3. NI 驱动（VISA / GPIB）")
checks = {
    "NI-VISA (x86)": r"C:\Program Files (x86)\IVI Foundation\VISA",
    "NI-VISA 目录": r"C:\Program Files (x86)\National Instruments\NI-VISA",
    "NI-488.2 目录": r"C:\Program Files (x86)\National Instruments\NI-488.2",
    "Shared Components": r"C:\Program Files (x86)\National Instruments\Shared",
}
for k, p in checks.items():
    items = ls(p)
    print(f"  {k}: {'有 -> ' + str(items[:6]) if items else '无'}")
# 关键 dll
for d in ["visa32.dll", "gpib32.dll", "ni4882.dll", "ni488.dll"]:
    for loc in [r"C:\Windows\SysWOW64", r"C:\Windows\System32"]:
        f = os.path.join(loc, d)
        if os.path.exists(f):
            print(f"  dll 命中: {f}")
for root, path, tag in [
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\National Instruments\NI-VISA", "NI-VISA"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\National Instruments\NI-488.2", "NI-488.2"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\National Instruments\NI-VISA", "NI-VISA(x64)"),
]:
    try:
        with winreg.OpenKey(root, path) as k:
            subs = [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
            print(f"  注册表 {tag}: {subs[:8]}")
    except FileNotFoundError:
        print(f"  注册表 {tag}: 无")
    except Exception as e:
        print(f"  注册表 {tag}: {e}")

# ---------------- 4. MCC DAQ ----------------
hdr("4. MCC DAQ（HiPIMS 触发板卡）")
found = False
for p in [r"C:\Program Files (x86)\Measurement Computing",
          r"C:\Program Files\Measurement Computing",
          r"C:\Program Files (x86)\MCC",
          r"C:\Program Files (x86)\National Instruments\MCC"]:
    items = ls(p)
    if items:
        print(f"  {p} -> {items[:8]}"); found = True
if not found:
    print("  未发现 MCC 相关目录")
for d in ["cbw32.dll", "mcculw.dll", "cbw64.dll", "daqx64.dll"]:
    for loc in [r"C:\Windows\SysWOW64", r"C:\Windows\System32"]:
        f = os.path.join(loc, d)
        if os.path.exists(f):
            print(f"  dll 命中: {f}"); found = True
try:
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Measurement Computing") as k:
        print("  注册表 Measurement Computing:", [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])])
except Exception:
    print("  注册表 Measurement Computing: 无")

# ---------------- 5. VC++ 2010 x86（Andor dll 依赖） ----------------
hdr("5. VC++ 运行库（Andor dll 依赖 MSVCP100/MSVCR100）")
for d in ["msvcr100.dll", "msvcp100.dll"]:
    hit = False
    for loc in [r"C:\Windows\SysWOW64", r"C:\Windows\System32", r"C:\Windows\winsxs"]:
        if loc.endswith("winsxs"):
            g = glob.glob(os.path.join(loc, "*msvc?100*", d))
            if g:
                print(f"  {d}: {g[0]}"); hit = True
        else:
            f = os.path.join(loc, d)
            if os.path.exists(f):
                print(f"  {d}: {f}"); hit = True
    if not hit:
        print(f"  {d}: ✗ 未找到")
# 已安装程序里找 VC++ 2010
print("\n  已安装程序中的 VC++ 2010：")
try:
    for hive, key in [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")]:
        with winreg.OpenKey(hive, key) as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                try:
                    sub = winreg.EnumKey(k, i)
                    with winreg.OpenKey(k, sub) as kk:
                        n, _ = winreg.QueryValueEx(kk, "DisplayName")
                        if "2010" in n and ("Visual C++" in n or "Redistributable" in n):
                            print(f"     {n}")
                except Exception:
                    pass
except Exception as e:
    print("     读取失败:", e)

# ---------------- 6. Application Builder（打包 exe 必需） ----------------
hdr("6. Application Builder（生成 exe 必需）")
hits = []
for base in [r"C:\Program Files (x86)\National Instruments", r"C:\Program Files\National Instruments"]:
    if not os.path.isdir(base):
        continue
    for it in os.listdir(base):
        full = os.path.join(base, it)
        if os.path.isdir(full) and "LabVIEW" in it:
            for pat in ["*AppBuilder*", "*App Builder*"]:
                hits += glob.glob(os.path.join(full, pat))
                hits += glob.glob(os.path.join(full, "resource", pat))
            # 常见：LabVIEW 20xx\resource\AppBuilder 或 通过 VI 包管理器
print("  命中:", hits if hits else "未直接找到 AppBuilder 目录（可能作为 VI Package 安装）")
