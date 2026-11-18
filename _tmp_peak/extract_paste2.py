import json, re

path = r"C:/Users/15418/.workbuddy/projects/c-Users-15418-WorkBuddy-2026-09-09-10-02-24/cb09871a-5b76-4567-b19d-455dff25de4a.jsonl"

# 1) raw search for the signature value
with open(path, encoding='utf-8', errors='replace') as f:
    raw = f.read()
print("contains 182617:", "182617" in raw)
print("contains 1826 :", "1826" in raw)
# show a small window around first occurrence
m = re.search(r'1826\d{2,}', raw)
if m:
    s = max(0, m.start()-300); e = min(len(raw), m.end()+300)
    print("--- window around 1826xx ---")
    print(raw[s:e])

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

cands = []
with open(path, encoding='utf-8') as f:
    for i, line in enumerate(f):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get('role') != 'user':
            # sometimes role is nested
            pass
        text = extract_text(obj)
        if not text:
            continue
        # count rows: lines that look like a spectrum row (start with a number, have >=2 more numbers)
        rows = re.findall(r'(?m)^\s*\d[\d.]*\s*[,\t ]\s*\d[\d., ]*\d', text)
        has_label = bool(re.search(r'靶|波长|nm|Al靶|396', text))
        if len(rows) >= 10 and has_label:
            cands.append((len(rows), len(text), i, text))

cands.sort(reverse=True)
print("\n=== table-like user messages:", len(cands))
for n, tl, i, text in cands[:5]:
    print("="*60)
    print(f"line#{i} rows={n} len={tl}")
    print(text[:1000])
