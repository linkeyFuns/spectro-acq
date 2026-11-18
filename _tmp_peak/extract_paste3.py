import json, re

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

# find all user messages containing a long_text_quote block
import os
blocks = []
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
        if not text or 'long_text_quote' not in text:
            continue
        # extract the quoted block
        m = re.search(r'<long_text_quote>(.*?)</long_text_quote>', text, re.S)
        if not m:
            continue
        block = m.group(1)
        # count rows (lines starting with a number)
        rows = [r for r in block.strip().splitlines() if re.match(r'^\s*\d', r)]
        # check for big target3 values
        maxval = 0
        for r in rows:
            nums = re.findall(r'[\d.]+', r)
            if len(nums) >= 4:
                try:
                    v = float(nums[3])
                    maxval = max(maxval, v)
                except: pass
        blocks.append((i, len(rows), maxval, block))

print("found", len(blocks), "long_text_quote blocks")
for i, (ln, nrows, mx, block) in enumerate(blocks):
    print("="*60)
    print(f"block#{i} line#{ln} rows={nrows} max_target3={mx}")
    print("FIRST 3 lines:")
    for r in block.strip().splitlines()[:3]:
        print("  ", r)
    print("LAST 3 lines:")
    for r in block.strip().splitlines()[-3:]:
        print("  ", r)
