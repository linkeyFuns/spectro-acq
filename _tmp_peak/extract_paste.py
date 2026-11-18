import json, re

path = r"C:/Users/15418/.workbuddy/projects/c-Users-15418-WorkBuddy-2026-09-09-10-02-24/cb09871a-5b76-4567-b19d-455dff25de4a.jsonl"

def extract_text(obj):
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        role = obj.get('role')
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
        # also handle 'input' at top for tool calls
        if obj.get('input') and isinstance(obj['input'], str):
            parts.append(obj['input'])
        return '\n'.join(parts)
    return ''

hits = []
with open(path, encoding='utf-8') as f:
    for i, line in enumerate(f):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        text = extract_text(obj)
        if not text:
            continue
        # candidate: many numeric-rows
        rows = re.findall(r'(?m)^\s*[\d.]+[\s,;]+\d[\d.,\s;]*$', text)
        if len(rows) >= 20:
            # check for a channel label hint
            has_label = bool(re.search(r'靶|靶1|靶2|靶3|Al|波长|nm', text))
            hits.append((len(rows), len(text), i, has_label, text))

hits.sort(reverse=True)
print("candidate count:", len(hits))
for n, tl, i, lab, text in hits[:6]:
    print("="*60)
    print(f"line#{i} rows={n} len={tl} label={lab}")
    # print first 800 and last 400
    print(text[:800])
    print("...[snip]...")
    print(text[-400:])
