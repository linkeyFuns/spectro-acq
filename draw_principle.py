# -*- coding: utf-8 -*-
import math
from PIL import Image, ImageDraw, ImageFont

FONT = r"C:/Windows/Fonts/msyh.ttc"
def F(sz):
    return ImageFont.truetype(FONT, sz, index=0)

W, H = 1380, 860
img = Image.new("RGB", (W, H), "white")
d = ImageDraw.Draw(img)

NAVY = (28, 54, 96)
BLUE = (37, 99, 178)
RED = (200, 40, 40)
GREEN = (30, 130, 60)
ORANGE = (214, 120, 20)
GREY = (110, 110, 110)
LGREY = (232, 236, 242)
BOX = (226, 233, 242)

def t(x, y, s, f=None, fill=(20, 20, 20), anchor="la"):
    d.text((x, y), s, font=f or F(20), fill=fill, anchor=anchor)

def line(a, b, w=2, fill=(0, 0, 0)):
    d.line((a[0], a[1], b[0], b[1]), width=w, fill=fill)

def arrow(a, b, w=2, fill=(0, 0, 0), head=10):
    line(a, b, w, fill)
    ang = math.atan2(b[1]-a[1], b[0]-a[0])
    for da in (math.radians(150), math.radians(210)):
        d.line((b[0], b[1], b[0]+head*math.cos(ang+da), b[1]+head*math.sin(ang+da)), width=w, fill=fill)

# 标题
t(40, 20, "光谱仪（Andor Shamrock SR-500i）分光原理 · Czerny–Turner 单色仪", F(23, ), NAVY)
t(40, 56, "焦距 500 mm · 入口 / 出口均为电动狭缝 · 转塔含 3 位，当前配置 2 片光栅", F(17), GREY)

# 电脑控制框（顶部居中，避开标题）
cb_x, cb_y0, cb_y1 = 640, 110, 168
d.rectangle((cb_x-80, cb_y0, cb_x+80, cb_y1), outline=NAVY, width=3, fill=LGREY)
t(cb_x, (cb_y0+cb_y1)//2, "电脑控制", F(17), NAVY, anchor="mm")
t(cb_x+95, 128, "精确控制光栅转角 → 改变出射波长（波长扫描）", F(14), NAVY, anchor="lm")

# 主机外框
BX, BY, BW, BH = 170, 210, 880, 500
d.rounded_rectangle((BX, BY, BX+BW, BY+BH), radius=18, outline=BLUE, width=3, fill=BOX)
t(BX+BW//2, BY+22, "光谱仪主机 SR-500i-B1-R（分光腔）", F(19), BLUE, anchor="mm")

MID = 400  # 主光轴 y

# 入射狭缝（左）
in_x = BX + 70
line((in_x, 310), (in_x, 490), 8, GREY)
t(in_x, 505, "入射狭缝\n（电动）", F(16), GREY, anchor="mm")

# 准直镜（凹面，开口朝右 "("）
col_x = BX + 250
d.arc((col_x-55, 310, col_x+55, 470), start=90, end=270, width=5, fill=NAVY)
t(col_x, 495, "准直镜\n（汇聚为平行光）", F(16), NAVY, anchor="mm")

# 光栅转塔（中心）
gr_x = BX + 460
d.ellipse((gr_x-65, 330, gr_x+65, 465), outline=ORANGE, width=4, fill=(255, 244, 230))
line((gr_x-45, 368), (gr_x+45, 368), 3, ORANGE)
line((gr_x-45, 398), (gr_x+45, 398), 3, ORANGE)
line((gr_x-45, 428), (gr_x+45, 428), 3, ORANGE)
arrow((cb_x, cb_y1), (gr_x, 326), 2, NAVY, head=9)   # 电脑 -> 转塔
t(gr_x, 478, "光栅转塔", F(17), ORANGE, anchor="mm")
t(gr_x, 504, "光栅 1：1200 lines/mm · 闪耀 300 nm", F(14), ORANGE, anchor="mm")
t(gr_x, 527, "光栅 2：1200 lines/mm · 闪耀 850 nm", F(14), ORANGE, anchor="mm")
t(gr_x, 550, "（位置 3 备用）", F(13), GREY, anchor="mm")

# 聚焦镜（凹面，开口朝左 ")"）
foc_x = BX + 680
d.arc((foc_x-55, 310, foc_x+55, 470), start=270, end=90, width=5, fill=NAVY)
t(foc_x, 495, "聚焦镜\n（成像到出射狭缝）", F(16), NAVY, anchor="mm")

# 出射狭缝（右）
out_x = BX + 820
line((out_x, 310), (out_x, 490), 8, GREY)
t(out_x, 505, "出射狭缝\n（电动）", F(16), GREY, anchor="mm")

# 复合光入射
arrow((46, MID), (in_x-12, MID), 3, RED)
t(46, MID-22, "复合光", F(17), RED, anchor="lm")

# 平行光：准直镜 -> 光栅
for yy in (345, MID, 415):
    arrow((col_x+58, yy), (gr_x-70, yy), 2, GREY, head=8)
t((col_x+gr_x)//2, 300, "平行光", F(14), GREY, anchor="mm")

# 色散光：光栅 -> 聚焦镜（扇形彩线）
cols = [(255, 0, 0), (255, 140, 0), (40, 160, 40), (0, 90, 200), (120, 0, 160)]
for k, c in enumerate(cols):
    a0 = math.radians(-24 + k * 10)
    ex = foc_x - 60 + 42 * math.cos(a0)
    ey = MID + 42 * math.sin(a0)
    arrow((gr_x+58, MID), (ex, ey), 2, c, head=8)
t((gr_x+foc_x)//2, 288, "按波长色散（不同角度出射）", F(14), GREEN, anchor="mm")

# 单色光出射 -> PMT
pm_x0, pm_y0, pm_x1, pm_y1 = 1075, 350, 1205, 440
arrow((out_x+12, MID), (pm_x0-6, MID), 3, BLUE)
t(out_x-16, MID-32, "单色光 →", F(16), BLUE, anchor="rm")
d.rectangle((pm_x0, pm_y0, pm_x1, pm_y1), outline=BLUE, width=3, fill=LGREY)
t((pm_x0+pm_x1)//2, (pm_y0+pm_y1)//2, "探测器\nPMT", F(16), BLUE, anchor="mm")

# 信号采集
arrow((pm_x1-40, pm_y1+4), (pm_x1-70, pm_y1+34), 2, GREEN, head=8)
t(pm_x0-6, pm_y1+40, "信号采集系统读取探测器输出\n→ 得到各波长的相对强度", F(14), GREEN, anchor="la")

# 图例
ly = 770
t(BX-20, ly, "图例：", F(16), (20, 20, 20))
for i, (s, c) in enumerate([("复合光", RED), ("平行光 / 单色光", BLUE), ("色散（波长分离）", GREEN), ("光栅（电脑转角控制）", ORANGE)]):
    x = BX + 60 + i * 280
    line((x, ly+8), (x+30, ly+8), 4, c)
    t(x+38, ly, s, F(14), (40, 40, 40), anchor="lm")

img.save(r"C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\assets\figs\fig_principle_sr500i.png")
print("saved")
