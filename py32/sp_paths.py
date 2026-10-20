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


# ============================================================
#  数据文件名时间戳 + 防覆盖（★ 2026-10-20 收敛成唯一实现）
#
#  为什么收敛：2026-10-08 在 sp_worker 里修过一次"分钟级时间戳 + open('w')
#  ⇒ 同一分钟连跑两次，第二次静默覆盖第一次"。当时只改了 sp_worker，
#  spectro_console / sp_wavelength_cal 各自还有一份 `%Y%m%d_%H%M` ——
#  "修了一处漏了两处"在同一个仓库里发生了第二次。
#  现在所有写数据文件的地方都用这两个函数。
# ============================================================
def stamp():
    """文件名时间戳，精确到**秒**（`%Y%m%d_%H%M%S`）。

    只到分钟不够：改个参数重扫 / 中止后立刻重来 / "测一次暗本底"点两下，
    都落在同一分钟里，会算出同一个文件名。
    """
    import datetime as _dt
    return _dt.datetime.now().strftime('%Y%m%d_%H%M%S')


def unique_path(path):
    """文件已存在则自动加 `_2` / `_3` … 后缀，**绝不覆盖已有数据**。

    与 `stamp()` 是两道独立防线：秒级时间戳把碰撞概率降到接近 0，
    这个函数保证"万一还是撞了"也不会毁掉先到的那份。
    返回真正可用的路径（调用方必须用返回值，不要再用原 path）。
    """
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists('%s_%d%s' % (root, n, ext)):
        n += 1
    return '%s_%d%s' % (root, n, ext)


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
