# -*- coding: utf-8 -*-
r"""界面样式唯一来源（64 位 UI 层用；32 位后端不需要）。

**为什么要这个文件**：改造前样式是散着写的 —— `sp_gui.py` 里有 41 处硬编码 `font=(...)`
（字号 8/9/10/12/34 混用）和 24 处颜色字面量（'#888888'、'white'…）。
同一类元素（说明文字 / 按钮 / 卡片标题）在不同地方写法不一样，界面看着就"不齐"。

**规则（就两条）**：
  1. 字号只允许下面 5 档 + 1 个等宽字体，新代码**不许再写裸字号**；
  2. 颜色只允许用 `C_*` 常量，不许再写字面量。
  验收用 `tools/check_gui_style.py`（会统计 sp_gui.py 里残留的 font=( 与颜色字面量，必须为 0）。

字体约定：
    F_CAPTION 8    说明 / 单位 / 次要小字
    F_BODY    9    正文 / 按钮 / 输入框（界面主力字号）
    F_EMPH    10   小标题 / 次级读数
    F_TITLE   12   卡片主标题 / 顶部状态
    F_READING 20   主读数（cps 数字）—— 比正文大一档，但不占整行高度
    F_MONO         日志 / 表格（等宽）
每个档位都配一个 `_B` 粗体变体。
"""
UI_FONT = 'Microsoft YaHei UI'
MONO_FONT = 'Consolas'


def _f(size, bold=False):
    return (UI_FONT, size, 'bold') if bold else (UI_FONT, size)


# ---- 字体：只有这 5 档 + 1 个等宽 ----
F_CAPTION = _f(8)
F_BODY = _f(9)
F_EMPH = _f(10)
F_TITLE = _f(12)
# 主读数：2026-09-23 由 34 收到 20 —— 34px 一个人占一整行，太费垂直空间
F_READING = _f(20)

F_CAPTION_B = _f(8, True)
F_BODY_B = _f(9, True)
F_EMPH_B = _f(10, True)
F_TITLE_B = _f(12, True)
F_READING_B = _f(20, True)

F_MONO = (MONO_FONT, 10)

# ★★ 2026-10-20（审查第 22 条）：**允许的字号的唯一来源**。
#   以前 check_gui_style.py 与 gui_smoke_test.py 各抄一份 {8,9,10,12,20}，
#   sp_style 加档位时两份不会跟着变（要么漏放行、要么误报）。
#   现在两个守卫都 import 这个集合；这里由上面 5 个常量推导，天然不会不一致。
FONT_SIZES = tuple(sorted({F_CAPTION[1], F_BODY[1], F_EMPH[1], F_TITLE[1],
                           F_READING[1]}))

# ---- 控件的字号档（★ 2026-10-09：按"角色"分两档，不按页面分）----
#   为什么单列成常量：改造前 42 个按钮 / 复选框 / 单选钮在 F_CAPTION(8) /
#   F_BODY(9) / F_EMPH(10) 三档之间乱跳 —— 同一个「导出」，在扫描页是 9、
#   在日志页却是 8；同一个「打开目录」，在扫描页是 9、在诊断页却是 10。
#   单看一页都"合理"，放一起就明显不齐。
#
#   规矩（三条）：
#     1. 按钮只有这两档，**不许再出现 F_CAPTION 或裸字号**；
#     2. **同一行里的按钮必须同档** —— 以该行最强动作为准
#        （例：服务条里有「停止服务」，整条就都走主操作档，不然看着参差）；
#     3. 复选框 / 单选钮一律 F_BTN —— 它们是"选项"，不是"动作"。
#   例外：顶层**分组切换条**（导航，不是动作）用 F_BODY_B 粗体。
#   验收：tools/gui_smoke_test.py 第 8 节逐行核对（同容器内字号必须一致）。
F_BTN_PRIMARY = F_EMPH    # 主操作：启停长任务 / 写关键仪器状态 / 破坏性动作
F_BTN = F_BODY            # 次级：工具类（导出 / 清空 / 打开目录 / 读取 / 登记）

# ---- 图标字号（★ 2026-11-30）----
# 为什么是 10 而不是单独加一档 11：gui_smoke_test 第 2 节遍历所有控件字体，
#   要求字号落在 FONT_SIZES 内。为一组图标加档位，要同步改守卫与"只有 5 档"
#   的口径，不值当。10 比阶段名（F_BODY 9pt）大一档，视觉重量刚好对齐；
#   12 会顶满阶段行高（行高约 20 px，图标 12pt≈16 px 再加大就压到行距）。
# ★ 2026-11-30 实测（gui_smoke_test 2b 节，最宽一行「⑥ 维护与说明」）：
#   10 pt → 141/160 px（88%）；12 pt → 147/160 px（92%，触发"接近上限"警告）。
#   12 pt 确实更清楚，但只剩 13 px 余量，换个 Windows 版本字宽略有差异就会
#   把状态灯挤出列外。⇒ 取 10，宁可图标略小，也不让布局踩线。
# 图标字体族名不在这里写死 —— 由 sp_icons.FAMILY 提供（单一来源）。
F_ICON_SIZE = 10

# ---- 颜色（★ rc53：三类颜色 + 3 级中性灰）----
# 参考"做界面只需要三类颜色"：
#   ① 中性灰撑绝大部分 —— 只保留 **3 级**：
#        深（文字）/ 中（说明、次级）/ 浅（边框、悬停、禁用底）
#   ② 强调色只给最重要的动作（主按钮 / 当前阶段 / 选中态）—— 原来的品牌蓝
#   ③ 语义色只表达状态（成功 / 提醒 / 错误）—— 浅底 + 深字，正文 ≥4.5:1
# 另设 C_DATA：曲线 / 扫描日志的"数据色"（深蓝），只表示数据，不表示可点击。
#   主操作蓝和曲线蓝同色系但深浅不同：按钮是亮蓝、曲线是深蓝。
GRAY_DARK = '#1f2937'     # 深：主文字 / 标题 / 读数
GRAY_MID = '#6b7280'      # 中：说明 / 次级 / 派生 / 空闲 / 禁用文字
GRAY_LIGHT = '#e5e7eb'    # 浅：边框 / 分隔 / 悬停 / 禁用底

C_BG = '#ffffff'          # 页面底（白；分区靠浅灰边框分层）
C_CARD = '#ffffff'        # 卡片底
C_LINE = GRAY_LIGHT       # 分隔线 / 细边框
C_TEXT = GRAY_DARK        # 主文字 / 标题 / 正文
C_TEXT2 = GRAY_MID        # 次一级文字
C_MUTED = GRAY_MID        # 再次一级（派生结果）
C_SUB = GRAY_MID          # 说明 / 单位 / 灰注释（WCAG AA ≥4.5）
C_IDLE = GRAY_MID         # 状态"未知 / 空闲"
C_OK = '#067647'          # 正常 / 通过（深绿）
C_WARN = '#b54708'        # 提醒（深橙，AA）
C_ERR = '#b42318'         # 错误文字（深红）
C_BAD = '#b42318'         # 报警 / 危险按钮
C_BAD_DOWN = '#912018'    # 危险按钮按下态
C_PRIMARY = '#0d6efd'     # 强调色 = 品牌蓝（主按钮 / 当前阶段）
C_PRIMARY_DOWN = '#0b5ed7'  # 强调色按下态
C_ON_PRIMARY = '#ffffff'  # 强调色底上的文字
C_ON_PRIMARY_DISABLED = '#000000'  # 蓝底禁用字（黑字 4.6:1，比白字更像"不可用"）
C_HOVER = GRAY_LIGHT      # 普通按钮悬停
C_DISABLED = GRAY_LIGHT   # 只读输入框底
C_DANGER_BG = '#fef3f2'   # 危险操作按钮底（浅红）
C_HL = '#fff3a8'          # 搜索命中高亮底（淡黄，压在文字下方仍可读）
C_DATA = '#1d4ed8'        # 数据色：曲线 / 扫描日志（深蓝，不是"可点击"的强调色）

# ---- tooltip（L3 说明层的一种承载方式；★ 2026-11-10）----
# 为什么单列：Tk 没有原生 tooltip，自绘 Toplevel 也必须有统一配色 ——
# 否则每个人写的 tooltip 各配一套底色，深色底灰字那种低对比就会冒出来。
# 口径与卡片一致：白底 + 浅灰边框 + 主文字色（对比度走 check_gui_style 第 ⑧ 节）。
C_TIP_BG = C_CARD
C_TIP_FG = C_TEXT
C_TIP_LINE = GRAY_LIGHT

# ---- 间距 / 边框（同理集中，避免各处 3、4、5、6 乱写）----
PAD_X = 8
PAD_Y = 4
PAD_IN = 6
BORDER = 1
RELIEF = 'solid'

# ============================================================
#  语义样式层（★ 2026-10-08）
#
#  为什么要有这一层：
#    改造前 98 个 Label 里 58 个是 (F_CAPTION + C_SUB) —— **仪器读数、
#    人工登记、规格常数、派生结果、说明文字全用同一副样子**。
#    后果：人必须把文字读完才知道"这个数是测出来的还是我填的、能不能改"，
#    而这恰恰是最不该靠读文字判断的事（填错/看错就是数据事故）。
#
#  规矩（就三条）：
#    1. 界面上每一段文字都属于下面某一类，**同一类必须同一副样子**；
#    2. 新代码一律用 `sem()` / `marked()` 取样式，**不许自己配 字号 + 颜色**；
#    3. 类别由**信息来源与可变性**决定，与它出现在哪一页无关。
#
#  六类怎么分（拿不准时按这条顺序判）：
#    先问"这个数是**谁**给的？"
#      · 仪器给的        → readout（实测）
#      · 人手填的        → reg（登记）
#      · 由上面算出来的  → derived（派生）
#      · 谁也没给、是物理/规格决定的 → const（恒定）
#      · 都不是，是解释给人听的      → note（说明）
#      · 剩下"本次要改的"            → param（可变参数，用输入控件，不是文字）
# ============================================================

# ① 仪器读数：程序从仪器读来的，会跳 ⇒ **等宽**，否则数字一跳宽度就抖
#    大号那档给顶部主读数（cps）—— 同样要等宽，不然每次刷新整行都在左右晃
F_READOUT = F_MONO
F_READOUT_BIG = (MONO_FONT, 20)
C_READOUT = C_TEXT
# ② 人工登记：程序读不到的（手动旋钮、机械拨杆），**可能过时** ⇒ 必须能看到登记时间
F_REG = F_BODY
C_REG = C_TEXT2
# ③ 可变参数：本次可改（写进仪器或影响本次采集）⇒ 用 Entry/Combobox，
#    左边的字段名走 F_BODY + C_TEXT（param 不是"文字样式"，是控件类别）
F_PARAM = F_BODY
C_PARAM = C_TEXT
# ④ 恒定参数：规格 / 物理常数，**改不了** ⇒ 灰小字 + 「规格：」前缀，不放进输入框
F_CONST = F_CAPTION
C_CONST = C_SUB
# ⑤ 派生结果：由上面算出来的（预计耗时、点数、cps…）⇒ 灰小字 + 「→」前缀
F_DERIVED = F_CAPTION
C_DERIVED = C_MUTED
# ⑥ 说明文字：怎么用、有什么后果
F_NOTE = F_CAPTION
C_NOTE = C_SUB

# 文字前缀：让人**不用看颜色**也能分清（色弱 / 黑白打印 / 截图都成立）
P_REG = '登记：'
P_CONST = '规格：'
P_DERIVED = '→ '
P_READOUT = ''
P_NOTE = ''

SEM = {
    'readout':     (F_READOUT,     C_READOUT),
    'readout_big': (F_READOUT_BIG, C_READOUT),   # 顶部主读数（大号，同样等宽）
    'reg':         (F_REG,         C_REG),
    'const':       (F_CONST,       C_CONST),
    'derived':     (F_DERIVED,     C_DERIVED),
    'note':        (F_NOTE,        C_NOTE),
}

_PREFIX = {
    'readout': P_READOUT, 'reg': P_REG, 'const': P_CONST,
    'derived': P_DERIVED, 'note': P_NOTE,
}


def sem(kind):
    """取某一语义类的 (字体, 颜色)。**新代码一律走这里**。

    kind 不在表里就抛错 —— 宁可当场炸，也不要有人自己拼一个"差不多"的样式出来。
    """
    return SEM[kind]


def sem_font(kind):
    """取某一语义类的**字体**（tk 控件要分开传 font / fg，所以给两个入口）。"""
    return sem(kind)[0]


def sem_fg(kind):
    """取某一语义类的**前景色**。"""
    return sem(kind)[1]


def marked(kind, text):
    """给文字加上该类应有的前缀（派生 / 登记 / 规格）。

    ★ 前缀的意义：颜色会随主题、截图、打印失真，前缀不会。
      例：marked('derived', '预计 12 分')  →  '→ 预计 12 分'
    """
    return '%s%s' % (_PREFIX.get(kind, ''), text)
