# -*- coding: utf-8 -*-
"""界面样式一致性检查（静态）：确认 sp_gui.py 里没有裸字体/裸颜色，且用到的常量都有定义。

验收标准（改造前基线：font=( 41 处、颜色字面量 40 处）：
  ① `font=(` 出现 0 次 —— 字体必须走 sp_style 常量
  ② 颜色字面量 0 处（'#RRGGBB' / 'white' 等）
  ③ sp_gui.py 用到的每个 F_*/C_* 名字都在 sp_style.py 里有定义
  ④ sp_style.py 自己的字号只允许 5 档 + 等宽
  ⑤ 语义样式层用量（只报事实）
  ⑥ **界面文案里不得出现 Markdown 记号 `**X**`** —— tk / Text / messagebox 都
     不渲染 Markdown，屏幕上会原样显示两颗星号（2026-10-09 修完，加守卫防回潮）。
     只查**字符串字面量**：注释与文档串里的 `**` 是给开发看的，不算。
  ⑦ 按钮 / 复选框 / 单选钮不得挂在 F_CAPTION 档（8pt 太小，看着像注释）；
     动态的"同行必须同档"核对在 tools/gui_smoke_test.py 第 8 节。
  ⑧ **WCAG 对比度**：正文/说明 ≥4.5:1、数据线 ≥3:1（rc53 色彩系统门禁）。
用法：python tools/check_gui_style.py
"""
import ast
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
GUI = ROOT / 'sp_gui.py'
STYLE = ROOT / 'sp_style.py'

# ★ 2026-10-20（审查第 22 条）：允许档位**从 sp_style 导入**，不再抄一份。
#   抄两份的后果：sp_style 加新档位时这里不会跟着变，要么漏放行、要么误报。
sys.path.insert(0, str(ROOT))
import sp_style                                   # noqa: E402
ALLOWED_SIZES = set(sp_style.FONT_SIZES) if hasattr(sp_style, 'FONT_SIZES') \
    else {8, 9, 10, 12, 20}
HEX = re.compile(r"'#[0-9A-Fa-f]{3,8}'")
NAMED = re.compile(r"'(?:white|black|gray|grey|red|green|blue|yellow)'")
MD = re.compile(r'\*\*[^*]+?\*\*')
CTRL = ('Button', 'Checkbutton', 'Radiobutton')

problems = []


def _lum(c):
    """相对亮度（WCAG 2.x）。支持 #RRGGBB 与 white/black。"""
    c = str(c).strip()
    _named = {'white': '#ffffff', 'black': '#000000'}
    c = _named.get(c.lower(), c).lstrip('#')
    if len(c) == 3:
        c = ''.join(ch * 2 for ch in c)
    r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    r, g, b = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
               for v in (r, g, b))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg, bg):
    a, b = _lum(fg), _lum(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def _strings_with_md(path):
    """返回该文件**字符串字面量**里含 Markdown 记号的位置（注释/文档串不计）。"""
    src = path.read_text(encoding='utf-8')
    tree = ast.parse(src)
    doc = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            b = getattr(node, 'body', None)
            if b and isinstance(b[0], ast.Expr) \
                    and isinstance(b[0].value, ast.Constant) \
                    and isinstance(b[0].value.value, str):
                doc.add(id(b[0].value))
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and id(node) not in doc:
            for m in MD.finditer(node.value):
                hits.append((node.lineno, m.group(0)[:40]))
    return hits


def _ctrl_caption_buttons(path):
    """按钮/复选框/单选钮里 font 用了 F_CAPTION（或压根没写 font）的，返回 [(行号, 文本)]。"""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        nm = fn.attr if isinstance(fn, ast.Attribute) else (
            fn.id if isinstance(fn, ast.Name) else '')
        if nm not in CTRL:
            continue
        font = None
        text = ''
        for kw in node.keywords:
            if kw.arg == 'font':
                font = (kw.value.attr if isinstance(kw.value, ast.Attribute)
                        else str(getattr(kw.value, 'value', kw.value)))
            if kw.arg == 'text' and isinstance(kw.value, ast.Constant):
                text = str(kw.value.value)
        if font is None or font == 'F_CAPTION':
            out.append((node.lineno, text[:20] or '<闭包/循环里生成>'))
    return out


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

    # ⑥ 界面文案里不得有 Markdown 记号（2026-10-09 新增）
    #    为什么单列一条：这类"记号"在源码里看着很自然，编辑器还会高亮，
    #    但 tk / Text / messagebox **都不渲染 Markdown** —— 现场看到的是两颗星号。
    #    ★ 2026-10-22 豁免名单：这些文件的字符串是**写给 Markdown 报告**的
    #      （落盘 .md，`**` 就是加粗语法，刻意为之），从不进 tk/Text/
    #      messagebox ⇒ 不算界面文案。新增"写 markdown 报告的脚本"往里登记；
    #      除此之外，一律不许有 `**`。
    MD_REPORT_WRITERS = ('py32/scan_guard.py',)
    ui_files = [GUI]
    for p in sorted(ROOT.glob('*.py')) + sorted((ROOT / 'py32').glob('*.py')):
        if p in ui_files or p == STYLE:
            continue
        if str(p.relative_to(ROOT)).replace('\\', '/') in MD_REPORT_WRITERS:
            continue
        ui_files.append(p)
    md_hits = []
    unparsed = []
    for p in ui_files:
        try:
            for ln, frag in _strings_with_md(p):
                md_hits.append('%s:%d  %s' % (p.relative_to(ROOT), ln, frag))
        except SyntaxError:
            unparsed.append(str(p.relative_to(ROOT)))
    print('⑥ 界面文案里的 Markdown 记号 **：%d 处（要求 0；共扫 %d 个 .py）'
          % (len(md_hits), len(ui_files)))
    if unparsed:
        print('   ⚠ 跳过无法解析的文件（不判失败）：%s' % unparsed)
    if md_hits:
        problems.append('  含 Markdown 记号的文案（tk 不渲染，会显示星号）：')
        problems.extend('    %s' % h for h in md_hits[:12])

    # ⑦ 按钮/复选框/单选钮不得用 F_CAPTION（8pt）；也不能不写 font
    cap_btns = _ctrl_caption_buttons(GUI)
    print('⑦ 按钮/复选框/单选钮挂 F_CAPTION（或没写 font）：%d 处（要求 0）'
          % len(cap_btns))
    if cap_btns:
        problems.append('  控件字号档越界（应走 F_BTN / F_BTN_PRIMARY）：%s'
                        % cap_btns[:8])

    # ⑧ 对比度（rc53）：参考"三类颜色"——正文/说明 ≥4.5:1；图形 ≥3:1
    #    为什么放进样式守卫：颜色值改了却没人量，最容易出现"看着还行、
    #    小字实际只有 3:1"的回潮。这里按 WCAG AA 做客观门禁。
    _pairs = (
        (u'正文 / 页面底', sp_style.C_TEXT, sp_style.C_BG, 4.5),
        (u'正文 / 卡片', sp_style.C_TEXT, sp_style.C_CARD, 4.5),
        (u'次一级 / 页面底', sp_style.C_TEXT2, sp_style.C_BG, 4.5),
        (u'派生文字 / 页面底', sp_style.C_MUTED, sp_style.C_BG, 4.5),
        (u'说明文字 / 页面底', sp_style.C_SUB, sp_style.C_BG, 4.5),
        (u'说明文字 / 卡片', sp_style.C_SUB, sp_style.C_CARD, 4.5),
        (u'空闲文字 / 页面底', sp_style.C_IDLE, sp_style.C_BG, 4.5),
        (u'成功 / 卡片', sp_style.C_OK, sp_style.C_CARD, 4.5),
        (u'提醒 / 卡片', sp_style.C_WARN, sp_style.C_CARD, 4.5),
        (u'错误 / 卡片', sp_style.C_ERR, sp_style.C_CARD, 4.5),
        (u'成功 / 页面底', sp_style.C_OK, sp_style.C_BG, 4.5),
        (u'提醒 / 页面底', sp_style.C_WARN, sp_style.C_BG, 4.5),
        (u'错误 / 页面底', sp_style.C_ERR, sp_style.C_BG, 4.5),
        (u'主按钮文字 / 强调底', sp_style.C_ON_PRIMARY, sp_style.C_PRIMARY, 4.5),
        (u'主按钮按下文字 / 按下底', sp_style.C_ON_PRIMARY,
         sp_style.C_PRIMARY_DOWN, 4.5),
        (u'危险按钮文字 / 危险底', sp_style.C_BAD, sp_style.C_DANGER_BG, 4.5),
        (u'禁用文字 / 禁用底', sp_style.C_SUB, sp_style.C_DISABLED, 3.0),
        (u'主按钮禁用文字 / 强调底', sp_style.C_ON_PRIMARY_DISABLED,
         sp_style.C_PRIMARY, 4.5),
        (u'次级按钮悬停 / 悬停底', sp_style.C_TEXT, sp_style.C_HOVER, 4.5),
        (u'高亮文字 / 高亮底', sp_style.C_TEXT, sp_style.C_HL, 4.5),
        (u'数据线 / 卡片', sp_style.C_DATA, sp_style.C_CARD, 3.0),
        (u'数据线 / 页面底', sp_style.C_DATA, sp_style.C_BG, 3.0),
    )
    _cbad = []
    _cmin_text = 99.0
    _cmin_disabled = 99.0
    for _name, _fg, _bg, _need in _pairs:
        _r = _contrast(_fg, _bg)
        if _need >= 4.5:
            _cmin_text = min(_cmin_text, _r)
        else:
            _cmin_disabled = min(_cmin_disabled, _r)
        if _r + 1e-6 < _need:
            _cbad.append(u'%s：%.2f:1（要求 ≥%.1f）'
                         % (_name, _r, _need))
    print(u'⑧ WCAG 对比度：%d 对（正文/说明 ≥4.5:1，图形 ≥3.0:1）'
          u'｜正文/说明最低 %.2f:1；禁用文字 %.2f:1（豁免线 3.0）'
          % (len(_pairs), _cmin_text, _cmin_disabled))
    if _cbad:
        problems.append(u'  对比度不足：')
        problems.extend(u'    ' + x for x in _cbad)
    else:
        print(u'   ✅ 正文/说明达到 AA；图形/禁用文字达到各自阈值')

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
