# -*- coding: utf-8 -*-
"""
探测本机 GPIB 通道：
  1) GPIB-USB-HS 是否在线（SetupAPI 可靠枚举）
  2) NI-488.2 是否已配置 GPIB0 接口
  3) 若接口可用，只读扫描地址 0-30 上的设备（发 *IDN?）
全程不做任何会改变仪器状态的操作。
"""
import ctypes
import ctypes.wintypes as wt
import sys

# ---------------- 1. SetupAPI 枚举在线 USB 设备 ----------------
setupapi = ctypes.WinDLL('setupapi')
DIGCF_PRESENT = 0x02
DIGCF_ALLCLASSES = 0x04


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD),
                ("ClassGuid", ctypes.c_byte * 16),
                ("DevInst", wt.DWORD),
                ("Reserved", ctypes.POINTER(ctypes.c_ulong))]


setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                          ctypes.c_void_p, wt.DWORD]
setupapi.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wt.DWORD,
                                           ctypes.POINTER(SP_DEVINFO_DATA)]
setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p,
                                                 ctypes.POINTER(SP_DEVINFO_DATA),
                                                 ctypes.c_wchar_p, wt.DWORD,
                                                 ctypes.POINTER(wt.DWORD)]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

h = setupapi.SetupDiGetClassDevsW(None, None, None,
                                  DIGCF_PRESENT | DIGCF_ALLCLASSES)
devs = []
dinfo = SP_DEVINFO_DATA()
dinfo.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
i = 0
while setupapi.SetupDiEnumDeviceInfo(h, i, ctypes.byref(dinfo)):
    buf = ctypes.create_unicode_buffer(512)
    need = wt.DWORD()
    if setupapi.SetupDiGetDeviceInstanceIdW(h, ctypes.byref(dinfo), buf, 512,
                                            ctypes.byref(need)):
        devs.append(buf.value)
    i += 1
setupapi.SetupDiDestroyDeviceInfoList(h)

print("在线设备实例总数: %d" % len(devs))
gpib_hits = [d for d in devs
             if 'VID_3923' in d.upper() or 'GPIB' in d.upper()]
print("\n[1] GPIB-USB-HS 在线状态")
if gpib_hits:
    for g in gpib_hits:
        print("    ✓ 在线:", g)
else:
    print("    ✗ 未在线 —— 枚举结果里没有 VID_3923 / GPIB 字样的设备")
    print("      （若仪器确实连着，请检查适配器 USB 是否插好）")

# ---------------- 2. NI-488.2 接口探测 ----------------
print("\n[2] NI-488.2 GPIB0 接口探测")
try:
    gpib = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
except OSError as e:
    print("    无法加载 gpib-32.dll:", e)
    sys.exit(0)

gpib.ibfindA.argtypes = [ctypes.c_char_p]
gpib.ibfindA.restype = ctypes.c_int
gpib.ibdev.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, ctypes.c_int]
gpib.ibdev.restype = ctypes.c_int
gpib.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
gpib.ibwrt.restype = ctypes.c_int
gpib.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
gpib.ibrd.restype = ctypes.c_int

# ibsta/iberr/ibcntl 以 Thread* 函数形式导出（NI-488.2 多线程安全接口）
for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
    f = getattr(gpib, fn)
    f.restype = ctypes.c_int


class _St:
    @property
    def value(self):
        return gpib.ThreadIbsta() & 0xFFFF


ibsta = _St()


class _Er:
    @property
    def value(self):
        return gpib.ThreadIberr()


iberr = _Er()

IbaBNA = 0x0200  # board number
gpib.ibask.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
gpib.ibask.restype = ctypes.c_int

found_iface = None
for name in (b'GPIB0', b'gpib0', b'GPIB1'):
    ud = gpib.ibfindA(name)
    ok = (ibsta.value & 0x8000) == 0  # ERR bit
    print("    ibfind(%-6s) -> ud=%-3d  ibsta=0x%04X  iberr=%d  %s"
          % (name.decode(), ud, ibsta.value & 0xFFFF, iberr.value,
             "OK" if ok else "ERR"))
    if ok and ud >= 0:
        bna = ctypes.c_int()
        gpib.ibask(ud, IbaBNA, ctypes.byref(bna))
        print("        板号(board) =", bna.value)
        found_iface = ud
        break

if found_iface is None:
    print("\n    结论：本机 NI-488.2 尚未配置可用 GPIB 接口")
    print("    （GPIB-USB-HS 未插入 / 驱动未绑定 / 未在 MAX 中完成配置）")
    sys.exit(0)

# ---------------- 3. 只读扫描总线 ----------------
print("\n[3] 只读扫描 GPIB 地址 0-30（发 *IDN? ，1 秒超时）")
T1000ms = 11
print("    地址   状态        应答")
hit_addrs = []
for pad in range(0, 31):
    ud = gpib.ibdev(0, pad, 0, T1000ms, 1, 0)
    if ud < 0:
        continue
    gpib.ibwrt(ud, b'*IDN?', 5)
    if ibsta.value & 0x8000:  # ERR on write
        continue
    buf = ctypes.create_string_buffer(257)
    gpib.ibrd(ud, buf, 256)
    if ibsta.value & 0x8000:
        continue
    resp = buf.value.decode('latin1', 'replace').strip()
    if resp:
        hit_addrs.append(pad)
        print("    %-6d 有响应      %s" % (pad, resp[:90]))

print()
if hit_addrs:
    print("    扫描到 %d 台设备，地址: %s" % (len(hit_addrs), hit_addrs))
else:
    print("    总线上未扫描到任何响应设备")
