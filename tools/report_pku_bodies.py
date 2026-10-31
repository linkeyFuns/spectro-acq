# -*- coding: utf-8 -*-
"""按北大组会模板生成 4 页正文图（2000×1000，标题由模板占位符负责）。"""
import os

D = "现场验证_SR430快照/"
FULL = D + "spectrum_300-550nm_step1nm_bwth14_20261030175738_cyx-8kw.csv"
ZOOM = D + "spectrum_377.6-378.4nm_step0.02nm_gr1_bwth14_fail1_20261030221817_grid002.csv"
OFF = D + "spectrum_377.51-378.49nm_step0.02nm_gr1_bwth14_fail3_20261030222006_grid-offset.csv"
W, H = 2000, 1000
ACC = "#990000"
INK = "#1f2329"
SUB = "#5b6672"
LN = "#e3e6ea"
PANEL = "#fbfbfc"
BLUE = "#2c7fb8"

CSS = """<style>
 text{font-family:"Microsoft YaHei","Segoe UI",Arial,sans-serif}
 .kpi{font-size:64px;font-weight:700;fill:%s}
 .kpil{font-size:22px;fill:%s}
 .h{font-size:30px;font-weight:600;fill:%s}
 .b{font-size:26px;fill:%s}
 .s{font-size:21px;fill:%s}
 .n{font-size:18px;fill:%s}
 .tk{font-size:18px;fill:#44505f}
 .grid{stroke:#eceff3}
 .ax{stroke:#a8b0ba}
</style>""" % (ACC, SUB, INK, INK, SUB, "#8a94a0")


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


def svg_open():
    return ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H),
            CSS, '<rect width="%d" height="%d" fill="#ffffff"/>' % (W, H)]


def save(p, name):
    p.append("</svg>")
    with open(name, "w", encoding="utf-8") as fh:
        fh.write("\n".join(p))
    print("wrote", name)


def panel(p, x, y, w, h, x0, x1, y0, y1, xt, yt):
    def X(v): return x + (v - x0) / (x1 - x0) * w
    def Y(v): return y + h - (v - y0) / (y1 - y0) * h
    p.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s" stroke="%s"/>' % (x, y, w, h, PANEL, LN))
    for t in yt:
        lab = "0" if t == 0 else ("%g 万" % (t / 10000.0) if t >= 10000 else "%d" % t)
        p.append('<line class="grid" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (x, Y(t), x + w, Y(t)))
        p.append('<text class="tk" x="%d" y="%.1f" text-anchor="end">%s</text>' % (x - 10, Y(t) + 6, lab))
    for t in xt:
        p.append('<line class="ax" x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>' % (X(t), y + h, X(t), y + h + 6))
        p.append('<text class="tk" x="%.1f" y="%d" text-anchor="middle">%s</text>' % (X(t), y + h + 30, t))
    return X, Y


def curve(p, x, y, w, h, x0, x1, y0, y1, wl, c, col, sw=3.0, dash="", dots=0.0):
    def X(v): return x + (v - x0) / (x1 - x0) * w
    def Y(v): return y + h - (v - y0) / (y1 - y0) * h
    pts = " ".join("%.1f,%.1f" % (X(a), Y(b)) for a, b in zip(wl, c))
    p.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="%s" %s/>' % (pts, col, sw, dash))
    if dots:
        for a, b in zip(wl, c):
            p.append('<circle cx="%.1f" cy="%.1f" r="%s" fill="%s"/>' % (X(a), Y(b), dots, col))


# ---------------- 正文 1：结论 ----------------
p = svg_open()
cards = [("&lt;0.04 nm", "峰宽（仪器线宽 0.14 nm）"),
         ("+14 kcps", "加性幅度，与入射光强无关"),
         ("+0.10 nm", "换光栅后整体平移 = 两片零点差")]
for i, (v, l) in enumerate(cards):
    x = 60 + i * 640
    p.append('<rect x="%d" y="30" width="600" height="160" rx="6" fill="%s" stroke="%s"/>' % (x, PANEL, LN))
    p.append('<rect x="%d" y="30" width="6" height="160" fill="%s"/>' % (x, ACC))
    p.append('<text class="kpi" x="%d" y="128">%s</text>' % (x + 32, v))
    p.append('<text class="kpil" x="%d" y="164">%s</text>' % (x + 32, l))
p.append('<text class="b" x="60" y="260">六个“线”不是谱线：宽度比仪器线宽窄 5–7 倍，位置随光栅角走，幅度不随光源与光强变。</text>')
p.append('<text class="b" x="60" y="306">它们是色散之后、由固定光学面（出口缝 / 摆镜 / PMT 窗口，或两镜之一）送入 PMT 的一小束镜面反光。</text>')
x, y, w, h = 60, 370, 1180, 560
panel(p, x, y, w, h, 377.5, 378.5, 0, 22000,
      [377.5, 377.7, 377.9, 378.1, 378.3, 378.5], [0, 5000, 10000, 15000, 20000])
wl, c = load(ZOOM)
curve(p, x, y, w, h, 377.5, 378.5, 0, 22000, wl, c, ACC, 3.0, "", 3.6)
wl, c = load(OFF)
curve(p, x, y, w, h, 377.5, 378.5, 0, 22000, wl, c, BLUE, 2.2, 'stroke-dasharray="6,5"', 3.0)
p.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#9aa3ae" stroke-dasharray="4,6"/>'
         % (x + 0.5 * w, y, x + 0.5 * w, y + h))
p.append('<text class="s" x="%d" y="%d" style="fill:%s">对齐网格：378.00 单点 20,406</text>' % (x + 26, y + 44, ACC))
p.append('<text class="s" x="%d" y="%d" style="fill:%s">错开网格：劈成两个半高点 → 峰心 378.00 ± 0.01</text>' % (x + 26, y + 78, BLUE))
notes = ["灯关、等离子体关", "本底 4–6 kcps；峰 20,406 cps", "",
         "同一条“线”在 409.00 也出现：", "21:29 37,587（无峰）", "→ 21:36 49,934（有峰）", "",
         "比移波重复性还窄", "⇒ 命中与否取决于", "　 光栅实际停在哪儿"]
for i, t in enumerate(notes):
    p.append('<text class="s" x="1300" y="%d">%s</text>' % (420 + i * 42, t))
p.append('<rect x="1290" y="360" width="650" height="2" fill="%s"/>' % LN)
save(p, "_body1.svg")

# ---------------- 正文 2：现象 ----------------
p = svg_open()
x, y, w, h = 60, 40, 1150, 620
panel(p, x, y, w, h, 300, 550, 0, 22000, [300, 350, 400, 450, 500],
      [0, 5000, 10000, 15000, 20000])
wl, c = load(FULL)
curve(p, x, y, w, h, 300, 550, 0, 22000, wl, c, BLUE, 2.0, "", 2.8)
for t, lab in [(301, "301"), (329, "329"), (368, "368"), (378, "378"), (409, "409"), (527, "527")]:
    xx = x + (t - 300) / 250.0 * w
    p.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="%s" stroke-dasharray="3,5" opacity="0.6"/>'
             % (xx, y, xx, y + h, ACC))
    if t != 301:
        p.append('<text class="tk" x="%.1f" y="%d" style="fill:%s" text-anchor="middle">%s</text>' % (xx, y + 26, ACC, lab))
p.append('<text class="s" x="%d" y="%d" style="fill:%s">六个固定窄峰：301 / 329 / 368 / 378 / 409 / 527（+555 弱）</text>' % (x + 24, y + 62, ACC))
p.append('<text class="s" x="%d" y="%d">峰/本地中位 2.6–4.4×；2/4/6/8 kW 四遍位置与幅度不变</text>' % (x + 24, y + 94))
x2, y2, w2, h2 = 1270, 40, 670, 620
panel(p, x2, y2, w2, h2, 377.6, 378.4, 0, 22000,
      [377.6, 377.8, 378.0, 378.2, 378.4], [0, 5000, 10000, 15000, 20000])
wl, c = load(ZOOM)
curve(p, x2, y2, w2, h2, 377.6, 378.4, 0, 22000, wl, c, ACC, 3.0, "", 3.6)
p.append('<text class="h" x="1270" y="720">378 nm 窗口 · 0.02 nm</text>')
p.append('<text class="s" x="1270" y="764">单点、FWHM ≈0.02–0.03 nm</text>')
p.append('<text class="s" x="1270" y="798">仪器线宽 0.14 nm → 窄 5–7 倍</text>')
p.append('<text class="s" x="60" y="730">同期的真突发（另案）：321 / 361 / 401 / 448，peak_bin/total 0.10–0.32 —— 与本组窄峰性质不同。</text>')
p.append('<text class="s" x="60" y="774">1 nm 网格把峰位量化到整数；真实峰心在 378.00 ± 0.01 nm。</text>')
p.append('<text class="s" x="60" y="818">四个功率档横跨 3.5 小时，峰位与幅度保持稳定 ⇒ 与放电状态无关。</text>')
p.append('<rect x="60" y="850" width="1880" height="2" fill="%s"/>' % LN)
p.append('<text class="n" x="60" y="900">数据：spectrum_300-550nm_step1nm_…_cyx-8kw.csv（及 2/4/6 kW 三份）；spectrum_377.6-378.4nm_step0.02nm_…_grid002.csv</text>')
save(p, "_body2.svg")

# ---------------- 正文 3：判据 ----------------
p = svg_open()
rows = [("线宽", "0.02 nm 扫 377.6–378.4", "378.00 单点 20,406；377.98/378.02 = 9,081/5,841", "非谱线"),
        ("光源", "汞灯 272,188 → 4,975 cps；等离子体关", "峰净增 +15.2 k，不变", "非汞灯 / 非放电"),
        ("光强", "本底 3.5 k / 5 k / 35 k 三档", "净增 +11…15 k，不正比", "非散射 / 非鬼线"),
        ("采集窗口", "保存 1024 时间 bin", "前后段计数比 ≈1；pb/tot 0.004", "非多采一段 / 多触发"),
        ("光栅", "光栅 1 → 光栅 2", "378.00→378.10；409.00→409.10（+0.10）", "非光栅表面"),
        ("滤片轮", "第 1 → 第 2 位", "峰位不动（378.10）", "非滤片轮")]
tx, ty = 60, 40
cw = [230, 520, 840, 290]
rh = 118
p.append('<rect x="%d" y="%d" width="%d" height="78" fill="%s"/>' % (tx, ty, sum(cw), ACC))
xx = tx
for i, hh in enumerate(["判据", "做法", "实测", "排除"]):
    p.append('<text class="s" x="%d" y="%d" style="fill:#ffffff;font-size:23px">%s</text>' % (xx + 24, ty + 50, hh))
    xx += cw[i]
for r, row in enumerate(rows):
    yy = ty + 78 + r * rh
    bg = "#ffffff" if r % 2 == 0 else "#f7f8fa"
    p.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s" stroke="%s"/>' % (tx, yy, sum(cw), rh, bg, LN))
    xx = tx
    for i, t in enumerate(row):
        cls = "b" if i in (0, 3) else "s"
        col = ACC if i == 3 else INK
        p.append('<text class="%s" x="%d" y="%d" style="fill:%s%s">%s</text>'
                 % (cls, xx + 24, yy + 70, col, ";font-size:23px" if i == 3 else "", t))
        xx += cw[i]
p.append('<rect x="60" y="840" width="1880" height="2" fill="%s"/>' % LN)
p.append('<text class="h" x="60" y="902">剩余可能</text>')
p.append('<text class="b" x="60" y="952">两片光栅共用的那段光路：出口缝 / 出口摆镜 / PMT 窗口（出射侧），或两块球面镜之一（入射侧）。</text>')
save(p, "_body3.svg")

# ---------------- 正文 4：定位与处置 ----------------
p = svg_open()
steps = [("① 换光栅 1→2", "峰整体 +0.10 nm（378.00→378.10、409.00→409.10）", "同一物理角度 ⇒ 不在光栅刻划面，在共用光路"),
         ("② 换滤片轮 1→2", "峰位不动（378.10）", "排除滤片轮"),
         ("③ 开盖手电侧照", "停 378.0 亮、挪 377.8 就暗的那个点", "螺钉头 / 缝口毛刺 / 镜边 / 窗口灰尘")]
for i, (a, b, c) in enumerate(steps):
    yy = 30 + i * 210
    p.append('<rect x="60" y="%d" width="1120" height="190" rx="6" fill="%s" stroke="%s"/>' % (yy, PANEL, LN))
    p.append('<rect x="60" y="%d" width="6" height="190" fill="%s"/>' % (yy, ACC))
    p.append('<text class="h" x="90" y="%d">%s</text>' % (yy + 48, a))
    p.append('<text class="s" x="90" y="%d">%s</text>' % (yy + 92, b))
    p.append('<text class="s" x="90" y="%d" style="fill:%s">%s</text>' % (yy + 132, ACC, c))
p.append('<text class="h" x="1240" y="62">验收判据（修好后复测）</text>')
for i, (lab, now, ok) in enumerate([("378.00 / 377.80", "21,049 / 5,457 ≈ 3.9", "&lt; 1.2"),
                                   ("409.00 / 408.80", "18,805 / 5,400 ≈ 3.5", "&lt; 1.2")]):
    by = 90 + i * 150
    p.append('<rect x="1240" y="%d" width="700" height="130" rx="6" fill="%s" stroke="%s"/>' % (by, PANEL, LN))
    p.append('<text class="s" x="1266" y="%d">%s</text>' % (by + 40, lab))
    p.append('<text class="b" x="1266" y="%d" style="fill:%s;font-size:30px">%s</text>' % (by + 92, ACC, now))
    p.append('<text class="b" x="1730" y="%d" style="font-size:28px">%s</text>' % (by + 92, ok))
p.append('<text class="h" x="1240" y="470">处置</text>')
p.append('<text class="s" x="1240" y="514">出射段加黑色挡片 / 黑化；入射镜与窗口只吹扫，不触碰光栅刻划面。</text>')
p.append('<text class="h" x="1240" y="580">若找不到亮点</text>')
p.append('<text class="s" x="1240" y="624">灯关 + 高压开，0.02 nm 复扫 377.90–378.10（本底 1.1 k 时更醒目）；</text>')
p.append('<text class="s" x="1240" y="660">同步查 AUX1 触发 EMI。</text>')
p.append('<rect x="60" y="690" width="1880" height="270" rx="6" fill="#fdf6f5" stroke="#e8d2d0"/>')
p.append('<text class="h" x="90" y="740">口径增量（拟并入《光谱测量口径》）</text>')
p.append('<text class="s" x="90" y="790">1. 找线 / 认线步长 ≤0.1 nm：1 nm 会整条漏线（404.66 实测被漏）。</text>')
p.append('<text class="s" x="90" y="836">2. 伪峰窗口：光栅1 301/329/368/378/409/527；光栅2 对应 +0.10 nm，修好前禁用于定量与认线。</text>')
p.append('<text class="s" x="90" y="882">3. 换光栅后所有波长坐标整体平移约 0.10 nm，跨栅拼接须显式修正。</text>')
p.append('<text class="n" x="90" y="930">完整推导、数据索引与复现命令见《出峰检查报告_20261030.md》。</text>')
save(p, "_body4.svg")
