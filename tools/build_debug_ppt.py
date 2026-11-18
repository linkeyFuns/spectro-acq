# -*- coding: utf-8 -*-
"""生成《光谱仪调试说明书》7 页汇报版。

做法：
  1) 纯标准库生成 2000×1000 SVG（学术蓝，正文图由脚本产出，可复现）；
  2) Inkscape 渲染 PNG；
  3) 以现有 7 页北大红模板 pptx 为骨架，替换每页标题与整页图。
"""
import os, csv, math, shutil, statistics, subprocess, sys

ROOT = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24'
OUT_DIR = os.path.join(ROOT, '图示', '调试说明书_20261031')
TPL = os.path.join(ROOT, '诊断报告_20261031_汇报.pptx')
OUT_PPT = os.path.join(ROOT, '光谱仪调试说明书_20261031_汇报.pptx')
DARK1 = os.path.join(ROOT, '现场验证_SR430快照',
                     'darkscan_200-700nm_step1nm_bwth14_20261031162715.csv')
DARK2 = os.path.join(ROOT, '现场验证_SR430快照',
                     'darkscan_200-700nm_step1nm_bwth14_20261031164347.csv')

W, H = 2000, 1000
FONT = 'Microsoft YaHei'
MONO = 'Consolas'

INK = '#1F2329'
SUB = '#5B6672'
MUTE = '#8A94A0'
BLUE_D = '#1F4E79'
BLUE = '#2E75B6'
BLUE_L = '#9DC3E6'
BLUE_XL = '#EAF2FA'
PANEL = '#FBFCFE'
BORDER = '#DCE4EE'
WHITE = '#FFFFFF'
TEAL = '#2F7D7D'
AMBER = '#B7791F'
AMBER_L = '#FDF6E8'


def esc(s):
    return (str(s).replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;'))


def t(x, y, s, size=26, color=INK, bold=False, anchor='start', font=FONT,
      opacity=1.0, ls=None):
    anchor = {'right': 'end', 'center': 'middle', 'left': 'start'}.get(anchor, anchor)
    extra = ' letter-spacing="%s"' % ls if ls else ''
    return ('<text x="%s" y="%s" font-family="%s" font-size="%s" fill="%s" '
            'font-weight="%s" text-anchor="%s" opacity="%s"%s>%s</text>'
            % (x, y, font, size, color, '700' if bold else '400', anchor,
               opacity, extra, esc(s)))


def rect(x, y, w, h, fill, stroke=None, rx=0, sw=1.5, opacity=1.0):
    st = (' stroke="%s" stroke-width="%s"' % (stroke, sw)) if stroke else ''
    return ('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" fill="%s"%s '
            'opacity="%s"/>' % (x, y, w, h, rx, fill, st, opacity))


def line(x1, y1, x2, y2, color=BORDER, sw=2, dash=None, opacity=1.0):
    d = (' stroke-dasharray="%s"' % dash) if dash else ''
    return ('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" '
            'stroke-width="%s"%s opacity="%s"/>'
            % (x1, y1, x2, y2, color, sw, d, opacity))


def poly(points, color=BLUE, sw=3, dash=None, fill='none', opacity=1.0):
    d = (' stroke-dasharray="%s"' % dash) if dash else ''
    pts = ' '.join('%.1f,%.1f' % p for p in points)
    return ('<polyline points="%s" fill="%s" stroke="%s" stroke-width="%s"%s '
            'opacity="%s"/>' % (pts, fill, color, sw, d, opacity))


def circle(x, y, r, fill=BLUE, stroke=None, sw=1.5):
    st = (' stroke="%s" stroke-width="%s"' % (stroke, sw)) if stroke else ''
    return '<circle cx="%s" cy="%s" r="%s" fill="%s"%s/>' % (x, y, r, fill, st)


def panel(x, y, w, h, title=None, sub=None):
    out = [rect(x, y, w, h, PANEL, BORDER, rx=10)]
    if title:
        out.append(t(x + 24, y + 42, title, 30, BLUE_D, True))
    if sub:
        out.append(t(x + 24, y + 72, sub, 20, SUB))
    return out


def card(x, y, w, h, accent=BLUE, fill=WHITE, rx=8):
    return [rect(x, y, w, h, fill, BORDER, rx=rx),
            rect(x, y, 7, h, accent, rx=3)]


def table(x, y, col_w, rows, row_h=58, fs=22, hfs=22, header=BLUE_D,
          aligns=None, mono_cols=(), row_heights=None, body_colors=None):
    out = []
    n = len(rows[0])
    aligns = aligns or ['left'] * n
    tw = sum(col_w)
    yy = y
    for ri, row in enumerate(rows):
        hh = row_heights[ri] if row_heights else row_h
        fill = header if ri == 0 else (WHITE if ri % 2 else '#F7FAFD')
        out.append(rect(x, yy, tw, hh, fill, BORDER, sw=1))
        xx = x
        for ci, cell in enumerate(row):
            col = WHITE if ri == 0 else INK
            if body_colors and ri > 0 and body_colors.get((ri, ci)):
                col = body_colors[(ri, ci)]
            fnt = MONO if (ri > 0 and ci in mono_cols) else FONT
            size = hfs if ri == 0 else fs
            # 支持 \n 换行
            lines = str(cell).split('\n')
            line_h = size * 1.28
            y0 = yy + hh / 2 - (len(lines) - 1) * line_h / 2 + size * 0.35
            for li, txt in enumerate(lines):
                if aligns[ci] == 'center':
                    tx = xx + col_w[ci] / 2
                elif aligns[ci] == 'right':
                    tx = xx + col_w[ci] - 14
                else:
                    tx = xx + 14
                out.append(t(tx, y0 + li * line_h, txt, size, col,
                             ri == 0, aligns[ci], fnt))
            xx += col_w[ci]
        yy += hh
    return out


def hbar(x, y, w, h, labels, values, maxv, unit='', label_w=240,
         highlight=(), bar_h=22, gap=18, fs=19, color=MUTE, hi_color=BLUE_D,
         fmt='%g'):
    out = []
    plot_x = x + label_w
    plot_w = w - label_w - 70
    out.append(line(plot_x, y, plot_x, y + h, BORDER, 2))
    # 4 条竖网格
    for k in range(1, 5):
        gx = plot_x + plot_w * k / 4.0
        out.append(line(gx, y, gx, y + h, '#EDF1F6', 1))
        out.append(t(gx, y + h + 24, fmt % (maxv * k / 4.0), 16, MUTE,
                     anchor='middle'))
    n = len(values)
    step = h / n
    for i, (lab, v) in enumerate(zip(labels, values)):
        yy = y + i * step + (step - bar_h) / 2
        out.append(t(x, yy + bar_h * 0.72, lab, fs, INK))
        bw = max(1.5, plot_w * v / maxv)
        col = hi_color if i in highlight else color
        out.append(rect(plot_x, yy, bw, bar_h, col, rx=3))
        out.append(t(plot_x + bw + 8, yy + bar_h * 0.72,
                     (fmt % v) + (' ' + unit if unit else ''), fs, col, True))
    out.append(t(plot_x + plot_w, y + h + 46, unit, 16, MUTE, anchor='end'))
    return out


def vbar(x, y, w, h, labels, values, maxv, unit='', fs=18, color=BLUE,
         hi_color=BLUE_D, highlight=(), fmt='%g', bar_w=None):
    out = []
    out.append(line(x, y + h, x + w, y + h, BORDER, 2))
    for k in range(1, 5):
        gy = y + h - h * k / 4.0
        out.append(line(x, gy, x + w, gy, '#EDF1F6', 1))
        out.append(t(x - 8, gy + 5, fmt % (maxv * k / 4.0), 15, MUTE,
                     anchor='end'))
    n = len(values)
    slot = w / n
    bw = bar_w or slot * 0.50
    for i, (lab, v) in enumerate(zip(labels, values)):
        cx = x + slot * (i + 0.5)
        bh = max(1, h * v / maxv)
        col = hi_color if i in highlight else color
        out.append(rect(cx - bw / 2, y + h - bh, bw, bh, col, rx=3))
        out.append(t(cx, y + h - bh - 10, (fmt % v) + unit, fs, col, True,
                     'middle'))
        for j, ln in enumerate(str(lab).split('\n')):
            out.append(t(cx, y + h + 26 + j * 22, ln, fs, INK,
                         anchor='middle'))
    return out


def load_dark(path):
    xs, ys = [], []
    with open(path, encoding='utf-8-sig') as f:
        for row in csv.reader(f):
            if not row or row[0].startswith('#') or not row[0].strip():
                continue
            if row[0].strip().lower().startswith('wavelength'):
                continue
            try:
                xs.append(float(row[0])); ys.append(float(row[1]))
            except (ValueError, IndexError):
                pass
    return xs, ys


def moving_median(vals, k=25):
    half = k // 2
    out = []
    for i in range(len(vals)):
        w = vals[max(0, i - half):min(len(vals), i + half + 1)]
        out.append(statistics.median(w))
    return out


def line_chart(x, y, w, h, x0, x1, y0, y1, series, xticks, yticks,
               ylab='', fs=16):
    out = []
    out.append(rect(x, y, w, h, WHITE, BORDER, rx=4))
    for v in yticks:
        yy = y + h - (v - y0) / (y1 - y0) * h
        out.append(line(x, yy, x + w, yy, '#EDF1F6', 1))
        out.append(t(x - 8, yy + 5, '%g' % v, fs, MUTE, anchor='end'))
    for v in xticks:
        xx = x + (v - x0) / (x1 - x0) * w
        out.append(line(xx, y + h, xx, y + h + 6, BORDER, 1))
        out.append(t(xx, y + h + 26, '%g' % v, fs, MUTE, anchor='middle'))
    for pts, col, sw, dash, op in series:
        mapped = [(x + (px - x0) / (x1 - x0) * w,
                   y + h - (py - y0) / (y1 - y0) * h) for px, py in pts]
        out.append(poly(mapped, col, sw, dash, opacity=op))
    out.append(t(x + w / 2, y + h + 52, '波长 / nm', fs + 1, SUB,
                 anchor='middle'))
    if ylab:
        out.append(t(x - 52, y + h / 2, ylab, fs + 1, SUB, anchor='middle'))
    return out


def svg_open():
    return ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
            'viewBox="0 0 %d %d">' % (W, H, W, H),
            '<style>text{font-family:"%s","Noto Sans CJK SC",sans-serif}'
            '</style>' % FONT,
            rect(0, 0, W, H, WHITE)]


def save(elems, name):
    path = os.path.join(OUT_DIR, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(elems + ['</svg>']))
    print('wrote', path)
    return path


# =====================================================================
# 第 1 页：调试总则与一页判据
# =====================================================================
def page1():
    p = svg_open()
    p.append(t(60, 62, '现场调试指南 · 先定性，再定位；先上游，再参数', 26, SUB))
    p.append(t(60, 100, '三个读数，先把问题分到“光 / 电 / 触发 / 参数”四类', 30, BLUE_D, True))

    # KPI
    kpis = [('−4 mV', 'DCLV 工作点', '−2 mV 是干扰/漫射光区'),
            ('缝 10', '出口缝唯一标准', 'FWHM 0.135–0.143 nm'),
            ('1.24–1.26 kcps', '暗底（HV −1000、遮光）', '与缝宽无关')]
    for i, (v, lab, sub) in enumerate(kpis):
        x = 60 + i * 630
        p += card(x, 130, 600, 140, accent=[BLUE_D, BLUE, TEAL][i])
        p.append(t(x + 28, 192, v, 46 if i == 2 else 54, BLUE_D, True))
        p.append(t(x + 28, 232, lab, 24, INK, True))
        p.append(t(x + 28, 260, sub, 19, SUB))

    # 链
    p.append(t(60, 330, '信号链与判据', 28, BLUE_D, True))
    chain = [('光源', '谱线存在'), ('单色仪', '波长 + 缝'), ('PMT', '暗计数'),
             ('同轴线', '分段隔离'), ('甄别器', '阈值曲线'), ('计数器', '饱和 + 统计'),
             ('软件', '条件头')]
    bx, by, bw, bh, gap = 60, 352, 250, 132, 25
    for i, (name, crit) in enumerate(chain):
        x = bx + i * (bw + gap)
        p.append(rect(x, by, bw, bh, BLUE_XL if i not in (2, 4) else '#FFF8EC',
                      BORDER, rx=8))
        p.append(t(x + bw / 2, by + 46, name, 27, BLUE_D, True, 'middle'))
        p.append(t(x + bw / 2, by + 78, crit, 19, SUB, anchor='middle'))
        p.append(line(x + 18, by + 96, x + bw - 18, by + 96, BORDER, 1))
        if i < len(chain) - 1:
            p.append(t(x + bw + 2, by + 70, '→', 30, BLUE, anchor='middle'))

    p.append(t(60, 522, '三分钟定性', 28, BLUE_D, True))
    rows = [
        ['步', '命令', '期望 / 不符合说明'],
        ['1', 'check --timeout 120', '摆镜 1、DCLV −0.004、BWTH 14；任一项不符先复位'],
        ['2', 'once --timeout 90（灯关）', '1.1–1.5 kcps；偏高查注入，≈0 查高压/触发'],
        ['3', 'optics:wl=546.1 → once', '≥1×10⁵ cps；低一个量级查光路，为 0 先查摆镜'],
    ]
    p += table(60, 548, [70, 470, 1240], rows, row_h=62, fs=21, hfs=21,
               mono_cols=(1,))
    p.append(t(60, 820, '判定：三个读数组合后仍不能解释，再进入分层定位；不要先调参数。',
               24, SUB))

    # 红线
    reds = [('高压', '−1000 V 下不碰阳极、不拔信号线'),
            ('长任务', '停扫描只认 terminate'),
            ('摆镜', '每次断电先查 = 1')]
    for i, (h, s) in enumerate(reds):
        x = 60 + i * 630
        p += card(x, 850, 600, 105, accent=AMBER, fill=AMBER_L)
        p.append(t(x + 26, 888, h, 23, AMBER, True))
        p.append(t(x + 26, 925, s, 21, INK))
    return save(p, '页1_总则与判据.svg')


# =====================================================================
# 第 2 页：标准条件与判据总表
# =====================================================================
def page2():
    p = svg_open()
    p.append(t(60, 60, '固定条件与验收判据必须同时成立；单看谱形不能判“可用”。', 26, SUB))

    p += panel(60, 90, 900, 720, '固定条件（rc75）', '所有数值以数据头实时读回为准')
    rows = [
        ['参数', '标准值', '依据 / 注意'],
        ['DCLV', '−4 mV', '−2 mV 是干扰/漫射光区'],
        ['出口缝', '10', 'FWHM 0.135–0.143 nm'],
        ['BWTH', '14', '0.3355 s'],
        ['nrec', '1', '本机 >1 不可靠'],
        ['触发', 'B', '无物理 t=0，不能做寿命'],
        ['高压', '−1000 V', 'Local 面板，人工登记'],
        ['摆镜', '1', '断电回落 0，每天先查'],
    ]
    p += table(84, 166, [180, 250, 430], rows, row_h=70, fs=21, hfs=21,
               mono_cols=())
    p.append(t(84, 760, '光源：汞（氩）灯；预热 ≥15 min。波长可信区间 200–700 nm。',
               20, SUB))

    p += panel(1000, 90, 940, 720, '验收判据（缝 10、−4 mV、灯预热）',
               '峰高只与同次数据比')
    rows2 = [
        ['指标', '判据'],
        ['暗底（HV −1000、遮光）', '1.1–1.5 kcps'],
        ['546.1 nm 峰', '≥1×10⁵ cps'],
        ['435.8 nm 峰', '2–4×10⁵ cps'],
        ['404.7 nm 峰', '0.8–1.3×10⁵ cps'],
        ['线宽（缝 10）', '0.135–0.143 nm'],
        ['峰位残差', '≤0.02 nm'],
        ['峰 / 远端本底', '>50（主汞线）'],
        ['两遍质心差', '≤0.01 nm'],
    ]
    p += table(1024, 166, [500, 390], rows2, row_h=62, fs=21, hfs=21,
               aligns=['left', 'right'])
    p.append(t(1024, 750, '越界先查上游：条件 → 光路 → 探测 → 电学 → 甄别。',
               20, SUB))
    p.append(t(1024, 782, '弱线 302/334 的 S/B 仅 4.9×，须定点长采。', 20, SUB))

    # 时间线
    p.append(t(60, 855, '数据头是唯一可信条件', 26, BLUE_D, True))
    boxes = [('15:02', '轮询仍为 −0.004'), ('15:12', '点「应用标准配置」\n旧硬编码 −0.002'),
             ('15:17', 'CSV 头全部变 −0.002')]
    for i, (tm, txt) in enumerate(boxes):
        x = 60 + i * 620
        p += card(x, 875, 560, 95, accent=BLUE if i < 2 else AMBER)
        p.append(t(x + 24, 912, tm, 24, BLUE_D, True))
        for j, ln in enumerate(txt.split('\n')):
            p.append(t(x + 110, 905 + j * 26, ln, 20, INK))
        if i < 2:
            p.append(t(x + 570, 925, '→', 28, BLUE, anchor='middle'))
    p.append(t(1920, 925, '先查谁最后写了参数', 22, AMBER, True, 'end'))
    return save(p, '页2_条件与判据.svg')


# =====================================================================
# 第 3 页：分层定位与信号链
# =====================================================================
def page3():
    p = svg_open()
    p.append(t(60, 60, '上游失效会向下游传播；先排除上游，再调下游参数。', 26, SUB))

    p += panel(60, 90, 1040, 780, 'L1–L7 上游优先',
               '顺序依据：传播方向 × 判据成本 × 误判代价')
    layers = [
        ('L1 光路', '已知线存在；摆镜 / 缝 / 滤光片', BLUE_D),
        ('L2 探测', '暗计数 1.1–1.5 kcps；高压', BLUE),
        ('L3 电学', '分段隔离；高压引线注入', AMBER),
        ('L4 甄别', '阈值曲线有平台；DCLV', AMBER),
        ('L5 数字化', '无削顶 / 突发；BWTH、nrec', TEAL),
        ('L6 软件', '峰位残差 ≤0.02 nm；标定、步长', TEAL),
        ('L7 数据', '条件头完整；高压登记、DCLV', MUTE),
    ]
    for i, (name, crit, col) in enumerate(layers):
        y = 170 + i * 96
        p.append(rect(84, y, 990, 78, WHITE, BORDER, rx=6))
        p.append(rect(84, y, 7, 78, col, rx=3))
        p.append(t(112, y + 32, name, 25, col if col != MUTE else SUB, True))
        p.append(t(112, y + 60, crit, 20, SUB))
        p.append(t(1060, y + 46, '↑ 先查' if i < 3 else '', 18, MUTE, anchor='end'))
    p.append(t(84, 842, '本机结论：多数“仪器异常”是摆镜、工作点、缝宽或参数覆盖，不是仪器损坏。',
               20, BLUE_D))

    p += panel(1130, 90, 810, 620, '分段隔离（灯关、−2 mV）',
               '从探测器端往源头逐段加回，跳得最多的一段即主源')
    labels = ['A 端接 50 Ω', 'B 电缆悬空', 'C 拔高压引线',
              'D 引线接、HV 关', 'E 引线接、HV −1000']
    vals = [3, 1, 64, 970, 1256]
    p += hbar(1150, 180, 770, 420, labels, vals, 1400, 'cps',
              label_w=250, highlight=(3, 4), bar_h=30, gap=22, fs=18)
    p.append(t(1160, 660, '≈93% 来自高压引线 / 底座；拔掉引线 1256 → 64 cps。',
               21, AMBER, True))

    p += panel(1130, 740, 810, 130)
    p.append(t(1154, 772, '判据顺序', 22, BLUE_D, True))
    p.append(t(1154, 808, 'L1 秒级 → L2 秒级 → L3 分钟级 → L4/L5 十分钟级；', 19, INK))
    p.append(t(1154, 838, '先做便宜且信息量大的，避免在下游无效调整。', 19, INK))
    return save(p, '页3_分层定位.svg')


# =====================================================================
# 第 4 页：症状索引与高频误判
# =====================================================================
def page4():
    p = svg_open()
    p.append(t(60, 60, '先按现象索引，不按元件猜；每个症状都有 30 秒内的首查项。', 26, SUB))

    p += panel(60, 90, 1120, 800, '症状索引（S1–S10）', '详细判据见调试说明书 §4')
    rows = [
        ['#', '现象', '30 秒内首查'],
        ['S1', '完全没有计数', '摆镜、高压、SCAN? 是否增长'],
        ['S2', '比平时低一个量级', '出口缝、灯预热、光纤、DCLV'],
        ['S3', '同条件两遍差很多', '阈值曲线、pb/tot、条件头'],
        ['S4', '峰位偏', '四条标准线残差、缝宽、步长'],
        ['S5', '线宽不对或平顶', '出口缝、扫描步长'],
        ['S6', '多出峰', 'k×λ₀、关灯是否仍在、DCLV、settle'],
        ['S7', '扫描丢点或中断', 'failN、触发插接、重试参数'],
        ['S8', '暗底偏高 / 扣减异常', '条件头、灯是否真关、−2 mV 地板'],
        ['S9', '数据看着对但不可比', '数据头、高压登记、谁最后写参数'],
        ['S10', '饱和或突发', 'peak_bin、cps、pb/tot'],
    ]
    p += table(84, 168, [90, 360, 610], rows, row_h=58, fs=20, hfs=20,
               aligns=['center', 'left', 'left'])

    p += panel(1220, 90, 720, 800, '三个高频误判', '现象像仪器坏，根因多在条件')
    cards = [
        ('1', '灯亮但没光', '出口摆镜断电回落 0', 'check → 摆镜 = 1', BLUE),
        ('2', '固定窄峰', '旧标准配置把 DCLV 写回 −2 mV', '查 CSV 头 / 写入日志', AMBER),
        ('3', '1 nm 没有 404.66', '网格量化把整条线跳过', '找线 / 认线 ≤0.1 nm', TEAL),
    ]
    for i, (num, title, root, act, col) in enumerate(cards):
        y = 170 + i * 230
        p += card(1244, y, 672, 195, accent=col)
        p.append(t(1270, y + 44, num, 34, col, True))
        p.append(t(1310, y + 44, title, 26, INK, True))
        p.append(t(1270, y + 92, '根因：' + root, 21, SUB))
        p.append(t(1270, y + 136, '处置：' + act, 21, col, True))
    p.append(t(1244, 850, '异常先取三件套：check 输出 + 546.1 读数 + 一次 discscan。',
               19, BLUE_D, True))
    return save(p, '页4_症状索引.svg')


# =====================================================================
# 第 5 页：三个关键专项
# =====================================================================
def page5():
    p = svg_open()
    p.append(t(60, 60, '三个专项决定数据能不能用：触发、移波瞬态、暗底噪声。', 26, SUB))

    # 触发
    p += panel(60, 90, 580, 780, '触发：接触是主因', '失败率 / 60 点，不重试')
    labels = ['基线', 'SSCN 0.6 s', 'TRLV +1 V', 'TRSL 0', 'PAUS 0.5 s',
              '空闲 1.5 s', '推紧 BNC', '75 Ω 线']
    vals = [28, 28, 18, 42, 22.5, 10, 10, 6.7]
    p += hbar(78, 160, 544, 430, labels, vals, 45, '%',
              label_w=190, highlight=(5, 6, 7), bar_h=24, gap=14, fs=17)
    p.append(t(86, 660, '重试 2 次 / 0.2 s：101/101 零缺失。', 20, BLUE_D, True))
    p.append(t(86, 694, '75 Ω 与 50 Ω 重插后 8.9% 无统计差异（p≈0.5）；', 18, SUB))
    p.append(t(86, 724, '换线/换母座，把“线”和“母座”分开验证。', 18, SUB))
    p.append(t(86, 788, '残留 2–3% 未根除：保留 failN，不静默插值。', 18, AMBER, True))

    # EMI
    p += panel(680, 90, 640, 780, '移波 EMI：settle ≥2 s', '灯关、−2 mV、378.00 nm')
    groups = ['0.25 s', '1.0 s', '2.0 s', '3.0 s']
    means = [11.77, 12.48, 3.48, 3.89]
    runs = [[13.3, 12.7, 9.3], [12.484], [3.579, 3.371], [4.590, 3.195]]
    # 手绘柱 + 散点
    x0, y0, cw, ch = 730, 180, 540, 400
    p.append(line(x0, y0 + ch, x0 + cw, y0 + ch, BORDER, 2))
    maxv = 15
    for k in range(1, 4):
        gy = y0 + ch - ch * k / 3.0
        p.append(line(x0, gy, x0 + cw, gy, '#EDF1F6', 1))
        p.append(t(x0 - 8, gy + 5, '%g k' % (maxv * k / 3.0), 15, MUTE,
                   anchor='end'))
    for i, (g, m, rr) in enumerate(zip(groups, means, runs)):
        cx = x0 + cw * (i + 0.5) / 4.0
        bh = ch * m / maxv
        col = BLUE_D if i >= 2 else BLUE_L
        p.append(rect(cx - 38, y0 + ch - bh, 76, bh, col, rx=4))
        p.append(t(cx, y0 + ch - bh - 10, '%.1f k' % m, 19, col, True, 'middle'))
        for j, v in enumerate(rr):
            p.append(circle(cx + (j - (len(rr) - 1) / 2.0) * 18,
                            y0 + ch - ch * v / maxv, 5, INK))
        p.append(t(cx, y0 + ch + 30, g, 19, INK, anchor='middle'))
    p.append(line(x0 + cw * 0.5, y0, x0 + cw * 0.5, y0 + ch, AMBER, 2, '6,6'))
    p.append(t(x0 + cw * 0.5 + 8, y0 + 24, '2 s 阈值', 18, AMBER, True))
    p.append(line(x0, y0 + ch - ch * 2.8 / maxv, x0 + cw,
                  y0 + ch - ch * 2.8 / maxv, MUTE, 1.5, '4,5'))
    p.append(t(704, 660, 'settle 0.25/1.0 s 仍有峰；2.0 s 起消失。', 20, BLUE_D, True))
    p.append(t(704, 694, '虚线为灯关地板 2.8 kcps；灯关仍复现、单点宽、整窗均匀。', 18, SUB))
    p.append(t(704, 724, '⇒ 电学 EMI，不是光；−4 mV 下六窗口两遍全无峰。', 18, SUB))
    p.append(t(704, 788, '若必须 −2 mV：每点弃首条。', 18, AMBER, True))

    # 暗底
    p += panel(1330, 90, 610, 780, '暗底：非泊松，须平滑', 'B1 两遍；200–700 nm / 1 nm')
    xs1, ys1 = load_dark(DARK1)
    xs2, ys2 = load_dark(DARK2)
    smooth = moving_median(ys2, 25)
    smooth = [v - 21.1 for v in smooth]
    p += line_chart(1370, 180, 530, 340, 200, 700, 0, 2000,
                    [([(a, b) for a, b in zip(xs1, ys1)], BLUE_L, 1.4, None, 0.55),
                     ([(a, b) for a, b in zip(xs2, ys2)], BLUE, 1.4, None, 0.45),
                     ([(a, b) for a, b in zip(xs2, smooth)], BLUE_D, 4.0, None, 1.0)],
                    [200, 300, 400, 500, 600, 700], [0, 500, 1000, 1500, 2000],
                    '', fs=15)
    p.append(t(1374, 204, 'cps', 15, MUTE))
    p.append(t(1374, 606, 'r1 / r2 均值 1236 / 1243 cps；平滑线 = 25 nm 中位。',
               17, SUB))
    p.append(t(1374, 642, '逐点差中位 10.9%；去趋势 SD 167–176，泊松仅 61。', 18, INK))
    p.append(t(1374, 678, '无 >2× 尖峰；UV 与可见段同水平。', 18, INK))
    p.append(t(1374, 714, '正式基线：25 nm 中位 + 均值对齐（1243 cps）。', 18, BLUE_D, True))
    p.append(t(1374, 750, '扣减闭环：净中位 +99 / 均值 +46 / SD 167。', 18, SUB))
    p.append(t(1374, 792, 'grating2 暗底尚未单独测。', 17, AMBER, True))

    p.append(t(60, 920, '共同点：先用对照实验定性，再决定是否改参数；单次出现的现象不进入结论。',
               21, BLUE_D, True))
    return save(p, '页5_三个专项.svg')


# =====================================================================
# 第 6 页：标定、缝宽与强度
# =====================================================================
def page6():
    p = svg_open()
    p.append(t(60, 60, '标定、缝宽、强度三件事都必须在同一条条件下比较。', 26, SUB))

    # 标定
    p += panel(60, 90, 900, 420, 'G1 四锚点残差（缝 10）', '判据 ≤0.02 nm')
    ax, ay, aw, ah = 150, 190, 700, 220
    ymin, ymax = -0.03, 0.03
    def Y(v): return ay + ah - (v - ymin) / (ymax - ymin) * ah
    # 容差带
    p.append(rect(ax, Y(0.02), aw, Y(-0.02) - Y(0.02), '#EAF4EC', None, rx=0))
    p.append(line(ax, Y(0), ax + aw, Y(0), BORDER, 2))
    p.append(line(ax, Y(0.02), ax + aw, Y(0.02), TEAL, 2, '5,5'))
    p.append(line(ax, Y(-0.02), ax + aw, Y(-0.02), TEAL, 2, '5,5'))
    p.append(t(ax - 10, Y(0.02) + 5, '+0.02', 16, TEAL, anchor='end'))
    p.append(t(ax - 10, Y(-0.02) + 5, '−0.02', 16, TEAL, anchor='end'))
    p.append(t(ax - 10, Y(0) + 5, '0', 16, MUTE, anchor='end'))
    anchors = [('313.155', -0.002), ('404.656', -0.002),
               ('435.833', -0.003), ('546.074', 0.007)]
    for i, (lab, v) in enumerate(anchors):
        cx = ax + aw * (i + 0.5) / 4.0
        p.append(line(cx, Y(0), cx, Y(v), BLUE, 3))
        p.append(circle(cx, Y(v), 6, BLUE_D))
        p.append(t(cx, Y(v) - 16, ('%+.3f' % v), 17, BLUE_D, True, 'middle'))
        p.append(t(cx, ay + ah + 26, lab, 17, INK, anchor='middle'))
    p.append(t(84, 470, 'G2 577/579：−0.012/−0.017、−0.020/−0.028；>580 nm 未独立验证。',
               18, SUB))
    p.append(t(84, 496, '253.65（自吸收双峰）与 365.02（旁 0.4 nm 伴峰）不得作锚点。',
               18, AMBER))

    # 缝宽
    p += panel(1000, 90, 940, 420, '出口缝：10 是唯一标准', '换缝后必须重锚')
    rows = [
        ['刻度', 'FWHM', '峰高', '说明'],
        ['25', '0.32 nm', '100%', '仅历史数据'],
        ['10', '0.135–0.143 nm', '60–70%', '当前标定只对 10'],
    ]
    p += table(1024, 166, [130, 300, 170, 270], rows, row_h=70, fs=21, hfs=21)
    p.append(t(1024, 390, '量线宽用 ≤0.02 nm 步长；0.1 nm 会把 0.32 量成 0.26。', 18, SUB))
    p.append(t(1024, 426, '峰位随缝宽变化；旧 −0.045 / +0.085 修正量不得叠加。', 18, AMBER))
    p.append(t(1024, 462, '程序在扫描/时间/暗底启动时对非 10 告警；标定硬拒。', 18, SUB))

    # 强度
    p += panel(60, 540, 900, 350, '强度：粗扫不可比', '404.7 nm，0.05 nm 步长')
    p += vbar(130, 620, 760, 160, ['第 1 轮', '第 2 轮', '第 3 轮'],
              [10.2, 26.3, 12.8], 30, ' 万', fs=18, highlight=(1,))
    p.append(t(84, 842, '三轮差 98%，质心只动 0.014 nm。', 21, BLUE_D, True))
    p.append(t(84, 874, '比强度用 tscan 30 s 或 0.02 nm 精扫；粗扫只找线。', 18, SUB))

    # 限制
    p += panel(1000, 540, 940, 350, '当前限制', '影响数据可用范围')
    lims = ['可信区间 200–700 nm；200–250 nm 无线',
            '>700 nm 无级次滤光片；鬼线只能查表排除',
            'grating2 暗底未单独测；>575 nm 扣减不完整',
            '2×10⁵–2×10⁶ 线性未验',
            '模式 A 外部触发未上机验证；B 无物理 t=0',
            'HV 只能人工登记，程序不可读回']
    for i, s in enumerate(lims):
        p.append(t(1024, 650 + i * 38, '· ' + s, 19, INK))
    return save(p, '页6_标定缝宽强度.svg')


# =====================================================================
# 第 7 页：修订台账与下一步
# =====================================================================
def page7():
    p = svg_open()
    p.append(t(60, 60, '被推翻的旧结论必须留档，否则会以“经验”的形式回到流程里。', 26, SUB))

    p += panel(60, 90, 1120, 740, '修订台账（防回归）', '六条最易复发的旧口径')
    rows = [
        ['原说法', '现结论', '依据'],
        ['六伪峰 = 杂散光', '移波 EMI，1–2 s', '灯关仍现；settle 2 s 消失'],
        ['DCLV 已 −4 mV', '旧配置会写回 −2（rc73 已修）', 'CSV 头实时读回'],
        ['1 nm 没有某线', '网格漏掉 404.66', '0.1 nm 复测有峰'],
        ['暗底 = 泊松噪声', '非泊松，逐点差 10.9%', '去趋势 SD 167 vs 61'],
        ['需要前置放大器', '摆镜 0 时的误判', '摆镜 1 后 S/B 329'],
        ['单参考线内标可用', '两线漂移不同步', '比值漂 19.9%'],
    ]
    p += table(84, 168, [330, 380, 340], rows, row_h=88, fs=20, hfs=20)

    p += panel(1220, 90, 720, 470, '下一步', '按“会不会让下一次数据出错”排序')
    rows2 = [
        ['优先级', '项'],
        ['P1', '触发接触根因（换端口/换线）'],
        ['P1', 'grating2 暗底两遍'],
        ['P1', '2×10⁵–2×10⁶ 线性'],
        ['P2', '模式 A 外部触发'],
        ['P2', '>700 nm 长通滤光片'],
        ['P2', 'HV 可追溯（remote 或强制核对）'],
    ]
    p += table(1244, 168, [140, 500], rows2, row_h=54, fs=19, hfs=19)
    p += panel(1220, 590, 720, 240, '完成定义')
    p.append(t(1244, 676, '条件齐全 + 光路通 + 暗底两遍', 20, INK))
    p.append(t(1244, 712, '+ 标定残差 + 两遍重复', 20, INK))
    p.append(t(1244, 748, '+ 无饱和 + 记录归档', 20, INK))
    p.append(t(1244, 792, '缺一项即判“存疑”，不写“可用”。', 19, AMBER, True))

    p.append(t(60, 900, '验收证据：check 输出、546.1 读数、discscan、两遍暗底、标定复测、数据头。',
               21, BLUE_D, True))
    p.append(t(60, 940, '完整判据与命令见《光谱仪调试说明书_20261031.md》。', 19, SUB))
    return save(p, '页7_修订与下一步.svg')


def render(svg, png):
    subprocess.run(['inkscape', svg, '--export-type=png',
                    '--export-filename=' + png, '-w', str(W), '-h', str(H)],
                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def build_ppt(pngs, titles):
    import win32com.client as win32
    if os.path.exists(OUT_PPT):
        os.remove(OUT_PPT)
    shutil.copyfile(TPL, OUT_PPT)
    app = win32.Dispatch('PowerPoint.Application')
    pres = None
    try:
        pres = app.Presentations.Open(OUT_PPT, ReadOnly=False, Untitled=False,
                                      WithWindow=False)
        assert pres.Slides.Count == len(pngs), (pres.Slides.Count, len(pngs))
        for i, (png, title) in enumerate(zip(pngs, titles), 1):
            s = pres.Slides.Item(i)
            s.Shapes.Title.TextFrame.TextRange.Text = '%d %s' % (i, title)
            # 删除旧整页图（保留标题与模板元素）
            for sh in list(s.Shapes):
                if sh.Type == 13:  # msoPicture
                    sh.Delete()
            s.Shapes.AddPicture(os.path.abspath(png), False, True,
                                39.6, 79.2, 880.8, 440.4)
        pres.Save()
        print('saved', OUT_PPT, 'slides', pres.Slides.Count)
    finally:
        if pres is not None:
            pres.Close()
        app.Quit()


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    pages = [page1(), page2(), page3(), page4(), page5(), page6(), page7()]
    titles = ['调试总则与一页判据', '标准条件与判据总表', '分层定位与信号链',
              '症状索引与高频误判', '三个关键专项', '标定、缝宽与强度',
              '修订台账与下一步']
    pngs = []
    for svg, title in zip(pages, titles):
        png = os.path.splitext(svg)[0] + '.png'
        render(svg, png)
        pngs.append(png)
        print('rendered', png)
    build_ppt(pngs, titles)


if __name__ == '__main__':
    main()
