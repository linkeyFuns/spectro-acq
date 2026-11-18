import json, re, csv

path = r"C:/Users/15418/.workbuddy/projects/c-Users-15418-WorkBuddy-2026-09-09-10-02-24/cb09871a-5b76-4567-b19d-455dff25de4a.jsonl"

def extract_text(obj):
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        content = obj.get('content')
        parts = []
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for c in content:
                if isinstance(c, dict):
                    t = c.get('text') or c.get('content') or c.get('input') or ''
                    if isinstance(t, str):
                        parts.append(t)
                    elif isinstance(t, list):
                        for tt in t:
                            if isinstance(tt, dict) and isinstance(tt.get('text'), str):
                                parts.append(tt['text'])
                elif isinstance(c, str):
                    parts.append(c)
        if obj.get('input') and isinstance(obj['input'], str):
            parts.append(obj['input'])
        return '\n'.join(parts)
    return ''

block = None
with open(path, encoding='utf-8') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        text = extract_text(obj)
        if text and 'long_text_quote' in text:
            m = re.search(r'<long_text_quote>(.*?)</long_text_quote>', text, re.S)
            if m:
                block = m.group(1)
                break

assert block is not None

rows = []
for r in block.strip().splitlines():
    if re.match(r'^\s*\d', r):
        cells = re.split(r'[\t,]', r.strip())
        cells = [c.strip() for c in cells if c.strip() != '']
        if len(cells) >= 4:
            try:
                wl = float(cells[0]); a = float(cells[1]); b = float(cells[2]); c = float(cells[3])
                rows.append((wl, a, b, c))
            except ValueError:
                pass

rows.sort(key=lambda x: x[0])
print("parsed rows:", len(rows))
print("wl range:", rows[0][0], "->", rows[-1][0])
print("step check (first diffs):", [round(rows[i+1][0]-rows[i][0],4) for i in range(3)])

out = r"C:/Users/15418/WorkBuddy/2026-09-09-10-02-24/_tmp_peak/pasted_3targets.csv"
with open(out, 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['波长','靶1','靶2','靶3'])
    for wl,a,b,c in rows:
        w.writerow([f"{wl:.1f}", a, b, c])
print("written:", out)
