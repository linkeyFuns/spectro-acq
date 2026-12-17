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

★ 2026-12-16（第三轮审查 P1-20/21/25/26）新增：
   --zip <文件>            先把最终 ZIP 解压到临时目录再验收（CI 上传前用）；
   --no-vendor-dll         扫描**整包**，出现 ShamrockCIF.dll / atshamrock.dll
                           即失败（不再只看 dll\\ 子目录）；
   清单行严格格式校验 + 资产清单**双向**集合核对。

退出码：0 = 一致；1 = 有漂移。可以挂进 SELFTEST.bat 或打包前的闸门。
"""
import argparse
import glob
import hashlib
import io
import os
import re
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                       # 本脚本所在目录的上一级

# 开发布局：根/发布包/SpectroConsole ；包布局：根 本身就是包
def _detect_mode():
    if os.path.isfile(os.path.join(ROOT, 'MANIFEST.sha256')):
        return 'self', ROOT, None
    return 'dev', os.path.join(ROOT, u'发布包', 'SpectroConsole'), ROOT


MODE, PKG, DEV = _detect_mode()

# ★ P1-20：清单行必须恰好是 `<64 位 sha256>␠␠<相对路径>`。
#   旧 read_manifest 对坏行静默跳过 ——  Manifest 里塞一行乱码照样"全绿"。
MANIFEST_LINE_RE = re.compile(r'^([0-9a-fA-F]{64})  (\S.*)$')
# ★ P1-26：公开包边界。这两个 DLL 的许可禁止再分发，出现在**任何**目录都要拦。
VENDOR_DLLS = frozenset(('shamrockcif.dll', 'atshamrock.dll'))
# ★ rc43（P1-05）：二进制清单同样做反向集合（包里多出的 exe/dll/pyd/zip 也报）
BIN_EXT = ('.exe', '.dll', '.pyd', '.zip')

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


def _asset_patterns():
    """资产白名单与打包共用一份（P1-21）；发布包里没有 build_dist 时用副本。"""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from build_dist import ASSET_PATTERNS             # noqa: E402
        return tuple(ASSET_PATTERNS)
    except Exception:                                     # noqa: BLE001
        return ('VERSION', 'README.md', '*.bat',
                u'文档/LICENSE', u'文档/THIRD_PARTY_NOTICES.md', u'文档/CHANGELOG.md',
                u'文档/*.md', u'文档/*.html',
                'assets/icons/*.ttf', 'py32/*.bat', 'py32/*._pth',
                'runtime64/*._pth')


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


def _valid_manifest_rel(rel):
    """相对路径守卫：拒绝绝对路径、反斜杠、`..` 与空段。"""
    if not rel or rel.endswith('/') or '\\' in rel:
        return False
    if rel.startswith('/') or re.match(r'^[A-Za-z]:', rel):
        return False
    return all(seg not in ('', '.', '..') for seg in rel.split('/'))


def read_manifest_checked(path):
    """读清单 → (dict, 问题列表)。坏行**不再静默跳过**（P1-20）。"""
    listed, problems = {}, []
    if not os.path.isfile(path):
        return listed, problems
    with io.open(path, encoding='utf-8') as f:
        for no, raw in enumerate(f, 1):
            line = raw.rstrip('\r\n')
            if not line.strip():
                continue
            m = MANIFEST_LINE_RE.match(line)
            if not m:
                problems.append(u'%s:%d 行格式不合法（要求 64 位 sha256 + 两个空格 + 相对路径）：%s'
                                % (os.path.basename(path), no, line[:80]))
                continue
            dig, rel = m.group(1).lower(), m.group(2).strip()
            if not _valid_manifest_rel(rel):
                problems.append(u'%s:%d 路径不是合法相对路径：%s'
                                % (os.path.basename(path), no, rel[:80]))
                continue
            if rel in listed:
                # ★ rc43（P1-05）：同路径重复（即使哈希相同）也报 —— 清单不是
                #   多重集合，重复行会掩盖生成器/合并脚本的错误。
                problems.append(u'%s:%d 同一路径重复登记（哈希%s）：%s'
                                % (os.path.basename(path), no,
                                   u'相同' if listed[rel] == dig else u'冲突', rel))
                continue
            listed[rel] = dig
    return listed, problems


def read_manifest(path):
    """兼容旧调用方：只要 dict；格式问题请用 read_manifest_checked。"""
    return read_manifest_checked(path)[0]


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


def asset_files(root):
    """按打包白名单扫出的资产相对路径集合（P1-21 反向核对用）。"""
    found = set()
    for pat in _asset_patterns():
        parts = pat.replace('\\', '/').split('/')
        for p in glob.glob(os.path.join(root, *parts)):
            if os.path.isfile(p):
                found.add(os.path.relpath(p, root).replace('\\', '/'))
    return found


def vendor_dll_hits(root):
    """整包找厂商 DLL（P1-26）：子目录不限、大小写不敏感。"""
    hits = []
    for base, _dirs, files in os.walk(root):
        for fn in files:
            if fn.lower() in VENDOR_DLLS:
                hits.append(os.path.relpath(os.path.join(base, fn), root)
                            .replace('\\', '/'))
    return sorted(hits)


def extract_release_zip(path, dest):
    """验收最终 ZIP：坏 ZIP / 路径穿越直接拒；返回解压后的包根目录。"""
    with zipfile.ZipFile(path) as z:
        bad = z.testzip()
        if bad:
            raise ValueError(u'ZIP 内文件 CRC 校验失败：%s' % bad)
        names = z.namelist()
        if not names:
            raise ValueError(u'ZIP 是空的')
        for name in names:
            n = name.replace('\\', '/')
            if (n.startswith('/') or re.match(r'^[A-Za-z]:/', n)
                    or any(seg == '..' for seg in n.split('/'))):
                raise ValueError(u'ZIP 含不安全路径：%s' % name)
        z.extractall(dest)
    items = [x for x in os.listdir(dest) if not x.startswith('.')]
    if (len(items) == 1 and os.path.isdir(os.path.join(dest, items[0]))
            and os.path.isfile(os.path.join(dest, items[0], 'MANIFEST.sha256'))):
        return os.path.join(dest, items[0])
    return dest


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


def _check(no_vendor_dll=False):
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

    listed, man_problems = read_manifest_checked(man)
    # ★ 2026-10-24（P1）：二进制清单（python.exe / *.pyd / *.dll）。
    _bin_man = os.path.join(PKG, 'BINARY_MANIFEST.sha256')
    bin_listed, bin_problems = ({}, [])
    if os.path.isfile(_bin_man):
        bin_listed, bin_problems = read_manifest_checked(_bin_man)
    # ★ 2026-12-14（审查 P0-06）：资产清单（VERSION / 启动脚本 / 字体）
    _asset_man = os.path.join(PKG, 'ASSET_MANIFEST.sha256')
    asset_listed, asset_problems = ({}, [])
    if os.path.isfile(_asset_man):
        asset_listed, asset_problems = read_manifest_checked(_asset_man)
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

    problems = man_problems + bin_problems + asset_problems
    if problems:
        print(u'✗ 清单格式不合法（%d 行）—— 坏行会被旧脚本静默跳过：' % len(problems))
        for p in problems:
            print(u'    %s' % p)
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
    pkg_py = set()
    for _root, _dirs, _files in os.walk(PKG):
        for _fn in _files:
            if not _fn.endswith('.py'):
                continue
            _full = os.path.join(_root, _fn)
            pkg_py.add(os.path.relpath(_full, PKG).replace('\\', '/'))
    pkg_unlisted = sorted(pkg_py - set(listed))

    # ★ rc43（P1-05）：二进制清单反向集合 —— 未登记的 exe/dll/pyd/zip 也报。
    pkg_bin = set()
    for _root, _dirs, _files in os.walk(PKG):
        for _fn in _files:
            if os.path.splitext(_fn)[1].lower() not in BIN_EXT:
                continue
            _full = os.path.join(_root, _fn)
            pkg_bin.add(os.path.relpath(_full, PKG).replace('\\', '/'))
    bin_unlisted = sorted(pkg_bin - set(bin_listed))

    # ---- ①d 资产清单核对（正向哈希 + 反向集合）----
    asset_changed, asset_missing = [], []
    for rel, expect in asset_listed.items():
        p = pkg_path(rel)
        if not os.path.isfile(p):
            asset_missing.append(rel)
        elif sha256(p) != expect:
            asset_changed.append(rel)
    asset_unlisted = sorted(asset_files(PKG) - set(asset_listed))

    # ---- ③ 应进包的顶层脚本漏了 ----
    leaked = []
    if MODE == 'dev':
        for name in TOP_RUNTIME:
            p = os.path.join(DEV, name)
            if os.path.isfile(p) and name not in listed:
                leaked.append(name)

    # ---- ④ P1-26：整包 DLL 边界（CI 传 --no-vendor-dll）----
    dll_hits = vendor_dll_hits(PKG) if no_vendor_dll else []

    bad = (len(problems) + len(pkg_changed) + len(pkg_missing) + len(src_changed)
           + len(src_missing) + len(leaked)
           + len(bin_changed) + len(bin_missing) + len(bin_unlisted)
           + (0 if bin_listed else 1)
           + len(pkg_unlisted) + len(asset_changed) + len(asset_missing)
           + len(asset_unlisted) + (0 if asset_listed else 1)
           + len(dll_hits))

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

    if asset_changed or asset_missing or asset_unlisted or not asset_listed:
        if not asset_listed:
            print(u'✗ 包里没有 ASSET_MANIFEST.sha256 —— VERSION/.bat/字体是否被改无法核对。')
        for r in asset_missing:
            print(u'✗ 资产清单列了、包里没有：%s' % r)
        for r in asset_changed:
            print(u'✗ 资产被改过（与构建时不一致）：%s' % r)
        for r in asset_unlisted:
            print(u'✗ 包里有、资产清单里没有（新增未登记）：%s' % r)
        if asset_missing or asset_changed or asset_unlisted:
            print(u'   回开发机重新打包：py32\\python.exe tools\\build_dist.py')
        print()

    if dll_hits:
        print(u'✗ 公开包内出现厂商 DLL（%d 个）—— Andor 许可禁止再分发：'
              % len(dll_hits))
        for r in dll_hits:
            print(u'    %s' % r)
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
        for r in bin_changed:
            print(u'    %s' % r)
        print()

    if bin_missing:
        print(u'✗ 二进制清单列了、包里却没有（%d 个）：' % len(bin_missing))
        for r in bin_missing:
            print(u'    %s' % r)
        print()

    if bin_unlisted:
        print(u'✗ 包里有、二进制清单里没有（未登记，%d 个）：' % len(bin_unlisted))
        for r in bin_unlisted:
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


def main(argv=None):
    """CLI 入口。--zip 时解压到临时目录后按同一套规则验收。"""
    global MODE, PKG, DEV
    ap = argparse.ArgumentParser(description=u'发布包漂移核对（源码 / 二进制 / 资产）')
    ap.add_argument('--zip', help=u'先验这个 ZIP：解压后核对（CI 上传前用）')
    ap.add_argument('--no-vendor-dll', action='store_true',
                    help=u'整包禁止出现 ShamrockCIF.dll / atshamrock.dll')
    args = ap.parse_args(argv)

    tmp = None
    try:
        if args.zip:
            tmp = tempfile.mkdtemp(prefix='spectro_zip_check_')
            try:
                PKG = extract_release_zip(args.zip, tmp)
            except (OSError, ValueError, zipfile.BadZipFile) as e:
                print(u'[FAIL] ZIP 解压验收失败：%s' % e)
                return 1
            MODE, DEV = 'self', None
        else:
            MODE, PKG, DEV = _detect_mode()
        return _check(no_vendor_dll=args.no_vendor_dll)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
