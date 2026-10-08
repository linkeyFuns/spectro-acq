# -*- coding: utf-8 -*-
"""检查：① LabVIEW 运行时(RTE) ② 原 exe 依赖 ③ 工程所需插件/驱动"""
import os, glob, winreg
import pefile

W = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24"
LV = r"C:\LabVIEW2011"
APP_NEW = os.path.join(W, r"LAB_src\LAB\寿命测量应用程序新\应用程序.exe")
APP_OLD = os.path.join(W, r"寿命测量_pkg\寿命测量\寿命测量.exe")

def hdr(t):
    print("\n" + "=" * 74); print(t); print("=" * 74)

# ---------- 1. LabVIEW 运行时 ----------
hdr("1. LabVIEW 运行时（RTE / lvrt.dll）")
for pat in [os.path.join(LV, "lvrt.dll"), os.path.join(LV, "resource", "lvrt.dll")]:
    print(f"  {pat}: {'✓ 存在' if os.path.exists(pat) else '✗ 无'}")

# 搜 LabVIEW 目录里的运行时 dll
print("\n  LabVIEW 目录内含 'lvrt' 的文件：")
hits = []
for root, dirs, fs in os.walk(LV):
    for f in fs:
        if "lvrt" in f.lower():
            hits.append(os.path.join(root, f))
for h in hits[:8]:
    print("   ", h)
if not hits:
    print("    （无）")

print("\n  Shared 目录（RTE 标准安装位置）：")
for base in [r"C:\Program Files\National Instruments\Shared",
             r"C:\Program Files (x86)\National Instruments\Shared"]:
    items = None
    try:
        items = sorted(os.listdir(base))
    except Exception:
        pass
    print(f"   {base}: {items if items else '不存在'}")

print("\n  注册表 RTE 记录：")
for root_, path, tag in [
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\National Instruments\LabVIEW Run-Time", "LabVIEW Run-Time"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\National Instruments\LabVIEW Run-Time", "LabVIEW Run-Time(x64)"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\National Instruments\Shared", "Shared"),
]:
    try:
        with winreg.OpenKey(root_, path) as k:
            subs = [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
            print(f"   {tag}: {subs}")
    except FileNotFoundError:
        print(f"   {tag}: 无")
    except Exception as e:
        print(f"   {tag}: {e}")

# ---------- 2. 原 exe 的依赖 ----------
hdr("2. 原程序 exe 的依赖")
for p in [APP_NEW, APP_OLD]:
    if not os.path.exists(p):
        print(f"  {p}: 文件不存在"); continue
    print(f"\n  【{os.path.basename(p)}】 {os.path.getsize(p):,} 字节  路径: {p}")
    try:
        pe = pefile.PE(p)
        imp = sorted(e.dll.decode() for e in pe.DIRECTORY_ENTRY_IMPORT)
        print(f"    导入表（{len(imp)}）: {', '.join(imp)}")
        # 延迟导入
        try:
            di = sorted(e.dll.decode() for e in pe.DIRECTORY_ENTRY_DELAY_IMPORT)
            print(f"    延迟导入（{len(di)}）: {', '.join(di)}")
        except AttributeError:
            print("    延迟导入: 无")
        # 资源里找 LabVIEW 相关
        raw = open(p, "rb").read()
        for kw in [b"lvrt.dll", b"LVRT", b"LabVIEW Run-Time", b"lvanlys"]:
            idx = raw.find(kw)
            print(f"    含 {kw.decode()}: {'@0x%x' % idx if idx >= 0 else '否'}")
    except Exception as e:
        print("    解析失败:", e)

# ---------- 3. 关键组件在位检查 ----------
hdr("3. 编译/运行所需关键组件（本机现状）")
checks = [
    ("LabVIEW 开发环境", os.path.join(LV, "LabVIEW.exe")),
    ("Application Builder", os.path.join(LV, "vi.lib", "AppBuilder")),
    ("分析库 lvanlys.dll", os.path.join(LV, "resource", "lvanlys.dll")),
    ("VISA VI 库（编译用）", os.path.join(LV, "vi.lib", "Instr", "_visa.llb")),
    ("3D Picture Control", os.path.join(LV, "vi.lib", "Math Plots")),
    ("VC++2010 x86 msvcr100", r"C:\Windows\SysWOW64\msvcr100.dll"),
    ("VC++2010 x86 msvcp100", r"C:\Windows\SysWOW64\msvcp100.dll"),
    ("NI-VISA visa32.dll", r"C:\Windows\SysWOW64\visa32.dll"),
    ("NI-488.2 gpib32.dll", r"C:\Windows\SysWOW64\gpib32.dll"),
    ("MCC cbw32.dll", r"C:\Windows\SysWOW64\cbw32.dll"),
    ("Andor atshamrock.dll", os.path.join(W, r"LAB_src\LAB\寿命测量应用程序新\data\atshamrock.dll")),
    ("Andor ShamrockCIF.dll", os.path.join(W, r"LAB_src\LAB\寿命测量应用程序新\data\ShamrockCIF.dll")),
    ("原程序自带 lvanlys.dll", os.path.join(W, r"LAB_src\LAB\寿命测量应用程序新\data\lvanlys.dll")),
]
for name, p in checks:
    ok = os.path.exists(p)
    print(f"  {'✓' if ok else '✗'} {name:28s} {p if not ok else ''}")

# ---------- 4. .NET / 其它运行库 ----------
hdr("4. 其它运行库")
for d in ["msvcr120.dll", "vcruntime140.dll", "mscoree.dll"]:
    for loc in [r"C:\Windows\SysWOW64", r"C:\Windows\System32"]:
        f = os.path.join(loc, d)
        if os.path.exists(f):
            print(f"  ✓ {f}")
            break
    else:
        print(f"  ✗ {d} 未找到")
