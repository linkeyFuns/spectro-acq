# -*- coding: utf-8 -*-
"""界面样式一致性检查（静态）：确认 sp_gui.py 里没有裸字体/裸颜色，且用到的常量都有定义。

验收标准（改造前基线：font=( 41 处、颜色字面量 40 处）：
  ① `font=(` 出现 0 次 —— 字体必须走 sp_style 常量
  ② 颜色字面量 0 处（'#RRGGBB' / 'white' 等）
  ③ sp_gui.py 用到的每个 F_*/C_* 名字都在 sp_style.py 里有定义
  ④ sp_style.py 自己的字号只允许 5 档 + 等宽
用法：python tools/check_gui_style.py
"""
import ast
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
GUI = ROOT / 'sp_gui.py'
STYLE = ROOT / 'sp_style.py'

ALLOWED_SIZES = {8, 9, 10, 12, 20}      # F_CAPTION/F_BODY/F_EMPH/F_TITLE/F_READING
HEX = re.compile(r"'#[0-9A-Fa-f]{3,8}'")
NAMED = re.compile(r"'(?:white|black|gray|grey|red|green|blue|yellow)'")

problems = []


def main():
    gui = GUI.read_text(encoding='utf-8')
    sty = STYLE.read_text(encoding='utf-8')

    # ① 裸字体
    n_font = gui.count('font=(')
    print('① sp_gui.py 里 font=(...) 硬编码：%d 处（要求 0）' % n_font)
    if n_font:
        for i, line in enumerate(gui.splitlines(), 1):
            if 'font=(' in line:
                problems.append('  第 %d 行仍有裸字体：%s' % (i, line.strip()[:80]))

    # ② 裸颜色
    cols = HEX.findall(gui) + NAMED.findall(gui)
    print('② sp_gui.py 里颜色字面量：%d 处（要求 0）' % len(cols))
    if cols:
        problems.append('  颜色字面量：%s' % sorted(set(cols)))

    # ③ 用到的 F_/C_ 名字必须有定义
    defined = set()
    for node in ast.walk(ast.parse(sty)):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    defined.add(t.id)
    used = set(re.findall(r'\b(?:F|C)_[A-Z0-9_]+\b', gui))
    missing = sorted(used - defined)
    print('③ sp_gui.py 用了 %d 个样式常量，sp_style 定义了 %d 个；未定义：%s'
          % (len(used), len(defined), missing or '无'))
    if missing:
        problems.append('  未定义常量：%s' % missing)

    # ④ sp_style 字号只允许 5 档
    sizes = sorted({int(m) for m in re.findall(r'_f\((\d+)', sty)})
    print('④ sp_style.py 字号档位：%s（允许 %s）' % (sizes, sorted(ALLOWED_SIZES)))
    extra = [s for s in sizes if s not in ALLOWED_SIZES]
    if extra:
        problems.append('  越档字号：%s' % extra)

    print()
    if problems:
        print('✗ 未通过：')
        for p in problems:
            print(p)
        return 1
    print('✅ 全部通过：字体/颜色已全部收口到 sp_style.py')
    return 0


if __name__ == '__main__':
    sys.exit(main())
