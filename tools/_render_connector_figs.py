# -*- coding: utf-8 -*-
"""渲染 Mechelle 手册 p22（Figure 3 SMA / Figure 4 FC & ST 接头图例）供实物比对。"""
import os
import pymupdf

PDF = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\设备说明书\Andor_Mechelle_用户指南_含ME-OPT-0007收光镜规格.pdf'
OUT = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_图纸\手册图'
os.makedirs(OUT, exist_ok=True)

doc = pymupdf.open(PDF)

# 1) p22 整页
for pno in (22, 13):
    page = doc[pno - 1]
    pix = page.get_pixmap(matrix=pymupdf.Matrix(3, 3))
    fp = os.path.join(OUT, 'p%d_整页_x3.png' % pno)
    pix.save(fp)
    print('saved', fp, pix.width, 'x', pix.height)

# 2) p22 内嵌图逐个导出（Figure 3 / Figure 4 的接头特写）
page = doc[21]
print('\np22 内嵌图数量:', len(page.get_images(full=True)))
for idx, info in enumerate(page.get_images(full=True)):
    xref = info[0]
    try:
        img = doc.extract_image(xref)
    except Exception as e:
        print('  xref', xref, 'ERR', e)
        continue
    rects = page.get_image_rects(xref)
    ext = img['ext']
    fp = os.path.join(OUT, 'p22_img%d_%dx%d.%s' % (idx, img['width'], img['height'], ext))
    with open(fp, 'wb') as f:
        f.write(img['image'])
    print('  xref=%s %dx%d %s  rect=%s -> %s' % (xref, img['width'], img['height'], ext,
                                                  [tuple(round(v, 1) for v in r) for r in rects],
                                                  os.path.basename(fp)))
doc.close()
