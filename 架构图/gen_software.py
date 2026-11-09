# -*- coding: utf-8 -*-
"""拆分图 1/2：纯软件架构（不含硬件）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import diagram_kit as K

BX0, BW = 30, 1540

BANDS = [
    dict(key='gui', title='展示层 · 64 位 Python 3.13（界面）',
         fill='#e3f2fd', stroke='#1565c0', y=62, h=96,
         nodes=[('uist', 'sp_uistate', '单向数据流 · 快照 / 渲染', False),
                ('main', 'sp_gui.py 主界面', '6 阶段 11 页 · 事件分发', True),
                ('style', 'sp_style', '样式常量 · 字号白名单', False),
                ('cfg', 'sp_config', '配置导入 / 导出', False)]),
    dict(key='proto', title='进程间协议',
         fill='#fff3e0', stroke='#ef6c00', y=182, h=96, maxw=560,
         nodes=[('proto', 'TCP 127.0.0.1:47653',
                 'JSON 一行一事件 · 认证 · 串行队列 · 看门狗', False)]),
    dict(key='back', title='后端常驻 · 32 位 Python（守护进程 + 引擎）',
         fill='#f3e5f5', stroke='#8e24aa', y=302, h=96,
         nodes=[('daemon', 'spectro_daemon.py', 'Hub：事件广播 + 命令队列', False),
                ('worker', 'sp_worker.py', '@command 命令注册表（核心引擎）', True),
                ('lock', 'sp_lock', '单实例锁 · 看门狗', False)]),
    dict(key='dom', title='领域支撑模块 · 32 位',
         fill='#e8f5e9', stroke='#2e7d32', y=422, h=96,
         nodes=[('optics', 'sp_optics', '光学件量程 · 模式', False),
                ('bins', 'sp_bins', '1024-bin 读数', False),
                ('cal', 'sp_wavelength_cal', 'Hg / Ar 标定', False),
                ('peaks', 'sp_peaks', '峰位 · FWHM · 显著性', False),
                ('curve', 'sp_curve', '曲线几何', False),
                ('paths', 'sp_paths / sp_log', '路径 · 日志唯一来源', False)]),
    dict(key='data', title='数据与持久化',
         fill='#ede7f6', stroke='#5e35b1', y=542, h=96,
         nodes=[('json', '暗本底基线 / 光学条件 JSON', '任务内快照 · 条件核对', False),
                ('csvf', '波长 / 时间扫描谱 CSV', 'spectrum_ / timescan_ · cps_sigma', False),
                ('logf', '诊断 / 业务日志', '日志 / 操作日志.md', False)]),
]

EDGES = [
    ('uist', 'main', False),
    ('style', 'main', False),
    ('cfg', 'main', False),
    ('main', 'proto', False),
    ('proto', 'daemon', False),
    ('daemon', 'worker', False),
    ('worker', 'lock', False),
    ('worker', 'optics', False),
    ('worker', 'bins', False),
    ('worker', 'cal', False),
    ('worker', 'peaks', False),
    ('worker', 'curve', False),
    ('worker', 'paths', False),
    ('paths', 'logf', False),
    ('worker', 'json', False),
    ('worker', 'csvf', False),
    ('worker', 'logf', False),
]

NODE = K.layout_bands(BANDS, BX0, BW)
start_x, LONG = K.build_router(NODE, EDGES)

p = K.open_svg()
K.header(p, '等离子体发射光谱采集系统 · 软件架构（纯软件栈）',
         '64 位界面 ↔ 32 位常驻后端 · 领域支撑模块与数据持久化 · 不含仪器硬件')
K.legend(p, [('solid', '调用 / 数据流')])

for bi, b in enumerate(BANDS, 1):
    K.band(p, BX0, b['y'], BW, b['h'], b['fill'], b['stroke'], bi, b['title'])

K.draw_edges(p, NODE, EDGES, start_x, LONG)

for nid in NODE:
    nid, x, y, w, h, l1, l2, stroke, hl = NODE[nid]
    fill = '#f0f7ff' if (hl and stroke == '#1565c0') else ('#faf0ff' if hl else '#ffffff')
    K.card(p, x, y, w, h, l1, l2, stroke, hl=hl, fill=fill)

# ---------- 注释区 ----------
nx, ny, nw, nh = 30, 660, 1540, 214
p.append('<rect x="%d" y="%d" width="%d" height="%d" rx="12" ry="12" fill="#eceff1" '
         'stroke="#78909c" stroke-width="1.5"/>' % (nx, ny, nw, nh))
lx0 = nx + 18
p.append('<text x="%d" y="%d" font-size="14.5" font-weight="bold" fill="#0d1b2a">'
         '设计要点 · 双进程分离的根因</text>' % (lx0, ny + 30))
left = [
    "仪器 SDK（ShamrockCIF.dll / gpib-32.dll）均为 32 位，64 位 Python 无法加载 ——",
    "这是界面与后端必须拆成两个进程的根本原因；两侧仅经 TCP 127.0.0.1:47653",
    "的 JSON 事件流通信，禁止互相 import。后端常驻长期持有仪器连接，防单色仪休眠。",
]
ty = ny + 56
for ln in left:
    p.append('<text x="%d" y="%d" font-size="12.5" fill="#37474f">%s</text>'
             % (lx0, ty, K.esc(ln)))
    ty += 22

rx0 = nx + nw - 18 - 740
p.append('<text x="%d" y="%d" font-size="14.5" font-weight="bold" fill="#0d1b2a">'
         '单向数据流 · 职责边界</text>' % (rx0, ny + 30))
right = [
    "① 界面只发命令与读状态（事实源 → UiState 快照 → render 映射，禁止到处 configure）；",
    "② 所有仪器动作由 32 位后端执行，界面零直连硬件；",
    "③ 改 worker 重启 daemon，改 GUI 重启界面进程（旧进程跑旧逻辑且无提示）。",
]
ty = ny + 56
for ln in right:
    p.append('<text x="%d" y="%d" font-size="12.5" fill="#37474f">%s</text>'
             % (rx0, ty, K.esc(ln)))
    ty += 22

p.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#b0bec5" stroke-width="1"/>'
         % (nx + nw / 2, ny + 14, nx + nw / 2, ny + 106))
p.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#cfd8dc" stroke-width="1"/>'
         % (nx + 16, ny + 124, nx + nw - 16, ny + 124))
p.append('<text x="%d" y="%d" font-size="12.5" fill="#263238" text-anchor="middle">'
         '<tspan font-weight="bold">数据流：</tspan>'
         'GUI 发命令 → daemon 入队 → worker 执行 → 领域模块计算 → CSV / JSON / 日志；事件反向广播回 GUI 渲染</text>'
         % (nx + nw / 2, ny + 152))
p.append('<text x="%d" y="%d" font-size="12.5" fill="#263238" text-anchor="middle">'
         '<tspan font-weight="bold">模块边界：</tspan>'
         'sp_peaks 为峰位 / FWHM / 显著性唯一实现，sp_bins 为 1024-bin 读数唯一实现，sp_paths 为路径与时间戳唯一来源</text>'
         % (nx + nw / 2, ny + 178))

K.write_outputs(p, os.path.dirname(os.path.abspath(__file__)), '软件架构图')
