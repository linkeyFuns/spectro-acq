# 一次性分析 v2：精确判定"真正前向共享变量"。
# 定义：X 在用例 K 顶层赋值，在更晚用例 L 被读取，且 X 在 L 内任何深度都未赋值
#       ⇒ L 读的是 K 留下的值（必须 nonlocal 提升，否则拆分后 NameError 或行为变）。
import ast, re

PATH = 'tools/scan_dry_run.py.bak_split'
src = open(PATH, encoding='utf-8').read()
tree = ast.parse(src)
main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
try_node = next(n for n in main.body if isinstance(n, ast.Try))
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

marks = []
for st in try_node.body:
    if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call):
        f = st.value.func
        if isinstance(f, ast.Name) and f.id == 'print' and st.value.args:
            a0 = st.value.args[0]
            if isinstance(a0, ast.Constant) and isinstance(a0.value, str) \
               and re.match(r'^\[\d', a0.value):
                marks.append((st.lineno, a0.value))

def case_stmts_between(i):
    a = marks[i][0]
    b = marks[i+1][0] if i+1 < len(marks) else try_node.end_lineno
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
    names = set()
    for st in stmts:
        for n in ast.walk(st):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                names.add(n.id)
    return names

def loaded(stmts):
    names = set()
    for st in stmts:
        for n in ast.walk(st):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                names.add(n.id)
    return names

cases = []
for i in range(len(marks)):
    cs = case_stmts_between(i)
    cases.append((marks[i][1], top_assigned(cs), assigned_anydepth(cs), loaded(cs)))

# 对每个变量：找所有"顶层赋值"的用例；若是真共享则这些用例都要 nonlocal
# 真共享：存在更晚用例 L，X 在 L 被读且 L 内任何深度都未赋值 X
shared_definers = {}   # var -> set of case indices that top-level-assign it (且是真共享)
for v in set().union(*[c[1] for c in cases]) - BUILTINS - mod_names:
    definers = [i for i, c in enumerate(cases) if v in c[1]]
    is_shared = False
    for d in definers:
        for L in range(d+1, len(cases)):
            if v in cases[L][3] and v not in cases[L][2]:
                is_shared = True
                break
        if is_shared:
            break
    if is_shared:
        shared_definers[v] = set(definers)

# 重算：改用"顶层赋值"判据（深层/条件赋值可能不执行，原 monolith 读到 K 的值）
shared_definers = {}
for v in set().union(*[c[1] for c in cases]) - BUILTINS - mod_names:
    definers = [i for i, c in enumerate(cases) if v in c[1]]
    is_shared = False
    for d in definers:
        for L in range(d+1, len(cases)):
            if v in cases[L][3] and v not in cases[L][1]:   # L 顶层未赋值 ⇒ 读的是 K 的值
                is_shared = True
                break
        if is_shared:
            break
    if is_shared:
        shared_definers[v] = set(definers)
print()
print('=== 顶层赋值判据 ===')
print('真正前向共享变量:', sorted(shared_definers))
for v in sorted(shared_definers):
    print('  %-10s 顶层赋值于用例: %s' % (v, [cases[i][0] for i in sorted(shared_definers[v])]))

print('真正前向共享变量:', sorted(shared_definers))
for v in sorted(shared_definers):
    print('  %-10s 顶层赋值于用例: %s' % (v, [cases[i][0] for i in sorted(shared_definers[v])]))
