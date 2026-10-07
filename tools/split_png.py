# -*- coding: utf-8 -*-
"""把大 PNG（如 LabVIEW 导出的块图）切成小块，便于逐块看清原始像素。

用法:
    python split_png.py <png 路径或 glob> <列数> <行数> <输出目录> [放大倍数]

为什么需要:
    Read 工具对宽高较大的图片会先降采样再交给模型，导致块图上的标签糊成一片。
    切块后每块接近原始像素，标签即可读。放大倍数只是让字更大，不增加信息。
"""
import os
import sys
import glob

from PIL import Image


def split_one(path, cols, rows, out_dir, scale=1):
    im = Image.open(path).convert('RGB')
    w, h = im.size
    cw = (w + cols - 1) // cols
    ch = (h + rows - 1) // rows
    base = os.path.splitext(os.path.basename(path))[0]
    outs = []
    for r in range(rows):
        for c in range(cols):
            box = (c * cw, r * ch, min((c + 1) * cw, w), min((r + 1) * ch, h))
            tile = im.crop(box)
            if scale != 1:
                tile = tile.resize((tile.width * scale, tile.height * scale), Image.LANCZOS)
            name = '%s_r%dc%d.png' % (base, r, c)
            dst = os.path.join(out_dir, name)
            tile.save(dst)
            outs.append((name, tile.size))
    return outs


def main():
    if len(sys.argv) < 5:
        print(__doc__)
        return 2
    pat, cols, rows, out_dir = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    scale = int(sys.argv[5]) if len(sys.argv) > 5 else 1
    os.makedirs(out_dir, exist_ok=True)
    files = sorted(glob.glob(pat))
    if not files:
        print('[err] no file matches:', pat)
        return 3
    for f in files:
        for name, size in split_one(f, cols, rows, out_dir, scale):
            print('  %-46s %s' % (name, size))
    return 0


if __name__ == '__main__':
    sys.exit(main())
