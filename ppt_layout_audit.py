# -*- coding: utf-8 -*-
"""
PPT 排版体检器
1) 文字重叠：两个「都含文字」的元素若 bbox 相交 → 报告
2) 文字溢出：按字号/字宽估算所需高度 vs 框高
3) 一致性：顶条、页脚、左右边距、页码、配色族
"""
import zipfile, re, os, sys
import xml.etree.ElementTree as ET
from collections import Counter

A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
P = 9525
PX = lambda emu: emu / P          # EMU -> px


def collect(path):
    z = zipfile.ZipFile(path)
    slides = sorted([n for n in z.namelist()
                     if re.match(r'ppt/slides/slide\d+\.xml$', n)],
                    key=lambda s: int(re.search(r'(\d+)', s).group(1)))
    pages = []
    for name in slides:
        root = ET.fromstring(z.read(name))
        items = []
        for sp in root.iter():
            tag = sp.tag.split('}')[-1]
            if tag not in ('sp', 'graphicFrame'):
                continue
            offs = list(sp.iter(A + 'off'))
            exts = list(sp.iter(A + 'ext'))
            if not offs or not exts:
                continue
            off, ext = offs[0], exts[0]
            x, y = int(off.get('x')), int(off.get('y'))
            w, h = int(ext.get('cx')), int(ext.get('cy'))
            if w == 0 and h == 0:
                continue
            # 收集文字（按段落，含各自字号与对齐）
            paras = []
            has_text = False
            sizes = []
            aligns = []
            for p in sp.iter(A + 'p'):
                seg = ''.join(t.text or '' for t in p.iter(A + 't'))
                szs = [int(r.get('sz')) for r in p.iter(A + 'rPr') if r.get('sz')]
                pPr = p.find(A + 'pPr')
                algn = pPr.get('algn') if pPr is not None else 'l'
                if seg.strip():
                    has_text = True
                    paras.append(seg)
                    aligns.append(algn or 'l')
                    sizes.append(max(szs) if szs else 1400)
            # 判断是否色块（无文字的纯图形）
            kind = 'table' if tag == 'graphicFrame' else ('text' if has_text else 'shape')
            items.append(dict(kind=kind, x=x, y=y, w=w, h=h, paras=paras,
                              sz=max(sizes) if sizes else 0, texts=paras,
                              sizes=sizes, aligns=aligns))
        pages.append(items)
    return pages


def char_w_pt(ch):
    """估算字符宽度（pt）：中文/全角 ≈ 1.0em，英数 ≈ 0.55em，空格 0.3em"""
    o = ord(ch)
    if ch == ' ':
        return 0.30
    if o > 0x2E80:            # CJK 及全角标点
        return 1.00
    if ch in 'ilmftjI.,;:\'"|!()[]-':
        return 0.32
    if ch.isupper():
        return 0.66
    return 0.55


def estimate_height(item):
    """估算文字所需高度（EMU）——按每段各自字号计算"""
    if not item['texts']:
        return 0
    avail_w_pt = (item['w'] * 0.92) / P * 0.75          # 框宽 -> pt，留 8% 余量
    if avail_w_pt <= 0:
        return 0
    total_pt = 0.0
    for idx, seg in enumerate(item['texts']):
        sz_pt = (item['sizes'][idx] if idx < len(item['sizes']) else 1400) / 100.0
        wsum = sum(char_w_pt(c) * sz_pt for c in seg)
        lines = max(1, int(wsum / avail_w_pt) + (1 if wsum % avail_w_pt > 0.5 else 0))
        total_pt += lines * sz_pt * 1.45
    return int(total_pt / 0.75 * P)


def audit(path):
    pages = collect(path)
    print('=' * 96)
    print(os.path.basename(path))
    print('=' * 96)
    problems = []

    # ---------- 1. 文字重叠 ----------
    for pi, items in enumerate(pages, 1):
        textish = [it for it in items if it['kind'] != 'shape']
        for i in range(len(textish)):
            for j in range(i + 1, len(textish)):
                a, b = textish[i], textish[j]
                ox = min(a['x'] + a['w'], b['x'] + b['w']) - max(a['x'], b['x'])
                oy = min(a['y'] + a['h'], b['y'] + b['h']) - max(a['y'], b['y'])
                if ox > 0 and oy > 0:
                    # 同一行内左右分列（顶条标题/标签、页脚左说明/右页码）是设计意图，不算重叠
                    same_row = (a['y'] == b['y'] and a['h'] == b['h'])
                    if same_row and set(a['aligns'] + b['aligns']) >= {'l', 'r'}:
                        continue
                    area_ratio = (ox * oy) / float(min(a['w'] * a['h'], b['w'] * b['h']))
                    if area_ratio > 0.02:
                        problems.append((pi, 'OVERLAP',
                                         '%.0f%%' % (area_ratio * 100),
                                         (a['texts'] or ['?'])[0][:26],
                                         (b['texts'] or ['?'])[0][:26]))

    # ---------- 2. 文字溢出 ----------
    for pi, items in enumerate(pages, 1):
        for it in items:
            if it['kind'] != 'text':
                continue
            need = estimate_height(it)
            if need > it['h'] * 1.25 and it['h'] > 0:
                problems.append((pi, 'OVERFLOW',
                                 '需%.0fpx/框%.0fpx' % (need / P, it['h'] / P),
                                 (it['texts'] or ['?'])[0][:26], ''))

    # ---------- 3. 一致性 ----------
    tops = []
    foots = []
    lefts = []
    for pi, items in enumerate(pages, 1):
        bar = [it for it in items if it['y'] == 0 and it['w'] >= 12000000 and it['h'] > 0]
        if bar:
            tops.append(round(bar[0]['h'] / P))
        low = max((it['y'] + it['h']) for it in items)
        foots.append(round(low / P))
        if items:
            lefts.append(round(min(it['x'] for it in items) / P))
    print('  顶条高度(px) :', sorted(set(tops)), '→', '一致 ✓' if len(set(tops)) == 1 else '✗ 不一致')
    print('  页面底边(px) :', sorted(set(foots)), '→', '一致 ✓' if len(set(foots)) == 1 else '✗ 不一致')
    print('  最左边缘(px) :', sorted(set(lefts)), '→', '一致 ✓' if len(set(lefts)) == 1 else '✗ 不一致')

    # 页码
    pnums = []
    for pi, items in enumerate(pages, 1):
        for it in items:
            if it['y'] < 620 * P:                     # 只在页脚区找页码
                continue
            for t in it['texts']:
                m = re.match(r'^\d{2}\s*/\s*\d{2}$', t.strip())
                if m:
                    pnums.append((pi, t.strip()))
    ok_pn = len(pnums) >= len(pages) - 1          # 允许封面不带页码
    print('  页码         :', [p[1] for p in pnums], '→',
          '齐全 ✓' if ok_pn else '✗ 缺页 %d/%d' % (len(pnums), len(pages)))
    for pi, t in pnums:
        want = '%02d / %02d' % (pi, len(pages))
        if t.replace(' ', '') != want.replace(' ', ''):
            problems.append((pi, 'PAGENUM', t, want, ''))

    # 色板
    z = zipfile.ZipFile(path)
    cols = Counter()
    for n in z.namelist():
        if re.match(r'ppt/slides/slide\d+\.xml$', n):
            raw = z.read(n).decode('utf-8')
            for m in re.finditer(r'srgbClr val="([0-9A-Fa-f]{6})"', raw):
                cols[m.group(1).upper()] += 1
    print('  用色种类     :', len(cols), '→ 主色:', [c for c, _ in cols.most_common(5)])

    print()
    if problems:
        print('  ⚠ 发现问题 %d 处' % len(problems))
        print('  %-4s %-9s %-20s %-30s %s' % ('页', '类型', '度量', '元素A', '元素B/期望'))
        print('  ' + '-' * 92)
        for p in problems:
            print('  %-4d %-9s %-20s %-30s %s' % p)
    else:
        print('  ✓ 无重叠、无溢出、页码一致')
    print()
    return len(problems)


if __name__ == '__main__':
    d = r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\组会汇报'
    total = 0
    for f in sorted(os.listdir(d)):
        if f.endswith('.pptx'):
            total += audit(os.path.join(d, f))
    print('=' * 96)
    print('合计问题数:', total)
