# -*- coding: utf-8 -*-
"""交叉验证：Manifest 是否存在 / LabVIEW 版本 / VC++ 运行库依赖"""
import os, re, pefile

BASE = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\寿命测量_pkg\寿命测量"
EXE = os.path.join(BASE, "寿命测量.exe")
DLLS = [os.path.join(BASE, "data", "atshamrock.dll"),
        os.path.join(BASE, "data", "ShamrockCIF.dll")]

print("=" * 70)
print("A. Manifest 交叉验证（三层资源遍历 + 二进制明文搜索）")
print("=" * 70)

def get_manifest_robust(path):
    out = []
    try:
        pe = pefile.PE(path, fast_load=False)
        for rt in pe.DIRECTORY_ENTRY_RESOURCE.entries:
            if rt.id != pefile.RESOURCE_TYPE["RT_MANIFEST"]:
                continue
            for rid in rt.directory.entries:
                for rlang in rid.directory.entries:
                    try:
                        off = rlang.data.struct.Offset
                        size = rlang.data.struct.Size
                        out.append(pe.get_data(off, size).decode("utf-8", "ignore"))
                    except Exception as ex:
                        print("   资源读取异常:", ex)
    except Exception as e:
        print("   PE 资源解析失败:", e)
    return out

for p in [EXE] + DLLS:
    name = os.path.basename(p)
    ms = get_manifest_robust(p)
    raw = open(p, "rb").read()
    has_xml = b"<?xml" in raw
    has_asm = b"assembly" in raw.lower()
    print(f"\n{name}:")
    print(f"   RT_MANIFEST 资源: {len(ms)} 个 | 明文 '<?xml': {has_xml} | 'assembly': {has_asm}")
    for m in ms:
        print("   ---- manifest 内容 ----")
        print("   " + m.strip()[:600].replace("\n", "\n   "))
    if not ms and has_xml:
        i = raw.find(b"<?xml")
        print("   明文 XML 片段:", raw[i:i+300].decode("utf-8", "ignore"))

print("\n" + "=" * 70)
print("B. LabVIEW 运行时版本线索")
print("=" * 70)
raw = open(EXE, "rb").read()
for pat in [rb"LabVIEW[^\x00]{0,20}", rb"LVRTT[^\x00]{0,20}", rb"National Instruments[^\x00]{0,30}"]:
    for m in re.finditer(pat, raw):
        s = m.group(0).decode("latin-1", "ignore")
        s = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in s).strip()
        if s:
            print("  ", s)
# 常见 LabVIEW 版本号形如 16.0 / 2016
for ver in [rb"16\.0", rb"15\.0", rb"14\.0", rb"2016", rb"2015", rb"2014", rb"2013"]:
    m = re.search(ver, raw)
    print(f"   版本串 {ver.decode()}: {'命中 @0x%x' % m.start() if m else '未命中'}")

print("\n" + "=" * 70)
print("C. VC++ 运行库依赖（决定重装后能否启动）")
print("=" * 70)
for p in DLLS:
    name = os.path.basename(p)
    try:
        pe = pefile.PE(p)
        deps = [e.dll.decode() for e in pe.DIRECTORY_ENTRY_IMPORT]
        vc = [d for d in deps if d.lower().startswith(("msvcp", "msvcr", "vcruntime", "ucrtbase", "api-ms-win"))]
        print(f"   {name}: 需要 {vc if vc else '无 VC 运行库'}")
    except Exception as e:
        print("   ", name, e)
try:
    pe = pefile.PE(EXE)
    deps = [e.dll.decode() for e in pe.DIRECTORY_ENTRY_IMPORT]
    vc = [d for d in deps if d.lower().startswith(("msvcp", "msvcr", "vcruntime", "ucrtbase"))]
    print(f"   寿命测量.exe: 需要 {vc if vc else '无 VC 运行库（静态链接，好）'}")
except Exception as e:
    print(e)

print("\n" + "=" * 70)
print("D. 安全相关标志复核")
print("=" * 70)
pe = pefile.PE(EXE)
dc = pe.OPTIONAL_HEADER.DllCharacteristics
print("   DllCharacteristics = 0x%04x" % dc)
for b, n in [(0x0040, "ASLR (DYNAMIC_BASE)"), (0x0100, "DEP/NX (NX_COMPAT)"),
             (0x0400, "NO_SEH"), (0x8000, "TERMINAL_SERVER_AWARE"),
             (0x0001, "HIGH_ENTROPY_VA(不适用32位)")]:
    print(f"   {'✓ 有' if dc & b else '✗ 无'} {n}")
print("   子系统版本(最低 OS 要求): %d.%d" % (pe.OPTIONAL_HEADER.MajorSubsystemVersion,
                                              pe.OPTIONAL_HEADER.MinorSubsystemVersion))
print("   SizeOfImage: %d 字节, 节区数: %d" % (pe.OPTIONAL_HEADER.SizeOfImage, pe.FILE_HEADER.NumberOfSections))
over = os.path.getsize(EXE) - (max(s.PointerToRawData + s.SizeOfRawData for s in pe.sections))
print("   附加数据(overlay): %d 字节" % over)
