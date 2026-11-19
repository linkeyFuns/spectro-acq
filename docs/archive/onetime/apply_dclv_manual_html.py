# -*- coding: utf-8 -*-
"""把《光谱仪使用手册.html》里的现行工作点跟到 −10 mV（与 .md 同步）。

按行号 + 关键字断言；图内 SVG 的旧标注不动（那是 10-31 的实测图），
只在图注里写明"图为 −4 mV 时代，工作点已改"。
"""
import io
import sys

P = r'光谱仪使用手册.html'

EDITS = [
    (135, 'v1.2 · 2026-10-31',
     '<p><strong>版本</strong>：v1.3 · 2026-11-04 · DCLV 工作点改 −10 mV'
     '（判峰加"净高/本底 ≥3"闸门；暗底基线重测 487.5 cps）'),
    (545, '读回 DCLV 是不是 −4 mV',
     u'<td>① 读回 DCLV 是不是 −10 mV（−2 mV 落进干扰地板；−4 mV 仍踩在干扰脉冲'
     u'幅度分布最陡处）② 进光光纤有没有<strong>固定住</strong></td>'),
    (549, 'settle ≥2 s 或保持 −4 mV',
     u'<td>先查 CSV 头的 DCLV；−2 mV 下是移波 EMI 瞬态，settle ≥2 s；标准工作点 '
     u'2026-11-04 起为 −10 mV。遮光下仍报"峰"时先看净高/本底：&lt;3 倍一律判突发</td>'),
    (722, '暗本底（HV −1000、DCLV −4 mV',
     u'<td>暗本底（HV −1000、DCLV −10 mV、缝 10、遮光）</td>'),
    (723, '<strong>1.1~1.5 kcps</strong>',
     u'<td><strong>0.45~0.52 kcps</strong></td>'),
    (724, '与缝宽无关；HV 关约 30 cps',
     u'<td>2026-11-04 两遍实测 482 / 493 cps，200–700 nm 全段平直；HV 关的电学底噪'
     u'在 −10 mV 下未测（−4 mV 时 ≈30 cps）</td>'),
    (773, '<strong>DCLV −4 mV 下降沿</strong>',
     u'<td><strong>DCLV −10 mV 下降沿</strong></td>'),
    (2217, 'discscan:start=-0.006',
     'py32\\python.exe -u py32\\sp_client.py &quot;discscan:start=-0.016,stop=-0.002,'
     'step=0.001,nrec=3&quot;'),
    (2262, '<figcaption>阈值响应与工作点</figcaption>',
     u'<figcaption>阈值响应与工作点（图为 2026-10-31 在 −4 mV 定档时的测量；'
     u'2026-11-04 起工作点已改 −10 mV，数值见下表与正文）</figcaption>'),
    (2266, '当前工作点为 <strong>−4 mV</strong>',
     u'当前工作点为 <strong>−10 mV</strong>（2026-11-04 定）：−2 mV 正压在高压引线'
     u'干扰与灯开漫射光的分布内，'),
    (2267, '−4 mV 已落在平台侧',
     u'读数会被几十 kcps 的地板主导；−4 mV 虽已离开漫射光区，但仍踩在干扰脉冲幅度'
     u'分布的最陡处（37 %/mV），暗底随阈值漂移不可复现；−10 mV 斜率 1.8 %/mV、'),
    (2268, '（1.2–1.9 kcps）。阈值太低',
     u'暗底 0.45–0.52 kcps。阈值太低会把大量热噪声/漫射光计进去，太高又会把真信号削掉；'),
    (2282, '<td>−0.006</td>',
     u'<td>−0.016</td>'),
    (2283, '覆盖 −2 与 −4 mV',
     u'<td>DCLV 允许 ±0.300 V；覆盖 −16 ~ −2 mV（含工作点 −10）</td>'),
    (2287, '<td>0.004</td>',
     u'<td>−0.002</td>'),
    (2306, 'discscan_dclv-0.006to0.004V',
     u'  （如 <code>discscan_dclv-0.016to-0.002V_step0.001V_nrec3_20261104093000.csv'
     u'</code>），列：'),
    (2656, '<td><code>discscan_dclv-0.006to0.004V',
     u'<td><code>discscan_dclv-0.016to-0.002V_step0.001V_nrec3_20261104093000.csv</code></td>'),
    (2665, 'dclv-0.006to0.004V',
     u'（<code>dclv-0.016to-0.002V</code>），否则 <code>-0.016--0.002</code> '
     u'人和程序都难切。</p>'),
    (3659, '标准 <code>DCLV = −0.004 V</code>',
     u'<td>标准 <code>DCLV = −0.010 V</code>（−10 mV）。−2 mV 正压在高压引线干扰/'
     u'灯开漫射光的分布内（灯开地板 40–116 kcps、灯关约 2.8 kcps）；−4 mV 暗底 '
     u'1.2–1.9 kcps，但阈值响应在这里斜率 37 %/mV（全曲线最陡）；−10 mV 暗底 '
     u'0.45–0.52 kcps、斜率 1.8 %/mV，同一份扫描内峰/底 强线 287→793、弱线 14→30</td>'),
    (3731, '<td><strong>-0.004 V</strong></td>',
     u'<td><strong>-0.010 V</strong></td>'),
    (3839, '<td>灯关、−4 mV、HV −1000、缝 10</td>',
     u'<td>灯关、−10 mV、HV −1000、缝 10</td>'),
    (3840, '<td><strong>1.2–1.9 kcps</strong></td>',
     u'<td><strong>0.45–0.52 kcps</strong></td>'),
    (3844, '<td>HV 关、−4 mV</td>',
     u'<td>HV 关、−4 mV（−10 mV 下未重测）</td>'),
    (4546, '<strong>−0.004 V（−4 mV）</strong>',
     u'<td><strong>−0.010 V（−10 mV）</strong></td>'),
]


def main():
    lines = io.open(P, encoding='utf-8').read().splitlines()
    for n, key, new in EDITS:
        i = n - 1
        if key not in lines[i]:
            print('✗ 第 %d 行不含 %r：\n   %s' % (n, key, lines[i][:90]))
            return 1
        lines[i] = new
    io.open(P, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
    print('✓ %s：%d 处' % (P, len(EDITS)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
