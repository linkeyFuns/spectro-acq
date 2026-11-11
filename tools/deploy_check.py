# -*- coding: utf-8 -*-
"""部署后自检：验证装好的包能真的 import、版本号能读到。

用法（在安装目录里，任选其一）：
    runtime64\\python.exe tools\\deploy_check.py    # 64 位侧，界面用
    py32\\python.exe     tools\\deploy_check.py      # 32 位侧，常驻服务用

结果同时打印到屏幕并写 `<安装目录>\\_deploy_check_result.txt`，
方便远程（SMB）读回来核对，不必看那台机器的屏幕。

★ 不碰仪器：只 import 纯模块，绝不调用 do_connect —— 可以在没接仪器、
  甚至高压没开的时候安全运行。

★ 为什么需要它：开发机上多出一些文件（VERSION、标定表、基线），
  "本地全绿、装机就废"的事故已经发生过（rc14：打包漏 VERSION ⇒ 现场 ver=?）。
  它检查的就是"装完之后文件到底在不在、读不读得到"。
"""
import io
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
# 允许放在 <安装目录>\tools\ 下，也允许直接放在安装目录（早期 _deploy_check.py 那样）
BASE = os.path.dirname(_HERE) if os.path.basename(_HERE) == 'tools' else _HERE

sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, 'py32'))

out = []
out.append('BASE = %s' % BASE)
out.append('python = %s (%d 位)' % (sys.version.split()[0],
                                    64 if sys.maxsize > 2 ** 32 else 32))

# ---- 1) 版本号（数据头 ver= 与界面版本号都靠它）----
try:
    import sp_paths
    out.append('version_text() = %r' % sp_paths.version_text())
except Exception as e:                                   # noqa: BLE001
    out.append('sp_paths FAIL: %r' % (e,))

# ---- 2) 纯模块能否 import（不加载 GPIB/SDK、不连仪器）----
for m in ('sp_optics', 'sp_curve', 'sp_style', 'sp_uistate',
          'wl_cal', 'sp_peaks', 'sp_config', 'sp_stats'):
    try:
        __import__(m)
        out.append('  import %-12s OK' % m)
    except Exception as e:                               # noqa: BLE001
        out.append('  import %-12s FAIL: %r' % (m, e))

# ---- 3) 关键文件（按 (子目录, 文件名) 明确指定，不做模糊回退）----
out.append('--- 关键文件 ---')
CHECKS = (
    ('', 'VERSION'),
    ('', 'sp_gui.py'),
    ('', 'START_GUI.bat'),
    ('', 'START_SERVICE.bat'),
    ('py32', 'sp_worker.py'),
    ('py32', 'sp_peaks.py'),
    ('py32', 'sp_paths.py'),
    ('py32', 'spectro_daemon.py'),
    ('py32', 'python.exe'),
    ('runtime64', 'python.exe'),
)
for sub, name in CHECKS:
    p = os.path.join(BASE, sub, name) if sub else os.path.join(BASE, name)
    out.append('  %-22s %s' % ((sub + '/' if sub else '') + name,
                               'OK' if os.path.exists(p) else 'MISSING'))

# ---- 4) 现场数据（包里没有，靠部署时从旧目录迁回）----
out.append('--- 现场数据 ---')
for name in (u'光学条件.json', u'操作日志.md'):
    out.append('  %-16s %s' % (name, 'OK' if os.path.exists(os.path.join(BASE, name))
                               else '不存在'))
for name in (u'日志', u'现场验证_SR430快照'):
    p = os.path.join(BASE, name)
    if os.path.isdir(p):
        n = 0
        for _r, _d, _f in os.walk(p):
            n += len(_f)
        out.append('  %-16s OK（%d 个文件）' % (name, n))
    else:
        out.append('  %-16s 不存在' % name)

# ---- 5) 标定与基线：没有不会崩，但测出来的波长是"未标定" ----
out.append('--- 标定/基线 ---')
for name in (u'波长标定.json', u'暗本底基线.json', u'暗本底扫描基线.csv'):
    p = os.path.join(BASE, name)
    out.append('  %-20s %s' % (name, 'OK' if os.path.exists(p)
                               else '不存在（需在现场补做）'))

txt = '\n'.join(out)
try:
    with io.open(os.path.join(BASE, '_deploy_check_result.txt'), 'w',
                 encoding='utf-8') as f:
        f.write(txt + '\n')
except OSError:
    pass
print(txt)
