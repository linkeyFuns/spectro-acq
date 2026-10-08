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

    # ⑤ 语义样式层的使用情况（2026-10-08 新增，**只报事实、不判失败**）
    #    分类与判据见 docs\contract\界面文字与控件风格规范.md。
    #    为什么不算失败项：全量改造是分批推的（一次换 98 个 Label 会让几十条
    #    文本断言同时炸，分不清哪个是"改坏了"）。这里先把"还有多少没归位"
    #    摆出来，改造进度可见即可。
    sem_use = len(re.findall(r"sem(?:_font|_fg)?\('", gui))
    marked_use = len(re.findall(r"marked\('", gui))
    legacy = len(re.findall(r'font=F_CAPTION,\s*\n?\s*[^)]*fg=C_SUB', gui))
    legacy += len(re.findall(r'fg=C_SUB,\s*font=F_CAPTION', gui))
    print('⑤ 语义样式层：sem() %d 处，marked() %d 处；'
          '仍按 (F_CAPTION + C_SUB) 直接配的约 %d 处%s'
          % (sem_use, marked_use, legacy,
             '（分批改造中）' if legacy else '（已全量归位）'))
    if sem_use == 0:
        print('   ⚠ 还没有任何地方走 sem() —— 规范写了没人用等于没写')
    elif not legacy:
        # 2026-10-09：第六批把最后 21 处 legacy 清完，这里是"改完了"的确认。
        # ⚠ 这条不是"以后可以不管"：新加的任何说明文字，只要自己配 F_CAPTION + C_SUB，
        #   这个数立刻从 0 涨回去 —— 涨了就是有人绕过了语义层。
        print('   ✅ 六类文字已全部走 sem()/marked()（新代码也必须走，否则此数会涨回）')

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
