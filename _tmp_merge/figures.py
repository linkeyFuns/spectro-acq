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
# ★ 2026-10-23：界面从"按用途分三组"改成**左侧 6 阶段列 + 12 个页签**
#   （rc25–rc29 阶段化导航）⇒ 旧图画的是已经不存在的分组，整张重画。
#   画法：左边一列阶段（按现场流程），右边一行行摆该阶段的页签。
def _tabs():
    b = []
    stages = [
        ('① 仪器模块', 'blue', ['连接与高压', '单色仪与光路', 'SR430 配置']),
        ('② 工作模式', 'purple', ['工作模式']),
        ('③ 测试', 'amber', ['测试']),
        ('④ 采集任务', 'green', ['波长扫描', '时间扫描', '光路监测']),
        ('⑤ 导出数据', 'blue', ['导出']),
        ('⑥ 说明与维护', 'gray', ['说明', '服务与配置', '日志与诊断']),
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
    return svg('\n  '.join(b), yb + 44, '界面：左侧 6 阶段列 + 12 个页签',
               '左边一列是阶段，从上到下就是现场操作顺序：把仪器调好 → 登记接法 → 测试 → '
               '采数据 → 导出 → 维护。点一个阶段，右边只显示这一步要用的页签。')


# ================================================================ 图 7 阈值响应与工作点
def _thresh():
    b = []
    # 左：阈值响应示意
    x0, y0, w, h = 50, 46, 360, 200
    b.append('<rect x="30" y="26" width="400" height="240" rx="10" fill="#FFFFFF" stroke="%s" stroke-width="0.5"/>'
             % C['gray'][1])
    b.append(_txt(48, 50, '阈值响应（有光）', 14, C['blue'][3], 500))
    b.append('<path d="M%d %d L%d %d M%d %d L%d %d" stroke="%s" stroke-width="1"/>'
             % (x0, y0 + h, x0 + w, y0 + h, x0, y0, x0, y0 + h, C['gray'][2]))
    # 曲线：x 从 +4 到 -6（向右更负）
    pts = [(4, 0), (2, 0.5), (0, 2), (-1, 8), (-2, 96), (-3, 24), (-4, 8), (-5, 3), (-6, 1.5)]
    def X(v):
        return x0 + (4 - v) / 10.0 * w
    def Y(v):
        return y0 + h - v / 110.0 * h
    path = ' '.join('%s,%s' % (X(v), Y(c)) for v, c in pts)
    b.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="2.5"/>'
             % (path, C['blue'][2]))
    b.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-dasharray="4,4"/>'
             % (X(-2), y0, X(-2), y0 + h, C['red'][2]))
    b.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-dasharray="4,4"/>'
             % (X(-4), y0, X(-4), y0 + h, C['green'][2]))
    b.append(_txt(X(-2) + 4, y0 + 16, '−2 mV 峰顶', 12, C['red'][3], 500))
    b.append(_txt(X(-4) + 4, y0 + 16, '−4 mV 平台', 12, C['green'][3], 500))
    for v in (4, 2, 0, -2, -4, -6):
        b.append(_txt(X(v), y0 + h + 18, '%+d' % v, 11, C['gray'][2], anchor='middle'))
    b.append(_txt(x0 + w // 2, y0 + h + 36, 'DCLV / mV（向右更负）', 11, C['gray'][2],
                  anchor='middle'))
    # 右：读数对照
    b.append(_txt(452, 50, '关键读数', 14, C['blue'][3], 500))
    rows = [('−2 mV，灯开', '40–116 kcps', C['red']),
            ('−2 mV，灯关', '≈2.8 kcps', C['red']),
            ('−4 mV，灯关', '1.2–1.9 kcps', C['green']),
            ('−4 mV，HV 关', '≈30 cps', C['green'])]
    for i, (k, v, c) in enumerate(rows):
        yy = 78 + i * 40
        b.append('<rect x="452" y="%d" width="196" height="30" rx="5" fill="%s" stroke="%s" stroke-width="0.5"/>'
                 % (yy, c[0], c[1]))
        b.append(_txt(462, yy + 20, k, 11, c[3]))
        b.append(_txt(636, yy + 20, v, 11, c[3], 500, 'end'))
    b.append(_txt(40, 292, '−4 mV 已进入平台，读数不再随 0.5 mV 偏置大幅变化；−2 mV 正压在干扰/漫射光分布内。',
                  12, C['blue'][3]))
    return svg('\n  '.join(b), 312, '阈值响应与工作点',
               'DCLV 从 +4 扫到 −6 mV 的计数率示意：−2 mV 是峰顶，−4 mV 是平台侧；右下给出灯开/灯关、−2/−4 mV 的读数对照。')


# ================================================================ 图 8 症状判别
def _diag():
    b = []
    b.append(_box(24, 140, 110, 54, C['gray'][0], C['gray'][2], '出现异常', None, C['gray'][3]))
    items = [('没计数', '摆镜 / 高压 / 触发', C['blue']),
             ('低一个量级', '缝 / 预热 / 光纤', C['amber']),
             ('两遍差很多', '阈值曲线 / pb / 条件头', C['red']),
             ('多出峰', 'kλ0 / 关灯 / DCLV', C['purple']),
             ('丢点 / 中断', '插接 / retry / failN', C['green'])]
    for i, (title, sub, col) in enumerate(items):
        yy = 20 + i * 62
        b.append('<path d="M134 167 L160 167 L160 %d L178 %d" fill="none" stroke="%s" stroke-width="1.2" marker-end="url(#ar)"/>'
                 % (yy + 24, yy + 24, col[2]))
        b.append(_box(180, yy, 240, 48, col[0], col[2], title, sub, col[3], col[2]))
        # 右侧首查
        b.append(_txt(440, yy + 22, '首查：', 12, C['gray'][2], 500))
        b.append(_txt(440, yy + 40, {
            '没计数': 'check 摆镜、HV、SCAN?',
            '低一个量级': '出口缝、灯预热、光纤',
            '两遍差很多': 'discscan、pb/tot、数据头',
            '多出峰': '整数倍、关灯、settle',
            '丢点 / 中断': 'BNC、retry、文件尾行',
        }[title], 12, col[3]))
    b.append('<rect x="24" y="336" width="628" height="38" rx="8" fill="%s" stroke="%s" stroke-width="0.5"/>'
             % (C['blue'][0], C['blue'][1]))
    b.append(_txt(42, 360, '先取三件套：check 输出 + 546.1 读数 + 一次 discscan；没有这三样，讨论只能停留在猜测。',
                  12, C['blue'][3], 500))
    return svg('\n  '.join(b), 390, '症状判别树',
               '异常先分五类：没计数、低一个量级、两遍差很多、多出峰、丢点中断；每类给 30 秒内首查项。')


# ================================================================ 图 9 四锚点标定
def _calib():
    b = []
    # 上：锚点位置
    x0, y0, w = 40, 66, 600
    b.append(_txt(40, 28, '真实线（可作锚点）', 13, C['blue'][3], 500))
    b.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="1"/>'
             % (x0, y0, x0 + w, y0, C['gray'][2]))
    def X(v):
        return x0 + (v - 240) / 340.0 * w
    anchors = [(313.155, '313.155'), (404.656, '404.656'),
               (435.833, '435.833'), (546.074, '546.074')]
    for v, lab in anchors:
        b.append('<line x1="%s" y1="%d" x2="%s" y2="%d" stroke="%s" stroke-width="2"/>'
                 % (X(v), y0 - 8, X(v), y0 + 8, C['blue'][2]))
        b.append(_txt(X(v), y0 + 30, lab, 11, C['blue'][3], 500, 'middle'))
    for v, lab in [(253.65, '253.65\n双峰'), (365.02, '365.02\n伴峰')]:
        b.append(_txt(X(v), y0 - 18, '×', 15, C['red'][2], 700, 'middle'))
        b.append(_txt(X(v), y0 + 48, lab, 10, C['red'][2], 400, 'middle'))
    b.append(_txt(x0, y0 + 78, '253.65 自吸收成双峰、365.02 旁 0.4 nm 有伴峰 ⇒ 不作锚点。', 11,
                  C['red'][3]))
    # 下：残差
    bx, by, bw, bh = 70, 186, 540, 70
    b.append(_txt(40, 168, '四锚点残差（缝 10，判据 ±0.02 nm）', 13, C['blue'][3], 500))
    b.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s" stroke="%s" stroke-width="0.5"/>'
             % (bx, by, bw, bh, C['green'][0], C['green'][1]))
    b.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="1"/>'
             % (bx, by + bh // 2, bx + bw, by + bh // 2, C['gray'][2]))
    vals = [-0.002, -0.002, -0.003, 0.007]
    for i, v in enumerate(vals):
        cx = bx + bw * (i + 0.5) / 4.0
        cy = by + bh / 2 - v / 0.02 * (bh / 2)
        b.append('<circle cx="%s" cy="%s" r="5" fill="%s"/>' % (cx, cy, C['blue'][2]))
        b.append(_txt(cx, cy - 10, '%+.3f' % v, 11, C['blue'][3], 500, 'middle'))
        b.append(_txt(cx, by + bh + 18, ['313', '404', '435', '546'][i], 10,
                      C['gray'][2], anchor='middle'))
    b.append(_txt(bx - 8, by + 8, '+0.02', 10, C['green'][3], anchor='end'))
    b.append(_txt(bx - 8, by + bh - 2, '−0.02', 10, C['green'][3], anchor='end'))
    b.append(_txt(40, 304, 'G2 577/579：−0.012/−0.017、−0.020/−0.028 nm；580 nm 以上未独立验证。',
                  11, C['gray'][2]))
    return svg('\n  '.join(b), 322, '波长标定：四锚点与残差',
               '313.155 / 404.656 / 435.833 / 546.074 四条单峰作锚点，253.65 与 365.02 不作锚点；残差落在 ±0.02 nm 带内。')


# ================================================================ 图 10 级次鬼线
def _ghost():
    b = []
    x0, y0, w = 40, 92, 600
    b.append(_txt(40, 26, '真实汞线（基频）', 12, C['blue'][3], 500))
    b.append(_txt(40, 48, '级次鬼线（k × λ₀）', 12, C['amber'][3], 500))
    b.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="1"/>'
             % (x0, y0, x0 + w, y0, C['gray'][2]))
    def X(v):
        return x0 + (v - 200) / 700.0 * w
    real = [(253.65, '253.65', 'middle', -14), (365.0, '365.0', 'middle', -14),
            (404.66, '404.66', 'end', -30), (435.83, '435.83', 'start', -30)]
    for v, lab, anc, dy in real:
        b.append('<line x1="%s" y1="%d" x2="%s" y2="%d" stroke="%s" stroke-width="2"/>'
                 % (X(v), y0 - 8, X(v), y0 + 8, C['blue'][2]))
        b.append(_txt(X(v), y0 + dy, lab, 10, C['blue'][3], 500, anc))
    ghosts = [(507.3, '2×253.65', 24), (730.0, '2×365', 42), (760.9, '3×253.65', 24),
              (809.3, '2×404.66', 42), (871.7, '2×435.83', 24)]
    for i, (v, lab, dy) in enumerate(ghosts):
        b.append('<line x1="%s" y1="%d" x2="%s" y2="%d" stroke="%s" stroke-width="2" stroke-dasharray="3,3"/>'
                 % (X(v), y0 - 8, X(v), y0 + 8, C['amber'][2]))
        b.append(_txt(X(v), y0 + dy, lab, 10, C['amber'][3], 400, 'middle'))
    b.append('<rect x="%s" y="%d" width="%s" height="%d" fill="%s" opacity="0.35"/>'
             % (X(700), y0 - 22, X(900) - X(700), 70, C['amber'][0]))
    b.append(_txt(X(700) + 8, y0 - 4, '700 nm 以上：无级次滤光片', 11, C['amber'][3], 500))
    for v in (200, 300, 400, 500, 600, 700, 800, 900):
        b.append('<line x1="%s" y1="%d" x2="%s" y2="%d" stroke="%s" stroke-width="1"/>'
                 % (X(v), y0, X(v), y0 + 6, C['gray'][2]))
        b.append(_txt(X(v), y0 + 66, '%d' % v, 10, C['gray'][2], anchor='middle'))
    b.append(_txt(x0 + w // 2, y0 + 90, '波长 / nm', 11, C['gray'][2], anchor='middle'))
    b.append(_txt(40, y0 + 120, '判据：位置 ≈ k × 已知强线，换光栅不消失 ⇒ 鬼线；可信区间 200–700 nm。',
                  12, C['blue'][3]))
    return svg('\n  '.join(b), 300, '级次鬼线',
               '汞线 253.65/365/404.66/435.83 nm 的 2 次、3 次衍射落在 507–872 nm；700 nm 以上无级次滤光片，数据不可用。')


# ================================================================ 图 11 暗底流程
def _dark():
    b = []
    steps = [('① 遮光 + 同条件', 'HV −1000 / DCLV −4 / 缝 10', C['gray']),
             ('② darkscan 两遍', '200–700 nm / 1 nm', C['blue']),
             ('③ 25 nm 中位平滑', '+ 均值对齐 1243 cps', C['blue']),
             ('④ 正式基线', '暗本底扫描基线.csv', C['green']),
             ('⑤ 扫描扣减', 'scan:...,bg_sub=scan', C['green']),
             ('⑥ 验收', '净值中位 ≈0，SD ~167', C['amber'])]
    for i, (title, sub, col) in enumerate(steps):
        yy = 24 + i * 54
        b.append('<circle cx="46" cy="%d" r="13" fill="%s" stroke="%s" stroke-width="0.5"/>'
                 % (yy + 22, col[0], col[2]))
        b.append('<text x="46" y="%d" font-family="%s" font-size="11" font-weight="500" fill="%s" '
                 'text-anchor="middle" dominant-baseline="central">%d</text>'
                 % (yy + 22, FONT, col[3], i + 1))
        b.append('<rect x="74" y="%d" width="560" height="44" rx="7" fill="#FFFFFF" stroke="%s" stroke-width="0.5"/>'
                 % (yy, col[2]))
        b.append(_txt(92, yy + 18, title, 12, col[3], 500))
        b.append(_txt(92, yy + 34, sub, 11, C['gray'][2]))
        if i < len(steps) - 1:
            b.append(_arw(46, yy + 36, yy + 52, col[2]))
    b.append(_txt(40, 368, 'rc75 守卫：暗底启动检查 DCLV 与出口缝；−2 mV 或缝 ≠10 会告警，饱和点跳过。',
                  11, C['amber'][3]))
    return svg('\n  '.join(b), 392, '暗底基线与扣减流程',
               '遮光同条件测两遍，25 nm 中位平滑并均值对齐到 1243 cps，写正式基线；扫描时 bg_sub=scan 逐波长扣减，净值验收。')


FIGURES = {
    'chain': ('信号链路：光是怎么变成数字的', _chain),
    'boot':  ('开机顺序（每次照做）', _boot),
    'aux':   ('AUX1 / AUX2 接法：接错会烧 PMT', _aux),
    'scan':  ('该用哪种扫描', _scan),
    'arch':  ('软件架构：为什么是两个进程', _arch),
    'tabs':  ('界面：左侧 6 阶段列 + 12 个页签', _tabs),
    'thresh': ('阈值响应与工作点', _thresh),
    'diag':  ('症状判别树', _diag),
    'calib': ('波长标定：四锚点与残差', _calib),
    'ghost': ('级次鬼线', _ghost),
    'dark':  ('暗底基线与扣减流程', _dark),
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
    ('00_封面与导航.md', '## 出问题先看这里', 'head', [(None, 'diag')]),
    ('01_操作.md', '### 七、每次实验前：Hg 灯波长检查（必做）', 'tail',
     [('四锚点与残差判据', 'calib')]),
    ('01_操作.md', '#### 暗本底：两类基线，按场景选（★ 2026-10-07 重构）', 'tail',
     [('暗底流程与正式基线', 'dark')]),
    ('01_操作.md', '### 七之三b、鉴别器阈值扫描：找计数平台（★ rc61）', 'head',
     [(None, 'thresh')]),
    ('01_操作.md', '#### 高阶鬼峰（长波段必看）', 'tail', [(None, 'ghost')]),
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
