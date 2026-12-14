# -*- coding: utf-8 -*-
"""核对「发布包里的源码」是不是「当前源码」——只读，不动任何文件。

为什么要有这个脚本
------------------
2026-09-29 打的发布包，到 10-07 还在被当成最新版 —— 期间开发版
多了 13 个方法、删掉了早已判定错误的"出口狭缝小格数×10 µm"换算，
而包里那份**还在对外显示错误的物理量**。"包里装的是哪份源码"
这件事当时没有任何凭据，所以漂移是隐形的。

tools/build_dist.py 现在会把每个源码文件的 SHA256 写进包里的
MANIFEST.sha256。本脚本反向核对，输出三类差异：
  · 内容不一致  包里的文件和源码对不上（包里是旧版 / 包被手改过）
  · 只在包里    清单列了、源码里找不到
  · 漏进包      源码里该进的没进（只核对已知的顶层运行时脚本）

两种运行位置，自动识别
----------------------
① 开发机（项目根目录）—— 比「包 vs 开发版源码」：
       py32\\python.exe tools\\check_dist_drift.py
② 现场机（发布包内）—— 比「包 vs 自己的清单」，用来抓"有人手改了包里的 .py
   却没重新打包"这种现场事故：
       py32\\python.exe tools\\check_dist_drift.py

退出码：0 = 一致；1 = 有漂移。可以挂进 SELFTEST.bat 或打包前的闸门。
"""
import hashlib
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                       # 本脚本所在目录的上一级

# 开发布局：根/发布包/SpectroConsole ；包布局：根 本身就是包
if os.path.isfile(os.path.join(ROOT, 'MANIFEST.sha256')):
    MODE = 'self'
    PKG = ROOT
    DEV = None
else:
    MODE = 'dev'
    PKG = os.path.join(ROOT, u'发布包', 'SpectroConsole')
    DEV = ROOT

# 顶层运行时脚本：它们必须出现在清单里，缺一个就是打包漏了
# ★ 2026-10-20（审查第 22 条）：不再手写三份 —— 直接取 build_dist 的拷贝清单。
#   原来这里只列 3 个，sp_config.py / sp_log.py / wl_cal.py 都不在检查范围内；
#   而这三个是 2026-10-19 之后才进根目录的运行时模块（漏拷 = 发布包起不来）。
# ⚠ 导入必须放在**函数里**：check_manifest 会扫模块级 import 闭包，
#   顶层 `from build_dist import ...` 会被它当成"漏拷 build_dist"——
#   而 build_dist 是**构建期**脚本，本来就不该进发布包清单。
def _top_runtime():
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from build_dist import ROOT_PY                    # noqa: E402
        return tuple(ROOT_PY)
    except Exception:                                     # noqa: BLE001
        # 在发布包里跑（没有 build_dist）时退回原来的三项
        return ('sp_gui.py', 'sp_style.py', 'sp_optics.py')


TOP_RUNTIME = _top_runtime()


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            chunk = f.read(1 << 16)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def src_of_dev(rel):
    """包内相对路径 → 开发版源文件路径（包内只有 根/py32\\/tools\\ 三种布局）。"""
    rel = rel.replace('\\', '/')
    if rel.startswith('py32/') or rel.startswith('tools/'):
        return os.path.join(DEV, *rel.split('/'))
    return os.path.join(DEV, os.path.basename(rel))


def pkg_path(rel):
    """包内相对路径 → 包里的实际文件路径。"""
    return os.path.join(PKG, *rel.replace('\\', '/').split('/'))


def read_manifest(path):
    listed = {}
    with io.open(path, encoding='utf-8') as f:
        for line in f:
            line = line.rstrip('\r\n')
            if not line.strip():
                continue
            parts = line.split(None, 1)
            if len(parts) == 2:
                listed[parts[1].strip()] = parts[0].strip().lower()
    return listed


def read_build_info(path):
    ver = commit = u'?'
    if os.path.isfile(path):
        with io.open(path, encoding='utf-8') as f:
            for line in f:
                if line.startswith(u'版本号'):
                    ver = line.split(u':', 1)[1].strip()
                elif line.startswith(u'git 提交'):
                    commit = line.split(u':', 1)[1].strip()
    return ver, commit


def check_slot_um():
    """顺带盯一个具体错误：出口手动狭缝的 µm 换算。

    出口手动狭缝无电机/编码器，程序读不到真实缝宽 ⇒ 界面禁止显示 µm 换算
    （SLOT_UM 已废弃）。这条一出现就是硬错误，单独吼一声。
    """
    hits = []
    targets = [os.path.join(PKG, 'sp_gui.py'),
               os.path.join(PKG, 'py32', 'sp_worker.py')]
    if MODE == 'dev':
        targets = [os.path.join(DEV, 'sp_gui.py'),
                   os.path.join(DEV, 'py32', 'sp_worker.py')]
    for p in targets:
        if not os.path.isfile(p):
            continue
        with io.open(p, encoding='utf-8', errors='replace') as f:
            for i, line in enumerate(f, 1):
                if 'SLOT_UM' in line and not line.lstrip().startswith('#'):
                    hits.append(u'%s:%d  %s'
                                % (os.path.relpath(p, ROOT), i, line.strip()))
    return hits


def main():
    print(u'=' * 62)
    if MODE == 'dev':
        print(u' 发布包 vs 开发版 漂移核对')
    else:
        print(u' 发布包 自校验（包内文件 vs 自己的构建清单）')
    print(u'=' * 62)

    man = os.path.join(PKG, 'MANIFEST.sha256')
    if not os.path.isfile(man):
        if MODE == 'dev':
            print(u'[FAIL] 没有发布包：%s' % PKG)
            print(u'       先跑  tools\\build_dist.py')
        else:
            print(u'[FAIL] 包里没有 MANIFEST.sha256 —— 这是 2026-10-08 之前打的旧包，')
            print(u'       无法核对。在开发机重新打包：tools\\build_dist.py')
        return 1

    listed = read_manifest(man)
    # ★ 2026-10-24（P1）：二进制清单（python.exe / *.pyd / *.dll）。
    #   它们没有开发版对照，只能查"包内文件是否与构建时一致"—— 防的是
    #   发布后被人替换 DLL/pyd 而无人察觉。
    _bin_man = os.path.join(PKG, 'BINARY_MANIFEST.sha256')
    bin_listed = read_manifest(_bin_man) if os.path.isfile(_bin_man) else {}
    # ★ 2026-12-14（审查 P0-06）：资产清单（VERSION / 启动脚本 / 字体）
    _asset_man = os.path.join(PKG, 'ASSET_MANIFEST.sha256')
    asset_listed = read_manifest(_asset_man) if os.path.isfile(_asset_man) else {}
    ver, commit = read_build_info(os.path.join(PKG, 'BUILD_INFO.txt'))
    print(u'  版本     : %s   （git %s）' % (ver, commit))
    if not listed:
        # ★ 2026-12-14（审查 P0-06）：空清单 = 什么都不校验却"全绿"，
        #   这是最危险的假通过。宁可拦住。
        print(u'[FAIL] MANIFEST.sha256 是空清单 —— 没有任何源码被校验，')
        print(u'       这种"全绿"没有意义。回开发机重新打包。')
        return 1
    print(u'  清单源码 : %d 个 .py' % len(listed))
    print(u'  清单二进制: %d 个 .exe/.dll/.pyd/.zip%s'
          % (len(bin_listed), u'' if bin_listed else u'（★ 缺清单，无法核对）'))
    print(u'  清单资产 : %d 个 VERSION/.bat/字体%s'
          % (len(asset_listed), u'' if asset_listed else u'（★ 缺清单，旧包）'))
    print(u'  比对基准 : %s' % (u'包内文件 + 开发版源码' if MODE == 'dev'
                                else u'包内文件自身'))
    print()

    # ---- ① 包内文件 vs 清单：抓「包被手改 / 打进去的就是旧版」----
    pkg_changed, pkg_missing = [], []
    for rel, expect in listed.items():
        p = pkg_path(rel)
        if not os.path.isfile(p):
            pkg_missing.append(rel)
        elif sha256(p) != expect.lower():
            pkg_changed.append(rel)

    # ---- ①b 包内二进制 vs 二进制清单 ----
    bin_changed, bin_missing = [], []
    for rel, expect in bin_listed.items():
        p = pkg_path(rel)
        if not os.path.isfile(p):
            bin_missing.append(rel)
        elif sha256(p) != expect.lower():
            bin_changed.append(rel)

    # ---- ② 开发版源码 vs 清单：抓「源码改了但没重新打包」----
    src_changed, src_missing = [], []
    if MODE == 'dev':
        for rel, expect in listed.items():
            p = src_of_dev(rel)
            if not os.path.isfile(p):
                src_missing.append(rel)
            elif sha256(p) != expect.lower():
                src_changed.append(rel)

    # ---- ①c 双向集合：包内 .py 必须在清单里（多出来的也是问题）----
    #   ★ 2026-12-14（审查 P0-06）：原来只从清单往包内查 —— 包里多一个
    #   没人登记的 .py（手工塞的、旧版残留的）永远不会被发现，而它照样会被
    #   解释器加载。这里做一次真正的集合比较。
    pkg_py = set()
    for _root, _dirs, _files in os.walk(PKG):
        for _fn in _files:
            if not _fn.endswith('.py'):
                continue
            _full = os.path.join(_root, _fn)
            pkg_py.add(os.path.relpath(_full, PKG).replace('\\', '/'))
    pkg_unlisted = sorted(pkg_py - set(listed))
    src_unlisted = [] if MODE == 'dev' else []

    # ---- ①d 资产清单核对（VERSION / .bat / 字体）----
    asset_changed, asset_missing = [], []
    for rel, expect in asset_listed.items():
        p = pkg_path(rel)
        if not os.path.isfile(p):
            asset_missing.append(rel)
        elif sha256(p) != expect:
            asset_changed.append(rel)

    # ---- ③ 应进包的顶层脚本漏了 ----
    leaked = []
    if MODE == 'dev':
        for name in TOP_RUNTIME:
            p = os.path.join(DEV, name)
            if os.path.isfile(p) and name not in listed:
                leaked.append(name)

    bad = (len(pkg_changed) + len(pkg_missing) + len(src_changed)
           + len(src_missing) + len(leaked)
           + len(bin_changed) + len(bin_missing) + (0 if bin_listed else 1)
           + len(pkg_unlisted) + len(asset_changed) + len(asset_missing)
           + (0 if asset_listed else 1))

    if pkg_changed:
        print(u'✗ 包内文件与构建清单不符（%d 个）—— 包被手改过，或打进去的就是旧版：'
              % len(pkg_changed))
        for r in sorted(pkg_changed):
            print(u'    %s' % r)
        print()

    if pkg_unlisted:
        print(u'✗ 包里有、清单里没有的 .py（%d 个）—— 未登记文件照样会被加载：'
              % len(pkg_unlisted))
        for r in pkg_unlisted:
            print(u'    %s' % r)
        print()

    if asset_changed or asset_missing or not asset_listed:
        if not asset_listed:
            print(u'✗ 包里没有 ASSET_MANIFEST.sha256 —— VERSION/.bat/字体是否被改无法核对。')
        for r in asset_missing:
            print(u'✗ 资产清单列了、包里没有：%s' % r)
        for r in asset_changed:
            print(u'✗ 资产被改过（与构建时不一致）：%s' % r)
        if asset_missing or asset_changed:
            print(u'   回开发机重新打包：py32\\python.exe tools\\build_dist.py')
        print()

    if pkg_missing:
        print(u'✗ 清单列了、包里却没有（%d 个）：' % len(pkg_missing))
        for r in sorted(pkg_missing):
            print(u'    %s' % r)
        print()

    if not bin_listed:
        print(u'✗ 包里没有 BINARY_MANIFEST.sha256 —— DLL/pyd/exe 是否被替换无法核对。')
        print(u'   回开发机重新打包：py32\\python.exe tools\\build_dist.py')
        print()

    if bin_changed:
        print(u'✗ 包内二进制与构建清单不符（%d 个）—— 被替换过，或打进去的就是旧版：'
              % len(bin_changed))
        for r in sorted(bin_changed):
            print(u'    %s' % r)
        print()

    if bin_missing:
        print(u'✗ 二进制清单列了、包里却没有（%d 个）：' % len(bin_missing))
        for r in sorted(bin_missing):
            print(u'    %s' % r)
        print()

    if src_changed:
        print(u'✗ 源码已改、但发布包没重新打（%d 个）—— 包里是旧代码：'
              % len(src_changed))
        for r in sorted(src_changed):
            print(u'    %s' % r)
        print()

    if src_missing:
        print(u'✗ 清单列了、开发版源码里找不到（改名/删除后忘了重打，%d 个）：'
              % len(src_missing))
        for r in sorted(src_missing):
            print(u'    %s' % r)
        print()

    if leaked:
        print(u'✗ 应进包的顶层脚本却没进（%d 个）：' % len(leaked))
        for r in leaked:
            print(u'    %s' % r)
        print()

    slot = check_slot_um()
    if slot:
        bad += len(slot)
        print(u'✗ 已废弃的 µm 换算（SLOT_UM）又出现（%d 处）—— 界面不许显示换算：'
              % len(slot))
        for h in slot:
            print(u'    %s' % h)
        print()

    if bad == 0:
        if MODE == 'dev':
            print(u'✅ 发布包与开发版完全一致（%d 个源码文件 + %d 个二进制逐一核对）'
                  % (len(listed), len(bin_listed)))
            print(u'   版本 %s（git %s）可以直接交付。' % (ver, commit))
        else:
            print(u'✅ 包内 %d 个源码文件 + %d 个二进制与构建清单一致，没有被动过手脚。'
                  % (len(listed), len(bin_listed)))
            print(u'   版本 %s（git %s）。' % (ver, commit))
        return 0

    print(u'-' * 62)
    print(u'❌ 发现 %d 处漂移 —— 这个包**不要**直接交付。' % bad)
    if MODE == 'dev':
        print(u'   重新打包：py32\\python.exe tools\\build_dist.py')
    else:
        print(u'   这个包被改过，或者打的时候就不干净。')
        print(u'   回开发机重新打包：py32\\python.exe tools\\build_dist.py')
    return 1


if __name__ == '__main__':
    sys.exit(main())
