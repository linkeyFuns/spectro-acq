# -*- coding: utf-8 -*-
"""把图片转成字符画 + 统计特征，用于无视觉能力时的判读。"""
import sys
from PIL import Image, ImageOps

PATH = sys.argv[1] if len(sys.argv) > 1 else r'_收件/_20260924/用户发来的缺件图.jpg'
W = int(sys.argv[2]) if len(sys.argv) > 2 else 120

im = Image.open(PATH).convert('L')
W0, H0 = im.size
print('原始尺寸: %d x %d  (宽高比 %.3f)' % (W0, H0, W0 / H0))

# 整体字符画
h = max(1, int(W * H0 / W0 * 0.5))
small = im.resize((W, h), Image.LANCZOS)
small = ImageOps.autocontrast(small)
RAMP = ' .:-=+*#%@'
px = small.load()
print('\n=== 全图字符画 (%dx%d) ===' % (W, h))
for y in range(h):
    print(''.join(RAMP[min(9, px[x, y] * 10 // 256)] for x in range(W)))

# 亮度直方图（判断是截图还是照片）
g = im.histogram()
tot = sum(g)
print('\n=== 亮度分布 (0-255, 每 32 一档) ===')
for i in range(8):
    s = sum(g[i * 32:(i + 1) * 32])
    print('  %3d-%3d: %5.1f%% %s' % (i * 32, i * 32 + 31, 100.0 * s / tot, '#' * int(50.0 * s / tot)))

# 彩色信息（判断是否含红光/彩色元素）
rgb = Image.open(PATH).convert('RGB')
srgb = rgb.resize((200, max(1, int(200 * H0 / W0))), Image.LANCZOS)
data = list(srgb.getdata())
reddish = sum(1 for r, gg, b in data if r > 120 and r > gg + 45 and r > b + 45)
print('\n明显偏红像素占比: %.2f%%' % (100.0 * reddish / len(data)))
