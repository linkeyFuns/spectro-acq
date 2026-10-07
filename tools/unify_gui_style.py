# -*- coding: utf-8 -*-
"""把 sp_gui.py 的字体/颜色字面量收口到 sp_style.py（2026-09-23）。

做法：逐处**字符串精确替换**，每类替换都打印命中次数；替换后校验残留必须为 0。
改前自动备份到 _备份/sp_gui_<时间戳>.py，出问题一条命令还原。

只动样式字面量：不改任何 pack/grid 结构、不改控件层级、不改逻辑。
"""
import datetime
import pathlib
import shutil
import sys

ROOT = pathlib.Path(r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24')
GUI = ROOT / 'sp_gui.py'
BAK_DIR = ROOT / '_备份'

# ---- 1) 备份 ----
BAK_DIR.mkdir(exist_ok=True)
ts = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
bak = BAK_DIR / ('sp_gui_%s.py.bak' % ts)
shutil.copy2(GUI, bak)
print('已备份 → %s' % bak.relative_to(ROOT))

s = GUI.read_text(encoding='utf-8')
orig = s

# ---- 2) 删掉本地 C_* 定义，改为从 sp_style 导入 ----
OLD_DEFS = """C_BG = '#f5f5f5'
C_OK = '#1a7f37'
C_BAD = '#c0392b'
C_IDLE = '#6b6b6b'
"""
NEW_IMPORT = """# 样式统一从 sp_style.py 取：字号只有 5 档 + 等宽，颜色全部 C_* 常量。
# 规则与验收见 sp_style.py 头部注释；残留检查用 tools/check_gui_style.py。
from sp_style import (  # noqa: E402
    F_CAPTION, F_BODY, F_EMPH, F_TITLE, F_BIG, F_MONO,
    F_CAPTION_B, F_BODY_B, F_EMPH_B, F_TITLE_B,
    C_BG, C_CARD, C_LINE, C_TEXT, C_TEXT2, C_MUTED, C_SUB, C_IDLE,
    C_OK, C_WARN, C_ERR, C_BAD, C_BAD_DOWN,
    C_PRIMARY, C_PRIMARY_DOWN, C_HOVER, C_DISABLED, C_DANGER_BG,
)
"""
assert s.count(OLD_DEFS) == 1, '本地 C_* 定义块没找到（可能已改过）'
s = s.replace(OLD_DEFS, NEW_IMPORT)

# ---- 3) 字体：裸字号 → 档位常量 ----
FONT_MAP = [
    ("font=('Microsoft YaHei UI', 8)", "font=F_CAPTION"),
    ("font=('Microsoft YaHei UI', 9, 'bold')", "font=F_BODY_B"),
    ("font=('Microsoft YaHei UI', 9)", "font=F_BODY"),
    ("font=('Microsoft YaHei UI', 10, 'bold')", "font=F_EMPH_B"),
    ("font=('Microsoft YaHei UI', 10)", "font=F_EMPH"),
    ("font=('Microsoft YaHei UI', 12, 'bold')", "font=F_TITLE"),
    ("font=('Microsoft YaHei UI', 12)", "font=F_TITLE"),
    ("font=('Consolas', 10)", "font=F_MONO"),
    ("font=('Consolas', 34, 'bold')", "font=F_BIG"),
    ("font=('Consolas', 34)", "font=F_BIG"),
]

# ---- 4) 颜色：字面量 → 常量 ----
COLOR_MAP = [
    ("'#888888'", 'C_SUB'),
    ("'#0d6efd'", 'C_PRIMARY'),
    ("'#0b5ed7'", 'C_PRIMARY_DOWN'),
    ("'#96281b'", 'C_BAD_DOWN'),
    ("'#c0392b'", 'C_BAD'),
    ("'#b00020'", 'C_ERR'),
    ("'#c07a00'", 'C_WARN'),
    ("'#ffe8e8'", 'C_DANGER_BG'),
    ("'#eeeeee'", 'C_DISABLED'),
    ("'#e8e8e8'", 'C_HOVER'),
    ("'#cccccc'", 'C_LINE'),
    ("'white'", 'C_CARD'),
    ("'#222'", 'C_TEXT'),
    ("'#333'", 'C_TEXT2'),
    ("'#666'", 'C_MUTED'),
]

print('\n%-42s %s' % ('替换项', '命中'))
print('-' * 52)
total = 0
for old, new in FONT_MAP + COLOR_MAP:
    n = s.count(old)
    if n:
        s = s.replace(old, new)
        total += n
    print('%-42s %d' % ('%s → %s' % (old, new), n))
print('-' * 52)
print('合计替换 %d 处（原文件 %d 字符 → %d 字符）' % (total, len(orig), len(s)))

GUI.write_text(s, encoding='utf-8')

# ---- 5) 残留校验 ----
bad = []
if 'font=(' in s:
    bad.append('仍残留 %d 处 font=(...)' % s.count('font=('))
import re
left = re.findall(r"'(?:#[0-9A-Fa-f]{3,8}|white|black|gray|grey)'", s)
# 允许 sp_style 之外出现：无
if left:
    bad.append('仍残留颜色字面量：%s' % sorted(set(left)))
for name in ('F_CAPTION', 'F_BODY', 'F_EMPH', 'F_TITLE', 'F_BIG', 'F_MONO',
             'C_BG', 'C_CARD', 'C_SUB', 'C_OK', 'C_BAD', 'C_IDLE', 'C_PRIMARY'):
    if name not in s:
        bad.append('未使用/未导入：%s' % name)

print()
if bad:
    print('✗ 校验未通过：')
    for b in bad:
        print('   -', b)
    print('   （源文件已写入；如需还原：copy "%s" sp_gui.py）' % bak)
    sys.exit(1)
print('✅ 校验通过：sp_gui.py 里已无字体/颜色字面量，样式全部走 sp_style.py')
