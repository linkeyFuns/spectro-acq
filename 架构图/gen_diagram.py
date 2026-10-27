# -*- coding: utf-8 -*-
"""离线生成光谱仪软件概念图（SVG），16:9，不依赖任何网络资源。"""
import os
from collections import defaultdict

W, H = 1600, 900

# 层容器 + 节点（程序化均分横向坐标）
BANDS = [
    dict(key='gui', title='展示层 · 64位 Python 3.13（界面）', fill='#e3f2fd', stroke='#1565c0', y=54, h=96,
         nodes=[('gui_sup', 'sp_style / sp_uistate', '样式常量 · 单向数据流', False),
                ('gui_main', 'sp_gui.py 主界面', '6阶段11页 · 状态灯 · 进度条', True),
                ('gui_cfg', 'sp_config', '配置导入 / 导出', False)]),
    dict(key='proto', title='进程间协议', fill='#fff3e0', stroke='#ef6c00', y=156, h=96, maxw=560,
         nodes=[('proto', 'TCP 127.0.0.1:47653', 'JSON 一行一事件 · 认证 · 串行队列 · 看门狗', False)]),
    dict(key='back', title='后端常驻 · 32位 Python（守护进程 + 引擎）', fill='#f3e5f5', stroke='#8e24aa', y=258, h=96,
         nodes=[('daemon', 'spectro_daemon.py', 'Hub：事件广播 + 命令队列', False),
                ('worker', 'sp_worker.py', '@command 命令注册表（核心引擎）', True),
                ('lock', 'sp_lock', '单实例锁 · 看门狗', False)]),
    dict(key='dom', title='领域支撑模块 · 32位（两侧共享）', fill='#e8f5e9', stroke='#2e7d32', y=360, h=96,
         nodes=[('optics', 'sp_optics', '出口缝刻度 · 工作模式', False),
                ('bins', 'sp_bins', '1024-bin 读数唯一实现', False),
                ('cal', 'sp_wavelength_cal', 'Hg / Ar 波长标定', False),
                ('peaks', 'sp_peaks', '峰位 · FWHM · 显著性', False),
                ('base', 'sp_paths / sp_log', '路径唯一来源 · 统一日志', False)]),
    dict(key='hw', title='仪器层 · 硬件', fill='#fce4ec', stroke='#d81b60', y=462, h=96, nh=62, ny=30,
         nodes=[('mono', 'Andor Shamrock SR-500i', '单色仪 USB / FTDI', False),
                ('sr430', 'Stanford SR430', '多通道定标器 GPIB', False),
                ('hv', 'PMT 高压电源', 'AUX2 模拟输出遥控', False),
                ('pwr', 'Ascent 60K 放电电源', 'HiPIMS 触发源', False)]),
    dict(key='data', title='数据产物', fill='#ede7f6', stroke='#5e35b1', y=564, h=96,
         nodes=[('js', '基线 · 光学条件 JSON', '暗本底基线 · GUI 读/导出', False),
                ('csv', '波长 / 时间扫描谱 CSV', 'spectrum_ / timescan_', False),
                ('logf', '诊断 / 业务日志', '日志 / 操作日志.md', False)]),
]

EDGES = [
    ('gui_sup', 'gui_main', False, ''),
    ('gui_cfg', 'gui_main', False, ''),
    ('gui_main', 'proto', False, ''),
    ('proto', 'daemon', False, ''),
    ('daemon', 'worker', False, ''),
    ('worker', 'lock', False, ''),
    ('worker', 'optics', False, ''),
    ('worker', 'bins', False, ''),
    ('worker', 'cal', False, ''),
    ('worker', 'peaks', False, ''),
    ('worker', 'base', False, ''),
    ('worker', 'mono', False, ''),
    ('worker', 'sr430', False, ''),
    ('worker', 'hv', False, ''),
    ('worker', 'csv', False, ''),
    ('worker', 'js', False, ''),
    ('pwr', 'sr430', True, ''),
    ('base', 'logf', False, ''),
]

# ---------- 布局节点 ----------
NODE = {}
BX0, BW = 30, W - 60          # band 容器
MX = 44                        # 节点左右内边距
GAP = 22
for bi, b in enumerate(BANDS, 1):
    y, h = b['y'], b['h']
    ns = b['nodes']
    nh = b.get('nh', 54)
    ny = b['y'] + b.get('ny', 34)
    if b.get('maxw'):
        nw = min(b['maxw'], BW - 2 * MX)
        x0 = BX0 + (BW - nw) / 2
        for (nid, l1, l2, hl) in ns:
            NODE[nid] = (nid, x0, ny, nw, nh, l1, l2, b['stroke'], hl)
    else:
        inner = (BW - 2 * MX) - (len(ns) - 1) * GAP
        nw = inner / len(ns)
        x = BX0 + MX
        for (nid, l1, l2, hl) in ns:
            NODE[nid] = (nid, x, ny, nw, nh, l1, l2, b['stroke'], hl)
            x += nw + GAP


def cx(n):
    return n[1] + n[3] / 2


def cy(n):
    return n[2] + n[4] / 2


BANDY = {b['key']: b['y'] for b in BANDS}


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ---------- 连线路由 ----------
# 短边（相邻层）直接箭头；跨层（跳过整层）走两侧空白槽位，避免穿过节点框
down_groups = defaultdict(list)
for (a, b, _d, _l) in EDGES:
    na, nb = NODE[a], NODE[b]
    if nb[2] >= na[2] + na[4] - 1:
        down_groups[a].append(b)

start_x = {}
for a, targets in down_groups.items():
    if len(targets) <= 1:
        continue
    order = sorted(targets, key=lambda t: cx(NODE[t]))
    n = len(targets)
    aw, ax = NODE[a][3], NODE[a][1]
    xs = [ax + aw * (i + 1) / (n + 1) for i in range(n)]
    for rank, t in enumerate(order):
        start_x[(a, t)] = xs[rank]

# 跨层长边 -> 走左右空白槽（band 容器内侧留了 ~44px 留白，不碰任何节点）
LONG = {}
long_edges = [(a, b) for (a, b, _d, _l) in EDGES
              if NODE[b][2] - (NODE[a][2] + NODE[a][4]) >= 100]
left_e = [e for e in long_edges if cx(NODE[e[1]]) < W / 2]
right_e = [e for e in long_edges if cx(NODE[e[1]]) >= W / 2]
for i, (a, b) in enumerate(left_e):
    LONG[(a, b)] = (44 + i * 9, 'L')
for i, (a, b) in enumerate(right_e):
    LONG[(a, b)] = (1552 - i * 9, 'R')


def route(a, b):
    na, nb = NODE[a], NODE[b]
    ax, ay, aw, ah = na[1], na[2], na[3], na[4]
    bx, by, bw, bh = nb[1], nb[2], nb[3], nb[4]
    if (a, b) in start_x:                      # worker 分散起点
        return start_x[(a, b)], ay + ah, cx(nb), by
    if nb[2] >= ay + ah - 1:                    # 向下
        return cx(na), ay + ah, cx(nb), by
    if by + bh <= ay + 1:                       # 向上
        return cx(na), ay, cx(nb), by + bh
    if bx >= ax + aw - 1:                       # 右向
        return ax + aw, cy(na), bx, cy(nb)
    return ax, cy(na), bx + bw, cy(nb)           # 左向


def route_long(a, b, gx, side):
    s, t = NODE[a], NODE[b]
    scx = cx(s)
    sb = s[2] + s[4]                            # 源底部
    tcy = cy(t)                                 # 目标中心高
    tx = t[1] if side == 'L' else t[1] + t[3]    # 目标左/右缘
    turn = sb + 4                               # 源底部空白条内转折
    return [(scx, sb), (scx, turn), (gx, turn), (gx, tcy), (tx, tcy)]


parts = []
parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" font-family="Microsoft YaHei, SimHei, sans-serif">' % (W, H, W, H))
parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
parts.append(
    '<defs>'
    '<filter id="sh" x="-20%%" y="-20%%" width="140%%" height="140%%">'
    '<feDropShadow dx="0" dy="1.5" stdDeviation="2" flood-color="#000000" flood-opacity="0.16"/>'
    '</filter>'
    '<marker id="ah" markerWidth="9" markerHeight="9" refX="7" refY="3" orient="auto" '
    'markerUnits="strokeWidth"><path d="M0,0 L7,3 L0,6 Z" fill="#546e7a"/></marker>'
    '<marker id="ahd" markerWidth="9" markerHeight="9" refX="7" refY="3" orient="auto" '
    'markerUnits="strokeWidth"><path d="M0,0 L7,3 L0,6 Z" fill="#d81b60"/></marker>'
    '</defs>'
)

# ---------- Header ----------
parts.append('<text x="34" y="28" font-size="22" font-weight="bold" fill="#0d1b2a">'
             '等离子体发射光谱采集系统 · 软件架构概念图</text>')
parts.append('<text x="34" y="46" font-size="12.5" fill="#546e7a">'
             '64 位界面 ↔ 32 位常驻后端 · 经 TCP / JSON 事件总线通信</text>')
# 图例（右上）
lx = 1180
parts.append('<line x1="%d" y1="22" x2="%d" y2="22" stroke="#546e7a" stroke-width="2" marker-end="url(#ah)"/>'
             % (lx, lx + 46))
parts.append('<text x="%d" y="26" font-size="12" fill="#455a64">调用 / 数据驱动</text>' % (lx + 54))
parts.append('<line x1="%d" y1="40" x2="%d" y2="40" stroke="#d81b60" stroke-width="2" '
             'stroke-dasharray="7,5" marker-end="url(#ahd)"/>' % (lx, lx + 46))
parts.append('<text x="%d" y="44" font-size="12" fill="#455a64">外部触发（虚线）</text>' % (lx + 54))

# ---------- Bands ----------
for bi, b in enumerate(BANDS, 1):
    x, y, w, h = BX0, b['y'], BW, b['h']
    parts.append('<rect x="%d" y="%d" width="%d" height="%d" rx="12" ry="12" fill="%s" '
                 'stroke="%s" stroke-width="2" opacity="0.45"/>' % (x, y, w, h, b['fill'], b['stroke']))
    # 序号徽标
    bxc, byc = x + 22, y + 22
    parts.append('<circle cx="%d" cy="%d" r="13" fill="%s"/>' % (bxc, byc, b['stroke']))
    parts.append('<text x="%d" y="%d" font-size="15" font-weight="bold" fill="#ffffff" '
                 'text-anchor="middle">%d</text>' % (bxc, byc + 5, bi))
    parts.append('<text x="%d" y="%d" font-size="15" font-weight="bold" fill="%s">%s</text>'
                 % (x + 44, y + 22, b['stroke'], esc(b['title'])))

# ---------- Edges（先画，压在卡片下） ----------
for (a, b, dashed, label) in EDGES:
    col = "#d81b60" if dashed else "#78909c"
    mk = "ahd" if dashed else "ah"
    dash = ' stroke-dasharray="7,5"' if dashed else ""
    if (a, b) in LONG:                          # 跨层长边：走左右空白槽折线
        gx, side = LONG[(a, b)]
        pts = route_long(a, b, gx, side)
        d = "M" + " L".join("%.1f,%.1f" % p for p in pts)
        parts.append('<path d="%s" fill="none" stroke="%s" stroke-width="1.7" '
                     'marker-end="url(#%s)"%s/>' % (d, col, mk, dash))
        continue
    if (a, b) == ('pwr', 'sr430'):
        # 折线绕开 hv 节点：pwr 左缘 -> 上到仪器层顶部缝隙 -> 横 -> 下到 sr430 顶
        px = NODE['pwr'][1]
        py = cy(NODE['pwr'])
        sx = cx(NODE['sr430'])
        sty = NODE['sr430'][2]
        midy = BANDY['hw'] + 8
        d = "M%.1f,%.1f L%.1f,%.1f L%.1f,%.1f L%.1f,%.1f" % (px, py, px, midy, sx, midy, sx, sty)
        parts.append('<path d="%s" fill="none" stroke="%s" stroke-width="1.7" '
                     'marker-end="url(#%s)"%s/>' % (d, col, mk, dash))
        continue
    x1, y1, x2, y2 = route(a, b)
    parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="1.7" '
                 'marker-end="url(#%s)"%s/>' % (x1, y1, x2, y2, col, mk, dash))
    if label:
        mxx, myy = (x1 + x2) / 2, (y1 + y2) / 2
        lw = len(label) * 12 + 14
        parts.append('<rect x="%.1f" y="%.1f" width="%d" height="20" rx="4" fill="#ffffff" '
                     'stroke="%s" stroke-width="1" opacity="0.96"/>' % (mxx - lw / 2, myy - 10, lw, col))
        parts.append('<text x="%.1f" y="%.1f" font-size="12" fill="%s" text-anchor="middle">%s</text>'
                     % (mxx, myy + 5, col, esc(label)))

# ---------- Nodes ----------
for nid in NODE:
    nid, x, y, w, h, l1, l2, stroke, hl = NODE[nid]
    fill = '#f0f7ff' if (hl and stroke == '#1565c0') else ('#faf0ff' if hl else '#ffffff')
    sw = 3 if hl else 2
    parts.append('<rect x="%d" y="%d" width="%d" height="%d" rx="8" ry="8" fill="%s" '
                 'stroke="%s" stroke-width="%d" filter="url(#sh)"/>' % (x, y, w, h, fill, stroke, sw))
    parts.append('<text x="%d" y="%d" font-size="14.5" font-weight="bold" fill="%s" '
                 'text-anchor="middle">%s</text>' % (cx((nid, x, y, w, h)), y + (h / 2) - 4,
                                                     '#0d1b2a' if hl else '#1b2a41', esc(l1)))
    parts.append('<text x="%d" y="%d" font-size="11.5" fill="#62707b" text-anchor="middle">%s</text>'
                 % (cx((nid, x, y, w, h)), y + (h / 2) + 14, esc(l2)))

# ---------- Note（两栏 + 底部数据流小结） ----------
nx, ny, nw, nh = 30, 666, 1540, 210
parts.append('<rect x="%d" y="%d" width="%d" height="%d" rx="12" ry="12" fill="#eceff1" '
             'stroke="#78909c" stroke-width="1.5"/>' % (nx, ny, nw, nh))
# 左栏
lx0 = nx + 18
parts.append('<text x="%d" y="%d" font-size="14.5" font-weight="bold" fill="#0d1b2a">设计要点 · 双进程分离的根因</text>'
             % (lx0, ny + 30))
left = [
    "仪器 SDK（ShamrockCIF.dll / gpib-32.dll）均为 32 位，64 位 Python 无法加载 —— 这是",
    "界面与后端必须拆成两个进程的根本原因；两侧仅经 TCP 127.0.0.1:47653 的 JSON 事件",
    "流通信，禁止互相 import。后端常驻进程长期持有仪器连接，防单色仪休眠 / 摆镜失控。",
]
ty = ny + 56
for ln in left:
    parts.append('<text x="%d" y="%d" font-size="12.5" fill="#37474f">%s</text>' % (lx0, ty, esc(ln)))
    ty += 22
# 右栏
rx0 = nx + nw - 18 - 740
parts.append('<text x="%d" y="%d" font-size="14.5" font-weight="bold" fill="#0d1b2a">安全机制 · 高压三道闸</text>'
             % (rx0, ny + 30))
right = [
    "① 上限校验：AUX2_MAX_V ≈ 9.05V ⇒ 1250V，超限拒绝 + 红 issue，绝不写 AUX2；",
    "② Local 模式以界面登记值为准，不拿 AUX2 换算当高压显示（真实电压需人工看面板）；",
    "③ 看门狗：无客户端 8 秒自动归零防 PMT 空烧；长任务 / 光路监测进行中则让路不归零。",
]
ty = ny + 56
for ln in right:
    parts.append('<text x="%d" y="%d" font-size="12.5" fill="#37474f">%s</text>' % (rx0, ty, esc(ln)))
    ty += 22
# 竖分隔 + 横分隔
parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#b0bec5" stroke-width="1"/>'
             % (nx + nw / 2, ny + 14, nx + nw / 2, ny + nh - 14))
parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#cfd8dc" stroke-width="1"/>'
             % (nx + 16, ny + 122, nx + nw - 16, ny + 122))
# 底部数据流 + 职责边界（居中）
parts.append('<text x="%d" y="%d" font-size="12.5" fill="#263238" text-anchor="middle">'
             '<tspan font-weight="bold">数据流：</tspan>硬件触发 → SR430 定标 → 1024-bin 读数 → 峰提取 / 波长标定 → CSV 谱 + 基线 JSON；GUI 经协议实时读取 / 导出</text>'
             % (nx + nw / 2, ny + 148))
parts.append('<text x="%d" y="%d" font-size="12.5" fill="#263238" text-anchor="middle">'
             '<tspan font-weight="bold">职责边界：</tspan>界面只发命令与读状态，所有仪器动作由 32 位后端执行（改 worker 重启 daemon，改 GUI 重启界面）</text>'
             % (nx + nw / 2, ny + 172))

parts.append('</svg>')
svg = "\n".join(parts)

out_dir = os.path.dirname(os.path.abspath(__file__))
out_svg = os.path.join(out_dir, "整体架构图.svg")
out_html = os.path.join(out_dir, "整体架构图.html")
with open(out_svg, "w", encoding="utf-8") as f:
    f.write(svg)
with open(out_html, "w", encoding="utf-8") as f:
    f.write('<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0">'
            + svg + '</body></html>')
print("written:", out_svg, "len=", len(svg))
