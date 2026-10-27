# -*- coding: utf-8 -*-
"""拆分图 2/2：硬件与网络拓扑（仪器连接 / 信号 / 控制 / 触发）。

与 gen_software.py 共用 diagram_kit，保证画布、配色、卡片、箭头、分层节奏完全一致。
布局策略：主机(左上) / PMT 高压(右上) / 仪器链(下方横排) 三层 band；
控制线统一走 band 间的"干线空白槽"做正交折线，避免长斜线穿框与交叉。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import diagram_kit as K

# ---------- 画布 ----------
p = K.open_svg()
K.header(p, '等离子体发射光谱采集系统 · 硬件与网络拓扑',
         '工控机 ↔ 单色仪 / 定标器 / 高压 / 放电电源 · USB · GPIB · AUX 模拟控制')
K.legend(p, [('solid', '信号 / 控制连接'), ('dash', '外部触发')])

# ---------- ① 控制主机 ----------
K.band(p, 40, 70, 380, 170, '#e3f2fd', '#1565c0', 1,
       '工控机 Lab PC · i5-4210U / 8GB', title_size=14)
K.card(p, 60, 100, 340, 46, 'sp_gui.py（64 位）', '界面 · 6 阶段 11 页', '#1565c0')
K.card(p, 60, 156, 340, 46, 'spectro_daemon.py（32 位）', '独占 USB · 命令队列 · 看门狗', '#8e24aa')
K.label(p, 60, 224, 'USB/FTDI → 单色仪 · GPIB → SR430', anchor='start', size=11)
K.label(p, 60, 240, '两进程仅经 TCP 127.0.0.1:47653 通信', anchor='start', size=11)

# ---------- ② PMT 高压 ----------
K.band(p, 1150, 60, 260, 150, '#f3e5f5', '#8e24aa', 2, 'PMT 高压', title_size=14)
K.card(p, 1170, 100, 220, 80, 'SR-ASZ-0053', 'AUX2 0–9V ⇒ ≤1250V', '#8e24aa')

# ---------- ③ 仪器链 ----------
K.band(p, 40, 290, 1520, 150, '#fce4ec', '#d81b60', 3,
       '仪器链 · 光源 → 分光 → 探测 → 计数', title_size=14)
inst = [
    (84,   220, 'Ascent 60K 放电电源', 'HiPIMS · 800V / 150A'),
    (326,  220, 'HiPIMS 靶 / 等离子体', 'Ar/N₂ 放电发光'),
    (568,  220, '收光镜 + 光纤', 'ME-OPT-0007'),
    (810,  220, 'Andor Shamrock SR-500i', '500mm · 双光栅 · 电动狭缝'),
    (1052, 220, 'PMT', 'R928 · SR-ASM-0047'),
    (1294, 220, 'Stanford SR430', '1024-bin · 门控计数'),
]
CY, CH = 324, 80
for (x, w, l1, l2) in inst:
    K.card(p, x, CY, w, CH, l1, l2, '#d81b60')
# 光路主链：仪器相邻节点间水平箭头（y=卡片中心，落在节点间隙不压框）
for i in range(len(inst) - 1):
    x1 = inst[i][0] + inst[i][1]
    x2 = inst[i + 1][0]
    y = CY + CH / 2
    K.arrow(p, [(x1, y), (x2, y)])

# ---------- 控制 / 通信线（走 band 间干线空白，正交折线） ----------
# USB：主机 → 单色仪（n4 中心 920）
K.arrow(p, [(300, 240), (300, 265), (920, 265), (920, 290), (920, CY)])
K.label(p, 470, 258, 'USB / FTDI', color='#455a64')
# GPIB：主机 → SR430（n6 中心 1404）
K.arrow(p, [(360, 240), (360, 278), (1404, 278), (1404, 290), (1404, CY)])
K.label(p, 720, 271, 'GPIB · gpib-32.dll', color='#455a64')
# AUX2：主机 → 高压（水平直连）
K.arrow(p, [(420, 150), (1150, 150)])
K.label(p, 640, 142, 'AUX2 模拟输出', color='#455a64')
# 高压 → PMT（红实线；绕开干线，从仪器链顶横入 PMT 顶）
K.arrow(p, [(1280, 180), (1280, 290), (1162, 290), (1162, CY)], hot_solid=True)
K.label(p, 1300, 248, '高压供电', color=K.EDGE_HOT)
# 外部触发：Ascent → SR430（虚线；绕仪器链下方空白，从 SR430 底部接入）
K.arrow(p, [(194, CY + CH), (194, 460), (1404, 460), (1404, CY + CH)], dashed=True)
K.label(p, 560, 452, '外部触发（Ascent → SR430）', color=K.EDGE_HOT)

# ---------- 注释区 2×2 ----------
nx, ny, nw, nh = 30, 490, 1540, 360
p.append('<rect x="%d" y="%d" width="%d" height="%d" rx="12" ry="12" fill="#eceff1" '
         'stroke="#78909c" stroke-width="1.5"/>' % (nx, ny, nw, nh))
p.append('<line x1="800" y1="%d" x2="800" y2="%d" stroke="#b0bec5" stroke-width="1"/>'
         % (ny + 16, ny + nh - 16))
p.append('<line x1="%d" y1="670" x2="%d" y2="670" stroke="#cfd8dc" stroke-width="1"/>'
         % (nx + 16, nx + nw - 16))

blocks = [
    (48, 510, '① 光路与信号链', [
        "Ascent 60K 放电 → 靶面等离子体发光 → 收光镜收集 → 光纤传输",
        "→ 入射缝 → 光栅分光 → 出射缝 → PMT 光电转换 → SR430 门控计数",
        "→ GPIB 回传 PC。",
        "单色仪 Czerny-Turner：f=500mm，双光栅，电动狭缝 + 滤光片轮。",
    ]),
    (818, 510, '② 通信与接口', [
        "USB / FTDI：主机控单色仪（波长 / 光栅 / 狭缝），daemon 独占。",
        "GPIB（gpib-32.dll）：主机 ⇄ SR430，读写计数与状态。",
        "AUX1：触发 / 门控（内部自触发为下降沿）；AUX2：模拟输出控高压。",
        "两进程仅经 TCP 127.0.0.1:47653 通信，GUI 不直连仪器。",
    ]),
    (48, 690, '③ 安全铁律', [
        "AUX1 / AUX2 严禁互换 —— 互换会烧 PMT。",
        "Local（面板电位器）下停程序 / 停 daemon 都不撤销真实高压，收仪器前必须看面板表。",
        "降光靠关小入缝 / 加 ND / 降高压，不靠调 BWTH；600nm 以上先做阶次分离。",
    ]),
    (818, 690, '④ 关键参数', [
        "SR-500i：500mm Czerny-Turner，1200 l/mm @300/850nm，波长 200–800nm",
        "SR430：1024 bin，T_BIN = 1.31072ms；PMT R928 响应截止 ≈900nm",
        "高压 AUX2 上限 9.05V ⇒ ≤1250V；SDK / 驱动均为 32 位",
    ]),
]
for (bx, by, title, lines) in blocks:
    p.append('<text x="%d" y="%d" font-size="14.5" font-weight="bold" fill="#0d1b2a">%s</text>'
             % (bx, by, K.esc(title)))
    ty = by + 28
    for ln in lines:
        p.append('<text x="%d" y="%d" font-size="12.5" fill="#37474f">%s</text>'
                 % (bx, ty, K.esc(ln)))
        ty += 22

K.write_outputs(p, os.path.dirname(os.path.abspath(__file__)), '硬件拓扑图')
