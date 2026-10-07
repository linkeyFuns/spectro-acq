# -*- coding: utf-8 -*-
"""读 PE 文件的导入表（DLL 依赖），纯标准库。

为什么需要：要判断发布包在一台 **Windows 8.1** 工控机上能不能跑，
关键不是"Python 版本号"，而是 python313.dll / python.exe / _ctypes.pyd
这些二进制**实际 import 了哪些系统 DLL**。Win10 自带的、Win8.1 没有的，
就是必须额外补的东西（最常见是 Universal CRT：ucrtbase.dll + api-ms-win-crt-*.dll）。

用法：python tools/pe_imports.py <文件列表>
"""
import os
import struct
import sys


def imports(path):
    with open(path, 'rb') as f:
        data = f.read()
    if data[:2] != b'MZ':
        return None
    e_lfanew = struct.unpack_from('<I', data, 0x3C)[0]
    if data[e_lfanew:e_lfanew + 4] != b'PE\0\0':
        return None
    coff = e_lfanew + 4
    nsec, = struct.unpack_from('<H', data, coff + 2)
    opt_size, = struct.unpack_from('<H', data, coff + 16)
    opt = coff + 20
    magic, = struct.unpack_from('<H', data, opt)
    pe32plus = (magic == 0x20B)
    # 数据目录表里第 1 项（索引 1）= Import Table
    dd = opt + (112 if pe32plus else 96)
    imp_rva, imp_size = struct.unpack_from('<II', data, dd + 8)
    if imp_rva == 0:
        return []
    # 节表 → RVA 转文件偏移
    sec = opt + opt_size
    secs = []
    for i in range(nsec):
        off = sec + i * 40
        name = data[off:off + 8].rstrip(b'\0').decode('latin1')
        vsize, vaddr, rawsize, rawptr = struct.unpack_from('<IIII', data, off + 8)
        secs.append((vaddr, vsize, rawptr, rawsize))

    def rva2off(rva):
        for vaddr, vsize, rawptr, rawsize in secs:
            if vaddr <= rva < vaddr + max(vsize, rawsize):
                return rawptr + (rva - vaddr)
        return None

    out = []
    p = rva2off(imp_rva)
    if p is None:
        return []
    while True:
        entry = data[p:p + 20]
        if len(entry) < 20 or entry == b'\0' * 20:
            break
        name_rva, = struct.unpack_from('<I', entry, 12)
        no = rva2off(name_rva)
        if no:
            end = data.index(b'\0', no)
            out.append(data[no:end].decode('latin1'))
        p += 20
    return sorted(set(out))


# Win8.1 出厂就有的、不用管的系统 DLL（按名字粗筛）
SYS_OK = ('kernel32', 'user32', 'gdi32', 'advapi32', 'shell32', 'ole32',
          'oleaut32', 'msvcrt', 'ws2_32', 'shlwapi', 'comdlg32', 'comctl32',
          'version', 'winmm', 'imm32', 'netapi32', 'secur32', 'crypt32',
          'bcrypt', 'rpcrt4', 'setupapi', 'userenv', 'powrprof', 'psapi',
          'mswsock', 'dnsapi', 'iphlpapi', 'winspool', 'uxtheme', 'dhcpcsvc',
          'ntdll', 'cryptbase', 'authz', 'cfgmgr32', 'dbghelp', 'winhttp',
          'wininet', 'urlmon', 'imagehlp', 'mpr', 'wintrust', 'shcore')

# 纯数据 / 延迟加载也报，但运行时才用，单独标注
CHECK = ('ucrtbase', 'vcruntime', 'msvcp', 'api-ms-win', 'python3')


def main(paths):
    if not paths:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        paths = [os.path.join(base, 'py32', x)
                 for x in ('python.exe', 'python313.dll', '_ctypes.pyd',
                           '_socket.pyd', 'libffi-8.dll', '_ssl.pyd')]
    for p in paths:
        if not os.path.isfile(p):
            print('%-22s <不存在>' % os.path.basename(p))
            continue
        imps = imports(p)
        print('%-22s' % os.path.basename(p))
        if not imps:
            print('    (无导入表)')
            continue
        risky = []
        for d in imps:
            low = d.lower()
            if any(k in low for k in CHECK):
                risky.append(d)
        if risky:
            print('    ★ 需要注意：%s' % ', '.join(risky))
        else:
            print('    仅依赖 Win8.1 自带的系统 DLL（%d 个）' % len(imps))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
