# -*- coding: utf-8 -*-
"""光谱仪后端 worker（32 位 Python 运行）

stdin  收一行命令；stdout 输出一行一个 JSON（纯 ASCII，ensure_ascii=True）
命令： connect | check | setup | hv:<V> | once | mon:start | mon:stop
       optics:wl=500,slit=10,grating=1,filter=1,flipper=1 | status | quit
事件： {"t":"ready"} {"t":"log"} {"t":"field"} {"t":"issue"} {"t":"summary"}
       {"t":"sample"} {"t":"status"} {"t":"done"}
"""
import copy
import ctypes
import datetime
import functools
import io
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 本文件所在目录
import sp_paths  # noqa: E402  路径唯一来源：根目录/DLL 目录都由它反推（见文件头注释）
BASE = sp_paths.BASE                          # ★ 不再写死绝对路径，拷到别的机器也能跑
sys.path.insert(0, os.path.join(BASE, 'py32'))
sys.path.insert(0, BASE)          # 根目录：sp_optics（人工登记的光学条件）
import sp_lock  # noqa: E402  单实例锁：同一台仪器只能被一个程序占用
import sp_optics  # noqa: E402  人工登记项（SDK 读不到的，如出口手动狭缝）
import wl_cal  # noqa: E402  波长标定修正表（Hg-Ar 五点实测；设 W → 设 W−Δ）
import sp_bins  # noqa: E402  1024-bin 读数的唯一实现（三个程序共用，见该文件头注释）
import sp_peaks  # noqa: E402  谱线峰值指标的唯一实现（纯函数，见该文件头注释）
# ★ 2026-11-11（P0-B）：孤立尖峰判据只有 sp_curve 一处实现 —— QC 只借用它的
#   下标集合，不在这里另写一份判据。
import sp_curve  # noqa: E402  曲线几何 / 抽稀 / 孤立尖峰判据
import sp_std  # noqa: E402  标准测量配置（DCLV/TRLV/缝宽…）的唯一来源
import sp_stats  # noqa: E402  时序统计（均值/CV/漂移/斜率）的唯一实现
import sp_log  # noqa: E402  统一日志落盘（<根>/日志/），见该文件头注释
# ★ 2026-12-10：高压写入的唯一安全入口 —— 与控制台共用同一实现（审查 P0-01/02）
import sp_hv  # noqa: E402  高压判定：isfinite / Local 拦截 / AUX2 上限
# ★ 2026-12-10（审查 P1-09）：基线解析/校验唯一实现（GUI 与导入校验共用同一份）
import sp_baseline  # noqa: E402  暗本底基线的解析与合法性判定
hv_guard = sp_hv.hv_guard
DLL_DIR = sp_paths.DLL_DIR        # 三级回退：环境变量 → <根>/dll → 开发工作区旧位置
SNAP_DIR = sp_paths.SNAP_DIR
LOG_PATH = sp_paths.LOG_PATH      # 兼容外部引用；log_to_file 实际按 BASE 现算（rc69）

HV_SCALE = sp_optics.HV_SCALE      # 与界面共用同一换算（见 sp_optics.py）

# ★ rc45（NI-488.2 规范）：ibonl() / ibdev() 等返回的是 **ibsta 状态字**，
#   不是"0 成功、非 0 失败"的普通错误码。状态字里只有 ERR / TIMO 才代表失败，
#   END（收到结束符）、CMPL（I/O 完成）置位并不代表出错 —— 之前按 `!= 0` 判失败
#   会把正常释放误判成失败（也会把真失败放过）。
#   参考：NI-488.2 Function Reference Manual（ibsta 位定义）。
GPIB_ERR = 0x8000      # ERR：GPIB 操作发生错误
GPIB_TIMO = 0x4000     # TIMO：超时
GPIB_END = 0x2000      # END：收到结束条件
GPIB_CMPL = 0x0100     # CMPL：I/O 操作完成

# ---- 测量条件的比对字段（2026-10-08 fun 要求：基线比当前条件旧 / 条件不同必须提示）----
# 每项 = (键, 中文名, 单位)。比对口径见 Worker.cond_diff()。
#   · hv        特殊处理：一侧 <20 V 视为"未加高压"；偏离 >150 V 才算不一致
#   · bwth      Bin 宽度档 —— 窗口是 cps 的分母，档位不同 cps 直接差几倍，必须比
#   · exit_slit 人工登记的**出口手动狭缝螺旋刻度原值**（无电机/无编码器，SDK 读不到）
#               ⚠ 它与缝宽 µm **没有固定换算关系**，只当"同刻度才可比"的标记用。
#                 理由与实测依据见 sp_optics.py 头注释、《光谱仪使用手册》相关节。
COND_FIELDS = (
    ('grating',   '光栅位',     ''),
    ('slit_um',   '入缝',       'um'),
    ('filter',    '滤光片位',   ''),
    ('flipper2',  '出口摆镜',   ''),
    ('exit_slit', '出口缝刻度', ''),
    ('bwth',      'BWTH',       ''),
    # ★ 2026-10-19：标定配置版本也算测量条件 —— 配置更新（wlcal 回写/手工改）
    #   后 Δ 映射变了，拿旧基线/旧谱比新数据会系统性错，必须提醒（只提醒不拦）。
    ('wl_cal',    '标定配置',   ''),
    # ★ 2026-10-08（fun）：接线方式也算测量条件 —— 换个接法测到的不是同一个物理量，
    #   拿旧基线去扣同样没意义（与高压/狭缝同口径：只提醒，不拦）。
    ('trig_mode', '触发方式',   ''),
    ('hv_mode',   '增压方式',   ''),
    # ★ rc61：鉴别器/触发设置会直接改变计数率与触发阈值，
    #   不写进条件就无法判断"两份数据是不是同一套电子学设置"。
    ('dclv',      '鉴别器阈值', 'V'),
    ('dcsl',      '鉴别器沿',   ''),
    ('trlv',      '触发电平',   'V'),
    ('trsl',      '触发沿',     ''),
)


def _parse_cond_text(text):
    """从数据文件头的**一整段文本**里抠出测量条件 → dict。

    ★ 写与读必须成对维护：写方是 Worker._meta_line()，读方是这里。
      改 _meta_line 的输出格式时，本函数要同步改，并在
      tools/scan_dry_run.py 用例 29 里补断言（那里钉死了两边的一致性）。

    抠不到的键**不出现在返回值里**（而不是给个默认值）—— 让调用方能区分
    "当时这个条件就是 0" 与 "当时根本没记这个条件"。
    """
    out = {}
    pats = (
        ('grating',   r'grating=(-?\d+)'),
        ('slit_um',   r'slit=([\d.]+)'),
        ('filter',    r'filter=(-?\d+)'),
        ('flipper2',  r'flipper2=(-?\d+)'),
        # 登记值可能是 '0（登记于 2026-09-23 09:50）' ⇒ 只取第一个 token
        ('exit_slit', r'出口缝刻度=([^\s（(]+)'),
        ('bwth',      r'BWTH=(\d+)'),
        # ★ rc61：鉴别器/触发设置（数据头由 _meta_line 写入）
        ('dclv',      r'DCLV=(-?[\d.]+)'),
        ('dcsl',      r'DCSL=(\d)'),
        ('trlv',      r'TRLV=(-?[\d.]+)'),
        ('trsl',      r'TRSL=(\d)'),
        # ★ N1（2026-11-11 S2）：触发方式 / 增压方式也必须读回来。
        #   写方 _meta_line():5395 写「触发=B(人工登记) 增压=local(人工登记)」，
        #   COND_FIELDS:67-68 与 _cond_now():5609-5610 也都有这两项；
        #   读方此前不解析 ⇒ cond 里永远缺 trig_mode/hv_mode，
        #   cond_diff():5642 对单侧缺值直接 continue ⇒ A/B 基线混用零警告。
        ('trig_mode', r'触发=([AB])'),
        ('hv_mode',   r'增压=(remote|local)'),
        # 波长标定配置版本（2026-10-19 加）：值形如 '2026-10-19 22:45'（去空格后）
        ('wl_cal',    r'wlcal=([0-9T:.\-]+)'),
    )
    for key, pat in pats:
        m = re.search(pat, text)
        if m:
            out[key] = m.group(1)
    # 高压：优先用专门的 '# hv=NNN' 单键行，没有再从 'HV=-NNN V' 里取
    m = re.search(r'(?:^|\s)hv=(-?\d+(?:\.\d+)?)', text)
    if not m:
        m = re.search(r'HV=(-?\d+)V', text)
    if m:
        try:
            out['hv'] = float(m.group(1))
        except ValueError:
            pass
    return out


# ★ 2026-11-19（P1）：档位表 / NBINS 收到 sp_std（唯一字面量），这里只做别名。
#   以前 T_BIN 写的是四舍五入值 1.3107e-3，与真值 1.31072e-3 差 0.002%
#   —— 单独看不影响结论，但它和另外 4 份副本各差一点，对不上时根本无法判断谁对。
T_BIN = sp_std.BIN_WIDTH[16]      # 旧口径的"默认档"，仅作缺省显示
NBINS = sp_std.NBINS
REC_WINDOW = NBINS * T_BIN
SHAMROCK_OK = 20202

# ============================================================
# Shamrock 返回码分类（rc7 · 2026-11-10）
#   依据：原厂 ShamrockSDK.chm 每个函数页的 Return 段 + ShamrockCIF.h。
#   ★ 关键事实：同一个 20266(P1INVALID) 在不同函数上含义**完全不同** ——
#     它不是"第 1 个参数非法"这么笼统，而是"该函数第 1 个参数非法"，
#     具体指什么要看函数。所以"含义"必须按 (函数, 参数序号) 查表。
#   处置三分法（原先是"成功/失败"二分，日志里分不清该改参数还是该查线）：
#     comm     ↔ 通信失败：重试 2 次；仍失败交给上层判掉线
#     param    ↔ 参数非法：**立即失败、绝不重试**（重试一百次也一样），
#                 并把"哪个参数、什么意思"直接写进日志
#     notinit  ↔ 未初始化：重试无意义，提示重新连接
# ============================================================
SHAM_COMM = 20201         # COMMUNICATION_ERROR
SHAM_NOTINIT = 20275      # NOT_INITIALIZED
SHAM_UNAVAIL = 20292      # NOT_AVAILABLE（本机没装这个部件）
SHAM_PARAM = (20266, 20267, 20268, 20269, 20270)   # P1..P5INVALID


def sham_rc_class(rc):
    """返回码 → 'ok' / 'comm' / 'param' / 'notinit' / 'unavail' / 'unknown' / 'none'。"""
    if rc is None:
        return 'none'
    try:
        rc = int(rc)
    except (TypeError, ValueError):
        return 'unknown'
    if rc == SHAMROCK_OK:
        return 'ok'
    if rc == SHAM_COMM:
        return 'comm'
    if rc == SHAM_NOTINIT:
        return 'notinit'
    if rc == SHAM_UNAVAIL:
        return 'unavail'
    if rc in SHAM_PARAM:
        return 'param'
    return 'unknown'


#: 参数类错误的**具体**含义：(函数名 → {参数序号: 人话})。
#: 只收"界面可能发出、硬件会拒绝"的那几项；查不到就退化成"第 N 个参数非法"。
SHAM_ARG_MEANING = {
    'ShamrockSetWavelength': {2: u'波长超出该光栅的范围（机械限 0–1414 nm）'},
    'ShamrockGetWavelengthLimits': {2: u'光栅号不在 1–2'},
    'ShamrockSetGrating': {2: u'光栅号不在 1–2'},
    'ShamrockGetGratingInfo': {2: u'光栅号不在 1–2'},
    'ShamrockGetGratingOffset': {2: u'光栅号不在 1–2'},
    'ShamrockSetFilter': {2: u'滤光片位不在 1–6'},
    'ShamrockGetFilterInfo': {2: u'滤光片位不在 1–6'},
    'ShamrockSetAutoSlitWidth': {2: u'狭缝号不在 1–4（本机只有 1 号电动）',
                                 3: u'缝宽超出 10–2500 µm'},
    'ShamrockGetAutoSlitWidth': {2: u'狭缝号不在 1–4'},
    'ShamrockSetFlipperMirror': {2: u'摆镜口不在 1–3（出口是 2）',
                                 3: u'位置值非法'},
    'ShamrockGetFlipperMirror': {2: u'摆镜口不在 1–3（出口是 2）'},
    'ShamrockGetCCDLimits': {1: u'设备号非法', 2: u'端口不在 0/1（0 直通 / 1 侧出）'},
    'ShamrockGetFunctionReturnDescription': {3: u'缓冲区长度非法'},
}


def sham_rc_hint(name, rc):
    """参数类错误 → "哪个参数、什么意思"；非参数类返回空串。"""
    if sham_rc_class(rc) != 'param':
        return ''
    _i = int(rc) - 20265                       # 20266 → 1
    _m = SHAM_ARG_MEANING.get(name) or {}
    return _m.get(_i, u'第 %d 个参数非法' % _i)
# ★ rc52：本机标准配置（SR-500i / SR-2357）。连接时只读探测并与它对照；
#   不符只告警，不改变任何设置，也不阻断连接。
MONO_EXPECT_SERIAL = 'SR-2357'
MONO_EXPECT_FOCAL_M = 0.4965
MONO_EXPECT_GRATINGS = {1: (1200.0, 300.0), 2: (1200.0, 850.0)}
MONO_EXPECT_SLIT = 1
MONO_EXPECT_FILTERS = 6
MONO_EXPECT_OUT_FLIPPER = 2

# ---- 扫描单点成本（★ 2026-09-23 现场计时校准 / 2026-09-26 提速修订）----
# 【提速前·实测】（本机 SR-2357 + SR430，nrec=1，BWTH=16）：
#   连续 2 nm 移动 0.18~0.35 s（首次上电/长行程那次约 6 s，属一次性）
#   _read_bina(1024 bin) 稳定 2.52 s ← ASCII 逐点格式化，占每点 38%
#   固定 sleeps（CLRS/SSCN/PAUS 之间）合计 1.05 s
#   采集窗口 = 1024 × 1.31072 ms = 1.342 s（BWTH=16 是**最长**档）
#   ⇒ 每点 ≈ SCAN_MOVE_S + settle + SCAN_READ_FIX_S
#          + nrec × (REC_WINDOW + 0.5) + SCAN_BINA_S ≈ 6.66 s；301 点约 33 分钟
# 旧文档写"301 点 13 分钟"是漏算 BINA + 固定等待导致的，已更正。
#
# 【提速后·三项改动】（依据：波长扫描_提速方案.md）
#   ① 读数改二进制 `BINB?`：手册原文 "16k record takes 0.8 second"(12MHz AT)
#      ⇒ 1024 bins 约 0.05 s；实测算上仪器开销按 SCAN_BINB_S = 0.10 s 计
#   ② 采集窗口按实际光强选，不再固定用最长的 BWTH=16
#   ③ 固定 sleep 改 `SCAN?` 轮询（采满即走），固定等待降到 SCAN_FIX_FAST_S
#   ⇒ 每点约 1.8 s；301 点约 9 分钟
#
# ⚠️ 回退开关：设环境变量 `SP_READ_MODE=bina` 可切回旧 ASCII 读数路径。
SCAN_MOVE_S = 0.35
SCAN_READ_FIX_S = 1.05      # 旧路径固定等待合计（对照用）
SCAN_BINA_S = 2.52          # 旧 ASCII 读数实测成本（对照/回退用）
SCAN_BINB_S = 0.10          # 新二进制读数成本（手册值 + 余量）
# ★ 2026-10-20：固定等待里的两处 sleep 重新校核（原 0.15 + 0.10 = 0.25 s/点）
#   ① AUX1 门控高电平：手册"最小脉宽 10 ns"，原 150 ms 是 1.5e7 倍 —— 没有物理依据；
#      改 30 ms 仍是 3e6 倍，够 DAC 建立 + GPIB 事务串行化。
#   ② 收尾把 AUX1 拉回静止后那次 100 ms：紧随其后的是 BINB? **纯数据传输**，
#      与 AUX1 电平无关；改 20 ms 只作 DAC 建立的余量。
#   ⚠ 这两条改的是仪器时序，必须先跑 A/B 对照（同一组波长、比 Σ 与峰位）再放行；
#     怀疑时把 scan 参数写成 settle=0.9 只会恢复 settle，门控不再回退 ——
#     要回退门控就把下面两个常量改回 0.15 / 0.10。
# ★ 2026-10-30：三个时序量可用环境变量覆盖，供"触发丢失"的 A/B 定位
#   （`SP_SCAN_ARM_S=0.6` …）。默认值不变，正常采集不受影响。
SCAN_ARM_S = float(os.environ.get('SP_SCAN_ARM_S', '0.20'))   # SSCN 上膛后的等待
SCAN_GATE_S = float(os.environ.get('SP_SCAN_GATE_S', '0.03'))  # AUX1 门控高电平驻留
SCAN_TAIL_S = float(os.environ.get('SP_SCAN_TAIL_S', '0.02'))  # 收尾 AUX1 回静止后的稳定余量
# ★ 2026-11-02（rc78b）：扫描等待 `SCAN?` 的额外余量。
#   原 `extra=0.30` ⇒ 单条记录只等 0.69 s；但现场 400–440 nm 短扫显示
#   失败点停在 `SCAN?=0 / MCSS?=1`，而链路自检④单次成功要 4.3 s ——
#   记录/查询在忙态下可能远慢于 0.685 s。加长等待不改变正常点（SCAN?
#   一增长就返回），只让“慢但成功”的记录不被误判；真丢失仍由重试兜底。
# ★ 2026-11-05：光路监测 / 单次读数（read_once）也改用这个值 —— 此前
#   只有扫描路径放宽，监测仍旧 0.69 s 且不重试，13 分钟丢过 72 点。
SCAN_WAIT_EXTRA_S = float(os.environ.get('SP_SCAN_WAIT_EXTRA_S', '2.0'))
# ★ 2026-11-05：RSCN>1 时，连续两条记录之间的重武装余量。
#   真机证据（313.15 nm 弱线）：50 ms 仍频繁丢第 3 条（60 点里 24 点只采到
#   2 条）；改 0.2 s 后两次 30 点各 0 丢失，CV 16.8% vs nrec=1 的 32.2%。
#   只影响 nrec>1；nrec=1 的时序不变。可用 SP_NREC_GAP_S 覆盖。
#   ★ 默认值 0.2 的唯一字面量在 sp_std（界面估时要参考同一个数）。
NREC_RECORD_GAP_S = float(os.environ.get('SP_NREC_GAP_S',
                                         str(sp_std.NREC_GAP_DEFAULT_S)))
SCAN_FIX_FAST_S = 0.50      # 提速后的固定等待合计（CLRS 0.15 + SSCN 0.20 + 门控 0.03 +
                            # 收尾 0.02；2026-10-20 由 0.70 下调，实测见 CHANGELOG）
SCAN_READ_MODE = os.environ.get('SP_READ_MODE', 'binb')   # 'binb' | 'bina'

# ---- 单点容错（★ 2026-10-29）----
#   现场：同一条扫描里 1~7% 的点会因为 `SCAN? 未增长`（触发没被接受）整点缺失，
#   另有点因移波瞬态单 bin 打满（削顶）而不可信。两者都是**偶发**，当场重来一次
#   就好 —— 以前直接跳过，数据上留下空洞，事后无法判断是"没采到"还是"真没有"。
#   ⚠ 只重试"本点"，不掩盖持续故障：连续失败仍走 TSCAN_MAX_FAIL 熔断。
SCAN_READ_RETRY = 2             # 读数失败后最多再试几次（共 1+2 次）
SCAN_READ_RETRY_GAP_S = float(os.environ.get('SP_SCAN_RETRY_GAP_S', '0.20'))
                                # 重试前的间隔（让 SR430 重新 arm）
SCAN_SAT_RETRY = 1              # 饱和（削顶/超阈）后最多再测几次
SCAN_SAT_RETRY_SETTLE_S = 0.80  # 饱和重测前额外静置（移波瞬态是秒级衰减）
# ★ 2026-11-03：空缓冲判据的期望计数下限。SR430 说记录做完了（`SCAN?` 增长、
#   PAUS 正常返回），但 1024 个 bin 一个计数都没有 —— 现场 17:27 那条 BWTH=9
#   扫描 301 点全是 0，却按"成功 301 点 / 峰位 无"落了盘。
#   期望计数 ≥ 此值时读到 0 不可能是统计涨落（λ=20 ⇒ P(0)=2e-9）→ 按读数失败处理；
#   低于此值时 0 可能是真的（高压=0 / 阈值很负 / 极弱光），保持原样不拦。
EMPTY_READ_MIN_EXP = 20.0
# ★ 2026-11-03：自动选档探针的判稳条数与"仍在衰减"的比值门。
#   口径来自《光谱仪调试说明书》§2.2：5 次读数、剔除削顶、无 >3 倍离群、无单调衰减。
PROBE_STABILITY_N = 5
PROBE_DECAY_RATIO = 2.0         # 探针前半均值 / 后半均值 超过它 ⇒ 瞬态未消退

# ---- settle：波长到位后的稳定时间（★ 2026-10-20 改成按位移量缩放）----
#   为什么：原恒定 0.9 s，与移动了多少**完全无关** —— 0.1 nm 小步进和 50 nm 大跳
#   等一样久，小步长扫描 99% 的时间是白等（0.9 / 2.4 ≈ 单点 37%）。
#   物理上真正需要等的是：① SDK 大行程（首次/换光栅，SDK 本身已阻塞）；
#   ② 光栅驱动到位的机械振铃（几十 ms 量级）。步进越小时振铃越弱。
#   ⚠ 系数取保守值；`scan:...,settle=0.9` 可强制回旧行为（对照/怀疑时用）。
SETTLE_MIN_S = 0.25         # 小步进的下限
SETTLE_MAX_S = 0.90         # 大行程/首次定位的上限（= 原固定值）
SETTLE_PER_NM_S = 0.002     # 每移动 1 nm 增加 2 ms
# ★ 2026-11-09：分段扫描**段首**的 settle 下限。段间是大跳步（相邻段可能
#   隔几十~几百 nm），线性位移模型会把振铃时间估短 ⇒ 第一点可能没到位。
#   段首至少等这么久（与"首次定位"同口径）；c['settle']>0 显式强制时不覆盖。
SEG_START_SETTLE_S = SETTLE_MAX_S


def settle_for(move_nm):
    """按本次位移量算 settle（秒）。move_nm=None（不知道上次在哪）→ 取上限。"""
    if move_nm is None:
        return SETTLE_MAX_S
    try:
        d = abs(float(move_nm))
    except (TypeError, ValueError):
        return SETTLE_MAX_S
    return min(SETTLE_MAX_S, SETTLE_MIN_S + SETTLE_PER_NM_S * d)

# ---- BWTH 档位表（bin 宽，秒）★ 唯一字面量在 sp_std，这里只是别名 ----
#   手册原文，非线性，无 10 ns / 20 ns 档。改档位去改 sp_std.BIN_WIDTH。
BIN_WIDTH = sp_std.BIN_WIDTH

# ---- 触发忙时 / 最高触发频率（SR430 手册公式）----
# Tbusy = N×Tbin + N×250 ns + 150 µs
# 触发在 SYNC/BUSY 为高期间到达会被**静默丢弃**，不报错。
# ★★ 2026-11-20：实现搬到 sp_std（界面要用同一个数算"还剩多久"），
#   这里只做别名 —— 保持 `sp_worker.tbusy_s(...)` 的调用方（离线用例）不变。
TRIG_ACCUM_PER_BIN_S = sp_std.TRIG_ACCUM_PER_BIN_S
TRIG_OVERHEAD_S = sp_std.TRIG_OVERHEAD_S
tbusy_s = sp_std.tbusy_s
max_trigger_hz = sp_std.max_trigger_hz
# ★ 默认窗口档位：按 **50000 cps** 工作点预算（fun 2026-09-26 指定）
#   BWTH=14 ⇒ 窗口 335.5 ms ⇒ 50000 cps 下约 16777 counts ⇒ 相对噪声 0.77%
#   想更快可设 13（窗口 167.8 ms，约 8389 counts，噪声 1.09%）
# ★ 2026-11-05：值收到 sp_std（标准配置单源），这里只做别名。
DEFAULT_BWTH = sp_std.DEFAULT_BWTH
# ★ 自动选档的档位封顶（2026-10-07 现场实测后加，见 pick_bwth 的说明）
#   起因：弱光（2101 cps）时不封顶会选到 BWTH=18（窗口 5.37 s），
#   实测 7.5 s/点、151 点 18.9 分钟；封顶 14 后 2.44 s/点、6.1 分钟。
MAX_AUTO_BWTH = 14
# ★★ 2026-11-19：BWTH 设定的整轮尝试次数（写一轮 = CLRS + 写 + 回读）。
#   起因（现场铁证 2026-11-12 12:45:18）：
#       「BWTH 设置失败：请求 14，回读 None → 扫描中止」
#   同一分钟的真实情况是 GPIB 掉了：MCSS?=None、写 SCAN?/MCSS? 失败累计
#   160 次、BINB? 回退 ASCII、探针拿不到读数，12:45:52 探活判"已掉线"。
#   原实现只回读一次、一次 None 就中止整个扫描，还把「读不到」和「写不进」
#   写成同一句"设置失败" —— 现场必然理解成"14 这个档位有问题"（2026-11-17
#   fun 就是这么记的）。现在读不到与读到错档分别重试、分别报因。
BWTH_SET_TRIES = 3
# ★ 2026-10-24（P0）：单点累加次数上限。耗时与 nrec 成正比，而 read_records
#   整段独占 io_lock —— 曾出现 `scan:nrec=100000` 让一个点跑几小时、期间
#   中止/终止都进不来。100 次已 ≈ 2 分钟/点，再大没有实际测量意义。
MAX_NREC = 100
# ★ 2026-10-24（P0）：单次扫描/标定的点数上限（32 位进程内存 + 耗时的双重保护）。
#   0.01 nm 步长扫 200 nm 才 2 万点，10 万点足够任何正常用法。
MAX_SCAN_POINTS = 100000
# ★ 2026-11-07：分段扫描的段数上限。段表是给人编辑的，16 段已远超
#   "精扫几个峰"的实际需要；再多说明该拆成多次采集（参数/条件要分开记）。
MAX_SCAN_SEGS = 16


def _segs_key(segs):
    """分段定义的规范化字符串 —— **落盘表头与续扫校验共用这一份**。

    格式：`起始:终止:步长:nrec`，段间 `;`。只用于"是不是同一套段定义"的
    精确比较；人读的分段说明另有中文段头（见 do_scan 主循环）。
    """
    return ';'.join('%.6f:%.6f:%.6f:%d'
                    % (s['start'], s['stop'], s['step'], s['nrec'])
                    for s in segs)
# 暗本底定点采集的点数上限（每点约 1.4 s，10000 点 ≈ 4 小时）。
MAX_DARKBASE_POINTS = 10000
# 现场重采暗本底的点数（bg_sub=1 时用；实测 3 点噪声偏大，5 点更稳）
BG_SUB_N = 5


def pick_bwth(cps, target=1e4, max_bwth=MAX_AUTO_BWTH):
    """按实测光强选最省时的 BWTH 档位（窗口刚好够拿到 target 个计数）。

    target=1e4 对应相对噪声 1%（泊松：√N/N）。光越强 → 需要的窗口越短 → 扫描越快。
    仅作辅助建议用；实际档位以扫描参数 bwth 为准。

    ★ max_bwth 封顶（2026-10-07 现场实测后加）：
      目标 1e4 counts 对"找峰位"是过度的。现场弱光段实测 2101 cps：
        不封顶 → need=4.76 s → 选 BWTH=18（窗口 5.37 s）⇒ 7.47 s/点
        封顶 14 → 窗口 0.336 s，2101 cps 下约 706 counts ⇒ 噪声 3.8%，
                 2.44 s/点，**提速 3.1 倍**（151 点 18.8 min → 6.1 min）
      找峰位只需 ~1% 级精度的相对噪声，3~4% 完全够；
      真要更高信噪比，应该加 nrec（每点多累加几条）而不是拉长单次窗口 ——
      单次窗口拉长对泊松噪声的收益是 1/√t，而 nrec 是 1/√n 且不占仪器准备时间。
    """
    need = float(target) / max(float(cps), 1.0)
    for i in sorted(BIN_WIDTH):
        if NBINS * BIN_WIDTH[i] >= need:
            return min(i, max_bwth) if i > max_bwth else i
    return max_bwth

# ★ 2026-11-05：标准配置值统一收到 `sp_std.py`（单源）。
#   历史：这些值曾在 sp_worker 与 6 个独立脚本里各写一份，2026-11-04 改
#   鉴别器工作点时要手改 8 个文件；2026-10-30 的六条固定伪峰，直接原因就是
#   标准配置把 −4 mV 覆盖回 −2 mV。现在只改 sp_std.py 一处。
STD_SLIT = sp_std.SLIT_UM
STD_DCLV = sp_std.DISC_V
STD_FLIPPER = sp_std.FLIPPER2
STD_EXIT_SLIT = sp_std.EXIT_SLIT
# ★ 2026-10-28：SR430 Add 模式的**单 bin 累加上限**。撞到它就是削顶，
#   该点的 cps/峰位都是削出来的假数（现场踩过：扫描起点 26.7M cps、
#   peak_bin=32767，仍被当正常点写进 CSV）。
#   ★ 2026-11-05：这条判据对 nrec>1 同样成立 —— 本机 RSCN=3 内部累加实测
#   单 bin 仍停在 32767（per-bin 寄存器是 16 位）；"nrec>1 可以合法超过
#   32767"的旧假设是错的，会让削顶点被当成有效数据。
BIN_CEIL = 32767
# ★ 光栅闪耀波长 / 切换耗时 / 效率分界（2026-10-20 收敛到 sp_optics，审查第 17 条）
#   硬件实测 2026-09-17/18（ShamrockGetGratingInfo 读出）；以前后端这里各写一份，
#   界面 sp_gui 再写一份 —— 现在两侧都从 sp_optics 取，改名只改一处。
#   规则固定：λ ≤ 分界 → 光栅 1（闪耀 300 nm）；λ > 分界 → 光栅 2（闪耀 850 nm）。
#   ⚠️ 方向不可反 —— 短波配 UV 闪耀片、长波配可见-近红外闪耀片，反了就是全程低效区。
#   ⚠️ GRATING_SWITCH_S 只用于**耗时预估**：真实等待以 SDK 阻塞调用返回为准。
GRATING_LABEL = sp_optics.GRATING_LABEL
GRATING_SWITCH_S = sp_optics.GRATING_SWITCH_S
GRATING_CROSS_NM = sp_optics.GRATING_CROSS_NM
# PMT（R928）响应截止 ≈900 nm —— 验收测试判"这段扫了也测不到"（2026-10-24）
PMT_RESP_MAX_NM = sp_optics.PMT_RESP_MAX_NM

# ---- AUX1 触发同步输出电平（AUX1 已接 trigger in，2026-09-23 用户确认静止值 0 V）----
# ★ 规格核对（2026-09-27，对照 SR430 手册触发输入硬性要求，逐项满足）：
#   最小幅度 ≥100 mV        → ±5 V 富余 50 倍
#   门限范围 ±2 V（1 mV 步进）→ 我们 TRLV=−0.2 V 在范围内；±5 V 只是"远超阈值"，不越限
#   输入耐压 ±15 VDC         → AUX1 上限 ±10 V（这里只用 ±5 V）仍在耐压内，不会烧输入级
#   输入阻抗 10 kΩ · 驱动 10 mA → 5 V / 10 kΩ = 0.5 mA，余量 20 倍
#   最小脉宽 10 ns           → 半周期驻留 150 ms，远大于
#   ⚠️ 边界：AUX1 是 DC 电平靠 GPIB 命令制造边沿，边沿时刻精度只有 ms 级 ⇒ 只能做
#      **链路验证**，不能做时间分辨测量（真实寿命测量须由 HiPIMS 触发定义 t=0）。
#   ⚠️ 别改成 > ±10 V（AUX 输出上限）；TRLV 门限本身只能在 ±2 V 内设。
# ★ 2026-10-26：电平常量移到 sp_optics（与界面 AUX 诊断共用一份），这里只做别名
AUX1_REST = sp_optics.AUX1_REST        # 静止值：不采集时必须停在这里
AUX1_GATE_ON = sp_optics.AUX1_GATE_ON  # 采集开门（脉冲前沿）
AUX1_GATE_OFF = sp_optics.AUX1_GATE_OFF  # 采集关门（脉冲后沿）
# ★ 2026-10-20：模式 A（外部 TTL 触发）每点额外的等待余量（秒）。
#   自触发时边沿由程序自己制造，等 1 个窗口 + 0.3 s 足够；外部触发的时刻
#   不受程序控制，至少要留够一个外部周期（HiPIMS 放电通常几十 Hz~kHz）。
#   给少了 ⇒ 每点都判超时失败；给多了只是慢。想改就改这一个数。
EXT_TRIG_WAIT_S = 3.0
# ★ 2026-10-23：链路自检在模式 A（外部 TTL）下等外部触发的窗口（秒）。
#   模式 A 里程序**不能**自己触发 ⇒ 必须留出操作者按触发器 / 等放电同步的时间。
#   等不到**不算链路故障**（那多半只是没人触发）⇒ 判「未判定」。
CHAIN_EXT_TRIG_WAIT_S = 30.0
# ★ rc66（修②）：AUX 只读诊断（auxstat）在长任务进行中，最多等 io_lock 这么久。
#   抢不到锁就先用上一次的缓存值 + busy=True（= 快照可能滞后），
#   绝不能排在命令队列队尾等到任务结束 —— 那时拿到的已经是几十分钟前的旧值。
AUX_STAT_WAIT_S = 0.15
# 模式 A 下"不移动波长的一次读数"的固定开销（秒）：准备(CLRS+SSCN) + 收尾
# + 1024 bin 读回。用于监测的间隔提示（`_mon_a_mode_hint`）。
# 2026-11-20 实测：A 档 10 Hz / BWTH14 监测为 1 点/秒，单条周期 0.336 s
# ⇒ 固定 ≈ 0.66；取 0.60（与界面 TSCAN_FIX_TRIGA_S 同口径）。
MON_A_FIX_S = 0.60

# --- SR430 参数表：统一取自共享模块 sp_optics ---
# 界面（64 位）与后端（32 位）共用同一份定义，避免两侧白名单/值域不一致。
SR430_PARAMS = sp_optics.SR430_PARAMS
SR430_READONLY = sp_optics.SR430_READONLY
AUX2_MAX_V = sp_optics.AUX2_MAX_V        # ≈ 9.05 V（PMT 1250 V 上限反推）

HV_RAMP_MAX_S = 20.0       # rc62：高压斜坡最长 20 s（再长会拖慢急停归零）
HV_RAMP_STEP_S = 0.2       # 每段间隔


def hv_ramp_plan(cur_mag, target_mag, rate_v_s,
                 step_s=HV_RAMP_STEP_S, max_s=HV_RAMP_MAX_S):
    """高压斜坡计划 → (各段目标绝对值列表, 实际速率 V/s)。

    以 |HV| 为对象（PMT 高压恒为负），最后一步必须精确到 target。
    速率夹在 10~300 V/s；总时长超过 max_s 时自动提高速率到刚好 max_s。
    """
    try:
        cur = max(0.0, float(cur_mag))
        target = max(0.0, float(target_mag))
        rate = float(rate_v_s)
    except (TypeError, ValueError):
        return ([target], 0.0)
    if not math.isfinite(rate) or rate <= 0:
        return ([target], 0.0)
    rate = min(300.0, max(10.0, rate))
    diff = abs(target - cur)
    if diff < 0.5:
        return ([target], rate)
    if diff / rate > max_s:
        rate = diff / max_s
    n = max(1, int(math.ceil((diff / rate) / step_s)))
    return ([cur + (target - cur) * (i + 1) / n for i in range(n)], rate)


# ★ rc44（复审 P1-03）：没有厂商 DLL 的离线/CI 环境必须能 import 本模块。
#   原来无条件 add_dll_directory(DLL_DIR) —— 目录不存在会抛 FileNotFoundError，
#   连假仪器离线回归都启动不了。现在只在目录确实存在时注册，并保存注册句柄
#   （add_dll_directory 的返回值必须在需要搜索期间存活，否则注册会失效）。
_DLL_DIR_HANDLE = None
if DLL_DIR and os.path.isdir(DLL_DIR):
    os.environ['PATH'] = DLL_DIR + ';' + os.environ.get('PATH', '')
    if hasattr(os, 'add_dll_directory'):
        try:
            _DLL_DIR_HANDLE = os.add_dll_directory(DLL_DIR)
        except OSError:
            _DLL_DIR_HANDLE = None


def lock_path_import():
    sys.path.insert(0, os.path.join(BASE, 'py32'))


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=True) + '\n')
    sys.stdout.flush()


_LOG_ERR_ONCE = []          # 业务日志写入失败只喊一次，避免刷屏

# ★ 2026-12-01：GPIB 超时档恢复失败只喊一次。
#   为什么限流：`drain_gpib` 在探活/每条查询前都可能调用，一旦 ibtmo 坏了
#   就是每秒一次失败 —— 逐条报会把右栏刷爆，真正的问题反而被埋掉。
#   而且这是**持续状态**（超时档不会自己恢复），喊一次足够。
_IBTMO_FAIL = []


def log_to_file(msg):
    """业务流水 —— 写 `操作日志.md`（给人看的"几点几分测了什么、结果如何"）。

    ⚠ 它与 `sp_log`（诊断日志，`<根>/日志/`）是**两件事**：这里是**结果**（人读、
      长期留存），sp_log 是**过程**（排障）。刻意不合并 —— 合并只会让两边都变难读。
    ★ 2026-10-08：写失败不再静默。磁盘满 / 目录只读时日志会凭空消失，
      而"日志写不出来"恰恰是最需要知道的事。
    ★ rc69（2026-10-27）：路径在**调用时**从 BASE 现算，不再用 import 时定死的
      LOG_PATH。自测/演练会把 sp_worker.BASE 换到临时目录，但 LOG_PATH 仍是
      真实路径 ⇒ 忘了打桩的一次 `do_scan` 就会把"从来没有过的扫描摘要"写进
      真实操作日志（2026-10-26 23:20 那 6 条无 CSV 对应的记录就是这类污染）。
    """
    log_path = os.path.join(BASE, '操作日志.md')
    try:
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write('- %s  %s\n'
                    % (datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), msg))
    except OSError as e:
        if not _LOG_ERR_ONCE:
            _LOG_ERR_ONCE.append(1)
            try:
                sys.stderr.write('sp_worker: 操作日志写入失败（%s）：%s\n'
                                 % (e, log_path))
                sys.stderr.flush()
            except Exception:
                pass


def _stamp():
    """文件名时间戳：精确到**秒**。

    ★ 2026-10-08：原为 `%Y%m%d_%H%M`（只到分钟）。同一分钟里连跑两次
    （改个参数重扫、中止后立刻重来、或"测一次暗本底"点两下）会算出
    **同一个文件名**；而各任务打开文件分别用 `'w'`（新建，直接覆盖）
    或 `'a'`（续写，把两次数据接在一起）—— 两种都是**静默的数据损坏**。

    ★ 2026-10-20：实现收敛到 `sp_paths.stamp()`（唯一来源）。
      spectro_console / sp_wavelength_cal 以前各自还有一份分钟级时间戳，
      就是这个 bug 的漏网副本；现在全仓库只有一个实现。
      这里保留 `_stamp` 名字是为了不动既有调用点与测试。
    """
    return sp_paths.stamp()


def _backup_before_overwrite(path):
    """覆盖正式数据文件前，把上一版留成 `<文件>.bak`（只留一代）。

    ★ 2026-10-24（P1）：基线是固定名，下一次测量直接覆盖。以前覆盖后旧基线
      就没了 —— 新基线若测错（高压不对/遮光不严），连回退对照都没有。
      先 copy 再原子写 ⇒ 任何时刻至少有一份完整文件。
    返回 True=已备份 / False=没有旧文件 / None=备份失败（已发 issue）。
    """
    try:
        if not os.path.exists(path):
            return False
        shutil.copy2(path, path + '.bak')
        return True
    except OSError as e:
        emit({'t': 'issue', 'msg': '旧文件备份失败（仍会写新文件）：%r' % (e,)})
        return None


def unique_path(path):
    """文件已存在则自动加 `_2` / `_3` … 后缀，绝不覆盖已有数据。

    与 `_stamp()` 是两道**独立**防线：秒级时间戳把碰撞概率降到接近 0，
    这个函数保证"万一还是撞了"也不会毁掉先到的那份。
    返回真正可用的路径（调用方必须用返回值，不要再用原 path）。

    ★ 2026-10-20：实现同样收敛到 `sp_paths.unique_path()`。
    """
    return sp_paths.unique_path(path)


_SUMMARY_TLS = threading.local()


def summary_capture_begin():
    """开始捕获本线程的 summary 事件（daemon 的 inline 命令与结果契约用）。"""
    stack = getattr(_SUMMARY_TLS, 'stack', None)
    if stack is None:
        stack = []
        _SUMMARY_TLS.stack = stack
    frame = []
    stack.append(frame)
    return frame


def summary_capture_end(frame):
    """结束捕获并把内层 summary 向上合并到外层（rc44 P1-01）。

    `@result_contract` 自己会开一层 frame，daemon 的 inline 命令（auxstat）又在
    外层开了一层。旧实现只 pop 内层，成功 summary 留在被丢弃的 frame 里，外层
    永远拿不到 ⇒ 成功的 auxstat 被判成 auxstat_no_result。现在内层结果并入父层。
    """
    stack = getattr(_SUMMARY_TLS, 'stack', None)
    if stack and stack[-1] is frame:
        stack.pop()
        if stack:
            stack[-1].extend(frame)
    return frame


def result_contract(name):
    """P0-03：要求被装饰的命令**必须**给出显式业务结论。

    命令体正常返回却没有调用 business_summary（例如前置条件分支提前 return），
    会自动补一条 `ok=False, why='<name>_no_result'`；绝不把"没报错"当成成功。
    """
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *a, **kw):
            frame = summary_capture_begin()
            _raised = False
            try:
                return fn(self, *a, **kw)
            except Exception:
                _raised = True
                raise
            finally:
                summary_capture_end(frame)
                if not frame:
                    business_summary(
                        False, '%s_no_result%s' % (name, '_exception' if _raised else ''),
                        data_valid=False)
        return wrapper
    return deco


def long_task(fn):
    """把 Worker 方法标记为「长任务」：进入时置 `task_running`，退出（含异常）必清零。

    ★ 为什么必须由装饰器统一管（2026-10-08 修）
    ------------------------------------------
    daemon 的高压看门狗靠 `task_running` 判断"现在能不能把高压归零"。
    此前**会持续采集**的 8 条任务里只有 3 条（`do_darkscan` / `do_scan` /
    `do_tscan`）手工置了这个标志，另外 5 条没置：
        do_darkbase · do_wlcal · do_chain_check · do_aux1_test · mon_start
    后果：客户端一旦断连（超时 / 重连 / 关窗），8 秒后看门狗把高压归零，
    而任务还在继续跑 —— **后面所有点都是"无增益"的假数据，且不报错。**

    手工置位的问题是"新加一条长任务时容易忘了配对 try/finally"。
    换成装饰器后，配对只写一次，新任务只要记得贴标签就不会漏。
    回归用例见 `tools/scan_dry_run.py` 用例 21（用 AST 枚举 Worker 的
    所有长任务方法，逐个验证置位与清零，**包括抛异常时**）。

    嵌套调用安全：内层退出时恢复外层进入前的值，不会提前清零。
    """
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        prev = self.task_running
        self.task_running = True
        # ★ 2026-10-10：本次实际高压（人工登记）也跟着长任务走 —— 进任务先归零，
        #   由函数体按参数设置，出任务恢复原值。否则上一个任务登记的高压会
        #   残留进下一个任务的数据头（那比不登记更危险：写的是别的工况的值）。
        prev_hv = getattr(self, 'hv_manual', 0.0)
        prev_hv_given = getattr(self, 'hv_manual_given', False)
        self.hv_manual = 0.0
        self.hv_manual_given = False
        # ★ 2026-10-20：模式快照同样跟着长任务走（连续多任务一致性）。
        #   进任务解除锁定（此时 _mode_now() 仍读盘，供任务内 _task_mode_begin 拍快照用），
        #   出任务恢复外层进入前的值 —— 嵌套调用不会提前解锁。
        prev_mode = (getattr(self, 'trig_mode', sp_optics.TRIG_DEFAULT),
                     getattr(self, 'hv_mode', sp_optics.HV_DEFAULT),
                     getattr(self, 'mode_locked', False),
                     getattr(self, 'mode_bad', None))
        self.mode_locked = False
        self.mode_bad = []
        # ★ rc46（P1）：当前任务正在写的数据文件（重连快照 task_snapshot 用）
        prev_file = getattr(self, 'current_data_file', None)
        self.current_data_file = None
        # ★ 2026-11-03：触发频率登记与 Rate Error 统计跟着长任务走。
        #   触发频率由 do_scan/do_tscan 按参数设置；别的任务默认 0（未登记）。
        prev_trig_hz = getattr(self, '_task_trig_hz', 0.0)
        prev_rate = (getattr(self, '_rate_err_pts', 0),
                     getattr(self, '_rate_err_warned', False))
        self._task_trig_hz = 0.0
        self._rate_err_pts = 0
        self._rate_err_warned = False
        # ★ 2026-11-07（审计）：暂停是**本任务的状态**。原来「暂停中点中止/终止」
        #   时 wait_if_paused 直接返回、没有清 pause_req ⇒ 它还留着 True，
        #   下一次扫描一进主循环就自动暂停（现场表现为"新扫描不动"）。
        #   长任务之间没有嵌套，进任务统一清零即可。
        self.pause_req = False
        try:
            return fn(self, *a, **kw)
        finally:
            self.task_running = prev
            self.current_data_file = prev_file
            self.hv_manual = prev_hv
            self.hv_manual_given = prev_hv_given
            (self.trig_mode, self.hv_mode,
             self.mode_locked, self.mode_bad) = prev_mode
            self._task_trig_hz = prev_trig_hz
            (self._rate_err_pts, self._rate_err_warned) = prev_rate
            self.last_wl_delta = 0.0
            # ★ 2026-10-20：波长移动量也要复位 —— 任务第一点一律按"大行程"给足 settle
            #   （不知道光栅停在哪，宁可多等 0.9 s，也不要第一点测在没到位的位置上）。
            self._prev_set_wl = None
            self._last_move_nm = None
            # 快照只在本任务内有效：出任务必须清掉，否则下一个任务会用上一个任务的
            # 标定表/基线（比不拍更糟：看起来"有依据"，其实是别人的工况）。
            self.wlcal_snap = None
            self._bg_cache = {}
            self._bg_sha = {}   # ★ P1-27：实际读进来的基线哈希
            self._bg_applied = {}   # ★ 4.7：本次任务真的扣减过的基线（按 kind）
            # 下次任务重新尝试 BINB（降级只影响本任务）
            self._binb_downgraded = False
    wrapper._is_long_task = True      # 供用例 21 用 AST/属性枚举
    return wrapper


# ---- SR430 错误状态字节（手册 p.94 ERROR STATUS BYTE）----
ERR_BITS = {0: 'Plot Error', 1: 'Print Error', 2: 'Memory Error',
            3: 'Disk Error', 4: 'Unused', 5: 'Clock Unlock',
            6: 'Rate Error(触发过快)', 7: 'Overflow'}


def decode_errs(v):
    """ERRS? → (置位名列表, 非 bit6 的异常名列表)。

    bit6 = Rate Error：触发到来时上一条记录还在采集/累加。用 AUX 软触发时
    本来就可能偶发（建立过程会产生额外阈值穿越）⇒ 单 bit6 不算链路故障；
    其他位才是真的 SR430 错误。
    """
    try:
        i = int(float(str(v).strip()))
    except (TypeError, ValueError):
        return [], []
    if i < 0:
        return [], []
    bits = [ERR_BITS[b] for b in range(8) if (i >> b) & 1]
    unexp = [ERR_BITS[b] for b in range(8) if b != 6 and (i >> b) & 1]
    return bits, unexp


class Reading(NamedTuple):
    """`read_once` 的返回值：计数率(cps) + 总计数。

    ★ 2026-11-05：NamedTuple 仍可解包/下标（老的 `r[0]` / `cps, tot = r`
      全部兼容），但多了一层可读字段名，调用方不必再猜位置含义。
    """
    cps: float
    total: int


class PointResult(NamedTuple):
    """`_read_point_resilient` 的返回值（5 元组的老用法仍兼容）。

    counts=None 表示所有读数尝试都失败；sat=None 表示正常。
    """
    counts: object
    n_got: int
    sat: object
    read_tries: int
    sat_tries: int


class Worker:
    def __init__(self):
        self.gpib_ok = False
        self.sham_ok = False
        self.sham_err = None
        self.last_peak_bin = 0        # 最近一次采样里「单 bin 计数的最大值」（供界面显示）
        self.last_peak_idx = 0        # 峰值所在 bin 号（1 起数，与面板 bin # 对齐）
        self.last_bins = None         # 最近一次采样的 1024 个 bin（供「光标处计数」对表用）
        self.g = None
        self.ud = 0
        self.cif = None
        # ★ 2026-10-24（连接开关 P1）：connecting = 正在阻塞式连接仪器；
        #   _hv_at_disconnect = 断开瞬间的高压快照（断开**不归零**，界面要持续提醒）。
        self.connecting = False
        self.connect_stage = None          # 'sr430' / 'mono' / None（当前在等哪台）
        self.sr430_err = None              # no_adapter / no_response / lost
        # ★ rc52：单色仪能力快照（只读；连接时探测一次）
        #   失败/未读 = None；内容见 probe_mono_caps()。
        self.mono_caps = None
        self._sdk_desc_cache = {}
        # ★ rc7（2026-11-10）：Shamrock 返回码的**分类计数**，用于限频与诊断。
        #   键 = (函数名, 返回码)，值 = 出现次数。上限 64 项：参数/光栅号乱填时
        #   可能有很多组合，但不能无限长（长任务是几百点、每点都调 set）。
        self._sham_rc_seen = {}
        self._hv_at_disconnect = None
        self._ever_disconnected = False   # 是否发生过"断开/掉线"（区分启动即 OFF）
        self._hv_last = None              # 最后一次读到的有效高压（掉线时留证）
        # ★ 2026-10-10（fun）：**本次实际高压**（人工登记，V）。
        #   为什么需要：增压方式登记为 Local（面板电位器手动）时，程序既设不动也读不到
        #   高压 —— 数据头里那个 HV 只是 AUX2 的**残留值**。而 PMT 增益直接随高压变，
        #   事后拿到 CSV 根本不知道当时加了多少 ⇒ 无法判断两份数据能不能互比。
        #   0 = 未登记（Remote 模式正常态；Local 模式未登记时数据头会明确标"不可信"）。
        #   生命周期：每个长任务由 @long_task 复位为 0，只有函数体显式设置才生效，
        #   跑完自动恢复 —— 避免上一个任务的值残留到下一个任务的文件头。
        self.hv_manual = 0.0
        # ★ 2026-10-28：本次任务**是否显式给了** hv_manual（哪怕给的是 0）。
        #   0 V 是合法登记（操作者说"这次没加高压"），不能和"没给"混成一个 0.0 ——
        #   混了就会去读盘上的旧登记值，把"高压关着"写成 −1000 V。
        self.hv_manual_given = False
        # ★★ 2026-10-20 统一模式控制：本次任务**生效**的采集模式快照。
        #   为什么必须快照而不是每次现读 json：任务中途有人改了配置（GUI 与 daemon
        #   各持一份内存、还有人手改文件的情形），会出现"前半段按 Local 判、后半段按
        #   Remote 判" —— 同一份数据两套口径，而且**不报错**。
        #   快照由 @long_task 进出任务复位（连续多任务互不串味），由
        #   _task_mode_begin() 在任务第一行拍下并校验。
        #   非任务路径（单次读数 / 光路监测 / 进光预检）保持默认 B + remote，行为不变。
        self.trig_mode = sp_optics.TRIG_DEFAULT
        self.hv_mode = sp_optics.HV_DEFAULT
        self.mode_locked = False      # True = 任务内，判据一律用快照
        self.mode_bad = []            # 拍快照时发现的模式问题（空 = 模式正常）
        # 最后一次设波长时的标定修正量 Δ（nm；0=未修正/无修正）。数据头取用。
        self.last_wl_delta = 0.0
        # 上一次**实际下发**的波长 + 本次移动量（nm）—— settle 按位移量缩放的依据
        self._prev_set_wl = None
        self._last_move_nm = None
        # ★ 2026-10-29：连接之后的第一条扫描先采一条丢弃（见 _scan_warmup）。
        #   现场：daemon 冷启 + 连接后的第一条扫描出现过 310–360 nm 持续约 10 s
        #   的电学振荡，之后 9 条扫描都没有 —— 与"刚连上"这段状态有关。
        self._warmup_pending = False
        # ★★ 2026-10-20（审查第 14 条）：任务内快照。
        #   波长标定表 / 暗本底基线以前是**每点现读盘**（301 点 = 602 次 open），
        #   更要紧的是正确性：任务中途手改配置 ⇒ 同一份数据前后用两套 Δ/基线，
        #   而数据头只写一个版本号 ⇒ 事后完全看不出不一致。
        #   与 mode_locked 同一道闸门：进任务拍一次，循环内只读内存。
        self.wlcal_snap = None
        self._bg_cache = {}
        self._bg_sha = {}   # ★ P1-27：实际读进来的基线哈希
        self._bg_applied = {}   # ★ 4.7：本次任务真的扣减过的基线（按 kind）
        # ★ 必须是可重入锁（RLock），不是 Lock（2026-09-23 现场踩到死锁）：
        #   read_records() 会 `with io_lock:` 包住整段采集，
        #   而它内部又要调 fv('SCAN?')，fv() 自己也 `with io_lock:`。
        #   用普通 Lock 就是"自己等自己"→ 永久死锁（现象：扫描第 1 点卡死、
        #   一行数据都不落盘、且没有任何异常）。
        #   RLock 让同一线程可重复获取，语义正确且不改变跨线程互斥。
        self.io_lock = threading.RLock()
        # ★ rc66（修①）："每点多累加 n 条"（SR430 的 RSCN>1）在**本次会话**里
        #   是否可用。读回 RSCN? 对不上 ⇒ 仪器不认这个值 ⇒ 永久降级为 1 条，
        #   免得每个点都刷一条 issue。
        self._multi_rec_ok = True
        # 已经就"多条累加不可用"解释过没有（避免长扫描里刷屏）
        self._multi_rec_warned = False
        # ★ rc66（修②）：AUX 只读诊断的上一份读数 —— 长任务占着 io_lock 时
        #   用它当"旧快照"答复，而不是干等。
        self._aux_cache = {}
        self.keepalive_th = None
        self.keepalive_stop = threading.Event()
        self.cancel = False           # 协作式中止（保留兼容）
        self.quit_requested = False   # 是否收到过退出请求（用于主循环收尾）
        self.abort_seq = 0            # 中止序号：长任务只响应"本次运行期间"到达的中止
        # ★ 最近一次收到中止的时间戳（2026-10-07）：给保活一个"短暂让路"判据。
        #   为什么需要：abort_seq 只增不减，不能拿它当"是否正在中止"的布尔用
        #   （踩过的坑：保活曾写 `if self.abort_seq`，导致中止一次后保活永久静默）。
        self.abort_at = 0.0
        # ★ 暂停标志（2026-10-07）：与中止完全独立。
        #   为什么不用 abort_seq 兼任：中止是"计数器 + 序号比对"，语义是"本次运行期收到过中止"；
        #   暂停是"当前希望停下"，要能来回切换，用 bool 才自然。
        #   中止优先级高于暂停 —— 暂停中点中止，主循环里两个条件都命中，会走中止分支。
        self.pause_req = False
        # ★ 终止序号（2026-10-07）：与 abort_seq 两套独立计数器。
        #   abort    = 中止：当前点采完即停，数据保留、可续扫（"温和"）
        #   terminate= 终止：立即停，本次数据作废、不保留落盘（文件删除，"强硬"）
        #   分开的理由：中止是"这次先到这儿"，终止是"这次不算数"——
        #   数据处理口径不同，混用一个标志会让界面说不清发生了什么。
        self.terminate_seq = 0
        self._pre_task_abort = False
        # ★ 扫描"准备阶段"就被中止（光栅切换/探针/采暗本底）时为 True，
        #   用于给 scan_done 一个准确的 aborted 标记（2026-10-07）。
        self._pre_task_abort = False
        # 暂停时用于显示/心跳的进度快照（主循环每点更新）
        self._pause_i = 0
        self._pause_n = 0
        self._pause_nm = 0.0
        self._pause_pos = ''
        # ★ 长任务标志（2026-09-23 新增）：显式的"我正在长任务里"信号。
        #   为什么必须有它：保活（start_keepalive）原来靠 `abort_seq or mon['on']`
        #   判断"是否正在跑任务"，但**扫描不属于这两种**——
        #   abort_seq 是"是否收到过中止"的计数器（长任务靠序号比对判断），不是布尔；
        #   mon['on'] 只管光路监测。结果保活会在扫描期间插进来轻触单色仪，与扫描抢设备。
        #   所以整改法 = 加这个显式标志，保活 / 看门狗 / 其它后台逻辑统一看它。
        #   ⚠️ 绝不要改 abort_seq 的语义（改成布尔会破坏现有中止逻辑）。
        self.task_running = False     # 长任务（扫描等）进行中 → 后台逻辑让路
        self.task_name = ''           # 当前长任务名（供界面/日志显示）
        # ★ rc46（P0-03）：设备配置异常状态（如 RSCN 恢复失败）——非 None 时
        #   采集事务拒绝继续（不带着已知配置异常继续采数据），由标准配置/重连清除。
        self.device_cfg_fault = None
        self.mon = {'on': False, 'th': None, 'csv': None, 't0': 0.0, 'rows': 0,
                    'peak': 0.0, 'csv_path': None,
                    'drops': 0, 'retries': 0,   # 丢弃点 / 本点重试次数
                    # ★ rc45（P0-03）：监测线程生命周期状态。
                    #   idle            —— 没有监测在跑
                    #   running         —— 监测线程在跑
                    #   stopping        —— 已请求停止，线程正在收尾（仍占用仪器）
                    #   stop_unconfirmed—— 停止超时，线程是否退出未确认（仍占用仪器）
                    'state': 'idle', 'run_id': 0}
        # ★ 2026-09-26：采集窗口改为实例属性（原为模块常量 REC_WINDOW）
        #   原因：提速方案要按光强切换 BWTH 档位，窗口随之改变；
        #   所有"等窗口 / 算 cps"的地方都必须用同一个值，否则 cps 口径会错。
        #   模块常量 REC_WINDOW 保留为默认值（未走 do_scan 的路径作缺省显示）。
        self.bwth = DEFAULT_BWTH
        self.t_bin = BIN_WIDTH[self.bwth]
        self.rec_window = NBINS * self.t_bin
        # ★ 2026-11-19：最近一次 set_bwth 的失败原因（None = 成功）。
        #   'comm' = 回读查询没应答（GPIB）；'mismatch' = 回读到别的档位（真没写进）。
        #   调用方据此选文案 —— 两者的处置完全不同，不能混成一句"设置失败"。
        self.bwth_last_err = None
        # ★ 2026-11-03：判"空缓冲"的地板参照 —— **当前采集窗**下最近一次非空的总计数。
        #   窗口一变就作废（0.0105 s 的窗和 0.3355 s 的窗不可比），所以连着窗宽一起存。
        self._win_ref_total = None
        self._win_ref_at = None
        # ★ 2026-09-26：BINB? 首次使用时的自动校验标志（见 _read_bins）。
        #   只做一次：把二进制读数与 ASCII 读数逐值比对，不一致就自动回退，绝不静默出错。
        self._binb_verified = False
        # ★ 连续失败计数：BINB? 失败一次要白等约 10 s（超时），所以连续失败 2 次
        #   就把**本任务**切回 ASCII，不再每点重试（否则这个扫描会慢得离谱）。
        #   ★ 2026-10-20：从"进程级永久"改成"任务级" —— 详见下面 _binb_downgraded。
        self._binb_fails = 0
        # ★ 2026-10-20：BINB 连败时的**本次任务内**降级标志（原来是改全局
        #   SCAN_READ_MODE 永久切 ASCII ⇒ 一次链路抖动就让后续所有扫描全程慢
        #   2.4 s/点，而且必须重启 daemon 才恢复，日志里那行 issue 早被刷走）。
        self._binb_downgraded = False
        # ★ 2026-09-26：read_records 的分段计时（准备 / 触发等待 / 收尾+读数），
        #   供 do_scan 打印，用来定位"每点为什么 19 s"这种问题。
        self.last_timing = (0.0, 0.0, 0.0)
        # ★ BINB? 的读诊断：(EOS关闭成功?, EOS原值, 折返次数, 耗时, 收到字节数)
        self.last_binb_stat = None
        # ★★ 2026-11-10：GPIB 通道"脏"标记（防「问 A 答 B」整体错位一条）
        #   现场实测（本机接 SR-2357）：连续查询时
        #       问 AUX1? 得 14   ← 那是 BWTH 的值
        #       问 DCSL? 得 −0.2 ← 那是 TRLV 的值
        #   根因是 `qy()` 读超时后**没有排空设备侧迟到的应答**，于是下一条查询
        #   把它读走、再下一条读再上一条……整体滞后一条。
        #   最要命的是**读数全部合法**：14 是合法 BWTH，−0.2 是合法触发电平，
        #   任何只做"有没有值"的检查都发现不了。
        #   处置：写/读失败 ⇒ `_gpib_soiled()`（立刻排空 + 置 dirty），
        #        下次查询**写之前**再排空一次（迟到应答可能隔一会儿才吐出来）。
        self._gpib_dirty = False
        self._gpib_stale = 0        # 累计"不干净事务"次数（诊断用，连接成功时归零）
        self.last_gpib_stale = None  # 最近一次不干净的原因（诊断命令可读）
        # ★ 2026-11-12：**连续**失败计数（成功查询即清零）—— 用于触发设备清除。
        #   与 _gpib_stale（累计诊断值）区分：只有"连着失败"才说明设备卡住了，
        #   偶尔一次超时不该打断采集去做 ibclr。
        self._gpib_stale_run = 0
        self._in_devclr = False     # 正在做 ibclr 恢复（防止 _gpib_soiled 递归升级）

    # ---------- GPIB ----------
    def drain_gpib(self, maxn=40):
        """清空 SR430 输出队列里的残留响应。

        为什么需要（2026-09-23 现场实测）：被中断的事务会留下没被读走的响应，
        之后所有查询都会错位——症状是问 `AUX2?` 却返回 `*IDN?` 的字符串。

        ★ 2026-11-10 修两处（都是"看起来在排空、其实没排到"的假象）：
          ① **每次 `ibrd` 前清 buffer**。以前靠 `if not b.value: break` 判读完，
             但 `ibrd` 失败时**不会写 buffer** ⇒ 读到的是上一次的内容，于是
             一直判"还有数据"，空转满 `maxn` 次（40 × 100 ms ≈ 4 s）。
          ② 判停改用**返回值**：`ibsta` 的 ERR 位、或 `ibcntl` 字节数为 0，都算读完。
             不再依赖 buffer 里残留的旧字节。
        """
        g, ud = self.g, self.ud
        if g is None:
            return 0
        b = ctypes.create_string_buffer(4096)      # ★ 提出循环：一次就够（2026-10-20）
        _cntl = getattr(g, 'ThreadIbcntl', None)
        try:
            g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
            g.ibtmo(ud, 8)                 # 100 ms
            n = 0
            while n < maxn:
                b.value = b''              # ★ 先清：ibrd 失败时不复用上一次的内容
                # ★★ 2026-11-12：不要先判 ibsta 错误位就退出。
                #   与 sp_bins 的已知结论一致：`ibrd` 报超时时缓冲里往往
                #   已经有数据了，先判错误位等于把到手的数据丢掉。
                #   改为**先取字节数**：真有数据就继续排；字节数为 0 才算排空。
                #   （迟到应答若此刻还没到，由「下一条查询前再排」+ 连续失败
                #     升级 ibclr 兜底，不在这里靠空转猜。）
                g.ibrd(ud, b, 4095)
                got = _cntl() if _cntl is not None else len(b.value)
                if not got:
                    break
                n += 1
            return n
        except Exception:
            return 0
        finally:
            # ★★ 2026-10-20：恢复超时档**必须无条件执行**。
            #   以前这行在 try 内：`ibtmo(ud,8)` 之后、`ibtmo(ud,11)` 之前只要
            #   抛一次异常，NI-488.2 的超时档就永久停在 100 ms，而后续所有
            #   `qy()`（timeout=None，不重设）都按 100 ms 超时 ⇒
            #   "连上了但 *IDN?/AUX2?/SCAN? 大面积失败"，且重启才好。
            try:
                g.ibtmo(ud, 11)
            except Exception as e:               # noqa: BLE001
                # ★ 2026-12-01：**这里不能静默**。超时档停在 100 ms 的后果就是
                #   上面注释写的那条：后续所有 `qy()` 都按 100 ms 判超时 ⇒
                #   "连上了但 *IDN? / AUX2? / SCAN? 大面积失败"，且只有重启才好。
                #   原来 `pass`，用户只看到"仪器连上了却读不出东西"，
                #   根因在日志里一个字都没有 —— 排障要绕很久。
                #   限流见 `_IBTMO_FAIL`；severity=err（会导致大面积读失败）。
                if not _IBTMO_FAIL:
                    _IBTMO_FAIL.append(1)
                    emit({'t': 'issue', 'severity': 'err',
                          'msg': (u'★ GPIB 超时档恢复失败（ibtmo ud,11：%r）——'
                                  u'后续查询可能大面积超时。'
                                  u'请断开仪器重连（或重启常驻服务）。' % (e,))})

    def open_gpib(self):
        # ★ rc45（P1-01）：重连前先确认旧句柄已释放 —— 旧实现直接 ibdev() 新句柄
        #   并覆盖 self.g/self.ud，旧句柄就此泄漏（而且失败原因被吞掉）。
        #   释放不成功就不许重连（否则句柄越开越多）。
        if self.g is not None and self.ud:
            if not self.close_gpib():
                emit({'t': 'issue', 'code': 'gpib_release_failed_before_open',
                      'msg': u'★ 上一次 GPIB 句柄未能释放 → 本次不再打开新句柄；'
                             u'请重启服务或人工核对设备占用'})
                return False
        try:
            g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
        except OSError:
            self.sr430_err = 'no_adapter'
            return False
        for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
            getattr(g, fn).restype = ctypes.c_int
        g.ibdev.argtypes = [ctypes.c_int] * 6
        g.ibdev.restype = ctypes.c_int
        g.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
        g.ibwrt.restype = ctypes.c_int
        g.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
        g.ibrd.restype = ctypes.c_int
        g.ibclr.argtypes = [ctypes.c_int]
        g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
        # ★ P1：断开时用 ibonl(ud,0) 显式释放 GPIB 句柄
        g.ibonl.argtypes = [ctypes.c_int, ctypes.c_int]
        g.ibonl.restype = ctypes.c_int
        ud = g.ibdev(0, 8, 0, 11, 1, 0)
        if ud & 0x8000:
            self.gpib_ok = False
            self.sr430_err = 'no_adapter'
            return False
        self.g, self.ud = g, ud
        g.ibtmo(ud, 11)                    # 3 s 超时

        # ★ 顺序很重要（2026-09-23 实测）：
        #   原来"ibclr → 立刻问 *IDN?"会在设备处于异常态时必失败
        #   （被中断的采集留下的半截事务会让 device clear 后的第一次读取拿不到东西）。
        #   改为：先清队列 → 直接问一次；不通再做 device clear 重试几次。
        idn = None
        with self.io_lock:
            self.drain_gpib()
            idn = self.qy('*IDN?')
            if not (idn and idn.strip()):
                try:
                    self.g.ibclr(ud)       # device clear：清掉设备的异常状态
                except Exception:
                    pass
                time.sleep(0.5)
                for _ in range(3):
                    self.drain_gpib()
                    idn = self.qy('*IDN?')
                    if idn and idn.strip():
                        break
                    time.sleep(0.4)
        self.gpib_ok = bool(idn and idn.strip())
        if self.gpib_ok:
            self.sr430_err = None
            self._gpib_stale = 0          # ★ 连接干净 ⇒ 脏计数归零（诊断口径）
            self.last_gpib_stale = None
            self.device_cfg_fault = None  # ★ rc46：新会话清除上次的配置异常状态
            with self.io_lock:
                self.drain_gpib()          # 收尾：清掉可能残留的尾巴
                self._gpib_dirty = False
        else:
            self.sr430_err = 'no_response'
            emit({'t': 'log', 'msg': 'GPIB 已打开但 SR430 无响应（*IDN? 空）→ 可试拔插 GPIB-USB-HS'})
        return self.gpib_ok

    def wr(self, c):
        # ★ 2026-10-24（P2）：GPIB 原语自持**可重入**锁。以前只有 fv() 加锁，
        #   诊断路径直接 qy/wr ⇒ 保活线程的 drain 可能把回复读走（回包错位）。
        #   io_lock 是 RLock：read_records 等已持锁的路径再进一次不会死锁。
        # ★ rc45：ibwrt 返回的是 ibsta 状态字 —— 只有 ERR(0x8000) / TIMO(0x4000)
        #   代表失败；按 `& 0x8000` 单判会漏掉 TIMO、把 None/野值当成成功。
        with self.io_lock:
            _st = self.g.ibwrt(self.ud, c.encode(), len(c))
            try:
                return (int(_st) & (GPIB_ERR | GPIB_TIMO)) == 0
            except (TypeError, ValueError):
                return False

    def _gpib_iberr(self):
        """最近一次 GPIB 操作的错误码（NI-488.2 的 iberr）。6 = EABO（超时/操作中止）。"""
        try:
            return int(self.g.ThreadIberr())
        except Exception:                            # noqa: BLE001
            return -1

    def _gpib_soiled(self, why):
        """一次查询没干净收尾 → 排空 + 标记通道待清。

        ★ 为什么"排空"和"标记"两件事都要做：
          · 排空只能清掉**已经到达**的迟到应答；
          · 读超时往往正是"设备还没准备好"——它可能过一会儿才吐，那一刻的应答
            会落进下一条查询。所以必须让下一条在**写之前**再排一次。
        ★ 为什么不逐条报 issue：设备不在时探活每秒失败一次，会刷爆右栏，
          真正的问题反而被埋掉。这里只计数 + 首条/每 20 条打一条 log。
        """
        self._gpib_stale = getattr(self, '_gpib_stale', 0) + 1
        self._gpib_stale_run = getattr(self, '_gpib_stale_run', 0) + 1
        self.last_gpib_stale = why
        # ★ 2026-12-10（审查 P1-15）：排空失败不能记成"已排空"
        _drained = False
        try:
            self.drain_gpib()
            _drained = True
        except Exception:                            # noqa: BLE001
            pass
        self._gpib_dirty = True
        if self._gpib_stale == 1 or self._gpib_stale % 20 == 0:
            emit({'t': 'log',
                  'msg': (u'GPIB 事务未干净收尾（%s）→ %s，'
                          u'下一条查询会「先清再写」（累计 %d 次，连续 %d 次）'
                          % (why,
                             u'已排空并标记通道待清' if _drained
                             else u'排空失败（保留待清标记，下条重试）',
                             self._gpib_stale, self._gpib_stale_run))})
        # ★★ 2026-11-12：连续失败说明设备可能卡在「说话者」状态 —— 排空
        #   清不掉它已经挂起的输出，必须设备清除(ibclr)复位接口；否则会一路
        #   失败到被 keepalive 误判「已掉线」（现场硬件正常，就是这条）。
        if (self._gpib_stale_run >= 3 and getattr(self, 'gpib_ok', False)
                and not getattr(self, '_in_devclr', False)):
            self._device_clear(u'连续 %d 次 GPIB 事务未收尾' % self._gpib_stale_run)

    def _device_clear(self, why):
        """设备清除（`ibclr`）：把 SR430 从卡住的「说话者/监听者」状态复位。

        ★ 2026-11-12 现场：硬件正常，但 GPIB 事务连续失败（写失败/读超时）。
          软件原来只做「排空 + 先清再写」，排不掉设备已挂起的输出 ⇒ 一直失败，
          最后被 keepalive 判成「SR430 已掉线」（误判）。
          `ibclr` 会终止设备挂起的输出、清输入/输出缓冲，是这种情况的标准恢复；
          以前只在 `open_gpib`（手动重连）里用过，采集途中没有兜底。

        ★ 设备清除可能把采集参数打回默认 ⇒ 清完核对并写回 BWTH，避免用错
          窗口算 cps（正是 `BWTH 设置失败` 想拦的那类错误）。
        ★ `_in_devclr` 防止恢复过程中的失败再次触发升级（递归）。
        """
        if getattr(self, '_in_devclr', False):
            return False
        g, ud = self.g, self.ud
        if g is None:
            return False
        self._in_devclr = True
        try:
            with self.io_lock:
                try:
                    g.ibclr(ud)
                except Exception:                    # noqa: BLE001
                    return False
                time.sleep(0.25)
                self.drain_gpib()
                self._gpib_dirty = False
            self._gpib_stale_run = 0
            emit({'t': 'log',
                  'msg': u'GPIB 事务连续失败（%s）→ 已发设备清除(ibclr)复位接口'
                         % why})
            try:
                self._rewrite_bwth_after_clear()
            except Exception:                        # noqa: BLE001
                pass
            return True
        finally:
            self._in_devclr = False

    def _rewrite_bwth_after_clear(self):
        """设备清除后核对 BWTH：被打回默认就按当前任务档位写回并回读。

        ★ 2026-11-19：写回这一步改走 `set_bwth()`（自带重试）—— 设备清除
          刚做完时首次查询常常还拿不到应答（11-16 20:29 实录「写回 BWTH=14
          → 回读 None」连发两条）。这里读不到不能当成"档位错"报警，只留痕。
        """
        want = int(getattr(self, 'bwth', DEFAULT_BWTH))
        got = self.fv('BWTH?')
        try:
            if got is not None and int(got) == want:
                return
        except (TypeError, ValueError):
            pass
        got2 = self.set_bwth(want)
        emit({'t': 'log',
              'msg': u'设备清除后写回 BWTH=%d → 回读 %s%s'
                     % (want, got2,
                        u'' if got2 == want else u'（仍没确认，下一点读档时会再核）')})

    def qy(self, c, timeout=None):
        """查询：写一条，读一条。

        ★★ 2026-11-10 修「问 A 答 B」——查询与应答**整体错位一条**：
          原实现读超时后直接 `return None`，设备侧那条迟到的应答留在队列里，
          下一条查询就把它读走，此后每条都滞后一条。真机实测的症状：
              问 AUX1? 得 14（BWTH 的值）、问 DCSL? 得 −0.2（TRLV 的值）
          而这些值**全都合法**，只判"有没有值"的路径发现不了。
          处置：写失败 / 读失败 ⇒ `_gpib_soiled()`；下一轮进入时若通道仍是脏的，
          **写之前**先排空一次（迟到应答可能隔一会儿才吐）。
        """
        with self.io_lock:
            if getattr(self, '_gpib_dirty', False):
                # 上一次没干净收尾 ⇒ 先清再写，否则这条就是在读别人的答案
                self.drain_gpib()
                self._gpib_dirty = False
            if timeout is not None:
                self.g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
                self.g.ibtmo(self.ud, timeout)
            try:
                if not self.wr(c):
                    self._gpib_soiled(u'写失败：%s' % c)
                    return None
                b = ctypes.create_string_buffer(4096)
                r = self.g.ibrd(self.ud, b, 4095)
                if r & 0x8000:
                    _err = self._gpib_iberr()
                    self._gpib_soiled(u'读失败：%s（iberr=%s%s）'
                                      % (c, _err, u'，超时/EABO' if _err == 6 else u''))
                    return None
                s = b.value.decode('latin1').strip()
                self._gpib_stale_run = 0      # ★ 成功即证明链路已恢复
                return ','.join(s.split(',')[-2:]) if c.startswith('*IDN') else s
            finally:
                # ★ 超时档恢复**必须**在 finally 里：中途任何异常都不能把 100 ms
                #   或 1 s 的档留给后续命令（2026-10-20 踩过的坑，见 drain_gpib）。
                if timeout is not None:
                    self.g.ibtmo(self.ud, 11)

    def fv(self, c):
        with self.io_lock:
            try:
                return float(self.qy(c))
            except (TypeError, ValueError):
                return None

    def _current_grating(self):
        """单色仪**当前实际**光栅号（1/2）；读不到返回 None。

        ★ rc45（P0-02）：标定修正必须按"实际用的那片光栅"选表。沿用当前光栅
          模式下，任务里记的目标光栅是 0，按波长推断会把 G1/G2 用反。
        """
        if not getattr(self, 'sham_ok', False) or self.cif is None:
            return None
        try:
            gr = ctypes.c_int(0)
            rc = self.cif.ShamrockGetGrating(0, ctypes.byref(gr))
            if (int(rc) & 0xFFFFFFFF) == SHAMROCK_OK and gr.value in (1, 2):
                return int(gr.value)
        except Exception:                        # noqa: BLE001
            return None
        return None

    def _resolve_grating(self, grating=None, wl=None):
        """把"目标光栅"解析成**实际使用**的光栅号（1/2）；实在拿不到才按波长推断。

        优先级：显式 1/2 → 当前实际光栅 → 按波长推断（并留痕说明是推断值）。
        """
        if grating in (1, 2):
            return int(grating), 'explicit'
        _cur = self._current_grating()
        if _cur in (1, 2):
            return _cur, 'current'
        _g = wl_cal.grating_for(wl) if wl is not None else 1
        return _g, 'inferred'

    def _set_wl(self, w, grating=None):
        """设波长，**自动应用五点标定修正**（2026-10-19 fun：标定结果写进程序）。

        标称 W → 实际设 (W − Δ)，Δ 查 wl_cal（G1 三点插值 / G2 常数，配置可关）。
        返回 (rc, Δ)。修正量同时记到 self.last_wl_delta，供数据头/日志取用。

        ★ rc45（P0-02）：`grating` = **本次实际使用**的光栅号。修正表必须按
          实际光栅选 —— 同一个分界波长用 G1 与 G2 各测一次时，两者要分别套
          Δλ₁ 与 Δλ₂；旧实现不传光栅、按波长推断，双光栅重叠点会套错表，
          与质量报告的分类口径也不一致。

        ★ do_wlcal 标定扫描**不走这里**（它量的是原始偏差，修正了就没法标）——
          wlcal 内部直接调 self.set('ShamrockSetWavelength', ...)。
        ★ 修正失败（配置损坏等）不拦路：退回原值照常设，仪器优先于便利。
        ★ 2026-10-20：顺带记录**本次实际移动了多少 nm**（`_last_move_nm`），
          供 settle 按位移量缩放（见 settle_for）。
        """
        _snap = getattr(self, 'wlcal_snap', None)
        if _snap is None:
            if getattr(self, 'task_running', False):
                emit({'t': 'issue', 'code': 'wlcal_snapshot_missing',
                      'msg': '★ 任务运行中缺少标定快照 → 拒绝设波长（不能退回逐点读盘）'})
                business_summary(False, 'wlcal_snapshot_missing',
                                 data_valid=False)
                return -1, 0.0
            try:
                _snap = wl_cal.snapshot()
                self.wlcal_snap = _snap
            except Exception as _e:                      # noqa: BLE001
                emit({'t': 'issue', 'code': 'wlcal_snapshot_missing',
                      'msg': '★ 取标定快照失败 → 拒绝设波长：%r' % (_e,)})
                business_summary(False, 'wlcal_snapshot_missing',
                                 data_valid=False)
                return -1, 0.0
        if isinstance(_snap, dict) and 'data' in _snap:
            if not _snap.get('reliable', True):
                emit({'t': 'issue', 'code': 'wlcal_snapshot_unreliable',
                      'msg': '★ 标定快照不可靠 → 拒绝设波长，不拿回退标定继续采集'})
                business_summary(False, 'wlcal_snapshot_unreliable',
                                 data_valid=False)
                return -1, 0.0
        try:
            _act_g, _g_src = self._resolve_grating(grating, w)
            w_set, dl, _g = wl_cal.apply_snap(_snap, w, grating=_act_g)
            self.last_wl_grating = _act_g
            self.last_wl_grating_src = _g_src
        except Exception as _e:                          # noqa: BLE001
            if getattr(self, 'task_running', False):
                emit({'t': 'issue', 'code': 'wlcal_apply_failed',
                      'msg': '★ 标定修正失败 → 拒绝设波长：%r' % (_e,)})
                business_summary(False, 'wlcal_apply_failed',
                                 data_valid=False)
                return -1, 0.0
            w_set, dl = float(w), 0.0
        self.last_wl_delta = dl
        _prev = getattr(self, '_prev_set_wl', None)
        self._last_move_nm = (None if _prev is None
                              else abs(float(w_set) - float(_prev)))
        self._prev_set_wl = float(w_set)
        return self.set('ShamrockSetWavelength', 0, ctypes.c_float(w_set)), dl

    def _settle_wait(self, c):
        """本次该等多久让波长到位（秒）。

        c['settle'] > 0 → **强制**用这个值（A/B 对照、或怀疑机械没到位时的回退开关）；
        否则按本次实际位移量缩放（settle_for）。
        """
        try:
            v = float(c.get('settle') or 0.0)
        except (TypeError, ValueError):
            v = 0.0
        if v > 0:
            return v
        return settle_for(getattr(self, '_last_move_nm', None))

    def _dclv_guard(self, what):
        """鉴别器阈值提示（rc74）：−2 mV 落在高压引线干扰的分布峰顶。

        标准工作点是 −0.010 V（2026-11-04 定）。−2 mV 下远端本底可到几十 kcps
        且与波长无关；
        扫描里还会在个别整点位置出现"固定伪峰"（2026-10-30 的六条即此，
        机制是移波后 1–2 s 的电学 EMI 瞬态）。只告警、不拦：阈值仍归操作者。
        """
        try:
            v = float(self.qy('DCLV?'))
        except (TypeError, ValueError):
            return
        if not math.isfinite(v):
            return
        if v > -0.003 + 1e-9:
            emit({'t': 'issue', 'msg': '★ 鉴别器阈值 DCLV=%.4f V（高于 −0.003 V）：标准工作点'
                                       '是 −0.010 V。浅阈值会放进高压引线干扰（−2 mV 本底可达几十 kcps'
                                       '且与波长无关；−4 mV 仍踩在干扰脉冲幅度分布最陡处），%s数据不宜作定量/认线。'
                                       % (v, what)})

    def _exit_slit_registered(self):
        """人工登记的出口缝刻度（取首段数字；含"（登记于…）"说明也能正确截取）。"""
        try:
            v = (sp_optics.exit_slit_text() or '').strip()
        except Exception:                                # noqa: BLE001
            return ''
        return v.split()[0].split('（')[0].strip() if v else ''

    def _exit_slit_guard(self, what):
        """出口缝刻度提示（rc75）：标准口径只认 10，只告警不硬拦。

        出口缝无电机/无编码器，SDK 读不到，只能比对人工登记值。
        标定表与线宽基准都按刻度 10 建立；非 10 的数据可能是刻意的缝宽对照实验，
        硬拦会堵死这类用途 ⇒ 如实告知"不能按标准口径报峰位/定量"。
        """
        tok = self._exit_slit_registered()
        try:
            ok = abs(float(tok) - STD_EXIT_SLIT) < 1e-6
        except (TypeError, ValueError):
            ok = False
        if ok:
            return True
        if not tok:
            emit({'t': 'issue', 'msg': u'★ 出口缝刻度未登记（标准 %.0f）：%s继续；'
                                       u'数据头会写"未登记"，标定表/线宽只对 %.0f 有效，'
                                       u'事后不可比。' % (STD_EXIT_SLIT, what, STD_EXIT_SLIT)})
        else:
            emit({'t': 'issue', 'msg': u'★ 出口缝刻度=%s（标准只保留 %.0f）：%s继续；'
                                       u'标定表/线宽只对 %.0f 有效，非 %.0f 的峰位与定量结果'
                                       u'不按标准口径使用（确需对比请单独建表）。'
                                       % (tok, STD_EXIT_SLIT, what,
                                          STD_EXIT_SLIT, STD_EXIT_SLIT)})
        return False

    # ---------- Shamrock ----------
    def probe_shamrock(self, timeout=120):
        """单色仪探测。

        ★ 实测（2026-09-22）：空闲后首次连接，SDK 初始化后读参数可能耗时 25~30 秒
          （设备唤醒/重新同步），总耗时可达 ~35 秒；随后的连接只要 7~8 秒。
          2026-09-23 复测：冷态（隔夜后首次）Initialize 实测高达 **36.5 秒**，
          加上读参数共 **64.7 秒** —— 原 70 秒超时只差 5 秒就误判。故放宽到 120 秒。
        """
        probe = os.path.join(BASE, 'py32', 'sham_probe.py')
        try:
            p = subprocess.Popen(
                [sys.executable, '-u', probe], stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                errors='replace', cwd=BASE,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except Exception as e:
            return {'ok': False, 'err': repr(e)}
        t0 = time.time()
        warned = False
        out = ''
        while True:
            try:
                out, _ = p.communicate(timeout=5)
                break
            except subprocess.TimeoutExpired:
                el = time.time() - t0
                if not warned and el > 12:
                    emit({'t': 'log', 'msg': '  单色仪正在唤醒（空闲后首次连接约需 30~60 秒，'
                                             '请稍候，不要关窗口）…'})
                    warned = True
                if el > timeout:
                    emit({'t': 'log', 'msg': '  探测超过 %d 秒仍无响应 → 清理子进程' % timeout})
                    p.kill()
                    try:
                        p.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        emit({'t': 'log', 'msg': '  ⚠ 子进程未能按时退出'})
                    time.sleep(1.5)
                    return {'ok': False, 'err': 'timeout'}
        lines = [x for x in (out or '').strip().splitlines() if x.strip()]
        if not lines:
            return {'ok': False, 'err': 'no_output'}
        try:
            return json.loads(lines[-1])
        except ValueError:
            return {'ok': False, 'err': 'bad_output'}

    def ftdi_kick(self, tries=3, timeout=30, cycle=False):
        """FTDI D2XX 软复位（清端点），失败重试；返回最后一次结果"""
        script = os.path.join(BASE, 'py32', 'ftdi_kick.py')
        last = {'ok': False, 'err': 'not_run'}
        for i in range(tries):
            try:
                cmd = [sys.executable, '-u', script] + (['cycle'] if cycle else [])
                r = subprocess.run(cmd, capture_output=True,
                                   text=True, encoding='utf-8', errors='replace',
                                   timeout=15, cwd=BASE,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                lines = [x for x in (r.stdout or '').strip().splitlines() if x.strip()]
                last = json.loads(lines[-1]) if lines else {'ok': False, 'err': 'no_output'}
            except subprocess.TimeoutExpired:
                last = {'ok': False, 'err': 'timeout'}
                # 卡住的 kick 子进程也要清干净
            except Exception as e:
                last = {'ok': False, 'err': repr(e)}
            if last.get('ok'):
                return last
            time.sleep(1.5)
        return last

    def ftdi_busy(self):
        """D2XX 秒级预检：设备是否被别的进程占用（避免 SDK 挂死）"""
        script = os.path.join(BASE, 'py32', 'ftdi_kick.py')
        try:
            r = subprocess.run([sys.executable, '-u', script, 'check'],
                               capture_output=True, text=True, encoding='utf-8',
                               errors='replace', timeout=30, cwd=BASE,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            lines = [x for x in (r.stdout or '').strip().splitlines() if x.strip()]
            return json.loads(lines[-1]) if lines else {'busy': False, 'ok': False}
        except Exception:
            return {'busy': False, 'ok': False}

    def _gpib_status_failed(self, status):
        """ibsta 状态字 → (是否失败, 说明文字)。

        ★ rc45：按 NI-488.2 位定义判断 —— 只有 ERR(0x8000) / TIMO(0x4000) 算失败；
          END(0x2000) / CMPL(0x0100) 置位不算错误。状态未知（None）**不能**当成功。
        """
        if status is None:
            return True, 'status_unknown'
        try:
            s = int(status) & 0xFFFF
        except (TypeError, ValueError):
            return True, 'status_invalid'
        if s & GPIB_ERR:
            return True, 'err(0x%04X)' % s
        if s & GPIB_TIMO:
            return True, 'timo(0x%04X)' % s
        return False, '0x%04X' % s

    def close_gpib(self):
        """释放 GPIB 句柄（`ibonl ud,0`）→ True=确认释放 / False=释放失败。

        ★ 2026-10-24（连接开关 P1）：这是"断开仪器"的一半。必须显式释放，
          否则 daemon 长期活着时句柄一直占着；反复开关会泄漏句柄。
          注意：**不碰 AUX2**（fun 定：断开不归零），高压保持硬件最后设定值。
        ★ rc43（复审 P0-02）：释放失败时不能清掉句柄假装成功 —— 保留句柄供
          重试，同时如实返回 False，关闭结果据此报 gpib_released=False。
        ★ rc45：按 **ibsta 状态字**判定（ERR/TIMO 才算失败），不再是 `!= 0`。
        """
        # ★ rc46（P0-02）：保活线程未确认退出时不得释放 GPIB 句柄（它可能正在用）。
        if self._keepalive_busy():
            emit({'t': 'issue', 'code': 'gpib_release_keepalive_running',
                  'severity': 'warn',
                  'msg': u'保活线程仍在运行 → 不释放 GPIB 句柄（避免与保活线程并发'
                         u'访问仪器）；句柄保留，请稍后再试'})
            return False
        ok = True
        with self.io_lock:
            try:
                if self.g is not None and self.ud:
                    _rcv = self.g.ibonl(self.ud, 0)
                    _bad, _why = self._gpib_status_failed(_rcv)
                    if _bad:
                        ok = False
                        emit({'t': 'issue', 'code': 'gpib_release_failed',
                              'severity': 'warn',
                              'msg': u'GPIB 句柄释放失败（ibonl ud,0 → %s）——'
                                     u'句柄保留待重试；请人工确认设备占用'
                                     % (_why,)})
            except Exception as e:               # noqa: BLE001
                ok = False
                emit({'t': 'issue', 'code': 'gpib_release_failed',
                      'severity': 'warn',
                      'msg': u'GPIB 句柄释放失败（ibonl ud,0：%r）——'
                             u'句柄保留待重试；请人工确认设备占用' % (e,)})
            if ok:
                self.g = None
                self.ud = 0
                self.sr430_err = None        # 主动断开：不是故障
                self.gpib_ok = False         # ★ rc44：只有确认释放才清连接标志
        return ok

    def close_shamrock(self):
        """无条件释放本进程持有的 SDK 句柄 → True=确认释放 / False=SDK 关闭失败。

        ★ 关键（2026-09-22 实测）：关闭句柄后**立刻补一次 D2XX 软复位**，
          把设备留在干净状态 —— 否则下一次 Initialize 会挂住
          （实测同进程"复位→初始化"连续 3 次全部成功，每次仅 7 秒）。
        ★ rc43（复审 P0-02）：ShamrockClose 抛异常时不能把 cif 置 None 假装
          已释放；保留句柄并返回 False，让关闭结果如实报告 shamrock_released。
        """
        # ★ rc46（P0-02）：保活线程未确认退出时**不得释放** SDK 句柄 ——
        #   保活线程可能正卡在 SDK 调用里，释放句柄会与它并发访问同一设备。
        if not self.stop_keepalive():
            emit({'t': 'issue', 'code': 'shamrock_release_keepalive_running',
                  'msg': u'保活线程未确认退出 → 不释放单色仪 SDK 句柄（句柄保留，'
                         u'请稍后再试或重启服务）'})
            return False
        ok = True
        if self.cif is not None:
            try:
                # ★ rc44（复审 P0-01）：ShamrockClose 返回码必须核对（20202=OK）。
                #   旧实现只看异常 ⇒ SDK 返回错误码仍被当作释放成功。
                _rc = self.cif.ShamrockClose()
                _rc = 0xFFFFFFFF if _rc is None else (int(_rc) & 0xFFFFFFFF)
                if _rc != SHAMROCK_OK:
                    ok = False
                    emit({'t': 'issue', 'code': 'shamrock_release_failed',
                          'msg': u'单色仪 SDK 句柄释放失败（ShamrockClose rc=%s）——'
                                 u'句柄保留，请人工核对设备占用' % self._rc_text(_rc)})
            except Exception as e:               # noqa: BLE001
                ok = False
                emit({'t': 'issue', 'code': 'shamrock_release_failed',
                      'msg': u'单色仪 SDK 句柄释放失败（ShamrockClose：%r）——'
                             u'句柄保留，请人工核对设备占用' % (e,)})
            if ok:
                self.cif = None
                self.ftdi_kick(tries=1)      # ★ 关闭后立刻收拾设备
        if ok and self.sham_ok:
            self.sham_ok = False
            time.sleep(0.5)
        # ★ rc52：连接断开后能力快照作废（界面/自检不能拿旧快照说"在位"）
        if ok:
            self.mono_caps = None
        return ok

    def open_shamrock_attempts(self, tries=3):
        """连接流程：预检 → 探测 → 等待自愈 → 再探测 → 软复位 → 再探测

        实测（2026-09-22）：设备偶发挂起时**任何**访问都会超时，但通常 1~4 分钟
        自行解除；挂起期间立刻做软复位反而会延长恢复。所以先等一等再探，
        最后才用软复位。

        ★ 2026-10-24（rc43）：**没枚举到设备 ≠ 设备挂起**。
          后者（D2XX 能看到设备但 SDK 无响应）才值得安静等 120 秒自愈；
          前者（USB 没插 / 控制器没电）等多久都不会出现 —— 现在直接快速失败，
          不再白等 2 分多钟、也不再误报成 "timeout"。
        """
        # ★ rc44（复审 P0-01）：旧句柄释放失败必须停手，不能带着旧句柄继续连。
        if self.close_shamrock() is False:
            self.sham_err = 'release_failed'
            self.sham_ok = False
            emit({'t': 'issue',
                  'msg': u'旧的单色仪 SDK 句柄未能释放 → 本次不再重复 Initialize；'
                         u'请关闭多余程序/重开服务后重试'})
            return False
        occ = self.ftdi_busy()
        if occ.get('busy'):
            self.sham_err = 'busy'
            self.sham_ok = False
            emit({'t': 'issue', 'msg': '单色仪被占用：另一个程序正在使用（是否还开着另一个窗口/'
                                       '控制台？）→ 关掉多余程序后打开「仪器连接」开关（不要拔线）'})
            return False
        # ★ rc43：预检直接判"根本没设备" → 1~2 秒失败，不进重试/软复位
        if (not occ.get('ok')) and occ.get('err') == 'no_device':
            self.sham_err = 'no_device'
            self.sham_ok = False
            emit({'t': 'issue',
                  'msg': u'单色仪未枚举到设备（USB 没插 / 控制器没电）→ 不进入重试。'
                         u'检查电源与 USB 线后，再打开「仪器连接」开关。'})
            return False
        for i in range(1, tries + 1):
            if i == 1:
                # ★ 前置"软拔插"（FT_CyclePort，2026-09-22 实测 3/3 有效）：
                #    设备被上一次会话留下脏状态时，这一步能让它回到可初始化状态
                kr = self.ftdi_kick(tries=1, timeout=20, cycle=True)
                emit({'t': 'log', 'msg': '  连接前软拔插 %s'
                      % ('完成' if kr.get('ok') else '未完成（%s），继续探测'
                         % kr.get('err'))})
            pr = self.probe_shamrock()
            if pr.get('ok'):
                self.sham_err = None
                return self._open_shamrock_handle()
            emit({'t': 'log', 'msg': '  第 %d 次探测失败（%s）' % (i, pr.get('err'))})
            # ★ rc44：永久错误不再等 120 秒 —— 没设备 / DLL 缺失 / SDK 初始化失败 /
            #   探测输出异常，等多久都不会自己好。只有 timeout / no_output 才继续自愈。
            _err = str(pr.get('err') or '')
            if (_err == 'no_device' or _err.startswith('dll:')
                    or _err.startswith('init rc=') or _err == 'bad_output'):
                if _err == 'no_device':
                    _code, _msg = 'no_device', u'单色仪未枚举到设备（USB 没插 / 控制器没电）'
                elif _err.startswith('dll:'):
                    _code, _msg = 'dll', u'单色仪 SDK（ShamrockCIF.dll）加载失败'
                elif _err.startswith('init rc='):
                    _code, _msg = 'init', u'单色仪 SDK 初始化失败（%s）' % _err
                else:
                    _code, _msg = 'bad_output', u'单色仪探测输出异常（驱动/版本问题）'
                self.sham_err = _code
                self.sham_ok = False
                emit({'t': 'issue',
                      'msg': u'★ %s → 停止重试。检查驱动/电源/USB 后，'
                             u'重新打开「仪器连接」开关。' % _msg})
                return False
            if i >= tries:
                break
            if i == 1:
                # 实测：挂起期间持续访问会延长恢复（用户 16:12~16:17 连打 5 分钟没恢复，
                # 停手 2 分钟自己就好了）→ 这里改成"什么都不做，安静等"
                emit({'t': 'log', 'msg': '  设备处于挂起态 → 安静等待 120 秒（不打扰它，'
                                         '实测持续访问会延长恢复）…'})
                self.abort_wait(120)
                continue
            emit({'t': 'log', 'msg': '  → 再做一次软拔插后重试'})
            kr = self.ftdi_kick(tries=2, timeout=25, cycle=True)
            emit({'t': 'log', 'msg': '  软拔插 %s' % ('完成' if kr.get('ok')
                                                    else '仍失败（%s）' % kr.get('err'))})
            self.abort_wait(10)
        self.sham_err = 'timeout'
        self.sham_ok = False
        emit({'t': 'issue', 'code': 'mono_lost',
              'msg': '单色仪仍无响应。恢复方式：① 右键运行 '
                                   'fix_mono_usb_admin.bat（管理员，软拔插，不用跑腿）；'
                                   '② 拔掉 USB 线重插。恢复后必查"出口摆镜"是否为位置 1'})
        return False

    def abort_wait(self, secs):
        """可被中止的等待（关窗/点中止能打断）"""
        seq0 = self.abort_seq
        t0 = time.time()
        while time.time() - t0 < secs:
            if self.abort_seq != seq0:
                return
            time.sleep(0.3)

    def aborted(self, seq0):
        """本次长任务运行期间是否收到过中止请求（序号比对，不要改成布尔）"""
        return self.abort_seq != seq0

    def terminated(self, term0):
        """本次运行期间是否收到过**终止**请求。

        ★ 与 aborted() 的区别（fun 2026-10-07 要求区分）：
          中止 abort    —— 当前点采完就停，已经采到的点全部保留落盘，可续扫
          终止 terminate —— 立即停，**本次数据作废、不保留落盘**（文件删除）
        两套序号互不干扰，所以"先中止再终止"或反过来都能正确判定优先级。
        """
        return self.terminate_seq != term0

    def stop_requested(self, seq0, term0):
        """中止或终止任一成立即 True。终止优先级更高（它连当前点都不留）。"""
        return self.terminated(term0) or self.aborted(seq0)

    def wait_if_paused(self, seq0, term0=None):
        """暂停闸门：暂停时停在这里等"继续"，**中止与终止都能立刻打断**。

        ★ 为什么暂停期间必须继续发心跳（2026-10-07）：
          客户端有"静默 3 秒即认为命令结束"的判据，暂停可能持续几分钟，
          不发 tick 会被客户端判成"任务已完成"然后断开 ⇒ 必须每 0.5 s 一次心跳。

        ★★ 2026-10-08 修 bug（fun 现场反馈："扫描里点终止，结果只是停在
           给定波长上不动，像是被当成了暂停"）：
           这个闸门原来**只判 `aborted(seq0)`，完全没看 `terminate_seq`**。
           于是只要扫描已经处于暂停态，再点「终止」就只是把 terminate_seq 加一，
           闸门看不见它、循环一直在等 pause_req 变回 False ⇒
           **终止被永久吞掉，扫描卡死在暂停里**（中止却能打断，所以现象像"只认中止"）。
           修法：闸门同时看两套计数器，**终止优先**（终止连当前点都不留，
           比中止更"狠"，先判它才不会被中止抢先）。

        ⚠️ 调用方必须把自己拍下的 `term0` 传进来 —— 传 None 表示该任务不支持终止。

        返回 True 表示"已收到停止请求，调用方应退出主循环"。
        """
        if not self.pause_req:
            return False
        self.emit_paused_waiting()
        while self.pause_req:
            if term0 is not None and self.terminated(term0):
                emit({'t': 'log', 'msg': '暂停期间收到「终止」 → 立即结束本次任务'
                                         '（本次数据作废，不保留落盘）'})
                return True
            if self.aborted(seq0):
                emit({'t': 'log', 'msg': '暂停期间收到中止 → 退出扫描'})
                return True
            emit({'t': 'tick', 'i': self._pause_i, 'n': self._pause_n,
                  'nm': self._pause_nm, 'cps': 0.0, 'cps_net': 0.0,
                  'paused': True, 'msg': '已暂停 %s' % self._pause_pos})
            time.sleep(0.5)
        emit({'t': 'log', 'msg': '继续扫描：%s' % self._pause_pos})
        emit({'t': 'scan_resumed', 'i': self._pause_i, 'n': self._pause_n,
              'nm': self._pause_nm})
        return False

    def emit_paused_waiting(self):
        """进入暂停时发一次状态（GUI 用它把按钮切成"继续"）"""
        emit({'t': 'scan_paused', 'i': self._pause_i, 'n': self._pause_n,
              'nm': self._pause_nm, 'pos': self._pause_pos})

    def start_keepalive(self, interval=20):
        """心跳保活 + 掉线判据：定期廉价查询，让单色仪保持"清醒"，并盯着两台设备在不在。

        ★ 2026-10-22（fun 现场报"好几次仪器关了但状态显示在线"）：
          interval 60→20 s、连续失败阈值 3→2 —— 发现时间从 60~180 s 降到
          20~40 s。代价：每 20 s 一次毫秒级 *IDN? / GetWavelength（设备不在
          时各等约 1 s 超时），对采集无打扰（采集期间本来就整轮让路）。
        """
        if self.keepalive_th and self.keepalive_th.is_alive():
            return
        self.keepalive_stop.clear()

        def loop():
            fail_s = 0          # 单色仪连续失败次数
            fail_g = 0          # SR430 连续失败次数
            while not self.keepalive_stop.wait(interval):
                # 正在跑任务时不打扰：长任务用显式标志（task_running），
                # 监测用 mon['on']。
                # ★ 2026-10-07 修 bug：原来这里写的是 `self.abort_seq`，
                #   但 abort_seq 是**只增不减**的计数器（中止一次后再也不回到 0），
                #   于是"中止过一次"之后保活就永久让路 ⇒ 单色仪失去保活，
                #   USB 设备进挂起后下一次访问可能等 30 s 甚至卡死。
                #   正确判据是"最近刚收到过中止"（短暂让路），用时间戳窗口判断。
                #   ⚠️ abort_seq 本身的语义（长任务序号比对）不动。
                recent_abort = (time.time() - self.abort_at) < 10.0
                if self.task_running or recent_abort or self._monitor_busy():
                    continue

                # ---------------- 单色仪 ----------------
                if self.sham_ok and self.cif is not None:
                    try:
                        wl = ctypes.c_float(0)
                        rc = self.cif.ShamrockGetWavelength(0, ctypes.byref(wl)) & 0xFFFFFFFF
                    except Exception:
                        rc = -1
                    if rc != SHAMROCK_OK:
                        fail_s += 1
                        if fail_s >= 2:
                            emit({'t': 'issue', 'msg': '单色仪保活失败（连续 %d 次）→ 建议打开'
                                                       '「仪器连接」开关，或运行 fix_mono_usb_admin.bat'
                                                       % fail_s})
                            self.sham_ok = False
                            self.sham_err = 'keepalive'
                            # ★★ 2026-10-08：光把 sham_ok 置 False 不够 ——
                            #   界面顶部的「● 单色仪 已连接」是**上一次 status 事件**
                            #   留下的文字，不推新事件它就一直是绿的。
                            #   现场表现就是"仪器已经没了/被关了，界面还显示已连接"。
                            #   这里当场补推一次 status，让灯立刻变红。
                            #   with io_lock：status 要读 AUX2?，必须与其它 GPIB 访问串行。
                            try:
                                with self.io_lock:
                                    self.send_status()
                            except Exception:        # noqa: BLE001
                                pass
                            fail_s = 0
                    else:
                        fail_s = 0

                # ---------------- SR430 ----------------
                # ★ 2026-10-09 补：原来**只探单色仪**，SR430 完全没人看着。
                #   而 gpib_ok 只在 open_gpib()（也就是主动点"连接/重连"）时才更新 ——
                #   一旦连上，SR430 后来掉电 / 关机 / 被拔掉 GPIB 线，gpib_ok
                #   **永远是 True**，界面顶部「● SR430 已连接」就一直绿着。
                #   （fun 2026-10-09 现场报的"关掉仪器，状态栏还显示已连接"就是这条。）
                #   ⇒ 这里对称补上：连续 2 次问不到 *IDN? 判掉线，并当场补推 status。
                #   ⚠ 用短超时（TMO=10 ≈ 1 s）：设备不在时 ibtmo 会等到超时才返回，
                #     不能让探活自己把心跳线程卡住。
                if self.gpib_ok and self.g is not None:
                    try:
                        with self.io_lock:
                            self.drain_gpib()
                            idn = self.qy('*IDN?', timeout=10)
                    except Exception:                # noqa: BLE001
                        idn = None
                    if not (idn and idn.strip()):
                        fail_g += 1
                        if fail_g >= 2:
                            # ★ 2026-11-12：判掉线前先设备清除复位一次。
                            #   现场硬件正常却连续「无响应」，多半是设备/接口卡在
                            #   挂起的说话者状态；直接判掉线会误报。
                            _rescued = False
                            try:
                                if self._device_clear(u'探活连续 %d 次无响应' % fail_g):
                                    with self.io_lock:
                                        self.drain_gpib()
                                        _idn2 = self.qy('*IDN?', timeout=10)
                                    _rescued = bool(_idn2 and _idn2.strip())
                            except Exception:        # noqa: BLE001
                                _rescued = False
                            if _rescued:
                                fail_g = 0
                                emit({'t': 'log',
                                      'msg': 'SR430 探活无响应 → 设备清除(ibclr)后恢复在线'})
                            else:
                                emit({'t': 'issue', 'msg': 'SR430 探活连续 %d 次无响应 → '
                                                           '已判为「已掉线」（顶部状态已置'
                                                           '"未连接"）。请检查 SR430 电源与 GPIB 线，'
                                                           '再打开「仪器连接」开关。' % fail_g})
                                # ★ P2 安全：掉线前最后一次高压留证（界面红字提醒）
                                self._hv_at_disconnect = getattr(self, '_hv_last', None)
                                self._ever_disconnected = True
                                self.gpib_ok = False
                                self.sr430_err = 'lost'
                                try:
                                    with self.io_lock:
                                        self.send_status()
                                except Exception:        # noqa: BLE001
                                    pass
                                fail_g = 0
                    else:
                        fail_g = 0

        self.keepalive_th = threading.Thread(target=loop, daemon=True)
        self.keepalive_th.start()

    def _keepalive_busy(self):
        """保活线程是否仍存活（停止请求已发出但未确认退出也算占用）。"""
        _th = getattr(self, 'keepalive_th', None)
        return bool(_th is not None and _th.is_alive())

    def stop_keepalive(self):
        """停保活线程并等它退出 → True=已退出 / False=仍在跑（rc45 P0-03）。

        ★ 以前只置停止事件就返回：线程可能还在访问仪器，调用方（关闭流程）
          以为"保活已停"就继续归零/释放 —— 两个线程同时碰同一台仪器。
          现在等它退出（最多 5 s），退出状态如实返回。
        ★ rc46（P0-02）：所有释放入口（close_gpib / close_shamrock / do_disconnect）
          都消费这个结果：未确认退出就不释放底层句柄、不复位连接状态。
        """
        self.keepalive_stop.set()
        _th = getattr(self, 'keepalive_th', None)
        if _th is not None and _th.is_alive():
            _th.join(timeout=5)
        return not self._keepalive_busy()

    def open_shamrock(self):
        return self.open_shamrock_attempts()

    def _open_shamrock_handle(self):
        """探测已确认设备可用后，在本进程内建立 SDK 句柄（后续调用都走它）"""
        try:
            c = ctypes.WinDLL(os.path.join(DLL_DIR, 'ShamrockCIF.dll'))
        except OSError as e:
            # ★ rc44（复审 P1-03）：无厂商 DLL 时模块可以 import/离线测试，
            #   但真正连接仪器必须给出明确错误，不能静默失败。
            self.sham_ok = False
            self.sham_err = 'dll'
            emit({'t': 'issue', 'code': 'shamrock_dll_missing',
                  'msg': u'单色仪 SDK（ShamrockCIF.dll）加载失败：%r\n'
                         u'   离线环境无需连接仪器；需要真机采集时请把厂商 DLL 放到 %s'
                         % (e, DLL_DIR)})
            return False
        c.ShamrockInitialize.argtypes = [ctypes.c_char_p]
        c.ShamrockGetNumberDevices.argtypes = [ctypes.POINTER(ctypes.c_int)]
        c.ShamrockClose.argtypes = []
        c.ShamrockClose.restype = ctypes.c_uint32
        if (c.ShamrockInitialize(None) & 0xFFFFFFFF) != SHAMROCK_OK:
            self.sham_ok = False
            self.sham_err = 'init'
            emit({'t': 'issue', 'code': 'shamrock_init_failed',
                  'msg': u'单色仪 SDK 初始化失败（ShamrockInitialize 返回非 20202）'})
            return False
        n = ctypes.c_int(0)
        c.ShamrockGetNumberDevices(ctypes.byref(n))
        if n.value == 0:
            self.sham_ok = False
            self.sham_err = 'no_device'
            # ★ rc45（P1-10）：Initialize 已经成功 ⇒ SDK 已占用资源；
            #   这里失败必须**把初始化释放掉**，否则下次连接会遇到"设备被占用"。
            try:
                c.ShamrockClose()
            except Exception:                       # noqa: BLE001
                pass
            emit({'t': 'issue', 'code': 'no_device',
                  'msg': u'单色仪 SDK 未枚举到设备（USB 没插 / 控制器没电）'
                         u'（已释放本次初始化）'})
            return False
        c.ShamrockGetGrating.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        c.ShamrockGetWavelength.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_float)]
        c.ShamrockGetFilter.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        c.ShamrockGetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int,
                                               ctypes.POINTER(ctypes.c_int)]
        c.ShamrockGetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int,
                                               ctypes.POINTER(ctypes.c_float)]
        for nm in ('ShamrockSetAutoSlitWidth', 'ShamrockSetFlipperMirror',
                   'ShamrockSetWavelength', 'ShamrockSetGrating', 'ShamrockSetFilter'):
            fn = getattr(c, nm, None)
            if fn:
                fn.restype = ctypes.c_int
        c.ShamrockSetAutoSlitWidth.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_float]
        c.ShamrockSetFlipperMirror.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        c.ShamrockSetWavelength.argtypes = [ctypes.c_int, ctypes.c_float]
        c.ShamrockSetGrating.argtypes = [ctypes.c_int, ctypes.c_int]
        c.ShamrockSetFilter.argtypes = [ctypes.c_int, ctypes.c_int]
        # ★ rc52：连接时只读能力探测用到的函数（含错误码翻译）
        _PI, _PF = ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_float)
        _sig = {
            'ShamrockGetFunctionReturnDescription': [ctypes.c_int, ctypes.c_char_p,
                                                     ctypes.c_int],
            'ShamrockGetSerialNumber': [ctypes.c_int, ctypes.c_char_p],
            'ShamrockEepromGetOpticalParams': [ctypes.c_int, _PF, _PF, _PF],
            'ShamrockGetNumberGratings': [ctypes.c_int, _PI],
            'ShamrockGetGratingInfo': [ctypes.c_int, ctypes.c_int, _PF,
                                       ctypes.c_char_p, _PI, _PI],
            'ShamrockGetWavelengthLimits': [ctypes.c_int, ctypes.c_int, _PF, _PF],
            'ShamrockGetTurret': [ctypes.c_int, _PI],
            'ShamrockWavelengthIsPresent': [ctypes.c_int, _PI],
            'ShamrockAutoSlitIsPresent': [ctypes.c_int, ctypes.c_int, _PI],
            'ShamrockFlipperMirrorIsPresent': [ctypes.c_int, ctypes.c_int, _PI],
            'ShamrockFilterIsPresent': [ctypes.c_int, _PI],
            'ShamrockGetFilterInfo': [ctypes.c_int, ctypes.c_int, ctypes.c_char_p],
            'ShamrockShutterIsPresent': [ctypes.c_int, _PI],
            'ShamrockAccessoryIsPresent': [ctypes.c_int, _PI],
            'ShamrockGetDetectorOffset': [ctypes.c_int, _PI],
            'ShamrockGetDetectorOffsetPort2': [ctypes.c_int, _PI],
            'ShamrockGetGratingOffset': [ctypes.c_int, ctypes.c_int, _PI],
            'ShamrockGetCCDLimits': [ctypes.c_int, ctypes.c_int, _PF, _PF],
        }
        for _n, _a in _sig.items():
            _f = getattr(c, _n, None)
            if _f is not None:
                _f.argtypes = _a
                _f.restype = ctypes.c_uint32
        self.cif, self.sham_ok = c, True
        # ★ rc52：在心跳启动前做一次只读能力探测（避免与 keepalive 的 SDK 读并发）。
        try:
            self.probe_mono_caps()
        except Exception as e:                   # noqa: BLE001
            emit({'t': 'issue', 'msg': u'单色仪能力自检异常：%r' % (e,)})
        self.start_keepalive()       # 连接后开始心跳，防止空置睡眠
        return True

    # ---------- SDK 错误码 / 能力探测（rc52）----------
    def _sdk_desc(self, rc):
        """SDK 错误码 → 可读描述（缓存）；读不到就返回空串。"""
        if rc is None:
            return ''
        try:
            _k = int(rc)
        except (TypeError, ValueError):
            return ''
        if _k in self._sdk_desc_cache:
            return self._sdk_desc_cache[_k]
        _d = ''
        try:
            fn = getattr(self.cif, 'ShamrockGetFunctionReturnDescription', None)
            if fn is not None:
                buf = ctypes.create_string_buffer(128)
                if (int(fn(_k, buf, 128)) & 0xFFFFFFFF) == SHAMROCK_OK and buf.value:
                    _d = buf.value.decode('gbk', 'replace').strip()
        except Exception:                        # noqa: BLE001
            _d = ''
        self._sdk_desc_cache[_k] = _d
        return _d

    def _rc_text(self, rc):
        """日志里的 SDK 返回码：`20201（通信失败）`。"""
        if rc is None:
            return u'无返回'
        _d = self._sdk_desc(rc)
        return (u'%s（%s）' % (rc, _d)) if _d else str(rc)

    def _sham_ok_note(self, rc):
        """Shamrock Set* 返回值 → 日志后缀（'' = 正常；否则带警示 + 描述）。"""
        if rc is None:
            return u' ⚠ SDK 调用无返回，仪器可能未动作'
        if rc != SHAMROCK_OK:
            return (u' ⚠ SDK 返回 %s；成功应为 %d，仪器可能未动作'
                    % (self._rc_text(rc), SHAMROCK_OK))
        return ''

    def probe_mono_caps(self):
        """只读探测单色仪的能力/部件在位，生成 `mono_caps` 快照。

        ★ rc52（fun）：SDK 里有不少"能读但从没进产品"的能力。这里在连接时
          一次性读出来（序列号 / 焦距 / 光栅参数 / 波长范围 / 电动狭缝 /
          摆镜 / 滤光片轮 / 快门 / 附件 / 偏移 / CCD 软限），并与本机标准
          配置对照；不符只说，不写任何设置、不阻断连接。
        ★ 明确**不调用** GetNumberPixels/GetPixelWidth/GetPort —— 现场记录
          里这版定制 DLL 会触发 access violation。
        """
        if not (self.sham_ok and self.cif is not None):
            return None
        emit({'t': 'log', 'msg': u'读取单色仪能力 / 部件在位（只读）…'})
        c = self.cif
        caps = {'ok': True, 'issues': [], 'notes': [],
                'checked_at': time.strftime('%Y-%m-%d %H:%M:%S')}
        _PI, _PF = ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_float)

        def _fn(name, args, quiet=False):
            fn = getattr(c, name, None)
            if fn is None:
                if not quiet:
                    caps['issues'].append(u'SDK 缺少 %s' % name)
                return None
            try:
                fn.argtypes = args
                fn.restype = ctypes.c_uint32
            except Exception:                    # noqa: BLE001
                pass
            return fn

        def _call(name, args, *params):
            """关键项：失败记 issue。返回 True/False。"""
            fn = _fn(name, args)
            if fn is None:
                return False
            try:
                rc = int(fn(*params)) & 0xFFFFFFFF
            except Exception as e:               # noqa: BLE001
                caps['issues'].append(u'%s 调用异常：%r' % (name, e))
                return False
            if rc != SHAMROCK_OK:
                caps['issues'].append(u'%s 返回 %s' % (name, self._rc_text(rc)))
                return False
            return True

        def _qcall(name, args, *params):
            """可选细节：失败不单独记 issue（避免刷屏）。"""
            fn = _fn(name, args, quiet=True)
            if fn is None:
                return False
            try:
                return (int(fn(*params)) & 0xFFFFFFFF) == SHAMROCK_OK
            except Exception:                    # noqa: BLE001
                return False

        def _s(buf):
            return buf.value.decode('gbk', 'replace').strip()

        def _blaze_num(s):
            m = re.match(r'\s*([0-9]+(?:\.[0-9]+)?)', s or '')
            return float(m.group(1)) if m else None

        # ① 身份 / EEPROM
        buf = ctypes.create_string_buffer(128)
        if _call('ShamrockGetSerialNumber', [ctypes.c_int, ctypes.c_char_p],
                 0, buf):
            caps['serial'] = _s(buf)
        fl, ad, ft = ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
        if _call('ShamrockEepromGetOpticalParams',
                 [ctypes.c_int, _PF, _PF, _PF], 0,
                 ctypes.byref(fl), ctypes.byref(ad), ctypes.byref(ft)):
            caps['focal_m'] = round(fl.value, 4)
            caps['angular_dev'] = round(ad.value, 3)
            caps['focal_tilt'] = round(ft.value, 3)

        # ② 光栅：数量 / 刻线 / 闪耀 / home / offset / 波长上下限
        ng = ctypes.c_int()
        if _call('ShamrockGetNumberGratings', [ctypes.c_int, _PI], 0,
                 ctypes.byref(ng)):
            caps['n_gratings'] = ng.value
            caps['gratings'] = []
            for k in range(1, max(0, ng.value) + 1):
                lines, home, off = ctypes.c_float(), ctypes.c_int(), ctypes.c_int()
                blaze = ctypes.create_string_buffer(64)
                lo, hi = ctypes.c_float(), ctypes.c_float()
                g = {'n': k}
                if _call('ShamrockGetGratingInfo',
                         [ctypes.c_int, ctypes.c_int, _PF, ctypes.c_char_p,
                          _PI, _PI], 0, k, ctypes.byref(lines), blaze,
                         ctypes.byref(home), ctypes.byref(off)):
                    g.update(lines=round(lines.value, 1), blaze=_s(blaze),
                             home=home.value, offset=off.value)
                if _qcall('ShamrockGetWavelengthLimits',
                          [ctypes.c_int, ctypes.c_int, _PF, _PF], 0, k,
                          ctypes.byref(lo), ctypes.byref(hi)):
                    g['wl_min'] = round(lo.value, 1)
                    g['wl_max'] = round(hi.value, 1)
                caps['gratings'].append(g)
        t = ctypes.c_int()
        if _qcall('ShamrockGetTurret', [ctypes.c_int, _PI], 0, ctypes.byref(t)):
            caps['turret'] = t.value
        wp = ctypes.c_int()
        if _qcall('ShamrockWavelengthIsPresent', [ctypes.c_int, _PI], 0,
                  ctypes.byref(wp)):
            caps['wavelength_present'] = bool(wp.value)

        # ③ 电动狭缝（1 侧入 / 2 直入 / 3 侧出 / 4 直出）
        caps['slits'] = {}
        for idx in (1, 2, 3, 4):
            pr = ctypes.c_int()
            # 未装索引返回 20201 属正常（现场实测），不能当调用失败刷 issue
            ok = _qcall('ShamrockAutoSlitIsPresent',
                        [ctypes.c_int, ctypes.c_int, _PI], 0, idx,
                        ctypes.byref(pr))
            item = {'present': bool(pr.value) if ok else None}
            if ok and pr.value:
                sw = ctypes.c_float()
                if _qcall('ShamrockGetAutoSlitWidth',
                          [ctypes.c_int, ctypes.c_int, _PF], 0, idx,
                          ctypes.byref(sw)):
                    item['width'] = round(sw.value, 1)
            caps['slits'][str(idx)] = item

        # ④ 摆镜（1 入口 / 2 出口；port 0 直通 / 1 侧出）
        caps['flippers'] = {}
        for idx in (1, 2):
            pr, p = ctypes.c_int(), ctypes.c_int()
            # 入口摆镜未装时返回 20201 属正常
            ok = _qcall('ShamrockFlipperMirrorIsPresent',
                        [ctypes.c_int, ctypes.c_int, _PI], 0, idx,
                        ctypes.byref(pr))
            item = {'present': bool(pr.value) if ok else None}
            if ok and pr.value and _qcall(
                    'ShamrockGetFlipperMirror',
                    [ctypes.c_int, ctypes.c_int, _PI], 0, idx, ctypes.byref(p)):
                item['port'] = p.value
            caps['flippers'][str(idx)] = item

        # ⑤ 滤光片轮
        fp = ctypes.c_int()
        if _call('ShamrockFilterIsPresent', [ctypes.c_int, _PI], 0,
                 ctypes.byref(fp)):
            f = {'present': bool(fp.value), 'count': 0, 'names': []}
            fv = ctypes.c_int()
            if fp.value and _qcall('ShamrockGetFilter', [ctypes.c_int, _PI], 0,
                                   ctypes.byref(fv)):
                f['current'] = fv.value
            if fp.value:
                for k in range(1, MONO_EXPECT_FILTERS + 1):
                    ib = ctypes.create_string_buffer(64)
                    if _qcall('ShamrockGetFilterInfo',
                              [ctypes.c_int, ctypes.c_int, ctypes.c_char_p], 0, k, ib):
                        f['names'].append(_s(ib))
                f['count'] = len(f['names']) or MONO_EXPECT_FILTERS
            caps['filter'] = f

        # ⑥ 快门 / 附件 / 偏移 / CCD 软限
        sp = ctypes.c_int()
        if _qcall('ShamrockShutterIsPresent', [ctypes.c_int, _PI], 0,
                  ctypes.byref(sp)):
            caps['shutter'] = bool(sp.value)
        ap = ctypes.c_int()
        if _qcall('ShamrockAccessoryIsPresent', [ctypes.c_int, _PI], 0,
                  ctypes.byref(ap)):
            caps['accessory'] = bool(ap.value)
        caps['det_offsets'] = {}
        for name, fn in (('port1', 'ShamrockGetDetectorOffset'),
                         ('port2', 'ShamrockGetDetectorOffsetPort2')):
            o = ctypes.c_int()
            if _qcall(fn, [ctypes.c_int, _PI], 0, ctypes.byref(o)):
                caps['det_offsets'][name] = o.value
        for g in caps.get('gratings') or []:
            o = ctypes.c_int()
            if _qcall('ShamrockGetGratingOffset',
                      [ctypes.c_int, ctypes.c_int, _PI], 0, g['n'],
                      ctypes.byref(o)):
                g['offset'] = o.value
        caps['ccd_limits'] = {}
        for port, name in ((0, 'direct'), (1, 'side')):
            lo, hi = ctypes.c_float(), ctypes.c_float()
            if _qcall('ShamrockGetCCDLimits',
                      [ctypes.c_int, ctypes.c_int, _PF, _PF], 0, port,
                      ctypes.byref(lo), ctypes.byref(hi)):
                caps['ccd_limits'][name] = [round(lo.value, 1), round(hi.value, 1)]
        # 光栅 offset 已在上面的 GetGratingInfo/GetGratingOffset 里填过，保留最后一次值

        # ⑦ 与标准配置对照（只告警，不写设置）
        _serial = caps.get('serial')
        if _serial and _serial != MONO_EXPECT_SERIAL:
            caps['issues'].append(u'序列号 %s（本机标准 SR-2357）' % _serial)
        _f = caps.get('focal_m')
        if _f and abs(float(_f) - MONO_EXPECT_FOCAL_M) > 0.01:
            caps['issues'].append(u'EEPROM 焦距 %.3f m（本机标准 %.3f m）'
                                  % (float(_f), MONO_EXPECT_FOCAL_M))
        if 'n_gratings' in caps and caps['n_gratings'] != len(MONO_EXPECT_GRATINGS):
            caps['issues'].append(
                u'光栅 %d 片（本机标准 %d 片）'
                % (caps['n_gratings'], len(MONO_EXPECT_GRATINGS)))
        _by_n = {}
        for g in caps.get('gratings') or []:
            _by_n[g.get('n')] = g
        for _n, (_lines, _blaze) in MONO_EXPECT_GRATINGS.items():
            _g = _by_n.get(_n)
            if _g is None:
                caps['issues'].append(u'光栅 %d 不在位/读不到' % _n)
                continue
            if _g.get('lines') is not None and abs(float(_g['lines']) - _lines) > 1:
                caps['issues'].append(u'光栅 %d 刻线 %.0f l/mm（标准 %.0f）'
                                      % (_n, float(_g['lines']), _lines))
            _bn = _blaze_num(_g.get('blaze'))
            if _bn is None:
                caps['issues'].append(u'光栅 %d 闪耀波长读不到' % _n)
            elif abs(_bn - _blaze) > 5:
                caps['issues'].append(u'光栅 %d 闪耀 %.0f nm（标准 %.0f）'
                                      % (_n, _bn, _blaze))
        _slit = (caps.get('slits') or {}).get(str(MONO_EXPECT_SLIT)) or {}
        if not _slit.get('present'):
            caps['issues'].append(u'入口电动狭缝（索引 %d）不在位'
                                  % MONO_EXPECT_SLIT)
        _flip = (caps.get('flippers') or {}).get(
            str(MONO_EXPECT_OUT_FLIPPER)) or {}
        if not _flip.get('present'):
            caps['issues'].append(u'出口摆镜不在位')
        elif _flip.get('port') not in (None, 1):
            caps['issues'].append(u'出口摆镜不在侧出（port=%s）'
                                  % _flip.get('port'))
        _fw = caps.get('filter') or {}
        if not _fw.get('present'):
            caps['issues'].append(u'滤光片轮不在位')
        elif _fw.get('count') and int(_fw['count']) != MONO_EXPECT_FILTERS:
            caps['issues'].append(u'滤光片轮 %d 位（本机标准 %d 位）'
                                  % (int(_fw['count']), MONO_EXPECT_FILTERS))
        # ★ 2026-11-10：波长机械限 vs 程序常量（sp_optics.WL_MAX）。
        #   常量决定"界面允许输到哪"：
        #     · 小于机械限 ⇒ 拦掉合法波长（用户明明能扫到，程序不让输）
        #     · 大于机械限 ⇒ 输入放过了、到仪器才被拒（20267），就是我们要消掉的假象
        #   两者任一方向超过 1 nm 就说一句，不阻断连接。
        _wl_maxs = [g.get('wl_max') for g in (caps.get('gratings') or [])
                    if g.get('wl_max')]
        if _wl_maxs:
            _real = max(_wl_maxs)
            if _real > sp_optics.WL_MAX + 1.0:
                caps['issues'].append(
                    u'光栅机械限 %.1f nm > 程序上限 %.1f nm → 程序会拦掉合法波长，'
                    u'请核对 sp_optics.WL_MAX' % (_real, sp_optics.WL_MAX))
            elif _real < sp_optics.WL_MAX - 1.0:
                caps['issues'].append(
                    u'程序上限 %.1f nm > 光栅机械限 %.1f nm → '
                    u'超出的输入会到仪器才被拒，请核对 sp_optics.WL_MAX'
                    % (sp_optics.WL_MAX, _real))
        if caps.get('shutter'):
            caps['notes'].append(u'快门在位（本程序未使用）')
        if caps.get('accessory'):
            caps['notes'].append(u'附件接口在位')

        caps['ok'] = not caps['issues']
        self.mono_caps = caps
        emit({'t': 'mono_caps', 'caps': caps})
        _bits = []
        if caps.get('serial'):
            _bits.append(caps['serial'])
        _bits.append(u'%d 片光栅' % len(caps.get('gratings') or []))
        _bits.append(u'狭缝 #%d' % MONO_EXPECT_SLIT if _slit.get('present')
                     else u'狭缝未在位')
        _bits.append(u'出口摆镜' if _flip.get('present') else u'出口摆镜未在位')
        _bits.append(u'滤光片轮' if _fw.get('present') else u'滤光片轮未在位')
        _bits.append(u'快门未装' if not caps.get('shutter') else u'快门在位')
        if caps['issues']:
            emit({'t': 'issue', 'code': 'mono_std_mismatch', 'severity': 'warn',
                  'msg': u'单色仪能力与本机标准不符：%s%s'
                         % (u'；'.join(caps['issues'][:4]),
                            u' …' if len(caps['issues']) > 4 else u'')})
        else:
            emit({'t': 'log',
                  'msg': u'单色仪能力：' + u' · '.join(_bits)})
        for _nt in caps.get('notes') or []:
            emit({'t': 'log', 'msg': u'  单色仪：' + _nt})
        return caps

    def _mono_caps_fields(self):
        """能力快照 → `check` 的 field 列表 [(名称, 值, ok)]（三态）。

        只排版/比对，不再读仪器：连接时已经探测过。名称前缀决定测试报告
        归到控制还是光路维度（sp_uistate._OPTICS_FIELDS）。
        """
        caps = self.mono_caps
        if not caps:
            return [(u'设备能力', u'未读取（单色仪未连接或未探测）', None)]
        out = []

        _sn = caps.get('serial')
        out.append((u'设备序列号', _sn or u'读取失败',
                    (_sn == MONO_EXPECT_SERIAL) if _sn else None))

        _f = caps.get('focal_m')
        out.append((u'焦距(EEPROM)',
                    (u'%.3f m' % float(_f)) if _f else u'读取失败',
                    (abs(float(_f) - MONO_EXPECT_FOCAL_M) <= 0.01)
                    if _f else None))

        _gs = caps.get('gratings')
        if _gs is None:
            out.append((u'光栅配置', u'读取失败', None))
            out.append((u'光栅波长范围', u'读取失败', None))
        else:
            _by = {g.get('n'): g for g in _gs}
            _parts, _ok = [], True
            _rng = []
            for _n, (_lines, _blaze) in MONO_EXPECT_GRATINGS.items():
                _g = _by.get(_n)
                if not _g:
                    _parts.append(u'光栅%d 不在位' % _n)
                    _ok = False
                    continue
                _parts.append(u'光栅%d %.0f l/mm 闪耀 %s'
                              % (_n, float(_g.get('lines') or 0),
                                 _g.get('blaze') or u'?'))
                if (_g.get('lines') is None
                        or abs(float(_g['lines']) - _lines) > 1):
                    _ok = False
                _m = re.match(r'\s*([0-9]+(?:\.[0-9]+)?)',
                              str(_g.get('blaze') or u''))
                _bn = float(_m.group(1)) if _m else None
                if _bn is None or abs(_bn - _blaze) > 5:
                    _ok = False
                if _g.get('wl_min') is not None and _g.get('wl_max') is not None:
                    _rng.append(u'光栅%d %.0f–%.0f nm'
                                % (_n, float(_g['wl_min']), float(_g['wl_max'])))
            out.append((u'光栅配置', u'；'.join(_parts), _ok))
            out.append((u'光栅波长范围',
                        u'；'.join(_rng) if _rng else u'读取失败',
                        True if _rng else None))

        _s = (caps.get('slits') or {}).get(str(MONO_EXPECT_SLIT)) or {}
        _sp, _sw = _s.get('present'), _s.get('width')
        if _sp:
            _v = u'索引 %d 在位' % MONO_EXPECT_SLIT
            if _sw is not None:
                _v += u' · %.1f µm' % float(_sw)
            out.append((u'入缝(电动在位)', _v, True))
        elif _sp is False:
            out.append((u'入缝(电动在位)',
                        u'索引 %d 不在位' % MONO_EXPECT_SLIT, False))
        else:
            out.append((u'入缝(电动在位)', u'读取失败', None))

        _fl = (caps.get('flippers') or {}).get(
            str(MONO_EXPECT_OUT_FLIPPER)) or {}
        _fp, _port = _fl.get('present'), _fl.get('port')
        if _fp:
            if _port == 1:
                out.append((u'出口摆镜在位', u'在位 · 侧出', True))
            elif _port is None:
                out.append((u'出口摆镜在位', u'在位 · 位置未知', None))
            else:
                out.append((u'出口摆镜在位',
                            u'在位 · port=%s（应为 1 侧出）' % _port, False))
        elif _fp is False:
            out.append((u'出口摆镜在位', u'不在位', False))
        else:
            out.append((u'出口摆镜在位', u'读取失败', None))

        _fw = caps.get('filter')
        if _fw is None:
            out.append((u'滤光片轮', u'读取失败', None))
        elif _fw.get('present'):
            _cnt = int(_fw.get('count') or 0)
            out.append((u'滤光片轮',
                        (u'在位 · %d 位' % _cnt) if _cnt else u'在位',
                        (_cnt == MONO_EXPECT_FILTERS) if _cnt else True))
        else:
            out.append((u'滤光片轮', u'不在位', False))

        _sh = caps.get('shutter')
        if _sh is None:
            out.append((u'快门', u'读取失败', None))
        elif _sh:
            out.append((u'快门', u'在位（本程序未使用）', True))
        else:
            out.append((u'快门', u'未装（按采集时序控制）', True))
        return out

    def _sham_rc_note(self, name, rc, extra=''):
        """按返回码分类记一条**可执行**的日志（同一种错误限频）。

        ★ 为什么要分类：原先只有"成功/失败"二分，日志里只写
          `SDK 返回 20267（Invalid parameter）` —— 拿到这句话不知道该改波长
          还是该查线。分类之后：参数类能说清"哪个参数、什么意思"，通信类
          说清"已重试几次"，未初始化说清"重试没意义、去重连"。
        ★ 限频：同一 (函数, 返回码) 只在第 1 次、第 20 次、以及每 100 次各报一条。
          长任务里每点都调 set，不限频会瞬间刷爆右栏（qy 那次踩过同样的坑）。
        """
        cls = sham_rc_class(rc)
        if cls == 'ok':
            return
        if cls == 'none':
            emit({'t': 'log', 'msg': u'%s：SDK 调用异常 %s' % (name, extra or u'无返回')})
            return
        _key = (name, rc)
        if _key not in self._sham_rc_seen and len(self._sham_rc_seen) >= 64:
            return                       # 键表已满：不再记录也不再报（防刷屏）
        _n = self._sham_rc_seen.get(_key, 0) + 1
        self._sham_rc_seen[_key] = _n
        if _n not in (1, 20) and _n % 100:
            return

        _hint = sham_rc_hint(name, rc) or extra
        _desc = self._sdk_desc(rc)
        _rc_txt = (u'%s（%s）' % (rc, _desc)) if _desc else str(rc)
        _tail = (u'（同类已出现 %d 次）' % _n) if _n > 1 else ''

        if cls == 'param':
            # 参数类 = "界面允许、仪器做不到"，属于**必须让人看见**的配置错误，
            # 而且绝不重试（重试一百次结果一样）。
            emit({'t': 'issue',
                  'msg': (u'★ 单色仪拒绝了 %s：%s [rc=%s]%s\n'
                          u'   参数类错误不会重试 —— 请检查这一项的取值范围。'
                          % (name, _hint or u'参数非法', _rc_txt, _tail))})
        elif cls == 'notinit':
            emit({'t': 'issue',
                  'msg': (u'★ 单色仪未初始化（%s 返回 %s）%s\n'
                          u'   单条命令重试无意义 —— 请「断开 → 连接」重建会话。'
                          % (name, _rc_txt, _tail))})
        elif cls == 'comm':
            emit({'t': 'log',
                  'msg': (u'%s 通信失败（rc=%s），已重试 2 次仍失败%s '
                          u'→ 若接连出现，检查 USB/驱动后重连。'
                          % (name, _rc_txt, _tail))})
        elif cls == 'unavail':
            emit({'t': 'log',
                  'msg': (u'%s：本机没有这个部件（rc=%s）%s'
                          % (name, _rc_txt, _tail))})
        else:
            emit({'t': 'log',
                  'msg': (u'%s 返回未分类错误 %s%s'
                          % (name, _rc_txt, _tail))})

    def set(self, name, *args):
        """调用 Shamrock 的 Set*/Get*，**按返回码分类处置**（rc7 · 2026-11-10）。

        · 通信失败（20201）→ 重试 2 次（间隔 0.2 s）；仍失败就把 rc 交给上层。
        · 参数非法（20266–20270）→ **立即返回、不重试**，并记一条说清
          "哪个参数、什么意思"的 issue。
        · 未初始化（20275）→ 不重试（重试没意义），提示重连。
        · 本机无此部件（20292）→ 不重试，记 log。

        返回值语义不变（成功 = 20202，异常/无此函数 = None），所以调用点
        原有的 `rc != SHAMROCK_OK` 判据不需要改。
        """
        fn = getattr(self.cif, name, None)
        if fn is None:
            return None
        rc = None
        _had_comm = 0
        for _try in range(3):                    # 1 次原调 + 最多 2 次重试
            try:
                rc = fn(*args) & 0xFFFFFFFF
            except Exception as e:               # noqa: BLE001
                # Python 层异常（参数类型/句柄失效）不是"仪器拒绝"，重试也一样
                self._sham_rc_note(name, None, u'调用异常 %r' % (e,))
                return None
            if sham_rc_class(rc) == 'comm':
                _had_comm += 1
                if _try < 2:
                    time.sleep(0.2)
                    continue
            break
        if _had_comm and sham_rc_class(rc) == 'ok':
            # 偶发通信错误是掉线前兆：重试成功也要留痕（否则重连后查不到线索）
            emit({'t': 'log', 'msg': u'%s：通信失败后第 %d 次尝试成功'
                                     % (name, _had_comm + 1)})
        self._sham_rc_note(name, rc)
        return rc

    # ---------- 计数 ----------
    def _read_bina(self):
        """ASCII 路径（`BINA?`）读 1024 个 bin，约 2.5 s/次。

        ★ 2026-10-08：实现已收进 `sp_bins.read_ascii_bins` —— 原先这里、
        `spectro_console.py`、`sp_wavelength_cal.py` 各抄了一份，其中后两份
        还停在"先判 ibrd 错误位、再取字节数"的旧写法。那个写法的后果是：
        `ibrd` 报超时时缓冲里往往已经有数据了（实测 BINB? 请求 2049 字节即此现象），
        先判错就把到手的数据丢掉 —— 表现为"偶尔读不到数"，换个时序才复现。
        现在三个程序共用一份实现，改一处三处同时生效。
        """
        return sp_bins.read_ascii_bins(self.g, self.ud, self.wr)

    def _read_binb(self):
        """★ 二进制读数（2026-09-26 新增）：`BINB?` → 1024×2 字节 + 1 个 LF。

        手册原文（Data Transfer Commands）：
          - 每 bin 2 字节，从 bin #0 起；**低字节在前、高字节在后**，16 位补码
          - 数据点之间**无分隔符**；最后一点后跟一个 line-feed
          - **仅 GPIB 可用**（RS232 不支持）；数据必须是**整数计数**（转浮点会报错）
          - ★★ "the host interface must be capable of binary transfer, i.e.
            **accepting line feeds and carriage returns as data rather than terminators**"
        速度依据：手册 "16k record takes 0.8 second"(12MHz AT)；本机实测 **0.055 s**。

        ★★★ 请求字节数 = **2048**，不是 2049（2026-09-26 真机实测，代价 16.78 s/点）
        ------------------------------------------------------------------------
        手册正文写 "read exactly ... (bins×2 **plus the last line-feed**)" = 2049，
        但真机上 SR430 **只发 2048 字节**：请求 2049 就永远等不满 2048+1 ⇒ `ibrd`
        一直等到超时（T10s 实测 ≈16.78 s）才返回，而缓冲里其实早就躺着一份完整数据。
        手册自带的 C 示例读的正是 2048（`ibrd(sr430,(char *)buff,2048);`），以它为准。

        实测量化（同一次采集，数据完全相同）：
          请求 2048 → ibsta=0x0100 无错，**0.055 s** 返回，与 ASCII `BINA?` 逐值全等
          请求 2049 → ibsta=0xC100(ERR|TIMO)，**4.2 ~ 16.8 s** 超时后才返回同一份数据
        ⇒ 「每点 16.78 s 收尾」的根因就是这里，与 EOS 检测无关（实测 EOSrd 原值本就是 0）。

        另一条实测结论：`BINA?` **不会**破坏 `BINB?`（先 BINB?→BINA?→BINB?，
        三次 Σ 全等、1024 个值零差异），所以首次校验里两种读法可以放心混用。

        失败返回 None（调用方 `_read_bins` 会回退到 `_read_bina`，不静默）。
        """
        vals, stat = sp_bins.read_binary_bins(self.g, self.ud, self.wr)
        self.last_binb_stat = stat
        return vals

    def _read_bins(self):
        """按当前模式读 1024 个 bin。

        binb（默认）：二进制，快约 25 倍；失败自动回退 bina 并打日志（不静默）。
        bina：旧 ASCII 路径（`SP_READ_MODE=bina` 启用，用于逐值对照验证）。

        ★ 首次使用 BINB? 时自动做一次"与 ASCII 读数逐值比对"（只做一次，多花约 2.5 s）：
          两者读的是**同一份静态内存数据**（采集已停止），所以必须完全相等。
          不一致 ⇒ 判定二进制解析有问题，**自动切回 ASCII** 并报 issue，绝不带病继续。
        """
        global SCAN_READ_MODE
        # ★ 2026-10-20：降级是**任务级**的 —— 见 __init__ 里 _binb_downgraded 的注释。
        if SCAN_READ_MODE == 'binb' and not self._binb_downgraded:
            v = self._read_binb()
            if v and len(v) == NBINS:
                self._binb_fails = 0
                if not self._binb_verified:
                    self._binb_verified = True
                    ref = self._read_bina()
                    if ref and len(ref) == NBINS:
                        diff = [(i, a, b) for i, (a, b) in enumerate(zip(v, ref)) if a != b]
                        if diff:
                            i0, a0, b0 = diff[0]
                            emit({'t': 'issue', 'code': 'binb_mismatch',
                                  'msg': 'BINB? 与 BINA? 首次比对不一致（%d/%d 个 bin 不同，'
                                         '例：bin %d 得 %d / 应为 %d）→ 已自动切回 ASCII 读数'
                                         % (len(diff), NBINS, i0, a0, b0)})
                            SCAN_READ_MODE = 'bina'
                            return ref
                        st = getattr(self, 'last_binb_stat', None)
                        extra = ''
                        if st:
                            extra = ('；折返 %d 次 / 耗时 %.2f s / EOS关闭=%s(原值 %s)'
                                     % (st[2], st[3], st[0], st[1]))
                        emit({'t': 'log',
                              'msg': 'BINB? 首次校验通过：与 ASCII BINA? 的 1024 个值全等'
                                     '（后续按二进制读数，每点省约 2.4 s）' + extra})
                    else:
                        emit({'t': 'log', 'msg': 'BINB? 首次校验：参考读数(ASCII)失败，'
                                                 '跳过本次比对（下次仍会校验）'})
                        self._binb_verified = False
                return v
            # ★ 失败要付出约 10 s 的代价（超时），所以不能每点都重试：
            #   连续失败 2 次就永久切回 ASCII，并把原因摊在日志里。
            self._binb_fails += 1
            # ★ 2026-11-10：二进制读失败 ⇒ 设备侧往往还有**没读完的字节**。
            #   不排干净就直接回退 ASCII，第一次查询会读到二进制残渣
            #   （轻则解析失败，重则变成一个荒唐但"合法"的 cps），
            #   或者干脆答非所问（同 qy 的「问 A 答 B」）。先排空再回退。
            self._gpib_soiled(u'BINB? 读数失败/长度不符')
            if self._binb_fails >= 2:
                # ★★ 2026-10-20：只降级**本任务**。原来是
                #   `SCAN_READ_MODE = 'bina'`（进程级永久）—— 一次 GPIB 抖动
                #   （USB 重枚举 / 线松）就会让接下来每次扫描都慢 2.4 s/点，
                #   301 点白等 12 分钟，而且要重启 daemon 才能恢复；
                #   日志里那行 issue 会被后面的扫描刷走，运维上完全看不出来。
                self._binb_downgraded = True
                emit({'t': 'issue', 'code': 'binb_fallback', 'severity': 'warn',
                      'msg': 'BINB? 连续 %d 次失败/长度不符 → 「本次任务内」切回 ASCII 读数'
                             '（每点约多 2.4 s）；下次扫描会重新尝试 BINB。'
                             '请把这一行连同上下文发给阿七排查。'
                             % self._binb_fails})
                return self._read_bina()
            emit({'t': 'log', 'msg': 'BINB? 读数失败/长度不符 → 本次回退 ASCII BINA?'})
        return self._read_bina()

    def set_bwth(self, n):
        """设 bin 宽度档位并回读校验。返回回读到的档位（int）或 None。

        ⚠️ 手册规定：BWTH / BREC / ACMD **只能在 CLEAR 状态修改** ⇒ 必须先 CLRS。

        ★★ 2026-11-19：把「读不到」与「写不进」分开重试（见 BWTH_SET_TRIES 的
          现场依据）。每一轮都是 CLRS → `BWTH n` → `BWTH?`：
            · 回读 None        = 查询没应答（GPIB 通信失败）⇒ 排空后重来；
            · 回读 ≠ 请求值    = 写入确实没生效（多半不在 CLEAR 态）⇒ 重来；
            · 回读 == 请求值   = 成功。
          仍失败的最后一轮原因记进 `self.bwth_last_err`，由 `_apply_bwth`
          翻成给人看的话（**不再**把两种原因写成同一句"设置失败"）。
        """
        want = max(0, min(19, int(n)))
        self.bwth_last_err = None
        got = None
        tries = max(1, int(BWTH_SET_TRIES))
        for i in range(tries):
            self.wr('CLRS')
            time.sleep(0.15)          # 手册：采集类参数只在 CLEAR 态收
            self.wr('BWTH %d' % want)
            time.sleep(0.15)
            try:
                got = int(self.fv('BWTH?'))
            except (TypeError, ValueError):
                got = None
            if got == want:
                self.bwth_last_err = None
                return got
            self.bwth_last_err = 'comm' if got is None else 'mismatch'
            if i + 1 < tries:
                # 迟到的应答会顶到下一条查询上（问 A 答 B）⇒ 每轮前先排空。
                try:
                    self.drain_gpib()
                except Exception:                    # noqa: BLE001
                    pass
                time.sleep(0.15 * (i + 1))
        return got

    def _apply_bwth(self, want, what):
        """设档 + 核对 + 失败按**真实原因**报一条 issue。成功返回 True。

        ★★ 2026-11-19：扫描 / 时间扫描 / 暗本底 / 快检四条路径原来是四段
          一模一样的 `set_bwth` + `emit` 代码（暗本底那处连请求值都没打），
          文案却各写一套。收成一处，并让文案指名道姓：
            · 读不到 ⇒ 查 SR430 电源 / GPIB 线，重连后再试；
            · 读到错档 ⇒ 才是"参数写不进去"，该查 CLEAR 态（仪器被面板操作占住）。
        """
        want = max(0, min(19, int(want)))
        got = self.set_bwth(want)
        if got == want:
            self.bwth = want
            self.t_bin = BIN_WIDTH[want]
            self.rec_window = NBINS * self.t_bin
            return True
        _why = getattr(self, 'bwth_last_err', None)
        if _why == 'comm' or got is None:
            emit({'t': 'issue', 'code': 'bwth_readback_none', 'severity': 'err',
                  'msg': u'BWTH 设定失败：请求 %d，连续 %d 轮回读都拿不到应答'
                         u'（GPIB 通信失败，不是「这个档位写不进去」）→ %s中止'
                         u'（不用错误窗口算 cps）。'
                         u'请先查 SR430 电源与 GPIB 线（必要时拔插 GPIB-USB-HS），'
                         u'重连后再试。'
                         % (want, BWTH_SET_TRIES, what)})
        else:
            emit({'t': 'issue', 'code': 'bwth_mismatch', 'severity': 'err',
                  'msg': u'BWTH 没写进去：请求 %d，%d 轮重写后回读仍是 %s'
                         u'（设备多半不在 CLEAR 态，或面板操作占住了）→ %s中止'
                         u'（不用错误窗口算 cps）。'
                         % (want, BWTH_SET_TRIES, got, what)})
        return False

    #: 采集类参数：SR430 手册规定只能在 CLEAR 态修改（否则写入被静默忽略）。
    _ACQ_KEYS = ('BWTH', 'BREC', 'ACMD')

    def _sr430_write_checked(self, pairs):
        """写一组 SR430 参数：需要时先 CLRS，写后逐项回读核对。

        调用方必须已持有 io_lock（或本身就是单线程测试桩）。
        返回**不一致项**列表 [(key, 写入值, 回读值), …]；空列表 = 全部一致。

        ★ 2026-11-05：以前 `do_setup` 先写参数、最后才 `CLRS` —— 顺序反了，
          BWTH/BREC/ACMD 的写入被仪器静默忽略，日志却报"标准参数已写入 ✅"；
          `sr430:set` 有回读但没先 CLRS，BWTH 永远写不进去。现在统一走这里。
        """
        if any(str(k).upper() in self._ACQ_KEYS for k, _v in pairs):
            self.wr('CLRS')
            time.sleep(0.15)          # 手册：采集类参数只在 CLEAR 态收
        for k, v in pairs:
            self.wr('%s %s' % (k, v))
        time.sleep(0.2)
        bad = []
        for k, v in pairs:
            back = self.qy(str(k) + '?')
            try:
                same = abs(float(back) - float(v)) <= max(1e-9, abs(float(v)) * 1e-3)
            except (TypeError, ValueError):
                same = False
            if not same:
                bad.append((k, v, back))
        return bad

    def _wait_records(self, n_want, extra=0.30, poll=0.05, term0=None):
        """轮询 `SCAN?` 直到已累加条数 ≥ n_want（替代"固定睡满窗口 + 0.5 s"）。

        `SCAN?` 手册原文 = 已累加记录条数 ⇒ 这是"采满了没有"的硬判据：
        比固定延时既快（采满即走），又可靠（没采上能立刻发现并报出来）。
        返回实际条数（int）；超时返回 None。

        ★ rc69 真机探针发现：长 nrec 单点内按「终止」要 4.4 s 才停 ——
          因为这里只等 SCAN?，不看终止；n_want 越大，超时窗口越长
          （n_want × (窗口+轮询)）。现在每轮先看终止，命中就立刻返回 None。
          调用方收到 None 后再用 `terminated(term0)` 区分"终止"与"超时"。
        ★ 2026-11-02（rc78b）：`SCAN?` 改用 **T1s** 查询超时。原来用默认
          T3s：MCS 忙时单条查询就能把整个 0.69 s 等待窗吃掉，`deadline`
          形同虚设（查询返回时早已超时）⇒ 慢记录被误判成"触发没接受"。
          现在单条查询最多 1 s，循环还能在窗口内再问一次；窗口本身由
          调用方通过 `extra` 放宽（扫描用 `SCAN_WAIT_EXTRA_S`，默认 2.0）。
        """
        deadline = time.time() + n_want * (self.rec_window + poll) + extra
        while time.time() < deadline:
            if term0 is not None and self.terminated(term0):
                return None
            _raw = self.qy('SCAN?', timeout=10)      # T1s：忙时不要把等待窗吃光
            try:
                sc = float(str(_raw).strip())
            except (TypeError, ValueError):
                sc = None
            if sc is not None and sc >= n_want:
                return int(sc)
            time.sleep(poll)
        return None

    def _wait_mcs_idle(self, timeout=1.0, poll=0.03):
        """等 SR430 的 MCS 真正空闲（`MCSS?` bit0=0）。返回 (ok, 最后读数)。

        ★ 2026-11-02（rc78）：现场汞氩灯 200–500 nm 扫描出现
          268 次 `SCAN? 未增长`、258 次重试、14 个点半计数（总计数约为
          相邻点一半）。超时诊断是 `MCSS?=1/17` + `ERRS?=64`（Rate Error
          = 触发过快）。根因：**`SCAN?` 只说明记录已经开始/计到条数，
          不等于 SR430 已经收尾**。此时 PAUS/读取会拿到半条记录；紧接着的
          下一次 SSCN/触发又撞上还在忙的 MCS，于是触发被拒。
          热路径在「PAUS/读数前」和「下一次上膛前」都先等这个位归零。
        ⚠ `MCSS?` 可能是位掩码（现场见过 17），只判 bit0，不要判 `==0`
          之外的整值语义。
        """
        deadline = time.time() + max(0.0, float(timeout))
        last = None
        while True:
            try:
                v = self.qy('MCSS?', timeout=10)   # T1s：忙时快速返回，别阻塞等待窗
            except Exception:                       # noqa: BLE001
                v = None
            try:
                last = int(round(float(str(v).strip())))
            except (TypeError, ValueError):
                last = None
            if last is not None and (last & 1) == 0:
                return True, last
            if time.time() >= deadline:
                return False, last
            time.sleep(poll)

    def _report_trigger_limit(self, bwth, nrec, trig_hz, what):
        """报告本次 BWTH 下的触发上限；模式 A 超限时**拒绝启动**（返回 False）。

        SR430 的 Tbusy 只与 bin 数/bin 宽有关，与 RSCN 无关：
        每条记录采完后还要 250 ns/bin 的累加时间，期间到达的触发被静默丢弃。

        ★★ 2026-11-19（G4）：以前超限只报一条红字，扫描照跑 —— 现场往往
          点完「开始」就不再看日志，等发现时已经丢了几十个点的计数。
          现在 nrec>1 且登记频率 > 1/Tbusy → 直接返回 False，一个点都不采。

        ★ 为什么 nrec==1 不拦：一次上膛只要 1 条记录，记录期间的额外触发
          被丢弃不影响这一条（程序等 SCAN? 到 1 就走），只浪费触发。
          把它一起拦掉既会制造"狼来了"，也堵死"高频源 + 单条采集"的合法用法。

        返回 True = 允许继续；False = 本次不启动（调用方必须中止任务）。
        """
        tbusy = tbusy_s(bwth)
        if tbusy is None:
            return True
        fmax = 1.0 / tbusy
        _tg = getattr(self, 'trig_mode', sp_optics.TRIG_DEFAULT)
        base = (u'%s：BWTH=%d → 单条记录忙时 %.4g s（%d×Tbin + 累加 + 150 µs），'
                u'外部触发上限 %.3g Hz'
                % (what, int(bwth), tbusy, NBINS, fmax))
        if _tg != 'A':
            emit({'t': 'log', 'msg': base + u'；模式 B 每点只发一条触发，不受外部频率限制'})
            return True
        if not trig_hz or trig_hz <= 0:
            # ★★ 2026-11-20（可用性审查缺口 1）：A 档 + nrec>1 时，频率是
            #   判断 Tbusy 的唯一依据。未登记就允许启动 = 明知判不了还跑，
            #   第 2 条起可能被静默丢弃。与 rc26 的"已登记且超限"同一逻辑：
            #   判不了就不启动，别用"应该没事"赌数据。
            #   nrec=1 不拦：一条记录不需要 Tbusy，只需提醒下限（<0.34 Hz
            #   会让每点都等到 EXT_TRIG_WAIT_S 超时）。
            if int(nrec) > 1:
                emit({'t': 'issue',
                      'code': 'trig_hz_unregistered', 'severity': 'err',
                      'msg': base + (u'；模式 A 下 nrec=%d 需要触发频率才能判 '
                                     u'Tbusy，但频率未登记 → 本次不启动。'
                                     u'请到「工作模式」页登记实际频率，'
                                     u'或把 nrec 改成 1。') % int(nrec)})
                return False
            emit({'t': 'log',
                  'msg': base + u'；模式 A 未登记触发频率（trig_hz=0），'
                                 u'nrec=1 不受 Tbusy 限制；但频率低于 0.34 Hz '
                                 u'时每点会等到超时，请确认'})
            return True
        if trig_hz <= fmax:
            emit({'t': 'log',
                  'msg': base + (u'；登记 %.6g Hz → 每点 %d 条约 %.2f s')
                  % (trig_hz, int(nrec), nrec / trig_hz)})
            return True
        # ---- 超限：只有 nrec>1 才会真的少采数据 ----
        if int(nrec) <= 1:
            emit({'t': 'log',
                  'msg': base + (u'；登记 %.6g Hz 超过单条记录忙时上限，但本任务 '
                                 u'nrec=1 → 多余的触发被丢弃、不影响这一条数据；'
                                 u'若要每点累加多条，请降频或增大 BWTH') % trig_hz})
            return True
        # 给一个"这个频率最大能用哪一档"的可执行建议（从 0 往上找，最后一个满足的）
        _hint = u'无（该频率下 1024 bin 的任一档都装不下）'
        for _b in range(20):
            _tb = tbusy_s(_b)
            if _tb is not None and (1.0 / _tb) >= trig_hz:
                _hint = u'%d 档（bin %.5g s）' % (_b, BIN_WIDTH[_b])
        emit({'t': 'issue',
              'code': 'trig_rate_over_limit', 'severity': 'err',
              'msg': base + (u'；登记的 %.6g Hz 超过上限 → 第 2 条起会被 SR430 '
                             u'静默丢弃，实际累加条数少于 nrec。本次不启动：'
                             u'请降低触发频率，或把 BWTH 降到 %s。'
                             u'（nrec=%d 要求触发周期 > %.4g s）')
              % (trig_hz, _hint, int(nrec), tbusy)})
        return False

    def _note_rate_error(self, raw, where=u'采集', quiet=False):
        """ERRS? 里出现 bit6（Rate Error）→ 计数并**每任务只报一次**。

        quiet=True：只写 log，不报 issue —— 给自动选档探针用。
        为什么探针要静音：探针本来就是"连读几条、剔除异常、判稳"，
        它自己连读时踩到的 Rate Error 不构成链路故障（丢的那条不进判稳），
        报成 issue 会让人以为仪器有问题（现场 2026-11-10 误报过 4 次）。
        ★ 真机实测（同日）：连读 20 条复现 4 次（≈20%），而每条读数耗时
          1.6 s ≫ Tbusy 0.336 s ⇒ **不是"条间没留间隔"**（先加过 0.3 s 间隔，
          复测仍在，已撤掉）。
        ★★ 真因已定（2026-11-10 第五轮，100 次交替对照）：**触发沿极性**。
          下降沿（TRSL=1，AUX1 +5→−5）22/100；上升沿（TRSL=0，AUX1 0→+5）0/100。
          回零沿 / 驻留时间 / 幅度 / 触发电平四轮对照均被排除。
        ★ 但上升沿在 TRLV=−0.2 V 下根本不产生边沿（0→+5 全程在阈值之上，
          见 sp_std.py:25-33），本机因此**维持下降沿**：TRIG_SLOPE=1（TRSL=1）
          + 波形 +5→−5（TRIG_PULSE_PRE/POST），见 sp_std.py:34/37-38。
          所以 bit6 约 20% 是这套配置下的已知现象，不是配置被改坏。
        ★ 2026-11-11 校正：这里原写「已改 TRIG_SLOPE=0 + 波形 0→+5」是当时的
          中间结论，与最终代码不符，曾误导模式 A 的 TRSL 判据修复。
        ★ quiet 不消耗 `_rate_err_warned` 这个"每任务一次"的名额 ——
          探针静音之后，真正的采集阶段第一次出现仍然要报出来。
        """
        bits, _unexp = decode_errs(raw)
        if u'Rate Error(触发过快)' not in bits:
            return False
        self._rate_err_pts = getattr(self, '_rate_err_pts', 0) + 1
        if quiet:
            emit({'t': 'log',
                  'msg': (u'%s：ERRS? bit6 = Rate Error（探针连读阶段，属预期）'
                          u'→ 本条读数按判稳规则处理，不报 issue') % where})
            return True
        if not getattr(self, '_rate_err_warned', False):
            self._rate_err_warned = True
            _bw = getattr(self, 'bwth', DEFAULT_BWTH)
            if getattr(self, 'trig_mode', 'B') == 'A':
                # ★★ 2026-11-20（I2）：A 档的 bit6 从 err 降为 warn，并说清
                #   "数据不缺" —— 这在物理上成立：每条记录都采满整个窗口，
                #   RSCN 只按**被接受**的触发计数，丢掉的触发只是没被用上，
                #   不会产生半条记录。原来标 err 会让人以为数据坏了，
                #   进而去调小 BWTH（那是把信噪比调低），方向正好反了。
                _fmax = max_trigger_hz(_bw)
                emit({'t': 'issue',
                      'code': 'rate_error_ext_trig', 'severity': 'warn',
                      'msg': (u'%s：外部触发比采集窗快 —— SR430 置了 Rate Error'
                              u'（ERRS bit6），部分触发被丢弃。'
                              u'BWTH=%s 的上限约 %.3g Hz。\n'
                              u'   ★ 数据不缺：每条记录仍采满整个窗口，nrec 按实际'
                              u'接受条数累加，只是到位时间比按登记频率算的长。\n'
                              u'   ★ 不要为了消掉这条去调小 BWTH —— 窗口越小，'
                              u'单点计数越少、噪声越大。\n'
                              u'   ★ 若本条 nrec>1，说明登记的频率低于实际：请把'
                              u'工作模式页的频率改成实测值，否则启动前的频率校验'
                              u'会按偏低的频率放行。'
                              % (where, _bw,
                                 _fmax if _fmax else float('nan')))})
            else:
                # ★★ 模式 B：每点只发一条触发，实测属**良性**，降级为 log。
                #   2026-11-10 真机（SR-2357）：把 RSCN 设成 5 后发**一条**脉冲，
                #   30/30 次 SCAN? 都只涨到 1（只计了一条记录），却仍有 9/30 同时
                #   置 bit6 —— 说明这条沿被 SR430 判为"临界/多余"，但**记录是完整的**。
                #   RSCN=1 同口径 6/30。四个形状对照（回零/驻留/幅度/触发电平）
                #   都没能让它归零；唯一能把 bit6 变成 0 的「0→+5 上升沿」实测
                #   根本没触发（0 与 +5 都在阈值 −0.2 V 之上，不穿越）——那是假象。
                #   ⇒ 报 issue 只会制造"狼来了"（现场一天 4~6 次），改 log 且只提示一次。
                if not getattr(self, '_rate_err_benign', False):
                    self._rate_err_benign = True
                    emit({'t': 'log',
                          'msg': (u'%s：ERRS? bit6 = Rate Error（模式 B）—— 属良性，'
                                  u'后续不再提示。实测一次脉冲仍只计 1 条记录'
                                  u'（RSCN=5 时 SCAN? 恒为 1），数据完整；'
                                  u'该位反映的是 SR430 对触发沿的判读，不是链路故障。'
                                  % where)})
        return True

    def _note_saturation(self, reason, where=u'单次读数'):
        """单次读数/监测的饱和告警；同一进程内 60 s 最多报一次，避免刷屏。"""
        now = time.time()
        if now - getattr(self, '_sat_warn_t', 0.0) < 60.0:
            return
        self._sat_warn_t = now
        emit({'t': 'issue',
              'msg': u'%s：%s → 该读数不可信；请降低高压、减小 BWTH 或增大衰减'
                     % (where, reason)})

    def _sync_window(self):
        """把 `bwth / t_bin / rec_window` 同步到**仪器当前实际档位**。

        ★ 为什么必须（2026-09-28 查"时间分辨率"时实测发现）：
          `rec_window` 同时是 ① `_wait_records` 的**等待判据** ② `cps = tot / rec_window`
          的**分母**。但过去只有 `do_scan` 更新它 —— 单次读数 / 光路监测 / 暗本底 /
          进光预检走的是别的路径，于是出现"用 BWTH=16 采（窗口 1.342 s），却按
          BWTH=14 的 0.336 s 去等、去除"：
            ① 等待 0.686 s < 1.342 s ⇒ **采集没采满就被判超时**（数据不完整）
            ② cps = tot / 0.336 ⇒ **比真值大 4 倍**，而且**不报错**（最危险的地方）
          实测可对上：监测路径每点 1.61 s（等待被截到 0.686 s），正确时应 ≈2.2 s。

        ★ rc46（P0-03）：返回 (ok, why)。以前读不到 BWTH 直接 return，调用方
          继续用**上一次的窗口**算 cps —— 实际档位变了就会把计数率算错几倍
          而且不报错。现在读不到/非法 ⇒ 本次采集作废（window_unconfirmed）。
        """
        v = self.fv('BWTH?')
        if v is None:
            return False, 'bwth_unreadable'
        try:
            _f = float(v)
        except (TypeError, ValueError):
            return False, 'bwth_invalid(%r)' % (v,)
        if not math.isfinite(_f):
            return False, 'bwth_invalid(%r)' % (v,)
        bw = int(round(_f))
        if not (0 <= bw < len(BIN_WIDTH)):
            return False, 'bwth_out_of_range(%r)' % (v,)
        if bw != self.bwth:
            self.bwth = bw
            self.t_bin = BIN_WIDTH[bw]
            self.rec_window = NBINS * self.t_bin
        return True, ''

    # ---------- 采集时序的公共段（read_once / read_records 唯一实现） ----------
    # ★ 2026-11-05：这两条路径原来各写一遍"等空闲 → CLRS/SSCN → AUX1 门控 →
    #   等收尾 → PAUS/AUX1 回静止 → 读数"。rc78b 只放宽了扫描的等待窗，监测
    #   仍用 0.69 s ⇒ 2026-11-05 那次 13 分钟监测丢了 72 点。现在时序基元只留
    #   这一份；两条路径的差异只剩"等待窗 / 记录条数 / 重试与诊断"这些策略参数。
    # ★ rc45（P0-03 采集事务）：每个基元都**消费 wr() 的返回值**，把成功/失败
    #   返回给调用方 —— 以前 CLRS/SSCN/PAUS 写失败后照样上膛、照样读数，旧缓冲
    #   残留会被当成"本点的新数据"。任一关键阶段失败：本点作废，按重试规则走。
    def _acq_prepare(self):
        """上膛前：对齐窗口 → 等 MCS 空闲 → *CLS/CLRS → 核对缓冲已清零。

        调用方必须已持有 io_lock。返回 (ok, t0, why)。
        """
        t0 = time.time()
        # ★ rc46（P0-03）：设备配置异常（如 RSCN 恢复失败）未清除 → 先拒绝，
        #   连一条读查询都不发（真机故障注入验证：故障状态下零仪器访问）。
        if getattr(self, 'device_cfg_fault', None):
            return False, t0, 'device_cfg_fault:%s' % self.device_cfg_fault
        # 等待判据与 cps 分母必须先跟仪器当前实际档位对齐（见 _sync_window）
        # ★ rc46（P0-03）：窗口无法确认（BWTH 读不到/非法）⇒ 本点作废，
        #   不拿旧窗口算 cps（不同档位可差 4 倍且不报错）。
        _ok_w, _why_w = self._sync_window()
        if not _ok_w:
            return False, t0, 'window_unconfirmed:%s' % _why_w
        # 上膛前先确认 MCS 空闲（上一点可能还没收尾）。忙时 CLRS 不生效；
        # 先 PAUS 再等一次，仍忙则记一行，让本点按调用方的重试规则走。
        _ok_idle, _mc0 = self._wait_mcs_idle(timeout=0.5)
        if not _ok_idle:
            self.wr('PAUS')
            time.sleep(0.10)
            _ok_idle, _mc0 = self._wait_mcs_idle(timeout=0.5)
            if not _ok_idle:
                emit({'t': 'log',
                      'msg': u'  [时序] 上膛前 MCS 仍忙（MCSS?=%s）→ '
                             u'本点若失败会按重试规则再试' % _mc0})
        if not self.wr('*CLS'):
            return False, t0, 'clear_status_failed'
        if not self.wr('CLRS'):
            return False, t0, 'clear_buffer_failed'
        time.sleep(0.15)
        # 后置条件：缓冲必须真的是 0 条（MCSS 忙时 CLRS 会被仪器静默忽略 ⇒
        # 旧累加残留会让本点混进上一次的计数）。
        _sc = self.qy('SCAN?', timeout=10)
        try:
            _sc_n = int(round(float(str(_sc).strip())))
        except (TypeError, ValueError):
            _sc_n = None
        if _sc is None or _sc_n != 0:
            return False, t0, 'buffer_not_cleared(SCAN?=%r)' % (_sc,)
        return True, t0, ''

    def _acq_arm(self):
        """SSCN 上膛并等建立。调用方必须已持有 io_lock。返回 (ok, why)。"""
        if not self.wr('SSCN'):
            return False, 'arm_failed'
        time.sleep(SCAN_ARM_S)
        return True, ''

    def _acq_pulse(self):
        """模式 B：AUX1 制造一个**下降**沿（+5 → −5）。调用方已持有 io_lock。

        ★★ 波形方向与 TRSL 必须配套，且**必须跨越触发电平**，两者缺一都是
          「永远触发不了且不报错」：
            · TRLV=−0.2 V 时，0→+5 全程在阈值之上 ⇒ 一个沿都没有
              （2026-11-10 实测 20/20 次 SCAN?=0）。
            · TRLS=1（下降沿）只能靠 +5→−5 穿越阈值。
        ★ 2026-11-10 曾试改「0→+5 + TRSL=0」并得到"bit6 0/100"——那是
          **没触发的假象**（只看 bit6、没看 SCAN?）。已回滚。教训：
          判"触发是否正常"必须**同时**看 SCAN? 增长与 ERRS bit6，缺一不可。
        ★ 先写一次 +5 再落到 −5：上一点异常停在 −5（收尾失败）时，这一步
          先把电平拉回阈值之上，再下跳 —— 否则起点已在 −5，没有下降沿（哑火）。
        ★ rc45：返回 (ok, why) —— 两次电平写入都要核对。
        """
        if not self.wr('AUX1 %g' % sp_std.TRIG_PULSE_PRE):
            return False, 'pulse_pre_failed'
        time.sleep(SCAN_GATE_S)   # 手册最小脉宽 10 ns；0.03 s 是 GPIB/建立余量
        if not self.wr('AUX1 %g' % sp_std.TRIG_PULSE_POST):
            return False, 'pulse_post_failed'
        return True, ''

    def _acq_tail(self):
        """收尾：停累加 → 等空闲 →（仅模式 B）AUX1 回静止。已持 io_lock。返回 (ok, why)。

        ★ 异常路径也必须回 0 V：−5 V 会被当成静止值，触发同步会错电平，
          与「标准配置 / 退出」写入的 0 不一致。
        ★ rc45（P0-03）：
          · `PAUS` / `AUX1 0` 的写入结果必须核对 —— 停累加失败意味着读到的
            可能是半条/仍在变的记录；
          · **模式 A 不碰 AUX1**（外部 TTL 沿用 TRIGGER 线，写 0 也是介入；
            采集模式约定：模式 A 不驱动 AUX1）。模式 A 的 AUX1 静止值由
            人工接线/诊断保证（auxstat 会报"模式 A 下必须为 0 V"）。
        """
        ok, why = True, ''
        if not self.wr('PAUS'):
            ok, why = False, 'pause_failed'
        time.sleep(0.10)                 # SR430 停累加要落实
        # ★ rc46（P0-03）：停累加后的"等 MCS 空闲"结果必须消费 —— 仍忙说明
        #   可能读到半条/仍在变的记录，本点不能算有效。
        _ok_idle, _mc_tail = self._wait_mcs_idle(timeout=0.5)
        if not _ok_idle and ok:
            ok, why = False, 'mcs_not_idle_after_pause(MCSS?=%s)' % _mc_tail
        _tg = getattr(self, 'trig_mode', None)
        if _tg != 'A':
            if not self.wr('AUX1 %g' % AUX1_REST):
                if ok:
                    ok, why = False, 'aux1_rest_failed'
        time.sleep(SCAN_TAIL_S)          # ★ 2026-10-20：0.10 → 0.02
        return ok, why

    def _acq_readback(self):
        """读数 + 错误寄存器。返回 (vals, er)。调用方必须已持有 io_lock。"""
        vals = self._read_bins()
        er = self.qy('ERRS?', timeout=10)
        return vals, er

    def read_once(self, extra_wait=0.0, a_timeout_issue=True, rate_quiet=False):
        """采一次（1024 bins），返回 `(cps, 总计数)`；失败返回 None。

        `extra_wait`：在判据上**多给**多少秒（默认 0，即老行为不变）。
        只有诊断路径会传它 —— 链路自检要排除"等待判据太紧导致的假阴性"。

        `a_timeout_issue`：模式 A 等不到外部触发时要不要发 issue。
        链路自检传 False —— 那一次"没等到"要判**未判定**（可能只是没人触发），
        不能当成采集失败（那是"正确的失败"，两回事）。

        `rate_quiet`：ERRS? bit6（Rate Error）只写 log 不报 issue —— 选档探针用。
        见 `_note_rate_error` 的说明。
        """
        # ★ 2026-10-20：采集时序按**触发方式**分支（原来只有模式 B 一条路，
        #   登记成 A 也照走自触发 —— 数据头写"触发=A"而数据是 B 时序采的）。
        # ★★ 2026-11-20 现场暴露：任务外（`once` / 光路监测）用的是
        #   **daemon 启动时的默认 B**，不是登记模式。后果两条：
        #     ① A 档点「单次读数」仍会写 AUX1 ±5 V —— 回环线一旦插回就与外部源
        #        抢线（今天能采到纯属回环线已拔）；
        #     ② bit6 提示会按 B 档文案出（"（模式 B）属良性"），把 A 档的频率
        #        不匹配说成良性。
        #   任务内不动：那里用 `_task_mode_begin` 拍的快照，改了就破坏一致性。
        # ★ rc45（P0-01）：严格模式 —— 配置坏/缺字段时 `trig_mode=None`，
        #   不再默认成 B（那会向可能接外部源的 AUX1 发 ±5 V 门控脉冲）。
        self._refresh_mode_if_idle()
        _tg = getattr(self, 'trig_mode', None)
        if _tg not in ('A', 'B'):
            _now_m = time.time()
            if _now_m - getattr(self, '_acq_mode_warn_t', 0.0) >= 30.0:
                self._acq_mode_warn_t = _now_m
                emit({'t': 'issue', 'code': 'acq_mode_unknown',
                      'msg': u'★ 采集模式未确认（配置不可用：%s）→ 本次读数不执行'
                             u'（不能默认成模式 B 去驱动 AUX1）。'
                             u'请到「工作模式」页重新确认，或用 '
                             u'mode:trig=B,hv=local 显式设置'
                             % u'；'.join(getattr(self, 'mode_bad', None)
                                        or [u'未知'])})
            return None
        _er = None
        _acq_fail = None
        with self.io_lock:
            if not self.gpib_ok:
                return None
            # ★ 等待判据与 cps 分母必须先跟仪器当前实际档位对齐（见 _sync_window）
            # ★ rc45（P0-03）：准备/上膛/触发/收尾任一步失败 → 本点作废。
            _ok_p, _t0, _why_p = self._acq_prepare()
            if not _ok_p:
                emit({'t': 'issue', 'code': 'acq_prepare_failed',
                      'msg': u'采集准备失败（%s）→ 本次读数作废（不拿可能残留的旧缓冲当数据）'
                             % _why_p})
                return None
            self.last_wait = None
            _ok_a, _why_a = self._acq_arm()
            if not _ok_a:
                emit({'t': 'issue', 'code': 'acq_arm_failed',
                      'msg': u'SSCN 上膛失败（%s）→ 本次读数作废' % _why_a})
                self._acq_tail()
                return None
            _tail_ok, _tail_why = True, ''
            try:
                if _tg == 'A':
                    # 模式 A：只上膛（SSCN），**不发** AUX1 门控脉冲 ——
                    # 自触发那组 ±5 V 方波会与外部 TTL 抢同一根 TRIGGER 线。
                    self.last_wait = self._wait_records(
                        1, extra=EXT_TRIG_WAIT_S + extra_wait)
                else:
                    _ok_pl, _why_pl = self._acq_pulse()
                    if not _ok_pl:
                        _acq_fail = _why_pl
                        emit({'t': 'issue', 'code': 'acq_pulse_failed',
                              'msg': u'AUX1 门控脉冲写入失败（%s）→ 本次读数作废'
                                     % _why_pl})
                    else:
                        # ★ 2026-11-05：等待窗与扫描路径对齐（SCAN_WAIT_EXTRA_S，
                        #   默认 2.0 s）。原来固定 0.30 ⇒ 只等 0.686 s：MCS 忙时
                        #   SCAN? 还没增长就被判失败，光路监测随即丢点
                        #   （2026-11-05 13 分钟丢 72 点；扫描路径同窗口已宽 2.39 s）。
                        self.last_wait = self._wait_records(
                            1, extra=max(0.30, SCAN_WAIT_EXTRA_S) + extra_wait)
                # ★ 2026-11-02：SCAN? 增长 ≠ 记录已收尾。等 MCSS? bit0=0
                #   再 PAUS/读取；否则会读到半条记录（现场 14 个点半计数）。
                if self.last_wait and not _acq_fail:
                    _ok_idle, _mc = self._wait_mcs_idle(
                        timeout=self.rec_window + 0.5)
                    if not _ok_idle:
                        emit({'t': 'issue', 'code': 'mcs_not_idle',
                              'msg': u'MCS 未收尾（MCSS?=%s）→ 本次读数作废，'
                                     u'交由重试' % _mc})
                        self.last_wait = None
            finally:
                _tail_ok, _tail_why = self._acq_tail()
            if not _tail_ok:
                _acq_fail = _tail_why or 'tail_failed'
                emit({'t': 'issue', 'code': 'acq_tail_failed',
                      'msg': u'采集收尾未确认（%s）→ 本次读数作废'
                             u'（不把半条/仍在变的记录当有效值）' % _tail_why})
                self.last_wait = None
            vals, _er = self._acq_readback()
        if _er is not None:
            self._note_rate_error(_er, u'单次读数', quiet=rate_quiet)
        if not vals or len(vals) != NBINS:
            return None
        if _acq_fail:
            return None
        # ★ 模式 A：等待超时 = 外部触发根本没来 ⇒ **必须判失败**。
        #   否则 _read_bins 会返回 1024 个 0，cps=0 —— 看起来像"测到了 0"，
        #   实际是"一次都没采"。这是最难发现的假数据：它长得完全正常。
        # ★ 2026-11-02：模式 B 同样处理 —— 没等到记录/收尾失败都不能当成 0 cps。
        if not self.last_wait:
            if _tg == 'A' and a_timeout_issue:
                emit({'t': 'issue',
                      'code': 'trig_timeout', 'severity': 'err',
                      'msg': u'模式 A（外部 TTL）：%.1f s 内没等到触发边沿 → 本点判失败。'
                             u'请检查外部触发线是否接好、TRSL/TRLV 设置是否正确；'
                             u'若实际没接外部触发源，请把触发方式改回模式 B。'
                             % (EXT_TRIG_WAIT_S + self.rec_window)})
            elif _tg != 'A' and a_timeout_issue:
                # ★ 2026-11-05：模式 B 超时也留一行诊断（限频 10 s）。
                #   这是现场区分"触发真没被接受"（SCAN?=0）与"其实采到了、
                #   只是轮询没赶上"（SCAN?≥1）的唯一证据 —— 监测路径以前
                #   什么都不留，事后只能猜。
                _now = time.time()
                if _now - getattr(self, '_wait_diag_t', 0.0) >= 10.0:
                    self._wait_diag_t = _now
                    with self.io_lock:
                        _d_sc = str(self.qy('SCAN?', timeout=10) or '?').strip()
                        _d_mc = str(self.qy('MCSS?', timeout=10) or '?').strip()
                    try:
                        _sc_ok = int(round(float(_d_sc))) >= 1
                    except (TypeError, ValueError):
                        _sc_ok = None
                    if _sc_ok is True:
                        _why = u'记录已采到，只是轮询没赶上（等待窗问题）'
                    elif _sc_ok is False:
                        # ★ 2026-11-11 真机（模式 A 首轮上线验证）：A 档根本不用 AUX1，
                        #   原来一律写「查 AUX1→TRIGGER」会把现场排查引向错误的线
                        #   （A 档该查的是外部源、触发沿极性和触发电平）。
                        if _tg == 'A':
                            _why = (u'触发未被接受（SCAN? 仍为 0）→ '
                                    u'查外部触发源/触发沿极性/触发电平（A 档不用 AUX1）')
                        else:
                            _why = u'触发未被接受（SCAN? 仍为 0）→ 查 AUX1→TRIGGER / EMI'
                    else:
                        _why = u'SCAN? 读数不可判'
                    emit({'t': 'log',
                          'msg': u'  [触发诊断] SCAN?=%s  MCSS?=%s  ERRS?=%s → %s'
                                 % (_d_sc, _d_mc,
                                    '?' if _er is None else str(_er).strip(), _why)})
            return None
        tot = sum(vals)
        # 单 bin 峰值计数：就是 SR430 面板上你看到的那根最高柱（面板 y = cnts/Div 的那个数）。
        # 它是瞬时率的来源：cps_bin = peak_bin ÷ (RSCN × T_BIN)。
        self.last_bins = vals
        self.last_peak_bin = max(vals)
        self.last_peak_idx = vals.index(self.last_peak_bin) + 1   # bin 号从 1 起数
        _sr = sat_reason(self.last_peak_bin, tot / self.rec_window, n_got=1)
        if _sr:
            self._note_saturation(_sr, u'单次读数')
        return Reading(tot / self.rec_window, tot)

    # ---------- 动作 ----------
    def do_connect(self, parts=None):
        """连接仪器（界面开关 ON / 命令 `connect` / `instr:on`）。

        `parts`：要尝试的设备，默认两台都试；`connect:sr430` / `connect:mono`
        只重试缺的那台（不动已连好的）。每次连接都置 `connecting` + `connect_stage`，
        界面据此显示"连接中：SR430 / 单色仪"。

        ★ 2026-10-24（连接开关 P1）：SDK 连接是**阻塞**的（冷态可达数分钟），
          期间 daemon 的命令线程被占用；界面不能再发"断开"（本方法拒绝重入）。
        """
        parts = tuple(parts or ('sr430', 'mono'))
        if self.connecting:
            emit({'t': 'log', 'msg': '连接已在进行中（请等它结束）'})
            return
        if self._monitor_busy():
            emit({'t': 'issue', 'msg': '光路监测正在运行 → 先停监测再连接'
                                       '（两者都要独占 SR430）'})
            return
        self.connecting = True
        self.connect_stage = 'sr430' if 'sr430' in parts else 'mono'
        # ★ 2026-10-29：本次是否**新开**了句柄 —— 只有新连接才需要首扫预热。
        _opened = False
        # ★ 立刻推一次 status —— 界面要在**开始等之前**就显示"连接中…"。
        self.send_status()
        try:
            if 'sr430' in parts:
                if self.gpib_ok and self.g is not None:
                    # ★ rc44：已经连着就跳过 —— 再 ibdev 一次会多出一个句柄，
                    #   旧句柄没人释放。真掉线由 keepalive 置 gpib_ok=False。
                    emit({'t': 'log', 'msg': 'SR430 已连接 → 跳过重连'})
                else:
                    self.connect_stage = 'sr430'
                    self.send_status()
                    emit({'t': 'log', 'msg': '正在连接 SR430（GPIB）…'})
                    g = self.open_gpib()
                    if not g and self.gpib_ok:
                        self.gpib_ok = False
                    _opened = _opened or bool(g)
                    emit({'t': 'log', 'msg': 'SR430: %s'
                          % ('已连接' if g else '未连接（没开机？）')})
                    self.send_status()
            if 'mono' in parts:
                if self.sham_ok and self.cif is not None:
                    emit({'t': 'log', 'msg': '单色仪已连接 → 跳过重连'})
                else:
                    self.connect_stage = 'mono'
                    self.send_status()
                    emit({'t': 'log', 'msg': '正在探测单色仪 USB（热态约 8 秒 / 冷态可达 65 秒；'
                                             '没接/没电会快速失败）…'})
                    s = self.open_shamrock()
                    if s:
                        _opened = True
                        emit({'t': 'log', 'msg': '单色仪: 已连接'})
                    elif self.sham_err == 'timeout':
                        emit({'t': 'issue', 'msg': '单色仪 USB 假死（控制器不响应）→ 请拔掉 USB 线重插，'
                                                   '再打开「仪器连接」开关'})
                        emit({'t': 'log', 'msg': '  ⚠ 重插后务必检查"出口摆镜"是否为位置 1'})
                    elif self.sham_err == 'no_device':
                        emit({'t': 'issue', 'msg': '单色仪未枚举到设备 → 检查控制器电源与 USB 线'})
                    elif self.sham_err == 'busy':
                        emit({'t': 'issue', 'msg': '单色仪被另一个程序占用 → 关掉多余窗口/'
                                                   '控制台后重试（不要拔线）'})
                    elif self.sham_err == 'keepalive':
                        emit({'t': 'issue', 'msg': '单色仪保活已失败（连接掉了）→ 检查 USB 后'
                                                   '重试；必要时运行 fix_mono_usb_admin.bat'})
                    elif self.sham_err in ('dll', 'init', 'bad_output'):
                        emit({'t': 'issue', 'msg': '单色仪 SDK 初始化失败（%s）→ 检查驱动/USB，'
                                                   '必要时重插后重试' % self.sham_err})
                    else:
                        emit({'t': 'issue', 'msg': '单色仪连接失败（%s）→ 重插 USB 后重试'
                                                   % self.sham_err})
            # ★ 2026-10-09：按"任一设备连上"统一启动一次心跳（幂等）。
            if self.gpib_ok or self.sham_ok:
                self.start_keepalive()
            # ★ 2026-10-29：新连接 ⇒ 下一条扫描先做一次预热丢弃。
            if _opened and self.gpib_ok and self.sham_ok:
                self._warmup_pending = True
        finally:
            self.connecting = False
            self.connect_stage = None
            if self.gpib_ok:
                # 重新拿到 GPIB ⇒ 高压重新可读，"断开未归零"的旧快照作废
                self._hv_at_disconnect = None
            self.send_status()

    def do_disconnect(self):
        """断开仪器（界面开关 OFF / 命令 `disconnect` / `instr:off`）。

        ★ 2026-10-24（连接开关 P1，fun 定）：
          · **不动高压**：不写 AUX2 / AUX1，只释放句柄；断开前的高压存进
            `_hv_at_disconnect`，界面持续红字提醒"高压未归零"。
          · **不停止 daemon、不释放仪器锁**：只是把仪器连接交出去。
          · 任务/监测/连接进行中一律拒绝 —— 不能把正在用的仪器从脚下抽走。
        """
        if self.connecting:
            emit({'t': 'issue', 'msg': '正在连接仪器 → 等连接结束再断开'
                                       '（SDK 连接是阻塞的，中途无法取消）'})
            business_summary(False, 'disconnect_connecting', data_valid=False)
            return
        if self.task_running or self._monitor_busy():
            emit({'t': 'issue', 'msg': '有任务/监测正在使用仪器 → 先停止再断开'})
            business_summary(False, 'disconnect_busy', data_valid=False)
            return
        if not (self.gpib_ok or self.sham_ok
                or self.g is not None or self.cif is not None):
            emit({'t': 'log', 'msg': '仪器已经是断开状态'})
            self.send_status()
            business_summary(True, 'disconnect_already', data_valid=None)
            return
        # ★ rc46（P0-02）：先用统一判据确认保活线程已退出；未确认 → 不断开、
        #   不记录断开、不复位连接状态（句柄保留，避免并发访问仪器）。
        if not self.stop_keepalive():
            emit({'t': 'issue', 'code': 'disconnect_keepalive_running',
                  'msg': u'★ 保活线程未确认退出 → 本次不断开仪器（句柄保留，避免并发'
                         u'访问仪器）；请稍后重试或重启服务'})
            log_to_file('仪器断开中止：保活线程未确认退出')
            business_summary(False, 'disconnect_keepalive_running', data_valid=False)
            return
        # 断开前先记高压（Remote 读 AUX2；Local 读登记值；未知就 None）
        try:
            _hv = self.current_hv()
        except Exception:                        # noqa: BLE001
            _hv = None
        self._hv_at_disconnect = _hv
        self._ever_disconnected = True
        # ★ rc44（复审 P0-01）：不得先清连接标志再释放 —— 只有底层确认释放
        #   成功（close_* 内部才会复位 gpib_ok/sham_ok）才算断开。
        #   兼容测试桩返回 None 的旧约定：只有明确 False 才算失败。
        _g_res = self.close_gpib()
        _s_res = self.close_shamrock()
        _g_ok = _g_res is not False
        _s_ok = _s_res is not False
        self.send_status()
        if not (_g_ok and _s_ok):
            emit({'t': 'issue', 'code': 'disconnect_release_failed',
                  'msg': u'★ 仪器断开未完成（GPIB=%s / 单色仪=%s）—— '
                         u'句柄仍保留，仪器连接状态未复位；请人工核对设备占用后再试'
                         % ('已释放' if _g_ok else '释放失败',
                            '已释放' if _s_ok else '释放失败')})
            log_to_file('仪器断开未完成（GPIB=%s 单色仪=%s）'
                        % (_g_ok, _s_ok))
            # ★ rc45（P1-02）：断开失败也要有**业务结论** ——
            #   CLI / GUI / daemon 拿的是同一份结果，不再只看日志。
            business_summary(False, 'disconnect_release_failed', data_valid=False,
                             artifacts={'gpib_released': bool(_g_ok),
                                        'shamrock_released': bool(_s_ok)})
            return
        business_summary(True, 'disconnect_ok', data_valid=None,
                         artifacts={'gpib_released': True,
                                    'shamrock_released': True,
                                    'hv_at_disconnect': _hv})
        if _hv is None:
            emit({'t': 'issue',
                  'msg': u'★ 仪器已断开，但「断开前高压未知」（Local 未登记 / AUX2 读失败）。'
                         u'程序已不再持有 GPIB，请人工确认面板高压表并按需归零。'})
            log_to_file('仪器断开（断开前高压未知，未归零）')
        elif abs(_hv) > sp_optics.HV_LOW_V:
            emit({'t': 'issue',
                  'msg': u'★ 仪器已断开，但「高压未改动」：断开前约 %.0f V。'
                         u'程序已不再持有 GPIB，无法再归零 —— 请按面板/电源确认并人工归零。'
                         % _hv})
            log_to_file('仪器断开（高压保持 %.0f V，未归零）' % _hv)
        else:
            emit({'t': 'log', 'msg': '仪器已断开（高压未改动）'})
            log_to_file('仪器断开')

    def _probe_sr430(self):
        """SR430 在线探针：一次带短超时的 `*IDN?`，返回 True=在线。

        ★ 2026-10-22 修"仪器关了状态还显示在线"（fun 现场报了好几次）：
          `gpib_ok` 是**缓存标志**，只在 open_gpib()（主动点"连接/重连"）时
          更新；采集途中掉电 / 拔 GPIB 线时它永远是 True。而 keepalive 在
          任务/监测期间整轮让路（不打扰采集）⇒ 那段时间没有任何判据。
          本方法给"采集失败路径"（监测循环 / 扫描熔断）提供一个**不依赖
          keepalive 让路**的硬判据。
        · timeout=10 ≈ 1 s：设备不在时 ibtmo 等到超时才返回，不能长
        · 拿 io_lock：与其它 GPIB 访问串行
        · 只问不改：不在线也不 close 句柄（重连由「连接 / 重连」负责）
        """
        if not (self.gpib_ok and self.g is not None):
            return False
        try:
            with self.io_lock:
                self.drain_gpib()
                idn = self.qy('*IDN?', timeout=10)
            if idn and idn.strip():
                return True
            # ★ 2026-11-12：一次无响应不一定是掉线 —— 可能是设备卡在「说话者」
            #   状态。先设备清除复位再问一次，仍不通才判离线（消除误判）。
            if self._device_clear(u'探活 *IDN? 无响应'):
                with self.io_lock:
                    self.drain_gpib()
                    idn = self.qy('*IDN?', timeout=10)
                return bool(idn and idn.strip())
            return False
        except Exception:                     # noqa: BLE001
            return False

    def _mark_sr430_down(self, where):
        """判 SR430 掉线：置位 + 当场补推 status（界面灯立刻红）+ 红 issue。

        与 keepalive 的判掉线分支同一套动作（那边是连续 N 次探活失败，
        这边是采集失败路径的探针确认）—— 口径必须一处定义。
        """
        if not self.gpib_ok:
            return
        # ★ P2 安全：掉线前最后一次高压留证（掉电/拔线时 PMT 可能仍在高压下）
        self._hv_at_disconnect = getattr(self, '_hv_last', None)
        self._ever_disconnected = True
        self.gpib_ok = False
        self.sr430_err = 'lost'
        emit({'t': 'issue',
              'msg': u'SR430 已判为「已掉线」（%s）：顶部状态已置"未连接"。'
                     u'请检查 SR430 电源与 GPIB 线，再打开「仪器连接」开关。' % where})
        try:
            with self.io_lock:
                self.send_status()
        except Exception:                     # noqa: BLE001
            pass

    def send_status(self):
        hv, _src = None, None
        try:
            _t, _h = self._mode_now()
        except Exception:                            # noqa: BLE001
            _h = sp_optics.HV_DEFAULT
        if self.gpib_ok:
            if _h == 'local':
                # Local：AUX2 与实际高压无关，**根本不去读**（读出来只会误导）；
                # 以人工登记值为准，未登记就是 None（未知）。
                _reg = None
                if getattr(self, 'mode_locked', False):
                    if getattr(self, 'hv_manual_given', False):
                        # ★ 显式登记（含 0 V = 未加高压）优先，不回退盘上旧值
                        _reg = (-abs(float(self.hv_manual))) if self.hv_manual else 0.0
                    else:
                        _reg = self._hv_manual_eff() or None
                if _reg is None:
                    try:
                        _reg = sp_optics.get_hv_manual()
                    except Exception:                # noqa: BLE001
                        _reg = None
                hv, _src = sp_optics.hv_effective(_h, None, _reg)
            else:
                a = self.fv('AUX2?')
                if a is None:
                    # ★ 2026-10-22：AUX2? 读失败时**不能推 0** —— 那会让顶部高压灯
                    #   显示"已归零"（假信息：实际是"未知"，仪器可能刚被关掉）。
                    #   推 None ⇒ GUI 显示"—"；keepalive 的 *IDN? 探针会在 20 s 内
                    #   给出"在线/掉线"的结论。
                    emit({'t': 'issue',
                          'msg': u'AUX2? 读数失败 → 高压值未知（顶部高压灯显示"—"）；'
                                 u'若仪器已被关闭，打开「仪器连接」开关重新建立'})
                hv, _src = sp_optics.hv_effective(_h, a, None)
        # ★ P2 安全：记住最后一次有效高压 —— 意外掉线（断电/拔线）时，
        #   界面要能显示"掉线前 -1000 V，可能未归零"，不能只说"未连接"。
        if hv is not None:
            self._hv_last = hv
        emit({'t': 'status', 'sr430': self.gpib_ok, 'sham': self.sham_ok, 'hv': hv,
              'hv_src': _src, 'hv_mode': _h, 'sham_err': self.sham_err,
              # ★ P1：连接中状态 + 断开前高压快照（断开不归零，界面持续提醒）
              'connecting': bool(getattr(self, 'connecting', False)),
              'connect_stage': getattr(self, 'connect_stage', None),
              'sr430_err': getattr(self, 'sr430_err', None),
              'hv_at_disconnect': getattr(self, '_hv_at_disconnect', None),
              'disconnected': bool(getattr(self, '_ever_disconnected', False))})

    def do_check(self):
        issues = []
        emit({'t': 'log', 'msg': '=== 一键自检（只读） ==='})
        if self.gpib_ok:
            # ★ 2026-10-23（fun）：高压按**增压方式**取数 ——
            #   Remote 才读 AUX2；Local 只认人工登记值，未登记就是"未知"，
            #   绝不能把 AUX2 的 0 V / 残留值当成实际高压。
            hv, _hsrc = self._hv_known()
            if _hsrc == 'local_unregistered':
                issues.append(u'Local 手动增压未登记实际高压 → 数据头 HV 不可信')
                emit({'t': 'field', 'name': '高压',
                      'value': u'Local 手动增压 · 未登记（程序读不到）',
                      'ok': False, 'state': 'local_unregistered'})
            elif _hsrc == 'remote_unreadable':
                issues.append('AUX2 读失败（Remote 模式读不到高压）')
                emit({'t': 'field', 'name': '高压', 'value': u'—（AUX2 读失败）',
                      'ok': None, 'state': 'remote_unreadable'})
            else:
                # ★ 判据与文案统一走 sp_optics.hv_workpoint_state（界面同源）
                _st, _txt = sp_optics.hv_workpoint_state(hv)
                tag = {'off': u'已归零', 'ok': u'工作点 ✅',
                       'low': u'未达工作点', 'off_point': u'偏离工作点'}[_st]
                if _hsrc == 'local_registered':
                    _ok_f = (_st == 'ok')
                    emit({'t': 'field', 'name': '高压',
                          'value': u'%.0f V [人工登记 · %s]' % (hv, tag),
                          'ok': _ok_f,
                          'state': ('local_registered_ok' if _ok_f
                                    else 'local_registered_bad')})
                    if not _ok_f:
                        issues.append(u'Local 登记高压 %.0f V 不在工作点' % hv)
                else:
                    # ★ 旧判据用 '工作点' in tag —— "未达工作点"也含这三个字，
                    #   500 V 会被误判为通过。这里按 state 精确判。
                    _ok_f = (_st in ('ok', 'off'))   # off=已归零（安全口径，测试再提醒）
                    emit({'t': 'field', 'name': '高压',
                          'value': u'%.0f V [%s]（AUX2 在线）' % (hv, tag),
                          'ok': _ok_f, 'state': _st})
                    if _st in ('low', 'off_point'):
                        issues.append(u'高压 %.0f V 未达工作点' % hv)
            # ★ 期望值 = **标准档**。第 4 个字段是"非标准但可用"的说明文案（可为空）：
            #   非空时该差异不算故障，只在提示里带上原因，避免把它误判成仪器问题。
            #   ★ rc75（fun 2026-10-31）：BWTH 标准统一为 **14**（窗口 0.336 s）。
            #   此前标准配置写 16、扫描默认 14，导致每次自检都固定报 1 条告警；
            #   现在标准配置、自检、sp_check 三处同口径，不再把正常状态报成告警。
            expect = [('DCLV?', '鉴别器阈值', STD_DCLV, ''), ('DCSL?', '鉴别器沿', 1, ''),
                      ('TRLV?', '触发电平', -0.2, ''), ('TRSL?', '触发沿', 1, ''),
                      ('BWTH?', 'Bin 宽度档', DEFAULT_BWTH, ''),
                      ('BREC?', '记录长度', 1, ''),
                      ('RSCN?', '每轮记录数', 1, ''), ('OUTP?', '输出接口', 1, ''),
                      ('BCLK?', 'Bin 时钟源', 0, ''), ('BOFF?', '触发偏置', 0, ''),
                      ('ACMD?', '累加模式', 0, '')]
            for cmd, name, want, note in expect:
                v = self.fv(cmd)
                if v is None:
                    issues.append('%s 读失败' % name)
                    continue
                ok = abs(v - want) < 1e-6
                if ok:
                    emit({'t': 'field', 'name': name, 'value': str(v), 'ok': True})
                elif note:
                    emit({'t': 'field', 'name': name,
                          'value': '%s ← %s' % (v, note), 'ok': False})
                    issues.append('%s = %s（标准档 %s）：%s' % (name, v, want, note))
                else:
                    emit({'t': 'field', 'name': name, 'value': str(v), 'ok': False})
                    issues.append('%s 偏离标准值（期望 %s）' % (name, want))
            # AUX1 只作状态展示（采集时序内部使用，不参与合格判定）
            a1 = self.qy('AUX1?')
            emit({'t': 'field', 'name': 'AUX1(触发同步)',
                  'value': '%s V · 接 trigger in（只读）' % (a1 or '?').strip(),
                  'ok': True})
        else:
            issues.append('SR430 未连接')

        if self.sham_ok:
            gr = ctypes.c_int(0); self.cif.ShamrockGetGrating(0, ctypes.byref(gr))
            wl = ctypes.c_float(0); self.cif.ShamrockGetWavelength(0, ctypes.byref(wl))
            fl = ctypes.c_int(0); self.cif.ShamrockGetFilter(0, ctypes.byref(fl))
            fp = ctypes.c_int(-1)
            rc_fp = self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
            sw = ctypes.c_float(0); self.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
            emit({'t': 'field', 'name': '光栅', 'value': str(gr.value), 'ok': True})
            emit({'t': 'field', 'name': '波长', 'value': '%.1f nm' % wl.value, 'ok': True})
            emit({'t': 'field', 'name': '滤光片', 'value': '第 %d 位' % fl.value, 'ok': True})
            # ★ 2026-11-02：读失败不能当"位置 0"报 —— 那会把"读不到"说成
            #   "摆镜在直通位"，两种问题的处置完全不同。
            if rc_fp == SHAMROCK_OK:
                self._note_flipper_state(fp.value)   # 实测值 → 刷新连接快照
                emit({'t': 'field', 'name': '出口摆镜',
                      'value': '位置 %d %s'
                               % (fp.value, '(→PMT ✅)' if fp.value == 1
                                  else '(❌ 到不了 PMT)'),
                      'ok': fp.value == STD_FLIPPER})
                if fp.value != STD_FLIPPER:
                    issues.append('出口摆镜位置错误（=%d，应为 1）→ 光到不了 PMT'
                                  % fp.value)
            else:
                emit({'t': 'field', 'name': '出口摆镜',
                      'value': '读取失败（rc=%s）' % self._rc_text(rc_fp),
                      'ok': None})
                issues.append('出口摆镜位置读取失败（rc=%s）→ 无法确认光路'
                              % self._rc_text(rc_fp))
            emit({'t': 'field', 'name': '入缝', 'value': '%.1f µm' % sw.value,
                  'ok': abs(sw.value - STD_SLIT) < 0.5})
            if abs(sw.value - STD_SLIT) > 0.5:
                issues.append('入缝 %.1f µm（工作态 %.1f µm）' % (sw.value, STD_SLIT))
            # ★ rc52：连接时探测到的设备指纹/部件在位 —— 进测试报告
            for _n, _v, _ok in self._mono_caps_fields():
                emit({'t': 'field', 'name': _n, 'value': _v, 'ok': _ok})
                if _ok is False:
                    issues.append(u'%s：%s' % (_n, _v))
        else:
            issues.append('单色仪未连接')
            emit({'t': 'field', 'name': u'设备能力',
                  'value': u'未读取（单色仪未连接）', 'ok': None})

        # 出口手动狭缝：无电机、无编码器，SDK 完全读不到 → 只能核对人工登记值。
        # 它和电动入口缝串联，共同决定光通量与光谱带宽，未登记则数据不可比。
        try:
            _v = sp_optics.exit_slit_text()
        except Exception:
            _v = ''
        _tok = self._exit_slit_registered()
        try:
            _es_ok = abs(float(_tok) - STD_EXIT_SLIT) < 1e-6
        except (TypeError, ValueError):
            _es_ok = False
        if _v:
            emit({'t': 'field', 'name': '出口缝(手动·人工登记)',
                  'value': ('%s ← 请目视核对刻度' % _v) if _es_ok
                           else ('%s ← 标准只保留 %.0f' % (_v, STD_EXIT_SLIT)),
                  'ok': _es_ok})
            if not _es_ok:
                issues.append('出口缝刻度 %s（标准 %.0f）：标定表/线宽只对 %.0f 有效，'
                              '非 %.0f 的数据不按标准口径报峰位/定量'
                              % (_v, STD_EXIT_SLIT, STD_EXIT_SLIT, STD_EXIT_SLIT))
        else:
            emit({'t': 'field', 'name': '出口缝(手动·人工登记)',
                  'value': '未登记（程序读不到，只能人工填）', 'ok': False})
            issues.append('出口手动狭缝未登记 → 现场读刻度后，在界面「光学参数」里填写'
                          '并点「登记」（它影响光通量与带宽，不记下来数据不可比）')

        for i in issues:
            emit({'t': 'issue', 'msg': i})
        emit({'t': 'summary', 'ok': len(issues) == 0, 'n': len(issues)})
        log_to_file('自检：%s' % ('全绿' if not issues else '%d 项告警' % len(issues)))
        self.send_status()

    def _monitor_guard(self, what):
        """监测独占 SR430 采样通道 → 需要采集/改配置的动作一律先拒。

        ★ 2026-10-24（P2）：这条门禁以前只加在扫描/基线/标定上；诊断类
          （链路自检 / AUX1 测试 / 标准配置 / SR430 写入）绕过了它，会在
          监测线程采样中间插一条 CLRS/AUX1 ⇒ 监测 CSV 出现无增益假点，
          而且无人报错。
        ★ rc45（P0-03）：判据不再只看 `mon['on']` —— 停止请求已发出但线程
          还在收尾时（stopping / stop_unconfirmed），仪器**仍然被占用**，
          这时放行扫描会插进监测通道取数。
        """
        if self._monitor_busy():
            emit({'t': 'issue', 'msg': '光路监测正在运行或尚未确认退出 → 先停监测再%s'
                                       '（两者都要独占 SR430 的采样通道）' % what})
            return True
        return False

    def _monitor_state(self):
        """监测生命周期状态（idle/running/stopping/stop_unconfirmed）。

        ★ rc45：`mon['on']=True` 永远代表「仍在占用仪器」（运行中）——
          不能因为 state 字段还没更新（例如旧代码/测试直接改 on）就判空闲。
        """
        if self.mon.get('on'):
            return 'running'
        return self.mon.get('state') or 'idle'

    def _monitor_busy(self):
        """监测是否仍占用仪器（运行中或停止未确认）。"""
        return self._monitor_state() in ('running', 'stopping', 'stop_unconfirmed')

    def do_setup(self, part='all'):
        """写入标准配置。★ 2026-09-27 起支持**分档**，把 SR430 与单色仪解耦。

        part = 'sr430' → 只写 SR430 参数（**不碰单色仪**，不会有电机声响）
               'mono'  → 只写单色仪（狭缝 + 摆镜，会听到电机声）
               'all'   → 两者都写（历史行为）

        为什么要拆：fun 反馈"在 SR430 配置页点一下，单色仪就响" ——
        因为 SR430 面板里那个按钮调的是全套 setup，顺手把狭缝/摆镜也动了。
        独立配置 SR430 时不该动光学机械。
        """
        if self._monitor_guard(u'写入标准配置'):
            return
        if part not in ('sr430', 'mono', 'all'):
            part = 'all'
        names = {'sr430': 'SR430', 'mono': '单色仪', 'all': 'SR430 + 单色仪'}
        emit({'t': 'log', 'msg': '写入标准配置（%s）…' % names[part]})

        if part in ('sr430', 'all'):
            if self.gpib_ok:
                # ★★ 2026-11-19（模式 A 兼容）：A 档**不写 TRLV/TRSL**。
                #   这两项由外部触发源的极性决定（正脉冲用 TRSL=0 / TRLV +1~+2 V；
                #   负脉冲用 TRSL=1 / TRLV −0.2 V），程序读不到源是哪种 ⇒ 替它
                #   写 B 档的 −0.2 V/下降沿会让 A 档「永远触发不了，且不报硬件错」，
                #   只表现为每点等到超时。
                #   为什么现读盘而不用 self.trig_mode：do_setup 不是采集任务，
                #   快照可能是上一次任务留下的（任务外它不会刷新）。
                _t_setup, _h_setup, _bad_setup = sp_optics.acq_mode_strict()
                # 模式登记值读不懂时同样不碰触发参数 —— 不知道该按哪套写。
                _skip_trig = (_t_setup == 'A') or bool(_bad_setup)
                setup = [('OUTP', '1'), ('BCLK', '0'),
                         ('BWTH', str(DEFAULT_BWTH)), ('BREC', '1'),
                         ('BOFF', '0'), ('ACMD', '0'), ('DCLV', '%g' % STD_DCLV),
                         ('DCSL', '1')]
                if not _skip_trig:
                    setup += [('TRLV', '%g' % sp_std.TRIG_LEVEL_V),
                              ('TRSL', '%d' % sp_std.TRIG_SLOPE)]
                setup += [('RSCN', '1'), ('AUX1', '%g' % AUX1_REST)]
                if _skip_trig:
                    emit({'t': 'issue',
                          'code': 'std_setup_skipped_trigger_polarity',
                          'severity': 'warn',
                          'msg': (u'标准配置未改动 TRLV/TRSL：%s。'
                                  u'触发沿与电平必须与外部触发源极性配套 —— '
                                  u'正脉冲用 TRSL=0、TRLV 设 +1~+2 V；'
                                  u'负脉冲用 TRSL=1、TRLV 设 -0.2 V。'
                                  u'设错会「永远触发不了且不报错」。')
                                 % (u'模式登记值读不懂，请先到「工作模式」页确认触发方式'
                                    if _bad_setup else u'当前为模式 A（外部 TTL）')})
                with self.io_lock:
                    _bad = self._sr430_write_checked(setup)
                    time.sleep(0.2)
                    self.wr('*CLS'); self.wr('CLRS'); self.wr('PAUS')
                if _bad:
                    emit({'t': 'issue', 'code': 'sr430_write_mismatch',
                          'msg': 'SR430 标准参数写入后回读不一致（%d 项）：%s'
                                 % (len(_bad),
                                    '；'.join('%s 写 %s 读 %r' % b for b in _bad))})
                else:
                    self.device_cfg_fault = None   # rc46：标准配置写回成功 → 清除
                if _bad:
                    pass
                elif _skip_trig:
                    emit({'t': 'log',
                          'msg': 'SR430 标准参数已写入 ✅（逐项回读一致；'
                                 'TRLV/TRSL 保持原值未动）'})
                else:
                    emit({'t': 'log',
                          'msg': 'SR430 标准参数已写入 ✅（逐项回读一致）'})
            else:
                emit({'t': 'issue', 'msg': 'SR430 未连接，跳过'})

        if part in ('mono', 'all'):
            if self.sham_ok:
                # ★ 下面两行会**驱动电机**（狭缝 / 摆镜）→ 有声响应属正常
                self.set('ShamrockSetAutoSlitWidth', 0, 1, ctypes.c_float(STD_SLIT))
                time.sleep(0.5)
                self.set('ShamrockSetFlipperMirror', 0, 2, STD_FLIPPER)
                time.sleep(0.6)
                sw = ctypes.c_float(0); self.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
                fp = ctypes.c_int(-1)
                rc_fp = self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
                if rc_fp == SHAMROCK_OK:
                    self._note_flipper_state(fp.value)
                emit({'t': 'log', 'msg': '狭缝 → %.1f µm，摆镜 → %s'
                      % (sw.value, ('位置 %d' % fp.value) if rc_fp == SHAMROCK_OK
                         else '读取失败（rc=%s）' % self._rc_text(rc_fp))})
                if (rc_fp != SHAMROCK_OK or fp.value != STD_FLIPPER
                        or abs(sw.value - STD_SLIT) > 0.5):
                    emit({'t': 'issue', 'msg': '单色仪校验未通过，重插 USB 后重试'})
                else:
                    emit({'t': 'log', 'msg': '单色仪标准配置 ✅（波长/光栅未改动）'})
            else:
                emit({'t': 'issue', 'msg': '单色仪未连接，跳过'})

        log_to_file('已应用标准配置（%s）' % names[part])
        if part == 'sr430':
            emit({'t': 'log', 'msg': '注：本次未改动单色仪（狭缝/摆镜/波长/光栅均原样）'})
        emit({'t': 'log', 'msg': '注：高压保持不变'})
        self.send_status()

    def do_mono_state(self):
        """读单色仪当前状态（**只读**，不驱动任何电机）。

        为什么需要：`ShamrockSetGrating` 的返回码不可信，切完**必须回读**才知道真换没换。
        做成独立命令后，GUI / 验证脚本都能查。
        """
        if not self.sham_ok:
            emit({'t': 'issue', 'msg': '单色仪未连接'})
            return
        try:
            gr = ctypes.c_int(0); self.cif.ShamrockGetGrating(0, ctypes.byref(gr))
            wl = ctypes.c_float(0); self.cif.ShamrockGetWavelength(0, ctypes.byref(wl))
            fl = ctypes.c_int(0); self.cif.ShamrockGetFilter(0, ctypes.byref(fl))
            fp = ctypes.c_int(-1)
            rc_fp = self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
            sw = ctypes.c_float(0); self.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
            if rc_fp == SHAMROCK_OK:
                self._note_flipper_state(fp.value)
            emit({'t': 'mono', 'grating': gr.value, 'wl': wl.value, 'filter': fl.value,
                  'flipper': (fp.value if rc_fp == SHAMROCK_OK else None),
                  'slit': sw.value})
            emit({'t': 'log', 'msg': '单色仪状态：光栅 %d（%s）｜ %.1f nm ｜ 滤光片第 %d 位 ｜ '
                                     '入缝 %.1f µm ｜ 出口摆镜 %s'
                  % (gr.value, GRATING_LABEL.get(gr.value, '空位/未知'), wl.value,
                     fl.value, sw.value,
                     ('%d' % fp.value) if rc_fp == SHAMROCK_OK
                     else '读取失败（rc=%s）' % self._rc_text(rc_fp))})
        except Exception as e:                       # noqa: BLE001
            emit({'t': 'issue', 'msg': '读单色仪状态失败：%r' % e})

    def do_wl_state(self):
        """只读当前波长 —— 顶栏「当前 nm」的轮询源（★ 2026-10-24，T6）。

        与 `do_mono_state` 的分工（为什么不能复用那个）：
          · mono:state 是全字段同步，回报会刷「单色仪与光路」页的输入框、
            并发一条 log —— 用户正在波长框里打字时每 2.5 s 被冲掉一次，
            右栏日志也会被轮询刷爆；
          · 这个只回报一个数，`{'t':'wl','wl':x}`，GUI 只拿它更新顶栏。
        三条边界：
          · **未连接时静默**（轮询不能每 2.5 s 弹一条 issue）；
          · **任务中也可用**：只读 SDK、不驱动电机、不占 SR430 命令流
            （与 `do_accept` 那种要读 BWTH?/光栅的不同，那个才需要任务门禁）；
          · 读失败**照发 issue**（静默失败违反纪律，且那不是每次轮询都会遇到）。
        """
        if not self.sham_ok:
            return
        try:
            wl = ctypes.c_float(0)
            self.cif.ShamrockGetWavelength(0, ctypes.byref(wl))
            emit({'t': 'wl', 'wl': wl.value})
        except Exception as e:                       # noqa: BLE001
            emit({'t': 'issue', 'msg': '读波长失败：%r' % e})

    def _chain_idle(self):
        """PAUS + AUX1 0 解卡 → (是否空闲, 之前 MCSS, 之后 MCSS, *STB)。

        ★ 只用于诊断（链路自检），不进扫描热路径 —— 每点都 PAUS 会多 0.25 s。
        ★ 手册规定 CLRS / 参数修改只能在 CLEAR 态；MCS 忙碌时 read_once 的 CLRS
          不生效 ⇒ 必须先 PAUS，否则会把“忙”误判成“触发线断”。
        """
        def _is0(x):
            try:
                return float(str(x).strip()) == 0.0
            except (TypeError, ValueError):
                return False
        before = (self.qy('MCSS?') or '').strip()
        self.wr('PAUS')
        time.sleep(0.15)
        self.wr('AUX1 %g' % AUX1_REST)
        time.sleep(0.10)
        after = (self.qy('MCSS?') or '').strip()
        stb = (self.qy('*STB?') or '').strip()
        return _is0(after), before, after, stb

    @long_task
    def do_chain_check(self):
        """触发 / 计数链路自检 —— 回答"为什么一点计数都没有"。

        分层给结论，**顺序不能乱**（上层没通时下层的"0 计数"没有意义）：

          ① PMT 高压在不在工作点（没增益 ⇒ 计数必然 ≈ 0）
          ② 采集参数是否全部落在标准值（11 项，含 BCLK/BOFF/ACMD/BREC/RSCN）
          ③ AUX1 触发源能不能写进去、读得回来（**模式 A 下不适用**：AUX1 不参与触发）
          ④ 上膛后触发有没有被接受（`SCAN?` 是否增长）—— 连试 3 次、每次给足 2 倍窗口
          ⑤ 触发了却仍然 0 计数 ⇒ 问题在光路 / PMT 一侧

        只做若干次采集、**不改配置**、不动单色仪。

        ⚠️ 为什么 ③④ 必须与 ② 分开：**参数全对不代表触发到得了 SR430。**
        本机触发是"AUX1（后面板）─BNC 短线─► TRIGGER（前面板）"的回环，
        那根线掉了 / 松了 / 被三通并进别的源，表现就是"自检全绿、一点计数都没有"。
        2026-09-27 现场就是这么翻车的（见 `排查_计数全为0_触发链路.md`）。

        ★ 2026-10-23：**按触发方式分流**（fun 要求"不同模式要求不一样"）。
          模式 A（外部 TTL）下：
            · ③ AUX1 **不参与触发** ⇒ 不能写 ±5 V（会与外部 TTL 抢同一根线），
              只读当前值；
            · ④ 程序**不能**自己触发 ⇒ 只能上膛后等操作者给一次外部触发；
              等不到 = **未判定**（多半只是没人按触发），不是链路故障；
            · 排查建议指向**外部触发线 / TRSL 沿 / TRLV 电平**，
              而不是 AUX1→TRIGGER 那根 BNC 短线（那是模式 B 的事）。
        """
        if self._monitor_guard(u'做触发链路自检'):
            return
        emit({'t': 'log', 'msg': '=== 触发 / 计数链路自检（只读 + 若干次采集）==='})
        bad = 0
        trig_ok = False
        res = None
        # ★ 2026-10-23：触发方式决定这一整套自检怎么问。
        # ★ rc45（P0-01）：模式未知时不能默认成 B 来判读时序/查线建议。
        self._refresh_mode_if_idle()
        _tg = getattr(self, 'trig_mode', None)
        if _tg not in ('A', 'B'):
            emit({'t': 'issue', 'code': 'acq_mode_unknown',
                  'msg': u'★ 采集模式未确认（配置不可用：%s）→ 不做触发链路自检'
                         u'（判据不知道按 A 还是 B 口径）。请先确认「工作模式」'
                         % u'；'.join(getattr(self, 'mode_bad', None) or [u'未知'])})
            emit({'t': 'summary', 'ok': False, 'n': 1,
                  'why': u'采集模式未确认'})
            return
        _is_a = (_tg == 'A')

        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': '① SR430 未连接 —— 先打开「仪器连接」开关'})
            emit({'t': 'summary', 'ok': False, 'n': 1,
                  'why': u'SR430 未连接'})
            return

        # ---------- ⓪ 先解卡：MCS 必须在 CLEAR 态 ----------
        # 2026-10-23 现场：MCSS?=1（忙碌/扫描中）时 CLRS 不生效，④ 的 SCAN? 不增长、
        # ⑤ 却读到上一条记录的 79 cnts；旧自检把这误判成“BNC 短线断”。
        _idle, _mcss0, _mcss1, _stb = self._chain_idle()
        if _mcss0 not in ('', '0', '0.0'):
            emit({'t': 'log', 'msg': u'检测到 MCS 忙碌/扫描中（MCSS?=%s）'
                                     u'→ 已发 PAUS + AUX1 0 解卡' % _mcss0})
        if not _idle:
            emit({'t': 'issue',
                  'msg': u'解卡后 MCSS?=%s 仍忙碌 → 触发测试暂停。'
                         u'先跑 UNSTICK_SR430.bat 或给 SR430 断电重启，再重跑链路自检。'
                         % (_mcss1 or '?')})
            emit({'t': 'summary', 'ok': False, 'n': 1,
                  'why': u'MCS 忙碌/扫描中（解卡失败）'})
            return
        emit({'t': 'log', 'msg': u'MCS 空闲（MCSS?=0，*STB?=%s）'
                                 % (_stb or '?')})

        # ---------- ① PMT 高压（按增压方式取数）----------
        # ★ 2026-10-23（fun）：Local（面板电位器手动）下程序读不到高压，
        #   AUX2 与实际值无关 —— 只认人工登记值；未登记就是"未知"（hv_ok=None），
        #   不冒充"未加高压"，也不据此把 0 计数归因到光路。
        hv, _hsrc = self._hv_known()
        if _hsrc == 'local_unregistered':
            hv_ok = None
            emit({'t': 'log', 'msg': u'① PMT 高压：Local（面板手动）程序读不到，'
                                     u'且未登记实际高压 → 本项不判定'
                                     u'（先去「工作模式」页登记面板读数）'})
        elif _hsrc == 'remote_unreadable':
            hv_ok = None
            emit({'t': 'log', 'msg': u'① PMT 高压：AUX2? 读失败 → 未知'
                                     u'（"读不到"不等于"没高压"）'})
        else:
            # ★ 唯一判据 sp_optics.hv_workpoint_state（与界面同源）
            _st_hv = sp_optics.hv_workpoint_state(hv)[0]
            hv_ok = (_st_hv == 'ok')
            _sfx_hv = {'off': '⚠ 未加高压 → 先「升到 −1000 V」',
                       'low': '⚠ 未达工作点（<800 V）→ 先「升到 −1000 V」',
                       'ok': '✅ 工作点',
                       'off_point': '⚠ 偏离工作点（−1000 V ±120）→ 计数率与其他次不可比'}[_st_hv]
            _src_hv = u'（Local 人工登记，非在线读取）' if _hsrc == 'local_registered' \
                else u'（AUX2 在线）'
            emit({'t': 'log', 'msg': '%s PMT 高压 = %.0f V%s %s'
                                     % (u'①', hv, _src_hv, _sfx_hv)})
        # ★ 2026-10-23：高压不算"链路异常" —— 它是【控制】维度的独立测试项，
        #   在这里再计一次会让报告把同一件事报成两处异常。这里只作为
        #   计数结论的前提条件（没高压 ⇒ 0 计数没有意义）。

        # ---------- ② 采集参数 ----------
        std = [('OUTP?', '输出接口(必须 1 = GPIB)', 1),
               ('TRLV?', '触发电平', sp_std.TRIG_LEVEL_V),
               ('TRSL?', '触发沿(0 = 上升沿 / 1 = 下降沿)', sp_std.TRIG_SLOPE),
               ('DCLV?', '鉴别器阈值', STD_DCLV),
               ('DCSL?', '鉴别器沿', 1), ('BCLK?', 'Bin 时钟源(0 = 内部)', 0),
               ('BOFF?', '触发偏置', 0), ('ACMD?', '累加模式', 0),
               ('BREC?', '记录长度', 1), ('RSCN?', '每轮记录数', 1),
               ('BWTH?', 'Bin 宽度档(只读展示)', None)]
        for cmd, name, want in std:
            v = self.fv(cmd)
            if want is None or v is None:
                emit({'t': 'log', 'msg': '② %s = %s' % (name, v)})
                continue
            if abs(v - want) < 1e-6:
                emit({'t': 'log', 'msg': '② %s = %s ✅' % (name, v)})
            else:
                emit({'t': 'issue', 'msg': '② %s = %s（标准值 %s）→ 点「只恢复 SR430 标准值」'
                      % (name, v, want)})
                bad += 1

        # ---------- ③ AUX1 触发源：写 → 回读 ----------
        if _is_a:
            # ★ 2026-10-23：模式 A（外部 TTL）下**不能**动 AUX1 ——
            #   ① 本机 AUX1 是"后面板 ─BNC─► TRIGGER 前面板"的回环，写 ±5 V
            #      等于往触发线上塞自触发，会与外部 TTL 抢线、把外部触发顶掉；
            #   ② 外部模式下 AUX1 必须停在 0 V（见 SR430_触发机制与同步原理.md）。
            #   所以这里只**读**当前值（确认它在静止位），一个字都不写。
            _aux1 = self.fv('AUX1?')
            _aux_rest = (_aux1 is not None and abs(_aux1 - AUX1_REST) < 0.01)
            emit({'t': 'log', 'msg': '③ AUX1：模式 A（外部 TTL）下 AUX1「不参与触发」—— '
                                     '只读不写（写 ±5 V 会与外部 TTL 抢同一根线）'})
            emit({'t': 'log', 'msg': '   当前 AUX1 = %s V（应为 %g V 静止位）%s'
                  % (_aux1, AUX1_REST, '✅' if _aux_rest else '⚠ 不在静止位')})
            if not _aux_rest:
                emit({'t': 'log', 'msg': '   ⇒ 模式 A 下 AUX1 应停在 0 V；若在别的电平，'
                                         '它可能与外部 TTL 抢同一根线'})
        else:
            emit({'t': 'log', 'msg': '③ AUX1 触发源：逐个电平写进去再读回 '
                                     '（本机触发 = AUX1 电平跳变，不是外部脉冲源）'})
            aux_ok = True
            for lvl, what in ((AUX1_REST, '静止'), (AUX1_GATE_ON, '开门'), (AUX1_GATE_OFF, '关门')):
                self.wr('AUX1 %g' % lvl)
                time.sleep(0.12)
                rb = self.fv('AUX1?')
                ok_l = rb is not None and abs(rb - lvl) < 0.01
                aux_ok = aux_ok and ok_l
                emit({'t': 'log', 'msg': '   写 %+g V（%s）→ 读回 %s %s'
                      % (lvl, what, rb, '✅' if ok_l else '✗ 写不进去')})
            self.wr('AUX1 %g' % AUX1_REST)
            time.sleep(0.12)
            if aux_ok:
                emit({'t': 'log', 'msg': '   ⇒ AUX1 命令与寄存器正常；'
                                         '⚠ 但这「不能」证明后面板到前面板那根 BNC 短线通'})
            else:
                emit({'t': 'issue', 'msg': '   ⇒ AUX1 写了读不回：SR430 的 AUX1 输出或 GPIB 写有问题'})
                bad += 1

        # ★ 2026-10-23：③ 的 AUX1 ±5 V 跳变本身就可能触发一条记录/让 MCS 忙。
        #   ④ 之前再解一次，否则会把“③ 自己造成的忙”误判成线断。
        _idle2, _mcss2a, _mcss2b, _stb2 = self._chain_idle()
        if _mcss2a not in ('', '0', '0.0'):
            emit({'t': 'log', 'msg': u'AUX1 电平测试后 MCS 曾忙碌（MCSS?=%s）'
                                     u'→ 已复位' % _mcss2a})
        if not _idle2:
            emit({'t': 'issue',
                  'msg': u'AUX1 测试后 MCSS?=%s 仍忙碌 → 先解卡再测触发'
                         % (_mcss2b or '?')})
            emit({'t': 'summary', 'ok': False, 'n': bad + 1,
                  'why': u'MCS 忙碌（AUX1 测试后）'})
            return

        # ---------- ④ 上膛 → 触发 ----------
        # ★ 2026-10-23 现场二修：`SCAN?` = 「自上次 CLRS 起已累加条数」，
        #   而 read_once 第一步就是 CLRS（归零）。拿"进 read_once 前 vs 结束后"
        #   相减，上一次残留的 1 会和本次新采的 1 抵消 —— 触发明明成功
        #   （17:00 采到 79 cnts、17:02 采到 83 cnts），却报"触发没有到达"。
        #   改为先自己 CLRS 把基线打到 0（回读确认），再看结束后是否 ≥1。
        if _is_a:
            # 模式 A：程序**不能**自己触发 ⇒ 只能上膛后等操作者给一次外部触发。
            #   等不到 = **未判定**（多半只是没人按触发），不是链路故障 ——
            #   报成"触发没到达"会让人去查 AUX1 那根 BNC 短线（查错方向）。
            emit({'t': 'log', 'msg': '④ 上膛 → 等外部触发：%.0f s 内请给一次外部触发'
                                     '（放电同步信号 / 手按触发器）；本程序「不会」自发 '
                                     'AUX1 脉冲（会与外部 TTL 抢同一根线）'
                  % CHAIN_EXT_TRIG_WAIT_S})
            self.wr('CLRS')
            time.sleep(0.15)
            sc0 = self.fv('SCAN?')
            if sc0 is None or int(round(sc0)) != 0:
                emit({'t': 'issue',
                      'msg': u'   CLRS 后 SCAN? = %s（清不到 0）→ MCS 不在可采集态，'
                             u'先解卡再重跑' % sc0})
                bad += 1
            else:
                _t0 = time.time()
                res = self.read_once(
                    extra_wait=max(0.0, CHAIN_EXT_TRIG_WAIT_S - EXT_TRIG_WAIT_S),
                    a_timeout_issue=False)
                _dt = time.time() - _t0
                sc1 = self.fv('SCAN?')
                emit({'t': 'log', 'msg': '   SCAN? 清零后 0 → %s  耗时 %.1f s'
                      % (sc1, _dt)})
                if res is not None:
                    trig_ok = True
                    emit({'t': 'log', 'msg': '   ⇒ 外部触发已被接受 ✅'})
                else:
                    emit({'t': 'log', 'msg': '   ⇒ %.0f s 内没等到外部触发 —— 本项「未判定」'
                                             '（不是链路故障：可能只是没人触发）' % _dt})
                    emit({'t': 'log', 'msg': '     要查的话按这个顺序：① 外部 TTL 源是否已接到 '
                                             'TRIGGER 输入；② 触发沿（TRSL）与源一致吗'
                                             '（0 = 上升沿 / 1 = 下降沿，程序用 %d）；'
                                             '③ 触发电平（TRLV）与源一致吗（默认 %g V）；'
                                             '④ 外部源极性对不对；'
                                             '⑤ 手动给一次触发，看 SCAN? 是否增长'
                                             % (sp_std.TRIG_SLOPE, sp_std.TRIG_LEVEL_V)})
        else:
            emit({'t': 'log', 'msg': '④ 上膛 → 触发：连试 3 次，每次最多等 %.1f s'
                  % (self.rec_window + max(0.30, SCAN_WAIT_EXTRA_S) + 1.0)})
            for k in range(1, 4):
                if k > 1:
                    # 上一次尝试可能把 MCS 留在忙态；忙态下 CLRS/SSCN 不生效
                    _ik, _mk0, _mk1, _ = self._chain_idle()
                    if not _ik:
                        emit({'t': 'issue',
                              'msg': u'   第 %d 次尝试前解卡失败（MCSS?=%s）→ 不再重试'
                                 % (k, _mk1 or '?')})
                        break
                self.wr('CLRS')
                time.sleep(0.15)
                sc0 = self.fv('SCAN?')
                if sc0 is None or int(round(sc0)) != 0:
                    emit({'t': 'issue',
                          'msg': u'   第 %d 次：CLRS 后 SCAN? = %s（清不到 0）→ '
                                 u'MCS 不在可采集态，先解卡再重跑' % (k, sc0)})
                    bad += 1
                    break
                t0 = time.time()
                res = self.read_once(extra_wait=1.0)
                dt = time.time() - t0
                sc1 = self.fv('SCAN?')
                inc = int(sc1 or 0) - 0
                emit({'t': 'log', 'msg': '   第 %d 次：SCAN? 清零后 0 → %s（%+d）  耗时 %.1f s'
                      % (k, sc1, inc, dt)})
                if inc > 0:
                    trig_ok = True
                    break
            if trig_ok:
                emit({'t': 'log', 'msg': '   ⇒ 触发已被接受 ✅'})
            else:
                emit({'t': 'issue',
                      'msg': '   ⇒ 触发「没有到达 SR430」（3 次 SCAN? 都没增长）。按顺序查：'
                             '① AUX1（后面板）→ TRIGGER（前面板）那根 BNC 短线是否在位、插到底；'
                             '② TRIGGER 上是否「只接这一个源」（T 形三通 / 并接了放电电源触发线'
                             '会把电平顶歪）；③ 换一根短线或换一个 BNC 口再试'})
                bad += 1
        _mcss_end = (self.qy('MCSS?') or '?').strip()
        if _mcss_end not in ('', '0', '0.0'):
            # 记录刚收尾时 MCSS? 可能还停在 1；先自愈一次再判，
            # 别把可恢复的瞬态报成"触发结果不可信"
            self.wr('PAUS')
            time.sleep(0.15)
            _mcss_end2 = (self.qy('MCSS?') or '?').strip()
            emit({'t': 'log', 'msg': u'④ 结束后 MCSS?=%s → 已发 PAUS 复位，回读 %s'
                  % (_mcss_end, _mcss_end2)})
            _mcss_end = _mcss_end2
        _errs_raw = (self.qy('ERRS?') or '?').strip()
        _bits, _unexp = decode_errs(_errs_raw)
        _st_txt = (u'   状态位：MCSS? = %s（0=空闲）｜ ERRS? = %s'
                   % (_mcss_end, _errs_raw))
        if _bits:
            _st_txt += u'（置位：%s）' % u'、'.join(_bits)
        emit({'t': 'log', 'msg': _st_txt})
        if _mcss_end not in ('', '0', '0.0'):
            emit({'t': 'issue',
                  'msg': u'④ 结束后 MCS 仍忙碌（MCSS?=%s）→ 本次触发结果不可信；'
                         u'先 UNSTICK_SR430.bat 解卡再重跑' % _mcss_end})
            bad += 1
        if _unexp:
            emit({'t': 'issue',
                  'msg': u'ERRS? 含非 Rate Error 位：%s —— 先查 SR430 错误状态，'
                         u'再怀疑触发线' % u'、'.join(_unexp)})
            bad += 1
        elif u'Rate Error(触发过快)' in _bits:
            emit({'t': 'log',
                  'msg': u'ERRS bit6 = Rate Error：触发在上一记录未采完时到达；'
                         u'AUX 软触发下可预期，不算链路故障'})

        # ---------- ⑤ 计数 ----------
        if res is not None:
            cps, tot = res
            if tot > 0 and not trig_ok:
                # 现实中不该出现：没有触发 ⇒ 一次 CLRS 后内存里应该是 0。
                # 出现说明读到的可能是上一轮残留（判据/清零有问题），**不能当结论用**。
                emit({'t': 'issue',
                      'msg': '⑤ 自相矛盾：SCAN? 没增长却读到 %d cnts'
                             '（MCSS?=%s，ERRS?=%s）—— 大概率是上一轮残留数据/'
                             'MCS 忙碌状态下的旧记录，先解卡再重跑；别据此下结论'
                             % (tot, _mcss_end, _errs_raw)})
                bad += 1
            elif tot > 0:
                emit({'t': 'log', 'msg': '⑤ 计到 %d cnts（%.1f cps）✅ —— 计数链路通'
                      % (tot, cps)})
            elif trig_ok and hv_ok is None:
                emit({'t': 'log', 'msg': '⑤ 本次 0 计数「不作为结论」 —— 高压状态未知'
                                         '（Local 未登记 / AUX2 读失败），先确认高压'})
            elif trig_ok and not hv_ok:
                emit({'t': 'log', 'msg': '⑤ 本次 0 计数「不作为结论」 —— 高压不在工作点'
                                         '（先升到 −1000 V，或更正人工登记值）'})
            elif trig_ok:
                emit({'t': 'issue',
                      'msg': '⑤ 触发正常但一个计数都没有 ⇒ 问题在光路 / 探头一侧：'
                             '① PMT 高压是否真加到管子上（这里读的只是 SR430 的 AUX2 设定值）'
                             '② 出口摆镜是否在位置 1 ③ 入缝 / 出口缝是否被关到底 '
                             '④ 有无光（开关一次光源看计数动不动）⑤ PMT 信号线是否插在 SIGNAL INPUT'})
                bad += 1
            else:
                emit({'t': 'log', 'msg': '⑤ 本次 0 计数「不作为结论」 —— '
                                         '触发都没到，先把 ④ 解决'})
        elif _is_a:
            # ★ 2026-10-23：模式 A 下没等到外部触发 ⇒ 计数无从谈起，
            #   判**未判定**（不是异常、也不是"通过"）。
            # ★ 2026-11-11（S2/U3）：未判定 ≠ 链路正常，文案必须说明白，
            #   否则会被读成"链路已经验通"（与正式采集判失败的口径混淆）。
            emit({'t': 'log', 'msg': '⑤ 本次未判定 —— 没等到外部触发，本就没有计数可读；'
                                     '未判定 ≠ 链路正常'})

        # ---- 结论：三态（True 通过 / False 异常 / None 未判定）----
        # ★ 2026-10-23：模式 A 等不到外部触发 = **未判定**（多半只是没人触发），
        #   不是链路故障。报成异常会让人去查 AUX1 那根 BNC 短线（查错方向）；
        #   报成"通过"是假的。所以 summary 的 ok 允许为 None。
        if bad:
            _ok = False
            _why = u'触发未被接受' if not trig_ok else u'有异常'
        elif _is_a and not trig_ok:
            _ok = None
            _why = u'未判定：外部触发未到达（程序不能自发触发 —— 请给一次外部触发后重跑；未判定不代表链路正常）'
        elif hv_ok is None:
            _ok = True
            _why = u'链路通；高压未知（计数无法判定）'
        elif not hv_ok:
            _ok = True
            _why = u'链路通；高压不在工作点（计数无意义，见【控制】高压）'
        else:
            _ok = True
            _why = u'全通'
        emit({'t': 'summary', 'ok': _ok, 'n': bad, 'why': _why})
        if _ok is None:
            _concl = u'未判定（%s）' % _why
        elif bad == 0 and hv_ok is True:
            _concl = u'全通 ✅'
        elif bad == 0 and hv_ok is None:
            _concl = u'链路通（高压未知，计数无法判定）'
        elif bad == 0:
            _concl = u'链路通（高压不在工作点，计数无意义）'
        else:
            _concl = u'有 %d 项异常（见上）' % bad
        emit({'t': 'log', 'msg': '链路自检结论：%s' % _concl})
        if not trig_ok and not _is_a:
            emit({'t': 'log', 'msg': '提示：要确认 AUX1 口本身有没有输出，跑「AUX1 电平测试」'
                                     '（RUN_GRATING_FILTER_CHECK.bat 菜单 4），'
                                     '用万用表量后面板 AUX1（黑笔接外壳、红笔接芯线）'})

    @long_task
    def do_aux1_test(self, secs=40.0, hold=3.0):
        """AUX1（后面板）电平测试：输出 ±5 V 慢方波，便于用万用表 / 示波器量。

        `secs` 总时长（默认 40 秒）；`hold` 每个电平保持多久（默认 3 秒 ——
        数字万用表采样/自动量程要时间，1 秒一翻跟不上读数）。

        用途：把"没触发"拆成三种可区分的原因 ——

        | 现象 | 结论 |
        |---|---|
        | AUX1 口量不到 ±5 V 跳变 | SR430 的 AUX1 输出坏了（或 GPIB 写没生效） |
        | AUX1 口有跳变，TRIGGER 那端没有 | 那根 BNC 短线断 / 没插到位 |
        | 两端都有跳变却仍不采集 | SR430 触发输入级有问题 |

        结束时**一定**回静止值 0 V —— 外部模式下 AUX1 必须留 0 V（见
        `SR430_触发机制与同步原理.md` §八 连线速查）。
        """
        if self._monitor_guard(u'做 AUX1 电平测试'):
            return
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接 —— 先打开「仪器连接」开关'})
            return
        # ★ rc58：时长/保持时间都必须有限且有上限 —— 以前 aux1test:1e9
        #   会把唯一命令线程占死且循环不检查中止。
        try:
            secs = float(secs)
            hold = float(hold)
        except (TypeError, ValueError):
            secs, hold = 40.0, 3.0
        if not (math.isfinite(secs) and math.isfinite(hold)):
            emit({'t': 'issue', 'msg': 'AUX1 测试时长必须是有限数值'})
            return
        secs = max(2.0, min(secs, 600.0))
        hold = max(0.2, min(hold, 5.0))
        seq0, term0 = self.abort_seq, self.terminate_seq
        n = max(2, int(secs / (hold + 0.2)))
        emit({'t': 'issue', 'msg': '=== AUX1 电平测试：把万用表打到 DC 20 V 档，'
                                   '黑笔接 BNC 外壳、红笔接芯线，量 SR430 「后面板 AUX1」 ==='})
        emit({'t': 'log', 'msg': '接下来约 %g 秒，AUX1 每 %g 秒翻一次（+5 V ↔ −5 V），'
                                 '每个电平保持 %g 秒让你从容读数'
              % (n * (hold + 0.15), hold + 0.15, hold)})
        try:
            for k in range(n):
                if self.stop_requested(seq0, term0):
                    emit({'t': 'log', 'msg': 'AUX1 测试收到中止/终止 → 提前结束'})
                    break
                lvl = AUX1_GATE_ON if k % 2 == 0 else AUX1_GATE_OFF
                self.wr('AUX1 %g' % lvl)
                time.sleep(0.15)
                rb = self.fv('AUX1?')
                emit({'t': 'log', 'msg': '  %2d/%d：AUX1 = %+g V（读回 %s）—— 现在表针应停在 %+g V'
                      % (k + 1, n, lvl, rb, lvl)})
                time.sleep(hold)
        finally:
            self.wr('AUX1 %g' % AUX1_REST)
            time.sleep(0.15)
        emit({'t': 'log', 'msg': 'AUX1 已回静止值 %g V ✅' % AUX1_REST})
        emit({'t': 'log', 'msg': '判读：表针跟着 ±5 V 跳 → AUX1 输出正常，问题在那根短线或 '
                                 'TRIGGER 接口；表针不动 → AUX1 输出坏'})
    @long_task
    def do_discscan(self, start=-0.002, stop=-0.050, step=0.002,
                    nrec=3, hv_manual=None, retry=None, retry_gap=None):
        """鉴别器阈值扫描（rc61）：逐点改 DCLV、采计数，结束后恢复原 DCLV。

        目的：找“计数率随阈值变化平缓”的平台段，选一个既压暗计数、
        又不明显损失信号的 DCLV。**不自动改设置**，只出 CSV 与建议。
        """
        seq0 = self.abort_seq
        term0 = self.terminate_seq
        try:
            start, stop, step = float(start), float(stop), abs(float(step))
            nrec = int(nrec)
            self._hv_manual_set(hv_manual)
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': '阈值扫描参数不是数字'})
            return
        if not all(math.isfinite(x) for x in (start, stop, step, self.hv_manual)):
            emit({'t': 'issue', 'msg': '阈值扫描参数必须是有限数值'})
            return
        # ★ rc75：本点读数重试（与波长扫描同一套；默认行为不变）
        try:
            _retry = (SCAN_READ_RETRY if retry is None
                      else max(0, min(int(retry), 5)))
            _retry_gap = (SCAN_READ_RETRY_GAP_S if retry_gap is None
                          else max(0.0, min(float(retry_gap), 5.0)))
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': '阈值扫描重试参数不是数字（retry/retry_gap）'})
            return
        _lo, _hi = None, None
        for _p in sp_optics.SR430_PARAMS:
            if _p[0] == 'DCLV':
                _lo, _hi = _p[3], _p[4]
                break
        if _lo is None:
            emit({'t': 'issue', 'msg': 'SR430 参数表缺少 DCLV，无法扫描'})
            return
        if not (_lo <= start <= _hi and _lo <= stop <= _hi):
            emit({'t': 'issue', 'msg': 'DCLV 起止必须在 %.3f~%.3f V 内' % (_lo, _hi)})
            return
        _res = sp_optics.SR430_STEPS.get('DCLV', 0.0002)
        if step < _res:
            emit({'t': 'issue', 'msg': '步进不能小于 %.4f V（DCLV 分辨率）'
                                       % _res})
            return
        for _name, _val in (('起始', start), ('终止', stop), ('步进', step)):
            _k = _val / _res
            if abs(_k - round(_k)) > 1e-6:
                emit({'t': 'issue',
                      'msg': '%s %.4f V 不是 DCLV 分辨率 %.4f V 的整数倍'
                             % (_name, _val, _res)})
                return
        if abs(stop - start) < step * 0.5:
            emit({'t': 'issue', 'msg': '起止至少相差一个步进（至少 2 个点）'})
            return
        if nrec < 1 or nrec > MAX_NREC:
            emit({'t': 'issue', 'msg': 'nrec 超出允许范围 1~%d' % MAX_NREC})
            return
        _sign = 1.0 if stop >= start else -1.0
        n_pts = int(abs(stop - start) / step + 1e-9) + 1
        if n_pts < 2 or n_pts > 200:
            emit({'t': 'issue', 'msg': '扫描点数 %d 超出允许范围 2~200' % n_pts})
            return
        if self._monitor_busy():
            emit({'t': 'issue', 'msg': '光路监测正在运行 → 先停监测再做阈值扫描'})
            return
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接'})
            return
        if not self._task_mode_begin(u'鉴别器阈值扫描'):
            return
        try:
            _orig = float(self.qy('DCLV?'))
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': '读不到当前 DCLV，无法保证扫描后恢复 → 已取消'})
            return
        if not math.isfinite(_orig):
            emit({'t': 'issue', 'msg': '当前 DCLV 不是有限值 → 已取消'})
            return
        _hv, _ = self._hv_known()
        if _hv is None or abs(_hv) < 20:
            emit({'t': 'issue', 'msg': '当前高压未知/未加：阈值扫描的计数率可能只是暗噪声，'
                                       '结果仅作相对比较'})
        os.makedirs(SNAP_DIR, exist_ok=True)
        _path = unique_path(os.path.join(
            SNAP_DIR, sp_paths.discscan_name(start, stop, step, nrec=nrec,
                                             st=_stamp()) + '.csv'))
        rows = []
        sat_pts = []
        aborted = terminated = False
        failed_run = 0
        fail_pts = 0
        _t0 = time.time()
        self.task_name = u'鉴别器阈值扫描'
        emit({'t': 'log', 'msg': '鉴别器阈值扫描：DCLV %.4f → %.4f V，步进 %.4f，'
                                 '每点 %d 条（结束后恢复原值 %.4f）'
                                 % (start, stop, step, nrec, _orig)})
        try:
            with open(_path, 'w', encoding='utf-8') as f:
                f.write('# %s\n' % self._meta_line(u'鉴别器阈值扫描'))
                f.write('# DCLV_scan start=%.4f stop=%.4f step=%.4f nrec=%d '
                        'original=%.4f（DCLV 逐点变化）\n'
                        % (start, stop, step, nrec, _orig))
                f.write('dclv_v,cps,total_counts,records,elapsed_s\n')
                f.flush()
                for i in range(n_pts):
                    if self.terminated(term0):
                        terminated = True
                        emit({'t': 'log', 'msg': '收到「终止」→ 阈值扫描立即停止'})
                        break
                    if self.aborted(seq0):
                        aborted = True
                        emit({'t': 'log', 'msg': '收到中止 → 阈值扫描停止'})
                        break
                    v = start + _sign * step * i
                    if ((_sign > 0 and v > stop + 1e-9)
                            or (_sign < 0 and v < stop - 1e-9)):
                        break
                    self.wr('DCLV %.4f' % v)
                    time.sleep(0.25)
                    try:
                        _back = float(self.qy('DCLV?'))
                    except (TypeError, ValueError):
                        _back = None
                    if _back is None or abs(_back - v) > 0.0006:
                        emit({'t': 'issue',
                              'msg': 'DCLV 写入 %.4f 后读回 %r 不一致 → 停止扫描'
                                     % (v, _back)})
                        aborted = True
                        break
                    # ★ rc75：本点重试（默认 2 次）—— 单个阈值点偶发丢失
                    #   不再把整条阈值曲线打出一个空洞。
                    got = self._read_point_resilient(
                        v, nrec, term0, retry=_retry, retry_gap=_retry_gap,
                        where=u'DCLV %.4f V' % v,
                        # ★ 2026-11-03：阈值扫描**不判空缓冲** —— 曲线低端读到 0 计数
                        #   正是想看的物理结果，不能当采集失败重试/剔除。
                        exp_counts=0.0)
                    if got[0] is None:
                        # ★ rc69：终止优先，不把当前点算成"读数失败"
                        if self.terminated(term0):
                            terminated = True
                            emit({'t': 'log',
                                  'msg': '收到「终止」请求 → 当前阈值点作废不落盘'})
                            break
                        failed_run += 1
                        fail_pts += 1
                        emit({'t': 'log', 'msg': '  DCLV %.4f V 读数失败（连续 %d）'
                                                 % (v, failed_run)})
                        if failed_run >= 3:
                            emit({'t': 'issue',
                                  'msg': '连续 3 个阈值点读不到计数 → 停止扫描'})
                            aborted = True
                            break
                        continue
                    failed_run = 0
                    counts, n_got, _sat_x, _rt_x, _st_x = got
                    total = sum(counts)
                    span = n_got * self.rec_window
                    cps = (total / span) if span > 0 else 0.0
                    el = time.time() - _t0
                    # ★ 2026-10-28：饱和判定（与波长扫描同口径）
                    _sr = sat_reason(None, cps, n_got)
                    if _sr:
                        sat_pts.append((v, cps))
                        emit({'t': 'issue',
                              'msg': u'★ DCLV %.4f V 饱和：%s → 该点数值不可信'
                                     % (v, _sr)})
                    rows.append([round(v, 6), round(cps, 2), total, n_got])
                    f.write('%.4f,%.2f,%d,%d,%.2f\n' % (v, cps, total, n_got, el))
                    f.flush()
                    emit({'t': 'progress', 'what': 'discscan',
                          'done': i + 1, 'total': n_pts,
                          'text': 'DCLV %.4f V  %.0f cps' % (v, cps)})
                    if self.terminated(term0):
                        terminated = True
                        break
                if sat_pts:
                    f.write('# saturated=%d dclv=%s\n'
                            % (len(sat_pts),
                               ','.join('%.4f' % x[0] for x in sat_pts)))
        finally:
            # 无论成功/失败/中止，都要把仪器恢复到扫描前的 DCLV
            try:
                self.wr('DCLV %.4f' % _orig)
                time.sleep(0.20)
                _rb = self.qy('DCLV?')
                _okr = False
                try:
                    _okr = abs(float(_rb) - _orig) <= 0.0006
                except (TypeError, ValueError):
                    pass
                if _okr:
                    emit({'t': 'log', 'msg': '已恢复扫描前 DCLV = %.4f V（读回 %s）'
                                             % (_orig, _rb)})
                else:
                    emit({'t': 'issue', 'msg': '★ DCLV 恢复可能失败：写入 %.4f，读回 %r'
                                               ' —— 请手动核对 SR430 面板'
                                               % (_orig, _rb)})
            except Exception as e:                    # noqa: BLE001
                emit({'t': 'issue', 'msg': '恢复 DCLV 时异常：%r（请手动核对）' % (e,)})
            self.task_name = ''
        # ★ rc68：阈值扫描的落盘名也走命名规范（参数段可解析），
        #   没跑完的照 scan/tscan 的口径在戳前标状态段 —— 数据保留、原因可见。
        # ★ 2026-11-12（fun 定口径）：**终止 = 数据作废，不保留落盘** ——
        #   与 scan/tscan 同一规则：终止分支直接删文件（不再标 `_terminated`）。
        _state = _discscan_state(terminated, aborted, len(rows), fail_pts, n_pts)
        if terminated and os.path.exists(_path):
            _gone_d = _discard_data_files(_path)
            emit({'t': 'issue',
                  'msg': '已终止：本次阈值扫描数据「作废、不保留落盘」—— '
                         '已删除 %d 个文件，已采的 %d 个阈值点一并作废。\n'
                         '   想留下已采点请用「中止」。' % (len(_gone_d), len(rows))})
            log_to_file('鉴别器阈值扫描被终止：%d 点作废，已删除 %d 个文件'
                        % (len(rows), len(_gone_d)))
            _path = None
        elif _state and os.path.exists(_path):
            _was = os.path.basename(_path)
            _path, _ = _rename_with_state(_path, None, _state)
            if os.path.basename(_path) != _was:
                emit({'t': 'log', 'msg': u'文件名标注 _%s（未完整跑完，数据已保留）'
                                         % _state})
        emit({'t': 'discscan_done', 'file': _path, 'rows': rows,
              'start': start, 'stop': stop, 'step': step, 'nrec': nrec,
              'original': _orig, 'aborted': aborted, 'terminated': terminated,
              'state': _state,
              'discarded': _path is None,
              'discarded_points': (0 if _path else len(rows)),
              'ok': bool(rows) and not terminated})
    @result_contract('hv')
    def do_hv(self, volts, ramp_v_s=0.0):
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接'})
            business_summary(False, 'hv_not_connected', data_valid=False)
            return
        # ★ 2026-10-20：增压方式 = Local 时 AUX2 **不控制** PMT 高压，
        #   写它只是留下一个与真实高压无关的残留值 —— 那正是"数据头 HV 不可信"的来源
        #   （拿它做基线核对就是两个假数相比）。GUI 已把按钮置灰挡住界面路径；
        #   脚本直连这条同样要挡，否则日志还会回一句"高压约 −1000 V"，
        #   是彻头彻尾的假承诺。
        # ⚠ **只拦升压，归零永远放行**：归零是安全动作（daemon 看门狗"无客户端
        #   自动归零"走的就是 hv:0），任何模式下都不该被拦下来。
        # ★ rc58：NaN/Inf 必须拒绝 —— `abs(nan) > 1e-9` 与 `> 上限` 都是 False，
        #   曾一路写到 GPIB。2026-12-10 起这条判定由 sp_hv.hv_guard 统一实现。
        # ★ 2026-12-14（第二轮审查 4.1）：模式判定改走 _hv_mode_strict() ——
        #   读不到/配置有问题时返回 'unknown'，由 hv_guard 拒绝非零写入，
        #   不再回退 'remote'（那等于"不确定就允许加压"，fail-open）。
        _hv_mode = self._hv_mode_strict()
        # ★ 2026-12-10：判定收口到 sp_hv.hv_guard —— 与控制台/aux2/斜坡同一实现。
        #   之前这里是自带的 isfinite + Local + 上限三道，控制台另有一份缺三道的，
        #   "同一规则两份、只差在走哪条路径、都不报错"，正是铁律 12 禁止的形态。
        _ok, aux2, _why = hv_guard(volts, _hv_mode)
        if not _ok:
            emit({'t': 'issue', 'msg': _why})
            # ★ P0-03：安全守卫拒绝是明确的**业务失败**，不能只发告警后静默 return。
            business_summary(False, 'hv_guard_rejected', data_valid=False)
            return
        if _hv_mode == 'local':
            # ★ rc45（P1-05）：Local 下 AUX2 **不控制** PMT 高压 ⇒ 不能说"归零已执行"，
            #   更不能说"高压约 … V"。这里只陈述"AUX2 写入已执行"。
            emit({'t': 'log', 'msg': u'增压方式 = Local：AUX2 写入已执行（该通道不控制'
                                     u'真实高压，真实高压请以面板为准）'})
        # ★ 2026-10-07：上限校验（HV 由 AUX2 反推；写错一格会烧 R928 的 1250 V 上限）
        v = abs(float(volts or 0))
        try:
            _ramp = float(ramp_v_s or 0.0)
        except (TypeError, ValueError):
            _ramp = 0.0
        if not math.isfinite(_ramp) or _ramp <= 0:
            _ramp = 0.0
        wrote = True
        if _ramp > 0 and v >= 0.5:
            # ★ rc62：慢升/慢降。目标为 0 时仍走下面的立即归零 ——
            #   归零是安全动作，不能被斜坡拖慢。
            try:
                _cur2 = float(self.qy('AUX2?'))
            except (TypeError, ValueError):
                emit({'t': 'issue',
                      'msg': '读不到当前 AUX2，无法计算斜坡起点 → 本次未改高压'})
                business_summary(False, 'hv_ramp_no_aux2', data_valid=False)
                return
            # ★ 2026-12-10：起点也要过守卫。回读若已是超限值（或 NaN/Inf），
            #   据此算出的每一段中间值都会超限 —— 而"下降"请求看起来完全合法，
            #   这正是审查 P0-02 指出的路径。起点不合格时不走慢降，交人工处置。
            _cok, _caux2, _cwhy = hv_guard(_cur2, 'remote', is_aux2=True)
            if not _cok:
                emit({'t': 'issue',
                      'msg': '斜坡起点不合格（AUX2 回读 %r）：%s\n'
                             '   → 本次不走慢降，请人工确认面板高压并按安全流程降为零'
                             % (_cur2, _cwhy)})
                business_summary(False, 'hv_ramp_start_invalid', data_valid=False)
                return
            _cur_mag = abs(_cur2) * HV_SCALE
            _steps, _rate = hv_ramp_plan(_cur_mag, v, _ramp)
            emit({'t': 'log',
                  'msg': '高压慢%s：%.0f → %.0f V，约 %.1f s（%d 段，%.0f V/s）'
                         % ('升' if v > _cur_mag else '降', _cur_mag, v,
                            len(_steps) * HV_RAMP_STEP_S, len(_steps), _rate)})
            for _m in _steps:
                # ★ 2026-12-10：每一段实际下发的值都过同一个守卫，
                #   不只是校验终点（审查 P0-02）。
                _mok, _maux2, _mwhy = hv_guard(_m, 'remote')
                if not _mok:
                    wrote = False
                    emit({'t': 'issue',
                          'msg': '★ 斜坡中间值 %.0f V 未过守卫（%s）→ 已停止，'
                                 '请人工确认当前高压' % (_m, _mwhy)})
                    break
                with self.io_lock:
                    _ok = self.wr('AUX2 %.3f' % _maux2)
                if not _ok:
                    wrote = False
                    emit({'t': 'issue',
                          'msg': '★ 斜坡中途写入 AUX2 失败（目标 %.0f V）—— 已停止，'
                                 '请人工确认当前高压' % _m})
                    break
                time.sleep(HV_RAMP_STEP_S)
            time.sleep(0.3)
        else:
            with self.io_lock:
                wrote = self.wr('AUX2 %.3f' % aux2)
                time.sleep(1.5)
        with self.io_lock:
            back = self.qy('AUX2?')
        # ★ 2026-10-24（P0）：写成功 ≠ 高压到位。GPIB 写返回码和回读值缺一不可 ——
        #   以前两者都没查，写失败时仍打「已设 … 高压约 −1000 V」并落操作日志，
        #   操作员据此以为已加/已断高压。口径与 do_aux2 完全一致。
        try:
            _rb = float(back)
        except (TypeError, ValueError):
            _rb = None
        if wrote and _rb is not None and abs(_rb - aux2) <= 0.05:
            if _hv_mode == 'local':
                # ★ rc45（P1-05）：Local 只确认 AUX2 的电压，**不宣称** PMT 高压已设。
                emit({'t': 'log', 'msg': u'AUX2 已设为 %.3f（读回 %s）✅ —— '
                                       u'增压方式=Local，该通道不控制 PMT 真实高压；'
                                       u'实际高压请以面板表头为准'
                                     % (aux2, back)})
                log_to_file('AUX2 设定 → %.3f（Local：真实高压以面板为准）' % aux2)
            else:
                emit({'t': 'log', 'msg': '已设 AUX2 %.3f → 高压约 %.0f V（读回 %s）✅'
                                       % (aux2, -v, back)})
                log_to_file('高压设定 → %.0f V' % -v)
            business_summary(True, 'hv_set', data_valid=None,
                             artifacts={'aux2': round(aux2, 3),
                                        'target_v': -v,
                                        'pmt_hv_state': ('remote-set' if _hv_mode == 'remote'
                                                         else 'aux2-set-local-unknown')})
        else:
            emit({'t': 'issue',
                  'msg': '★ 高压写入未确认：写%s，回读 %r —— 高压可能没有变化，'
                         '请人工确认面板高压表！（本次不记入操作日志）'
                         % ('成功' if wrote else '失败', back)})
            business_summary(False, 'hv_write_unconfirmed', data_valid=False)
        self.send_status()

    # ---------- SR430 配置读写 ----------
    def do_sr430_read(self):
        """读取全部可配置参数的当前值（含 AUX1/AUX2 与状态位）"""
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接，读不到配置'})
            return
        vals = {}
        with self.io_lock:
            for key, _cn, _t, _lo, _hi, _note in SR430_PARAMS:
                vals[key] = self.qy(key + '?')
            vals['AUX1'] = self.qy('AUX1?')
            vals['AUX2'] = self.qy('AUX2?')
            vals['ESR'] = self.qy('*ESR?')
            vals['STB'] = self.qy('*STB?')
            vals['MCSS'] = self.qy('MCSS?')
            # 仪器"面板状态"字段：原程序从来没读过，但和面板显示直接对应
            #   SCAN? = 已累加记录条数（0 = 已清/未采）· LOCL? = 0 本地 / 1 远程 / 2 本地锁定
            #   ERRS? = 错误状态字节 · CURW? = 光标所在 bin 号（面板 "Y = .. cnts" 看的就是这个 bin）
            for k in ('SCAN', 'LOCL', 'ERRS', 'CURW'):
                vals[k] = self.qy(k + '?')
            # ★ rc63：前面板显示/本地偏好（只读；不写 HSCL/VSCL/CURM 这类
            #   语义未确认的寄存器；GRID/CURS/KCLK/ALRM 的同步走专用命令）
            for k in ('HSCL', 'VSCL', 'CURS', 'CURM', 'GRID', 'KCLK', 'ALRM'):
                vals[k] = self.qy(k + '?')
        # 光标那根柱子的计数 —— 直接对上 SR430 面板显示的 "Y = .. cnts"
        cursor_cnts = None
        try:
            cw = int(float(vals.get('CURW') or ''))
            if self.last_bins and 1 <= cw <= len(self.last_bins):
                cursor_cnts = self.last_bins[cw - 1]
        except (TypeError, ValueError):
            pass
        # ★ 2026-10-23（fun）：这里报的"高压"同样按增压方式取数 ——
        #   Local 下 AUX2 只是残留值，不能当实际高压显示/推送。
        try:
            _a2s = (vals.get('AUX2') or '').strip()
            a2 = float(_a2s) if _a2s else None
        except (TypeError, ValueError):
            a2 = None
        try:
            _t, _h = self._mode_now()
        except Exception:                            # noqa: BLE001
            _h = sp_optics.HV_DEFAULT
        _reg = None
        if _h == 'local':
            try:
                _reg = sp_optics.get_hv_manual()
            except Exception:                        # noqa: BLE001
                _reg = None
        _hv_eff, _hsrc = sp_optics.hv_effective(_h, a2, _reg)
        emit({'t': 'sr430cfg', 'vals': vals, 'hv': _hv_eff,
              'hv_src': _hsrc, 'hv_mode': _h,
              'aux2_max': AUX2_MAX_V, 'hv_scale': HV_SCALE,
              'cursor_cnts': cursor_cnts,
              'peak_bin': self.last_peak_bin, 'peak_bin_idx': self.last_peak_idx})

    @result_contract('auxstat')
    def do_aux_stat(self):
        """AUX 只读诊断：读 AUX1/AUX2 + 采集状态，**不写任何电平**。

        与 do_sr430_read 分开：这里只发 5 条查询，诊断画面刷新快，
        也不会因为某个参数读取失败而整轮拿不到 AUX 值。

        ★ rc66（修②）：这条命令必须能在**长任务进行中**给出答复。
          原来它排在 daemon 的命令队列队尾 ⇒ 扫描几十分钟里问它，
          答复要等到任务结束 ⇒ 界面上的"快照可能滞后"标记永远不亮，
          看起来一切正常，其实显示的是几十分钟前的旧值。
          现在：io_lock 最多等 AUX_STAT_WAIT_S；抢不到就用上一次的缓存值
          并把 busy 置 True（= 快照可能滞后），照样立刻答复。
        """
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接，读不到 AUX 状态'})
            business_summary(False, 'auxstat_not_connected', data_valid=False)
            return
        vals = {}
        busy = bool(getattr(self, 'task_running', False))
        got_lock = (self.io_lock.acquire(blocking=False)
                    or self.io_lock.acquire(True, AUX_STAT_WAIT_S))
        try:
            if got_lock:
                for k in ('AUX1', 'AUX2', 'MCSS', 'SCAN', 'LOCL'):
                    vals[k] = self.qy(k + '?')
                self._aux_cache = dict(vals)
            else:
                # 仪器正被长任务占着（多半正在采集那一段）⇒ 用上一次读到的值，
                # 并明确告诉界面"这是旧快照"。
                vals = dict(getattr(self, '_aux_cache', None) or {})
                busy = True
        finally:
            if got_lock:
                self.io_lock.release()
        try:
            _t, _h = self._mode_now()
        except Exception:                            # noqa: BLE001
            _t, _h = sp_optics.TRIG_DEFAULT, sp_optics.HV_DEFAULT
        _reg = None
        if _h == 'local':
            try:
                _reg = sp_optics.get_hv_manual()
            except Exception:                        # noqa: BLE001
                _reg = None
        try:
            _a2 = float((vals.get('AUX2') or '').strip())
        except (TypeError, ValueError):
            _a2 = None
        _hv, _src = sp_optics.hv_effective(_h, _a2, _reg)
        emit({'t': 'auxstat', 'vals': vals, 'trig_mode': _t, 'hv_mode': _h,
              'hv': _hv, 'hv_src': _src, 'aux2_max': AUX2_MAX_V,
              'busy': bool(busy),
              'stale': bool(not got_lock),
              'task': bool(getattr(self, 'task_running', False))})
        business_summary(True, 'auxstat_ok', data_valid=None,
                         artifacts={'snapshot_stale': bool(not got_lock)})

    def do_sr430_display(self, pairs):
        """同步 SR430 前面板显示偏好（只写 GRID/CURS/KCLK/ALRM，0/1）。

        只影响面板显示，不影响采集数据；HSCL/VSCL/CURM 语义未确认，禁止写。
        """
        if self._monitor_guard(u'同步 SR430 面板显示'):
            return
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接，无法同步面板显示'})
            return
        allowed = {'GRID', 'CURS', 'KCLK', 'ALRM'}
        for k, v in pairs.items():
            k = str(k).strip().upper()
            if k not in allowed:
                emit({'t': 'issue',
                      'msg': '面板显示项 %s 不支持（只允许 %s；HSCL/VSCL/CURM 语义未确认）'
                             % (k, '/'.join(sorted(allowed)))})
                continue
            try:
                val = int(float(v))
            except (TypeError, ValueError):
                emit({'t': 'issue', 'msg': '%s 的值 %r 不是 0/1' % (k, v)})
                continue
            if val not in (0, 1):
                emit({'t': 'issue', 'msg': '%s 只允许 0/1（收到 %r）' % (k, v)})
                continue
            with self.io_lock:
                self.wr('%s %d' % (k, val))
                time.sleep(0.15)
                back = self.qy(k + '?')
            try:
                ok = int(float(back)) == val
            except (TypeError, ValueError):
                ok = False
            if ok:
                emit({'t': 'log', 'msg': '面板显示 %s → %d ✅' % (k, val)})
            else:
                emit({'t': 'issue',
                      'msg': '面板显示 %s 写入 %d 后读回 %r，不一致' % (k, val, back)})
        self.do_sr430_read()

    def do_sr430_set(self, pairs):
        """逐项写入配置，每项写后立即读回核对（不核对=不知道有没有生效）"""
        if self._monitor_guard(u'写 SR430 配置'):
            return
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接，无法写入配置'})
            return
        allowed = dict((p[0], p) for p in SR430_PARAMS)
        # ★ 2026-11-05：采集类参数（BWTH/BREC/ACMD）只在 CLEAR 态收 ——
        #   写它们之前先 CLRS，否则写入被静默忽略、回读仍是旧值。
        _acq = any(str(k).strip().upper() in ('BWTH', 'BREC', 'ACMD') for k in pairs)
        _cleared = False
        for k, v in pairs.items():
            k = str(k).strip().upper()
            if k == 'AUX2':
                # AUX2 不是只读，而是"必须走专用通道"：那里有上限校验与高压换算
                emit({'t': 'issue',
                      'msg': 'AUX2（PMT 高压）不能这样改 —— 请用专用通道 aux2:<电压>，'
                             '该通道带上限校验（±%.2f V）与高压换算' % AUX2_MAX_V})
                continue
            if k in SR430_READONLY:
                emit({'t': 'issue',
                      'msg': '%s 只读，拒绝写入：%s' % (k, SR430_READONLY[k])})
                continue
            if k not in allowed:
                emit({'t': 'issue', 'msg': '不支持的参数 %s（实测该命令无响应）' % k})
                continue
            _key, cn, typ, lo, hi, _note = allowed[k]
            try:
                _fv = float(v)
                if not math.isfinite(_fv):
                    raise ValueError('non-finite')
                val = int(_fv) if typ is int else _fv
            except (TypeError, ValueError, OverflowError):
                emit({'t': 'issue', 'msg': '%s：%r 不是合法数值' % (cn, v)})
                continue
            if val < lo or val > hi:
                emit({'t': 'issue', 'msg': '%s：%g 超出允许范围 %g~%g，已拒绝'
                                           % (cn, val, lo, hi)})
                continue
            # ★ 2026-10-24（P2）：这三个参数与 1024-bin 读取口径强绑定。
            #   标准配置 = BREC=1 / RSCN=1 / BOFF=0（do_setup 与 do_check 同口径）。
            #   写别的值后，sp_bins 仍按 1024 bin/1 条记录读 ⇒ 静默截断或错谱。
            _strict = {'BREC': 1, 'RSCN': 1, 'BOFF': 0}
            if k in _strict and val != _strict[k]:
                emit({'t': 'issue',
                      'msg': '%s 只允许 %d（1024-bin 读取口径固定，标准配置即 %d）'
                             '—— 已拒绝写入 %g'
                             % (cn, _strict[k], _strict[k], val)})
                continue
            # ★ rc61：按硬件步进量化（TRLV 1 mV / DCLV 0.2 mV）——
            #   用户/脚本给更细的值时不静默下发一个仪器会自己取整的数。
            _step = sp_optics.SR430_STEPS.get(k)
            if _step and k not in _strict:
                _raw = val
                val = round(val / _step) * _step
                if abs(val - _raw) > _step * 1e-6:
                    emit({'t': 'log',
                          'msg': '%s 按 %.4g 步进取整：%g → %g'
                                 % (cn, _step, _raw, val)})
            sval = ('%d' % val) if typ is int else ('%.6g' % val)
            with self.io_lock:
                if _acq and not _cleared:
                    self.wr('CLRS')
                    time.sleep(0.15)
                    _cleared = True
                self.wr('%s %s' % (k, sval))
                time.sleep(0.2)
                back = self.qy(k + '?')
            try:
                same = abs(float(back) - float(val)) <= max(1e-9, abs(float(val)) * 1e-3)
            except (TypeError, ValueError):
                same = False
            if same:
                if k in ('RSCN', 'BREC', 'BOFF'):
                    self.device_cfg_fault = None   # rc46：关键配置已回读确认
                emit({'t': 'log', 'msg': '%s → %s  ✅ 读回一致' % (cn, sval)})
                log_to_file('SR430 配置 %s=%s' % (k, sval))
            else:
                emit({'t': 'issue', 'msg': '%s 写入 %s 后读回 %r，不一致 —— 请复核'
                                           % (cn, sval, back)})
        self.do_sr430_read()

    def do_aux2(self, volts):
        """直接设定 AUX2 输出电压（= PMT 高压控制，HV = −AUX2 × 138.1）"""
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接'})
            return
        try:
            v = float(volts)
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': 'AUX2 电压 %r 不是合法数值' % volts})
            return
        if not math.isfinite(v):
            emit({'t': 'issue', 'msg': 'AUX2 电压 %r 不是有限数值，已拒绝' % (volts,)})
            return
        # ★ rc58：与 do_hv 同口径 —— Local 下面板电位器才是真实高压来源，
        #   写 AUX2 只会留下与真实高压无关的残留值（归零除外）。
        # ★ 2026-12-14（第二轮审查 4.1）：同走 _hv_mode_strict()，未知即拒绝。
        _aux_mode = self._hv_mode_strict()
        # ★ 2026-12-10：判定与 do_hv 收口到同一个 sp_hv.hv_guard（含 Local / 上限）。
        _aok, _aaux2, _awhy = hv_guard(v, _aux_mode, is_aux2=True)
        if not _aok:
            emit({'t': 'issue', 'msg': _awhy})
            return
        v = _aaux2                           # 归一化后的 AUX2 幅值
        with self.io_lock:
            # ★ 2026-12-10（审查 P1-10）：保存 wr() 返回值 —— 原来丢弃它，
            #   写入失败而旧寄存器值恰好等于请求值时会被记成“成功”。
            wok = self.wr('AUX2 %.3f' % v)
            time.sleep(1.5)
            back = self.qy('AUX2?')
        try:
            rb_ok = abs(float(back) - v) <= 0.05
        except (TypeError, ValueError):
            rb_ok = False
        ok = bool(wok) and rb_ok
        emit({'t': 'log', 'msg': 'AUX2 → %.3f V（高压约 %.0f V，读回 %s）%s'
                                 % (v, -abs(v) * HV_SCALE, (back or '').strip(),
                                    '✅' if ok else '⚠ 不一致')})
        if not ok:
            emit({'t': 'issue', 'msg': 'AUX2 读回 %r 与设定 %.3f 不符' % (back, v)})
        else:
            log_to_file('AUX2 设定 %.3f V（高压 %.0f V）' % (v, -abs(v) * HV_SCALE))
        self.send_status()

    @result_contract('optics')
    def do_optics(self, params):
        """光学条件下发：`optics:wl=500,slit=10,grating=1,filter=1,flipper=1`。

        ★★ 2026-10-14（fun）：下发前逐项校验，任何一项非法都**整体拒绝**。
          改之前的两个坑：
          ① 裸 float()/int() —— 'abc' 直接抛异常（dispatch 兜底成一条
             "命令异常"issue，现场看不懂）；
          ② filter=99 这类越界值 SDK 返回错误码但**返回值被丢掉**，日志照样打
             "滤光片 → 99 位" ⇒ 界面显示成功、仪器没动、数据头记下假位号。
          合法范围与界面**同源**（sp_optics.Shamrock 光学件合法取值表）；
          全部通过才动仪器 —— 不做"一半生效一半没生效"的半吊子状态。

        ★ 2026-11-02：补 `flipper`（出口摆镜，SDK 索引 2）。此前命令说明里
          写了 flipper= 但实现只认四项，脚本发来会被**静默丢掉**；而界面
          也没有入口，摆镜只能靠 setup:mono 或停 daemon 跑 flipper_home.py。
        """
        if not self.sham_ok:
            emit({'t': 'issue', 'msg': '单色仪未连接'})
            business_summary(False, 'optics_not_connected', data_valid=False)
            return
        vals, errs = {}, []
        # ★ 2026-11-02：拼错的键（fliper / wave）不能再被静默忽略 ——
        #   `flipper=` 就是这么被吞了很久：命令说"成功"，仪器没动。
        _known = ('wl', 'slit', 'grating', 'filter', 'flipper')
        _unknown = [k for k in params if k not in _known]
        if _unknown:
            emit({'t': 'issue', 'msg': '光学参数被拒 —— 未知参数：%s（合法：%s）'
                  % ('/'.join(_unknown), '/'.join(_known))})
            business_summary(False, 'optics_unknown_param', data_valid=False)
            return
        for key, fn in (('wl', sp_optics.wl_validate),
                        ('slit', sp_optics.slit_validate),
                        ('grating', sp_optics.grating_validate),
                        ('filter', sp_optics.filter_validate),
                        ('flipper', sp_optics.flipper_validate)):
            if key not in params:
                continue
            ok, v, why = fn(params[key])
            if ok:
                vals[key] = v
            else:
                errs.append('%s：%s' % (key, why))
        if errs:
            for e in errs:
                emit({'t': 'issue', 'msg': '光学参数被拒 —— %s' % e})
            emit({'t': 'log',
                  'msg': '本次 optics 未下发任何参数。合法范围：%s'
                         % sp_optics.describe_optics()})
            business_summary(False, 'optics_invalid_param', data_valid=False)
            return
        _ops_failed = []
        if 'wl' in vals:
            rc, _dl = self._set_wl(vals['wl'])
            _dl_note = (u'（标定修正 Δ=%+.3f nm）' % _dl) if _dl else u''
            emit({'t': 'log', 'msg': '波长 → %g nm%s%s'
                                  % (vals['wl'], _dl_note, self._sham_ok_note(rc))})
            if rc != SHAMROCK_OK:
                _ops_failed.append('wl')
        if 'slit' in vals:
            rc = self.set('ShamrockSetAutoSlitWidth', 0, 1, ctypes.c_float(vals['slit']))
            time.sleep(0.4)
            sw = ctypes.c_float(0)
            self.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
            emit({'t': 'log', 'msg': '狭缝 → %.1f µm（读回）%s'
                                     % (sw.value, self._sham_ok_note(rc))})
            if rc != SHAMROCK_OK or abs(sw.value - vals['slit']) > 0.5:
                emit({'t': 'issue', 'msg': '入口狭缝未到位（目标 %.1f µm，读回 %.1f µm）→ '
                                           '检查狭缝电机/USB 后再试'
                          % (vals['slit'], sw.value)})
                _ops_failed.append('slit')
        if 'grating' in vals:
            rc = self.set('ShamrockSetGrating', 0, int(vals['grating']))
            time.sleep(0.3)
            emit({'t': 'log', 'msg': '光栅 → %d%s' % (vals['grating'], self._sham_ok_note(rc))})
            if rc != SHAMROCK_OK:
                _ops_failed.append('grating')
        if 'filter' in vals:
            rc = self.set('ShamrockSetFilter', 0, int(vals['filter']))
            time.sleep(0.3)
            emit({'t': 'log', 'msg': '滤光片 → 第 %d 位%s'
                                     % (vals['filter'], self._sham_ok_note(rc))})
            if rc != SHAMROCK_OK:
                _ops_failed.append('filter')
        if 'flipper' in vals:
            _want = int(vals['flipper'])
            _cur = ctypes.c_int(-1)
            self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(_cur))
            if _cur.value == _want:
                emit({'t': 'log', 'msg': '出口摆镜已是位置 %d（%s）→ 未动作'
                      % (_want, '侧出 → PMT' if _want == 1 else '直通/归位')})
                self._note_flipper_state(_want)
            else:
                rc = self.set('ShamrockSetFlipperMirror', 0, 2, _want)
                time.sleep(0.8)                    # 摆镜电机走完
                fp = ctypes.c_int(-1)
                self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
                emit({'t': 'log', 'msg': '出口摆镜 → 位置 %d（%s，读回 %d）%s'
                      % (_want, '侧出 → PMT' if _want == 1 else '直通/归位',
                         fp.value, self._sham_ok_note(rc))})
                self._note_flipper_state(fp.value)
                if rc != SHAMROCK_OK or fp.value != _want:
                    emit({'t': 'issue', 'msg': '出口摆镜未到位（目标 %d，读回 %d）→ '
                                               '检查摆镜机械/供电后再试'
                          % (_want, fp.value)})
                    _ops_failed.append('flipper')
        log_to_file('光学参数调整 %s' % params)
        business_summary(not _ops_failed,
                         'optics_partial_failed' if _ops_failed else 'optics_set',
                         data_valid=False if _ops_failed else None,
                         artifacts={'params': dict(vals),
                                    'failed': list(_ops_failed)})

    def _note_flipper_state(self, port):
        """把出口摆镜的**实测位置**同步进连接时的能力快照（mono_caps）。

        ★ 为什么需要：caps['flippers']['2']['port'] 是动态状态，而 caps 是
          连接时的一次快照。改过摆镜后不更新，测试报告/连接页摘要会拿旧
          port 判断 —— 典型表现：刚从 0 设回 1，自检里的"出口摆镜在位"
          还说"port=0（应为 1 侧出）"，同一页两个读数互相打架。
        ★ issues 是 caps 的派生结论，必须跟着 port 一起改（否则摘要一直
          黄字报"不在侧出"）。
        """
        caps = getattr(self, 'mono_caps', None)
        if not isinstance(caps, dict):
            return
        try:
            _p = int(port)
            _it = (caps.get('flippers') or {}).get('2')
            if isinstance(_it, dict):
                _it['port'] = _p
            _iss = caps.get('issues')
            if isinstance(_iss, list):
                _iss[:] = [x for x in _iss
                           if not str(x).startswith(u'出口摆镜不在侧出')]
                if _p != STD_FLIPPER:
                    _iss.append(u'出口摆镜不在侧出（port=%s）' % _p)
                caps['ok'] = not _iss
            emit({'t': 'mono_caps', 'caps': caps})
        except (TypeError, ValueError):
            pass

    # ---------- 暗本底基线 ----------
    def load_baseline(self, kind='fixed'):
        """读基线。kind='fixed' 定波长基线 / 'scan' 随波长扫描基线。

        ★ 2026-10-07 重构（fun 提的设计）：原来只有一个"暗本底基线.json"，
          扫描时拿这一个数扣全场。但**暗计数本身依赖波长**
          （PMT 量子效率、滤光片、光栅闪耀都随 λ 变），一个数扣 400~700 物理上是错的。
          现在两类基线分开存：
            · fixed  暗本底基线.json      —— 在某个固定波长遮光测 N 点取均值
                                            用于「波长固定」的场合（时间扫描、光路监测）
            · scan   暗本底扫描基线.csv    —— 整个波段扫一遍，每个波长一个暗值
                                            用于「扫波长」的场合（波长扫描）
          附带"几小时前测的" age_h。返回 None = 没有可用基线。
        """
        # ★ 2026-10-20：任务内缓存（_task_mode_begin 里清空、@long_task 收尾也清）。
        #   bg_at() 每点都问一次基线，301 点 = 301 次 open；缓存后整个任务只读一次，
        #   同时保证"中途改基线文件"不会让同一份数据前后用两个基线。
        _c = getattr(self, '_bg_cache', None)
        if _c is not None and kind in _c:
            return _c[kind]
        out, _sha = self._load_baseline(kind)
        if _c is not None:
            _c[kind] = out
        # ★ 2026-12-10（审查 P1-27）：记录**实际读进来的那份文件**的哈希。
        # ★ 2026-12-14（第二轮审查 4.7）：哈希直接来自 `_load_baseline` 用来
        #   解析的那一份字节，不再二次读盘 —— 消除"解析内容与哈希不是同一份
        #   原始字节"的窗口。`_bg_sha` 非空表示「本次任务读到过这份基线」；
        #   至于是否真被扣减用到，由 bg_at 命中时另行标记。
        try:
            self._bg_sha[kind] = _sha or ''
        except AttributeError:                       # 极少数路径可能没初始化
            self._bg_sha = {kind: _sha or ''}
        return out

    def _load_baseline(self, kind='fixed'):
        """真正读盘（无缓存）→ (out|None, sha)。

        ★ 2026-12-14（第二轮审查 4.7）：**一次读字节**，同一份字节既算哈希
          又解析。原来读完解析、缓存之后，meta 阶段再 file_sha1() 读一次盘 ——
          两次读之间文件被换掉，哈希就指向"新文件"而数据用的是"旧内容"，
          事后无法判断这份数据到底扣的哪份背景。
        """
        if kind == 'scan':
            return self._load_baseline_scan()
        p = os.path.join(BASE, sp_baseline.FIXED_NAME)
        try:
            with open(p, 'rb') as f:
                raw = f.read()
            d = json.loads(raw.decode('utf-8'))
        except (OSError, ValueError, UnicodeDecodeError):
            return None, ''
        _sha = sp_baseline.content_sha1(raw)
        # ★ 2026-12-10（审查 P1-09）：解析/校验收口到 sp_baseline.parse_fixed ——
        #   与界面提示、配置导入用的是同一套规则（原来四处各一套，界面放行负数均值）。
        out, _rs = sp_baseline.parse_fixed(d)
        if out is None:
            # ★ 2026-12-14（4.6）：不合格要说清原因，别让"没扣背景"变成哑巴结果
            emit({'t': 'issue',
                  'msg': u'暗本底基线不合格，本次不扣固定背景：%s'
                         % u'；'.join(_rs or [u'未知原因'])})
            return None, _sha
        if _rs:
            # 字段补齐（ts/n 缺失）属"可用但口径不全"，如实记一条
            emit({'t': 'log',
                  'msg': u'暗本底基线可用但口径不全：%s' % u'；'.join(_rs)})
        out['age_h'] = sp_baseline.age_h(out.get('ts'))
        return out, _sha

    @staticmethod
    def _age_h(ts):
        """时间戳 → 几小时前；解析不了返回 None"""
        try:
            t = time.mktime(time.strptime(ts, '%Y-%m-%d %H:%M:%S'))
            return (time.time() - t) / 3600.0
        except (TypeError, ValueError):
            return None

    # ---- 随波长扫描的暗本底基线（CSV：逐波长一个暗值）----
    def load_baseline_scan(self):
        """读 暗本底扫描基线.csv → {'kind':'scan','pts':[(nm,cps)...],...}"""
        out, _sha = self._load_baseline_scan()
        if _sha:
            self._bg_sha['scan'] = _sha
        return out

    def _load_baseline_scan(self):
        """读 暗本底扫描基线.csv → {'kind':'scan','pts':[(nm,cps)...],'cond':{...},...}

        ★ 2026-10-08：除统计量外，还要把头行里的**测量条件**抠出来（见
          _parse_cond_text），供扫描启动时核对"这份基线是不是在当前条件下测的"。
        """
        p = os.path.join(BASE, sp_baseline.SCAN_NAME)
        try:
            with open(p, 'rb') as f:
                raw = f.read()
            text = raw.decode('utf-8')
        except (OSError, UnicodeDecodeError):
            return None, ''
        _sha = sp_baseline.content_sha1(raw)
        # ★ 2026-12-10（审查 P1-09/P1-24）：解析收口；**波长非严格递增整份拒绝** ——
        #   bg_at 用二分搜索插值，无序数据会静默算错（不报错、只出错数）。
        out, _rs = sp_baseline.parse_scan_text(text)
        if out is None:
            emit({'t': 'issue',
                  'msg': u'暗本底扫描基线不可用：%s'
                         % u'；'.join(_rs or [u'未知原因'])})
            return None, _sha
        if _rs:
            out.setdefault('warn', []).extend(_rs)
        cond = _parse_cond_text(out.pop('head', ''))
        if out.get('hv') is not None and 'hv' not in cond:
            cond['hv'] = out['hv']
        out['cond'] = cond
        out['age_h'] = sp_baseline.age_h(out.get('ts'))
        return out, _sha

    def current_hv(self):
        """当前**生效**高压（V，负值）；未知返回 None（**不是 0**）。

        ★ 2026-10-23（fun）：Local（面板电位器手动）下 AUX2 与实际高压无关 ——
          旧实现无条件读 AUX2，把**残留值**当成真高压写进基线文件，
          再拿去与本次扫描比 —— 拿假数比假数，"条件一致"是假的。
          现在统一走 sp_optics.hv_effective（唯一口径）：读不到就是 None。
        """
        try:
            hv, _src = self._hv_known()
        except Exception:                                # noqa: BLE001
            return None
        return hv

    def bg_at(self, wl_nm, bg_mode):
        """只取基线值 —— "真的扣过"由写数据处标记（第三轮审查 P1-11）。

        ★ 2026-12-16：旧实现一查询就记 applied，扫描开始那次探测（还没写
          任何数据）也会把基线记成"已使用"。现在查询只读，写进文件的点
          才调 `_mark_bg_applied(src)`。
        """
        return self._bg_at_raw(wl_nm, bg_mode)

    def _mark_bg_applied(self, src):
        """基线值**已落盘**后调用，按 source 前缀记实际扣减来源。"""
        try:
            if src.startswith('fixed'):
                self._bg_applied['fixed'] = True
            elif src.startswith('scan'):
                self._bg_applied['scan'] = True
        except AttributeError:
            self._bg_applied = {}

    def _bg_at_raw(self, wl_nm, bg_mode):
        """按 bg_mode 决定某个波长的暗本底值。

        ★ 2026-10-07：这是"扣哪个基线"的唯一判定点。
          bg_mode: 0=不扣 / 'fixed'=扣定波长基线 / 'scan'=扣逐波长基线（线性插值）
          'scan' 找不到该波长（超出基线范围）→ 自动退回 'fixed'，并说明原因。
        返回 (bg_value, source_text)。
        """
        # ★ 注意：不能用 `if not bg_mode` —— 字符串 'none' 是**真值**，
        #   那样 "不扣" 会走进扣减分支（实测踩过：bg_at(500,'none') 返回了 100）。
        #   必须显式比较字符串。
        if bg_mode in (None, '', 0, '0', 'none'):
            return 0.0, 'none'
        if bg_mode == 'fixed':
            b = self.load_baseline('fixed')
            if not b:
                return 0.0, 'none'
            # ★ 2026-12-14（第二轮审查 4.6）：用 .get 兜底 —— 解析器已保证
            #   ts/n 存在（缺了会给 '?'/0 并告警），这里再防一层：手工改坏
            #   的缓存对象也不该让整轮采集崩在写数据头之前。
            return b['mean'], 'fixed(%.0f cps, %s, n=%s)' % (
                b['mean'], b.get('ts') or '?', b.get('n', 0))
        # bg_mode == 'scan'：逐波长插值
        b = self.load_baseline('scan')
        if not b:
            b2 = self.load_baseline('fixed')
            if b2:
                return b2['mean'], 'fixed-fallback(%.0f cps, 无扫描基线)' % b2['mean']
            return 0.0, 'none'
        pts = b['pts']
        if wl_nm < pts[0][0] or wl_nm > pts[-1][0]:
            b2 = self.load_baseline('fixed')
            if b2:
                return b2['mean'], ('fixed-fallback(%.0f cps, %.0fnm 超出基线范围)'
                                    % (b2['mean'], wl_nm))
            return 0.0, 'none'
        # 线性插值（基线点比扫描点密时更准）
        lo, hi = 0, len(pts) - 1
        if wl_nm <= pts[0][0]:
            return pts[0][1], 'scan(%.0fnm)' % pts[0][0]
        if wl_nm >= pts[-1][0]:
            return pts[-1][1], 'scan(%.0fnm)' % pts[-1][0]
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if pts[mid][0] <= wl_nm:
                lo = mid
            else:
                hi = mid
        (x0, y0), (x1, y1) = pts[lo], pts[hi]
        if x1 == x0:
            return y0, 'scan(%.0fnm)' % x0
        return y0 + (y1 - y0) * (wl_nm - x0) / (x1 - x0), 'scan(%.1fnm)' % wl_nm

    @long_task
    def do_darkbase(self, n=30, note='', hv_manual=None):
        # ★★ 控制序号**第一行**就拍（2026-10-08）—— 与其余长任务统一口径。
        #   本函数原来只用裸 `self.abort_seq != seq0` 判断，**完全不认终止**
        #   ⇒ 在这里点「终止」是静默无效的（按钮有日志回执，扫描照样跑到底）。
        #   现在两套计数器都认，并且分别报出"中止 / 终止"。
        seq0 = self.abort_seq
        term0 = self.terminate_seq
        # ★ 2026-10-24（P0）：点数上限。n 来自命令参数，以前 `darkbase:n=1e9`
        #   会跑成"永远采不完"的任务（每点约 1.4 s）。
        try:
            n = int(n)
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': '暗本底点数不是整数：%r' % (n,)})
            return
        if n < 1 or n > MAX_DARKBASE_POINTS:
            emit({'t': 'issue', 'msg': '暗本底点数 %d 超出允许范围 1~%d'
                                       % (n, MAX_DARKBASE_POINTS)})
            return
        # ★ 2026-10-10（fun）：本次实际高压（人工登记）。Local 手动增压时必须登记 ——
        #   否则这份基线存的高压只是 AUX2 残留值，日后拿它做条件核对等于拿假数比假数。
        #   放在 seq0/term0 之后、任何 _meta_line()/_cond_now() 之前。
        try:
            self._hv_manual_set(hv_manual)
        except (TypeError, ValueError):
            self._hv_manual_set(None)
        # ★ 2026-10-09：监测在跑时拒绝（与 do_scan 同一道门禁）
        if self._monitor_busy():
            emit({'t': 'issue', 'msg': '光路监测正在运行 → 先停监测再测暗本底基线'
                                       '（两者都要独占 SR430 的采样通道）'})
            return
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接'})
            return
        # ★ 2026-10-20：统一模式闸门（此前本函数**完全没有**模式判据 ——
        #   Remote 下 HV=0 也能静默存出一条基线，而暗计数本身随高压变，
        #   拿 HV=0 的基线去扣工作点数据，cond_diff 只提醒不拦，极易被无视）。
        if not self._task_mode_begin(u'暗本底基线'):
            return
        # ⚠ _hv_preflight 收的是**高压伏特**，不是 AUX2 伏特（HV = −AUX2 × HV_SCALE）
        _hv_ok, _hv_eff = self._hv_preflight_auto(u'暗本底采集')
        if not _hv_ok:
            emit({'t': 'issue', 'msg': u'★ 暗本底必须在「与实际测量相同的高压」下测：'
                                       u'PMT 暗计数随增益变（本机 −1000 V 实测约 1850 cps）。'
                                       u'高压不同，这条基线就不能拿来扣。'})
        self._exit_slit_guard(u'暗本底采集')
        emit({'t': 'log', 'msg': '测暗本底基线（%d 点，约 %.0f 秒）—— 请遮光、灯关闭' %
                                 (n, n * (self.rec_window + 1.0))})
        vals, t0 = [], time.time()
        terminated = False
        for i in range(n):
            if self.terminated(term0):
                terminated = True
                emit({'t': 'log', 'msg': '收到「终止」请求 → 暗本底采集立即停止'
                                         '（第 %d/%d 点作废）' % (i + 1, n)})
                break
            if self.aborted(seq0):
                emit({'t': 'log', 'msg': '收到中止请求，暗本底采集停止'})
                break
            # ★ 2026-11-04：整点 0 计数不是有效点（真实暗底每点约 150 counts）。
            #   重试 1 次，仍为 0 就按读数失败丢弃 —— 以前 0 会混进均值
            #   （n=30 时一个 0 就把均值拉低 3%）。
            r = self.read_once()
            if r is not None and r[1] == 0:
                r = self.read_once()
                if r is not None and r[1] == 0:
                    r = None
            if r:
                # ★ 终止落点 = "已采完、还没进 vals"，与波长扫描同一口径
                if self.terminated(term0):
                    terminated = True
                    emit({'t': 'log', 'msg': '收到「终止」请求 → 第 %d 点作废不落盘'
                                             '（已采 %d 点保留）' % (i + 1, len(vals))})
                    break
                vals.append(r[0])
                if (i + 1) % 5 == 0 or i == n - 1:
                    emit({'t': 'progress', 'what': 'darkbase', 'done': i + 1, 'total': n,
                          'text': '第 %d/%d 点  %.0f cps' % (i + 1, n, r[0])})
            else:
                emit({'t': 'log', 'msg': '  第 %d 点读数失败（丢弃）' % (i + 1)})
            time.sleep(0.2)
        if self.stop_requested(seq0, term0):
            emit({'t': 'issue', 'msg': '已%s，未生成基线数据（原始点见控制台日志）'
                                       % ('终止' if terminated else '中止')})
            return
        if len(vals) < 3:
            emit({'t': 'issue', 'msg': '有效点太少，基线测量失败'})
            return
        if len(vals) < n * 0.8:
            emit({'t': 'issue', 'msg': '只采到 %d/%d 点，点数不足，未生成基线' % (len(vals), n)})
            return
        # ★ 2026-10-20（审查第 17 条）：统计口径收敛到 sp_optics.darkbase_stats ——
        #   与控制台 spectro_console.do_darkbase 同一实现，界面显示的"均值±σ(CV)"
        #   也由它保证同口径（以前两份各自算，改一处漏一处看不出）。
        res = sp_optics.darkbase_stats(vals)
        mean, std = res['mean'], res['std']

        # 存 CSV（带元数据头）+ JSON 基线文件
        os.makedirs(SNAP_DIR, exist_ok=True)
        # ★ 2026-10-22：命名规范（方案第五章）——带"当时波长 + 点数"。
        _wl = None
        if self.sham_ok:
            try:
                _w = ctypes.c_float(0)
                if self.cif.ShamrockGetWavelength(0, ctypes.byref(_w)) == SHAMROCK_OK:
                    _wl = round(_w.value, 4)
            except Exception:
                _wl = None
        csv_path = unique_path(os.path.join(
            SNAP_DIR, sp_paths.darkbase_name(_wl, n=n, st=_stamp()) + '.csv'))
        meta = self._meta_line('暗本底基线')
        _o = io.StringIO()
        _o.write('# %s\n' % meta)
        _o.write('# mean=%.1f  std=%.1f  cv=%.2f%%  n=%d\n'
                 % (mean, std, res['cv'], len(vals)))
        _o.write('index,cps\n')
        for i, v in enumerate(vals):
            _o.write('%d,%.0f\n' % (i, v))
        sp_optics.atomic_write_text(csv_path, _o.getvalue())
        # ★ 记录测基线时的高压（fun 2026-10-07）：PMT 增益随高压变，
        #   不同高压下测的两条基线**不能直接相减**。存下来供扫描时校验。
        res['hv'] = self.current_hv()
        # ★ 2026-10-24（P1）：把"高压是否可信"一起存档。策略照旧只提醒不拦
        #   （fun 的规矩），但读侧能据此点名"这份基线不可比"，而不是只靠
        #   HV 数值间接猜（HV=未知 与 HV=0 在旧文件里长得一样）。
        res['hv_ok'] = bool(_hv_ok)
        # ★ 2026-10-08（fun 要求）：把**完整测量条件**一并存进基线，
        #   扫描启动时才能核对"这份基线是不是在当前条件下测的"。
        #   含人工登记的**出口缝螺旋刻度** —— 它 SDK 读不到、只能人工登记，
        #   但同样是实验条件的一部分，必须跟着数据走（不换算成 µm，见 sp_optics）。
        res['cond'] = self._cond_now()
        # ★ 2026-10-20：原子写。直接 open('w') 是"先截断再写"，写一半崩溃
        #   （掉电/被杀/磁盘满）⇒ 半截 JSON；而读侧 `except: return None` 静默吞
        #   ⇒ 扫描照跑、基线不扣、无人报错。见 sp_optics.atomic_write_text。
        # ★ 2026-10-24（P1）：覆盖前先留上一版 .bak。
        _bp_fixed = os.path.join(BASE, '暗本底基线.json')
        if _backup_before_overwrite(_bp_fixed):
            emit({'t': 'log', 'msg': '上一版定波长基线已留底：%s.bak'
                                     % os.path.basename(_bp_fixed)})
        sp_optics.atomic_write_text(
            _bp_fixed,
            json.dumps(res, ensure_ascii=False, indent=1))
        _cd = res['cond']
        emit({'t': 'log', 'msg': '已连测量条件一起存档（HV=%s V 光栅=%s 入缝=%sμm 滤光片=%s '
                                 '摆镜=%s 出口缝刻度=%s BWTH=%s）'
              % ((u'%.0f V' % _cd['hv']) if _cd.get('hv') is not None else u'未知',
                 _cd.get('grating'), _cd.get('slit_um'),
                 _cd.get('filter'), _cd.get('flipper2'),
                 _cd.get('exit_slit') or '未登记', _cd.get('bwth'))})
        emit({'t': 'baseline', 'mean': mean, 'std': std, 'cv': res['cv'],
              'n': len(vals), 'file': os.path.basename(csv_path)})
        emit({'t': 'log', 'msg': '基线 %.0f ± %.0f cps（CV %.1f%%）→ %s'
              % (mean, std, res['cv'], os.path.basename(csv_path))})
        log_to_file('暗本底基线 %.0f cps (n=%d)' % (mean, len(vals)))

    # ---------- 随波长扫描的暗本底基线（fun 2026-10-07 提的设计）----------
    @long_task
    def do_darkscan(self, start=400.0, stop=700.0, step=5.0, nrec=1, bwth=-1, tag='',
                    hv_manual=None, retry=None, retry_gap=None):
        """★ 逐波长测暗本底 → 暗本底扫描基线.csv（每个波长一个暗值）。

        为什么需要（fun 的设计是对的）：暗计数**本身依赖波长**
        （PMT 量子效率、滤光片透过率、光栅闪耀都随 λ 变）。
        拿"一个固定波长的暗值"去扣 400~700 整段，物理上是错的。
        这个函数扫一遍整段遮光，得到真正能逐点扣的基线。

        ★ 2026-10-08（fun）：正式件仍写固定名 `暗本底扫描基线.csv`（扫描扣减按
          固定名取），但**同时**在 `现场验证_SR430快照/` 另存一份带时间戳 + tag 的副本。
          原因：排查时常常连跑好几遍（换高压 / 换狭缝 / 换参数），固定名会被后一遍
          **静默覆盖** —— 10-08 实测丢过一次 HV=0 的整条曲线，只剩日志里一个均值。

        ★★ 2026-10-08：本函数原来**只认中止、完全不认终止**
        （连 `terminate_seq` 都没读），所以在这里点「终止」是**静默无效**的 ——
        按钮点下去只多一行"已请求终止"的日志，扫描照跑到底。
        现在三个控制位与其余长任务完全一致（seq0/term0 都是函数第一行就拍）：

          中止 abort    → 当前点采完即停，已采到的点保留（≥3 点仍落盘成基线）
          终止 terminate → 立即停，当前点作废，**并且这次不写正式基线文件**
                          （半条曲线拿去覆盖上次测好的基线，会静默污染后续扣减）
          暂停 pause    → 停在设波长之前，仪器不动；暂停中点终止/中止都能立刻打断
        """
        # ★★ 控制序号必须是**第一行**（任何耗时动作之前）—— 理由见 do_scan 的注释：
        #   拍晚了，"准备阶段"里按下的中止/终止会被静默吞掉。
        seq0 = self.abort_seq
        term0 = self.terminate_seq
        # ★ 2026-10-10（fun）：本次实际高压（人工登记）—— 同 do_darkbase，
        #   Local 手动增压不登记的话，这条基线的高压口径就是错的。
        try:
            self._hv_manual_set(hv_manual)
        except (TypeError, ValueError):
            self._hv_manual_set(None)
        # ★ 2026-10-09：监测在跑时拒绝（与 do_scan 同一道门禁）
        if self._monitor_busy():
            emit({'t': 'issue', 'msg': '光路监测正在运行 → 先停监测再测暗本底扫描基线'
                                       '（两者都要独占 SR430 的采样通道）'})
            return
        if not (self.gpib_ok and self.sham_ok):
            emit({'t': 'issue', 'msg': '需要 SR430 与单色仪都在线'})
            return
        # ★ 2026-10-20：统一模式闸门（同 do_darkbase —— 此前完全没有模式判据，
        #   且这条会**覆盖**正式基线文件，存错一次就污染后续所有扣减）。
        if not self._task_mode_begin(u'暗本底扫描基线'):
            return
        _hv_ok, _hv_eff = self._hv_preflight_auto(u'暗本底扫描')
        if not _hv_ok:
            emit({'t': 'issue', 'msg': u'★ 暗本底必须在「与实际测量相同的高压」下测：'
                                       u'PMT 暗计数随增益变（本机 −1000 V 实测约 1850 cps）。'
                                       u'高压不同，这条基线就不能拿来扣。'})
        # ★ rc75：暗底会写正式基线文件，DCLV/出口缝口径必须先提醒 ——
        #   过去这里没有 DCLV 告警，−2 mV 下能把 ~70 kcps 的干扰地板静默写成基线。
        self._dclv_guard(u'暗本底扫描')
        self._exit_slit_guard(u'暗本底扫描')
        try:
            _retry = (SCAN_READ_RETRY if retry is None
                      else max(0, min(int(retry), 5)))
            _retry_gap = (SCAN_READ_RETRY_GAP_S if retry_gap is None
                          else max(0.0, min(float(retry_gap), 5.0)))
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': '暗本底扫描重试参数不是数字（retry/retry_gap）'})
            return
        if (_retry != SCAN_READ_RETRY
                or abs(_retry_gap - SCAN_READ_RETRY_GAP_S) > 1e-9):
            emit({'t': 'log', 'msg': '本点读数重试：%d 次 / 间隔 %.2f s'
                                     % (_retry, _retry_gap)})
        try:
            start, stop = float(start), float(stop)
            step = abs(float(step)) or 5.0
            nrec = max(1, int(nrec))
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': '暗本底扫描参数不是数字（start/stop/step/nrec）'})
            return
        # ★ 2026-10-24（P0）：与 do_scan 同一套上限与量程校验。
        if step != step:
            emit({'t': 'issue', 'msg': '暗本底扫描步长不是有效数字'})
            return
        if nrec > MAX_NREC:
            emit({'t': 'issue', 'msg': '暗本底扫描被拒绝：nrec=%d 超过上限 %d'
                                       % (nrec, MAX_NREC)})
            return
        _ok_s, _v_s, _msg_s = sp_optics.wl_validate(start)
        _ok_e, _v_e, _msg_e = sp_optics.wl_validate(stop)
        if not (_ok_s and _ok_e):
            emit({'t': 'issue', 'msg': '暗本底扫描被拒绝：起止波长越界（%s / %s）'
                                       % (_msg_s, _msg_e)})
            return
        start, stop = _v_s, _v_e
        n = int(round((stop - start) / step)) + 1
        if n < 2:
            emit({'t': 'issue', 'msg': '点数太少'})
            return
        if n > MAX_SCAN_POINTS:
            emit({'t': 'issue', 'msg': '暗本底扫描被拒绝：%d 点超过上限 %d'
                                       % (n, MAX_SCAN_POINTS)})
            return
        wls = [round(start + i * step, 6) for i in range(n)]

        # 档位：与后面要用来扣的扫描保持一致（窗口不同 cps 不可比）
        want = DEFAULT_BWTH if int(bwth) < 0 else max(0, min(19, int(bwth)))
        # ★ 2026-11-19：统一走 _apply_bwth（自带重试 + 按原因报错 + 同步窗口）
        if not self._apply_bwth(want, u'暗本底扫描'):
            return

        emit({'t': 'log', 'msg': '══' * 29})
        emit({'t': 'log', 'msg': '逐波长暗本底基线：%.1f → %.1f nm，步长 %.2f nm，%d 点'
                                 % (wls[0], wls[-1], step, n)})
        emit({'t': 'log', 'msg': '请全程遮光：光纤收光端盖住、灯关、放电电源关（HV 保持不动）'})
        emit({'t': 'log', 'msg': '档位 BWTH=%d（窗口 %.4f s）—— 必须与正式扫描同档位，否则 cps 不可比'
                                 % (want, self.rec_window)})
        emit({'t': 'log', 'msg': '预计约 %.0f 秒' % (n * (SCAN_MOVE_S + 0.6
                                                + self.rec_window + 0.7))})
        emit({'t': 'log', 'msg': '══' * 29})

        self.task_name = '暗本底扫描基线'   # task_running 由 @long_task 管（见装饰器注释）
        rows, t0 = [], time.time()
        aborted = terminated = False
        _empty_stop = False    # ★ 2026-11-03：连续空读数 → 停，且这份基线不写
        _zero_run = 0          #   连续整点空（tot==0）的计数
        _fail_run = 0          #   连续"没采到"的点数（熔断用，与波长扫描同口径）
        try:
            for i, w in enumerate(wls):
                # ★ 终止优先于中止（终止连当前点都不留）
                if self.terminated(term0):
                    terminated = True
                    emit({'t': 'log', 'msg': '收到「终止」请求 → 暗本底扫描立即停止'
                                             '（第 %d/%d 点作废）' % (i + 1, n)})
                    break
                if self.aborted(seq0):
                    aborted = True
                    emit({'t': 'log', 'msg': '收到中止 → 停在第 %d/%d 点' % (i + 1, n)})
                    break
                if self.pause_req:
                    self._pause_i, self._pause_n, self._pause_nm = i + 1, n, w
                    self._pause_pos = '%d/%d  %.1f nm' % (i + 1, n, w)
                    if self.wait_if_paused(seq0, term0):
                        # 闸门里收到的可能是中止也可能是终止 —— 用两套计数器回判
                        if self.terminated(term0):
                            terminated = True
                        else:
                            aborted = True
                        break
                _rc, _dl = self._set_wl(w)
                if _rc != SHAMROCK_OK:
                    emit({'t': 'log', 'msg': '  %.1f nm 设波长失败，跳过' % w})
                    continue
                time.sleep(0.6)
                # ★ rc75：与波长扫描同一套本点重试（默认 2 次）——
                #   暗底会写成正式基线，偶发 `SCAN? 未增长` 不该留下整点空洞。
                got = self._read_point_resilient(w, nrec, term0,
                                                 retry=_retry, retry_gap=_retry_gap)
                if got[0] is None:
                    # ★ rc69：终止优先，不把当前点当"读数失败跳过"
                    if self.terminated(term0):
                        terminated = True
                        emit({'t': 'log',
                              'msg': '收到「终止」请求 → %.1f nm 当前点作废不落盘'
                                     '（已采 %d 点保留）' % (w, len(rows))})
                        break
                    _fail_run += 1
                    emit({'t': 'log', 'msg': '  %.1f nm 读数失败，跳过（连续第 %d 次）'
                                             % (w, _fail_run)})
                    # ★ 2026-11-03：与波长扫描同口径加熔断。暗底是逐点采样，
                    #   没这条的话，一次持续故障（窄窗/没上膛/掉线）会把几百点
                    #   全跳过去，跑完十几分钟才说一句"有效点太少"。
                    if _fail_run >= self.TSCAN_MAX_FAIL:
                        _empty_stop = True
                        emit({'t': 'issue',
                              'msg': '★ 暗本底连续 %d 点没采到计数 → 停止。'
                                     '常见原因：触发没被接受（ERRS? bit6）/ '
                                     'MCS 没重新上膛 / SR430 掉线 / 高压未加'
                                     % _fail_run})
                        break
                    continue
                _fail_run = 0
                counts, n_got, _sat_d, _rt_d, _st_d = got
                if _sat_d:
                    emit({'t': 'issue', 'msg': '★ %.1f nm 暗底点饱和：%s → 该点跳过'
                                               % (w, _sat_d)})
                    continue
                tot = sum(counts)
                span = n_got * self.rec_window
                cps = tot / span if span > 0 else 0.0
                # ★ 2026-11-03：连续 3 点整点空 → 停，并且这份基线不落盘。
                #   暗底是在 HV 保持不动的前提下测的，"一个计数都没有"连着出现
                #   三次不是物理，是没采到（上膛/触发/窗口问题）。零基线一旦被写成
                #   正式件，之后所有 bg_sub 扣减都静默偏高 —— 比不出基线更糟。
                #   ⚠ 单点 0 仍照原样收（阈值很负 / HV=0 时确实可以是 0）。
                if tot == 0:
                    _zero_run += 1
                    if _zero_run >= 3:
                        _empty_stop = True
                        emit({'t': 'issue',
                              'msg': '★ 暗本底连续 %d 点整点空（BWTH=%d，窗 %.4f s）'
                                     '→ 停止。多半是采集没采到（触发/上膛），'
                                     '或高压、阈值状态与"遮光测暗底"的预期不符'
                                     % (_zero_run, self.bwth, self.rec_window)})
                        break
                else:
                    _zero_run = 0

                # ★ 终止落点 = "已采完、还没进 rows"这一刻 —— 与波长扫描同一口径。
                if self.terminated(term0):
                    terminated = True
                    emit({'t': 'log', 'msg': '收到「终止」请求 → %.1f nm 这点作废不落盘'
                                             '（已采 %d 点保留）' % (w, len(rows))})
                    break
                rows.append((w, cps))
                if (i + 1) % 10 == 0 or i == n - 1:
                    emit({'t': 'progress', 'what': 'darkscan', 'done': i + 1, 'total': n,
                          'text': '%d/%d  %.1f nm  %.0f cps' % (i + 1, n, w, cps)})
                # ★ 用 sample 而非 tick（fun 2026-10-07 要求同步显示基线曲线）：
                #   kind='darkscan' 让界面把它画到波长扫描那张曲线图上。
                #   基线"应该是平的"正是判断遮光有效的主要依据，必须画出来看。
                emit({'t': 'sample', 'kind': 'darkscan',
                      'i': i + 1, 'n': n, 'nm': w, 'cps': cps, 'cps_net': cps,
                      'wl': w, 'elapsed': time.time() - t0,
                      'bwth': self.bwth,          # ★ 界面据此算真实采集窗
                      'msg': '%d/%d  %.1f nm  %.0f cps' % (i + 1, n, w, cps)})
        finally:
            self.task_name = ''

        # ★★ 终止：这次的数据整体不算数 ⇒ **一个字节都不写**。
        #    为什么连"够 3 点也写"都不许：正式基线是**固定名**（暗本底扫描基线.csv），
        #    扫描扣减直接按它取值。拿半条曲线覆盖掉上一次测好的基线，
        #    后面所有扫描都会静默用错基线扣减 —— 这正是"终止"要防的事。
        if terminated:
            emit({'t': 'log', 'msg': '═' * 58})
            emit({'t': 'issue', 'msg': '★ 暗本底扫描被「终止」 —— 本次测到的 %d 点作废，'
                                       '「没有写 暗本底扫描基线.csv」'
                                       '（避免用半条曲线覆盖上次测好的基线）。'
                                       '要留这次的点，请用「中止」而不是「终止」。'
                                       % len(rows)})
            emit({'t': 'log', 'msg': '═' * 58})
            emit({'t': 'baseline_scan', 'n': len(rows), 'mean': None,
                  'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
                  'wl_min': (rows[0][0] if rows else None),
                  'wl_max': (rows[-1][0] if rows else None),
                  'flat': None, 'ratio': None, 'seg_ratio': None, 'median': None,
                  'min': None, 'max': None, 'outliers': [], 'tag': tag, 'arch': '',
                  'file': None, 'aborted': False, 'terminated': True})
            log_to_file('暗本底扫描基线被终止：%d 点作废，未落盘' % len(rows))
            return

        # ★ 2026-11-03：连续空读数的停法与「终止」同款 —— 一个字节都不写。
        if _empty_stop:
            emit({'t': 'log', 'msg': '═' * 58})
            emit({'t': 'baseline_scan', 'n': len(rows), 'mean': None,
                  'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
                  'wl_min': (rows[0][0] if rows else None),
                  'wl_max': (rows[-1][0] if rows else None),
                  'flat': None, 'ratio': None, 'seg_ratio': None, 'median': None,
                  'min': None, 'max': None, 'outliers': [], 'tag': tag, 'arch': '',
                  'file': None, 'aborted': False, 'terminated': False,
                  'empty_stop': True,
                  # 界面按这些量组织告警文案（口径只在后端算，见 _ev_baseline_scan）
                  'bwth': self.bwth, 'rec_window': self.rec_window})
            log_to_file('暗本底扫描因连续空读数停止：%d 点未落盘' % len(rows))
            return

        if len(rows) < 3:
            emit({'t': 'issue', 'msg': '有效点太少（%d），未生成基线'
                                       '%s' % (len(rows),
                                               '（已中止）' if aborted else '')})
            return

        vals = [r[1] for r in rows]
        mean = statistics.mean(vals)

        def _write_csv(path, role):
            """把这份基线写成一个 CSV。role 只进注释头，用来区分正式件/归档件。

            ★ 2026-10-20：先在内存里拼完整文本，再一次原子落盘 ——
              边写边发的方式一旦中断，留下的就是半截 CSV（而 CSV 读侧
              对坏行也是静默跳过）。
            """
            out = io.StringIO()
            out.write('# 暗本底扫描基线（逐波长）  %s\n' % self._meta_line('').strip())
            out.write('# ts=%s  n=%d  mean=%.1f  min=%.1f  max=%.1f  BWTH=%d window=%.4f\n'
                      % (time.strftime('%Y-%m-%d %H:%M:%S'), len(rows), mean,
                         min(vals), max(vals), want, self.rec_window))
            # ★ 2026-10-23：高压读不到就写"未登记/未知"，**绝不写 0** ——
            #   0 V 会被读成"这条基线是在没加高压时测的"，进而判错可比性。
            _hv_base = self.current_hv()
            if _hv_base is None:
                out.write('# hv=未登记（高压未知：Local 未登记实际高压 / AUX2 读失败）\n')
            else:
                out.write('# hv=%.0f\n' % _hv_base)
            if tag:
                out.write('# tag=%s\n' % tag)
            # ★ 2026-10-24（P1）：高压是否可信，跟数据一起走（旧文件没有这一行 = 未知）。
            out.write('# hv_ok=%d\n' % (1 if _hv_ok else 0))
            out.write('# 文件角色=%s\n' % role)
            out.write('# ★ 配合 scan:bg_sub=scan 使用：扫描时按波长插值取此表做扣减\n')
            out.write('wavelength_nm,cps\n')
            for w, cps in rows:
                out.write('%.4f,%.1f\n' % (w, cps))
            sp_optics.atomic_write_text(path, out.getvalue())

        # ① 正式基线：固定名（扫描扣减按这个名字取）。**会被下一次 darkscan 覆盖**，
        #    这是有意为之 —— 它表达的是"当前条件下该扣的那张表"。
        csv_path = os.path.join(BASE, '暗本底扫描基线.csv')
        # ★ 2026-10-24（P1）：覆盖前先留上一版 .bak。
        if _backup_before_overwrite(csv_path):
            emit({'t': 'log', 'msg': '上一版扫描基线已留底：%s.bak'
                                     % os.path.basename(csv_path)})
        _write_csv(csv_path, '正式基线（固定名，会被下一次 darkscan 覆盖）')
        # ② 归档副本：秒级时间戳 + tag，`unique_path` 兜底，**绝不覆盖**。
        #    排查时长任务要连跑多遍（换高压/狭缝/参数），靠它留证。
        arch_path = None
        try:
            os.makedirs(SNAP_DIR, exist_ok=True)
            # ★ 2026-10-22：命名规范（方案第五章）——参数段进文件名；tag 只进
            #   文件内 # tag= 行（那里才是完整条件的权威），不拼进文件名。
            arch_path = unique_path(os.path.join(
                SNAP_DIR, sp_paths.darkscan_name(start, stop, step,
                                                 bwth=self.bwth,
                                                 st=_stamp()) + '.csv'))
            _write_csv(arch_path, '归档副本（不受后续 darkscan 影响）')
        except Exception as _e:
            arch_path = None      # ★ 必须清掉：否则下面会照样报"已另存副本"（数据没落盘却报成功）
            emit({'t': 'issue', 'msg': '归档副本写入失败（正式基线已写好，不影响扣减）：%r'
                                       % _e})
        emit({'t': 'log', 'msg': '══' * 29})
        # ★★ 2026-10-07 加"基线平直度自检"：遮光基线**物理上应该是平的**
        #   （PMT 暗计数与波长无关）。实测发现 400~700 nm 从 188 到 12609 cps
        #   （差 67 倍），说明遮光不严——光纤没堵严 / 单色仪入口漏光 /
        #   **放电电源没关（等离子体自己在发光）**。
        #   这种基线拿去扣减会把真实信号一起减掉（实测扣完 51% 的点是负数），
        #   所以必须在收尾时把这个问题喊出来，而不是只报一个均值。
        vals_s = sorted(vals)
        med = vals_s[len(vals_s) // 2]
        vmin, vmax = min(vals), max(vals)
        ratio = (vmax / med) if med > 0 else float('inf')
        # 分段均值差异（更抗离群点）：把波段切成 6 段看段间差
        seg_n = 6
        segs = []
        step = max(1, len(rows) // seg_n)
        for i in range(0, len(rows), step):
            blk = [r[1] for r in rows[i:i + step]]
            if blk:
                segs.append(statistics.mean(blk))
        seg_ratio = (max(segs) / min(segs)) if segs and min(segs) > 0 else float('inf')
        # 中位数的 5 倍以上算离群（真暗计数不该有尖峰）
        outliers = [(w, c) for w, c in rows if med > 0 and c > med * 5]
        flat = (ratio <= 5.0 and seg_ratio <= 3.0)
        emit({'t': 'log', 'msg': '基线平直度：中位 %.0f cps，min %.0f / max %.0f（max÷中位 = %.1f×），'
                                 '6 段均值之比 %.1f×'
                                 % (med, vmin, vmax, ratio, seg_ratio)})
        if not flat:
            emit({'t': 'issue', 'msg': '★ 遮光基线「不平」，拿去扣减不可靠 —— '
                                       'PMT 暗计数本该与波长无关，出现 %.1f× 的起伏说明「光还在进来」。'
                                       '请重测并确认：①放电电源彻底关掉（拨回 Local，'
                                       '等离子体自己在发光）②光纤收光端用黑胶带封死'
                                       '③单色仪入口缝隙堵严。' % ratio})
        if outliers:
            emit({'t': 'issue', 'msg': '　　可疑波长（暗值超中位 5 倍）：%s'
                                       % '、'.join('%.0fnm(%.0f)' % o for o in outliers[:8])})
        # ⚠️ emit(obj) 只接受【一个】参数（2026-10-07 修）：写成 emit({...}, tag='ok')
        #    会抛 TypeError，导致整段收尾事件发不出去、界面只显示"命令异常"。
        #    日志级别要写进 dict 里的 'tag' 键（见下一行的写法）。
        emit({'t': 'log', 'msg': '暗本底扫描基线：%d 点，%.1f → %.1f nm，均值 %.0f cps%s'
                                 % (len(rows), rows[0][0], rows[-1][0], mean,
                                    '（平直度合格）' if flat else '（★ 平直度不合格）'),
              'tag': 'ok'})
        emit({'t': 'log', 'msg': '已写入 暗本底扫描基线.csv（用时 %.0f 秒）'
                                 % (time.time() - t0), 'tag': 'ok'})
        if arch_path:
            emit({'t': 'log', 'msg': '已另存带时间戳的副本 %s —— 不会被下次 darkscan 覆盖'
                                     % os.path.basename(arch_path), 'tag': 'ok'})
        emit({'t': 'log', 'msg': '之后波长扫描把「暗本底」选成「扣扫描基线」就会逐点扣它',
              'tag': 'ok'})
        emit({'t': 'log', 'msg': '══' * 29})
        # ★ 2026-10-08：被中止时这条基线是**半条**，但它照样覆盖了正式文件
        #   （中止的语义就是"已采到的保留"）。不静默：明说这次写了半条。
        if aborted:
            emit({'t': 'issue', 'msg': '★ 本次是「中止」：已采到的 %d 点照常写入正式基线，'
                                       '但它只覆盖 %.1f → %.1f nm（半条曲线）。'
                                       '不在范围内的波长会回退到定波长基线并标注 '
                                       'fixed-fallback —— 后续扫描请留意。'
                                       % (len(rows), rows[0][0], rows[-1][0])})
        emit({'t': 'baseline_scan', 'n': len(rows), 'mean': mean, 'ts':
              time.strftime('%Y-%m-%d %H:%M:%S'), 'wl_min': rows[0][0], 'wl_max': rows[-1][0],
              'flat': flat, 'ratio': round(ratio, 1), 'seg_ratio': round(seg_ratio, 1),
              'median': round(med, 1), 'min': round(vmin, 1), 'max': round(vmax, 1),
              'outliers': [(round(w, 1), round(c, 1)) for w, c in outliers[:12]],
              'tag': tag,
              'arch': (os.path.basename(arch_path) if arch_path else ''),
              'file': os.path.basename(csv_path),
              'aborted': aborted, 'terminated': False})
        log_to_file('暗本底扫描基线 %d 点 %.0f→%.0f nm 均值 %.0f cps%s'
                    % (len(rows), rows[0][0], rows[-1][0], mean,
                       ('（tag=%s）' % tag) if tag else ''))

    # ================================================================
    #  统一模式控制（★ 2026-10-20）
    #
    #  改造前的问题（四个模式 × 五类任务的组合里踩出来的）：
    #    ① trig_mode 只是"登记标签"，**完全不进采集路径** —— 选了模式 A，
    #       程序照样用 AUX1 自触发采，数据头却写"触发=A"，数据头与数据互相矛盾；
    #    ② hv 判据在 do_scan / do_tscan 各抄一份、口径近似但不同；
    #       do_darkbase / do_darkscan **一份都没有**（暗本底可能测在 HV=0 上，
    #       存进基线后拿去扣工作点数据，cond_diff 只提醒不拦，极易被无视）；
    #    ③ 每个任务各自 `sp_optics.acq_mode()` 现读一次盘 ⇒ 任务中途改配置会
    #       出现"同一份数据两套口径"；
    #    ④ 模式值非法（大小写 / 拼错 / 多空格）被 `acq_mode()` 静默回退默认，
    #       判据全程用错且不报错。
    #
    #  现在的强制顺序：**确认并写入模式 → 严格校验 → 拍快照 → 才准进采集**。
    #  所有产数据的任务第一行都调 `_task_mode_begin()`，判据一律走快照。
    # ================================================================
    def _mode_now(self):
        """当前生效模式 → (trig, hv)。任务内用快照，任务外读盘。"""
        if getattr(self, 'mode_locked', False):
            return self.trig_mode, self.hv_mode
        try:
            t, h, _bad = sp_optics.acq_mode_strict()
        except Exception:                                # noqa: BLE001
            t, h = sp_optics.TRIG_DEFAULT, sp_optics.HV_DEFAULT
        return t, h

    def _hv_mode_strict(self):
        """**高压写入专用**的模式判定 → 'local' / 'remote' / 'unknown'。

        ★ 2026-12-14（第二轮审查 4.1）：高压通道不能沿用 `_mode_now()` 的
          「读不到就给默认」。`acq_mode_strict()` 的返回值永远是合法模式，
          但它的第三项 `bad` 非空就说明配置有问题（缺字段/值非法/拼错），
          此时拿到的 'remote' 是**回退值**而不是确认值 —— 对高压来说
          「不确定」必须按「拒绝」处理，否则就是 fail-open：
          配置坏了 → 默认 remote → 允许程序加压。

          返回值只有三种，任何异常/问题/野值都归 'unknown'，
          由 `sp_hv.hv_guard` 决定「未知模式下非零写入一律拒绝、只放行归零」。
        """
        if getattr(self, 'mode_locked', False):
            h = (self.hv_mode or '').strip().lower() if isinstance(self.hv_mode, str) else ''
            return h if h in ('local', 'remote') else 'unknown'
        try:
            _t, h, bad = sp_optics.acq_mode_strict()
        except Exception:                                # noqa: BLE001
            return 'unknown'
        if bad:
            return 'unknown'
        h = (h or '').strip().lower() if isinstance(h, str) else ''
        return h if h in ('local', 'remote') else 'unknown'

    def _task_mode_begin(self, what, hard_on_unregistered=False):
        """★ 模式闸门：确认 → 校验 → 拍快照。返回 True 才准继续。

        必须排在 seq0/term0 之后、`hv_manual` 赋值之后、任何 `_meta_line()`
        / `_cond_now()` 之前 —— 那两个要按本次生效模式决定数据头写什么。

        `hard_on_unregistered=True`：Local 且未登记实际高压 → 直接中止
        （波长标定用：标定要拿真实信号做基准，HV 不可信的结果是废的）。
        其余任务沿用 fun 2026-10-07 定的口径：**只提醒不拦**。
        """
        try:
            t, h, bad = sp_optics.acq_mode_strict()
        except Exception as e:                           # noqa: BLE001
            t, h = sp_optics.TRIG_DEFAULT, sp_optics.HV_DEFAULT
            bad = [u'模式读取失败：%r' % (e,)]
        self.trig_mode, self.hv_mode = t, h
        self.mode_locked = True
        self.mode_bad = list(bad)
        # ★ 2026-11-20：记录间隔的提示每任务只说一次（A 档改成自适应后，
        #   现场需要一条"这一次到底等了多久"的凭据，但不能每点刷屏）。
        self._gap_note_done = False
        # ★ 2026-10-20：标定表 / 基线也在这里拍一次（与模式快照同一处、同一原则）。
        #   放在"模式看不懂就返回 False"之后 ⇒ 任务真的会跑才拍。
        try:
            self.wlcal_snap = wl_cal.snapshot()
        except Exception as _wle:                # noqa: BLE001
            self.wlcal_snap = {
                'schema': 'wlcal-snapshot/1', 'sha256': None,
                'data': {}, 'updated': None,
                'issues': ['snapshot_exception: %r' % (_wle,)],
                'fallback': True, 'reliable': False,
                'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            }
        if not self.wlcal_snap.get('reliable', True):
            _wli = self.wlcal_snap.get('issues') or ['未知错误']
            emit({'t': 'issue', 'code': 'wlcal_snapshot_unreliable',
                  'msg': u'★ 波长标定快照不可靠 → %s不启动（不会拿回退标定冒充正常数据）：%s'
                         % (what, '；'.join(str(x) for x in _wli))})
            business_summary(False, 'wlcal_snapshot_unreliable', data_valid=False)
            return False
        if self.wlcal_snap.get('fallback'):
            emit({'t': 'issue', 'severity': 'warn', 'code': 'wlcal_default_fallback',
                  'msg': u'波长标定表文件不存在/缺失段 → 本次已使用内置默认表；'
                         u'CSV 头/meta 会记录 fallback=true 与快照 SHA'})
        elif self.wlcal_snap.get('issues'):
            emit({'t': 'issue', 'severity': 'warn', 'code': 'wlcal_snapshot_issues',
                  'msg': u'波长标定快照有问题（已如实写入 meta）：%s'
                         % '；'.join(str(x) for x in self.wlcal_snap['issues'])})
        self._bg_cache = {}
        self._bg_sha = {}   # ★ P1-27：实际读进来的基线哈希
        self._bg_applied = {}   # ★ 4.7：本次任务真的扣减过的基线（按 kind）

        if bad:
            # 模式看不懂 ⇒ 不知道该按哪套判据跑 ⇒ 一律不启动。
            # "替人选一个默认值然后照跑"是最坏的结果：错还错得悄无声息。
            for m in bad:
                emit({'t': 'issue',
                      'msg': u'★ %s\n'
                             u'   程序只能按 触发=%s / 增压=%s 处理，但那是「替你选的」，'
                             u'不是你登记的 —— 模式错了判据就全错（Local 下拿 AUX2 当高压、'
                             u'B 下把时间轴当真零点）。\n'
                             u'   请到「工作模式」页重新确认，或用 mode:trig=B,hv=local 显式设置。'
                             % (m, t, h)})
            emit({'t': 'issue', 'msg': u'采集模式未确认 → %s不启动' % what})
            return False

        _trig_note = ('内部自触发，时间轴无物理零点' if t == 'B'
                      else '外部 TTL 边沿触发')

        # ★★ 2026-11-10：触发沿必须与程序发脉冲的方向配套（**仅模式 B**）。
        #   方向反了的表现是「永远触发不了，而且什么错都不报」——每点都白等到
        #   超时窗结束、数据全空（09-21 踩过一次）。只在任务开始时查一次：
        #   每点查要多花 10 ms × 几百个点。
        # ★★ 2026-11-11（S2/U1）：模式 A 下程序**不发 AUX1**，TRSL 该取什么
        #   由外部 TTL 源的极性决定（正脉冲 TRSL=0 / 负脉冲 TRSL=1），
        #   而外部源极性程序读不到 ⇒ 不能拿 sp_std.TRIG_SLOPE（B 档波形方向）
        #   去比设备值，比了会把人指向「恢复 SR430 标准值」这个错误方向。
        #   A 档改为只提醒不拦：发一条带 code 的人工核对提示。
        if t == 'A':
            emit({'t': 'issue',
                  'code': 'ext_trig_polarity_unconfirmed', 'severity': 'warn',
                  'msg': u'模式 A（外部 TTL）：程序读不到外部触发源的极性，'
                         u'无法自动核对设备 TRSL/TRLV，请人工确认。'
                         u'正脉冲（TTL 5 V）用 TRSL=0 且 TRLV 设 +1~+2 V；'
                         u'负脉冲用 TRSL=1 且 TRLV 设 -0.2 V；'
                         u'脉冲须跨越触发电平才有边沿。'
                         u'设错会让时间零点整体偏移且不报错。'})
        elif self.gpib_ok and self.g is not None:
            try:
                _ts = self.qy('TRSL?', timeout=10)
                _ts = int(float(_ts)) if _ts not in (None, '') else None
            except (TypeError, ValueError):
                _ts = None
            if _ts is not None and _ts != sp_std.TRIG_SLOPE:
                emit({'t': 'issue',
                      'code': 'trig_slope_mismatch', 'severity': 'err',
                      'msg': (u'★ 触发沿不一致：设备 TRSL=%d（%s），程序按 TRSL=%d（%s）'
                              u'发 AUX1 %g → %g。方向反了会「永远触发不了且不报错」。\n'
                              u'   请到「维护 → 恢复 SR430 标准值」写一次，'
                              u'或手动发 TRSL %d。'
                              % (_ts, u'下降沿' if _ts == 1 else u'上升沿',
                                 sp_std.TRIG_SLOPE,
                                 u'下降沿' if sp_std.TRIG_SLOPE == 1 else u'上升沿',
                                 sp_std.TRIG_PULSE_PRE, sp_std.TRIG_PULSE_POST,
                                 sp_std.TRIG_SLOPE))})

        if h == 'local':
            # ★ 2026-10-20（fun）：切到 Local 时登记过的"实际高压"已落盘 ——
            #   任务里没显式带 hv_manual 就用它（抄进任务内快照，中途改盘不影响本次，
            #   与 mode_locked 同一原则）。显式带的值优先（现场临时改过电位器时用）。
            if not self.hv_manual and not getattr(self, 'hv_manual_given', False):
                try:
                    _reg = sp_optics.get_hv_manual()
                except Exception:                        # noqa: BLE001
                    _reg = None
                if _reg is not None:
                    self.hv_manual = float(_reg)
                    # 盘上的登记值（含 0 V）已抄进本次快照 ⇒ 不再回退去读盘
                    self.hv_manual_given = True
            hvm = self._hv_manual_eff()
            _hv_given_now = getattr(self, 'hv_manual_given', False)
            if hvm:
                emit({'t': 'log', 'msg': u'本次模式：触发=%s（%s）｜增压=local，'
                                         u'实际高压已登记 %.0f V' % (t, _trig_note, hvm)})
            elif _hv_given_now:
                # ★ 2026-10-28：显式登记 0 V = 本次没加高压。要明说，不能落进
                #   "未登记"那套措辞里（那会让人以为只是忘了登记）。
                if hard_on_unregistered:
                    emit({'t': 'issue',
                          'msg': u'增压方式 = Local，本次登记高压「0 V（未加高压）」 → '
                                 u'%s不启动。\n'
                                 u'   请先把面板高压打开、读到位再重新登记，例如 '
                                 u'hv_manual=-1000' % what})
                    return False
                emit({'t': 'log', 'msg': u'本次模式：触发=%s（%s）｜增压=local，'
                                         u'登记高压 0 V（未加高压）' % (t, _trig_note)})
            elif hard_on_unregistered:
                emit({'t': 'issue',
                      'msg': u'增压方式 = Local（面板电位器手动）：程序读不到面板上的真实高压，'
                             u'而%s必须有可信的高压值。\n'
                             u'   请带上本次面板实际读数重跑，例如：\n'
                             u'     wlcal:253.65,2.0,0.1,hv_manual=-1000\n'
                             u'   （GUI 会弹框登记；不登记不启动 —— 宁可不跑，也不拿 AUX2 '
                             u'残留假数放行、写进数据头）' % what})
                return False
            else:
                # ★ 措辞被用例 19f 钉住，别改：「程序读不到真实高压」「残留值」「不可信」
                #   是三句必须到位的话；同时**绝不能**出现"无增益"（那会让人以为
                #   真没加高压）或"条件正常"（那是假的安心）。
                # ★ 2026-10-23：这里**不再显示 AUX2 的那个数** —— Local 下
                #   把残留值印在屏幕上，早晚会有人把它当成"当前高压"。
                emit({'t': 'issue',
                      'msg': u'★ 增压方式登记为「Local（面板电位器手动）」：程序读不到真实高压，'
                             u'AUX2 那条线上的读数只是「残留值」、不可信，不能当高压用。\n'
                             u'   而本次「没有登记」实际高压 → 数据头里的 HV 同样不可信，'
                             u'事后无法判断两份数据能不能互比。\n'
                             u'   （界面在 Local 模式下会强制登记；脚本直连请带 hv_manual=<V>）'})
        else:
            if self.hv_manual:
                # ★ 原来这里完全静默：用户以为登记了，数据头里根本没有。
                emit({'t': 'issue',
                      'msg': u'★ 增压方式 = remote：本次带的 hv_manual=%.0f 已被忽略 —— '
                             u'Remote 下高压由程序经 AUX2 设定并读回，以实测值为准。'
                             % self.hv_manual})
            emit({'t': 'log', 'msg': u'本次模式：触发=%s（%s）｜增压=remote（高压经 AUX2 设定并读回）'
                                     % (t, _trig_note)})
        if t == 'A':
            emit({'t': 'issue',
                  'msg': u'★ 触发 = 模式 A（外部 TTL）：本次采集「不再发 AUX1 门控脉冲」，'
                         u'改等外部触发边沿（自触发的 ±5 V 方波会与外部 TTL 抢同一根线）。\n'
                         u'   若外部 TTL 没接好，每点都会等到超时判失败 —— 那是「正确的失败」，'
                         u'比用自触发造一条看起来正常、其实没有物理零点的时间轴好。\n'
                         u'   已真机验证：正脉冲/上升沿、1 Hz、nrec≤10；负脉冲与更高频率未验，'
                         u'仍不可用于寿命/时间分辨结论。'})
        return True

    def _aux2_hv(self):
        """读 AUX2 并换算成高压（V，负值）；**读不到 / 读失败返回 None**。

        ★ 2026-10-20：GPIB 读本身可能失败（掉线、被别的进程占用、仪器无响应），
          而它只用在**判据**上 —— 判据不该把整个采集任务带崩。
          读不到就当"高压不可信"，由 _hv_preflight 把话说出来。
        ★ 2026-10-23：失败返回 **None 而不是 0.0** —— 0.0 会被判成
          "高压已归零"（另一回事），把"读不到"和"确实没加高压"混成一件事。
        """
        try:
            a = self.fv('AUX2?')
        except Exception:                            # noqa: BLE001
            return None
        if a is None:
            return None
        return -abs(a) * HV_SCALE

    def _hv_preflight_auto(self, what):
        """按**模式**取高压并判前置（Local 下不去读 AUX2）。

        ★ 2026-10-23：Local（面板手动）下 AUX2 与实际高压无关，读它既没用
          又容易把残留值当成真值 —— 不读比读了再忽略更不容易出错。
        """
        _hv = None if self.hv_mode == 'local' else self._aux2_hv()
        return self._hv_preflight(_hv, what)

    def _hv_preflight(self, hv_aux2, what):
        """统一高压前置判据 → (高压可信?, 生效高压 or None)。

        · Local  → 只认登记值；没登记就是不可信（提示已由 _task_mode_begin
                   统一给过，这里不重复刷屏）。
        · Remote → AUX2 实读；读不到 = **未知**（不是 0 V）；
                   <800 V 报"未达工作点"（提醒不拦，fun 2026-10-07）。
        """
        if self.hv_mode == 'local':
            hvm = self._hv_manual_eff()
            return (bool(hvm), (hvm or None))
        if hv_aux2 is None:
            # ★ 2026-10-23：AUX2 读失败 ⇒ 高压**未知**。不能报"0 V 未加高压" ——
            #   那会把"读不到"说成"确实没加高压"，用户会去拧电位器（错方向）。
            emit({'t': 'issue', 'msg': u'★ 高压未知：AUX2? 读失败 —— 这是「读不到」，'
                                       u'不是「没高压」。%s请检查 GPIB 连接后重试。' % what})
            return (False, None)
        hv = -abs(hv_aux2) if hv_aux2 is not None else 0.0
        # ★ 2026-10-20：阈值取 sp_optics.HV_LOW_V（唯一来源），不再这里写 800
        if abs(hv) < sp_optics.HV_LOW_V:
            emit({'t': 'issue', 'msg': u'★ 高压=%.0f V（未达工作点 −1000 V）—— %s继续，'
                                       u'但 PMT 无增益，测到的基本是暗噪声/杂散光；'
                                       u'「这批数据不能与有高压的测量互相比较」。'
                                       u'若本意是测等离子体，请先加高压。' % (hv, what)})
            emit({'t': 'log', 'msg': u'（要测暗本底或杂散光时，无高压扫描正是对的；'
                                     u'只是别拿它和带高压的数据放一起比）'})
            return (False, hv)
        return (True, hv)

    def _hv_snapshot(self):
        """生效高压的**唯一取数口径** → (高压 V or None, 来源, AUX2 原始读数 or None)。

        ★ 2026-10-23（fun）：单元测试 / 集成测试 / 数据头 / 基线核对都得按模式取数。
          Local（面板电位器手动）下 AUX2 与实际高压无关 —— 旧代码照读 AUX2，
          把面板 −1000 V 报成"−0 V 未加高压"；反过来残留值也可能被当成真的。
          Remote 下才读 AUX2；Local 下只认人工登记值，未登记就是 None（未知）。
          ⚠ "读不到"绝不能折成 0 V（那是"没加高压"，是另一回事）。
        """
        try:
            _t, h = self._mode_now()
        except Exception:                            # noqa: BLE001
            h = sp_optics.HV_DEFAULT
        if h == 'local':
            # 任务内优先用本次登记（hv_manual 快照），任务外读盘
            reg = None
            if getattr(self, 'mode_locked', False):
                if getattr(self, 'hv_manual_given', False):
                    # ★ 显式登记（含 0 V = 未加高压）优先，不回退盘上旧值
                    reg = (-abs(float(self.hv_manual))) if self.hv_manual else 0.0
                else:
                    reg = self._hv_manual_eff() or None
            if reg is None:
                try:
                    reg = sp_optics.get_hv_manual()
                except Exception:                    # noqa: BLE001
                    reg = None
            hv, src = sp_optics.hv_effective(h, None, reg)
            return hv, src, None
        a = None
        if self.gpib_ok:
            try:
                a = self.fv('AUX2?')
            except Exception:                        # noqa: BLE001
                a = None
        hv, src = sp_optics.hv_effective(h, a, None)
        return hv, src, a

    def _hv_known(self):
        """按当前增压方式取"高压是多少" → (V 或 None, 来源)。"""
        hv, src, _aux = self._hv_snapshot()
        return hv, src

    def _hv_manual_set(self, v):
        """任务内登记本次实际高压 → 同时记下"是否显式给了"。

        `None` = 本次没给（沿用盘上登记值）；`0` = 明确登记"未加高压"。
        两者不能混：混了就会拿盘上的旧值顶替"这次没加高压"（2026-10-28 现场）。
        """
        if v is None:
            self.hv_manual = 0.0
            self.hv_manual_given = False
            return
        self.hv_manual = float(v or 0.0)
        self.hv_manual_given = True

    def _hv_manual_eff(self):
        """本次**生效**的人工登记高压（V，负值）；0.0 = 没有可用登记值。

        ★ 2026-10-10（fun）：仅当增压方式登记为 `local`（面板电位器手动）时才认它 ——
          那种情况下程序既设不动也读不到高压，数据头里的 HV 只是 AUX2 残留值。
          Remote 模式下高压由程序经 AUX2 设定并读回，实测值才是真的，
          登记值没有意义（也不该覆盖实测值）。
        ★ 2026-10-20：增压方式改从**模式快照**取（任务内），不再每次现读 json ——
          否则同一任务里前半段认登记值、后半段不认，数据头与判据会打架。
        """
        if self._mode_now()[1] != 'local':
            return 0.0
        try:
            v = float(self.hv_manual or 0.0)
        except (TypeError, ValueError):
            return 0.0
        return (-abs(v)) if v else 0.0

    def _mono_snapshot(self):
        """单色仪状态读取 + 每个查询的 SDK 返回码（P1-15）。

        ★ 旧实现调用各类 Shamrock 查询函数后直接拿输出写头/meta，**从不核对 rc**：
          通信失败时 ctypes 输出缓冲区仍是初始 0 ⇒ "光栅 0 / 滤光片 0 / 缝 0"
          被当成实测值落盘。现在 rc≠SHAMROCK_OK 的字段**不进条件**，
          返回码原样记进 facts，meta/质量报告都能看出是"读不到"。
        """
        out, rc = {}, {}
        if not getattr(self, 'sham_ok', False):
            return out, rc
        calls = (
            ('grating', 'ShamrockGetGrating', ctypes.c_int, ()),
            ('wl', 'ShamrockGetWavelength', ctypes.c_float, ()),
            ('filter', 'ShamrockGetFilter', ctypes.c_int, ()),
            ('flipper2', 'ShamrockGetFlipperMirror', ctypes.c_int, (2,)),
            ('slit', 'ShamrockGetAutoSlitWidth', ctypes.c_float, (1,)),
        )
        for key, name, typ, extra in calls:
            val = typ()
            try:
                _args = (0,) + tuple(extra) + (ctypes.byref(val),)
                _rc = int(getattr(self.cif, name)(*_args)) & 0xFFFFFFFF
            except Exception as e:                    # noqa: BLE001
                rc[key] = 'exception:%s' % type(e).__name__
                continue
            rc[key] = _rc
            if _rc == SHAMROCK_OK:
                out[key] = int(val.value) if typ is ctypes.c_int else float(val.value)
        return out, rc

    def _capture_measurement_facts(self):
        """一次性采集本次任务的**原始事实** —— CSV 头与 meta 的唯一数据源。

        ★ 2026-12-16（第三轮审查 P0-04）：旧实现把"冻结"放在两个已经生成
          的结果上：`_meta_line()` 和 `_meta_dict()` 各自现读仪器状态、磁盘
          标定与基线哈希。任务中途换标定表，头和 meta 就指向不同版本 ——
          这是"伪单一数据源"。现在取数只在这里发生一次；两个渲染函数都是
          纯函数，不再碰仪器和磁盘。失败记成未知（None / '?'），不拿 0 冒充实测值。
        """
        f = {'ts': time.strftime('%Y-%m-%d %H:%M:%S')}
        # ---- 高压：唯一口径 _hv_snapshot（值与来源同时取）----
        try:
            hv, hv_src, aux2 = self._hv_snapshot()
        except Exception:                        # noqa: BLE001
            hv, hv_src, aux2 = None, 'unknown', None
        f['hv'], f['hv_src'], f['aux2_raw'] = hv, hv_src, aux2
        # ---- 单色仪：头写全部字段，条件字典只用 grating/filter/flipper2/slit ----
        # ★ P1-15：每个字段核对 SDK rc，失败不拿初始 0 冒充实测值。
        mono, mono_rc = self._mono_snapshot()
        f['mono'], f['mono_rc'] = mono, mono_rc
        # ---- 人工登记项（程序读不到，只登记原值 + 登记时间）----
        try:
            f['exit_slit'] = sp_optics.exit_slit_text() or ''
        except Exception:                        # noqa: BLE001
            f['exit_slit'] = ''
        try:
            f['exit_slit_updated'] = (sp_optics.load().get('updated') or '')
        except Exception:                        # noqa: BLE001
            f['exit_slit_updated'] = ''
        try:
            f['trig_mode'], f['hv_mode'] = self._mode_now()
        except Exception:                        # noqa: BLE001
            f['trig_mode'] = sp_optics.TRIG_DEFAULT
            f['hv_mode'] = sp_optics.HV_DEFAULT
        try:
            f['trig_hz'] = float(getattr(self, '_task_trig_hz', 0.0) or 0.0)
        except (TypeError, ValueError):
            f['trig_hz'] = 0.0
        # ---- BWTH / 鉴别器（一次问答，头写原值、conditions 写整数）----
        try:
            f['bwth_raw'] = (self.qy('BWTH?') if self.gpib_ok else None) or '?'
        except Exception:                        # noqa: BLE001
            f['bwth_raw'] = '?'
        try:
            f['disc'] = self._disc_cond()
        except Exception:                        # noqa: BLE001
            f['disc'] = {}
        # ---- 标定：唯一快照（P0-04）。任务已拍过就直接复用，绝不再 load 第二次 ----
        _wl_snap = getattr(self, 'wlcal_snap', None)
        if not (isinstance(_wl_snap, dict)
                and isinstance(_wl_snap.get('data'), dict)):
            try:
                _wl_snap = wl_cal.snapshot()
            except Exception as _wle:            # noqa: BLE001
                _wl_snap = {
                    'schema': 'wlcal-snapshot/1', 'sha256': None,
                    'data': {}, 'updated': None,
                    'issues': ['snapshot_exception: %r' % (_wle,)],
                    'fallback': True, 'reliable': False,
                    'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                }
        f['wlcal_snapshot'] = _wl_snap
        f['wlcal_data'] = _wl_snap.get('data') or {}
        f['wlcal_updated'] = ((f['wlcal_data'].get('updated') or '?') or '?')
        f['wlcal_sha'] = (_wl_snap.get('sha256') or '?')
        # ---- 基线：优先任务实际加载的字节哈希（把 CSV 头/meta 两套口径统一）----
        f['baseline_sha'] = {
            'scan': (self._bg_sha.get('scan')
                     or sp_paths.file_sha1(os.path.join(BASE, sp_baseline.SCAN_NAME)) or '-'),
            'fixed': (self._bg_sha.get('fixed')
                      or sp_paths.file_sha1(os.path.join(BASE, sp_baseline.FIXED_NAME)) or '-'),
        }
        # ---- 其余溯源字段 ----
        try:
            f['version'] = sp_paths.version_text()
        except Exception:                        # noqa: BLE001
            f['version'] = None
        f['serial'] = ((self.mono_caps or {}).get('serial') or '?')
        f['operator'] = (os.environ.get('USERNAME')
                         or os.environ.get('USER') or '?')
        f['caps'] = self.mono_caps or {}
        f['rec_window'] = self.rec_window
        f['software'] = {'read_mode': SCAN_READ_MODE, 'bwth': self.bwth,
                         'nbins': NBINS,
                         'rec_window_s': round(float(self.rec_window), 6)}
        f['conditions'] = self._conditions_from_facts(f)
        f['baseline_used'], f['baseline_applied'] = self._baseline_flags()
        return f

    def _baseline_flags(self):
        """当前基线标记 → (used, applied)；读到过 ≠ 真的扣过，两个口径分开。"""
        sha = getattr(self, '_bg_sha', {}) or {}
        applied = getattr(self, '_bg_applied', {}) or {}
        return ({'scan': bool(sha.get('scan')), 'fixed': bool(sha.get('fixed'))},
                {'scan': bool(applied.get('scan')),
                 'fixed': bool(applied.get('fixed'))})

    def _baseline_runtime(self):
        """扫描**结束时**的基线使用情况，供 meta 最终记录。

        开始时冻结的是测量条件，不是"最终用了哪份基线"——P1-12 要求两者分开。
        """
        used, applied = self._baseline_flags()
        return {'baseline_used': used, 'baseline_applied': applied}

    def _conditions_from_facts(self, f):
        """从原始事实派生条件字典 —— `_cond_now()` 与 meta.conditions 共用一份推导。"""
        d = {}
        if f.get('hv') is not None:
            d['hv'] = round(f['hv'], 1)
        m = f.get('mono') or {}
        if 'grating' in m:
            d['grating'] = str(m['grating'])
        if 'filter' in m:
            d['filter'] = str(m['filter'])
        if 'flipper2' in m:
            d['flipper2'] = str(m['flipper2'])
        if 'slit' in m:
            d['slit_um'] = '%.1f' % float(m['slit'])
        d['exit_slit'] = f.get('exit_slit') or ''
        bw = f.get('bwth_raw')
        if bw not in (None, '?'):
            try:
                d['bwth'] = str(int(bw))
            except (TypeError, ValueError):
                pass
        d.update(f.get('disc') or {})
        d['wl_cal'] = str(f.get('wlcal_updated') or '').replace(' ', 'T')
        d['trig_mode'] = f.get('trig_mode')
        d['hv_mode'] = f.get('hv_mode')
        return d

    def _cond_now(self):
        """采集**当前**测量条件 → dict（读不到的项不出现）。

        与数据头同源：直接走原始事实采集器，不再维护第二份条件推导。
        """
        return self._capture_measurement_facts()['conditions']

    def _render_meta_line(self, title, f):
        """从原始事实渲染数据头文本 —— 纯函数，不读仪器也不读磁盘。"""
        parts = [title, f['ts']]
        _hv_now, _hv_src, _aux2_raw = f.get('hv'), f.get('hv_src'), f.get('aux2_raw')
        # Local 下 AUX2 与实际高压无关：读不到就不写 HV=，未知 ≠ 0 V
        if _hv_src == 'local_registered':
            if _hv_now:
                parts.append('HV=%.0fV(人工登记,Local手动增压)' % _hv_now)
            else:
                parts.append('HV=0V(人工登记,未加高压)')
        elif _hv_src == 'remote_aux2':
            parts.append('HV=%.0fV(AUX2=%.3f)' % (_hv_now, _aux2_raw))
        parts.append('高压来源=%s' % sp_optics.hv_source_text(_hv_src))
        _m = f.get('mono') or {}
        if _m:
            parts.append('grating=%d wl=%.1fnm filter=%d flipper2=%d slit=%.1fum'
                         % (_m['grating'], _m['wl'], _m['filter'],
                            _m['flipper2'], _m['slit']))
        # 出口手动狭缝：只登记刻度原值 + 登记时间，绝不换算成 µm
        _es = f.get('exit_slit') or ''
        _ok_es, _es = sp_paths.valid_exit_slit(_es)
        if not _ok_es:
            emit({'t': 'issue',
                  'msg': u'出口缝登记值含非法字符，数据头按"未登记"处理：%s' % _es})
            _es = ''
        if _es and f.get('exit_slit_updated'):
            _es = '%s（登记于 %s）' % (_es, f['exit_slit_updated'])
        parts.append('出口缝刻度=%s' % (_es if _es else '未登记'))
        _tm, _hm = f.get('trig_mode'), f.get('hv_mode')
        parts.append('触发=%s(人工登记) 增压=%s(人工登记)' % (_tm, _hm))
        parts.append('时间轴=%s' % sp_optics.TRIG_TIME_AXIS_TEXT.get(_tm, u'未知'))
        if _tm == 'A':
            _thz = f.get('trig_hz') or 0.0
            if _thz > 0:
                parts.append('触发频率=%.6gHz(人工登记)' % _thz)
            else:
                parts.append('触发频率=未登记')
        if _hm == 'local':
            if _hv_src == 'local_registered':
                parts.append('高压=Local手动增压；上列HV为操作者登记的本次实际值(非程序读取)')
            else:
                parts.append('高压=Local手动增压,程序读不到,且未登记实际高压 '
                             u'⇒ 未写 HV 值(未知≠0 V)；上列HV不可信')
        parts.append('BWTH=%s bins=%d window=%.3fs'
                     % (f.get('bwth_raw') or '?', NBINS, f.get('rec_window')))
        _dc = f.get('disc') or {}
        if _dc:
            parts.append('DCLV=%s DCSL=%s TRLV=%s TRSL=%s'
                         % (_dc.get('dclv', '?'), _dc.get('dcsl', '?'),
                            _dc.get('trlv', '?'), _dc.get('trsl', '?')))
        if f.get('wlcal_updated'):
            parts.append('wlcal=%s' % str(f['wlcal_updated']).replace(' ', 'T'))
        if f.get('version'):
            parts.append('ver=%s' % f['version'])
        parts.append('serial=%s' % f.get('serial'))
        if f.get('wlcal_sha'):
            parts.append('wlcal_sha=%s' % f['wlcal_sha'])
        _bs = f.get('baseline_sha') or {}
        parts.append('baseline_sha=%s/%s'
                     % (_bs.get('scan') or '-', _bs.get('fixed') or '-'))
        if f.get('operator'):
            parts.append('operator=%s' % f['operator'])
        return '  '.join(parts)

    #: meta.json 的 schema 版本。字段只增不改；改名必须升这个号。
    META_SCHEMA = 'spectro-meta/1'

    def _render_meta_dict(self, title, f, params=None):
        """从同一份原始事实渲染 meta.json —— 纯函数，字段 schema 不变。"""
        _sha = f.get('baseline_sha') or {}
        _wlc_cov = wl_cal.coverage(f['wlcal_data']) if f.get('wlcal_data') else None
        _wlsha = f.get('wlcal_sha')
        _sw = f.get('software') or {}
        _caps = f.get('caps') or {}
        _wlu = f.get('wlcal_updated')
        _wls = f.get('wlcal_snapshot') or {}
        return {
            'schema': self.META_SCHEMA,
            'written_at': f['ts'],
            'title': title,
            'data_file': None,                   # 由调用方填
            'software': {
                'version': f.get('version'),
                'read_mode': _sw.get('read_mode'),
                'bwth': _sw.get('bwth'),
                'nbins': _sw.get('nbins'),
                'rec_window_s': _sw.get('rec_window_s'),
            },
            'instrument': {
                'serial': _caps.get('serial') or None,
                'n_gratings': _caps.get('n_gratings'),
                'turret': _caps.get('turret'),
                # P1-15：状态查询rc（0=成功；其余/字符串=读不到，不当实测值）
                'mono_query_rc': f.get('mono_rc') or {},
            },
            'config': {
                # ★ rc44：与 CSV 头同源同形 —— 标定文件缺失时头里写 `?`，
                #   meta 也保留 `?`（不再一边 `?` 一边 null 互相矛盾）。
                'wlcal_sha': _wlsha,
                'wlcal_updated': _wlu,
                'wlcal_coverage': _wlc_cov,
                # ★ rc43（P0-04）：唯一快照的哈希/回退/可靠性随数据走。
                'wlcal_snapshot': ({
                    'schema': _wls.get('schema'),
                    'sha256': _wls.get('sha256'),
                    'updated': _wls.get('updated'),
                    'created_at': _wls.get('created_at'),
                    'fallback': bool(_wls.get('fallback')),
                    'reliable': bool(_wls.get('reliable', True)),
                    'issues': list(_wls.get('issues') or []),
                } if _wls else None),
                # ★ P1-19：锚点覆盖 / 独立验证 / 外推 / 未验证分开记。
                'wlcal_regions': (wl_cal.regions(f['wlcal_data'])
                                  if f.get('wlcal_data') else None),
                'baseline_sha': {
                    'scan': _sha.get('scan') if _sha.get('scan') != '-' else None,
                    'fixed': _sha.get('fixed') if _sha.get('fixed') != '-' else None,
                },
                'baseline_used': f.get('baseline_used')
                                 or {'scan': False, 'fixed': False},
                'baseline_applied': f.get('baseline_applied')
                                    or {'scan': False, 'fixed': False},
            },
            'operator': (f.get('operator') if f.get('operator') != '?' else None),
            'conditions': f.get('conditions') or {},
            'params': params or {},
        }

    def _meta_line(self, title, snap=None):
        """测量条件快照，写进数据文件头。

        `snap` 是任务启动时冻结的原始事实；传入则完全只读，不再现读仪器与磁盘。
        不传则现采一次再渲染（兼容旧调用方）—— 两个出口从此共用同一套渲染。
        """
        f = (snap or {}).get('facts')
        if f is None:
            f = self._capture_measurement_facts()
            if snap and snap.get('ts'):
                f['ts'] = snap['ts']
        return self._render_meta_line(title, f)

    def _meta_dict(self, title, params=None, snap=None):
        """与 `_meta_line` 同源的结构化快照（给 `<stem>.meta.json` 用）。

        只写不读：现有读数据的代码仍以 CSV 头为权威；meta.json 给外部工具和
        长期归档用（换台电脑、丢了说明书也能读懂这份数据怎么来的）。
        """
        f = (snap or {}).get('facts')
        if f is None:
            f = self._capture_measurement_facts()
            if snap and snap.get('ts'):
                f['ts'] = snap['ts']
        return self._render_meta_dict(title, f, params)

    def _freeze_snapshot(self, title):
        """任务启动时**采集一次原始事实**，再由它渲染 CSV 头和 meta.json。

        ★ 2026-12-16（第三轮审查 P0-04）：上一版只把时间戳传给 `_meta_line`，
          两个出口仍各自现读仪器/标定/基线哈希 —— 冻结的是结果不是事实。
          现在 `facts` 是唯一权威：采集中途换基线/标定/改接线都不影响本次任务。
          返回 ``{'ts','facts','line','meta'}``；meta 不带 params，由
          `_write_meta_json` 落盘时并入；baseline 使用记录在结束时再更新。
        """
        f = self._capture_measurement_facts()
        return {'ts': f['ts'], 'facts': f,
                'line': self._render_meta_line(title, f),
                'meta': self._render_meta_dict(title, f)}

    def _mark_meta_incomplete(self, data_path, why):
        """meta 写失败 → 数据保留，但落一个明确的"溯源不完整"旁证文件（P1-16）。

        CSV 一个字节都不改；旁证文件叫 `<stem>.meta.status.json`，下游想严格验收
        就查它，不查也不影响原有按 CSV/meta 读取的流程。
        """
        p = os.path.splitext(data_path)[0] + '.meta.status.json'
        d = {'data_file': os.path.basename(data_path),
             'meta_complete': False, 'marked_at': time.strftime('%Y-%m-%d %H:%M:%S'),
             'issues': [str(why)]}
        try:
            sp_optics.atomic_write_text(
                p, json.dumps(d, ensure_ascii=False, indent=1))
        except Exception:                            # noqa: BLE001
            pass
        emit({'t': 'issue', 'code': 'meta_write_failed',
              'msg': u'meta 写入失败：%s → 原始 CSV 保留，但本次溯源标记为不完整（%s）'
                     % (why, os.path.basename(p))})
        return p

    def _write_meta_json(self, data_path, title, params=None, snap=None):
        """同目录写 `<stem>.meta.json`；失败只记日志，**不影响数据本身**。

        snap 非空时直接用冻结快照，不再现读；params 仍由调用方给
        （扫描区间/点数等任务参数不属于"条件快照"）。
        """
        p = os.path.splitext(data_path)[0] + '.meta.json'
        try:
            if snap is not None:
                d = copy.deepcopy(snap['meta'])
                d['params'] = params or {}
            else:
                d = self._meta_dict(title, params)
            d['data_file'] = os.path.basename(data_path)
            sp_optics.atomic_write_text(
                p, json.dumps(d, ensure_ascii=False, indent=1))
            return p
        except Exception as e:                   # noqa: BLE001
            # ★ P1-16：不能再只记日志——数据保留，但必须明确标记溯源不完整。
            emit({'t': 'log',
                  'msg': u'meta.json 写入失败（不影响 CSV 本身）：%r' % (e,)})
            self._mark_meta_incomplete(data_path, repr(e))
            return None

    def _set_meta_quality(self, data_path, quality, runtime=None):
        """把扫描结束后的结构化质量摘要并入同目录 `<stem>.meta.json`。

        ★ 2026-12-15（D 阶段）：零计数/饱和/中止终止/逐点 QC 原来只在 CSV 尾注
          和 scan_done 事件里；机器读的 meta.json 里没有。这里**只追加 quality
          字段**，不改 CSV 9 列、不改已有字段 ⇒ 下游按列名取列照常。
        ★ 2026-12-16（第三轮审查 P1-11/12）：`runtime` 传入扫描**结束时**的基线
          使用情况 —— 开始时冻结的是"条件"，不是"最终用了哪份基线"，两者分开记。
        """
        mp = os.path.splitext(data_path)[0] + '.meta.json'
        try:
            with open(mp, 'r', encoding='utf-8') as f:
                d = json.load(f)
        except (OSError, ValueError) as e:
            # P1-16：meta 不在/读坏 ⇒ 质量信息无处可写，明确标记。
            self._mark_meta_incomplete(data_path, 'meta 读不到：%r' % (e,))
            return None
        if not isinstance(d, dict):
            self._mark_meta_incomplete(data_path, 'meta 顶层不是 JSON 对象')
            return None
        d['finished_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        d['quality'] = quality
        if runtime:
            cfg = d.setdefault('config', {})
            for key in ('baseline_used', 'baseline_applied'):
                if key in runtime:
                    cfg[key] = runtime[key]
        try:
            sp_optics.atomic_write_text(
                mp, json.dumps(d, ensure_ascii=False, indent=1))
            return mp
        except Exception as e:                   # noqa: BLE001
            emit({'t': 'log', 'msg': u'meta 质量字段写入失败（不影响数据）：%r' % (e,)})
            self._mark_meta_incomplete(data_path, 'quality: %r' % (e,))
            return None

    def _append_scan_provenance(self, data_path, snap, run_no, skipped,
                                phase='started', extra=None):
        """每次续扫/新建追加一条独立 provenance 记录（P1-18 / P1-04）。

        每轮写 `run_started` 与 `run_finished` 两条，结束记录带该轮**实际**
        扣背景情况、有效点数、失败/中止状态 —— 多轮续扫的最终 meta 不能
        代替每一轮自己的事实。
        """
        p = os.path.splitext(data_path)[0] + '.provenance.jsonl'
        f = (((snap or {}).get('facts') or {}))
        rec = {'run': run_no, 'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
               'phase': phase,
               'mode': 'resume' if run_no > 1 else 'new',
               'skipped_points': skipped,
               'version': f.get('version'),
               'hv': f.get('hv'), 'hv_src': f.get('hv_src'),
               'trig_mode': f.get('trig_mode'), 'hv_mode': f.get('hv_mode'),
               'bwth_raw': f.get('bwth_raw'),
               'wlcal_updated': f.get('wlcal_updated'),
               'wlcal_sha': f.get('wlcal_sha'),
               'wlcal_fallback': bool((f.get('wlcal_snapshot') or {})
                                      .get('fallback')),
               'wlcal_reliable': bool((f.get('wlcal_snapshot') or {})
                                      .get('reliable', True)),
               'wlcal_issues': list((f.get('wlcal_snapshot') or {})
                                    .get('issues') or []),
               'baseline_sha': f.get('baseline_sha') or {},
               'baseline_used': f.get('baseline_used') or {},
               'baseline_applied': f.get('baseline_applied') or {},
               'mono': f.get('mono') or {}, 'mono_query_rc': f.get('mono_rc') or {}}
        if extra:
            rec.update(extra)
        try:
            with open(p, 'a', encoding='utf-8') as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
            return p
        except OSError as e:                      # noqa: BLE001
            emit({'t': 'log',
                  'msg': u'续扫 provenance 写入失败（不影响数据）：%r' % (e,)})
            return None

    # ============================================================
    #  测量条件快照 与 基线条件比对（2026-10-08 fun 要求）
    #
    #  背景：暗本底基线是"在某个条件下量出来的一个数"。换了高压 / 狭缝 /
    #        光栅 / 出口缝刻度之后再拿旧基线去扣，扣出来的净值在物理上
    #        没有意义。在此之前程序只报"基线是几小时前测的"（age_h），
    #        **不比对条件** —— fun 明确要求补上这一条。
    #  口径：**只提醒、不拦**（与"扫描前置条件只提醒不拦"同一条纪律）。
    #        唯一的例外仍是高压严重不符时不再扣减（那是数据正确性问题，
    #        该分支原本就在 do_scan 里，见那里的注释）。
    # ============================================================

    def _disc_cond(self):
        """读 SR430 鉴别器/触发设置 → 条件字段（读不到的项不出现）。"""
        out = {}
        for cmd, key, kind in (('DCLV?', 'dclv', 'f4'), ('DCSL?', 'dcsl', 'i'),
                               ('TRLV?', 'trlv', 'f3'), ('TRSL?', 'trsl', 'i')):
            try:
                v = self.qy(cmd)
                if v is None:
                    continue
                out[key] = ('%.4f' % float(v)) if kind == 'f4' else (
                    ('%.3f' % float(v)) if kind == 'f3' else ('%d' % int(float(v))))
            except (TypeError, ValueError):
                continue
        return out

    def cond_diff(self, cond, now=None):
        """基线条件 vs 当前条件 → [(中文名, 基线值, 当前值), ...]；一致或无从比对 → []

        ★ "无从比对"（cond 空 / 某键两边没同时有值）**不在这里报** ——
          只报"两边都有值且确实不同"。否则会把"旧基线没记这个字段"
          误报成"条件不一致"，用户会被假警报搞麻木。
        ★ 2026-10-23：高压两侧都缺值时"无从比对"**必须说出来**
          （见 check_baseline_cond）—— "无从比对"≠"条件一致"。
        """
        if not isinstance(cond, dict) or not cond:
            return []
        if now is None:
            now = self._cond_now()
        out = []
        # 高压：口径与 do_scan 里既有那条校验保持一致（<20 V 视为未加高压；
        #       偏离 >150 V 才算不同）—— 两处用同一判据，免得互相打架。
        a, b = cond.get('hv'), now.get('hv')
        if a is not None and b is not None:
            try:
                a, b = float(a), float(b)
            except (TypeError, ValueError):
                a = b = None
            if a is not None and ((abs(a) < 20) != (abs(b) < 20)
                                  or abs(abs(a) - abs(b)) > 150):
                out.append(('高压', '%.0f V' % a, '%.0f V' % b))
        for key, name, unit in COND_FIELDS:
            ra, rb = cond.get(key), now.get(key)
            if ra is None or rb is None:
                continue
            if str(ra).strip() != str(rb).strip():
                u = (' ' + unit) if unit else ''
                out.append((name, '%s%s' % (ra, u), '%s%s' % (rb, u)))
        return out

    def check_baseline_cond(self, kind, b):
        """把基线条件与当前条件比一遍，不一致 → 红色 issue。返回差异条数。

        ★ 旧版本生成的基线没有 `cond` 字段 ⇒ 提示"**无法核对**"，
          而不是静默放行 —— 静默放行正是这次要修的问题本身。
        """
        if not b:
            return 0
        cond = b.get('cond') or {}
        if not cond and b.get('hv') is not None:
            cond = {'hv': b['hv']}      # 旧 fixed 基线单独存过 hv，至少能比这一项
        which = '扫描' if kind == 'scan' else '定波长'
        if not cond:
            emit({'t': 'issue',
                  'msg': '这份%s基线「没有记录测量条件」（旧版本生成的）→ 无法核对\n'
                         '   高压 / 入缝 / 光栅 / 滤光片 / 摆镜 / 出口缝刻度 / BWTH 是否与本次一致。\n'
                         '   建议在当前条件下重测一次基线，之后程序就能自动核对。' % which})
            return 0
        _now = self._cond_now()
        diffs = self.cond_diff(cond, _now)
        if diffs:
            emit({'t': 'issue',
                  'msg': '★ 暗本底基线是在「不同测量条件」下测的：%s\n'
                         '   条件不同的两套数据「不可相减」 —— 扣出来的净值可能为负或明显偏小。\n'
                         '   建议：在当前条件下重测基线，或把「暗本底」选成「不扣」。'
                         % '；'.join('%s %s → 现在 %s' % d for d in diffs)})
            return len(diffs)
        # ★ 2026-10-23：高压两侧有一侧没有可信值（Local 未登记 / AUX2 读失败）
        #   ⇒ **不能写"条件一致"** —— 那是在拿"没比过"冒充"比过且相同"。
        if cond.get('hv') is None or _now.get('hv') is None:
            emit({'t': 'log', 'msg': '基线条件核对：高压「无从比对」'
                                     '（一侧没有可信的高压值 —— Local 未登记实际高压 '
                                     '/ AUX2 读失败）；其余条件一致'})
            return 0
        emit({'t': 'log', 'msg': '基线条件核对一致（高压/入缝/光栅/滤光片/摆镜/出口缝刻度/'
                                 'BWTH/接线方式）'})
        return 0

    # ---------- 波长标定 ----------
    @staticmethod
    def find_peak(wls, counts, bg=0.0):
        """★ 2026-10-23：实现搬到 sp_peaks（纯模块），这里只做转发。

        以前 sp_worker 与 sp_wavelength_cal 各抄一份三点抛物线插值 —— 做
        「Hg 特征峰快检」时需要它，而快检的指标算法必然与波长标定共用同一套
        （否则同一个峰在两处算出两个 FWHM，谁都不敢信）。
        """
        return sp_peaks.find_peak(wls, counts, bg)

    @long_task
    def do_wlcal(self, center=253.65, span=2.0, step=0.1, hv_manual=None):
        # ★★ 控制序号第一行就拍（2026-10-08）—— 与其余长任务统一。
        #   原来只在扫描循环前拍 seq0、且只用裸 abort_seq 比对，**不认终止**。
        seq0 = self.abort_seq
        term0 = self.terminate_seq
        # ★ 2026-10-24（P0）：参数先归一 + 有界。旧代码里 step=0 会直接崩，
        #   span 很大时 n_point 无上限；更糟的是循环判据只有"有效点够不够"——
        #   设波长/读数持续失败时永远走不到终点，单色仪被无限驱动。
        try:
            center = float(center)
            span = abs(float(span))
            step = abs(float(step))
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': '波长标定参数不是数字（center/span/step）'})
            return
        if step <= 0 or span <= 0:
            emit({'t': 'issue', 'msg': '波长标定：span 与 step 必须 > 0'})
            return
        # ★ 2026-10-24（P0）：'nan' 能被 float() 接受，且所有比较都为 False ——
        #   不单独挡掉会在 int(round(nan)) 处抛 ValueError。
        if not (center == center and span == span and step == step):
            emit({'t': 'issue', 'msg': '波长标定参数不是有限数字'})
            return
        if center - span < sp_optics.WL_MIN or center + span > sp_optics.WL_MAX:
            emit({'t': 'issue', 'msg': '波长标定范围 %.2f~%.2f nm 超出单色仪量程 %g~%g nm'
                                       % (center - span, center + span,
                                          sp_optics.WL_MIN, sp_optics.WL_MAX)})
            return
        n_point = int(round(2 * span / step)) + 1
        if n_point > MAX_SCAN_POINTS:
            emit({'t': 'issue', 'msg': '波长标定点数 %d 超过上限 %d（span 太大或 step 太小）'
                                       % (n_point, MAX_SCAN_POINTS)})
            return
        # ★ 2026-10-19（fun）：Local 手动增压时登记「本次面板实际高压」——
        #   与 do_darkbase / do_scan 完全同一套机制（hv_manual）。
        #   位置约束：seq0/term0 之后、任何 _meta_line()/_cond_now() 之前；
        #   @long_task 装饰器负责进出任务时归零/恢复，防串味。
        #   ★ 标定为什么也必须登记：Local 面板控压时 AUX2 与真实高压无关，
        #     拿 AUX2 读数做前置判据 = 拿假数下结论（面板已到 −1000V 也会被
        #     误拒；AUX2 残留 7.24V 而面板在 −500V 会被误过），数据头的 HV
        #     同样是假数。详见 _hv_manual_eff() 的注释。
        try:
            self._hv_manual_set(hv_manual)
        except (TypeError, ValueError):
            self._hv_manual_set(None)
        # ★ 2026-10-09：监测在跑时拒绝（与 do_scan 同一道门禁）
        if self._monitor_busy():
            emit({'t': 'issue', 'msg': '光路监测正在运行 → 先停监测再做波长标定'
                                       '（两者都要独占 SR430 的采样通道）'})
            return
        if not (self.gpib_ok and self.sham_ok):
            emit({'t': 'issue', 'msg': '需要 SR430 与单色仪都在线才能标定'})
            return
        # ★ 2026-10-20：模式闸门走统一实现（原来这里是一份独立的分流代码）。
        #   波长标定是**唯一硬拒**的任务：hard_on_unregistered=True ——
        #   标定要拿真实信号做基准，高压不可信的结果就是废的，宁可不跑。
        if not self._task_mode_begin(u'波长标定', hard_on_unregistered=True):
            return
        # 前置检查
        gr = ctypes.c_int(0); self.cif.ShamrockGetGrating(0, ctypes.byref(gr))
        fp = ctypes.c_int(0); self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
        sw = ctypes.c_float(0); self.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
        # 高压：Remote 走 AUX2 实读、Local 走登记值 —— 分流在 _hv_preflight 里统一做，
        #   这里只取"生效高压"（Local 未登记的情况上面已硬拒，到不了这里）。
        _hv_ok, _hv_eff = self._hv_preflight_auto(u'波长标定')
        hv = _hv_eff if _hv_eff is not None else 0.0
        hv_registered = (self.hv_mode == 'local')
        bad = []
        # ★ 2026-10-19（fun）：光栅期望值按标定波长所在波段定，不再硬查"必须=1"——
        #   原口径只覆盖 UV，可见段谱线（Hg 546.07）永远标不了。
        #   规则与 do_scan 自动换栅同源：λ ≤ 575 nm 分界 → 光栅 1（闪耀 300）；
        #   λ > 分界 → 光栅 2（闪耀 850）。⚠ 方向不可反：短波配 UV 片、长波配
        #   近红外片，反了全程跑低效区，峰可能弱到测不到（标定对象直接消失）。
        _gr_want = 1 if center <= GRATING_CROSS_NM else 2
        if gr.value != _gr_want:
            bad.append('光栅=%d（应为 %d：标定线 λ=%.2f nm %s分界 %.0f nm，应配%s）'
                       % (gr.value, _gr_want, center,
                          '≤' if _gr_want == 1 else '>',
                          GRATING_CROSS_NM, GRATING_LABEL[_gr_want]))
        if fp.value != 1:
            bad.append('出口摆镜=%d（应为 1，否则光到不了 PMT）' % fp.value)
        if abs(sw.value - STD_SLIT) > 0.5:
            bad.append('狭缝=%.1f µm（应为 10）' % sw.value)
        # ★ rc75：标定表只对出口缝刻度 10 建立；非 10（或未登记）标出来的
        #   Δ 表会被日常扫描直接使用 ⇒ 标定任务这里**硬拒**，比扫描更严格。
        _es_cal = self._exit_slit_registered()
        try:
            _es_ok_cal = abs(float(_es_cal) - STD_EXIT_SLIT) < 1e-6
        except (TypeError, ValueError):
            _es_ok_cal = False
        if not _es_ok_cal:
            bad.append('出口缝刻度=%s（应为 %.0f；标定表只对 %.0f 建立）'
                       % (_es_cal or '未登记', STD_EXIT_SLIT, STD_EXIT_SLIT))
        if abs(hv) < sp_optics.HV_LOW_V:
            bad.append('高压=%.0f V（应在工作点 −1000 V）%s'
                       % (hv, '〔面板人工登记〕' if hv_registered else ''))
        if bad:
            for b in bad:
                emit({'t': 'issue', 'msg': '前置条件不满足：' + b})
            emit({'t': 'log', 'msg': '标定已中止（结果不可信）。修正后重试。'})
            return

        emit({'t': 'log', 'msg': '波长标定开始：中心 %.2f nm，范围 ±%.2f nm，步长 %.3f nm' %
                                 (center, span, step)})
        emit({'t': 'log', 'msg': '请确认：Hg 灯已稳定点亮、光纤对准、室内荧光灯已关闭'})
        bg_wl = center - span - 6.0
        self.set('ShamrockSetWavelength', 0, ctypes.c_float(bg_wl))
        time.sleep(1.2)
        b = self.read_once()
        # ★ 2026-10-19：read_once() 返回 (cps, 总计数) **二元组**（见其定义），
        #   必须取 [0]。原来直接拿整个 tuple 当标量 ⇒ '%.0f cps' % (cps, tot)
        #   抛 TypeError('must be real number, not tuple') —— GUI「波长标定」
        #   按钮点下去约 14 秒后崩、无任何结果（daemon 日志 18:55:34 可见）。
        bg = b[0] if b else 0.0
        emit({'t': 'log', 'msg': '背景点 %.2f nm: %.0f cps' % (bg_wl, bg)})

        wls, counts = [], []
        x = center - span
        # ★ 2026-10-24（P0）：循环必须有硬上界 —— 正常最多 n_point 次尝试，
        #   留 3 倍余量给偶发失败；连续失败 20 次则直接判链路/参数故障。
        _tries = 0
        _consec_fail = 0
        _max_tries = n_point * 3 + 20
        # ★ seq0 / term0 已在函数入口拍好（见上），这里不再重复拍
        while len(wls) < n_point:
            _tries += 1
            if _tries > _max_tries:
                emit({'t': 'issue', 'msg': '波长标定尝试次数达到上限 %d（有效点 %d/%d）→ 停止。'
                                           '常见原因：单色仪拒绝该波长 / SR430 读不到数'
                                           % (_max_tries, len(wls), n_point)})
                break
            # ★ 2026-10-08：中止与终止都要能停（原来只认中止）；
            #   标定结果依赖整段扫描，半截结果本来也不可信，所以两者都直接退出。
            if self.terminated(term0):
                emit({'t': 'log', 'msg': '收到「终止」请求，标定扫描立即停止（本次结果作废）'})
                break
            if self.aborted(seq0):
                emit({'t': 'log', 'msg': '收到中止请求，标定扫描停止'})
                break
            w = round(x, 4)
            # ★ 标定扫描**故意不走 _set_wl**（2026-10-19）：这里量的就是原始
            #   偏差，应用了修正还怎么标？直接按网格标称值下发。
            rc = self.set('ShamrockSetWavelength', 0, ctypes.c_float(w))
            if rc is None or rc != SHAMROCK_OK:
                _consec_fail += 1
                if _consec_fail >= 20:
                    emit({'t': 'issue', 'msg': '连续 %d 次设波长失败（%.2f nm）→ 标定停止。'
                                               '检查单色仪连接/波长是否超量程' % (_consec_fail, w)})
                    break
                x += step
                continue
            # ★ 2026-11-04：固定 sleep(0.9) 换成统一 settle —— 实测 0.1 nm 步长下
            #   0.9 s 会把峰位读低约 0.03~0.05 nm（同一台机器、2 s 后回到 ±0.01）。
            #   标定的产出就是峰位，这里多等 1 秒比标歪 0.05 nm 划算。
            time.sleep(self._settle_wait({'settle': 0}))
            # ★ 2026-11-04：整点 0 计数（空缓冲）不是有效点 —— 今天 313 那次标定
            #   就丢过 313.255 / 315.155 两个点，还在 312.655 读到一个 8178 cps
            #   的假峰，find_peak 因此把峰位定到 313.355（偏 +0.20）。
            #   重试 1 次，仍为 0 就按"读不到计数"记账（原来的 None 分支）。
            c = self.read_once()
            if c is not None and c[1] == 0:
                c = self.read_once()
                if c is not None and c[1] == 0:
                    c = None
            if c is not None:
                wls.append(w)
                # ★ 2026-10-19：read_once() 是 (cps, 总计数)，只存 cps。
                #   存整个 tuple 会让 find_peak 的 c - bg 再抛一次 TypeError。
                counts.append(c[0])
                _consec_fail = 0
            else:
                _consec_fail += 1
                if _consec_fail >= 20:
                    emit({'t': 'issue', 'msg': '连续 %d 次读不到计数 → 标定停止。'
                                               '检查 SR430 / 触发 / 进光' % _consec_fail})
                    break
            emit({'t': 'progress', 'what': 'wlcal', 'done': len(wls), 'total': n_point,
                  'text': '%.2f nm  %.0f cps' % (w, c[0] if c else 0)})
            x += step

        if len(wls) < 5:
            emit({'t': 'issue', 'msg': '有效点太少，标定失败'})
            return
        peak_nm, peak_c, ok = self.find_peak(wls, counts, bg)
        delta = peak_nm - center
        os.makedirs(SNAP_DIR, exist_ok=True)
        # ★ 2026-10-22：命名规范（方案第五章）——wlcal_wl<中心>nm_step<步长>nm_<戳>
        csv_path = unique_path(os.path.join(
            SNAP_DIR, sp_paths.wlcal_name(center, step, st=_stamp()) + '.csv'))
        _o = io.StringIO()
        _o.write('# %s\n' % self._meta_line('Hg 波长标定'))
        _o.write('# nominal=%.4f span=%.2f step=%.3f bg_wl=%.2f bg=%.0f\n'
                 % (center, span, step, bg_wl, bg))
        _o.write('wavelength_nm,cps,bg_subtracted\n')
        for w, c in zip(wls, counts):
            _o.write('%.4f,%.0f,%.0f\n' % (w, c, c - bg))
        _o.write('# peak_nm=%.4f delta_nm=%+.4f trusted=%d\n' % (peak_nm, delta, int(ok)))
        sp_optics.atomic_write_text(csv_path, _o.getvalue())
        emit({'t': 'wlcal', 'nominal': center, 'peak_nm': peak_nm, 'peak_cps': peak_c,
              'bg': bg, 'delta': delta, 'trusted': ok, 'file': os.path.basename(csv_path)})
        log_to_file('波长标定 %.2f nm：峰位 %.4f，Δ=%+.4f nm%s'
                    % (center, peak_nm, delta, '' if ok else '（峰在边界，需复查）'))
        # ★ 2026-10-19（fun：全自动 + 标定自动回写）—— 标定完把新 Δ 写进
        #   wl_cal 配置，后续 scan/tscan/optics 设波长自动按新值修正。
        #   三条纪律：① 峰在边界（不可信）不写；② auto_update 配置关着不写；
        #   ③ 回写失败只提示、不影响本次标定结果（结果已在 CSV 里）。
        if ok:
            try:
                _wlc = wl_cal.load()
                # ★ 2026-10-20：load() 不再"一个坏点整表回退"，坏点会记在
                #   LAST_LOAD_BAD 里 —— 必须把话说出来，否则用户以为修正量
                #   还是自己的标定值（扫描照跑、数据头照写 wlcal=，不报错）。
                for _b in (wl_cal.LAST_LOAD_BAD or []):
                    emit({'t': 'issue', 'msg': u'波长标定表有问题：%s' % _b})
                    log_to_file('波长标定表有问题：%s' % _b)
                if _wlc.get('auto_update', True):
                    _msg, _ = wl_cal.update_from_wlcal(center, delta)
                    emit({'t': 'log',
                          'msg': '标定配置已自动更新：%s' % _msg})
                    log_to_file('标定配置自动更新：%s' % _msg)
            except Exception as e:                        # noqa: BLE001
                emit({'t': 'log',
                      'msg': '标定配置回写失败：%r（不影响本次标定结果，'
                             '可手工编辑 波长标定.json）' % e})

    # ---------- 汞灯特征峰快检（★ 2026-10-23） ----------
    # 用途：光路调试时，扫几条 Hg 标准线，给出「峰位 / 宽度 / 强度 / 信噪比」，
    #       直接回答"光路现在是不是正常的"，不用先花 3.5 小时扫全谱。
    #
    # 与相关任务的边界（三个都不一样，别混）：
    #   · do_wlcal  = 只扫**一条**线、只求 Δ、并把它写回标定表（改仪器行为）
    #   · do_scan   = 扫一整段出全谱（慢，几十分钟～几小时）
    #   · do_hgcheck= 扫**若干条**离散线，逐条出指标，**不改任何配置**
    #
    # ★★ 与 do_wlcal 最重要的设计差别：wlcal 遇到前置条件不满足会**中止**
    #     （它要拿真信号当基准）；快检**不中止** —— 它存在的意义就是告诉你
    #     "光路哪里不对"，把自己要检查的条件当成启动门槛是本末倒置。
    #     不满足的条件会**原样记进报告**，让人看见"哦，摆镜没打到 1"。
    #
    # 判据口径全部在 sp_peaks（唯一来源），这里只负责采数 + 组织报告。
    HGCHECK_DEFAULTS = {
        # 默认扫 UV→可见四条强线：跨 253/365/435/546，覆盖光栅 1 的全工作段，
        # 且四条都 ≤ 575 nm 分界 ⇒ **一次光栅都不用切**（省 60 s）。
        'lines': '253.652,365.015,435.833,546.074',
        'span': 0.8,          # 每条线左右各扫 ±0.8 nm（FWHM 约 0.3 nm ⇒ 6 倍宽，翼够用）
        'step': 0.05,         # 0.05 nm：FWHM 的 1/7，宽度误差约 1%
        'nrec': 1,
        'bwth': -1,           # -1 = 按光强自动选档（与 do_scan 同口径）
        # ★ 2026-12-01：认线/标定的 settle ≥2 s 入口。0 = 沿用按位移自动缩放
        #   （快扫口径，0.05 nm 步长只有 0.25 s，峰位会偏低约 0.05 nm）。
        'settle': 0.0,
        'hv_manual': 0.0,
    }

    @long_task
    def do_hgcheck(self, cfg=None):
        """扫若干条 Hg 特征线 → 逐条出指标 + 总判定。

        cfg 见 HGCHECK_DEFAULTS。lines 是逗号分隔的波长串（按 nm）。
        """
        # ★★ 控制序号第一行就拍（与其余长任务统一，见 do_scan 的注释）
        seq0 = self.abort_seq
        term0 = self.terminate_seq
        _hv_given = 'hv_manual' in (cfg or {})
        try:
            self._hv_manual_set((cfg or {}).get('hv_manual') if _hv_given else None)
        except (TypeError, ValueError):
            self._hv_manual_set(None)
        # 监测独占 SR430 ⇒ 与其余任务同一道门禁
        if self._monitor_busy():
            emit({'t': 'issue', 'msg': '光路监测正在运行 → 先停监测再做特征峰快检'
                                       '（两者都要独占 SR430 的采样通道）'})
            return
        if not (self.gpib_ok and self.sham_ok):
            emit({'t': 'issue', 'msg': '需要 SR430 与单色仪都在线才能做特征峰快检'
                                       '（先打开「仪器连接」开关）'})
            return
        # 模式闸门（同 do_scan：不硬拒高压，只把登记值带进报告）
        if not self._task_mode_begin(u'汞灯特征峰快检'):
            return

        c = dict(self.HGCHECK_DEFAULTS)
        for k, v in (cfg or {}).items():
            if k in c and v is not None and v != '':
                c[k] = v
        # ---- 解析目标线（逗号/分号都认；见 parse_kv_listy 的说明）----
        lines = []
        for seg in re.split(r'[,;]', str(c['lines'] or '')):
            seg = seg.strip()
            if not seg:
                continue
            try:
                w = float(seg)
            except ValueError:
                continue
            if 0 < w < 2000 and w not in lines:
                lines.append(round(w, 4))
        try:
            span = abs(float(c['span']))
            step = abs(float(c['step']))
            nrec = max(1, int(c['nrec']))
            c['settle'] = max(0.0, float(c['settle']))
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': '特征峰快检参数格式错：span/step/nrec/settle'})
            return
        if nrec > MAX_NREC:
            emit({'t': 'issue', 'msg': '特征峰快检被拒绝：nrec=%d 超过上限 %d'
                                       % (nrec, MAX_NREC)})
            return
        if not lines:
            emit({'t': 'issue', 'msg': '特征峰快检：没给目标谱线'})
            return
        if step <= 0 or span <= 0:
            emit({'t': 'issue', 'msg': '特征峰快检：span 与 step 必须 > 0'})
            return
        if not (span == span and step == step):
            emit({'t': 'issue', 'msg': '特征峰快检：span / step 不是有限数字'})
            return
        lines.sort()
        n_per = int(round(2 * span / step)) + 1
        if n_per > MAX_SCAN_POINTS:
            emit({'t': 'issue', 'msg': '特征峰快检每条线 %d 点，超过上限 %d（span 太大或 '
                                       'step 太小）' % (n_per, MAX_SCAN_POINTS)})
            return
        if n_per < 7:
            emit({'t': 'issue', 'msg': '特征峰快检：每条线只有 %d 个点 —— span/step '
                                       '配比太小，至少要 7 点才能算 FWHM' % n_per})
            return

        # ---- 前置条件：不满足**记下来但不拦**（见本段开头的设计说明）----
        pre = []
        gr_now = ctypes.c_int(0)
        self.cif.ShamrockGetGrating(0, ctypes.byref(gr_now))
        fp = ctypes.c_int(0)
        self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
        sw = ctypes.c_float(0)
        self.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
        _hv_ok, _hv_eff = self._hv_preflight_auto(u'汞灯特征峰快检')
        if fp.value != 1:
            pre.append(u'出口摆镜=%d（应为 1，否则光到不了 PMT）' % fp.value)
        if _hv_eff is None:
            # ★ 2026-10-23：高压**未知**（Local 未登记 / AUX2 读失败）——
            #   旧代码把它写成"高压=0 V"，那是把"读不到"说成"确实没加高压"，
            #   而且这条 pre 会原样进测试报告 ⇒ 测试报出一个假的异常。
            pre.append(u'高压=未知（Local 未登记实际高压 / AUX2 读失败）—— '
                       u'强度不可作定量，但"线在不在/位置对不对"仍可判')
        elif abs(_hv_eff) < sp_optics.HV_LOW_V:
            # ★ 口径与 _hv_preflight 一致（HV_LOW_V=800 是唯一来源）——
            #   这里**不拦**，只如实记下：高压不够时"强度"不可作定量，
            #   但"线在不在 / 位置对不对"照样能判（快检的意义就在这里）。
            pre.append(u'高压=%.0f V（未达工作点 %.0f V ⇒ 强度不可作定量，'
                       u'但"线在不在/位置对不对"仍可判）'
                       % (_hv_eff, sp_optics.HV_LOW_V))
        _exit = ''
        try:
            _ok_exit, _exit_v = sp_paths.valid_exit_slit(
                sp_optics.exit_slit_text() or '')
            if _ok_exit:
                _exit = _exit_v
            else:
                emit({'t': 'issue',
                      'msg': u'出口缝登记值含非法字符，快检头按"未登记"处理：%s'
                             % _exit_v})
        except Exception:                           # noqa: BLE001
            _exit = ''
        if not _exit:
            pre.append(u'出口缝刻度未登记（分辨率判据缺一条腿）')

        # ---- 采集窗口档位（与 do_scan 同一套：固定档 or 自动选档）----
        want_bwth = int(c['bwth'])
        if want_bwth < 0:
            if self.stop_requested(seq0, term0):
                emit({'t': 'log', 'msg': '收到停止请求 → 快检未启动'})
                return
            # 探针放在**第一条线**上：选档要照顾本次最关心的那段光强
            _rc, _dl = self._set_wl(lines[0])
            if _rc == SHAMROCK_OK:
                time.sleep(self._settle_wait({'settle': 0}))
            want_bwth, _ = self._probe_bwth(u'汞灯快检', seq0=seq0, term0=term0)
        want_bwth = max(0, min(19, want_bwth))
        if not self._apply_bwth(want_bwth, u'汞灯快检'):
            return

        # ---- 时间预估（与 do_scan 同口径）----
        _pts = len(lines) * n_per
        _per_pt = (SCAN_MOVE_S + 0.6 + SCAN_FIX_FAST_S + c['settle']
                   + nrec * (self.rec_window + 0.05) + SCAN_BINB_S)
        _sw = sum(1 for i in range(1, len(lines))
                  if (lines[i] > GRATING_CROSS_NM) != (lines[i - 1] > GRATING_CROSS_NM))
        _est = _pts * _per_pt + _sw * GRATING_SWITCH_S
        emit({'t': 'log', 'msg': u'═' * 46})
        emit({'t': 'log', 'msg': u'汞灯特征峰快检：%d 条线（%s），每条 ±%.2f nm / %.3f nm '
                                 u'步长 = %d 点/条' % (
                                     len(lines),
                                     u'、'.join(u'%.2f' % w for w in lines),
                                     span, step, n_per)})
        emit({'t': 'log', 'msg': u'预计耗时约 %.0f 分钟（%d 点，每点约 %.1f s；'
                                 u'换光栅 %d 次）' % (_est / 60.0, _pts, _per_pt, _sw)})
        for p in pre:
            emit({'t': 'issue', 'msg': u'前置条件：%s（记录下来，不拦 —— 本次结果里'
                                       u'这一项请按"不可信"读）' % p})

        # ---- 逐条扫描 ----
        results = []
        raw_rows = []          # (线序, 波长, cps, 总计数)
        _cur_gr = 0
        for li, center in enumerate(lines):
            _want_gr = 1 if center <= GRATING_CROSS_NM else 2
            if _cur_gr != _want_gr:
                emit({'t': 'log', 'msg': u'切到光栅 %d（%s）→ 扫 %.2f nm'
                                         % (_want_gr, GRATING_LABEL.get(
                                             _want_gr, ''), center)})
                try:
                    self.cif.ShamrockSetGrating(0, ctypes.c_int(_want_gr))
                except Exception as _e:              # noqa: BLE001
                    emit({'t': 'issue', 'msg': u'切光栅失败：%r' % (_e,)})
                time.sleep(2.0)
                _cur_gr = _want_gr
            wls, cpss, tots = [], [], []
            x = center - span
            # ★ 2026-10-24（P0）：与 do_wlcal 同一道硬上界 —— 设波长或读数
            #   持续失败时，循环判据（len(wls) < n_per）永远不满足。
            _tries = 0
            _consec_fail = 0
            _max_tries = n_per * 3 + 20
            while len(wls) < n_per:
                _tries += 1
                if _tries > _max_tries:
                    emit({'t': 'issue', 'msg': u'特征峰快检 %.2f nm 尝试次数达到上限 %d'
                                               u'（有效点 %d/%d）→ 跳过这条线'
                                               % (center, _max_tries, len(wls), n_per)})
                    break
                if self.terminated(term0):
                    emit({'t': 'log', 'msg': u'收到「终止」请求 → 快检立即停止'
                                             u'（当前这条线作废）'})
                    break
                if self.aborted(seq0):
                    emit({'t': 'log', 'msg': u'收到中止请求 → 快检停止'})
                    break
                w = round(x, 4)
                _cps = 0.0          # 本点 cps（失败时进度条显示 0）
                # ★ 走 _set_wl（应用五点标定修正）—— 与 do_wlcal 相反：
                #   这里验的就是"设定 546.07 时仪器到底落没落在 546.07"，
                #   不修正的话，波长标定的功劳会被算进"峰位很准"的假象里。
                rc, _dl = self._set_wl(w)
                if rc is None or rc != SHAMROCK_OK:
                    _consec_fail += 1
                    if _consec_fail >= 20:
                        emit({'t': 'issue', 'msg': u'连续 %d 次设波长失败（%.2f nm）→ '
                                                   u'跳过这条线，检查单色仪连接'
                                                   % (_consec_fail, w)})
                        break
                    x += step
                    continue
                time.sleep(self._settle_wait({'settle': c['settle']}))
                # ★ 2026-11-04：改走与扫描同一套"本点级"读取。原来的裸
                #   read_once() 在空缓冲时返回 0 cps 并**当成有效点**：今晚
                #   150 点里有 102 点读到 0（线翼真实计数约 150 counts，
                #   P(0)≈e^-150，不可能是真的），背景与 FWHM 的估计被污染。
                #   现在空缓冲会重试，重试仍失败才按读数失败记账。
                _got = self._read_point_resilient(
                    w, nrec, term0, where=u'%.3f nm' % w)
                if _got[0] is not None:
                    counts, n_got, _sat, _rt, _st = _got
                    total = sum(counts)
                    _span_s = n_got * self.rec_window
                    _cps = total / _span_s if _span_s > 0 else 0.0
                    if _sat:
                        emit({'t': 'issue', 'msg': u'快检 %.3f nm 读数异常：%s'
                                                   % (w, _sat)})
                    wls.append(w)
                    cpss.append(_cps)
                    tots.append(total)
                    raw_rows.append((li, w, _cps, total))
                    _consec_fail = 0
                else:
                    _consec_fail += 1
                    if _consec_fail >= 20:
                        emit({'t': 'issue', 'msg': u'连续 %d 次读不到计数 → 跳过这条线，'
                                                   u'检查 SR430 / 触发 / 进光' % _consec_fail})
                        break
                _done = li * n_per + len(wls)
                emit({'t': 'progress', 'what': 'hgcheck',
                      'done': _done, 'total': _pts,
                      'text': u'%.2f nm  %.0f cps' % (w, _cps)})
                x += step
            if len(wls) < 5:
                results.append(sp_peaks.line_metrics([], [], nominal=center))
                continue
            m = sp_peaks.line_metrics(wls, cpss, bg=None, nominal=center,
                                      window_s=self.rec_window, step=step)
            results.append(m)
            _tag = u'✓' if not m['issues'] else u'⚠'
            # 红外段的线是 Ar 线 ⇒ 日志里也标出来，别让人拿 Hg 的线强去比
            _suf = u'（Ar）' if center >= 700 else u''
            emit({'t': 'log',
                  'msg': u'%s %.2f nm%s：峰位 %.2f（%+.2f），净高 %.0f cps，'
                         u'%.0fσ，SNR %.0f，FWHM %.3f nm'
                         % (_tag, center, _suf, m['peak_nm'] or 0,
                            m.get('delta') or 0.0, m['net'] or 0,
                            m['signif'] or 0, m['snr'] or 0, m['fwhm_nm'] or 0)})
            for s in m['issues']:
                emit({'t': 'log', 'msg': u'    · %s' % s})
            if self.terminated(term0) or self.aborted(seq0):
                break

        verdict, detail = sp_peaks.overall(results)
        # ---- 落盘（数据 + 报告，两条都写；失败只记日志不回滚）----
        os.makedirs(SNAP_DIR, exist_ok=True)
        stem = unique_path(os.path.join(
            SNAP_DIR,
            sp_paths.hgcheck_name(len(lines), step,
                                  gr=('auto' if _sw else None),
                                  bwth=self.bwth, nrec=nrec, st=_stamp())))
        csv_path = stem + '.csv'
        rep_path = stem + u'_报告.txt'
        try:
            _o = io.StringIO()
            _o.write(u'# %s\n' % self._meta_line(u'汞灯特征峰快检'))
            _o.write(u'# lines=%s span=%.3f step=%.3f nrec=%d bwth=%d settle=%.1f window=%.6f\n'
                     % (u','.join(u'%.4f' % w for w in lines), span, step,
                        nrec, self.bwth, c['settle'], self.rec_window))
            _o.write(u'# 入口缝=%.1fum 光栅=%d 出口摆镜=%d 出口缝刻度=%s\n'
                     % (sw.value, gr_now.value, fp.value, _exit or u'未登记'))
            _o.write(u'line_idx,wavelength_nm,cps,total_counts\n')
            for li, w, cp, tt in raw_rows:
                _o.write(u'%d,%.4f,%.0f,%d\n' % (li, w, cp, tt))
            sp_optics.atomic_write_text(csv_path, _o.getvalue())
        except Exception as _e:                     # noqa: BLE001
            emit({'t': 'issue', 'msg': u'快检数据文件写入失败：%r' % (_e,)})
            csv_path = ''
        try:
            sp_optics.atomic_write_text(rep_path,
                                       self._hgcheck_report(results, verdict,
                                                            detail, pre, lines,
                                                            span, step, nrec,
                                                            sw.value, _exit,
                                                            c['settle']))
        except Exception as _e:                     # noqa: BLE001
            emit({'t': 'issue', 'msg': u'快检报告写入失败：%r' % (_e,)})
            rep_path = ''
        emit({'t': 'log', 'msg': u'═' * 46})
        emit({'t': 'log', 'msg': u'快检结论：%s' % verdict})
        emit({'t': 'hgcheck', 'verdict': verdict, 'detail': detail,
              'pre': pre, 'bwth': self.bwth,
              'span': span, 'step': step, 'nrec': nrec,
              'lines': [sp_peaks._jsonable(m) for m in results],
              'file': os.path.basename(csv_path) if csv_path else '',
              'report': os.path.basename(rep_path) if rep_path else ''})
        log_to_file(u'汞灯特征峰快检 %d 条线：%s'
                    % (len(lines), verdict))

    def _hgcheck_report(self, results, verdict, detail, pre, lines,
                        span, step, nrec, slit_um, exit_slot, settle=0.0):
        """快检报告正文（贴实验记录本的纯文本，不带 Markdown 星号）。"""
        out = [u'汞灯特征峰快检报告',
               u'生成时间：%s' % time.strftime('%Y-%m-%d %H:%M:%S'),
               u'']
        out.append(u'— 采集参数 —')
        # ★ 2026-10-23：红外档的线是 Ar 线，只在含氩的灯里存在 —— 目标谱线
        #   必须分段写清楚，否则纯汞灯下"4 条线没测到"会被读成光路故障。
        _uv_vis = [w for w in lines if w < 700]
        _nir = [w for w in lines if w >= 700]
        if _uv_vis:
            out.append(u'目标谱线（Hg，紫外/可见）：%s nm'
                       % u'、'.join(u'%.2f' % w for w in _uv_vis))
        if _nir:
            out.append(u'目标谱线（Ar，近红外）：%s nm'
                       % u'、'.join(u'%.2f' % w for w in _nir))
            out.append(u'  ⓘ 近红外段参考线取自 Ar I —— 仅「汞氩混合灯」有；'
                       u'纯汞灯下这几条测不到属正常，不是光路故障。')
        out.append(u'扫描范围：每条线 ±%.2f nm，步长 %.3f nm（每条 %d 点）'
                   % (span, step, int(round(2 * span / step)) + 1))
        out.append(u'settle  ：%.1f s/点（>0 强制等待；认线/标定口径 ≥2 s）' % settle)
        out.append(u'nrec    ：%d' % nrec)
        out.append(u'BWTH    ：%d（采集窗口 %.5g s）' % (self.bwth, self.rec_window))
        out.append(u'入口缝  ：%.1f µm' % slit_um)
        out.append(u'出口缝刻度：%s' % (exit_slot or u'未登记'))
        # ★ 2026-10-23：报告里把**数据来源**写清楚 —— 高压是在线读的还是人工
        #   登记的、触发是内部自触发还是外部 TTL。读者据此判断这份快检能怎么用。
        _hv_now, _hv_src, _aux2_raw = self._hv_snapshot()
        out.append(u'触发方式：%s' % sp_optics.trig_mode_label(self.trig_mode))
        out.append(u'增压方式：%s' % sp_optics.hv_mode_label(self.hv_mode))
        if _hv_now is None:
            out.append(u'高压    ：未知（%s）'
                       % sp_optics.hv_source_text(_hv_src))
        else:
            out.append(u'高压    ：%.0f V（%s）'
                       % (_hv_now, sp_optics.hv_source_text(_hv_src)))
        out.append(u'')
        out.append(u'— 前置条件（不满足的项已记下，本次未因此中止）—')
        if pre:
            for p in pre:
                out.append(u'· ⚠ %s' % p)
        else:
            out.append(u'· 全部满足（摆镜 1、高压在工作点、出口缝已登记）')
        out.append(u'')
        out.append(u'— 逐线结果 —')
        hdr = (u'  %-9s %9s %9s %8s %7s %9s %8s %8s'
               % (u'标称nm', u'实测nm', u'偏差nm', u'FWHMnm', u'等效光阑µm',
                  u'净高cps', u'SNR', u'显著性'))
        out.append(hdr)
        out.append(u'  ' + u'-' * (len(hdr) - 2))
        for m in results:
            _fw = m.get('fwhm_nm')
            _sl = m.get('slit_um')
            _clip = bool(m.get('clipped'))
            # 饱和行的峰位/偏差是削顶削出来的假数 ⇒ 直接打标记，不给"可信"的错觉
            out.append(u'  %-9.2f %9s %9s %8s %11s %9s %8s %8s%s'
                       % (m.get('nominal') or 0.0,
                          (u'%.3f%s' % (m['peak_nm'], u'*' if _clip else u''))
                          if m.get('peak_nm') is not None else u'—',
                          (u'%+0.3f' % m['delta']) if m.get('delta') is not None
                          else (u'饱和' if _clip else u'—'),
                          (u'%.3f%s' % (_fw, u'*' if _clip else u''))
                          if _fw is not None else u'—',
                          (u'%.0f' % _sl) if _sl is not None else u'—',
                          (u'%.0f' % m['net']) if m.get('net') is not None else u'—',
                          (u'%.0f' % m['snr']) if m.get('snr') is not None else u'—',
                          (u'%.0fσ' % m['signif']) if m.get('signif') is not None
                          else u'—',
                          u'  ⛔ 强度饱和' if _clip else u''))
            for s in (m.get('issues') or []):
                out.append(u'      ⚠ %s' % s)
            _on = sp_peaks.order_note(m.get('nominal') or 0.0)
            if _on:
                out.append(u'      ⓘ %s' % _on)
        out.append(u'')
        if any(m.get('clipped') for m in results):
            out.append(u'  注：带 * 的峰位/FWHM 是"削顶"后的形状算出来的，'
                       u'不代表真实谱线位置与宽度 —— 降光后重扫才可作定量。')
        out.append(u'')
        out.append(u'— 结论 —')
        out.append(u'%s' % verdict)
        if _nir:
            out.append(u'')
            out.append(u'  近红外段（≥700 nm）两件事要知道：')
            out.append(u'  · 参考线是 Ar I，只在含氩的灯里存在；纯汞灯下未检出不算故障。')
            out.append(u'  · PMT（R928）响应截止 ≈900 nm，本段灵敏度只剩可见段的 1~3%，')
            out.append(u'    强度只能与「同灯同时段」比，不能与紫外/可见段比。')
            out.append(u'  · 单色仪未插阶次滤光片：短波强线的 2/3/4 阶像会落在本段')
            out.append(u'    （如 435.83×2 → 871.7 nm、253.65×3 → 761.0 nm），')
            out.append(u'    本段若另见强峰，先按阶次查再当谱线用。')
        if detail:
            for d in detail:
                out.append(u'  · %s' % d)
        out.append(u'')
        out.append(u'— 口径说明 —')
        out.append(u'· cps = 全部 1024 个 bin 之和 ÷ 活时间；σ = √(cps/窗口)（泊松）。')
        out.append(u'· 「显著性」= 净峰高/σ ⇒ 这个峰是不是真的；'
                   u'「SNR」= 净峰高/本底 ⇒ 信号比背景亮多少倍。两个不是一回事。')
        out.append(u'· 等效光阑 = FWHM ÷ 倒线色散 RLD（nm/mm）→ µm。'
                   u'它不等于出口缝的物理宽度 —— 只有当限光的确实是某个光阑时才相等，'
                   u'失焦/像差/光纤芯径同样会把 FWHM 撑大。')
        out.append(u'· 峰位不确定度取半步长 ±%.3f nm。' % (step / 2.0))
        out.append(u'· 单色仪无阶次滤光片：短波强线会在 λ×2、λ×3 处出现高阶鬼峰，'
                   u'长波段的峰要先辨阶次再当谱线用。')
        return u'\n'.join(out) + u'\n'

    # ---------- L4 验收测试（★ 2026-10-24 测试分层）----------
    # 与四层测试的关系：单元/集成/系统回答"仪器好不好"，**验收回答"这套设置
    # 能不能达到这次的目的"** —— 在按下「开始扫描」之前把"白跑一趟"的根因
    # （跨光栅分界、步长太粗、基线不同条件、模式没登记）提前说出来。
    #
    # ★ 为什么放在后端而不是界面算：判据几乎全在 worker 里已有现成实现
    #   （cond_diff / check_baseline_cond 的口径、_cond_now、wl_cal.load、
    #   sp_peaks.TH、GRATING_CROSS_NM）—— 在界面重写一遍必然两套口径。
    # ★ 只读、不长任务：不动仪器、不发采样命令，只在开头挡"有任务在跑"
    #   （那时候读 BWTH?/光栅会插进别人的命令流）。
    ACCEPT_DEFAULTS = {
        'lo': None, 'hi': None,       # 本次扫描范围（nm；没填 = 该项未判定）
        'step': None,                 # 步长 nm
        'nrec': 1,                    # 每点累加记录数（只进报告，不单独判）
        'bwth': -1,                   # 采集窗口档位（只进报告）
        'bg': 'none',                 # 本次用哪类暗本底：scan / fixed / none
        'gr_switch': 0.0,             # 「按波长自动换光栅」分界（0 = 不自动换）
        'last_cps': None,             # 界面最近一次读数（cps；没有 = 未判定）
        'fwhm_ref': None,             # 典型线宽 nm（上次系统测试实测中值；没有按标称）
    }

    def do_accept(self, cfg=None):
        """L4 验收测试：开工前核对"这套设置能不能达到这次的目的"。

        输出 `{'t':'accept', verdict, items[], n_bad, n_unk}` —— items 与
        测试页其余维度同一份 CheckItem 形状（dimension/layer/source 都在），
        界面只排版不重算。
        """
        if self.task_running or self._monitor_busy():
            emit({'t': 'issue',
                  'msg': u'有任务正在运行 → 等它结束再验收（它要读 BWTH?/光栅，'
                         u'会插进别人的命令流）'})
            return
        c = dict(self.ACCEPT_DEFAULTS)
        for k, v in (cfg or {}).items():
            if k in c and v is not None and v != '':
                c[k] = v
        items = []

        def _item(id_, dim, name, expect, actual, ok, sev, note):
            items.append({'id': id_, 'dimension': dim, 'name': name,
                          'expect': expect, 'actual': actual, 'ok': ok,
                          'severity': sev, 'note': note,
                          'source': 'accept', 'layer': 'acceptance'})

        # ★ rc44：设备连接先入账 —— 缺设备时下面的量程/强度/标定只能判"未判定"，
        #   不能因为"读不到"就当作"通过"。
        if self.gpib_ok and self.sham_ok:
            _item('accept.conn', 'control', u'设备连接', u'SR430 + 单色仪 在线',
                  u'两台都在线', True, 'info', u'')
        else:
            _miss = []
            if not self.gpib_ok:
                _miss.append(u'SR430（%s）' % (self.sr430_err or u'未连接'))
            if not self.sham_ok:
                _miss.append(u'单色仪（%s）' % (self.sham_err or u'未连接'))
            _item('accept.conn', 'control', u'设备连接', u'SR430 + 单色仪 在线',
                  u'缺少：' + u'、'.join(_miss), None, 'warn',
                  u'设备不在线时，下面的量程/强度/标定结论只能判"未判定"')

        def _num(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        lo, hi = _num(c['lo']), _num(c['hi'])
        step = _num(c['step'])
        cps = _num(c['last_cps'])
        fw = _num(c['fwhm_ref'])
        gr_sw = _num(c['gr_switch']) or 0.0
        # ---- ① 扫描波段 vs 光栅 ----
        if lo is None or hi is None or lo >= hi:
            _item('accept.range', 'optics', u'扫描波段 vs 光栅', u'起止合法',
                  u'起止波长没填好（%r ~ %r）' % (c['lo'], c['hi']), None, 'warn',
                  u'先把「起始 / 终止 nm」填成数字再验收')
        else:
            _cross = lo < GRATING_CROSS_NM < hi
            _gr_now = None
            if self.sham_ok:
                try:
                    _g = ctypes.c_int(0)
                    self.cif.ShamrockGetGrating(0, ctypes.byref(_g))
                    _gr_now = _g.value
                except Exception:                     # noqa: BLE001
                    _gr_now = None
            if _cross:
                if gr_sw > 0:
                    _item('accept.range', 'optics', u'扫描波段 vs 光栅',
                          u'不跨分界',
                          u'%.1f~%.1f nm 跨 %.0f nm 分界（已开自动换栅）'
                          % (lo, hi, GRATING_CROSS_NM), False, 'warn',
                          u'会自动换光栅一次（+%.0f s）并在分界插 1 个重叠点；'
                          u'两段效率口径不同 ⇒ 跨分界不能当一条连续谱'
                          % GRATING_SWITCH_S)
                else:
                    _item('accept.range', 'optics', u'扫描波段 vs 光栅',
                          u'不跨分界',
                          u'%.1f~%.1f nm 跨 %.0f nm 分界（当前光栅 %s）'
                          % (lo, hi, GRATING_CROSS_NM,
                             (_gr_now if _gr_now else u'?')), False, 'warn',
                          u'固定一片光栅覆盖不了整段：%s ⇒ 要么开「按波长自动换」，'
                          u'要么分两段各扫一次'
                          % (u'当前是光栅 %d' % _gr_now if _gr_now
                             else u'光栅未知'))
            else:
                _item('accept.range', 'optics', u'扫描波段 vs 光栅',
                      u'不跨分界',
                      u'%.1f~%.1f nm 不跨 %.0f nm 分界' % (lo, hi,
                                                        GRATING_CROSS_NM),
                      True, 'info', u'')
        # ---- ② 波段 vs PMT 响应 ----
        if hi is None:
            _item('accept.detector', 'optics', u'波段 vs PMT 响应',
                  u'≤ %.0f nm' % PMT_RESP_MAX_NM,
                  u'终止波长没填', None, 'warn',
                  u'填了「终止 nm」才能判这段探测器测不测得到')
        elif hi > PMT_RESP_MAX_NM:
            _item('accept.detector', 'optics', u'波段 vs PMT 响应',
                  u'≤ %.0f nm' % PMT_RESP_MAX_NM,
                  u'终止 %.1f nm 超过 PMT 响应截止 %.0f nm'
                  % (hi, PMT_RESP_MAX_NM), False, 'warn',
                  u'R928 在 %.0f nm 以上灵敏度只剩可见段的 1~3%%：这段的数据'
                  u'只能与「同灯同时段」比，不能与紫外/可见段比；'
                  u'要定量请把终止波长收到 %.0f nm 以内'
                  % (PMT_RESP_MAX_NM, PMT_RESP_MAX_NM))
        else:
            _item('accept.detector', 'optics', u'波段 vs PMT 响应',
                  u'≤ %.0f nm' % PMT_RESP_MAX_NM,
                  u'终止 %.1f nm 在 R928 响应范围内（≤%.0f nm）'
                  % (hi, PMT_RESP_MAX_NM), True, 'info', u'')
        # ---- ③ 步长 vs 谱线宽度 ----
        if step is None or step <= 0:
            _item('accept.step', 'optics', u'步长 vs 谱线宽度', u'正数',
                  u'步长没填好（%r）' % (c['step'],), None, 'warn',
                  u'步长决定峰位精度（按半步长给不确定度）')
        else:
            _fw_src = u'上次系统测试实测' if fw is not None else u'按标称'
            _fw = fw if fw is not None else sp_peaks.TH['fwhm_typical']
            _npt = _fw / step
            if _npt < 1.0:
                _item('accept.step', 'optics', u'步长 vs 谱线宽度',
                      u'每峰 ≥ 2 点',
                      u'步长 %.3g nm，典型线宽 %.2f nm（%s）⇒ 每峰 %.2f 点'
                      % (step, _fw, _fw_src, _npt), False, 'warn',
                      u'整条峰可能被步长跨过去（漏峰），峰高也必然偏低；'
                      u'找线/标定用 ≤0.1 nm，粗扫找峰位也别超过线宽本身')
            elif _npt < 3.0:
                _item('accept.step', 'optics', u'步长 vs 谱线宽度',
                      u'每峰 ≥ 3 点（定量）',
                      u'步长 %.3g nm，典型线宽 %.2f nm（%s）⇒ 每峰 %.1f 点'
                      % (step, _fw, _fw_src, _npt), True, 'info',
                      u'够找到峰、看相对强弱；要报峰位/FWHM 请把步长收到 '
                      u'≤%.2f nm（每峰 ≥3 点）' % (_fw / 3.0))
            else:
                _item('accept.step', 'optics', u'步长 vs 谱线宽度',
                      u'每峰 ≥ 3 点（定量）',
                      u'步长 %.3g nm，典型线宽 %.2f nm（%s）⇒ 每峰 %.1f 点'
                      % (step, _fw, _fw_src, _npt), True, 'info', u'')
        # ---- ④ 强度 vs 饱和 / 太弱 ----
        if cps is None:
            _item('accept.level', 'data', u'强度 vs 线性区', u'有读数',
                  u'还没有读数', None, 'warn',
                  u'点一次「单次读数」或先跑「进光预检」，否则判不了会不会饱和')
        elif cps > sp_peaks.TH['cps_sat']:
            _item('accept.level', 'data', u'强度 vs 线性区',
                  u'≤ %.0e cps' % sp_peaks.TH['cps_sat'],
                  u'%.3g cps 超过饱和阈 %.0e' % (cps, sp_peaks.TH['cps_sat']),
                  False, 'warn',
                  u'已进入计数堆积/非线性：峰高被削顶、定量不可信 ⇒ '
                  u'先降光（关小入缝 / 加 ND / 降高压）再扫')
        elif cps < sp_peaks.TH['cps_weak']:
            _item('accept.level', 'data', u'强度 vs 线性区',
                  u'≥ %.0f cps' % sp_peaks.TH['cps_weak'],
                  u'%.0f cps 偏弱' % cps, False, 'warn',
                  u'泊松 σ 占比过大（σ≈√cps/√窗）：弱峰会被噪声埋掉 ⇒ '
                  u'加大 nrec / BWTH，或检查光路与高压')
        else:
            _item('accept.level', 'data', u'强度 vs 线性区',
                  u'%.0f ~ %.0e cps' % (sp_peaks.TH['cps_weak'],
                                        sp_peaks.TH['cps_sat']),
                  u'%.0f cps 在线性区' % cps, True, 'info', u'')
        # ---- ⑤ 暗本底同条件（判据复用 cond_diff，口径与扫描启动时一致）----
        _bg = str(c['bg'] or 'none').strip().lower()
        if _bg not in ('scan', 'fixed'):
            _item('accept.bg', 'calibration', u'暗本底同条件', u'按需',
                  u'本次不扣暗本底', True, 'info',
                  u'cps_bg_sub 记 0；之后想扣，先去采集页选基线')
        else:
            _which = u'扫描' if _bg == 'scan' else u'定波长'
            _b = None
            try:
                _b = self.load_baseline(_bg)
            except Exception as _e:                    # noqa: BLE001
                _item('accept.bg', 'calibration', u'暗本底同条件', u'可读取',
                      u'读取失败：%r' % (_e,), None, 'warn',
                      u'基线文件读不了，无从核对')
            if _b is None and not any(x['id'] == 'accept.bg' for x in items):
                _item('accept.bg', 'calibration', u'暗本底同条件', u'存在',
                      u'缺%s基线' % _which, False, 'warn',
                      u'到「连接与高压」页的暗本底测量区补测一份')
            elif _b is not None:
                _cond = _b.get('cond') or {}
                if not _cond and _b.get('hv') is not None:
                    _cond = {'hv': _b['hv']}   # 旧 fixed 基线单独存过 hv
                if not _cond:
                    _item('accept.bg', 'calibration', u'暗本底同条件',
                          u'记录过条件',
                          u'这份%s基线没记录测量条件（旧版本生成）' % _which,
                          None, 'warn',
                          u'无法核对 ≠ 条件一致：建议在当前条件下重测一次，'
                          u'之后程序就能自动核对')
                else:
                    _diffs = self.cond_diff(_cond)
                    if _diffs:
                        _item('accept.bg', 'calibration', u'暗本底同条件',
                              u'条件一致',
                              u'与当前不同：%s' % u'、'.join(
                                  u'%s %s→%s' % d for d in _diffs),
                              False, 'warn',
                              u'基线是另一套条件下测的 ⇒ 两套数据不可相减，'
                              u'扣了会比不扣更错；换条件后请重测基线')
                    else:
                        _item('accept.bg', 'calibration', u'暗本底同条件',
                              u'条件一致',
                              u'%d 项条件一致（高压/缝/栅/滤/摆镜/出口缝/BWTH）'
                              % len(_cond), True, 'info', u'')
        # ---- ⑥ 采集模式登记 ----
        try:
            _t, _h, _bad = sp_optics.acq_mode_strict()
        except Exception as _e:                        # noqa: BLE001
            _t, _h, _bad = (sp_optics.TRIG_DEFAULT, sp_optics.HV_DEFAULT,
                            [u'模式读取失败：%r' % (_e,)])
        if _bad:
            _item('accept.mode', 'control', u'采集模式登记', u'已登记',
                  u'、'.join(str(x) for x in _bad), False, 'warn',
                  u'没登记 ⇒ 数据头里的触发方式 / HV 不可信，'
                  u'事后无法判断这份数据是怎么采的')
        else:
            _item('accept.mode', 'control', u'采集模式登记', u'已登记',
                  u'触发 %s · 增压 %s' % (sp_optics.trig_mode_label(_t),
                                          sp_optics.hv_mode_label(_h)),
                  True, 'info', u'')
        # ---- ⑦ 波长标定 ----
        try:
            _cal = wl_cal.load() or {}
        except Exception as _e:                        # noqa: BLE001
            _cal = {}
            _item('accept.cal', 'calibration', u'波长标定表', u'可读取',
                  u'读取失败：%r' % (_e,), None, 'warn', u'标定表不可信')
        if not any(x['id'] == 'accept.cal' for x in items):
            _en = bool(_cal.get('enabled', True))
            _upd = _cal.get('updated') or u'?'
            if _en:
                _item('accept.cal', 'calibration', u'波长标定表', u'已启用',
                      u'已启用（更新于 %s）' % _upd, True, 'info', u'')
            else:
                _item('accept.cal', 'calibration', u'波长标定表', u'已启用',
                      u'未启用（配置更新于 %s）' % _upd, False, 'warn',
                      u'峰位按标称值报告，误差无约束；'
                      u'要报峰位请先启用标定表')
        # ---- 结论 ----
        _bad_l = [x for x in items if x.get('ok') is False]
        _unk_l = [x for x in items if x.get('ok') is None]
        if _bad_l:
            _verdict = u'先改 %d 项再开工：%s' % (
                len(_bad_l), u'、'.join(x['name'] for x in _bad_l))
        elif _unk_l:
            _verdict = u'有 %d 项无法核对，结论不完整：%s' % (
                len(_unk_l), u'、'.join(x['name'] for x in _unk_l))
        else:
            _verdict = u'可以开工（%d 项全部通过）' % len(items)
        emit({'t': 'log', 'msg': u'═' * 46})
        emit({'t': 'log', 'msg': u'验收测试（开工前核对）：%s' % _verdict,
              'tag': 'ok' if not _bad_l else 'issue'})
        for x in items:
            _mark = {True: u'✓', False: u'✗', None: u'?'}[x['ok']]
            emit({'t': 'log', 'msg': u'  %s %s：%s%s' % (
                _mark, x['name'], x['actual'],
                (u' —— ' + x['note']) if x['note'] else u'')})
        emit({'t': 'accept', 'verdict': _verdict, 'items': items,
              'n_bad': len(_bad_l), 'n_unk': len(_unk_l),
              'ts': time.strftime('%Y-%m-%d %H:%M:%S')})
        log_to_file(u'验收测试：%s' % _verdict)

    # ---------- 波长扫描（光谱采谱） ----------
    # 与 do_wlcal 的关系：do_wlcal 是"在已知谱线附近小范围扫，只为求偏差 Δ"；
    # do_scan 是"扫一大段出整条光强 vs 波长曲线"。骨架同源，区别在：
    #   · 点数/步长/每点累加次数可配   · 逐点落盘 + 断点续扫   · 出全谱 CSV
    # 触发方式固定为「模式 B · 内部 AUX 触发」（AUX1 0 → +5 上升沿，2026-11-10 起），
    # 所以不需要 HiPIMS；但产出的时轴无意义，只用于光谱（光强 vs 波长）——
    # 这一点对光谱扫描完全没问题（我们关心的就是每个波长的稳态光强）。
    #
    # 时间预算（每点，★ 2026-09-23 现场实测 / 2026-09-26 提速修订）：
    #   【提速前】0.35 机械 + 0.9 settle + 1.05 固定等待 + nrec×1.85 + 2.52 ASCII 读数
    #            = 6.66 s/点 ⇒ 301 点约 33 分钟
    #   【提速后】0.35 机械 + 0.9 settle + 0.70 固定等待
    #            + nrec×(窗口+0.05) + 0.10 BINB? 读数
    #            BWTH=14（窗口 0.336 s）⇒ 约 1.8 s/点 ⇒ 301 点约 9 分钟
    #   200→800 nm / 步长 5 nm / nrec=1 → 121 点 ≈ 4 分钟（粗扫，找峰定光路）
    #   精扫：由调用方给窄范围 + 小步长（如 400→420 nm / 0.1 nm / nrec=5）
    SCAN_DEFAULTS = {
        'start': 200.0, 'stop': 800.0, 'step': 2.0,
        'nrec': 1,            # 每点累加记录数（越大信噪比越高、越慢）
        # ★ rc74：本点读数失败的重试（默认与全局常量一致，行为不变）。
        #   0.02 nm 细扫建议显式传 retry=3,retry_gap=1.5 —— 现场细扫仍偶发丢 1–3 点。
        'retry': SCAN_READ_RETRY,
        'retry_gap': SCAN_READ_RETRY_GAP_S,
        # ★ rc74：摆镜不在 1（侧出→PMT）时一律拒绝扫描；确要测无光/直通配置时
        #   显式传 flipper0=1（只告警放行，数据头会写明这次是无光配置）。
        'flipper0': 0,
        'bwth': DEFAULT_BWTH,  # ★ 采集窗口档位（0~19）。14 = 按 50000 cps 预算；
                               #   光更强可减小（更快），有弱信号段可加大（更稳）。
                               #   传 -1 表示"按实测光强自动选"（见 pick_bwth）。
        # ★ 2026-11-03：模式 A 外部触发的登记频率（Hz）。0 = 未登记。
        #   只用于**判断是否超过 SR430 的 Tbusy 上限**和估算每点耗时；
        #   超限不会改数据，但超出的触发会被仪器静默丢弃。
        'trig_hz': 0.0,
        'grating': 0,         # 0 = 用当前光栅不动；1/2 = 切到该光栅（切换耗时 56~62 s）
        # ★ 2026-10-10（fun 要求）：扫描过程中**按波长自动换光栅**（预设置选项）。
        #   0 = 不换（沿用上面 grating 的语义）；
        #   >0 = 分界波长 nm：λ ≤ 分界用光栅 1、λ > 分界用光栅 2，跨过分界时自动切一次。
        #   与 'grating' 互斥：给了 gr_switch>0 就忽略 'grating'（由分界规则自动决定每片）。
        #   ⚠️ 代价：①每次切换 +56~62 s；②两段**光栅不同** ⇒ 效率口径不同，曲线在分界处
        #      有"台阶"，且本文件里混了两种测量条件 —— 数据头会写明，跨分界不可当一条连续谱用。
        'gr_switch': 0.0,
        # ★ 2026-10-10（fun）：本次**实际高压**（人工登记，V）。
        #   仅当增压方式=Local（面板电位器手动）时有意义 —— 那时程序读不到真实高压，
        #   数据头里的 HV 只是 AUX2 残留值。每次手动调压都不一样 ⇒ 必须每次登记。
        #   0 = 未登记（Remote 模式正常如此；Local 未登记时数据头会明确标"不可信"）。
        'hv_manual': 0.0,
        'settle': 0.0,        # settle：0=按本次位移量自动缩放（2026-10-20）；>0=强制该值（A/B 对照/回退用）
        'bg_sub': 'none',     # 暗本底：'none'=不扣 / 'fixed'=扣定波长基线 / 'scan'=扣逐波长基线
                           #   ★ 2026-10-07（fun 重构）：原来是 0/1/2 三态且 1=每次现场采 5 点。
                           #   现在只做"基线选择"，扫描前不再采任何暗本底。
                           #   'scan' 会在每个波长按 暗本底扫描基线.csv 线性插值 —— 物理上才对，
                           #   因为暗计数本身随 λ 变。'1'/'2' 旧传参自动当 'fixed'。
        'save_bins': 0,       # 是否把每点 1024 个 bin 全存（CSV 会很大，默认关）
        'reverse': 0,         # 0 = 从 start 向 stop 扫；1 = 反向
        'resume': 1,          # 允许断点续扫
        'tag': '',            # 文件名后缀（如 'coarse' / 'fine'）
        'note': '',           # ★ 2026-10-22 P2：用户备注，进文件名（白名单校验，见 valid_note）
        'resume_from': '',    # 指定要续扫的 CSV 路径（留空 = 新建）
        # ★ rc67：界面"扫描前预览文件名"时定下的戳（14 位数字）。
        #   传进来就用它，保证**预览的名字 = 真正落盘的名字**；留空 = 后端自己取当前时间。
        'stamp': '',
        # ★ 2026-11-07（fun）：分段扫描 —— 一次采集精扫多个峰。
        #   格式 `起始:终止:步长[:nrec];起始:终止:步长[:nrec];…`（段间 ; 分隔）。
        #   给了它就以它为准：start/stop/step 不再使用（只用于命名/日志的代表值）。
        #   · 段按起始波长**升序**执行（曲线/续扫都依赖波长单调递增）；
        #   · 段间不允许重叠；段间空隙是未测量区间，落盘/出图都不得跨段连线；
        #   · 每段可带独立 nrec（弱峰多累加），不带的用全局 nrec；
        #   · BWTH 仍全局一次设定（SR430 窗口一次扫描内必须固定）。
        'segs': '',
        # ★ 2026-11-09：段首先采一条**丢弃**（吸收大跳步瞬态；默认关以保速度）。
        'seg_warmup': 0,
    }

    def _switch_grating(self, target, seq0, term0, stage=''):
        """把转塔切到 target（1 或 2）→ True = 可以继续；False = 本次任务应停止。

        ★ 为什么抽成一个方法（2026-10-10 fun 要"扫描中按波长自动换光栅"）：
          扫描前要切一次、扫描中途按波长还要再切 —— 两处的"回读校验 + 判停止"逻辑
          必须**逐字一致**，复制两份早晚改漏一处。do_scan 是唯一调用者。

        三个必须遵守的点（都是踩过的坑）：
          ① `ShamrockSetGrating` 的返回码**不可信** ⇒ 切完必须 `ShamrockGetGrating` 回读确认；
          ② 它是 SDK **阻塞调用**（56~62 s 期间不返回），这段"黑箱时间"里按下的
             中止 / 终止如果不判，会被**静默吞掉** ⇒ 切完立刻判一次；
          ③ 回读失败/被停止都要让调用方**干净退出**（不能继续往下扫，那样会用错光栅）。
        """
        gr_now = ctypes.c_int(0)
        self.cif.ShamrockGetGrating(0, ctypes.byref(gr_now))
        if gr_now.value == int(target):
            return True                     # 已经是目标片，不切（省 1 分钟）
        emit({'t': 'log', 'msg': '切换光栅 %d → %d%s（需 56~62 秒，请勿操作仪器）…'
                                 % (gr_now.value, int(target), stage)})
        # 注意：ShamrockSetGrating 阻塞 56~62 s，这里不设超时参数 —— 等它自己返回即可。
        self.set('ShamrockSetGrating', 0, int(target))
        ok_g = False
        for _ in range(12):
            time.sleep(5)
            chk = ctypes.c_int(0)
            self.cif.ShamrockGetGrating(0, ctypes.byref(chk))
            if chk.value == int(target):
                ok_g = True
                break
        if not ok_g:
            emit({'t': 'issue', 'msg': '光栅切换后回读校验失败（期望 %d）→ 任务中止，'
                                       '请手动确认转塔位置' % int(target)})
            return False
        emit({'t': 'log', 'msg': '光栅已确认切到 %d' % int(target)})
        # ★ 切完立刻判停止 —— 上面这段阻塞时间里按下的中止/终止不能被吞（准备阶段同理）。
        if self.stop_requested(seq0, term0):
            self._pre_task_abort = True
            emit({'t': 'log', 'msg': '收到%s请求 → 光栅已切换，但不再继续'
                                     % ('「终止」' if self.terminated(term0) else '中止')})
            return False
        return True

    def _scan_warmup(self, w, c, term0):
        """连接后的第一条扫描：在起点采一条**丢弃**，再开始正式扫描。

        2026-10-29 现场：daemon 冷启 + 连接之后的第一条扫描，第一个点触发被拒
        （`SCAN? 未增长`），紧跟的 310–360 nm 六个点是一段持续约 10 s 的电学振荡
        （单 bin 打满 32767）；之后 9 条扫描再没出现。预热就是把"刚连上"的第一次
        触发/第一条采集消化掉，不让它落进数据里。
        失败不阻断扫描：正式点还有重试规则。
        """
        emit({'t': 'log', 'msg': u'  首次扫描预热：在 %.2f nm 采一条丢弃（不计入数据）' % w})
        rc, _dl = self._set_wl(w)
        if rc is None or rc != SHAMROCK_OK:
            emit({'t': 'log', 'msg': u'  预热设波长失败(rc=%s) → 跳过预热'
                                     % self._rc_text(rc)})
            return
        time.sleep(max(SETTLE_MAX_S, self._settle_wait(c)))
        for _k in range(2):
            tot = self.read_records(1, term0)
            if tot is not None:
                emit({'t': 'log', 'msg': u'  预热完成（丢弃 %d counts）' % sum(tot[0])})
                return
            if self.terminated(term0):
                return
            time.sleep(SCAN_READ_RETRY_GAP_S)
        emit({'t': 'issue', 'msg': u'  预热两次都没采到（SCAN? 未增长）→ 继续扫描；'
                                   u'首个正式点若再失败会按重试规则处理'})

    @long_task
    @result_contract('scan')
    def do_scan(self, cfg=None):
        """通用波长扫描。cfg 为 dict，缺项取 SCAN_DEFAULTS。"""
        # ★★ seq0 必须在这里拍（任何耗时动作之前），2026-10-07 修 bug：
        #   原来 seq0 是在"光栅切换 + 自动选档探针 + 现场采暗本底"**之后**才拍的。
        #   那三段最长的要 56~62 秒（光栅是 SDK 阻塞调用），期间按「中止扫描」
        #   会因为序号已经加过而被 `aborted(seq0)` 判成"没中止过" ⇒ **中止被静默吞掉**，
        #   实测扫描照跑到底（11/11 点全跑完）。
        #   长任务的标准做法就是"进函数第一件事拍快照"。
        seq0 = self.abort_seq
        term0 = self.terminate_seq
        self._pre_task_abort = False     # 供收尾时判断是不是"预扫描阶段就被砍了"
        # ★ 2026-10-09：光路监测在跑时必须拒绝 —— 监测是一个独立线程在连续
        #   read_once()，与扫描共用同一个 SR430 的累加 / 清空状态，同时跑会互相
        #   顶掉采样点（两边数据都不可信，而且**不报错**）。
        #   GUI 侧有同一道门禁；这里再挡一次，让脚本 / 其它客户端直连时也安全。
        if self._monitor_busy():
            emit({'t': 'issue', 'msg': '光路监测正在运行 → 先停监测再扫描'
                                       '（两者都要独占 SR430 的采样通道）'})
            return

        _hv_given = bool(cfg) and 'hv_manual' in cfg
        c = dict(self.SCAN_DEFAULTS)
        # ★ rc45（P1-02）：显式给出的非法 / 未知参数一律拒绝启动 ——
        #   原来"无法识别就改用默认值继续跑"，人以为按自己说的扫了。
        _bad_params, _unknown_keys = [], []
        if cfg:
            for k, v in cfg.items():
                if v is None:
                    continue
                if k not in c:
                    _unknown_keys.append(k)
                    continue
                # 字符串项直接赋值（空串也合法）；数值项按默认值类型转换
                if isinstance(c[k], str):
                    c[k] = str(v)
                    continue
                try:
                    _cv = type(c[k])(v)
                except (TypeError, ValueError):
                    _bad_params.append('%s=%r' % (k, v))
                    continue
                if isinstance(_cv, float) and not math.isfinite(_cv):
                    _bad_params.append('%s=%r（不是有效数字）' % (k, v))
                    continue
                c[k] = _cv
        if _unknown_keys or _bad_params:
            _w = []
            if _unknown_keys:
                _w.append(u'未知参数：%s' % u'、'.join(str(x) for x in _unknown_keys))
            if _bad_params:
                _w.append(u'无法识别/非法取值：%s' % u'、'.join(_bad_params))
            emit({'t': 'issue', 'code': 'scan_params_invalid', 'severity': 'err',
                  'msg': u'扫描参数被拒绝（本次不启动，不会改用默认值继续）：%s'
                         % u'；'.join(_w)})
            business_summary(False, 'scan_params_invalid', data_valid=False)
            return
        start, stop, step = c['start'], c['stop'], c['step']
        nrec = max(1, int(c['nrec']))
        # ★ rc74：本点重试可按次覆盖（细扫建议 retry=3,retry_gap=1.5）；默认不变。
        _retry_n = max(0, min(int(c['retry']), 5))
        _retry_gap = max(0.0, min(float(c['retry_gap']), 5.0))
        if _retry_n != SCAN_READ_RETRY or abs(_retry_gap - SCAN_READ_RETRY_GAP_S) > 1e-9:
            emit({'t': 'log', 'msg': '本点重试：最多 %d 次 / 间隔 %.2f s（本次显式设置）'
                                     % (_retry_n, _retry_gap)})
        # ★ 2026-10-24（P0）：nrec 有上限。它与单点耗时成正比，而 read_records
        #   整段独占 io_lock —— 过大的 nrec 会让"取消"长时间不生效。
        if nrec > MAX_NREC:
            emit({'t': 'issue', 'msg': '扫描被拒绝：nrec=%d 超过上限 %d'
                                       '（单点耗时与 nrec 成正比）' % (nrec, MAX_NREC)})
            return
        # ★ 2026-11-03：模式 A 外部触发频率（人工登记，Hz）。0 = 未登记；
        #   只用于 Tbusy 上限判断和每点耗时估算，不改变采集时序。
        try:
            trig_hz = float(str(c.get('trig_hz') or '0').strip() or 0)
        except (TypeError, ValueError):
            trig_hz = None
        if trig_hz is None or not math.isfinite(trig_hz) or trig_hz < 0 or trig_hz > 1e6:
            # ★ rc45（P1-02）：显式给错的频率不再"按未登记处理"继续跑。
            emit({'t': 'issue', 'code': 'trig_hz_invalid', 'severity': 'err',
                  'msg': '触发频率 trig_hz=%r 不合法（应为 0 或 0~1e6 Hz）'
                         ' → 本次不启动，请改正参数或留空' % (c.get('trig_hz'),)})
            business_summary(False, 'trig_hz_invalid', data_valid=False)
            return
        if trig_hz <= 0:
            # 未在命令里给 → 用「工作模式」页登记的值（两边同源，避免各填一份）
            try:
                trig_hz = sp_optics.get_trig_hz()
            except Exception:                    # noqa: BLE001
                trig_hz = 0.0
        self._task_trig_hz = trig_hz
        # ★ 2026-10-22 P2：备注段双端校验的后端一半。GUI 启动前已校验过
        #   （非法不发命令）；这里再校一次是防线不是副本 —— 脚本/其它客户端
        #   直连时同样不能把 `../x` 之流拼进文件名。不 ok ⇒ 拒绝使用该段
        #   （记 issue，不静默通过、不因此终止扫描）。
        _ok_note, _note = sp_paths.valid_note(c.get('note'))
        if not _ok_note:
            emit({'t': 'issue', 'msg': u'扫描备注未采用：%s' % _note})
            _note = ''
        # ★ 2026-10-10：本次实际高压（人工登记）。必须在任何 _meta_line() / _cond_now()
        #   之前设置 —— 它们据此决定数据头写"登记值"还是"AUX2 残留值"。
        try:
            self._hv_manual_set(c.get('hv_manual') if _hv_given else None)
        except (TypeError, ValueError):
            self._hv_manual_set(None)

        if not (self.gpib_ok and self.sham_ok):
            emit({'t': 'issue', 'msg': '需要 SR430 与单色仪都在线才能扫描（先打开「仪器连接」开关）'})
            return
        # ★ 2026-10-20：统一模式闸门 —— 确认并校验模式、拍下本次快照后，才准往下走。
        #   放在设备检查之后、任何光学/高压判据之前：判据要按快照口径说话。
        if not self._task_mode_begin(u'波长扫描'):
            return

        # ---- 波长序列（★ 2026-10-10 上移：光栅分段必须先知道波长序列）----
        # ★ 2026-11-07（fun）：**分段扫描**优先 —— 给了 segs 就按段生成序列，
        #   start/stop/step 不再参与栅格计算（只保留为命名/日志的代表值）。
        _segs_raw = str(c.get('segs') or '').strip()
        segs = []                 # [{'start','stop','step','nrec','n'}...]（已升序）
        wls_list = []             # 每段的波长序列（单段 = [wls]）
        if _segs_raw:
            if c['reverse']:
                emit({'t': 'issue', 'msg': '分段扫描被拒绝：segs 与 reverse=1 不能同时用'
                                           '（分段固定按波长升序执行；否则曲线/续扫依赖的'
                                           '波长单调性不成立）'})
                return
            for _item in _segs_raw.split(';'):
                _item = _item.strip()
                if not _item:
                    continue
                _parts = [x.strip() for x in _item.split(':')]
                if len(_parts) not in (3, 4):
                    emit({'t': 'issue', 'msg': '分段扫描参数格式错：%r\n'
                                               '  每段写成 起始:终止:步长[:nrec]，段间用 ; 分隔'
                                               % _item})
                    return
                try:
                    _s, _e, _st = float(_parts[0]), float(_parts[1]), float(_parts[2])
                    _nr = int(float(_parts[3])) if len(_parts) == 4 else int(nrec)
                except (TypeError, ValueError):
                    emit({'t': 'issue', 'msg': '分段扫描参数不是数字：%r' % _item})
                    return
                if not all(math.isfinite(x) for x in (_s, _e, _st)):
                    emit({'t': 'issue', 'msg': '分段扫描参数必须是有限数字：%r' % _item})
                    return
                if _st <= 0:
                    emit({'t': 'issue', 'msg': '分段扫描步长必须 > 0：%r' % _item})
                    return
                if _e < _s:
                    _s, _e = _e, _s          # 段内起止反填 → 自动交换（与单段一致）
                _ok_s, _v_s, _msg_s = sp_optics.wl_validate(_s)
                _ok_e, _v_e, _msg_e = sp_optics.wl_validate(_e)
                if not (_ok_s and _ok_e):
                    emit({'t': 'issue', 'msg': '分段扫描被拒绝：起止波长越界（%s / %s）—— '
                                               '单色仪量程 %g~%g nm'
                          % (_msg_s, _msg_e, sp_optics.WL_MIN, sp_optics.WL_MAX)})
                    return
                _s, _e = _v_s, _v_e
                _nr = max(1, _nr)
                if _nr > MAX_NREC:
                    emit({'t': 'issue', 'msg': '分段扫描被拒绝：nrec=%d 超过上限 %d'
                                               % (_nr, MAX_NREC)})
                    return
                _n = int(round((_e - _s) / _st)) + 1
                if _n < 2:
                    emit({'t': 'issue', 'msg': '分段扫描被拒绝：%.4f→%.4f nm 步长 %.4f '
                                               '只有 %d 个点（至少 2 个）'
                          % (_s, _e, _st, _n)})
                    return
                segs.append({'start': _s, 'stop': _e, 'step': _st,
                             'nrec': _nr, 'n': _n})
            if not segs:
                emit({'t': 'issue', 'msg': '分段扫描被拒绝：segs 里没有任何有效段'})
                return
            if len(segs) > MAX_SCAN_SEGS:
                emit({'t': 'issue', 'msg': '分段扫描被拒绝：%d 段超过上限 %d 段'
                                           % (len(segs), MAX_SCAN_SEGS)})
                return
            # ★ 固定升序（fun 2026-11-07 定）：机械行程/换光栅最少，且曲线的
            #   x 单调递增 —— GUI 的 _curve_add 依赖这一点。
            segs.sort(key=lambda _x: (_x['start'], _x['stop']))
            for _a, _b in zip(segs, segs[1:]):
                if _b['start'] <= _a['stop'] + 1e-9:
                    emit({'t': 'issue', 'msg': '分段扫描被拒绝：%.4f→%.4f nm 与 '
                                               '%.4f→%.4f nm 重叠 —— 同一波长会被测两次，'
                                               '曲线/续扫无法判定归属'
                          % (_a['start'], _a['stop'], _b['start'], _b['stop'])})
                    return
            _n_all = sum(_x['n'] for _x in segs)
            if _n_all > MAX_SCAN_POINTS:
                emit({'t': 'issue', 'msg': '分段扫描被拒绝：总点数 %d 超过上限 %d'
                                           % (_n_all, MAX_SCAN_POINTS)})
                return
            start = min(_x['start'] for _x in segs)
            stop = max(_x['stop'] for _x in segs)
            step = min(_x['step'] for _x in segs)   # 仅作命名/日志的代表步长
            n = _n_all
            wls_list = [[round(_x['start'] + i * _x['step'], 6)
                         for i in range(_x['n'])] for _x in segs]
            wls = [w for _l in wls_list for w in _l]
        else:
            if step != step:                      # NaN（'nan' 能被 float() 接受）
                emit({'t': 'issue', 'msg': '扫描步长不是有效数字'})
                return
            if step <= 0:
                emit({'t': 'issue', 'msg': '步长必须 > 0'})
                return
            # ★ 2026-10-24（P0）：起止波长走与界面/后端同一套量程校验 ——
            #   以前脚本直连可以把 -1e6 / 1e9 nm 直接下发给 SDK。
            _ok_s, _v_s, _msg_s = sp_optics.wl_validate(start)
            _ok_e, _v_e, _msg_e = sp_optics.wl_validate(stop)
            if not (_ok_s and _ok_e):
                emit({'t': 'issue', 'msg': '扫描被拒绝：起止波长越界（%s / %s）—— '
                                           '单色仪量程 %g~%g nm'
                      % (_msg_s, _msg_e, sp_optics.WL_MIN, sp_optics.WL_MAX)})
                return
            start, stop = _v_s, _v_e
            if stop < start:
                start, stop = stop, start
            # 生成波长序列（含浮点容差，避免 0.1 步长漏掉终点）
            n = int(round((stop - start) / step)) + 1
            if n < 2:
                emit({'t': 'issue', 'msg': '点数太少（检查起止与步长）'})
                return
            # ★ 2026-10-24（P0）：点数上限。step=1e-5 能生成 8000 万点 ——
            #   32 位进程会直接 MemoryError，或在扫描前就卡死几十秒。
            if n > MAX_SCAN_POINTS:
                emit({'t': 'issue', 'msg': '扫描被拒绝：点数 %d 超过上限 %d（步长太小或范围太大）'
                                           % (n, MAX_SCAN_POINTS)})
                return
            wls = [round(start + i * step, 6) for i in range(n)]
            if c['reverse']:
                wls = wls[::-1]
            wls_list = [wls]

        # ---- 光栅分段（★ 2026-10-10 fun：扫描过程中**按波长自动换光栅**）----
        # 两种模式：
        #   ① 不换光栅  gr_switch<=0 → 沿用当前光栅（或按 grating=1/2 在扫描前切一次）
        #   ② 按波长换  gr_switch>0  → λ ≤ 分界用光栅 1、λ > 分界用光栅 2，跨段时自动切一次
        # ★ 为什么是"分段整块切"而不是"每点查光栅"：切换一次要 56~62 s（机械动作），
        #   只有整段共用一个光栅才划算 —— 每点切等于把扫描时间乘以几十倍。
        gr_sw = float(c['gr_switch'] or 0.0)
        if gr_sw > 0 and c['grating'] in (1, 2):
            emit({'t': 'issue', 'msg': '「按波长自动换光栅」与「指定光栅 %d」同时给了 → '
                                       '忽略“指定光栅”，按分界规则自动决定每段用哪片'
                                       % c['grating']})
        # 每项 {'w': 波长, 'g': 目标光栅(0=不动), 'ov': 是否分界重叠点,
        #       'seg': 段号（1 起）, 'nrec': 该段的累加条数}
        tasks = []
        if gr_sw > 0:
            prev_g, prev_w, prev_seg = 0, None, 0
            _gap_cross = False
            for _si, _seg_wls in enumerate(wls_list):
                _s_nrec = segs[_si]['nrec'] if segs else nrec
                for w in _seg_wls:
                    g = 1 if w <= gr_sw else 2
                    if prev_g and g != prev_g and prev_w is not None:
                        if segs and _si != prev_seg:
                            # ★ 分段扫描：分界落在段间空隙 → 没有"同波长的另一片"
                            #   参照点。硬插重叠点会覆盖曲线上的同波长点，所以不插，
                            #   但把"缺归一化基准"这件事明确说出来。
                            if not _gap_cross:
                                _gap_cross = True
                                emit({'t': 'issue',
                                      'msg': '光栅分界 %.1f nm 落在段间空隙'
                                             '（%.4f→%.4f nm 之间未测量）→ 未插入重叠点；'
                                             '两段光栅不同，跨分界拼接缺少归一化基准'
                                             % (gr_sw, prev_w, w)})
                        else:
                            # ★ 分界重叠点：分界前最后一个波长，用**新光栅**再测一次。
                            #   两段光栅不同 ⇒ 效率口径不同（600~700 nm 上 G2 约为 G1 的 2 倍），
                            #   这一个点给出"同波长、两片各测一次"的实测比值，后处理才能把两段
                            #   拼平；否则曲线在分界处必然出现、且事后无法消除的"台阶"。
                            tasks.append({'w': prev_w, 'g': g, 'ov': True,
                                          'seg': _si + 1, 'nrec': _s_nrec})
                    tasks.append({'w': w, 'g': g, 'ov': False,
                                  'seg': _si + 1, 'nrec': _s_nrec})
                    prev_g, prev_w, prev_seg = g, w, _si
        else:
            # ★ 2026-10-14：grating 只接受 0(不动)/1/2 —— 以前 3 / 99 / -1 被
            #   **静默当 0**（沿用当前片），人以为按指定片扫了。现在明说不合法。
            if c['grating'] not in (0, 1, 2):
                emit({'t': 'issue', 'msg': 'scan 的 grating=%r 不合法：只支持 '
                                           '0(沿用当前) / 1 / 2，本次按"不动"处理'
                                           % c['grating']})
            _g_pre = int(c['grating']) if c['grating'] in (1, 2) else 0
            tasks = [{'w': w, 'g': _g_pre, 'ov': False,
                      'seg': (_si + 1 if segs else 1),
                      'nrec': (segs[_si]['nrec'] if segs else nrec)}
                     for _si, _seg_wls in enumerate(wls_list)
                     for w in _seg_wls]
        n_tasks = len(tasks)
        # 扫描**中途**的切换次数（不含准备阶段切第一段那一次）—— 用于耗时预估
        _sg = [t['g'] for t in tasks if not t['ov']]
        sw_count = sum(1 for _a, _b in zip(_sg, _sg[1:]) if _a != _b)
        # ★ 2026-11-07：实际重叠点个数（分段模式下分界落在段间空隙时为 0 ——
        #   表头/日志不能再写死"1 个"）。
        _ov_count = sum(1 for t in tasks if t['ov'])

        # ---- 光栅准备：先切到**第一段**需要的那片（耗时 56~62 s，必须回读校验）----
        if tasks and tasks[0]['g']:
            if not self._switch_grating(tasks[0]['g'], seq0, term0):
                self._pre_task_abort = True
                return

        # ---- 前置条件：全部改为**提醒**，不再硬拦（fun 2026-10-07）----
        #★ 原来这里是 `bad.append` + return（摆镜/狭缝/高压任一不对就中止）。
        #   fun 明确要求"没高压波长应该也能扫"，随后又要求摆镜与入缝也不拦。
        #   为什么全都不拦合理：这三个条件不对时，**测量本身仍然有意义**——
        #     · 无高压     → 测暗本底/杂散光/环境光（正是暗基线的用途）
        #     · 摆镜≠1    → 可能在做侧出/背面出光路的对比测量
        #     · 缝宽≠10   → 可能在做缝宽对信号/分辨率的影响实验
        #   硬拦会把这些 legitimate 的用途一并堵死。
        #   但要**如实告知后果**——否则用户会以为测到了想要的东西。
        #   （唯一保留硬检查的是 do_wlcal 波长标定：标定需要真实信号做基准。）
        fp = ctypes.c_int(-1)
        rc_fp = self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
        sw = ctypes.c_float(0); self.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(sw))
        hv = self._aux2_hv()

        # ★ 2026-11-02：读失败 ≠ 摆镜在 0。读不到就没法确认光路，按拒绝处理
        #   （原来的 c_int(0) 会把"读取失败"说成"在直通位"）。
        if rc_fp != SHAMROCK_OK:
            emit({'t': 'issue', 'msg': '出口摆镜位置读取失败（rc=%s）→ 无法确认光路，'
                                       '扫描已拒绝。检查 USB / 重连单色仪后再试。'
                  % self._rc_text(rc_fp)})
            return
        if fp.value != 1:
            if bool(int(c.get('flipper0') or 0)):
                emit({'t': 'issue', 'msg': '★ 出口摆镜在位置 %d（非 1 侧出）—— 已按 '
                                           'flipper0=1 显式放行；本次只代表无光/直通配置，'
                                           '不能当信号强度用。' % fp.value})
            else:
                emit({'t': 'issue', 'msg': '★ 出口摆镜在位置 %d（应为 1 侧出 → PMT）→ 扫描已拒绝。'
                                           '请在「仪器模块 → 单色仪与光路」把「出口摆镜」设为 1 '
                                           '后点「应用光学参数」；或停 daemon 后跑 '
                                           '`py32\\python.exe py32\\flipper_home.py '
                                           '--port 1 --slit 10` 归位；确要测无光/直通配置，'
                                           '请用控制台/脚本显式传 flipper0=1。' % fp.value})
                return
        self._dclv_guard(u'扫描')
        self._exit_slit_guard(u'扫描')
        if abs(sw.value - STD_SLIT) > 0.5:
            emit({'t': 'issue', 'msg': '★ 入缝 %.1f µm（常规 10 µm）—— 扫描继续。'
                                       '缝宽影响信号强度与分辨率，「与10 µm 的数据不可直接比较」。'
                                       % sw.value})
        # ★ 2026-10-20：高压判据统一走 _hv_preflight（原 do_scan / do_tscan 各抄一份、
        #   措辞与分支近似但不同 ⇒ 改一处漏一处）。模式本身由 _task_mode_begin 已报过。
        _hv_ok, _hv_eff = self._hv_preflight(hv, u'扫描')
        # ★ 只在高压口径可信时才报"正常" —— 高压不可信时报"条件正常"是假的安心
        #   （用例 19f 钉死：local 未登记时这条不能出现）。
        if _hv_ok and _hv_eff is not None and fp.value == 1 \
                and abs(sw.value - STD_SLIT) <= 0.5:
            emit({'t': 'log', 'msg': '光学与高压条件正常：摆镜 1（侧出）、入缝 10 µm、'
                                     '高压 %.0f V' % _hv_eff})
        if self.trig_mode == 'B':
            emit({'t': 'log', 'msg': '触发方式=模式 B（内部自触发）：时间轴无物理零点，'
                                      '「不能据此下寿命结论」'})

        # ---- ★ 采集窗口档位（2026-09-26 新增）----
        # 不再固定用最长的 BWTH=16（窗口 1.342 s）。窗口应当"刚好够拿到目标计数"：
        #   需要的窗口 ≈ 目标计数 ÷ 光强；默认按 50000 cps、目标 1e4 counts ⇒ BWTH=14。
        # ⚠️ 手册规定 BWTH 只能在 CLEAR 态修改 ⇒ **一次扫描内必须固定**，
        #    所以选档要照顾整段扫描中最弱的那部分信号，不能按最强段选。
        want_bwth = int(c['bwth'])
        _probe_cps = None     # 固定档位时不探针 → 期望计数缺省，按历史地板判空缓冲
        if want_bwth < 0:
            # ★ 2026-10-07：探针读数也是耗时点，先看有没有收到中止
            # ★ 2026-10-08：终止也判（口径与上一处一致）
            if self.stop_requested(seq0, term0):
                self._pre_task_abort = True
                emit({'t': 'log', 'msg': '收到%s请求 → 扫描未启动'
                                         % ('「终止」' if self.terminated(term0) else '中止')})
                return
            # ★ 2026-10-13（fun：「两次扫描之间仪器要先归到扫描设置的配置」）：
            #   探针原来在**上一次遗留的波长**上读光强 —— 而 bwth=-1 是界面默认，
            #   于是"本次波段该用多大采集窗"竟取决于上次扫描停在哪儿。典型两种错法：
            #     上次在弱信号段收尾 → 窗口选大 → 本次全程白慢（每点慢 1~2 s）；
            #     上次停在暗区/峰尖 → 窗口选小 → 本次弱信号段计数不足、信噪比差。
            #   修法：探针前先把单色仪归到**本次起始波长**（栅格第一个点），
            #   让选窗依据来自本次波段的光强。代价 0.35 s 定位 + settle，一次性。
            #   ⚠ 归位失败不拦扫描（第一点处会重设波长并如实报错），只提示"可能偏保守"。
            _probe_w = wls[0]
            _rc, _dl = self._set_wl(_probe_w)
            if _rc == SHAMROCK_OK:
                time.sleep(self._settle_wait(c))
                emit({'t': 'log', 'msg': '自动选档探针：单色仪先归到本次起始波长 '
                                         '%.4f nm（不继承上一次扫描的停留位置）'
                                         % _probe_w})
            else:
                emit({'t': 'log', 'msg': '自动选档探针：设波长失败(rc=%s)，'
                                         '仍在当前位置探针 → 窗口选择可能偏保守'
                                         % (self._rc_text(_rc),)})
            want_bwth, _probe_cps = self._probe_bwth(u'波长扫描',
                                                     seq0=seq0, term0=term0)
        want_bwth = max(0, min(19, want_bwth))
        if not self._apply_bwth(want_bwth, u'波长扫描'):
            return
        emit({'t': 'log', 'msg': '采集窗口：BWTH=%d（bin %.5g s）→ 窗口 %.5g s；'
                                 '读数方式 %s；此档位下 50000 cps 约得 %d counts（噪声 %.2f%%）'
                    % (want_bwth, self.t_bin, self.rec_window, SCAN_READ_MODE,
                       int(50000 * self.rec_window),
                       100.0 / max(int(50000 * self.rec_window), 1) ** 0.5)})
        # ★ 2026-11-07：分段扫描每段可带独立 nrec —— Tbusy 上限按**最大** nrec 判
        #   （触发间隔由单点内最多条数决定，取最坏情况才安全）。
        _nrec_max = max([_x['nrec'] for _x in segs] or [nrec])
        if not self._report_trigger_limit(want_bwth, _nrec_max, trig_hz, u'波长扫描'):
            # ★ 2026-11-19（G4）：触发频率装不下 nrec 条 → 一个点都不采。
            #   此时还没建 CSV（文件创建在后面），所以不会留下空文件。
            self._pre_task_abort = True
            emit({'t': 'log',
                  'msg': '触发频率与采集窗不匹配 → 扫描未启动（未写任何数据）'})
            return
        # ★ 2026-11-03：本点的期望计数 = 探针光强 × **本次窗口**（探针是在旧档上读的，
        #   所以必须等窗口定下来再乘）。给 _read_point_resilient 判空缓冲用。
        _exp_cnt = (_probe_cps * self.rec_window) if _probe_cps else None

        # （波长序列与光栅分段已在上面算好 —— ★ 2026-10-10 上移，见上方注释）

        # ---- 暗本底（fun 2026-10-07 重构：从"三态预采"改为"基线选择"）----
        #  ★ 之前是 0/1/2 三态且 1=每次现场重采 —— 现在只有**基线选择**：
        #     bg_sub = 'none'  不扣，CSV 里 cps_bg_sub 写 0
        #     bg_sub = 'fixed' 扣"定波长基线"（暗本底基线.json，一个数）
        #     bg_sub = 'scan'  扣"扫描基线"（暗本底扫描基线.csv，**逐波长插值**）
        #  ★ 为什么必须有 scan 这一档：暗计数本身依赖波长（PMT 量子效率、
        #    滤光片透过率、光栅闪耀都随 λ 变）。拿一个固定波长的暗值去扣
        #    400~700 整段，物理上是错的 —— 这点被 fun 点出来，已改正。
        #  ★ 扫描前**不再采任何暗本底**，省掉每次约 10 s，也避免两种口径打架。
        bg_mode = str(c['bg_sub'] or 'none').strip().lower()
        if bg_mode in ('0', 'none', ''):
            bg_mode = 'none'
        elif bg_mode in ('1', '2', 'fixed'):
            bg_mode = 'fixed'      # 兼容旧的 1/2 传参
        bg_src = 'none'
        bg0 = 0.0            # 起始波长处的基线值（CSV 头要用；主循环里逐点另算）
        if bg_mode != 'none':
            # 启动前先探一次，报告用的是哪份基线（真正取值在主循环里按波长查）
            bg0, src0 = self.bg_at(wls[0], bg_mode)
            if src0 == 'none':
                emit({'t': 'issue', 'msg': '选了「扣%s基线」但没有可用基线 → 本次不扣'
                                           '（记为 bg=0）；请先测对应的基线'
                                           % ('定波长' if bg_mode == 'fixed' else '扫描')})
                bg_mode = 'none'
            else:
                # ★ rc69：把实际来源写进数据头。以前 bg_src 停在初始化的
                #   'none'，于是 bg_mode=scan 的文件头却是 bg_src=none，
                #   与真正的扣减来源自相矛盾。
                bg_src = src0
                emit({'t': 'log', 'msg': '暗本底 = %s' % src0})
                b = self.load_baseline('scan' if bg_mode == 'scan' else 'fixed')
                if b and b.get('age_h') is not None and b['age_h'] > 12:
                    emit({'t': 'issue', 'msg': '基线已 %.1f 小时前测的；若期间换过光源/高压/光路，'
                                               '建议重测对应基线' % b['age_h']})
                # ★ 2026-10-08（fun 要求）：光看"多久前测的"不够 —— 期间可能换了
                #   高压/狭缝/光栅/出口缝刻度，那些不会随时间自动变化，只是没人记。
                #   条件不同的两套数据**不可相减**，必须当场喊出来。
                if b:
                    # ★ 2026-10-24（P1）：基线文件自己标了"测的时候高压不可信"
                    #   就点名提醒。仍然只提醒不拦（fun 的规矩），但不再靠
                    #   HV 数值间接猜（HV=0 与 HV=未知 在旧文件里长得一样）。
                    if b.get('hv_ok') is False:
                        emit({'t': 'issue',
                              'msg': '★ 这份暗本底是在「高压不可信」的条件下测的'
                                     '（测基线时没有确认到工作点高压）—— '
                                     '扣减结果与有高压的数据不可直接比较；'
                                     '建议在当前高压下重测基线。本次仍按你的选择扣减。'})
                    self.check_baseline_cond('scan' if bg_mode == 'scan' else 'fixed', b)
                if bg_mode == 'scan':
                    emit({'t': 'log', 'msg': '逐波长插值扣减（暗计数随 λ 变，逐点扣才物理）'})
                # ★ 高压一致性校验（fun 2026-10-07）：PMT 增益随高压变，
                #   不同高压下测的基线与本次数据**不可相减**。
                hv_now = self.current_hv()
                hv_base = b.get('hv')
                if hv_now is None or hv_base is None:
                    # ★ 2026-10-23：一侧没有可信高压 ⇒ **无从比对**，
                    #   既不能说"一致"，也不能说"不一致"（更不能按残留值判）。
                    emit({'t': 'log', 'msg': '基线高压一致性：无从比对'
                                             '（%s —— Local 未登记实际高压 / AUX2 读失败）'
                                             % ('本次高压未知' if hv_now is None
                                                else '基线没记高压')})
                elif ((abs(hv_now) < 20) != (abs(hv_base) < 20) or
                      abs(abs(hv_now) - abs(hv_base)) > 150):
                    emit({'t': 'issue',
                          'msg': '★ 基线与当前「高压不一致」（基线 %.0f V / 现在 %.0f V）'
                                 '—— PMT 增益随高压变，两条基线不可相减，扣出来的净值不可信。'
                                 '请在当前高压下重测基线，或把「暗本底」选成「不扣」'
                                 % (hv_base, hv_now)})
                    bg_mode = 'none'
                    self.bg_mode = 'none'
                    emit({'t': 'log', 'msg': '→ 本次改为不扣（cps_bg_sub 写 0）'})
                else:
                    emit({'t': 'log', 'msg': '高压一致性 OK（基线 %.0f V / 现在 %.0f V）'
                                             % (hv_base, hv_now)})
        self.bg_value, self.bg_source = 0.0, bg_mode
        self.bg_mode = bg_mode

        # ---- 断点续扫：找同名 CSV，跳过已完成点 ----
        os.makedirs(SNAP_DIR, exist_ok=True)
        # ★ 2026-10-22：命名规范（方案 扫描数据导出规范与GUI实现方案_20261022.md
        #   第五章）——参数段（起止/步长）+ 条件段（光栅/BWTH/累加/触发）进文件名，
        #   不打开文件就知道扫的是什么。tag 暂停拼接：GUI 的"备注输入框"属 P2，
        #   开放用户输入前必须先做双端白名单校验（方案问题 #3：路径穿越）。
        _gr_seg = 'auto' if gr_sw > 0 else (c['grating'] if c['grating'] in (1, 2) else None)
        # ★ rc67：界面"扫描前预览文件名"用的也是 sp_paths.spectrum_target，
        #   并把预览时的戳用 `stamp=` 传回来 ⇒ 预览里看到的名字就是落盘的名字。
        #   戳只接受 14 位数字（让客户端随便给名字等于开放路径穿越）。
        _st = str(c.get('stamp') or '').strip()
        if _st and not re.match(r'^\d{14}$', _st):
            emit({'t': 'issue',
                  'msg': u'扫描被拒绝：stamp 必须是 14 位数字（收到 %r）' % _st})
            return
        csv_path = sp_paths.spectrum_target(
            SNAP_DIR, start, stop, step, gr=_gr_seg, bwth=self.bwth, nrec=nrec,
            trig=self.trig_mode, note=_note, st=_st or None,
            # ★ 2026-11-07：分段扫描在文件名参数段写 `segs<N>`（不写代表步长 ——
            #   各段步长不同，写任一个都会误导）。
            segs=(len(segs) if segs else None))
        done = {}
        # 每波长已落盘行数（续扫时由文件统计；新建扫描为空）—— 见下方重叠点判据
        done_cnt = {}
        _run_no = 1                  # 本次是这份文件的第几轮（续扫时递增）
        if c['resume'] and c.get('resume_from'):
            rp = os.path.abspath(os.path.expanduser(str(c['resume_from'])))
            snap_abs = os.path.abspath(SNAP_DIR)
            # ★ 2026-10-08 ①：目录限制。原来 resume_from 是**任意路径**——
            #   一次手误（或界面传错）就能把不相干的 CSV 当成"已完成点"：
            #   轻则本次大面积跳过、产出残缺谱，重则往别的数据文件里续写。
            #   只允许数据目录内的文件；越界一律拒绝并说明原因（不静默改成新建）。
            if os.path.dirname(rp) != snap_abs:
                emit({'t': 'issue', 'msg': '续扫被拒绝：文件不在数据目录内\n'
                                           '  给的是：%s\n  只允许：%s'
                      % (rp, snap_abs)})
                return
            # ★ 2026-10-24（P0）：只认本程序的**主数据文件**。以前只校验目录，
            #   同目录下的 monitor_/wlcal_/hgcheck_ 以及 *_bins.csv 都能被续写 ——
            #   一次手误就把光谱行追加进基线或 1024 列矩阵里。
            _pn = sp_paths.parse_name(rp)
            if (not _pn or _pn.get('kind') != 'spectrum' or _pn.get('part')
                    or not rp.lower().endswith('.csv')):
                emit({'t': 'issue', 'msg': '续扫被拒绝：不是本程序的主数据文件\n'
                                           '  给的是：%s\n'
                                           '  只允许 spectrum_*.csv（不含 _bins/_excel/'
                                           '_done 等派生件）' % os.path.basename(rp)})
                return
            try:
                # ★ rc58：大文件全量读进内存会打爆 32 位进程；先限大小。
                if os.path.getsize(rp) > 200 * 1024 * 1024:
                    emit({'t': 'issue',
                          'msg': '续扫被拒绝：文件超过 200 MB（不再整份读入内存）'})
                    return
                hdr_txt = []
                rows_txt = []
                hdr_line = ''
                with open(rp, 'r', encoding='utf-8') as f:
                    for line in f:
                        if line.startswith('#'):
                            hdr_txt.append(line)
                            continue
                        if line.startswith('wavelength'):
                            if not hdr_line:
                                hdr_line = line.rstrip('\r\n')
                            continue
                        p = line.split(',')
                        if len(p) >= 2:
                            try:
                                # ★ 2026-10-08 ③：波长统一 round(4) 当键。
                                #   原来直接 float(文件里的 '%.4f') 与主循环里
                                #   算出来的 w（start + i*step，浮点误差如
                                #   400.10000000000002）**不相等** ⇒ 该点判不出"已完成"，
                                #   于是重测一遍、同一波长在文件里出现两行。
                                rows_txt.append((round(float(p[0]), 4),
                                                 line.rstrip('\n')))
                            except ValueError:
                                continue
                # ★ 2026-10-24（P0）：列结构必须与**当前写入格式**一致。
                #   旧版/手工文件的列数不同，追加 9 列会把整份文件弄成参差行
                #   （下游按列取值时会静默错位）。
                _EXPECT_HDR = ('wavelength_nm,cps,cps_bg_sub,total_counts,'
                               'peak_bin,peak_bin_idx,nrec,elapsed_s,cps_sigma')
                if (hdr_line or '').strip() != _EXPECT_HDR:
                    emit({'t': 'issue',
                          'msg': '续扫被拒绝：表头与当前版本不一致（列会错位）\n'
                                 '  文件表头：%s\n  当前格式：%s\n'
                                 '  旧版文件请改为新建扫描。'
                                 % ((hdr_line or '（没有表头）'), _EXPECT_HDR)})
                    return
                done = dict(rows_txt)
                # ★ 2026-11-11（P0）：每波长**已落盘行数**。
                #   为什么需要：分界重叠点与上一段末点同波长，靠 `is_ov` 标记
                #   绕过"已完成"判定（见主循环）。于是**每次续扫都会把重叠点
                #   再测一遍、在同一文件里追加第三行同波长数据** —— 续扫三次
                #   就三行，`_bins.csv` 同步多行，下游按波长取点全部错位。
                #   现在用行数做判据：该波长已有 2 行（正常点 + 重叠点）就不再重测。
                done_cnt = {}
                for _w, _line in rows_txt:
                    done_cnt[_w] = done_cnt.get(_w, 0) + 1
                # ★ 2026-11-11（P1）：本次是第几次跑这份文件。续扫是"追加"，
                #   每次都会再写一套 # ok= / # peak_nm= 尾行 —— 文件里于是有
                #   多套"最终结论"，读的人不知道信哪一段。给每段打 run 号，
                #   并约定：**最后一段 # run_begin 之后的那套尾行**才是本次结果。
                _run_no = sum(1 for _l in hdr_txt
                              if _l.startswith('# run_begin')) + 1

                # ★ 2026-10-08 ②：表头参数校验。把续扫文件里的测量条件与本次
                #   要跑的条件比一遍 —— **步长不一致必须拒绝**（波长栅格都不同，
                #   硬接起来就是错位的谱）；其余条件（累加次数 / 高压 / 光栅 /
                #   狭缝 / 出口缝刻度）不一致时明确告警但继续，
                #   因为"接在一起但不是同一条件"是实验事实，程序不该替人做主，
                #   但也不能装作没看见（跨条件的数据不可直接比较）。
                hdr = {}
                for m in re.finditer(r'([A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*)\s*=\s*([^\s]+)',
                                     ''.join(hdr_txt)):
                    hdr.setdefault(m.group(1), m.group(2))
                if hdr:
                    # ★ 2026-11-07：分段定义必须精确一致 —— 段划分不同（起止/步长/
                    #   逐段 nrec 任一不同）⇒ 栅格与波长归属都不同，接起来必然错位。
                    _file_segs = hdr.get('segs') or ''
                    _cur_segs = _segs_key(segs) if segs else ''
                    if segs or _file_segs:
                        if _file_segs != _cur_segs:
                            emit({'t': 'issue',
                                  'msg': '续扫被拒绝：分段定义不一致\n'
                                         '  文件：%s\n  本次：%s\n'
                                         '  段划分不同（起止/步长/nrec 任一不同）'
                                         '⇒ 接起来会错位。'
                                         % (_file_segs or '（非分段）',
                                            _cur_segs or '（非分段）')})
                            return
                    else:
                        try:
                            h_step = float(hdr.get('step', 'nan'))
                        except ValueError:
                            h_step = float('nan')
                        if h_step == h_step and abs(h_step - step) > 1e-6:
                            emit({'t': 'issue',
                                  'msg': '续扫被拒绝：步长不一致（文件 %.4f nm / 本次 %.4f nm）'
                                         '——波长栅格不同，接起来会错位' % (h_step, step)})
                            return
                        # ★ 2026-10-24（P0）：起止波长也要一致 —— 否则会往另一个波段的
                        #   文件里追加本段数据（文件头说 A 段、内容混进 B 段，下游无法分辨）。
                        try:
                            h_start = float(hdr.get('start', 'nan'))
                            h_stop = float(hdr.get('stop', 'nan'))
                        except ValueError:
                            h_start = h_stop = float('nan')
                        _tol = max(abs(step), 1e-6)
                        if ((h_start == h_start and abs(h_start - start) > _tol)
                                or (h_stop == h_stop and abs(h_stop - stop) > _tol)):
                            emit({'t': 'issue',
                                  'msg': '续扫被拒绝：起止波长不一致\n'
                                         '  文件：%.4f ~ %.4f nm（step %.4f）\n'
                                         '  本次：%.4f ~ %.4f nm（step %.4f）\n'
                                         '  请改用同一参数范围续扫，或新建。'
                                         % (h_start, h_stop, h_step, start, stop, step)})
                            return
                    diffs = []
                    if not segs:
                        try:
                            h_nrec = int(float(hdr.get('nrec', '0')))
                        except ValueError:
                            h_nrec = 0
                        if h_nrec and h_nrec != nrec:
                            diffs.append('累加次数 %d → %d' % (h_nrec, nrec))
                    for key, label in (('grating', '光栅'), ('slit', '入口缝'),
                                       ('出口缝刻度', '出口缝刻度'),
                                       ('HV', '高压'), ('BWTH', 'BWTH')):
                        a, b = hdr.get(key), None
                        if key == 'HV':
                            b = '%.0f' % (-abs(self.fv('AUX2?') or 0.0) * HV_SCALE)
                        elif key == 'BWTH':
                            b = str(self.qy('BWTH?') or '?')
                        elif key == 'grating':
                            _g = ctypes.c_int(0)
                            if self.sham_ok:
                                self.cif.ShamrockGetGrating(0, ctypes.byref(_g))
                            b = str(_g.value)
                        elif key == 'slit':
                            _s = ctypes.c_float(0)
                            if self.sham_ok:
                                self.cif.ShamrockGetAutoSlitWidth(0, 1, ctypes.byref(_s))
                            b = '%.1f' % _s.value
                        elif key == '出口缝刻度':
                            try:
                                b = (sp_optics.exit_slit_text() or '').split()[0] \
                                    if sp_optics.exit_slit_text() else ''
                            except Exception:
                                b = ''
                        if a and b and a != b:
                            diffs.append('%s %s → %s' % (label, a, b))
                    # ★ 2026-10-10：光栅**策略**也要核对 —— 分界不同 ⇒ 段划分不同，
                    #   同一个波长在两份数据里可能落在不同光栅上，接起来没有意义。
                    #   （不换模式记 0、自动换记分界值；文件里没这行时按 0 兜底，
                    #     这样「旧文件（不换）+ 新请求（自动换）」也能被抓出来。）
                    try:
                        _a_grs = float(hdr.get('gr_switch', '0') or 0)
                    except (TypeError, ValueError):
                        _a_grs = 0.0
                    _b_grs = float(c['gr_switch'] or 0.0)
                    if abs(_a_grs - _b_grs) > 1e-6:
                        diffs.append('光栅分界 %.4f → %.4f' % (_a_grs, _b_grs))
                    if diffs:
                        emit({'t': 'issue',
                              'msg': '⚠ 续扫条件与文件头不同：%s\n'
                                     '  接在同一文件里的数据跨条件，「不可直接比较」；'
                                     '如无必要建议改为新建。' % '；'.join(diffs)})

                emit({'t': 'log', 'msg': '续扫：%s 已有 %d 个点，将跳过'
                                         % (os.path.basename(csv_path), len(done))})
            except (OSError, UnicodeError):
                emit({'t': 'issue',
                      'msg': '续扫文件打不开或不是 UTF-8 编码 → 改为新建'})
                done = {}
            else:
                csv_path = rp        # ★ 校验通过才认这个路径（越界/步长不符已 return）

        is_new = not os.path.exists(csv_path)
        self.current_data_file = csv_path   # ★ rc46：供重连快照给出当前数据文件
        # 预估耗时：用现场实测的固定成本（见文件头 SCAN_*_S 注释）
        # ★ 2026-09-26：改用提速后的固定等待 + 二进制读数成本
        # ★ 2026-10-20：settle 按步长估（c['settle']>0 时用它强制值）
        # ★ 2026-11-07：分段扫描按**每段自己的**步长/nrec 估；段间还多一次
        #   大跳步的 settle（按上一段末 → 本段首的位移算）。
        if segs:
            est_s = 0.0
            _prev_end = None
            for _x in segs:
                _settle_est = (c['settle'] if float(c.get('settle') or 0) > 0
                               else settle_for(abs(float(_x['step']))))
                if _prev_end is not None:
                    est_s += SCAN_MOVE_S + settle_for(abs(_x['start'] - _prev_end))
                est_s += _x['n'] * (SCAN_MOVE_S + _settle_est + SCAN_FIX_FAST_S
                                    + _x['nrec'] * (self.rec_window + 0.05) + SCAN_BINB_S)
                _prev_end = _x['stop']
            per_pt = est_s / max(n, 1)
            est_s += (n_tasks - n) * per_pt        # 分界重叠点（若有）
        else:
            _settle_est = (c['settle'] if float(c.get('settle') or 0) > 0
                           else settle_for(abs(float(step))))
            per_pt = (SCAN_MOVE_S + _settle_est + SCAN_FIX_FAST_S
                      + nrec * (self.rec_window + 0.05) + SCAN_BINB_S)
            est_s = n_tasks * per_pt
        # ★ 2026-10-10：点数用 tasks 长度（按波长自动换光栅时可能比 n 多 1 个分界重叠点），
        #   并把"扫描中途切光栅"的时间也估进去（每次 56~62 s，按 GRATING_SWITCH_S 计）。
        _sw_s = sw_count * GRATING_SWITCH_S
        est_s += _sw_s
        emit({'t': 'log', 'msg': '═' * 58})
        if segs:
            emit({'t': 'log', 'msg': '分段扫描开始：共 %d 段，合计 %d 点%s'
                                     % (len(segs), n,
                                        ('（含分界重叠点，共 %d 点）' % n_tasks)
                                        if n_tasks != n else '')})
            for _i, _x in enumerate(segs, 1):
                emit({'t': 'log', 'msg': '  段 %d/%d：%.4f → %.4f nm，步长 %.4f nm，'
                                         '每点 %d 条，%d 点'
                                         % (_i, len(segs), _x['start'], _x['stop'],
                                            _x['step'], _x['nrec'], _x['n'])})
            emit({'t': 'log', 'msg': '段间空隙为未测量区间 —— 曲线/分析不得跨段连线'})
        else:
            _ov_note = ('（含分界重叠点，共 %d 点）' % n_tasks) if n_tasks != n else ''
            emit({'t': 'log', 'msg': '波长扫描开始：%.2f → %.2f nm，步长 %.3f nm，%d 点%s，'
                                     '每点 %d 条' % (wls[0], wls[-1], step, n, _ov_note, nrec)})
        emit({'t': 'log', 'msg': '预计耗时约 %s（平均每点约 %.1f 秒；切换光栅 %d 次各加约 %.0f 秒）'
                                 % (('%.0f 秒' % est_s) if est_s < 90
                                    else ('%.0f 分钟（%.1f 小时）' % (est_s / 60.0, est_s / 3600.0)),
                                    per_pt, sw_count, GRATING_SWITCH_S)})
        if gr_sw > 0:
            emit({'t': 'log', 'msg': '光栅策略：按波长自动换 — 分界 %.1f nm'
                                     '（λ ≤ 分界用光栅 1 / λ > 分界用光栅 2）%s'
                                     % (gr_sw, '；本波段跨分界，扫描中途将切 1 次'
                                        if sw_count else
                                        '；本波段不跨分界，仅准备阶段选一次片')})
            emit({'t': 'log', 'msg': '⚠ 两段光栅不同 ⇒ 效率口径不同，曲线在分界处会有台阶；'
                                     '%s，'
                                     '但「跨分界的数据不可直接当一条连续谱用」'
                                     % ('分界处已插入重叠点（同波长两片各测一次）供归一化拼接'
                                        if _ov_count else
                                        '分界落在段间空隙，未插重叠点 → 缺少归一化基准')})
        if self.trig_mode == 'B':
            emit({'t': 'log', 'msg': '触发模式：内部 AUX1（模式 B）— 不需要 HiPIMS 触发线'})
        else:
            emit({'t': 'log', 'msg': '触发模式：外部 TTL（模式 A）— 需要外部触发源，'
                                     '程序不自己发 AUX1 门控脉冲'})
        emit({'t': 'log', 'msg': '文件：%s' % os.path.basename(csv_path)})
        emit({'t': 'log', 'msg': '═' * 58})

        bins_path = None
        bins_f = None
        if c['save_bins']:
            bins_path = csv_path.replace('.csv', '_bins.csv')
            bins_f = open(bins_path, 'a' if not is_new else 'w', encoding='utf-8')
            if is_new:
                # ★ 2026-10-08（P2-14）：补**时间轴**表头，让它是一份能直接当
                #   Z(X,Y) 矩阵用的文件（老 LabVIEW 的「保存原始3D数据.vi」产出的
                #   就是这种 波长×时间 的矩阵；以前这里只有一行元数据 + 一堆裸数字，
                #   拿去做 3D 图时"哪一列对应哪个时刻"全靠猜）。
                bins_f.write('# %s\n' % self._meta_line('波长扫描（全 bin / 3D 矩阵）'))
                bins_f.write('# Z(X,Y)：X = 波长 nm（每行一个波长）；'
                             'Y = 时间切片 bin#0..bin#%d（每列一个 bin）\n' % (NBINS - 1))
                bins_f.write('# 时间轴：bin#k 的时刻 = k × T_BIN = k × %.8f s'
                             '（本次 BWTH=%s，采样窗 %.4f s = %d × T_BIN）\n'
                             % (self.t_bin, self.bwth, self.rec_window, NBINS))
                if self.trig_mode == 'B':
                    bins_f.write('# ⚠️ 相对零点由「硬件触发」决定；模式 B（内部触发）'
                                 '没有绝对零点，只能比较相对时间，不要据此下寿命结论\n')
                else:
                    bins_f.write('# 模式 A 外部 TTL 触发：t=0 来自外部源，有物理意义\n')
                bins_f.write('# 值 = 该波长、该时间切片内的累计计数（未扣暗本底）\n')
                bins_f.write('%s\n' % ','.join(['wl_nm']
                                               + ['bin%d' % i for i in range(NBINS)]))
                bins_f.flush()

        # ★ rc45（P0-04）：**续扫本轮的所有权边界**。
        #   续扫是在既有 CSV 上追加；以前"终止 = 本轮数据作废"直接把整个文件
        #   删掉 ⇒ 上几轮已经采到的几百个点一起没了。现在先把本轮开始前的
        #   文件状态记下来，终止时只回滚**本轮追加的部分**。
        _round_state = None
        if not is_new:
            _round_state = _scan_round_state(csv_path, bins_path)

        # ★ seq0 已在函数入口拍好（见上），这里不再重复拍 —— 重复拍会把中止序号吃掉
        self.task_name = '波长扫描'          # task_running 由 @long_task 管（见装饰器注释）
        ok_pts = fail_pts = skip_pts = 0
        # ★ 2026-11-10（装机验证发现）：成功点里"读数为 0 counts"的个数。
        #   判空缓冲需要一个"期望计数地板"，而无光时选档探针读到的也是 0
        #   ⇒ 地板不存在 ⇒ 不判 ⇒ 0 被当成真实读数写盘（3/3 点全 0 也不吭声）。
        #   整谱全零 ≠ 测到 0 cps：它更可能是高压没开/光路被挡/信号线断。
        zero_pts = 0
        consec_fail = 0              # 连续读数失败（与时间扫描同口径，见下）
        # ★ 2026-11-10（P0-C）：光栅接缝比值。
        #   分界处会"用新光栅把分界前最后一点再测一次"，那两次读数是**同一波长、
        #   两片光栅各一次** —— 它们的比就是拼接归一化系数。以前只插点不算比值，
        #   跨分界那个台阶到底是真结构还是效率差，事后说不清。
        _last_pt = None              # 上一个成功点（w/g/cps/bg/total）
        seam = None                  # 本次扫描的接缝结果（最多一个分界）
        # ★ 2026-11-11（P0-B）：成功点序列，供扫描结束后算逐点质量标记。
        #   只在**结束时**算（孤立尖峰要全曲线才能判），所以不占逐点写盘路径。
        qc_pts = []                  # [(波长, cps, total_counts), ...]
        sat_pts = []                 # 2026-10-28：饱和点（波长, cps, 原因），尾行留痕
        partial_pts = 0              # 2026-11-05：本点实采条数 < nrec 的点数
        # ★ 2026-12-16（P1-14）：计划点 / 实测点 / 有效点分开记。
        #   外推统计只能基于**实际采到且可信**的点，不能拿计划栅格凑数。
        measured_wl = []
        valid_wl = []
        # ★ rc43（复审 P1-02）：有效点必须保留 (波长, 光栅, 任务序号) 身份，
        #   双光栅重叠时同一波长会有两条测量，不能按波长压成一个映射。
        valid_pts = []
        paused_s = 0.0               # 2026-11-11：暂停累计秒数（尾行留痕）
        got_set = set()              # 实际每点采到的记录条数（rc69：留痕用）
        bg_peak = 0.0            # 峰点处用的基线值（逐波长扣减时不是常数）
        t_start = time.time()
        peak_nm, peak_cps = None, 0.0
        # ★ P1-18：续扫也要有自己的条件快照（每轮 provenance 独立记录）。
        #   新建时它同时是 CSV 头/meta 的唯一来源；续扫时只喂 provenance。
        _snap = self._freeze_snapshot(u'波长扫描（光谱）')
        # ★ 2026-11-09：逐段统计（续扫跳过的段也保留，ok/fail 为 0）。
        seg_stats = [{'i': _i + 1, 'start': _s['start'], 'stop': _s['stop'],
                      'step': _s['step'], 'nrec': _s['nrec'], 'n': _s['n'],
                      'ok': 0, 'fail': 0, 'peak_nm': None, 'peak_cps': 0.0}
                     for _i, _s in enumerate(segs)]
        try:
            with open(csv_path, 'a' if not is_new else 'w', encoding='utf-8') as f:
                if is_new:
                    # ★ 冻结一次：CSV 头与 meta.json 同源（审查 2 / T15）
                    f.write('# %s\n' % _snap['line'])
                    f.write('# 触发模式=%s  start=%.4f stop=%.4f step=%.4f nrec=%d\n'
                            % (sp_optics.trig_csv_text(self.trig_mode),
                               start, stop, step, nrec))
                    # ★ 2026-10-10：「按波长自动换光栅」时，grating_req 写策略而非片号 ——
                    #   因为本文件里会出现**两片**光栅的数据，只写一个数会误导读数据的人。
                    _gr_req = ('自动(按波长, 分界 %.4f nm)' % gr_sw) if gr_sw > 0 \
                        else (c['grating'] or '当前')
                    f.write('# T_BIN=%.6gs window=%.6gs nbins=%d bg_mode=%s bg_at_start=%.1f bg_src=%s grating_req=%s\n'
                            % (self.t_bin, self.rec_window, NBINS, bg_mode, bg0,
                               bg_src, _gr_req))
                    if segs:
                        # ★ 2026-11-07：分段定义必须随文件走 —— 续扫要按它
                        #   精确比对（段划分不同 ⇒ 两份数据接不起来）。
                        f.write('# segs=%s\n' % _segs_key(segs))
                        f.write('# 分段扫描：共 %d 段，按起始波长升序执行；'
                                '段间空隙为未测量区间（曲线/分析不得跨段连线）；'
                                '各段 nrec 见正文段头\n' % len(segs))
                    if gr_sw > 0:
                        # gr_switch= 这个 key 是**给续扫校验用的**（见下方续扫段）：
                        # 分界不同 ⇒ 段划分不同，两份数据接不起来。
                        f.write('# gr_switch=%.4f  （光栅策略=按波长自动换：λ≤分界→光栅1/闪耀300nm，'
                                'λ>分界→光栅2/闪耀850nm；扫描中途切换 %d 次；分界重叠点 %d 个）\n'
                                % (gr_sw, sw_count, _ov_count))
                        f.write('# ⚠ 本文件含「两种光栅」的数据（效率口径不同）⇒ 以 # [光栅 N] '
                                '注释行分段；跨分界「不可直接当一条连续谱」（分界处有台阶），'
                                '%s\n'
                                % ('重叠点供两段归一化拼接' if _ov_count
                                   else '分界落在段间空隙，未插重叠点 → 缺少归一化基准'))
                    f.write('# BWTH=%d read_mode=%s（2026-09-26 提速：二进制读数 + 按光强选窗口；'
                            '2026-10-07 自动选档封顶 BWTH<=%d）\n'
                            % (self.bwth, SCAN_READ_MODE, MAX_AUTO_BWTH))
                    # ★ 2026-11-11 真机：A 档文件第 1 行写「t=0 有物理意义」，
                    #   这里却一律写「内部触发下时间轴无意义」—— 同一文件两句话
                    #   打架，A 档数据会被误读。按模式分开写。
                    if self.trig_mode == 'A':
                        f.write('# ⚠️ 本文件为光谱（光强 vs 波长）。t=0 来自外部触发源，'
                                '有物理意义；但本次未做 t=0 抖动/重复性定量评估，'
                                '仍不可用于时间分辨/寿命结论\n')
                    else:
                        f.write('# ⚠️ 本文件为光谱（光强 vs 波长），内部触发下的时间轴无意义，'
                                '不可用于时间分辨/寿命结论\n')
                    # ★ 2026-10-11：补一行"这一列是什么"，并加上 cps_sigma 列。
                    #   光子计数是随机过程 —— N 个计数的统计不确定度是 √N，
                    #   所以 cps 本身自带不确定度，数据文件应当把它带上，
                    #   否则任何下游分析（不只是本项目的出图脚本）都只能当它是精确值。
                    f.write('# cps_sigma = cps/√N（N=total_counts，泊松计数统计）：'
                            'N 越小它越大，是测量固有的分辨能力，不是"误差估计"\n'
                            '# ★ 2026-12-16（D 阶段）：cps_sigma 只对应「原始强度 cps」。'
                            'cps_bg_sub = cps − 背景，其 σ 还取决于基线自身不确定度'
                            '（未单独计入）——不要把 cps_sigma 当 cps_bg_sub 的 σ\n'
                            '# ★ rc43（P1-03）：total_counts=0 时 σ 未定义，本列留空'
                            '（不是 0；零计数点见 quality.zero_counts）\n')
                    f.write('wavelength_nm,cps,cps_bg_sub,total_counts,peak_bin,peak_bin_idx,'
                            'nrec,elapsed_s,cps_sigma\n')
                    # ★ 2026-11-10（P0-A）：同目录写 `<stem>.meta.json`。
                    #   与上面的 CSV 头同源（_meta_dict → _cond_now），
                    #   是"给程序读"的那一份；CSV 头仍是给人看的权威。
                    self._write_meta_json(csv_path, u'波长扫描（光谱）', {
                        'start': start, 'stop': stop, 'step': step,
                        'nrec': nrec, 'grating_req': _gr_req,
                        'gr_switch': gr_sw, 'bg_mode': bg_mode,
                        'segs': segs or []}, snap=_snap)
                f.flush()
                # ★ 2026-11-11（P1）：每轮数据的起点标记。续扫是追加写，没有它
                #   就分不清"哪一段尾行属于哪一轮"（文件里会有多套 # ok=）。
                #   约定：取**最后一条** # run_begin 之后的尾行作为本次结果。
                f.write('# run_begin run=%d ts=%s mode=%s skipped=%d\n'
                        % (_run_no, time.strftime('%Y-%m-%d %H:%M:%S'),
                           ('resume' if _run_no > 1 else 'new'), len(done)))
                # ★ P1-18：每一轮独立 provenance（续扫跨多次采集条件时不再混成一笔）
                _prov_path = self._append_scan_provenance(
                    csv_path, _snap, _run_no, len(done), phase='started',
                    extra={'bg_mode': bg_mode})
                if _prov_path:
                    f.write('# provenance=%s run=%d\n'
                            % (os.path.basename(_prov_path), _run_no))
                # ★ 2026-10-29：新连接后的第一条扫描先预热（见 _scan_warmup）
                if self._warmup_pending:
                    self._warmup_pending = False
                    if not self.stop_requested(seq0, term0):
                        self._scan_warmup(start, c, term0)
                done_seq = 0
                # ★ 2026-10-10：主循环改为遍历 **tasks**（波长 × 目标光栅），不再是裸 wls。
                #   不换模式时 tasks 与 wls 一一对应，行为与改前完全一致（回归靠用例 1/37 钉住）。
                cur_g = tasks[0]['g'] if tasks else 0   # 当前生效光栅（准备阶段已切好）
                # ★ rc45（P0-02）：**实际**光栅号（沿用模式 = 当前转塔上的那片）。
                #   标定修正与质量分类都必须按它选表，不能按波长推断。
                cur_actual_g = self._current_grating()
                marked_g = None                          # 已写进文件头的"当前段光栅"
                marked_seg = None                        # 已写进文件头的"当前分段扫描段"
                n_seg = len(segs) if segs else 1
                for idx, t in enumerate(tasks):
                    w, want_g, is_ov = t['w'], t['g'], t['ov']
                    if self.terminated(term0):
                        emit({'t': 'log', 'msg': '收到「终止」请求 → 立即停止，'
                                                 '本次数据作废（第 %d/%d 点未采集）'
                                                 % (idx + 1, n_tasks)})
                        break
                    if self.aborted(seq0):
                        emit({'t': 'log', 'msg': '收到中止请求 → 扫描在第 %d/%d 点停止'
                                                 % (idx + 1, n_tasks)})
                        break
                    # ★ 暂停闸门：在"设波长"之前停，所以不会移动单色仪，
                    #   也不会动 SR430 —— 暂停期间仪器状态干净，随时可继续。
                    self._pause_i, self._pause_n, self._pause_nm = idx + 1, n_tasks, w
                    self._pause_pos = '%d/%d  %.2f nm' % (idx + 1, n_tasks, w)
                    # ★ 2026-10-08：必须把 term0 一起交进去 —— 否则"暂停中点终止"
                    #   会被闸门吞掉（见 wait_if_paused 的注释）。
                    # ★ 2026-11-11（P1）：暂停时长单独累计 —— 见文件尾 # paused_s=。
                    _tp0 = time.time()
                    if self.wait_if_paused(seq0, term0):
                        break
                    paused_s += time.time() - _tp0
                    # ★ 2026-10-08：与续扫读文件时同一口径 —— 都用 round(w,4) 当键，
                    #   否则 start+i*step 的浮点误差（如 400.10000000000002）
                    #   会让"已完成"的点判不出来，重测一遍、同一波长写两行。
                    # ★ 2026-10-10：**重叠点不参与"已完成"判定** —— 它与上一段末端
                    #   同波长，若也去查 done 会被误判为"已采过"而整段丢失。
                    # ★ 2026-11-11（P0）：但重叠点**不能无条件重测** —— 那会让每次
                    #   续扫都在同一文件里追加一行同波长数据。判据改成"该波长已有
                    #   几行"：<2 才补测（正常点 + 重叠点 = 2 行即齐），见 done_cnt。
                    _wk = round(w, 4)
                    if is_ov:
                        if done_cnt.get(_wk, 0) >= 2:
                            skip_pts += 1
                            continue
                    elif _wk in done:
                        skip_pts += 1
                        continue
                    # ★ 2026-11-09：本点是否是"某段的第一个实际采集点"。
                    #   基于 marked_seg（只在真正采集时更新）⇒ 续扫跳过的点不会
                    #   把段首稳定/丢弃点提前消耗掉。
                    is_seg_start = bool(segs and t['seg'] != marked_seg)
                    # ★ 2026-10-10 段切换：目标光栅与当前不同 → 先切（56~62 s）再设波长。
                    #   放在暂停闸门**之后**：暂停期间不该动仪器（切光栅是大动作）。
                    #   切完必须重新设波长 —— 换片后单色仪的波长-驱动关系变了。
                    if want_g and want_g != cur_g:
                        emit({'t': 'log', 'msg': '── 进入光栅 %d 段（%.4f nm 起），'
                                                 '先切光栅…' % (want_g, w)})
                        if not self._switch_grating(want_g, seq0, term0,
                                                    stage='（扫描中，请勿操作仪器）'):
                            break
                        cur_g = want_g
                        cur_actual_g = want_g
                        # ★ 2026-11-09：换片后波长-驱动关系变了 ⇒ 旧的"上次设的
                        #   波长"不能拿来算位移（会低估 settle）。清掉，让换片后
                        #   第一次设波长按"大行程"给足 SETTLE_MAX_S。
                        self._prev_set_wl = None
                    # ★ 2026-11-07：分段扫描的段头（'#' 开头 ⇒ 8 列结构不变）。
                    #   段头在**该段第一个实际采集点**前写一次；续扫跳过的点不算。
                    if segs and t['seg'] != marked_seg:
                        _sx = segs[t['seg'] - 1]
                        # ★ 2026-11-09：段间衔接留痕（上段末 → 本段首、跳步、空隙、
                        #   段首 settle 下限）。下游按它就知道空隙在哪、首点等多久。
                        if t['seg'] > 1:
                            _prev = segs[t['seg'] - 2]
                            _jump = abs(_sx['start'] - _prev['stop'])
                            _gap = _sx['start'] - _prev['stop']
                            f.write('# [段间] %.4f nm（上段末）→ %.4f nm（本段首）：'
                                    '跳步 %.4f nm，空隙 %.4f nm 未测；段首 settle ≥ %.1f s\n'
                                    % (_prev['stop'], _sx['start'], _jump, _gap,
                                       SEG_START_SETTLE_S))
                            emit({'t': 'log',
                                  'msg': '   段间衔接：%.4f → %.4f nm（跳步 %.2f nm，'
                                         '空隙 %.2f nm 未测；段首 settle ≥ %.1f s）'
                                         % (_prev['stop'], _sx['start'], _jump,
                                            _gap, SEG_START_SETTLE_S)})
                        f.write('# [段 %d/%d] %.4f → %.4f nm，步长 %.4f nm，'
                                '每点 %d 条，%d 点（段间空隙未测量）\n'
                                % (t['seg'], n_seg, _sx['start'], _sx['stop'],
                                   _sx['step'], _sx['nrec'], _sx['n']))
                        marked_seg = t['seg']
                        emit({'t': 'log', 'msg': '── 进入第 %d/%d 段：%.4f → %.4f nm'
                                                 '（步长 %.4f，每点 %d 条）'
                                                 % (t['seg'], n_seg, _sx['start'],
                                                    _sx['stop'], _sx['step'],
                                                    _sx['nrec'])})
                    # ★ 段 / 重叠点写进 CSV 注释行（'#' 开头 ⇒ 出图与解析脚本一律忽略，
                    #   不改变 8 列结构；但人从上往下读能立刻看出"哪几行属于哪片光栅"）。
                    #   顺序：先写"本段用哪片"的段头，再写（若是）重叠点说明。
                    if want_g and want_g != marked_g:
                        f.write('# [光栅 %d] 自 %.4f nm 起本段使用光栅 %d\n'
                                % (want_g, w, want_g))
                        marked_g = want_g
                    if is_ov:
                        f.write('# [重叠点] %.4f nm 用光栅 %d 再测一次'
                                '（与上一段同波长、两片各一次，供两段效率归一化拼接）\n'
                                % (w, want_g))

                    t_a = time.time()
                    # ★ rc45（P0-02）：按**实际光栅**选标定表
                    _act_g = (want_g if want_g in (1, 2)
                             else (cur_actual_g or self._current_grating()))
                    rc, _dl = self._set_wl(w, grating=_act_g)
                    if rc is None or rc != SHAMROCK_OK:
                        emit({'t': 'log', 'msg': '  %.3f nm 设波长失败(rc=%s)，跳过'
                              % (w, self._rc_text(rc))})
                        fail_pts += 1
                        if segs:
                            seg_stats[t['seg'] - 1]['fail'] += 1
                        continue
                    # ★ 2026-11-09：段首点用 settle 下限（大跳步后振铃按线性模型
                    #   会估短）；c['settle']>0 显式强制时尊重用户值。
                    _settle_s = self._settle_wait(c)
                    if is_seg_start and float(c.get('settle') or 0) <= 0:
                        _settle_s = max(_settle_s, SEG_START_SETTLE_S)
                    time.sleep(_settle_s)
                    # ★ 2026-11-09：可选段首丢弃点（seg_warmup=1），吸收跳步瞬态。
                    if is_seg_start and int(c.get('seg_warmup') or 0):
                        _disc = self.read_records(1, term0)
                        if _disc is not None:
                            emit({'t': 'log',
                                  'msg': '   段首丢弃 1 条（%.4f nm，%d counts）'
                                         % (w, sum(_disc[0]))})
                    t_b = time.time()

                    # ★ 2026-11-07：每段可带独立 nrec（弱峰多累加）；单段时就是全局值。
                    t_nrec = int(t.get('nrec') or nrec)
                    _res = self._read_point_resilient(w, t_nrec, term0,
                                                      retry=_retry_n, retry_gap=_retry_gap,
                                                      exp_counts=_exp_cnt)
                    t_c = time.time()
                    if _res[0] is None:
                        # ★ rc69：终止不是"读数失败"。长 nrec 单点内按终止时，
                        #   _wait_records 立即返回 None；这里直接按终止收尾，
                        #   不把当前点计入 fail（否则尾行会写 fail=1 误导）。
                        if self.terminated(term0):
                            emit({'t': 'log',
                                  'msg': '收到「终止」请求 → %.3f nm 当前点作废，'
                                         '本次数据整体作废（已采 %d 点也一并作废）'
                                         % (w, ok_pts)})
                            break
                        fail_pts += 1
                        if segs:
                            seg_stats[t['seg'] - 1]['fail'] += 1
                        consec_fail += 1
                        emit({'t': 'log', 'msg': '  %.3f nm 读数失败，跳过（连续第 %d 次）'
                                                 % (w, consec_fail)})
                        # ★ 2026-10-09：与时间扫描拉到同一口径 —— 连续失败到上限就停，
                        #   不再一个点一个点地白跑下去。
                        #   典型场景：**扫描中途** SR430 掉电 / 拔 GPIB 线 / 高压没了
                        #   （心跳探活在长任务期间是让路的，所以这段时间没人报"掉线"）。
                        #   原来这里只"跳过"，于是一份几百点的扫描会**每个点都失败**
                        #   却照样扫到结束（几十分钟），最后出一份几乎空的文件，
                        #   只在日志里逐行刷"读数失败" —— 人根本不会去看，
                        #   还以为"扫完了、只是信号弱"。
                        #   ⚠ 阈值常量沿用 TSCAN_MAX_FAIL（名字带 TSCAN 是历史原因，
                        #     用意就是"最大连续失败"，两边应当同口径）。
                        if consec_fail >= self.TSCAN_MAX_FAIL:
                            emit({'t': 'issue', 'msg': '连续 %d 个点读不到计数 → 停止扫描。'
                                                       '常见原因：SR430 掉电 / GPIB 线松了 / '
                                                       '高压未加 / 触发没被接受（光没进来）。'
                                                       '已采到的 %d 个点已保存。'
                                                       % (consec_fail, ok_pts)})
                            # ★ 2026-10-22：熔断时用 *IDN? 探针分清"仪器掉线"与
                            #   "在线但触发/进光故障"（如 AUX1→TRIGGER 接触不良）——
                            #   顶灯该红才红，别让"信号弱"背锅。
                            if not self._probe_sr430():
                                self._mark_sr430_down(u'扫描期间连续 %d 点读数失败'
                                                      % consec_fail)
                            break
                        continue
                    consec_fail = 0
                    # ★ 2026-09-26：前两点打印分段计时，用来定位耗时去向。
                    #   期望：设波长+settle ≈ 1.3 s，准备 ≈ 0.4 s，触发等待 ≈ 0.4 s，
                    #   收尾+读数 ≈ 0.3 s ⇒ 合计 ≈ 2.4 s。
                    if idx < 2:
                        tm = getattr(self, 'last_timing', (0.0, 0.0, 0.0))
                        emit({'t': 'log',
                              'msg': '  [计时] %.1f nm：设波长+settle=%.2f s | 准备=%.2f s | '
                                     '触发等待=%.2f s | 收尾+读数=%.2f s | 本点合计=%.2f s'
                                     % (w, t_b - t_a, tm[0], tm[1], tm[2], t_c - t_a)})

                    counts, n_got, _sr, _rt, _st = _res
                    if t_nrec > 1 and int(n_got) < int(t_nrec):
                        partial_pts += 1
                    got_set.add(int(n_got))
                    total = sum(counts)
                    span = n_got * self.rec_window
                    cps = total / span if span > 0 else 0.0
                    pk = max(counts) if counts else 0
                    pidx = (counts.index(pk) + 1) if counts else 0
                    el = time.time() - t_start
                    # ★ 2026-10-07：暗本底**按当前波长**取值（bg_mode='scan' 时线性插值），
                    #   不再是"一个数扣全场"。bg_here 随波长变，所以要逐点算。
                    # ★ 终止：**已经采完但还没落盘** —— 这一刻丢弃该点，
                    #   这就是"终止"与"中止"的实质差别。
                    if self.terminated(term0):
                        emit({'t': 'log', 'msg': '收到「终止」请求 → %.1f nm 这一点作废不落盘'
                                                 '（已采 %d 点保留）' % (w, ok_pts)})
                        break
                    bg_here, _src_here = self.bg_at(w, bg_mode)
                    # σ = √N /(nrec·window) = cps/√N（见文件头的列说明）
                    # ★ rc43（复审 P1-03）：N=0 时 σ 未定义，不能写成 0（会被当成零误差）。
                    _sig = (cps / (float(total) ** 0.5)) if total > 0 else None
                    # ★ 2026-10-28：饱和判定（削顶/超饱和阈）—— 值不可信但照样落盘
                    # ★ 2026-10-29：先在 _read_point_resilient 里静置重测一次；
                    #   重测正常就按新值落盘，并留一行日志说明该点曾饱和过。
                    if _sr:
                        sat_pts.append((w, cps, _sr))
                        emit({'t': 'issue',
                              'msg': u'★ 第 %d 点 %.3f nm 饱和：%s → 该点数值不可信'
                                     % (idx + 1, w, _sr)})
                    elif _st:
                        emit({'t': 'log',
                              'msg': u'  第 %d 点 %.3f nm 曾饱和 → 重测后正常 %.0f cps'
                                     % (idx + 1, w, cps)})
                    f.write('%.4f,%.1f,%.1f,%d,%d,%d,%d,%.1f,%s\n'
                            % (w, cps, cps - bg_here, total, pk, pidx, n_got, el,
                               ('' if _sig is None else '%.1f' % _sig)))
                    f.flush()                      # ★ 逐点落盘 → 断了也不丢
                    self._mark_bg_applied(_src_here)  # ★ P1-11：落盘才算扣过
                    if total <= 0:
                        zero_pts += 1
                    qc_pts.append((w, cps, total))
                    # ★ P1-14：实测/有效口径独立于计划 tasks（失败/跳过/饱和不算有效）
                    _wl_key = round(float(w), 4)
                    measured_wl.append(_wl_key)
                    if not _sr and total > 0 and int(n_got) == int(t_nrec):
                        valid_wl.append(_wl_key)
                        valid_pts.append((_wl_key, _act_g, idx))
                    # ★ 2026-11-10（P0-C）：接缝比值 —— 只**记录**，不改任何数值。
                    #   触发条件：本点是分界重叠点（用新光栅重测分界前最后一点），
                    #   且上一个成功点正是**同波长、另一片光栅**。
                    #   两个比值都给：
                    #     ratio_raw = 原始 cps 之比（两片效率 + 暗本底的混合）
                    #     ratio_net = 扣基线后之比（只反映效率差，拼接时该用这个）
                    #   相对不确定度按泊松：σ_rel = √(1/N₁ + 1/N₂)。
                    if is_ov:
                        _ok_ref = (_last_pt is not None
                                   and abs(_last_pt['w'] - w) < 1e-9
                                   and _last_pt['g'] != _act_g)
                        if _ok_ref:
                            _r_raw = (cps / _last_pt['cps']
                                      if _last_pt['cps'] > 0 else None)
                            _den = _last_pt['cps'] - _last_pt['bg']
                            _r_net = ((cps - bg_here) / _den) if _den > 0 else None
                            _ru = (math.sqrt(1.0 / total + 1.0 / _last_pt['total'])
                                   if total > 0 and _last_pt['total'] > 0 else None)
                            seam = {'wl': w, 'g_old': _last_pt['g'], 'g_new': _act_g,
                                    'ratio_raw': _r_raw, 'ratio_net': _r_net,
                                    'rel_u': _ru,
                                    'n_old': _last_pt['total'], 'n_new': total,
                                    'cps_old': _last_pt['cps'], 'cps_new': cps}
                            f.write('# [光栅接缝] %.4f nm：光栅%d→%d 同波长各测一次，'
                                    '比值(新/旧) 原始=%s 扣基线=%s；'
                                    '相对不确定度 %s（泊松，N=%d/%d）\n'
                                    % (w, _last_pt['g'], want_g,
                                       ('%.4f' % _r_raw) if _r_raw is not None else '?',
                                       ('%.4f' % _r_net) if _r_net is not None else '?',
                                       ('%.3f' % _ru) if _ru is not None else '?',
                                       _last_pt['total'], total))
                            f.flush()
                            emit({'t': 'log',
                                  'msg': ('   光栅接缝 %.4f nm：比值(新/旧) 原始=%s '
                                          '扣基线=%s（±%s）→ 后处理按它把两段拼平'
                                          % (w,
                                             ('%.4f' % _r_raw) if _r_raw is not None else '?',
                                             ('%.4f' % _r_net) if _r_net is not None else '?',
                                             ('%.3f' % _ru) if _ru is not None else '?'))})
                        else:
                            seam = {'wl': w, 'missing': True,
                                    'g_old': (_last_pt or {}).get('g'),
                                    'g_new': _act_g}
                            f.write('# [光栅接缝] %.4f nm：没有可用的同波长旧光栅参照点'
                                    ' → 无法给出归一化比值\n' % w)
                            f.flush()
                            emit({'t': 'log',
                                  'msg': '   光栅接缝 %.4f nm：缺同波长参照点 → 无法归一化'
                                         '（跨分界只能当两条谱看）' % w})
                    _last_pt = {'w': w, 'g': _act_g, 'cps': cps, 'bg': bg_here,
                                'total': total}
                    if bins_f:
                        bins_f.write('%s\n' % ','.join(
                            ['%.4f' % w] + [str(x) for x in counts]))
                        bins_f.flush()
                    ok_pts += 1
                    if cps - bg_here > peak_cps:
                        peak_cps, peak_nm, bg_peak = cps - bg_here, w, bg_here
                    if segs:
                        _st = seg_stats[t['seg'] - 1]
                        _st['ok'] += 1
                        if cps - bg_here > _st['peak_cps']:
                            _st['peak_cps'] = cps - bg_here
                            _st['peak_nm'] = w

                    done_seq += 1
                    # ★ 逐点发 tick 心跳：客户端有"静默 3 秒即认为命令结束"的判据，
                    #   扫描每点约 2.6 秒、进度事件每 10 点才发一次，
                    #   不发心跳的话客户端会在扫描中途误判完成并断开连接。
                    # ★ 2026-09-27（R4）：除 msg 外补上**结构化字段**，
                    #   好让 GUI 直接拿 (波长, 计数) 逐点画实时曲线，
                    #   不必去解析这句人看的文本。msg 保留 —— 老客户端不受影响。
                    #     i/n        第几点 / 总点数（i 从 1 起）
                    #     nm         该点波长
                    #     cps        未扣本底计数率
                    #     cps_net    扣本底后的计数率（画曲线用这个）
                    emit({'t': 'tick',
                          'i': idx + 1, 'n': n_tasks, 'nm': w,
                          'cps': cps, 'cps_net': cps - bg_here,
                          # ★ 2026-11-07：段号（1 起）—— GUI 据此在段间空断开折线
                          #   （未测量区间不能被一条假直线连起来）；老客户端忽略即可。
                          'seg': t['seg'], 'nseg': n_seg,
                          'msg': '%d/%d  %.2f nm  %.0f cps'
                                 % (idx + 1, n_tasks, w, cps - bg_here)})
                    if done_seq % 10 == 0 or idx == n_tasks - 1:
                        emit({'t': 'progress', 'what': 'scan',
                              'done': idx + 1, 'total': n_tasks,
                              'text': '%.2f nm  %.0f cps（扣本底 %.0f）'
                                      % (w, cps, cps - bg_here)})
                    if ok_pts % 25 == 0:
                        emit({'t': 'log', 'msg': '  已完成 %d/%d 点，已用 %.1f 分钟，'
                              '当前 %.2f nm → %.0f cps'
                              % (idx + 1, n_tasks, el / 60.0, w, cps)})

                # ★ rc67：结尾摘要**无条件写**（以前只在测到峰时才写）——
                #   中途没扫完时，这份文件最需要的恰恰是"采了几个点 / 为什么停"。
                _ab = bool(self.aborted(seq0)) or self._pre_task_abort
                _tm = bool(self.terminated(term0))
                f.write('# ok=%d fail=%d skip=%d total_elapsed_s=%.1f '
                        'aborted=%d terminated=%d run=%d\n'
                        % (ok_pts, fail_pts, skip_pts, time.time() - t_start,
                           int(_ab), int(_tm), _run_no))
                # ★ 2026-11-11（P1）：暂停时长单独写一行。
                #   口径：`total_elapsed_s` 是**墙钟**（含暂停），`paused_s` 是其中
                #   被暂停占掉的部分 ⇒ 净采集时长 = 前者 − 后者。
                #   时间扫描的 elapsed_s 是**时间轴**（不含暂停，见 do_tscan）——
                #   两者本就不是同一个量，分别写清才不会被人拿去对比。
                if paused_s > 0:
                    f.write('# paused_s=%.1f（其中暂停占时；total_elapsed_s 为墙钟，'
                            '净采集时长 = total_elapsed_s − paused_s）\n' % paused_s)
                # ★ 2026-11-10：逐点 0 计数的点数留痕（部分为 0 也写，供 B 的 QC 用）。
                #   整谱全零时额外报红 —— 见下面。
                if zero_pts:
                    f.write('# zero_counts=%d/%d\n' % (zero_pts, ok_pts))
                    if ok_pts and zero_pts == ok_pts:
                        f.write('# ⚠ 整谱无计数：所有点 total_counts=0 —— '
                                '这不是"测到 0 cps"，先查信号链（高压/光路/鉴别器/线）\n')
                        # ★ 为什么必须报红：判空缓冲要一个"期望计数地板"，而无光时
                        #   选档探针读到的也是 0 ⇒ 地板不存在 ⇒ 不判 ⇒ 0 被当真实
                        #   读数写盘。2026-11-10 装机验证就是 3/3 点全 0、fail=0、
                        #   全程零提示 —— 用户会以为"扫完了、结果就是没光"。
                        emit({'t': 'issue', 'code': 'all_zero_counts',
                              'msg': (u'★ 整谱无计数：%d 个点全部读到 0 counts'
                                      u'（BWTH=%d，窗 %.3f s）→ 这份数据**不能当作'
                                      u'「测到 0 cps」。\n'
                                      u'   最可能：PMT 高压没开 / 光路被挡 / '
                                      u'鉴别器阈值过高 / 信号线断。\n'
                                      u'   0 值已按实际读数落盘（确实一个数都没计到），'
                                      u'但请先确认信号链再用。'
                                      % (ok_pts, self.bwth, self.rec_window))})
                # ★ 2026-11-11（P0-B）：逐点质量标记。
                #   ★ 只标记、不参与任何计算：cps / 峰表 / 曲线 / 出图一律不看它。
                #   ★ 为什么**不加第 10 列**：9 列结构是续扫（_EXPECT_HDR 逐字比对）
                #     与全部读方的约定，加列会让旧文件续扫/旧脚本错位。标记写成
                #     一行汇总（按波长查），效果一样而不破结构。
                #   ★ 为什么在结束时算：孤立尖峰要"整条曲线 + 中位数 + 邻域支撑"
                #     才判得出来（sp_curve._isolated_spikes），逐点写时还不知道后面。
                _qc = None
                if qc_pts:
                    try:
                        _cps_l = [x[1] for x in qc_pts]
                        _tot_l = [x[2] for x in qc_pts]
                        _spk = sp_curve._isolated_spikes(_cps_l)
                        _fl, _qs = sp_peaks.qc_summary(_cps_l, _tot_l, _spk)
                        _nz = [(qc_pts[_i][0], _ff)
                               for _i, _ff in enumerate(_fl) if _ff]
                        _qc = {'n_low': _qs['n_low'], 'n_spike': _qs['n_spike'],
                               'items': [{'wl': round(_w, 4), 'flags': _ff}
                                         for _w, _ff in _nz]}
                        if _nz:
                            f.write('# qc=low=%d,spike=%d  '
                                    '位1=低计数(total<%g) 位2=孤立尖峰；'
                                    '明细=波长:标志\n'
                                    % (_qs['n_low'], _qs['n_spike'],
                                       sp_peaks.QC_LOW_COUNTS))
                            f.write('# qc_flags=%s\n'
                                    % ','.join('%.4f:%d' % (_w, _ff)
                                               for _w, _ff in _nz))
                    except Exception as _e:      # noqa: BLE001
                        emit({'t': 'log',
                              'msg': u'逐点 QC 标记计算失败（不影响数据）：%r' % (_e,)})
                # ★ rc69：请求条数 vs **实际**条数 —— nrec 静默退化时，
                #   光看头部 nrec=8 会以为真的累加了 8 条；尾行把事实钉死。
                #   续扫一个点都没补时 got_set 为空，不写这一行（免得出现 nrec_got=0）。
                if got_set:
                    f.write('# nrec_req=%d nrec_got=%s\n'
                            % (nrec, ','.join(str(x) for x in sorted(got_set))))
                if segs:
                    # ★ 2026-11-07：全局 nrec 只是"未单独指定的段"的默认值 ——
                    #   逐段请求值单独留痕，否则读文件的人会以为整份都是 nrec=<全局>。
                    f.write('# nrec_req_by_seg=%s\n'
                            % ','.join(str(_x['nrec']) for _x in segs))
                # ★ 2026-10-28：饱和点单独留痕（9 列不变，读侧不受影响）
                if sat_pts:
                    f.write('# saturated=%d nm=%s\n'
                            % (len(sat_pts),
                               ','.join('%.4f' % x[0] for x in sat_pts)))
                if peak_nm is not None:
                    f.write('# peak_nm=%.4f peak_cps_bg_sub=%.1f bg_mode=%s bg_at_peak=%.1f\n'
                            % (peak_nm, peak_cps, bg_mode, bg_peak))
        finally:
            self.task_name = ''
            if bins_f:
                bins_f.close()

        el = time.time() - t_start
        # ★★ 2026-11-12（fun 定口径）：**终止 = 数据作废，不保留落盘**。
        #   与"中止"的根本分工：中止 = 中途停下但数据有用（可续扫）；
        #   终止 = 这次测的不是要的东西（参数错/光路被碰/样品变了），留着只会误导。
        #   ⇒ 把这一轮写出来的主数据/全bin/元数据全删掉，只留一条日志说明。
        #   边界：若终止到达时**所有点都已落盘**（竞态），数据其实是完整的，
        #   保留并按正常完成处理 —— 不能因为晚了几毫秒就把一份好数据删了。
        _tm_end = bool(self.terminated(term0))
        _drop_tm = _tm_end and ok_pts < n_tasks
        if _drop_tm:
            if not is_new:
                # ★ rc45（P0-04）：**续扫**终止只作废**本轮**追加的数据 ——
                #   此前几轮已经采到的点属于上一次实验，不能被这一轮的终止连坐。
                _rb_ok = _rollback_scan_round(csv_path, bins_path, _round_state,
                                              _run_no)
                emit({'t': 'issue', 'code': 'resume_round_discarded',
                      'msg': u'已终止：本次续扫追加的数据「作废」—— 已回滚到本轮开始'
                             u'（此前已完成的数据保留在原文件里）；本轮采到的 %d 点作废。\n'
                             u'   若确实要删掉整个历史扫描，请手工删除该文件。'
                             % ok_pts})
                log_to_file('波长扫描续扫被终止：本轮 %d 点作废（已回滚，历史数据保留）'
                            % ok_pts)
                if not _rb_ok:
                    emit({'t': 'issue', 'code': 'resume_rollback_incomplete',
                          'msg': u'★ 续扫回滚未完全成功 —— 请人工核对数据文件'})
            else:
                _gone_tm = _discard_data_files(csv_path, bins_path)
                emit({'t': 'issue',
                      'msg': '已终止：本次数据「作废、不保留落盘」—— 已删除 %d 个文件'
                             '（主数据/全bin/元数据），已采的 %d 点一并作废。\n'
                             '   若你其实想留下已采到的点，请用「中止」（不是「终止」）。'
                             % (len(_gone_tm), ok_pts)})
                log_to_file('波长扫描被终止：%d 点作废，已删除 %d 个文件'
                            % (ok_pts, len(_gone_tm)))
                csv_path, bins_path = None, None
        # ★ rc67：中途没扫完 / 有点失败 → 文件名里直接标原因（数据照样保留）。
        #   放在这里改名：文件都关了、done.json 与 scan_done 还没写 ⇒
        #   后面所有引用都用新名字，界面上看到的就是带原因的那个。
        _state = _scan_state(self, seq0, term0, ok_pts, skip_pts, fail_pts, n_tasks)
        # ★ 2026-12-16（D 阶段）：波长标定覆盖 / 外推状态（按本次实际任务的波长+光栅判）
        try:
            # ★ P1-13：用任务启动时冻结的标定表，不再在结束时现读磁盘。
            _wlc_q = (((_snap or {}).get('facts') or {}).get('wlcal_data')
                      or {})
            # 兼容旧字段：仍按**计划点**给 extrapolated_n（下游口径不变）。
            _over_wl = [round(float(_t['w']), 4) for _t in tasks
                        if wl_cal.extrapolated(_t['w'], _t.get('g'), _wlc_q)]
            # P1-14：按**实际有效点**统计，失败/跳过/饱和不混进来。
            # rc43（P1-02）：按真实测量点身份 (wl, grating, task_index) 统计，
            #   双光栅重叠时同一波长不会被合并成最后一片光栅。
            _valid_over = [round(float(_p[0]), 4) for _p in valid_pts
                           if wl_cal.extrapolated(_p[0], _p[1], _wlc_q)]
            _classes = {}
            for _p in valid_pts:
                _k = wl_cal.classify(_p[0], _p[1], _wlc_q)
                _classes[_k] = _classes.get(_k, 0) + 1
            _wlcal_q = {'coverage': wl_cal.coverage(_wlc_q),
                        'regions': wl_cal.regions(_wlc_q),
                        'extrapolated_n': len(_over_wl),
                        'extrapolated_wl': _over_wl[:20],
                        'extrapolated_valid_n': len(set(_valid_over)),
                        'extrapolated_valid_wl': sorted(set(_valid_over))[:20],
                        'valid_class_counts': _classes}
        except Exception:                        # noqa: BLE001
            _wlcal_q = None
        # ★ 2026-12-15（D 阶段）：质量摘要结构化写进 meta.json 的 `quality`。
        #   CSV 9 列不变、尾注保留 —— 下游按列名取列不受影响。
        if csv_path and os.path.exists(csv_path):
            try:
                self._set_meta_quality(csv_path, {
                    'points_ok': ok_pts, 'points_fail': fail_pts,
                    'points_skip': skip_pts, 'points_total': n_tasks,
                    # ★ P1-14：计划 / 实测 / 有效三套口径分开，外推只认有效点。
                    'point_counts': {
                        'planned': n_tasks,
                        'measured': len(measured_wl),
                        'measured_unique': len(set(measured_wl)),
                        'valid': len(valid_wl),
                        'valid_unique': len(set(valid_wl)),
                        'failed': fail_pts, 'skipped': skip_pts},
                    'partial_nrec': partial_pts,
                    'zero_counts': {'n': zero_pts, 'of': ok_pts,
                                    'all_zero': bool(ok_pts and zero_pts == ok_pts)},
                    'saturated': {
                        'n': len(sat_pts),
                        'items': [{'wl': round(float(_x[0]), 4),
                                   'cps': round(float(_x[1]), 2),
                                   'why': _x[2]} for _x in sat_pts]},
                    'qc': _qc,
                    'aborted': bool(_ab), 'terminated': bool(_tm),
                    'state': _state or 'complete',
                    'wlcal': _wlcal_q,
                    # ★ P1-15：仪器状态查询的 SDK 返回码随数据走，读不到记 unknown。
                    'sdk_status': {
                        'mono_query_rc': (((_snap or {}).get('facts') or {})
                                          .get('mono_rc') or {})},
                    'uncertainty': {
                        'sigma_column': 'cps_sigma',
                        'sigma_of': 'cps',
                        'note': ('cps_sigma = cps/√N（原始强度泊松统计）；'
                                 'cps_bg_sub 扣背景后的 σ 未单独计'
                                 '（基线不确定度未计入）；total_counts=0 时'
                                 'σ 未定义，CSV 该格留空，不可当 0 误差使用'),
                    },
                }, runtime=self._baseline_runtime())  # ★ P1-12：结束时的真实用量
            except Exception as _qerr:           # noqa: BLE001
                emit({'t': 'log',
                      'msg': u'meta 质量字段写入失败（不影响数据）：%r' % (_qerr,)})
        if csv_path and os.path.exists(csv_path):
            _new = (sp_paths.with_state(csv_path, _state) if _state
                    else sp_paths.clean_state(csv_path))
            if _new != csv_path:
                _was = os.path.basename(csv_path)
                csv_path, bins_path = _rename_with_state(csv_path, bins_path,
                                                         _state)
                if _state:
                    emit({'t': 'log', 'msg': '这份数据不完整（%s）→ 文件名已标注：%s'
                                             % (_state, os.path.basename(csv_path))})
                else:
                    emit({'t': 'log', 'msg': '续扫已补完全部点 → 去掉文件名里的中断标记：'
                                             '%s → %s'
                                             % (_was, os.path.basename(csv_path))})
        # ★ rc43（P1-04）：本轮实际处理结束（含真实基线扣减/有效点数/中止状态），
        #   与开头 run_started 成对写入 provenance；多轮续扫每轮各自可查。
        if csv_path and not _drop_tm and os.path.exists(csv_path):
            _rt_end = self._baseline_runtime()
            self._append_scan_provenance(
                csv_path, _snap, _run_no, len(done), phase='finished',
                extra={'data_file': os.path.basename(csv_path),
                       'bg_mode': bg_mode,
                       'baseline_used': _rt_end.get('baseline_used') or {},
                       'baseline_applied': _rt_end.get('baseline_applied') or {},
                       'points_ok': ok_pts, 'points_fail': fail_pts,
                       'points_skip': skip_pts, 'points_valid': len(valid_pts),
                       'aborted': bool(_ab), 'terminated': bool(_tm),
                       'state': _state or 'complete'})
        emit({'t': 'log', 'msg': '═' * 58})
        emit({'t': 'log', 'msg': '扫描结束：成功 %d 点，失败 %d，跳过 %d%s，用时 %.1f 分钟'
                                 % (ok_pts, fail_pts, skip_pts,
                                    ('，部分点 %d（nrec 少采）' % partial_pts)
                                    if partial_pts else '',
                                    el / 60.0)})
        if csv_path:
            emit({'t': 'log', 'msg': '数据：%s' % csv_path})
        if bins_path:
            emit({'t': 'log', 'msg': '全 bin（3D 矩阵，含时间轴表头）：%s' % bins_path})
        emit({'t': 'log', 'msg': '═' * 58})
        if gr_sw > 0 and sw_count:
            emit({'t': 'log', 'msg': '本次为双光栅分段扫描（分界 %.1f nm）——两段效率口径不同，'
                                     '跨分界的数据不可直接当一条连续谱用；分界重叠点可用来归一化'
                                     % gr_sw})
        # ★ 2026-10-07：回读扫描结束时的真实波长。
        #   界面「单色仪与光路」页的波长框不会自动跟扫描走（它是可编辑输入框），
        #   导致扫完 700 nm 后那边还显示 500 nm。这里把实际值带回去给界面同步。
        # ★ 2026-10-13（fun：「两次扫描之间仪器是否先归到扫描设置的配置」自查）：
        #   同样的问题也在**光栅**上 —— 「按波长自动换」的扫描结束后转塔停在新片上，
        #   而界面「单色仪与光路」页的光栅下拉还显示旧片号。后果：下一次选「不换光栅」
        #   的扫描做"波段↔片号"匹配检查时拿旧片号去比 —— 该报警的可能不报、不该报的
        #   乱报（例：转塔实际停在光栅 2，界面还写 1，扫 600~700 会误判"匹配"）。
        #   修法：结束时光栅也回读，随 scan_done 带回，让界面显示跟随实际转塔。
        wl_end = None
        gr_end = None
        try:
            if self.sham_ok:
                _wl = ctypes.c_float(0)
                if self.cif.ShamrockGetWavelength(0, ctypes.byref(_wl)) == SHAMROCK_OK:
                    wl_end = round(_wl.value, 4)
                _gr = ctypes.c_int(0)
                if self.cif.ShamrockGetGrating(0, ctypes.byref(_gr)) == SHAMROCK_OK:
                    gr_end = int(_gr.value)
        except Exception:
            wl_end = None
            gr_end = None
        # ★ 2026-10-22 P2：完成凭证 `<stem>_done.json`（方案 6.4）——治
        #   overnight 缺口：daemon 独立于 GUI，人睡了之后 GUI 若被关掉，
        #   scan_done 无人接收，SVG/摘要永远不会生成。写一次纯文件 I/O，
        #   失败只记日志（不影响扫描结果）；明早重开 GUI，「导出全套」
        #   对这份数据仍可执行（_export_ctx 的 fallback 读它重建）。
        try:
            _write_done_json(csv_path, {
                'kind': 'spectrum',
                'file': csv_path, 'points': ok_pts, 'fail': fail_pts,
                'skip': skip_pts, 'elapsed_s': el,
                # ★ 2026-10-23：步长 / nrec / BWTH / 波段**写进完成凭证**。
                #   起因：scan_done 事件与凭证里都没有这四项，而 csv_path 的命名
                #   与内容又不保证能被 parse_name 解出（老格式文件名解不出来、
                #   用户手改过名的也解不出来）⇒ 「导出全套」的摘要恒显示
                #   「步长 0 nm / nrec 未记录 / BWTH 未记录」（实测 10-22 两份
                #   扫描的摘要都是这样）。参数在 do_scan 里本来就现成，随结果
                #   一起带走即可 —— 摘要的**权威来源**应当是本次采集的实际参数，
                #   不是事后从文件名反推。
                'start': start, 'stop': stop, 'step': step,
                'nrec': nrec, 'bwth': self.bwth,
                # ★ rc69：请求条数 vs 实际条数（nrec 静默退化时一眼能看出来）
                'nrec_got': sorted(got_set),
                'peak_nm': peak_nm, 'peak_cps': peak_cps,
                'wl_end': wl_end, 'gr_end': gr_end,
                'gr_switch': gr_sw, 'gr_switches': sw_count,
                'points_total': n_tasks, 'hv_manual': self._hv_manual_eff(),
                # ★ 2026-11-07：分段扫描（segs=0/空 = 单段，字段仍给便于统一读取）
                'segs': len(segs), 'seg_defs': (_segs_key(segs) if segs else ''),
                # ★ 2026-11-09：逐段统计（起止/点数/成功失败/段内峰位）
                'seg_stats': seg_stats,
                # ★ 2026-10-23（fun）：生效高压 + 增压方式也进凭证 ——
                #   摘要要写清"这个 HV 是在线读的还是人工登记的"，不能只靠
                #   hv_manual=0 猜（Remote 下它恒为 0）。
                'hv_eff': _hv_eff, 'hv_mode': self.hv_mode,
                'trig_mode': self.trig_mode,
                'bg_mode': bg_mode, 'note': _note,
                'stamp': (os.path.splitext(os.path.basename(csv_path))[0]
                          if csv_path else ''),
            })
        except Exception as _e:                     # noqa: BLE001
            emit({'t': 'log', 'msg': u'⚠ 完成凭证写入失败（不影响数据）：%r' % (_e,)})
        emit({'t': 'scan_done', 'file': csv_path,
              # ★ 2026-11-12：终止 = 作废不落盘。此时不能报"成功 N 点"
              #   （那 N 点已经删了），points 归零、改用 discarded_points 说明作废了多少。
              'points': (0 if _drop_tm else ok_pts),
              'discarded': bool(_drop_tm),
              'discarded_points': (ok_pts if _drop_tm else 0),
              'fail': fail_pts, 'skip': skip_pts, 'elapsed_s': el,
              # ★ 2026-10-23：与完成凭证同步带上本次实际采集参数（同上面注释）。
              #   GUI 的 scan_state.meta = dict(ev) ⇒ 摘要/曲线脚注直接就有值，
              #   不必再从文件名或 CSV 头反推（老文件/改过名的照样对）。
              'start': start, 'stop': stop, 'step': step,
              'nrec': nrec, 'bwth': self.bwth,
              # ★ rc69：请求条数 vs 实际条数（摘要据此点名"实际每点 N 条"）
              'nrec_got': sorted(got_set),
              'partial': partial_pts,
              'saturated': len(sat_pts),
              'wl_nm': wl_end,
              # ★ 2026-10-13：转塔**实际所在**的光栅（None=读不到）——
              #   界面据此同步「单色仪与光路」页的下拉，见上方注释。
              'grating': gr_end,
              'peak_nm': peak_nm, 'peak_cps': peak_cps, 'bg': bg0, 'bg_mode': bg_mode,
              'paused_at': self._pause_pos if self.pause_req else '',
              # ★ 2026-10-07：与 tscan 口径统一 —— 界面据此区分"跑完了"和"被砍了"，
              #   被砍时提示可以走断点续扫接着来。
              'aborted': bool(self.aborted(seq0)) or self._pre_task_abort,
              'terminated': bool(self.terminated(term0)),
              # ★ 2026-10-10：光栅分段信息随结果一起回传，界面据此提示"这是一份双光栅数据"。
              'gr_switch': gr_sw, 'gr_switches': sw_count,
              'points_total': n_tasks,
              # ★ 2026-11-07：分段扫描段数 + 规范化段定义（GUI 摘要/续扫核对用）
              'segs': len(segs), 'seg_defs': (_segs_key(segs) if segs else ''),
              # ★ 2026-11-09：逐段统计（GUI 摘要/段视图/峰表用）
              'seg_stats': seg_stats,
              # ★ 2026-11-10（P0-C）：光栅接缝比值（有重叠点才有；缺参照时为
              #   {'wl':…, 'missing':True}）。GUI 摘要可据此提示"两段能否拼平"。
              'seam': seam,
              # ★ 2026-11-10：读数为 0 counts 的成功点数（==points 时就是整谱全零，
              #   已单独报红；GUI 摘要可据此提示"这份数据没有信号"）。
              'zero_pts': zero_pts,
              # ★ 2026-11-11（P0-B）：逐点质量标记（只标记，不参与计算）。
              #   None = 没有成功点；items 只含非零项，按波长查。
              'qc': _qc,
              # ★ 2026-10-10：回传本次登记的实际高压（0 = 未登记/Remote 模式）
              'hv_manual': self._hv_manual_eff(),
              # ★ 2026-10-23：生效高压 + 来源 —— 摘要据此写「在线读回 / 人工登记」
              'hv_eff': _hv_eff, 'hv_mode': self.hv_mode,
              # ★ 2026-10-23：触发方式也随结果走 —— 摘要/脚注据此说清
              #   「时间轴有没有物理零点」，不能写死模式 B。
              'trig_mode': self.trig_mode,
              'bins_file': bins_path})
        log_to_file('波长扫描 %.1f→%.1f nm 步长 %.3f%s：成功 %d 点，峰位 %s，用时 %.1f 分钟%s'
                    % (start, stop, step,
                       ('（分段 %d 段）' % len(segs)) if segs else '',
                       ok_pts,
                       ('%.2f nm @ %.0f cps' % (peak_nm, peak_cps)) if peak_nm else '无',
                       el / 60.0,
                       '（终止·数据作废未保留）' if _drop_tm else ''))
        # ★ rc44（复审 P0-03）：三个维度独立判定：
        #   completed = 计划点是否全部跑到且无失败（_state == ''）
        #   succeeded = 业务是否达标（必须有有效点且完整完成）
        #   data_valid = 已落盘数据是否可用（不能只看 CSV 存在 —— 只有表头不算）
        # ★ rc45（P0-04 / P1-08）：续扫时"目标点已全部存在"也是一次**成功**的
        #   续扫（本轮没新增点，但文件已经完整）—— 不能因为 ok_pts=0 判失败。
        _already_complete = bool((not is_new) and n_tasks > 0
                                 and skip_pts >= n_tasks)
        _scan_completed = bool(_state == '' and not _drop_tm)
        _scan_ok = bool((ok_pts > 0 or _already_complete) and _scan_completed)
        # ★ rc45（真机验证 2026-12-22 补）：续扫"全部点已存在"时本轮 ok_pts=0，
        #   但目标文件完整且在盘上 ⇒ 数据可用（data_valid 不能只因本轮没新增点就 False）。
        _scan_dv = (bool(ok_pts or _already_complete)
                    and bool(csv_path and os.path.exists(csv_path))
                    and not _drop_tm)
        _scan_retained = bool(csv_path and os.path.exists(csv_path))
        _qflags = build_quality_flags(
            ok_pts, zero_pts=zero_pts, saturated_n=len(sat_pts),
            partial_nrc_n=partial_pts, discarded=_drop_tm,
            completed_ok=(_state == ''), already_complete=_already_complete)
        _arts = {'data_file': csv_path, 'bins_file': bins_path,
                 'meta_file': (os.path.splitext(csv_path)[0] + '.meta.json'
                               if csv_path else None),
                 'provenance_file': (os.path.splitext(csv_path)[0]
                                     + '.provenance.jsonl' if csv_path else None)}
        # ★ rc46（P1）：溯源完整性不再只看文件是否存在 —— 核验 JSONL 内容
        #   （坏行 / 缺本轮 started / 缺 finished / data_file 不符都算不完整）。
        _prov_ok, _prov_info = provenance_status(csv_path, _run_no)
        business_summary(_scan_ok, 'scan_%s' % (_state or 'complete'),
                         data_valid=_scan_dv, artifacts=_arts,
                         completed=_scan_completed,
                         data_retained=_scan_retained,
                         quality_flags=_qflags,
                         provenance_complete=bool(_prov_ok))

    # ---------- 单波长时间扫描（稳定性 / 漂移） ----------
    # 与 do_scan 的分工：do_scan 是"扫波长、出光谱"；do_tscan 是"波长不动、看光强随时间怎么变"。
    # 典型用途：光源稳定性、长时间漂移、预热/老化过程、暗本底随时间的漂移。
    #
    # ★ 时间轴口径（必读，别越界用）：
    #   触发仍是模式 B（内部 AUX1），每个点都是"重新触发一次 → 采满 1024 个 bin"。
    #   点与点之间**没有物理时间零点**（每点的 bin0 都各自从自己的触发沿起算），
    #   所以这条曲线只能描述"秒级以上的慢变化"，不能拿去做寿命/时间分辨结论。
    #   能答的问题："这半小时光强漂了百分之几"；不能答的："脉冲后 50 ns 衰减到多少"。
    #
    # 停止条件：目标点数 n 与 目标时长 dur（秒）**两者先到先停**。
    #   n>0 且 dur<=0 → 采满 n 点停；n<=0 且 dur>0 → 跑满 dur 秒停；
    #   两者都 >0 → 谁先到听谁的；两者都 <=0 → 非法（会无限跑），直接拒绝。
    #
    # 时间分辨率（2026-09-28 实测；波长不动，所以比波长扫描快约 2 倍）：
    #   每点 ≈ 0.70 固定开销 + nrec×(窗口+0.05) + 0.10 读数 + interval
    #   BWTH=14（窗口 0.336 s）⇒ ≈ 1.16 s/点（波长扫描同档约 1.8~2.5 s/点）
    TSCAN_DEFAULTS = {
        'wl': 'cur',       # 'cur' = 用当前波长不动；或给数值（nm）
        'n': 60,           # 目标点数（<=0 = 不限点数，只看时长）
        'dur': 0.0,        # 目标时长（秒，<=0 = 不限时长，只看点数）
        'interval': 0.0,   # 每个采样点之间的额外等待（秒），想拉长时间跨度又不想存太多点时用
        'nrec': 1,         # 每点累加记录数（越大越稳、越慢）
        # ★ rc75：本点读数失败的重试（与波长扫描同一套；默认行为不变）。
        'retry': SCAN_READ_RETRY,
        'retry_gap': SCAN_READ_RETRY_GAP_S,
        'flipper0': 0,     # rc74：摆镜≠1 时拒绝；显式 1 = 只告警放行（无光/直通实验）
        'bwth': DEFAULT_BWTH,
        # ★ 2026-11-03：模式 A 外部触发登记频率（Hz）。0 = 未登记；只用于
        #   Tbusy 上限判断与每点耗时估算，不改变采集时序。
        'trig_hz': 0.0,
        'grating': 0,      # 0 = 不动；1/2 = 先切光栅（耗时 56~62 s）
        'settle': 0.0,     # settle：0=按位移量自动（2026-10-20）；>0=强制（wl=cur 时不消耗）
        'bg_sub': 'none',     # 同 do_scan：'none'/'fixed'/'scan'
                           #   时间扫描波长不动 ⇒ 用 'fixed'（定波长基线）即可，
                           #   'scan'（逐波长）在这里退化成 fixed。默认不扣。
        'tag': '',         # 文件名后缀
        # ★ 2026-10-10（fun）：本次实际高压（人工登记，V）—— 同 do_scan，Local 手动增压用
        'hv_manual': 0.0,
    }

    # 连续读数失败多少次就停。
    # ★ 必须有这个熔断：波长扫描的循环上界是点数（采不到点也会走到终点），
    #   而时间扫描的循环靠 idx 增长退出 —— 一旦触发掉了（SCAN? 不增长），
    #   read_records 会一直返回 None，idx 永远不动 ⇒ **死循环**。
    #   真实场景里"触发线掉了"是常见故障，不能让它把进程挂死。
    TSCAN_MAX_FAIL = 10

    @long_task
    @result_contract('tscan')
    def do_tscan(self, cfg=None):
        """单波长时间扫描：波长固定，记录计数率随时间的变化。

        停止条件：点数 n / 时长 dur 先到先停。
        中止：当前点采完即停，已采点全部落盘（可续扫）。
        终止：立即停，本次数据作废、不保留落盘（已采点一并作废、文件删除）。

        ★ seq0 在这里拍（2026-10-07）：与 do_scan 同一个坑 ——
          原来拍在"自动选档探针 + 采暗本底"之后，那两段里按中止会被静默吞掉。
        """
        seq0 = self.abort_seq
        term0 = self.terminate_seq
        self._pre_task_abort = False
        # ★ 2026-10-09：与 do_scan 同 —— 监测在跑时拒绝（抢 SR430 采样通道）
        if self._monitor_busy():
            emit({'t': 'issue', 'msg': '光路监测正在运行 → 先停监测再开始时间扫描'
                                       '（两者都要独占 SR430 的采样通道）'})
            return
        _hv_given = bool(cfg) and 'hv_manual' in cfg
        c = dict(self.TSCAN_DEFAULTS)
        # ★ rc45（P1-02）：与 do_scan 同 —— 显式非法/未知参数一律拒绝启动。
        _bad_params, _unknown_keys = [], []
        if cfg:
            for k, v in cfg.items():
                if v is None:
                    continue
                if k not in c:
                    _unknown_keys.append(k)
                    continue
                if isinstance(c[k], str):
                    c[k] = str(v)
                    continue
                try:
                    _cv = type(c[k])(v)
                except (TypeError, ValueError):
                    _bad_params.append('%s=%r' % (k, v))
                    continue
                if isinstance(_cv, float) and not math.isfinite(_cv):
                    _bad_params.append('%s=%r（不是有效数字）' % (k, v))
                    continue
                c[k] = _cv
        if _unknown_keys or _bad_params:
            _w = []
            if _unknown_keys:
                _w.append(u'未知参数：%s' % u'、'.join(str(x) for x in _unknown_keys))
            if _bad_params:
                _w.append(u'无法识别/非法取值：%s' % u'、'.join(_bad_params))
            emit({'t': 'issue', 'code': 'tscan_params_invalid', 'severity': 'err',
                  'msg': u'时间扫描参数被拒绝（本次不启动，不会改用默认值继续）：%s'
                         % u'；'.join(_w)})
            business_summary(False, 'tscan_params_invalid', data_valid=False)
            return

        # ---- 参数解析与合法性 ----
        # ★ 2026-10-10：本次实际高压（人工登记）—— 必须早于任何 _meta_line()/_cond_now()
        try:
            self._hv_manual_set(c.get('hv_manual') if _hv_given else None)
        except (TypeError, ValueError):
            self._hv_manual_set(None)
        wl_req = c['wl']
        if isinstance(wl_req, str) and wl_req.strip().lower() in ('cur', 'current', ''):
            wl_set = None                       # 不动波长
        else:
            try:
                wl_set = float(wl_req)
            except (TypeError, ValueError):
                emit({'t': 'issue', 'msg': '波长参数无法识别：%r（写 cur 或数字）' % (wl_req,)})
                return
            # ★ 2026-10-24（P0）：波长走统一量程校验（以前只转 float 就下发）。
            _ok_w, _v_w, _msg_w = sp_optics.wl_validate(wl_set)
            if not _ok_w:
                emit({'t': 'issue', 'msg': '时间扫描被拒绝：%s' % _msg_w})
                return
            wl_set = _v_w
        n_want = int(c['n'])
        dur_want = float(c['dur'])
        if n_want <= 0 and dur_want <= 0:
            emit({'t': 'issue', 'msg': '时间扫描必须给停止条件：n>0（按点数）或 dur>0（按时长），'
                                       '两个都不给会无限跑 → 已拒绝'})
            return
        # ★ 2026-10-24（P0）：点数/时长/nrec 都有上限 —— 这三个量以前无限，
        #   而 rows 是**全内存**累积的（32 位进程 + 过夜任务，很容易撑爆）。
        if n_want > MAX_SCAN_POINTS:
            emit({'t': 'issue', 'msg': '时间扫描被拒绝：n=%d 超过上限 %d'
                                       % (n_want, MAX_SCAN_POINTS)})
            return
        if dur_want > 7 * 86400:
            emit({'t': 'issue', 'msg': '时间扫描被拒绝：dur=%g s 超过上限 7 天'
                                       % dur_want})
            return
        if dur_want != dur_want:
            emit({'t': 'issue', 'msg': '时间扫描被拒绝：dur 不是有效数字'})
            return
        nrec = max(1, int(c['nrec']))
        if nrec > MAX_NREC:
            emit({'t': 'issue', 'msg': '时间扫描被拒绝：nrec=%d 超过上限 %d'
                                       % (nrec, MAX_NREC)})
            return
        try:
            trig_hz = float(str(c.get('trig_hz') or '0').strip() or 0)
        except (TypeError, ValueError):
            trig_hz = None
        if trig_hz is None or not math.isfinite(trig_hz) or trig_hz < 0 or trig_hz > 1e6:
            # ★ rc45（P1-02）：显式给错的频率不再"按未登记处理"继续跑。
            emit({'t': 'issue', 'code': 'trig_hz_invalid', 'severity': 'err',
                  'msg': '触发频率 trig_hz=%r 不合法（应为 0 或 0~1e6 Hz）'
                         ' → 本次不启动，请改正参数或留空' % (c.get('trig_hz'),)})
            business_summary(False, 'trig_hz_invalid', data_valid=False)
            return
        if trig_hz <= 0:
            # 未在命令里给 → 用「工作模式」页登记的值（两边同源，避免各填一份）
            try:
                trig_hz = sp_optics.get_trig_hz()
            except Exception:                    # noqa: BLE001
                trig_hz = 0.0
        self._task_trig_hz = trig_hz
        try:
            interval = float(c['interval'])
        except (TypeError, ValueError):
            interval = 0.0
        if not math.isfinite(interval):
            emit({'t': 'issue', 'msg': '时间扫描被拒绝：采样间隔不是有限数值'})
            return
        interval = max(0.0, interval)
        # ★ rc58：无上限的间隔等于把唯一命令线程挂死（1e12 秒 ≈ 3 万年）。
        if interval > 3600.0:
            emit({'t': 'issue',
                  'msg': '时间扫描被拒绝：采样间隔 %.0f s 超过上限 3600 s'
                         % interval})
            return

        if not (self.gpib_ok and self.sham_ok):
            emit({'t': 'issue', 'msg': '需要 SR430 与单色仪都在线才能扫描（先打开「仪器连接」开关）'})
            return
        # ★ 2026-10-20：统一模式闸门（与 do_scan 同一道）。
        #   时间扫描是**最依赖触发方式**的任务 —— 模式 B 下它只能看相对漂移，
        #   模式 A 才有物理 t=0；闸门会把这条口径在开跑前说清楚。
        if not self._task_mode_begin(u'时间扫描'):
            return

        # ---- 光栅切换（可选；返回码不可信，必须回读校验）----
        if c['grating'] in (1, 2):
            gr_now = ctypes.c_int(0)
            self.cif.ShamrockGetGrating(0, ctypes.byref(gr_now))
            if gr_now.value != c['grating']:
                emit({'t': 'log', 'msg': '切换光栅 %d → %d（需 56~62 秒，请勿操作仪器）…'
                                         % (gr_now.value, c['grating'])})
                self.set('ShamrockSetGrating', 0, int(c['grating']))
                ok_g = False
                for _ in range(12):
                    time.sleep(5)
                    chk = ctypes.c_int(0)
                    self.cif.ShamrockGetGrating(0, ctypes.byref(chk))
                    if chk.value == c['grating']:
                        ok_g = True
                        break
                if not ok_g:
                    emit({'t': 'issue', 'msg': '光栅切换后回读校验失败（期望 %d）→ 时间扫描中止'
                                               % c['grating']})
                    return
                emit({'t': 'log', 'msg': '光栅已确认切到 %d' % c['grating']})
                # ★ 2026-10-07：光栅切换本身不可中断（SDK 阻塞调用 56~62 s），
                #   但切完要立刻看中止 —— 否则"扫描前的准备阶段"里按中止会被吞掉。
                # ★ 2026-10-08：终止同样要判（原来只判中止 ⇒ 准备阶段点终止无效）。
                if self.stop_requested(seq0, term0):
                    self._pre_task_abort = True
                    emit({'t': 'log', 'msg': '收到%s请求 → 光栅已切换，但扫描不再启动'
                                             % ('「终止」' if self.terminated(term0)
                                                else '中止')})
                    return

        # ---- 前置条件：与 do_scan 同口径，全部提醒不拦（fun 2026-10-07）----
        fp = ctypes.c_int(-1)
        rc_fp = self.cif.ShamrockGetFlipperMirror(0, 2, ctypes.byref(fp))
        hv = self._aux2_hv()
        if rc_fp != SHAMROCK_OK:
            emit({'t': 'issue', 'msg': '出口摆镜位置读取失败（rc=%s）→ 无法确认光路，'
                                       '时间扫描已拒绝。检查 USB / 重连单色仪后再试。'
                  % self._rc_text(rc_fp)})
            return
        if fp.value != 1:
            if bool(int(c.get('flipper0') or 0)):
                emit({'t': 'issue', 'msg': '★ 出口摆镜在位置 %d（非 1 侧出）—— 已按 '
                                           'flipper0=1 显式放行；本次只代表无光/直通配置，'
                                           '不能当信号强度用。' % fp.value})
            else:
                emit({'t': 'issue', 'msg': '★ 出口摆镜在位置 %d（应为 1 侧出 → PMT）→ 时间扫描'
                                           '已拒绝。请在「仪器模块 → 单色仪与光路」把「出口摆镜」'
                                           '设为 1 后点「应用光学参数」；或停 daemon 后跑 '
                                           '`py32\\python.exe py32\\flipper_home.py --port 1 '
                                           '--slit 10` 归位；确要测无光/直通配置，请用控制台/'
                                           '脚本显式传 flipper0=1。' % fp.value})
                return
        self._dclv_guard(u'时间扫描')
        self._exit_slit_guard(u'时间扫描')
        # ★ 2026-10-20：与 do_scan 共用 _hv_preflight（原来这里是一份独立抄写，
        #   措辞略有不同 ⇒ 同一件事两处维护，改一处必然漏另一处）。
        _hv_ok, _hv_eff = self._hv_preflight(hv, u'时间扫描')
        if self.trig_mode == 'B':
            emit({'t': 'log', 'msg': '触发方式=模式 B（内部自触发）：时间轴无物理零点，'
                                      '「只能看相对漂移，不能据此下寿命结论」'})

        # ---- 波长就位 ----
        wl_act = 0.0
        if wl_set is not None:
            rc, _dl = self._set_wl(wl_set)
            if rc is None or rc != SHAMROCK_OK:
                emit({'t': 'issue', 'msg': '设定波长 %.3f nm 失败(rc=%s) → 中止'
                      % (wl_set, self._rc_text(rc))})
                return
            time.sleep(self._settle_wait(c))
        wl_r = ctypes.c_float(0)
        if self.cif.ShamrockGetWavelength(0, ctypes.byref(wl_r)) == SHAMROCK_OK:
            wl_act = wl_r.value

        # ---- 采集窗口档位（BWTH 只能在 CLEAR 态改 ⇒ 一次任务内固定）----
        want_bwth = int(c['bwth'])
        _probe_cps = None     # 固定档位时不探针 → 期望计数缺省，按历史地板判空缓冲
        if want_bwth < 0:
            # ★ 2026-10-07：探针读数也是耗时点，先看有没有收到中止
            if self.stop_requested(seq0, term0):
                self._pre_task_abort = True
                emit({'t': 'log', 'msg': '收到%s请求 → 扫描未启动'
                                         % ('「终止」' if self.terminated(term0) else '中止')})
                return
            want_bwth, _probe_cps = self._probe_bwth(u'时间扫描',
                                                     seq0=seq0, term0=term0)
        want_bwth = max(0, min(19, want_bwth))
        if not self._apply_bwth(want_bwth, u'时间扫描'):
            return
        if not self._report_trigger_limit(want_bwth, nrec, trig_hz, u'时间扫描'):
            self._pre_task_abort = True
            emit({'t': 'log',
                  'msg': '触发频率与采集窗不匹配 → 时间扫描未启动（未写任何数据）'})
            return
        # ★ 2026-11-03：期望计数 = 探针光强 × 本次窗口（判空缓冲用，见 _probe_bwth）
        _exp_cnt = (_probe_cps * self.rec_window) if _probe_cps else None

        # ---- 暗本底（与 do_scan 同口径：基线选择，扫描前不再现场采）----
        #  ★ 2026-10-07（fun 重构）：时间扫描波长不动，所以用**定波长基线**即可
        #    （逐波长基线是给"扫波长"用的）。默认 'none' —— 看相对变化，本底是常数。
        bg_mode = str(c['bg_sub'] or 'none').strip().lower()
        if bg_mode in ('0', 'none', ''):
            bg_mode = 'none'
        elif bg_mode in ('1', '2', 'fixed', 'scan'):
            bg_mode = 'fixed'      # 时间扫描波长固定，scan 基线退化成 fixed
        bg, bg_src = self.bg_at(wl_act, bg_mode)
        if bg_mode != 'none' and bg_src == 'none':
            emit({'t': 'issue', 'msg': '选了「扣定波长基线」但没有可用基线 → 本次不扣；'
                                       '请先测「暗本底基线」'})
            bg_mode = 'none'
        elif bg_mode != 'none':
            emit({'t': 'log', 'msg': '暗本底 = %s' % bg_src})
            # ★ 2026-10-08（fun 要求）：与 do_scan 同一条条件核对。
            #   时间扫描波长固定 ⇒ 只可能用到「定波长基线」。
            self.check_baseline_cond('fixed', self.load_baseline('fixed'))
        self.bg_value, self.bg_source = bg, bg_mode

        # ---- 文件 ----
        os.makedirs(SNAP_DIR, exist_ok=True)
        # ★ 2026-10-22：命名规范（方案第五章）。tag 暂停拼接（P2 备注输入框 +
        #   双端校验后才恢复，见方案问题 #3）。
        fname = (sp_paths.timescan_name(wl_act, n=n_want, dur=dur_want,
                                        bwth=self.bwth, nrec=nrec,
                                        trig=self.trig_mode, st=_stamp()) + '.csv')
        csv_path = unique_path(os.path.join(SNAP_DIR, fname))
        self.current_data_file = csv_path   # ★ rc46：供重连快照给出当前数据文件

        per_pt = (SCAN_FIX_FAST_S + nrec * (self.rec_window + 0.05) + SCAN_BINB_S + interval)
        if n_want > 0:
            est_s = n_want * per_pt
        else:
            est_s = dur_want
        stop_txt = ('采满 %d 点' % n_want) if n_want > 0 else ''
        if dur_want > 0:
            stop_txt = (stop_txt + ' 或 ' if stop_txt else '') + '跑满 %.0f 秒' % dur_want
        emit({'t': 'log', 'msg': '═' * 58})
        emit({'t': 'log', 'msg': '时间扫描开始：波长 %s，停止条件 = %s'
                                 % (('%.2f nm' % wl_act) if wl_act else '当前', stop_txt)})
        emit({'t': 'log', 'msg': '采集窗口 BWTH=%d（bin %.5g s → 窗口 %.5g s）；每点 %d 条记录；'
                                 '预计每点 %.2f 秒，全程约 %s'
                    % (want_bwth, self.t_bin, self.rec_window, nrec, per_pt,
                       ('%.0f 秒' % est_s) if est_s < 90 else ('%.1f 分钟' % (est_s / 60.0)))})
        if self.trig_mode == 'B':
            emit({'t': 'log', 'msg': '触发模式：内部 AUX1（模式 B）— 时间轴只适用于秒级以上慢过程'})
        else:
            emit({'t': 'log', 'msg': '触发模式：外部 TTL（模式 A）— 每点等外部触发边沿，'
                                     't=0 有物理意义'})
        emit({'t': 'log', 'msg': '文件：%s' % os.path.basename(csv_path)})
        emit({'t': 'log', 'msg': '═' * 58})

        # ★ seq0 已在函数入口拍好（见上），这里不再重复拍 —— 重复拍会把中止序号吃掉
        self.task_name = '时间扫描'          # task_running 由 @long_task 管（见装饰器注释）
        rows = []
        sat_pts = []                 # 2026-10-28：饱和点（序号, cps）
        zero_pts = 0                 # ★ 2026-12-15（D 阶段）：total_counts=0 的点数
        # ★ P1-17：时间扫描的独立不确定度序列（主 CSV 仍保持 9 列契约）
        sigma_pts = []               # [(index, elapsed_s, cps, cps_sigma)]
        fail_pts = 0
        partial_pts = 0              # 2026-11-05：实采条数 < nrec 的点数
        consec_fail = 0
        t_start = time.time()
        # ★ 2026-10-08：中止与终止**两套独立标志**。
        #   以前只有一个 aborted，终止也被记成"已中止" ⇒ tscan_done 里没有
        #   terminated 字段，界面只能显示"已中止 · 数据保留"，
        #   与 do_scan 的口径不一致（fun 要求两者必须能区分）。
        aborted = False
        terminated = False
        # ★ rc44（复审 P0-03）：完成/熔断与中止分开记 —— 连续失败熔断退出时
        #   不能因为"前面采到过点"就报完整成功。
        fused = False
        goal_reached = False
        # ★ 2026-11-11（P1）：暂停累计秒数。时间轴（elapsed_s/el）**不含**暂停
        #   （暂停不该在趋势里造成一段假平台），尾行把暂停时长单独写出来。
        paused_s = 0.0
        try:
            with open(csv_path, 'w', encoding='utf-8') as f:
                _snap = self._freeze_snapshot(u'单波长时间扫描')
                f.write('# %s\n' % _snap['line'])
                f.write('# 触发模式=%s  wl=%.4f nm  nrec=%d interval=%.2f bg=%.1f '
                        'stop_n=%d stop_dur=%.1f\n'
                        % (sp_optics.trig_csv_text(self.trig_mode),
                           wl_act, nrec, interval, bg, n_want, dur_want))
                f.write('# T_BIN=%.6gs window=%.6gs nbins=%d BWTH=%d\n'
                        % (self.t_bin, self.rec_window, NBINS, self.bwth))
                # ★ 2026-10-23：这条警告**只在模式 B 下成立** —— 模式 A 有真实
                #   t=0，套上去就是给模式 A 扣帽子。判据取本次实际触发方式。
                if self.trig_mode == 'B':
                    f.write('# ⚠️ 模式 B 内部触发：点与点之间没有物理时间零点，'
                            '本文件只可用于秒级以上的漂移/稳定性分析，不可用于寿命或时间分辨\n')
                else:
                    f.write('# 模式 A 外部 TTL 触发：t=0 来自外部源，有物理意义\n')
                f.write('time_iso,elapsed_s,index,wl_nm,cps,cps_net,total_counts,'
                        'peak_bin_counts,nrec\n')
                # ★ P1-17：不确定度**独立成列**放在旁证 CSV，主表仍是下游约定的 9 列。
                f.write('# uncertainty_sidecar=%s  '
                        'index,elapsed_s,cps,cps_sigma,sigma_of,sigma_model\n'
                        % (os.path.splitext(os.path.basename(csv_path))[0]
                           + '_uncertainty.csv'))
                f.flush()
                # ★ 2026-11-11（P1）：补机器可读元数据（与波长扫描同口径）。
                #   以前只有 do_scan 写 meta.json，时间扫描的产物只能靠 CSV 注释头
                #   给人看，外部工具读条件要自己解析中文注释。
                self._write_meta_json(csv_path, u'单波长时间扫描', {
                    'wl': wl_act, 'n': n_want, 'dur': dur_want, 'nrec': nrec,
                    'interval': interval, 'bg': bg}, snap=_snap)
                # ★ rc46（P1）：时间扫描与波长扫描同一套溯源（provenance.jsonl）
                _prov_path = self._append_scan_provenance(
                    csv_path, _snap, 1, 0, phase='started',
                    extra={'scan_type': 'tscan', 'bg_mode': bg_mode})
                if _prov_path:
                    f.write('# provenance=%s run=1\n'
                            % os.path.basename(_prov_path))

                idx = 0
                while True:
                    # ★ 先到先停：进点之前先判两个停止条件，避免超时/超点后还多采一点
                    if n_want > 0 and idx >= n_want:
                        goal_reached = True
                        break
                    el_now = time.time() - t_start
                    if dur_want > 0 and el_now >= dur_want:
                        goal_reached = True
                        break
                    if self.terminated(term0):
                        terminated = True
                        emit({'t': 'log', 'msg': '收到「终止」请求 → 时间扫描立即停止'
                                                 '（第 %d 点作废）' % (idx + 1)})
                        break
                    if self.aborted(seq0):
                        aborted = True
                        emit({'t': 'log', 'msg': '收到中止请求 → 时间扫描在第 %d 点停止' % idx})
                        break
                    # ★ 暂停闸门（2026-10-07）：暂停时**不计入时长** ——
                    #   暂停后点"继续"，dur 的计时从恢复处接着走，符合直觉。
                    #   t_start 是"有效计时起点"，把暂停时长加回去即可。
                    if self.pause_req:
                        el_wall = time.time()
                        self._pause_i, self._pause_n, self._pause_nm = idx + 1, n_want, wl_act
                        self._pause_pos = '%d 点  %.2f s' % (idx + 1, el_now)
                        if self.wait_if_paused(seq0, term0):
                            # 闸门里可能收到的是中止，也可能是终止 —— 用两套计数器
                            # 各自回判，别一律记成"中止"（2026-10-08）。
                            if self.terminated(term0):
                                terminated = True
                            else:
                                aborted = True
                            break
                        _pw = time.time() - el_wall
                        paused_s += _pw
                        t_start += _pw

                    # ★ rc75：与波长扫描同一套本点重试（默认 2 次）——
                    #   偶发触发丢失不再直接算一个缺失样本。
                    got = self._read_point_resilient(
                        wl_act, nrec, term0,
                        retry=c.get('retry'), retry_gap=c.get('retry_gap'),
                        where=u'第 %d 点' % (idx + 1), exp_counts=_exp_cnt)
                    if got[0] is None:
                        # ★ rc69：终止优先，不把当前点算成"读数失败"
                        if self.terminated(term0):
                            terminated = True
                            emit({'t': 'log',
                                  'msg': '收到「终止」请求 → 第 %d 点作废不落盘'
                                         '（已采 %d 点保留）' % (idx + 1, len(rows))})
                            break
                        fail_pts += 1
                        consec_fail += 1
                        emit({'t': 'log', 'msg': '  第 %d 点读数失败（连续第 %d 次）'
                                                 % (idx + 1, consec_fail)})
                        if consec_fail >= self.TSCAN_MAX_FAIL:
                            fused = True
                            emit({'t': 'issue',
                                  'msg': '连续 %d 次读不到计数 → 停止。'
                                         '最常见原因是触发没被接受（AUX1→TRIGGER 那根线），'
                                         '或高压未加 / 光没进来' % consec_fail})
                            # ★ 2026-10-22：同 do_scan 熔断口径 —— *IDN? 探针
                            #   分清"仪器掉线"（顶灯红）与"在线但触发故障"。
                            if not self._probe_sr430():
                                self._mark_sr430_down(u'时间扫描连续 %d 次读数失败'
                                                      % consec_fail)
                            break
                    else:
                        consec_fail = 0
                        counts, n_got, _sat_t, _rt_t, _st_t = got
                        if nrec > 1 and int(n_got) < int(nrec):
                            partial_pts += 1
                        total = sum(counts)
                        span = n_got * self.rec_window
                        cps = total / span if span > 0 else 0.0
                        pk = max(counts) if counts else 0
                        pidx = (counts.index(pk) + 1) if counts else 0
                        el = time.time() - t_start
                        # ★ 2026-10-08：与波长扫描同一口径 —— 终止落在
                        #   "已采完、还没落盘"这一刻，这一点作废。
                        #   原来只在循环顶部判终止 ⇒ 终止到达时这一点照样写进 CSV，
                        #   终止退化成"中止"，与界面文案（当前点作废）不符。
                        if self.terminated(term0):
                            terminated = True
                            emit({'t': 'log', 'msg': '收到「终止」请求 → 第 %d 点作废不落盘'
                                                     '（已采 %d 点保留）' % (idx + 1, len(rows))})
                            break
                        idx += 1
                        # ★ 2026-10-28：饱和判定（与波长扫描同口径）
                        _sr = sat_reason(pk, cps, n_got)
                        if _sr:
                            sat_pts.append((idx, cps))
                            emit({'t': 'issue',
                                  'msg': u'★ 第 %d 点饱和：%s → 该点数值不可信'
                                         % (idx, _sr)})
                        f.write('%s,%.2f,%d,%.4f,%.1f,%.1f,%d,%d,%d\n'
                                % (datetime.datetime.now().isoformat(timespec='seconds'),
                                   el, idx, wl_act, cps, cps - bg, total, pk, n_got))
                        f.flush()
                        # ★ P1-17：每点泊松 σ 写入独立列（旁证文件，不动主表 9 列）
                        # ★ rc43（P1-03）：N=0 时 σ 未定义（None → 旁证留空），
                        #   绝不写 0 让下游误以为"零误差"。
                        _sig_t = (cps / (float(total) ** 0.5)) if total > 0 else None
                        sigma_pts.append((idx, el, cps, _sig_t))
                        self._mark_bg_applied(bg_src)  # ★ P1-11：落盘才算扣过
                        if total <= 0:
                            zero_pts += 1
                        rows.append((el, cps - bg, cps))
                        # ★ 逐点事件：GUI 靠它画实时曲线，同时也是心跳
                        #   （客户端"静默 3 秒即认为命令结束"，nrec 大时必须持续发）
                        emit({'t': 'sample', 'kind': 'tscan',
                              'elapsed': el, 'i': idx, 'n': n_want,
                              'wl': wl_act, 'cps': cps, 'cps_net': cps - bg,
                              'total': total, 'peak_bin': pk, 'peak_bin_idx': pidx,
                              'bwth': self.bwth})    # ★ 界面据此算真实采集窗
                        if idx % 10 == 0:
                            emit({'t': 'progress', 'what': 'tscan',
                                  'done': idx, 'total': n_want or 0,
                                  'text': '%.0f s  %.0f cps' % (el, cps - bg)})
                        if idx % 25 == 0:
                            emit({'t': 'log', 'msg': '  已完成 %d 点，已用 %.1f 分钟，当前 %.0f cps'
                                  % (idx, el / 60.0, cps - bg)})

                    # 额外采样间隔：切片 sleep，保证能及时响应中止/终止
                    if interval > 0:
                        t_end = time.time() + interval
                        while time.time() < t_end:
                            if self.stop_requested(seq0, term0):
                                break
                            time.sleep(min(0.2, t_end - time.time()))

                if sat_pts:
                    f.write('# saturated=%d idx=%s\n'
                            % (len(sat_pts),
                               ','.join(str(x[0]) for x in sat_pts)))
                # ★ 2026-12-15（D 阶段）：与波长扫描同口径 —— 0 计数点留痕；
                #   全程为 0 单独写一行警告（"测到 0 cps"是错的解读）。
                if zero_pts:
                    f.write('# zero_counts=%d/%d\n' % (zero_pts, len(rows)))
                    if rows and zero_pts == len(rows):
                        f.write('# ⚠ 全程无计数：所有点 total_counts=0 —— '
                                '这不是"测到 0 cps"，先查信号链（高压/光路/鉴别器/线）\n')
                f.write('# ok=%d fail=%d total_elapsed_s=%.1f aborted=%d terminated=%d\n'
                        % (len(rows), fail_pts, time.time() - t_start,
                           int(aborted), int(terminated)))
                if paused_s > 0:
                    f.write('# paused_s=%.1f（elapsed_s 是时间轴、不含暂停；'
                            '实际墙钟 ≈ elapsed_s + paused_s）\n' % paused_s)
                # ★ P1-17：独立不确定度列（旁路文件；主 CSV 9 列保持不变）
                _upath = (os.path.splitext(csv_path)[0] + '_uncertainty.csv')
                try:
                    with open(_upath, 'w', encoding='utf-8') as uf:
                        uf.write('index,elapsed_s,cps,cps_sigma,sigma_of,sigma_model\n')
                        for _i, _e, _c, _s in sigma_pts:
                            if _s is None:
                                uf.write('%d,%.2f,%.1f,,cps,undefined_zero_counts\n'
                                         % (_i, _e, _c))
                            else:
                                uf.write('%d,%.2f,%.1f,%.3f,cps,poisson_sqrt_N\n'
                                         % (_i, _e, _c, _s))
                except OSError as e:                # noqa: BLE001
                    emit({'t': 'log',
                          'msg': u'时间扫描不确定度旁证写入失败（不影响数据）：%r' % (e,)})
        finally:
            self.task_name = ''

        el = time.time() - t_start

        # ★★ 2026-11-12（fun 定口径）：**终止 = 数据作废，不保留落盘**（同 do_scan）。
        #   边界同 do_scan：终止到达时若已采满目标点数，数据其实是完整的 → 保留。
        _drop_tm = bool(terminated) and (n_want <= 0 or len(rows) < n_want)
        if _drop_tm:
            _gone_tm = _discard_data_files(csv_path)
            emit({'t': 'issue',
                  'msg': '已终止：本次数据「作废、不保留落盘」—— 已删除 %d 个文件，'
                         '已采的 %d 点一并作废。\n'
                         '   若你其实想留下已采到的点，请用「中止」（不是「终止」）。'
                         % (len(_gone_tm), len(rows))})
            log_to_file('时间扫描被终止：%d 点作废，已删除 %d 个文件'
                        % (len(rows), len(_gone_tm)))
            emit({'t': 'tscan_done', 'file': None, 'points': 0,
                  'discarded_points': len(rows), 'discarded': True,
                  'elapsed_s': el, 'wl_nm': wl_act, 'bg': bg,
                  'aborted': False, 'terminated': True,
                  'mean': None, 'cv': None, 'slope': None, 'drift_pct': None,
                  'first': None, 'last': None,
                  'hv_manual': self._hv_manual_eff(),
                  'hv_eff': _hv_eff, 'hv_mode': self.hv_mode,
                  'trig_mode': self.trig_mode})
            business_summary(False, 'tscan_terminated', data_valid=False,
                             data_retained=False,
                             quality_flags=build_quality_flags(
                                 0, discarded=True, completed_ok=False),
                             provenance_complete=False,
                             artifacts={'data_file': None, 'discarded': True})
            return
        # ---- 一个点都没采到：**才**丢弃文件 ----
        # ★ rc67：中止/终止留下的数据不丢（fun：中途没扫完的也要保存并标注原因）。
        # ★ 2026-11-11（P0）：原来门槛是"<3 点"—— 于是用户明确让你采 2 点，
        #   跑完却把文件删了（还只在日志里说"数据不足"）。3 点是**分析价值**
        #   的门槛，不是**落盘**的门槛：数据归数据，能不能下结论由使用的人判。
        #   现在只有"一个点都没有"才删（那种文件确实没有内容）；1~2 点保留，
        #   文件名标 `_incomplete`，尾行与事件里如实写点数。
        if not rows and not (aborted or terminated):
            try:
                os.remove(csv_path)
            except OSError as e:
                # ★ 2026-12-01：删不掉 ⇒ **磁盘上留着空文件，而事件里 file=None**
                #   ⇒ 界面写"未生成数据文件"、目录里却有一个 —— 这种不一致
                #   会让人以为程序出错。报 warn 并给路径，让用户能自己删。
                emit({'t': 'issue', 'severity': 'warn',
                      'msg': u'空数据文件没删掉（%r）：%s —— 请手动删除'
                             % (e, csv_path)})
            # ★ 2026-11-11：CSV 删了就别留 meta.json 孤儿（它会指向不存在的文件）
            #   （meta 删不掉无害，不单独报 —— 上面 CSV 那句已经让人看到问题了）
            try:
                os.remove(os.path.splitext(csv_path)[0] + '.meta.json')
            except OSError:
                pass
            try:
                os.remove(os.path.splitext(csv_path)[0] + '.provenance.jsonl')
            except OSError:
                pass
            emit({'t': 'log', 'msg': '═' * 58})
            emit({'t': 'log', 'msg': '时间扫描结束：一个点都没采到 → 未生成数据文件'})
            emit({'t': 'log', 'msg': '═' * 58})
            emit({'t': 'tscan_done', 'file': None, 'points': len(rows), 'fail': fail_pts,
                  'partial': partial_pts,
                  'elapsed_s': el, 'wl_nm': wl_act, 'bg': bg, 'aborted': aborted,
                  'terminated': terminated,
                  'discarded': True, 'mean': None, 'cv': None, 'slope': None,
                  'drift_pct': None, 'first': None, 'last': None,
                  'hv_manual': self._hv_manual_eff(),
                  'hv_eff': _hv_eff, 'hv_mode': self.hv_mode})
            emit({'t': 'issue', 'msg': '一个点都没采到，未生成数据文件'
                                       + ('（已终止）' if terminated
                                          else ('（已中止）' if aborted else ''))})
            business_summary(False, 'tscan_no_points', data_valid=False,
                             data_retained=False,
                             quality_flags=build_quality_flags(
                                 0, discarded=True, completed_ok=False),
                             provenance_complete=False,
                             artifacts={'data_file': None, 'discarded': True})
            return

        # ★ rc67：被中止/终止（或有点失败）→ 文件名标原因，数据照留。
        # ★ 2026-11-11：正常跑完但只有 1~2 点 → 标 incomplete（以前是直接删文件）。
        # ★ rc44（复审 P0-03）：熔断/提前停下也标 incomplete，文件名一眼可见。
        _state = ('terminated' if terminated
                  else ('aborted' if aborted
                        else ('incomplete' if (fused or not goal_reached
                                               or len(rows) < 3)
                              else ('fail%d' % fail_pts if fail_pts > 0 else ''))))
        if _state and os.path.exists(csv_path):
            csv_path, _ = _rename_with_state(csv_path, None, _state)
            emit({'t': 'log', 'msg': '这份数据不完整（%s）→ 文件名已标注：%s'
                                     % (_state, os.path.basename(csv_path))})

        # ---- 统计：均值 / CV / 首末漂移 / 最小二乘斜率 ----
        # ★ 2026-11-05：公式收到 sp_stats（与监测摘要共用一份；ddof=1 与历史一致）。
        #   nn=1（扫一点就被砍）时由 sp_stats 返回 std=0，不再 ZeroDivisionError。
        _st = sp_stats.series_stats([r[0] for r in rows], [r[1] for r in rows],
                                    ddof=1)
        nn, mean, std, cv = _st.n, _st.mean, _st.std, _st.cv
        first, last = _st.first, _st.last
        drift_cps, drift_pct, slope = _st.drift_cps, _st.drift_pct, _st.slope
        # ★ 2026-12-15（D 阶段）：质量摘要结构化写进 meta.json（同 do_scan）
        try:
            # ★ P1-13 / P0-04：只认任务冻结的标定快照，绝不结束时二次读盘。
            _wlc_t = (((_snap or {}).get('facts') or {}).get('wlcal_data')
                      or {})
            _wt_ext = (wl_cal.extrapolated(wl_act, None, _wlc_t)
                       if wl_act else None)
        except Exception:                        # noqa: BLE001
            _wlc_t, _wt_ext = None, None
        try:
            self._set_meta_quality(csv_path, {
                'points_ok': nn, 'points_fail': fail_pts,
                'partial_nrec': partial_pts,
                'zero_counts': {'n': zero_pts, 'of': nn,
                                'all_zero': bool(nn and zero_pts == nn)},
                'saturated': {
                    'n': len(sat_pts),
                    'items': [{'idx': int(_x[0]), 'cps': round(float(_x[1]), 2)}
                              for _x in sat_pts]},
                'qc': None,
                'aborted': bool(aborted), 'terminated': bool(terminated),
                'state': _state or 'complete',
                'wlcal': ({'coverage': wl_cal.coverage(_wlc_t),
                           'regions': wl_cal.regions(_wlc_t),
                           'extrapolated': _wt_ext} if _wlc_t is not None else None),
                # ★ P1-17：主 CSV 仍是 9 列；σ 在独立旁证文件里逐点成列。
                'uncertainty': {
                    'sigma_column': 'cps_sigma',
                    'sigma_of': 'cps',
                    'sigma_model': 'poisson_sqrt_N',
                    'sidecar': (os.path.splitext(os.path.basename(csv_path))[0]
                                + '_uncertainty.csv'),
                    'points': [{'index': int(x[0]), 'elapsed_s': round(float(x[1]), 2),
                                'cps_sigma': (None if x[3] is None
                                              else round(float(x[3]), 3)),
                                'zero_count': bool(x[3] is None)}
                               for x in sigma_pts],
                    'note': ('cps_sigma=cps/√N 写在旁证 CSV；cps_net 扣背景后的 σ '
                             '未单独计（基线不确定度未计入）；total_counts=0 时 '
                             'σ 未定义，旁证该格留空并标 undefined_zero_counts'),
                },
            }, runtime=self._baseline_runtime())  # ★ P1-12：结束时的真实用量
        except Exception as _qerr_t:             # noqa: BLE001
            emit({'t': 'log',
                  'msg': u'meta 质量字段写入失败（不影响数据）：%r' % (_qerr_t,)})

        # ★ 2026-11-11（P1）：补完成凭证 `<stem>_done.json`（与波长扫描同口径）。
        #   `kind` 字段是**必须的**：GUI 的 `_load_latest_done()` 扫全目录
        #   `*_done.json`，没有 kind 就会把时间扫描的凭证当成"可导出的光谱"。
        #   写一次纯文件 I/O，失败只记日志（凭证是附加件）。
        try:
            _write_done_json(csv_path, {
                'kind': 'timescan', 'file': csv_path,
                'points': nn, 'fail': fail_pts, 'partial': partial_pts,
                'elapsed_s': el, 'paused_s': paused_s,
                'wl': wl_act, 'n': n_want, 'dur': dur_want, 'nrec': nrec,
                'interval': interval, 'bg': bg, 'bwth': self.bwth,
                'aborted': bool(aborted), 'terminated': bool(terminated),
                'mean': mean, 'std': std, 'cv': cv,
                'min': _st.min, 'max': _st.max,
                'first': first, 'last': last,
                'drift_cps': drift_cps, 'drift_pct': drift_pct, 'slope': slope,
                'trig_mode': self.trig_mode,
                'hv_manual': self._hv_manual_eff(), 'hv_mode': self.hv_mode})
        except Exception as _e:                     # noqa: BLE001
            emit({'t': 'log',
                  'msg': '时间扫描完成凭证写入失败（数据本身不受影响）：%r' % (_e,)})

        emit({'t': 'log', 'msg': '═' * 58})
        emit({'t': 'log', 'msg': '时间扫描结束：有效 %d 点，失败 %d，用时 %.1f 分钟%s'
                                 % (nn, fail_pts, el / 60.0,
                                    '（已终止 · 数据作废）' if terminated
                                    else ('（已中止 · 数据保留）' if aborted else ''))})
        emit({'t': 'log', 'msg': '均值 %.0f cps（CV %.2f%%）；首 %.0f → 末 %.0f cps，'
                                 '漂移 %+.0f cps（%+.2f%%）；斜率 %+.2f cps/s'
                                 % (mean, cv, first, last, drift_cps, drift_pct, slope)})
        if partial_pts:
            emit({'t': 'log', 'msg': '  ⚠ 部分点 %d 个只采到 < nrec(%d) 条 → '
                                     '这些点的信噪比低于设定（不是"全部成功"）'
                                     % (partial_pts, nrec)})
        # ★ 2026-10-23：这条警告只在模式 B 下成立 —— 模式 A 的 t=0 有物理意义，
        #   套上去就是给模式 A 扣帽子。
        if self.trig_mode == 'B':
            emit({'t': 'log', 'msg': '⚠️ 时间轴为模式 B 内部触发，不可用于寿命/时间分辨结论'})
        emit({'t': 'log', 'msg': '数据：%s' % csv_path})
        emit({'t': 'log', 'msg': '═' * 58})
        emit({'t': 'tscan_done', 'file': csv_path, 'points': nn, 'fail': fail_pts,
              'partial': partial_pts,
              'zero_pts': zero_pts, 'saturated': len(sat_pts),
              'elapsed_s': el, 'wl_nm': wl_act, 'bg': bg, 'aborted': aborted,
              'terminated': terminated,
              'discarded': False,
              'hv_manual': self._hv_manual_eff(),
              'hv_eff': _hv_eff, 'hv_mode': self.hv_mode,
              'trig_mode': self.trig_mode,
              'mean': mean, 'std': std, 'cv': cv,
              'min': _st.min, 'max': _st.max,
              'first': first, 'last': last,
              'drift_cps': drift_cps, 'drift_pct': drift_pct, 'slope': slope})
        log_to_file('时间扫描 %.2f nm：%d 点，均值 %.0f cps（CV %.2f%%），漂移 %+.2f%%，用时 %.1f 分钟'
                    % (wl_act, nn, mean, cv, drift_pct, el / 60.0))
        # ★ rc44（复审 P0-03）：完成 / 业务成功 / 数据有效三者独立：
        #   熔断或提前停下 = completed False、succeeded False；已采到的点仍有效。
        _ts_completed = bool(goal_reached and not aborted and not terminated
                             and not fused)
        _ts_ok = bool(_ts_completed and fail_pts == 0 and nn > 0)
        _ts_dv = bool(nn > 0) and not terminated
        if terminated:
            _ts_why = 'tscan_terminated'
        elif aborted:
            _ts_why = 'tscan_aborted'
        elif fused:
            _ts_why = 'tscan_fused'
        elif not goal_reached:
            _ts_why = 'tscan_incomplete'
        elif fail_pts > 0:
            _ts_why = 'tscan_fail%d' % fail_pts
        else:
            _ts_why = 'tscan_complete'
        # ★ rc46（P1）：与波长扫描同一套质量摘要 / 数据留存 / 溯源结构
        _ts_retained = bool(csv_path and os.path.exists(csv_path))
        if _ts_retained:
            self._append_scan_provenance(
                csv_path, _snap, 1, 0, phase='finished',
                extra={'scan_type': 'tscan', 'data_file': os.path.basename(csv_path),
                       'bg_mode': bg_mode, 'points_ok': nn, 'points_fail': fail_pts,
                       'points_valid': nn, 'partial': partial_pts,
                       'aborted': bool(aborted), 'terminated': bool(terminated),
                       'state': _state or 'complete'})
        _ts_qf = build_quality_flags(
            nn, zero_pts=zero_pts, saturated_n=len(sat_pts),
            partial_nrc_n=partial_pts, discarded=not _ts_retained,
            completed_ok=_ts_completed)
        _ts_prov_ok, _ = provenance_status(csv_path, 1)
        business_summary(_ts_ok, _ts_why, data_valid=_ts_dv,
                         completed=_ts_completed,
                         data_retained=_ts_retained,
                         quality_flags=_ts_qf,
                         provenance_complete=bool(_ts_prov_ok),
                         artifacts={'data_file': csv_path,
                                    'meta_file': (os.path.splitext(csv_path)[0]
                                                  + '.meta.json'),
                                    'uncertainty_file': (os.path.splitext(csv_path)[0]
                                                         + '_uncertainty.csv'),
                                    'provenance_file': (os.path.splitext(csv_path)[0]
                                                        + '.provenance.jsonl')})

    def _probe_bwth(self, where, seq0=None, term0=None):
        """自动选档探针：连读几条、判稳之后才给档位。返回 (bwth, 判稳后的 cps)。

        ★★ 2026-11-03 的由来：现场 17:25 会话刚连上就赶上冷启瞬态
          （49.3 M → 21.5 M → 4.19 M → 1.84 M cps，约 10 分钟才落回暗底 1.6 k，
          比 §2.2 记的 18–21 M / 40 s 回落又大又慢）。旧探针**只读一条**，
          17:27:25 读到的正是那条还在往下掉的 1.84 M cps，按它选出 BWTH=9；
          随后整条扫描 301 点全 0，还被记成"成功 301 点 / 峰位 无"。
          ⚠ 当天 21:40 现场复核：**窄窗本身不是原因** —— 固定 BWTH=9 走扫描
          路径连扫 5 点，每点 11~17 counts，与暗底 1.4 kcps 的泊松预期一致。
          所以这里拦的是"拿一条离谱的读数去定采集窗"：那条 1.84 M cps 本身
          就不可信（2 s 后的预热读数是 0 counts）。探针一次读数既可能选错窗口，
          自身也可能是削顶/瞬态 —— 两个都堵住。

        判稳口径（《光谱仪调试说明书》§2.2「冷启动与预热」）：
          5 次读数、剔除削顶、无 >3 倍离群、无单调衰减。任一不过 → **不降窄档**，
          保持 DEFAULT_BWTH（=封顶档 MAX_AUTO_BWTH=14）并说明原因，
          别让人以为选档器坏了。取中位数而不是单点，也顺手把"一次读数定档"改了。
        ⚠ 封顶档 14 下单 bin 撞到 32767 需要约 100 M cps 的**平坦**计数率
          （32767 ÷ 0.32768 s），日常强线（≤5×10⁵ cps）离它还差三个数量级，
          所以"瞬态期间不降窄档"不会把正常扫描推进削顶区。
          真要是持续削顶（所有读数都撞顶），那是"没法测量"，同样不猜档位 ——
          按封顶档采，削顶点由既有的饱和标记/剔除处理。
        """
        vals = []
        clipped = 0
        failed = 0
        _fail_run = 0
        for _i in range(PROBE_STABILITY_N):
            if seq0 is not None and self.stop_requested(seq0, term0):
                break
            try:
                # rate_quiet：探针连读阶段踩到的 Rate Error 属**预期/待定**，
                # 不报 issue（真因见 `_note_rate_error` 的说明）。
                r = self.read_once(rate_quiet=True)
            except Exception as _e:              # noqa: BLE001
                failed += 1
                _fail_run += 1
                emit({'t': 'log', 'msg': u'%s 选档探针第 %d 次读数异常：%r'
                                         % (where, _i + 1, _e)})
                # 连不上就别再试：模式 A 每次要白等 EXT_TRIG_WAIT_S（3 s），
                # 五条探针能拖 16 s 还刷五行同样的告警。
                if _fail_run >= 2:
                    break
                continue
            if not r:
                failed += 1
                _fail_run += 1
                if _fail_run >= 2:
                    break
                continue
            _fail_run = 0
            if (getattr(self, 'last_peak_bin', 0) or 0) >= BIN_CEIL:
                clipped += 1                      # 削顶读数不能用来选窗
                continue
            try:
                vals.append(float(r[0]))
            except (TypeError, ValueError):
                failed += 1
        if not vals:
            emit({'t': 'issue',
                  'msg': u'%s 选档探针没拿到可用读数（削顶 %d 次 / 失败 %d 次）'
                         u'→ 保持默认 BWTH=%d' % (where, clipped, failed, DEFAULT_BWTH)})
            return DEFAULT_BWTH, None
        med = statistics.median(vals)
        if med <= 0:
            emit({'t': 'log',
                  'msg': u'%s 自动选档失败（探针中位 0 cps，%d 条读数）'
                         u'→ 退回默认 BWTH=%d' % (where, len(vals), DEFAULT_BWTH)})
            return DEFAULT_BWTH, None
        _h = max(1, len(vals) // 2)
        _front = sum(vals[:_h]) / _h
        _back = sum(vals[-_h:]) / max(1, _h)
        _ratio = _front / _back if _back > 0 else float('inf')
        _outlier = any(v > 3.0 * med or v < med / 3.0 for v in vals)
        _why = []
        if clipped:
            _why.append(u'探针里 %d 条削顶' % clipped)
        if _outlier:
            _why.append(u'读数 >3 倍离群（%.3g ~ %.3g cps，中位 %.3g）'
                        % (min(vals), max(vals), med))
        if _ratio > PROBE_DECAY_RATIO:
            _why.append(u'读数仍在衰减（前半/后半 = %.1f 倍）' % _ratio)
        if _why:
            emit({'t': 'issue',
                  'msg': u'%s 选档探针判稳未过：%s → 「不降窄档」，保持 BWTH=%d。'
                         u'这是冷启/注入瞬态还没消退的表现，前几分钟的数据请按'
                         u'"未稳"读（§2.2）'
                         % (where, u'；'.join(_why), DEFAULT_BWTH)})
            return DEFAULT_BWTH, med
        want = pick_bwth(med)
        emit({'t': 'log',
              'msg': u'自动选档：%d 条探针读数判稳通过（中位 %.0f cps，散布 %.1f%%'
                     u'）→ BWTH=%d' % (len(vals), med,
                                       100.0 * (max(vals) - min(vals)) / med, want)})
        return want, med

    def _read_point_resilient(self, w, nrec, term0, retry=None, retry_gap=None,
                              where=None, exp_counts=None):
        """采一个点，带**本点级**重试：读数失败重来、空缓冲重来、饱和点静置后重测。

        retry / retry_gap：本次扫描的覆盖值（rc74）。None = 走全局常量
        （SCAN_READ_RETRY / SCAN_READ_RETRY_GAP_S），默认行为不变。
        where：日志里的位置描述（rc75）。默认按波长写成"1234.0000 nm"；
               时间/阈值扫描传"第 N 点""DCLV −0.0040 V"，免得把别的位置标成 nm。
        exp_counts：本点**应该**拿到的计数期望（选档探针的光强 × 本次采集窗）。
               三种取值：>0 = 按它判空缓冲；None = 没探针，退回"同窗口已见过的
               非空总计数"当地板；0.0 = 明确**不判**（阈值扫描低端真的会读到 0）。
               参照低于 EMPTY_READ_MIN_EXP 时同样不判，行为与以前一致。

        返回 (counts, n_got, sat, read_tries, sat_tries)：
          · counts / n_got —— 最终结果（None 表示所有读数尝试都失败）
          · sat            —— 最终结果的饱和原因（None = 正常）
          · read_tries     —— 额外读数重试次数（0 = 第一次就成功）
          · sat_tries      —— 饱和重测次数
        `counts is None` 时调用方按原逻辑记 fail（连续失败仍由熔断兜住）。

        ★ 为什么只重试"本点"：现场这两类失败都是偶发的（触发一次没被接受、
          移波瞬态把某一点顶到 32767）。重试一次就能补上，而持续故障
          （掉线/没进光）会在每个点都失败 ⇒ 交给 TSCAN_MAX_FAIL 熔断。
        """
        nrec = max(1, int(nrec))
        _where = where or (u'%.4f nm' % w)
        try:
            _retry = SCAN_READ_RETRY if retry is None else int(retry)
        except (TypeError, ValueError):
            _retry = SCAN_READ_RETRY
        _retry = max(0, min(_retry, 5))
        try:
            _gap = SCAN_READ_RETRY_GAP_S if retry_gap is None else float(retry_gap)
        except (TypeError, ValueError):
            _gap = SCAN_READ_RETRY_GAP_S
        _gap = max(0.0, min(_gap, 5.0))
        # ★ 2026-11-03：判"空缓冲"的地板参照。优先用本次选档探针算出的期望计数，
        #   没有探针（固定档位扫描）才退回同窗口的历史非空总计数 —— 窗口不同不可比，
        #   所以连 rec_window 一起核对。
        _ref = exp_counts
        if _ref is None and getattr(self, '_win_ref_at', None) == self.rec_window:
            _ref = getattr(self, '_win_ref_total', None)
        _can_judge = _ref is not None and _ref >= EMPTY_READ_MIN_EXP
        tries = 0
        tot = None
        _empty = False
        while True:
            tot = self.read_records(nrec, term0)
            _empty = bool(tot is not None and _can_judge and sum(tot[0]) == 0)
            if (tot is None or _empty) and not self.terminated(term0) and tries < _retry:
                tries += 1
                if _empty:
                    _msg = (u'  %s 读到空缓冲（BWTH=%d，窗 %.4g s，期望 ≥%.0f counts）'
                            u'→ 重新上膛重试（%d/%d）'
                            % (_where, self.bwth, self.rec_window, _ref,
                               tries, _retry))
                else:
                    _msg = u'  %s 读数失败 → 立即重试（%d/%d）' % (_where, tries, _retry)
                emit({'t': 'log', 'msg': _msg})
                time.sleep(_gap)
                continue
            break
        if tot is None:
            return PointResult(None, 0, None, tries, 0)
        if _empty and not self.terminated(term0):
            # 落 0 cps 会被当成"这里真的没光"，而实际上是一次都没采到 ——
            # 判读数失败，让调用方记 fail（连续失败仍由熔断兜住）。
            emit({'t': 'issue', 'code': 'empty_buffer',
                  'msg': u'%s 连续 %d 次读到空缓冲（BWTH=%d，窗 %.4g s，期望 ≥%.0f counts）'
                         u'→ 本点按读数失败记账，不落 0 cps。'
                         u'11-03 实测：BWTH=9 走扫描路径每点 11~17 counts 完全正常，'
                         u'所以窄窗本身不是原因；空缓冲出现在"上一条读数离谱地大"'
                         u'（当天探针读到 1.84 M cps）之后 —— 优先查 MCS 有没有重新'
                         u'上膛、触发有没有被接受（ERRS? bit6），再考虑换档'
                         % (_where, tries + 1, self.bwth, self.rec_window, _ref)})
            return PointResult(None, 0, None, tries, 0)
        counts, n_got = tot
        sat_tries = 0
        while True:
            span = n_got * self.rec_window
            cps = (sum(counts) / span) if span > 0 else 0.0
            pk = max(counts) if counts else 0
            sr = sat_reason(pk, cps, n_got)
            if not sr or sat_tries >= SCAN_SAT_RETRY or self.terminated(term0):
                return PointResult(counts, n_got, sr, tries, sat_tries)
            sat_tries += 1
            emit({'t': 'log', 'msg': u'  %s 本点饱和（%s）→ 静置 %.1f s 后重测'
                                     % (_where, sr, SCAN_SAT_RETRY_SETTLE_S)})
            time.sleep(SCAN_SAT_RETRY_SETTLE_S)
            _again = self.read_records(nrec, term0)
            if _again is None:
                emit({'t': 'log', 'msg': u'  %s 饱和重测失败 → 保留原读数并标记'
                                         % _where})
                return PointResult(counts, n_got, sr, tries, sat_tries)
            counts, n_got = _again

    def _nrec_gap_hz(self):
        """本次任务登记的触发频率（Hz）；任务内没登记就读光学条件里的登记值。

        ★ 与 `do_scan` 取 trig_hz 的口径一致（参数优先、登记值兜底）。
          读不到一律返回 0.0 —— 让 `sp_std.nrec_gap_s()` 退回保守的固定间隔。
        """
        try:
            _h = float(getattr(self, '_task_trig_hz', 0.0) or 0.0)
        except (TypeError, ValueError):
            _h = 0.0
        if _h > 0:
            return _h
        try:
            return float(sp_optics.get_trig_hz() or 0.0)
        except Exception:                        # noqa: BLE001 读不到就按未登记
            return 0.0

    def read_records(self, nrec, term0=None):
        """采 nrec 条记录并累加。返回 (累加后的 1024 bin 列表, 实际成功条数)；全失败返回 None。

        ★ 2026-10-24（P0）：整段采集独占 io_lock。nrec 大时"终止"以前要等
          全部记录采完才生效（可能几分钟，期间 GPIB 全被堵住）。现在每采一条
          检查一次终止 —— **只认终止、不认中止**：中止的定义就是"当前点采完停"。

        ★ 2026-10-20：与 read_once 同 —— 采集时序按**触发方式**分支。
          模式 B（内部自触发）：CLRS → SSCN → AUX1 0 → +5（上升沿）→ 等窗口 → PAUS
          模式 A（外部 TTL）：CLRS → SSCN → 等外部边沿 → 等窗口 → PAUS（不碰 AUX1）

        ★★ 2026-10-26（修①）：nrec>1 曾经**静默退化成 1 条**。
          根因：SR430 的 RSCN=1 ⇒ 一次 arm(SSCN) 只做 1 条记录，做完进 DONE，
          后续触发一律忽略 ⇒ 第 2 条起 `SCAN?` 不再增长 ⇒ 旧代码直接 break
          （k≥1 时还不发任何告警）⇒ 用户要的"每点累加 n 条"根本没发生，
          而数据看上去完全正常（分母跟着实际条数走）。
          现在：nrec>1 时先把 RSCN 设成 nrec（ACMD=0=加 ⇒ 一次 arm 收 n 条、
          仪器内累加），采完恢复 RSCN=1；**任何一条没采到都必须报出来**，
          绝不再静默退化。
          ⚠ cps 分母跟着实际条数走（cps = Σbins ÷ (got × 窗口)），
            所以退化时数据仍然正确，只是信噪比按 1 条算 —— 这也是为什么
            这个 bug 以前"看着没事"。
        """
        # ★ rc45（P0-01）：模式必须已确认（任务内是 _task_mode_begin 的快照）；
        #   未知时不能默认成 B 去驱动 AUX1。
        _tg = getattr(self, 'trig_mode', None)
        if _tg not in ('A', 'B'):
            emit({'t': 'issue', 'code': 'acq_mode_unknown',
                  'msg': u'★ 采集模式未确认（%r）→ 不采集（不能默认成模式 B 去驱动 AUX1）'
                         % (_tg,)})
            return None
        acc = None
        got = 0
        _want = max(1, int(nrec))
        if _want > 1 and not getattr(self, '_multi_rec_ok', True):
            _want = 1
        _rscn_changed = False
        _er = None
        _tail_fail = None
        _restore_failed = False
        with self.io_lock:
            if not self.gpib_ok:
                return None
            # 上膛前公共段（同步窗口 / 等空闲 / *CLS / CLRS）——
            # 与单次读数、光路监测同一实现（见 _acq_prepare）。
            # ★ rc45（P0-03 采集事务）：准备失败（*CLS/CLRS 写失败或缓冲没清干净）
            #   ⇒ 本点直接作废，不继续上膛。
            _ok_p, _t0, _why_p = self._acq_prepare()
            if not _ok_p:
                emit({'t': 'issue', 'code': 'acq_prepare_failed',
                      'msg': u'采集准备失败（%s）→ 本点不采'
                             u'（不拿可能残留的旧缓冲当本点数据）' % _why_p})
                return None
            _t = [_t0]
            # ★ rc66（修①）：把"每轮累加记录数"设成 nrec —— 一次 arm 就能收 n 条。
            #   写在 CLRS 之后：SR430 的采集类参数要仪器处在 CLEAR 态才收。
            if _want > 1:
                self.wr('RSCN %d' % _want)
                _rv = self.fv('RSCN?')
                if _rv is None or int(_rv) != _want:
                    # 仪器不认这个值 ⇒ 多条累加在这台机器上根本用不了，
                    # 永久降级（否则每个点都要重试 + 报一次）。
                    self._multi_rec_ok = False
                    emit({'t': 'issue',
                          'msg': 'SR430 未接受 RSCN=%d（读回 %s）→ 本点按 1 条采集。'
                                 '这台仪器不支持"每点多累加"；要更高信噪比请改用'
                                 '更大的 BWTH（更长的采集窗口）。'
                                 % (_want, '无回应' if _rv is None else int(_rv))})
                    _want = 1
                else:
                    _rscn_changed = True
            _ok_arm, _why_arm = self._acq_arm()
            if not _ok_arm:
                emit({'t': 'issue', 'code': 'acq_arm_failed',
                      'msg': u'SSCN 上膛写入失败（%s）→ 本点不采' % _why_arm})
                self._acq_tail()
                if _rscn_changed:
                    self._restore_rscn()
                return None
            _t.append(time.time())          # _t[1] = 准备（CLRS+SSCN）完结
            try:
                for k in range(_want):
                    # ★ 2026-10-24（P0）：只认终止（立即停）；中止按定义要等当前点采完。
                    if term0 is not None and self.terminated(term0):
                        break
                    # ★ 2026-11-05：RSCN>1 记录之间的重武装余量（见常量注释）。
                    # ★★ 2026-11-20：A 档不再固定睡 0.2 s。外部触发周期 1/f
                    #   本身就在等，仪器在 BUSY 期间丢触发是硬件行为，不需要
                    #   软件再补时间；只有 1/f 短于 Tbusy 时才补差额。
                    #   判据唯一实现在 sp_std.nrec_gap_s()（界面估时同源）。
                    if k > 0:
                        _g = sp_std.nrec_gap_s(self.bwth, _tg,
                                               self._nrec_gap_hz(),
                                               NREC_RECORD_GAP_S)
                        if not getattr(self, '_gap_note_done', True):
                            self._gap_note_done = True
                            emit({'t': 'log',
                                  'msg': (u'多条累加记录间隔 = %.3f s'
                                          u'（%s 档，%s，Tbusy=%.3f s）'
                                          % (_g, u'A 外部' if _tg == 'A' else u'B 内部',
                                             (u'触发 %.6g Hz' % self._nrec_gap_hz())
                                             if self._nrec_gap_hz() > 0
                                             else u'触发频率未登记',
                                             sp_std.tbusy_s(self.bwth) or 0.0))})
                        if _g > 0:
                            time.sleep(_g)
                    if _tg == 'A':
                        # 外部触发：只等边沿，不碰 AUX1（免得抢线）
                        sc = self._wait_records(k + 1, extra=EXT_TRIG_WAIT_S,
                                                term0=term0)
                    else:
                        # ★ rc45（P0-03）：门控脉冲写失败 → 本点作废（不空等超时）。
                        _ok_pl, _why_pl = self._acq_pulse()
                        if not _ok_pl:
                            emit({'t': 'issue', 'code': 'acq_pulse_failed',
                                  'msg': u'AUX1 门控脉冲写入失败（%s）→ 本点作废'
                                         % _why_pl})
                            got = 0
                            break
                        # ★ rc78b：扫描的单条记录用更宽的等待窗（默认 +2 s），
                        #   避免"记录慢但成功"被误判成触发丢失。
                        sc = self._wait_records(k + 1, extra=SCAN_WAIT_EXTRA_S,
                                                term0=term0)
                    if sc is None:
                        # ★ rc69：终止命中时不再当成"读数失败"刷 issue；
                        #   当前点由 do_scan 按"终止 → 当前点作废"处理。
                        if term0 is not None and self.terminated(term0):
                            break
                        if k == 0:
                            # ★ 2026-10-30：超时后再补读一次，区分
                            #   "触发真没被接受（SCAN?=0）" 与
                            #   "采到了但轮询没读到 / 仪器忙（SCAN?=1）"。
                            _d_sc = self.qy('SCAN?', timeout=10)
                            _d_mc = (self.qy('MCSS?', timeout=10) or '?').strip()
                            _d_er = (self.qy('ERRS?', timeout=10) or '?').strip()
                            emit({'t': 'log',
                                  'msg': u'   [诊断] 超时后 SCAN?=%s  MCSS?=%s  ERRS?=%s'
                                         % (_d_sc or '读不到', _d_mc, _d_er)})
                            emit({'t': 'issue', 'code': 'trig_timeout',
                                  'msg': (u'模式 A（外部 TTL）：%.1f s 内没等到触发边沿 → '
                                          u'检查外部触发线是否接好、TRSL/TRLV 是否正确'
                                          % (EXT_TRIG_WAIT_S + self.rec_window)) if _tg == 'A'
                                         else u'SCAN? 未增长（MCS 仍忙或触发未被接受）→ '
                                              u'已自动重试；持续出现再查 AUX1→TRIGGER 短线'})
                        else:
                            # ★ rc66（修①）：第 2 条起采不到 —— 这正是"nrec>1
                            #   静默退化"的老现场。必须报出来 + 把少了多少条
                            #   写清楚，让人一眼看出这点的信噪比不是 nrec 条。
                            emit({'t': 'issue',
                                  'msg': u'第 %d/%d 条记录没采到（SCAN? 停在 %d）'
                                         u'→ 本点按 %d 条计，信噪比低于预期'
                                         % (k + 1, _want, got, got)})
                            if not self._multi_rec_warned:
                                self._multi_rec_warned = True
                                emit({'t': 'issue',
                                      'msg': u'SR430 多条累加疑似不生效（RSCN=%d）'
                                             u'→ 后续各点会重试；若一直这样，'
                                             u'每点条数 nrec 在本仪器上不可用'
                                             % _want})
                        break
                    # ★ 2026-11-02：SCAN? 增长 ≠ 记录已收尾。等 MCSS? bit0=0
                    #   再进入 PAUS/读取；否则 PAUS 会把半条记录截断，得到
                    #   "总计数约为邻居一半"的假点（现场 14 个）。
                    got = sc
                    _ok_idle, _mc = self._wait_mcs_idle(
                        timeout=self.rec_window + 0.5)
                    if not _ok_idle:
                        emit({'t': 'issue', 'code': 'mcs_not_idle',
                              'msg': u'MCS 未收尾（MCSS?=%s）→ 本点按失败处理，'
                                     u'交由重试（避免写入半条记录）' % _mc})
                        got = 0
                        break
            finally:
                _tail_ok, _tail_why = self._acq_tail()
            if not _tail_ok:
                # ★ rc45（P0-03）：收尾未确认（PAUS/AUX1 写失败）→ 本点作废。
                _tail_fail = _tail_why or 'tail_failed'
                emit({'t': 'issue', 'code': 'acq_tail_failed',
                      'msg': u'采集收尾未确认（%s）→ 本点作废'
                             u'（不把半条/仍在变的记录当有效采集点）' % _tail_why})
                got = 0
            _t.append(time.time())          # _t[2] = 触发等待 + 收尾完结
            vals, _er = self._acq_readback()
            _t.append(time.time())          # _t[3] = 读数完结
            # ★ rc66（修①）：恢复 RSCN=1 —— **必须放在读数之后**：
            #   恢复失败时的补救动作要先 CLRS（有些固件只在 CLEAR 态收 RSCN），
            #   而 CLRS 会把刚采到的累加数据清掉。
            if _rscn_changed:
                # ★ rc46（P0-03）：RSCN 恢复失败 ⇒ 设备配置异常，本点作废并留状态
                _restore_failed = not self._restore_rscn()
        self.last_timing = (_t[1] - _t[0], _t[2] - _t[1], _t[3] - _t[2])
        if _er is not None:
            self._note_rate_error(_er, u'采集')
        if not vals or len(vals) != NBINS:
            return None
        if got == 0 or _tail_fail or _restore_failed:
            return None
        # 逐条累加：SR430 侧 BINA? 读到的是当前累加结果，
        # 多次触发会自己在仪器内累加，这里只需读一次即可拿到和。
        # 但为稳妥，仍按"读一次 + 条数归一"处理（与 read_once 口径一致）。
        self.last_bins = vals
        self.last_peak_bin = max(vals)
        self.last_peak_idx = vals.index(self.last_peak_bin) + 1
        # ★ 2026-11-03：非空读数才登记为"本窗地板参照"（判空缓冲用，见 EMPTY_READ_MIN_EXP）。
        if vals and sum(vals) > 0:
            self._win_ref_total = sum(vals)
            self._win_ref_at = self.rec_window
        return vals, got

    def _restore_rscn(self):
        """把 SR430 的 RSCN 恢复成 1（标准配置）。必须在 io_lock 内调用。

        ★ rc66（修①）：为什么必须恢复 ——
          RSCN 决定"一次 arm 收几条"。留在 nrec 上会让**别的**采集路径
          行为全变：单次读数与光路监测每点只发一次触发，SR430 会一直等
          第 2 条 ⇒ 表现为"读数/监测卡住不动"。标准配置就是 RSCN=1
          （do_setup 与连接自检都按这个口径）。
        """
        def _rscn_is_one(_rv):
            try:
                return _rv is not None and int(float(str(_rv).strip())) == 1
            except (TypeError, ValueError):
                return False

        self.wr('RSCN 1')
        rv = self.fv('RSCN?')
        if _rscn_is_one(rv):
            self.device_cfg_fault = None
            return True
        # 有些固件只在 CLEAR 态收 RSCN ⇒ 先 CLRS 再写。
        # （此时数据已经读走了，清掉不心疼。）
        self.wr('CLRS')
        time.sleep(0.05)
        self.wr('RSCN 1')
        time.sleep(0.05)
        rv = self.fv('RSCN?')
        if not _rscn_is_one(rv):
            # ★ rc46（P0-03）：不只是告警 —— 记成明确的设备配置异常状态，
            #   后续采集事务在 _acq_prepare 直接拒绝（直到标准配置/重连清除）。
            self.device_cfg_fault = 'rscn_restore_fail'
            emit({'t': 'issue', 'code': 'rscn_restore_fail',
                  'msg': u'RSCN 没能恢复成 1（读回 %s）→ 设备配置异常：后续采集将拒绝'
                         u'继续；请在 SR430 面板上把「每轮记录数」设回 1（或运行'
                         u'「恢复 SR430 标准值」/重连）'
                         % ('无回应' if rv is None else rv)})
            return False
        self.device_cfg_fault = None
        return True

    # ---------- 监测 ----------
    def _refresh_mode_if_idle(self):
        """任务外把 `trig_mode/hv_mode` 刷成**登记值**；任务内保持快照。

        ★★ 2026-11-20 现场两连击：`read_once` 与 `mon_start` 都只认
          `self.trig_mode`，而它只在 daemon 启动时初始化一次、之后由
          `_task_mode_begin` 在任务里改写。于是 A 档下：
            · `once` 仍写 AUX1 ±5 V（回环线插回就与外部源抢线）；
            · 监测的"模式 A 间隔提示"整段被跳过（判成 B）。
          判据只有一处：不在任务里（`mode_locked=False`）就以登记值为准。

        ★ rc45（P0-01）：改为**严格**读取 —— 配置坏/缺字段时不再回退默认 `B`
          （那会去驱动 AUX1）；此时 `trig_mode=None` + `mode_bad` 非空，
          由 read_once / mon_start 拒绝执行，要求人工确认模式。
        """
        if getattr(self, 'mode_locked', False):
            return
        try:
            t, h, bad = sp_optics.acq_mode_strict()
        except Exception as e:                   # noqa: BLE001
            t, h, bad = None, None, [u'模式读取异常：%r' % (e,)]
        if bad:
            self.trig_mode, self.hv_mode = None, None
            self.mode_bad = list(bad)
        else:
            self.trig_mode, self.hv_mode = t, h
            self.mode_bad = []

    def _mon_a_mode_hint(self):
        """模式 A 下监测的间隔提示；不是 A 档返回 None。

        ★ 2026-11-20（I4）：A 档每点至少等一个触发周期，源断了每点还要等 3 s
          才判失败 —— 没有这句提示，现场会以为卡死。
        ★ 只报 1/f 会误导：实测 10 Hz 下监测是 1 点/秒，因为每点还有约 0.6 s
          的读数开销（准备 + 收尾 + 1024 bin 读回，不移动波长）。
          所以给的是"0.6 + max(1/f, Tbusy)"这个合成值。
        """
        if (getattr(self, 'trig_mode', 'B') or 'B').strip().upper() != 'A':
            return None
        _tb = sp_std.tbusy_s(getattr(self, 'bwth', DEFAULT_BWTH)) or 0.0
        _hz = self._nrec_gap_hz()
        _wait_fail = EXT_TRIG_WAIT_S + self.rec_window
        if _hz > 0:
            _per = MON_A_FIX_S + max(1.0 / _hz, _tb)
            return (u'监测 · 模式 A：每点约 %.2f s（读数开销 %.1f s + '
                    u'max(1/f, Tbusy) = %.3f s）。源断了每点要等 %.1f s 才判失败。'
                    % (_per, MON_A_FIX_S, max(1.0 / _hz, _tb), _wait_fail))
        return (u'监测 · 模式 A：触发频率未登记，每点间隔 = 1/f（再加约 %.1f s '
                u'读数开销）；源断了每点要等 %.1f s 才判失败。'
                % (MON_A_FIX_S, _wait_fail))

    def mon_start(self):
        # ★ rc45（P0-03）：三种"忙"要分开看 —— 运行中 / 停止中 / 停止未确认。
        _mst = self._monitor_state()
        if _mst == 'running':
            emit({'t': 'log', 'msg': '监测已在运行'})
            emit({'t': 'mon', 'on': True})      # 幂等确认（GUI 在等它）
            return
        if _mst in ('stopping', 'stop_unconfirmed'):
            emit({'t': 'issue', 'msg': '上一次监测尚未确认退出 → 不能重新开始监测'
                                       '（仪器仍被占用，请稍候或重启服务）'})
            emit({'t': 'mon', 'on': False})
            return
        # ★ 2026-10-24（P2）：上一轮监测线程还没退干净时不许重开 ——
        #   否则新文件会替换 self.mon['csv']，老线程可能写进新文件。
        if self.mon.get('th') and self.mon['th'].is_alive():
            emit({'t': 'issue', 'msg': '上一次监测线程仍在收尾（数据文件还没关）'
                                       ' → 请稍后再开始监测'})
            emit({'t': 'mon', 'on': False})
            self.mon['state'] = 'stop_unconfirmed'
            return
        if not self.gpib_ok:
            emit({'t': 'issue', 'msg': 'SR430 未连接'})
            emit({'t': 'mon', 'on': False})
            return
        # ★★ 2026-11-20（I4）：见 `_mon_a_mode_hint()`。
        # ★ rc45（P0-01）：模式未知（配置坏/缺字段）时不许默认成模式 B 去采 ——
        #   那会驱动 AUX1（可能正接着外部触发源）。宁可不开始监测（也不建文件）。
        self._refresh_mode_if_idle()
        if getattr(self, 'trig_mode', None) not in ('A', 'B'):
            emit({'t': 'issue', 'code': 'acq_mode_unknown',
                  'msg': u'★ 采集模式未确认（配置不可用：%s）→ 不开始光路监测。'
                         u'请到「工作模式」页重新确认，或用 mode:trig=B,hv=local 显式设置'
                         % u'；'.join(self.mode_bad or [u'未知'])})
            emit({'t': 'mon', 'on': False})
            return
        os.makedirs(SNAP_DIR, exist_ok=True)
        # ★ 2026-10-22：命名规范（方案第五章）——监测文件名带"当时波长"。
        #   wl 取本次启动时的单色仪读数（监测期间没人动单色仪；读不到就退化
        #   成 monitor_<戳>）。原 gui_monitor_ 前缀退场（GUI 导出侧同口径）。
        _wl = None
        if self.sham_ok:
            try:
                _w = ctypes.c_float(0)
                if self.cif.ShamrockGetWavelength(0, ctypes.byref(_w)) == SHAMROCK_OK:
                    _wl = round(_w.value, 4)
            except Exception:
                _wl = None
        self.mon['csv_path'] = unique_path(os.path.join(
            SNAP_DIR, sp_paths.monitor_name(_wl, st=_stamp()) + '.csv'))
        self.mon['csv'] = open(self.mon['csv_path'], 'w', encoding='utf-8')
        self.mon['csv'].write('elapsed_s,cps,total_counts,peak_bin_counts\n')
        self.mon['rows'] = 0
        self.mon['peak'] = 0.0
        self.mon['drops'] = 0
        self.mon['retries'] = 0
        self.mon['t0'] = time.time()
        _hint = self._mon_a_mode_hint()
        if _hint:
            emit({'t': 'log', 'msg': _hint})
        # ★ rc45（P0-03）：每一轮监测有独立身份 —— 旧线程的延迟清理只能动自己
        #   那一轮的文件与状态，绝不能把**新一轮**监测的引用清空。
        self.mon['run_id'] = int(self.mon.get('run_id') or 0) + 1
        self.mon['state'] = 'running'      # 先置状态再置 on：门禁判据永远看到忙
        self.mon['on'] = True
        _run_id = self.mon['run_id']

        def loop():
            _fail = 0            # 连续读数失败次数（探针判据用）
            _recent = []         # 最近 5 次成功读数的总计数（判空缓冲的参照）
            _retry_log_t = 0.0   # 上一次"重试成功"日志时刻（防刷屏）
            while self.mon['on']:
                res = self.read_once()
                # ★ 2026-11-05：空缓冲（1024 个 bin 全 0）不是有效读数。
                #   判据与扫描路径同一口径：最近正常读数的总计数达标时，
                #   再读到 0 只能是这次没采上（2026-10-30 的监测 CSV 里
                #   440 nm 有 39/586 行这种孤立 0，前后都是 ~1000 cps）。
                if res is not None and res[1] == 0:
                    _ref = sorted(_recent)[len(_recent) // 2] if _recent else 0.0
                    if _ref >= EMPTY_READ_MIN_EXP:
                        res = None
                if res is None and self.mon['on']:
                    # ★ 2026-11-05：单点重试 1 次（与扫描同一间隔）。
                    #   触发偶发没被接受时重来一次就能补上；原来是直接丢弃 ——
                    #   2026-11-05 13 分钟监测丢了 72 点。
                    self.mon['retries'] += 1
                    time.sleep(SCAN_READ_RETRY_GAP_S)
                    if self.mon['on']:
                        res = self.read_once()
                        if res is not None and res[1] == 0:
                            _ref = (sorted(_recent)[len(_recent) // 2]
                                    if _recent else 0.0)
                            if _ref >= EMPTY_READ_MIN_EXP:
                                res = None
                    if res is not None:
                        _now = time.time()
                        if _now - _retry_log_t >= 30.0:
                            _retry_log_t = _now
                            emit({'t': 'log',
                                  'msg': u'%.0fs 读数失败 → 重试成功（累计重试 %d 次）'
                                         % (_now - self.mon['t0'],
                                            self.mon['retries'])})
                el = time.time() - self.mon['t0']
                if res is None:
                    # 停止监测时正在进行的这次不算丢弃（没人要这个点）
                    if not self.mon['on']:
                        break
                    _fail += 1
                    self.mon['drops'] += 1
                    emit({'t': 'log', 'msg': '%.0fs 读数失败(丢弃)（已重试 1 次）' % el})
                    # ★★ 2026-10-22 修"仪器关了状态还显示在线"（fun 现场报）：
                    #   监测期间 keepalive **整轮让路**（设计上不打扰采集），
                    #   而读数失败原来只丢数据、不改任何状态 ⇒ 关掉 SR430 后
                    #   顶部灯永远绿着、监测曲线默默掉 0，人以为"信号弱"。
                    #   连续 5 次（约 5~6 s）失败 ⇒ 自行探一次 *IDN?：
                    #     真掉线   ⇒ 置位 + 推 status（灯立刻红）
                    #     SR430 在线 ⇒ 只是触发/进光类故障（AUX1→TRIGGER 等），
                    #                   记 issue 但不冤枉仪器（灯保持绿是对的）
                    if _fail >= 5:
                        _fail = 0
                        if self._probe_sr430():
                            emit({'t': 'issue',
                                  'msg': u'监测读数连续失败，但 SR430 在线 —— '
                                         u'查触发/进光：AUX1→TRIGGER 接线、'
                                         u'光纤是否固定、光路是否被挡'})
                        else:
                            self._mark_sr430_down(u'监测期间')
                else:
                    _fail = 0
                    cps, tot = res
                    _recent.append(tot)
                    if len(_recent) > 5:
                        _recent.pop(0)
                    self.mon['rows'] += 1
                    self.mon['peak'] = max(self.mon['peak'], cps)
                    self.mon['csv'].write('%.1f,%d,%d,%d\n'
                                          % (el, cps, tot, self.last_peak_bin))
                    self.mon['csv'].flush()
                    emit({'t': 'sample', 'elapsed': el, 'cps': cps, 'total': tot,
                          'peak_bin': self.last_peak_bin,
                          'peak_bin_idx': self.last_peak_idx,
                          'bwth': self.bwth})     # ★ 界面据此算真实采集窗
                time.sleep(0.1)

        self.mon['th'] = threading.Thread(target=loop, daemon=True)
        self.mon['th'].start()
        emit({'t': 'log', 'msg': '监测已启动（数据 → %s）'
              % os.path.basename(self.mon['csv_path'])})
        # ★★ 2026-10-21：明确的状态事件 —— 只有日志不够：GUI 的 monitoring 标志
        #   需要"启动已确认"这个事实，才能把 daemon 对每条命令都发的 cmd_end
        #   （runner 的 finally）和"启动失败"区分开。少了它，mon:start 成功后
        #   GUI 会被 cmd_end 假复位成"没在监测"，后端线程却继续跑 —— 现场表现
        #   就是"监测开了关不了"（按钮是开始态、读数还在跳、扫描还被挡）。
        emit({'t': 'mon', 'on': True, 'csv': self.mon['csv_path']})
        log_to_file('开启光路监测')

    def _mon_close_csv(self, csv_fh, run_id):
        """关闭**本轮**监测的数据文件并清掉自己的引用（rc45 P0-03）。

        旧实现在这里无条件 `self.mon['csv'] = None; self.mon['th'] = None` ——
        上一轮的延迟清理线程醒来时，新一轮监测可能已经启动，于是新监测的
        文件引用被清空（数据写到没人管的句柄里）。现在按 run_id 认领。
        """
        try:
            if csv_fh and not csv_fh.closed:
                csv_fh.close()
        except Exception:                        # noqa: BLE001
            pass
        if int(self.mon.get('run_id') or 0) == int(run_id or 0):
            self.mon['csv'] = None
            self.mon['th'] = None
            if self.mon.get('state') in ('stopping', 'stop_unconfirmed'):
                self.mon['state'] = 'idle'

    def mon_stop(self):
        # ★ rc44（复审 P1-02）：`mon['on']=False` 不等于线程已经结束。
        #   先请求停止时线程可能超时未退；之后再次调用（例如 Worker.quit）
        #   不能因为 on 已是 False 就直接返回成功。这里始终核对线程真实状态。
        # ★ rc45（P0-03）：状态机 idle/running/stopping/stop_unconfirmed；
        #   停止未确认时仪器仍被占用，扫描与释放都要让路。
        _th_stop = self.mon.get('th')
        _csv_stop = self.mon.get('csv')
        _run_id = int(self.mon.get('run_id') or 0)
        if not self.mon['on']:
            if _th_stop is not None and _th_stop.is_alive():
                self.mon['state'] = 'stop_unconfirmed'
                _th_stop.join(timeout=15)
                if _th_stop.is_alive():
                    emit({'t': 'issue', 'code': 'monitor_still_running',
                          'msg': u'监测线程仍在收尾（可能卡在一次读数）→ 不能视为已停止；'
                                 u'数据文件暂不关闭，请等待读数结束或人工核对'})
                    return False
            if _th_stop is not None:
                self._mon_close_csv(_csv_stop, _run_id)
            self.mon['state'] = 'idle'
            emit({'t': 'mon', 'on': False})     # 幂等：后端没在监测且线程已结束
            return True
        self.mon['state'] = 'stopping'      # 先置"停止中"再清 on：门禁不会看到空窗
        self.mon['on'] = False
        if _th_stop:
            _th_stop.join(timeout=15)
        _still_alive = bool(_th_stop and _th_stop.is_alive())
        if _still_alive:
            self.mon['state'] = 'stop_unconfirmed'
            # ★ 2026-10-24（P2）：线程可能正卡在一次 read_once（BINB 最长 ~10 s）。
            #   以前这里照样 close()，线程下一次 write 在后台静默抛异常 ⇒
            #   监测"看起来停了"但数据文件尾部缺失。现在交给它自己结束后再关。
            # ★ rc46（P0-02）：线程未确认退出时**不再抢 io_lock / 写 PAUS / 读波长** ——
            #   线程可能正持有 io_lock，等它就是无限阻塞。立即返回 False，只留
            #   一个后台线程等它自然结束后关闭 CSV。
            emit({'t': 'issue', 'code': 'monitor_still_running',
                  'msg': u'监测线程仍在收尾（可能卡在一次读数）→ 不能视为已停止；'
                         u'数据文件由它自己关闭，在它结束前不能再次开始监测'})
            def _close_later():
                _th_stop.join(timeout=120)
                if _th_stop.is_alive():
                    # ★ rc44（复审 P1-02）：线程确认结束前绝不关闭文件
                    emit({'t': 'issue', 'code': 'monitor_thread_still_alive',
                          'msg': u'监测线程 120 s 后仍未结束 → 数据文件保持打开，'
                                 u'请重启服务并人工核对监测文件'})
                    return
                self._mon_close_csv(_csv_stop, _run_id)
            threading.Thread(target=_close_later, daemon=True).start()
            return False
        self._mon_close_csv(_csv_stop, _run_id)
        self.mon['state'] = 'idle'
        # 只有确认监测线程已退出后才碰仪器（PAUS / 读波长）
        if self.gpib_ok:
            with self.io_lock:
                self.wr('PAUS')
        # ★ 2026-10-21：把停止时刻的单色仪波长一并回报 —— 监测摘要里要写
        #   "在哪个波长上监测"（程序不记录整个过程，停止时读一次即是当时值；
        #   监测期间本来就没人动单色仪）。
        _wl = None
        if self.sham_ok:
            try:
                _w = ctypes.c_float(0)
                if self.cif.ShamrockGetWavelength(0, ctypes.byref(_w)) == SHAMROCK_OK:
                    _wl = _w.value
            except Exception:
                _wl = None
        # ★ 2026-11-05：停止时把丢弃/重试次数一起报出来 —— 以前只报有效点数，
        #   13 分钟丢 72 点这件事在摘要里完全看不见。
        _drops = int(self.mon.get('drops') or 0)
        _rets = int(self.mon.get('retries') or 0)
        _tail = (u'，丢弃 %d 次（重试 %d 次）' % (_drops, _rets)) if _drops else ''
        emit({'t': 'log', 'msg': '监测已停止：%d 点，峰值 %.0f cps%s'
              % (self.mon['rows'], self.mon['peak'], _tail)})
        emit({'t': 'mon', 'on': False, 'rows': self.mon['rows'],
              'peak': self.mon['peak'], 'wl': _wl,
              'drops': _drops, 'retries': _rets})
        log_to_file('停止监测 %d 点，峰值 %.0f cps%s'
                    % (self.mon['rows'], self.mon['peak'], _tail))
        return True

    # ---------- 收尾 ----------
    def quit(self):
        """释放资源并返回**结构化关闭结果**。

        ★ 2026-12-16（第三轮审查 P0-02）：旧实现只发 emit / 打日志，归零失败
          被 except 吞掉后仍返回 None，daemon 于是把它当干净退出（码 0）。
          现在由本函数给出明确事实，调用方按字段判定，不再从日志推断。
          emit 文案保留，旧客户端行为不变。

          ⚠ Local 模式下 AUX2 归零≠PMT 断压：`pmt_hv_state` 写 local-unknown，
          不冒充 remote-zero-confirmed；归零**失败**才计入 issues。
        """
        res = {
            'stage': 'completed',
            'aux2_write_ok': False,
            'aux2_zero_confirmed': False,
            'pmt_hv_state': 'unknown',
            'gpib_released': False,
            'shamrock_released': False,
            'monitor_stopped': False,
            'keepalive_stopped': False,
            'operator_action_required': False,
            'instrument_released': False,
            'software_cleanup_ok': False,
            'cleanup_complete': False,
            'issues': [],
            'ok': False,
        }
        issues = res['issues']

        try:
            res['keepalive_stopped'] = bool(self.stop_keepalive())
        except Exception:                        # noqa: BLE001
            res['keepalive_stopped'] = False
        try:
            res['monitor_stopped'] = bool(self.mon_stop())
        except Exception as _e:                   # noqa: BLE001
            res['monitor_stopped'] = False
            issues.append('monitor: %r' % (_e,))
        if not res['monitor_stopped']:
            res['operator_action_required'] = True
            issues.append('monitor_still_running')
            emit({'t': 'issue', 'code': 'monitor_still_running',
                  'msg': '★ 光路监测线程未确认停止 —— 请核对监测文件与设备占用'})
        if not res['keepalive_stopped']:
            res['operator_action_required'] = True
            issues.append('keepalive_still_running')
            emit({'t': 'issue', 'code': 'keepalive_still_running',
                  'msg': '★ 保活线程未确认停止 —— 可能仍在访问仪器'})

        # ★ rc45（P0-03）：监测/保活线程未确认退出时**不碰仪器** ——
        #   它们可能正在读 SR430；此时归零或释放句柄会与它们抢同一台设备。
        #   宁可交人工处置，也不制造"两个线程同时操作仪器"。
        _safe_to_touch = bool(res['monitor_stopped'] and res['keepalive_stopped'])
        if not _safe_to_touch:
            res['pmt_hv_state'] = 'skipped-instrument-busy'
            issues.append('instrument_busy_not_released')
            emit({'t': 'issue', 'code': 'exit_instrument_busy',
                  'msg': '★ 监测/保活线程未确认退出 → 本次不做归零、不释放句柄；'
                         '请人工确认面板高压与设备占用'})

        if self.gpib_ok and _safe_to_touch:
            try:
                with self.io_lock:
                    self.wr('PAUS')
                    wrote0 = self.wr('AUX2 0')
                    time.sleep(1.2)
                    v = self.qy('AUX2?')
                    self.wr('AUX1 %g' % AUX1_REST)
                    self.wr('*CLS')
                    self.wr('CLRS')
                # 归零也要**确认**：写失败或读不回都不能当成已归零。
                try:
                    _zero = bool(wrote0) and v is not None and abs(float(v)) <= 0.05
                except (TypeError, ValueError):
                    _zero = False
                res['aux2_write_ok'] = bool(wrote0)
                res['aux2_zero_confirmed'] = bool(_zero)
                # 只有确认的 remote 才敢说"高压已归零"；local/unknown 只陈述 AUX2 事实。
                _hvm = self._hv_mode_strict()
                if _zero:
                    if _hvm == 'remote':
                        res['pmt_hv_state'] = 'remote-zero-confirmed'
                        emit({'t': 'log', 'msg': '高压已归零（读回 %s）' % v})
                    elif _hvm == 'local':
                        res['pmt_hv_state'] = 'local-unknown'
                        # ★ rc43（复审 P0-02）：Local 下程序无法证明 PMT 已断压，
                        #   软件清理完成 ≠ 仪器安全状态已确认，必须要求人工确认。
                        res['operator_action_required'] = True
                        emit({'t': 'log',
                              'msg': u'AUX2 已归零（读回 %s）—— 增压方式 = Local，'
                                     u'该通道不控制真实高压；PMT 是否断高压请以面板表头为准'
                                     % v})
                    else:
                        res['pmt_hv_state'] = 'unknown-mode'
                        res['operator_action_required'] = True
                        emit({'t': 'issue', 'code': 'hv_mode_unknown_cleanup',
                              'msg': u'AUX2 已归零（读回 %s），但增压方式未知 → '
                                     u'无法判断 PMT 是否真正断压，请人工确认面板高压' % v})
                else:
                    res['pmt_hv_state'] = 'unknown'
                    res['operator_action_required'] = True
                    issues.append('hv_zero_unconfirmed')
                    emit({'t': 'issue', 'code': 'hv_zero_unconfirmed',
                          'msg': '★ 高压是否归零无法确认：写%s，回读 %r —— '
                                 '请人工确认面板高压表（Local 模式程序本来就关不掉）'
                                 % ('成功' if wrote0 else '失败', v)})
            except Exception as e:                    # noqa: BLE001
                res['pmt_hv_state'] = 'unknown'
                res['operator_action_required'] = True
                issues.append('hv_cleanup: %r' % (e,))
                emit({'t': 'issue', 'code': 'hv_zero_unconfirmed',
                      'msg': '★ 收尾异常 %r —— 请人工确认面板高压表' % (e,)})
        else:
            # 没连 SR430：不能简单写 not-applicable —— 可能是主动断开/掉线时
            # 高压仍保持在断开前值（P0-02）。必须把断开前高压事实带进结果。
            _hv_disc = getattr(self, '_hv_at_disconnect', None)
            if _hv_disc is not None:
                try:
                    _disc_live = abs(float(_hv_disc)) > sp_optics.HV_LOW_V
                except (TypeError, ValueError):
                    _disc_live = True
                if _disc_live:
                    res['pmt_hv_state'] = 'disconnected-hv-possibly-on'
                    res['operator_action_required'] = True
                    issues.append('hv_left_on_at_disconnect')
                    emit({'t': 'issue', 'code': 'hv_left_on_at_disconnect',
                          'msg': u'★ 退出时 SR430 未连接，但断开前高压约 %.0f V 且未归零'
                                 u' —— 程序无法再改高压，请人工确认并归零' % abs(float(_hv_disc))})
                else:
                    res['pmt_hv_state'] = 'disconnected-hv-zero'
            elif getattr(self, '_ever_disconnected', False):
                res['pmt_hv_state'] = 'disconnected-hv-unknown'
                res['operator_action_required'] = True
                issues.append('hv_at_disconnect_unknown')
                emit({'t': 'issue', 'code': 'hv_at_disconnect_unknown',
                      'msg': u'★ 退出时 SR430 未连接，且断开前高压未知（Local 未登记/读失败）'
                             u' → 请人工确认面板高压表'})
            else:
                res['pmt_hv_state'] = 'not-applicable'

        # ★ rc45（P0-03）：仪器仍被监测/保活线程占用时**不释放句柄** ——
        #   释放会让那些线程写到失效句柄上。改成如实报告"未释放"。
        if _safe_to_touch:
            try:
                res['gpib_released'] = bool(self.close_gpib())
            except Exception as _e:                   # noqa: BLE001
                res['gpib_released'] = False
                emit({'t': 'issue', 'code': 'gpib_release_failed',
                      'msg': '★ GPIB 句柄释放异常 %r —— 请人工核对设备占用' % (_e,)})
            if not res['gpib_released']:
                issues.append('gpib_release_failed')
                res['operator_action_required'] = True

            try:
                res['shamrock_released'] = bool(self.close_shamrock())
            except Exception as _e:                   # noqa: BLE001
                res['shamrock_released'] = False
                emit({'t': 'issue', 'code': 'shamrock_release_failed',
                      'msg': '★ 单色仪句柄释放异常 %r —— 请人工核对设备占用' % (_e,)})
            if not res['shamrock_released']:
                issues.append('shamrock_release_failed')
                res['operator_action_required'] = True
        else:
            res['gpib_released'] = False
            res['shamrock_released'] = False

        res['instrument_released'] = bool(
            res['gpib_released'] and res['shamrock_released'])
        res['software_cleanup_ok'] = bool(
            res['monitor_stopped'] and res['instrument_released'])
        res['cleanup_complete'] = bool(res['software_cleanup_ok'])
        res['ok'] = bool(res['cleanup_complete']
                         and not res['operator_action_required']
                         and not issues)
        res['stage'] = 'completed' if res['ok'] else 'unconfirmed'
        log_to_file('会话结束：ok=%s pmt=%s gpib=%s shamrock=%s operator=%s'
                    % (res['ok'], res['pmt_hv_state'], res['gpib_released'],
                       res['shamrock_released'], res['operator_action_required']))
        if res['software_cleanup_ok']:
            emit({'t': 'log', 'msg': '连接已释放（设备已复位，下次可直接连接）'})
        else:
            emit({'t': 'issue', 'code': 'instrument_release_failed',
                  'msg': '★ 仪器句柄未完全释放（GPIB=%s / 单色仪=%s）→ 请人工核对设备占用'
                         % (res['gpib_released'], res['shamrock_released'])})
        return res


def apply_control(w, cmd):
    """就地处理「控制类」命令（中止 / 暂停 / 终止），返回 True 表示已消费。
    2026-10-07 新建 —— 修"GUI 三个按钮形同虚设"的 bug。

    ★★ 为什么这三个命令绝不能走命令队列：
    队列（daemon 的 Hub.pending / sp_worker 的 cmds）只有**一条串行执行线程**，
    长任务（一次波长扫描几十分钟到几小时）占着它 ⇒ 控制命令排在队尾，
    等到被调度时任务早跑完了。而它们的本质只是"改一个计数器/布尔位"，
    代价是纳秒级的，必须**立刻生效**。

    ★ 为什么不能只写在 Worker 里：
    sp_worker 自己的 stdin 读取线程（终端模式）会做这件事，
    但**常驻服务 spectro_daemon 没有 stdin** ⇒ 必须有一个两侧共用的实现，
    由"接收命令的地方"在**投进队列之前**调用。单一来源放这里，避免两处漂移。

    ⚠️ emit 在 daemon 里已被替换成 hub.emit（`sw.emit = hub.emit`），
       本函数走全局 emit ⇒ 两种模式下消息都能送到对的地方。
    """
    action, _target = parse_control(cmd)
    if action is None:
        return False
    if action in ('cancel', 'abort'):
        w.abort_seq += 1
        w.abort_at = time.time()
        emit({'t': 'log', 'msg': '已请求中止当前任务（当前点采完即停，已采数据保留）'})
        return True
    if action == 'terminate':
        # 终止 ≠ 中止：立即停，当前点作废不落盘。两套计数器互相独立，
        # 这里**只动 terminate_seq**，不要顺手加 abort_seq（会破坏 19b 用例的判据）。
        w.terminate_seq += 1
        w.abort_at = time.time()
        emit({'t': 'log', 'msg': '已请求终止（立即停，本次数据作废、不保留落盘）'})
        return True
    if action == 'pause':
        # ★ rc45（P1-03）：pause 是**幂等的目标状态**（设为暂停），不是翻转 ——
        #   重复的暂停请求必须保持暂停，不能把第二次请求当成"继续"把任务放跑。
        if w.pause_req:
            emit({'t': 'log', 'msg': '已处于暂停/暂停请求已生效（重复请求保持暂停）'})
        else:
            w.pause_req = True
            emit({'t': 'log', 'msg': '收到暂停请求 → 将在当前点结束后暂停'})
        return True
    if action == 'resume':
        # 与 pause 对称的幂等目标状态（设为继续）；不再用同一个 pause 命令翻转。
        if w.pause_req:
            w.pause_req = False
            emit({'t': 'log', 'msg': '收到继续请求 → 恢复扫描'})
        else:
            emit({'t': 'log', 'msg': '当前不在暂停态（重复继续请求不改变状态）'})
        return True
    return False


CONTROL_ACTIONS = ('pause', 'resume', 'cancel', 'abort', 'terminate')


def parse_control(cmd):
    """控制命令解析 → (action, target_task_id | None)；不是控制命令 → (None, None)。

    形式：`pause` / `pause:<task_id>` / `resume[:<task_id>]` / `cancel|abort` /
    `terminate`（均可带 `:<task_id>` 绑定目标任务）。rc46（P1）：
    控制请求可携带目标 task_id，由 daemon 核对是否为当前活动任务 ——
    指向已结束任务的旧请求被拒绝，不会误控后续任务。
    """
    s = (cmd or '').strip().lower()
    if not s:
        return None, None
    action, sep, rest = s.partition(':')
    if action not in CONTROL_ACTIONS:
        return None, None
    if not sep:
        return action, None
    rest = rest.strip()
    if rest.isdigit():
        return action, int(rest)
    return None, None


# ============ 命令注册表（★ 2026-10-08 P2：从 24 分支 if/elif 改表驱动）============
# 为什么改：
#   ① 原来加一条命令要改中间那条 165 行的 if/elif 长链，容易插错位置、容易漏；
#   ② 命令**无法枚举** —— 想知道"到底支持哪些命令"，只能读源码或猜
#      （GUI 文案、使用手册、自测用例都吃过这个亏）。
# 现在每条命令是一个独立小函数，用 @command 登记名字与匹配形式：
#     'exact'   整条命令必须完全相等
#     'prefix'  允许 `name` 或 `name:参数…`（冒号后的内容**原样**交给处理函数）
#   ⚠️ 加新命令只需在下面追加一个函数，**不用动 dispatch 本身**。
#   ⚠️ 按注册顺序取首个命中，所以不要注册重名的。
#
# 与老实现的一处**有意**行为差异：
#   老代码用裸 `cmd.startswith('scan')`，于是 `scanxyz` 也会被当成 scan 跑起来；
#   现在要求「完全相等」或「name: 前缀」—— 手抖打错的名字会明确报"未知命令"，
#   而不是悄悄跑一次真的扫描。


def build_quality_flags(ok_pts, zero_pts=0, saturated_n=0, partial_nrc_n=0,
                        discarded=False, completed_ok=True,
                        already_complete=False):
    """scan / tscan 共用的质量标记结构（唯一实现，键名一致；rc46 P1）。

    `ok_pts` 本次成功测量点数；`completed_ok` 任务按计划走完且未中止/熔断；
    `discarded` 本轮数据作废（终止）；`already_complete` 续扫时目标点已全部
    存在（本轮未测新点 → 质量无法重判，quality_ok=None）。
    """
    ok_n = int(ok_pts or 0)
    zero_n = int(zero_pts or 0)
    sat_n = int(saturated_n or 0)
    part_n = int(partial_nrc_n or 0)
    return {
        'zero_counts_n': zero_n,
        'all_zero': bool(ok_n and zero_n >= ok_n),
        'saturated_n': sat_n,
        'all_saturated': bool(ok_n and sat_n >= ok_n),
        'partial_nrec_n': part_n,
        'round_discarded': bool(discarded),
        'already_complete': bool(already_complete),
        'quality_ok': (None if (already_complete and ok_n == 0) else
                       bool(ok_n and completed_ok and not discarded
                            and sat_n == 0 and part_n == 0
                            and zero_n < ok_n)),
    }


def provenance_status(data_path, run_no=None):
    """核验 `.provenance.jsonl` **内容**（不只检查文件存在）→ (ok, info)。

    判据：每行是合法 JSON 对象（坏行 → False）；给 run_no 时要求存在该 run 的
    `started` 与 `finished`/`discarded` 结束记录；结束记录的 `data_file`
    （若有）必须等于主数据文件名（改名后引用同步）。
    """
    info = {'path': None, 'records': 0, 'issues': []}
    if not data_path:
        info['issues'].append('no_data_path')
        return False, info
    p = os.path.splitext(data_path)[0] + '.provenance.jsonl'
    info['path'] = p
    if not os.path.isfile(p):
        info['issues'].append('provenance_missing')
        return False, info
    recs = []
    try:
        with open(p, 'r', encoding='utf-8') as f:
            for i, ln in enumerate(f, 1):
                s_ln = ln.strip()
                if not s_ln:
                    continue
                try:
                    r = json.loads(s_ln)
                except ValueError:
                    info['issues'].append('bad_json_line_%d' % i)
                    continue
                if not isinstance(r, dict):
                    info['issues'].append('bad_record_line_%d' % i)
                    continue
                recs.append(r)
    except OSError as e:
        info['issues'].append('read_failed:%r' % (e,))
        return False, info
    info['records'] = len(recs)
    if not recs:
        info['issues'].append('no_records')
        return False, info
    if run_no is not None:
        mine = [r for r in recs if r.get('run') == run_no]
        phases = [r.get('phase') for r in mine]
        if 'started' not in phases:
            info['issues'].append('run%d_started_missing' % run_no)
        ends = [r for r in mine if r.get('phase') in ('finished', 'discarded')]
        if not ends:
            info['issues'].append('run%d_finished_missing' % run_no)
            return False, info
        _base = os.path.basename(data_path)
        for r in ends:
            df = r.get('data_file')
            if df and os.path.basename(str(df)) != _base:
                info['issues'].append('data_file_mismatch')
                break
    return (not info['issues']), info


def business_summary(ok, why=None, data_valid=None, artifacts=None,
                     completed=None, data_retained=None, quality_flags=None,
                     provenance_complete=None):
    """命令的**业务结论**唯一产生点：emit 一条 summary 给 daemon 汇总。

    ★ 2026-12-16（第三轮审查 P0-03）：安全守卫拒绝 / 未知命令 / 参数校验失败
      以前只发 issue 就 return，daemon 见不到 summary 便按"无摘要即成功"处理。
      这些路径必须显式给出结论；`ok=None` 表示**未判定**，不是成功。
    ★ rc44（复审 P0-03）：completed（计划是否完整跑完）与 succeeded（业务是否
      达标）、data_valid（数据是否可用）三者独立，不再互相推导。
    ★ rc45：再加 data_retained（数据是否留在盘上）与 quality_flags（零计数/
      饱和/部分累加/外推等标记）—— 下游不能只凭 succeeded=True 就当整份
      光谱能用于定量计算；provenance_complete 表示溯源旁证是否写全。
    """
    ev = {'t': 'summary', 'ok': (None if ok is None else bool(ok)),
          'why': why or '',
          # ★ rc45（P1-01）：业务结论与自检汇总共用 'summary' 事件 —— 用 kind
          #   区分，GUI 不再把业务失败当自检处理（旧 handler 读 ev['n'] 会 KeyError）。
          'kind': 'business'}
    if data_valid is not None:
        ev['data_valid'] = data_valid
    if artifacts is not None:
        ev['artifacts'] = artifacts
    if completed is not None:
        ev['completed'] = bool(completed)
    if data_retained is not None:
        ev['data_retained'] = bool(data_retained)
    if quality_flags is not None:
        ev['quality_flags'] = quality_flags
    if provenance_complete is not None:
        ev['provenance_complete'] = bool(provenance_complete)
    emit(ev)
    stack = getattr(_SUMMARY_TLS, 'stack', None)
    if stack:
        stack[-1].append(ev)
    return ev


COMMANDS = []


def command(name, form='exact', exclusive=False, poll=False, dedupe=False):
    """把一个函数登记为命令处理函数（见本段开头的说明）。

    ★ rc46（P0-01）：调度策略随命令**登记在同一处**（唯一来源）——
    `exclusive` 忙时拒绝（不排队延后执行）、`poll` 轮询合并/过期丢弃、
    `dedupe` 重复排队合并。daemon 不再另抄一份命令名表（旧表把 `mon:start`
    等带冒号的项按首段切分导致永远匹配不上）。
    """
    def deco(fn):
        COMMANDS.append((name, form, fn,
                         {'exclusive': bool(exclusive),
                          'poll': bool(poll),
                          'dedupe': bool(dedupe)}))
        return fn
    return deco


def command_policy(cmd):
    """命令的调度策略（唯一来源 = @command 登记项）→ dict。

    匹配顺序与 dispatch 完全一致（先登记先匹配）：`exact` 比整条命令，
    `prefix` 比首段名。未登记命令返回全 False。
    """
    _OUT = {'exclusive': False, 'poll': False, 'dedupe': False,
            'registered': False}
    raw = (cmd or '').strip()
    name, _arg = split_cmd(raw)
    for cname, form, _fn, meta in COMMANDS:
        if (form == 'exact' and raw == cname) or (form == 'prefix' and name == cname):
            out = dict(_OUT)
            out.update(meta)
            out['registered'] = True
            return out
    return _OUT


def split_cmd(cmd):
    """`'scan:start=200,stop=800'` → `('scan', 'start=200,stop=800')`。

    只按**第一个**冒号切，所以 `sr430:set:BWTH=14` 的 arg 是 `'set:BWTH=14'`
    —— 由处理函数自己再切一次（见 _c_sr430）。
    """
    cmd = (cmd or '').strip()
    if ':' in cmd:
        name, arg = cmd.split(':', 1)
        return name.strip(), arg.strip()
    return cmd, ''


def _write_done_json(csv_path, info):
    """扫描完成凭证（★ 2026-10-22 P2，方案 6.4）：`<stem>_done.json`。

    治 overnight 缺口：daemon 独立于 GUI，GUI 关着扫完 ⇒ scan_done 无人
    接收 ⇒ 曲线/摘要永远不生成。凭证让"产物完整性"不依赖 GUI 活着：
    明早重开 GUI，「导出全套」对这份数据仍可执行（读凭证 + 主 CSV 重建）。

    纯文件 I/O、原子写（先 .tmp 再 replace）。失败抛异常由调用方记日志 ——
    凭证是锦上添花，永远不能因为它影响扫描本身。

    ★ 2026-11-12：`csv_path` 为空（终止已把数据作废并删除）直接返回 None ——
      没有数据就没有"完成凭证"，不能凭空写一个指向不存在文件的 JSON。
    """
    if not csv_path:
        return None
    path = os.path.splitext(csv_path)[0] + '_done.json'
    d = dict(info or {})
    d['written_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def sat_reason(peak_bin, cps, n_got=1):
    """这一点的计数是否已饱和 → 原因文本，或 None（正常）。

    两条判据，任一命中即算：
      · 单 bin 撞到 32767 上限 → 硬件削顶（值的上限，不是真值）。
        ★ 2026-11-05：**不再区分 nrec**。本机实测 RSCN=3 内部累加时单 bin
        仍然停在 32767（SR430 的 per-bin 寄存器是 16 位），以前"nrec>1 可以
        合法超过 32767"的假设是错的 —— 那条假设会让削顶点被当成有效数据。
      · cps 超过 sp_peaks 的饱和阈（2e6）→ 可能进入计数堆积/非线性区。
    """
    try:
        if peak_bin is not None and int(peak_bin) >= BIN_CEIL:
            return u'单 bin 撞到累加上限 %d（削顶）' % BIN_CEIL
        if cps is not None and float(cps) > sp_peaks.TH['cps_sat']:
            return u'计数率 %.3g 超过饱和阈 %.0e' % (float(cps),
                                                     sp_peaks.TH['cps_sat'])
    except (TypeError, ValueError):
        return None
    return None


def _scan_state(w, seq0, term0, ok_pts, skip_pts, fail_pts, total):
    """这次扫描的文件名该带什么状态段 → '' 表示"完整跑完、无需标注"。

    ★ rc67（fun）：中途没扫完的异常数据也要保存，并在文件名上简单标原因。
      只放**一个**状态段（详细原因在 CSV 尾行和日志里）：
        terminated  用户点「终止」（数据整体作废 —— 新口径下文件会被删，
                    此状态段只为读旧文件保留）
        aborted     用户点「中止」（当前点采完就停）
        incomplete  其他原因提前停下（如连续读数失败熔断）
        failN       所有点都跑到了，但有 N 个点失败
    """
    # ★ 2026-11-12：只有"终止且没跑完"才标 terminated。终止晚到、点已全部落盘时
    #   数据是完整的（见 do_scan 的 _drop_tm 边界），给它挂个"中止/终止"标记
    #   会让续扫误判成残缺件、clean_state 还要多绕一圈。
    if w.terminated(term0) and (ok_pts + skip_pts + fail_pts < total):
        return 'terminated'
    if w.aborted(seq0):
        return 'aborted'
    if ok_pts + skip_pts + fail_pts < total:
        return 'incomplete'
    if fail_pts > 0:
        return 'fail%d' % fail_pts
    return ''


def _discscan_state(terminated, aborted, ok_pts, fail_pts, total):
    """鉴别器阈值扫描的文件名状态段（口径同 _scan_state）→ '' = 完整跑完。"""
    if terminated:
        return 'terminated'
    if aborted:
        return 'aborted'
    if ok_pts + fail_pts < total:
        return 'incomplete'
    if fail_pts > 0:
        return 'fail%d' % fail_pts
    return ''


def _move_meta(old_csv, new_csv):
    """主数据改名时同步搬 `<stem>.meta.json`，并把里面的 data_file 改成新名。

    ★ 2026-11-11（P0）：以前 meta.json 不跟着改名 ⇒ 主数据叫 `_terminated_<戳>.csv`，
      元数据还叫 `<戳>.meta.json` 且 `data_file` 写着已不存在的旧文件名。
      按 stem 找元数据的下游（外部工具/导出）一律拿不到，人和程序对不上号。

    失败只记日志：元数据是附加件，永远不能因为它影响已经写好的数据。
    目标已存在时**不覆盖**（保留先到的那份，另名不行就放弃并说明）。
    """
    src = os.path.splitext(old_csv)[0] + '.meta.json'
    if not os.path.exists(src):
        return None
    dst = os.path.splitext(new_csv)[0] + '.meta.json'
    if os.path.exists(dst):
        emit({'t': 'issue',
              'msg': '元数据未随主数据改名：目标已存在（%s）—— 旧元数据保留原名'
              % os.path.basename(dst)})
        return None
    try:
        d = {}
        with open(src, 'r', encoding='utf-8') as f:
            d = json.load(f)
        if isinstance(d, dict):
            d['data_file'] = os.path.basename(new_csv)
            # ★ P1-17：不确定度旁证也随主数据改名，meta 里的指向同步改。
            _u = (d.get('quality') or {}).get('uncertainty') \
                if isinstance(d.get('quality'), dict) else None
            if isinstance(_u, dict) and _u.get('sidecar'):
                _u['sidecar'] = (os.path.splitext(os.path.basename(new_csv))[0]
                                 + '_uncertainty.csv')
        sp_optics.atomic_write_text(
            dst, json.dumps(d, ensure_ascii=False, indent=1))
        try:
            os.remove(src)
        except OSError:
            pass
        return dst
    except (OSError, ValueError) as e:
        emit({'t': 'issue',
              'msg': '元数据未随主数据改名（数据本身不受影响）：%r' % (e,)})
        return None


def _rewrite_provenance_ref(csv_path, old_stem, new_stem):
    """主数据改名后，把 CSV 头里的 provenance 文件名改成新 stem。

    只替换 `# provenance=` 注释行；数据行一个字节都不碰。
    """
    # 头里写的是 basename（写头时按 os.path.basename 拼的），这里也要按 basename 比。
    old_ref = os.path.splitext(os.path.basename(old_stem))[0] + '.provenance.jsonl'
    new_ref = os.path.splitext(os.path.basename(new_stem))[0] + '.provenance.jsonl'
    try:
        with open(csv_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        changed = False
        for i, line in enumerate(lines):
            if line.startswith('# provenance=' + old_ref):
                lines[i] = line.replace(old_ref, new_ref, 1)
                changed = True
        if changed:
            sp_optics.atomic_write_text(csv_path, ''.join(lines))
    except (OSError, ValueError) as e:                 # noqa: BLE001
        emit({'t': 'issue',
              'msg': 'provenance 引用未随主数据改名（数据本身不受影响）：%r' % (e,)})


def _move_data_sidecars(old_csv, new_csv):
    """主数据改名时同步搬 P1-16/17/18 新增的旁证文件 → 搬走的路径列表。

    ★ 2026-12-16（P1-18）：CSV 头只反映任务启动时的条件，续扫每轮的独立条件
      在 `.provenance.jsonl`；主数据一旦因不完整改名（`_fail1` / `_incomplete`），
      旁证必须跟着走，否则下游按 stem 找溯源会扑空。
    """
    old_stem = os.path.splitext(old_csv)[0]
    new_stem = os.path.splitext(new_csv)[0]
    moved = []
    # (后缀, 是否需要改内部 data_file)
    for suffix, fix_ref in (('.meta.status.json', True),
                            ('.provenance.jsonl', False),
                            ('_uncertainty.csv', False)):
        src, dst = old_stem + suffix, new_stem + suffix
        if not os.path.exists(src):
            continue
        if os.path.exists(dst):
            emit({'t': 'issue',
                  'msg': '旁证未随主数据改名：目标已存在（%s）' % os.path.basename(dst)})
            continue
        try:
            if fix_ref:
                with open(src, 'r', encoding='utf-8') as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    d['data_file'] = os.path.basename(new_csv)
                sp_optics.atomic_write_text(
                    dst, json.dumps(d, ensure_ascii=False, indent=1))
                try:
                    os.remove(src)
                except OSError:
                    pass
            else:
                os.replace(src, dst)
            moved.append(dst)
        except (OSError, ValueError) as e:            # noqa: BLE001
            emit({'t': 'issue',
                  'msg': '旁证未随主数据改名（数据本身不受影响）：%r' % (e,)})
    if old_stem != new_stem:
        _rewrite_provenance_ref(new_csv, old_stem, new_stem)
    return moved


def _scan_round_state(csv_path, bins_path=None):
    """记下**续扫本轮开始前**的文件状态（rc45 P0-04）。

    终止时用它把本轮追加的内容回滚掉，保留此前已完成的点。
    """
    st = {}
    try:
        st['csv_size'] = (os.path.getsize(csv_path)
                          if csv_path and os.path.exists(csv_path) else 0)
    except OSError:
        st['csv_size'] = 0
    _root = os.path.splitext(csv_path)[0] if csv_path else ''
    _meta = (_root + '.meta.json') if _root else ''
    st['meta_bytes'] = None
    if _meta and os.path.isfile(_meta):
        try:
            with open(_meta, 'rb') as f:
                st['meta_bytes'] = f.read()
        except OSError:
            st['meta_bytes'] = None
    _prov = (_root + '.provenance.jsonl') if _root else ''
    st['prov_size'] = None
    if _prov and os.path.isfile(_prov):
        try:
            st['prov_size'] = os.path.getsize(_prov)
        except OSError:
            st['prov_size'] = None
    st['bins_size'] = None
    if bins_path and os.path.isfile(bins_path):
        try:
            st['bins_size'] = os.path.getsize(bins_path)
        except OSError:
            st['bins_size'] = None
    return st


def _rollback_scan_round(csv_path, bins_path, state, run_no):
    """回滚**续扫本轮**追加的数据，保留此前已完成的点（rc45 P0-04）。

    返回 True=回滚成功 / False=回滚不完整（已发 issue，需要人工核对）。
    ★ 只回滚本轮：CSV 截断回本轮开始时的大小、meta 恢复原内容、
      provenance 截断并追加一条 discarded 记录、bins 同样截断。
    """
    ok = True
    if not state:
        return False
    _root = os.path.splitext(csv_path)[0] if csv_path else ''
    try:
        if csv_path and os.path.exists(csv_path):
            with open(csv_path, 'r+b') as f:
                f.truncate(int(state.get('csv_size') or 0))
    except OSError as e:
        ok = False
        emit({'t': 'issue', 'code': 'resume_rollback_failed',
              'msg': u'★ 续扫回滚主数据失败（%r）—— 历史数据可能混入了本轮的点，'
                     u'请人工核对 %s' % (e, csv_path)})
    _meta = (_root + '.meta.json') if _root else ''
    if _meta:
        try:
            if state.get('meta_bytes') is not None:
                with open(_meta, 'wb') as f:
                    f.write(state['meta_bytes'])
            elif os.path.exists(_meta):
                os.remove(_meta)
        except OSError as e:
            ok = False
            emit({'t': 'issue', 'code': 'resume_rollback_failed',
                  'msg': u'★ 续扫回滚 meta 失败（%r）—— 请人工核对 %s' % (e, _meta)})
    _prov = (_root + '.provenance.jsonl') if _root else ''
    if _prov and state.get('prov_size') is not None and os.path.isfile(_prov):
        try:
            with open(_prov, 'r+b') as f:
                f.truncate(int(state['prov_size']))
            with open(_prov, 'a', encoding='utf-8') as fh:
                fh.write(json.dumps({
                    'run': run_no, 'phase': 'discarded',
                    'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
                    'reason': 'terminated_resume_round',
                    'note': '本轮数据作废并已回滚；此前轮次的数据保留'},
                    ensure_ascii=False) + '\n')
        except OSError as e:
            ok = False
            emit({'t': 'issue', 'code': 'resume_rollback_failed',
                  'msg': u'★ 续扫回滚 provenance 失败（%r）—— 请人工核对 %s'
                         % (e, _prov)})
    if bins_path and state.get('bins_size') is not None and os.path.isfile(bins_path):
        try:
            with open(bins_path, 'r+b') as f:
                f.truncate(int(state['bins_size']))
        except OSError as e:
            ok = False
            emit({'t': 'issue', 'code': 'resume_rollback_failed',
                  'msg': u'★ 续扫回滚全 bin 文件失败（%r）—— 请人工核对 %s'
                         % (e, bins_path)})
    return ok


def _discard_data_files(csv_path, bins_path=None):
    """把本次**作废**的数据文件删掉（主 CSV / 全 bin / meta.json）→ 删掉的路径。

    ★★ 2026-11-12（fun 定口径）：**终止 = 数据作废，不保留落盘**。
      以前的做法是"保留 + 文件名标 `_terminated`"，live 文件里还留着已采点；
      fun 明确："终止的意思就是数据作废，不用保留落盘"。
      ⇒ 终止收尾时把这一轮写出来的文件全部删掉，只留一条日志（操作日志.md）
        和事件里的计数，做到"留痕不留数据"。

    ⚠️ 只允许在**确定作废**的路径调用（do_scan / do_tscan / do_discscan 的终止分支）。
       中止（可续扫）与正常完成不得调用。darkscan 本来就是"一个字节都不写"，
       不需要这个函数。

    删除失败只记日志：数据已经作废，删不掉比误删安全（最坏是留个文件）。
    """
    gone = []
    cands = []
    if csv_path:
        cands.append(csv_path)
        root = os.path.splitext(csv_path)[0]
        cands.append(root + '_bins.csv')
        cands.append(root + '.meta.json')
        # ★ P1-16/18：溯源旁证与逐轮 provenance 也属于本次数据，作废时一起删。
        cands.append(root + '.meta.status.json')
        cands.append(root + '.provenance.jsonl')
        cands.append(root + '_uncertainty.csv')
    if bins_path:
        cands.append(bins_path)
    for p in cands:
        if not p or not os.path.exists(p):
            continue
        try:
            os.remove(p)
            gone.append(p)
        except OSError as e:
            emit({'t': 'issue',
                  'msg': '作废文件删除失败（数据已作废，但文件还在）：%r' % (e,)})
    return gone


def _rename_with_state(csv_path, bins_path, state):
    """给主数据（+ 全 bin 件）改名加/去状态段 → (新主路径, 新 bins 路径)。

    `state` 为空 = 去掉已有的状态段（续扫补完了）。
    改不动（被 Excel 占着等）就保留原名 + 记 issue：数据在，标不上只是少个提示，
    绝不能因为改名失败把已经写好的数据弄丢。
    """
    new = (sp_paths.with_state(csv_path, state) if state
           else sp_paths.clean_state(csv_path))
    if new == csv_path:
        return csv_path, bins_path
    # ★ 目标名已被占用（同一秒里同参数的另一份数据）⇒ 给**状态段**加区分号。
    #   不能像别处那样在名字末尾加 _2/_3：源名本身可能已带 _N，再叠一层会变成
    #   `..._aborted_<戳>_2_3.csv` —— parse_name 解不出来，导出/续扫就认不出它。
    if state:
        _n = 2
        while os.path.exists(new) and _n < 100:
            new = sp_paths.with_state(csv_path, '%s-%d' % (state, _n))
            _n += 1
    if os.path.exists(new):
        emit({'t': 'issue',
              'msg': '文件名标注跳过：目标名已被占用（%s）—— 数据仍按原名保存'
                     % os.path.basename(new)})
        return csv_path, bins_path
    try:
        os.replace(csv_path, new)
    except OSError as e:
        emit({'t': 'issue', 'msg': '文件名标注失败（数据仍按原名保存）：%r' % (e,)})
        return csv_path, bins_path
    # ★ 2026-11-11（P0）：`<stem>.meta.json` 只在建文件时写一次，主数据改名后
    #   就变成孤儿 —— 目录里留着 `..._<戳>.meta.json`、主数据已是
    #   `..._terminated_<戳>.csv`，meta 里的 data_file 字段还指向不存在的旧名。
    #   2026-11-11 10:24 那份终止扫描就是现成例子（按 stem 找元数据的下游全部落空）。
    _move_meta(csv_path, new)
    _move_data_sidecars(csv_path, new)   # ★ P1-16/17/18：旁证随主数据一起走
    if not bins_path:
        return new, bins_path
    new_bins = new.replace('.csv', '_bins.csv')
    if not os.path.exists(bins_path):
        return new, new_bins
    try:
        os.replace(bins_path, new_bins)
    except OSError as e:
        emit({'t': 'issue', 'msg': '全 bin 文件改名失败：%r' % (e,)})
        return new, bins_path
    return new, new_bins


def parse_kv(arg):
    """`'start=200,stop=800'` → `{'start': '200', 'stop': '800'}`。

    空段、以及不含 `=` 的段直接跳过（老代码各处就是这个口径），
    所以 `tscan:wl=cur,n=60,,x` 这类手抖输入不会炸。
    """
    d = {}
    for kv in (arg or '').split(','):
        kv = kv.strip()
        if kv and '=' in kv:
            k, v = kv.split('=', 1)
            d[k.strip()] = v.strip()
    return d


def parse_kv_strict(arg, allowed=None, list_key=None):
    """严格解析 `k=v,k=v` → (dict, errors)（rc45 P1-02）。

    与 parse_kv 的宽容口径不同：
      · 空段 / 不含 `=` 的段 → 报错（不再静默跳过）；
      · 空键 / 重复键 → 报错（后一个覆盖前一个会让人以为用了自己写的值）；
      · 给了 allowed 时未知键 → 报错（拼错的参数不会被静默忽略）。
    `list_key` 的值允许逗号续写（与 parse_kv_listy 同口径，如 segs=…）。
    """
    segs = [s.strip() for s in (arg or '').split(',')]
    errors = []
    if list_key:
        pre = list_key + '='
        merged = []
        i = 0
        while i < len(segs):
            s = segs[i]
            if s.startswith(pre):
                parts = [s]
                j = i + 1
                while j < len(segs) and segs[j] and '=' not in segs[j]:
                    parts.append(segs[j])      # 裸段 = list_key 的续体
                    j += 1
                merged.append(';'.join(parts))
                i = j
                continue
            merged.append(s)
            i += 1
        segs = merged
    d = {}
    for kv in segs:
        if not kv:
            errors.append(u'空参数段')
            continue
        if '=' not in kv:
            errors.append(u'参数段缺少 =：%r' % kv)
            continue
        k, v = kv.split('=', 1)
        k = k.strip()
        if not k:
            errors.append(u'参数名为空：%r' % kv)
            continue
        if k in d:
            errors.append(u'参数重复：%s' % k)
            continue
        d[k] = v.strip()
    if allowed is not None:
        for k in d:
            if k not in allowed:
                errors.append(u'未知参数：%s' % k)
    return d, errors


def parse_kv_listy(arg, list_key='lines'):
    """parse_kv 的宽容版：`list_key` 的值允许用逗号列多项。

    为什么需要它（★ 2026-10-23 真机踩坑）
    -----------------------------------
    `hgcheck:lines=253.652,313.155,...,span=0.8` 走 parse_kv 会被按逗号
    切成 `lines=253.652` + 一串**不含 `=` 的裸段**，而那些裸段正是被
    parse_kv 丢掉的东西 ⇒ 命令明明写了 8 条线，实际只扫 1 条，而且
    **一声不响**（日志里 cmd_end 回显的是完整原始串，更容易误判成扫过了）。

    本函数把 `list_key=` 后面连续的裸段重新并回它的值里，两种写法都对：
        lines=253.652,546.074,span=0.8      → lines='253.652,546.074'
        lines=253.652;546.074,span=0.8      → lines='253.652;546.074'
    其余键的口径与 parse_kv 完全一致。
    """
    segs = [s.strip() for s in (arg or '').split(',')]
    pre = list_key + '='
    merged = []
    i = 0
    while i < len(segs):
        s = segs[i]
        if s.startswith(pre):
            parts = [s]
            j = i + 1
            while j < len(segs) and segs[j] and '=' not in segs[j]:
                parts.append(segs[j])          # 裸段 = lines 的续体，收回
                j += 1
            # ★ 用分号拼回去：parse_kv 只按逗号拆，用逗号拼会被二次拆散，
            #   等于没修（2026-10-23 第一版就犯了这个错，回放时才发现）。
            merged.append(';'.join(parts))
            i = j
            continue
        merged.append(s)
        i += 1
    return parse_kv(','.join(merged))


def describe_commands():
    """可枚举的命令清单 —— GUI / 文档 / 自测都从这里取，别再各抄一份。"""
    return [(n, f) for (n, f, _fn, _meta) in COMMANDS]


# ----------------------------- 连接与检查 -----------------------------
@command('connect', exclusive=True)
def _c_connect(w, arg):
    w.do_connect()


@command('instr:on', exclusive=True)
def _c_instr_on(w, arg):
    """仪器连接开关 ON（与 `connect` 等价；界面开关用这个入口）。"""
    w.do_connect()


@command('connect:sr430', exclusive=True)
def _c_connect_sr430(w, arg):
    """只重连 SR430（不动已连好的单色仪）。"""
    w.do_connect(('sr430',))


@command('connect:mono', exclusive=True)
def _c_connect_mono(w, arg):
    """只重连单色仪（不动已连好的 SR430）。"""
    w.do_connect(('mono',))


@command('disconnect', exclusive=True)
def _c_disconnect(w, arg):
    """仪器连接开关 OFF：释放 GPIB/单色仪句柄，**不改高压**、不停 daemon。"""
    w.do_disconnect()


@command('instr:off', exclusive=True)
def _c_instr_off(w, arg):
    w.do_disconnect()


@command('check', exclusive=True)
def _c_check(w, arg):
    w.do_check()


@command('chain', exclusive=True)
def _c_chain(w, arg):
    """触发/计数链路自检（只读 + 一次采集，不动单色仪）。"""
    w.do_chain_check()


@command('aux1test', 'prefix', exclusive=True)
def _c_aux1test(w, arg):
    """AUX1 电平测试（±5 V 慢方波，供万用表量；测完回 0 V）。

    支持 `aux1test` 或 `aux1test:<秒数>`（默认 40 秒）。
    """
    secs = 40.0
    if arg:
        try:
            secs = float(arg)
        except ValueError:
            secs = 40.0
    w.do_aux1_test(secs)


# ------------------------------- 参数下发 ------------------------------
@command('setup', exclusive=True)
def _c_setup(w, arg):
    w.do_setup('all')


@command('setup:sr430', exclusive=True)
def _c_setup_sr430(w, arg):
    """只写 SR430，不碰单色仪（避免独立配置 SR430 时驱动狭缝/摆镜电机）。"""
    w.do_setup('sr430')


@command('setup:mono', exclusive=True)
def _c_setup_mono(w, arg):
    w.do_setup('mono')


@command('mono:state', poll=True)
def _c_mono_state(w, arg):
    w.do_mono_state()


@command('wl:state', poll=True)
def _c_wl_state(w, arg):
    w.do_wl_state()


@command('status', poll=True)
def _c_status(w, arg):
    w.send_status()


@command('auxstat')
def _c_auxstat(w, arg):
    """AUX 只读诊断（AUX1/AUX2 实测 + 当前模式；不写寄存器）。"""
    w.do_aux_stat()


# ------------------------------- 读数 ----------------------------------
@command('once', exclusive=True)
def _c_once(w, arg):
    res = w.read_once()
    if res:
        emit({'t': 'log', 'msg': '单次计数率：%.0f cps（总计数 %d cnts，单 bin 峰值 %d @bin#%d）'
                                 % (res[0], res[1], w.last_peak_bin, w.last_peak_idx)})
        emit({'t': 'sample', 'elapsed': 0.0, 'cps': res[0], 'total': res[1],
              'peak_bin': w.last_peak_bin, 'peak_bin_idx': w.last_peak_idx,
              'bwth': w.bwth})              # ★ 界面据此算真实采集窗（不是恒 16 档）
    else:
        emit({'t': 'issue', 'msg': '读数失败'})


@command('mon:start', exclusive=True, dedupe=True)
def _c_mon_start(w, arg):
    w.mon_start()


@command('mon:stop', exclusive=True)
def _c_mon_stop(w, arg):
    w.mon_stop()


# ------------------------------- 鉴别器阈值扫描 -------------------------------
@command('discscan', 'prefix', exclusive=True, dedupe=True)
def _c_discscan(w, arg):
    """鉴别器阈值扫描：`discscan:start=-0.002,stop=-0.050,step=0.002,nrec=3
    [,hv_manual=-1000][,retry=2][,retry_gap=0.2]`

    逐点改 DCLV、采计数，结束后恢复原 DCLV；结果写 discscan_*.csv。
    """
    p = parse_kv(arg)
    try:
        _start = float(p.get('start', -0.002))
        _stop = float(p.get('stop', -0.050))
        _step = float(p.get('step', 0.002))
        _nrec = int(float(p.get('nrec', 3)))
        _hvm = float(p['hv_manual']) if p.get('hv_manual') not in (None, '') else None
        # ↑ None = 本次没给；给了 0 就是 0（≠ 没给）
        _retry = (int(float(p['retry']))
                  if p.get('retry') not in (None, '') else None)
        _rgap = (float(p['retry_gap'])
                 if p.get('retry_gap') not in (None, '') else None)
    except (TypeError, ValueError):
        emit({'t': 'issue', 'msg': 'discscan 参数格式不对'})
        return
    w.do_discscan(_start, _stop, _step, _nrec, _hvm,
                  retry=_retry, retry_gap=_rgap)


# ------------------------------- 基线 ----------------------------------
@command('darkbase', 'prefix', exclusive=True, dedupe=True)
def _c_darkbase(w, arg):
    """定波长暗本底基线：`darkbase` / `darkbase:<点数>`（默认 30 点）。

    ★ 2026-10-10：支持 `darkbase:n=30,hv_manual=-1000` —— Local 手动增压时
      登记本次实际高压（会写进基线条件，供后续扫描核对可不可比）。
    """
    n = 30
    _hvm = None
    _arg = (arg or '').strip()
    if _arg:
        if '=' in _arg:
            _p = parse_kv(_arg)
            try:
                n = int(float(_p.get('n', 30)))
            except (TypeError, ValueError):
                n = 30
            try:
                _hvm = (float(_p['hv_manual'])
                        if _p.get('hv_manual') not in (None, '') else None)
            except (TypeError, ValueError):
                _hvm = None
        else:
            try:
                n = int(_arg)
            except ValueError:
                # ★ 2026-12-01：参数不是数字时**默默按默认 30 点执行**，
                #   用户敲错了却毫无反馈。命令行入口要能自己说话。
                emit({'t': 'log',
                      'msg': u'暗本底点数参数无法解析（%r）→ 按默认 %d 点执行'
                             % (_arg, n)})
    w.do_darkbase(n, hv_manual=_hvm)


@command('darkscan', 'prefix', exclusive=True, dedupe=True)
def _c_darkscan(w, arg):
    """逐波长暗本底基线（fun 2026-10-07）。

        darkscan:start=400,stop=700,step=5,nrec=1,bwth=14[,tag=hv0_shut25]
                 [,hv_manual=-1000][,retry=2][,retry_gap=0.2]

    与 darkbase（定波长、一个数）的区别：这条扫整段，每个波长一个暗值。

    ★ 正式基线固定写 `暗本底扫描基线.csv`，**会被下一次 darkscan 覆盖**（有意为之）；
      要留证就传 `tag=`，会在 `现场验证_SR430快照/` 另存一份带时间戳的副本。
      tag 只保留字母/数字/中文与 `_-`；最长 24 字符（它进归档副本文件名与
      文件内 `# tag=` 行——★ 2026-10-22 起**不再**进正式数据文件名，见方案第五章）。
    ★ 2026-10-10：`hv_manual=` 登记本次实际高压（Local 手动增压用；写进基线条件）。
    """
    pd_ = parse_kv(arg)
    try:
        _s, _e = float(pd_.get('start', 400)), float(pd_.get('stop', 700))
        _st, _nr = float(pd_.get('step', 5)), int(float(pd_.get('nrec', 1)))
        _bw = int(float(pd_.get('bwth', -1)))
        _hvm = (float(pd_['hv_manual'])
                if pd_.get('hv_manual') not in (None, '') else None)
        _retry = (int(float(pd_['retry']))
                  if pd_.get('retry') not in (None, '') else None)
        _rgap = (float(pd_['retry_gap'])
                 if pd_.get('retry_gap') not in (None, '') else None)
    except (TypeError, ValueError):
        emit({'t': 'issue', 'msg': 'darkscan 参数格式错：%s' % ('darkscan:' + arg)})
        return
    _tag = ''.join(ch for ch in str(pd_.get('tag', '') or '')
                   if ch.isalnum() or ch in '_-')[:24]
    w.do_darkscan(_s, _e, _st, max(1, _nr), _bw, _tag, _hvm,
                  retry=_retry, retry_gap=_rgap)


# ------------------------------- 标定 ----------------------------------
@command('wlcal', 'prefix', exclusive=True, dedupe=True)
def _c_wlcal(w, arg):
    """Hg 253.65 nm 波长标定。

        wlcal                  → 默认 253.65 / ±2 nm / 0.1 nm
        wlcal:253.65,2.0,0.1   → 中心, 半宽, 步长（**位置参数**，不是 k=v）
        wlcal:253.65,2.0,0.1,hv_manual=-1000
                               → 附带 Local 手动增压的本次面板实际高压登记
                                 （Remote 模式该值被忽略，以 AUX2 实测为准）
    """
    center, span, step = 253.65, 2.0, 0.1
    hv_manual = None                       # None = 本次没给（≠ 给了 0）
    if arg:
        try:
            # 位置参数与 k=v 混写：hv_manual 走 kv，其余按位置。
            # ★ 2026-10-19：原来直接 float() 整个逗号列表 —— 带上 hv_manual=-1000
            #   会解析失败并**静默退回默认值**（参数丢了还不报错）。
            pos, hv_s = [], ''
            for seg in arg.split(','):
                if '=' in seg:
                    k, v = seg.split('=', 1)
                    if k.strip() == 'hv_manual':
                        hv_s = v.strip()
                else:
                    pos.append(seg)
            if hv_s:
                hv_manual = float(hv_s)
            ps = [float(x) for x in pos]
            center = ps[0]
            if len(ps) > 1:
                span = ps[1]
            if len(ps) > 2:
                step = ps[2]
        except (ValueError, IndexError):
            pass
    w.do_wlcal(center, span, step, hv_manual=hv_manual)


@command('hgcheck', 'prefix', exclusive=True, dedupe=True)
def _c_hgcheck(w, arg):
    """汞灯特征峰快检（★ 2026-10-23）：扫几条 Hg 标准线，逐条出
    峰位 / 宽度 / 强度 / 信噪比，直接回答"光路正不正常"。

        hgcheck                                    → 默认 4 线 / ±0.8 nm / 0.05 nm
        hgcheck:lines=253.652,546.074,span=0.6
        hgcheck:lines=253.652;546.074,span=1.0,step=0.1,nrec=1,bwth=14,hv_manual=-1005

    全部走 k=v（与 wlcal 的位置参数不同 —— 这里参数多，位置参数容易记错顺序）。
    lines 省略时用默认组（见 Worker.HGCHECK_DEFAULTS）。
    ★ lines 用逗号或分号列多项都认（GUI 发分号；逗号写法由 parse_kv_listy
      兜住，不会再静默丢线，见那个函数的说明）。
    """
    pd_ = parse_kv_listy(arg, 'lines')
    c = {}
    for k, v in (pd_ or {}).items():
        if k in ('lines',):
            c[k] = str(v)
            continue
        try:
            c[k] = float(v)
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': u'hgcheck 参数 %s=%r 无法识别，已忽略'
                                       % (k, v)})
    for k in ('span', 'step', 'nrec', 'bwth', 'hv_manual'):
        if k in c:
            if k in ('nrec', 'bwth'):
                c[k] = int(c[k])
            else:
                c[k] = float(c[k])
    w.do_hgcheck(c)


# ---------------------------- L4 验收测试 ------------------------------
@command('accept', 'prefix', exclusive=True)
def _c_accept(w, arg):
    """L4 验收测试（★ 2026-10-24）：开工前核对"这套设置能不能达到这次的目的"。

        accept:lo=600,hi=700,step=0.1,nrec=1,bwth=-1,bg=scan,gr_switch=575
        accept:lo=600,hi=700,step=2,last_cps=80000,fwhm_ref=0.34

    全部走 k=v（参数多，位置参数容易记错顺序）：
      lo/hi/step   本次打算扫的范围与步长（界面当前输入框的值）
      nrec/bwth    只进报告，不单独判
      bg           本次打算用哪类暗本底：scan / fixed / none
      gr_switch    「按波长自动换光栅」分界（0 = 不自动换）
      last_cps     界面最近一次读数（判饱和/太弱）；不给 = 该项未判定
      fwhm_ref     典型线宽（上次系统测试实测中值）；不给 = 按标称 0.35 nm

    只读、不动仪器；有任务在跑时拒绝（它要读 BWTH?/光栅）。
    """
    pd_ = parse_kv(arg)
    c = {}
    for k, v in (pd_ or {}).items():
        if k in ('bg',):
            c[k] = str(v)
            continue
        try:
            c[k] = float(v)
        except (TypeError, ValueError):
            emit({'t': 'issue', 'msg': u'accept 参数 %s=%r 无法识别，已忽略'
                                       % (k, v)})
    for k in ('nrec', 'bwth'):
        if k in c:
            c[k] = int(c[k])
    w.do_accept(c)


# ------------------------------- 扫描 ----------------------------------
@command('tscan', 'prefix', exclusive=True, dedupe=True)
def _c_tscan(w, arg):
    """单波长时间扫描（稳定性 / 漂移）。语法：

        tscan:wl=cur,n=60,dur=0,interval=0,nrec=1,bwth=14,bg_sub=0,tag=drift
              [,retry=2][,retry_gap=0.2][,trig_hz=0]

    `wl=cur` → 波长不动；`n` 与 `dur` 先到先停（至少给一个正数）。

    ★ rc45（P1-02）：参数严格校验 —— 显式给出的非法/未知/重复参数一律拒绝
      启动，不再回退默认值继续跑（未填写 = 用默认值）。
    """
    _a = (arg or '').strip()
    if not _a:
        w.do_tscan({})
        return
    p, errs = parse_kv_strict(_a, allowed=set(Worker.TSCAN_DEFAULTS))
    if errs:
        emit({'t': 'issue', 'code': 'tscan_params_invalid', 'severity': 'err',
              'msg': u'时间扫描参数被拒绝（不启动）：%s' % u'；'.join(errs)})
        business_summary(False, 'tscan_params_invalid', data_valid=False)
        return
    w.do_tscan(p)


@command('scan', 'prefix', exclusive=True, dedupe=True)
def _c_scan(w, arg):
    """波长扫描。语法：

        scan:start=200,stop=800,step=2,nrec=1,grating=0,gr_switch=0,bg_sub=1,save_bins=0
             [,tag=coarse][,resume_from=<绝对路径>][,trig_hz=0]
        scan:segs=400:420:0.1:1;540:550:0.05:3,nrec=1,gr_switch=575,bg_sub=scan

    分段扫描（★ 2026-11-07 fun：一次采集精扫多个峰）：
      · `segs=起始:终止:步长[:nrec];…`，段间用 `;`（也接受逗号，解析时自动并回）。
      · 给了 segs 就以它为准，start/stop/step 不再参与栅格计算。
      · 段固定按起始波长**升序**执行；段间**不允许重叠**；段间空隙是未测量区间
        （落盘段头与出图都不得跨段连线）。
      · 每段可带独立 nrec（弱峰多累加），不带的用全局 nrec；BWTH 仍全局一次设定。
      · 与 `reverse=1` 互斥（分段固定升序）。

    光栅（两种模式，二选一）：
      · `grating=0`  沿用当前光栅（默认）；`grating=1/2` 扫描前切到该片一次。
      · `gr_switch=<nm>` 扫描中**按波长自动换光栅**：λ≤分界用光栅 1、λ>分界用光栅 2，
        跨分界时自动切一次（+56~62 s）并在分界处插入 1 个重叠点
        （同波长两片各测一次，供两段效率归一化拼接）。给了它就以它为准。
        ⚠ 分段扫描时分界若落在段间空隙里，不会插重叠点（没有同波长的另一片可参照），
          日志会明确提示"缺少归一化基准"。

    高压：`hv_manual=<V>` 登记**本次实际高压**（仅当增压方式=Local 手动增压时有意义）——
      那种模式下程序读不到面板上的高压，不登记则数据头只能写 AUX2 残留值（不可信），
      且基线条件核对会拿两个假数相比。Remote 模式下此参数被忽略（以实测为准）。

    纯 `scan` 或 `scan:dry` 走默认 200→800 / 2 nm。

    ★ rc45（P1-02）：参数严格校验 —— 显式给出的非法/未知/重复参数一律拒绝
      启动（不再回退默认值继续跑）；未填写 = 用默认值。
    """
    _a = (arg or '').strip()
    if _a in ('', 'dry'):
        w.do_scan({})
        return
    p, errs = parse_kv_strict(_a, allowed=set(Worker.SCAN_DEFAULTS),
                              list_key='segs')
    if errs:
        emit({'t': 'issue', 'code': 'scan_params_invalid', 'severity': 'err',
              'msg': u'扫描参数被拒绝（不启动）：%s' % u'；'.join(errs)})
        business_summary(False, 'scan_params_invalid', data_valid=False)
        return
    w.do_scan(p)


# ----------------------------- 采集模式 -------------------------------
@command('mode', 'prefix', exclusive=True)
def _c_mode(w, arg):
    """采集模式（接线方式）的**确认与写入** —— 脚本直连时用它代替手改 json。

        mode                    → 查询当前登记并当场校验
        mode:?                  → 同上
        mode:trig=B,hv=local    → 设置（严格校验 → 写盘 → 回读核对）
        mode:trig=A,trig_hz=100 → 同时登记外部触发频率（模式 A 用；0=未登记）
        mode:trig=B,hv=local,hv_manual=-1000
                                → 同时登记面板实际高压（★ 2026-10-20 fun 要求：
                                  切到 Local 就把高压一起记上，省得每次任务再问）

    ★ 为什么必须先做这一步：模式决定"这份数据能怎么用"。
        · 触发 B = AUX1 内部自触发，t=0 由程序制造 ⇒ 不能据此下寿命结论；
          触发 A = 外部 TTL 边沿，才有物理零点（已真机验证：正脉冲/1 Hz/nrec≤10）。
        · 增压 remote = 程序经 AUX2 控压并可读回；增压 local = 面板电位器手动，
          程序读不到也设不动 ⇒ 必须登记实际高压（hv_manual=）。
      模式没确认就开跑，判据会在错误的口径上静默工作 —— 这是最难查的一类错。
    """
    _a = (arg or '').strip()
    if not _a or _a in ('?', 'query'):
        t, h, bad = sp_optics.acq_mode_strict()
        _hzq = sp_optics.get_trig_hz()
        emit({'t': 'log', 'msg': u'当前采集模式：触发=%s｜增压=%s｜外部触发频率=%s'
                                 % (t, h, sp_optics.trig_hz_text())})
        if t == 'A' and _hzq <= 0:
            emit({'t': 'issue',
                  'msg': u'★ 模式 A 尚未登记外部触发频率 → 无法判断是否超过 '
                         u'SR430 的 Tbusy 上限；可现在登记：mode:trig_hz=100'})
        if h == 'local':
            _v = sp_optics.get_hv_manual()
            if _v is None:
                emit({'t': 'issue',
                      'msg': u'★ Local 尚未登记实际高压 → 任务启动时会再问；'
                             u'也可现在登记：mode:hv_manual=-1000'})
            elif not _v:
                emit({'t': 'log',
                      'msg': u'Local 已登记实际高压 0 V（未加高压）'
                             u' —— 写进数据头并参与基线核对'})
            else:
                emit({'t': 'log',
                      'msg': u'Local 已登记实际高压 %.0f V —— 写进数据头并参与基线核对'
                             % _v})
        for m in bad:
            emit({'t': 'issue', 'msg': u'★ %s\n'
                                       u'   请重设，例如 mode:trig=%s,hv=%s'
                                       % (m, sp_optics.TRIG_DEFAULT, sp_optics.HV_DEFAULT)})
        emit({'t': 'log', 'msg': u'合法取值：trig ∈ {%s}；hv ∈ {%s}'
                                 % (' / '.join(k for k, _l in sp_optics.TRIG_MODES),
                                    ' / '.join(k for k, _l in sp_optics.HV_MODES))})
        # ★ rc45（P1-01/真机续验）：查询也要给业务结论（有配置问题 → False）
        business_summary(not bad, 'mode_query' if not bad else 'mode_query_unconfirmed',
                         data_valid=None,
                         artifacts={'trig': t, 'hv': h, 'issues': list(bad)})
        return
    p = parse_kv(_a)
    _known = ('trig', 'hv', 'hv_manual', 'trig_hz')
    _bad_key = [k for k in p if k not in _known]
    if _bad_key or not p:
        emit({'t': 'issue', 'msg': u'mode 参数写法不对：%r\n'
                                   u'   正确写法 mode:trig=B,hv=local 或 '
                                   u'mode:hv_manual=-1000 或 mode:trig_hz=100'
                                   u'（只认 trig / hv / hv_manual / trig_hz）'
                                   % (_a,)})
        business_summary(False, 'mode_invalid_params', data_valid=False)
        return
    _okv, _v, _msgs_v = sp_optics.set_hv_manual(p['hv_manual']) \
        if 'hv_manual' in p else (True, None, [])
    for m in _msgs_v:
        emit({'t': 'issue', 'msg': u'★ %s' % m})
    if not _okv:
        business_summary(False, 'optics_set_hv_manual_failed')
        return
    if 'trig_hz' in p:
        _okh, _vh, _msgs_h = sp_optics.set_trig_hz(p['trig_hz'])
        for m in _msgs_h:
            emit({'t': 'log' if _okh else 'issue', 'msg': u'★ %s' % m})
        if not _okh:
            business_summary(False, 'optics_set_trig_hz_failed')
            return
    ok, t, h, msgs = sp_optics.set_mode(p.get('trig'), p.get('hv'))
    for m in msgs:
        emit({'t': 'log' if m.startswith(u'增压方式 = Local') else 'issue',
              'msg': u'★ %s' % m})
    if ok:
        _extra = ''
        if h == 'local':
            _hv = sp_optics.get_hv_manual()
            if _hv is None:
                _hvtxt = u'未登记'
            elif not _hv:
                _hvtxt = u'0 V（未加高压）'
            else:
                _hvtxt = u'%.0f V' % _hv
            _extra = u'｜实际高压=%s' % _hvtxt
        emit({'t': 'log', 'msg': u'采集模式已确认并写入：触发=%s｜增压=%s｜'
                                 u'外部触发频率=%s%s（已回读核对一致）'
                                 % (t, h, sp_optics.trig_hz_text(), _extra)})
        log_to_file(u'采集模式 → 触发=%s 增压=%s 外部触发频率=%s%s'
                    % (t, h, sp_optics.trig_hz_text(), _extra))
        business_summary(True, 'mode_set', data_valid=None,
                         artifacts={'trig': t, 'hv': h})
    else:
        emit({'t': 'issue', 'msg': u'采集模式未写入 → 采集任务会被模式闸门拦下'})
        # ★ rc45：非法/未写入是明确的业务失败（不再落到"未判定"）
        business_summary(False, 'mode_not_written', data_valid=False)


# ----------------------------- 高压与光路 -------------------------------
@command('hv', 'prefix', exclusive=True)
def _c_hv(w, arg):
    """设 PMT 高压：`hv:-1000`。

    ⚠️ 必须带参数 —— 老实现只认 `hv:` 这个前缀，裸 `hv` 会被当未知命令。
    ⚠️ 增压方式 = Local 时会被拒绝（AUX2 不控压，写了只是假数）。
    """
    if not arg:
        emit({'t': 'log', 'msg': '未知命令 hv（少了参数，应写成 hv:-1000）'})
        business_summary(False, 'hv_missing_value', data_valid=False)
        return
    _ramp = 0.0
    _head = arg
    if ',' in arg:
        _head = arg.split(',', 1)[0]
        _p = parse_kv(arg)
        try:
            _ramp = float(_p.get('ramp', 0) or 0)
        except (TypeError, ValueError):
            _ramp = 0.0
    try:
        _v = float(_head)
    except (TypeError, ValueError):
        # ★ 2026-10-20：原来这里裸 float(arg) —— `hv:abc` 会一路抛到 dispatch，
        #   报的是"命令异常"，看不出是自己打错了参数。
        emit({'t': 'issue', 'msg': u'高压设定 %r 不是合法数值（应写成 hv:-1000）' % (arg,)})
        business_summary(False, 'hv_invalid_value', data_valid=False)
        return
    w.do_hv(_v, _ramp)


@command('optics', 'prefix', exclusive=True)
def _c_optics(w, arg):
    """光学条件下发：`optics:wl=500,slit=10,grating=1,filter=1,flipper=1`。"""
    w.do_optics(parse_kv(arg))


@command('aux2', 'prefix', exclusive=True)
def _c_aux2(w, arg):
    """直接写 AUX2 寄存器（调试用）：`aux2:7.24`。"""
    w.do_aux2(arg)


# ----------------------------- SR430 直读 ------------------------------
@command('sr430', 'prefix', exclusive=True)
def _c_sr430(w, arg):
    """SR430 参数直读/直写。

        sr430:read              → 面板参数快照
        sr430:set:BWTH=14,...   → 直写（兼容老写法 `sr430:set KEY=VAL`）
    """
    body = (arg or '').strip()
    if body.startswith('read'):
        w.do_sr430_read()
        return
    if body.startswith('display'):
        w.do_sr430_display(parse_kv(body[7:].lstrip(':').strip()))
        return
    if body.startswith('set'):
        w.do_sr430_set(parse_kv(body[3:].lstrip(':').strip()))
        return
    emit({'t': 'log', 'msg': '未知命令 sr430:%s' % body})


# ------------------------------- 其它 ----------------------------------
@command('help', 'prefix')
def _c_help(w, arg):
    """列出全部命令 —— 现场核对"某条命令到底叫什么"时用。"""
    names = ['%s%s' % (n, '…' if f == 'prefix' else '')
             for (n, f) in describe_commands()]
    emit({'t': 'log', 'msg': '可用命令（%d 条）：%s' % (len(names), '  '.join(names))})


@command('quit')
def _c_quit(w, arg):
    emit({'t': 'done', 'cmd': 'quit'})
    return 'quit'


@command('exit')
def _c_exit(w, arg):
    return _c_quit(w, arg)


def dispatch(w, cmd):
    """执行一条命令。返回 'quit' 表示会话应结束。

    被 sp_worker 主循环与常驻服务 spectro_daemon 共用，保证行为一致。
    命令表见本文件上面的 `COMMANDS`；**新增命令用 @command 注册，不要改这里**。
    """
    # 控制类命令在这里只是**兜底**：正常路径应该在投进队列之前就被
    # apply_control 消费掉（见该函数注释）。留着是为了将来任何新的入口
    # 直接调 dispatch 时不会退化成"只打一行日志"。
    if apply_control(w, cmd):
        return None
    raw = (cmd or '').strip()
    name, arg = split_cmd(raw)
    for cname, form, fn, _meta in COMMANDS:
        if (form == 'exact' and raw == cname) or (form == 'prefix' and name == cname):
            return fn(w, arg)
    emit({'t': 'log', 'msg': '未知命令 %s' % cmd})
    # ★ P0-03：未知命令必须明确失败，不能因"没异常、没 summary"被判成功。
    business_summary(False, 'unknown_command', data_valid=False)
    return None

def main():
    import queue as _q
    ok_lock, holder = sp_lock.acquire('worker')
    if not ok_lock:
        emit({'t': 'ready'})
        if holder.get('error'):
            emit({'t': 'issue', 'msg': holder['error'] + ' → 不启动（无法确认是否独占仪器）'})
        else:
            emit({'t': 'issue', 'msg': '已有另一个实例在运行（pid=%s, %s）→ 请只保留一个窗口，'
                                       '关掉多余的再启动' % (holder.get('pid'), holder.get('owner'))})
        emit({'t': 'done', 'cmd': 'lock-busy'})
        sys.exit(3)
    # 启动清理：<根>/日志/ 只保留近 sp_log.KEEP_DAYS 天（以前只增不减）
    _del, _kept = sp_log.prune()
    w = Worker()
    # 注意：本进程 stdout 是 JSON 协议，**不能 print** —— 诊断走 sp_log 写文件
    sp_log.write('worker', 'worker 启动 pid=%d%s'
                 % (os.getpid(),
                    '，清理日志 %d 个（保留 %d 个）' % (_del, _kept) if _del else ''))
    emit({'t': 'ready'})
    cmds = _q.Queue()

    def reader():
        for line in sys.stdin:
            c = line.strip()
            if not c:
                continue
            if c in ('quit', 'exit'):
                w.quit_requested = True
                w.abort_seq += 1
                w.terminate_seq += 1
                w.abort_at = time.time()
            elif apply_control(w, c):
                # 中止 / 暂停 / 终止：已在 apply_control 里就地生效。
                # ★ 与 spectro_daemon 共用同一个实现，避免两处逻辑漂移
                #   （2026-10-07：daemon 侧原来漏了这段 ⇒ GUI 按钮失效）。
                pass
            cmds.put(c)
        # stdin EOF = 界面已关闭：置标志让长任务立刻退出，然后走正常收尾
        w.quit_requested = True
        w.abort_seq += 1
        w.terminate_seq += 1
        w.abort_at = time.time()
        cmds.put(None)

    threading.Thread(target=reader, daemon=True).start()
    while True:
        cmd = cmds.get()
        if cmd is None:
            break
        if cmd in ('cancel', 'pause', 'terminate'):
            # 已在 reader 线程里处理（真正生效动作），这里只跳出派发避免误当未知命令
            continue
        try:
            if dispatch(w, cmd) == 'quit':
                break
        except Exception as e:
            emit({'t': 'issue', 'msg': '命令 %s 异常: %r' % (cmd, e)})

    w.quit()
    sp_lock.release()
    sys.exit(0)


if __name__ == '__main__':
    main()
