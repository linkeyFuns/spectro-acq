# -*- coding: utf-8 -*-
"""回退演练用的启动器：屏蔽指定顶层模块，再按原样跑 CLI。

用法：python _drill_launch.py "matplotlib,numpy,scipy" -- run 文件 --out 目录
被屏蔽的模块在导入时立即抛 ImportError，等价于"这台机器上没装"。
"""
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
if PLATFORM not in sys.path:
    sys.path.insert(0, PLATFORM)


class Blocker:
    def __init__(self, names):
        self.names = set(names)

    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in self.names:
            raise ImportError('blocked by rollback drill: %s' % fullname)
        return None


def main():
    if len(sys.argv) < 4 or sys.argv[2] != '--':
        print('usage: _drill_launch.py "mod1,mod2" -- <cli args>')
        return 1
    names = [n for n in sys.argv[1].split(',') if n]
    sys.meta_path.insert(0, Blocker(names))
    sys.argv = ['spectra_core.cli'] + sys.argv[3:]
    try:
        runpy.run_module('spectra_core.cli', run_name='__main__')
    except SystemExit as e:
        return int(e.code or 0)
    return 0


if __name__ == '__main__':
    sys.exit(main())
