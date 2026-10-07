# -*- coding: utf-8 -*-
from PIL import Image, ImageDraw, ImageFont
import math, os

S = 1.6
def X(v): return int(v * S) + 20
def Y(v): return int(v * S) + 20

W = int(680 * S) + 40
H = int(510 * S) + 40

img = Image.new("RGB", (W, H), (255, 255, 255))
d = ImageDraw.Draw(img)

FP = "C:/Windows/Fonts/msyh.ttc"
FB = "C:/Windows/Fonts/msyhbd.ttc"
ft_t  = ImageFont.truetype(FP, 24)   # 主标题
ft    = ImageFont.truetype(FP, 22)   # 设备名
fts   = ImageFont.truetype(FP, 19)   # 设备副名/图例
ftb   = ImageFont.truetype(FB, 20)   # 粗体

BOX_FILL = (241, 239, 232)
BOX_LINE = (68, 68, 65)
C_GREEN  = (59, 109, 17)
C_BLUE   = (24, 95, 165)
C_AMBER  = (133, 79, 11)
C_RED    = (163, 45, 45)
C_GRAY   = (95, 94, 90)
C_PURPLE = (83, 74, 183)

def box(x, y, w, h, title, sub):
    x0, y0 = X(x), Y(y)
    x1, y1 = X(x) + int(w * S), Y(y) + int(h * S)
    d.rectangle([x0, y0, x1, y1], fill=BOX_FILL, outline=BOX_LINE, width=2)
    tw = d.textlength(title, font=ft)
    d.text((x0 + (x1 - x0 - tw) / 2, y0 + 12), title, font=ft, fill=(44, 44, 42))
    if sub:
        sw = d.textlength(sub, font=fts)
        d.text((x0 + (x1 - x0 - sw) / 2, y0 + 40), sub, font=fts, fill=(95, 94, 90))

def arrow_head(x, y, dx, dy, color, size=16):
    ang = math.atan2(dy, dx)
    a1 = ang + math.pi * 0.82
    a2 = ang - math.pi * 0.82
    p1 = (x + size * math.cos(a1), y + size * math.sin(a1))
    p2 = (x + size * math.cos(a2), y + size * math.sin(a2))
    d.polygon([(x, y), p1, p2], fill=color)

def dash_line(p1, p2, color, width, dash=(14, 10)):
    x1, y1 = p1; x2, y2 = p2
    dist = math.hypot(x2 - x1, y2 - y1)
    if dist == 0: return
    nx, ny = (x2 - x1) / dist, (y2 - y1) / dist
    step = dash[0] + dash[1]
    pos = 0
    while pos < dist:
        a = pos; b = min(pos + dash[0], dist)
        d.line([(x1 + nx * a, y1 + ny * a), (x1 + nx * b, y1 + ny * b)], fill=color, width=width)
        pos += step

def poly(pts, color, width=3, dash=None, arrow=True):
    pxs = [(X(p[0]), Y(p[1])) for p in pts]
    for i in range(len(pxs) - 1):
        if dash:
            dash_line(pxs[i], pxs[i + 1], color, width, dash)
        else:
            d.line([pxs[i], pxs[i + 1]], fill=color, width=width)
    if arrow and len(pxs) >= 2:
        x2, y2 = pxs[-1]; x1, y1 = pxs[-2]
        arrow_head(x2, y2, x2 - x1, y2 - y1, color)

# ---------- 主标题 ----------
d.text((X(20), 8), "外部连线俯视图（设备之间实际拉的线）", font=ft_t, fill=(44, 44, 42))

# ---------- 设备框 ----------
box(40, 50, 120, 56, "等离子体样品", "HiPIMS 放电室")
box(195, 50, 155, 56, "光谱仪 SR-500i", "入口狭缝·光栅转塔")
box(410, 50, 150, 56, "探测器 SR-ASM-0047", "R928 光电倍增管")
box(525, 195, 140, 62, "SR430 定标器", "GPIB 地址 8")
box(400, 250, 150, 60, "高压电源 SR-ASZ-0053", "负高压 · SHV 输出")
box(40, 215, 155, 58, "HiPIMS 控制器", "MCC DAQ · 触发源")
box(40, 400, 135, 58, "控制电脑", "LabVIEW · NI-VISA")
box(525, 400, 140, 58, "示波器 TDS2024C", "并联监视")
box(215, 320, 150, 52, "定位激光器 650nm", "Class 2M <1mW")

# ---------- 连线 ----------
# 光纤/光路 绿
d.line([X(160), Y(78), X(193), Y(78)], fill=C_GREEN, width=4)
arrow_head(X(193), Y(78), 1, 0, C_GREEN)
d.line([X(350), Y(86), X(408), Y(86)], fill=C_GREEN, width=4)
arrow_head(X(408), Y(86), 1, 0, C_GREEN)

# 信号 蓝
poly([(485, 106), (485, 160), (540, 160), (540, 195)], C_BLUE, 4)
# 高压 红粗
poly([(475, 250), (475, 180), (485, 140), (485, 108)], C_RED, 5)
# 触发 橙虚
poly([(195, 244), (360, 244), (450, 230), (525, 225)], C_AMBER, 4, dash=(14, 10))
poly([(360, 235), (360, 330), (560, 330), (592, 400)], C_AMBER, 3, dash=(14, 10))
# 通信 灰
poly([(175, 400), (175, 200), (200, 130), (200, 106)], C_GRAY, 3)
d.line([X(117), Y(400), X(118), Y(273)], fill=C_GRAY, width=3)
arrow_head(X(118), Y(273), 0, -1, C_GRAY)
poly([(175, 430), (350, 430), (450, 462), (525, 430)], C_GRAY, 3)
# 定位激光 紫虚
poly([(215, 346), (175, 346), (150, 300), (142, 106)], C_PURPLE, 3, dash=(12, 9))
# 示波器并联监视 蓝点线
poly([(525, 400), (460, 360), (520, 220), (512, 165)], C_BLUE, 2, dash=(6, 6))

# ---------- 图例 ----------
def legend_item(x, y, color, dash=None, text=""):
    if dash:
        dash_line((x, y), (x + 28, y), color, 3, dash)
    else:
        d.line([(x, y), (x + 28, y)], fill=color, width=3 if color != C_BLUE else 4)
    tw = d.textlength(text, font=fts)
    d.text((x + 34, y - 10), text, font=fts, fill=(44, 44, 42))

ly = Y(458)
legend_item(40, ly, C_GREEN, text="光纤/光路")
legend_item(180, ly, C_BLUE, text="信号 → SR430")
legend_item(320, ly, C_AMBER, dash=(14, 10), text="触发同步")
legend_item(440, ly, C_RED, text="高压 SHV")
ly2 = Y(480)
legend_item(40, ly2, C_GRAY, text="通信 GPIB/USB")
legend_item(210, ly2, C_PURPLE, dash=(12, 9), text="定位激光")
legend_item(370, ly2, C_BLUE, dash=(6, 6), text="示波器并联监视")

out = os.path.join(os.path.dirname(__file__), "assets", "figs", "external_wiring.png")
os.makedirs(os.path.dirname(out), exist_ok=True)
img.save(out, "PNG")
print("saved:", out, img.size)
