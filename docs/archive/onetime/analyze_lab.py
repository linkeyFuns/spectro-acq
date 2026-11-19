# -*- coding: utf-8 -*-
r"""只读分析 E:\LAB.zip —— 不解压、不修改，仅流式读取条目内容"""
import zipfile, re, collections

Z = r"E:\LAB.zip"
z = zipfile.ZipFile(Z)
names = z.namelist()

print("=" * 78)
print("A. 总览")
print("=" * 78)
print("总条目:", len(names))
tops = collections.Counter()
for n in names:
    parts = n.split("/")
    if len(parts) > 1 and parts[1]:
        tops[parts[1]] += 1
print("\n顶层目录:")
for k, v in tops.items():
    print(f"   {k}/  ({v} 项)")

exts = collections.Counter()
for n in names:
    if "." in n.split("/")[-1]:
        exts["." + n.rsplit(".", 1)[1].lower()] += 1
print("\n文件类型统计:")
for k, v in sorted(exts.items(), key=lambda x: -x[1]):
    print(f"   {k}: {v}")

print("\n最大的 10 个文件:")
infos = sorted(z.infolist(), key=lambda i: -i.file_size)[:10]
for i in infos:
    print(f"   {i.file_size/1048576:8.2f} MB  {i.filename}")

print("\n" + "=" * 78)
print("B. .lvproj 工程文件（XML）")
print("=" * 78)
for proj in [n for n in names if n.lower().endswith(".lvproj")]:
    print("\n" + "-" * 78)
    print("工程:", proj)
    print("-" * 78)
    data = z.read(proj).decode("utf-8", "ignore")
    # 版本 / 目标 / 属性
    for m in re.finditer(r'<Property\s+Name="([^"]+)"[^>]*>([^<]*)</Property>', data):
        nm, val = m.group(1), m.group(2).strip()
        if any(k in nm for k in ["Version", "ver", "Target", "Bitness", "Platform", "BuildSpecification"]):
            print(f"   Property {nm} = {val}")
    # 顶层 Item（目标机）
    for m in re.finditer(r'<Item\s+Name="([^"]+)"\s+Type="([^"]+)"', data):
        print(f"   Item: {m.group(1)}  [Type={m.group(2)}]")
    # 版本号直接搜
    for m in set(re.findall(r'(?:LV|LabVIEW)[^"<>]{0,4}Version[^>]*>([^<]{0,20})<', data, re.I)):
        print("   版本痕迹:", m.strip())

print("\n" + "=" * 78)
print("C. ShamrockCIF.h —— Andor 光谱仪 C API（供重写参考）")
print("=" * 78)
h = [n for n in names if n.lower().endswith("shamrockcif.h")]
if h:
    txt = z.read(h[0]).decode("utf-8", "ignore")
    funcs = re.findall(r'\bunsigned\s+int\s+(Shamrock\w+)\s*\(', txt)
    print("头文件:", h[0])
    print(f"导出函数共 {len(funcs)} 个:")
    for f in funcs:
        print("   ", f)
    # 常量/枚举
    for m in re.finditer(r'#define\s+(SHAMROCK_\w+)\s+(\S+)', txt):
        pass
else:
    print("未找到 ShamrockCIF.h")

print("\n" + "=" * 78)
print("D. VI 文件版本识别（LabVIEW 版本）")
print("=" * 78)
vis = [n for n in names if n.lower().endswith(".vi")]
print(f"VI 文件共 {len(vis)} 个\n")
seen = {}
for n in vis:
    try:
        head = z.read(n)[:4096]
    except Exception as e:
        print("  读取失败", n, e); continue
    # 文件魔数
    magic = head[:4]
    # 搜索版本样式 16.0 / 2016 等
    txt = head.decode("latin-1", "ignore")
    vers = set(re.findall(r'\b(1[0-9]\.0)\b', txt)) | set(re.findall(r'\b(20[0-1][0-9])\b', txt))
    lv = sorted(vers)
    tag = ",".join(lv) if lv else "?"
    seen.setdefault(tag, 0)
    seen[tag] += 1
    print(f"   {n.split('/')[-1][:46]:48s} magic={magic!r} 版本痕迹={lv}")
print("\n版本痕迹汇总:", dict(seen))

print("\n" + "=" * 78)
print("E. 配置与头文件之外的文本文件")
print("=" * 78)
for n in names:
    base = n.split("/")[-1].lower()
    if base.endswith((".ini", ".aliases", ".lvlps", ".h", ".txt", ".lnk")) and z.getinfo(n).file_size < 4000:
        try:
            txt = z.read(n).decode("utf-8", "ignore")
        except Exception:
            txt = z.read(n).decode("gbk", "ignore")
        print(f"\n--- {n} ---")
        print(txt[:800])

print("\n完成（未解压任何文件）")
