# -*- coding: utf-8 -*-
r"""界面图标 —— 唯一来源（Lucide 图标字体子集，ISC 许可）。

**为什么不是 SVG / PNG**
    Tk 8.6 不认 SVG；PNG 是固定像素，本机 125% 缩放（tk scaling 1.3346）下
    与字体尺寸错配，而且每种颜色要单独一套位图。
    图标字体三件事全解决：随字号缩放、颜色跟随 fg、13 个字形只有 5 KB。

**为什么必须在建 Tk 之前 import**
    Tk 的字体族枚举走 GDI，**有缓存**：进程里先建了 Tk 再 AddFontResourceExW，
    `tkinter.font.families()` 看不到新字体，Label 会把私用区字符画成方框。
    sp_gui / gui_smoke_test / 截图工具都是「先 import sp_gui，再 Tk」，符合要求。
    万一顺序反了，`available()` 会再查一次字体族；查不到就整体降级 ——
    宁可不显示图标，也不能让界面上冒豆腐块。

**降级（四种情况同一条路）**
    SP_ICONS=0 / 字体文件缺失 / GDI 加载失败 / 字体族枚举不到
    ⇒ `available()` 为 False，`glyph()` 返回调用方给的 fallback，
      界面回到纯文字。不抛异常、不打红字。

**新增图标怎么做**
    ① 从 lucide-static 的 `font/lucide.css` 查码位（形如 `.icon-plug { content: "\e37f"; }`）；
    ② 加进下面 `_CP` 与对应的映射表；
    ③ 重新跑一次子集化（fontTools）：
         cps = [0xe37f, ...]                       # 所有要用的码位
         opts.drop_tables += ['post', 'GSUB', 'GPOS', 'GDEF', 'kern']
         subset... → assets/icons/lucide-subset.ttf
       漏了第 ③ 步的后果：旧字体里没有该字形，Tk 显示成空白（不报错）。
"""
import os

import sp_style

FAMILY = 'lucide'
FONT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         'assets', 'icons', 'lucide-subset.ttf')

# 私用区码位（lucide-static v1.84.0 / font/lucide.css）
_CP = {
    # 阶段导航
    'plug':           0xe37f,   # ① 仪器模块
    'settings-2':     0xe245,   # ② 工作模式
    'activity':       0xe038,   # ③ 测试
    'scan-line':      0xe258,   # ④ 采集任务
    'download':       0xe0b2,   # ⑤ 导出数据
    'wrench':         0xe1b1,   # ⑥ 维护与说明
    # 状态灯
    'circle-check':   0xe226,   # ok
    'circle-x':       0xe084,   # bad
    'triangle-alert': 0xe193,   # warn
    'circle':         0xe076,   # idle
    'minus':          0xe11c,   # none（不适用）
    # 备用（按钮/提示用，暂未接入）
    'power':          0xe140,
    'info':           0xe0f9,
}

# 阶段键 → 图标名（与 sp_gui.STAGES 的键一一对应；键对不上就是图标缺失，不是崩溃）
STAGE_ICON = {
    'instruments': 'plug',
    'workmode':    'settings-2',
    'health':      'activity',
    'acquire':     'scan-line',
    'export':      'download',
    'maintain':    'wrench',
}

# 阶段灯：按 **kind** 取图标，不是按字符。
# ⚠ 这里踩过一次（2026-11-30 目视对比图抓到）：`_STAGE_LAMP` 里 ok 和 bad
#   **都是 ●**，只靠颜色区分。若按字符映射，红灯会被画成"红色对勾"——
#   一个打勾的图标配上错误色，语义正好反了。必须按 kind 分开：
#   ok=对勾 / bad=叉 / warn=三角 / idle=空心圆 / none=短横。
LAMP_ICON = {
    'ok':   'circle-check',
    'bad':  'circle-x',
    'warn': 'triangle-alert',
    'idle': 'circle',
    'none': 'minus',
}

_ok = None          # None = 还没判定；True/False = 已判定（缓存，别每次枚举字体）


def _load():
    """私有加载字体（进程内可见，退出即释放）。返回是否成功。"""
    if not os.path.isfile(FONT_FILE):
        return False
    try:
        import ctypes
        # FR_PRIVATE = 0x10：只对本进程可见，不污染系统字体目录
        n = ctypes.windll.gdi32.AddFontResourceExW(FONT_FILE, 0x10, 0)
        return bool(n)
    except Exception:                   # noqa: BLE001  非 Windows / ctypes 异常
        return False


# ★★ 必须在**模块导入时**就加载，不能等第一次 available()。
#   踩过的坑（2026-11-30 冒烟测试直接抓到）：惰性加载时，调用点在
#   App._build_stage_rail —— 那时 tk.Tk() 已经建好，Tk 的字体族缓存里没有
#   lucide，于是整体降级；而且因为降级是"静默"的，界面上只是少了图标，
#   不报任何错。做成模块级加载后，只要「先 import sp_gui、再 Tk」就必然生效。
_LOADED = _load()


def available():
    """图标是否可用（结果缓存；首次调用做全部校验）。"""
    global _ok
    if _ok is not None:
        return _ok
    _ok = False
    if os.environ.get('SP_ICONS') == '0':
        return False
    if not _LOADED:
        return False
    # Tk 根已存在时必须确认字体族真的被枚举到 —— 否则 PUA 字符会显示成方框。
    # 这是"建 Tk 顺序反了"的唯一可靠检测点。
    try:
        import tkinter
        if getattr(tkinter, '_default_root', None) is not None:
            import tkinter.font as _tkf
            if FAMILY not in _tkf.families():
                return False
    except Exception:                   # noqa: BLE001  没有 Tk 或枚举失败
        pass
    _ok = True
    return True


def glyph(name, fallback=''):
    """取图标字符。字体不可用时返回 fallback（缺省空串 = 调用方不显示）。"""
    if not available():
        return fallback
    cp = _CP.get(name)
    return chr(cp) if cp else fallback


def stage_char(key, fallback=''):
    """阶段键 → 图标字符。"""
    return glyph(STAGE_ICON.get(key, ''), fallback)


def lamp_char(kind, symbol):
    """阶段灯：kind（ok/bad/warn/idle/none）→ 图标字符。

    字体不可用、或 kind 不在表里时返回 `symbol`（原来的 ●○⚠—），
    调用方与测试都不需要分支。
    """
    name = LAMP_ICON.get(kind)
    if not name:
        return symbol
    return glyph(name, symbol)


def font(size=None):
    """图标字体元组。size 缺省用 sp_style.F_ICON_SIZE。

    ⚠ 字号**必须落在 sp_style.FONT_SIZES 里** —— gui_smoke_test 第 2 节会遍历
      所有控件字体，越档直接判失败。所以这里不给任意 size 的自由。
    """
    return (FAMILY, size if size is not None else sp_style.F_ICON_SIZE)
