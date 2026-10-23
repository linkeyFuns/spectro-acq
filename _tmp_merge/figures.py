# -*- coding: utf-8 -*-
"""手册插图 —— 彩色 SVG（唯一来源）。

★ 2026-10-01 改版：fun 要的是**真图**，不是字符拼的方块字。
  所以这里全部改成 SVG 片段，由 assemble.py 落盘成 图示/*.svg，
  再由 build_html.py 内联进 HTML 版手册。
  （字符画版备份在 `_备份/figures_字符画版_20261001.py.bak`）

画法约定（与对话里的图保持一致）
--------------------------------
- viewBox `0 0 680 H`，H = 最下元素 + 20
- 浅色：50 填充 + 600 描边 + 800 标题 / 600 副标题
- 每个形状都显式写 fill / stroke（不依赖 CSS 类）
- 中文用 Microsoft YaHei 兜底，避免别的机器上字体缺失
- 会出事故的操作统一用红色
"""

FONT = ("ui-sans-serif,-apple-system,'Segoe UI',"
        "'Microsoft YaHei',sans-serif")

# 调色（浅色模式：50 填充 / 200 淡描边 / 600 描边 / 800 字）
C = {
    'blue':   ('#E6F1FB', '#85B7EB', '#185FA5', '#0C447C'),
    'amber':  ('#FAEEDA', '#EF9F27', '#854F0B', '#633806'),
    'red':    ('#FCEBEB', '#F09595', '#A32D2D', '#791F1F'),
    'green':  ('#EAF3DE', '#97C459', '#3B6D11', '#27500A'),
    'gray':   ('#F1EFE8', '#B4B2A9', '#5F5E5A', '#2C2C2A'),
    'purple': ('#EEEDFE', '#AFA9EC', '#534AB7', '#3C3489'),
}

DEFS = ('<defs><marker id="ar" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
        'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="context-stroke" '
        'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></marker></defs>')


def svg(body, h, title, desc):
    return ('<svg viewBox="0 0 680 %d" width="100%%" xmlns="http://www.w3.org/2000/svg" role="img">'
            '<title>%s</title><desc>%s</desc>%s\n%s\n</svg>'
            % (h, title, desc, DEFS, body))


def _txt(x, y, s, size=13, color='#5F5E5A', weight=400, anchor=None):
    a = ' text-anchor="%s"' % anchor if anchor else ''
    return ('<text x="%d" y="%d" font-family="%s" font-size="%d" font-weight="%d" fill="%s"%s>%s</text>'
            % (x, y, FONT, size, weight, color, a, s))


def _box(x, y, w, h, fill, stroke, title, sub=None, tcol=None, scol=None):
    """两行（标题 + 副标题）的圆角盒子；sub 为空则单行居中。"""
    s = ['<rect x="%d" y="%d" width="%d" height="%d" rx="8" fill="%s" stroke="%s" stroke-width="0.5"/>'
         % (x, y, w, h, fill, stroke)]
    if sub:
        s.append(_txt(x + w // 2, y + h // 2 - 4, title, 14, tcol, 500, 'middle'))
        s.append(_txt(x + w // 2, y + h // 2 + 15, sub, 12, scol, 400, 'middle'))
    else:
        s.append('<text x="%d" y="%d" font-family="%s" font-size="14" font-weight="500" fill="%s" '
                 'text-anchor="middle" dominant-baseline="central">%s</text>'
                 % (x + w // 2, y + h // 2, FONT, tcol, title))
    return '\n  '.join(s)


def _arw(x, y1, y2, color='#5F5E5A'):
    return ('<path d="M%d %d L%d %d" fill="none" stroke="%s" stroke-width="1.5" marker-end="url(#ar)"/>'
            % (x, y1, x, y2, color))


# ================================================================ 图 1 信号链路
def _chain():
    b = [_txt(40, 26, '光源', 12)]
    b.append(_box(40, 40, 250, 48, C['gray'][0], C['gray'][1], '等离子体发光', None, C['gray'][3]))
    b.append(_arw(165, 92, 112))
    b.append(_box(40, 112, 250, 48, C['blue'][0], C['blue'][2], '收光镜 ME-OPT-0007',
                  '收光 + 准直，S/N CC-121', C['blue'][3], C['blue'][2]))
    b.append(_arw(165, 164, 184))
    b.append(_box(40, 184, 250, 48, C['blue'][0], C['blue'][2], 'SMA 光纤 SR-OPT-8014',
                  '100 um 芯 · 直耦合进单色仪', C['blue'][3], C['blue'][2]))
    b.append(_arw(165, 236, 256))
    b.append(_box(40, 256, 250, 48, C['purple'][0], C['purple'][2], '单色仪 Shamrock SR-500i',
                  '光栅分光 · 6 位滤光片 · 出缝', C['purple'][3], C['purple'][2]))
    b.append(_arw(165, 308, 328))
    b.append(_box(40, 328, 250, 48, C['green'][0], C['green'][2], 'PMT  Hamamatsu R928',
                  '光子 → 电脉冲', C['green'][3], C['green'][2]))
    b.append(_arw(165, 380, 400))
    b.append(_box(40, 400, 250, 48, C['amber'][0], C['amber'][2], 'SR430 多通道定标器',
                  '数脉冲 → 计数', C['amber'][3], C['amber'][2]))
    b.append(_arw(165, 452, 472))
    b.append(_box(40, 472, 250, 44, '#FFFFFF', C['gray'][1], '电脑 → CSV', None, C['gray'][3]))

    for y, t in ((64, '把光收进来'),
                 (136, '中间没有自由空间光路'),
                 (208, '2 片 1200 l/mm：G1 闪耀 300nm / G2 850nm'),
                 (280, '出口手动狭缝要人工登记，SDK 读不到'),
                 (352, 'PMT 高压由 SR430 的 AUX2 遥控'),
                 (424, 'GPIB0::8'),
                 (494, '现场验证_SR430快照\\spectrum_*.csv')):
        b.append(_txt(312, y, t, 12))
    return svg('\n  '.join(b), 536, '信号链路',
               '等离子体发光经收光镜、SMA 光纤进入单色仪分光，由 PMT 转成电脉冲，SR430 计数后存入电脑 CSV。')


# ================================================================ 图 2 开机顺序
def _boot():
    b = []
    steps = [('1', '单色仪通电 → 电脑开机', C['gray']),
             ('2', '高压电源 Control Switch 拨到 Remote', C['blue']),
             ('3', 'SR430 开机', C['gray']),
             ('4', '跑一键体检 sp_check.py（只读不写）', C['green']),
             ('5', 'AUX2 = 7.24 → −1000 V，等 ≥ 1.2 s', C['amber']),
             ('6', '开始作业', C['purple'])]
    y = 20
    for num, txt, col in steps:
        h = 52
        b.append('<circle cx="58" cy="%d" r="15" fill="%s" stroke="%s" stroke-width="0.5"/>'
                 % (y + h // 2, col[0], col[2]))
        b.append('<text x="58" y="%d" font-family="%s" font-size="13" font-weight="500" fill="%s" '
                 'text-anchor="middle" dominant-baseline="central">%s</text>'
                 % (y + h // 2, FONT, col[3], num))
        b.append('<rect x="88" y="%d" width="552" height="%d" rx="8" fill="#FFFFFF" stroke="%s" stroke-width="0.5"/>'
                 % (y, h, col[2]))
        b.append('<text x="108" y="%d" font-family="%s" font-size="14" fill="%s" dominant-baseline="central">%s</text>'
                 % (y + h // 2, FONT, col[3], txt))
        y += h + 14
    b.append(_txt(40, y + 10,
                  '连接单色仪约 18 秒；隔夜冷态首次可达 65 秒 —— 看到「单色仪正在唤醒…」就耐心等，别关窗口。', 12))
    return svg('\n  '.join(b), y + 40, '开机顺序',
               '开机六步：通电、拨 Remote、开 SR430、跑体检、升高压到 −1000 V、开始作业。')


# ================================================================ 图 3 AUX 接线（保命）
def _aux():
    b = ['<rect x="40" y="20" width="600" height="230" rx="20" fill="%s" stroke="%s" stroke-width="0.5"/>'
         % (C['gray'][0], C['gray'][2])]
    b.append(_txt(62, 48, 'SR430 后面板 —— 两个 AUX 口，用途完全不同', 14, C['gray'][3], 500))

    b.append(_box(70, 74, 200, 56, C['blue'][0], C['blue'][2], 'AUX1', '触发脉冲输出',
                  C['blue'][3], C['blue'][2]))
    b.append('<path d="M270 102 L330 102" fill="none" stroke="%s" stroke-width="1.5" marker-end="url(#ar)"/>'
             % C['blue'][2])
    b.append(_box(334, 74, 250, 56, '#FFFFFF', C['blue'][1], 'SR430 前面板 TRIGGER',
                  '本机自触发（模式 B）', C['blue'][3], C['blue'][2]))

    b.append(_box(70, 156, 200, 56, C['amber'][0], C['amber'][2], 'AUX2', 'PMT 高压控制电压',
                  C['amber'][3], C['amber'][2]))
    b.append('<path d="M270 184 L330 184" fill="none" stroke="%s" stroke-width="1.5" marker-end="url(#ar)"/>'
             % C['amber'][2])
    b.append(_box(334, 156, 250, 56, '#FFFFFF', C['amber'][1], '高压电源 Remote 输入',
                  'AUX2 = 7.24 → −1000 V', C['amber'][3], C['amber'][2]))

    b.append('<rect x="40" y="272" width="600" height="60" rx="12" fill="%s" stroke="%s" stroke-width="0.5"/>'
             % (C['red'][0], C['red'][2]))
    b.append(_txt(62, 298, '这两根线绝不能互换', 14, C['red'][3], 500))
    b.append(_txt(62, 320, 'AUX2 的高压灌进触发电路 = 烧 PMT。插之前看清丝印写的是 AUX1 还是 AUX2。', 13, C['red'][2]))
    return svg('\n  '.join(b), 352, 'AUX1 与 AUX2 接法',
               'AUX1 接前面板 TRIGGER 做自触发；AUX2 接高压电源 Remote 输入控 −1000 V。两者互换会烧 PMT。')


# ================================================================ 图 4 扫描对比
def _scan():
    b = ['<rect x="40" y="20" width="290" height="230" rx="12" fill="%s" stroke="%s" stroke-width="0.5"/>'
         % (C['blue'][0], C['blue'][2])]
    b.append(_txt(185, 48, '波长扫描', 14, C['blue'][3], 500, 'middle'))
    b.append(_txt(185, 68, '§七之一', 12, C['blue'][2], 400, 'middle'))
    y = 100
    for k, v in (('横轴', '波长 nm'), ('单色仪', '一直在动'),
                 ('耗时', '约 2.5 s/点'), ('回答', '哪个波长上有光？')):
        b.append(_txt(62, y, k, 12, C['blue'][2]))
        b.append(_txt(308, y, v, 13, C['blue'][3], 400, 'end'))
        y += 34

    b.append('<rect x="350" y="20" width="290" height="230" rx="12" fill="%s" stroke="%s" stroke-width="0.5"/>'
             % (C['amber'][0], C['amber'][2]))
    b.append(_txt(495, 48, '单波长时间扫描', 14, C['amber'][3], 500, 'middle'))
    b.append(_txt(495, 68, '§七之四', 12, C['amber'][2], 400, 'middle'))
    y = 100
    for k, v in (('横轴', '时间 s'), ('单色仪', '不动，盯一个波长'),
                 ('耗时', '约 1.16 s/点'), ('回答', '光稳不稳、漂不漂')):
        b.append(_txt(372, y, k, 12, C['amber'][2]))
        b.append(_txt(618, y, v, 13, C['amber'][3], 400, 'end'))
        y += 34

    b.append('<rect x="40" y="266" width="600" height="52" rx="12" fill="%s" stroke="%s" stroke-width="0.5"/>'
             % (C['red'][0], C['red'][2]))
    b.append(_txt(62, 294, '两者互斥 —— SR430 同一时刻只能被一个任务独占，程序会自动拦，不用自己记',
                  13, C['red'][2]))
    return svg('\n  '.join(b), 338, '波长扫描与时间扫描对比',
               '波长扫描横轴是波长 nm、约 2.5 秒每点；时间扫描横轴是时间 s、约 1.16 秒每点。两者不能同时跑。')


# ================================================================ 图 5 双进程架构
def _arch():
    b = ['<rect x="40" y="20" width="600" height="118" rx="12" fill="%s" stroke="%s" stroke-width="0.5"/>'
         % (C['blue'][0], C['blue'][2])]
    b.append(_txt(62, 48, '64 位 Python 3.13（系统装的）', 14, C['blue'][3], 500))
    for i, t in enumerate(['sp_gui.py　界面，5 个标签页',
                           'sp_style.py　字号与颜色',
                           'sp_optics.py　光学条件登记']):
        b.append(_txt(62 + i * 190, 80, t, 12, C['blue'][2]))

    b.append('<path d="M340 138 L340 178" fill="none" stroke="#5F5E5A" stroke-width="1.5" '
             'marker-start="url(#ar)" marker-end="url(#ar)"/>')
    b.append(_txt(352, 163, '本机 TCP 47699 / 47653　一行一个 JSON 事件', 12))

    b.append('<rect x="40" y="182" width="600" height="152" rx="12" fill="%s" stroke="%s" stroke-width="0.5"/>'
             % (C['amber'][0], C['amber'][2]))
    b.append(_txt(62, 210, '32 位 Python（py32\\，包里自带，免安装）', 14, C['amber'][3], 500))
    b.append(_txt(62, 240, 'spectro_daemon.py　常驻进程', 13, C['amber'][2]))
    b.append(_txt(62, 264, 'sp_worker.py　　　真正跟仪器说话', 13, C['amber'][2]))
    b.append(_txt(380, 240, '└→ ShamrockCIF.dll　单色仪（USB）', 13, C['amber'][2]))
    b.append(_txt(380, 264, '└→ gpib-32.dll　　　SR430（GPIB）', 13, C['amber'][2]))
    b.append(_txt(62, 302, '两边代码不能互相 import —— 位数不同，import 过去必炸', 12, C['amber'][2]))

    b.append('<rect x="40" y="350" width="600" height="56" rx="12" fill="%s" stroke="%s" stroke-width="0.5"/>'
             % (C['gray'][0], C['gray'][2]))
    b.append(_txt(62, 374, '为什么非要两套', 13, C['gray'][3], 500))
    b.append(_txt(62, 394, '那两个 DLL 都是 32 位的。Windows 规定一个进程内所有 DLL 位数必须一致，'
                           '64 位进程加载不了 32 位 DLL → 只能拆成两个进程。', 12, C['gray'][2]))
    return svg('\n  '.join(b), 426, '双进程架构',
               '界面跑在 64 位 Python，后端跑在自带的 32 位 Python，中间用本机 TCP 通信；两侧不能互相 import。')


# ================================================================ 图 6 界面结构
# ★ 2026-10-23：界面从"按用途分三组"改成**左侧 6 阶段列 + 11 个页签**
#   （rc25–rc29 阶段化导航）⇒ 旧图画的是已经不存在的分组，整张重画。
#   画法：左边一列阶段（按现场流程），右边一行行摆该阶段的页签。
def _tabs():
    b = []
    stages = [
        ('① 仪器模块', 'blue', ['连接与高压', '单色仪与光路', 'SR430 配置']),
        ('② 工作模式', 'purple', ['工作模式']),
        ('③ 体检', 'amber', ['体检']),
        ('④ 采集任务', 'green', ['波长扫描', '时间扫描', '光路监测']),
        ('⑤ 导出数据', 'blue', ['导出']),
        ('⑥ 说明与维护', 'gray', ['服务与配置', '日志与诊断']),
    ]
    y0 = 44
    row = 44
    chip_w, chip_h, gap = 142, 26, 8
    x_chip = 190

    b.append('<rect x="36" y="28" width="140" height="%d" rx="10" fill="#F7F6F2" '
             'stroke="#E3E1DA" stroke-width="0.5"/>' % (row * len(stages) + 6))
    b.append(_txt(44, 22, '阶段列（按现场流程）', 12, '#5F5E5A'))

    for i, (sname, ckey, tabs) in enumerate(stages):
        col = C[ckey]
        y = y0 + i * row
        b.append('<rect x="44" y="%d" width="124" height="32" rx="8" fill="%s" stroke="%s" '
                 'stroke-width="0.5"/>' % (y, col[2], col[2]))
        b.append('<text x="106" y="%d" font-family="%s" font-size="13" font-weight="500" fill="#FFFFFF" '
                 'text-anchor="middle" dominant-baseline="central">%s</text>'
                 % (y + 16, FONT, sname))
        for j, tab in enumerate(tabs):
            x = x_chip + j * (chip_w + gap)
            b.append('<rect x="%d" y="%d" width="%d" height="%d" rx="8" fill="%s" stroke="%s" '
                     'stroke-width="0.5"/>' % (x, y + 3, chip_w, chip_h, col[0], col[2]))
            b.append('<text x="%d" y="%d" font-family="%s" font-size="12" font-weight="500" fill="%s" '
                     'text-anchor="middle" dominant-baseline="central">%s</text>'
                     % (x + chip_w // 2, y + 3 + chip_h // 2, FONT, col[3], tab))

    yb = y0 + row * len(stages) + 14
    b.append(_txt(40, yb, '切阶段只换页签：不丢参数、不打断正在跑的任务', 12, '#5F5E5A'))
    b.append(_txt(40, yb + 20, '「波长扫描」与「时间扫描」不能同时跑：SR430 同一时刻只能被一个任务独占',
                  12, '#A32D2D'))
    return svg('\n  '.join(b), yb + 44, '界面：左侧 6 阶段列 + 11 个页签',
               '左边一列是阶段，从上到下就是现场操作顺序：把仪器调好 → 登记接法 → 体检 → '
               '采数据 → 导出 → 维护。点一个阶段，右边只显示这一步要用的页签。')


FIGURES = {
    'chain': ('信号链路：光是怎么变成数字的', _chain),
    'boot':  ('开机顺序（每次照做）', _boot),
    'aux':   ('AUX1 / AUX2 接法：接错会烧 PMT', _aux),
    'scan':  ('该用哪种扫描', _scan),
    'arch':  ('软件架构：为什么是两个进程', _arch),
    'tabs':  ('界面：左侧 6 阶段列 + 11 个页签', _tabs),
}

# 注入表：(分块, 锚点标题, 'head'|'tail', [(小标题 or None, 图 key)])
#   head = 标题正下方（不加分隔线）
#   tail = 整个小节末尾（下一个**同级或更高级**标题之前；`####` 子节不算边界）
INJECT = [
    ('00_封面与导航.md', '## 一眼看懂这套系统', 'head', [(None, 'chain')]),
    ('00_封面与导航.md', '## 该用哪种扫描', 'head', [(None, 'scan')]),
    ('01_操作.md', '### 三、开机流程（每次照做，约 2 分钟）', 'tail', [('开机顺序（每次照做）', 'boot')]),
    ('01_操作.md', '### 七之三、SR430 配置面板与 AUX 输出（改错会出事故）', 'head',
     [('★ AUX1 / AUX2 接法：接错会烧 PMT', 'aux')]),
    ('03_程序怎么用.md', '### 一、程序是什么', 'head', [(None, 'arch')]),
    ('03_程序怎么用.md', '### 三、界面：左侧阶段列（按现场流程）', 'head', [(None, 'tabs')]),
]


def build_all(out_dir):
    """把所有图落盘成 <out_dir>/<key>.svg，返回 {key: (说明, 文件名)}。"""
    import os
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    out = {}
    for key, (caption, fn) in FIGURES.items():
        name = '%s.svg' % key
        with open(os.path.join(out_dir, name), 'w', encoding='utf-8') as f:
            f.write(fn())
        out[key] = (caption, name)
    return out


if __name__ == '__main__':
    import sys
    d = sys.argv[1] if len(sys.argv) > 1 else '图示'
    r = build_all(d)
    for k, (cap, name) in r.items():
        print('  %-8s -> %s/%s   (%s)' % (k, d, name, cap))
