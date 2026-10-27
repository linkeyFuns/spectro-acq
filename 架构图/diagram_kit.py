# -*- coding: utf-8 -*-
"""架构图公用样式与图元。

三张图（整体架构 / 纯软件栈 / 硬件拓扑）共用本模块，保证：画布尺寸、配色、
字体、卡片圆角、阴影、箭头样式、分层节奏、连线路由口径完全一致。

注意：这里的常量与已验收的 gen_diagram.py 保持同值，改样式只改本文件（新图）。
"""
import os
from collections import defaultdict

W, H = 1600, 900
FONT = "Microsoft YaHei, SimHei, sans-serif"

INK = "#0d1b2a"        # 主标题 / 节点标题
SUB = "#546e7a"        # 副标题 / 图例文字
EDGE = "#78909c"       # 实线（调用 / 数据 / 信号）
EDGE_HOT = "#d81b60"   # 虚线（外部触发 / 危险边）
CARD_SUB = "#62707b"   # 节点副标题


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def open_svg():
    """SVG 头 + 白底 + 阴影滤镜 + 两套箭头 marker。"""
    p = []
    p.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" font-family="%s">' % (W, H, W, H, FONT))
    p.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    p.append(
        '<defs>'
        '<filter id="sh" x="-20%%" y="-20%%" width="140%%" height="140%%">'
        '<feDropShadow dx="0" dy="1.5" stdDeviation="2" flood-color="#000000" flood-opacity="0.16"/>'
        '</filter>'
        '<marker id="ah" markerWidth="9" markerHeight="9" refX="7" refY="3" orient="auto" '
        'markerUnits="strokeWidth"><path d="M0,0 L7,3 L0,6 Z" fill="%s"/></marker>'
        '<marker id="ahd" markerWidth="9" markerHeight="9" refX="7" refY="3" orient="auto" '
        'markerUnits="strokeWidth"><path d="M0,0 L7,3 L0,6 Z" fill="%s"/></marker>'
        '</defs>' % (EDGE, EDGE_HOT))
    return p


def header(p, title, subtitle):
    p.append('<text x="34" y="28" font-size="22" font-weight="bold" fill="%s">%s</text>'
             % (INK, esc(title)))
    p.append('<text x="34" y="46" font-size="12.5" fill="%s">%s</text>' % (SUB, esc(subtitle)))


def legend(p, items, lx=1160, y0=22, dy=18):
    """items: [(kind, text)]，kind ∈ solid / dash。"""
    for i, (kind, text) in enumerate(items):
        y = y0 + i * dy
        if kind == "dash":
            p.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="2" '
                     'stroke-dasharray="7,5" marker-end="url(#ahd)"/>'
                     % (lx, y, lx + 46, y, EDGE_HOT))
        else:
            p.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="2" '
                     'marker-end="url(#ah)"/>' % (lx, y, lx + 46, y, EDGE))
        p.append('<text x="%d" y="%d" font-size="12" fill="#455a64">%s</text>'
                 % (lx + 54, y + 4, esc(text)))


def band(p, x, y, w, h, fill, stroke, idx=None, title="", title_size=15):
    """分组容器：圆角矩形 + 序号徽标 + 左上标题（与主图同规格）。"""
    p.append('<rect x="%d" y="%d" width="%d" height="%d" rx="12" ry="12" fill="%s" '
             'stroke="%s" stroke-width="2" opacity="0.45"/>' % (x, y, w, h, fill, stroke))
    tx = x + 22
    if idx is not None:
        p.append('<circle cx="%d" cy="%d" r="13" fill="%s"/>' % (x + 22, y + 22, stroke))
        p.append('<text x="%d" y="%d" font-size="15" font-weight="bold" fill="#ffffff" '
                 'text-anchor="middle">%s</text>' % (x + 22, y + 27, idx))
        tx = x + 44
    if title:
        p.append('<text x="%d" y="%d" font-size="%d" font-weight="bold" fill="%s">%s</text>'
                 % (tx, y + 22, title_size, stroke, esc(title)))


def _tw(s, fs):
    """粗略文本宽度：中文按 1 字宽，西文按 0.56 字宽。"""
    return sum(fs if ord(ch) > 127 else fs * 0.56 for ch in s)


def fit_font(s, w, fs_max, fs_min=9.5):
    fs = fs_max
    while fs > fs_min and _tw(s, fs) > w - 14:
        fs -= 0.5
    return fs


def card(p, x, y, w, h, l1, l2, stroke, hl=False, fill=None, fs1=None, fs2=11.5):
    """节点卡片：标题 + 副标题 + 阴影；hl=True 时加粗描边并加深标题。"""
    if fill is None:
        fill = "#ffffff"
    sw = 3 if hl else 2
    p.append('<rect x="%d" y="%d" width="%d" height="%d" rx="8" ry="8" fill="%s" '
             'stroke="%s" stroke-width="%d" filter="url(#sh)"/>'
             % (x, y, w, h, fill, stroke, sw))
    cx = x + w / 2
    f1 = fs1 if fs1 else fit_font(l1, w, 14.5)
    p.append('<text x="%d" y="%.1f" font-size="%.1f" font-weight="bold" fill="%s" '
             'text-anchor="middle">%s</text>'
             % (cx, y + h / 2 - 4, f1, INK if hl else "#1b2a41", esc(l1)))
    if l2:
        f2 = fit_font(l2, w, fs2, 8.5)
        p.append('<text x="%d" y="%.1f" font-size="%.1f" fill="%s" text-anchor="middle">%s</text>'
                 % (cx, y + h / 2 + 14, f2, CARD_SUB, esc(l2)))


def arrow(p, pts, dashed=False, hot_solid=False, width=1.7):
    col = EDGE_HOT if (dashed or hot_solid) else EDGE
    mk = "ahd" if (dashed or hot_solid) else "ah"
    dash = ' stroke-dasharray="7,5"' if dashed else ""
    d = "M" + " L".join("%.1f,%.1f" % (x, y) for (x, y) in pts)
    p.append('<path d="%s" fill="none" stroke="%s" stroke-width="%.1f" '
             'marker-end="url(#%s)"%s/>' % (d, col, width, mk, dash))


def label(p, x, y, text, color=None, size=11, anchor="middle"):
    p.append('<text x="%.1f" y="%.1f" font-size="%d" fill="%s" text-anchor="%s">%s</text>'
             % (x, y, size, color or CARD_SUB, anchor, esc(text)))


def layout_bands(BANDS, BX0=30, BW=1540, MX=44, GAP=22):
    """按层均分横向排布节点；返回 NODE 字典。

    NODE[nid] = (nid, x, y, w, h, l1, l2, stroke, hl)
    """
    NODE = {}
    for b in BANDS:
        y = b["y"]
        nh = b.get("nh", 54)
        ny = y + b.get("ny", 34)
        ns = b["nodes"]
        if b.get("maxw"):
            nw = min(b["maxw"], BW - 2 * MX)
            x0 = BX0 + (BW - nw) / 2
            for (nid, l1, l2, hl) in ns:
                NODE[nid] = (nid, x0, ny, nw, nh, l1, l2, b["stroke"], hl)
        else:
            inner = (BW - 2 * MX) - (len(ns) - 1) * GAP
            nw = inner / len(ns)
            x = BX0 + MX
            for (nid, l1, l2, hl) in ns:
                NODE[nid] = (nid, x, ny, nw, nh, l1, l2, b["stroke"], hl)
                x += nw + GAP
    return NODE


def build_router(NODE, EDGES, thr=100, lgx=(44, 53, 62), rgx=(1552, 1543, 1534)):
    """返回 (start_x, LONG)。

    - start_x：同一源向下多条边时，分散起点避免扇形交叉；
    - LONG：跨层长边（跳过整层）改用左右空白槽位的正交折线。
    """
    def cx(n):
        return n[1] + n[3] / 2

    down = defaultdict(list)
    for e in EDGES:
        a, b = e[0], e[1]
        na, nb = NODE[a], NODE[b]
        if nb[2] >= na[2] + na[4] - 1:
            down[a].append(b)

    start_x = {}
    for a, ts in down.items():
        if len(ts) <= 1:
            continue
        order = sorted(ts, key=lambda t: cx(NODE[t]))
        n = len(ts)
        aw, ax = NODE[a][3], NODE[a][1]
        xs = [ax + aw * (i + 1) / (n + 1) for i in range(n)]
        for r, t in enumerate(order):
            start_x[(a, t)] = xs[r]

    longs = [e for e in EDGES
             if NODE[e[1]][2] - (NODE[e[0]][2] + NODE[e[0]][4]) >= thr]
    le = [e for e in longs if cx(NODE[e[1]]) < W / 2]
    re = [e for e in longs if cx(NODE[e[1]]) >= W / 2]

    LONG = {}
    for i, e in enumerate(le):
        LONG[(e[0], e[1])] = (lgx[i % len(lgx)], "L")
    for i, e in enumerate(re):
        LONG[(e[0], e[1])] = (rgx[i % len(rgx)], "R")
    return start_x, LONG


def draw_edges(p, NODE, EDGES, start_x, LONG):
    """按统一口径绘制连线：短边直连、长边槽位折线。"""
    def cx(n):
        return n[1] + n[3] / 2

    def cy(n):
        return n[2] + n[4] / 2

    for e in EDGES:
        a, b = e[0], e[1]
        dashed = bool(e[2]) if len(e) > 2 else False
        if (a, b) in LONG:
            # 跨层长边：源底 → 空条转折 → 竖槽下行 → 目标层顶部空白条横移 → 垂直接入目标顶
            gx, _side = LONG[(a, b)]
            s, t = NODE[a], NODE[b]
            scx = cx(s)
            sb = s[2] + s[4]
            tcx = cx(t)
            tt = t[2]
            tstrip = tt - 17          # 目标层顶部空白条（节点上方，ny≈34 时取中点）
            turn = sb + 4
            arrow(p, [(scx, sb), (scx, turn), (gx, turn), (gx, tstrip),
                      (tcx, tstrip), (tcx, tt)], dashed)
            continue

        na, nb = NODE[a], NODE[b]
        ax, ay, aw, ah = na[1], na[2], na[3], na[4]
        bx, by, bw, bh = nb[1], nb[2], nb[3], nb[4]
        if (a, b) in start_x:
            x1, y1, x2, y2 = start_x[(a, b)], ay + ah, cx(nb), by
        elif nb[2] >= ay + ah - 1:
            x1, y1, x2, y2 = cx(na), ay + ah, cx(nb), by
        elif by + bh <= ay + 1:
            x1, y1, x2, y2 = cx(na), ay, cx(nb), by + bh
        elif bx >= ax + aw - 1:
            x1, y1, x2, y2 = ax + aw, cy(na), bx, cy(nb)
        else:
            x1, y1, x2, y2 = ax, cy(na), bx + bw, cy(nb)
        arrow(p, [(x1, y1), (x2, y2)], dashed)


def write_outputs(parts, out_dir, base):
    svg = "\n".join(parts + ["</svg>"])
    out_svg = os.path.join(out_dir, base + ".svg")
    out_html = os.path.join(out_dir, base + ".html")
    with open(out_svg, "w", encoding="utf-8") as f:
        f.write(svg)
    with open(out_html, "w", encoding="utf-8") as f:
        f.write('<!doctype html><html><head><meta charset="utf-8"></head>'
                '<body style="margin:0">' + svg + '</body></html>')
    print("written:", out_svg, "len=", len(svg))
