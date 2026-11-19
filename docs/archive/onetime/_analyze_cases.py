# 一次性分析：把 main() 的 try 块按 [NN] 标题切成用例块，统计每块自由变量耦合。
import ast, sys

PATH = 'tools/scan_dry_run.py'
src = open(PATH, encoding='utf-8').read()
tree = ast.parse(src)

# 模块级已定义的名字（含导入、函数、类、赋值）
mod_names = set()
for node in tree.body:
    if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
        mod_names.add(node.name)
    elif isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name):
                mod_names.add(t.id)
    elif isinstance(node, ast.Import):
        for n in node.names:
            mod_names.add(n.asname or n.name)
    elif isinstance(node, ast.ImportFrom):
        for n in node.names:
            mod_names.add(n.asname or n.name)

# 找 main()
main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
# main 内部定义的名字
main_local = set()
for n in main.body:
    if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
        main_local.add(n.name)
    elif isinstance(n, ast.Assign):
        for t in n.targets:
            if isinstance(t, ast.Name):
                main_local.add(t.id)

# 找 try 块（main 里第一个 Try）
try_node = next(n for n in main.body if isinstance(n, ast.Try))

BUILTINS = set(dir(__builtins__))

def free_vars(block_stmts):
    """返回块内被 load 但未在块内 store 的名字集合，排除 builtin/模块级/main内嵌套def。"""
    loaded = set()
    stored = set()
    assigned_in_block = set()
    nested = set()
    for st in block_stmts:
        for n in ast.walk(st):
            if isinstance(n, ast.Name):
                if isinstance(n.ctx, ast.Load):
                    loaded.add(n.id)
                elif isinstance(n.ctx, ast.Store):
                    stored.add(n.id)
            elif isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                nested.add(n.name)
    # 块内 store 的名字算"块内定义"
    block_def = stored | nested
    free = (loaded - block_def) - BUILTINS - mod_names - main_local
    return free

# 切分用例：找 try.body 里 print('[NN]...') 的位置
cases = []  # (title, start_idx, end_idx)
marks = []
for i, st in enumerate(try_node.body):
    # Expr -> Call(print, [Str starting with '['])
    if isinstance(st, ast.Expr) and isinstance(st.value, ast.Call):
        f = st.value.func
        if isinstance(f, ast.Name) and f.id == 'print' and st.value.args:
            a0 = st.value.args[0]
            if isinstance(a0, ast.Constant) and isinstance(a0.value, str) and a0.value.startswith('['):
                marks.append((i, a0.value))
# 用例块 = 从标题行到下一个标题行之前
for k, (idx, title) in enumerate(marks):
    start = idx
    end = marks[k+1][0] if k+1 < len(marks) else len(try_node.body)
    cases.append((title, start, end))

print('模块级名字数:', len(mod_names))
print('main 内部嵌套 def/class:', sorted(main_local))
print('用例数:', len(cases))
print('='*70)
all_free = set()
for title, s, e in cases:
    block = try_node.body[s:e]
    fv = free_vars(block)
    all_free |= fv
    if fv:
        print('%-58s 自由变量: %s' % (title[:56], sorted(fv)))
print('='*70)
print('全部用例共享的外部自由变量(跨用例耦合):', sorted(all_free))
