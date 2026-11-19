# -*- coding: utf-8 -*-
"""把向导生成物搬到规范目录 user.lib\\ShamrockCIF,并把库名修正为 ShamrockCIF.lvlib
处理内容:
  1. 69 个 VI: ShamrockCIF_gen\\VIs\\  ->  ShamrockCIF\\VIs\\
  2. 库文件: ShamrockCIF_gen.lvlib  ->  ShamrockCIF.lvlib,并把内部 URL 里的
     /<userlib>/ShamrockCIF_gen/VIs/  改为  /<userlib>/ShamrockCIF/VIs/
  3. dll 在 VIs\\ 下再放一份(VI 里记录的是纯文件名,靠同级目录解析最保险)
  4. Report.html 一并归档
  5. dir.mnu(调色板菜单,内含旧目录名)不搬,避免调色板出现失效条目
源目录保持不动,作为回退。
"""
import os, shutil

ROOT = r'C:\LabVIEW2011\user.lib'
SRC = os.path.join(ROOT, 'ShamrockCIF_gen')
DST = os.path.join(ROOT, 'ShamrockCIF')

src_vis = os.path.join(SRC, 'VIs')
dst_vis = os.path.join(DST, 'VIs')
os.makedirs(dst_vis, exist_ok=True)

# 1. VI
n = 0
for f in os.listdir(src_vis):
    if f.lower().endswith('.vi'):
        shutil.copy2(os.path.join(src_vis, f), os.path.join(dst_vis, f))
        n += 1
print(f'[1] 复制 VI: {n} 个 -> {dst_vis}')

# 2. lvlib 改名 + 修正 URL
src_lib = os.path.join(SRC, 'ShamrockCIF_gen.lvlib')
dst_lib = os.path.join(DST, 'ShamrockCIF.lvlib')
raw = open(src_lib, 'rb').read().decode('utf-8-sig')
before = raw.count('/&lt;userlib&gt;/ShamrockCIF_gen/VIs/')
raw2 = raw.replace('/&lt;userlib&gt;/ShamrockCIF_gen/VIs/', '/&lt;userlib&gt;/ShamrockCIF/VIs/')
open(dst_lib, 'wb').write(raw2.encode('utf-8-sig'))
print(f'[2] 库文件 -> {dst_lib}  (修正 URL {before} 处)')

# 3. dll 放一份到 VIs\
for d in ('ShamrockCIF.dll', 'atshamrock.dll'):
    s = os.path.join(DST, d)
    if os.path.exists(s):
        shutil.copy2(s, os.path.join(dst_vis, d))
        print(f'[3] {d} 复制一份到 VIs\\')

# 4. 报告归档
rep = os.path.join(SRC, 'Report.html')
if os.path.exists(rep):
    shutil.copy2(rep, os.path.join(DST, 'Report_向导生成报告.html'))
    print('[4] Report.html 已归档')

# ---- 校验 ----
need = """Shamrock Initialize.vi|Shamrock Get Number Devices.vi|Shamrock Get Serial Number.vi|
Shamrock Get Grating.vi|Shamrock Set Grating.vi|Shamrock Get Wavelength.vi|
Shamrock Set Wavelength.vi|Shamrock Set Flipper Mirror.vi|Shamrock Set Auto Slit Width.vi""".replace('\n', '').split('|')
need32 = """Shamrock Auto Slit Is Present|Shamrock Auto Slit Reset|Shamrock Eeprom Get Optical Params|
Shamrock Flipper Mirror Reset|Shamrock Get Accessory State|Shamrock Get Auto Slit Coefficients|
Shamrock Get Auto Slit Width|Shamrock Get Calibration|Shamrock Get Detector Offset|
Shamrock Get Filter Info|Shamrock Get Filter|Shamrock Get Grating Info|Shamrock Get Grating|
Shamrock Get Number Devices|Shamrock Get Number Gratings|Shamrock Get Serial Number|
Shamrock Get Shutter|Shamrock Get Turret|Shamrock Get Wavelength Limits|Shamrock Get Wavelength|
Shamrock Goto Zero Order|Shamrock Initialize|Shamrock Set Auto Slit Width|Shamrock Set Detector Offset|
Shamrock Set Filter|Shamrock Set Flipper Mirror|Shamrock Set Grating Offset|Shamrock Set Grating|
Shamrock Set Shutter|Shamrock Set Turret|Shamrock Set Wavelength|Shamrock Wavelength Reset""".replace('\n', '').split('|')
files = set(os.listdir(dst_vis))
print('\n[5] 9 个 P0 必需:')
for x in need:
    print(f'    {"OK " if x in files else "缺!"} {x}')
missing = [x + '.vi' for x in need32 if (x + '.vi') not in files]
print(f'\n[6] 工程引用的 32 个: {"全部齐备" if not missing else "缺 " + str(missing)}')
print(f'\n[7] 新目录统计: VI={sum(1 for f in files if f.lower().endswith(".vi"))}  '
      f'lvlib={os.path.exists(dst_lib)}  库内 URL 残留旧名={raw2.count("ShamrockCIF_gen")}')
