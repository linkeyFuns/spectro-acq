# -*- coding: utf-8 -*-
"""2026-10-31 组会汇报：7 页正文图（2000×1000）。
模板标题/校徽保持北大红；正文图表统一学术蓝。
"""
import math
import statistics as st

D = "现场验证_SR430快照/"
HG = D + "spectrum_250-550nm_step0.2nm_gr1_bwth14_20261031194846.csv"
R1 = D + "darkscan_200-700nm_step1nm_bwth14_20261031162715.csv"
R2 = D + "darkscan_200-700nm_step1nm_bwth14_20261031164347.csv"
FORMAL = "暗本底扫描基线.csv"
CLOSED = D + "spectrum_200-700nm_step10nm_gr1_bwth14_20261031175318.csv"

W, H = 2000, 1000
BLUE_D = "#1F4E79"
BLUE_M = "#2E75B6"
BLUE_L = "#9DC3E6"
BLUE_P = "#DEEBF7"
GRAY = "#7F7F7F"
INK = "#1F2329"
SUB = "#595959"
LN = "#D9E2F3"
PANEL = "#F7F9FC"

CSS = """<style>
 text{font-family:"Microsoft YaHei","Segoe UI",Arial,sans-serif}
 .h{font-size:30px;font-weight:600;fill:%s}
 .b{font-size:26px;fill:%s}
 .s{font-size:21px;fill:%s}
 .n{font-size:18px;fill:%s}
 .tk{font-size:18px;fill:#404040}
 .grid{stroke:#E7E6E6}
 .ax{stroke:#A6A6A6}
</style>""" % (BLUE_D, INK, SUB, GRAY)


def load(f):
    wl, c = [], []
    with open(f, encoding="utf-8-sig") as fh:
        for line in fh:
            if line.startswith("#") or line.lower().startswith("wavelength"):
                continue
            p = line.strip().split(",")
            if len(p) < 2:
                continue
            try:
                wl.append(float(p[0])); c.append(float(p[1]))
            except ValueError:
                pass
    return wl, c


def load3(f):
    out = []
    for line in open(f, encoding="utf-8-sig"):
        if line.startswith("#") or line.lower().startswith("wavelength"):
            continue
        p = line.strip().split(",")
        if len(p) >= 3:
            try:
                out.append((float(p[0]), float(p[1]), float(p[2])))
            except ValueError:
                pass
    return out


def svg_open():
    return ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
            % (W, H, W, H), CSS,
            '<rect width="%d" height="%d" fill="#ffffff"/>' % (W, H)]


def save(p, name):
    p.append("</svg>")
    with open(name, "w", encoding="utf-8") as fh:
        fh.write("\n".join(p))
    print("wrote", name)


def rect(p, x, y, w, h, fill=PANEL, stroke=LN, rx=0):
    p.append('<rect x="%d" y="%d" width="%d" height="%d" rx="%d" fill="%s" stroke="%s"/>'
             % (x, y, w, h, rx, fill, stroke))


def text(p, x, y, s, cls="s", fill=None, anchor="start", size=None):
    style = ""
    if fill:
        style += "fill:%s;" % fill
    if size:
        style += "font-size:%dpx;" % size
    st_ = (' style="%s"' % style) if style else ""
    a = (' text-anchor="%s"' % anchor) if anchor != "start" else ""
    p.append('<text class="%s" x="%d" y="%d"%s%s>%s</text>'
             % (cls, x, y, a, st_, s))


def table(p, x, y, cw, heads, rows, rh=72, fs=20, head_h=60, aligns=None,
          cell_colors=None):
    p.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s"/>'
             % (x, y, sum(cw), head_h, BLUE_D))
    xx = x
    for i, h in enumerate(heads):
        text(p, xx + 16, y + 39, h, "s", "#ffffff", size=21)
        xx += cw[i]
    for r, row in enumerate(rows):
        yy = y + head_h + r * rh
        p.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s" stroke="%s"/>'
                 % (x, yy, sum(cw), rh, "#ffffff" if r % 2 == 0 else PANEL, LN))
        xx = x
        for i, t in enumerate(row):
            col = INK
            if cell_colors and (r, i) in cell_colors:
                col = cell_colors[(r, i)]
            text(p, xx + 16, yy + rh // 2 + 7, t, "s", col, size=fs)
            xx += cw[i]


def panel(p, x, y, w, h):
    rect(p, x, y, w, h, PANEL, LN)


def axis_linear(p, x, y, w, h, x0, x1, y0, y1, xt, yt, ylab=""):
    def X(v): return x + (v - x0) / (x1 - x0) * w
    def Y(v): return y + h - (v - y0) / (y1 - y0) * h
    panel(p, x, y, w, h)
    for t in yt:
        yy = Y(t)
        p.append('<line class="grid" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (x, yy, x + w, yy))
        text(p, x - 10, int(yy) + 6, ("%g 万" % (t / 10000.0)) if t >= 10000 else str(t),
             "tk", anchor="end")
    for t in xt:
        xx = X(t)
        p.append('<line class="ax" x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>'
                 % (xx, y + h, xx, y + h + 6))
        text(p, int(xx), y + h + 30, str(t), "tk", anchor="middle")
    if ylab:
        text(p, x + 10, y + 26, ylab, "n")
    return X, Y


def poly(p, X, Y, wl, c, col, sw=2.4, dash="", dots=0.0):
    pts = " ".join("%.1f,%.1f" % (X(a), Y(b)) for a, b in zip(wl, c))
    p.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="%s" %s/>'
             % (pts, col, sw, dash))
    if dots:
        for a, b in zip(wl, c):
            p.append('<circle cx="%.1f" cy="%.1f" r="%s" fill="%s"/>'
                     % (X(a), Y(b), dots, col))


# ============================================================
# 1 结论摘要
# ============================================================
p = svg_open()
text(p, 60, 48, "测量条件：SR-500i / R928 / SR430；光栅 1、入缝 10 µm、出口缝 10、DCLV −4 mV、"
                "BWTH 14、触发 B、HV 面板 −1000 V（Local 人工登记）", "b")
cw = [470, 470, 620, 320]
heads = ["项目", "样本 / 条件", "结果", "判读"]
rows = [
    ("暗条件六窗口", "n=2；0.1 / 0.02 nm", "峰/邻点比 0.74–1.21；全部 &lt;1.2", "无固定伪峰"),
    ("伪峰机制", "n=2；378.00，灯关", "settle 0.25/1.0 s：9.3–13.3 kcps；2.0 s：3.38–3.58 kcps", "移波 EMI 瞬态"),
    ("暗底（200–700 nm）", "n=2；1 nm；486 / 491 点", "1.236 / 1.243 kcps；无 >2× 尖峰；逐点差 10.9%", "非泊松时间噪声"),
    ("暗底扣减闭环", "n=51；灯关；200–700/10 nm", "净值中位 +99 cps；SD 167 cps", "无系统偏置"),
    ("汞灯全谱", "n=1；1501 点；250–550/0.2 nm", "1501/1501；546.07 = 535 kcps；无饱和", "主 Hg 线齐全"),
    ("4 mV 可用性", "250–550 nm；六窗口 / 暗底 / 全谱", "六窗口无峰；暗底闭环通过；全谱正常", "可用；限制在硬件条件"),
]
table(p, 60, 90, cw, heads, rows, rh=96, fs=20, head_h=64)
text(p, 60, 800, "结论：−4 mV 条件下，250–550 nm 常规光谱、六窗口判别与暗底扣减可用；限制不在阈值，", "b")
text(p, 60, 844, "而在 >700 nm 级次滤光、grating2 暗底、触发接触与高计数线性。", "b")
text(p, 60, 930, "统计口径：每个条件至少 2 遍；并列报告单次值；峰/邻点比 &lt;1.2 判为无峰；暗底噪声用去趋势 SD 与两遍差值描述。", "n")
save(p, "_g1.svg")

# ============================================================
# 2 测量条件与统计口径
# ============================================================
p = svg_open()
text(p, 60, 48, "所有比较在下列条件下完成；改变任一条件后重新测暗底或标定。", "b")
cw = [360, 470, 600, 450]
heads = ["参数", "设定", "依据 / 说明", "数据头字段"]
rows = [
    ("光栅 / 缝", "G1；入缝 10 µm；出口缝刻度 10", "缝 10 线宽 0.135–0.143 nm（435.8 / 546.1）", "grating, slit, 出口缝刻度"),
    ("鉴别器", "DCLV −4 mV；DCSL 1", "−2 mV 落在干扰分布内；−4 mV 在分布外", "DCLV, DCSL"),
    ("采集窗", "BWTH 14（0.3355 s）；nrec 1", "标准配置/自检/控制台统一 14", "BWTH, window"),
    ("触发 / 高压", "触发 B；HV −1000 V（Local 登记）", "模式 B 无物理时间零点；HV 不可程序读回", "trig, HV"),
    ("统计口径", "每条件 n≥2；并列报告", "峰/邻点 &lt;1.2；pb/tot &lt;0.03 为光子型；3σ 检测限", "—"),
    ("数据规模", "暗底 486/491；闭环 51；Hg 1501", "暗底 200–700/1 nm；闭环 200–700/10 nm；Hg 250–550/0.2 nm", "—"),
]
table(p, 60, 90, cw, heads, rows, rh=78, fs=19, head_h=64)

# 信号链示意
y0 = 690
text(p, 60, 660, "信号链与噪声注入点", "h")
boxes = [(60, "光源 / 等离子体"), (330, "单色仪 SR-500i"), (600, "PMT + 底座"),
         (870, "50 Ω 电缆"), (1140, "SR430"), (1410, "PC / 采集")]
for x, lab in boxes:
    rect(p, x, y0, 220, 72, BLUE_P, BLUE_M)
    text(p, x + 14, y0 + 44, lab, "s", BLUE_D, size=19)
for i in range(len(boxes) - 1):
    x1 = boxes[i][0] + 220; x2 = boxes[i + 1][0]
    p.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="3"/>'
             % (x1, y0 + 36, x2 - 6, y0 + 36, BLUE_M))
    p.append('<polygon points="%d,%d %d,%d %d,%d" fill="%s"/>'
             % (x2 - 6, y0 + 36, x2 - 18, y0 + 30, x2 - 18, y0 + 42, BLUE_M))
text(p, 60, 810, "噪声注入：PMT 高压引线/底座（主要，见第 3 页）；AUX1→TRIGGER 插接（见第 4 页）。", "s", BLUE_D)
text(p, 60, 862, "统计定义：CV = SD/均值；泊松预期 SD = √N / 窗宽；去趋势 SD 用 21 点局部中位残差；"
                "3σ 检测限按暗底残差 SD 计。", "n")
text(p, 60, 916, "判定：峰/邻点比 &lt;1.2 为无峰；SCAN? 未增长为触发失败；pb/tot &gt;0.01 提示突发；"
                "cps&gt;2×10⁶ 或 peak_bin=32767 判为饱和。", "n")
save(p, "_g2.svg")

# ============================================================
# 3 信号链与信号线排查
# ============================================================
p = svg_open()
text(p, 60, 48, "问题：−2 mV 下暗计数随上电状态与走线大幅漂移（68–3508 cps，50×）；需定位注入端。", "b")
# 对数柱
x, y, w, h = 60, 140, 1060, 600
ly0, ly1 = 0.0, 3.4     # log10(cps), 1..2500
def XL(v): return x + (v + 0.5) / 5.5 * w
def YL(v):
    lv = math.log10(max(v, 1.0))
    return y + h - (lv - ly0) / (ly1 - ly0) * h
panel(p, x, y, w, h)
for lv, lab in ((0, "1"), (1, "10"), (2, "100"), (3, "1000")):
    yy = y + h - (lv - ly0) / (ly1 - ly0) * h
    p.append('<line class="grid" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (x, yy, x + w, yy))
    text(p, x - 10, int(yy) + 6, lab, "tk", anchor="end")
text(p, x + 16, y + 58, "cps（对数轴）", "n")
items = [("输入口\n端接 50Ω", 3, BLUE_L, "26 counts"),
         ("电缆接上\n远端悬空", 1, BLUE_L, "7 counts"),
         ("电缆+PMT\n拔高压线", 64, BLUE_M, "172 counts"),
         ("电缆+PMT\nHV 关，引线接", 970, BLUE_D, "—"),
         ("电缆+PMT\nHV −1000 V", 1256, BLUE_D, "−2 mV")]
bw = 0.62
for i, (lab, v, col, note) in enumerate(items):
    x0 = XL(i)
    x1 = x0 + bw / 5.5 * w
    p.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>'
             % (x0, YL(v), x1 - x0, y + h - YL(v), col))
    text(p, int((x0 + x1) / 2), int(YL(v)) - 10, ("%.0f" % v) if v >= 10 else ("%.1f" % v),
         "s", BLUE_D, anchor="middle")
    for k, ln in enumerate(lab.split("\n")):
        text(p, int((x0 + x1) / 2), y + h + 30 + k * 26, ln, "n", anchor="middle")
text(p, x + 16, y + 34, "−2 mV 下不同接法的计数率", "h", BLUE_D)

# 右侧结论
rx = 1170
items2 = [("输入口端接 / 电缆开路", "3 / 1 cps", "SR430 输入与电缆均 &lt;5 cps"),
          ("HV 引线接回 PMT", "970–1256 cps", "注入端在 PMT 端，不在电缆"),
          ("拔掉高压引线", "64 cps（−93%）", "高压引线/底座为主通路"),
          ("50 Ω vs 75 Ω", "峰位同为 −2 mV", "宽度 σ≈1.0 vs 2.0 mV；阻抗 0.18 dB 解释不了 16×"),
          ("位置相关拾取", "仅 1 m 50 Ω 线、−2 mV", "−4 mV 消失；间歇，不作稳定结论")]
yy = 140
for a, b, c in items2:
    rect(p, rx, yy, 770, 104, PANEL, LN)
    text(p, rx + 18, yy + 36, a, "b", BLUE_D, size=23)
    text(p, rx + 18, yy + 68, b, "s", INK)
    text(p, rx + 300, yy + 68, c, "n", SUB)
    yy += 112
text(p, 60, 850, "判读：干扰从 PMT 端（高压引线/底座）进入；信号电缆与 SR430 输入不是主源。", "b", BLUE_D)
text(p, 60, 892, "−4 mV 将阈值移出干扰分布；50 Ω 改善的是分布宽度与脉冲保真，不是干扰水平。", "b")
save(p, "_g3.svg")

# ============================================================
# 4 触发链路问题
# ============================================================
p = svg_open()
text(p, 60, 48, "现象：固定波长连采时 SCAN? 未增长，整点丢失 6.7–42%；检查触发线、时序与重试。", "b")
items = [("基线（60 点 ×2）", 28.0, "n=120", BLUE_D),
         ("SSCN 上膛 0.60 s", 28.0, "n=60", BLUE_M),
         ("TRLV +1.0 V", 18.0, "n=60", BLUE_M),
         ("TRSL 0（上升沿）", 42.0, "n≈60", BLUE_M),
         ("PAUS 后静置 0.5 s", 22.5, "n=40", BLUE_M),
         ("点间空闲 1.5 s", 10.0, "n=80", BLUE_M),
         ("轻推/插紧 BNC", 10.0, "n=120", BLUE_M),
         ("75 Ω 触发线", 6.7, "n=120", BLUE_D)]
x, y, w, h = 440, 140, 800, 560
def XR(v): return x + v / 45.0 * w
panel(p, x, y, w, h)
for t in (0, 10, 20, 30, 40):
    xx = XR(t)
    p.append('<line class="grid" x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>' % (xx, y, xx, y + h))
    text(p, int(xx), y + h + 28, "%d%%" % t, "tk", anchor="middle")
for i, (lab, v, n, col) in enumerate(items):
    yy = y + 16 + i * 66
    text(p, 60, yy + 26, lab, "s", INK)
    text(p, 375, yy + 26, n, "n", GRAY, anchor="end")
    p.append('<rect x="%d" y="%d" width="%.1f" height="34" fill="%s"/>'
             % (x, yy, max(2.0, XR(v) - x), col))
    text(p, int(XR(v)) + 10, yy + 25, "%.1f%%" % v, "s", BLUE_D)
text(p, x + 16, y + h - 16, "失败率（%）", "n")
text(p, 60, 790, "失败瞬间：SCAN?=0 约 70%（触发未被接受，MCSS 仍在上膛态）；SCAN?=1 约 30%（记录迟到）；"
                 "ERRS? bit6 常见。", "s")
text(p, 60, 834, "推 BNC 后 12/120（10%）；换回 75 Ω 8/120（6.7%），与 50 Ω 8.9% 无统计差异（p≈0.5）。", "s")
text(p, 60, 878, "⇒ 决定因素是插接接触，不是阻抗；rc74/rc75 的按点重试在 101 点扫描中 101/101 零缺失。", "b", BLUE_D)
text(p, 60, 940, "残留：细扫仍偶发 1–3 点丢失；下一步换 TRIGGER 端口/换线，把“线”与“母座”分开。", "n")
save(p, "_g4.svg")

# ============================================================
# 5 暗条件出峰机制
# ============================================================
p = svg_open()
text(p, 60, 48, "现象：−2 mV 下 378.00 等 6 个窗口出现单点宽峰；−4 mV 下两遍无峰。", "b")
text(p, 60, 92, "机制检验：同一 378.00 单点，改变 settle，观察峰是否随移波后等待时间消失。", "b")
x, y, w, h = 60, 150, 1120, 600
def XS(v): return x + v / 4.6 * w
def YS(v): return y + h - v / 16000.0 * h
panel(p, x, y, w, h)
for t in (0, 4000, 8000, 12000, 16000):
    yy = YS(t)
    p.append('<line class="grid" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (x, yy, x + w, yy))
    text(p, x - 10, int(yy) + 6, ("%g 万" % (t / 10000.0)) if t >= 10000 else str(t), "tk", anchor="end")
groups = [(0.0, "默认 0.25 s", [13300, 12700, 9300]),
          (1.2, "1.0 s", [12484]),
          (2.5, "2.0 s", [3579, 3371]),
          (3.7, "3.0 s", [4590, 3195])]
for gx, glab, vals in groups:
    bw = 0.16
    for k, v in enumerate(vals):
        xx = XS(gx + k * bw)
        p.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>'
                 % (xx, YS(v), bw / 4.6 * w - 3, y + h - YS(v), BLUE_M if v > 6000 else "#BFBFBF"))
    lab = " / ".join("%.2f" % (v / 1000.0) for v in vals) + "k"
    text(p, int(XS(gx + len(vals) * bw / 2)), int(YS(max(vals))) - 12, lab, "s", BLUE_D, anchor="middle")
    text(p, int(XS(gx + 0.24)), y + h + 32, glab, "s", anchor="middle")
p.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-dasharray="5,5"/>'
         % (x, YS(1500), x + w, YS(1500), BLUE_M))
text(p, x + 340, int(YS(1500)) - 10, "−4 mV 暗底 ≈1.5 kcps", "s", BLUE_D)

rx = 1220
items2 = [("11,054 → 3.2–3.6 k", "定点 378.00：第 1 样本 → 3.3 s 后"),
          ("5,123 / 4,011", "错开网格（377.51 起）：无峰"),
          ("68,255 cps", "−2 mV：600 nm 无灯线仍有地板"),
          ("3,579 / 3,371", "settle 2.0 s：378 峰消失"),
          ("3,281", "409 窗 settle 2.0 s：同样消失")]
yy = 150
for a, b in items2:
    rect(p, rx, yy, 720, 96, PANEL, LN)
    p.append('<rect x="%d" y="%d" width="6" height="96" fill="%s"/>' % (rx, yy, BLUE_M))
    text(p, rx + 24, yy + 40, a, "h", BLUE_D, size=27)
    text(p, rx + 24, yy + 74, b, "s", SUB)
    yy += 104
text(p, 60, 850, "机制：光栅移波后 1–2 s 的电学 EMI 瞬态（电机保持/驱动）；−2 mV 阈值将其计入，"
                "−4 mV 不敏感。", "b", BLUE_D)
text(p, 60, 894, "处置：保持 −4 mV；若必须 −2 mV，settle ≥2 s 或每点弃首条；“六窗口禁用”只对 −2 mV 成立。", "s")
save(p, "_g5.svg")

# ============================================================
# 6 4 mV 标准条件的可用性
# ============================================================
p = svg_open()
text(p, 60, 48, "条件：DCLV −4 mV、BWTH 14、出口缝 10、HV −1000 V；评价暗底、扣减与强/弱线信噪比。", "b")

# 左：暗底
x, y, w, h = 60, 120, 1020, 460
def XD(v): return x + (v - 200) / 500.0 * w
def YD(v): return y + h - v / 2000.0 * h
panel(p, x, y, w, h)
for t in (0, 500, 1000, 1500, 2000):
    yy = YD(t)
    p.append('<line class="grid" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (x, yy, x + w, yy))
    text(p, x - 10, int(yy) + 6, str(t), "tk", anchor="end")
for t in (200, 300, 400, 500, 600, 700):
    xx = XD(t)
    p.append('<line class="ax" x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>' % (xx, y + h, xx, y + h + 6))
    text(p, int(xx), y + h + 30, str(t), "tk", anchor="middle")
for f, col, sw in ((R1, "#B4C7E7", 1.1), (R2, "#8FAADC", 1.1)):
    wl, c = load(f)
    poly(p, XD, YD, wl, c, col, sw)
wl, c = load(FORMAL)
poly(p, XD, YD, wl, c, BLUE_D, 2.6)
p.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-dasharray="5,5"/>'
         % (x, YD(1243), x + w, YD(1243), BLUE_D))
text(p, x + 18, int(YD(1243)) - 10, "均值 1,243 cps", "s", BLUE_D)
text(p, x + 16, y + 32, "暗底：r1（灰蓝）/ r2（蓝）/ 正式件（深蓝，25 nm 中位平滑）", "n")

# 右上：闭环残差直方图
hx, hy, hw, hh = 1120, 170, 820, 260
vals = [r[2] for r in load3(CLOSED)]
bins = list(range(-600, 601, 100))
counts = [0] * (len(bins) - 1)
for v in vals:
    k = min(len(counts) - 1, max(0, int((v + 600) // 100)))
    counts[k] += 1
mx = max(counts) if counts else 1
def XH(v): return hx + (v + 600) / 1200.0 * hw
def YH(v): return hy + hh - v / (mx * 1.15) * hh
panel(p, hx, hy, hw, hh)
for k, cnt in enumerate(counts):
    x0 = XH(bins[k]); x1 = XH(bins[k + 1])
    p.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>'
             % (x0 + 2, YH(cnt), x1 - x0 - 4, hy + hh - YH(cnt), BLUE_M))
p.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="%s"/>'
         % (XH(0), hy, XH(0), hy + hh, BLUE_D))
for t in (-500, 500):
    p.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="%s" stroke-dasharray="5,5"/>'
             % (XH(t), hy, XH(t), hy + hh, BLUE_M))
for t in (-500, 0, 500):
    text(p, int(XH(t)), hy + hh + 28, "%+d" % t, "tk", anchor="middle")
text(p, hx, 120, "bg_sub 闭环净值分布（n=51）", "h", BLUE_D)
text(p, hx, 152, "中位 +99 / 均值 +46 / SD 167 cps；虚线为 3σ≈±500 cps", "s", SUB)
text(p, hx + 16, hy + hh + 58, "残差（cps）", "n")

# 右下：S/B 表
cw = [190, 230, 210, 190]
heads = ["线 (nm)", "净峰高 (cps)", "暗底 (cps)", "S/B"]
rows = [("546.07", "535,438", "1,243", "431×"),
        ("435.83", "408,599", "1,243", "329×"),
        ("253.65", "177,148", "1,243", "142×"),
        ("404.66", "82,740", "1,243", "67×"),
        ("313.16", "17,604", "1,243", "14×"),
        ("302.15 / 334.15", "6,083 / 6,083", "1,243", "4.9×")]
table(p, 1120, 500, cw, heads, rows, rh=36, fs=16, head_h=42)
text(p, 60, 660, "可用性：250–550 nm 常规光谱、六窗口判别与暗底扣减可用；强线 S/B 67–431×，", "b", BLUE_D)
text(p, 60, 702, "弱线 302/334 nm S/B≈5×，需增大 nrec 或定点长采，不宜用单点粗扫定量。", "b", BLUE_D)
text(p, 60, 754, "限制：出口缝仅 10（标定只对 10 有效）；&gt;700 nm 无级次滤光；", "s")
text(p, 60, 796, "grating2 暗底未单独测；2×10⁵–2×10⁶ 线性未验；模式 A 已验正脉冲/1 Hz/nrec≤10；HV 只能人工登记。", "s")
text(p, 60, 850, "3σ 检测限（按暗底残差 SD 167 cps）≈ 0.5 kcps；定量弱线应配合 nrec/长积分与重复测量。", "s")
save(p, "_g6.svg")

# ============================================================
# 7 其他调试工作与下一步
# ============================================================
p = svg_open()
text(p, 60, 48, "2026-10-27 至 10-31 的其余仪器调试结果与下一步安排。", "b")
cw = [300, 1120, 460]
heads = ["项目", "结果", "判读"]
rows = [
    ("G1 波长标定（缝 10）", "四锚点残差 −0.002 / −0.002 / −0.003 / +0.007 nm", "满足 ≤0.02 nm"),
    ("G2 波长标定（缝 10）", "577/579 残差 −0.012/−0.017、−0.020/−0.028 nm；>580 未独立验证", "577/579 可用"),
    ("出口缝 25→10", "FWHM 0.26→0.135–0.143 nm；峰高 60–70%；峰位 −0.045 nm", "定量用缝 10"),
    ("强线线性（4.5×10⁵）", "BWTH 12/13 两遍差 0.5%；BWTH14 被突发污染", "无可见死时间"),
    ("1 h 长稳（546.1）", "剔除突发 CV 9.4%；1 h 漂 −9%；内标法比值漂 19.9%", "内标无效，需括弧法"),
    ("双光栅拼接（577）", "g2/g1=1.19（两遍差 2.4%）；同线位置差 0.11 nm", ">575 以 G2 为准"),
    ("UV 段（200–255）", "253.65 为唯一可用线；200–250 无线；本底 ~1.5 kcps", "UV 下限 253.65"),
    (">700 nm 鬼线", "507.2=2×253.65；730=2×365；760.9=3×253.65；809.3=2×404.66", "无级次滤光，不可用"),
]
table(p, 60, 90, cw, heads, rows, rh=64, fs=18, head_h=56)

text(p, 60, 700, "下一步（按对数据正确性的影响排序）", "h", BLUE_D)
steps = [("P1", "触发接触：换 TRIGGER 端口 / 换线，复测 60 点 ×2", "残留 2–3% 丢点"),
         ("P1", "grating2 暗底：补测 200–700 nm 两遍或放宽暗底比对", ">575 nm 扣减"),
         ("P1", "2×10⁵–2×10⁶ 线性：BWTH 11/12/13 各两遍", "高计数定量"),
         ("P2", "模式 A：外部 TTL 触发，TRLV/TRSL 同步改", "时间分辨"),
         ("P2", ">700 nm：采购长通滤光片（先确认轮位尺寸）", "级次鬼线"),
         ("P2", "HV：改 remote 控压或强制面板核对", "HV 可追溯")]
yy = 740
for i, (pri, a, b) in enumerate(steps):
    col = BLUE_D if pri == "P1" else BLUE_M
    text(p, 60, yy + i * 40, pri, "s", col, size=20)
    text(p, 110, yy + i * 40, a, "s", INK, size=20)
    text(p, 1540, yy + i * 40, b, "n", GRAY)
text(p, 60, 990, "前放：灯信号在 −4 mV 下 435.8 nm S/B≈329×，当前瓶颈不是阈值/前放；前放结论仅适用于摆镜=0 的旧数据。", "n")
save(p, "_g7.svg")
