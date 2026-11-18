# -*- coding: utf-8 -*-
"""把《光谱仪使用手册》等说明书内容做成 7 页技术汇报。

沿用北大红模板的“标题 + 整页图”结构；页面图 2000×1000。
"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import build_debug_ppt as B

B.OUT_DIR = os.path.join(ROOT, '图示', '手册汇报_20261031')
OUT_PPT = os.path.join(ROOT, '光谱仪使用与调试_20261031_汇报.pptx')
TPL = os.path.join(ROOT, '诊断报告_20261031_汇报.pptx')

INK, SUB, MUTE = B.INK, B.SUB, B.MUTE
BLUE_D, BLUE, BLUE_L, BLUE_XL = B.BLUE_D, B.BLUE, B.BLUE_L, B.BLUE_XL
PANEL, BORDER, WHITE = B.PANEL, B.BORDER, B.WHITE
TEAL, AMBER, AMBER_L = B.TEAL, B.AMBER, B.AMBER_L
t, rect, line, card, panel, table = B.t, B.rect, B.line, B.card, B.panel, B.table
svg_open, save = B.svg_open, B.save


def page1():
    p = svg_open()
    p.append(t(60, 62, '把光收进来 → 按波长拆开 → 一个波长一个波长数光子 → 存成 CSV', 26, SUB))
    p.append(t(60, 100, '系统总览与信号链', 30, BLUE_D, True))

    chain = [('光源', '等离子体 / 汞灯'), ('收光 + 光纤', 'SMA · 100 µm'),
             ('单色仪', 'SR-500i · 分光'), ('PMT', 'R928 · 光子→脉冲'),
             ('同轴线', '50 Ω · 送计数'), ('SR430', '甄别 + 1024 bin'),
             ('软件', 'cps / 波长 / CSV')]
    x, y, w, h, gap = 60, 140, 250, 120, 25
    for i, (name, sub) in enumerate(chain):
        xx = x + i * (w + gap)
        p += card(xx, y, w, h, accent=[BLUE, BLUE, BLUE_D, TEAL, AMBER, BLUE_D, MUTE][i])
        p.append(t(xx + w / 2, y + 44, name, 26, BLUE_D, True, 'middle'))
        p.append(t(xx + w / 2, y + 76, sub, 17, SUB, anchor='middle'))
        if i < len(chain) - 1:
            p.append(t(xx + w + 2, y + 62, '→', 28, BLUE, anchor='middle'))

    p += panel(60, 310, 1100, 460, '硬件与现行设置', '数值以数据头/自检读回为准')
    rows = [
        ['部件', '型号 / 设置'],
        ['单色仪', 'Shamrock SR-500i；≤575 nm 用 G1，>575 nm 用 G2'],
        ['PMT', 'Hamamatsu R928；HV −1000 V；Local 手动时人工登记'],
        ['计数单元', 'SR430；GPIB0::8；触发 B（AUX1 自触发）'],
        ['信号线', '50 Ω 同轴，≤1 m；高压引线远离市电与驱动器'],
        ['光路', '入缝 10 µm；出口缝刻度 10；滤光片第 1 位（轮内为空）'],
        ['软件', 'SpectroConsole 1.19.7-rc75；扫描/暗底/时间/阈值'],
    ]
    p += table(84, 380, [220, 800], rows, row_h=54, fs=19, hfs=19)

    p += panel(1200, 310, 740, 460, '能做什么 / 不能做什么', '先把边界说清')
    p.append(t(1224, 390, '可用', 22, TEAL, True))
    p.append(t(1224, 426, '· 200–700 nm OES 光谱；250–550 nm 常规谱', 18, INK))
    p.append(t(1224, 460, '· 逐波长暗底扣减；四锚点波长标定', 18, INK))
    p.append(t(1224, 494, '· 定点长采 / 时间漂移；触发 B 自触发', 18, INK))
    p.append(t(1224, 550, '限制', 22, AMBER, True))
    p.append(t(1224, 586, '· >700 nm 无级次滤光片，鬼线只能查表', 18, INK))
    p.append(t(1224, 620, '· 模式 B 无物理 t=0，不能做寿命/时间分辨', 18, INK))
    p.append(t(1224, 654, '· grating2 暗底未单独测；2×10⁵–2×10⁶ 线性未验', 18, INK))
    p.append(t(1224, 700, '· HV 在 Local 时程序读不到，只能登记', 18, AMBER))
    p.append(t(1224, 744, '一句话：先光路、后参数；数据头是唯一条件。', 18, BLUE_D, True))

    p.append(t(60, 850, '任何一站出问题，后面全变：先看光路与增益，再看阈值与数据头。',
               22, BLUE_D, True))
    p.append(t(60, 892, '对应手册：§一眼看懂这套系统、§四参数速查、§A-8 标准配置。', 18, MUTE))
    return save(p, '页1_系统与链路.svg')


def page2():
    p = svg_open()
    p.append(t(60, 62, '开机不是“打开软件”，而是按顺序确认：光路、增益、触发、基线。', 26, SUB))
    p.append(t(60, 100, '开机与日常检查', 30, BLUE_D, True))

    p += panel(60, 130, 980, 780, '开机六步', '每次照做，约 5 分钟')
    steps = [
        ('1', '单色仪通电 → 电脑开机', '冷启动 30–60 s；隔夜可达 65 s', BLUE),
        ('2', '确认高压接法', 'Local 面板 / Remote 软件；Local 必须登记', AMBER),
        ('3', 'SR430 开机', 'GPIB0::8；上电后读一次配置', BLUE),
        ('4', '一键自检 check', '摆镜 1、DCLV −0.004、BWTH 14、缝 10', TEAL),
        ('5', '登记高压 + 暗底单采', 'HV −1000；暗底 1.1–1.5 kcps', TEAL),
        ('6', '点 546.1 已知线', '≥1×10⁵ cps；低一个量级查光路', BLUE_D),
    ]
    for i, (num, title, sub, col) in enumerate(steps):
        yy = 200 + i * 96
        p.append('<circle cx="110" cy="%d" r="22" fill="%s" stroke="%s" stroke-width="1"/>'
                 % (yy + 28, col[0] if isinstance(col, tuple) else '#EAF2FA', col))
        p.append(t(110, yy + 36, num, 24, BLUE_D, True, 'middle'))
        p.append(t(154, yy + 22, title, 23, INK, True))
        p.append(t(154, yy + 52, sub, 18, SUB))

    p += panel(1070, 130, 870, 440, '判据', '不符先复位，不要先调参数')
    rows = [
        ['检查', '期望'],
        ['出口摆镜', '位置 1（→PMT）'],
        ['入缝 / 出口缝', '10 µm / 刻度 10'],
        ['DCLV / BWTH', '−0.004 / 14'],
        ['暗底（灯关）', '1.1–1.5 kcps'],
        ['546.1 峰', '≥1×10⁵ cps'],
    ]
    p += table(1094, 230, [260, 500], rows, row_h=48, fs=19, hfs=19,
               aligns=['left', 'right'])
    p.append(t(1094, 548, '冷启首采可能饱和（约 40 s 回落）；灯预热 ≥15 min。', 18, AMBER))

    p += panel(1070, 600, 870, 310, '三条红线', '出事代价最高')
    p.append(t(1094, 700, '· 加高压时不碰 PMT 阳极、不拔信号线', 19, INK))
    p.append(t(1094, 736, '· 停长任务只认 terminate；关窗口不会停扫描', 19, INK))
    p.append(t(1094, 772, '· 单色仪断电后摆镜回落 0，开机先查', 19, INK))
    p.append(t(1094, 830, '摆镜 0 时仪器一切正常，读数就是零。', 18, AMBER, True))

    p.append(t(60, 950, '开机顺序的价值：把“没光 / 没增益 / 没触发 / 参数被覆盖”四类问题在采谱前分开。',
               21, BLUE_D, True))
    return save(p, '页2_开机SOP.svg')


def page3():
    p = svg_open()
    p.append(t(60, 62, '固定条件与验收判据必须同时成立；单看谱形不能判“可用”。', 26, SUB))
    p.append(t(60, 100, '标准配置与验收', 30, BLUE_D, True))

    p += panel(60, 130, 900, 720, '固定条件（rc75）', '数据头实时读回')
    rows = [
        ['参数', '标准值', '说明'],
        ['DCLV', '−4 mV', '−2 mV 是干扰/漫射光区'],
        ['出口缝', '10', 'FWHM 0.135–0.143 nm'],
        ['BWTH', '14', '0.3355 s；nrec 1'],
        ['触发', 'B', 'AUX1 自触发，无物理 t=0'],
        ['高压', '−1000 V', 'Local 面板，人工登记'],
        ['摆镜', '1', '断电回落 0'],
        ['光栅', 'G1 / G2', '≤575 / >575 nm'],
        ['滤光片', '第 1 位', '轮内为空；>700 nm 不可信'],
    ]
    p += table(84, 230, [190, 230, 420], rows, row_h=58, fs=19, hfs=19)
    p.append(t(84, 770, '数据头里的 DCLV 是实时读回，不是缓存。', 18, BLUE_D, True))
    p.append(t(84, 800, '10-30 15:12「应用标准配置」曾把 −4 写回 −2；先查谁最后写了参数。', 17, AMBER))

    p += panel(1000, 130, 940, 720, '验收判据（缝 10、−4 mV、灯预热）', '峰高只与同次数据比')
    rows2 = [
        ['指标', '判据'],
        ['暗底（HV −1000、遮光）', '1.1–1.5 kcps'],
        ['546.1 峰', '≥1×10⁵ cps'],
        ['435.8 峰', '2–4×10⁵ cps'],
        ['404.7 峰', '0.8–1.3×10⁵ cps'],
        ['线宽（缝 10）', '0.135–0.143 nm'],
        ['峰位残差', '≤0.02 nm'],
        ['峰 / 远端本底', '>50（主汞线）'],
        ['两遍质心差', '≤0.01 nm'],
    ]
    p += table(1024, 230, [500, 390], rows2, row_h=58, fs=19, hfs=19,
               aligns=['left', 'right'])
    p.append(t(1024, 770, '越界先查上游：条件 → 光路 → 探测 → 电学 → 甄别。', 18, BLUE_D, True))
    p.append(t(1024, 800, '弱线 302/334 的 S/B 仅 4.9×，须定点长采。', 18, SUB))

    p.append(t(60, 900, '验收不是“谱看起来对”，而是条件齐全、两遍一致、判据逐项通过。',
               21, BLUE_D, True))
    p.append(t(60, 938, '对应手册：第一章 §四、标准配置卡 §1–§4。', 17, MUTE))
    return save(p, '页3_配置与验收.svg')


def page4():
    p = svg_open()
    p.append(t(60, 62, '先选对扫描类型，再谈参数；暗底必须在同一条件下测。', 26, SUB))
    p.append(t(60, 100, '采谱、扫描与暗底', 30, BLUE_D, True))

    p += panel(60, 130, 1000, 760, '四种扫描', '一个任务独占 SR430')
    rows = [
        ['类型', '回答什么问题', '典型参数 / 耗时'],
        ['波长扫描', '哪个波长上有光', 'step 0.2–1 nm；601 点 ≈ 24 min'],
        ['时间扫描', '一个波长稳不稳', '1 h / 360 点；每点 ≈1.16 s'],
        ['暗底扫描', '每个波长的暗计数', '200–700 / 1 nm；两遍'],
        ['阈值扫描', '哪个阈值是平台', '−6…+4 mV / 1 mV / nrec 3'],
    ]
    p += table(84, 230, [180, 330, 430], rows, row_h=76, fs=19, hfs=19)
    p.append(t(84, 650, '找线 / 认线一律 ≤0.1 nm；1 nm 只当概览，会漏 404.66。', 19, AMBER, True))
    p.append(t(84, 690, '比强度不要用粗扫：0.05 nm 步长三轮峰高差 98%。', 19, AMBER, True))
    p.append(t(84, 730, '比强度用 tscan 30 s，或 0.02 nm 精扫。', 19, BLUE_D, True))
    p.append(t(84, 776, '扫描配方', 21, BLUE_D, True))
    p.append(t(84, 808, '概览：scan:start=200,stop=800,step=1,nrec=1,bwth=14', 16, INK, font='Consolas'))
    p.append(t(84, 838, '精扫：scan:start=545.9,stop=546.3,step=0.02,settle=1.0', 16, INK, font='Consolas'))
    p.append(t(84, 868, '时间：tscan:wl=546.1,n=360,interval=10,nrec=1,bwth=14', 16, INK, font='Consolas'))

    # 暗底
    p += panel(1100, 130, 840, 430, '暗底：两遍 → 平滑 → 扣减', '200–700 nm / 1 nm')
    steps = [('①', '遮光 + 同条件'), ('②', 'darkscan 两遍'),
             ('③', '25 nm 中位 + 均值对齐'), ('④', 'scan bg_sub=scan')]
    for i, (num, txt) in enumerate(steps):
        y = 240 + i * 68
        p += card(1124, y, 790, 54, accent=[MUTE, BLUE, TEAL, TEAL][i])
        p.append(t(1148, y + 35, num + ' ' + txt, 19, INK, True))
    p.append(t(1124, 540, '正式基线：1236 / 1243 cps → 平滑 1243 cps。', 18, BLUE_D, True))

    p += panel(1100, 590, 840, 300, '暗底扣减闭环', '灯关、200–700 / 10 nm')
    p.append(t(1124, 690, '51/51 点、0 失败；原始中位 1320 cps。', 18, INK))
    p.append(t(1124, 728, '扣后净值中位 +99 / 均值 +46 / SD 167。', 18, INK))
    p.append(t(1124, 766, '47/51 点在 ±300 cps 内 → 无系统偏置。', 18, INK))
    p.append(t(1124, 812, '逐点起伏 10.9%（非泊松）→ 正式基线必须平滑。', 18, AMBER, True))
    p.append(t(1124, 848, '−2 mV / 缝 ≠10 会告警；grating2 暗底未单独测。', 18, AMBER))

    p.append(t(60, 930, '顺序：先测暗底 → 再采谱 → 最后扣减；不要先采谱再补基线。',
               20, BLUE_D, True))
    return save(p, '页4_采谱与暗底.svg')


def page5():
    p = svg_open()
    p.append(t(60, 62, '峰位靠标定表，线宽靠出口缝；换缝后旧修正量不能继续用。', 26, SUB))
    p.append(t(60, 100, '波长标定与缝宽', 30, BLUE_D, True))

    p += panel(60, 130, 980, 760, '四锚点标定（缝 10）', '只取单峰、对称的线')
    rows = [
        ['锚点 / nm', '残差 / nm', '用途'],
        ['313.155', '−0.002', 'G1'],
        ['404.656', '−0.002', 'G1'],
        ['435.833', '−0.003', 'G1'],
        ['546.074', '+0.007', 'G1'],
    ]
    p += table(84, 230, [220, 220, 300], rows, row_h=58, fs=19, hfs=19)
    p.append(t(84, 560, 'G2 577/579：−0.012/−0.017、−0.020/−0.028；580 nm 以上未独立验证。', 18, SUB))
    p.append(t(84, 610, '253.65：自吸收双峰；365.02：旁 0.4 nm 伴峰 → 不作锚点。', 18, AMBER, True))
    p.append(t(84, 670, '步骤：中心 ±0.4 nm / 0.02 nm；中心 ±0.3 nm 以外取远端背景；', 18, INK))
    p.append(t(84, 706, '算质心或读峰位；四条同号同量 → 整体平移。', 18, INK))
    p.append(t(84, 766, '改表前备份；改后复测四条线，残差 ≤0.02 nm 才算完成。', 18, BLUE_D, True))

    p += panel(1080, 130, 860, 430, '出口缝：10 是唯一标准', '换缝后必须重锚')
    rows2 = [
        ['刻度', 'FWHM', '峰高'],
        ['25', '0.32 nm', '100%（历史）'],
        ['10', '0.135–0.143 nm', '60–70%'],
    ]
    p += table(1104, 230, [150, 320, 250], rows2, row_h=70, fs=20, hfs=20)
    p.append(t(1104, 540, '刻度 25 仅用于历史数据；当前标定表只对 10 有效。', 18, SUB))

    p += panel(1080, 590, 860, 300, '线宽与峰位', '量线宽用 ≤0.02 nm')
    p.append(t(1104, 700, '0.1 nm 步长会把 0.32 nm 量成 0.26 nm。', 19, INK))
    p.append(t(1104, 740, '换缝会改变线形质心：旧 −0.045 / +0.085 不得叠加。', 19, AMBER, True))
    p.append(t(1104, 790, '>575 nm 以 G2 为准；G1 在该段残差 −0.11 nm 属预期。', 18, INK))
    p.append(t(1104, 826, '双光栅拼接 577 nm：G2/G1 ≈1.19（两遍差 2.4%）。', 18, INK))

    p.append(t(60, 930, '标定的完成定义：残差合格、两遍一致、换缝/动光路后可复现。',
               20, BLUE_D, True))
    return save(p, '页5_标定与缝宽.svg')


def page6():
    p = svg_open()
    p.append(t(60, 62, '三个最容易被误读的现象：暗底噪声、固定伪峰、触发丢点。', 26, SUB))
    p.append(t(60, 100, '噪声、伪峰与触发', 30, BLUE_D, True))

    # 暗底
    p += panel(60, 130, 580, 780, '暗底：非泊松', 'B1：200–700 nm / 1 nm / 两遍')
    xs1, ys1 = B.load_dark(B.DARK1)
    xs2, ys2 = B.load_dark(B.DARK2)
    smooth = [v - 21.1 for v in B.moving_median(ys2, 25)]
    p += B.line_chart(90, 210, 520, 280, 200, 700, 0, 2000,
                      [([(a, b) for a, b in zip(xs1, ys1)], B.BLUE_L, 1.2, None, 0.5),
                       ([(a, b) for a, b in zip(xs2, ys2)], B.BLUE, 1.2, None, 0.4),
                       ([(a, b) for a, b in zip(xs2, smooth)], BLUE_D, 4, None, 1.0)],
                      [200, 300, 400, 500, 600, 700], [0, 500, 1000, 1500, 2000],
                      '', fs=13)
    p.append(t(84, 560, 'r1 / r2：1236 / 1243 cps', 19, INK))
    p.append(t(84, 598, '逐点差中位 10.9%，非泊松', 19, INK))
    p.append(t(84, 636, '去趋势 SD 167–176；泊松仅 61', 19, INK))
    p.append(t(84, 690, '正式基线：25 nm 中位 + 均值对齐', 18, BLUE_D, True))
    p.append(t(84, 726, '不锁波长；无 >2× 尖峰', 18, SUB))
    p.append(t(84, 790, 'grating2 暗底未单独测', 18, AMBER, True))

    # 伪峰
    p += panel(680, 130, 600, 780, '伪峰：先分两类', '光学鬼线 vs −2 mV EMI')
    rows = [
        ['鬼线 / nm', '来源'],
        ['507.3', '2×253.65'],
        ['730.0', '2×365'],
        ['760.9', '3×253.65'],
        ['809.3', '2×404.66'],
        ['871.7', '2×435.8'],
    ]
    p += table(704, 210, [210, 300], rows, row_h=48, fs=19, hfs=19)
    p.append(t(704, 560, '判据：位置 ≈ k × 已知强线，换光栅不消失。', 18, INK))
    p.append(t(704, 600, '700 nm 以上无级次滤光 → 不可用。', 18, AMBER, True))
    p.append(t(704, 660, '六窗口（301/329/368/378/409/527）只在 −2 mV；', 18, INK))
    p.append(t(704, 700, '灯关仍现、settle ≥2 s 消失 → 移波 EMI。', 18, AMBER, True))
    p.append(t(704, 750, '处置：保持 −4 mV；−2 mV 下每点弃首条。', 18, BLUE_D, True))

    # 触发
    p += panel(1320, 130, 620, 780, '触发：接触是主因', '失败率 / 60 点，不重试')
    labels = ['基线', '推紧 BNC', '75 Ω 线']
    vals = [28, 10, 6.7]
    p += B.hbar(1340, 220, 580, 300, labels, vals, 32, '%',
                label_w=170, highlight=(1, 2), bar_h=34, gap=34, fs=18)
    p += card(1340, 560, 540, 84, accent=TEAL)
    p.append(t(1364, 596, '重试 2 次 / 0.2 s', 18, SUB))
    p.append(t(1364, 628, '101/101 零缺失', 24, TEAL, True))
    p.append(t(1340, 680, '75 Ω 与 50 Ω 重插后 8.9% 无统计差异。', 17, SUB))
    p.append(t(1340, 714, '决定因素是插接接触，不是阻抗。', 17, SUB))
    p.append(t(1340, 770, '残留 2–3%：保留 failN，不静默插值。', 18, AMBER, True))

    p.append(t(60, 930, '共同点：先用对照实验定性，再决定是否改参数；单次现象不进入结论。',
               20, BLUE_D, True))
    return save(p, '页6_噪声伪峰触发.svg')


def page7():
    p = svg_open()
    p.append(t(60, 62, '先按现象索引，再按 L1–L7 查上游；三件套足以定性大多数问题。', 26, SUB))
    p.append(t(60, 100, '故障排查与安全', 30, BLUE_D, True))

    p += panel(60, 130, 1120, 770, 'S1–S10 症状索引', '详细判据见调试说明书 §4')
    rows = [
        ['#', '现象', '30 秒内首查'],
        ['S1', '完全没有计数', '摆镜、高压、SCAN?'],
        ['S2', '比平时低一个量级', '出口缝、预热、光纤'],
        ['S3', '同条件两遍差很多', '阈值曲线、pb/tot'],
        ['S4', '峰位偏', '四线残差、缝、步长'],
        ['S5', '线宽不对 / 平顶', '出口缝、扫描步长'],
        ['S6', '多出峰', 'k×λ₀、关灯、DCLV'],
        ['S7', '扫描丢点 / 中断', 'failN、触发插接、retry'],
        ['S8', '暗底高 / 扣减异常', '条件头、灯关、−2 mV'],
        ['S9', '数据看着对但不可比', '数据头、高压登记、谁写参数'],
        ['S10', '饱和 / 突发', 'peak_bin、cps、pb/tot'],
    ]
    p += table(84, 210, [90, 380, 560], rows, row_h=52, fs=18, hfs=18,
               aligns=['center', 'left', 'left'])
    p.append(t(84, 820, '先取三件套：check 输出 + 546.1 读数 + 一次 discscan。', 20, BLUE_D, True))

    p += panel(1220, 130, 720, 400, '排查顺序', '上游优先，不按元件可疑度')
    steps = [('L1 光路', '摆镜 / 缝 / 滤光片'), ('L2 探测', '暗计数 / 高压'),
             ('L3 电学', '分段隔离'), ('L4 甄别', '阈值曲线'),
             ('L5 数字化', '饱和 / 突发'), ('L6 软件', '标定 / 步长'),
             ('L7 数据', '条件头')]
    for i, (a, b) in enumerate(steps):
        y = 230 + i * 42
        p.append(t(1244, y, a, 18, BLUE_D, True))
        p.append(t(1370, y, b, 18, INK))

    p += panel(1220, 560, 720, 340, '安全与禁忌', '先读再动手')
    p.append(t(1244, 660, '· 高压下不碰阳极、不拔信号线', 18, INK))
    p.append(t(1244, 696, '· 不停 terminate 不关窗口', 18, INK))
    p.append(t(1244, 732, '· 摆镜断电回落 0，开机先查', 18, INK))
    p.append(t(1244, 768, '· 换光栅不要用 optics:grating=', 18, INK))
    p.append(t(1244, 804, '· 标定表只读，改前备份', 18, INK))
    p.append(t(1244, 850, '异常先停光、降高压，再查原因。', 18, AMBER, True))

    p.append(t(60, 940, '排障的终点不是“仪器好了”，而是同一判据下可复现。', 20, BLUE_D, True))
    return save(p, '页7_排障与安全.svg')


def build_ppt(pngs, titles):
    import shutil
    import win32com.client as w
    if os.path.exists(OUT_PPT):
        os.remove(OUT_PPT)
    shutil.copyfile(TPL, OUT_PPT)
    app = w.Dispatch('PowerPoint.Application')
    pres = app.Presentations.Open(OUT_PPT, ReadOnly=False, Untitled=False,
                                  WithWindow=False)
    assert pres.Slides.Count == len(pngs), (pres.Slides.Count, len(pngs))
    for i, (png, title) in enumerate(zip(pngs, titles), 1):
        s = pres.Slides.Item(i)
        s.Shapes.Title.TextFrame.TextRange.Text = '%d %s' % (i, title)
        for sh in list(s.Shapes):
            if sh.Type == 13:
                sh.Delete()
        s.Shapes.AddPicture(os.path.abspath(png), False, True,
                            39.6, 79.2, 880.8, 440.4)
    pres.Save()
    print('SAVED', OUT_PPT, flush=True)
    os._exit(0)


def main():
    os.makedirs(B.OUT_DIR, exist_ok=True)
    pages = [page1(), page2(), page3(), page4(), page5(), page6(), page7()]
    titles = ['系统总览与信号链', '开机与日常检查', '标准配置与验收',
              '采谱、扫描与暗底', '波长标定与缝宽', '噪声、伪峰与触发',
              '故障排查与安全']
    pngs = []
    for svg, title in zip(pages, titles):
        png = os.path.splitext(svg)[0] + '.png'
        B.render(svg, png)
        pngs.append(png)
        print('rendered', png)
    build_ppt(pngs, titles)


if __name__ == '__main__':
    main()
