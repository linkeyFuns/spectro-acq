# -*- coding: utf-8 -*-
"""临时关闭/恢复 wlcal 的标定自动回写（滤光片扫描期间用）。

do_wlcal 只要峰不在扫描边界就回写 Δ，**不判信噪比**。滤光片扫描必然遇到
挡 UV 的位：那里的峰是噪声，Δ 会被写成随机值，污染 波长标定.json。
所以诊断扫描前 off、跑完 on。

用法：py32\\python.exe tools\\wlcal_autoupdate.py off|on|show
"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import sp_optics  # noqa: E402

WLCAL_FILE = os.path.join(ROOT, '波长标定.json')


def load_raw():
    """直接读原文件；读坏就抛错，绝不回退默认表再写回去。"""
    try:
        with io.open(WLCAL_FILE, encoding='utf-8') as f:
            d = json.load(f)
    except IOError:
        return {}
    if not isinstance(d, dict):
        raise ValueError('波长标定.json 顶层不是 JSON 对象')
    return d


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ('on', 'off', 'show'):
        print('用法: wlcal_autoupdate.py on|off|show')
        return 2
    d = load_raw()
    if sys.argv[1] == 'show':
        print('auto_update = %s' % d.get('auto_update', True))
        return 0
    want = (sys.argv[1] == 'on')
    d['auto_update'] = want
    sp_optics.atomic_write_text(
        WLCAL_FILE, json.dumps(d, ensure_ascii=False, indent=1))
    print('auto_update -> %s' % want)
    return 0


if __name__ == '__main__':
    sys.exit(main())
