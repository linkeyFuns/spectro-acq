# -*- coding: utf-8 -*-
"""2026-11-02 噪声复测：单页结论（16:9，原生表格/图表，可编辑）。
数据源与统计口径同 tools/build_noise_ppt_20261102.py。
"""
import os
import glob
import shutil
import statistics as st
import time
import win32com.client as win32

B = r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24"
D = os.path.join(B, "现场验证_SR430快照")
TPL = os.path.join(B, "诊断报告_20261031_汇报_可编辑版.pptx")
WORK = os.path.join(B, "_onepage_work.pptx")
DST = os.path.join(B, "结论_PMT高压引线噪声复测_20261102_可编辑版.pptx")
HIST = os.path.join(D, "darkscan_200-700nm_step1nm_bwth14_20261031162715.csv")

OX, OY, SX, SY = 39.6, 79.2, 880.8 / 2000.0, 440.4 / 1000.0
BLUE_D, BLUE_M, BLUE_L = "1F4E79", "2E75B6", "9DC3E6"
INK, SUB, GRAY, LINE, WHITE = "1F2329", "595959", "7F7F7F", "D9E2F3", "FFFFFF"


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


def stats(rows):
    cps = [r[1] for r in rows]
    cnt = [r[2] for r in rows]
    mu = st.mean(cnt)
    return dict(n=len(rows), cps_mean=st.mean(cps), cps_med=st.median(cps),
                cps_min=min(cps), cps_max=max(cps), cnt_mean=mu,
                cnt_sd=st.pstdev(cnt),
                cv=(st.pstdev(cnt) / mu if mu else float("nan")),
                poi=(1.0 / mu ** 0.5 if mu else float("nan")))


def group(files):
    rows = []
    runs = []
    for f in files:
        r = load_scan(os.path.join(D, f))
        runs.append(stats(r))
        rows += r
    return stats(rows), runs


G = {}
G["short"], _ = group(["spectrum_440-500nm_step1nm_bwth14_20261102140332_50欧姆线短路.csv"])
G["nohv"], _ = group(["spectrum_440-500nm_step1nm_bwth14_20261102142235_50欧姆线接PMT无高压线.csv"])
G["float"], fl = group([
    "spectrum_440-500nm_step1nm_bwth14_20261102141526_50欧姆线接PMT接高压线.csv",
    "spectrum_440-500nm_step1nm_bwth14_20261102141904_50欧姆线接PMT接高压线.csv",
    "spectrum_440-500nm_step1nm_bwth14_20261102143147_50欧姆线接PMT接高压线.csv",
    "spectrum_440-500nm_step1nm_bwth14_20261102143805_50欧姆线接PMT接高压线.csv",
    "spectrum_440-500nm_step1nm_bwth14_20261102144045_50欧姆线接PMT接高压线.csv"])
G["off"], _ = group(["spectrum_440-500nm_step1nm_bwth14_20261102144549_50欧姆线接增压关电.csv"])
G["zerov"], zr = group([
    "spectrum_440-500nm_step1nm_bwth14_20261102145157_50欧姆线接增压开电0V.csv",
    "spectrum_440-500nm_step1nm_bwth14_terminated_20261102145003_50欧姆线接增压开电0V.csv"])
G["kv"], _ = group(["spectrum_440-500nm_step1nm_bwth14_20261102145659_50欧姆线接增压开电1000V.csv"])

fv = [r["cps_mean"] for r in fl]
fmed = st.median(fv)
fmean = st.mean(fv)
fin = [v for v in fv if v > 1]

# 10-31 正式暗底（440–500 nm 段）
hist = [(w, c) for w, c in load_dark(HIST) if 440 <= w <= 500]
hist_cnt = [c * 0.335544 for _, c in hist]
hist_cv = st.pstdev(hist_cnt) / st.mean(hist_cnt)
hist_cps = st.mean([c for _, c in hist])

kv = G["kv"]
zv = G["zerov"]


def pct(v):
    return "%.1f%%" % (100 * v)


def add_text(slide, x, y, w, h, s, size=9.5, color=INK, bold=False, align=1, spacing=1.0):
    sh = slide.Shapes.AddTextbox(1, X(x), Y(y), W(w), H(h))
    tf = sh.TextFrame
    tf.WordWrap = True
    tf.AutoSize = 0
    tf.MarginLeft = 0
    tf.MarginRight = 0
    tf.MarginTop = 0
    tf.MarginBottom = 0
    tf.VerticalAnchor = 1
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
    sh = slide.Shapes.AddShape(5 if rounded else 1, X(x), Y(y), W(w), H(h))
    sh.Fill.ForeColor.RGB = bgr(fill)
    sh.Line.ForeColor.RGB = bgr(line)
    sh.Line.Weight = lw
    sh.TextFrame.TextRange.Text = ""
    return sh


def add_table(slide, x, y, colw, heads, rows, row_h=70, head_h=60, fs=9.0, head_fs=9.5):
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
            tr.Font.Bold = -1 if c == 1 else 0
            tr.Font.Color.RGB = bgr(BLUE_D if c == 1 else INK)
            tr.ParagraphFormat.Alignment = 1
            cell.Shape.TextFrame.VerticalAnchor = 3
            cell.Shape.TextFrame.MarginLeft = 4
            cell.Shape.TextFrame.MarginRight = 3
    return sh


EXCEL_APPS = []


def add_bar_chart(slide, x, y, w, h, cats, vals, vmin=0.05, vmax=5000):
    """原生形状条形图（对数横轴）：不依赖 Excel，所有元素可编辑。"""
    import math
    lw = 240
    px0 = x + lw + 8
    px1 = x + w - 30
    top = y + 22
    bot = y + h - 48
    lo, hi = math.log10(vmin), math.log10(vmax)
    ticks = []
    v = vmin
    while v <= vmax * 1.0001:
        ticks.append(v)
        v *= 10
    for tv in ticks:
        gx = px0 + (math.log10(tv) - lo) / (hi - lo) * (px1 - px0)
        ln = slide.Shapes.AddLine(X(gx), Y(top), X(gx), Y(bot))
        ln.Line.ForeColor.RGB = bgr("E7E6E6")
        ln.Line.Weight = 0.5
        add_text(slide, gx - 40, bot + 4, 80, 18, "%g" % tv, size=7.5, color=SUB, align=2)
    ln = slide.Shapes.AddLine(X(px0), Y(top), X(px0), Y(bot))
    ln.Line.ForeColor.RGB = bgr("A6A6A6")
    ln.Line.Weight = 0.75
    ln = slide.Shapes.AddLine(X(px0), Y(bot), X(px1), Y(bot))
    ln.Line.ForeColor.RGB = bgr("A6A6A6")
    ln.Line.Weight = 0.75
    n = len(cats)
    bar_h = 30
    gap = (bot - top - n * bar_h) / (n - 1)
    for i, (c, v) in enumerate(zip(cats, vals)):
        yb = top + i * (bar_h + gap)
        span = (math.log10(max(v, vmin)) - lo) / (hi - lo) * (px1 - px0)
        bw = max(2.0, span)
        rc = slide.Shapes.AddShape(1, X(px0), Y(yb), W(bw), H(bar_h))
        rc.Fill.ForeColor.RGB = bgr(BLUE_M)
        rc.Line.Visible = 0
        add_text(slide, x, yb - 4, lw, bar_h + 8, c, size=8.6, color=INK, align=3)
        lab = ("%d" % round(v)) if v >= 1 else ("%.1f" % v if v >= 0.1 else "0.1")
        add_text(slide, px0 + bw + 6, yb + 1, 60, bar_h - 2, lab, size=7.6, color=SUB, align=1)


def add_chart(slide, kind, x, y, w, h, cats, series, colors, log=False,
              ymin=None, ymax=None, yunit=None, labels=False):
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
    ch.SetSourceData("Sheet1!$A$1:$%s$%d" % (chr(ord("A") + len(series)), len(cats) + 1))
    ch.HasTitle = False
    try:
        ch.ChartTitle.Delete()
    except Exception:
        pass
    ch.HasLegend = 0
    ch.ChartArea.Format.Fill.ForeColor.RGB = bgr(WHITE)
    ch.ChartArea.Format.Line.Visible = 0
    ch.PlotArea.Format.Fill.ForeColor.RGB = bgr(WHITE)
    ch.PlotArea.Format.Line.Visible = 0
    s = ch.SeriesCollection(1)
    s.Format.Fill.ForeColor.RGB = bgr(colors[0])
    s.Format.Line.ForeColor.RGB = bgr(colors[0])
    if labels:
        s.HasDataLabels = True
        s.DataLabels().Font.Size = 8
        s.DataLabels().Font.Name = "Microsoft YaHei"
        s.DataLabels().NumberFormat = "#,##0"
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
        ch.Axes(2).MaximumScale = 5000
    else:
        if ymin is not None:
            ch.Axes(2).MinimumScale = ymin
        if ymax is not None:
            ch.Axes(2).MaximumScale = ymax
        if yunit is not None:
            ch.Axes(2).MajorUnit = yunit
    ch.Axes(2).TickLabels.NumberFormat = "0.0#" if log else "#,##0"
    try:
        ch.Axes(1).TickLabels.Orientation = -4108
    except Exception:
        pass
    try:
        wb.Application.Calculate()
    except Exception:
        pass
    time.sleep(0.6)
    EXCEL_APPS.append(wb.Application)
    return ch


# ---------------- 打开模板，只留第 1 页 ----------------
for f in (WORK, DST):
    if os.path.exists(f):
        os.remove(f)
_TMPL = os.path.join(B, "_onepage_tpl.pptx")
shutil.copyfile(TPL, _TMPL)
app = win32.DispatchEx("PowerPoint.Application")
app.DisplayAlerts = 1
pres = app.Presentations.Open(_TMPL, ReadOnly=False, Untitled=False, WithWindow=True)
for i in range(pres.Slides.Count, 1, -1):
    pres.Slides.Item(i).Delete()
pres.SaveAs(WORK, 24)
s = pres.Slides.Item(1)
for j in range(s.Shapes.Count, 0, -1):
    sh = s.Shapes.Item(j)
    keep = False
    try:
        keep = (sh.Type == 14 and sh.PlaceholderFormat.Type == 1)
    except Exception:
        pass
    if not keep:
        sh.Delete()
s.Shapes.Item(1).TextFrame.TextRange.Text = "结论：两条读数都成立，但口径要改"

# ---------------- 条件行 ----------------
add_text(s, 60, 4, 1880, 30,
         "数据：2026-11-02 13:46–14:59，440–500 nm / 1 nm / 61 点·次；DCLV −4 mV、BWTH 14、出口缝 10、"
         "触发 B；HV 为 Local 手动、程序无读回。", size=9.0, color=SUB)

# ---------------- 结论表 ----------------
add_table(s, 60, 40, [380, 300, 700, 500],
          ["你的结论", "你的读数", "本次数据核对", "判读"], [
              ("PMT 接高压线、另一端悬空", "≈100 cps",
               "5 次：中位 %d / 均值 %d；4 次 %d–%d，1 次 0.7" % (round(fmed), round(fmean), round(min(fin)), round(max(fin))),
               "量级对；不是稳定底噪"),
              ("另一端接增压源、无高压", "≈100 cps",
               "电源关 %d；开电 0 V %d / %d（n=2）" % (round(G["off"]["cps_mean"]), round(zr[0]["cps_mean"]), round(zr[1]["cps_mean"])),
               "增压源本身不添噪"),
              ("开 −1000 V", "1000–2000 cps",
               "均值 %d / 中位 %d；%d–%d（n=1）" % (round(kv["cps_mean"]), round(kv["cps_med"]), round(kv["cps_min"]), round(kv["cps_max"])),
               "主体是 PMT 暗计数"),
          ], row_h=96, head_h=44, fs=8.8, head_fs=9.2)

# ---------------- 链路图 ----------------
cats = ["短路", "无 HV 线", "引线悬空", "开电 0 V", "开电 −1000 V"]
vals = [max(G[k]["cps_mean"], 0.1) for k in ("short", "nohv", "float", "zerov", "kv")]
add_bar_chart(s, 52, 408, 880, 340, cats, vals)
add_text(s, 60, 752, 870, 26,
         "链路分段均值（对数轴；实测 0 cps 以 0.1 作图）。短路 61 点全 0，含 61 次移波 ⇒ 计数链本身干净。",
         size=7.2, color=SUB)

# ---------------- 结论面板 ----------------
add_rect(s, 960, 408, 980, 370, "F7F9FC", LINE, rounded=True)
add_text(s, 984, 424, 932, 28, "核对结论", size=11, color=BLUE_D, bold=True)
add_text(s, 984, 460, 932, 306,
         "① 两条结论方向都成立：引线接入即几十到二百 cps；开 −1000 V 后 1.0–2.0 kcps。\r\n"
         "② “约 100 cps”是均值，不是底噪：同状态 5 次 0.7–260 cps（370×），应报中位 %d + 范围。\r\n"
         "③ −1000 V 的 1.8 kcps 扣除约 80 cps 拾取后仍是 PMT 暗计数，与 10-31 正式暗底 1.24 kcps 同量级。\r\n"
         "④ 真正的新问题：−1000 V 逐点 CV %s（±%.0f cps/点），是 10-31 暗底（%s，±%.0f）的 %.1f 倍；"
         "本底可扣，突发扣不掉。"
         % (round(fmed), pct(kv["cv"]), kv["cps_mean"] * kv["cv"], pct(hist_cv),
            hist_cps * hist_cv, kv["cv"] / hist_cv),
         size=9.2, color=INK, spacing=1.25)
add_text(s, 984, 690, 932, 70,
         "报数模板：0 V 拾取 ≈80 cps；−1000 V 暗计数 1.2–1.8 kcps，逐点起伏 ±0.2–0.7 kcps。",
         size=8.6, color=SUB, spacing=1.2)

# ---------------- 下一步与口径 ----------------
add_text(s, 60, 790, 1880, 30,
         "下一步：−1000 V 稳定 10 min 复测 2 遍 ｜ 50 Ω 端接对照（增压源仍 −1000 V）｜ DCLV −4→−10 mV 扫描，各 2 遍",
         size=9.2, color=BLUE_D, bold=True)
add_text(s, 60, 826, 1880, 30,
         "记录：12 份扫描的 HV 字段全登记 −1000 V（含断开 / 0 V）；动高压接头前先降到 0 V。",
         size=8.2, color=SUB)
add_text(s, 60, 860, 1880, 26,
         "统计：61 点/次；噪声取均值/中位，扫描摘要里的“峰值”是最大值，不能当噪声。",
         size=8.2, color=SUB)

# ---------------- 保存 ----------------
pres.SaveAs(DST, 24)
print("saved", DST)
for xa in EXCEL_APPS:
    try:
        xa.DisplayAlerts = False
        xa.Quit()
    except Exception:
        pass
s.Export(os.path.join(B, "_onepage.png"), "PNG", 2000, 1125)
pres.Close()
app.Quit()
print("done")
