# -*- coding: utf-8 -*-
"""光谱仪一键体检（只读，不改任何设定）

用法：python sp_check.py
先看 SR430(GPIB) 再看 Shamrock(USB)，最后给结论 + 异常提示。

★ 只读 不发送任何 Set 命令；唯一例外：检测到摆镜位置异常时只报警不改。
"""
import ctypes
import os
import sys

import sp_paths  # 路径唯一来源：DLL 目录由它反推（★ 原先写死了开发机绝对路径）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_optics  # noqa: E402  AUX2→高压换算的唯一来源（★ 2026-10-20 收敛）
import sp_std  # noqa: E402  标准配置单源

DLL_DIR = sp_paths.DLL_DIR
# Remote 控压标定系数（2026-09-21 实测：面板 921V @ AUX2 6.67V）
# ★ 2026-10-20：不再本地写 138.1 —— 与界面 / 后端 / 控制台同源
HV_SCALE = sp_optics.HV_SCALE
# 期望值
EXPECT = {
    'grating': 1,           # 光栅 1
    'filter': 1,            # 滤光片第 1 位
    'flipper2': sp_std.FLIPPER2,   # 出口摆镜 -> PMT
    'slit_um': sp_std.SLIT_UM,     # 入缝工作状态
    'dclv': sp_std.DISC_V,         # 鉴别器阈值 V（工作点见 sp_std）
    'trlv': sp_std.TRIG_LEVEL_V,   # 触发电平 V
    'trsl': sp_std.TRIG_SLOPE,     # 下降沿
    'bwth': sp_std.DEFAULT_BWTH,   # 标准档（rc75 起统一 14）
}
os.environ['PATH'] = DLL_DIR + ';' + os.environ.get('PATH', '')
os.add_dll_directory(DLL_DIR)

warns = []


def gpib_check():
    print('=' * 62)
    print(' SR430 光子计数器（GPIB0::8）')
    print('=' * 62)
    try:
        g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
    except OSError as e:
        print('  ✗ gpib-32.dll 加载失败:', e)
        warns.append('GPIB 驱动不可用')
        return
    for fn in ('ThreadIbsta', 'ThreadIberr'):
        getattr(g, fn).restype = ctypes.c_int
    g.ibdev.argtypes = [ctypes.c_int] * 6
    g.ibdev.restype = ctypes.c_int
    g.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
    g.ibwrt.restype = ctypes.c_int
    g.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
    g.ibrd.restype = ctypes.c_int
    g.ibclr.argtypes = [ctypes.c_int]

    ud = g.ibdev(0, 8, 0, 11, 1, 0)
    if ud & 0x8000:
        print('  ✗ ibdev 失败（设备未开/线松/地址不对）')
        warns.append('SR430 GPIB 无响应')
        return
    g.ibclr(ud)

    def q(c):
        if g.ibwrt(ud, c.encode(), len(c)) & 0x8000:
            return None
        b = ctypes.create_string_buffer(1024)
        if g.ibrd(ud, b, 1023) & 0x8000:
            return None
        s = b.value.decode('latin1').strip()
        return ','.join(s.split(',')[-2:]) if c.startswith('*IDN') else s

    def f(c):
        try:
            return float(q(c))
        except (TypeError, ValueError):
            return None

    idn = q('*IDN?')
    if not idn:
        print('  ✗ 无响应')
        warns.append('SR430 未响应查询')
        return
    print('  通信      : OK  %s' % idn)

    aux2 = f('AUX2?')
    if aux2 is None:
        warns.append('AUX2 读失败 —— 高压状态不明，务必确认电源已开')
    else:
        hv = -abs(aux2) * HV_SCALE
        # ★ 2026-10-07（fun 指出）：原来只要 HV>20V 就标"工作点"，
        #   **高压没开（AUX2=0）时只打印一行、不告警** —— 于是"全绿"看起来
        #   一切正常，实际 PMT 根本没高压，测出来全是暗噪声。
        #   铁律：自检全绿 ≠ 链路通（见 MEMORY「无计数铁律」），高压是其中最容易漏的一项。
        if abs(hv) < 20:
            tag = '★ 未加高压'
        elif abs(abs(hv) - 1000) < 150:
            tag = '工作点 ✅'
        else:
            tag = '偏离工作点（计数率不可跨次比较）'
        print('  高压设定  : AUX2 %.3f V  →  %.0f V  (%s)' % (aux2, hv, tag))
        if abs(hv) < 20:
            warns.append('★ 高压未开（AUX2=0 → 0 V）—— PMT 无增益，'
                         '现在测到的全是暗噪声。扫描前请：'
                         '①放电电源 Control Switch 拨到 Remote ②AUX2 设 7.24（→ −1000 V）'
                         '③等 ≥1.2 秒电源响应')
        elif abs(abs(hv) - 1000) >= 150:
            warns.append('高压 %.0f V 偏离工作点 −1000 V —— 计数率与其他次不可比' % hv)
        if abs(hv) > 1100:
            warns.append('高压 %.0f V 超过平台区上限' % abs(hv))

    mcss = q('MCSS?')
    print('  采集状态  : MCSS=%s %s' % (mcss, '(空闲)' if mcss == '0' else '(忙碌)'))

    vals = {}
    for cmd, key, unit in (('DCLV?', '鉴别器阈值', 'V'), ('DCSL?', '鉴别器沿', ''),
                           ('TRLV?', '触发电平', 'V'), ('TRSL?', '触发沿', ''),
                           ('BWTH?', 'Bin 宽度档', ''), ('BREC?', '记录长度', 'K'),
                           ('RSCN?', '每轮记录数', ''), ('OUTP?', '输出接口', '')):
        vals[cmd] = f(cmd)
    print('  鉴别器    : %.4f V  沿=%s %s' % (vals['DCLV?'], int(vals['DCSL?']), ''))
    print('  触发      : %.3f V  沿=%s (0升/1降)' % (vals['TRLV?'], int(vals['TRSL?'])))
    print('  扫描      : BWTH=%d  记录=%dK  每轮=%d  接口=%d'
          % (vals['BWTH?'], vals['BREC?'], vals['RSCN?'], vals['OUTP?']))

    for cmd, want, name in (('DCLV?', EXPECT['dclv'], '鉴别器阈值'),
                            ('TRLV?', EXPECT['trlv'], '触发电平'),
                            ('TRSL?', EXPECT['trsl'], '触发沿'),
                            ('BWTH?', EXPECT['bwth'], 'Bin 宽度档')):
        v = vals[cmd]
        if v is not None and abs(v - want) > 1e-6:
            warns.append('%s 偏离期望值：实测 %s / 期望 %s' % (name, v, want))


def shamrock_check():
    print()
    print('=' * 62)
    print(' Shamrock 单色仪（USB / FTDI）')
    print('=' * 62)
    try:
        c = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
    except OSError as e:
        print('  ✗ ShamrockCIF.dll 加载失败:', e)
        warns.append('单色仪 SDK 不可用')
        return
    S = 20202
    c.ShamrockInitialize.argtypes = [ctypes.c_char_p]
    c.ShamrockGetNumberDevices.argtypes = [ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetGrating.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetWavelength.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_float)]
    c.ShamrockGetFilter.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int,
                                           ctypes.POINTER(ctypes.c_int)]
    c.ShamrockGetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int,
                                           ctypes.POINTER(ctypes.c_float)]
    c.ShamrockClose.argtypes = []

    if (c.ShamrockInitialize(None) & 0xFFFFFFFF) != S:
        print('  ✗ 初始化失败')
        warns.append('单色仪初始化失败')
        return
    n = ctypes.c_int(0)
    c.ShamrockGetNumberDevices(ctypes.byref(n))
    print('  USB 链路  : OK  设备数=%d' % n.value)
    if n.value == 0:
        warns.append('单色仪未枚举到 → 重插 USB（见说明书 §故障处理）')
        c.ShamrockClose()
        return
    D = 0
    gr = ctypes.c_int(0)
    c.ShamrockGetGrating(D, ctypes.byref(gr))
    wl = ctypes.c_float(0)
    c.ShamrockGetWavelength(D, ctypes.byref(wl))
    fl = ctypes.c_int(0)
    c.ShamrockGetFilter(D, ctypes.byref(fl))
    fp = ctypes.c_int(0)
    c.ShamrockGetFlipperMirror(D, 2, ctypes.byref(fp))
    sw = ctypes.c_float(0)
    c.ShamrockGetAutoSlitWidth(D, 1, ctypes.byref(sw))
    print('  光栅      : %d %s' % (gr.value, '(1200 l/mm @300nm 组)' if gr.value == 1 else ''))
    print('  波长      : %.1f nm' % wl.value)
    print('  滤光片    : 第 %d 位' % fl.value)
    print('  出口摆镜  : 位置 %d %s' % (fp.value, '(→PMT ✅)' if fp.value == 1 else '(❌ 光到不了 PMT)'))
    print('  入缝      : %.1f µm' % sw.value)

    if fp.value != EXPECT['flipper2']:
        warns.append('出口摆镜在位置 %d（应=%d）→ 光到不了 PMT！断电后必查此项'
                     % (fp.value, EXPECT['flipper2']))
    if gr.value != EXPECT['grating']:
        warns.append('光栅非 %d（当前 %d）' % (EXPECT['grating'], gr.value))
    if abs(sw.value - EXPECT['slit_um']) > 0.5:
        warns.append('入缝 %.1f µm，非工作状态 %.1f µm（有影响灵敏度，不算故障）'
                     % (sw.value, EXPECT['slit_um']))
    c.ShamrockClose()


def main():
    print()
    print()
    print('  光谱仪一键体检  ' + '-' * 40)
    gpib_check()
    shamrock_check()
    print()
    print('=' * 62)
    if warns:
        print(' ⚠ 发现 %d 项需要注意：' % len(warns))
        for i, s in enumerate(warns, 1):
            print('   %d. %s' % (i, s))
    else:
        print(' ✅ 全部正常，可以开始测量')
    print('=' * 62)
    sys.exit(0)


if __name__ == '__main__':
    main()
