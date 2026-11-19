# -*- coding: utf-8 -*-
"""
把 32 位 COM 视图（HKLM\\SOFTWARE\\Classes\\WOW6432Node\\CLSID）里指向
桌面「此电脑」目录的注册项，所引用的文件从 NI 目录复制回桌面路径。

背景：桌面「此电脑」是 NI 当年的原始安装根，这些 COM 注册从装机起就没更新过。
      B1 搬移时删掉了那个目录 → COM 组件加载失败 → LabVIEW 崩溃。

本脚本是【幂等】的：文件已在位就跳过，可以反复运行。
"""
import os, re, shutil, winreg as w
from winreg import HKEY_LOCAL_MACHINE as HKLM

DESK = r'C:\Users\15418\OneDrive\Desktop\此电脑'
SRC_ROOTS = [r'C:\Program Files (x86)\National Instruments',
             r'C:\National Instruments']
PREFIXES = [r'C:\Users\15418\OneDrive\Desktop\此电脑',
            r'C:\Users\15418\Desktop\此电脑']
CLSID_PATH = r'SOFTWARE\Classes\WOW6432Node\CLSID'


def to_rest(value):
    """从注册表值里取出相对「此电脑」目录的相对路径；取不到返回 None。
    需处理两种形态：
      InprocServer32 : C:\\...\\此电脑\\Shared\\nicont.dll
      LocalServer32  : "C:\\...\\此电脑\\Shared\\tagger\\tagsrv.exe" -start
    """
    s = value.strip()
    if s.startswith('"'):
        s = s[1:].split('"')[0]
    else:
        s = re.split(r'\s+[-/]', s)[0]
    s = os.path.normpath(s)
    for pre in PREFIXES:
        pre_n = os.path.normpath(pre)
        if s.lower().startswith(pre_n.lower()):
            return s[len(pre_n):].lstrip(chr(92))
    return None


# ---- 1. 收集所有指向桌面的注册项 ----
k = w.OpenKey(HKLM, CLSID_PATH)
refs = []
for i in range(w.QueryInfoKey(k)[0]):
    sub = w.EnumKey(k, i)
    for srv in ('InprocServer32', 'LocalServer32'):
        try:
            v = w.QueryValueEx(w.OpenKey(k, sub + chr(92) + srv), '')[0]
        except OSError:
            continue
        if '此电脑' in v:
            refs.append((sub, srv, v))

print('=== 找到 %d 个指向桌面「此电脑」的 32 位 COM 注册 ===' % len(refs))
print()

unparsed = []
already = copied = failed = 0
missing_src = []

for sub, srv, v in refs:
    rest = to_rest(v)
    if rest is None:
        unparsed.append(v)
        continue
    dst = os.path.join(DESK, rest)
    if os.path.isfile(dst):
        already += 1
        continue
    src = None
    for r in SRC_ROOTS:
        c = os.path.join(r, rest)
        if os.path.isfile(c):
            src = c
            break
    if src is None:
        failed += 1
        missing_src.append(rest)
        continue
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    copied += 1
    print('  拷入  %-56s %9d B' % (rest[:56], os.path.getsize(dst)))

print()
print('=== 小计: 已在位 %d / 新拷入 %d / 源缺失 %d / 无法解析 %d ==='
      % (already, copied, failed, len(unparsed)))
if missing_src:
    print()
    print('NI 目录里也找不到的文件（这些 COM 对象无法恢复）:')
    for r in sorted(set(missing_src)):
        print('   ', r)
if unparsed:
    print()
    print('无法解析的注册值:')
    for v in unparsed:
        print('   ', v[:110])

# ---- 2. 最终验证（用同一套解析逻辑，保证结论可靠）----
print()
bad = 0
for sub, srv, v in refs:
    rest = to_rest(v)
    if rest is None or not os.path.isfile(os.path.join(DESK, rest)):
        bad += 1
print('=== 最终验证: COM 引用可解析 %d / %d ，仍缺 %d ==='
      % (len(refs) - bad, len(refs), bad))
print()
print('============ %s ============' % ('SUCCESS' if bad == 0 else 'WARNING'))
