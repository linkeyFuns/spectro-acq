# -*- coding: utf-8 -*-
"""扫描完成后自动出图（探测出图解释器 + 调 plot_spectrum.py --latest）。

为什么需要它：
  项目里的采集解释器 py32\\python.exe 是 32 位精简版（为 GPIB/ctypes 调的），
  里面**没有** numpy/matplotlib，所以出图必须换一个"有 numpy 的解释器"。
  原来在 .bat 里用 for /f 反引号去执行带空格路径的探测命令，Windows 批处理
  对"以引号开头的命令"解析会报 "The filename, directory name, or volume label
  syntax is incorrect"，典型又隐蔽的坑。
  改成：本脚本在 Python 层完成"探测 + 出图"，.bat 只调一次，干净利落。

本脚本本身只依赖标准库（os/subprocess/sys），所以即使跑在 py32 解释器下也没问题。
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    sys.path.insert(0, HERE)
    from find_plot_python import find

    plot_exe = find()
    if not plot_exe:
        print('[warn] no Python with numpy/matplotlib found - skipping plot.')
        print('        Data CSV is still saved; plot it later with:')
        print('        tools\\plot_spectrum.py --latest')
        return 0

    plot_script = os.path.join(HERE, 'plot_spectrum.py')
    r = subprocess.run([plot_exe, plot_script, '--latest'])
    return r.returncode


if __name__ == '__main__':
    sys.exit(main())
