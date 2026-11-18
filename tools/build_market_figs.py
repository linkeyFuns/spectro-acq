# -*- coding: utf-8 -*-
"""生成《等离子体光谱仪市场调研》报告插图（1600×900）。"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import build_debug_ppt as B

OUT = os.path.join(ROOT, '图示', '市场调研_20261031')
B.OUT_DIR = OUT
B.W, B.H = 1600, 900
t, rect, line, card, panel, table = B.t, B.rect, B.line, B.card, B.panel, B.table
INK, SUB, MUTE = B.INK, B.SUB, B.MUTE
BLUE_D, BLUE, BLUE_L, BLUE_XL = B.BLUE_D, B.BLUE, B.BLUE_L, B.BLUE_XL
TEAL, AMBER, AMBER_L = B.TEAL, B.AMBER, B.AMBER_L
BORDER, WHITE = B.BORDER, B.WHITE


def fig_routes():
    W, H = 1600, 900
    p = B.svg_open()
    p.append(t(60, 62, '等离子体光谱测量不是一台“通用光谱仪”，而是六条技术路线。', 26, SUB))
    p.append(t(60, 100, '技术路线与代表产品', 32, BLUE_D, True))
    cards = [
        ('扫描单色仪 + PMT', '本机路线 · 单点计数', 'Shamrock 500i + R928 + SR430',
         '单光子灵敏度高；动态范围大；SR430 MCS 可单波长时间分辨', '扫描慢、单通道；无 ICCD 光学门控；需外部触发', BLUE_D),
        ('Czerny-Turner + CCD', '科研主力 · 同时覆盖', 'Shamrock 500i/Kymera、IsoPlane 320、iHR550',
         '一次覆盖 200–1000 nm；0.05–0.1 nm；成熟软件', '无 ns 门控；弱光不如 PMT/ICCD；高计数易饱和', BLUE),
        ('Czerny-Turner + ICCD', '时间分辨 · 瞬态等离子体', 'Shamrock 500i + iStar、IsoPlane + PI-MAX4',
         '<2 ns 光学门；120–1100 nm；可做脉冲内演化', '价格高；动态范围有限；像增强器有增益噪声', TEAL),
        ('中阶梯 + ICCD', '单次全谱 · 线-rich', 'Mechelle 5000 + iStar、Aryelle 200',
         '200–975 nm 一次成像；R≈6000；无移动部件', '价格/数据处理复杂；级次串扰；狭缝与定标要求高', AMBER),
        ('微型 CCD / 光纤', '在线 / 概览', 'Ocean HR4、Avantes ULS2048x64',
         '小、快、便宜；200–1160 nm 同时覆盖', '分辨率/弱光/门控有限；适合监测不适合弱线定量', MUTE),
        ('工业 OES / VUV', '专用路线', 'SPECTROMAXx；McPherson 234/302',
         '工业 OES 定标成熟；VUV 可到 30 nm', '工业 OES 只配火花/电弧；VUV 需真空、专用', MUTE),
    ]
    x0, y0, w, h, gx, gy = 60, 160, 480, 300, 30, 30
    for i, (name, tag, rep, good, bad, col) in enumerate(cards):
        x = x0 + (i % 3) * (w + gx)
        y = y0 + (i // 3) * (h + gy)
        p += card(x, y, w, h, accent=col)
        p.append(t(x + 24, y + 38, name, 24, INK, True))
        p.append(t(x + 24, y + 70, tag, 18, col if col != MUTE else SUB))
        p.append(t(x + 24, y + 108, '代表：' + rep, 16, SUB))
        p.append(t(x + 24, y + 152, '强：' + good, 16, INK))
        p.append(t(x + 24, y + 196, '弱：' + bad, 16, INK))
    p.append(t(60, 850, '本机属于第一条：灵敏度最好，但“慢 + 单通道 + 无时间分辨”是结构性限制。',
               20, BLUE_D, True))
    return B.save(p, '图1_技术路线.svg')


def fig_matrix():
    W, H = 1600, 900
    p = B.svg_open()
    p.append(t(60, 62, '同一套指标下，没有一条路线全胜；关键是先确认“稳态还是瞬态、弱光还是全谱”。', 24, SUB))
    p.append(t(60, 100, '能力对比（5 强 / 1 弱）', 32, BLUE_D, True))
    cols = ['同时覆盖', '光谱分辨率', '弱光灵敏度', '时间分辨', '动态范围', '灵活配置', '成本/门槛']
    rows = [
        ('本机：扫描 PMT', [1, 4, 5, 3, 5, 4, 4]),
        ('微型 CCD', [5, 2, 2, 1, 3, 2, 5]),
        ('CT + CCD', [5, 4, 3, 1, 3, 4, 3]),
        ('CT + ICCD', [5, 4, 4, 5, 3, 4, 1]),
        ('中阶梯 + ICCD', [5, 5, 4, 5, 3, 3, 1]),
    ]
    x0, y0, lw, cw, rh = 80, 210, 300, 160, 90
    # header
    p.append(rect(x0, y0, lw + cw * len(cols), 60, BLUE_D, rx=6))
    p.append(t(x0 + 24, y0 + 38, '系统', 20, WHITE, True))
    for i, c in enumerate(cols):
        p.append(t(x0 + lw + cw * i + cw / 2, y0 + 38, c, 18, WHITE, True, 'middle'))
    colors = {5: BLUE_D, 4: BLUE, 3: BLUE_L, 2: BLUE_XL, 1: '#EDEFF3'}
    textc = {5: WHITE, 4: WHITE, 3: INK, 2: INK, 1: MUTE}
    for r, (name, vals) in enumerate(rows):
        y = y0 + 60 + r * rh
        p.append(rect(x0, y, lw, rh, WHITE if r % 2 == 0 else '#F8FAFD', BORDER))
        p.append(t(x0 + 24, y + 54, name, 20, INK, True))
        for c, v in enumerate(vals):
            cx = x0 + lw + c * cw
            p.append(rect(cx, y, cw, rh, colors[v], BORDER))
            p.append(t(cx + cw / 2, y + 58, str(v), 30, textc[v], True, 'middle'))
    p.append(t(80, 760, '注：工业 OES 与 VUV 是专用路线，不参与这张通用评分；工业 OES 只适配火花/电弧源，VUV 只在 <200 nm 有价值。',
               17, SUB))
    p.append(t(80, 800, '读法：本机在“弱光 + 动态范围”最强，同时覆盖最弱；时间分辨 3 分是 SR430 MCS 硬件潜力（5 ns bin、单波长），当前模式 B 实际为 1。',
               17, BLUE_D, True))
    p.append(t(80, 836, '先走路径 0（外部触发 + 模式 A）解锁单波长时间分辨；多线同时/单次全谱再上 CT+ICCD 或中阶梯+ICCD。',
               16, SUB))
    return B.save(p, '图2_能力矩阵.svg')


def fig_coverage():
    W, H = 1600, 900
    p = B.svg_open()
    p.append(t(60, 62, '波段覆盖与分辨率必须一起看：覆盖越宽，通常越难同时做到高分辨。', 24, SUB))
    p.append(t(60, 100, '覆盖范围与典型分辨率', 32, BLUE_D, True))
    rows = [
        ('本机 PMT（200–700 可信）', 200, 700, '0.14 nm @缝10', BLUE_D),
        ('微型 CCD（HR4/ULS2048）', 200, 1100, '0.1–1 nm', MUTE),
        ('CT + CCD（500 mm 级）', 190, 1100, '0.05–0.1 nm', BLUE),
        ('中阶梯 + ICCD（Mechelle）', 200, 975, 'R≈6000（≈0.08 nm@500）', TEAL),
        ('工业 OES（SPECTROMAXx）', 140, 670, '0.01–0.05 nm，固定谱线', AMBER),
        ('VUV（McPherson 234/302）', 30, 550, '0.1 nm，需真空', '#7A6A8A'),
    ]
    x0, y0, lw, aw = 90, 210, 440, 1000
    def X(v): return x0 + lw + (v - 0) / 1200.0 * aw
    for v in (0, 200, 400, 600, 800, 1000, 1200):
        p.append(line(X(v), y0 - 16, X(v), y0 + 6 * 86, '#EDF1F6', 1))
        p.append(t(X(v), y0 - 26, str(v), 14, MUTE, anchor='middle'))
    # current trust band
    p.append(rect(X(200), y0 - 18, X(700) - X(200), 6 * 86 + 26, '#F4F8FC', None, opacity=0.8))
    p.append(t(X(450), y0 - 34, '本机可信区间 200–700 nm', 15, BLUE_D, True, 'middle'))
    for i, (name, a, b, res, col) in enumerate(rows):
        y = y0 + i * 86 + 24
        p.append(t(x0, y + 20, name, 17, INK, True))
        p.append(rect(X(a), y, max(4, X(b) - X(a)), 30, col, rx=4, opacity=0.85))
        p.append(t(X(a) + 8, y + 21, '%d–%d nm' % (a, b), 14, WHITE if col not in (MUTE, BLUE_L) else INK, True))
        p.append(t(X(b) + 10, y + 21, res, 14, col if col != MUTE else SUB))
    p.append(t(90, 790, '本机：200–700 nm 可信；>700 nm 无级次滤光片，<200 nm 无真空光路。', 18, AMBER, True))
    p.append(t(90, 830, '若只关心 250–550 nm 的常规 OES，本机覆盖足够；若要 UV 端 <200 nm 或全长波，需要专用路线。', 18, BLUE_D, True))
    return B.save(p, '图3_覆盖与分辨率.svg')


def fig_upgrade():
    W, H = 1600, 900
    p = B.svg_open()
    p.append(t(60, 62, '升级不是“换一台更贵的”，而是按科学问题选最小改动。', 24, SUB))
    p.append(t(60, 100, '四条硬件路径 + 路径 0', 32, BLUE_D, True))
    # center
    p += card(560, 390, 480, 120, accent=BLUE_D, fill=BLUE_XL)
    p.append(t(800, 435, '现有系统', 26, BLUE_D, True, 'middle'))
    p.append(t(800, 470, 'SR-500i + R928 + SR430', 18, SUB, anchor='middle'))
    options = [
        ('A. 加 ICCD', '多线同时 / 时间分辨', '保留 500i，增加 ICCD；<2 ns 门控', '50–120 万元', TEAL, 100, 180),
        ('B. 加微型 CCD', '同时概览 / 在线监测', '低成本补“全谱快照”，不替代 PMT', '2–10 万元', MUTE, 1040, 180),
        ('C. 中阶梯 + ICCD', '单次全谱 + 瞬态', '200–975 nm 一次成像，R≈6000', '100–250 万元', AMBER, 100, 620),
        ('D. VUV 系统', '<200 nm 诊断', '真空单色仪 + VUV 探测器', '50–200 万元', '#7A6A8A', 1040, 620),
    ]
    for title, tag, desc, cost, col, x, y in options:
        p += card(x, y, 460, 150, accent=col)
        p.append(t(x + 24, y + 40, title, 23, INK, True))
        p.append(t(x + 24, y + 72, tag, 17, col))
        p.append(t(x + 24, y + 106, desc, 16, INK))
        p.append(t(x + 24, y + 134, '量级：' + cost, 16, SUB))
    # arrows
    for x1, y1, x2, y2 in [(560, 450, 560, 330), (1040, 450, 1040, 330),
                            (560, 450, 560, 620), (1040, 450, 1040, 620)]:
        p.append(line(x1, y1, x2, y2, BORDER, 2, '6,5'))
    p.append(t(60, 830, '推荐顺序：路径 0（单波长寿命/余辉，0–2 万）→ F（补齐边界）→ A（多线时间分辨）→ B → C/D。',
               18, BLUE_D, True))
    p.append(t(60, 868, '路径 0 不换硬件：外部 TTL 接 TRIGGER、AUX1=0、切模式 A；先验证触发抖动与 bin 宽。',
               17, SUB))
    return B.save(p, '图4_升级路径.svg')


def main():
    os.makedirs(OUT, exist_ok=True)
    for fn in (fig_routes, fig_matrix, fig_coverage, fig_upgrade):
        svg = fn()
        png = os.path.splitext(svg)[0] + '.png'
        B.render(svg, png)
        print('rendered', png)


if __name__ == '__main__':
    main()
