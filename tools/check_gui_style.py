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
  ⑨ **说明文字注册表自检**（rc4）：sp_uitext.audit() —— 分层/字数/寿命/模板非法即失败。
  ⑩ **控件行说明长度**：`tk.Label` 里写死的说明文字 >12 个汉字 ⇒ 违规（rc4 起硬失败）。
  ⑪ **长句特征**：说明文字含 `；` / `——` / `请先` / `请到` / 解释性括号 ⇒ 违规
     （单位/格式说明白名单 + `# ui-note-long` 例外除外）。判据见
     docs/contract/界面文字与控件风格规范.md §十三。
  ⑫ **L2 状态唯一性**：同一个父容器里 `self.lbl_*_state` 只能有一个。
  ⑬ **字面量来源**：说明文字应引用 `sp_uitext`，不该再写中文长字面量（只报数）。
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


# ---------------- ⑨–⑬：说明文字分层（rc4）----------------
_CJK_RANGES = ((0x3000, 0x303F), (0x4E00, 0x9FFF), (0xFF00, 0xFFEF))
_CTRL_ROW_MAX = 12          # 控件行里说明文字的字数预算（CJK 计 1）
_UNIT_HEAD = re.compile(r'^[A-Za-z\u00b5%\u03bc]{1,3}\s*[\uff08(]')
# 显式例外（§十三）：`# ui-note-long: 理由` —— 只用在"长不是缺点"的地方
#   （弹窗内的操作须知：没有版面压力，藏进 tooltip 反而看不到）。
#   每条例外都会被统计并打印，避免默默放行。
_EXEMPT = re.compile(r'#\s*ui-note-long')


def _cjk_len(s):
    return sum(1 for ch in s
               if any(a <= ord(ch) <= b for a, b in _CJK_RANGES))


def _parent_src(node):
    """Label 的父容器在源码里长什么样（f1 / r_hz / self._row(...)）。"""
    if not node.args:
        return '<无父容器>'
    try:
        return ast.unparse(node.args[0])[:40]
    except Exception:                            # noqa: BLE001  py<3.9 降级
        return '?'


def _func_of(tree):
    """行号 → 所在函数名的查找表（⑫ 按"函数 + 父容器"分组，避免同名 f2 串页）。"""
    spans = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            spans.append((node.lineno, getattr(node, 'end_lineno', node.lineno),
                          node.name))

    def find(line):
        best = ''
        for a, b, name in spans:
            if a <= line <= b:
                best = name
        return best
    return find


def _label_specs(path):
    """扫 `tk.Label(...)`，返回说明类/状态类标签的事实清单。

    每条：{line, func, parent, attr, text, note}，其中
      note=True 表示 fg 走 `sem_fg('note')` 或 C_SUB/C_MUTED/C_IDLE（即"说明灰"）。
    """
    src = path.read_text(encoding='utf-8')
    tree = ast.parse(src)
    _find_func = _func_of(tree)
    _lines = src.splitlines()
    attr_by_call = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            for t in getattr(node, 'targets', []):
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) \
                        and t.value.id == 'self' and isinstance(node.value, ast.Call):
                    attr_by_call[id(node.value)] = t.attr
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        nm = fn.attr if isinstance(fn, ast.Attribute) else (
            fn.id if isinstance(fn, ast.Name) else '')
        if nm != 'Label':
            continue
        text = ''
        fg = None
        for kw in node.keywords:
            if kw.arg == 'text' and isinstance(kw.value, ast.Constant):
                text = str(kw.value.value)
            elif kw.arg == 'fg':
                fg = kw.value
        fg_s = ''
        if isinstance(fg, ast.Call) and isinstance(fg.func, ast.Name):
            a0 = fg.args[0] if fg.args else None
            fg_s = '%s(%s)' % (fg.func.id,
                               a0.value if isinstance(a0, ast.Constant) else '?')
        elif isinstance(fg, ast.Attribute):
            fg_s = fg.attr
        out.append(dict(line=node.lineno, func=_find_func(node.lineno),
                        parent=_parent_src(node),
                        attr=attr_by_call.get(id(node), ''), text=text,
                        src_line=(_lines[node.lineno - 1]
                                  if node.lineno <= len(_lines) else ''),
                        src_prev=(_lines[node.lineno - 2]
                                  if 1 <= node.lineno - 1 <= len(_lines) else ''),
                        note=(fg_s.startswith('sem_fg')
                              or fg_s in ('C_SUB', 'C_MUTED', 'C_IDLE',
                                          'C_TEXT2'))))
    return out


def _style_layering(specs):
    """⑩–⑬ 的判据 → (长文, 长句, 同父重复状态, 字面量条数, 显式例外条数)。"""
    long_, sentence, dup, literals, exempt = [], [], [], 0, 0
    by_parent = {}
    for s in specs:
        if s['attr'].endswith('_state'):
            by_parent.setdefault((s['func'], s['parent']), []).append(s)
        if not s['note'] or not s['text']:
            continue
        n = _cjk_len(s['text'])
        if n >= 8:
            literals += 1
        if _EXEMPT.search((s.get('src_prev') or '') + (s.get('src_line') or '')):
            exempt += 1
            continue
        # ① 控件行长度：超过 12 字就不是"单位/字段名"，是句子
        if n > _CTRL_ROW_MAX:
            long_.append(s)
        # ② 长句特征：分号 / 破折号 / 请先请到 / 解释性括号（单位括号白名单除外）
        bad = [k for k in (u'；', u'——', u'请先', u'请到') if k in s['text']]
        # 括号白名单：① 以单位开头（`V（含符号…）`）；② 整条就是一段紧凑的
        #   括号提示且不超预算（`（cur = 用当前波长不动）`）—— 两种都是"这一格填什么"。
        if u'（' in s['text'] and not _UNIT_HEAD.match(s['text']) \
                and not (s['text'].startswith(u'（') and n <= _CTRL_ROW_MAX):
            bad.append(u'括号解释')
        if bad:
            sentence.append((s, bad))
    for parent, items in by_parent.items():
        if len(items) > 1:
            dup.append((parent, items))
    return long_, sentence, dup, literals, exempt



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

    # ⑨ 说明文字注册表自检（rc4）
    #    为什么放在样式守卫里：分层/寿命判据是"文字的口径"，与六类样式是同一件事的
    #    两条轴；写错一个 tier/life，界面上就会冒出"迁移说明常驻操作页"这类问题。
    reg_bad = []
    reg_n = 0
    try:
        sys.path.insert(0, str(ROOT))
        import sp_uitext                           # noqa: E402
        reg_n = len(sp_uitext.TEXT)
        reg_bad = sp_uitext.audit()
    except Exception as e:                          # noqa: BLE001
        reg_bad = [('<import>', u'注册表导入失败：%r' % (e,))]
    print(u'⑨ 说明文字注册表：%d 条，自检问题 %d 条（要求 0）'
          % (reg_n, len(reg_bad)))
    if reg_bad:
        problems.append(u'  注册表问题：')
        problems.extend(u'    %s  %s' % (a, b) for a, b in reg_bad[:12])
    else:
        print(u'   ✅ 分层 / 寿命 / 字数 / 模板全部合法')

    # ⑩–⑬ 说明文字分层（rc4）
    #    ★ 2026-11-10：⑩⑪⑫ 已全量归零 ⇒ 转**硬门禁**（fun 拍板）。
    #      再涨回来就是有人把句子塞回控件行、或在一个分区放了两条状态。
    _warn_only = False
    specs = _label_specs(GUI)
    _long, _sent, _dup, _lit, _ex = _style_layering(specs)
    print(u'⑩ 控件行说明 >%d 字：%d 处%s'
          % (_CTRL_ROW_MAX, len(_long), u'（P0 只告警）' if _warn_only else u''))
    for s in _long[:8]:
        print(u'   %s:%d [%s] %s' % (GUI.name, s['line'], s['parent'],
                                     s['text'][:48]))
    print(u'⑪ 说明文字含长句特征（；/——/请先/请到/括号解释）：%d 处' % len(_sent))
    for s, why in _sent[:8]:
        print(u'   %s:%d %s  「%s」' % (GUI.name, s['line'], u'/'.join(why),
                                       s['text'][:44]))
    print(u'⑫ 同一分区里 L2 状态标签 >1：%d 处' % len(_dup))
    for parent, items in _dup[:6]:
        print(u'   %s → %s' % (parent[1], [i['attr'] for i in items]))
    print(u'⑬ 仍是字面量的说明文字（≥8 字）：%d 处 —— 应逐步改引 sp_uitext' % _lit)
    print(u'   显式例外（`# ui-note-long`）：%d 处' % _ex)
    if not _warn_only:
        problems.extend(u'  ⑩ %s:%d %s' % (GUI.name, s['line'], s['text'][:40])
                        for s in _long)
        problems.extend(u'  ⑪ %s:%d %s' % (GUI.name, s['line'], s['text'][:40])
                        for s, _w in _sent)
        problems.extend(u'  ⑫ %s 里有多条 L2 状态：%s'
                        % (p[1], [i['attr'] for i in items])
                        for p, items in _dup)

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
