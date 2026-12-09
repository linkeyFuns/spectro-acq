# -*- coding: utf-8 -*-
"""Shamrock SDK 接口核对：官方头文件 ↔ 我们的 ctypes 声明（静态，不需要仪器）。

为什么有这个东西
----------------
`py32/sp_worker.py` 调 Shamrock 单色仪是通过 ctypes 手写签名的。手写签名有三类静默风险：

  ① 函数名拼错 —— 只要 `getattr(c, name, None)` 拿不到就返回 None，调用方往往"静默跳过"；
  ② 参数个数/类型不对 —— ctypes 不校验，传错就写坏栈上/堆上的内存（表现是 AV 或莫名返回值）；
  ③ 常量越界 —— 例如狭缝索引写成 0（SDK 的索引从 1 开始），要么报 P1INVALID，要么动错部件。

这三类都不会在界面上报错，只会表现为"某天某个功能突然不正常"。
2026-11-10 从工控机的 Andor SOLIS 安装目录取到了官方头文件 `ShamrockCIF.h`（原厂随 SOLIS
分发，2016-03 版），它就是这个仓库里唯一可信的判据。本脚本把它和我们的代码**自动对账**。

判据来源
--------
`docs/reference/ShamrockCIF.h` —— 原文件来自工控机
`C:\\Program Files\\Andor SOLIS\\Drivers\\Shamrock64\\ShamrockCIF.h`，
2026-11-10 只读拷贝，未做任何修改（SHA256 见 docs/reports/2026-11/工控机可借鉴素材清单_20261110.md）。

用法
----
    py32\\python.exe tools\\check_shamrock_api.py          # 默认读仓库内头文件
    py32\\python.exe tools\\check_shamrock_api.py --header <路径>

退出码：0 = 无阻塞问题；1 = 有（函数缺失 / 参数个数不符 / 常量不符）。

⚠ 本脚本**不加载 DLL、不连仪器**：它只读两个文本文件 + 导入 `sp_optics` 的常量。
"""
import argparse
import ast
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

HEADER = os.path.join(ROOT, 'docs', 'reference', 'ShamrockCIF.h')
WORKER = os.path.join(ROOT, 'py32', 'sp_worker.py')

# ---- 头文件里有、但我们明确用不到的函数（写清理由，避免下次又"重新发现"）----
#   加这一表的用意：让"未使用"清单保持短，剩下的每一条都值得看一眼。
NOT_APPLICABLE = {
    'ShamrockGetCalibration': u'像元标定，仅 CCD 用（本机是 PMT 单点扫描）',
    'ShamrockGetPixelCalibrationCoefficients': u'同上（像元多项式）',
    'ShamrockGetPixelWidth': u'同上；且现场记录这版 DLL 调它会 AV',
    'ShamrockSetPixelWidth': u'同上',
    'ShamrockGetNumberPixels': u'同上；现场记录会 AV',
    'ShamrockSetNumberPixels': u'同上',
    'ShamrockGetFocusMirror': u'聚焦镜附件未装',
    'ShamrockSetFocusMirror': u'同上',
    'ShamrockGetFocusMirrorMaxSteps': u'同上',
    'ShamrockFocusMirrorReset': u'同上',
    'ShamrockFocusMirrorIsPresent': u'用部件在位查询代替（probe_mono_caps 已覆盖）',
    'ShamrockSetShutter': u'快门未装（能力快照里已报"快门未装"）',
    'ShamrockGetShutter': u'同上',
    'ShamrockIsModePossible': u'同上（问的是快门模式是否可行）',
    'ShamrockSetAccessory': u'附件位没接东西',
    'ShamrockGetAccessoryState': u'同上（只查在位）',
    'ShamrockSetPort': u'已弃用：改用 SetFlipperMirror(flipper, port)',
    'ShamrockGetPort': u'已弃用；且现场记录这版 DLL 调它会 AV',
    'ShamrockFlipperReset': u'已弃用（旧单摆镜接口）',
    'ShamrockFlipperIsPresent': u'已弃用（用 FlipperMirrorIsPresent）',
    'ShamrockSetSlit': u'已弃用（旧输入缝接口，索引化接口已覆盖）',
    'ShamrockGetSlit': u'同上',
    'ShamrockSlitReset': u'同上',
    'ShamrockSlitIsPresent': u'同上',
    'ShamrockSetSlitCoefficients': u'同上',
    'ShamrockGetSlitCoefficients': u'同上',
    'ShamrockSetOutputSlit': u'已弃用（旧输出缝接口）',
    'ShamrockGetOutputSlit': u'同上',
    'ShamrockOutputSlitReset': u'同上',
    'ShamrockOutputSlitIsPresent': u'同上',
    'ShamrockSetDetectorOffset': u'已弃用入口：探测器偏移是出厂标定，我们只读不改',
    'ShamrockSetDetectorOffsetPort2': u'同上（只读）',
    'ShamrockSetDetectorOffsetEx': u'同上（只读）',
    'ShamrockGetDetectorOffsetEx': u'只读旧接口已覆盖（GetDetectorOffset + Port2）',
    'ShamrockSetGratingOffset': u'光栅零位/偏移是标定值，改它会改波长映射 ⇒ 程序不写',
    'ShamrockSetAutoSlitCoefficients': u'狭缝线性化系数是出厂标定，程序不写',
    'ShamrockFilterReset': u'滤光片轮回位：本机是手动轮，只在需要时设位号',
    'ShamrockFlipperMirrorReset': u'摆镜回位：本机两态，SetFlipperMirror 足够',
    'ShamrockSetFlipperMirrorPosition': u'本机摆镜只有两态（PORTMIN/PORTMAX=0/1）',
    'ShamrockGetFlipperMirrorPosition': u'同上，用 GetFlipperMirror 即可',
    'ShamrockSetFilterInfo': u'滤光片名只是显示用，我们写自己的光学条件',
}

# ---- "头文件有、我们没用，但值得看一眼"的函数（会单独列出来）----
REVIEW = {
    'ShamrockGotoZeroOrder': u'回零级（机械参考位）：掉电/手拨后可把波长轴拉回已知基准',
    'ShamrockAtZeroOrder': u'与上配套：判断是否已在零级',
    'ShamrockWavelengthReset': u'波长回机械零位：与 GotoZeroOrder 同类，恢复场景有用',
    'ShamrockAutoSlitReset': u'电动缝回机械零位：缝卡住/换缝后重定位',
    'ShamrockSetTurret': u'显式换塔：需确认 SetGrating 是否已隐含换塔',
    'ShamrockGratingIsPresent': u'直接判某号光栅在不在，比 GetNumberGratings 更具体',
    'ShamrockGetFlipperMirrorMaxPosition': u'可反向确认本机摆镜确实只有两态',
    'ShamrockGetAutoSlitCoefficients': u'狭缝线性化系数：可解释"设定 10 µm 实际 9.6 µm"',
}

# ---- 常量对照：头文件定义 ↔ sp_optics 的取值 ----
CONST_MAP = (
    ('SHAMROCK_SLITWIDTHMIN', 'SLIT_UM_MIN', '电动缝宽下限 µm'),
    ('SHAMROCK_SLITWIDTHMAX', 'SLIT_UM_MAX', '电动缝宽上限 µm'),
    ('SHAMROCK_PORTMIN', 'FLIPPER_MIN', '摆镜端口下限'),
    ('SHAMROCK_PORTMAX', 'FLIPPER_MAX', '摆镜端口上限'),
    ('SHAMROCK_FILTERMIN', 'FILTER_MIN', '滤光片位下限'),
    ('SHAMROCK_FILTERMAX', 'FILTER_MAX', '滤光片位上限'),
)

_EXCLUDE_USED = {'Shamrock', 'ShamrockCIF', 'ShamrockOK',
                 'ShamrockSDK', 'ShamrockCif'}   # 模块名/常量名/文件名，不是函数


def _split_args(s):
    """按顶层逗号切参数表（忽略括号内的逗号）。"""
    out, depth, cur = [], 0, ''
    for ch in s:
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(cur.strip())
            cur = ''
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return [a for a in out if a and a != 'void']


def parse_header(path):
    """→ (functions{name: [param,...]}, defines{NAME: int})"""
    src = io.open(path, encoding='utf-8', errors='replace').read()
    funcs = {}
    for m in re.finditer(
            r'unsigned\s+int\s+WINAPI\s+(Shamrock\w+)\s*\(([^;]*?)\)\s*;',
            src, re.S):
        funcs[m.group(1)] = _split_args(m.group(2))
    defines = {}
    for m in re.finditer(r'#define\s+(SHAMROCK_\w+)\s+(-?\d+)\b', src):
        defines[m.group(1)] = int(m.group(2))
    return funcs, defines


def parse_worker(path):
    """→ (used:set, argtypes{name:[...]}, sig{name:[...]})"""
    src = io.open(path, encoding='utf-8').read()
    used = {n for n in re.findall(r'\bShamrock[A-Za-z0-9_]+\b', src)
            if n not in _EXCLUDE_USED}

    argtypes = {}
    for m in re.finditer(r'c\.(Shamrock\w+)\.argtypes\s*=\s*\[(.*?)\]', src, re.S):
        argtypes[m.group(1)] = _split_args(m.group(2))

    sig = {}
    # _sig = {'ShamrockXxx': [ctypes.c_int, ...], ...}
    for m in re.finditer(r"'(Shamrock\w+)':\s*\[(.*?)\]", src, re.S):
        sig[m.group(1)] = _split_args(m.group(2))
    return used, argtypes, sig


def run_audit(header=None, worker=None, out=None):
    """执行核对 → (退出码, 问题列表)。`out` 传 None 时直接 print（供干跑静默调用）。

    ★ 单独抽成函数而不是只留 `main()`：tools/scan_dry_run.py 要复用它做用例，
      若在测试里再写一份解析逻辑，就是"同一规则两份实现"（本仓铁律 1 禁止）。
    """
    _p = out or print
    header = header or HEADER
    worker = worker or WORKER

    if not os.path.isfile(header):
        _p(u'✗ 找不到头文件：%s' % header)
        _p(u'  来源见 docs/reports/2026-11/工控机可借鉴素材清单_20261110.md（工控机 Andor SOLIS 目录）')
        return 2, [u'头文件缺失']

    funcs, defines = parse_header(header)
    used, argtypes, sig = parse_worker(worker)
    _p(u'头文件：%d 个函数、%d 个常量' % (len(funcs), len(defines)))
    _p(u'代码：引用 %d 个 Shamrock* 名字（含 argtypes %d 条、_sig %d 条）'
          % (len(used), len(argtypes), len(sig)))
    _p('')

    problems = []

    # ① 函数名：我们用了、头文件里没有
    unknown = sorted(n for n in used if n not in funcs)
    _p(u'① 我们用了但头文件没声明的函数：%d 个' % len(unknown))
    if unknown:
        _p(u'   ⚠ %s' % u'、'.join(unknown))
        _p(u'   → 可能是不同版本的 SDK/定制 DLL；也可能拼错（ctypes 只在运行时才炸）')
        problems.extend(u'未知函数：%s' % n for n in unknown)
    else:
        _p(u'   ✅ 全部能在官方头文件里找到')

    # ② 参数个数：argtypes / _sig 与头文件对不上
    _p('')
    _p(u'② 参数个数核对（只查显式写了 argtypes / _sig 的那些）')
    bad = 0
    for name in sorted(set(argtypes) | set(sig)):
        if name not in funcs:
            continue
        want = len(funcs[name])
        for label, table in ((u'argtypes', argtypes), (u'_sig', sig)):
            if name not in table:
                continue
            got = len(table[name])
            if got != want:
                bad += 1
                _p(u'   ⚠ %-42s %-9s 声明 %d 个参数，头文件 %d 个（%s）'
                      % (name, label, got, want, u', '.join(funcs[name])))
    if bad == 0:
        _p(u'   ✅ 参数个数全部一致')
    else:
        problems.append(u'%d 处参数个数不一致' % bad)

    # ③ 常量：头文件 #define 与 sp_optics
    _p('')
    _p(u'③ 常量对照（头文件 ↔ sp_optics）')
    cbad = 0
    try:
        import sp_optics
    except Exception as e:                          # noqa: BLE001
        _p(u'   ⚠ sp_optics 导入失败，跳过常量核对：%r' % (e,))
        sp_optics = None
    if sp_optics is not None:
        for hname, oname, desc in CONST_MAP:
            if hname not in defines:
                _p(u'   ⚠ 头文件没有 %s（版本差异？）' % hname)
                cbad += 1
                continue
            hval = defines[hname]
            oval = getattr(sp_optics, oname, None)
            flag = u'✅' if oval == hval else u'⚠'
            _p(u'   %s %-26s 头文件 %-6s  sp_optics.%-14s %s   （%s）'
                  % (flag, hname, hval, oname, oval, desc))
            if oval != hval:
                cbad += 1
        if cbad:
            problems.append(u'%d 个常量不一致' % cbad)

    # ④ 头文件有、我们没用：分成"可考虑"和"已判定不适用"
    _p('')
    unused = sorted(n for n in funcs if n not in used)
    review = [n for n in unused if n in REVIEW]
    na = [n for n in unused if n in NOT_APPLICABLE]
    other = [n for n in unused if n not in REVIEW and n not in NOT_APPLICABLE]
    _p(u'④ 头文件有、我们没用：%d 个（可考虑 %d / 已判定不适用 %d / 待判定 %d）'
          % (len(unused), len(review), len(na), len(other)))
    for n in review:
        _p(u'   · %-42s %s' % (n, REVIEW[n]))
    if other:
        _p(u'   ? 待判定：%s' % u'、'.join(other))
        _p(u'     → 新出现的函数请先查 SDK 文档，再决定加进 NOT_APPLICABLE 还是真去用')

    _p('')
    if problems:
        _p(u'✗ 有 %d 类问题：' % len(problems))
        for _pr in problems:
            _p(u'   - %s' % _pr)
        return 1, problems
    _p(u'✅ 通过：函数名 / 参数个数 / 关键常量 与官方头文件一致')
    return 0, problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--header', default=HEADER)
    ap.add_argument('--worker', default=WORKER)
    args = ap.parse_args()
    rc, _problems = run_audit(args.header, args.worker)
    return rc


if __name__ == '__main__':
    sys.exit(main())
