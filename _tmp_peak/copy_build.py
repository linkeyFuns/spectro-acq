src = r"C:/Users/15418/WorkBuddy/2026-09-09-10-02-24/_tmp_peak/build3.py"
dst = r"C:/Users/15418/WorkBuddy/2026-09-09-10-02-24/_tmp_peak/build_pasted.py"
t = open(src, encoding="utf-8").read()

repl = [
    ('"Sheet1_3targets.csv"', '"pasted_3targets.csv"'),
    ('"peak_table_3targets.csv"', '"peak_table_pasted.csv"'),
    ('"n2_table.csv"', '"n2_table_pasted.csv"'),
    ('"result3.json"', '"result3_pasted.json"'),
    ('peak_table_3targets.csv', 'peak_table_pasted.csv'),
    ('n2_table.csv', 'n2_table_pasted.csv'),
    ('result3.json', 'result3_pasted.json'),
    ('Sheet1_3targets.csv', 'pasted_3targets.csv'),
    ('build3.py', 'build_pasted.py'),
    ('三块 Al 靶（靶1 为基准）峰指认对比表', '三块 Al 靶（靶1 为基准，350-450 用用户粘贴数据）峰指认对比表'),
]
for a, b in repl:
    t = t.replace(a, b)

open(dst, "w", encoding="utf-8").write(t)
print("written:", dst, "size:", len(t))
# sanity: ensure no leftover old tokens
for tok in ['Sheet1_3targets.csv', 'peak_table_3targets.csv', 'n2_table.csv', '"result3.json"']:
    if tok in t:
        print("WARN leftover:", tok)
print("ok")
