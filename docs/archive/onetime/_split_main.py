# 一次性脚本：把 main() 的 try 块里每个 [NN] 用例段包成嵌套函数 case_NN() + 调用。
# 零引用改动；跨用例共享变量（原 monolith 顺序执行依赖）显式声明到 main()
# 作用域并在定义用例用 nonlocal 提升，完全复刻原语义。
# 还原能力：先做语法校验，再写回；旧文件先备份。
import ast, re, os, shutil, sys, tokenize as _tok, io as _io

PATH = 'tools/scan_dry_run.py'
BAK = PATH + '.bak_split'
src_text = open(PATH, encoding='utf-8').read()
tree = ast.parse(src_text)

main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
try_node = next(n for n in main.body if isinstance(n, ast.Try))

# 用 tokenize 精确定位"跨行三引号字符串"的内容行（这些行不可缩进）
ML_INTERIOR = set()
try:
    for _t in _tok.generate_tokens(_io.StringIO(src_text).readline):
        if _t.type == _tok.STRING:
            sr, _sc = _t.start; er, _ec = _t.end
            if sr < er:
                ML_INTERIOR.update(range(sr + 1, er))
except Exception:
    pass

# 收集 try 体内 [NN] 标题行（print('[digit...]')）
marks = []
for st in try_node.body:
    if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call):
        f = st.value.func
        if isinstance(f, ast.Name) and f.id == 'print' and st.value.args:
            a0 = st.value.args[0]
            if isinstance(a0, ast.Constant) and isinstance(a0.value, str) \
               and re.match(r'^\[\d', a0.value):
                marks.append((st.lineno, a0.value))
assert marks, '没找到任何 [NN] 用例标题'
print('找到用例标题 %d 个' % len(marks))

last_case = try_node.body[-1]
segs = []
for k, (ln, title) in enumerate(marks):
    end = marks[k+1][0] if k+1 < len(marks) else last_case.end_lineno + 1
    segs.append((ln, end, title))
setup_end = marks[0][0]
teardown_start = last_case.end_lineno + 1

# ---- 跨用例共享变量分析（any-depth 赋值判据）----
BUILTINS = set(dir(__builtins__))
mod_names = set()
for n in tree.body:
    if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
        mod_names.add(n.name)
    elif isinstance(n, ast.Assign):
        for t in n.targets:
            if isinstance(t, ast.Name):
                mod_names.add(t.id)
    elif isinstance(n, (ast.Import, ast.ImportFrom)):
        for a in n.names:
            mod_names.add(a.asname or a.name)

def case_stmts_between(i):
    a = marks[i][0]
    b = marks[i+1][0] if i+1 < len(marks) else last_case.end_lineno
    return [s for s in try_node.body if a <= s.lineno < b]

def top_assigned(stmts):
    names = set()
    for st in stmts:
        for child in ast.iter_child_nodes(st):
            if isinstance(child, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                ts = child.targets if isinstance(child, ast.Assign) else [child.target]
                for t in ts:
                    if isinstance(t, ast.Name):
                        names.add(t.id)
    return names

def assigned_anydepth(stmts):
    # 任意深度的"名字绑定"：赋值 / for·with 目标 / 推导目标（Name Store）
    # + 嵌套 def / class / import 名字（这些也是绑定，会漏掉跨用例函数复用）
    names = set()
    for st in stmts:
        for n in ast.walk(st):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                names.add(n.id)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(n.name)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    names.add(a.asname or a.name.split('.')[0])
            elif isinstance(n, ast.ImportFrom):
                for a in n.names:
                    names.add(a.asname or a.name)
    return names

def loaded(stmts):
    names = set()
    for st in stmts:
        for n in ast.walk(st):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                names.add(n.id)
    return names

case_data = []
for i in range(len(marks)):
    cs = case_stmts_between(i)
    case_data.append((marks[i][1], top_assigned(cs), assigned_anydepth(cs), loaded(cs)))

# 共享变量：更早用例 any-depth 赋值、本用例读取、且本用例顶层未赋值
shared = set()
for v in set().union(*[c[2] for c in case_data]) - BUILTINS - mod_names:
    definers = [i for i, c in enumerate(case_data) if v in c[2]]
    is_shared = False
    for d in definers:
        for L in range(d + 1, len(case_data)):
            if v in case_data[L][3] and v not in case_data[L][1]:
                is_shared = True
                break
        if is_shared:
            break
    if is_shared:
        shared.add(v)

# 每个共享变量 → 需要在哪些用例加 nonlocal（所有 any-depth 赋值过的用例）
NONLOCAL_BY_CASE = {}
for v in shared:
    for i, c in enumerate(case_data):
        if v in c[2]:
            NONLOCAL_BY_CASE.setdefault(marks[i][1], []).append(v)
# 归一：key 用标题前缀匹配
NNL = {}
for title, vs in NONLOCAL_BY_CASE.items():
    NNL[title] = sorted(set(vs))
print('跨用例共享变量（需 nonlocal）:', sorted(shared))

def name_of(title):
    m = re.match(r'^\[([\d][\w]*)\]', title)
    return 'case_' + m.group(1)

def reindent(block, abs_start):
    out = []
    for idx, ln in enumerate(block):
        abs_ln = abs_start + idx
        if not ln.strip():
            out.append(ln); continue
        if abs_ln in ML_INTERIOR:
            out.append(ln)
        else:
            out.append('    ' + ln)
    return out

lines = src_text.split('\n')

# main 内注入共享变量声明（在 try: 之前，4 空格，main 作用域）
_try_idx = try_node.lineno - 1   # lines[:setup_end-1] 与之对应
decl_lines = [
    '    # 跨用例共享变量：拆分后提升到 main 作用域（保持原 monolith 顺序执行语义）',
    '    %s = None' % ' = '.join(sorted(shared)),
]

new_lines = []
new_lines.extend(lines[:_try_idx])        # 到 try: 之前（含 main 其余 setup）
new_lines.extend(decl_lines)
new_lines.extend(lines[_try_idx:setup_end-1])   # try: 头部 + 标题打印（原样）

for (ln, end, title) in segs:
    fn = name_of(title)
    vs = []
    for k, _vs in NNL.items():
        if title.startswith(k):
            vs.extend(_vs)
    vs = sorted(set(vs))
    new_lines.append('        def %s():' % fn)
    if vs:
        new_lines.append('            nonlocal %s' % ', '.join(vs))
    new_lines.extend(reindent(lines[ln-1:end-1], ln))
    new_lines.append('        %s()' % fn)

new_lines.extend(lines[teardown_start-1:])

new_text = '\n'.join(new_lines)

open('/tmp/_split_new.py', 'w', encoding='utf-8').write(new_text)
try:
    ast.parse(new_text)
except SyntaxError as e:
    print('语法错误：', e)
    lo = max(0, (e.lineno or 1) - 6)
    for i, l in enumerate(new_text.split('\n')[lo:e.lineno + 3], start=lo + 1):
        print('%5d  %s' % (i, l))
    sys.exit(1)
print('语法校验通过')

shutil.copy2(PATH, BAK)
open(PATH, 'w', encoding='utf-8').write(new_text)
print('已写回 %s（备份 %s）' % (PATH, BAK))
print('新行数：%d（旧 %d）' % (len(new_lines), len(lines)))
