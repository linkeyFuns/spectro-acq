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

# ---- 颜色 ----
C_BG = '#f5f5f5'          # 窗口底色
C_CARD = 'white'          # 卡片底色
C_LINE = '#cccccc'        # 分隔线 / 细边框
C_TEXT = '#222222'        # 主文字
C_TEXT2 = '#333333'       # 次一级文字
C_MUTED = '#666666'       # 再次一级
C_SUB = '#888888'         # 说明 / 单位 / 灰注释
C_IDLE = '#6b6b6b'        # 状态"未知 / 空闲"
C_OK = '#1a7f37'          # 正常 / 通过
C_WARN = '#c07a00'        # 提醒（未应用等）
C_ERR = '#b00020'         # 错误文字
C_BAD = '#c0392b'         # 报警 / 危险按钮
C_BAD_DOWN = '#96281b'    # 危险按钮按下态
C_PRIMARY = '#0d6efd'     # 主按钮
C_PRIMARY_DOWN = '#0b5ed7'  # 主按钮按下态
C_ON_PRIMARY = '#ffffff'  # 主色底上的文字（分组按钮选中态 / 主按钮字）
C_HOVER = '#e8e8e8'       # 普通按钮悬停
C_DISABLED = '#eeeeee'    # 只读输入框底
C_DANGER_BG = '#ffe8e8'   # 危险操作按钮底
C_HL = '#fff3a8'          # 搜索命中高亮底（淡黄，压在文字下方仍可读）

# ---- 间距 / 边框（同理集中，避免各处 3、4、5、6 乱写）----
PAD_X = 8
PAD_Y = 4
PAD_IN = 6
BORDER = 1
RELIEF = 'solid'
