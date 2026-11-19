# -*- coding: utf-8 -*-
"""生成可编辑版组会 PPT：原生文本框、表格、形状、图表；模板标题/校徽保留。"""
import os
import csv
import statistics as st
import win32com.client as win32

B = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24"
EXCEL_APP = None
SRC = os.path.join(B, "_edit_src.pptx")
DST = os.path.join(B, "诊断报告_20261031_汇报_可编辑版.pptx")
D = os.path.join(B, "现场验证_SR430快照")
R1 = os.path.join(D, "darkscan_200-700nm_step1nm_bwth14_20261031162715.csv")
R2 = os.path.join(D, "darkscan_200-700nm_step1nm_bwth14_20261031164347.csv")
FORMAL = os.path.join(B, "暗本底扫描基线.csv")
CLOSED = os.path.join(D, "spectrum_200-700nm_step10nm_gr1_bwth14_20261031175318.csv")

# 2000x1000 设计坐标 → 幻灯片图片区
OX, OY, SX, SY = 39.6, 79.2, 880.8 / 2000.0, 440.4 / 1000.0
BLUE_D, BLUE_M, BLUE_L = "1F4E79", "2E75B6", "9DC3E6"
BLUE_P = "DEEBF7"
INK, SUB, GRAY, LINE = "1F2329", "595959", "7F7F7F", "D9E2F3"
WHITE = "FFFFFF"


def X(v): return OX + v * SX
def Y(v): return OY + v * SY
def W(v): return v * SX
def H(v): return v * SY
def FS(px): return max(7.0, px * 0.46)


def bgr(h):
    h = h.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r | (g << 8) | (b << 16)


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


def load_closed():
    out = []
    for line in open(CLOSED, encoding="utf-8-sig"):
        if line.startswith("#") or line.lower().startswith("wavelength"):
            continue
        p = line.strip().split(",")
        if len(p) >= 3:
            try:
                out.append(float(p[2]))
            except ValueError:
                pass
    return out


def add_text(slide, x, y, w, h, s, size=9.5, color=INK, bold=False,
             align=1, name="Microsoft YaHei", anchor=1, spacing=1.0):
    sh = slide.Shapes.AddTextbox(1, X(x), Y(y), W(w), H(h))
    tf = sh.TextFrame
    tf.WordWrap = True
    tf.AutoSize = 0
    tf.MarginLeft = 0
    tf.MarginRight = 0
    tf.MarginTop = 0
    tf.MarginBottom = 0
    tf.VerticalAnchor = anchor
    tr = tf.TextRange
    tr.Text = s
    tr.Font.Name = name
    tr.Font.Size = size
    tr.Font.Bold = -1 if bold else 0
    tr.Font.Color.RGB = bgr(color)
    tr.ParagraphFormat.Alignment = align
    tr.ParagraphFormat.SpaceWithin = spacing
    return sh


def add_rect(slide, x, y, w, h, fill=WHITE, line=LINE, rounded=False, lw=0.75):
    shp = 5 if rounded else 1
    sh = slide.Shapes.AddShape(shp, X(x), Y(y), W(w), H(h))
    sh.Fill.ForeColor.RGB = bgr(fill)
    sh.Line.ForeColor.RGB = bgr(line)
    sh.Line.Weight = lw
    return sh


def add_table(slide, x, y, colw, heads, rows, row_h=70, head_h=60,
              fs=9.0, head_fs=9.5, first_bold=True):
    nrow, ncol = len(rows) + 1, len(heads)
    sh = slide.Shapes.AddTable(nrow, ncol, X(x), Y(y), W(sum(colw)), H(head_h + row_h * len(rows)))
    tb = sh.Table
    for i, cw in enumerate(colw):
        tb.Columns(i + 1).Width = W(cw)
    tb.Rows(1).Height = H(head_h)
    for r in range(2, nrow + 1):
        tb.Rows(r).Height = H(row_h)
    for c, h in enumerate(heads, 1):
        cell = tb.Cell(1, c)
        cell.Shape.Fill.ForeColor.RGB = bgr(BLUE_D)
        cell.Shape.TextFrame.TextRange.Text = h
        tr = cell.Shape.TextFrame.TextRange
        tr.Font.Name = "Microsoft YaHei"
        tr.Font.Size = head_fs
        tr.Font.Bold = -1
        tr.Font.Color.RGB = bgr(WHITE)
        tr.ParagraphFormat.Alignment = 1
        cell.Shape.TextFrame.VerticalAnchor = 3
        cell.Shape.TextFrame.MarginLeft = 4
        cell.Shape.TextFrame.MarginRight = 3
    for r, row in enumerate(rows, 2):
        for c, t in enumerate(row, 1):
            cell = tb.Cell(r, c)
            cell.Shape.Fill.ForeColor.RGB = bgr(WHITE if r % 2 == 0 else "F7F9FC")
            cell.Shape.TextFrame.TextRange.Text = str(t)
            tr = cell.Shape.TextFrame.TextRange
            tr.Font.Name = "Microsoft YaHei"
            tr.Font.Size = fs
            tr.Font.Bold = -1 if (first_bold and c == 1) else 0
            tr.Font.Color.RGB = bgr(BLUE_D if (first_bold and c == 1) else INK)
            tr.ParagraphFormat.Alignment = 1
            cell.Shape.TextFrame.VerticalAnchor = 3
            cell.Shape.TextFrame.MarginLeft = 4
            cell.Shape.TextFrame.MarginRight = 3
    return sh


def style_chart(ch, colors, log=False, ymin=None, ymax=None, yunit=None,
                legend=False, labels=False, numfmt="0", tick_spacing=None):
    ch.HasTitle = False
    try:
        ch.ChartTitle.Delete()
    except Exception:
        pass
    ch.HasLegend = -1 if legend else 0
    if legend:
        ch.Legend.Position = -4107          # bottom
        ch.Legend.Font.Size = 8
        ch.Legend.Font.Color = bgr(SUB)
    ch.ChartArea.Format.Fill.ForeColor.RGB = bgr(WHITE)
    ch.ChartArea.Format.Line.Visible = 0
    ch.PlotArea.Format.Fill.ForeColor.RGB = bgr(WHITE)
    ch.PlotArea.Format.Line.Visible = 0
    for i, c in enumerate(colors, 1):
        if i > ch.SeriesCollection().Count:
            break
        s = ch.SeriesCollection(i)
        s.Format.Fill.ForeColor.RGB = bgr(c)
        s.Format.Line.ForeColor.RGB = bgr(c)
        s.Format.Line.Weight = 1.5
        if labels:
            s.HasDataLabels = True
            dl = s.DataLabels()
            dl.Font.Size = 7
            dl.NumberFormat = numfmt
    for ax in (1, 2):
        a = ch.Axes(ax)
        a.Format.Line.ForeColor.RGB = bgr("A6A6A6")
        a.TickLabels.Font.Size = 8.5
        a.TickLabels.Font.Color = bgr(SUB)
        a.HasMajorGridlines = (ax == 2)
        if ax == 2 and a.HasMajorGridlines:
            a.MajorGridlines.Format.Line.ForeColor.RGB = bgr("E7E6E6")
            a.MajorGridlines.Format.Line.Weight = 0.5
    if log:
        ch.Axes(2).ScaleType = -4133
        ch.Axes(2).MinimumScale = 1
        ch.Axes(2).MaximumScale = 2000
    else:
        if ymin is not None:
            ch.Axes(2).MinimumScale = ymin
        if ymax is not None:
            ch.Axes(2).MaximumScale = ymax
        if yunit is not None:
            ch.Axes(2).MajorUnit = yunit
    if tick_spacing:
        ch.Axes(1).TickLabelSpacing = tick_spacing


def add_chart(slide, kind, x, y, w, h, cats, series, colors,
              log=False, ymin=None, ymax=None, yunit=None, legend=False,
              labels=False, numfmt="0", tick_spacing=None):
    sh = slide.Shapes.AddChart2(-1, kind, X(x), Y(y), W(w), H(h))
    ch = sh.Chart
    ch.ChartData.Activate()
    wb = ch.ChartData.Workbook
    global EXCEL_APP
    EXCEL_APP = wb.Application
    ws = wb.Worksheets(1)
    ws.Cells.Clear()
    ws.Cells(1, 1).Value = "Category"
    for j, (nm, _) in enumerate(series, 2):
        ws.Cells(1, j).Value = nm
    for i, cat in enumerate(cats, 2):
        ws.Cells(i, 1).Value = cat
        for j, (_, vals) in enumerate(series, 2):
            v = vals[i - 2] if i - 2 < len(vals) else None
            if v is not None:
                ws.Cells(i, j).Value = v
    last_col = chr(ord("A") + len(series))
    ch.SetSourceData("Sheet1!$A$1:$%s$%d" % (last_col, len(cats) + 1))
    style_chart(ch, colors, log=log, ymin=ymin, ymax=ymax, yunit=yunit,
                legend=legend, labels=labels, numfmt=numfmt,
                tick_spacing=tick_spacing)
    # 每张图的数据工作簿用完后关闭 Excel，否则下一张图会报
    # “图表数据工作簿已打开”。图表数据已嵌入 pptx。
    try:
        wb.Application.DisplayAlerts = False
        wb.Application.Quit()
    except Exception:
        pass
    return ch


def add_line_chart(slide, x, y, w, h, cats, series, colors, ymin=None, ymax=None,
                   yunit=None, legend=True, tick_spacing=5):
    sh = slide.Shapes.AddChart2(-1, 4, X(x), Y(y), W(w), H(h))  # xlLine
    ch = sh.Chart
    ch.ChartData.Activate()
    wb = ch.ChartData.Workbook
    global EXCEL_APP
    EXCEL_APP = wb.Application
    ws = wb.Worksheets(1)
    ws.Cells.Clear()
    for j, (nm, _) in enumerate(series, 1):
        ws.Cells(1, j).Value = nm
    for r, cat in enumerate(cats, 2):
        for j, (_, vals) in enumerate(series, 1):
            v = vals[r - 2] if r - 2 < len(vals) else None
            if v is not None:
                ws.Cells(r, j).Value = v
    last_col = chr(ord("A") + len(series) - 1)
    ch.SetSourceData("Sheet1!$A$1:$%s$%d" % (last_col, len(cats) + 1))
    ch.Axes(1).CategoryNames = list(cats)
    style_chart(ch, colors, ymin=ymin, ymax=ymax, yunit=yunit,
                legend=legend, labels=False, tick_spacing=tick_spacing)
    try:
        wb.Application.DisplayAlerts = False
        wb.Application.Quit()
    except Exception:
        pass
    return ch


def add_signal_chain(slide, y):
    boxes = [(60, "光源 / 等离子体"), (330, "单色仪 SR-500i"), (600, "PMT + 底座"),
             (870, "50 Ω 电缆"), (1140, "SR430"), (1410, "PC / 采集")]
    for x, lab in boxes:
        sh = add_rect(slide, x, y, 220, 72, BLUE_P, BLUE_M, rounded=True)
        sh.TextFrame.TextRange.Text = lab
        tr = sh.TextFrame.TextRange
        tr.Font.Name = "Microsoft YaHei"
        tr.Font.Size = 8.5
        tr.Font.Color.RGB = bgr(BLUE_D)
        sh.TextFrame.VerticalAnchor = 3
        sh.TextFrame.MarginLeft = 4
        sh.TextFrame.MarginRight = 4
    for i in range(len(boxes) - 1):
        x1, x2 = boxes[i][0] + 220, boxes[i + 1][0]
        ln = slide.Shapes.AddLine(X(x1 + 4), Y(y + 36), X(x2 - 6), Y(y + 36))
        ln.Line.ForeColor.RGB = bgr(BLUE_M)
        ln.Line.Weight = 1.5
        ln.Line.EndArrowheadStyle = 2
        ln.Line.EndArrowheadLength = 2
        ln.Line.EndArrowheadWidth = 2


# ---------------- 打开模板，清空正文 ----------------
if os.path.exists(DST):
    os.remove(DST)
app = win32.Dispatch("PowerPoint.Application")
app.Visible = True
pres = app.Presentations.Open(SRC, ReadOnly=False, Untitled=False, WithWindow=True)
if pres.Slides.Count != 7:
    raise SystemExit("模板页数不是 7：%d" % pres.Slides.Count)
# 先另存一次：直接对导入的文件插入图表会报“图表数据工作簿已打开”，
# 另存为新 pptx 后 PowerPoint 会重建内部包，图表插入恢复正常。
_work = os.path.join(B, "_edit_work.pptx")
if os.path.exists(_work):
    os.remove(_work)
pres.SaveAs(_work, 24)
for si in range(1, 8):
    s = pres.Slides.Item(si)
    for j in range(s.Shapes.Count, 0, -1):
        sh = s.Shapes.Item(j)
        if sh.Type == 13:
            sh.Delete()
excel_app = None

# ---------------- 1 结论摘要 ----------------
s = pres.Slides.Item(1)
add_text(s, 60, 20, 1880, 44,
         "测量条件：SR-500i / R928 / SR430；光栅 1、入缝 10 µm、出口缝 10、DCLV −4 mV、"
         "BWTH 14、触发 B、HV 面板 −1000 V（Local 人工登记）", size=10, color=INK)
add_table(s, 60, 78, [470, 470, 620, 320], ["项目", "样本 / 条件", "结果", "判读"], [
    ("暗条件六窗口", "n=2；0.1 / 0.02 nm", "峰/邻点比 0.74–1.21；全部 <1.2", "无固定伪峰"),
    ("伪峰机制", "n=2；378.00，灯关", "settle 0.25/1.0 s：9.3–13.3 kcps；2.0 s：3.38–3.58 kcps", "移波 EMI 瞬态"),
    ("暗底（200–700 nm）", "n=2；1 nm；486 / 491 点", "1.236 / 1.243 kcps；无 >2× 尖峰；逐点差 10.9%", "非泊松时间噪声"),
    ("暗底扣减闭环", "n=51；灯关；200–700/10 nm", "净值中位 +99 cps；SD 167 cps", "无系统偏置"),
    ("汞灯全谱", "n=1；1501 点；250–550/0.2 nm", "1501/1501；546.07 = 535 kcps；无饱和", "主 Hg 线齐全"),
    ("4 mV 可用性", "250–550 nm；六窗口 / 暗底 / 全谱", "六窗口无峰；暗底闭环通过；全谱正常", "可用；限制在硬件条件"),
], row_h=78, head_h=54, fs=8.8, head_fs=9.2)
add_text(s, 60, 660, 1880, 100,
         "结论：−4 mV 条件下，250–550 nm 常规光谱、六窗口判别与暗底扣减可用；限制不在阈值，\r"
         "而在 >700 nm 级次滤光、grating2 暗底、触发接触与高计数线性。", size=11, color=INK)
add_text(s, 60, 800, 1880, 40,
         "统计口径：每个条件至少 2 遍；并列报告单次值；峰/邻点比 <1.2 判为无峰；"
         "暗底噪声用去趋势 SD 与两遍差值描述。", size=8.5, color=SUB)

# ---------------- 2 条件与口径 ----------------
s = pres.Slides.Item(2)
add_text(s, 60, 20, 1880, 40, "所有比较在下列条件下完成；改变任一条件后重新测暗底或标定。", size=10)
add_table(s, 60, 70, [360, 470, 600, 450], ["参数", "设定", "依据 / 说明", "数据头字段"], [
    ("光栅 / 缝", "G1；入缝 10 µm；出口缝刻度 10", "缝 10 线宽 0.135–0.143 nm（435.8 / 546.1）", "grating, slit, 出口缝刻度"),
    ("鉴别器", "DCLV −4 mV；DCSL 1", "−2 mV 落在干扰分布内；−4 mV 在分布外", "DCLV, DCSL"),
    ("采集窗", "BWTH 14（0.3355 s）；nrec 1", "标准配置/自检/控制台统一 14", "BWTH, window"),
    ("触发 / 高压", "触发 B；HV −1000 V（Local 登记）", "模式 B 无物理时间零点；HV 不可程序读回", "trig, HV"),
    ("统计口径", "每条件 n≥2；并列报告", "峰/邻点 <1.2；pb/tot <0.03 为光子型；3σ 检测限", "—"),
    ("数据规模", "暗底 486/491；闭环 51；Hg 1501", "暗底 200–700/1 nm；闭环 200–700/10 nm；Hg 250–550/0.2 nm", "—"),
], row_h=62, head_h=52, fs=8.6, head_fs=9.2)
add_text(s, 60, 530, 1880, 34, "信号链与噪声注入点", size=12, color=BLUE_D, bold=True)
add_signal_chain(s, 565)
add_text(s, 60, 660, 1880, 34,
         "噪声注入：PMT 高压引线/底座（主要，见第 3 页）；AUX1→TRIGGER 插接（见第 4 页）。",
         size=9.2, color=BLUE_D)
add_text(s, 60, 700, 1880, 70,
         "统计定义：CV = SD/均值；泊松预期 SD = √N / 窗宽；去趋势 SD 用 21 点局部中位残差；\r"
         "3σ 检测限按暗底残差 SD 计。", size=8, color=SUB)
add_text(s, 60, 775, 1880, 60,
         "判定：峰/邻点比 <1.2 为无峰；SCAN? 未增长为触发失败；pb/tot >0.01 提示突发；\r"
         "cps >2×10⁶ 或 peak_bin=32767 判为饱和。", size=8, color=SUB)

# ---------------- 3 信号链 ----------------
s = pres.Slides.Item(3)
add_text(s, 60, 20, 1880, 36,
         "问题：−2 mV 下暗计数随上电状态与走线大幅漂移（68–3508 cps，50×）；需定位注入端。", size=10)
add_text(s, 55, 55, 1000, 34, "−2 mV 下不同接法的计数率", size=11, color=BLUE_D, bold=True)
add_chart(s, 51, 55, 100, 1060, 600,
          ["端接", "开路", "拔HV", "HV关", "HV开"],
          [("计数率", [3, 1, 64, 970, 1256])],
          [BLUE_M], log=True, labels=True)
add_table(s, 1170, 110, [260, 510], ["状态", "结果"], [
    ("输入口端接 / 电缆开路", "3 / 1 cps；SR430 与电缆 <5 cps"),
    ("HV 引线接回 PMT", "970–1256 cps；注入端在 PMT 端"),
    ("拔掉高压引线", "64 cps（−93%）；高压引线为主通路"),
    ("50 Ω vs 75 Ω", "峰位同为 −2 mV；σ≈1.0 vs 2.0 mV"),
    ("位置相关拾取", "仅 1 m 50 Ω、−2 mV；−4 mV 消失"),
], row_h=100, head_h=44, fs=8.8, head_fs=9.2)
add_text(s, 60, 850, 1880, 28,
         "判读：干扰从 PMT 端（高压引线/底座）进入；信号电缆与 SR430 输入不是主源。",
         size=10, color=BLUE_D, bold=True)
add_text(s, 60, 892, 1880, 28,
         "−4 mV 将阈值移出干扰分布；50 Ω 改善的是分布宽度与脉冲保真，不是干扰水平。",
         size=9.5, color=INK)

# ---------------- 4 触发 ----------------
s = pres.Slides.Item(4)
add_text(s, 60, 20, 1880, 36,
         "现象：固定波长连采时 SCAN? 未增长，整点丢失 6.7–42%；检查触发线、时序与重试。", size=10)
trig_cats = ["基线", "SSCN 0.60 s", "TRLV +1.0 V", "TRSL 0", "PAUS 0.5 s",
             "空闲 1.5 s", "推 BNC", "75 Ω 线"]
trig_vals = [28.0, 28.0, 18.0, 42.0, 22.5, 10.0, 10.0, 6.7]
add_chart(s, 57, 200, 100, 1040, 600, trig_cats,
          [("失败率", trig_vals)], [BLUE_M], ymin=0, ymax=45, yunit=10,
          labels=True, numfmt='0.0"%"')
add_text(s, 60, 790, 1880, 40,
         "失败瞬间：SCAN?=0 约 70%（触发未被接受，MCSS 仍在上膛态）；SCAN?=1 约 30%（记录迟到）；"
         "ERRS? bit6 常见。", size=8.5, color=SUB)
add_text(s, 60, 834, 1880, 24,
         "推 BNC 后 12/120（10%）；换回 75 Ω 8/120（6.7%），与 50 Ω 8.9% 无统计差异（p≈0.5）。",
         size=9, color=BLUE_D, bold=True)
add_text(s, 60, 862, 1880, 24,
         "决定因素是插接接触，不是阻抗；rc74/rc75 的按点重试在 101 点扫描中 101/101 零缺失。",
         size=9, color=BLUE_D, bold=True)
add_text(s, 60, 898, 1880, 24,
         "残留：细扫仍偶发 1–3 点丢失；下一步换 TRIGGER 端口/换线，把“线”与“母座”分开。",
         size=8, color=SUB)

# ---------------- 5 暗出峰 ----------------
s = pres.Slides.Item(5)
add_text(s, 60, 18, 1880, 34,
         "现象：−2 mV 下 378.00 等 6 个窗口出现单点宽峰；−4 mV 下两遍无峰。", size=10)
add_text(s, 60, 50, 1880, 34,
         "机制检验：同一 378.00 单点，改变 settle，观察峰是否随移波后等待时间消失。", size=10)
set_cats = ["0.25-1", "0.25-2", "0.25-3", "1.0 s", "2.0-1", "2.0-2", "3.0-1", "3.0-2"]
peak_vals = [13.3, 12.7, 9.3, 12.5, None, None, None, None]
floor_vals = [None, None, None, None, 3.58, 3.37, 4.59, 3.20]
add_chart(s, 51, 55, 100, 1120, 620, set_cats,
          [("有峰", peak_vals), ("无峰", floor_vals)], [BLUE_M, "BFBFBF"],
          ymin=0, ymax=16, yunit=4, labels=True, numfmt="0.0", legend=True)
add_table(s, 1220, 110, [250, 470], ["证据", "结果"], [
    ("定点 378.00", "11,054 → 3.2–3.6 k（3.3 s 后）"),
    ("错开网格", "5,123 / 4,011；无峰"),
    ("−2 mV 600 nm", "68,255 cps；地板与波长无关"),
    ("settle 2.0 s", "3,579 / 3,371；峰消失"),
    ("409 窗 2.0 s", "3,281；同样消失"),
], row_h=100, head_h=44, fs=8.8, head_fs=9.2)
add_text(s, 60, 850, 1880, 28,
         "机制：光栅移波后 1–2 s 的电学 EMI 瞬态（电机保持/驱动）；−2 mV 阈值将其计入，−4 mV 不敏感。",
         size=9.2, color=BLUE_D, bold=True)
add_text(s, 60, 892, 1880, 28,
         "处置：保持 −4 mV；若必须 −2 mV，settle ≥2 s 或每点弃首条；“六窗口禁用”只对 −2 mV 成立。",
         size=8.5, color=SUB)

# ---------------- 6 4 mV 可用性 ----------------
s = pres.Slides.Item(6)
add_text(s, 60, 18, 1880, 34,
         "条件：DCLV −4 mV、BWTH 14、出口缝 10、HV −1000 V；评价暗底、扣减与强/弱线信噪比。", size=10)
wl1, c1 = load(R1); wl2, c2 = load(R2); wl3, c3 = load(FORMAL)
_d1 = dict(zip([int(round(x)) for x in wl1], c1))
_d2 = dict(zip([int(round(x)) for x in wl2], c2))
_d3 = dict(zip([int(round(x)) for x in wl3], c3))


def _binned(d, step=10):
    out = []
    for b in range(200, 700, step):
        vals = [v for w, v in d.items() if b <= w < b + step]
        out.append(st.median(vals) if vals else None)
    return out

_cats = [str(b) for b in range(200, 700, 10)]
add_line_chart(s, 45, 100, 1020, 440, _cats,
               [("r1", _binned(_d1)), ("r2", _binned(_d2)),
                ("正式件", _binned(_d3))],
               [BLUE_L, BLUE_M, BLUE_D], ymin=500, ymax=1800, yunit=250,
               legend=True, tick_spacing=5)
add_text(s, 60, 555, 1020, 20,
         "暗底：r1 / r2 / 正式件（10 nm 分箱中位；原始 1 nm 数据见报告）", size=7.0, color=SUB)
vals = load_closed()
bins = list(range(-600, 601, 100))
counts = [0] * 12
for v in vals:
    k = min(11, max(0, int((v + 600) // 100)))
    counts[k] += 1
_hist_cats = ["≤−500", "−400", "−300", "−200", "−100", "0",
              "100", "200", "300", "400", "500", ">500"]
add_chart(s, 51, 1100, 120, 820, 300,
          _hist_cats, [("count", counts)], [BLUE_M],
          ymin=0, ymax=max(counts) + 2, yunit=5)
add_text(s, 1100, 55, 820, 30, "bg_sub 闭环净值分布（n=51）", size=11, color=BLUE_D, bold=True)
add_text(s, 1100, 82, 820, 20,
         "中位 +99 / 均值 +46 / SD 167 cps；每箱 100 cps（−600…+600）", size=6.7, color=SUB)
add_text(s, 1100, 430, 820, 20, "S/B（暗底均值 1,243 cps）", size=8.5, color=SUB)
add_table(s, 1100, 455, [280, 340, 200], ["线 (nm)", "净峰高", "S/B"], [
    ("546.07", "535,438", "431×"),
    ("435.83", "408,599", "329×"),
    ("253.65", "177,148", "142×"),
    ("404.66", "82,740", "67×"),
    ("313.16", "17,604", "14×"),
], row_h=42, head_h=34, fs=8.2, head_fs=8.6)
add_text(s, 60, 720, 1880, 28,
         "可用性：250–550 nm 常规光谱、六窗口判别与暗底扣减可用；强线 S/B 67–431×，",
         size=9.5, color=BLUE_D, bold=True)
add_text(s, 60, 750, 1880, 28,
         "弱线 302/334 nm S/B≈5×，需增大 nrec 或定点长采，不宜用单点粗扫定量。",
         size=9.5, color=BLUE_D, bold=True)
add_text(s, 60, 785, 1880, 24,
         "限制：出口缝仅 10（标定只对 10 有效）；>700 nm 无级次滤光；",
         size=7.4, color=SUB)
add_text(s, 60, 810, 1880, 24,
         "grating2 暗底未单独测；2×10⁵–2×10⁶ 线性未验；模式 A 已验正脉冲/1 Hz/nrec≤10；HV 只能人工登记。",
         size=7.4, color=SUB)
add_text(s, 60, 842, 1880, 22,
         "3σ 检测限（按暗底残差 SD 167 cps）≈ 0.5 kcps；定量弱线应配合 nrec/长积分与重复测量。",
         size=7.2, color=SUB)

# ---------------- 7 其他工作 ----------------
s = pres.Slides.Item(7)
add_text(s, 60, 18, 1880, 36,
         "2026-10-27 至 10-31 的其余仪器调试结果与下一步安排。", size=10)
add_table(s, 60, 60, [300, 1120, 460], ["项目", "结果", "判读"], [
    ("G1 波长标定（缝 10）", "四锚点残差 −0.002 / −0.002 / −0.003 / +0.007 nm", "满足 ≤0.02 nm"),
    ("G2 波长标定（缝 10）", "577/579 残差 −0.012/−0.017、−0.020/−0.028 nm；>580 未独立验证", "577/579 可用"),
    ("出口缝 25→10", "FWHM 0.26→0.135–0.143 nm；峰高 60–70%；峰位 −0.045 nm", "定量用缝 10"),
    ("强线线性（4.5×10⁵）", "BWTH 12/13 两遍差 0.5%；BWTH14 被突发污染", "无可见死时间"),
    ("1 h 长稳（546.1）", "剔除突发 CV 9.4%；1 h 漂 −9%；内标法比值漂 19.9%", "内标无效，需括弧法"),
    ("双光栅拼接（577）", "g2/g1=1.19（两遍差 2.4%）；同线位置差 0.11 nm", ">575 以 G2 为准"),
    ("UV 段（200–255）", "253.65 为唯一可用线；200–250 无线；本底 ~1.5 kcps", "UV 下限 253.65"),
    (">700 nm 鬼线", "507.2=2×253.65；730=2×365；760.9=3×253.65；809.3=2×404.66", "无级次滤光，不可用"),
], row_h=40, head_h=40, fs=7.6, head_fs=8.2)
add_text(s, 60, 470, 1880, 30, "下一步（按对数据正确性的影响排序）", size=11, color=BLUE_D, bold=True)
steps = [("P1", "触发接触：换 TRIGGER 端口 / 换线，复测 60 点 ×2", "残留 2–3% 丢点"),
         ("P1", "grating2 暗底：补测 200–700 nm 两遍或放宽暗底比对", ">575 nm 扣减"),
         ("P1", "2×10⁵–2×10⁶ 线性：BWTH 11/12/13 各两遍", "高计数定量"),
         ("P2", "模式 A：外部 TTL 触发，TRLV/TRSL 同步改", "时间分辨"),
         ("P2", ">700 nm：采购长通滤光片（先确认轮位尺寸）", "级次鬼线"),
         ("P2", "HV：改 remote 控压或强制面板核对", "HV 可追溯")]
for i, (pri, a, b) in enumerate(steps):
    yy = 505 + i * 27
    add_text(s, 60, yy, 50, 22, pri, size=8.5, color=BLUE_D if pri == "P1" else BLUE_M, bold=True)
    add_text(s, 105, yy, 650, 22, a, size=8.2, color=INK)
    add_text(s, 760, yy, 200, 22, b, size=7.2, color=GRAY)
add_text(s, 60, 675, 1880, 30,
         "前放：灯信号在 −4 mV 下 435.8 nm S/B≈329×，当前瓶颈不是阈值/前放；前放结论仅适用于摆镜=0 的旧数据。",
         size=7.2, color=SUB)

# ---------------- 保存 ----------------
pres.SaveAs(DST, 24)
print("saved", DST)
for i in range(1, pres.Slides.Count + 1):
    pres.Slides.Item(i).Export(os.path.join(B, "_ed%d.png" % i), "PNG", 1600, 900)
pres.Close()
app.Quit()
try:
    if EXCEL_APP is not None:
        EXCEL_APP.DisplayAlerts = False
        EXCEL_APP.Quit()
except Exception:
    pass
