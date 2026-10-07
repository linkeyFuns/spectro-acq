# -*- coding: utf-8 -*-
"""路径口径 —— 唯一来源。打包分发后不再依赖写死的绝对路径。

为什么需要这个文件
------------------
原先 sp_worker / spectro_console / sp_check / sp_wavelength_cal 各自写死了

    BASE = r'C:\\Users\\15418\\WorkBuddy\\2026-09-09-10-02-24'

只要把程序拷到别的机器、别的目录、别的盘符，这行就失效 —— 表现为
"找不到 ShamrockCIF.dll" 或 "sp_optics 导入失败"。

现在改成：**由本文件所在位置反推产品根目录**。
无论放在开发工作区还是发布包里，只要是

    <根目录>/
        py32/sp_paths.py   ← 本文件
        py32/sp_worker.py
        sp_gui.py
        dll/ShamrockCIF.dll

这个布局，路径就自动正确。

DLL 目录的三级回退
------------------
  ① 环境变量 SPECTRO_DLL_DIR      —— DLL 装在多处 / 想临时换版本时用
  ② <根目录>/dll                  —— 发布包布局（推荐，只放 2 个 DLL）
  ③ <根目录>/LAB_work/LAB/2011andorSR430积分  —— 开发工作区布局（原有行为）

按顺序取第一个**真实存在**的目录，所以开发环境的行为完全不变。
"""
import os

# 本文件在 <根目录>/py32/ 下
_HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(_HERE)                 # 产品根目录

_DLL_CANDIDATES = (
    os.environ.get('SPECTRO_DLL_DIR', ''),
    os.path.join(BASE, 'dll'),
    os.path.join(BASE, 'LAB_work', 'LAB', '2011andorSR430积分'),
)


def dll_dir():
    """返回第一个存在的 DLL 目录；都不存在时返回最后一个候选（让报错信息有意义）。"""
    for d in _DLL_CANDIDATES:
        if d and os.path.isdir(d):
            return d
    return _DLL_CANDIDATES[-1]


DLL_DIR = dll_dir()

# 常用子路径（各处保持一致，避免每个文件各拼一遍）
SNAP_DIR = os.path.join(BASE, '现场验证_SR430快照')
LOG_PATH = os.path.join(BASE, '操作日志.md')


def describe():
    """给自检脚本用：打印当前解析出的路径，便于现场核对。"""
    return {
        'BASE': BASE,
        'DLL_DIR': DLL_DIR,
        'DLL_DIR_EXISTS': os.path.isdir(DLL_DIR),
        'SNAP_DIR': SNAP_DIR,
        'LOG_PATH': LOG_PATH,
    }


if __name__ == '__main__':
    for k, v in describe().items():
        print('%-16s %s' % (k, v))
