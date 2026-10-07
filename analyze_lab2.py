# -*- coding: utf-8 -*-
import zipfile, re, collections
Z = r"E:\LAB.zip"
z = zipfile.ZipFile(Z)
names = z.namelist()

print("=" * 78)
print("A. VI 精确版本（全文件扫描版本标记）")
print("=" * 78)
pat = re.compile(rb"(\d{1,2}\.\d(?:\.\d)?f\d+)")
ver = collections.Counter()
for n in [x for x in names if x.lower().endswith(".vi")]:
    data = z.read(n)
    hits = set(m.group(1).decode() for m in pat.finditer(data))
    for h in hits:
        ver[h] += 1
print("版本字符串统计 (版本 -> 出现文件数):")
for k, v in ver.most_common(15):
    print(f"   {k}: {v}")
# 另找 LVSR / VICD 等块
for n in ["LAB/2011andorSR430积分/寿命测量程序（积分）.vi"]:
    data = z.read(n)
    print(f"\n检查 {n.split('/')[-1]}:")
    for tag in [b"LVSR", b"VICD", b"LVIN", b"VERS", b"BDHP", b"BDHb"]:
        i = data.find(tag)
        print(f"   {tag.decode()}: {'@0x%x' % i if i >= 0 else '无'}")
    # 前 32 字节
    print("   头部:", data[:32])

print("\n" + "=" * 78)
print("B. ShamrockCIF.h 内容（C API，重写/理解用）")
print("=" * 78)
h = [n for n in names if n.lower().endswith("shamrockcif.h")][0]
txt = z.read(h).decode("utf-8", "ignore")
print(txt[:3200])

print("\n" + "=" * 78)
print("C. 构建规范（Build Specification）细节")
print("=" * 78)
proj = [n for n in names if n.endswith("2011andorSR430积分/寿命测量.lvproj")][0]
data = z.read(proj).decode("utf-8", "ignore")
# 抓 EXE 构建规范相关
i = data.find('Type="EXE"')
print(data[max(0, i-3000):i+1500] if i > 0 else "未找到 EXE 构建规范")
