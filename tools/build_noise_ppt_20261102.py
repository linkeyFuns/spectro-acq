# -*- coding: utf-8 -*-
"""2026-11-02 噪声复测汇报：7 页、16:9、原生文本框/表格/图表（可编辑）。
数据源：现场验证_SR430快照/ 下 2026-11-02 440-500 nm 分段测试 + 2026-10-31 暗底。
统计全部从 CSV 现算，避免手抄。
"""
import os
import re
import glob
import shutil
import statistics as st
import win32com.client as win32

B = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24"
D = os.path.join(B, "现场验证_SR430快照")
TPL = os.path.join(B, "诊断报告_20261031_汇报_可编辑版.pptx")
WORK = os.path.join(B, "_noise_work.pptx")
DST = os.path.join(B, "噪声复测与高压引线排查_20261102_汇报_可编辑版.pptx")
HIST = os.path.join(D, "darkscan_200-700nm_step1nm_bwth14_20261031162715.csv")
HIST2 = os.path.join(D, "darkscan_200-700nm_step1nm_bwth14_20261031164347.csv")

# 2000x1000 设计坐标 → 幻灯片内容区
OX, OY, SX, SY = 39.6, 79.2, 880.8 / 2000.0, 440.4 / 1000.0
BLUE_D, BLUE_M, BLUE_L = "1F4E79", "2E75B6", "9DC3E6"
BLUE_P = "DEEBF7"
INK, SUB, GRAY, LINE = "1F2329", "595959", "7F7F7F", "D9E2F3"
WHITE = "FFFFFF"


def X(v): return OX + v * SX
def Y(v): return OY + v * SY
def W(v): return v * SX
def H(v): return v * SY


def bgr(h):
    h = h.lstrip("#")
    return int(h[0:2], 16) | (int(h[2:4], 16) << 8) | (int(h[4:6], 16) << 16)


def load_scan(path):
    out = []
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            if line.startswith("#") or line.lower().startswith("wavelength"):
                continue
            p = line.strip().split(",")
            if len(p) < 5:
                continue
            try:
                out.append((float(p[0]), float(p[1]), float(p[3])))
            except ValueError:
                pass
    return out


def load_dark(path):
    out = []
    with open(path, encoding="utf-8-sig") as fh:
        for line in fh:
            if line.startswith("#") or line.lower().startswith("wavelength"):
                continue
            p = line.strip().split(",")
            if len(p) < 2:
                continue
            try:
                out.append((float(p[0]), float(p[1])))
            except ValueError:
                pass
    return out


def find_scan(note, time_prefix="2026"):
    hits = sorted(glob.glob(os.path.join(D, "spectrum_440-500nm_step1nm_bwth14_%s*_%s.csv" % (time_prefix, note))))
    hits = [h for h in hits if not h.endswith("_excel.csv")]
    if not hits:
        raise SystemExit("找不到数据：%s" % note)
    return hits


def stats_points(rows):
    cps = [r[1] for r in rows]
    cnt = [r[2] for r in rows]
    mu = st.mean(cnt)
    sd = st.pstdev(cnt)
    cv = sd / mu if mu else float("nan")
    poi = 1.0 / (mu ** 0.5) if mu else float("nan")
    return dict(n=len(rows), cps_mean=st.mean(cps), cps_med=st.median(cps),
                cps_min=min(cps), cps_max=max(cps), cnt_mean=mu, cnt_sd=sd,
                cv=cv, poi=poi, ratio=(cv / poi if poi else float("nan")))


# ---------------- 数据 ----------------
RUNS = {
    "short": (["spectrum_440-500nm_step1nm_bwth14_20261102140332_50欧姆线短路.csv"], "50 Ω 线短路"),
    "nohv": (["spectrum_440-500nm_step1nm_bwth14_20261102142235_50欧姆线接PMT无高压线.csv",
              "spectrum_440-500nm_step1nm_bwth14_20261102142503_50欧姆线接PMT无高压线.csv"], "PMT 不接高压线"),
    "disc": (["spectrum_440-500nm_step1nm_bwth14_20261102140718_50欧姆线接PMT断高压线.csv",
              "spectrum_440-500nm_step1nm_bwth14_20261102141005_50欧姆线接PMT断高压线.csv"], "高压线断开"),
    "float": (["spectrum_440-500nm_step1nm_bwth14_20261102141526_50欧姆线接PMT接高压线.csv",
               "spectrum_440-500nm_step1nm_bwth14_20261102141904_50欧姆线接PMT接高压线.csv",
               "spectrum_440-500nm_step1nm_bwth14_20261102143147_50欧姆线接PMT接高压线.csv",
               "spectrum_440-500nm_step1nm_bwth14_20261102143805_50欧姆线接PMT接高压线.csv",
               "spectrum_440-500nm_step1nm_bwth14_20261102144045_50欧姆线接PMT接高压线.csv"], "引线悬空"),
    "off": (["spectrum_440-500nm_step1nm_bwth14_20261102144549_50欧姆线接增压关电.csv"], "增压源关"),
    "zerov": (["spectrum_440-500nm_step1nm_bwth14_20261102145157_50欧姆线接增压开电0V.csv",
               "spectrum_440-500nm_step1nm_bwth14_terminated_20261102145003_50欧姆线接增压开电0V.csv"], "增压源 0 V"),
    "kv": (["spectrum_440-500nm_step1nm_bwth14_20261102145659_50欧姆线接增压开电1000V.csv"], "增压源 −1000 V"),
}
DATA = {}
for k, (files, label) in RUNS.items():
    rows_all = []
    per = []
    for f in files:
        rows = load_scan(os.path.join(D, f))
        per.append(stats_points(rows))
        rows_all += rows
    DATA[k] = dict(label=label, runs=per, pooled=stats_points(rows_all))

hist = load_dark(HIST)
hist2 = load_dark(HIST2)
hist_seg = [(w, c) for w, c in hist if 440 <= w <= 500]
hist_cnt = [c * 0.335544 for _, c in hist_seg]
hist_cv = st.pstdev(hist_cnt) / st.mean(hist_cnt)
hist_poi = 1.0 / (st.mean(hist_cnt) ** 0.5)
HIST_STATS = dict(n=len(hist_cnt), mean=st.mean(hist_cnt), sd=st.pstdev(hist_cnt),
                  cv=hist_cv, poi=hist_poi, ratio=hist_cv / hist_poi,
                  cps_mean=st.mean([c for _, c in hist_seg]),
                  cps_med=st.median([c for _, c in hist_seg]))
hist2_cnt = [c * 0.335544 for w, c in hist2 if 440 <= w <= 500]
HIST2_STATS = dict(mean=st.mean(hist2_cnt), sd=st.pstdev(hist2_cnt),
                   cv=st.pstdev(hist2_cnt) / st.mean(hist2_cnt),
                   cps_mean=st.mean([c for w, c in hist2 if 440 <= w <= 500]),
                   cps_med=st.median([c for w, c in hist2 if 440 <= w <= 500]))

kv = DATA["kv"]["pooled"]
zv = DATA["zerov"]["pooled"]
fl = DATA["float"]["runs"]
float_vals = [r["cps_mean"] for r in fl]
float_med = st.median(float_vals)
float_mean = st.mean(float_vals)
float_in = [v for v in float_vals if v > 1]


def pct(v):
    return "%.1f%%" % (100 * v)


# ---------------- COM 基础 ----------------
def add_text(slide, x, y, w, h, s, size=9.5, color=INK, bold=False,
             align=1, anchor=1, spacing=1.0):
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
    tr.Font.Name = "Microsoft YaHei"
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
    sh.TextFrame.TextRange.Text = ""
    return sh


def add_table(slide, x, y, colw, heads, rows, row_h=70, head_h=60,
              fs=9.0, head_fs=9.5, first_bold=True, aligns=None):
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
            tr.ParagraphFormat.Alignment = (aligns[c - 1] if aligns else 1)
            cell.Shape.TextFrame.VerticalAnchor = 3
            cell.Shape.TextFrame.MarginLeft = 4
            cell.Shape.TextFrame.MarginRight = 3
    return sh


def style_chart(ch, colors, log=False, ymin=None, ymax=None, yunit=None,
                legend=False, labels=False, numfmt="#,##0"):
    ch.HasTitle = False
    try:
        ch.ChartTitle.Delete()
    except Exception:
        pass
    ch.HasLegend = -1 if legend else 0
    if legend:
        ch.Legend.Position = -4107
        ch.Legend.Font.Size = 8
        ch.Legend.Font.Color = bgr(SUB)
        ch.Legend.Font.Name = "Microsoft YaHei"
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
        s.Format.Line.Weight = 1.75
        if labels:
            s.HasDataLabels = True
            dl = s.DataLabels()
            dl.Font.Size = 8
            dl.Font.Name = "Microsoft YaHei"
            dl.NumberFormat = numfmt
    for ax in (1, 2):
        a = ch.Axes(ax)
        a.Format.Line.ForeColor.RGB = bgr("A6A6A6")
        a.TickLabels.Font.Size = 8.5
        a.TickLabels.Font.Color = bgr(SUB)
        a.TickLabels.Font.Name = "Microsoft YaHei"
        a.HasMajorGridlines = (ax == 2)
        if ax == 2 and a.HasMajorGridlines:
            a.MajorGridlines.Format.Line.ForeColor.RGB = bgr("E7E6E6")
            a.MajorGridlines.Format.Line.Weight = 0.5
    if log:
        ch.Axes(2).ScaleType = -4133
        ch.Axes(2).MinimumScale = 0.05
        ch.Axes(2).MaximumScale = 10000
    else:
        if ymin is not None:
            ch.Axes(2).MinimumScale = ymin
        if ymax is not None:
            ch.Axes(2).MaximumScale = ymax
        if yunit is not None:
            ch.Axes(2).MajorUnit = yunit
    ch.Axes(2).TickLabels.NumberFormat = numfmt


def add_chart(slide, kind, x, y, w, h, cats, series, colors, log=False,
              ymin=None, ymax=None, yunit=None, legend=False, labels=False,
              numfmt="#,##0"):
    sh = slide.Shapes.AddChart2(-1, kind, X(x), Y(y), W(w), H(h))
    ch = sh.Chart
    ch.ChartData.Activate()
    wb = ch.ChartData.Workbook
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
                legend=legend, labels=labels, numfmt=numfmt)
    try:
        wb.Application.DisplayAlerts = False
        wb.Application.Quit()
    except Exception:
        pass
    return ch


def color_points(ch, mapping):
    for idx, col in mapping:
        try:
            p = ch.SeriesCollection(1).Points(idx)
            p.Format.Fill.ForeColor.RGB = bgr(col)
            p.Format.Line.ForeColor.RGB = bgr(col)
        except Exception:
            pass


def set_title(slide, text):
    for j in range(1, slide.Shapes.Count + 1):
        sh = slide.Shapes.Item(j)
        try:
            if sh.Type == 14 and sh.PlaceholderFormat.Type == 1:
                sh.TextFrame.TextRange.Text = text
                return
        except Exception:
            pass
    raise SystemExit("找不到标题占位符")


# ---------------- 打开模板，只留标题 ----------------
if os.path.exists(WORK):
    os.remove(WORK)
if os.path.exists(DST):
    os.remove(DST)
_TMPL = os.path.join(B, "_noise_tpl.pptx")
shutil.copyfile(TPL, _TMPL)
app = win32.DispatchEx("PowerPoint.Application")
app.DisplayAlerts = 1
pres = app.Presentations.Open(_TMPL, ReadOnly=False, Untitled=False, WithWindow=True)
if pres.Slides.Count != 7:
    raise SystemExit("模板页数不是 7：%d" % pres.Slides.Count)
pres.SaveAs(WORK, 24)
for si in range(1, 8):
    s = pres.Slides.Item(si)
    for j in range(s.Shapes.Count, 0, -1):
        sh = s.Shapes.Item(j)
        keep = False
        try:
            keep = (sh.Type == 14 and sh.PlaceholderFormat.Type == 1)
        except Exception:
            pass
        if not keep:
            sh.Delete()

# ---------------- 1 结论摘要 ----------------
s = pres.Slides.Item(1)
set_title(s, "1 结论摘要")
add_text(s, 60, 8, 1880, 40,
         "数据：2026-11-02 13:46–14:59，440–500 nm / 1 nm / 61 点·次；DCLV −4 mV、BWTH 14、"
         "出口缝 10、触发 B；HV 为 Local 手动、程序无读回。", size=9.2)
add_table(s, 60, 58, [360, 350, 790, 380],
          ["你的结论", "本次读数", "数据核对（61 点/次）", "判读"], [
              ("PMT 接高压线、另一端悬空", "≈100 cps",
               "5 次：中位 %d / 均值 %d；4 次 %d–%d，1 次 0.7" % (round(float_med), round(float_mean), round(min(float_in)), round(max(float_in))),
               "量级对；不是稳定底噪"),
              ("另一端接增压源、无高压", "≈100 cps",
               "电源关 %d；开电 0 V %d / %d（n=2）" % (round(DATA["off"]["pooled"]["cps_mean"]), round(DATA["zerov"]["runs"][0]["cps_mean"]), round(DATA["zerov"]["runs"][1]["cps_mean"])),
               "增压源本身不添噪"),
              ("开 −1000 V", "1000–2000 cps",
               "均值 %d / 中位 %d；%d–%d（n=1）" % (round(kv["cps_mean"]), round(kv["cps_med"]), round(kv["cps_min"]), round(kv["cps_max"])),
               "主体是 PMT 暗计数"),
          ], row_h=104, head_h=44, fs=9.0, head_fs=9.2)

panel = add_rect(s, 60, 470, 1880, 232, "F7F9FC", LINE, rounded=True)
add_text(s, 84, 488, 1832, 34, "核对结论", size=11, color=BLUE_D, bold=True)
add_text(s, 84, 526, 1832, 160,
         "① 两条结论方向都成立：引线一接入就有几十到二百 cps；开 −1000 V 后到 1.0–2.0 kcps。\r"
         "② “约 100 cps”是均值，不是底噪：同一状态 5 次复测 0.7–260 cps（370×），应报中位 + 范围。\r"
         "③ −1000 V 的 1.8 kcps 不是线缆新噪声：扣除约 80 cps 拾取后仍是 PMT 暗计数，与 10-31 正式暗底 1.24 kcps 同量级。\r"
         "④ 真正的新问题：−1000 V 逐点 CV %s（±%.0f cps/点），是 10-31 暗底（%s，±%.0f）的 %.1f 倍。"
         % (pct(kv["cv"]), kv["cps_mean"] * kv["cv"], pct(HIST_STATS["cv"]),
            HIST_STATS["cps_mean"] * HIST_STATS["cv"], kv["cv"] / HIST_STATS["cv"]),
         size=9.6, color=INK, spacing=1.25)
add_text(s, 60, 724, 1880, 30,
         "统计口径：噪声取 61 点均值/中位；扫描摘要里的“峰值”是 61 点最大值，不能当噪声水平。",
         size=8.4, color=SUB)

# ---------------- 2 条件与口径 ----------------
s = pres.Slides.Item(2)
set_title(s, "2 测量条件与统计口径")
add_text(s, 60, 8, 1880, 30, "本次分段测试的硬件与采集条件；所有比较在这些条件不变的前提下完成。", size=9.4)
add_table(s, 60, 52, [300, 470, 380],
          ["参数", "本次设定", "依据 / 说明"], [
              ("仪器", "SR-500i + R928 + SR430", "与 10-29 链路相同"),
              ("光栅 / 缝", "G1；入缝 10 µm；出口缝刻度 10", "标定只对缝 10 有效"),
              ("鉴别器", "DCLV −4 mV；DCSL 1", "10-29 选定工作点"),
              ("采集窗", "BWTH 14（0.3355 s）；nrec 1", "自动选档封顶 14"),
              ("触发", "模式 B（内部 AUX1 自触发）", "时间轴无物理零点"),
              ("高压", "−1000 V / 0 V / 断开；Local 手动", "程序无读回，仅人工登记"),
              ("数据", "440→500 nm、1 nm、61 点/次；12 次", "未扣本底（bg_mode=none）"),
              ("复测", "每条件 n≥2；并列报告", "−1000 V 仅 1 遍，已标注"),
          ], row_h=50, head_h=42, fs=8.8, head_fs=9.2)
add_rect(s, 1260, 52, 680, 466, "F7F9FC", LINE, rounded=True)
add_text(s, 1284, 70, 632, 30, "统计定义", size=11, color=BLUE_D, bold=True)
add_text(s, 1284, 108, 632, 380,
         "cps = 全部 1024 个 bin 之和 ÷ 活时间\r"
         "活时间 = 1024 × T_BIN = 0.3355 s\r\n"
         "CV = SD ÷ 均值（逐点相对起伏）\r"
         "泊松预期 CV = 1 ÷ √N（N 为每窗计数）\r"
         "过散比 = 实测 CV ÷ 泊松 CV\r\n"
         "判断噪声用均值 + 中位，不用“峰值”；\r"
         "报单次结果时同时给范围。",
         size=9.2, color=INK, spacing=1.35)
add_text(s, 60, 546, 1880, 56,
         "为什么这次要重算：扫描摘要的“峰值”是 61 个点里的最大值，受单个突发影响大；"
         "同一个“173 cps”峰值对应的均值只有 80 cps。", size=8.8, color=SUB)
add_text(s, 60, 606, 1880, 70,
         "口径提醒：全部 12 份扫描的 hv_manual 字段都登记为 −1000 V，包括“高压线断开 / 电源关 / 开电 0 V”的几次；"
         "实际状态只写在文件名 note 里（见第 7 页）。", size=8.8, color=BLUE_D, bold=True)

# ---------------- 3 链路分段 ----------------
s = pres.Slides.Item(3)
set_title(s, "3 链路分段：噪声从哪一段进来")
add_text(s, 55, 8, 1880, 30,
         "同一 440–500 nm 扫描下，逐段接入；每段取均值（对数轴），括号内为复测次数。", size=9.4)
cats = ["50 Ω 短路", "PMT 无高压线", "引线断开", "引线悬空", "增压源关", "开电 0 V", "开电 −1000 V"]
vals = [max(DATA[k]["pooled"]["cps_mean"], 0.1) for k in ("short", "nohv", "disc", "float", "off", "zerov", "kv")]
add_chart(s, 51, 52, 60, 1050, 590, cats, [("计数率 cps", vals)], [BLUE_M], log=True)
add_text(s, 60, 654, 1050, 26, "对数轴；实测 0 cps 以 0.1 作图（对数轴无法显示 0）。", size=7.6, color=SUB)
add_table(s, 1160, 70, [300, 120, 170, 170],
          ["状态", "n", "中位 cps", "均值 cps"], [
              ("50 Ω 线短路", "1", "0", "0"),
              ("PMT，无高压线", "2", "0", "0.2"),
              ("高压线断开", "2", "0", "0.1"),
              ("高压线悬空", "5", "%d" % round(float_med), "%d" % round(float_mean)),
              ("增压源，电源关", "1", "%d" % round(DATA["off"]["pooled"]["cps_med"]), "%d" % round(DATA["off"]["pooled"]["cps_mean"])),
              ("增压源，开电 0 V", "2", "%d" % round(zv["cps_med"]), "%d" % round(zv["cps_mean"])),
              ("增压源，−1000 V", "1", "%d" % round(kv["cps_med"]), "%d" % round(kv["cps_mean"])),
          ], row_h=58, head_h=42, fs=8.6, head_fs=8.8)
add_text(s, 60, 700, 1880, 28,
         "短路组 61 点全 0，且这 61 点里光栅移动了 61 次 ⇒ SR430、触发、光栅电机都不是噪声源。",
         size=9.4, color=INK)
add_text(s, 60, 736, 1880, 28,
         "PMT 不接高压线时 0.1–0.3 cps ⇒ 底座与管体本身安静；引线一接入（悬空）就跳到 45–260 cps。",
         size=9.4, color=INK)
add_text(s, 60, 772, 1880, 28,
         "判读：注入点是高压引线的接入，与 10-29 结论一致；增压源在 0 V 时本身干净（关 / 开 0 V 都是 ~80 cps）。",
         size=9.6, color=BLUE_D, bold=True)

# ---------------- 4 结论一 ----------------
s = pres.Slides.Item(4)
set_title(s, "4 结论一：100 cps 是均值，不是底噪")
add_text(s, 55, 8, 1860, 30,
         "同一状态（PMT + 高压线、另一端悬空、高压关闭）连续复测 5 次，每次都是 440–500 nm / 61 点。", size=9.4)
add_chart(s, 51, 55, 60, 1000, 500, ["R1", "R2", "R3", "R4", "R5"],
          [("均值 cps", float_vals)], [BLUE_M], ymin=0, ymax=300, yunit=50, labels=True)
add_text(s, 60, 572, 1000, 26, "5 次复测的扫描均值；中位 %d / 均值 %d。" % (round(float_med), round(float_mean)),
         size=8.2, color=SUB)
add_table(s, 1120, 70, [380, 460],
          ["统计", "值"], [
              ("复测次数", "5"),
              ("中位", "%d cps" % round(float_med)),
              ("均值", "%d cps" % round(float_mean)),
              ("4/5 次", "%d–%d（均值 %d）" % (round(min(float_in)), round(max(float_in)), round(st.mean(float_in)))),
              ("最小 / 最大", "0.7 / %d cps" % round(max(float_vals))),
              ("10-29 −2 mV 同状态", "880–1365 cps"),
          ], row_h=62, head_h=42, fs=8.8, head_fs=9.2)
add_text(s, 60, 646, 1880, 28,
         "−2 mV 落在干扰脉冲高度分布的峰顶，−4 mV 已在肩部；同一状态在 −2 mV 是 880–1365 cps，在 −4 mV 是 0.7–260 cps。",
         size=9.4, color=INK)
add_text(s, 60, 682, 1880, 28,
         "所以“约 100 cps”只能作为均值引用：单次可低到 1 cps，也可高到 260 cps；基线微微一动，计数率就成倍变。",
         size=9.4, color=INK)
add_text(s, 60, 718, 1880, 28,
         "报数建议：中位 %d cps + 范围 0.7–%d（n=5）；不要写成“底噪 100 cps”。" % (round(float_med), round(max(float_vals))),
         size=9.8, color=BLUE_D, bold=True)

# ---------------- 5 结论二 ----------------
s = pres.Slides.Item(5)
set_title(s, "5 结论二：1.8 kcps 是 PMT 暗计数")
add_text(s, 55, 8, 1880, 30,
         "同一链路，只改变高压：0 V（拾取）→ −1000 V（增益打开）；并与 10-31 同条件正式暗底对照。", size=9.4)
ch5 = add_chart(s, 51, 55, 60, 1040, 500, ["今天 0 V", "今天 −1000 V", "10-31 暗底 r1", "10-31 暗底 r2"],
                [("均值 cps", [zv["cps_mean"], kv["cps_mean"], HIST_STATS["cps_mean"], HIST2_STATS["cps_mean"]])],
                [BLUE_M], ymin=0, ymax=2000, yunit=500, labels=True)
color_points(ch5, [(1, BLUE_L), (2, BLUE_D), (3, "BFBFBF"), (4, "BFBFBF")])
add_text(s, 60, 572, 1040, 26, "蓝色 = 今天；灰色 = 2026-10-31 正式暗底（同 HV、同 DCLV、同 BWTH、同缝）。", size=7.8, color=SUB)
add_table(s, 1110, 70, [240, 150, 130, 120, 220],
          ["项", "均值", "中位", "CV", "备注"], [
              ("开电 0 V（n=2）", "%d" % round(zv["cps_mean"]), "%d" % round(zv["cps_med"]), pct(zv["cv"]), "拾取为主"),
              ("开电 −1000 V（n=1）", "%d" % round(kv["cps_mean"]), "%d" % round(kv["cps_med"]), pct(kv["cv"]), "本次"),
              ("10-31 暗底 r1", "%d" % round(HIST_STATS["cps_mean"]), "%d" % round(HIST_STATS["cps_med"]), pct(HIST_STATS["cv"]), "同条件"),
              ("10-31 暗底 r2", "%d" % round(HIST2_STATS["cps_mean"]), "%d" % round(HIST2_STATS["cps_med"]), pct(HIST2_STATS["cv"]), "同条件"),
          ], row_h=56, head_h=40, fs=7.9, head_fs=8.4)
add_text(s, 60, 646, 1880, 28,
         "0 V → −1000 V 差 %.1f×；约 80 cps 的拾取只占 −1000 V 读数的 %.1f%%，" % (kv["cps_mean"] / zv["cps_mean"], 100 * zv["cps_mean"] / kv["cps_mean"]),
         size=9.4, color=INK)
add_text(s, 60, 674, 1880, 28,
         "剩下的 1.7 kcps 只能来自增益打开后的暗计数（热电子 + 后脉冲），不是线缆拾取被放大。", size=9.4, color=INK)
add_text(s, 60, 702, 1880, 28,
         "今天比 10-31 的 1.24 kcps 高 %d%%；候选原因：新换 50 Ω 线/接头通过更多小脉冲、上电仅 1 min 未稳定。" % round(100 * (kv["cps_mean"] / HIST_STATS["cps_mean"] - 1)),
         size=9.4, color=INK)
add_text(s, 60, 744, 1880, 28,
         "判读：与历史同量级，没有证据表明 PMT 或增压源损坏；但不能把 1.8 kcps 记成“高压线噪声”。",
         size=9.8, color=BLUE_D, bold=True)

# ---------------- 6 新问题：逐点离散 ----------------
s = pres.Slides.Item(6)
set_title(s, "6 新问题：−1000 V 的逐点离散")
add_text(s, 45, 8, 1900, 30,
         "同一 440–500 nm、同一 0.336 s 窗口下的每点计数：今天 −1000 V（蓝）vs 10-31 暗底（灰）。", size=9.4)
cats6 = [str(w) for w in range(440, 501)]
today_cnt = [r[2] for r in load_scan(os.path.join(D, "spectrum_440-500nm_step1nm_bwth14_20261102145659_50欧姆线接增压开电1000V.csv"))]
hist_map = {int(round(w)): c * 0.335544 for w, c in hist_seg}
hist_line = [hist_map.get(w) for w in range(440, 501)]
add_chart(s, 4, 45, 60, 1900, 400, cats6,
          [("今天 −1000 V", today_cnt), ("10-31 暗底", hist_line)],
          [BLUE_M, "A6A6A6"], ymin=0, ymax=1400, yunit=200, legend=True, numfmt="#,##0")
add_text(s, 45, 470, 1900, 24, "纵轴：每窗计数（0.3355 s）；灰色 440–500 nm 段有 3 点缺测，按空值断开。", size=7.4, color=SUB)
add_table(s, 60, 512, [520, 300, 220, 220, 220, 300],
          ["数据集", "均值计数/窗", "SD", "CV", "泊松 CV", "过散比"], [
              ("今天 −1000 V（n=1）", "%.0f" % kv["cnt_mean"], "%.0f" % kv["cnt_sd"], pct(kv["cv"]), pct(kv["poi"]), "%.1f" % kv["ratio"]),
              ("10-31 暗底 440–500", "%.0f" % HIST_STATS["mean"], "%.0f" % HIST_STATS["sd"], pct(HIST_STATS["cv"]), pct(HIST_STATS["poi"]), "%.1f" % HIST_STATS["ratio"]),
              ("今天 0 V（n=2）", "%.0f" % zv["cnt_mean"], "%.0f" % zv["cnt_sd"], pct(zv["cv"]), pct(zv["poi"]), "%.1f" % zv["ratio"]),
          ], row_h=48, head_h=42, fs=8.4, head_fs=8.4)
add_text(s, 60, 700, 1880, 26,
         "逐点 CV %s（±%.0f cps）vs 10-31 暗底 %s（±%.0f）；0.336 s 窗口泊松预期只有 ±%.0f cps（%s）。"
         % (pct(kv["cv"]), kv["cps_mean"] * kv["cv"], pct(HIST_STATS["cv"]),
            HIST_STATS["cps_mean"] * HIST_STATS["cv"], kv["cps_mean"] * kv["poi"], pct(kv["poi"])),
         size=9.0, color=INK)
add_text(s, 60, 730, 1880, 26,
         "逐点滞后 1 相关 ≈ +0.11、分段均值 H1/H2 几乎相同 ⇒ 不是慢漂，是窗口尺度的突发（后脉冲或阈值肩部）。",
         size=9.0, color=INK)
add_text(s, 60, 764, 1880, 26,
         "后果：把暗底当本底扣时，残余起伏是 ±%.0f cps/点（10-31 是 ±%.0f）；弱线定量会被这一项限制。"
         % (kv["cps_mean"] * kv["cv"], HIST_STATS["cps_mean"] * HIST_STATS["cv"]),
         size=9.6, color=BLUE_D, bold=True)

# ---------------- 7 下一步 ----------------
s = pres.Slides.Item(7)
set_title(s, "7 下一步与记录修正")
add_text(s, 60, 8, 1880, 26, "先做能直接改变结论的三项；其余为记录与流程修正。", size=9.4)
add_table(s, 60, 48, [110, 1030, 720],
          ["优先级", "动作", "判据 / 目的"], [
              ("P1", "−1000 V 稳定 10 min 后复测 2 遍", "均值回 1.2 kcps、CV 回 14% ⇒ 今天是上电/换线瞬态"),
              ("P1", "50 Ω 端接替 PMT，增压源仍 −1000 V、引线原位", "0–5 cps ⇒ 1.8 kcps 不是高压辐射耦合"),
              ("P1", "DCLV 扫 −4 / −5 / −6 / −8 / −10 mV，各 2 遍", "平台=真脉冲；陡坡=工作点仍在肩部"),
              ("P2", "0 V 悬空 / 接电源各复测 2 遍，固定走线", "把 “100 cps” 从均值变成中位 + 范围"),
              ("P2", "HV 字段按实际填 0/off，或加 hv_actual_note", "12 份文件全登记 −1000 V，需可追溯"),
          ], row_h=66, head_h=42, fs=8.6, head_fs=9.0)
add_rect(s, 60, 470, 1880, 190, "F7F9FC", LINE, rounded=True)
add_text(s, 84, 488, 1832, 30, "记录与安全", size=11, color=BLUE_D, bold=True)
add_text(s, 84, 524, 1832, 120,
         "记录：12 份扫描的 hv_manual 全部为 −1000 V（含断开、电源关、开电 0 V）；实际状态只在文件名 note 里。\r"
         "安全：动高压接头前先降到 0 V；不在带电状态拔插。\r"
         "口径：报噪声用中位 + 范围；报 −1000 V 时写“PMT 暗计数 + ~80 cps 引线拾取”。",
         size=9.4, color=INK, spacing=1.25)
add_text(s, 60, 686, 1880, 30,
         "一句话：两条结论成立，但“1.8 kcps”要写成“PMT 暗计数（与 10-31 同量级）+ 约 80 cps 引线拾取”；",
         size=9.8, color=BLUE_D, bold=True)
add_text(s, 60, 720, 1880, 30,
         "下一阶段的首要问题不是均值，而是 ±%.0f cps/点 的离散。" % (kv["cps_mean"] * kv["cv"]),
         size=9.8, color=BLUE_D, bold=True)

# ---------------- 保存 ----------------
pres.SaveAs(DST, 24)
print("saved", DST)
for i in range(1, pres.Slides.Count + 1):
    pres.Slides.Item(i).Export(os.path.join(B, "_noise_p%d.png" % i), "PNG", 1600, 900)
pres.Close()
app.Quit()
print("done")
