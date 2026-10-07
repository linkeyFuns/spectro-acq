# -*- coding: utf-8 -*-
"""出图解释器定位器：找出本机能跑 matplotlib 的 Python。

为什么要它：项目里的 py32\\python.exe 是 32 位精简版（专为 GPIB/ctypes 调的），
里面**没有** numpy/matplotlib；而采集与出图是两件事，不该互相绑死。
所以出图用一个"有 numpy 的解释器"，由本脚本按优先级探测。

用法（供 .bat 调用）：
    python tools\\find_plot_python.py
输出：能用的解释器绝对路径（找不到则返回空并 exit 1）
"""
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CANDIDATES = [
    # 1) 环境变量显式指定（最优先）
    os.environ.get('PLOT_PYTHON'),
    # 2) WorkBuddy 隔离环境（本机实测有 numpy + matplotlib）
    r'C:\Users\15418\.workbuddy\binaries\python\envs\default\Scripts\python.exe',
    # 3) 项目 venv（若以后装了 numpy 也能用）
    os.path.join(BASE, '.venv', 'Scripts', 'python.exe'),
    # 4) 系统 Python（可能装了）
    r'C:\Users\15418\AppData\Local\Programs\Python\Python313\python.exe',
    # 5) 兜底：当前解释器自己
    sys.executable,
]

PROBE = 'import numpy, matplotlib; print("ok")'


def has_deps(exe):
    if not exe or not os.path.exists(exe):
        return False
    try:
        r = subprocess.run([exe, '-c', PROBE], capture_output=True, timeout=60)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find():
    """返回第一个能跑 numpy/matplotlib 的解释器绝对路径；找不到返回 None。"""
    for exe in CANDIDATES:
        if has_deps(exe):
            return exe
    return None


def main():
    p = find()
    if p:
        print(p)
        return 0
    print('', end='')
    return 1


if __name__ == '__main__':
    sys.exit(main())
