# -*- coding: utf-8 -*-
"""PoC-1 / PoC-5（字体部分）验证脚本 —— 不是产品实现。

目的（对应 P1技术栈选型评估_20261112.md §7）：
  1. 断网重建的专属环境里能否 import numpy/scipy/matplotlib；
  2. 能否画出带 ±1σ 泊松不确定度带的光谱图（PNG + 矢量 PDF）；
  3. 中文与 Unicode λ / ⁻¹ 混排是否缺字（已知坑：不要用 mathtext 混排）。

纪律：只用**合成数据**，不读任何真实实验文件；固定随机种子保证可复现；
不写工作区以外的路径；输出全部落在脚本所在 poc/ 目录。
"""
import json
import logging
import os
import sys
import warnings

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))

# ---- 收集字体/字形告警（matplotlib 走 logging，部分库走 warnings） ----
log_msgs = []


class Capture(logging.Handler):
    def emit(self, record):
        log_msgs.append('%s: %s' % (record.name, record.getMessage()))


_handler = Capture()
logging.getLogger().addHandler(_handler)
logging.getLogger().setLevel(logging.WARNING)

py_warnings = []

# ---- 学术版式：与 tools/plot_spectrum.py 同口径 ----
# font.family 必须直接给 list 才会触发逐字形回退；写字符串会让中文全变方框。
plt.rcParams.update({
    'font.family': ['Arial', 'Microsoft YaHei', 'SimHei', 'DejaVu Sans'],
    'mathtext.fontset': 'dejavusans',
    'axes.unicode_minus': True,
    'font.size': 9,
    'axes.labelsize': 10,
    'axes.titlesize': 10.5,
    'xtick.labelsize': 8.5,
})

rng = np.random.default_rng(20261112)
WINDOW_S = 0.335544          # 与现有 BWTH=14 采样窗同口径
STEP_NM = 0.5
wl = np.arange(390.0, 700.0 + 1e-9, STEP_NM)

# 合成谱：平坦本底 + 三条高斯发射线（不指认、不与实测数据混淆）
rate = np.full(wl.shape, 60.0)
for center, height, width in ((394.4, 5200.0, 0.9),
                              (435.8, 3100.0, 1.2),
                              (486.1, 1800.0, 0.7)):
    rate += height * np.exp(-0.5 * ((wl - center) / width) ** 2)

expected_counts = np.maximum(rate * WINDOW_S, 1.0)
counts = rng.poisson(expected_counts).astype(float)
cps = counts / WINDOW_S
# 泊松：σ(cps) = cps / √N；N=0 时不伪造，标为 0 并单独计数
sigma = np.divide(cps, np.sqrt(np.maximum(counts, 1.0)),
                  out=np.zeros_like(cps), where=counts > 0)

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter('always')
    fig, ax = plt.subplots(figsize=(7.2, 3.6), dpi=300)
    ax.fill_between(wl, cps - sigma, cps + sigma, color='#85B7EB', alpha=0.45,
                    linewidth=0, label=u'±1σ 计数统计不确定度')
    ax.plot(wl, cps, color='#185FA5', linewidth=0.8, label=u'计数率 cps')
    # 中文 + Unicode λ / ⁻¹：按既有修法，不用 mathtext 混排
    ax.set_title(u'合成光谱（非实测）· 计数统计不确定度 ±1σ')
    ax.set_xlabel(u'波长 λ / nm')
    ax.set_ylabel(u'计数率 / cps')
    # ⁻¹ 放在横排文本里测字形，避免 y 轴旋转标签里的竖排括号
    ax.text(0.99, 0.02, u'λ⁻¹ 为波数单位', transform=ax.transAxes,
            ha='right', va='bottom', fontsize=8)
    for center in (394.4, 435.8, 486.1):
        i = int(np.argmin(np.abs(wl - center)))
        ax.annotate(u'%.1f ± %.2f nm' % (wl[i], STEP_NM / 2.0),
                    xy=(wl[i], cps[i]), xytext=(0, 12),
                    textcoords='offset points', ha='center', fontsize=8)
    ax.legend(frameon=False, fontsize=8)
    ax.set_xlim(390, 700)
    ax.set_ylim(bottom=0)
    ax.grid(alpha=0.2, linewidth=0.4)
    fig.tight_layout()
    png = os.path.join(HERE, 'poc1_spectrum.png')
    pdf = os.path.join(HERE, 'poc1_spectrum.pdf')
    fig.savefig(png, dpi=300)
    fig.savefig(pdf)
    plt.close(fig)
    py_warnings = [str(w.message) for w in caught]

glyph = [m for m in log_msgs + py_warnings
         if 'glyph' in m.lower() or 'missing from font' in m.lower()
         or 'missing glyph' in m.lower()]

result = {
    'status': 'ok',
    'python': sys.version.split()[0],
    'numpy': np.__version__,
    'matplotlib': matplotlib.__version__,
    'points': int(wl.size),
    'step_nm': STEP_NM,
    'window_s': WINDOW_S,
    'png': os.path.basename(png),
    'png_bytes': os.path.getsize(png),
    'pdf': os.path.basename(pdf),
    'pdf_bytes': os.path.getsize(pdf),
    'log_messages': log_msgs,
    'python_warnings': py_warnings,
    'glyph_warnings': glyph,
    'glyph_warning_count': len(glyph),
}
with open(os.path.join(HERE, 'poc1_result.json'), 'w', encoding='utf-8') as f:
    json.dump(result, f, ensure_ascii=False, indent=1)
print(json.dumps(result, ensure_ascii=False))
