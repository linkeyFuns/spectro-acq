# -*- coding: utf-8 -*-
"""2026-11-05 光谱仪检查汇报（北大模板 / 16:9 / 原生可编辑）。

数据来源：今天的监测 CSV、nrec 对照日志、hgcheck 与可用性测量。
"""
import csv
import io
import os
import sys
from pathlib import Path

SKILL = Path(r'C:\Users\15418\.qoder-cn\skills\pku-editable-ppt')
sys.path.insert(0, str(SKILL / 'scripts'))
from pptx_com_lib import (DeckBuilder, verify, BLUE_D, BLUE_L, BLUE_M,
                          INK, SUB)

BASE = Path(r'C:\Users\15418\WorkBuddy\2026-09-09-10-02-24')
SNAP = BASE / '现场验证_SR430快照'
OUT = str(BASE / '光谱仪检查汇报_20261105_可编辑版.pptx')
QA = BASE / '_pptx_qa'
QA.mkdir(exist_ok=True)

TITLES = [
    "1 检查结论",
    "2 监测触发：72 次丢点 → 0",
    "3 信号链假计数：接线故障，不是仪器",
    "4 nrec>1：削顶与第 3 条丢失",
    "5 BWTH 写入：假成功 → CLRS + 回读",
    "6 546.07 nm 可用性",
    "7 限制与下一步",
]


def load_binned(name, step=10):
    rows = list(csv.DictReader(io.open(str(SNAP / name), encoding='utf-8')))
    bins = {}
    for r in rows:
        b = int(float(r['elapsed_s']) // step) * step
        bins.setdefault(b, []).append(float(r['cps']))
    return {k: sorted(v)[len(v) // 2] for k, v in bins.items()}


b10 = load_binned('monitor_wl546.229nm_20261105170608.csv')
b5 = load_binned('monitor_wl546.229nm_20261105193029.csv')
bins = list(range(0, 621, 10))
cats = ["%d s" % x for x in bins]      # 文本横轴：数字串会被当成第三个系列
s10 = [b10.get(x) for x in bins]
s5 = [b5.get(x) for x in bins]

b = DeckBuilder(str(SKILL / 'assets' / 'pku_red_title_template.pptx'),
                OUT, TITLES)

# ---------------------------------------------------------------- 1 结论
s = b.slide(1)
b.text(s, 60, 24, 1880, 34,
       "2026-11-05  ·  Hg 546.07 nm  ·  PMT −1000 V（Local 面板）  ·  "
       "DCLV −10 mV  ·  BWTH 14  ·  入口缝 10 µm  ·  软件 1.20.0-rc11",
       size=9.5, color=SUB)
b.table(s, 60, 78, [420, 900, 500], ["项目", "今天的结果", "判读"], [
    ("监测触发", "改前 487/559 点、丢 72 次；改后 646 点 0 丢弃", "rc4 等待窗+重试"),
    ("信号链", "故障时 17.8–43.4 Mcps 饱和；50 Ω 终端 0 cps；插回后暗底 444–757 cps", "接线/接触不良，非仪器"),
    ("nrec>1", "0.2 s 记录间余量后两次 30 点 0 丢失；高信号仍削顶", "低光可用，高信号保持 nrec=1"),
    ("BWTH 写入", "hgcheck 留下 12；setup 修复后回读 14", "rc11：CLRS+逐项回读"),
    ("546.07 可用性", "785–787 kcps（n=2）；长稳 CV 24–28%；离峰背景 19–29%", "峰位/线宽可用；强度定量受限"),
    ("Hg 四线快检", "4/4 检出，峰位偏差 ≤0.03 nm，FWHM 0.131–0.145 nm", "光路正常"),
], row_h=64, head_h=44, fs=9.0, head_fs=9.5)
b.text(s, 60, 560, 1880, 120,
       "结论：采集、触发、落盘链路在今天的条件下可用（646 点 0 丢弃）。"
       "强度定量与“强线附近找弱线”受源抖动（CV 24–28%）和离峰背景（19–29%）限制；"
       "需要更低噪声时应先衰减/收缝，而不是继续加 nrec。",
       size=10.5, color=INK)
b.text(s, 60, 700, 1880, 80,
       "今天修的 4 个真问题：监测等待窗只改了一侧（rc4）、nrec>1 削顶漏判（rc9）、"
       "RSCN 第 3 条丢失（rc10）、BWTH 写入假成功（rc11）。",
       size=9.0, color=SUB)

# ---------------------------------------------------------------- 2 监测
s = b.slide(2)
b.text(s, 60, 24, 1880, 30,
       "条件：546.07 nm / BWTH 14 / PMT −1000 V / DCLV −10 mV；两段独立运行（10 min + 5 min）",
       size=9.0, color=SUB)
b.chart(s, 4, 60, 70, 1080, 600, cats, [
    ("10 min（431 点，CV 24.0%）",
     [None if v is None else v / 1000.0 for v in s10]),
    ("5 min（215 点，CV 27.6%）",
     [None if v is None else v / 1000.0 for v in s5]),
], [BLUE_M, BLUE_D], ymin=0, ymax=1600, yunit=200,
   legend=True, labels=False, tick_spacing=10)
b.text(s, 60, 690, 1080, 50,
       "图：计数率按 10 s 取中位数（kcps；原始 1.4 s/点）。",
       size=8.5, color=SUB)
b.table(s, 1170, 90, [190, 250, 220, 140],
        ["条件", "规模", "结果", "备注"], [
    ("改前 09:55", "559 次上膛", "丢 72（12.9%）", "rc4 前"),
    ("改后 10 min", "431 点", "0 丢弃", "CV 24.0%"),
    ("改后 5 min", "215 点", "0 丢弃", "CV 27.6%"),
], row_h=92, head_h=44, fs=8.5)
b.text(s, 1170, 470, 770, 170,
       "判读：\n"
       "· 采集链路稳定：646 点无丢弃、无 [触发诊断]。\n"
       "· 计数波动来自汞灯输出（逐分钟均值稳定在 665–782 kcps）。\n"
       "· 软件只保证“读得到、不丢点”，不掩盖源抖动。",
       size=9.5, color=INK)

# ---------------------------------------------------------------- 3 信号链
s = b.slide(3)
b.text(s, 60, 24, 1880, 30,
       "故障现象：灯/高压都开，单读 17.8–43.4 Mcps 且单 bin 撞 32767；离峰 548 nm 仍有 2.25 Mcps",
       size=9.0, color=SUB)
b.signal_chain(s, 78, [(60, "PMT"), (380, "信号线 50 Ω"),
                       (700, "SR430 SIGNAL INPUT"), (1020, "GPIB"),
                       (1340, "PC / daemon")])
b.table(s, 60, 200, [560, 500, 740], ["状态", "读数", "判读"], [
    ("高压开 / 灯开（故障时）", "17.8–43.4 Mcps，单 bin 32767", "饱和；不是光谱"),
    ("SIGNAL INPUT 接 50 Ω 终端", "0 cps（两次）", "SR430/门控/GPIB 干净"),
    ("拔掉信号线（输入悬空）", "12–29 Mcps", "悬空端当天线，不能作判据"),
    ("重新插好，灯关 / 高压开", "444 / 757 cps", "暗底恢复正常"),
    ("灯开，546.07 nm", "123–785 kcps", "正常信号量级"),
], row_h=64, head_h=44, fs=8.8)
b.text(s, 60, 590, 1880, 100,
       "判读：假计数来自信号线/PMT 端接触不良；50 Ω 终端把仪器侧排除干净。"
       "“灯关/高压关”时 PMT 端开路，线缆当天线，读数不能当噪声本底。",
       size=10, color=INK)
b.text(s, 60, 700, 1880, 60,
       "教训：先做“输入端 50 Ω 终端”这一刀，再谈门控/EMI/仪器故障。",
       size=9.0, color=SUB)

# ---------------------------------------------------------------- 4 nrec
s = b.slide(4)
b.text(s, 60, 24, 1880, 30,
       "条件：313.15 nm 弱线，信号 30–35 kcps；nrec=1 与 nrec=3 对照（每组 30–60 点）",
       size=9.0, color=SUB)
b.chart(s, 51, 60, 70, 1000, 600,
        ["nrec=1", "nrec=3 / 50 ms", "nrec=3 / 0.2 s #1", "nrec=3 / 0.2 s #2"],
        [("CV (%)", [32.15, 20.09, 13.58, 16.77])],
        [BLUE_M], ymin=0, ymax=40, yunit=10, labels=True, numfmt="0.0")
b.text(s, 60, 690, 1000, 50, "图：同一点的时间扫描 CV；nrec=3 的 0.2 s 余量把记录丢失降为 0。",
       size=8.5, color=SUB)
b.table(s, 1100, 90, [260, 130, 170, 200],
        ["条件", "点数", "部分点", "CV"], [
    ("nrec=1", "30", "—", "32.15%"),
    ("nrec=3 / 50 ms", "60", "24", "20.09%"),
    ("nrec=3 / 0.2 s #1", "30", "0", "13.58%"),
    ("nrec=3 / 0.2 s #2", "30", "0", "16.77%"),
], row_h=76, head_h=44, fs=8.8)
b.text(s, 1100, 480, 820, 190,
       "判读：\n"
       "· 50 ms 余量仍频繁丢第 3 条（60 点 24 点只有 2 条）。\n"
       "· 0.2 s 后两次各 0 丢失；CV 从 32% 降到 14–17%。\n"
       "· 546.07 高信号下 nrec=3 单 bin 仍撞 32767；该量级保持 nrec=1。\n"
       "· rc9 已让削顶判据覆盖 nrec>1；rc10 摘要新增 partial 计数。",
       size=9.3, color=INK)

# ---------------------------------------------------------------- 5 BWTH
s = b.slide(5)
b.text(s, 60, 24, 1880, 30,
       "现象：hgcheck 自动选档把 BWTH 留在 12；setup:sr430 报“已写入成功”，读回仍是 12",
       size=9.0, color=SUB)
b.table(s, 60, 80, [620, 420, 800], ["操作", "BWTH 读回", "判读"], [
    ("hgcheck 结束后", "12", "自动选档留下；标准窗口是 14"),
    ("setup:sr430（rc11 前）", "12", "先写参数、最后才 CLRS；假报成功"),
    ("setup:sr430（rc11）", "14", "先 CLRS、写后逐项回读；一致才报成功"),
    ("sr430:set:BWTH=12 → 14", "12 → 14", "两条都读回一致"),
], row_h=74, head_h=44, fs=9.0)
b.text(s, 60, 470, 1880, 210,
       "根因与修法：\n"
       "· SR430 手册：BWTH / BREC / ACMD 只能在 CLEAR 态修改。\n"
       "· do_setup 的顺序是“写参数 → CLRS”，写入被静默忽略；sr430:set 有回读但没先 CLRS。\n"
       "· 现在统一 _sr430_write_checked()：需要时先 CLRS，写后逐项回读；"
       "不一致报 sr430_write_mismatch，不再假报成功。\n"
       "· 干跑新增 72d；真机 12 → 14 已闭环。",
       size=10, color=INK)
b.text(s, 60, 720, 1880, 50,
       "影响：自动选档后的“标准窗口”不再需要靠“再跑一条 bwth=14 扫描”恢复。",
       size=9.0, color=SUB)

# ---------------------------------------------------------------- 6 可用性
s = b.slide(6)
b.text(s, 60, 24, 1880, 30,
       "条件：546.07 nm / BWTH 14 / PMT −1000 V / DCLV −10 mV / 缝 10；n=2",
       size=9.0, color=SUB)
b.chart(s, 51, 60, 70, 920, 600, ["546.07 峰", "540.0 离峰"],
        [("计数率 (kcps)", [786, 191])], [BLUE_M],
        ymin=0, ymax=900, yunit=100, labels=True, numfmt="0")
b.text(s, 60, 690, 920, 50, "图：信号与离峰背景（n=2 均值；离峰两点 152/229 kcps）。",
       size=8.5, color=SUB)
b.table(s, 1020, 90, [250, 300, 240],
        ["指标", "数值", "判读"], [
    ("546 信号", "785 / 787 kcps", "n=2，差 0.3%"),
    ("540 离峰背景", "152–229 kcps", "峰值的 19–29%"),
    ("长稳 CV", "24.0% / 27.6%", "10 / 5 min"),
    ("饱和余量", "4× / 1.3×", "单读 / 最亮突发"),
    ("峰位偏差", "≤0.03 nm", "Hg 四线"),
    ("FWHM", "0.131–0.145 nm", "Hg 四线"),
], row_h=66, head_h=44, fs=8.5)
b.text(s, 1020, 540, 900, 150,
       "可用：峰位、线宽、强线相对谱形。\n"
       "受限：跨时段强度定量、强线附近弱线、更亮光源（削顶）。",
       size=9.5, color=INK)

# ---------------------------------------------------------------- 7 限制
s = b.slide(7)
b.text(s, 60, 24, 1880, 30,
       "今天的检查完成度与下一步；同时列出对既有结论的修订",
       size=9.0, color=SUB)
b.table(s, 60, 80, [300, 900, 640], ["类别", "内容", "状态"], [
    ("已完成", "rc4 监测等待窗/重试；rc9 削顶判据；rc10 RSCN 0.2 s；rc11 BWTH 写入", "真机验证"),
    ("已完成", "10 / 5 min 长稳 646 点 0 丢弃；Hg 四线 4/4；546 可用性 n=2", "有数据"),
    ("未测", "灯开条件下的遮光暗底", "需遮光"),
    ("未测", "线性 / 绝对强度标定", "需可调衰减或标准灯"),
    ("未测", "nrec>1 在更多波长/光强下的可靠性；模式 A 外部触发", "待专项"),
], row_h=66, head_h=44, fs=8.8)
b.text(s, 60, 500, 940, 220,
       "对既有结论的修订：\n"
       "· 离峰 ≠ 暗底：540 nm 仍有 152–229 kcps。\n"
       "· 源抖动 CV 24–28%（n=2），强度定量必须做参考/漂移校正。\n"
       "· nrec>1 不是“无脑加平均”：高信号削顶，低光需 0.2 s 余量。",
       size=9.5, color=INK)
b.text(s, 1040, 500, 900, 220,
       "下一步优先级：\n"
       "P1  灯开暗底（遮光，2×60 s）\n"
       "P2  线性 / 绝对标定（衰减片或标准灯）\n"
       "P3  issue code 全量迁移（按改动顺手补）\n"
       "P4  大文件拆分（等真实变化驱动）",
       size=9.5, color=INK)

imgs = b.save(str(QA / 'chk'))
for row in verify(OUT):
    print(row)
print('exported', imgs)
