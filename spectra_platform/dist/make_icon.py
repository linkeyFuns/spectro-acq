# -*- coding: utf-8 -*-
"""生成界面图标 `spectra_ui/assets/app.ico`（多尺寸）。

用法：
    env\\Scripts\\python.exe dist/make_icon.py

**为什么要留这个脚本**：.ico 是二进制，改一次没记录、下次没人知道那几像素
怎么来的。图标看起来是小事，但它同时出现在快捷方式、任务栏、窗口标题和
托盘里，四处的观感都取决于这一份文件。改样式就改这里再跑一遍。

设计约束（不是审美，是可用性）：
  - 背景必须是**饱和色块**而不是透明线条：任务栏浅色/深色两种主题下都要
    看得见。纯轮廓图标在深色任务栏上会糊成一团。
  - 只画一条三峰曲线。16×16 下再多元素必然糊掉，缩到 16 还能认出"有峰"就够。
  - 先用 4 倍尺寸画再降采样，避免直线锯齿——Pillow 的 rounded_rectangle
    在小尺寸上直接画边缘很毛。
"""
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
OUT = os.path.join(PLATFORM, 'spectra_ui', 'assets', 'app.ico')

S = 1024                       # 超采样画布
BG = (24, 95, 165)             # #185FA5，与界面主色一致
FG = (255, 255, 255)
SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128),
         (256, 256)]


def _peaks(w, h):
    """三峰曲线的采样点（像素坐标）。

    采样点不能太密：Pillow 的 `joint='curve'` 会在每个顶点画一个圆，
    900 个点在 720 px 上间距不到 1 px，圆叠圆就成了"毛边"。160 个点
    间距 4~5 px，肉眼看仍是平滑的，也不起毛。
    """
    pts = []
    base = h * 0.78
    spec = [(0.26, 0.30, 0.052), (0.50, 0.56, 0.044), (0.73, 0.24, 0.058)]
    n = 160
    for i in range(n + 1):
        x = w * i / float(n)
        y = base
        for cx, amp, sig in spec:
            y -= h * amp * pow(2.718281828, -0.5 * ((x / w - cx) / sig) ** 2)
        pts.append((x, y))
    return pts


def main():
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=BG)

    pts = _peaks(S * 0.74, S)
    off = S * 0.13
    pts = [(x + off, y) for x, y in pts]
    d.line(pts, fill=FG, width=int(S * 0.062), joint='curve')

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    img.save(OUT, format='ICO', sizes=SIZES)
    print('写出 %s（%d 字节，%d 档尺寸）'
          % (OUT, os.path.getsize(OUT), len(SIZES)))


if __name__ == '__main__':
    main()
