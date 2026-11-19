# -*- coding: utf-8 -*-
"""
由《光谱仪器系统总检报告.md》生成组会汇报 PPT。
风格：学术风预设（蓝白克制、证据驱动）。
复用 gen_report_ppt.py 的 OOXML 构件；坐标按 1280x720 px 书写，内部转 EMU。

注：tencent-pptx 的 slidep 写入通道依赖本地编辑器服务(localhost:39099)，
    本机该服务未启动（fetch failed / 代理 502），故回退到本离线生成器。
"""
import os
import gen_report_ppt as G

P = 9525                     # 1 px = 9525 EMU
CANVAS_W_PX, CANVAS_H_PX = 1280, 720
G.SW, G.SH = CANVAS_W_PX * P, CANVAS_H_PX * P
G.MARGIN = 40 * P
G.CW = G.SW - 2 * G.MARGIN

# ---- 学术风配色 ----
MAIN = '1E4FA8'      # 主蓝
NAVY = '0E3F8C'      # 藏蓝
LBLUE = 'E8EFF8'     # 浅蓝
PBLUE = 'F0F5FC'     # 淡蓝
MBLUE = '3D7BD9'     # 中蓝
TXT = '1A2230'       # 主文本
TXT2 = '4A5568'      # 副文本
TXT3 = '8B97A8'      # 辅助
LINE = 'D6DCE5'      # 线框
BG = 'F7F9FC'        # 背景
WHITE = 'FFFFFF'
OKG = '2E7D32'


def px(v):
    return int(v * P)


def fs(p):                   # px -> sz(百分之一磅): 1px = 0.75pt
    return int(round(p * 75))


GID = [100]


def nid():
    GID[0] += 1
    return GID[0]


def header(title, tag='光谱仪器系统总检'):
    """A3 顶条 + 标题（高 72px）"""
    i = nid()
    return [
        G.rect(i, 0, 0, G.SW, px(72), MAIN, prst='rect'),
        G.textbox(i + 1, G.MARGIN, 0, G.CW, px(72), [
            G.para(G.run(title, sz=fs(32), b=True, color=WHITE))], anchor='ctr'),
        G.textbox(i + 2, G.MARGIN, 0, G.CW - px(4), px(72), [
            G.para(G.run(tag, sz=fs(14), color='C9D9F2'), algn='r')], anchor='ctr'),
    ]


def footer(left, page, total=9):
    i = nid()
    return [
        G.rect(i, 0, px(660), G.SW, px(1), LINE, prst='rect'),
        G.textbox(i + 1, G.MARGIN, px(662), G.CW, px(40), [
            G.para(G.run(left, sz=fs(14), color=TXT3))], anchor='t'),
        G.textbox(i + 2, G.MARGIN, px(662), G.CW, px(40), [
            G.para(G.run('%02d / %02d' % (page, total), sz=fs(14), color=MAIN, b=True) if False
                   else G.run('%02d / %02d' % (page, total), sz=fs(14), color=MAIN), algn='r')],
                  anchor='t'),
    ]


def note_bar(text, y, h=100, fill=NAVY, color=WHITE, size=25, label=None, label_color='C9D9F2'):
    """底部强调条"""
    i = nid()
    out = [G.rect(i, G.MARGIN, px(y), G.CW, px(h), fill, prst='roundRect',
                  adj='<a:gd name="adj" fmla="val 12000"/>')]
    ps = []
    if label:
        ps.append(G.para(G.run(label, sz=fs(14), color=label_color)))
    ps.append(G.para(G.run(text, sz=fs(size), b=True, color=color)))
    out.append(G.textbox(i + 1, G.MARGIN + px(20), px(y), G.CW - px(40), px(h), ps, anchor='ctr'))
    return out


def head_row(cells):
    return cells


S = []

# ======================= 01 封面 =======================
sp = [G.rect(nid(), 0, 0, G.SW, G.SH, WHITE, prst='rect')]
sp.append(G.rect(nid(), 0, 0, G.SW, px(72), NAVY, prst='rect'))
sp.append(G.textbox(nid(), G.MARGIN, 0, G.CW, px(72), [
    G.para(G.run('HiPIMS 时间分辨发射光谱测量系统', sz=fs(24), b=True, color=WHITE))], anchor='ctr'))
sp.append(G.textbox(nid(), G.MARGIN, 0, G.CW, px(72), [
    G.para(G.run('仪器状态检查 · 组会汇报', sz=fs(14), color='C9D9F2'), algn='r')], anchor='ctr'))
sp.append(G.textbox(nid(), G.MARGIN, px(150), G.CW, px(90), [
    G.para(G.run('光谱仪器系统总检报告', sz=fs(64), b=True, color=NAVY))]))
sp.append(G.textbox(nid(), G.MARGIN, px(245), G.CW, px(95), [
    G.para(G.run('HiPIMS Time-Resolved Optical Emission Spectroscopy', sz=fs(34), b=True, color=MBLUE)),
    G.para(G.run('— System Inspection Report', sz=fs(34), b=True, color=MBLUE)),
]))
sp.append(G.rect(nid(), G.MARGIN, px(352), px(220), px(3), NAVY, prst='rect'))
meta = [('检查时间', '2026-09-20'), ('检查方式', '连机只读'), ('受检设备', '单色仪 + SR430'), ('调用返回码', '20202 成功')]
x = G.MARGIN
w = (G.CW - 3 * px(16)) // 4
for k, v in meta:
    i = nid()
    sp.append(G.rect(i, x, px(378), w, px(84), PBLUE, prst='roundRect',
                     adj='<a:gd name="adj" fmla="val 12000"/>'))
    sp.append(G.textbox(i + 1, x + px(14), px(378), w - px(28), px(84), [
        G.para(G.run(k, sz=fs(14), color=TXT3)),
        G.para(G.run(v, sz=fs(22), b=True, color=TXT)),
    ], anchor='ctr'))
    x += w + px(16)
sp.append(G.textbox(nid(), G.MARGIN, px(482), G.CW, px(46), [
    G.para(G.run('检查工具：32 位 Python 调用 ShamrockCIF.dll 与 NI-488.2（脚本 full_check.py）', sz=fs(15), color=TXT2)),
    G.para(G.run('规格依据：仪器软硬件规格总表、SR430 通信与参数实测', sz=fs(15), color=TXT2)),
]))
sp += note_bar('系统链路完整、设备通信正常、工作参数与标准配置一致，可正常投入测量使用。',
               548, 108, NAVY, WHITE, 25, label='总检结论')
sp.append(G.textbox(nid(), G.MARGIN, px(680), G.CW, px(30), [
    G.para(G.run('全程未发送任何设置类命令，未改变仪器状态', sz=fs(14), color=TXT3))]))
S.append(G.build_slide(sp))

# ======================= 02 检查结论总览 =======================
sp = [G.rect(nid(), 0, 0, G.SW, G.SH, WHITE, prst='rect')]
sp += header('一、检查结论')
sp.append(G.textbox(nid(), G.MARGIN, px(82), G.CW, px(30), [
    G.para(G.run('7 项检查对象逐项通过；设备占用状态空闲。', sz=fs(20), color=TXT2))]))
rows = [
    ['#', '检查对象', '结果', '说明'],
    ['1', '光谱仪 USB 链路', '正常', 'FTDI 设备在线，实例 SR-2357'],
    ['2', 'SR430 GPIB 链路', '正常', 'GPIB-USB-HS 在线，GPIB0 接口可用，地址 8 有响应'],
    ['3', '仪器 SDK 调用', '正常', 'Initialize 返回成功码 20202，设备数 = 1'],
    ['4', '单色仪机械与光学部件', '正常', '光栅 / 波长 / 狭缝 / 摆镜 / 滤光片轮均响应正常'],
    ['5', 'SR430 通信与参数', '正常', '识别正常，17 项参数全部读取成功，ERRS? = 0'],
    ['6', '与标准配置一致性', '全项一致', '5 项关键工作参数逐项复核通过'],
    ['7', '设备占用状态', '空闲', '检查期间无程序占用仪器'],
]
sp.append(G.table(nid(), G.MARGIN, px(120),
                  [px(60), px(300), px(150), px(690)], rows,
                  row_h=px(50), head_fill=NAVY, body_fill=WHITE, band_fill=BG,
                  sz=fs(18), head_sz=fs(19)))
sp += note_bar('系统链路完整、设备通信正常、工作参数与标准配置一致，可正常投入测量使用。',
               548, 100, NAVY, WHITE, 24, label='总检结论')
sp += footer('全程未发送任何设置类命令，未改变仪器状态', 2)
S.append(G.build_slide(sp))

# ======================= 03 链路与环境 =======================
sp = [G.rect(nid(), 0, 0, G.SW, G.SH, WHITE, prst='rect')]
sp += header('二、链路与环境')
sp.append(G.textbox(nid(), G.MARGIN, px(82), G.CW, px(30), [
    G.para(G.run('本系统两条链路彼此独立：单色仪走 USB(FTDI)，SR430 走 GPIB。同一台仪器同一时刻只能被一个程序占用。',
                 sz=fs(19), color=TXT2))]))
rows = [
    ['检查项', '结果'],
    ['在线设备总数', '298'],
    ['光谱仪 USB（FTDI VID_0403&PID_D493）', '在线  USB\\VID_0403&PID_D493\\SR-2357'],
    ['GPIB-USB-HS（VID_3923&PID_709B）', '在线  USB\\VID_3923&PID_709B\\0146E4A4'],
    ['仪器占用程序', '无（空闲）'],
    ['系统串口', '无 COM 口（RS232 未使用，SR430 走 GPIB）'],
]
sp.append(G.table(nid(), G.MARGIN, px(122),
                  [px(500), px(700)], rows,
                  row_h=px(56), head_fill=NAVY, body_fill=WHITE, band_fill=BG,
                  sz=fs(18), head_sz=fs(19)))
# 双卡：两条链路
y = px(122) + px(56) * 6 + px(18)
cw = (G.CW - px(20)) // 2
for idx, (t, d, col) in enumerate([
        ('链路 A · 单色仪', 'USB / FTDI D2XX\n不生成虚拟串口，实例 SR-2357', MAIN),
        ('链路 B · SR430', 'GPIB / GPIB0::8::INSTR\n经 NI GPIB-USB-HS 适配器', MBLUE)]):
    i = nid()
    x = G.MARGIN + idx * (cw + px(20))
    sp.append(G.rect(i, x, y, cw, px(104), BG, prst='roundRect',
                     adj='<a:gd name="adj" fmla="val 12000"/>', line=LINE))
    ps = [G.para(G.run(t, sz=fs(24), b=True, color=col))]
    for ln in d.split('\n'):
        ps.append(G.para(G.run(ln, sz=fs(17), color=TXT2)))
    sp.append(G.textbox(i + 1, x + px(20), y, cw - px(40), px(104), ps, anchor='ctr'))
sp += note_bar('两条链路均在线、无占用，具备连机测量条件。', 592, 60, NAVY, WHITE, 22)
sp += footer('检查脚本：py32/full_check.py（只读）', 3)
S.append(G.build_slide(sp))

# ======================= 04 单色仪识别与当前状态 =======================
sp = [G.rect(nid(), 0, 0, G.SW, G.SH, WHITE, prst='rect')]
sp += header('三、单色仪 Andor Shamrock SR-500i · 识别与当前状态')
rows = [
    ['项', '值', '返回码'],
    ['Initialize', '成功', '20202'],
    ['设备数', '1', '20202'],
    ['序列号', 'SR-2357', '20202'],
    ['焦距（EEPROM）', '0.4965 m（≈ 500 mm）', '20202'],
    ['EEPROM 角偏差 / 焦距倾斜', '-11.486 / -3.708', '20202'],
]
# 左栏：识别 + 当前状态；右栏：三个 KPI 竖排
LW = px(560)
sp.append(G.textbox(nid(), G.MARGIN, px(82), LW, px(26), [
    G.para(G.run('3.1  设备识别', sz=fs(22), b=True, color=MAIN))]))
sp.append(G.table(nid(), G.MARGIN, px(112), [px(300), px(170), px(90)], rows,
                  row_h=px(40), head_fill=NAVY, body_fill=WHITE, band_fill=BG,
                  sz=fs(16), head_sz=fs(17)))
sp.append(G.textbox(nid(), G.MARGIN, px(360), LW, px(26), [
    G.para(G.run('3.3  当前工作状态', sz=fs(22), b=True, color=MAIN))]))
rows2 = [
    ['项', '值'],
    ['当前光栅', '1'],
    ['转塔位', '1'],
    ['当前波长', '500.00 nm'],
    ['是否在零级', '否'],
    ['波长机构在位', '是'],
]
sp.append(G.table(nid(), G.MARGIN, px(390), [px(300), px(260)], rows2,
                  row_h=px(40), head_fill=MBLUE, body_fill=WHITE, band_fill=BG,
                  sz=fs(16), head_sz=fs(17)))
sp.append(G.textbox(nid(), G.MARGIN, px(390) + px(40) * 6 + px(8), LW, px(20), [
    G.para(G.run('装片数 2（转塔第 3 位空置）', sz=fs(15), color=TXT3))]))
# 右栏 KPI 竖排
RX = G.MARGIN + LW + px(20)
RW = G.CW - LW - px(20)
kpi = [('1', '当前光栅（标准值 1）'), ('500.00', '当前波长 nm（标准值 500 nm）'),
       ('20202', 'SDK 成功返回码')]
ky = px(112)
for v, lab in kpi:
    i = nid()
    sp.append(G.rect(i, RX, ky, RW, px(168), PBLUE, prst='roundRect',
                     adj='<a:gd name="adj" fmla="val 12000"/>'))
    sp.append(G.textbox(i + 1, RX, ky, RW, px(168), [
        G.para(G.run(v, sz=fs(72), b=True, color=NAVY), algn='ctr'),
        G.para(G.run(lab, sz=fs(17), color=TXT2), algn='ctr'),
    ], anchor='ctr'))
    ky += px(168) + px(16)
sp += footer('焦距 0.4965 m 与仪器型号 SR-500i 相符', 4)
S.append(G.build_slide(sp))

# ======================= 05 单色仪光学部件 =======================
sp = [G.rect(nid(), 0, 0, G.SW, G.SH, WHITE, prst='rect')]
sp += header('三、光学部件：光栅 / 狭缝 / 摆镜 / 滤光片轮')
sp.append(G.textbox(nid(), G.MARGIN, px(82), G.CW, px(28), [
    G.para(G.run('3.2  光栅（装片数 2，转塔第 3 位空置）', sz=fs(22), b=True, color=MAIN))]))
rows = [
    ['位', '刻线密度', '闪耀', '波长范围', 'home', 'offset', '返回码'],
    ['1', '1200 lines/mm', '300 nm', '0.0 ~ 1414.3 nm', '-14926', '-5', '20202'],
    ['2', '1200 lines/mm', '850 nm', '0.0 ~ 1414.5 nm', '752803', '0', '20202'],
]
sp.append(G.table(nid(), G.MARGIN, px(114),
                  [px(50), px(180), px(110), px(230), px(160), px(110), px(100)], rows,
                  row_h=px(46), head_fill=NAVY, body_fill=WHITE, band_fill=BG,
                  sz=fs(17), head_sz=fs(18)))
y = px(114) + px(46) * 3 + px(18)
cw = (G.CW - px(20)) // 2
left_rows = [
    ['索引', '在位', '宽度', '返回码'],
    ['1（侧入）', '是', '10.0 µm', '20202'],
    ['2（直入）', '否', '—', '20201'],
    ['3（侧出）', '否', '—', '20201'],
    ['4（直出）', '否', '—', '20201'],
]
sp.append(G.textbox(nid(), G.MARGIN, y, cw, px(26), [
    G.para(G.run('3.4  电动狭缝（1 侧入 / 2 直入 / 3 侧出 / 4 直出）', sz=fs(20), b=True, color=MAIN))]))
sp.append(G.table(nid(), G.MARGIN, y + px(30), [px(150), px(110), px(140), px(140)], left_rows,
                  row_h=px(42), head_fill=MBLUE, body_fill=WHITE, band_fill=BG,
                  sz=fs(17), head_sz=fs(18)))
x2 = G.MARGIN + cw + px(20)
right_rows = [
    ['位置', '在位', 'port', '返回码'],
    ['入口（1）', '否', '—', '20201'],
    ['出口（2）', '是', '侧出', '20202'],
]
sp.append(G.textbox(nid(), x2, y, cw, px(26), [
    G.para(G.run('3.5  摆镜（1-based；port 0 直通 / 1 侧出）', sz=fs(20), b=True, color=MAIN))]))
sp.append(G.table(nid(), x2, y + px(30), [px(150), px(110), px(140), px(140)], right_rows,
                  row_h=px(42), head_fill=MBLUE, body_fill=WHITE, band_fill=BG,
                  sz=fs(17), head_sz=fs(18)))
sp.append(G.textbox(nid(), x2, y + px(30) + px(42) * 3 + px(14), cw, px(60), [
    G.para(G.run('3.6  滤光片轮：在位，6 位，当前位置 1', sz=fs(18), color=TXT2)),
    G.para(G.run('各位名称 Filter 1 ~ Filter 6（默认名）', sz=fs(16), color=TXT3)),
]))
sp += note_bar('本机仅装 1 片电动狭缝（侧入）；入口摆镜未装（入口光路固定）。未装索引读取返回 20201 属正常。',
               588, 62, NAVY, WHITE, 20)
sp += footer('快门未装；附件在位；CCD 软限 直通口 180~1000 nm / 侧出口 0~2000 nm', 5)
S.append(G.build_slide(sp))

# ======================= 06 SR430 识别与参数 =======================
sp = [G.rect(nid(), 0, 0, G.SW, G.SH, WHITE, prst='rect')]
sp += header('四、多道定标器 Stanford Research SR430 · 识别与参数')
idn = [['项', '值'],
       ['资源名', 'GPIB0::8::INSTR'],
       ['识别串', 'Stanford_Research_Systems,SR430,s/n01108,ver111'],
       ['输出接口', 'GPIB（OUTP? = 1）']]
sp.append(G.table(nid(), G.MARGIN, px(96), [px(240), px(840)], idn,
                  row_h=px(42), head_fill=NAVY, body_fill=WHITE, band_fill=BG,
                  sz=fs(17), head_sz=fs(18)))
sp.append(G.textbox(nid(), G.MARGIN, px(276), G.CW, px(28), [
    G.para(G.run('4.2  参数读取（13 项全部成功）', sz=fs(22), b=True, color=MAIN))]))
rows_l = [
    ['参数', '命令', '值', '换算'],
    ['触发电平', 'TRLV?', '-0.200000 V', '—'],
    ['触发沿', 'TRSL?', '1', '下降沿'],
    ['鉴别器电平', 'DCLV?', '-0.002000 V', '—'],
    ['鉴别器沿', 'DCSL?', '1', '下降沿'],
    ['Bin 时钟源', 'BCLK?', '0', '内部'],
    ['Bin 宽度', 'BWTH?', '6', '1.28 µs'],
    ['记录长度', 'BREC?', '1', '1024 bins (1K)'],
]
rows_r = [
    ['参数', '命令', '值', '换算'],
    ['每轮记录数', 'RSCN?', '1000', '—'],
    ['触发偏置', 'BOFF?', '0', '—'],
    ['累加模式', 'ACMD?', '0', '加'],
    ['交替计数', 'TCNT?', '1', '—'],
    ['交替暂停', 'PTOG?', '0', '关'],
    ['辅助输出 AUX1', 'AUX1?', '0.000000 V', '—'],
    ['辅助输出 AUX2', 'AUX2?', '0.000000 V', '—'],
]
cw = (G.CW - px(24)) // 2
cols = [px(215), px(105), px(180), px(60)]
sp.append(G.table(nid(), G.MARGIN, px(310), cols, rows_l,
                  row_h=px(36), head_fill=MBLUE, body_fill=WHITE, band_fill=BG,
                  sz=fs(16), head_sz=fs(17)))
sp.append(G.table(nid(), G.MARGIN + cw + px(24), px(310), cols, rows_r,
                  row_h=px(36), head_fill=MBLUE, body_fill=WHITE, band_fill=BG,
                  sz=fs(16), head_sz=fs(17)))
sp += note_bar('触发电平 -0.200000 V、鉴别器电平 -0.002000 V —— 与标准配置一致。',
               604, 50, NAVY, WHITE, 21)
sp += footer('全部为带 ? 的查询命令，未发送任何设置类命令', 6)
S.append(G.build_slide(sp))

# ======================= 07 SR430 状态 =======================
sp = [G.rect(nid(), 0, 0, G.SW, G.SH, WHITE, prst='rect')]
sp += header('四、SR430 状态寄存器')
rows = [
    ['项', '命令', '值', '含义'],
    ['状态字节', '*STB?', '1', '正常'],
    ['事件寄存器', '*ESR?', '0', '无事件'],
    ['错误状态', 'ERRS?', '0', '无错误'],
    ['MCS 状态', 'MCSS?', '0', '未采集 / 空闲'],
]
sp.append(G.table(nid(), G.MARGIN, px(110), [px(240), px(200), px(160), px(560)], rows,
                  row_h=px(56), head_fill=NAVY, body_fill=WHITE, band_fill=BG,
                  sz=fs(19), head_sz=fs(20)))
y = px(110) + px(56) * 5 + px(30)
sp.append(G.textbox(nid(), G.MARGIN, y, G.CW, px(40), [
    G.para(G.run('4.3  状态结论', sz=fs(24), b=True, color=MAIN))]))
sp.append(G.textbox(nid(), G.MARGIN, y + px(44), G.CW, px(120), [
    G.para(G.run('SR430 通过 GPIB 识别正常，17 项参数全部读取成功，错误寄存器为 0，'
                 '未检出任何异常状态；当前处于空闲、可接收采集指令的状态。',
                 sz=fs(21), color=TXT2, ), line_spc=150000),
]))
sp += note_bar('无错误、无异常状态。', 588, 62, OKG, WHITE, 24)
sp += footer('识别串：Stanford_Research_Systems,SR430,s/n01108,ver111', 7)
S.append(G.build_slide(sp))

# ======================= 08 标准配置对照 =======================
sp = [G.rect(nid(), 0, 0, G.SW, G.SH, WHITE, prst='rect')]
sp += header('五、与标准配置逐项对照（12 项）')
sp.append(G.textbox(nid(), G.MARGIN, px(82), G.CW, px(28), [
    G.para(G.run('标准配置依据：PPT《光谱仪操作流程（20170422 更新）》第 7 页「按照上图选择硬件配置」',
                 sz=fs(17), color=TXT3))]))
items_l = [
    ['#', '项', '标准值', '实测值', '判定'],
    ['1', '仪器端口', 'GPIB', 'GPIB0 可用', '一致'],
    ['2', 'GPIB 资源名', 'GPIB0::8::INSTR', '地址 8 响应正常', '一致'],
    ['3', '触发电平', '-0.2 V', '-0.200000 V', '一致'],
    ['4', '触发沿', '下降沿', '下降沿', '一致'],
    ['5', '鉴别器电平', '-0.002 V', '-0.002000 V', '一致'],
    ['6', '鉴别器触发沿', '下降沿', '下降沿', '一致'],
]
items_r = [
    ['#', '项', '标准值', '实测值', '判定'],
    ['7', '单色仪设备号', '0', '设备数 1（device 0）', '一致'],
    ['8', '光栅', '1', '1', '一致'],
    ['9', '摆镜', '侧出', '侧出（port = 1）', '一致'],
    ['10', '波长', '500 nm', '500.00 nm', '一致'],
    ['11', '狭缝（侧入）', '10 µm', '10.0 µm', '一致'],
    ['12', 'filter', '1', '1', '一致'],
]
cw = (G.CW - px(24)) // 2          # 588px，表格列宽之和必须 <= 588
cols = [px(44), px(150), px(160), px(174), px(60)]
sp.append(G.table(nid(), G.MARGIN, px(118), cols, items_l,
                  row_h=px(48), head_fill=NAVY, body_fill=WHITE, band_fill=BG,
                  sz=fs(15), head_sz=fs(16)))
sp.append(G.table(nid(), G.MARGIN + cw + px(24), px(118), cols, items_r,
                  row_h=px(48), head_fill=NAVY, body_fill=WHITE, band_fill=BG,
                  sz=fs(15), head_sz=fs(16)))
# 12/12 巨型锚点
y = px(118) + px(48) * 7 + px(20)
sp.append(G.rect(nid(), G.MARGIN, y, G.CW, px(150), PBLUE, prst='roundRect',
                 adj='<a:gd name="adj" fmla="val 12000"/>'))
sp.append(G.textbox(nid(), G.MARGIN, y, G.CW, px(150), [
    G.para(G.run('12 / 12', sz=fs(72), b=True, color=NAVY), algn='ctr'),
    G.para(G.run('全部一致 —— 仪器现处于标准配置状态', sz=fs(24), b=True, color=TXT), algn='ctr'),
], anchor='ctr'))
sp += footer('实测时间 2026-09-20；全程只读，未改变仪器状态', 8)
S.append(G.build_slide(sp))

# ======================= 09 遗留项与检查方法 =======================
sp = [G.rect(nid(), 0, 0, G.SW, G.SH, WHITE, prst='rect')]
sp += header('六、遗留项（本次未覆盖）与检查方法')
rows = [
    ['项', '原因', '后续方式'],
    ['PMT 高压电源（SR-ASZ-0053）实物核对', '已完成（照片确认面板丝印）', '—'],
    ['MCC DAQ 型号 / Board # / 用途', '工程源码零依赖；本机 cb.cfg 不存在', '若确需使用，先在 InstaCal 中查验'],
    ['光栅镀层（coating）', 'Andor API 不提供该字段', '光栅铭牌 / 厂商配置单'],
    ['滤光片 6 位实际镜片', '仪器内仅存默认名称', '拆看 / 采购单'],
    ['端到端实测谱图', '需 HiPIMS 实际放电', '实验时执行，与历史数据趋势对比'],
]
sp.append(G.table(nid(), G.MARGIN, px(100), [px(400), px(370), px(430)], rows,
                  row_h=px(52), head_fill=NAVY, body_fill=WHITE, band_fill=BG,
                  sz=fs(17), head_sz=fs(18)))
y = px(100) + px(52) * 6 + px(22)
sp.append(G.textbox(nid(), G.MARGIN, y, G.CW, px(30), [
    G.para(G.run('七、检查方法与可复现性', sz=fs(24), b=True, color=MAIN))]))
sp.append(G.textbox(nid(), G.MARGIN, y + px(36), G.CW, px(112), [
    G.para(G.run('脚本：py32 目录下的 full_check.py（32 位 Python，因 ShamrockCIF.dll 与 gpib-32.dll 均为 32 位）',
                 sz=fs(19), color=TXT2)),
    G.para(G.run('全程只读：仅调用 ShamrockGet* / Shamrock*IsPresent 与 SR430 的 *? 查询命令，'
                 '不发送任何设置类命令（不发 CLRS / SSCN / Set*），不改变仪器状态、不清除仪器内存数据。',
                 sz=fs(19), color=TXT2), line_spc=150000),
    G.para(G.run('检查前请确认 LabVIEW / 寿命测量程序已退出（设备独占）；脚本会自动检测并报告占用情况。',
                 sz=fs(17), color=TXT3)),
]))
sp += note_bar('结论：可投入测量使用；端到端谱图验证待 HiPIMS 放电时执行。', 588, 62, NAVY, WHITE, 22)
sp += footer('原始输出：总检原始输出.txt', 9)
S.append(G.build_slide(sp))


if __name__ == '__main__':
    out = os.path.join(r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\组会汇报',
                       '组会汇报_光谱仪器系统总检报告.pptx')
    p = G.write_pptx(out, S)
    print('%-56s %8d B, %d 页' % (p, os.path.getsize(p), len(S)))
