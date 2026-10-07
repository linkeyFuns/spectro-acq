# -*- coding: utf-8 -*-
"""寿命测量.exe / dll 二进制体检"""
import os, re, struct, datetime, sys
import pefile

BASE = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\寿命测量_pkg\寿命测量"
EXE = os.path.join(BASE, "寿命测量.exe")
DLLS = [os.path.join(BASE, "data", "atshamrock.dll"),
        os.path.join(BASE, "data", "ShamrockCIF.dll")]

def hdr(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)

def flags(val, mapping):
    return [n for b, n in mapping.items() if val & b]

# ---------------- 主程序 ----------------
hdr("1. 主程序 PE 基本信息")
pe = pefile.PE(EXE)
print("文件:", os.path.basename(EXE), f"({os.path.getsize(EXE):,} 字节)")
print("架构:", {0x14c: "32 位 (i386)", 0x8664: "64 位 (x64)"}.get(pe.FILE_HEADER.Machine, hex(pe.FILE_HEADER.Machine)))
ts = pe.FILE_HEADER.TimeDateStamp
print("编译时间戳:", datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S UTC"), f"(0x{ts:x})")
print("链接器版本:", f"{pe.OPTIONAL_HEADER.MajorLinkerVersion}.{pe.OPTIONAL_HEADER.MinorLinkerVersion}")
print("子系统:", {2: "GUI (窗口程序)", 3: "Console"}.get(pe.OPTIONAL_HEADER.Subsystem, pe.OPTIONAL_HEADER.Subsystem))
print("入口点:", hex(pe.OPTIONAL_HEADER.AddressOfEntryPoint))
print("映像基址:", hex(pe.OPTIONAL_HEADER.ImageBase))
print("OS 子系统版本要求:", f"{pe.OPTIONAL_HEADER.MajorOperatingSystemVersion}.{pe.OPTIONAL_HEADER.MinorOperatingSystemVersion}")

DC = pe.OPTIONAL_HEADER.DllCharacteristics
dc_map = {
    0x0040: "DYNAMIC_BASE (ASLR 地址随机化)",
    0x0080: "FORCE_INTEGRITY",
    0x0100: "NX_COMPAT (DEP 数据执行保护)",
    0x0400: "NO_SEH (禁用结构化异常)",
    0x1000: "APPCONTAINER",
    0x0020: "HIGH_ENTROPY_VA",
    0x0080: "FORCE_INTEGRITY",
}
print("DllCharacteristics:", hex(DC))
for f in flags(DC, dc_map):
    print("   ✓", f)
for b, n in dc_map.items():
    if not (DC & b) and b in (0x40, 0x100, 0x400):
        print("   ✗ 缺失:", n)

# ---------------- 版本资源 ----------------
hdr("2. 版本资源 (VS_VERSION_INFO)")
try:
    for fi in pe.FileInfo:
        for entry in fi:
            if entry.Key == b"StringFileInfo":
                for st in entry.StringTable:
                    for k, v in st.entries.items():
                        try:
                            print(f"   {k.decode()}: {v.decode('utf-8','ignore')}")
                        except Exception:
                            pass
            elif entry.Key == b"VarFileInfo":
                for v in entry.Var:
                    for k, val in v.entry.items():
                        print(f"   {k.decode()}: {val}")
except Exception as e:
    print("   读取失败:", e)

# ---------------- Manifest ----------------
hdr("3. 应用程序清单 (Manifest) —— 决定 Win8/Win10 兼容与 DPI 行为")
manifest = None
try:
    for res in pe.DIRECTORY_ENTRY_RESOURCE.entries:
        if res.id == pefile.RESOURCE_TYPE["RT_MANIFEST"]:
            for e in res.directory.entries:
                off = e.directory.entries[0].data.struct.Offset
                size = e.directory.entries[0].data.struct.Size
                manifest = pe.get_data(off, size).decode("utf-8", "ignore")
                break
except Exception as e:
    print("   资源解析异常:", e)

if not manifest:
    print("   ✗ 未找到内嵌 Manifest —— Windows 会按『旧程序』处理，")
    print("     Win8/10 上可能触发兼容性助手、高 DPI 缩放异常。")
else:
    print("   找到 Manifest，长度", len(manifest), "字节")
    os.makedirs(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\audit", exist_ok=True)
    with open(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\audit\manifest.xml", "w", encoding="utf-8") as f:
        f.write(manifest)
    os_guides = {
        "e2011457-1546-43c5-a5fe-008deee3d3f0": "Windows Vista",
        "35138b9a-5d96-4fbd-8e2d-a2440225f93a": "Windows 7",
        "4a2f28e3-53b9-4441-ba9c-d69d4a4a6e38": "Windows 8",
        "1f676c76-80e1-4239-95bb-83d0f6d0da78": "Windows 8.1",
        "8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a": "Windows 10/11",
    }
    found = re.findall(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", manifest)
    print("   声明支持的 OS:")
    if found:
        for g in found:
            print("      -", os_guides.get(g.lower(), g))
    else:
        print("      ✗ 未声明任何 supportedOS（无 Win8/8.1/10 GUID）")
    for kw in ["dpiAware", "dpiAwareness", "requestedExecutionLevel", "activeCodePage", "longPathAware"]:
        m = re.search(rf"<{kw}[^>]*/?>", manifest)
        if m:
            print(f"   {kw}: {m.group(0)}")
        else:
            print(f"   {kw}: ✗ 未声明")

# ---------------- 导入表 ----------------
hdr("4. 依赖的 DLL (导入表)")
try:
    deps = []
    for e in pe.DIRECTORY_ENTRY_IMPORT:
        deps.append(e.dll.decode())
    for d in sorted(deps):
        print("   -", d)
except Exception as e:
    print("   无导入表或解析失败:", e)

# ---------------- 签名 ----------------
hdr("5. 数字签名")
try:
    sec = pe.OPTIONAL_HEADER.DATA_DIRECTORY[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"]]
    if sec.VirtualAddress and sec.Size:
        print(f"   有 Authenticode 签名块 (偏移 {sec.VirtualAddress}, {sec.Size} 字节)")
    else:
        print("   ✗ 无数字签名 —— 企业环境可能被 SmartScreen / 杀软拦截")
except Exception as e:
    print("   检查失败:", e)

# ---------------- DLL 依赖 ----------------
hdr("6. 两个 Andor DLL 的依赖与位数")
for d in DLLS:
    if not os.path.exists(d):
        print("  缺失:", d); continue
    try:
        p = pefile.PE(d)
        arch = {0x14c: "32 位", 0x8664: "64 位"}.get(p.FILE_HEADER.Machine, hex(p.FILE_HEADER.Machine))
        t = datetime.datetime.utcfromtimestamp(p.FILE_HEADER.TimeDateStamp).strftime("%Y-%m-%d")
        print(f"\n   {os.path.basename(d)}: {arch}, 编译 {t}, {os.path.getsize(d):,} 字节")
        try:
            dd = [e.dll.decode() for e in p.DIRECTORY_ENTRY_IMPORT]
            print("      依赖:", ", ".join(sorted(dd)))
        except Exception:
            print("      无导入依赖")
        try:
            ex = [n.name.decode() for n in p.DIRECTORY_ENTRY_EXPORT.symbols][:8]
            print("      导出函数(前8):", ", ".join(ex))
        except Exception:
            print("      无导出")
    except Exception as e:
        print("  解析失败", d, e)

# ---------------- 字符串扫描 ----------------
hdr("7. 二进制内关键字扫描 (路径 / 厂商 / 硬件)")
raw = open(EXE, "rb").read()
kws = ["寿命测量", "初始化寿命测量参数", "卓立汉光", "Zolix", "Shamrock", "GPIB", "VISA",
       "http", ".vi", "LabVIEW", "SR430", "localhost", ".dll", ".txt", "E:\\"]
for kw in kws:
    for enc in ("gbk", "utf-8"):
        try:
            b = kw.encode(enc)
        except Exception:
            continue
        i = raw.find(b)
        if i != -1:
            ctx = raw[max(0, i-30):i+60]
            try:
                ctx = ctx.decode("gbk", "ignore")
            except Exception:
                ctx = str(ctx)
            print(f"   [{enc}] {kw!r} @0x{i:x}  …{re.sub(r'[^\\x20-\\x7e\\u4e00-\\u9fff]', '.', ctx)[:70]}…")
            break

print("\n完成。")
