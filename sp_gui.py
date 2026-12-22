# -*- coding: utf-8 -*-
r"""光谱仪图形控制台（64 位 Python 运行，UI 层）

★ 重要：本文件必须放在工作区根目录，**不要放回 py32\**。
   py32\ 是 32 位 Python 的安装目录，里面直接放着 32 位的 _socket.pyd 等模块；
   64 位 Python 运行"位于 py32 里的脚本"时会把该目录加入搜索路径，
   从而加载 32 位模块并报错：
     ImportError: DLL load failed while importing _socket: %1 不是有效的 Win32 应用程序

   下面是运行前的防御：把任何位于 py32\ 下的搜索路径全部剔除。
"""
import os as _os
import sys as _sys

_ROOT = _os.path.dirname(_os.path.abspath(__file__))
_PY32 = _os.path.join(_ROOT, 'py32').lower()
_kept = []
for _p in _sys.path:
    try:
        if _p and _os.path.abspath(_p).lower().startswith(_PY32):
            continue                      # 丢弃 32 位 Python 目录及其子目录
    except Exception:
        pass
    _kept.append(_p)
if len(_kept) != len(_sys.path):
    _sys.path[:] = _kept

# 本机 Python 禁用了「cwd / 脚本目录自动进搜索路径」，这里显式补回本文件所在目录，
# 否则下面 import sp_optics（同目录模块）会失败。
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)

import glob
import json
import math
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import uuid
from tkinter import filedialog, messagebox, ttk

# ★★ 2026-10-20（审查第 19 条）：改成**硬导入**。
#   sp_optics 与 sp_gui **同目录、只依赖标准库**，导入失败意味着文件丢了/被改坏 ——
#   那时候界面应当直接起不来并给出栈，而不是降级成 None、然后在每个使用点
#   抄一份兜底常数（1250 V / 9.05 / 138.1）。抄出来的兜底会**架空"单一来源"**：
#   哪天改了 sp_optics 的上限，界面还在按老数字放行，而且是静默的。
import sp_optics              # 人工登记的光学条件（与界面同目录；失败即抛栈）
import sp_proto               # 通道 HOST/PORT/协议版本单源（同目录）
import sp_std                 # ★ 2026-11-19：SR430 档位表 / NBINS / 默认档的唯一来源
import sp_baseline            # ★ 2026-12-10：基线解析/校验唯一实现（与后端、导入校验同源）

try:
    import sp_config          # 配置打包 / 解包（纯逻辑，py32 侧也能自测）
except Exception:
    sp_config = None

# ★ 单实例锁（2026-10-09）：sp_lock.py 在 py32\ 下，而上面刚把所有 py32 路径
#   从 sys.path 里剔掉了（32 位的 _socket.pyd 会把 64 位进程搞崩）⇒ 不能 import。
#   但 sp_lock 只依赖 ctypes / json / os / sys（纯标准库），所以**按文件路径**加载它，
#   既拿到这份逻辑，又不把 py32 加回搜索路径。
try:
    import importlib.util as _ilu
    _lock_spec = _ilu.spec_from_file_location(
        '_sp_lock_gui', _os.path.join(_ROOT, 'py32', 'sp_lock.py'))
    sp_lock = _ilu.module_from_spec(_lock_spec)
    _lock_spec.loader.exec_module(sp_lock)
except Exception:
    sp_lock = None

# ★ 2026-10-22：sp_paths（命名规范 / 防覆盖 unique_path）同样在 py32\ 下，
#   同样只依赖标准库 ⇒ 同样按文件路径加载。GUI 侧用到它的地方：
#   ① 「导出全套」的 mon 分支拼 stem；② unique_path 防撞（三件绝不覆盖
#   已有数据）。命名格式的**唯一实现**在 py32/sp_paths.py，GUI 不抄副本。
try:
    _paths_spec = _ilu.spec_from_file_location(
        '_sp_paths_gui', _os.path.join(_ROOT, 'py32', 'sp_paths.py'))
    sp_paths = _ilu.module_from_spec(_paths_spec)
    _paths_spec.loader.exec_module(sp_paths)
except Exception:
    sp_paths = None

try:
    import sp_log             # 统一日志落盘（<根>/日志/），见该文件头注释
except Exception:
    sp_log = None

# ★ 2026-10-23：sp_peaks（谱线指标与**线名表**的唯一实现）在 py32\ 下。
#   跟 sp_lock / sp_paths 同一个理由按文件路径加载：py32 不能进 sys.path
#   （32 位 _socket.pyd 会把 64 位进程搞崩），但 sp_peaks 纯标准库。
#   GUI 侧要用它把每条参考线的**名称与用途**列出来（fun 要求
#   「为每个选项明确列出对应的谱线条目」），不抄副本 —— 抄了就两处会漂。
try:
    _peaks_spec = _ilu.spec_from_file_location(
        '_sp_peaks_gui', os.path.join(_ROOT, 'py32', 'sp_peaks.py'))
    sp_peaks = _ilu.module_from_spec(_peaks_spec)
    _peaks_spec.loader.exec_module(sp_peaks)
except Exception:
    sp_peaks = None

_HERE = os.path.dirname(os.path.abspath(__file__))
# 本文件在根目录（推荐）；若被放回 py32\ 下也能工作
BASE = os.path.dirname(_HERE) if os.path.basename(_HERE).lower() == 'py32' else _HERE
# ★ 2026-10-20：删掉了 WORKER = .../sp_worker.py —— 全仓库无任何引用
#   （grep 只有定义处），留着只会让人以为 GUI 会直接跑 worker 脚本。
PY32 = os.path.join(BASE, 'py32', 'python.exe')

DAEMON_HOST = sp_proto.HOST
DAEMON_PORT = sp_proto.PORT

# 采集常量（★ 2026-11-19：全部取自 sp_std —— 界面与后端现在**直接 import 同一张表**，
# 不再靠"两处各写一份 + 冒烟测试比对文本"来防漂移）
NBINS = sp_std.NBINS                 # 记录长度（BREC=1 时的 bin 数）
BIN_WIDTH_MS = sp_std.BIN_WIDTH[16] * 1000.0   # BWTH=16 单 bin 宽度（ms）
# ★★ 2026-10-20：`REC_WINDOW` 以前焊死在 BWTH=16 档（1.34218 s），而默认档是 14
#   （0.33554 s）⇒ 界面上"窗口 / 累计活时间"**一律错 4 倍**，还会被抄进实验记录。
#   现在：REC_WINDOW 只作**缺省值**，实际显示用 self.rec_window ——
#   后端在 sample 事件里带 `bwth`，界面按 BWTH_WINDOW[bwth] 换算（见 _handle）。
REC_WINDOW = NBINS * BIN_WIDTH_MS / 1000.0    # 缺省（BWTH=16 档）；不要直接用于显示
# 样式统一从 sp_style.py 取：字号只有 5 档 + 等宽，颜色全部 C_* 常量。
# 规则与验收见 sp_style.py 头部注释；残留检查用 tools/check_gui_style.py。
from sp_style import (  # noqa: E402
    F_CAPTION, F_BODY, F_TITLE, F_READING, F_MONO,
    F_CAPTION_B, F_BODY_B, F_EMPH_B, F_TITLE_B, F_READING_B,
    C_BG, C_CARD, C_LINE, C_TEXT, C_TEXT2, C_MUTED, C_SUB, C_IDLE,
    C_OK, C_WARN, C_ERR, C_BAD, C_BAD_DOWN,
    C_PRIMARY, C_PRIMARY_DOWN, C_ON_PRIMARY, C_ON_PRIMARY_DISABLED,
    C_HOVER, C_DISABLED, C_DANGER_BG, C_HL, C_DATA,
    # ---- 语义样式层（2026-10-08）：按"信息来源"取样式，别自己配字号+颜色 ----
    # 分类与判据见 docs\contract\界面文字与控件风格规范.md
    F_READOUT, F_READOUT_BIG, C_READOUT,
    F_REG, C_REG, F_CONST, C_CONST,
    F_DERIVED, C_DERIVED, F_NOTE, C_NOTE,
    F_PARAM, C_PARAM,
    # ---- 控件字号两档（2026-10-09）：按钮别再用 F_CAPTION / 裸字号 ----
    # 规则与例外见 sp_style.py「控件的字号档」；验收在 gui_smoke_test 第 8 节
    F_BTN_PRIMARY, F_BTN,
    # ---- tooltip（L3 说明层的承载；★ 2026-11-10）----
    C_TIP_BG, C_TIP_FG, C_TIP_LINE, BORDER, RELIEF, PAD_IN,
    sem, sem_font, sem_fg, marked,
)

# ★ 2026-11-30：界面图标（Lucide 字体子集）。**必须在建 Tk 之前 import** ——
#   Tk 的字体族枚举有缓存，晚加载会看不到新字体、私用区字符画成方框。
#   降级策略（SP_ICONS=0 / 文件缺失 / 加载失败）见 sp_icons.py 头部。
import sp_icons  # noqa: E402

# ★ 2026-11-10：界面说明文字的**唯一来源**。新文案先登记到 sp_uitext.TEXT，
#   这里只引用 ID（`_ui_text('hv.section.help')` / `_tip(w, 'hv.section.help')`），
#   不再各写一份字面量。分层/寿命判据见 sp_uitext.py 头部。
import sp_uitext  # noqa: E402
from sp_uitext import text as _ui_text  # noqa: E402  短别名（不用 _t：多处局部量叫 _t）

# ★ 2026-10-21：界面显示口径收敛成"事实快照 → 渲染表"的单向数据流。
#   本文件里的控件**不再各自 configure**，统一由 sp_uistate 的 render_* 决定。
#   详见 sp_uistate.py 头部说明（为什么要收、怎么加新区域）。
import sp_uistate  # noqa: E402

# ---- 日志分级：(级别, 中文名, 颜色, 默认是否显示) ----
# 顺序即日志工具条里的排列顺序。颜色全部取自 sp_style 的 C_* 常量（验收脚本会查残留）。
# 'dev' = 仪器细节报文（field / sr430cfg / status），**默认关闭** ——
#         否则一次「读取配置」就刷十几行，会把真正要看的信息冲走。
LOG_LEVELS = (
    ('info', '常规', C_TEXT, True),
    ('ok', '成功', C_OK, True),
    ('warn', '警告', C_WARN, True),
    ('err', '错误', C_BAD, True),
    ('scan', '扫描', C_DATA, True),
    ('dev', '细节', C_MUTED, False),
)
LOG_MAX_LINES = 3000        # 超过就丢最旧的，防长时间运行后内存/滚动卡顿
# 底部进度只报"短任务名 + n/N"（★ rc54）：后端 what 是英文内部码，
# 且完整 text（当前 nm/cps/扣本底）在状态行或顶栏已有 —— 单行 1280 宽
# 放不下两段长文本，会把状态行挤出屏幕。
PROGRESS_LABELS = {'scan': u'扫描', 'tscan': u'时扫', 'darkbase': u'定基线',
                   'darkscan': u'扫基线', 'wlcal': u'标定', 'hgcheck': u'快检',
                   'discscan': u'阈值扫描'}
LOG_LEVEL_NAMES = tuple(_lv for _lv, _n, _c, _d in LOG_LEVELS)

# ---- 写入 SR430 的输入值白名单（★ 2026-10-24 P0）----
# 协议是**按行**的：值里带换行 = 一条命令变两条，第二条能直接是 terminate/shutdown，
# 绕过所有界面闸门；逗号则会拆出额外的 参数=值，越权写别的参数。
# 这里只做"是不是一个数"的类型检查 —— 数值范围仍由后端 SR430_PARAMS 单一来源判。
NUM_TEXT_RE = re.compile(r'^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$')

# ★ 2026-10-24（P2）：界面侧上限（与后端 MAX_NREC / MAX_SCAN_POINTS 同口径）。
#   后端仍会再判一次（脚本直连也得挡）；界面先拦是为了"不发脏命令"。
MAX_NREC_GUI = 100
MAX_SCAN_POINTS_GUI = 100000
# ★ 2026-11-07：分段扫描段数上限（与后端 MAX_SCAN_SEGS 同一口径；界面先拦一道）
MAX_SCAN_SEGS_GUI = 16
MAX_TSCAN_DUR_GUI = 7 * 86400


def _is_within(path, base):
    """path 是否落在 base 目录内（规范化后比较，防 `..`/拼接越界）。

    ★ 2026-10-24（P1）：`*_done.json` 是普通文本，可能被手改；里面的
      `file` 以前直接拿来读/建目录 ⇒ 可以指向任意位置。所有"从凭证/
      网络事件拿到的路径"在落盘前都要过这一关。
    """
    try:
        p = os.path.normcase(os.path.abspath(str(path)))
        b = os.path.normcase(os.path.abspath(str(base)))
        return os.path.commonpath([p, b]) == b
    except (TypeError, ValueError):
        return False

# ---- 阶段列（★ 2026-10-23 阶段化导航 P1）----
# 结构：(阶段键, 阶段名, 阶段提示, ((页签名, frame 属性名), ...))
#   顺序 = **现场操作顺序**：先把仪器调好 → 选接法 → 测试 → 采集 → 导出。
#   旧的「按用途分三组」把「实验采集」排在「仪器调试」前面，顺序是倒的。
# ⚠ 加阶段/页签时先问"它在现场流程的哪一步"；答不上来说明它该拆或该并。
# ⚠ 测试 / 导出两个阶段在建页后插入（P4 / P5）。在那之前**不摆空阶段** ——
#   导航可以少一行，但不能点进去什么都没有。
# ★ 2026-11-30（UI 减法）：第 3 字段"阶段提示"只在**能补充页签行没说的信息**时才有值。
#   原来 acquire / maintain 两个阶段把子页名照抄了一遍（"波长扫描 / 时间扫描 /
#   光路监测"、"维护 / 说明"）—— 而内容区顶部就是同一组页签按钮，属于
#   同一事实两处显示；左栏只有 110 px 宽，这段照抄还要换行 2~3 行。
#   ⇒ 这两处置空，`_switch_stage` 见到空串就 pack_forget，不留空白档。
STAGES = (
    ('instruments', u'仪器模块', u'检测与配置各台仪器',
     (('连接与高压', 'tab_conn'), ('单色仪与光路', 'tab_opt'),
      ('SR430 配置', 'tab_sr'))),
    ('workmode', u'工作模式', u'触发源 + 高压控制权 = 联合调整仪器配置',
     (('工作模式', 'tab_mode'),)),
    ('health', u'测试', u'单元 / 集成 / 系统 / 验收（只提示，不拦）',
     (('测试', 'tab_health'),)),
    ('acquire', u'采集任务', u'',
     (('波长扫描', 'tab_scan'), ('时间扫描', 'tab_tscan'),
      ('光路监测', 'tab_mon'))),
    ('export', u'导出数据', u'按数据类型导出曲线图 / 数据 / 摘要',
     (('导出', 'tab_export'),)),
    ('maintain', u'维护与说明', u'',
     # ★ 2026-11-10（fun）：维护在前、说明在后 —— 维护是"动手"，说明是"查"；
     #   现场顺序先动手后查资料。说明页仍是「打开说明」的落点，见
     #   `_open_help_for_current()`（按页面名定位，不再写死 index 0）。
     (('维护', 'tab_maint'), ('说明', 'tab_help'))),
)

# ---- 「说明」页文案（只放解释，不放操作入口）----
#   各页控件旁只保留"立即后果"一行；术语、口径、硬件档案、迁移说明集中在这里。
#   ⚠ 不在文案里写仓库路径 / 构建命令 / 具体机型；硬件数值由 _help_hardware_lines()
#     从 sp_optics 生成，换仪器只改配置，不改界面文案。
HELP_SECTIONS = (
    (u'怎么用这一页', (
        u'本页只解释“为什么 / 在哪”，具体操作仍在左侧各阶段页。',
        u'现场顺序：仪器模块 → 工作模式 → 测试 → 采集任务 → 导出数据。',
    )),
    (u'快速开始', (
        u'1. 仪器模块：连接仪器 → 设光学参数 → 读 / 写 SR430。',
        u'2. 工作模式：登记触发方式与增压方式（决定时间轴和高压可不可信）。',
        u'3. 测试：跑前两层（单元 + 集成）；需要时再做系统测试 / 进光预检。',
        u'4. 采集任务：选波长扫描 / 时间扫描 / 光路监测。',
        u'5. 导出数据：选类型后导出全套或单件。',
    )),
    (u'连接与高压', (
        # ★ 2026-11-10：这三条与操作页的 tooltip 是**同一份文案** ⇒ 从
        #   `sp_uitext` 取，别在这里再抄一遍（抄了就会两处不一致）。
        u'仪器连接开关：打开 = 开始连接；' + sp_uitext.help('conn.close.help'),
        u'恢复标准配置：' + sp_uitext.help('conn.setup.help'),
        u'PMT 高压：' + sp_uitext.help('hv.section.help'),
        u'升压速率：' + sp_uitext.help('hv.rate.help'),
        u'暗本底：必须在当前高压与进光条件下测；换高压或换光源后要重测。用不用基线、用哪条，是采集页的参数选择。',
    )),
    (u'工作模式与时间轴', (
        # ★ 2026-11-10：两种触发方式的定义与限制原先只在页面上零散出现，
        #   现由注册表统一提供（tooltip 与说明页同源）。
        sp_uitext.help('mode.trig.help').replace(u'\n', u' '),
        u'Remote / Local：' + sp_uitext.help('mode.hv.help'),
        u'手动登记实际高压：' + sp_uitext.help('hv.local.help'),
        u'登记生效方式：' + sp_uitext.help('mode.commit.help'),
    )),
    (u'测试', (
        u'单元 = 查零件；集成 = 查链路；系统 = 真扫特征峰；验收 = 查这次设置（设备 / 量程 / PMT / 步长 / 强度 / 基线 / 模式 / 标定）。',
        u'「跑前两层」= 单元 + 集成；只出报告，不阻断采集。',
        u'结果统一写右侧日志：异常项自动展开，正常项勾选 dev 后可见；存档用日志工具条的导出。',
        u'系统测试会动狭缝与摆镜（有声响），不碰 SR430。进光预检：同一波长连采 5 次算 CV；光纤没固定 / 手持会超标。',
    )),
    (u'采集参数', (
        u'扫描前建议先在测试阶段做进光预检；测基线在连接与高压页。',
        u'信号弱可加大 nrec（单点更久、噪声更低）。',
        u'分段模式：按波长升序执行，段间不重叠，空隙不连线；最多 16 段，nrec 留空 = 用全局值。',
        # ★ 2026-11-30：与扫描页「分界 nm」输入框的 tooltip **同源**（不再各存一份）
        sp_uitext.help('scan.grcross.help')
        + u'两段效率口径不同，分界处可能有台阶。',
        u'时间扫描：内部触发只用于秒级以上慢过程，不能测寿命。',
        # ★ 2026-11-30：备注为什么必须填 —— 与输入框 tooltip 同源（防漏填）
        sp_uitext.help('scan.fname.help'),
    )),
    (u'数据与导出', (
        # ★ 2026-11-10：与「导出全套」按钮的 tooltip 同源（不再各存一份）
        sp_uitext.help('export.fullset.help'),
        u'CSV 同时包含 cps（原始）与 cps_bg_sub（扣暗本底后）两列；曲线使用扣本底后的值。',
        u'光路监测要先在采集任务里跑一段；没有主文件时，三件跟后端回报的记录同 stem。',
        u'自动导出只在波长扫描正常完成时生效；中止 / 终止不导。',
    )),
    (u'术语', (
        u'nrec：每点累加条数；越大越慢、噪声越低。',
        u'BWTH：采集窗档位；决定单点窗口宽度。',
        u'DCLV：SR430 鉴别器阈值。',
        u'摆镜：1 = 侧出到 PMT；0 = 直通，光到不了 PMT。',
        u'出口缝：手动件，程序读不到，只能登记旋钮刻度；刻度无固定换算，不要当缝宽 µm 用。',
        # ★ 2026-11-30：AUX1/AUX2 的用途与"为什么 AUX1 不能手改"（与控件 tooltip 同源）
        sp_uitext.help('sr430.aux1.help'),
        u'AUX2：PMT 高压控制口；Remote 下由程序写并回读，Local 下由面板电位器控。',
    )),
    (u'维护与迁移', (
        u'换机器 / 重装系统前先导出配置（光学条件 + 两份暗本底基线），否则基线要重测。',
        u'停服务前先关闭仪器连接并确认高压。',
        u'导入配置只覆盖三个配置文件（光学条件 / 定波长基线 / 逐波长基线），不碰数据与日志。',
        u'日志按天分文件，自动保留 180 天；程序启动会自动清一次，维护页也有手动清理入口。',
        u'本机硬件档案见下方；换仪器时改配置模块，不要在界面文案里改数值。',
    )),
)

# ---- 工程备注：默认隐藏（说明页勾选「显示工程备注」才展开）----
#   构建/调试期的坑不再出现在操作页，但维护时还要找得到。
DEV_SECTIONS = (
    (u'工程备注（默认隐藏）', (
        u'源码 / 发布包核对：py32\\python.exe tools\\check_dist_drift.py（不是日常操作）。',
        u'换机器 / 更新版本的完整顺序见 docs/contract/版本更新与回滚流程.md。',
        u'切光栅实测 56~62 s；等待上限 ≥120 s。',
        u'日志清理判据是文件名里的日期；程序每次启动会自动清一次。',
        u'PMT(R928) 在 >900 nm 响应很弱，只剩很小一部分。',
    )),
)
# 阶段列固定宽：pack_propagate(False) 钉死，内部标签不能把它撑宽 ——
# 1366 屏只有 1256 px 可用，列宽每多 10 px 都是从曲线/参数行里抢的。
STAGE_RAIL_W = 160
# 竖向滚动条占的宽度：内容区 636 px 里再扣它（只在页面需要滚动时出现）
SCROLLBAR_RESERVE = 18
# ---- 模块内布局节奏（★ 2026-10-23 统一）----
#   所有页共用这几个数：框架间距 / 框架内留白 / 行距 / 常规按钮宽。
#   以前各页写 (4,0)/(0,6)/(2,6)、按钮 width=14/16/不写混着用 ⇒ 页面之间"看着不一样"。
SEC_GAP = 6         # 两个框架之间
SEC_PAD_X = 8       # 框架内左右留白
SEC_PAD_Y = 6       # 框架内上下留白
ROW_GAP = 4         # 框架内两行之间
BTN_W = 14          # 常规动作按钮宽（字符）
PBAR_W = 120        # 底部进度条宽
PBAR_H = 8          # 底部进度条高（细条：只表示进度，不抢视线）


def _label_units(s):
    """按钮宽度估算：CJK/全角按 2 个西文单位算（Tk 的 width 是平均字宽）。"""
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in (s or ''))

# ---- 窗口与分栏尺寸（R2 左右分栏）----
# 工控机是 1366×768 ⇒ 窗口取 1280×678；开发机更高时最高 880。
# ★ 这几个数同时被 tools/gui_smoke_test.py 用来做"窄屏下会不会被切掉"的宽度检查，
#   所以集中放这里，改布局就改这里，别在测试里另写一份。
WIN_MAX_W = 1280
WIN_MAX_H = 880
PAD_X = 12                  # 主窗口左右外边距
PANE_PAD = 8                # 分栏内部左右外边距
LEFT_PANE_W = 812           # 左栏（模块标签页）
RIGHT_PANE_W = 436          # 右栏（日志），可用 drag 调
CURVE_MIN_H = 150           # 曲线画布**最小**高；实际高度 = 窗口剩余空间（工控机上约 340 px）
#   ★ rc47：波长扫描改为"参数区定高、曲线吃掉余量" —— 参数区高度限制在下面这个范围，
#     曲线因此能拿到窗口的剩余空间（工控机 678 下画布约 220 px，原来只有 150）。
SCAN_PARAMS_MIN_H = 80      # 参数区最少给 80 px（窗口很矮时仍保留 2~3 行可滚）
SCAN_PARAMS_MAX_H = 160     # 参数区最多占 160 px；再多的空间全部留给曲线
                            # ⚠️ 它同时是"固定部分的垂直余量"来源：调到 200 会让 678 窗口只剩
                            #    16 px 余量（R4 加了光栅行之后），180 换回约 36 px 安全垫。
WL_POLL_MS = 2500           # 顶栏「当前 nm」轮询间隔（★ 2026-10-24 T6）
                            # Shamrock SDK 是查询式（只有 Get、没有回调），外部改了波长
                            # （控制台 / LabVIEW / 别的脚本）界面只能问才知道 —— 这就是
                            # "实时"的物理上限。再快没有意义：单色仪波长不会每毫秒变，
                            # 而 USB 查询太频会拖累采集热路径。

# ---- 步长档位（nm）----
# ★ 2026-09-27 简化：扫描只要「范围 + 步长」两个输入，不再列粗扫/精扫的类别预设，
#   也不要求填"扫速"（速度是步长与采集参数算出来的结果，作为派生信息显示即可）。
#   步长给固定档位，避免填出不合理的步长。
#   ⚠️ 档位上限 = 要分辨的最窄谱线宽度：粗扫用 5~10，精扫回到 0.1~0.5，否则漏峰/峰形失真。
# ★ 2026-10-13（fun 要求）：加入 0.01 nm 档。
#   能不能加：后端对步长只校验 >0（浮点），SDK 的 ShamrockSetWavelength 接受任意
#   正浮点 ⇒ 命令层无障碍；真正的约束在物理与时间：
#     · 0.01 nm 远细于**波长标定精度**（Hg-Ar 标定按 0.1 nm 步长做）与机械重复精度，
#       它给出的是"更密的栅格"，不是"更高的分辨率" —— 只该用于极窄谱线的加密采样；
#     · 每点耗时与步长几乎无关（≈2.5 s），所以 100 nm 扫下来约 7 小时。
#   面板说明行会把这两条代价直接写出来（见 _scan_step_note）。
SCAN_STEPS = ('10', '5', '2', '1', '0.5', '0.2', '0.1', '0.01')

# ★ 耗时估算用：SR430 各档 bin 宽（秒），索引 = BWTH(0~19)，窗口 = 1024 × bin 宽。
#   ★ 2026-11-19：改成**直接引用 sp_std**（与后端同一份），不再在界面抄一份元组。
#   以前注释说"两侧解释器不同没法 import"——那是误解：sp_std 只依赖标准库，
#   64 位界面 import 它没有任何问题（sp_optics/sp_proto 早就是这么做的）。
BWTH_BIN_S = sp_std.BIN_WIDTH_LIST
BWTH_WINDOW = sp_std.BWTH_WINDOW
DEFAULT_BWTH = sp_std.DEFAULT_BWTH
# 每点固定成本（秒）：机械定位 + 稳定 + 命令往返 + 二进制读数。
# ★ 由实测反推：nrec=1 / BWTH=14 实测 2.48 s/点，窗口 0.3355 s，
#   固定 = 2.48 − (0.3355 + 0.5) = 1.6445 ⇒ 取 1.64。
# ★★ 2026-10-20：后端 settle 改成按位移量缩放（小步进 0.25 s，原恒 0.9 s），
#   门控 0.15→0.03、收尾 0.10→0.02 ⇒ 固定成本随之下降。
#   真机实测（21 点 / BWTH=14 / nrec=1）：5 nm 步长 **1.66 s/点**（旧 2.43）、
#   0.1 nm 步长 1.59 s/点。按 1.66 −（0.3355 + 0.5）= 0.82 反推。
#   只在界面显示"约 N 分钟"用，真实进度以后端 tick 为准。
SCAN_FIX_S = 0.82
SCAN_POLL_OVERHEAD_S = 0.5  # 采集窗之外的轮询/收尾余量
# 模式 A 的每点固定成本（秒）：CLRS + SSCN + 收尾 + 二进制读数 + 机械定位/settle
# + 触发后的 MCSS 收尾确认。
# ★ 2026-11-20 真机反推（10 Hz / A 档）：
#   今天 360-370 扫描（BWTH14/nrec1）实测 1.50 s，单条周期 max(0.1, 0.336+0.05)=0.386
#   ⇒ 固定 = 1.11；H2（BWTH11/nrec1）1.17 − 0.10 = 1.07；P1（1 Hz）2.02 − 1.00 = 1.02。
#   取 1.07，三处都在 ±0.05 s 内。比 B 档的 0.82 高：A 档每点要多等一次
#   MCSS 空闲确认，而那段时间不在外部触发周期里。
SCAN_FIX_TRIGA_S = 1.07
# 模式 A 的时间扫描每点固定成本（秒）：不移动波长，没有定位与 settle，
# 只剩 准备 + 收尾(PAUS+等 MCSS 空闲) + 二进制读数。
# ★ 2026-11-20 反推：A 档 10 Hz / BWTH14 的 tscan 实测 0.9~1.0 s/点，
#   单条周期 max(0.1, 0.336) = 0.336 ⇒ 固定 ≈ 0.56~0.66，取 0.60。
TSCAN_FIX_TRIGA_S = 0.60
# 时间扫描每点固定成本（秒）：波长不动，省掉机械定位与 settle，
# 只剩 触发准备/等待 + 二进制读数。
# ★ 同样由实测反推：BWTH=14 / nrec=1 / interval=0 实测约 1.16 s/点，
#   固定 = 1.16 − (0.3355 + 0.5) = 0.3245 ⇒ 取 0.32。
#   2026-10-20 门控/收尾各减 0.12 / 0.08 ⇒ 实测约 0.96 s/点，
#   按 0.96 −（0.3355 + 0.5）= 0.12 反推。
#   仍远小于波长扫描的 0.82 s —— 这也是"时间扫描能做得比波长扫描密"的根据。
TSCAN_FIX_S = 0.12
CSV_DIR = os.path.join(BASE, '现场验证_SR430快照')   # 扫描数据落盘目录（与后端一致）
PRECHECK_N = 5              # 进光预检连采次数
PRECHECK_CV_LIMIT = 5.0     # 预检 CV 上限（%）——超过就是"进光不稳"

# ---- GUI 偏好（★ 2026-10-22，「完成后自动导出」开关的持久化）----
# 为什么不塞进 光学条件.json：那是**光路登记契约**（要写进数据头、跨会话
# 比对的一致性依据），GUI 偏好是另一回事，混在一起会让"改个勾选"看起来
# 像"动过光路登记"。读写失败一律静默降级成默认值（默认开）——
# 偏好丢了不该让界面起不来，更不该挡住采集。
PREFS_PATH = os.path.join(BASE, 'gui_prefs.json')


def prefs_load():
    """读 GUI 偏好；文件不存在/损坏/不是对象 → 空 dict（调用方取默认值）。"""
    try:
        with open(PREFS_PATH, 'r', encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def prefs_save(d):
    """写 GUI 偏好（整体覆盖，调用方先 prefs_load 再改键）。
    返回是否写成功；失败只让调用方记一条日志，不弹窗。"""
    try:
        with open(PREFS_PATH, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        return True
    except OSError:
        return False

# ---- 光栅闪耀波长 / 分界 / 切换耗时（★ 2026-10-20 收敛到 sp_optics，审查第 17 条）----
#   界面与 32 位后端共用同一组值（两侧解释器不能互相 import ⇒ 都从 sp_optics 取）。
#   以前这里写一份、py32/sp_worker.py 再写一份，靠注释"改一处记得改另一处"维持一致
#   —— 高压判据（±150 vs ±120）就是这么裂的，所以这次直接收敛。
#   光栅的**选择**在「单色仪与光路」模块（下拉 1 / 2），扫描页只读它做匹配检查。
from sp_optics import (          # noqa: E402,F401  闪耀波长/名称/分界/切换耗时唯一来源
    GRATING_NAMES,
    GRATING_SWITCH_S,
    grating_cross_nm,
)

# ---- 光学件合法取值（★ 2026-10-14 fun：输入控件限值 + 滤光片轮改下拉）----
# 单一来源 = sp_optics.py 的「Shamrock 光学件合法取值表」（界面与 32 位后端共用，
# 两侧解释器不能互相 import ⇒ 从这里取来供界面校验/下拉用）。
# ★★ 2026-10-20（审查第 20 条）：改成**按名导入**，删掉 6 个 getattr 兜底副本。
#   sp_optics 与 sp_gui 同目录、纯标准库，1.17.0 起已是**硬导入**（失败即抛栈）——
#   那么"导入失败时用同一组字面量兜底"这条路永远走不到，留下的只是一份
#   会和真源漂移的抄件（改量程时漏改这里，表现是"校验放行了但仪器拒绝"）。
#   想要文案 / 校验入口，用 sp_optics.OPTICS_SPECS / describe_optics()。
from sp_optics import (          # noqa: E402,F401  光学件取值唯一来源
    FILTER_POSITIONS,
    FLIPPER_POSITIONS,
    GRATING_POSITIONS,
    WL_MIN,
    WL_MAX,
    SLIT_UM_MIN,
    SLIT_UM_MAX,
)


# ★★ 2026-10-21（P2）：光栅匹配判据搬到 sp_uistate.py（纯函数、不碰 tkinter，
#   与 hv_field_check 同一个家）。这里按名转发 —— 本文件其余代码一行不用改，
#   tools/gui_smoke_test.py 里 `sp_gui.grating_fit_note(...)` 的引用继续有效。
#   新增判据能力请改 sp_uistate.py，别在这里加副本。
from sp_uistate import (      # noqa: E402,F401  光栅判据唯一来源
    suggest_grating,
    grating_fit_note,
    scan_param_warnings,
)


# ★★ 2026-10-20（审查第 16 条第二步）：曲线几何整体搬到 sp_curve.py
#   （纯数值、不碰 tkinter）。这里按名导入，**本文件其余代码一行都不用改**，
#   同时 tools/check_curve_text.py 的 `sp_gui.CURVE_PAD` 之类引用继续有效。
#   新增几何能力请改 sp_curve.py，别在这里加副本。
from sp_curve import (          # noqa: E402,F401  几何唯一来源
    CURVE_PAD,
    CURVE_EDGE_GUARD,
    CURVE_TICK_DY,
    CURVE_TITLE_DY,
    CURVE_YLABEL_DX,
    CURVE_LABEL_H,
    CURVE_CHAR_W,
    CURVE_MARKER_MIN_GAP,
    curve_geom,
    flat_polyline,
    info_line,
    marker_circles,
    nearest_point,
    nice_step,
    nice_step_for_width,
    peak_point,
    polyline_points_svg,
    tick_anchor,
    x_ticks,
    y_ticks,
)
import sp_curve                 # noqa: E402  需要模块对象本身（sp_curve.xxx）
import sp_stats                 # noqa: E402  时序统计口径（与后端共用一份）


def _fmt_dur(sec):
    """把秒数说成人话。"""
    if sec < 90:
        return '%.0f 秒' % sec
    m = sec / 60.0
    return '%.1f 分钟' % m if m < 60 else '%.1f 小时' % (m / 60.0)


def _fmt_clock(sec):
    """秒 → 紧凑时钟（底栏「已用 / 剩」用）：1:05 / 1:02:03。

    ★ 不用 `_fmt_dur`：底栏宽度按像素算，"1.2 分钟"比 "1:12" 长一倍，
      而且要每秒刷新，单位反复变化会晃眼。
    """
    s = max(0, int(round(sec or 0)))
    h, rem = divmod(s, 3600)
    m, ss = divmod(rem, 60)
    return ('%d:%02d:%02d' % (h, m, ss)) if h else ('%d:%02d' % (m, ss))


def _hv_meta_text(m):
    """任务 meta → 高压显示口径（来源写清楚：在线读回 / 人工登记 / 未记录）。

    ★ 2026-10-23（fun）：`hv_manual` 只看登记值，Remote 下恒为 0；
      只拿它写摘要会把"程序在线读到 −1000 V"说成"未登记"。摘要必须与
      数据头、测试同源：优先 hv_eff + hv_mode。
    """
    _he = m.get('hv_eff')
    _hm = m.get('hv_manual') or 0
    _mode = (m.get('hv_mode') or '').strip()
    if _he is not None:
        try:
            _hev = float(_he)
        except (TypeError, ValueError):
            _hev = 0.0
        if _hm:
            return u'%.0f V（人工登记，Local 手动增压）' % _hev
        return u'%.0f V（AUX2 在线读回）' % _hev
    if _hm:
        return u'%.0f V（人工登记）' % float(_hm)
    if _mode == 'local':
        return u'未登记（Local 手动增压，程序读不到）'
    return u'未记录（见 CSV 头 HV=…）'


def _trig_meta_text(m):
    """任务 meta → 触发方式显示口径（来源写清楚：内部自触发 / 外部 TTL）。

    ★ 2026-10-23：摘要里原来写死「模式 B」—— 模式 A（外部 TTL）下会给出
      相反的结论（模式 A 的 t=0 恰恰有物理意义）。判据取本次实际触发方式。
    """
    _t = (m.get('trig_mode') or '').strip().upper()
    if _t == 'A':
        return u'外部 TTL 边沿触发（模式 A，t=0 有物理意义）'
    if _t == 'B':
        return u'内部 AUX1 自触发（模式 B，t=0 无物理零点）'
    return u'未记录（见 CSV 头 触发模式=…）'


def _trig_axis_note(mode):
    """触发方式 → 摘要里那句"时间轴能不能用"（模式 A / B 口径相反）。"""
    if (mode or '').strip().upper() == 'A':
        return [u'· 模式 A（外部 TTL 边沿触发）⇒ 每点的 t=0 来自外部触发源，',
                u'  有物理意义；本结果可讨论时间分辨问题。']
    return [u'· 模式 B（内部 AUX1 自触发）⇒ 每点各自从自己的触发沿起算，',
            u'  时间轴无物理零点，不可用于寿命或时间分辨结论。']


def hgcheck_cmd(lines, span=0.8, step=0.05, nrec=1, hv_manual=None):
    """拼 `hgcheck` 命令串（抽成纯函数是为了能单测，见 gui_smoke）。

    ★★ lines 之间必须用**分号**。后端 `parse_kv` 按逗号切 kv，逗号列表会被
    切成 `lines=第一条` + 一堆不含 `=` 的裸段，而裸段正是被丢的那部分 ⇒
    2026-10-23 真机实测：命令写了 8 条线只扫 1 条，日志里 cmd_end 回显的
    还是完整原始串，**一声不响**，白跑三趟才发觉。
    （worker 的 parse_kv_listy 对逗号也容忍，这里发分号图个稳。）
    """
    _ls = ';'.join(s.strip() for s in re.split(r'[,;]', str(lines))
                   if s.strip())
    _c = 'hgcheck:lines=%s,span=%g,step=%g,nrec=%d' % (_ls, span, step, nrec)
    if hv_manual:
        _c += ',hv_manual=%g' % hv_manual
    return _c


def accept_cmd(lo=None, hi=None, step=None, nrec=1, bwth=-1, bg='none',
               gr_switch=0.0, last_cps=None, fwhm_ref=None):
    """拼 `accept` 命令串（L4 验收测试，开工前核对；纯函数，可单测）。

    ★ 发的是**界面当前输入框的值**，不是开扫时真正会用的值 —— 验收的意义
      就在于"按现在这套设置，提前说能不能达到这次的目的"。
    ★ 没填好的项**不发这个键**（后端据此判"未判定"），不在这里替它猜一个数。
    """
    _p = []
    for _k, _v in (('lo', lo), ('hi', hi), ('step', step)):
        if _v is not None:
            _p.append('%s=%g' % (_k, _v))
    _p.append('nrec=%d' % int(nrec or 1))
    _p.append('bwth=%d' % int(bwth if bwth is not None else -1))
    _p.append('bg=%s' % (bg or 'none'))
    if gr_switch and gr_switch > 0:
        _p.append('gr_switch=%g' % gr_switch)
    if last_cps is not None:
        _p.append('last_cps=%g' % last_cps)
    if fwhm_ref:
        _p.append('fwhm_ref=%g' % fwhm_ref)
    return 'accept:' + ','.join(_p)


def hgcheck_preset_detail(p, sp_peaks_mod=None):
    """某个参考线组的**逐条清单 + 即将下发的指令**（纯函数，可单测）。

    ★ 2026-10-23 fun 要求的「为每个选项明确列出对应的谱线条目」：
      每一行给出 波长 / 来源 / 名称 / 用途，外加换光栅与耗时，
      最后一行是**将要下发给 daemon 的命令原文** ——
      参数有没有正确传到设备控制逻辑，看这一行就知道，不用猜。
    """
    if sp_peaks_mod is None:
        sp_peaks_mod = globals().get('sp_peaks')
    lines = list(p.get('lines') or ())
    grp = p.get('group') or 'hg'
    out = []
    out.append(u'当前档位：%s（%d 条 %s 参考线）　%s'
               % (p.get('label') or u'', len(lines),
                  u'Ar I' if grp == 'ar' else u'Hg I', p.get('note') or u''))
    for _w in lines:
        try:
            _nm = float(_w)
        except (TypeError, ValueError):
            _nm = 0.0
        _src, _name, _use = (u'', u'', u'')
        if sp_peaks_mod is not None:
            try:
                _src, _name, _use = sp_peaks_mod.line_desc(_nm)
            except Exception:                   # noqa: BLE001
                pass
        if not _name:
            _name = u'—'
            _use = u'—'
        out.append(u'  %8s nm  %-4s %-8s %s'
                   % (_w, _src or u'—', _name, _use))
    _n = len(lines)
    if grp == 'ar':
        _gr = u'切到光栅 2（闪耀 850 nm）'
    elif _n and float(lines[-1]) > 575.0:
        _gr = u'跨 575 nm 分界 ⇒ 切一次光栅 2'
    else:
        _gr = u'不换光栅（全部 ≤575 nm）'
    out.append(u'  采集：每条 ±0.80 nm / 步长 0.05 nm（33 点）　%s　%s'
               % (_gr, p.get('mins') or u''))
    out.append(u'  将下发：%s' % hgcheck_cmd(','.join(lines)))
    if grp == 'ar':
        out.append(u'  ⓘ Ar 线只在汞氩混合灯里存在；纯汞灯下测不到属正常，'
                   u'不是光路故障。')
        out.append(u'  ⓘ PMT(R928) 在 >900 nm 无响应，Ar 线只到 840.82 nm。')
    return '\n'.join(out)


def calc_window_size(sw, sh):
    """按屏幕分辨率算窗口尺寸：预留 40/90 px 给边框、标题栏与任务栏。"""
    return (min(WIN_MAX_W, max(760, sw - 40)),
            min(WIN_MAX_H, max(560, sh - 90)))


class _PageTabs:
    """子页签的 Notebook 兼容层。

    页面不再由 ttk.Notebook 托管：单页阶段没有页签条（ttk 无法隐藏它），
    多页阶段用自绘按钮行。这里只实现既有代码/冒烟用到的
    tabs / tab / select / nametowidget / index，避免把状态行判定和测试全改掉。
    """

    def __init__(self, app):
        self.app = app

    def _index(self, tid):
        pages = self.app._stage_pages
        if isinstance(tid, int):
            return tid
        for i, (_title, f) in enumerate(pages):
            if f is tid or str(f) == str(tid):
                return i
        raise ValueError('unknown page: %r' % (tid,))

    def tabs(self):
        return [str(f) for _title, f in self.app._stage_pages]

    def tab(self, tid, opt=None):
        return ' %s ' % self.app._stage_pages[self._index(tid)][0]

    def nametowidget(self, tid):
        return self.app._stage_pages[self._index(tid)][1]

    def select(self, tid=None):
        if tid is None:
            f = self.app._selected_page
            return str(f) if f is not None else ''
        self.app._select_page(self._index(tid))

    def index(self, tid):
        if tid == 'end':
            return len(self.app._stage_pages)
        return self._index(tid)


class App:
    def __init__(self, root):
        self.root = root
        # ★★ 2026-10-23：回调异常兜底。tkinter 默认把回调里的异常打到
        #   stderr，而本 GUI 用 **pythonw.exe** 启动（无控制台）⇒ 异常直接
        #   蒸发，界面上表现就是"点了没反应"，日志里一条都没有。
        #   真机踩过：hgcheck 红外档的确认文案里有个裸 %（`1~3%`），
        #   格式化时抛 TypeError → 整个回调死在弹确认框之前 → 无响应。
        #   现在：所有回调异常都进日志 + 弹窗，不再静默。
        try:
            root.report_callback_exception = self._on_callback_exception
        except Exception:                           # noqa: BLE001
            pass
        self.q = queue.Queue()
        self.sock = None
        self.proc = None
        self.closing = False
        # ★ 2026-10-08：与服务失联的状态位 / 兜底探测（详见 _disconnected）
        #   _sock_lost  —— 已经处理过一次失联（避免重复弹窗、重复改状态）
        #   _send_warned —— 已经就"未连接"提醒过一次（避免每点一个按钮弹一次）
        #   _reader_th  —— 接收线程句柄，_drain 每 120 ms 查它还活着没
        self._sock_lost = False
        self._send_warned = False
        # ★ 2026-12-16（P1-05）：请求身份与任务状态。daemon 声明 req_id 能力后，
        #   界面每条命令带 req:<id>: 前缀；终态事件按 ID 归属，避免并发任务串台。
        self._task_state = 'idle'
        # ★ rc46（P1）：后端当前活动任务的 task_id（由 task_state / task_snapshot
        #   维护）；pause / resume 带上目标 task_id，后端拒绝针对过期任务的控制。
        self._active_task_id = None
        self._req_capable = False
        self._own_reqs = {}              # {req_id: 命令头}；旧 daemon 时为空
        # ★ rc43（复审 P0-03）：GUI 与 CLI 消费同一份命令结果（stage/succeeded/data_valid）
        self._last_cmd_result = None
        self._reader_th = None
        self._log_started = False       # 诊断日志是否已写过"会话开始"标头（见 _session_log）
        self.monitoring = False
        # ★ 2026-10-21：监测"启动已发出、后端确认未到"—— 三态判据的中间态。
        #   daemon 对**每条**命令都发 cmd_end（runner 的 finally）⇒ 光看 cmd_end
        #   分不清"启动失败"还是"启动成功后的正常收尾"。以前靠 self.monitoring
        #   猜，把成功后的 cmd_end 当失败 ⇒ 假复位，现场表现就是
        #   **"监测开了关不了"**（后端线程还在跑、按钮却回到开始态、扫描还被挡）。
        #   现在后端发明确的 {'t':'mon'} 状态事件（见 _ev_mon），本标志只在
        #   "等确认"窗口里为真，用于兼容"老后端不发 mon 事件"的启动失败路径。
        self._mon_pending = False
        # ★ 2026-11-05：本次监测的丢弃/重试次数（后端 mon 事件回报）
        self._mon_drops = 0
        self._mon_retries = 0
        self.samples = []
        self.peak = 0.0
        # ★ 2026-10-24（rc41）：峰值对应的**波长**（原始 cps 最大值首次出现的位置）。
        #   与「当前波长」是两个事实：峰值波长在一次任务里基本不动，当前波长逐点变。
        self.peak_nm = None
        self._topbar_wl_val = None      # 最近一次已知的仪器波长（喂峰位兜底用）
        # ★ 2026-10-20：当前真实采集窗（秒）与档位。默认档 14 的窗口是 0.33554 s，
        #   不是 REC_WINDOW（1.34218 s）—— 显示必须用这个，见 _handle 的 sample 分支。
        self.cur_bwth = DEFAULT_BWTH
        self.rec_window = BWTH_WINDOW[DEFAULT_BWTH]
        self.last_peak_bin = 0          # 单 bin 峰值计数（后端每次采样带回）
        self.last_peak_idx = 0          # 峰值所在 bin 号（1 起数，便于和面板对照）
        self.cursor_txt = '—'           # 光标所在 bin 的计数文本（读配置时刷新）
        self.last_elapsed = None        # 上一次采样的时间计数（算采样间隔/采样率用）
        self.intervals = []             # 本次监测各次采样间隔（s）
        # SR430 配置面板状态
        self.sr_vars = {}        # 参数命令 → StringVar（可编辑项）
        self.sr_shown = {}       # 参数命令 → 仪器读回值字符串（用于判断"已改动"）
        self.sr_rows = {}        # 参数命令 → (当前值标签, 输入框)
        self.var_aux1 = tk.StringVar(value='—')
        self.var_aux2 = tk.StringVar(value='')
        self.sr_dirty = False
        # 日志缓冲：(时间戳, 级别, 消息)。分级过滤 / 搜索 / 导出全部基于它 ——
        # 采用"内存缓冲 + 按需重画"，而不是直接往 Text 里塞，这样过滤时才不会丢内容。
        self.log_lines = []
        # ---- 扫描与曲线状态（R4）：曲线数据收进 CurveState（见 sp_curve）----
        self.scan_state = sp_curve.CurveState()        # 波长扫描曲线状态（点/范围/文件/元信息）
        # ★ 2026-11-11（P0-D）：曲线"对比上次"的参照线。
        #   ★ 只是**画**：不参与判峰/峰表/导出/落盘 —— 参照线与实测值必须分清，
        #     否则"同一事实一个出口"就破了（参照值会被误当成本次数据）。
        self._cmp = {'pts': [], 'label': '', 'path': ''}
        self.scan_state.range = (600.0, 700.0)         # 曲线 x 轴范围（= 本次扫描起止）
        self.scan_active = False        # 扫描进行中（决定按钮态与能否再启动）
        self.scan_paused = False        # ★ 2026-10-07 扫描已暂停（可"继续"，不同于"中止"）
        # ---- 时间扫描（第 5 页，2026-09-29 新增）----
        self.tscan_state = sp_curve.CurveState()       # 时间扫描曲线状态
        self.tscan_state.range = (0.0, 60.0)           # 曲线 x 轴范围（秒）
        self.tscan_active = False       # 时间扫描进行中
        self.tscan_paused = False       # ★ 2026-10-07 时间扫描已暂停
        # ---- 光路监测（2026-10-21 fun："监测=设定单色仪配置后输出读数值， ----
        #   可以加上曲线图（视作时间无限的时间模式）"）----
        self.mon_state = sp_curve.CurveState()        # 监测曲线状态（x = 时间 s）
        self.mon_state.range = (0.0, 60.0)            # 初始看 60 s，超出自适应放宽
        # 监测读数 (elapsed_s, cps, total_counts, peak_bin_counts)：
        #   与曲线**同一份数据**（导出 CSV/摘要都从它生成，保证"看到的=导出的"）。
        #   后端另有一份逐点原始记录 monitor_*.csv（输出目录里），两者一致。
        self.mon_rows = []
        # ★ 2026-10-24（P2）：曲线重画限频（每源 4 Hz）。监测 1 Hz 起步、跑一夜
        #   会累积上万点，逐点整幅重画是 O(N²)，界面越跑越卡。
        self._curve_last_draw = {}
        self._curve_draw_pending = {}
        self._curve_flush_scheduled = {}
        # ★ rc50：亮峰表窗口（非模态；扫描中每 1.2 s 刷新）
        self._peak_win = None
        self._peak_after = None
        self._peak_rows = []
        self._peak_sel = None
        self._peak_sig = None
        # ★ rc51：框选放大（每源独立视野，见 CurveState.view）
        self._zoom = None
        self._curve_base_title = {}
        self._mon_wl = None          # 停止时后端回报的波长（摘要用；None=未知）
        # ★ 2026-10-22：后端 monitor_*.csv 的 stem（去扩展名）——「导出全套」
        #   的 mon 分支用它取同 stem，GUI 三件与后端原始记录天然成组。
        #   来源：{'t':'mon','on':True,'csv':<路径>}（mon_start 回报）；
        #   没回报过（老后端 / GUI 重启后）就是 None，mon 分支改走拼名退化。
        self._mon_csv = None
        # ★ 2026-10-07：自检逐项的成败，用来在 summary 处汇总成一行绿/红
        #   （明细是 dev 级默认隐藏，没有汇总会让"一键自检各项是灰的"）。
        self._chk_ok = []
        self._chk_bad = []
        # ★ 2026-11-02：未判定项（ok=None）单独记 —— 结果区删掉后，汇总行
        #   必须把"没测到"说出来，否则日志只剩"全绿"，把未判定吞掉。
        self._chk_unk = []
        # scan_state.meta / tscan_state.meta：最近一次 scan_done / tscan_done 的全部字段
        self.pre = {'on': False, 'left': 0, 'vals': []}   # 进光预检状态机
        # ★ 2026-10-21：预检"已收到读数、但对应 cmd_end 还没结账"的次数。
        #   daemon 对每条命令都发 cmd_end（runner 的 finally）⇒ 不能一见到
        #   once 的 cmd_end 就复位预检：成功路径上第 N 次读数的 cmd_end 到达时，
        #   第 N+1 次 once 早已发出（sample 处理时顺手发的），照样会误复位。
        #   判据改成"这次 cmd_end 之前有没有收到过读数"（见 _on_cmd_end）。
        self._pre_live = 0
        self.pre_last_bad = False       # 上次预检不合格 → 启动扫描前要确认一次
        # ★ 2026-10-09：辅助任务（暗本底基线 / 暗本底扫描 / 波长标定）的名字。
        #   它们同样独占仪器，但原先**没有任何"忙"标记**：暗本底扫描跑着还能点
        #   「开始扫描」，命令只会排到后端队尾（后端单线程串行），界面状态行却已经
        #   被改写、曲线也被清空 —— 人看到"在跑"，仪器其实还没轮到。
        #   给它一个名字，统一并入"仪器忙"判据（见 _instr_busy）。
        self.aux_task = None
        # 仪器忙时要置灰的按钮：[(控件, 空闲时的 state)]。各页用 _reg_busy_btn 登记，
        # 由 _apply_busy_ui 统一刷新（见那里注释：不在每个分支手工开关，免得漏）。
        self._busy_btns = []
        self._busy_ui_state = None
        # ★ 2026-10-21：显示口径收敛（单向数据流）。这三个是「高压 + 工作模式」区的
        #   **事实容器** —— 只在这里存，显示由 sp_uistate.render_hv_mode_region 决定。
        self._sr_aux2 = ''      # 最近一次读回的 AUX2 实测（字符串，原样显示）
        self._sr_hv = None      # 后端按 AUX2 换算的高压（V）；None = 还没读过
        # ★ rc65：AUX 只读诊断的事实容器（键 = AUX1/AUX2/MCSS/SCAN/LOCL）
        self._aux_vals = {}
        self._aux_diag = None
        self._aux_diag_ts = ''
        self._aux_diag_busy = False
        # ★ rc66（修②）：这次答复用的是不是"上一次的值"（后端抢不到 io_lock 时）
        self._aux_diag_stale = False
        self._mode_reg_ts = ''   # 「登记于 …」的时间戳（缓存，避免每 120ms 读盘）
        self._hv_region_state = None   # 该区渲染结果的差异缓存（幂等，只在变化时写控件）
        # P2「单色仪与光路」区的事实容器（显示由 render_optics_region 决定）：
        self._wl_cal_state = None      # wl_cal.load() 的结果（读盘，只在变化点刷新）
        self._wl_cal_err = ''          # 读取失败的原因（有它就不看 state）
        self._optics_region_state = None   # 该区渲染结果的差异缓存
        # P3 状态区的事实容器（显示由 render_status_region 决定）：
        self._bg_fixed = None          # 定波长基线 dict（读盘，变化点刷新）
        self._bg_scan = None           # 扫描基线 dict（读盘，变化点刷新）
        self._status_region_state = None   # 该区渲染结果的差异缓存
        self._task_ctrl_state = None       # 底部运行中控制三按钮的差异缓存（S2）
        # ★ rc55：底部进度计时（GUI 侧单调时钟）。
        #   为什么不用后端 elapsed：scan 的 tick/progress 不带 el，只有每 25 点一条
        #   日志；GUI 自己计时才能每秒刷新「已用 / 剩」，且暂停时长可扣除。
        #   事实只有一处：_prog_t0 / _prog_paused_s；显示由 _prog_render 决定。
        self._prog_t0 = None               # 本次任务起点（monotonic）；None=没在跑
        self._prog_pause_t0 = None         # 本次暂停起点；None=没暂停
        self._prog_paused_s = 0.0          # 已累计的暂停时长（不进"已用"）
        self._prog_what = ''               # scan / tscan / darkbase …
        self._prog_done = 0
        self._prog_total = 0
        self._prog_est_s = 0.0             # 启动时的总耗时估算；0=没有（按速率外推）
        self._prog_last_s = -1             # 上次刷新的整秒（避免每 120ms 重写）
        # ★ rc56：底部进度条改为自绘 Canvas（原生 ttk 在 Windows 上画绿色，
        #   与"数据蓝"色彩系统冲突且改不动）。这两个是当前值，供重绘用。
        self._bar_val = 0
        self._bar_max = 1
        # P4 连接/仪器状态灯区（显示由 render_sr_state_region 决定）：
        self._link_on = None           # None=还没连过 / True=连着 / False=断开
        self._link_note = ''           # 断开原因（展示在连接灯上）
        self._stat_sr430 = False       # 后端状态推来的 SR430 连接态
        self._stat_sham = False        # 单色仪连接态
        self._stat_sham_err = ''       # 未连原因（timeout = USB 假死）
        # ★ rc52：连接时后端探测到的单色仪能力快照（只读；断开即清）
        self._mono_caps = None
        # ★ 2026-10-24（连接开关 P2）：连接中 / 断开瞬间高压 / 是否手动断开
        self._stat_connecting = False
        self._stat_connect_stage = None
        self._stat_sr430_err = None
        self._stat_hv_at_disconnect = None
        self._stat_disconnected = False
        self._instr_switch_state = None    # 开关区渲染结果的差异缓存
        # ★ 2026-10-22：后端**报告过**高压状态（含 AUX2? 读失败那次）。
        #   用来区分"还没推过"与"推了但读失败"—— 后者显示"—（读数失败）"，
        #   绝不显示"已归零"（读不到 ≠ 归零，见 _render_hv_lamp）。
        self._sr_hv_known = False
        self._sr_synced = False        # SR430 面板已读取过并与仪器同步
        self._link_region_state = None     # 该区渲染结果的差异缓存
        # ★ 2026-10-23（UI/UX S4）：顶栏读数区（高压读数 + 断开时整行退场）的差异缓存
        self._topbar_region_state = None
        # ★ 2026-10-24（T6）：顶栏「当前 nm」波长轮询链的运行标志。
        #   False = 链已断（未连接/断开/关闭中）；True = after 链活着。
        #   不用"停表"显式 cancel：tick 自己检查 _sock_lost/closing 并退出续排，
        #   重连时 _set_link_state(True) 再拉起（靠本标志防重复启动）。
        self._wl_poll_on = False
        # P4 导出回执灯区（显示由 render_export_region 决定）：
        self._exp_scan = None          # 扫描页导出灯 None/'run'/'ok'/'insufficient'
        self._exp_flash_scan = ''      # 最近一次导出回执（优先显示，被状态覆盖）
        self._exp_tscan = None         # 时间扫描页导出灯（同上）
        self._exp_flash_tscan = ''
        self._exp_mon = None           # 光路监测页导出灯（同上）
        self._exp_flash_mon = ''
        self._export_region_state = None   # 该区渲染结果的差异缓存
        # ★ P1.5：需要竖向滚动的页 → {页键: 内层 Frame}
        self._scroll_inners = {}
        # 子页签：当前阶段显示哪些页、哪一页可见、按钮行（单页阶段不建按钮）
        self._stage_pages = []
        self._selected_page = None
        self._tab_buttons = []
        # ★ P3 阶段灯：数据可用性 / 当前阶段 / 差异缓存
        self._data_avail = {'scan': False, 'tscan': False, 'mon': False}
        self._active_stage_key = 'instruments'
        self._stage_region_state = {}
        # ★ P4 测试：检查项 / 各次时间 / 链路 & 快检结果 / 运行状态
        self._chk_items = []
        self._health_ts = {'check': '', 'chain': '', 'hgcheck': '',
                           'accept': ''}
        self._health_check = None
        self._health_chain = None
        self._health_hg = None
        # ★ 2026-10-24（T4）：L4 验收测试结果（后端判好随事件带来）
        self._health_accept = None
        self._last_cps = None         # 最近一次读数（验收测试判饱和/太弱用）
        self._health_active = None
        self._health_queue = []
        self._write_heartbeat()
        self._refresh_data_avail()      # 只查一次完成凭证（120ms 路径不读盘）
        self._build_ui()
        self._check_package_integrity()   # ★ rc60：清单核对（只告警）
        self._spawn_worker()
        self.root.after(100, self._drain)
        self.root.protocol('WM_DELETE_WINDOW', self.on_close)

    # ---------- 布局 ----------
    def _check_package_integrity(self):
        """按包内清单核对源码/二进制；不一致只告警，不阻止启动（rc60）。"""
        if sp_paths is None:
            return
        try:
            _issues = sp_paths.verify_manifest()
        except Exception:                     # noqa: BLE001
            return
        if _issues:
            self._log('⚠ 发布包完整性：%d 项与清单不一致（清单只防误拷，不防定向篡改）'
                      % len(_issues), 'warn')
            for _s in _issues[:5]:
                self._log('  · %s' % _s, 'warn')

    def _write_heartbeat(self):
        """启动心跳：让 bat 判断"界面是否真的起来了"，失败时好显示错误"""
        try:
            path = os.path.join(BASE, 'gui_heartbeat.txt')
            with open(path, 'w', encoding='utf-8') as f:
                f.write(time.strftime('%Y-%m-%d %H:%M:%S'))
        except OSError:
            pass

    def _build_ui(self):
        """总装：顶部全局条 / 中部左右分栏 / 底部进度条。

        左右分栏（R2）：
          左 = 仪器 5 个模块（标签页） + 扫描曲线（常驻，切标签页时也看得见）
          右 = 日志（可拖拽宽度）
        「配置类进模块 / 状态类上顶部 / 过程类下底部」是这次收纳的总原则。
        """
        self.root.title('光谱仪控制台')
        _sw = self.root.winfo_screenwidth()
        _sh = self.root.winfo_screenheight()
        self.root.geometry('%dx%d' % calc_window_size(_sw, _sh))
        self.root.configure(bg=C_BG)

        # ① 顶部：全局状态 + 主读数（常显）
        self._build_topbar()

        # ② 中部：左（阶段列 + 页签/曲线）｜右（日志），分隔条可拖
        mid = tk.PanedWindow(self.root, orient='horizontal', bg=C_BG,
                             sashwidth=6, bd=0)
        mid.pack(fill='both', expand=True, padx=PAD_X, pady=(2, 2))
        self.paned = mid
        self.pane_left = tk.Frame(mid, bg=C_BG)
        self.pane_right = tk.Frame(mid, bg=C_BG)
        mid.add(self.pane_left, minsize=560, width=LEFT_PANE_W)
        mid.add(self.pane_right, minsize=340, width=RIGHT_PANE_W)
        self._build_stage_rail(self.pane_left)
        self.content_area = tk.Frame(self.pane_left, bg=C_BG)
        self.content_area.pack(side='left', fill='both', expand=True)
        self._build_modules(self.content_area)
        self._build_log(self.pane_right)

        # ③ 底部：进度 + 中止（过程类信息集中在这一条）
        self._build_bottombar()

        # ★ 2026-10-23：构建顺序造成的"假缓存" —— 有些区在控件还没建时先渲染过
        #   （例：「工作模式」页先渲染高压区，那时「连接与高压」页的标签还没建），
        #   差异缓存把"已写过"记下 ⇒ 控件建好后被跳过、永远空白。
        #   全部控件建完统一清缓存再渲染一次，保证初始显示是真值。
        for _attr in ('_hv_region_state', '_optics_region_state',
                      '_status_region_state', '_link_region_state',
                      '_topbar_region_state', '_export_region_state',
                      '_task_ctrl_state', '_stage_region_state',
                      '_instr_switch_state'):
            setattr(self, _attr, None)
        self._render_hv_region()
        self._render_optics_region()
        self._render_status_region()
        self._render_sr_state_region()
        self._render_topbar_region()   # ★ S4：顶栏读数区（高压读数 + 断开退场）
        self._render_instr_switch()    # ★ P2：仪器连接开关
        self._render_export_region()
        self._render_stage_region()
        self._render_health_region()
        try:
            self._apply_task_controls()
        except Exception:                    # noqa: BLE001
            pass

    # ---------- 左侧阶段列（★ 2026-10-23 P1）----------
    def _build_stage_rail(self, parent):
        """阶段列：序号 + 阶段名 + 状态灯；整行可点。

        ★ 宽度用 pack_propagate(False) 钉死 —— 内部标签的自然宽度不能把列撑宽，
          否则内容区会被一寸寸挤掉（1366 屏只有 1256 px 可用）。
        ★ 用 Frame + 三个 Label 而不是 tk.Button：序号 / 名称 / 灯要三种颜色，
          按钮做不到；点击事件绑在整行与每个子控件上。
        ★ 切换只调 _switch_stage（forget/add），绝不重建页签 Frame。
        ★ 状态灯按约定命名 lbl_stg_<阶段键>，P3 由 render_stage_region 统一写；
          现在恒为 ○（未知），**不是假绿**。
        """
        rail = tk.Frame(parent, bg=C_BG, width=STAGE_RAIL_W)
        rail.pack(side='left', fill='y')
        rail.pack_propagate(False)
        self.stage_rail = rail
        self._stage_rows = []
        _num = u'①②③④⑤⑥⑦'
        # ★ 2026-11-30：图标可用性只判一次（available() 内部有缓存）。
        #   不可用时**连 Label 都不建** —— 空 Label 照样占宽度，会白挤 14 px。
        _icon_ok = sp_icons.available()
        for i, (key, name, _hint, _pages) in enumerate(STAGES):
            row = tk.Frame(rail, bg=C_BG)
            row.pack(fill='x', pady=(0, 2))
            bar = tk.Frame(row, bg=C_BG, width=3)
            bar.pack(side='left', fill='y')
            idx = tk.Label(row, text=_num[i], bg=C_BG, fg=C_MUTED,
                           font=F_BODY_B, anchor='w')
            idx.pack(side='left', padx=(4, 2))
            # ★ 2026-10-23（UI/UX S4）：序号徽标进渲染表 —— 阶段灯 bad 时序号也变红
            #   （顶栏 4 盏状态灯删掉后的显著性补偿）。命名 lbl_idx_<阶段键>。
            setattr(self, 'lbl_idx_%s' % key, idx)
            # ★ 2026-12-15（fun）：**删掉 6 个阶段图标** —— 界面尽量素雅。
            #   序号 + 名称 + 状态灯已经够表达"哪一页、什么状态"，图标是视觉噪音。
            #   图标字体仍保留给状态灯（●○ 用同一字体，见下 _lamp_font）。
            _ic = None
            lbl = tk.Label(row, text=name, bg=C_BG, fg=C_TEXT2,
                           font=F_BODY, anchor='w')
            lbl.pack(side='left')
            # ★ 2026-11-30：灯的字体要跟图标一致，否则渲染表写进来的图标字符
            #   在正文字体里没有字形（显示成方框）。不可用时仍走 F_BODY 显示 ●○。
            #   ⚠ 先算到变量再传 —— check_gui_style 第 ① 条把内联的字体元组
            #     一律判成裸字体，写成三元式会触发失败。
            _lamp_font = sp_icons.font() if _icon_ok else F_BODY
            lamp = tk.Label(row, text=u'○', bg=C_BG, fg=C_IDLE, font=_lamp_font)
            lamp.pack(side='right', padx=(2, 5))
            setattr(self, 'lbl_stg_%s' % key, lamp)
            self._stage_rows.append(dict(frame=row, bar=bar, idx=idx,
                                         name=lbl, lamp=lamp, icon=_ic))
            # ⚠ 图标也必须绑点击 —— 漏了就是"点图标没反应"的死区（比不显示更糟）。
            # ⚠ 上面三处 padx 是**算过的**：加图标后最宽一行（⑥ 维护与说明）
            #   一度占到 150/160 px（94%），不同 Windows 版本的 YaHei 字宽略有
            #   差异就会把灯挤出行外。压到 (4,2)/(0,3)/(2,5) 后回到约 141/160。
            #   要再动这三处，先跑 gui_smoke_test 2b 节看实测占用。
            _click = [row, bar, idx, lbl, lamp]
            for _w in _click:
                _w.configure(cursor='hand2')
                _w.bind('<Button-1>', lambda _e, i=i: self._switch_stage(i))
        # 当前阶段说明 + 状态明细放在**阶段行下方**：内容区只剩 636 px 宽、
        # 纵向余量只有十几 px，说明文字不能再占内容区一行。
        self.lbl_stage_hint = tk.Label(
            rail, text='', bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
            justify='left', anchor='nw', wraplength=STAGE_RAIL_W - 14)
        self.lbl_stage_hint.pack(fill='x', padx=7, pady=(10, 0))
        self.lbl_stage_detail = tk.Label(
            rail, text='', bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
            justify='left', anchor='nw', wraplength=STAGE_RAIL_W - 14)
        self.lbl_stage_detail.pack(fill='x', padx=7, pady=(6, 4))
        # 常驻说明入口：切到「说明」页并定位到当前页对应章节。
        self.btn_help = tk.Button(
            rail, text='打开说明', command=self._open_help_for_current,
            bg=C_CARD, fg=C_TEXT, activebackground=C_HOVER,
            activeforeground=C_TEXT, bd=0, relief='flat',
            highlightthickness=0, font=F_BTN, cursor='hand2',
            padx=8, pady=4)
        self.btn_help.pack(anchor='w', padx=7, pady=(10, 0))

    # ---------- 页容器：只显示当前阶段的子页 ----------
    def _build_modules(self, parent):
        """按阶段显示子页：先选"现场流程的哪一步"，再选具体页。

        与旧「按用途分三组」的区别：组是并列的，阶段是有顺序的 ——
        现场就是"先调仪器 → 选接法 → 测试 → 采集 → 导出"，顺序不能倒。

        ★ 切阶段只换显示哪几页 + 重画子页签按钮，**页面 Frame 绝不重建**：
          页里的输入框与勾选项必须保留，否则切一下就把刚填的扫描参数丢了。
        ★ 单页阶段不画页签条（ttk.Notebook 的页签条无法隐藏）⇒ 页面直接吃满
          高度；多页阶段才画一行自绘按钮。
        """
        self.page_host = tk.Frame(parent, bg=C_BG)
        self.page_host.pack(fill='both', expand=True)
        self.subtabs = tk.Frame(self.page_host, bg=C_BG)
        tk.Frame(self.subtabs, bg=C_LINE, height=1).pack(side='bottom', fill='x')
        self.page_area = tk.Frame(self.page_host, bg=C_BG)
        self.page_area.pack(fill='both', expand=True)
        self.nb = _PageTabs(self)
        self.tab_mode = tk.Frame(self.page_area, bg=C_BG)     # 工作模式（接线方式登记）
        self.tab_health = tk.Frame(self.page_area, bg=C_BG)   # 测试（四维）
        self.tab_scan = tk.Frame(self.page_area, bg=C_BG)
        self.tab_tscan = tk.Frame(self.page_area, bg=C_BG)
        self.tab_mon = tk.Frame(self.page_area, bg=C_BG)      # 采集阶段 · 光路监测
        self.tab_export = tk.Frame(self.page_area, bg=C_BG)   # 导出阶段 · 数据导出
        self.tab_conn = tk.Frame(self.page_area, bg=C_BG)     # 仪器阶段 · 连接与高压
        self.tab_opt = tk.Frame(self.page_area, bg=C_BG)
        self.tab_sr = tk.Frame(self.page_area, bg=C_BG)
        self.tab_help = tk.Frame(self.page_area, bg=C_BG)     # 维护阶段 · 说明
        self.tab_maint = tk.Frame(self.page_area, bg=C_BG)    # 维护阶段 · 维护
        self._help_section_by_page = {
            self.tab_conn: u'连接与高压',
            self.tab_opt: u'本机硬件档案（由配置生成）',
            self.tab_sr: u'术语',
            self.tab_mode: u'工作模式与时间轴',
            self.tab_health: u'测试',
            self.tab_scan: u'采集参数',
            self.tab_tscan: u'采集参数',
            self.tab_mon: u'采集参数',
            self.tab_export: u'数据与导出',
            self.tab_help: u'怎么用这一页',
            self.tab_maint: u'维护与迁移',
        }

        self._build_tab_mode()
        self._build_tab_health()
        self._build_tab_scan()
        self._build_tab_tscan()
        self._build_tab_mon()
        self._build_tab_export()
        self._build_tab_conn()
        self._build_tab_optics()
        self._build_sr430_panel(self.tab_sr)
        self._build_tab_maint()
        self._build_tab_help()
        # ★ 2026-10-13：所有页建完后再刷新一次扫描估算 —— 放在这里是因为
        #   `_scan_refresh_grating` 要读「单色仪与光路」页的 var_gr（本函数后面才建）。
        #   原来只有"用户改过某个输入框"才刷新（trace 不认初始值）⇒ 打开界面时
        #   「→ N 点 · 估算 …」与各步长耗时说明都是空的，要动一下键盘才出现。
        try:
            self._scan_refresh_estimate()
        except Exception:                    # noqa: BLE001
            pass
        # ★ 2026-10-07（fun）：切页签时同步底部状态行。
        #   波长扫描与时间扫描各有一条状态，切页后底部要跟着换成对应那条，
        #   否则会看到上一页的字（以为在看时间扫描，实际是波长扫描的结果）。
        self._switch_stage(0)

    def _switch_stage(self, idx):
        """切到第 idx 个阶段：只换显示哪几页 + 重画子页签，不动后端、不断任务。"""
        if not (0 <= idx < len(STAGES)):
            return
        for _title, _f in self._stage_pages:
            _f.pack_forget()
        self._stage_pages = []
        for title, attr in STAGES[idx][3]:
            self._stage_pages.append((title, getattr(self, attr)))
        self._build_subtabs()
        for i, row in enumerate(self._stage_rows):
            active = (i == idx)
            _bg = C_CARD if active else C_BG
            row['frame'].configure(bg=_bg)
            row['bar'].configure(bg=C_PRIMARY if active else C_BG)
            # ★ 2026-10-23（UI/UX S4）：序号徽标的**前景色**交给渲染表
            #   （bad 阶段要变红，且"选中/未选中"也在表里判）⇒ 这里只改底色。
            #   否则两套颜色写同一个控件：本函数改完、渲染表因差异缓存跳过 ⇒ 红色被刷掉。
            row['idx'].configure(bg=_bg)
            row['name'].configure(bg=_bg, fg=C_TEXT if active else C_TEXT2,
                                  font=F_BODY_B if active else F_BODY)
            # ★ 2026-11-30：图标与名称同色同底 —— 两者都在本函数里写，
            #   不进渲染表（那理由见 idx 的注释：两套颜色写同一控件会互相覆盖）。
            if row.get('icon') is not None:
                row['icon'].configure(bg=_bg,
                                      fg=C_TEXT if active else C_TEXT2)
            row['lamp'].configure(bg=_bg)
        # ★ 2026-11-30（UI 减法）：提示为空串时**不留空白档** ——
        #   pack_forget 后左栏直接少 2~3 行（acquire/maintain 原来各占 3 行/2 行）。
        #   恢复必须带 before=detail：pack 的顺序按调用序，不带 before 会被排到
        #   最后（跑到说明文字下面去），而这两个控件的相对位置是有意义的。
        _hint = STAGES[idx][2]
        if _hint:
            self.lbl_stage_hint.configure(text=_hint)
            if self.lbl_stage_hint.winfo_manager() != 'pack':
                self.lbl_stage_hint.pack(fill='x', padx=7, pady=(10, 0),
                                         before=self.lbl_stage_detail)
        else:
            self.lbl_stage_hint.configure(text='')
            if self.lbl_stage_hint.winfo_manager() == 'pack':
                self.lbl_stage_hint.pack_forget()
        self._active_stage_key = STAGES[idx][0]
        self._select_page(0)
        # 序号徽标的常态色随"选中哪个阶段"变 ⇒ 清缓存让渲染表重判（含 bad 变红）
        self._stage_region_state = None
        self._render_stage_region()      # 当前阶段的一句话明细立即跟上

    def _build_subtabs(self):
        """按当前阶段重建子页签按钮；只有 1 页时整行收起。"""
        for _b in self._tab_buttons:
            _b.destroy()
        self._tab_buttons = []
        if len(self._stage_pages) <= 1:
            self.subtabs.pack_forget()
            return
        if self.subtabs.winfo_manager() != 'pack':
            self.subtabs.pack(side='top', fill='x', before=self.page_area)
        for i, (title, _f) in enumerate(self._stage_pages):
            _b = tk.Button(
                self.subtabs, text=' %s ' % title,
                command=lambda i=i: self._select_page(i),
                bg=C_BG, fg=C_TEXT2, activebackground=C_HOVER,
                activeforeground=C_TEXT, bd=0, relief='flat',
                highlightthickness=0, font=F_BODY, cursor='hand2',
                padx=8, pady=4)
            _b.pack(side='left', padx=(0, 2), pady=(2, 4))
            self._tab_buttons.append(_b)

    def _select_page(self, idx):
        """显示当前阶段的第 idx 页；页面 Frame 已建好，这里只 pack/forget。"""
        if not (0 <= idx < len(self._stage_pages)):
            return
        for i, (_title, _f) in enumerate(self._stage_pages):
            if i == idx:
                if _f.winfo_manager() != 'pack':
                    _f.pack(fill='both', expand=True)
            elif _f.winfo_manager() == 'pack':
                _f.pack_forget()
        self._selected_page = self._stage_pages[idx][1]
        for i, _b in enumerate(self._tab_buttons):
            _active = (i == idx)
            _b.configure(bg=C_HOVER if _active else C_BG,
                         fg=C_TEXT if _active else C_TEXT2)
        self._sync_bottom_state()

    # ---------- 可竖向滚动的页内容（★ 2026-10-23 P1.5）----------
    def _scroll_region(self, parent, height=1, expand=True):
        """把页内容放进可竖向滚动的容器，返回内层 Frame（内容父容器）。

        height/expand：默认(1, True)=吃掉全部剩余空间（测试页/光路页）。
        波长扫描页用 (160, False)：参数区**定高**，剩余空间让给曲线。
        ★ 滚动条**按需显示**：内容装得下时自动收起，不白占 17 px 宽。
        ★ 鼠标滚轮只在指针进入本区域时接管；Text（hgcheck 明细）自己滚，不抢。
        """
        outer = tk.Frame(parent, bg=C_BG)
        outer.pack(fill=('both' if expand else 'x'), expand=expand)
        cv = tk.Canvas(outer, bg=C_BG, highlightthickness=0, bd=0, height=height)
        sb = ttk.Scrollbar(outer, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side='left', fill='both', expand=True)
        inner = tk.Frame(cv, bg=C_BG)
        win = cv.create_window((0, 0), window=inner, anchor='nw')

        def _sync(_e=None):
            try:
                _bb = cv.bbox('all') or (0, 0, 0, 0)
                # 内容放得下时把 scrollregion 钉到视口高，滚轮/滚动条都滚不动。
                _h = max(inner.winfo_reqheight(), cv.winfo_height())
                cv.configure(scrollregion=(
                    0, 0, max(_bb[2], cv.winfo_width()), _h))
                need = inner.winfo_reqheight() > cv.winfo_height() + 1
                if need:
                    if not sb.winfo_ismapped():
                        sb.pack(side='right', fill='y', before=cv)
                elif sb.winfo_ismapped():
                    sb.pack_forget()
            except Exception:                # noqa: BLE001
                pass

        def _on_cv(_e):
            try:
                cv.itemconfigure(win, width=max(1, _e.width))
            except Exception:                # noqa: BLE001
                pass
            _sync()

        def _wheel(e):
            if isinstance(e.widget, tk.Text):
                return                      # 明细框自己滚
            if inner.winfo_reqheight() <= cv.winfo_height() + 1:
                return                      # 内容放得下就不滚
            cv.yview_scroll(int(-1 * (e.delta / 120.0)), 'units')

        inner.bind('<Configure>', _sync)
        cv.bind('<Configure>', _on_cv)
        cv.bind('<Enter>', lambda _e: cv.bind_all('<MouseWheel>', _wheel))
        cv.bind('<Leave>', lambda _e: cv.unbind_all('<MouseWheel>'))
        return inner

    # ---------- 模块内布局原语（★ 2026-10-23 统一）----------
    def _section(self, parent, title, pady=(0, SEC_GAP), fg=None):
        """标准分区：LabelFrame + 统一标题字 + 统一间距。"""
        kw = dict(text=' %s ' % title, bg=C_BG, font=F_EMPH_B)
        if fg is not None:
            kw['fg'] = fg
        f = tk.LabelFrame(parent, **kw)
        f.pack(fill='x', pady=pady)
        return f

    def _row(self, parent, pady=(0, ROW_GAP)):
        """分区内一行：统一左右留白与行距。"""
        r = tk.Frame(parent, bg=C_BG)
        r.pack(fill='x', padx=SEC_PAD_X, pady=pady)
        return r

    def _entry_row(self, parent, fields, pady=(0, ROW_GAP)):
        """③ 参数输入行：若干组「字段名 + Entry（+ 单位说明）」横排。

        ★ 2026-10-23（UI/UX S5）新增，用来收敛"字段名用什么字号/颜色、Entry 要不要
          居中"这些散在各页各写一套的写法。字段名一律 `F_BODY` + **主文字色**
          （不是灰） —— 灰字会被当成"说明/状态"，而它是"要填的项的名字"。
        ⚠ **只统一写法，不改数据流方向**：可编辑输入框的值绝不进渲染表
          （UiState 铁律，轮询覆盖会打断输入），这里只建控件 + 绑 textvariable。

        fields: [(字段名, StringVar, 宽度, 单位说明或 None), ...]
        返回 (row, entries) —— entries 与 fields 一一对应。
        """
        row = self._row(parent, pady=pady)
        entries = []
        for label, var, width, tail in fields:
            tk.Label(row, text=label, bg=C_BG, fg=C_TEXT, font=F_BODY).pack(
                side='left', padx=(8, 2))
            e = tk.Entry(row, textvariable=var, width=width, font=F_BODY,
                         justify='center')
            e.pack(side='left')
            if tail:
                # 单位/格式说明虽属④说明类，但它说的是"这一格填什么" ⇒ 紧跟输入框同行
                tk.Label(row, text=tail, bg=C_BG, fg=C_SUB,
                         font=F_BODY).pack(side='left', padx=(0, 8))
            entries.append(e)
        return row, entries

    def _option_row(self, parent, label, options, var, command=None,
                    pady=(0, ROW_GAP)):
        """② 控制选项行：字段名 + Radiobutton 组（在有限集合里选一个）。

        ★ 2026-10-23（UI/UX S5）新增。样式口径在这里钉死一处：
          `font=F_BTN`、`fg=C_TEXT`、`selectcolor=C_CARD`（与全库 Radiobutton 一致，
          check_gui_style 会查"按钮/单选钮挂 F_CAPTION"）。
        """
        row = self._row(parent, pady=pady)
        if label:
            tk.Label(row, text=label, bg=C_BG, fg=C_TEXT, font=F_BODY).pack(
                side='left', padx=(6, 2))
        for val, txt in options:
            tk.Radiobutton(row, text=txt, value=val, variable=var,
                           bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                           selectcolor=C_CARD, font=F_BTN,
                           command=command).pack(side='left', padx=(0, 8))
        return row

    def _note(self, parent, text, pady=(2, SEC_PAD_Y), wraplength=560):
        """分区内说明行：统一灰小字、左对齐、可换行。"""
        lb = tk.Label(parent, text=text, bg=C_BG, fg=sem_fg('note'),
                      font=sem_font('note'), justify='left', anchor='w',
                      wraplength=wraplength)
        lb.pack(fill='x', padx=SEC_PAD_X, pady=pady)
        return lb

    def _tip(self, widget, tid, wrap=380, delay=500):
        """L3 说明层的轻量 tooltip：把长解释挂到控件上，不占版面。

        ★ 2026-11-10（说明文字分层 P0）：fun 指出"说明文字跟控件放一起很臃肿"，
          其中**定义/范围类**（永久有效、但不必常驻）最适合放这里。
        规矩：
          · **只收 TEXT ID**，不收字面量 —— 文案唯一来源仍是 `sp_uitext`；
          · 延迟 ~500 ms 出现，离开/销毁即消失；不 grab、不抢焦点、不置顶抢窗；
          · 快速划过不会叠窗口（进入前先杀掉 pending 与旧窗口）；
          · 颜色全取 `sp_style`（`C_TIP_BG/C_TIP_FG/C_TIP_LINE`），不自己配。
        ⚠ 定义型事实（如"Local 下数据头 HV 不可信"）不能只放这里 ——
          状态行必须仍有一句短的；tooltip 只放展开解释（交接书 §7.2）。
        """
        txt = sp_uitext.help(tid)
        st = {'after': None, 'win': None}

        def _kill(_e=None):
            if st['after'] is not None:
                try:
                    widget.after_cancel(st['after'])
                except Exception:                   # noqa: BLE001
                    pass
                st['after'] = None
            if st['win'] is not None:
                try:
                    st['win'].destroy()
                except Exception:                   # noqa: BLE001
                    pass
                st['win'] = None

        def _show():
            st['after'] = None
            if st['win'] is not None:
                return
            try:
                x = widget.winfo_rootx() + 10
                y = widget.winfo_rooty() + widget.winfo_height() + 4
            except Exception:                       # noqa: BLE001  控件已销毁
                return
            # ⚠ parent 必须是**真控件**（self.root）—— App 是普通对象不是 widget，
            #   传 self 会在 Toplevel 里取 .tk 时抛 AttributeError（静默炸）。
            w = tk.Toplevel(self.root)
            try:
                w.wm_overrideredirect(True)
                # 内部名字：冒烟测试/调试要靠它把 tooltip 与普通对话框区分开
                w.title('spectro-tip')
                try:
                    w.attributes('-topmost', True)
                except Exception:                   # noqa: BLE001  WM 不支持置顶
                    pass
                tk.Label(w, text=txt, bg=C_TIP_BG, fg=C_TIP_FG, font=F_CAPTION,
                         justify='left', anchor='w', wraplength=wrap,
                         bd=BORDER, relief=RELIEF, highlightthickness=0,
                         padx=PAD_X, pady=PAD_IN).pack()
                w.geometry('+%d+%d' % (x, y))
            except Exception:                       # noqa: BLE001
                # 半成品窗口必须清掉 —— 否则界面上会留一个空白小方块
                try:
                    w.destroy()
                except Exception:                   # noqa: BLE001
                    pass
                return
            st['win'] = w

        def _enter(_e=None):
            _kill()
            try:
                st['after'] = widget.after(delay, _show)
            except Exception:                       # noqa: BLE001
                pass

        widget.bind('<Enter>', _enter, add='+')
        widget.bind('<Leave>', _kill, add='+')
        widget.bind('<Destroy>', _kill, add='+')
        return widget

    def _btn(self, parent, text, cmd, primary=False, width=None,
             danger=False, side='left', font=None):
        """标准动作按钮：同一行内**同字号**；primary/danger 只用颜色区分主次。

        ★ 2026-10-23：主按钮不再用 10pt —— 同一行里 10pt/9pt 混排会被冒烟
          第 8 节判"参差"，而且视觉上高度不齐。主次靠底色，不靠字号。
        ★ width 默认按文字长度算（CJK 算 2 格）：Tk 指定 width 时**会把超长
          文字裁掉**，以前固定 14 把「波长标定（Hg 253.65）」的"波"都切了。
        ★ font 只在"主操作档但不要主色"时传 F_BTN_PRIMARY（底部暂停/中止/终止）——
          它们是启停长任务，按契约走主操作字号，但三个都不该是蓝底。
        ★ width='fit' 表示**不设 width**，由 Tk 按文字自然宽排（底部三键用）：
          默认按字符数算，10pt 下 1 单位约 17 px，三个主操作键能占掉 760 px，
          把进度与状态挤出屏幕。
        """
        if width is None:
            width = max(BTN_W, _label_units(text) + 2)
        # ★ rc53：交互三态也要有可读的前景色 ——
        #   主按钮按下时白字（不能落回系统黑字）、次级按钮悬停保持主文字色、
        #   禁用统一走说明灰（浅灰底上仍有 4.5:1）。
        kw = dict(fg=C_TEXT, activebackground=C_HOVER,
                  activeforeground=C_TEXT,
                  disabledforeground=(C_ON_PRIMARY_DISABLED if primary
                                      else C_SUB))
        if width != 'fit':
            kw['width'] = width
        if primary:
            kw.update(bg=C_PRIMARY, fg=C_ON_PRIMARY,
                      activebackground=C_PRIMARY_DOWN,
                      activeforeground=C_ON_PRIMARY)
        elif danger:
            # 悬停不把浅红底刷成灰（rc56）：危险按钮的底色语义要稳定
            kw.update(bg=C_DANGER_BG, fg=C_BAD,
                      activebackground=C_DANGER_BG, activeforeground=C_BAD)
        else:
            kw.update(bg=C_CARD)
        b = tk.Button(parent, text=text, command=cmd, font=font or F_BTN, **kw)
        b.pack(side=side, padx=(0, 6))
        return b

    # ---------- 阶段 · 测试（★ 2026-10-23 P4；★ 2026-10-24 借鉴测试四层改名）----------
    # ⚠ 代码里的标识符仍沿用 health 前缀（tab_health / _health_* / do_health_all）：
    #   它们牵动后端事件名与大量测试断言，改名成本远大于收益；
    #   **界面上一律叫「测试」**，读代码时按"health == 测试"理解即可。
    def _build_tab_health(self):
        """测试：单元 / 集成 / 系统 / 验收 四层（流程轴）+
        控制 / 数据 / 光路 / 校准 四维（报告切面，两轴正交）。只出报告不拦截。

        ★ 为什么是四层（借鉴软件测试，但按本系统适配）：
            L1 单元   = 逐个零件查（仪器参数 / 高压 / 光学件 / 标定状态），秒级；
            L2 集成   = 拼起来看通不通（AUX1→TRIGGER 回环、SCAN? 增长），约 10 s；
            L3 系统   = 真扫一遍（Hg/Ar 特征线：峰位 / FWHM / 等效狭缝 / SNR / 饱和），3~7 min；
            L4 验收   = 这次能不能开工（范围/步长/强度/基线/模式/标定 是否够用），秒级。
          ⚠ 不是照搬：软件里"验收由客户主导"，这里的"客户"是操作者本人，
            且越往下的层越慢、越动仪器 ⇒ 一键只跑前两层，L3/L4 单独点。
        ★ 结果不在页面排版：逐项结果写右侧日志（每项带来源），日志可导出存档。
        ★ 2026-11-02（fun）：**删掉「测试结果」分区** —— 后端已把逐项结果
          写进右侧日志（正常项 dev 级、异常项自动展开、汇总行直接可见），
          页面再排一遍四维/层进度/报告文本属于重复显示。现在本页只有两段：
            ① 快速测试（单元 / 集成 / 验收，秒级，动作按钮左对齐）
            ② 系统测试（参考线组 → 当前档位 → 执行快检 / 进光预检）
          结果统一看右侧日志；阶段列的状态灯仍显示「全通过 / N 项异常」。
        """
        # ★ 2026-11-09：内容已放得下（约 518/581），不再套滚动容器，
        #   避免“没有滚动条但滚轮还能滚”的困惑。
        box = tk.Frame(self.tab_health, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        # ---- ① 快速测试：单元 / 集成 / 验收（都是"秒级、不动仪器"）----
        #   ★ 2026-10-24 rc45：把原来单独的「验收测试」区并进这一行。
        #     它是 L4，但耗时与 L1/L2 同一量级 ⇒ 按**操作代价**分组，
        #     不再为它单开一个只有一行按钮的分区。
        f_act = self._section(box, '快速测试 · 秒级，只出报告')
        r1 = self._row(f_act, pady=(6, 0))
        self.btn_health_all = self._btn(r1, '跑前两层', self.do_health_all,
                                        primary=True)
        self._reg_busy_btn(self.btn_health_all, gate=self._need_sr430)
        self.btn_check = self._btn(r1, '单元测试', self.do_check)
        self._reg_busy_btn(self.btn_check, gate=self._need_sr430)
        self.btn_chain = self._btn(r1, '集成测试', self.do_chain_check)
        self._reg_busy_btn(self.btn_chain, gate=self._need_sr430)
        self.btn_accept = self._btn(r1, '▶ 验收测试', self.do_accept)
        self._reg_busy_btn(self.btn_accept)
        r2 = self._row(f_act, pady=(4, 0))
        self.lbl_hlt_last = tk.Label(r2, text='上次：未运行', bg=C_BG,
                                     fg=sem_fg('note'), font=sem_font('note'))
        self.lbl_hlt_last.pack(side='left')
        # ★ 四个词对非软件背景的人很陌生 ⇒ 每个词必须跟一句白话。
        # ★ 2026-11-10：这句是**机制说明**（结果在哪、怎么看）⇒ 挂主按钮 tooltip，
        #   不再占段底一行（交接书 §2.1："它是什么意思"→ L3）。
        self._tip(self.btn_health_all, 'test.result.help')

        # ★ 2026-11-02（fun）：结果统一看右侧日志 —— 逐项明细（正常项默认
        #   折叠为 dev 级、异常项自动展开）与汇总行都在那里；日志工具条可导出，
        #   比页面里再放一份只读报告更实用。

        # ---- ② 系统测试：真扫一遍（3~7 分钟，会动光栅）----
        # 四档预设：线越多越慢（跨 575 nm 分界还要换一次光栅，+60 s）。
        # 默认 4 线 ≈ 3 分钟 —— "快检"要真的快，全谱扫 3.5 小时不能每次都跑。
        # ★ 2026-10-24（测试分层 T3）：本区从「单色仪与光路」页归位「测试」阶段
        #   （= 系统测试）—— 拿标准灯验整条光路是测试行为，不是光路设置；
        #   与"校准"（写配置）分开，档位选择与当前档位明细一起搬了过来。
        # ★ rc45：动作行移到参数/明细**之后**，与其它页"参数 → 动作 → 说明"
        #   同一顺序；按钮不再右对齐（全站仅此两处右对齐，视觉上像另一个系统）。
        hg = self._section(box, '系统测试 · 汞灯特征峰（3~7 分钟）')
        # ---- 线组四档（★ 2026-10-23 改成单选组，不再用下拉框）----
        #   为什么换掉下拉框：Combobox 只能显示一个短标签，宽度一压就截断，
        #   "红外扩展·Ar" 和 "4 线·UV→可见" 长得完全不一样 ⇒ 选项之间看不出
        #   包含关系。单选组保留 fun 要求的「能看到每档扫哪几条线」：选中档的
        #   完整谱线清单逐条写在下方「当前档位」，选项行只留短标签 + 耗时，
        #   避免四行重复把单页顶出滚动条。
        #
        #   第四档「红外扩展·Ar」是 Ar 线不是 Hg 线 ——
        #   ① Hg 红外强线 1013.98 撞两道墙：PMT(R928) 响应截止 ≈900 nm，
        #      且 253.65×4 = 1014.61 与它只差 0.63 nm（无阶次滤光片分不清）；
        #   ② 这盏是汞氩混合灯，763~841 nm 有 4 条实测 12~23σ 的 Ar 线可用；
        #   ③ 价值在覆盖光栅 2 的闪耀区（850 nm）与 PMT 长波响应 ——
        #      这是前三个 Hg 档（≤579 nm）完全没验的维度。
        #   选线口径见 sp_peaks.AR_LINES 注释。
        self._HG_PRESETS = (
            {'key': 'hg4', 'label': u'4 线 · UV→可见', 'group': 'hg',
             'lines': (u'253.652', u'365.015', u'435.833', u'546.074'),
             'note': u'UV→可见全走一遍，全程不换光栅',
             'mins': u'约 3 分钟'},
            {'key': 'hg6', 'label': u'6 线 · 加密', 'group': 'hg',
             'lines': (u'253.652', u'313.155', u'365.015', u'404.656',
                       u'435.833', u'546.074'),
             'note': u'在 4 线基础上加密 UV 段（多 313.16 / 404.66）',
             'mins': u'约 4.5 分钟'},
            {'key': 'hg8', 'label': u'8 线 · 含红光', 'group': 'hg',
             'lines': (u'253.652', u'313.155', u'365.015', u'404.656',
                       u'435.833', u'546.074', u'576.960', u'579.066'),
             'note': u'再加红光双线 576.96/579.07（分不开 ⇒ 分辨率不够）',
             'mins': u'约 7 分钟'},
            {'key': 'ar4', 'label': u'红外扩展 · Ar', 'group': 'ar',
             'lines': (u'763.511', u'794.818', u'811.531', u'840.821'),
             'note': u'验光栅 2 闪耀区(850 nm) + PMT 长波响应；'
                     u'Ar 线只在汞氩混合灯里有',
             'mins': u'约 5 分钟'},
        )
        self._hg_preset_by_key = dict((p['key'], p) for p in self._HG_PRESETS)
        self._hg_var = tk.StringVar(value='hg4')
        # ★ rc45：参考线组 / 当前档位是**竖排**的整宽子区 —— 不要塞进横排
        #   动作行，否则会被挤成窄块、错位（2026-10-23 现场踩过）。
        f_opts = tk.LabelFrame(hg, text=u' 参考线组 ', bg=C_BG,
                                font=F_BODY_B)
        f_opts.pack(fill='x', padx=SEC_PAD_X, pady=(2, 0))
        for _i, _p in enumerate(self._HG_PRESETS):
            _rb = tk.Radiobutton(
                f_opts, text=u'%s（%s）' % (_p['label'], _p['mins']),
                value=_p['key'],
                variable=self._hg_var, command=self._on_hg_preset,
                bg=C_BG, fg=sem_fg('reg'), font=sem_font('reg'),
                activebackground=C_BG, activeforeground=sem_fg('reg'),
                indicatoron=True, anchor='w')
            _rb.grid(row=_i, column=0, sticky='w', padx=(6, 4), pady=1)
            _rb._hg_key = _p['key']            # noqa: SLF001 （给测试/事件用）
        # ---- 当前档位明细（逐条列出名称与配置 + 即将下发的指令）----
        f_det = tk.LabelFrame(hg, text=u' 当前档位 ', bg=C_BG, font=F_BODY_B)
        f_det.pack(fill='x', padx=SEC_PAD_X, pady=(2, 0))
        self.txt_hg_detail = tk.Text(
            f_det, height=6, wrap='none',
            font=sem_font('readout'), fg=sem_fg('readout'),
            bg=C_CARD, bd=0, highlightthickness=0,
            insertwidth=0, state='disabled')
        self.txt_hg_detail.pack(fill='x', padx=4, pady=3)
        # ---- 动作行：参数（线组 / 明细）在上，动作在下 ----
        # ★ 2026-10-24（测试分层 T3）：进光预检从「波长扫描」页归位到本层 ——
        #   它是"真实进光条件下连采 5 次算 CV"，本质是系统层测试，不是采集动作。
        r_hg = self._row(hg, pady=(6, 0))
        self.btn_hgcheck = self._btn(r_hg, u'▶ 执行快检', self.do_hgcheck,
                                     primary=True)
        self._reg_busy_btn(self.btn_hgcheck, gate=self._need_both)
        self.btn_precheck = self._btn(r_hg, '进光预检（连采 5 次）',
                                      self.do_precheck)
        self._reg_busy_btn(self.btn_precheck, gate=self._need_sr430)
        # ★ 必须在按钮建好之后再初始化：_on_hg_preset 会写明细 + **按档位改按钮文案**。
        #   放在按钮之前 ⇒ 按钮文案停在「▶ 执行快检」，切档时宽度还会跳一下。
        self._on_hg_preset()
        # ★ 2026-11-10：两条改成各自按钮的 tooltip —— 它们说的正是"按下去会怎样"，
        #   跟着按钮比堆在段底更容易被读到。
        self._tip(self.btn_hgcheck, 'test.system.help')
        self._tip(self.btn_precheck, 'test.hgcheck.help')


    # ---------- 标签页④：波长扫描（★ 2026-10-07 原名「扫描模式」）----------
    def _build_tab_scan(self):
        """扫描参数 + 实时曲线 + 数据导出。

        R2b：曲线从「左栏常驻」改为「扫描页内」。
        R4：接上后端扫描（do_scan 参数齐全），曲线随 tick 事件逐点长出来。
        代价：扫描中切到别的标签页看不到谱形（顶部 cps 与底部进度仍常显兜底）。
        ★ rc47：参数区定高（可滚），启动区压成两行，剩余高度全部给曲线 ——
          曲线是采集时真正要盯的东西，不能只剩最小高。
        """
        box = tk.Frame(self.tab_scan, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        # ★ P1.5：参数区可滚动；**动作行 / 估算 / 状态 + 曲线固定可见**。
        # ★ rc47：参数区**定高**（最多 SCAN_PARAMS_MAX_H），剩余空间全部给曲线 ——
        #   原来参数区 expand=True 会把余量吃光，曲线只剩最小 150 px。
        #   窗口变矮时 _fit_scan_params 会继续压缩参数区，优先保住曲线。
        top = self._scroll_region(box, height=SCAN_PARAMS_MAX_H, expand=False)
        self._scroll_inners['scan'] = top

        # ---- 框架①：扫描参数（★ 2026-09-27 简化：只要「范围 + 步长」两个输入）----
        pf = self._section(top, '扫描参数')
        # ★ 2026-11-30：折叠容器**先建好**（不 pack 就不占位）——
        #   「扫描方式」要挂进它，而那段代码在这个位置之前就写了。
        #   原来 fr_more 建在参数行之后，扫描方式只能留在常驻区，结果 678 高度下
        #   参数区（130 px）装不下 5 行（需 152 px），「暗本底」被整行裁掉。
        self.fr_more = tk.Frame(pf, bg=C_BG)

        self.var_start = tk.StringVar(value='600')
        self.var_stop = tk.StringVar(value='700')
        self.var_step = tk.StringVar(value='2')
        self.var_nrec = tk.StringVar(value='1')
        self.var_bwth = tk.StringVar(value='-1')
        self._scan_inputs = []          # 扫描中要置灰的参数输入（_scan_busy 用）

        r1 = self._row(pf, pady=(6, 0))
        for label, var, wdt in (('起始 nm', self.var_start, 7),
                                ('终止 nm', self.var_stop, 7)):
            tk.Label(r1, text=label, bg=C_BG, font=F_BODY).pack(side='left', padx=(6, 2))
            _e = tk.Entry(r1, textvariable=var, width=wdt, justify='center',
                          font=F_BODY)
            _e.pack(side='left')
            self._scan_inputs.append(_e)
            var.trace_add('write', lambda *a: self._scan_refresh_estimate())
        tk.Label(r1, text='步长 nm', bg=C_BG, font=F_BODY).pack(side='left', padx=(12, 2))
        self.cbo_step = ttk.Combobox(r1, textvariable=self.var_step, width=6,
                                     state='readonly', values=list(SCAN_STEPS),
                                     font=F_BODY)
        self.cbo_step.pack(side='left')
        self.cbo_step.bind('<<ComboboxSelected>>', lambda _e: self._scan_refresh_estimate())
        # 占位间隔（**不是文字**）：空 Frame 顶开 6 px。别再用空 Label 冒充 ——
        # 那既让人以为"这里该有句话"，又会被样式守卫当成没归位的说明文字统计。
        tk.Frame(r1, bg=C_BG, width=6, height=1).pack(side='left', padx=(6, 0))

        # ★ 2026-11-07（fun）：扫描方式 —— 单段（原行为）/ 分段（一次采集精扫多个峰）。
        #   分段时上面的「起始/终止/步长」隐藏，改由下方段表逐行填写；
        #   全局 nrec 保留为**默认值**（段行 nrec 留空 = 用它）。
        # ★ 2026-11-30：**移进「更多参数」折叠框**。常驻区只留"每次必看"的
        #   起始/终止/步长、nrec/BWTH、暗本底；分段扫描是进阶用法（默认单段），
        #   常驻会挤掉暗本底那行 —— 而暗本底选错 = 扣错本底，代价比它高。
        rm = self._row(self.fr_more, pady=(0, 0))
        tk.Label(rm, text='扫描方式', bg=C_BG, fg=C_TEXT,
                 font=F_BODY).pack(side='left', padx=(6, 2))
        self.var_segmode = tk.BooleanVar(value=False)
        self._scan_mode_radios = []
        for _val, _txt in ((False, '单段'), (True, '分段（多峰精扫）')):
            _rb = tk.Radiobutton(rm, text=_txt, value=_val,
                                 variable=self.var_segmode,
                                 bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                                 selectcolor=C_CARD, font=F_BTN,
                                 command=self._scan_mode_changed)
            _rb.pack(side='left', padx=(0, 10))
            self._scan_mode_radios.append(_rb)
            # ★ 2026-11-10：原先这行尾挂了一句 21 字的规则（升序 / 不重叠 / 不连线）
            #   ⇒ 改 tooltip；控件行只留控件与单位。
            self._tip(_rb, 'optics.seg.help')

        # ---- 分段表（单段模式下隐藏；见 _scan_mode_changed）----
        self.fr_segs = tk.Frame(pf, bg=C_BG)
        _sh = tk.Frame(self.fr_segs, bg=C_BG)
        _sh.pack(fill='x', pady=(2, 0))
        for _txt, _w in (('起始 nm', 9), ('终止 nm', 9), ('步长 nm', 9),
                         ('nrec', 6)):
            tk.Label(_sh, text=_txt, bg=C_BG, fg=C_TEXT, font=F_BODY,
                     width=_w, anchor='w').pack(side='left', padx=(6, 2))
        self.fr_seg_rows = tk.Frame(self.fr_segs, bg=C_BG)
        self.fr_seg_rows.pack(fill='x')
        _sb = tk.Frame(self.fr_segs, bg=C_BG)
        _sb.pack(fill='x', pady=(2, 0))
        self.btn_seg_add = self._btn(_sb, u'＋ 添加段', self._seg_add_row)
        self.btn_seg_add.pack_configure(padx=(6, 0))
        # ★ 2026-11-10：原先按钮右边挂了 27 字说明（段数上限 + nrec 留空 + 用途），
        #   挤在控件行里 ⇒ 只留"最多 N 段"，其余进 tooltip（同 optics.seg.help）。
        tk.Label(_sb, text=u'最多 %d 段' % MAX_SCAN_SEGS_GUI,
                 bg=C_BG, fg=sem_fg('note'), font=sem_font('note')
                 ).pack(side='left', padx=(8, 0))
        self._tip(self.btn_seg_add, 'optics.seg.help')
        self.seg_rows = []
        self._scan_r1 = r1
        self._scan_rm = rm
        self._scan_r2 = None       # 下面 r2 建好后回填（段表的插入锚点）

        # 次要行：nrec / BWTH / 存全 bin —— 默认即可（只有弱信号才需要动），不占主输入的位置
        r2 = self._row(pf, pady=(4, 0))
        self._scan_r2 = r2
        _e_nrec = None          # ⚠ 循环里赋值的局部量先置空，下面用前判空
        for label, var, wdt in (('累加 nrec', self.var_nrec, 4),
                                ('采集窗 BWTH', self.var_bwth, 4)):
            # ③ param：输入框左边的**字段名** ⇒ 与主行「步长 nm」同款（F_BODY + 主文字色）。
            #   原来是说明灰（比它右边要填的框还淡），看着像注释不像要填的项。
            tk.Label(r2, text=label, bg=C_BG, fg=C_TEXT, font=F_BODY).pack(
                side='left', padx=(6, 2))
            _e = tk.Entry(r2, textvariable=var, width=wdt, justify='center',
                          font=F_BODY)
            _e.pack(side='left')
            self._scan_inputs.append(_e)
            if label.startswith(u'累加'):
                _e_nrec = _e          # 供下方 tooltip 用（说明归到这一格）
            if label.startswith(u'采集窗'):
                # ★ 2026-11-20（I2）：A 档"窗口越大越划算"写在窗口这一格的 tooltip 里，
                #   不塞进控件行（行内只剩"最多 N 段"那种短标签，长度检查会卡）。
                self._tip(_e, 'scan.bwth.help')
            var.trace_add('write', lambda *a: self._scan_refresh_estimate())
        # ★ 2026-10-08（P2-14）：这里以前把 save_bins **写死成 0** ——
        #   后端早就支持把每点的 1024 个 bin（=1024 个时间切片）全部存下来，
        #   但界面根本传不到，等于这个能力对用户不存在。
        #   勾上后每个波长多写一行 1025 列（波长 + 1024 个 bin 计数），
        #   文件明显变大（300 点约 300×1025 个数 ≈ 3 MB）。
        self.var_bins = tk.BooleanVar(value=False)
        # ★ 2026-10-09 控件字号统一：复选框是"选项"不是"动作" ⇒ 次级按钮档；
        #   标签色也用主文字色（原来比它左边的字段名还淡，看着像不可点）
        self.chk_bins = tk.Checkbutton(
            r2, text='存全 bin（3D）', variable=self.var_bins,
            bg=C_BG, fg=C_TEXT, activebackground=C_BG,
            selectcolor=C_CARD, font=F_BTN)
        self.chk_bins.pack(side='left', padx=(12, 0))
        # ★ 2026-10-23（UI/UX S5 ·M1）：「信号弱就加大 nrec」原是紧贴复选框的同行说明，
        #   视觉上像复选框的标签 ⇒ 移到本区说明区独立成行（见下方 _note）。

        # ---- 更多参数：光栅策略 / 备注默认收起（P1 简化）----
        self.var_more = tk.BooleanVar(value=False)
        r_more = self._row(pf, pady=(3, 0))
        self.chk_more = tk.Checkbutton(
            r_more, text='更多参数（扫描方式 / 光栅策略）', variable=self.var_more,
            command=self._scan_more_toggled, bg=C_BG, fg=C_TEXT,
            activebackground=C_BG, selectcolor=C_CARD, font=F_BTN)
        self.chk_more.pack(side='left', padx=(6, 0))
        self._scan_more_anchor = r_more

        # ★ 2026-10-07 暗本底与扫描分离：暗本底不再每次扫描都重采。
        #   默认「用已存基线」= 读 暗本底基线.json（点「暗本底基线」测一次即可长期复用）。
        #   换光源 / 换高压 / 动过光路后，选「现场重采」对齐一次，或回校准页重测基线。
        self.var_bg = tk.StringVar(value='none')
        # ★ 2026-10-23（UI/UX S5）：改用 ② 控制选项行助手 `_option_row`
        #   （字段名 + Radiobutton 组的样式口径收在一处，各页不再各写一套）。
        self._option_row(pf, '暗本底',
                         (('scan', '扣扫描基线'), ('fixed', '扣定波长基线'),
                          ('none', '不扣')),
                         self.var_bg, command=self._scan_refresh_estimate,
                         pady=(4, 0))

        # ★ 2026-10-23（UI/UX S2）：「测基线」的两个按钮已收口到「连接与高压」页
        #   —— 测基线是**仪器状态**动作（随高压/增益变），不是采集参数；
        #   本页只留"用哪条基线"的选择（var_bg 三档）。测基线请去「仪器模块 → 连接与高压」。
        # ② reg：基线是**上次某个时刻留下来的**实测值、可能过时 ⇒ 归"登记"类，
        #   必须能看到是什么时候记的（措辞也统一成"登记于"，与同类的出口缝刻度一致）
        # ★ 2026-10-23：登记提示**单独一行** —— 它的文字随基线状态变化，
        #   最长的说法（扫描基线 + 定波长均值同日）和按钮挤一行会超宽。
        r2e = self._row(pf, pady=(1, 0))
        self.lbl_bg_note = tk.Label(r2e, text='', bg=C_BG, fg=sem_fg('reg'),
                                 font=sem_font('reg'))
        self.lbl_bg_note.pack(anchor='w')
        # ★ 2026-10-10（fun 要求）：波长扫描页的「光栅策略」预设置 —— 两种模式。
        #   ① 不换光栅：全程沿用当前片（= 旧行为）
        #   ② 按波长自动换：λ ≤ 分界用光栅 1、λ > 分界用光栅 2，**扫描中途自动切一次**，
        #      并在分界处插入 1 个重叠点（同波长两片各测一次）供两段归一化拼接。
        #   ⚠️ 代价必须写在界面上：切一次 +56~62 s；两段效率口径不同，分界处有台阶。
        r2g = self._row(self.fr_more, pady=(0, 0))
        tk.Label(r2g, text='光栅策略', bg=C_BG, fg=C_TEXT,
                 font=F_BODY).pack(side='left', padx=(6, 2))
        self.var_grswitch = tk.BooleanVar(value=False)   # False=不换（默认）；True=按波长自动换
        for _val, _txt in ((False, '不换光栅'), (True, '按波长自动换')):
            tk.Radiobutton(r2g, text=_txt, value=_val, variable=self.var_grswitch,
                           bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                           selectcolor=C_CARD, font=F_BTN,
                           command=self._scan_refresh_estimate
                           ).pack(side='left', padx=(0, 8))
        tk.Label(r2g, text='分界', bg=C_BG, fg=C_TEXT,
                 font=F_BODY).pack(side='left', padx=(4, 2))
        # ③ param：分界波长是**要填的可变参数**；预填模型交叉点（两片闪耀波长中值）
        self.var_grcross = tk.StringVar(value='%.1f' % grating_cross_nm())
        _e_gc = tk.Entry(r2g, textvariable=self.var_grcross, width=7,
                         justify='center', font=F_BODY)
        _e_gc.pack(side='left')
        self._scan_inputs.append(_e_gc)
        self.var_grcross.trace_add('write', lambda *a: self._scan_refresh_estimate())
        # ★ 2026-11-30：分界规则（≤ 用光栅 1 / > 用光栅 2）是**定义**，
        #   按 §十三 属于 L3 ⇒ 收进 sp_uitext 挂 tooltip；控件行只留单位。
        tk.Label(r2g, text='nm', bg=C_BG, fg=sem_fg('note'),
                 font=sem_font('note')).pack(side='left', padx=(4, 0))
        self._tip(_e_gc, 'scan.grcross.help')

        # 光栅匹配提示：光栅**选择**在「单色仪与光路」模块（转塔是它的物理归属），
        # 这里只做匹配检查 —— 不匹配就黄字提醒"该去换片了"，不代替用户切。
        r2b = self._row(pf, pady=(2, 0))
        # ⑥ note 作底；一旦有结论就由 _scan_refresh_grating 覆盖成 C_OK / C_WARN ——
        #   这是**三态状态行**（属日志色系），与「连接与高压」页 lbl_hv_state 同一处理。
        # ★ rc46：必须换行 —— 不匹配时的长句原来一行 785 px（视口约 600），
        #   在工控机上会被右边缘直接切掉。wraplength 与 _note 同宽。
        self.lbl_gr_note = tk.Label(r2b, text='', bg=C_BG, fg=sem_fg('note'),
                                    font=sem_font('note'), justify='left',
                                    anchor='w', wraplength=560)
        self.lbl_gr_note.pack(anchor='w', fill='x')

        # ★ 2026-10-13（fun 要求）：把**各步长档的每步耗时**写进面板说明。
        #   为什么单独一行：选步长时真正要回答的是"这一步要多久、总共多久"。
        #   每点耗时由采集参数算出来（不写死数字），随 nrec / BWTH 变化自动刷新；
        #   0.01 nm 档的物理代价（标定精度 0.1 nm 级、总耗时以小时计）也一并写明 ——
        #   按 CONTRIBUTING 铁律 18，给出步长就要同时给出它的真实分辨率，不报虚假精度。
        r2t = self._row(pf, pady=(2, 0))
        self.lbl_step_time = tk.Label(r2t, text='', bg=C_BG, fg=sem_fg('note'),
                                      font=sem_font('note'), justify='left')
        self.lbl_step_time.pack(anchor='w')

        # ★ 2026-11-30：备注行**已上移到「启动与状态」卡片顶部**（见下方 f_run）。
        #   原因：参数区在 1280×678 下可视 130 px、内容需约 156 px，备注整行落在
        #   滚动视口之外、默认看不见 —— 与 2026-11-12 定的"别藏起来，会漏填"直接
        #   冲突。滚动区只留"改了要重算/重扫"的参数，备注跟启动按钮同区。

        # ★ 2026-11-10：nrec 那句说明改成输入框 tooltip（交接书 §3 P1 点名的一条），
        #   参数区末尾不再留说明行 —— 曲线多一格高度。
        if _e_nrec is not None:
            self._tip(_e_nrec, 'scan.nrec.help')

        # ★ rc46：动作 / 估算 / 状态收进一个「启动与状态」分区。
        # ★ rc47：整块再压缩成两行 —— 按钮 + 估算同一行、状态一行；
        #   进光预检提示并进参数区末尾的说明。启动区每省 1 px，曲线就多 1 px。
        f_run = self._section(box, '启动与状态')
        # ★ 2026-11-30：备注移到这里（原在参数区末尾，678 高度下被滚出视口）。
        #   语义本来是"启动前最后一步"，跟「开始扫描」放同一个卡片最贴切；
        #   参数区只留"改了要重算/重扫"的东西。
        r2n = self._row(f_run, pady=(6, 0))
        tk.Label(r2n, text='备注', bg=C_BG, fg=C_TEXT,
                 font=F_BODY).pack(side='left', padx=(6, 2))
        self.var_scan_note = tk.StringVar(value='')
        _e_note = tk.Entry(r2n, textvariable=self.var_scan_note, width=20,
                           font=F_BODY)
        _e_note.pack(side='left')
        self._scan_inputs.append(_e_note)
        # ⑥ note：只写**后果**（≤6 字，L1 预算内）——"填什么"进 tooltip
        tk.Label(r2n, text='进文件名', bg=C_BG,
                 fg=sem_fg('note'), font=sem_font('note')).pack(
            side='left', padx=(4, 0))
        self._tip(_e_note, 'scan.fname.help')

        r3 = self._row(f_run, pady=(4, 0))
        self.btn_scan = self._btn(r3, '▶ 开始扫描', self.do_scan_start,
                                  primary=True)
        self._reg_busy_btn(self.btn_scan, gate=self._need_both)      # 开始键：任何任务忙/缺设备就置灰
        # ★ 2026-11-11（P0）：断点续扫入口。以前中止后的日志一直让用户"用断点
        #   续扫（把同一个 CSV 作为 resume_from）"，但界面上根本没有这个入口 ——
        #   后端能力在、GUI 从不发 resume 参数，用户只能整段重扫，目录里多一份
        #   完整数据。这里补一个入口：点击时自己找"上一份没跑完的主数据"，
        #   从**它的文件头**还原参数再发一个 resume 命令（不做 120ms 轮询读盘）。
        self.btn_scan_resume = self._btn(r3, '↻ 续扫', self.do_scan_resume)
        self._reg_busy_btn(self.btn_scan_resume, gate=self._need_both)
        # ⑤ derived：点数 / 估算耗时 / 等效扫速都是**算出来的**，不是仪器给的
        #   ⇒ 走派生样式 + 「→ 」前缀（颜色会失真，前缀不会）
        self.lbl_scan_est = tk.Label(r3, text='', bg=C_BG, fg=sem_fg('derived'),
                                     font=sem_font('derived'))
        self.lbl_scan_est.pack(side='left', padx=(12, 0))
        # ★ 2026-10-22（S2，方案《状态控制入口收口方案_20261022》）：暂停/中止/
        #   终止三个运行中控制按钮**移出本页**—— 底部状态栏是唯一入口
        #   （_task_control 唯一分派 + _apply_task_controls 管态与文案）。
        # ★ 2026-10-24（T3）：进光预检按钮归位「测试」阶段，本页只留交叉引用 note。

        # ★ rc54：状态行只在底部常驻栏显示 —— 本页原先又画了一份同样的文字，
        #   同一事实两个出口；删掉后本页少一行，空间让给曲线。
        self.var_scan_state = tk.StringVar(value='未扫描。')

        # ---- 框架②：扫描曲线（吃掉剩余空间；右下角开亮峰表）----
        self._build_curve(box, expand=True,
                          footer_btn=(u'亮峰表…', self._open_peak_table))
        # ★ rc47：按"先保曲线"分配高度 ——
        #   参数区 = 可用高 − 启动区 − 曲线最小块 − 间距，夹在 [MIN, MAX]。
        #   窗口变高时多出来的全给曲线；变矮时先压参数区，不让曲线被挤没。
        def _fit_scan_params(_e=None):
            try:
                _avail = ((_e.height if _e is not None
                           else self.tab_scan.winfo_height()) - 2 * PANE_PAD)
                _used = (f_run.winfo_reqheight() + self.curve_box.winfo_reqheight()
                         + 2 * SEC_GAP)
                _h = max(SCAN_PARAMS_MIN_H,
                         min(SCAN_PARAMS_MAX_H, int(_avail - _used)))
                if int(top.master.cget('height')) != _h:
                    top.master.configure(height=_h)
            except Exception:                # noqa: BLE001  控件未建好/关窗中
                pass
        self._scan_fit_params = _fit_scan_params      # 供冒烟直接验"先保曲线"的夹取
        self.tab_scan.bind('<Configure>', _fit_scan_params, add='+')
        self.root.after_idle(_fit_scan_params)

    # ---------- 曲线框（扫描页 / 时间扫描页 / 监测页共用） ----------
    def _build_curve(self, parent, src='scan', title=' 扫描曲线 ',
                     tip='暂无数据 —— 点「开始扫描」后在此逐点绘制',
                     info0='最近点 —　峰值 —　进度 —',
                     expand=True, footer_btn=None):
        """曲线框：画布**填满本页剩余空间**（最小 CURVE_MIN_H）。

        ★ 用 height=最小高 + expand=True，而不是固定高：固定高会把"扫描页自然高度"顶起来，
          窗口 678 px 时反而装不下（实测固定 320 会让 root 需求高到 720 px）。
          改成弹性后，工控机上曲线实际能拿到约 340 px。

        ★ 2026-09-29：src 参数化 —— 时间扫描页复用同一套画布/绘制代码，
          只是 x 轴从"波长 nm"换成"时间 s"，不复制一份绘制逻辑。
        ★ 2026-10-21：src='mon'（光路监测）—— 第三份曲线，x 仍是时间，
          但用**专用画布**（监测是连续不断的，不与时间扫描共用，见 _curve_src）。
        """
        box = tk.LabelFrame(parent, text=title, bg=C_BG, font=F_EMPH_B)
        box.pack(fill='both', expand=expand, pady=(0, 2))
        cv = tk.Canvas(box, height=CURVE_MIN_H, bg=C_CARD, bd=1, relief='solid',
                       highlightthickness=0)
        cv.pack(fill='both', expand=True, padx=6, pady=(4, 2))
        # 占位提示：画第一帧时删掉
        ph = cv.create_text(10, CURVE_MIN_H // 2 - 10, anchor='w', fill=C_SUB,
                            font=F_CAPTION, text=tip)
        cv.bind('<Configure>', lambda _e, s=src: self._curve_configured(s))
        cv.bind('<Motion>', lambda e, s=src: self._curve_motion(e, s))
        cv.bind('<Leave>', lambda _e, s=src: self._curve_hover_off(s))
        # ★ rc51：框选放大（左键拖出波段 → 只缩横轴，纵轴随可见数据重算）
        self._curve_base_title[src] = title
        cv.bind('<ButtonPress-1>', lambda e, s=src: self._zoom_press(e, s))
        cv.bind('<B1-Motion>', lambda e, s=src: self._zoom_drag(e, s))
        cv.bind('<ButtonRelease-1>', lambda e, s=src: self._zoom_release(e, s))
        cv.bind('<Double-Button-1>', lambda e, s=src: self._zoom_reset(e, s))
        cv.bind('<Button-3>', lambda e, s=src: self._zoom_reset(e, s))

        var_info = tk.StringVar(value=info0)
        # ① readout：这一行是**实测值**（最近点 / 峰值 / 已画点数）⇒ 等宽 + 主文字色，
        #   否则数字一跳整行左右晃（与顶部主读数同一处理）
        # ★ rc50：footer_btn=(文字, 回调) 时把按钮放在信息行右侧（不额外占高度）。
        if footer_btn:
            _fr = tk.Frame(box, bg=C_BG)
            _fr.pack(fill='x', padx=8, pady=(0, 4))
            # ★ 按钮先放左边：信息行再长也不会把按钮挤出可视区。
            self.btn_peaks = self._btn(_fr, footer_btn[0], footer_btn[1])
            # ★ 2026-11-09：分段扫描的「段视图」——全范围会把 1 nm 精扫窗压成
            #   不可见；选某段即把横轴收到该段（复用框选放大的 st.view），
            #   「跟随当前段」在扫描中自动跟到正在扫的那段。
            if src == 'scan':
                # ★ 2026-11-11（P0-D）：「对比上次」——把同目录上一份扫描画成
                #   细灰虚线垫底。默认关闭；只画不改，关掉即可复原。
                self.var_cmp = tk.BooleanVar(value=False)
                tk.Checkbutton(_fr, text=u'对比上次',
                               variable=self.var_cmp, command=self._cmp_toggle,
                               bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                               selectcolor=C_CARD, font=F_BTN).pack(
                    side='right', padx=(6, 0))
                self.var_segfollow = tk.BooleanVar(value=False)
                tk.Checkbutton(_fr, text=u'跟随',
                               variable=self.var_segfollow, bg=C_BG,
                               fg=C_TEXT, activebackground=C_BG,
                               selectcolor=C_CARD, font=F_BTN).pack(
                    side='right', padx=(6, 0))
                self.cbo_segview = ttk.Combobox(
                    _fr, state='readonly', width=13, font=F_BODY,
                    values=[u'总览'])
                self.cbo_segview.current(0)
                self.cbo_segview.pack(side='right', padx=(6, 0))
                self.cbo_segview.bind('<<ComboboxSelected>>',
                                      self._scan_seg_view_changed)
                tk.Label(_fr, text=u'段', bg=C_BG, fg=C_TEXT,
                         font=F_BODY).pack(side='right')
            tk.Label(_fr, textvariable=var_info, bg=C_BG, fg=sem_fg('readout'),
                     font=sem_font('readout'), anchor='w').pack(
                side='left', fill='x', expand=True)
        else:
            tk.Label(box, textvariable=var_info, bg=C_BG, fg=sem_fg('readout'),
                     font=sem_font('readout'), anchor='w').pack(
                fill='x', padx=8, pady=(0, 4))

        if src == 'tscan':
            self.tscan_box = box
            self.tscan_canvas = cv
            self.tscan_placeholder = ph
            self.var_tscan_curve_info = var_info
        elif src == 'mon':
            # ★ 2026-10-21：光路监测曲线（x = 时间）。**专用画布**，不与时间扫描
            #   共用 —— 两者都是"计数率 vs 时间"，但监测是连续不断的（时间无限），
            #   共用一个画布会出现"切页就看到另一边在画"的混乱。
            self.mon_box = box
            self.mon_canvas = cv
            self.mon_placeholder = ph
            self.var_mon_curve_info = var_info
        else:
            self.curve_box = box
            self.curve_canvas = cv
            self.curve_placeholder = ph
            self.var_curve_info = var_info

    def _curve_state(self, src='scan'):
        """返回该源的曲线状态对象（sp_curve.CurveState 实例）。"""
        if src == 'tscan':
            return self.tscan_state
        if src == 'mon':
            return self.mon_state
        return self.scan_state

    def _curve_src(self, src='scan'):
        """曲线数据源表：一页一份（画布 / 数据点 / x 轴范围 / 轴标签）。

        ★ 两页共用同一套绘制代码（_curve_layout / _curve_redraw / _curve_plot_svg），
          差别只在这张表里 —— 加第三种曲线时也只需要加一行。
        ★ pts / rng / st 都从 CurveState 实例取（不再散在 App 上）。
        """
        st = self._curve_state(src)
        if src == 'tscan':
            return dict(src='tscan', st=st,
                        cv=getattr(self, 'tscan_canvas', None),
                        pts=st.pts, rng=st.range,
                        xlabel='时间 (s)', xfmt='%.1f s',
                        ph='tscan_placeholder',
                        info=getattr(self, 'var_tscan_curve_info', None))
        if src == 'mon':
            return dict(src='mon', st=st,
                        cv=getattr(self, 'mon_canvas', None),
                        pts=st.pts, rng=st.range,
                        xlabel='时间 (s)', xfmt='%.1f s',
                        ph='mon_placeholder',
                        info=getattr(self, 'var_mon_curve_info', None))
        return dict(src='scan', st=st,
                    cv=getattr(self, 'curve_canvas', None),
                    pts=st.pts, rng=st.range,
                    xlabel='波长 (nm)', xfmt='%.2f nm',
                    ph='curve_placeholder',
                    info=getattr(self, 'var_curve_info', None))

    def _curve_configured(self, src='scan'):
        """画布尺寸变化 → 重画（占位文字也在这里居中）。"""
        try:
            S = self._curve_src(src)
            cv = S['cv']
            ph = getattr(self, S['ph'], None)
            if cv is not None and ph is not None:
                w = cv.winfo_width()
                cv.coords(ph, max(10, w // 2), max(20, cv.winfo_height() // 2))
            self._curve_redraw(src)
        except Exception:                    # noqa: BLE001
            pass

    # ================= 本次实际高压（Local 手动增压登记）=================
    def _hv_manual_from_field(self, raw=None):
        """读界面文本框里的「面板实际高压」 → (ok, 值 V, 错误串)。

        纯粹的值读取与校验（不读模式）—— 因为"切换到 Local"那一刻新模式
        还没落盘，不能靠 acq_mode_strict() 判断该不该问。

        ★ 2026-10-21：校验规则收敛到 `sp_uistate.hv_field_check`（唯一来源）——
          这里只负责"把控件里的原文取出来交过去"。以前三处各写一份 float()
          转换加判断，漏改一处就会出现"这边拒了、那边收了"的自相矛盾。
        """
        if raw is None:
            try:
                raw = self.var_hv_manual.get()
            except Exception:                       # noqa: BLE001
                raw = ''
        return sp_uistate.hv_field_check(raw)

    def _do_confirm_hv_manual(self):
        """「确认默认值」按钮：校验文本框 → 落盘 → 回显。

        ★ 落盘的意义：这个值就是数据头里的 HV 与基线条件核对的依据
          （Local 下程序读不到实测，只能靠人登记）。点一下让它有据可查，
          而不是"界面上看着有、盘上没有"。
        """
        ok, fv, err = self._hv_manual_from_field()
        if not ok:
            # ★ 2026-10-21：原因不再瞬时写进回显行（下一帧就被渲染刷掉，
            #   还会让"回显"有两个来源）。现在：日志记原因，
            #   回显行由 sp_uistate 按同一份校验规则**自己**显示"为什么不能登记"。
            self._log(u'实际高压登记失败：%s —— Local 手动增压请填面板读数（例 -1000）'
                      % err, 'issue')
            return False
        try:
            self.var_hv_manual.set('%g' % fv)
        except Exception:                           # noqa: BLE001
            pass
        self._hv_manual_last = '%g' % fv
        _wrote = False
        try:
            _okp, _vp, _mp = sp_optics.set_hv_manual(fv)
            _wrote = bool(_okp)
            if not _okp:
                self._log(u'实际高压写盘失败：%s' % u'；'.join(_mp), 'warn')
        except Exception as _e:                     # noqa: BLE001
            self._log(u'实际高压写盘失败：%r' % (_e,), 'warn')
        self._log(u'已确认默认值：实际高压 %.0f V（Local 手动增压）→ 写进数据头、'
                  u'参与基线条件核对%s' % (fv, u'' if _wrote else
                                    u'（⚠ 写盘失败，仅本次会话有效）'), 'ok')
        # ★ 落盘/失败都会改变事实 ⇒ 重刷一次（回显行会自己反映"已落盘"还是"未确认"）
        self._sync_hv_mode(save=False)
        return True

    def _is_local_mode(self):
        """当前「增压方式」是不是 Local（面板电位器手动）→ bool。

        ★ 单一判据：界面显示口径、高压按钮置灰、AUX2 换算要不要信，都问这一个函数。
          以前各处自己拼 `var_hvmode.get() == 'local'`，漏一处就会出现
          "这边按 Local 显示、那边按 Remote 判"的自相矛盾。
        """
        try:
            return (self.var_hvmode.get() or '').strip().lower() == 'local'
        except Exception:                           # noqa: BLE001  控件未建好时按"不是"处理
            return False

    # ================= 显示口径：事实快照 → 渲染表 =================
    # ★ 2026-10-21（P1 试点）：「高压 + 工作模式」区的显示全部收敛到这里。
    #   以前这段散在 _sync_hv_mode / _sync_hv_manual_ui / _refresh_hv_warn /
    #   _fill_sr430 四处，各自算一遍"当前高压是多少"、各自 configure ——
    #   于是出现 Local 下拿 AUX2 换算当高压显示的 bug（面板 −1000 V 显示成 0 V）。
    #   现在：事实只收集一次，显示全由 sp_uistate 的纯函数决定。
    _HV_REGION_ORDER = ('lbl_aux2', 'lbl_hv_state', 'lbl_hv_manual',
                        'lbl_mode_reg', 'lbl_mode_note',
                        'ent_hv_manual', 'btn_hv_manual')
    # P2：光学件区的三个只读标签（可编辑输入框的值不走渲染表，见 sp_uistate 头部）
    _OPTICS_REGION_ORDER = ('lbl_gr_note', 'lbl_wl_cal', 'lbl_exit_calc')
    # P3：状态区。var_bottom_mode 是 **textvariable**（Label 用 textvariable
    #   绑定、样式与文本不同）⇒ 写它用 .set()，不能 config(text=)（会打架）。
    _STATUS_REGION_ORDER = ('lbl_bg_note', 'lbl_bottom_state', 'var_bottom_mode')
    # P4：「SR430 配置」页同步灯（★ 2026-10-23 UI/UX S4：顶栏 4 盏灯已删，
    #   本表只剩这一盏；断开时它照样作废，不能留"上次连接时"的历史值）。
    #   link_on=None（还没连过）时渲染表返回空表 ⇒ 一个控件都不写。
    _SR_STATE_REGION_ORDER = ('lbl_sr_state',)
    # ★ 2026-10-23（UI/UX S4）新增：顶栏读数区（高压读数 + 断开时整行退场）。
    #   只写 fg，不动 text —— cps/峰值/nm 是实时数值流，命令式写、不进渲染表。
    #   ★ 2026-10-24（T6）：删 lbl_read（物理量小字行）；新增 lbl_wl（当前 nm）。
    _TOPBAR_REGION_ORDER = ('lbl_cps', 'lbl_sub', 'lbl_wl', 'lbl_hv_read')
    # P4：三页导出回执灯（状态与瞬时回执叠在同一控件，回执优先）。
    # ★ 2026-10-23（UI/UX S6）：删掉 lbl_export / lbl_tscan_export / lbl_mon_export ——
    #   导出收拢到独立页后这三个控件不存在了，留在表里只是死键（调用方 getattr 取不到就跳过）。
    _EXPORT_REGION_ORDER = ('lbl_export_type_note', 'lbl_export_hub')
    # P3：阶段灯 + 序号徽标（★ S4：bad 时序号也变红）+ 当前阶段的一句话明细
    #   ⚠ 序号徽标的常态色（选中/未选中）也由渲染表写，_switch_stage 不再设 fg。
    _STAGE_REGION_ORDER = ('lbl_stg_instruments', 'lbl_stg_workmode',
                           'lbl_stg_health', 'lbl_stg_acquire',
                           'lbl_stg_export', 'lbl_stg_maintain',
                           'lbl_idx_instruments', 'lbl_idx_workmode',
                           'lbl_idx_health', 'lbl_idx_acquire',
                           'lbl_idx_export', 'lbl_idx_maintain',
                           'lbl_stage_detail')
    # P4：测试页只保留「上次运行」一行 —— 结果明细统一写右侧日志（2026-11-02）

    def _ui_state(self):
        """汇集全部显示区的事实 → sp_uistate.UiState。

        ★ 事实**只在这里收集一次**；显示决策全在 sp_uistate.render_* 里。
          加新显示元素 ⇒ 在这里加一个字段 + 在渲染表里加一行，
          不要再回到"各处直接 configure"的老路上去。

        ★ P2 注意：这里**不读盘**（120 ms 一次不能读文件）。三个读盘的事实
          （波长标定状态、登记时间戳、两类暗本底基线）由各自的变化点刷新进缓存字段：
            _wl_cal_state/_wl_cal_err ← _sync_wl_cal（构建时、optics 下发后）
            _mode_reg_ts            ← _refresh_reg_ts（模式登记、出口缝登记后）
            _bg_fixed/_bg_scan      ← _refresh_bg_note（构建时、基线测完后）
          扫描参数经 _scan_params() 解析（纯计算，不碰盘）。
        ★ P4：连接/仪器状态与导出回执同样是**事件推来的事实**，存在实例字段里
          （_link_on/_stat_*/_exp_*），这里原样搬进快照，不重新推断。
        """
        def _var(name, fallback):
            v = getattr(self, name, None)
            if v is None:
                return fallback
            try:
                return v.get()
            except Exception:                       # noqa: BLE001  控件已销毁
                return fallback

        try:
            _t, _h = (sp_optics.acq_mode() if sp_optics is not None
                      else ('B', 'remote'))
        except Exception:                           # noqa: BLE001
            _t, _h = 'B', 'remote'
        _reg = None
        if sp_optics is not None:
            try:
                _reg = sp_optics.get_hv_manual()
            except Exception:                       # noqa: BLE001
                _reg = None
        # ---- P2：扫描参数（start/stop/gr_switch；None = 没填好，渲染时不置评）----
        _p, _err = None, True
        try:
            _p, _err = self._scan_params()
        except Exception:                           # noqa: BLE001
            _p, _err = None, True
        # ---- P3：底部状态行跟哪条流水（当前页签）----
        _tab = 'scan'
        try:
            _sel = self.nb.select()
            if _sel == str(self.tab_tscan):
                _tab = 'tscan'
            elif _sel == str(getattr(self, 'tab_mon', None)):
                _tab = 'mon'
            elif _sel == str(self.tab_scan):
                _tab = 'scan'
            else:
                # 非采集页（仪器/工作模式/导出/维护）→ 底部不摆"波长扫描"
                _tab = 'none'
        except Exception:                           # noqa: BLE001  控件未建好
            _tab = 'scan'
        # ★ 2026-10-23 P2：光路监测有独立页 ⇒ 底部状态行也要跟它，
        #   否则切到监测页底部还写着「波长扫描」（张冠李戴）。
        try:
            if getattr(self, 'monitoring', False):
                _mon_txt = u'监测中…'
            elif self.mon_rows:
                _mon_txt = u'监测已停止（%d 点' % len(self.mon_rows)
                if getattr(self, '_mon_drops', 0):
                    _mon_txt += u'，丢弃 %d' % self._mon_drops
                _mon_txt += u'）'
            else:
                _mon_txt = u'未监测'
        except Exception:                           # noqa: BLE001
            _mon_txt = ''
        return sp_uistate.UiState(
            hv_mode=_var('var_hvmode', _h),
            trig_mode=_var('var_trig', _t),
            hv_disk=_reg,
            hv_field_raw=_var('var_hv_manual', ''),
            aux2=getattr(self, '_sr_aux2', ''),
            hv_meas=getattr(self, '_sr_hv', None),
            reg_ts=getattr(self, '_mode_reg_ts', ''),
            gr_raw=_var('var_gr', ''),
            scan_start=(_p.get('start') if (not _err and _p) else None),
            scan_stop=(_p.get('stop') if (not _err and _p) else None),
            gr_switch=(float(_p.get('gr_switch') or 0.0) if (not _err and _p) else 0.0),
            wl_cal_state=getattr(self, '_wl_cal_state', None),
            wl_cal_err=getattr(self, '_wl_cal_err', ''),
            exit_raw=_var('var_exit', ''),
            exit_reg_ts=getattr(self, '_mode_reg_ts', ''),
            bg_sub=_var('var_bg', 'none'),
            bg_fixed=getattr(self, '_bg_fixed', None),
            bg_scan=getattr(self, '_bg_scan', None),
            scan_state_text=_var('var_scan_state', ''),
            tscan_state_text=_var('var_tscan_state', ''),
            mon_state_text=_mon_txt,
            bottom_tab=_tab,
            link_on=getattr(self, '_link_on', None),
            link_note=getattr(self, '_link_note', ''),
            sr430_on=getattr(self, '_stat_sr430', False),
            sham_on=getattr(self, '_stat_sham', False),
            sham_err=getattr(self, '_stat_sham_err', ''),
            hv_live=getattr(self, '_sr_hv', None),
            hv_known=getattr(self, '_sr_hv_known', False),
            sr_dirty=getattr(self, 'sr_dirty', False),
            sr_synced=getattr(self, '_sr_synced', False),
            connecting=getattr(self, '_stat_connecting', False),
            connect_stage=getattr(self, '_stat_connect_stage', None),
            sr430_err=getattr(self, '_stat_sr430_err', None),
            hv_at_disconnect=getattr(self, '_stat_hv_at_disconnect', None),
            disconnected=getattr(self, '_stat_disconnected', False),
            exp_scan=getattr(self, '_exp_scan', None),
            exp_flash_scan=getattr(self, '_exp_flash_scan', ''),
            exp_tscan=getattr(self, '_exp_tscan', None),
            exp_flash_tscan=getattr(self, '_exp_flash_tscan', ''),
            exp_mon=getattr(self, '_exp_mon', None),
            exp_flash_mon=getattr(self, '_exp_flash_mon', ''),
            export_src=_var('var_export_src', 'scan'),
            data_avail=dict(getattr(self, '_data_avail', {})),
            scan_active=bool(getattr(self, 'scan_active', False)),
            tscan_active=bool(getattr(self, 'tscan_active', False)),
            mon_on=bool(getattr(self, 'monitoring', False)),
            active_stage=getattr(self, '_active_stage_key', 'instruments'),
            health_items=list(getattr(self, '_chk_items', [])),
            health_ts=dict(getattr(self, '_health_ts', {})),
            health_check=getattr(self, '_health_check', None),
            health_chain=getattr(self, '_health_chain', None),
            health_hg=getattr(self, '_health_hg', None),
            health_accept=getattr(self, '_health_accept', None))

    def _paint_region(self, want, order):
        """把 `render_*` 返回的快照按 name 列表刷到控件上（幂等，差异缓存在调用方）。

        ★ 2026-11-19（P2）：这段 14 行原本在 8 个 `_render_*` 里各抄一份
          （hv / optics / status / sr_state / topbar / export / stage / instr_switch），
          其中只有 `_render_status_region` 多一个 StringVar 分支。收成一处：
          `var_` 前缀的控件是 `tk.StringVar`（要 `.set()`，`config` 不认），
          其余按 (text, fg, state) 三项刷新；`None` 表示"这一项不动"。
          差异缓存（`want == 上次快照就 return`）仍留在各调用方 —— 那是各区的语义。
        """
        for name in order:
            spec = want.get(name)
            w = getattr(self, name, None)
            if spec is None or w is None:
                continue
            text, fg, stt = spec
            try:
                if name.startswith('var_'):
                    # textvariable：set 而非 config
                    if text is not None:
                        w.set(text)
                    continue
                # ★ 2026-11-30：三项合并成**一次** config。
                #   原来 text / fg / state 各 config 一次 = 每个控件 3 次 Tcl 调用，
                #   而启动耗时 91% 都在这类调用上（cProfile：1493 次 tkapp.call
                #   占 654 ms）。合并后同样的效果，调用数降到 1/3。
                #   ⚠ 只放**非 None** 的项：None 的语义是"这一项不动"。
                kw = {}
                if text is not None:
                    kw['text'] = text
                if fg is not None:
                    kw['fg'] = fg
                if stt is not None:
                    kw['state'] = stt
                if kw:
                    w.config(**kw)
            except Exception:                   # noqa: BLE001  控件已销毁（关窗中）
                pass

    def _render_hv_region(self):
        """按 UiState 快照统一刷新「高压 + 工作模式」区（幂等，只在变化时写控件）。

        ★ 与 `_apply_busy_ui` 同一套机制：快照 → 渲染表 → 差异缓存。
          `_drain` 里每 120 ms 兜底刷一次，状态变化处再立刻调一次 ——
          这样"忘了在某个事件里补一句刷新"不会再让界面停在旧值上。
        """
        try:
            want = sp_uistate.render_hv_mode_region(self._ui_state())
        except Exception as e:                      # noqa: BLE001
            # 渲染出错也不能拖死心跳（_drain 的 after 链是界面的命脉）
            try:
                self._log(u'高压区渲染异常：%r' % (e,), 'err')
            except Exception:                       # noqa: BLE001
                pass
            return
        if want == self._hv_region_state:
            return                                  # 没变化 ⇒ 一个字节都不写
        self._hv_region_state = want
        self._paint_region(want, self._HV_REGION_ORDER)

    def _render_optics_region(self):
        """按 UiState 快照统一刷新「单色仪与光路」+ 扫描页光栅提示（幂等）。

        ★ 与 _render_hv_region 同一套机制。轮询兜底在这里有个**顺手修掉的真漏刷**：
          光栅下拉 var_gr 没有 trace —— 用户在「单色仪与光路」页换片后，
          扫描页的匹配提示以前停在旧值上（只在扫描参数 trace 时才顺带刷）。
        """
        try:
            want = sp_uistate.render_optics_region(self._ui_state())
        except Exception as e:                      # noqa: BLE001
            try:
                self._log(u'光学件区渲染异常：%r' % (e,), 'err')
            except Exception:                       # noqa: BLE001
                pass
            return
        if want == self._optics_region_state:
            return                                  # 没变化 ⇒ 一个字节都不写
        self._optics_region_state = want
        self._paint_region(want, self._OPTICS_REGION_ORDER)

    def _render_status_region(self):
        """按 UiState 快照统一刷新状态区（暗本底提示 + 底部统一状态行，幂等）。

        ★ 与另两个区同一套机制。两个读盘的事实（两类基线）由 _refresh_bg_note
          在变化点刷进缓存，这里不碰文件。
        ★ var_bottom_mode 是 textvariable ⇒ 用 .set() 写（config(text=) 会被
          textvariable 盖回去，这正是历史上"设了 text 却没变"的那类坑）。
        """
        try:
            want = sp_uistate.render_status_region(self._ui_state())
        except Exception as e:                      # noqa: BLE001
            try:
                self._log(u'状态区渲染异常：%r' % (e,), 'err')
            except Exception:                       # noqa: BLE001
                pass
            return
        if want == self._status_region_state:
            return                                  # 没变化 ⇒ 一个字节都不写
        self._status_region_state = want
        self._paint_region(want, self._STATUS_REGION_ORDER)

    def _render_sr_state_region(self):
        """按 UiState 快照统一刷新「SR430 配置」页同步灯（幂等，P4）。

        ★ 2026-10-23（UI/UX S4）：原名 _render_link_region，管的是顶栏 4 盏灯 + 本灯；
          顶栏 4 盏与阶段①灯同源 ⇒ 已删，这里只剩同步灯。作废口径仍在
          sp_uistate.render_sr_state_region，本函数只负责差异写控件。
        """
        try:
            want = sp_uistate.render_sr_state_region(self._ui_state())
        except Exception as e:                      # noqa: BLE001
            try:
                self._log(u'SR430 同步灯渲染异常：%r' % (e,), 'err')
            except Exception:                       # noqa: BLE001
                pass
            return
        if want == self._link_region_state:
            return                                  # 没变化 ⇒ 一个字节都不写
        self._link_region_state = want
        self._paint_region(want, self._SR_STATE_REGION_ORDER)

    def _render_topbar_region(self):
        """按 UiState 快照统一刷新顶栏读数区（幂等，★ 2026-10-23 UI/UX S4 新增）。

        ★ 顶栏改成纯读数后，新增本区管两件事：
            ① 高压读数（文本 + 色）—— 它是实时读数，不是状态灯；
            ② 服务断开时读数区整行退场（灰字）—— 补偿删灯后的显著性下降。
        ★ 只写 fg、不写 text（cps/峰值/窗口是实时数值流，命令式写，不进渲染表）。
        """
        try:
            want = sp_uistate.render_topbar_region(self._ui_state())
        except Exception as e:                      # noqa: BLE001
            try:
                self._log(u'顶栏读数区渲染异常：%r' % (e,), 'err')
            except Exception:                       # noqa: BLE001
                pass
            return
        if want == self._topbar_region_state:
            return                                  # 没变化 ⇒ 一个字节都不写
        self._topbar_region_state = want
        self._paint_region(want, self._TOPBAR_REGION_ORDER)

    # ---------- 顶栏「当前 nm」：一个出口、四个入口（★ 2026-10-24 T6） ----------
    # ---------- 顶栏「峰值 + 峰位」与「当前 nm」 ----------
    def _peak_update(self, cps, nm=None):
        """更新本次任务的峰值（**原始 cps**）及其波长（首次达到该值的点）。

        ★ 与曲线口径的区别要记住：曲线画的是**扣本底后**的 cps_net，
          而顶栏「峰值」一直用原始 cps（判饱和/强度）—— 所以峰位取的是
          "原始 cps 最大点"的波长，不一定等于肉眼看到的那条净峰的最高点。
        ★ 没给 nm 时退回最近一次已知波长（监测时波长固定，这样是对的）；
          仍未知就把峰位清空，**绝不拿上一个峰的波长冒充**。
        """
        try:
            c = float(cps)
        except (TypeError, ValueError):
            return
        if c > self.peak:
            self.peak = c
            _nm = nm if nm is not None else self._topbar_wl_val
            try:
                self.peak_nm = float(_nm) if _nm is not None else None
            except (TypeError, ValueError):
                self.peak_nm = None

    def _peak_text(self):
        """顶栏「峰值」文案：值 + 它出现的波长。波长未知时不编。"""
        if not self.peak:
            return u'峰值 —'
        if self.peak_nm is None:
            return u'峰值 %.0f cps' % self.peak
        return u'峰值 %.0f cps @ %.4g nm' % (self.peak, self.peak_nm)

    def _topbar_wl(self, nm):
        """顶栏当前波长的**唯一出口**：只报数，不碰单色仪页输入框。

        四个入口都喂它：
          ① 波长扫描每点（`_ev_scan_point` 的 log 正则，mt.group(1)）；
          ② 时间扫描 / 暗本底（sample 事件自带 wl / nm 字段）；
          ③ 手动设波长（后端"波长 → %g nm"log，`_ev_log` 正则）；
          ④ 2.5 s 轮询（wl:state → `_ev_wl`）。
        监测 / 单次读数不喂：它们不换波长，保持上次值即当前值。

        ★ 为什么不像 mono:state 那样同步输入框：那条路是给"脚本/控制台改了
          仪器、界面输入框要跟上"用的（2026-10-20 的修复）。轮询走它 ⇒ 用户
          正在波长框里打字，每 2.5 s 被冲掉一次。两件事必须分开。
        ★ 拿不到合理数值就原样返回（不写"0 nm"这种假数）。
        """
        try:
            v = float(nm)
        except (TypeError, ValueError):
            return
        self._topbar_wl_val = v
        try:
            # ★ rc41：明确标「当前」—— 顶栏同时有"峰值出现的波长"，
            #   两个 nm 不加限定就会被读成同一件事。
            self.lbl_wl.config(text=u'当前 %.4g nm' % v)
        except Exception:                           # noqa: BLE001  控件已销毁（关窗中）
            pass

    def _wl_poll_start(self):
        """拉起波长轮询链（连接成功时调；幂等，重复调用只起一条链）。"""
        if self._wl_poll_on or self.closing:
            return
        self._wl_poll_on = True
        self.root.after(WL_POLL_MS, self._wl_poll_tick)

    def _wl_poll_tick(self):
        """轮询一跳：问后端要当前波长 → 顶栏 nm。

        ★ 退出条件自检（不依赖外部停表）：断开 / 关窗 / 未连接时不再续排，
          链自然断；重连时 `_wl_poll_start()` 重新拉起。
        ★ 单色仪没连（sham_on 假）时不发命令 —— 后端会静默，但没必要发。
        ★★ 2026-11-02（现场 200–500 nm 扫描）：任务忙时**不再发** `wl:state`。
          以前注释说"只读查询不占 SR430 命令流"，但实测一次 48 分钟扫描里
          队列被 953 条 `wl:state` 塞满，daemon 每条都报「命令队列已满」，
          日志被刷红；而扫描的 tick 事件本来就在更新顶栏 nm，轮询是多余的。
          只在空闲时轮询，任务期间的顶栏由扫描/时间扫描事件喂。
        """
        if self.closing or self._sock_lost or self.sock is None:
            self._wl_poll_on = False
            return
        if getattr(self, '_stat_sham', False):
            try:
                _busy, _who = self._instr_busy()
            except Exception:                       # noqa: BLE001
                _busy = True
            if not _busy:
                try:
                    self.send('wl:state')
                except Exception:                   # noqa: BLE001
                    pass
        self.root.after(WL_POLL_MS, self._wl_poll_tick)

    def _ev_wl(self, ev):
        """wl:state 回报 → 顶栏当前 nm（本事件的唯一用处）。"""
        self._topbar_wl(ev.get('wl'))

    def _render_export_region(self):
        """按 UiState 快照统一刷新三页导出回执灯（幂等，P4）。

        ★ 与另几个区同一套机制。"点过导出"的回执存在 _exp_flash_* 里
          （优先显示），被下一次扫描状态推进自然覆盖。
        """
        try:
            want = sp_uistate.render_export_region(self._ui_state())
        except Exception as e:                      # noqa: BLE001
            try:
                self._log(u'导出回执灯渲染异常：%r' % (e,), 'err')
            except Exception:                       # noqa: BLE001
                pass
            return
        if want == self._export_region_state:
            return                                  # 没变化 ⇒ 一个字节都不写
        self._export_region_state = want
        self._paint_region(want, self._EXPORT_REGION_ORDER)

    def _render_stage_region(self):
        """按 UiState 快照统一刷新阶段列（5 盏灯 + 当前阶段一句话，幂等）。

        ★ 与其余渲染区同一套机制：事实 → UiState → sp_uistate.render_stage_region
          → 差异写控件。120ms 轮询兜底 + 切阶段时立刻调。
        """
        try:
            want = sp_uistate.render_stage_region(self._ui_state())
        except Exception as e:                      # noqa: BLE001
            try:
                self._log(u'阶段灯渲染异常：%r' % (e,), 'err')
            except Exception:                       # noqa: BLE001
                pass
            return
        if want == self._stage_region_state:
            return                                  # 没变化 ⇒ 一个字节都不写
        self._stage_region_state = want
        self._paint_region(want, self._STAGE_REGION_ORDER)

    def _render_health_region(self):
        """测试页只更新「上次运行」一行；逐项结果统一写右侧日志。

        ★ 2026-11-02（fun）：原「测试结果」分区（四维/层进度/总评/报告文本）
          已删除 —— 后端把同样的结果逐项写进日志，页面再排一遍是重复显示。
          这里仍复用 sp_uistate.render_health_region 的**事实模型**，只取
          「上次」一项：时间戳口径与阶段灯/测试完全同源，不另算一份。
        """
        try:
            want = sp_uistate.render_health_region(self._ui_state())
        except Exception as e:                      # noqa: BLE001
            try:
                self._log(u'测试区渲染异常：%r' % (e,), 'err')
            except Exception:                       # noqa: BLE001
                pass
            return
        spec = want.get('lbl_hlt_last')
        w = getattr(self, 'lbl_hlt_last', None)
        if spec is None or w is None:
            return
        text, fg, _stt = spec
        try:
            if text is not None and w.cget('text') != text:
                w.config(text=text)
            if fg is not None:
                w.config(fg=fg)
        except tk.TclError:
            pass

    # ---------- 底部进度计时（★ rc55：已用 / 剩余）----------
    def _prog_bar_set(self, value, maximum=None):
        """自绘进度条（★ rc56）：C_DATA 填充 + 浅灰槽；空闲时槽变底色（看不见）。"""
        if maximum is not None:
            self._bar_max = max(1, int(maximum))
        self._bar_val = max(0, int(value))
        try:
            _w = self.pbar.winfo_width()
            if _w <= 1:                         # 还没布局完（<Configure> 会再画）
                _w = PBAR_W
            _x = int(_w * min(1.0, self._bar_val / float(self._bar_max)))
            self.pbar.coords(self.pbar_fill, 0, 0, _x, PBAR_H)
        except Exception:                       # noqa: BLE001  控件未建好（关窗中）
            pass

    def _prog_start(self, what, est_s=0.0):
        """任务开始：重置计时与进度显示。est_s>0 时用它算剩余，否则按速率外推。"""
        self._prog_stop()
        self._prog_t0 = time.monotonic()
        self._prog_what = what or ''
        self._prog_est_s = max(0.0, est_s or 0.0)
        try:
            self.pbar.config(bg=C_LINE)         # 有任务时才出现"槽"
            self._prog_bar_set(0, 1)
            self.lbl_prog.config(text='')
        except Exception:                       # noqa: BLE001  控件未建好（关窗中）
            pass
        self._prog_render()                     # 立刻显示「任务 · 用 0:00」，不留空白

    def _prog_stop(self):
        """任务结束 / 复位：停止计时（之后 _prog_tick 不再刷文字）。"""
        self._prog_t0 = None
        self._prog_pause_t0 = None
        self._prog_paused_s = 0.0
        self._prog_what = ''
        self._prog_done = 0
        self._prog_total = 0
        self._prog_est_s = 0.0
        self._prog_last_s = -1

    def _prog_pause(self):
        """暂停：冻结"已用"，暂停时长不计入。重复事件只认第一次。"""
        if self._prog_t0 is not None and self._prog_pause_t0 is None:
            self._prog_pause_t0 = time.monotonic()
            self._prog_render()

    def _prog_resume(self):
        if self._prog_pause_t0 is not None:
            self._prog_paused_s += time.monotonic() - self._prog_pause_t0
            self._prog_pause_t0 = None
            self._prog_render()

    def _prog_elapsed(self):
        """有效已用秒数 = 墙钟 − 累计暂停 − 当前这段暂停。"""
        if self._prog_t0 is None:
            return 0.0
        now = time.monotonic()
        paused = self._prog_paused_s
        if self._prog_pause_t0 is not None:
            paused += now - self._prog_pause_t0
        return max(0.0, now - self._prog_t0 - paused)

    def _prog_remain(self, el):
        """剩余秒数：启动估算与实测速率**加权融合**，随点数推进收敛到实测。

        ★★ 2026-11-20：以前是"有估算就只用估算，没估算才按速率外推"，
          两头都不准：
            · 估算有模型误差（A 档 nrec>1 曾高估 40~95%）会一直错到底；
            · 速率外推在第 1 点就下结论，而第 1 点含预热/换光栅/首次定位，
              实测比稳态点慢一倍以上 ⇒ 刚开跑就报"还剩 40 分钟"。
          现在 w = done/8：前几点信估算，8 点之后基本信实测。
        """
        if self._prog_pause_t0 is not None:
            return None                         # 暂停中不给"剩余"（会误导）
        done, total = self._prog_done, self._prog_total
        est = self._prog_est_s
        rate_rem = None
        if done > 0 and total > done:
            rate_rem = el * (total - done) / float(done)
        est_rem = max(0.0, est - el) if est > 0 else None
        if rate_rem is None:
            return est_rem
        if est_rem is None:
            return rate_rem
        w = min(1.0, done / 8.0)
        return (1.0 - w) * est_rem + w * rate_rem

    def _prog_render(self):
        """按当前事实重排进度文字（幂等；只在文字真的变化时写控件）。"""
        if self._prog_t0 is None:
            return
        el = self._prog_elapsed()
        done, total = self._prog_done, self._prog_total
        # ★ rc57：所有任务都带短名。切到导出/维护页时底部状态行是空的（设计如此），
        #   进度行是唯一上下文 —— 只写「20/51」看不出是波长扫描还是时间扫描。
        #   删掉单独模式名后宽度够放这两个字（1280×678 / 125% 实测）。
        name = PROGRESS_LABELS.get(self._prog_what, self._prog_what)
        parts = []
        if total > 0:
            parts.append(('%s %d/%d' % (name, done, total)) if name
                         else ('%d/%d' % (done, total)))
        elif done > 0:
            # ★ rc57：只按时长的时间扫描没有 total（后端发 0）——
            #   以前被 max(1,total) 变成「10/1」，现在写「10 点」。
            parts.append(('%s %d 点' % (name, done)) if name
                         else ('%d 点' % done))
        elif name:
            parts.append(name)
        parts.append('用 %s' % _fmt_clock(el))
        # 暂停时不给"剩余"（会误导），也不必在进度里再写"已暂停" ——
        # 状态行就写着"已暂停"、按钮也变成了"继续"。
        if self._prog_pause_t0 is None:
            rem = self._prog_remain(el)
            if rem is not None:
                parts.append('剩 ~%s' % _fmt_clock(rem))
        txt = ' · '.join(parts)
        try:
            if self.lbl_prog.cget('text') != txt:
                self.lbl_prog.config(text=txt)
        except Exception:                       # noqa: BLE001  控件已销毁
            pass

    def _prog_update(self, what=None, done=None, total=None):
        """事件带来新的点数：先保证有计时，再刷新文字。"""
        if self._prog_t0 is None or (what and what != self._prog_what):
            self._prog_start(what or self._prog_what, self._prog_est_s)
        if what:
            self._prog_what = what
        if done is not None:
            self._prog_done = max(0, int(done))
        if total is not None:
            self._prog_total = max(0, int(total))
        self._prog_render()

    def _prog_tick(self):
        """每秒刷新一次「已用」（挂在 _drain 的 120 ms 轮询上，不另起定时器）。"""
        if self._prog_t0 is None:
            return
        s = int(self._prog_elapsed())
        if s == self._prog_last_s:
            return
        self._prog_last_s = s
        self._prog_render()
        # ★ rc57：只按时长的时间扫描没有点数进度 ⇒ 进度条按"已用/估算总时长"走
        if self._prog_total <= 0 and self._prog_est_s > 0:
            self._prog_bar_set(s, int(self._prog_est_s))

    def _prog_reset(self, clear_text=True):
        """进度条归零（P3 收口，2026-10-21；★ rc55 同时停掉计时）。

        ★ 以前有 10 处各写一遍 `pbar['value']=0` + `lbl_prog.config(text='')`，
          两种书写顺序混着、缩进不一 —— 漏改一处就会出现"任务结束了进度条
          还停在上次的位置"。收口成一个方法，加新的任务类型时也不用再抄一遍。

        clear_text=False 用于**任务启动前**（波长标定 / 暗本底基线 / 暗本底扫描）：
        那三处只清条不清字 —— 启动后第一条 progress 事件马上会写上新文本，
        提前清成空反而让界面闪一下"无文本"。
        """
        self._prog_stop()
        try:
            self._prog_bar_set(0)
            self.pbar.config(bg=C_BG)           # 空闲：槽退回底色，不摆一条灰条
            if clear_text:
                self.lbl_prog.config(text='')
        except Exception:                           # noqa: BLE001  控件未建好（关窗中）
            pass

    def _sync_hv_manual_ui(self):
        """按增压方式同步「面板实际高压」输入行的可用态与回显。

        Remote 下这个值与实测无关（高压由程序设定并读回）⇒ 置灰，避免人误以为
        填了就有用；Local 下常亮，并在回显行写明当前登记到多少 V。

        ★ 2026-10-21：这段原来自己算口径、自己 configure，与 _sync_hv_mode /
          _refresh_hv_warn 各算一套。现在只负责"触发一次渲染" ——
          口径统一在 sp_uistate.render_hv_mode_region（含"未确认"的回显规则）。
        """
        self._render_hv_region()

    def _ask_hv_manual(self, what='本次采集'):
        """Local 手动增压时登记「本次实际高压」→ (是否继续, 值 V)。

        ★ 为什么要登记（fun 2026-10-10）：「每次手动调节是不一样的」——
          面板电位器每次升到的值都不同，而程序**读不到**它（AUX2 那个读数与
          实际高压无关）。不登记，数据头里的 HV 就是 AUX2 残留值，
          事后无法判断两份数据能不能互比、基线能不能拿来扣。
        ★ 2026-10-20（fun）：登记值会**落盘**，且**不再弹框** —— 值取自「工作模式」
          页的常驻文本框（面板拧过电位器就先改那里），这里只做校验与留痕。
        口径：
          · Remote 模式 → 直接返回 (True, 0.0)：高压由程序设定并读回，以实测为准；
          · 文本框空 / 不是数字 / 超出 PMT 上限 → (False, 0.0)，调用方**不启动** ——
            宁可不跑，也不往数据头里写一个假数。
        """
        # ★ 2026-10-20：用**严格**口径读 —— 模式值看不懂（拼错 / 大小写 / json 被手改）
        #   时不能当成 remote 悄悄放行（那会让 Local 下拿 AUX2 当高压的判据全程生效）。
        try:
            _tm, _hvmode, _bad = sp_optics.acq_mode_strict()
        except Exception as _e:                 # noqa: BLE001
            # ★ rc45（P0-01）：读取异常 = 模式未知（fail-closed），不再当 remote 放行
            _tm, _hvmode, _bad = 'B', 'remote', [u'模式读取异常：%r' % (_e,)]
        if _bad:
            self._log(u'★ 工作模式登记异常：%s → 请到「工作模式」页重新确认，'
                      u'或用命令 mode:trig=B,hv=local 显式设置' % u'；'.join(_bad), 'err')
            return False, 0.0
        if _hvmode != 'local':
            return True, 0.0
        # ★ 2026-10-20（fun）：**不再弹框**，改用界面文本框里的值。
        #   面板临时拧过电位器 ⇒ 启动前改文本框即可（值一直可见，比弹框好核对）。
        ok, fv, err = self._hv_manual_from_field()
        if not ok:
            self._log(u'%s：未登记实际高压（%s）→ 不启动。'
                      u'请到「工作模式」页填面板实际高压后点「确认默认值」。'
                      % (what, err), 'issue')
            return False, 0.0
        self._hv_manual_last = '%g' % fv
        # ★ 2026-10-20（fun）：填一次就落盘 —— 下次任务不再重复问，
        #   也让"数据头里的 HV"从一开始就有据可查。
        if sp_optics is not None:
            try:
                _okp, _vp, _mp = sp_optics.set_hv_manual(fv)
                if not _okp:
                    self._log('实际高压写盘失败：%s' % u'；'.join(_mp), 'warn')
            except Exception as _e:              # noqa: BLE001
                self._log('实际高压写盘失败：%r' % (_e,), 'warn')
        self._log(u'%s实际高压 %.0f V（Local 手动增压 · 取自界面登记值）→ '
                  u'将写进数据头、并参与基线条件核对' % (what, fv), 'scan')
        return True, fv

    # ================= 扫描：参数与启动 =================
    def _scan_params(self):
        """从界面读参数并校验。返回 (dict, 错误串)；dict 里含算好的点数 n。

        ★ 2026-11-07（fun）：两种模式 —— 单段（原行为）/ 分段（segs 列表）。
          分段按起始波长升序执行、段间不允许重叠；每段可独立设步长与 nrec
          （段行 nrec 留空 = 用全局 nrec）；BWTH 仍全局一份。
        """
        multi = bool(getattr(self, 'var_segmode', None)
                     and self.var_segmode.get())
        try:
            nrec = int(float(self.var_nrec.get()))
            bwth = int(float(self.var_bwth.get()))
        except (ValueError, OverflowError, tk.TclError):
            return None, '参数必须都是数字'
        if not (math.isfinite(nrec) and math.isfinite(bwth)):
            return None, '参数必须是有限数字（nan/inf 不接受）'
        if nrec < 1:
            return None, 'nrec 必须 ≥ 1'
        if nrec > MAX_NREC_GUI:
            return None, 'nrec 不能超过上限 %d（单点耗时与它成正比）' % MAX_NREC_GUI
        if not (-1 <= bwth <= 19):
            return None, 'BWTH 必须在 0~19（-1 = 自动选档）'

        segs = []
        if multi:
            if not self.seg_rows:
                return None, '分段扫描至少要有一段'
            for _i, _r in enumerate(self.seg_rows, 1):
                try:
                    s = float(_r['vars'][0].get())
                    e = float(_r['vars'][1].get())
                    st = float(_r['vars'][2].get())
                    _nr_raw = str(_r['vars'][3].get()).strip()
                    nr = int(float(_nr_raw)) if _nr_raw else nrec
                except (ValueError, OverflowError, tk.TclError):
                    return None, '第 %d 段参数必须都是数字' % _i
                if not all(math.isfinite(x) for x in (s, e, st, nr)):
                    return None, '第 %d 段参数必须是有限数字' % _i
                if st <= 0:
                    return None, '第 %d 段步长必须 > 0' % _i
                # 量程校验（与单段同一口径）
                if not (WL_MIN <= s <= WL_MAX) or not (WL_MIN <= e <= WL_MAX):
                    return None, ('第 %d 段起止波长必须在 %g~%g nm（单色仪量程）'
                                  % (_i, WL_MIN, WL_MAX))
                if e < s:
                    s, e = e, s
                if nr < 1:
                    return None, '第 %d 段 nrec 必须 ≥ 1' % _i
                if nr > MAX_NREC_GUI:
                    return None, ('第 %d 段 nrec 不能超过上限 %d'
                                  % (_i, MAX_NREC_GUI))
                _n = int(round((e - s) / st)) + 1
                if _n < 2:
                    return None, '第 %d 段点数太少（检查起止与步长）' % _i
                segs.append(dict(start=s, stop=e, step=st, nrec=nr, n=_n))
            if len(segs) > MAX_SCAN_SEGS_GUI:
                return None, '分段扫描最多 %d 段' % MAX_SCAN_SEGS_GUI
            # ★ 固定升序（与后端同一口径）：曲线 x 单调、机械行程/换片最少。
            segs.sort(key=lambda x: (x['start'], x['stop']))
            for a, b in zip(segs, segs[1:]):
                if b['start'] <= a['stop'] + 1e-9:
                    return None, ('段重叠：%g→%g nm 与 %g→%g nm —— '
                                  '同一波长不能测两次（请合并或留空隙）'
                                  % (a['start'], a['stop'], b['start'], b['stop']))
            n = sum(x['n'] for x in segs)
            if n > MAX_SCAN_POINTS_GUI:
                return None, '总点数 %d 超过上限 %d（步长太小或范围太大）' % (
                    n, MAX_SCAN_POINTS_GUI)
            start, stop = segs[0]['start'], segs[-1]['stop']
            step = min(x['step'] for x in segs)   # 仅命名/日志的代表值
        else:
            try:
                start = float(self.var_start.get())
                stop = float(self.var_stop.get())
                step = float(self.var_step.get())
            except (ValueError, OverflowError, tk.TclError):
                return None, '参数必须都是数字'
            if not all(math.isfinite(x) for x in (start, stop, step)):
                return None, '参数必须是有限数字（nan/inf 不接受）'
            if step <= 0:
                return None, '步长必须 > 0'
            if stop <= start:
                return None, '终止波长必须大于起始波长'
            # ★ 2026-10-14（fun）：起止波长必须在单色仪量程内。
            #   ★ 2026-11-10：量程上限由「侧出口软限 2000」改为「光栅机械限 1414」——
            #     2000 是 SDK 报的软限，光栅根本转不到；放过去的输入只会到仪器才被拒。
            #   原来不查：填 3000 nm 后端每个点都设不上（SDK 拒绝），扫描"跑完"却
            #   几乎采不到点 —— 典型的"不报错、结果悄悄不可信"。
            if not (WL_MIN <= start <= WL_MAX) or not (WL_MIN <= stop <= WL_MAX):
                return None, '起止波长必须在 %g~%g nm（单色仪量程）' % (WL_MIN, WL_MAX)
            try:
                n = int(round((stop - start) / step)) + 1
            except (OverflowError, ValueError):
                return None, '步长太小，点数无法计算'
            if n < 2:
                return None, '点数太少（检查起止与步长）'
            if n > MAX_SCAN_POINTS_GUI:
                return None, '点数 %d 超过上限 %d（步长太小或范围太大）' % (
                    n, MAX_SCAN_POINTS_GUI)
        # ★ 2026-11-03：模式 A 的外部触发频率（Hz）。0 = 未登记；
        #   只用于上限判断/耗时估算，不改变采集时序。
        _hz_var = getattr(self, 'var_trig_hz', None)
        _hz_raw = (_hz_var.get() if _hz_var is not None
                   else (sp_optics.get_trig_hz() if sp_optics else 0.0))
        try:
            trig_hz = float(str(_hz_raw).strip() or 0)
        except (ValueError, OverflowError, tk.TclError):
            return None, '外部触发频率必须是数字（Hz）'
        if not math.isfinite(trig_hz) or trig_hz < 0 or trig_hz > 1e6:
            return None, '外部触发频率必须在 0~1e6 Hz（0 = 未登记）'
        _trig_var = getattr(self, 'var_trig', None)
        try:
            trig_mode = (((_trig_var.get() if _trig_var is not None else 'B')
                          or 'B')).strip().upper()
        except (tk.TclError, AttributeError):
            trig_mode = 'B'
        if trig_mode not in ('A', 'B'):
            trig_mode = 'B'
        # ★ 2026-11-07：点数 n 已在上面两种模式各自算好（分段 = 各段之和）——
        #   不要再按单一 start/stop/step 重算，否则分段扫描的 n 会被算成全范围单步长。
        # ★ 2026-10-07：暗本底模式也在这里读，随扫描一起下发
        try:
            bg_sub = str(self.var_bg.get() or 'none')
        except (tk.TclError, AttributeError):
            bg_sub = 'none'
        # ★ 2026-10-08（P2-14）：存全 bin 由界面勾选框决定（以前这里写死 0）
        try:
            save_bins = 1 if self.var_bins.get() else 0
        except (tk.TclError, AttributeError):
            save_bins = 0
        # ★ 2026-10-10：光栅策略 —— 不换=0；按波长自动换=分界波长 nm（必须 > 0）。
        try:
            auto_gr = bool(self.var_grswitch.get())
        except (tk.TclError, AttributeError):
            auto_gr = False
        gr_switch = 0.0
        if auto_gr:
            try:
                gr_switch = float(self.var_grcross.get())
            except (ValueError, tk.TclError):
                return None, '光栅分界波长必须是数字'
            if gr_switch <= 0:
                return None, '光栅分界波长必须 > 0'
        return dict(start=start, stop=stop, step=step, nrec=nrec, bwth=bwth,
                    n=n, bg_sub=bg_sub, save_bins=save_bins,
                    gr_switch=gr_switch, trig_mode=trig_mode,
                    trig_hz=trig_hz, multi=multi, segs=segs), None

    def _point_seconds(self, nrec, bwth, trig_mode=None, trig_hz=0.0,
                       fixed=None, fixed_a=None):
        """**一个点**要多久（秒）—— 界面所有"还剩多久"的唯一算式。

        ★★ 2026-11-20：A 档的模型重写。旧算式是
              n × (固定 + nrec×(max(窗, 1/f) + 0.5))
          两处高估，实测偏差随 nrec 放大：
             1 Hz / BWTH14 / nrec5   报 8.3 s，实测 5.95（+40%）
              10 Hz / BWTH11 / nrec5  报 3.8 s，实测 2.23（+71%）
              10 Hz / BWTH9  / nrec10 报 6.8 s，实测 3.50（+95%）
          原因：
            ① `1/f` 已经把采集窗和轮询一起盖住了，再 `+0.5` 是重复计；
            ② 记录之间的 0.2 s 重武装余量（`sp_std.NREC_GAP_DEFAULT_S`）
               根本没算，而 1/f 很小时它才是主导项。
          真机反推的单条周期是 **max(1/f, Tbusy + 0.2)**：
            1 Hz 时整周期就是 1 s（0.34 s 的窗在里面）；
            10 Hz 时由 Tbusy+0.2 = 0.24 s 主导（触发再快也压不动）。
        ★ 模式 B 每点多一条 AUX1 脉冲 + 等 MCSS，实测 BWTH14/nrec1 = 1.66 s，
          所以固定成本仍用 0.82；nrec>1 时每条**额外**记录 = 窗口 + 0.5 + 0.2。
        ★ 模式 A 但频率未登记：判不了周期，只能按"窗 + 轮询"给下限
          （后端在 nrec>1 时会直接拒绝启动，所以这里只影响 nrec=1）。
        """
        _bw = int(bwth) if int(bwth) >= 0 else DEFAULT_BWTH
        _bw = max(0, min(len(BWTH_WINDOW) - 1, _bw))
        b = BWTH_WINDOW[_bw]
        nr = max(1, int(nrec))
        _gap = sp_std.NREC_GAP_DEFAULT_S
        if (trig_mode or '').strip().upper() == 'A':
            fix = SCAN_FIX_TRIGA_S if fixed_a is None else fixed_a
            _tb = sp_std.tbusy_s(_bw) or 0.0
            if trig_hz and float(trig_hz) > 0:
                # ★★ 2026-11-20：单条周期 = max(1/f, Tbusy)。
                #   以前把「记录之间的 0.2 s 死等」也算进每条，那是 B 档的口径；
                #   A 档 1/f 本身就在等，仪器在 BUSY 期间丢触发是硬件行为，
                #   不需要软件再补 —— 补多少由 sp_std.nrec_gap_s() 一处决定。
                #   实测（365 nm 弱线 / 10 Hz / nrec=10）：BWTH11 与 BWTH12 都是
                #   约 1/f 一条，两组 nrec_got=10、丢条 0，所以不再加安全余量。
                per = max(1.0 / float(trig_hz), _tb)
                return fix + nr * per
            return fix + nr * (b + SCAN_POLL_OVERHEAD_S)
        fix = SCAN_FIX_S if fixed is None else fixed
        _one = b + SCAN_POLL_OVERHEAD_S
        return fix + _one + (nr - 1) * (_one + _gap)

    def _trig_ctx(self):
        """当前登记的（触发方式, 外部触发频率）—— 估时用，读不到就当 B / 0。

        ★ 与 `_scan_params` 同源（工作模式页的 var_trig / var_trig_hz），
          但**不报错**：估时拿不到值只该降级，不该挡住操作。
        """
        try:
            _v = getattr(self, 'var_trig', None)
            mode = ((_v.get() if _v is not None else 'B') or 'B').strip().upper()
        except (tk.TclError, AttributeError):
            mode = 'B'
        if mode not in ('A', 'B'):
            mode = 'B'
        try:
            _h = getattr(self, 'var_trig_hz', None)
            raw = (_h.get() if _h is not None
                   else (sp_optics.get_trig_hz() if sp_optics else 0.0))
            hz = float(str(raw).strip() or 0)
        except (ValueError, OverflowError, tk.TclError, AttributeError):
            hz = 0.0
        if not math.isfinite(hz) or hz < 0:
            hz = 0.0
        return mode, hz

    def _scan_estimate(self, n, nrec, bwth, bg_sub=2, gr_switch=0.0,
                       trig_mode=None, trig_hz=0.0, segs=None):
        """估算总耗时（秒）。

        ★ 不硬编码总时间：每点成本全部由 `_point_seconds` 现算（A/B 分模型）。
        ★ BWTH=-1 时按默认档估（后端自动选档封顶 14，`MAX_AUTO_BWTH`）。
        ★ bg_sub=1（现场重采 5 点暗本底）额外加 5 × (窗口 + 0.9) s，
          2（读已存基线）与 0 不加时间。
        ★ gr_switch>0（按波长自动换光栅）**至少**多一次机械切换（56~62 s）；
          这里保守地加一次 —— 若当前已在目标片上则不会切，属高估。
        ★ 2026-11-07：分段扫描按**每段自己的**点数/nrec 累加；段间再多一份
          固定成本（大跳步的定位 + settle）。
        """
        b = BWTH_WINDOW[bwth if bwth >= 0 else DEFAULT_BWTH]
        if segs:
            sec = 0.0
            for _i, _x in enumerate(segs):
                _nr = int(_x.get('nrec') or nrec)
                sec += _x['n'] * self._point_seconds(_nr, bwth, trig_mode, trig_hz)
                if _i:
                    sec += SCAN_FIX_S       # 段间定位/稳定（按一次固定成本估）
        else:
            sec = n * self._point_seconds(nrec, bwth, trig_mode, trig_hz)
        if bg_sub == 1:
            sec += 5 * (b + 0.9)
        if gr_switch and gr_switch > 0:
            sec += GRATING_SWITCH_S
        return sec

    def _scan_step_note(self):
        """面板说明：各步长档的「每步（每点）耗时」与参考总耗时（fun 2026-10-13）。

        ★ 数字全部由 `_scan_estimate` 现算（当前 nrec / BWTH），不写死 ——
          nrec 或采集窗一改，说明行跟着变，不会变成"过期口径"。
        ★ 每点耗时与步长几乎无关（机械定位 0.35 s + 稳定 0.9 s + 固定等待 + 读数，
          步长只影响定位距离那零点几秒）⇒ 步长改变的是**总时长**与等效扫速，
          所以这里对每个档位给"扫 100 nm（如 600→700）要多久"。
        ★ 0.01 nm 档额外写明物理代价：标定精度只有 0.1 nm 级、机械重复更粗，
          它给的是更密的栅格而不是更高的分辨率（CONTRIBUTING 铁律 18）。
        """
        try:
            p, err = self._scan_params()
        except Exception:                    # noqa: BLE001
            p, err = None, '参数无法解析'
        if err or not p:
            return '每步（每点）耗时 = 固定成本 + nrec×采集窗，见下方「→ 」估算行'
        # ★ 2026-11-07：分段扫描各段 nrec 可能不同 ⇒ 每点耗时按**最大** nrec 估。
        _nrec_note = max([x['nrec'] for x in (p.get('segs') or [])] or [p['nrec']])
        per = self._scan_estimate(1, _nrec_note, p['bwth'],
                                  trig_mode=p.get('trig_mode'),
                                  trig_hz=p.get('trig_hz', 0.0))
        _bw = p['bwth'] if p['bwth'] >= 0 else DEFAULT_BWTH
        # 参考跨度 100 nm（最常用的 600→700）：点数 = 100/步长 + 1
        parts = []
        for s in SCAN_STEPS:
            st = float(s)
            n = int(round(100.0 / st)) + 1
            _d = n * per
            # ★ 2026-10-23：短单位（秒/分/时）—— 8 档挤一行只需 571 px，
            #   原来的"18 秒 / 2.8 分钟 / 4.6 小时"会到 626+，nrec 一大就截断。
            _u = (u'%.0f秒' % _d) if _d < 60 else (
                (u'%.1f分' % (_d / 60.0)) if _d < 3600 else
                (u'%.1f时' % (_d / 3600.0)))
            parts.append(u'%g→%s' % (st, _u))
        return ('每点约 %.1f s（nrec=%d·BWTH=%d，与步长几乎无关%s）\n'
                '扫 100 nm 总耗时：%s\n'
                '0.01 nm 远细于标定精度（0.1 nm 级）与机械重复精度，'
                '仅作加密采样，不是真实分辨率'
                % (per, _nrec_note, _bw,
                   u'（分段各段取最大）' if p.get('multi') else '',
                   '｜'.join(parts)))

    def _scan_refresh_estimate(self):
        """参数变化 → 更新「点数 · 估算耗时 · 等效扫速」+ 光栅匹配提示 + 步长耗时说明。

        （每敲一个字符都会调，必须容错。）
        ★ 扫速是**派生量**：由步长与采集参数算出来，界面不要求输入（2026-09-27 简化）。
        """
        self._scan_refresh_grating()
        try:
            p, err = self._scan_params()
        except Exception:                    # noqa: BLE001
            p, err = None, '参数无法解析'
        if err:
            self.lbl_scan_est.config(text=marked('derived', '参数：%s' % err),
                                     fg=C_WARN)
            return
        sec = self._scan_estimate(p['n'], p['nrec'], p['bwth'], p.get('bg_sub', 2),
                                  p.get('gr_switch', 0.0),
                                  p.get('trig_mode'), p.get('trig_hz', 0.0),
                                  segs=p.get('segs'))
        span = p['stop'] - p['start']
        speed = (span / sec * 60.0) if sec > 0 else 0.0
        # ★ 2026-10-10：自动换光栅时，点数会多 1 个（分界重叠点），估算里体现出来
        # ★ 2026-11-07：分段扫描显示"N 段 · M 点"；分界落在某段内部时才有重叠点
        #   （落在段间空隙时后端不插 —— 见 do_scan 的说明）。
        _n_txt = '%d 点' % p['n']
        if p.get('multi'):
            _n_txt = '%d 段 · %d 点' % (len(p.get('segs') or []), p['n'])
            _ov = sum(1 for _x in (p.get('segs') or [])
                      if _x['start'] < p.get('gr_switch', 0) < _x['stop'])
            if _ov:
                _n_txt += '+%d 重叠' % _ov
        elif p.get('gr_switch', 0.0) > 0 and p['start'] < p['gr_switch'] < p['stop']:
            _n_txt = '%d 点+1 重叠' % p['n']
        self.lbl_scan_est.config(
            text=marked('derived',
                        '%s · 估算 %s · 等效扫速 ≈ %.0f nm/min'
                        % (_n_txt, _fmt_dur(sec), speed)),
            fg=C_DERIVED)
        self._refresh_bg_note(p.get('bg_sub', 'none'))
        # ★ 2026-10-13：各步长每步耗时说明（随 nrec / BWTH 现算）
        try:
            self.lbl_step_time.config(text=self._scan_step_note())
        except (tk.TclError, AttributeError):
            pass

    def _read_fixed_baseline(self):
        """读定波长基线；读不到或不合格返回 None。

        ★ 2026-12-10（审查 P1-09）：原来只判 `d.get('mean')` 的真值 ——
          负数均值、字符串均值都能通过，而后端会拒；于是界面显示"有基线"、
          采集时后端不扣。现在与后端、配置导入共用 sp_baseline.parse_fixed。
        """
        try:
            with open(os.path.join(BASE, sp_baseline.FIXED_NAME), 'r',
                      encoding='utf-8') as f:
                d = json.load(f)
        except (OSError, ValueError):
            return None
        out, _rs = sp_baseline.parse_fixed(d)
        return out

    def _read_scan_baseline(self):
        """读扫描基线摘要；读不到或不合格返回 None。

        ★ 2026-12-10（审查 P1-09/P1-24）：原实现只数行数与波长范围，
          强度列非法的行也算有效点；现在走统一解析（坏行跳过、波长无序整份拒）。
        """
        try:
            with open(os.path.join(BASE, sp_baseline.SCAN_NAME), 'r',
                      encoding='utf-8') as f:
                txt = f.read()
        except OSError:
            return None
        out, _rs = sp_baseline.parse_scan_text(txt)
        if not out:
            return None
        return {'n': out['n'], 'lo': out['wl_min'], 'hi': out['wl_max'],
                'ts': out.get('ts') or '?'}

    def _refresh_bg_note(self, bg_sub='none'):
        """暗本底模式旁的提示：两类基线各自有没有、测于何时（★ 2026-10-07 重构）。

        直接读本地文件，不问后端 —— 只是提示文字，真取值在后端做（口径唯一）。

        ★ 2026-10-21（P3）：这段原来自己 configure。现在只负责"把读到的**事实**
          存进快照缓存，然后触发一次渲染" —— 口径在 sp_uistate._render_bg_note。
          读盘只发生在这里（构建时、基线测完后），120 ms 轮询不碰文件。
          `bg_sub` 参数保留仅为兼容旧调用签名；口径以快照里的 var_bg 为准。
        """
        try:
            self._bg_fixed = self._read_fixed_baseline()
            self._bg_scan = self._read_scan_baseline()
        except Exception:                           # noqa: BLE001
            pass
        self._render_status_region()

    def _cur_bwth_est(self):
        """当前 BWTH（-1 视作默认档），用于估算"现场重采暗本底"要多久。"""
        try:
            b = int(float(self.var_bwth.get()))
            return b if b >= 0 else DEFAULT_BWTH
        except (ValueError, tk.TclError):
            return DEFAULT_BWTH

    def _scan_grating_check(self):
        """扫描波段 vs 「单色仪与光路」模块里选的光栅 → (匹配?, 光栅号, 说明)。

        ★ 2026-09-27：光栅**选择**统一放在单色仪模块（转塔是它的物理归属），
          扫描页不再重复一套下拉，只做匹配检查。
          g=0 表示"读不到/未选" → 不拦也不提示（交给用户自己确认）。
        """
        try:
            p, err = self._scan_params()
        except Exception:                    # noqa: BLE001
            p, err = None, 'err'
        if err:
            return True, 0, ''
        try:
            g = int(float(self.var_gr.get()))
        except (ValueError, tk.TclError):
            return True, 0, ''
        if g not in (1, 2):
            return True, 0, ''
        fit, why = grating_fit_note(g, p['start'], p['stop'])
        return fit, g, why

    def _scan_refresh_grating(self):
        """刷新光栅提示：不匹配就黄字明说（不硬拦，但要让操作者看见）。

        ★ 2026-10-21（P2）：这段原来自己算口径、自己 configure（含"自动换"分支）。
          现在只负责"触发一次渲染" —— 口径统一在 sp_uistate.render_optics_region。
          调用点保持不变（扫描参数 trace、构建收尾、测试），轮询兜底另有一路。
        """
        self._render_optics_region()


    # ================= 仪器占用（"忙"）统一判据 =================
    # ---------- 单一占用者 + 唯一控制入口（★ 2026-10-22，方案《状态控制入口收口方案_20261022》）----------
    #: 占用者中文名（_instr_busy 的提示与 _render_task_controls 共用，别再各写一份）
    _ACQUIRER_NAMES = {'scan': u'波长扫描', 'tscan': u'时间扫描',
                       'pre': u'进光预检', 'mon': u'光路监测',
                       'connecting': u'正在连接仪器'}

    def _acquirer(self):
        """当前占用仪器的任务 → 'idle'/'pre'/'scan'/'tscan'/'mon'/'aux'。

        ★ 单一归约点（2026-10-22）：五个事实源（scan_active / tscan_active /
          pre / monitoring / aux_task）**只此一处解读**。此前每个入口各查各的、
          同一条迁移三条实现路径（页面中止 / 裸 send('cancel') / _bottom_terminate
          分派）—— 改一条漏两条就分裂，本文件已为此吃过四次亏。

        互斥由 `_instr_busy` 闸门保证（所有启动入口开机前都查过）；万一双真
        （异常路径/兜底），按 scan > tscan > mon > pre > aux 取**并打 issue**，
        不允许静默选错。
        """
        if self._stat_connecting:
            who = 'connecting'
        elif self.scan_active:
            who = 'scan'
        elif self.tscan_active:
            who = 'tscan'
        elif self.monitoring:
            who = 'mon'
        elif self.pre.get('on'):
            who = 'pre'
        elif self.aux_task:
            who = 'aux'
        else:
            return 'idle'
        # 双真检测：占用者之外还有别的标志立着 ⇒ 打 issue（不改变取值，优先级已定）
        _others = [n for n, flag in (('connecting', self._stat_connecting),
                                     ('scan', self.scan_active),
                                     ('tscan', self.tscan_active),
                                     ('mon', self.monitoring),
                                     ('pre', self.pre.get('on')),
                                     ('aux', self.aux_task))
                   if flag and n != who]
        if _others:
            self._log(u'⚠ 多个任务标志同时为真（主 %s / 另有 %s）—— 按优先级取 %s，'
                      u'这不该发生，请把本行连同前后日志发给阿七'
                      % (who, '、'.join(_others), who), 'issue')
        return who

    def _task_control(self, action):
        """运行中控制的**唯一分派入口**（★ 2026-10-22）。

        页面按钮 / 底部按钮全部走这里；动作实现方法（do_scan_pause /
        do_scan_cancel / do_scan_terminate 及其 tscan 同款）只被调用、
        **不再是按钮命令** —— 一条迁移一份代码。

        action ∈ 'pause' | 'cancel' | 'terminate'。本方法只发命令/调用，
        绝不自己置状态位（状态位仍只由 _ev_* 事件写，单向数据流铁律）。
        """
        who = self._acquirer()
        if action == 'pause':
            if who == 'scan':
                self.do_scan_pause()
            elif who == 'tscan':
                self.do_tscan_pause()
            else:
                self._log('当前没有进行中的采集任务，无需暂停', 'warn')
        elif action == 'cancel':
            if who == 'scan':
                self.do_scan_cancel()
            elif who == 'tscan':
                self.do_tscan_cancel()
            elif who == 'aux' and self.aux_task == '暗本底扫描基线':
                # ★ 2026-11-11：暗本底扫描的中止 = 已测到的点照写正式基线
                #   （覆盖固定名，旧文件有 .bak）—— 与波长扫描"只新增"不同，
                #   说清楚后果再发。
                if messagebox.askokcancel(
                        '中止暗本底扫描',
                        '中止后：已测到的点「会写成正式基线」'
                        '（暗本底扫描基线.csv，旧文件自动留 .bak）。\n\n'
                        '如果你只是想要更短的基线，这没问题；'
                        '如果这次测的条件不对，请用「终止」（一个字节都不写）。\n\n'
                        '确认中止吗？'):
                    self._log('已请求中止暗本底扫描（已测点将写入正式基线）', 'warn')
                    self.send('cancel')
            else:
                self._log('当前没有进行中的采集任务，无需中止', 'warn')
        elif action == 'terminate':
            if who == 'scan':
                self.do_scan_terminate()
            elif who == 'tscan':
                self.do_tscan_terminate()
            elif who == 'aux' and self.aux_task == '暗本底扫描基线':
                # ★ 2026-11-11：暗本底扫描的终止 = **一个字节都不写**（含已测点）
                if messagebox.askokcancel(
                        '终止暗本底扫描',
                        '终止后本次测到的所有点都会作废，'
                        '「一个字节都不写」（正式基线保持原样）。\n\n'
                        '确认终止吗？'):
                    self._log('已请求终止暗本底扫描（本次数据全部作废）', 'issue')
                    self.send('terminate')
            else:
                self._log('当前没有任务在跑，无需终止', 'warn')
        else:
            self._log('未知的控制动作 %r（内部错误）' % (action,), 'err')

    def _instr_busy(self, exclude=()):
        """现在有没有任务占着仪器？返回 (忙不忙, 谁在占)。

        ★ 2026-10-22：改为基于 `_acquirer()` 单一归约（原来这里自己枚举五个
          标志，与 `_task_control` 两套解读——双真时两边可能选不同的"主"）。
          exclude 语义不变：占用者恰好在名单里 ⇒ 视为不忙（给"同一任务再点
          一次"留口，见 _apply_busy_ui 的 own 参数）。
        """
        who = self._acquirer()
        if who == 'idle' or who in exclude:
            return (False, '')
        # aux 没有固定名字（任务名在 aux_task 里：暗本底基线/波长标定…）——
        # 提示要说出"具体哪个辅助任务"，不能只说"aux"。
        return (True, self.aux_task if who == 'aux'
                else self._ACQUIRER_NAMES.get(who, who))

    def _need_sr430(self):
        """缺少 SR430（或服务断开）→ True（gate 语义：True = 置灰）。"""
        return (self._link_on is not True) or (not self._stat_sr430)

    def _need_mono(self):
        return (self._link_on is not True) or (not self._stat_sham)

    def _need_both(self):
        return ((self._link_on is not True)
                or not (self._stat_sr430 and self._stat_sham))

    def _need_any(self):
        return ((self._link_on is not True)
                or not (self._stat_sr430 or self._stat_sham))

    def _partial(self):
        """正好缺一台（用于「重试缺失」按钮）。"""
        return (self._link_on is True and not self._stat_connecting
                and bool(self._stat_sr430) != bool(self._stat_sham))

    def _hv_gate(self):
        """高压键：Local（不控压）或 SR430 不在 → 置灰。"""
        try:
            return self._hv_buttons_gated() or self._need_sr430()
        except Exception:                       # noqa: BLE001
            return True

    def _reg_busy_btn(self, btn, normal='normal', own=None, gate=None):
        """登记一个"仪器忙时该置灰"的按钮（各页构建时调用一次）。

        own = 这个按钮**属于哪个任务**。忙的恰好是它自己时**不置灰** ——
        否则会出现"监测跑着、停止监测的按钮却灰了"这种死锁（见 _apply_busy_ui）。

        gate = 可选的**额外禁用条件**（返回 True 表示"现在就不该点"）。
        ★ 2026-10-20 加：高压按钮同时受两件事约束 —— ① 仪器忙；② Local（手动增压）
          下 AUX2 不起作用、按钮本来就不该点。以前只有 _sync_hv_mode 管 ②，按钮
          也就没敢登记进 ①（登记了会被 _apply_busy_ui 又刷回 normal）。现在两个
          条件**叠加**（任一成立就灰），互不覆盖。
        """
        self._busy_btns.append((btn, normal, own, gate))

    def _apply_busy_ui(self):
        """按"仪器忙不忙"统一刷新那批按钮的可用性。幂等；只在状态翻转时动手。

        ★ 放在 `_drain` 里每 120 ms 调一次 —— 这样**不用**在每个"任务开始/结束"
          的分支里手工开关按钮（那种写法一定会漏，本文件已吃过好几次亏：
          `_scan_busy` / `_tscan_busy` / `_disconnected` / `_on_cmd_end` 各管一摊，
          新加一条任务就漏一处）。
        """
        busy, _who = self._instr_busy()
        # ★ 2026-10-20：缓存键必须含"额外禁用条件"的状态。只比 busy 的话，
        #   切 Local↔Remote（busy 没变）时按钮不会刷新，高压键会停在错的状态上。
        _gate_states = []
        for _b, _n, _o, _g in self._busy_btns:
            try:
                _gate_states.append(bool(_g()) if _g is not None else None)
            except Exception:                # noqa: BLE001  判据本身出错 → 按"该灰"处理
                _gate_states.append(True)
        _sig = (busy, tuple(_gate_states))
        if _sig == self._busy_ui_state:
            return
        self._busy_ui_state = _sig
        for btn, normal, own, gate in self._busy_btns:
            # 忙的是"它自己"时保持可用（例：监测运行中，停止监测键必须能点）
            b = self._instr_busy(exclude=(own,))[0] if own else busy
            if gate is not None:
                try:
                    b = b or bool(gate())
                except Exception:            # noqa: BLE001
                    b = True
            try:
                btn.config(state=('disabled' if b else normal))
            except Exception:                # noqa: BLE001
                pass

    # ---------- 分段扫描的段表（★ 2026-11-07 fun） ----------
    def _scan_mode_changed(self):
        """单段 / 分段切换：隐藏单段范围行，显示段表（首段由当前参数预填）。

        分段时全局 nrec 仍是"段行 nrec 留空"的默认值 —— 不丢失单段模式的参数。
        """
        multi = bool(self.var_segmode.get())
        try:
            if multi:
                if not self.seg_rows:
                    self._seg_add_row(self.var_start.get(), self.var_stop.get(),
                                      self.var_step.get(), '')
                self._scan_r1.pack_forget()
                self.fr_segs.pack(fill='x', padx=SEC_PAD_X, pady=(2, 0),
                                  before=self._scan_r2)
            else:
                self.fr_segs.pack_forget()
                # ★ 2026-11-30：锚点从 `_scan_rm` 改成 `_scan_r2` —— 扫描方式
                #   已移进 `fr_more`（另一个父容器），`pack(before=` 跨容器会抛
                #   TclError，而这里外层是 `except: pass` ⇒ 会**静默**导致
                #   分段切回单段后起始/终止/步长整行不回来。r1 本来就在 r2 之前。
                self._scan_r1.pack(fill='x', padx=SEC_PAD_X, pady=(6, 0),
                                   before=self._scan_r2)
        except Exception:                # noqa: BLE001  控件尚未建好/已销毁
            pass
        self._scan_refresh_estimate()

    def _scan_more_toggled(self):
        """显示 / 收起「更多参数（扫描方式 / 光栅策略）」；默认收起。

        ★ 2026-11-12：备注不进折叠框（每次采集都要填，收起会漏填）——
          它现在在「启动与状态」卡片顶部，永远可见。
        ★ 2026-11-30：扫描方式进了折叠框 —— 常驻区放不下 5 行（678 高度下
          可视 130 px），而暗本底比它更该露在外面（选错 = 扣错本底）。
        """
        try:
            if self.var_more.get():
                if self.fr_more.winfo_manager() != 'pack':
                    self.fr_more.pack(fill='x', after=self._scan_more_anchor)
            elif self.fr_more.winfo_manager() == 'pack':
                self.fr_more.pack_forget()
        except Exception:                # noqa: BLE001  控件尚未建好/已销毁
            pass

    def _seg_add_row(self, start='', stop='', step='', nrec=''):
        """加一行段参数 → 控件捆（测试直接调它验段表行为）。"""
        if len(self.seg_rows) >= MAX_SCAN_SEGS_GUI:
            self._log('分段扫描最多 %d 段（再多请拆成多次采集）'
                      % MAX_SCAN_SEGS_GUI, 'warn')
            return None
        row = tk.Frame(self.fr_seg_rows, bg=C_BG)
        row.pack(fill='x', pady=(2, 0))
        vs = [tk.StringVar(value=v) for v in (start, stop, step, nrec)]
        ents = []
        for var, wdt in zip(vs, (9, 9, 9, 6)):
            e = tk.Entry(row, textvariable=var, width=wdt, justify='center',
                         font=F_BODY)
            e.pack(side='left', padx=(4, 2))
            var.trace_add('write', lambda *a: self._scan_refresh_estimate())
            ents.append(e)
        btn_del = self._btn(row, u'删除',
                            lambda r=row: self._seg_del_row(r))
        btn_del.pack_configure(padx=(6, 0))
        rec = {'frame': row, 'vars': vs, 'entries': ents, 'btn_del': btn_del}
        self.seg_rows.append(rec)
        self._scan_refresh_estimate()
        return rec

    def _seg_del_row(self, row):
        """删除一行段参数（至少保留一段 —— 删光就没有"扫描范围"了）。"""
        if len(self.seg_rows) <= 1:
            self._log('分段扫描至少要保留一段', 'warn')
            return
        for i, r in enumerate(self.seg_rows):
            if r['frame'] is row:
                r['frame'].destroy()
                del self.seg_rows[i]
                self._scan_refresh_estimate()
                return

    def _scan_busy(self, on):
        """扫描中禁用「开始」、置灰本页参数输入，避免中途改参数。

        ★ 2026-10-22（S2）：暂停/中止/终止按钮已移出本页（底部状态栏唯一入口，
          态与文案归 `_apply_task_controls`）—— 这里只管**参数框**。
        ★ 2026-10-09：开始键由 `_apply_busy_ui` 统一管（任何任务忙就置灰）。
        ★ scan_paused 复位保留在 `not on` 分支：扫描结束 = 暂停态作废
          （标志仍只由事件与本方法写，不归按钮管）。
        """
        try:
            self.btn_scan.config(bg=C_DISABLED if on else C_PRIMARY)
        except Exception:                    # noqa: BLE001
            pass
        # ★ 2026-11-07（审计修正）：docstring 一直写"置灰本页参数输入"，但原来只
        #   禁用了步长下拉 —— 起止/nrec/BWTH/分界/备注仍可改；扫描中改它们会让
        #   「估算」与实际在跑的那次不一致（后端用的是启动时的参数快照）。
        _state = 'disabled' if on else 'normal'
        try:
            self.cbo_step.config(state='disabled' if on else 'readonly')
            self.chk_bins.config(state=_state)
            for _w in getattr(self, '_scan_inputs', []):
                _w.config(state=_state)
            for _rb in getattr(self, '_scan_mode_radios', []):
                _rb.config(state=_state)
            self.btn_seg_add.config(state=_state)
            for _r in getattr(self, 'seg_rows', []):
                for _e in _r['entries']:
                    _e.config(state=_state)
                _r['btn_del'].config(state=_state)
        except Exception:                    # noqa: BLE001  控件已销毁等
            pass
        self._apply_busy_ui()
        if not on:
            self.scan_paused = False

    def _scan_preview(self, p, note, auto_gr):
        """扫描前预览文件命名（★ rc67，fun 要求）→ (是否继续, 戳, 预览路径)。

        名字由 `sp_paths.spectrum_target` 生成 —— 与后端落盘**同一份实现**，
        所以预览到的就是真正会写的那个名字（同名撞车时也含 `_2`）。
        戳在这里定下来、随 `stamp=` 发给后端 ⇒ 后端不会再另起一个时间戳。

        ⚠ BWTH 选「自动」时，文件名里的 bwth 段由**实测光强**决定，
          这里只能按当前估计显示 —— 对话框里会明确标出来。
        """
        _v = getattr(self, 'var_trig', None)
        _trig = str(_v.get() if _v is not None else 'B').strip().upper()
        if _trig not in ('A', 'B'):
            _trig = 'B'
        _stamp = time.strftime('%Y%m%d%H%M%S')
        _bw = p['bwth'] if p['bwth'] >= 0 else DEFAULT_BWTH
        try:
            _path = sp_paths.spectrum_target(
                CSV_DIR, p['start'], p['stop'], p['step'],
                gr=('auto' if auto_gr else None), bwth=_bw, nrec=p['nrec'],
                trig=_trig, note=note, st=_stamp,
                # ★ 2026-11-07：分段扫描在参数段写 segsN（与后端落盘同一份实现）
                segs=(len(p['segs']) if p.get('multi') else None))
        except Exception as e:                     # noqa: BLE001
            self._log(u'文件名预览失败（不影响扫描）：%r' % (e,), 'warn')
            return True, '', ''
        _bg = {'scan': u'扣扫描基线', 'fixed': u'扣定波长基线'}.get(
            str(p.get('bg_sub')), u'不扣')
        _lines = [
            u'将保存为：',
            u'    %s' % os.path.basename(_path),
            u'',
            u'目录  %s' % os.path.dirname(_path),
        ]
        if p.get('multi'):
            _lines.append(u'分段  共 %d 段（按起始波长升序执行）' % len(p['segs']))
            for _i, _x in enumerate(p['segs'], 1):
                _lines.append(u'  段 %d  %g → %g nm，步长 %g nm，nrec %d，%d 点'
                              % (_i, _x['start'], _x['stop'], _x['step'],
                                 _x['nrec'], _x['n']))
            _lines.append(u'  ⚠ 段间空隙为未测量区间 —— 曲线/分析不跨段连线')
        else:
            _lines.append(u'波段  %g → %g nm，步长 %g nm，共 %d 点'
                          % (p['start'], p['stop'], p['step'], p['n']))
        _lines += [
            u'每点  nrec %d 条%s · BWTH %s'
            % (p['nrec'], u'（段行未填时使用）' if p.get('multi') else '',
               ('%d' % _bw) if p['bwth'] >= 0
               else u'自动（当前估计 %d）' % _bw),
            u'光栅  %s' % (u'按波长自动换（分界 %g nm）' % p['gr_switch']
                          if auto_gr else u'沿用「单色仪与光路」页所选'),
            u'暗本底  %s' % _bg,
            u'触发  %s' % (u'模式 A · 外部 TTL' if _trig == 'A'
                          else u'模式 B · 内部 AUX1'),
        ]
        if p['bwth'] < 0:
            _lines.append(u'')
            _lines.append(u'⚠ BWTH 选了自动：文件名里的 bwth 以实测选档为准')
        # ★ rc69（现场报告）：大步长踩不到线心 / 已有基线却不扣 —— 只提示不拦
        # ★ 2026-11-07：分段时逐段检查，相同提示只写一次。
        _seg_chk = (p['segs'] if p.get('multi') else
                    [dict(start=p['start'], stop=p['stop'], step=p['step'])])
        _warns = []
        for _x in _seg_chk:
            for _w in scan_param_warnings(_x['start'], _x['stop'], _x['step'],
                                          p.get('bg_sub'),
                                          bool(self._bg_fixed or self._bg_scan)):
                if _w not in _warns:
                    _warns.append(_w)
        for _w in _warns:
            _lines.append(u'')
            _lines.append(_w)
        _lines.append(u'')
        _lines.append(u'开始扫描吗？')
        if not messagebox.askokcancel(u'扫描前确认（文件命名）',
                                      u'\n'.join(_lines)):
            self._log(u'已取消（扫描前预览）', 'issue')
            return False, '', ''
        return True, _stamp, _path

    def do_scan_start(self):
        p, err = self._scan_params()
        if err:
            self._log('启动扫描被拒：%s' % err, 'issue')
            messagebox.showwarning('参数有误', err)
            return
        if self.scan_active:
            self._log('已有扫描在跑，等它结束或点「中止扫描」', 'warn')
            return
        if self.tscan_active:
            self._log('时间扫描进行中，别同时跑波长扫描（两者都要独占 SR430）', 'warn')
            return
        # ★ 2026-10-09：把"进光预检 / 光路监测 / 辅助任务"也纳进来 ——
        #   原来只查了 scan / tscan。于是"预检连采到一半点开始扫描"会让预检
        #   剩下的采样被扫描的点顶掉、状态行互相覆盖（预检结论直接失真）。
        busy, who = self._instr_busy(exclude=('scan', 'tscan'))
        if busy:
            self._log('仪器正忙（%s）—— 等它结束再开始扫描' % who, 'warn')
            return
        if self.pre_last_bad:
            if not messagebox.askokcancel(
                    '进光稳定性未通过',
                    '上次进光预检的 CV 偏大（>%.0f%%），常见原因是光纤未固定/手持。\n\n'
                    '现在扫描拿到的强度数据不可跨扫描比较（峰位仍然可用）。\n\n仍要开始吗？'
                    % PRECHECK_CV_LIMIT):
                self._log('已取消（进光预检未通过）', 'issue')
                return
        # ★ 光栅匹配 / 策略（2026-10-10 新增"按波长自动换"）：
        #   自动换模式下"用哪片"由分界规则决定 ⇒ 不再检查"当前所选片是否配这个波段"，
        #   但仍如实告知：本波段跨不跨分界、会切几次、以及"接缝不可比"这个代价。
        g = 0
        auto_gr = p.get('gr_switch', 0.0) > 0
        if auto_gr:
            _sw = p['gr_switch']
            _lo, _hi = min(p['start'], p['stop']), max(p['start'], p['stop'])
            if _lo < _sw < _hi:
                self._log('光栅策略：按波长自动换 — 分界 %.1f nm；本波段跨分界，'
                          '扫描中途将切 1 次光栅（+56~62 s），并在分界处插入 1 个重叠点'
                          % _sw, 'scan')
                self._log('注意：两段光栅不同（效率口径不同），曲线在分界处会有「台阶」——'
                          '跨分界不可直接当一条连续谱用；重叠点供两段归一化拼接', 'warn')
            else:
                _which = 1 if _hi <= _sw else 2
                self._log('光栅策略：按波长自动换 — 分界 %.1f nm；本波段不跨分界，'
                          '准备阶段选一次光栅 %d（若当前不是该片需 56~62 s）'
                          % (_sw, _which), 'scan')
        else:
            # （旧行为）光栅**在「单色仪与光路」模块选**，这里只检查"选的那片与本次波段对不对"
            #   实测数据头已证实：过去 600~700 nm 一直跑在光栅 1「闪耀 300 nm」上，
            #   效率只有光栅 2 的 1/2 左右 —— 这个检查不能省，但它不代替用户切光栅。
            fit, g, gwhy = self._scan_grating_check()
            if g in (1, 2) and not fit:
                if not messagebox.askokcancel(
                        '光栅与波段不匹配',
                        '当前光栅为 %s，本次扫描 %g→%g nm：\n%s\n\n'
                        '用错光栅不会损坏仪器，但信号会明显变弱'
                        '（600~700 nm 上光栅 2 约为光栅 1 的 2 倍）。\n\n'
                        '换片请到「单色仪与光路」模块（切换需 56~62 s）；'
                        '或在本页把「光栅策略」选成「按波长自动换」让它自己切。\n\n'
                        '仍用当前光栅扫吗？'
                        % (GRATING_NAMES.get(g, '光栅 %d' % g), p['start'], p['stop'], gwhy)):
                    self._log('已取消（光栅与波段不匹配）', 'issue')
                    return
            elif g in (1, 2):
                self._log('光栅：%s（由「单色仪与光路」模块设定，本次沿用）'
                          % GRATING_NAMES.get(g, '光栅 %d' % g), 'scan')
        # ★ 2026-10-22 P2：备注段双端校验的 GUI 一半 —— 空格/下划线/路径
        #   符号/超长一律拒绝启动，一个命令都不发（后端还会再校验一次，
        #   那是防线不是副本）。合法空串 = 不写备注段。
        if sp_paths is None:
            self._log('启动扫描被拒：命名模块 sp_paths 没加载上（发布包不完整？）',
                      'err')
            return
        _ok_note, _note = sp_paths.valid_note(self.var_scan_note.get())
        if not _ok_note:
            self._log(u'启动扫描被拒：%s' % _note, 'issue')
            messagebox.showwarning(u'备注不合法', _note)
            return
        # ★ 2026-10-10（fun）：Local 手动增压 → **每次扫描**登记本次实际高压。
        #   放在这里（参数校验 / 仪器忙 / 光栅检查都过了之后）—— 取消则一个命令都不发。
        _ok_hv, _hvman = self._ask_hv_manual('本次波长扫描')
        if not _ok_hv:
            return
        # ★ 2026-10-07：bg_sub 不再写死 1，改由界面上的「暗本底」单选决定
        #   2=用已存基线（默认）/1=现场重采/0=不扣
        # ★ 2026-10-10：gr_switch>0 由后端按波长分段自动换光栅（见「光栅策略」）
        # ★ rc67：扫描前预览文件命名 —— 取消则一个命令都不发（停在发送之前）。
        _ok_prev, _stamp, _prev_path = self._scan_preview(p, _note, auto_gr)
        if not _ok_prev:
            return
        # ★ 2026-11-07：分段扫描只发 segs（后端以它为准）；单段仍是原参数串。
        _common = ('nrec=%d,bwth=%d,grating=0,gr_switch=%g,'
                   'hv_manual=%g,bg_sub=%s,save_bins=%d,trig_hz=%g,note=%s'
                   % (p['nrec'], p['bwth'], p.get('gr_switch', 0.0), _hvman,
                      p['bg_sub'], p['save_bins'], p.get('trig_hz', 0.0), _note))
        if p.get('multi'):
            _segs_txt = ';'.join('%g:%g:%g:%d'
                                 % (_x['start'], _x['stop'], _x['step'],
                                    _x['nrec']) for _x in p['segs'])
            args = 'segs=%s,%s' % (_segs_txt, _common)
        else:
            args = ('start=%g,stop=%g,step=%g,%s'
                    % (p['start'], p['stop'], p['step'], _common))
        if _stamp:
            # 预览定下的戳 ⇒ 后端不会再另起一个（否则预览的名字不是最终名字）
            args += ',stamp=%s' % _stamp
        self._curve_reset(p['start'], p['stop'])
        # ★ 2026-11-09：段视图初始化（分段扫描默认显示第一段并跟随当前段）
        self._scan_segs = list(p.get('segs') or [])
        self._scan_seg_refresh()
        try:
            if p.get('multi'):
                self.var_segfollow.set(True)
                self._scan_seg_follow(1)
            else:
                self.var_segfollow.set(False)
        except Exception:                    # noqa: BLE001
            pass
        self.peak = 0.0          # ★ 扫描峰值按"本次扫描"重新计（否则会带进扫描前单次读数/监测的旧峰值）
        self.peak_nm = None      # ★ rc41：峰位与峰值同生命周期
        self.scan_active = True
        self.scan_paused = False
        self._scan_busy(True)
        # ★ rc55：底部「已用 / 剩」以启动估算为基准；自动换光栅会多一个重叠点
        # ★ 2026-11-07：分段扫描按段累加；分界落在某段内部时该段多一个重叠点
        #   （落在段间空隙时不插 —— 与后端 same 口径）。
        _prog_est = self._scan_estimate(p['n'], p['nrec'], p['bwth'],
                                        p.get('bg_sub', 2),
                                        p.get('gr_switch', 0.0),
                                        p.get('trig_mode'), p.get('trig_hz', 0.0),
                                        segs=p.get('segs'))
        if p.get('multi'):
            for _x in p.get('segs') or []:
                if 0 < p.get('gr_switch', 0) and \
                        _x['start'] < p['gr_switch'] < _x['stop']:
                    _prog_est += self._scan_estimate(
                        1, _x['nrec'], p['bwth'], 0, 0.0,
                        p.get('trig_mode'), p.get('trig_hz', 0.0))
        elif (p.get('gr_switch', 0.0) > 0
                and p['start'] < p['gr_switch'] < p['stop']):
            _prog_est += self._scan_estimate(1, p['nrec'], p['bwth'],
                                             0, 0.0,
                                             p.get('trig_mode'),
                                             p.get('trig_hz', 0.0))
        self._prog_start('scan', _prog_est)
        if auto_gr:
            gtxt = '光栅按波长自动换（分界 %.1f nm）' % p['gr_switch']
        else:
            gtxt = (GRATING_NAMES.get(g) if g in (1, 2) else '沿用当前光栅')
        # 状态行只留"在扫什么"；nrec/BWTH/光栅策略在参数区与日志里，不重复
        if p.get('multi'):
            self.var_scan_state.set(
                '分段扫描中：%d 段 / %d 点（%g→%g nm）'
                % (len(p['segs']), p['n'], p['start'], p['stop']))
        else:
            self.var_scan_state.set(
                '扫描中：%g→%g nm / %g nm / %d 点'
                % (p['start'], p['stop'], p['step'], p['n']))
        self._exp_scan = 'run'
        self._exp_flash_scan = ''
        self._render_export_region()
        self._log('启动扫描：%s' % args, 'scan')
        if _prev_path:
            self._log(u'文件：%s（预览已确认）' % os.path.basename(_prev_path),
                      'scan')
        if p['save_bins']:
            self._log('本次额外保存每点的 1024 个 bin（3D 矩阵，含时间轴表头）→ '
                      '文件较大，扫描完会另行提示文件名', 'scan')
        if not auto_gr and g in (1, 2):
            self._log('光栅：%s（若与当前不同，后端会先切光栅并回读校验，需 56~62 s）'
                      % gtxt, 'scan')
        self.send('scan:' + args)

    # ---------- 断点续扫（★ 2026-11-11 P0） ----------
    def _resume_probe_one(self, path):
        """判断一份主数据能不能续扫 → (可续, 说明, 参数)。

        只读、不改任何文件。判据全部来自**文件自己**（表头 + 行数 + 尾行），
        不依赖界面当前参数 —— 续扫的意义就是"按原栅格接着测"。
        """
        if sp_paths is None:
            return False, '命名模块没加载上（发布包不完整？）', {}
        try:
            if not path or not os.path.exists(path):
                return False, '文件不存在', {}
            if not _is_within(path, CSV_DIR):
                return False, '文件不在数据目录内', {}
            pn = sp_paths.parse_name(path)
            if not pn or pn.get('kind') != 'spectrum' or pn.get('part'):
                return False, '不是本程序的光谱主数据', {}
            if sp_paths.is_derived(path):
                return False, '这是派生件（曲线/摘要/Excel 副本），不续扫', {}
            head = self._csv_head_fields(path)
            segs_txt = str(head.get('segs') or '').strip()
            try:
                start = float(head.get('start'))
                stop = float(head.get('stop'))
                step = float(head.get('step'))
                nrec = max(1, int(float(head.get('nrec') or 1)))
            except (TypeError, ValueError):
                return False, '文件头缺 start/stop/step/nrec，无法确定波长栅格', {}
            if segs_txt:
                n_exp = 0
                for _it in segs_txt.split(';'):
                    a = _it.split(':')
                    if len(a) != 4:
                        return False, '文件头的分段定义读不懂', {}
                    n_exp += int(round((float(a[1]) - float(a[0]))
                                       / float(a[2]))) + 1
            else:
                n_exp = int(round((stop - start) / step)) + 1
            rows = 0
            ab = tm = False
            try:
                with open(path, 'r', encoding='utf-8-sig') as f:
                    for line in f:
                        if line.startswith('#'):
                            if line.startswith('# ok='):
                                toks = line.split()
                                ab = any(t == 'aborted=1' for t in toks)
                                tm = any(t == 'terminated=1' for t in toks)
                            continue
                        if line.startswith('wavelength'):
                            continue
                        if line[:1].isdigit():
                            rows += 1
            except OSError as e:
                return False, '文件读不了：%r' % (e,), {}
            if rows >= n_exp and not ab and not tm:
                return False, '这份已经跑完（%d/%d 点），无需续扫' % (rows, n_exp), {}
            gr_sw = 0.0
            try:
                gr_sw = float(head.get('gr_switch') or 0.0)
            except (TypeError, ValueError):
                gr_sw = 0.0
            bins = 1 if os.path.exists(os.path.splitext(path)[0] + '_bins.csv') else 0
            # 原文件的 BWTH：续扫沿用同一档才叫"同条件接上"（否则后端会报
            # 「BWTH 14 → 9」的条件差异）。读不到就退回界面当前值。
            try:
                bwth = int(float(head.get('BWTH')))
                if not (0 <= bwth <= 19):
                    bwth = None
            except (TypeError, ValueError):
                bwth = None
            return True, '已有 %d/%d 点' % (rows, n_exp), {
                'file': path, 'start': start, 'stop': stop, 'step': step,
                'nrec': nrec, 'segs': segs_txt, 'gr_switch': gr_sw,
                'rows': rows, 'n_exp': n_exp, 'save_bins': bins,
                'bwth': bwth}
        except Exception as e:                     # noqa: BLE001
            return False, '检查失败：%r' % (e,), {}

    def _resume_find(self):
        """找一份可续扫的主数据：先看本次会话的最后一份，再按时间倒序扫目录。"""
        cands = []
        _f = getattr(self.scan_state, 'file', None)
        if _f:
            cands.append(_f)
        try:
            ps = [p for p in glob.glob(os.path.join(CSV_DIR, 'spectrum_*.csv'))
                  if sp_paths is not None and not sp_paths.is_derived(p)]
            ps.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            cands.extend(ps)
        except OSError:
            pass
        seen = set()
        reasons = []
        for p in cands:
            if p in seen:
                continue
            seen.add(p)
            ok, why, prm = self._resume_probe_one(p)
            if ok:
                return prm, reasons
            reasons.append('%s：%s' % (os.path.basename(p), why))
        return None, reasons[:3]

    def do_scan_resume(self):
        """续扫「上一份」未完成的光谱（★ 2026-11-11 P0）。

        为什么必须有这个入口：中止后界面一直提示"用断点续扫"，但 GUI 从来没
        发过 resume 参数 —— 后端能力在、界面没有入口，用户只能整段重扫，
        目录里于是多出一份完整数据。这里从**文件自己的表头**还原参数
        （后端会逐项比对 step/start/stop/segs，不一致直接拒），保证接在同一
        个波长栅格上、写进同一个 CSV。
        """
        who = self._acquirer()
        if who != 'idle':
            self._log('仪器正忙（%s）—— 等任务结束再续扫' % who, 'warn')
            return
        prm, reasons = self._resume_find()
        if not prm:
            msg = ('没有可续扫的数据（需要 spectrum_*.csv 主数据且没跑完）')
            self._log(msg + ('：' + '；'.join(reasons) if reasons else ''), 'warn')
            messagebox.showinfo('断点续扫', msg)
            return
        _ok_hv, _hvman = self._ask_hv_manual('本次续扫')
        if not _ok_hv:
            return
        _desc = '已有 %d / %d 点（缺 %d 点）' % (prm['rows'], prm['n_exp'],
                                                max(0, prm['n_exp'] - prm['rows']))
        if not messagebox.askokcancel(
                '断点续扫',
                '续扫这份数据：\n\n  %s\n  %s\n\n'
                '将按文件头记录的参数（%g→%g nm / 步长 %g nm）接着测缺的点，'
                '写进同一个文件：不新建、不覆盖已有点。\n\n'
                '注意：新采的点按「当前」暗本底设置计算 cps_bg_sub。'
                % (os.path.basename(prm['file']), _desc,
                   prm['start'], prm['stop'], prm['step'])):
            self._log('已取消续扫', 'warn')
            return
        try:
            _bw = int(float(self.var_bwth.get()))
        except (TypeError, ValueError):
            _bw = -1
        if prm.get('bwth') is not None:
            # 优先沿用**原文件**的采集窗（续扫 = 同条件接上；界面当前值只作兜底）
            _bw = int(prm['bwth'])
        # `resume_from` 放**最后**：它是唯一带路径的参数，万一文件名里出现
        # 分隔符（正常不会有，valid_note 已挡），被切坏的也只是它自己尾巴。
        _common = ('nrec=%d,bwth=%d,grating=0,gr_switch=%g,'
                   'hv_manual=%g,bg_sub=%s,save_bins=%d,note=,resume=1,'
                   'resume_from=%s'
                   % (prm['nrec'], _bw, prm['gr_switch'], _hvman,
                      str(self.var_bg.get() or 'none'), prm['save_bins'],
                      prm['file']))
        if prm['segs']:
            # 分段文件：把表头里的段定义**原样**带上 —— 后端按它做精确比对，
            # 少一个字符就判"分段定义不一致"并拒绝（这是对的：段划分不同，
            # 两份数据接起来必然错位）。此时 start/stop/step 只作命名代表值。
            _args = 'segs=%s,%s' % (prm['segs'], _common)
        else:
            _args = ('start=%g,stop=%g,step=%g,%s'
                     % (prm['start'], prm['stop'], prm['step'], _common))
        self.scan_active = True
        self.scan_paused = False
        self._scan_busy(True)
        self.peak = 0.0
        self.peak_nm = None
        try:
            self._curve_reset(prm['start'], prm['stop'])
        except Exception:                          # noqa: BLE001
            pass
        try:
            _n_left = max(1, prm['n_exp'] - prm['rows'])
            _est = self._scan_estimate(_n_left, prm['nrec'], _bw,
                                       str(self.var_bg.get() or 'none'),
                                       prm['gr_switch'])
            self._prog_start('scan', _est)
        except Exception:                          # noqa: BLE001
            pass
        self.var_scan_state.set('续扫中：%s' % os.path.basename(prm['file']))
        self._exp_scan = 'run'
        self._exp_flash_scan = ''
        self._render_export_region()
        self._log('续扫：%s（%s）' % (os.path.basename(prm['file']), _desc), 'scan')
        self._log('续扫参数：%s' % _args, 'scan')
        self.send('scan:' + _args)

    def do_scan_cancel(self):
        if not self.scan_active:
            self._log('当前没有扫描在跑', 'warn')
            return
        self._log('已请求中止扫描（后端在当前点结束后停；数据已落盘，'
                  '停下来后点「↻ 续扫」接着测）', 'warn')
        self.send('cancel')

    def do_scan_terminate(self):
        """终止本次扫描（★ 2026-10-07，与「中止」区别）。

        中止 = 当前点采完即停，**已采到的点全部保留**，可续扫接着来。
        终止 = 立即停，**本次数据作废、不保留落盘**（已采点一并作废、文件删除）。
        什么时候用终止：参数填错了、光路临时被碰了、样品状态变了
        ——这次测的不代表你想测的东西，留着反而会误导后面对比。
        """
        if not self.scan_active:
            self._log('当前没有扫描在跑', 'warn')
            return
        if not messagebox.askokcancel(
                '终止扫描',
                '与「中止」的区别：\n\n'
                '  中止 = 当前点采完就停，「已采数据全部保留」，可续扫\n'
                '  终止 = 立即停，「本次数据全部作废」—— 已采的点也不保留，\n'
                '         不生成数据文件\n\n'
                '确认终止吗？（数据删掉就找不回来了）'):
            return
        self._log('已请求「终止」扫描（立即停，本次数据作废、不保留落盘）', 'issue')
        self.send('terminate')

    def do_scan_pause(self):
        """暂停 / 继续（★ 2026-10-07 新增；2026-10-22 S2 起入口在底部状态栏）。

        与「中止」的区别，这是这次改动最需要讲清的一点：
          暂停 = 停在当前点之前，仪器不动、数据不丢、**可以接着跑**
          中止 = 结束本次任务，光标停住，需要另起续扫才能继续
        按钮文案（暂停/继续）由底部 `_apply_task_controls` 按 scan_paused 渲染。
        """
        if not self.scan_active:
            self._log('当前没有扫描在跑', 'warn')
            return
        self.scan_paused = not self.scan_paused
        # ★ rc45（P1-03）：暂停/继续是幂等的**目标状态**（pause / resume），
        #   不再用同一个 pause 命令翻转 —— 重复的暂停请求不可能把任务放跑。
        # ★ rc46（P1）：带上目标 task_id（后端只接受指向当前活动任务的请求，
        #   旧任务的迟到控制被拒绝，不会误控后续任务）。
        _cmd = 'resume' if not self.scan_paused else 'pause'
        if getattr(self, '_active_task_id', None):
            _cmd = '%s:%s' % (_cmd, self._active_task_id)
        self.send(_cmd)
        if self.scan_paused:
            self._prog_pause()
            self.var_scan_state.set('已请求暂停')
            self._log('已请求暂停（当前点结束后停住，可继续）', 'warn')
        else:
            self._prog_resume()
            self.var_scan_state.set('已请求继续')
            self._log('已请求继续扫描', 'scan')

    # ---------- 标签页⑤：时间扫描 ----------
    def _build_tab_tscan(self):
        """波长固定，看计数率随时间怎么变（稳定性 / 漂移 / 预热过程）。

        ★ 与「波长扫描」页的分工：那页扫的是波长（出谱形），这页扫的是时间（出漂移）。
          曲线绘制两者共用一份代码（_build_curve / _curve_redraw 的 src 参数）。

        ★ 时间轴口径必须写在界面上：
          模式 B（内部 AUX1）下点与点之间没有物理时间零点，
          所以只能看秒级以上的慢变化，不能拿去做寿命/时间分辨；
          模式 A（外部 TTL）下 t=0 有物理意义。
        """
        box = tk.Frame(self.tab_tscan, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        # ---- 框架①：参数 ----
        pf = self._section(box, '时间扫描参数')

        self.var_twl = tk.StringVar(value='cur')        # cur = 不动波长
        self.var_tn = tk.StringVar(value='60')          # 目标点数
        self.var_tdur = tk.StringVar(value='0')         # 目标时长（秒）
        self.var_tinterval = tk.StringVar(value='0')    # 采样间隔
        self.var_tnrec = tk.StringVar(value='1')
        self.var_tbwth = tk.StringVar(value='-1')
        self.var_tbg = tk.StringVar(value='none')

        r1 = self._row(pf, pady=(6, 0))
        tk.Label(r1, text='波长 nm', bg=C_BG, font=F_BODY).pack(side='left', padx=(6, 2))
        tk.Entry(r1, textvariable=self.var_twl, width=8, justify='center',
                 font=F_BODY).pack(side='left')
        tk.Label(r1, text='（cur = 用当前波长不动）', bg=C_BG, fg=sem_fg('note'),
                 font=sem_font('note')).pack(side='left', padx=(4, 10))
        for label, var, wdt in (('点数 n', self.var_tn, 6),
                                ('时长 秒', self.var_tdur, 6)):
            tk.Label(r1, text=label, bg=C_BG, font=F_BODY).pack(side='left', padx=(6, 2))
            tk.Entry(r1, textvariable=var, width=wdt, justify='center',
                     font=F_BODY).pack(side='left')
            var.trace_add('write', lambda *a: self._tscan_refresh_estimate())
        self.var_twl.trace_add('write', lambda *a: self._tscan_refresh_estimate())

        r2 = self._row(pf, pady=(4, 0))
        for label, var, wdt in (('间隔 秒', self.var_tinterval, 5),
                                ('累加 nrec', self.var_tnrec, 4),
                                ('采集窗 BWTH', self.var_tbwth, 4)):
            # ③ param：字段名与主行「点数 n / 时长 秒」同款（F_BODY + 主文字色）
            tk.Label(r2, text=label, bg=C_BG, fg=C_TEXT, font=F_BODY).pack(
                side='left', padx=(6, 2))
            tk.Entry(r2, textvariable=var, width=wdt, justify='center',
                     font=F_BODY).pack(side='left')
            var.trace_add('write', lambda *a: self._tscan_refresh_estimate())
        tk.Label(r2, text='（间隔 = 每点之间额外等待）',
                 bg=C_BG, fg=sem_fg('note'), font=sem_font('note')).pack(
            side='left', padx=(6, 0))

        # ★ 2026-10-07 暗本底三态，与扫描页同口径（默认「用已存基线」）。
        #   ★ 必须独占一行：原来与「间隔/nrec/BWTH」挤在同一行，
        #     冒烟测试实测溢出 94 px（需要 890 / 可用 796）—— 1366×768 工控机上会截断。
        r2b = self._row(pf, pady=(3, SEC_PAD_Y))
        # ③ param：与扫描页同名同款
        tk.Label(r2b, text='暗本底', bg=C_BG, fg=C_TEXT,
                 font=F_BODY).pack(side='left', padx=(6, 2))
        for val, txt in (('fixed', '扣定波长基线'), ('none', '不扣')):
            tk.Radiobutton(r2b, text=txt, value=val, variable=self.var_tbg,
                           bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                           selectcolor=C_CARD, font=F_BTN,
                           command=self._tscan_refresh_estimate
                           ).pack(side='left', padx=(0, 6))
        # ★ 2026-10-23（UI/UX S2）：「测基线」按钮已收口到「连接与高压」页的
        #   「暗本底测量」区（时间扫描波长不动，只需定波长基线，但入口只有那一处）。

        # 动作 / 派生估算 / 状态行**同一分区**（与波长扫描页同构）
        f_run = self._section(box, '启动与状态')
        r3 = self._row(f_run, pady=(6, 0))
        self.btn_tscan = self._btn(r3, '▶ 开始时间扫描', self.do_tscan_start,
                                   primary=True)
        self._reg_busy_btn(self.btn_tscan, gate=self._need_both)
        # ★ rc46：「取当前波长」从参数行移到动作行 —— 它是个动作，不是参数；
        #   留在参数行会把那一行撑到 579 px，也让"参数在上、动作在下"不成立。
        self.btn_tscan_current = self._btn(r3, '取当前波长',
                                           self.do_tscan_use_current)
        # ★ 2026-10-22（S2）：暂停/中止/终止移出本页 —— 底部状态栏唯一入口。
        r3b = self._row(f_run, pady=(3, 0))
        # ⑤ derived：与波长扫描页同一类（点数 / 耗时是算出来的）⇒ 同一副样子
        self.lbl_tscan_est = tk.Label(r3b, text='', bg=C_BG, fg=sem_fg('derived'),
                                      font=sem_font('derived'))
        self.lbl_tscan_est.pack(anchor='w')

        # ★ rc54：状态行只在底部常驻栏显示（与扫描页同一条规矩）。
        self.var_tscan_state = tk.StringVar(
            value='未开始。点数与时长谁先到听谁的（都为 0 会被拒绝）。')
        r4 = self._row(f_run, pady=(4, SEC_PAD_Y))
        tk.Label(r4, text='内部触发：只用于秒级以上慢过程，不可测寿命',
                 bg=C_BG, fg=C_WARN, font=F_CAPTION, justify='left').pack(anchor='w')

        # ---- 框架②：曲线（与扫描页共用绘制代码，x 轴换成时间）----
        self._build_curve(box, src='tscan', title=' 时间扫描曲线 ',
                          tip='暂无数据 —— 点「开始时间扫描」后在此逐点绘制')

        # ★ rc46：导出入口在顶部导航「导出数据」阶段，本页不再重复提示
        #   （扫描页没有这条，三页要一致）。
        self._tscan_refresh_estimate()

    # ================= 时间扫描：参数与启动 =================
    def _tscan_params(self):
        """读界面参数并校验。返回 (dict, 错误串)。"""
        try:
            n = int(float(self.var_tn.get()))
            dur = float(self.var_tdur.get())
            interval = float(self.var_tinterval.get())
            nrec = int(float(self.var_tnrec.get()))
            bwth = int(float(self.var_tbwth.get()))
        except (ValueError, OverflowError, tk.TclError):
            return None, '参数必须都是数字'
        if not all(math.isfinite(x) for x in (n, dur, interval, nrec, bwth)):
            return None, '参数必须是有限数字（nan/inf 不接受）'
        wl = self.var_twl.get().strip()
        if wl.lower() not in ('cur', 'current', ''):
            try:
                wl_v = float(wl)
            except ValueError:
                return None, '波长写 cur 或数字（nm）'
            # ★ 2026-10-20：范围文案来自 sp_optics（量程改了这里自动跟着改）
            if not (sp_optics.WL_MIN < wl_v < sp_optics.WL_MAX):
                return None, '波长应在 %s' % sp_optics.optics_limits_text('wl')
        if n <= 0 and dur <= 0:
            return None, '必须给停止条件：点数 n>0 或 时长>0'
        if n < 0 or dur < 0 or interval < 0:
            return None, '点数 / 时长 / 间隔都不能为负'
        if interval > 3600:
            return None, '采样间隔不能超过 3600 s'
        if n > MAX_SCAN_POINTS_GUI:
            return None, '点数不能超过上限 %d' % MAX_SCAN_POINTS_GUI
        if dur > MAX_TSCAN_DUR_GUI:
            return None, '时长不能超过上限 7 天'
        if nrec < 1:
            return None, 'nrec 必须 ≥ 1'
        if nrec > MAX_NREC_GUI:
            return None, 'nrec 不能超过上限 %d（单点耗时与它成正比）' % MAX_NREC_GUI
        if not (-1 <= bwth <= 19):
            return None, 'BWTH 必须在 0~19（-1 = 自动选档）'
        # ★ 2026-11-03：与波长扫描同源（工作模式页登记），0 = 未登记。
        _hz_var = getattr(self, 'var_trig_hz', None)
        _hz_raw = (_hz_var.get() if _hz_var is not None
                   else (sp_optics.get_trig_hz() if sp_optics else 0.0))
        try:
            trig_hz = float(str(_hz_raw).strip() or 0)
        except (ValueError, OverflowError, tk.TclError):
            return None, '外部触发频率必须是数字（Hz）'
        if not math.isfinite(trig_hz) or trig_hz < 0 or trig_hz > 1e6:
            return None, '外部触发频率必须在 0~1e6 Hz（0 = 未登记）'
        _trig_var = getattr(self, 'var_trig', None)
        try:
            trig_mode = (((_trig_var.get() if _trig_var is not None else 'B')
                          or 'B')).strip().upper()
        except (tk.TclError, AttributeError):
            trig_mode = 'B'
        if trig_mode not in ('A', 'B'):
            trig_mode = 'B'
        return dict(wl=wl or 'cur', n=n, dur=dur, interval=interval,
                    nrec=nrec, bwth=bwth, bg_sub=str(self.var_tbg.get() or 'none'),
                    trig_mode=trig_mode, trig_hz=trig_hz), None

    def _tscan_estimate(self, nrec, bwth, interval, trig_mode=None, trig_hz=0.0):
        """估算每点耗时（秒）。

        ★ 与 `_scan_estimate` 共用 `_point_seconds`（A/B 分模型），只把固定成本
          换成 TSCAN_FIX_S：时间扫描不移动单色仪，省掉机械定位与 settle。
          锚点 BWTH=14 / nrec=1 / interval=0 实测约 0.96 s/点。
        ★ interval 是**点与点之间的人工间隔**，直接相加。
        """
        return (self._point_seconds(nrec, bwth, trig_mode, trig_hz,
                                    fixed=TSCAN_FIX_S,
                                    fixed_a=TSCAN_FIX_TRIGA_S) + interval)

    def _tscan_refresh_estimate(self):
        """参数变化 → 更新「每点耗时 · 预计总时长 · 预计点数」。"""
        lbl = getattr(self, 'lbl_tscan_est', None)
        if lbl is None:
            return
        try:
            p, err = self._tscan_params()
        except Exception:                    # noqa: BLE001
            p, err = None, '参数无法解析'
        if err:
            lbl.config(text=marked('derived', '参数：%s' % err), fg=C_WARN)
            return
        per = self._tscan_estimate(p['nrec'], p['bwth'], p['interval'],
                                   p.get('trig_mode'), p.get('trig_hz', 0.0))
        total = None
        if p['n'] > 0:
            total = p['n'] * per
        if p['dur'] > 0:
            total = min(total, p['dur']) if total else p['dur']
        rate = (1.0 / per) if per > 0 else 0.0
        lbl.config(text=marked('derived',
                               '每点 %.2f s（%.2f 点/s）· 预计 %s%s'
                               % (per, rate, _fmt_dur(total or 0),
                                  ' · 约 %d 点' % int(total / per)
                                  if (total and per > 0) else '')),
                   fg=C_DERIVED)

    def _tscan_busy(self, on):
        """扫描中禁用「开始」、置灰输入，避免中途改参数。

        ★ 2026-10-22（S2）：暂停/中止/终止按钮已移出本页（底部状态栏唯一入口，
          态与文案归 `_apply_task_controls`）。tscan_paused 复位保留在 not on 分支。
        """
        try:
            self.btn_tscan.config(bg=C_DISABLED if on else C_PRIMARY)
        except Exception:                    # noqa: BLE001
            pass
        self._apply_busy_ui()
        if not on:
            self.tscan_paused = False

    def do_tscan_terminate(self):
        """终止时间扫描（与「中止」区别同 do_scan_terminate）。"""
        if not self.tscan_active:
            self._log('当前没有时间扫描在跑', 'warn')
            return
        if not messagebox.askokcancel(
                '终止时间扫描',
                '  中止 = 当前点采完就停，已采数据保留\n'
                '  终止 = 立即停，本次数据全部作废、不保留落盘（文件删除）\n\n'
                '确认终止吗？（数据删掉就找不回来了）'):
            return
        self._log('已请求「终止」时间扫描（立即停，本次数据作废、不保留落盘）', 'issue')
        self.send('terminate')

    def do_tscan_pause(self):
        """时间扫描的暂停/继续（与波长扫描同一个后端命令 pause；入口在底部状态栏）。"""
        if not self.tscan_active:
            self._log('当前没有时间扫描在跑', 'warn')
            return
        self.tscan_paused = not self.tscan_paused
        # ★ rc45（P1-03）：与波长扫描同一口径（pause / resume 幂等目标状态）
        # ★ rc46（P1）：同样带上目标 task_id
        _cmd = 'resume' if not self.tscan_paused else 'pause'
        if getattr(self, '_active_task_id', None):
            _cmd = '%s:%s' % (_cmd, self._active_task_id)
        self.send(_cmd)
        if self.tscan_paused:
            self._prog_pause()
            self.var_tscan_state.set('已请求暂停')
            self._log('已请求暂停时间扫描', 'warn')
        else:
            self._prog_resume()
            self.var_tscan_state.set('已请求继续')
            self._log('已请求继续时间扫描', 'scan')

    def do_tscan_use_current(self):
        """把「单色仪与光路」页当前波长填进来（省得手抄）。"""
        try:
            wl = float(self.var_wl.get())
        except (ValueError, tk.TclError):
            self._log('取不到当前波长：请先在「单色仪与光路」页读一次波长', 'warn')
            return
        self.var_twl.set('%g' % wl)
        self._log('时间扫描波长已设为当前波长 %g nm' % wl)

    def do_tscan_start(self):
        p, err = self._tscan_params()
        if err:
            self._log('启动时间扫描被拒：%s' % err, 'issue')
            messagebox.showwarning('参数有误', err)
            return
        if self.tscan_active:
            self._log('已有时间扫描在跑，等它结束或点「中止」', 'warn')
            return
        if self.scan_active:
            self._log('波长扫描进行中，别同时跑时间扫描', 'warn')
            return
        # ★ 2026-10-09：与 do_scan_start 用同一句判据（原来只查了 pre 一项）
        busy_t, who_t = self._instr_busy(exclude=('tscan', 'scan'))
        if busy_t:
            self._log('仪器正忙（%s）—— 等它结束再开始时间扫描' % who_t, 'warn')
            return
        per = self._tscan_estimate(p['nrec'], p['bwth'], p['interval'],
                                   p.get('trig_mode'), p.get('trig_hz', 0.0))
        span = 0.0
        if p['n'] > 0:
            span = p['n'] * per
        if p['dur'] > 0:
            span = min(span, p['dur']) if span else p['dur']
        tag = time.strftime('ts%H%M%S')
        # ★ 2026-10-10（fun）：Local 手动增压 → 每次采集登记本次实际高压
        _ok_hv, _hvman = self._ask_hv_manual('本次时间扫描')
        if not _ok_hv:
            return
        args = ('wl=%s,n=%d,dur=%g,interval=%g,nrec=%d,bwth=%d,hv_manual=%g,'
                'bg_sub=%s,trig_hz=%g,tag=%s'
                % (p['wl'], p['n'], p['dur'], p['interval'], p['nrec'], p['bwth'],
                   _hvman, p['bg_sub'], p.get('trig_hz', 0.0), tag))
        self._curve_reset(0.0, max(span, 1.0), src='tscan')
        self.peak = 0.0
        self.peak_nm = None
        self.tscan_active = True
        self._data_avail['tscan'] = False   # 旧 tscan 上下文已重置，成功后再说
        self._tscan_busy(True)
        # ★ rc55：时间扫描的总时长在启动前已经算好（点数×每点，或时长上限）
        self._prog_start('tscan', span)
        stop = ('采满 %d 点' % p['n']) if p['n'] > 0 else ''
        if p['dur'] > 0:
            stop = (stop + ' 或 ' if stop else '') + '跑满 %g s' % p['dur']
        self.var_tscan_state.set('时间扫描中：波长 %s ｜ 停止条件 %s' % (p['wl'], stop))
        self._exp_tscan = 'run'
        self._exp_flash_tscan = ''
        self._render_export_region()
        self._log('启动时间扫描：%s' % args, 'scan')
        self.send('tscan:' + args)

    def do_tscan_cancel(self):
        if not self.tscan_active:
            self._log('当前没有时间扫描在跑', 'warn')
            return
        self._log('已请求中止时间扫描（后端在当前点结束后停；已采点都会保留，'
                  '点太少时文件名标 _incomplete）', 'warn')
        self.send('cancel')

    # ================= 进光稳定性预检 =================
    def do_precheck(self):
        """在当前波长连采 PRECHECK_N 次，算 CV —— 用来区分"进光不稳"还是"仪器不稳"。

        ★ 为什么需要：手持光纤时 660 nm 峰在五次扫描间差过 3.5 倍，
          而一次扫描要跑好几分钟。预检能在开跑前把"白跑一趟"挡掉。
        """
        # ★ 2026-10-09：改成统一判据（原来查了 pre/scan/tscan，漏了光路监测与辅助任务）。
        #   预检是"连采 N 次"——与监测的连续采样走同一条 sample 通道，
        #   两边同时开必然互相顶掉采样点。
        busy, who = self._instr_busy()
        if busy:
            self._log('仪器正忙（%s）—— 等它结束再预检' % who, 'warn')
            return
        self.pre = {'on': True, 'left': PRECHECK_N, 'vals': []}
        self._pre_live = 0
        self.var_scan_state.set('进光预检中：连采 %d 次…' % PRECHECK_N)
        self._log('进光预检：当前波长连采 %d 次（先确认已升压、光路已通）' % PRECHECK_N,
                  'scan')
        self.send('once')

    def _precheck_feed(self, cps):
        """收到一次 sample 就喂进来；采满 PRECHECK_N 次出结论。"""
        self._pre_live += 1          # 这次读数等它的 cmd_end 来结账（见 _on_cmd_end）
        self.pre['vals'].append(cps)
        self.pre['left'] -= 1
        if self.pre['left'] > 0:
            self.send('once')
            return
        vals = self.pre['vals']
        self.pre['on'] = False
        # ★ 2026-11-05：口径收到 sp_stats。预检历史上用**总体**方差 (/n)，
        #   而扫描/摘要用样本方差 (/(n-1)) —— 同名 CV 不可比。这里保持
        #   ddof=0 不改判据（未上机复验前不悄悄改变进光门禁），但公式只剩一份。
        _st = sp_stats.basic_stats(vals, ddof=0)
        n = _st.n
        mean = _st.mean
        std = _st.std
        cv = _st.cv if _st.mean > 0 else 999.0
        ok = cv <= PRECHECK_CV_LIMIT
        self.pre_last_bad = not ok
        detail = '均值 %.0f ± %.0f cps（CV %.1f%%，%d 次）' % (mean, std, cv, n)
        if ok:
            self._log('✅ 进光预检通过：%s —— 计数链路稳定，可以扫描' % detail, 'ok')
            self.var_scan_state.set('进光预检通过：%s' % detail)
        else:
            hint = ('光太弱' if mean < 100 else '进光不稳 —— 光纤必须夹持固定，别手持；'
                                             '手抖/角度偏移会让耦合效率随机变化')
            self._log('⚠ 进光预检未通过：%s → 可能原因：%s' % (detail, hint), 'issue')
            self.var_scan_state.set('⚠ 进光预检未通过：%s（%s）' % (detail, hint))

    # ================= 曲线：几何 / 绘制 / 悬停 / SVG =================
    # ---------- 分段扫描：段视图 / 跟随当前段（★ 2026-11-09） ----------
    def _scan_seg_ranges(self):
        """分段范围 [(start, stop), …]；优先启动时下发的 segs，其次完成凭证。"""
        segs = getattr(self, '_scan_segs', None)
        if segs:
            return [(float(x['start']), float(x['stop'])) for x in segs]
        st = self.scan_state
        stats = (st.meta or {}).get('seg_stats') or []
        if stats:
            return [(float(x['start']), float(x['stop'])) for x in stats]
        out = {}
        for (x, _v), sid in zip(st.pts, getattr(st, 'seg_ids', []) or []):
            if sid is None:
                continue
            lo, hi = out.get(sid, (x, x))
            out[sid] = (min(lo, x), max(hi, x))
        return [out[k] for k in sorted(out)]

    def _scan_seg_refresh(self):
        """更新「段视图」下拉：总览 + 每段范围。"""
        cbo = getattr(self, 'cbo_segview', None)
        if cbo is None:
            return
        rng = self._scan_seg_ranges()
        vals = [u'总览'] + [u'%d:%g–%g' % (i + 1, a, b)
                            for i, (a, b) in enumerate(rng)]
        try:
            _cur = cbo.current()
            cbo.configure(values=vals)
            if not (0 <= _cur < len(vals)):
                cbo.current(0)
        except Exception:                    # noqa: BLE001
            pass

    def _scan_seg_view_changed(self, _e=None):
        """手动选段：横轴收到该段（总览 = 复位）。"""
        cbo = getattr(self, 'cbo_segview', None)
        if cbo is None:
            return
        idx = cbo.current()
        rng = self._scan_seg_ranges()
        st = self.scan_state
        st.view = None if (idx <= 0 or idx > len(rng)) else rng[idx - 1]
        try:                                 # 手动选择 = 不再跟随
            self.var_segfollow.set(False)
        except Exception:                    # noqa: BLE001
            pass
        self._curve_title_update('scan')
        self._curve_redraw('scan')

    def _scan_seg_follow(self, seg_i):
        """扫描中把横轴跟到当前段（仅当勾了「跟随当前段」）。"""
        try:
            if not self.var_segfollow.get():
                return
        except Exception:                    # noqa: BLE001
            return
        rng = self._scan_seg_ranges()
        try:
            _i = int(seg_i)
        except (TypeError, ValueError):
            return
        if not (1 <= _i <= len(rng)):
            return
        _v = rng[_i - 1]
        st = self.scan_state
        if st.view != _v:
            st.view = _v
            self._curve_title_update('scan')
            self._curve_redraw('scan')
        cbo = getattr(self, 'cbo_segview', None)
        if cbo is not None:
            try:
                if cbo.current() != _i:
                    cbo.current(_i)          # 程序设置不触发 Selected 事件
            except Exception:                # noqa: BLE001
                pass

    def _curve_reset(self, x0, x1, src='scan'):
        """开始新任务：清空曲线、设定 x 轴范围。

        src='scan' → x 是波长；src='tscan' → x 是时间（秒）。
        """
        st = self._curve_state(src)
        st.pts = []
        st.seg_ids = []
        st.cur_seg = None
        st.range = (float(x0), float(x1))
        st.rendered = -1
        st.highlight = None              # 新任务：亮峰表的选中高亮作废
        st.view = None                   # 新任务：框选放大复位
        if src == 'scan':
            self._peak_sel = None
        self._zoom = None
        self._curve_title_update(src)
        self._curve_hover_off(src)
        self._curve_redraw(src)

    def _curve_add(self, x, cps, src='scan', seg=None):
        """追一个点（同 x 覆盖，x 递减忽略 —— 别把折线画乱）。

        ★ 2026-11-07：`seg` = 分段扫描的段号（1 起；单段/时间扫描为 None）。
          段号变化处会在重画时断开折线 —— 段间空隙没测过，不能连一条假直线。
        """
        x = float(x)
        st = self._curve_state(src)
        pts = st.pts
        if pts and abs(pts[-1][0] - x) < 1e-9:
            pts[-1] = (x, float(cps))
            if len(st.seg_ids) >= len(pts):
                st.seg_ids[-1] = seg
        elif pts and x < pts[-1][0]:
            pass
        else:
            pts.append((x, float(cps)))
            st.seg_ids.append(seg)
        if seg is not None:
            st.cur_seg = seg
        # ★ 2026-10-24（P2）：最多 4 Hz 重画。被限掉的那一帧用 after 补上，
        #   保证最后一个点最终一定画出来（不是"最后一个点永远不显示"）。
        now = time.time()
        if now - self._curve_last_draw.get(src, 0.0) >= 0.25:
            self._curve_last_draw[src] = now
            self._curve_redraw(src)
            return
        self._curve_draw_pending[src] = True
        if not self._curve_flush_scheduled.get(src):
            self._curve_flush_scheduled[src] = True
            self.root.after(260, lambda s=src: self._curve_flush(s))

    def _curve_flush(self, src='scan'):
        self._curve_flush_scheduled[src] = False
        if self.closing:
            return
        if self._curve_draw_pending.pop(src, False):
            self._curve_last_draw[src] = time.time()
            self._curve_redraw(src)

    def _curve_layout(self, w=None, h=None, src='scan'):
        """算一次绘图几何：画布尺寸 + 数据→像素映射 + 刻度间隔。

        Canvas 绘制与 SVG 导出**共用这一份**，保证屏幕看到的和导出的一致。
        ★ src 决定"画哪一份数据、x 轴叫什么" —— 扫描 = 波长，时间扫描 = 时间。
        ★ 几何本身在模块级 `curve_geom()` 里（纯函数，可被离线验证脚本直接调用，
          见 tools/check_curve_text.py）。这里只负责"取控件尺寸 + 取数据"。
        """
        S = self._curve_src(src)
        cv = S['cv']
        if cv is None:
            cv = self.curve_canvas
        if w is None:
            w = max(cv.winfo_width(), 200)
        if h is None:
            h = max(cv.winfo_height(), 100)
        st = self._curve_state(src)
        _view = getattr(st, 'view', None)
        nm0, nm1 = _view if _view else S['rng']
        _pts = S['pts']
        # ★ 2026-11-07：段号与点一一对应；框选放大时一起过滤，断线位置才不跑偏。
        _ids = list(getattr(st, 'seg_ids', []) or [])
        if len(_ids) != len(_pts):
            _ids = [None] * len(_pts)
        if _view and len(_pts) >= 2:
            # rc51：只把视野内的点交给几何 —— 纵轴（asinh/贴底/收顶）随之
            # 按可见数据重算，放大后弱线细节才真正铺满画布。
            _in_view = [(p, _ids[i]) for i, p in enumerate(_pts)
                        if nm0 - 1e-9 <= p[0] <= nm1 + 1e-9]
            if len(_in_view) >= 2:
                _pts = [p for p, _g in _in_view]
                _ids = [_g for _p, _g in _in_view]
            else:
                nm0, nm1 = S['rng']
        elif _view:
            nm0, nm1 = S['rng']
        # 段号变化处 = 折线断开处（段间空隙是未测量区间）
        _breaks = [i for i in range(1, len(_pts)) if _ids[i] != _ids[i - 1]]
        _vals = [v for _n, v in _pts]
        vmax = max(_vals, default=0.0)
        vmin = min(_vals, default=0.0)      # ★ 2026-10-13：允许负值（扣本底可能为负）
        g = sp_curve.curve_geom(w, h, nm0, nm1, vmax, S['xlabel'], vmin,
                                vals=_vals)
        # ★ 2026-10-13：相邻点像素间距决定 marker 画法 —— 太密就只高亮当前点。
        _gap = (g['x1'] - g['x0']) / max(len(_pts) - 1, 1)
        g.update(pts=_pts, breaks=_breaks, cv=cv, xfmt=S['xfmt'], src=src,
                 dense=_gap < sp_curve.CURVE_MARKER_MIN_GAP)
        return g

    @staticmethod
    def _curve_yticks(L):
        """y 轴刻度值（★ 2026-10-20 起只是 sp_curve.y_ticks 的薄转发）。

        Canvas 与 SVG 导出共用这一份，保证屏幕与导出的刻度一致；
        0 基线（扣本底后的零点）一定是刻度点，绘制时画成实线。
        vbot=0（无负值）时退化为 [0 … vtop]，与旧行为一致。
        """
        return sp_curve.y_ticks(L)

    def _curve_redraw(self, src='scan'):
        """重画曲线（坐标轴 + 网格 + 折线 + 峰值标注）。点数少，整幅重画最简单也最稳。"""
        S = self._curve_src(src)
        cv = S['cv']
        if cv is None:
            return
        cv.delete('all')
        setattr(self, S['ph'], None)
        S['st'].hover_ids = ()
        L = self._curve_layout(src=src)
        pts = L['pts']
        # 网格 + 刻度（★ 2026-10-20：刻度值/锚点/间隔都来自 sp_curve，屏幕与导出同源）
        for nm in sp_curve.x_ticks(L):
            x = L['sx'](nm)
            cv.create_line(x, L['y0'], x, L['y1'], fill=C_LINE)
            # ★ 边缘刻度换个锚点：贴着框的刻度用 'w'/'e' 向内画，
            #   否则半个字被框边切掉（fun 指出"有的文字被框遮住了部分"）。
            anc, dx = sp_curve.tick_anchor(x, L)
            cv.create_text(x + dx, L['y1'] + CURVE_TICK_DY, anchor=anc, fill=C_SUB,
                           font=F_CAPTION, text='%g' % round(nm, 6))
        # ★ 2026-10-13：y 刻度以 0 为锚向两侧展开（vbot 可能为负），负值区也有刻度可循。
        for v in sp_curve.y_ticks(L):
            y = L['sy'](v)
            cv.create_line(L['x0'], y, L['x1'], y,
                           fill=C_LINE, dash=None if abs(v) < 1e-9 else (2, 3))
            cv.create_text(L['x0'] - CURVE_YLABEL_DX, y, anchor='e', fill=C_SUB,
                           font=F_CAPTION, text='%g' % round(v, 6))
        # 轴
        cv.create_line(L['x0'], L['y0'], L['x0'], L['y1'], fill=C_TEXT)
        cv.create_line(L['x0'], L['y1'], L['x1'], L['y1'], fill=C_TEXT)
        # ★ rc50：纵轴类型直接标在单位上 —— 信息行要留给「亮峰表…」按钮。
        cv.create_text(L['x0'] - CURVE_YLABEL_DX, L['y0'] - 2, anchor='se',
                       fill=C_SUB, font=F_CAPTION,
                       text=('cps·asinh' if L.get('ylog') else 'cps'))
        # ★ 2026-10-07（fun 指出"波长刻度和标签文字重叠"）：
        #   轴标题「波长 nm」原来画在 (x1, y1+6)——和**最后一个刻度数字同一行同一高度**
        #   （刻度在 x1 附近、标题 anchor='ne' 也贴右端）⇒ 必然叠字。
        #   改法：轴标题单独占底部一行（CURVE_TITLE_DY=22），刻度仍在 y1+6；
        #   并且首/末刻度做边界收缩，避免数字压到轴框外被"框遮住"。
        cv.create_text((L['x0'] + L['x1']) / 2, L['y1'] + CURVE_TITLE_DY, anchor='n',
                       fill=C_SUB, font=F_CAPTION, text=L['xlabel'])
        # ★ 2026-11-11（P0-D）：对比曲线（细灰虚线）垫在数据线**下面**。
        #   ★ 只画：不参与判峰/峰表/导出；关掉后整幅重画，画布元素数自然复原。
        _cmp = getattr(self, '_cmp', None) or {}
        if src == 'scan' and _cmp.get('pts'):
            try:
                for _part in sp_curve.split_at(_cmp['pts'], []):
                    _flat = sp_curve.flat_polyline(
                        sp_curve.decimate_minmax(_part), L)
                    if len(_flat) >= 4:
                        cv.create_line(*_flat, fill=C_SUB, width=1, dash=(3, 3))
                if _cmp.get('label'):
                    cv.create_text(L['x0'] + 6, L['y0'] + 6, anchor='nw',
                                   fill=C_SUB, font=F_CAPTION,
                                   text=u'参照 ' + _cmp['label'])
            except Exception:                    # noqa: BLE001  参照线画坏不影响主图
                pass
        # 折线 + 数据点
        if pts:
            # ★ 2026-10-24（P2）：绘制抽稀（保峰），屏幕与 SVG 共用同一份。
            # ★ 2026-11-07：按段切开 —— 分段扫描的段间空隙不画连线。
            for _part in sp_curve.split_at(pts, L.get('breaks') or []):
                flat = sp_curve.flat_polyline(sp_curve.decimate_minmax(_part), L)
                if len(flat) >= 4:
                    cv.create_line(*flat, fill=C_DATA, width=2, smooth=False)
            # ★ 2026-10-13（fun："步长小的时候曲线上的点太密集"）：
            #   间距不足 CURVE_MARKER_MIN_GAP 时不逐点画圆（会糊成一片），
            #   只高亮"当前测量点"（最新一点，深色实心圆，随扫描移动）；
            #   间距足够时才逐点画小圆点，保留每点可见的细节。
            for x0, y0, x1, y1 in sp_curve.marker_circles(pts, L, L.get('dense')):
                # 当前点 = C_TEXT 深色实心圆：与数据蓝线、红峰值圈都区分开
                _cur = L.get('dense')
                cv.create_oval(x0, y0, x1, y1,
                               fill=C_TEXT if _cur else C_DATA,
                               outline=C_TEXT if _cur else C_DATA)
            # 峰值标注
            pnm, pv = sp_curve.peak_point(pts)
            x, y = L['sx'](pnm), L['sy'](pv)
            cv.create_oval(x - 3, y - 3, x + 3, y + 3, outline=C_ERR, width=2)
            cv.create_text(x + 6, y - 6, anchor='sw', fill=C_ERR, font=F_CAPTION,
                           text='峰 ' + L['xfmt'] % pnm + '\n%.0f cps' % pv)
            # ★ 2026-10-24（fun："尽量能展示好图谱形状"）：纵轴按高分位收顶后，
            #   被挡在窗口外的孤立尖峰在顶部画一个到顶三角（C_WARN 提醒色）。
            #   只改显示，pts 与落盘 CSV 的数值一个都不动。
            for _cx, _cv in sp_curve.clipped_points(pts, L):
                cv.create_polygon(_cx - 4, L['y0'] + 9, _cx + 4, L['y0'] + 9,
                                  _cx, L['y0'], fill=C_WARN, outline=C_WARN)
            # ★ rc49（fun）：自动标亮峰 —— 小圆点 + 波长；最大峰已在上方单独标 cps，
            #   相距 <30 px 的不重复标。规则见 sp_curve.bright_peaks 文件头常量。
            for _px, _py, _ty, _txt, _anc in sp_curve.peak_labels(
                    pts, L, max_pt=(pnm, pv)):
                cv.create_oval(_px - 2, _py - 2, _px + 2, _py + 2,
                               fill=C_ERR, outline=C_ERR)
                cv.create_text(_px, _ty, anchor=_anc, text=_txt,
                               fill=C_ERR, font=F_CAPTION)
            # ★ rc50：亮峰表选中的峰 → 竖虚线 + 圈；随每帧重画保留。
            _hl = S['st'].highlight
            if _hl:
                _hx, _hv = _hl
                if L['nm0'] - 1e-9 <= _hx <= L['nm1'] + 1e-9:
                    _px, _py = L['sx'](_hx), L['sy'](_hv)
                    cv.create_line(_px, L['y0'], _px, L['y1'],
                                   fill=C_WARN, dash=(4, 3))
                    cv.create_oval(_px - 5, _py - 5, _px + 5, _py + 5,
                                   outline=C_WARN, width=2)
            # ★ rc49：纵轴口径用短词（asinh / 起点 xxx / n 点收顶）放回信息行；
            #   不再画在图内左上角 —— 那里会和顶部亮峰标签打架。
        S['st'].rendered = len(pts)
        self._curve_info(src, L)

    # ---------- 曲线「对比上次」（rc13 · P0-D）----------
    def _cmp_pick(self, cur_path):
        """挑一份"上次"的扫描文件：同目录、非派生、非当前文件、按 mtime 最新。

        ★ 为什么不弹文件对话框：这个功能的语义就是"和上一次比"，自动取即可。
        """
        import glob as _glob
        d = os.path.dirname(cur_path) if cur_path else sp_paths.SNAP_DIR
        if not os.path.isdir(d):
            d = sp_paths.SNAP_DIR
        cands = []
        for p in _glob.glob(os.path.join(d, 'spectrum_*.csv')):
            if sp_paths.is_derived(p):
                continue
            try:
                if cur_path and os.path.abspath(p) == os.path.abspath(cur_path):
                    continue
                cands.append((os.path.getmtime(p), p))
            except OSError:
                continue
        if not cands:
            return ''
        cands.sort()
        return cands[-1][1]

    def _cmp_read(self, path):
        """读一份扫描 CSV → [(波长, 值), ...]（x 递增）。

        值取 `cps_bg_sub`（扣过本底的）；若整列都是 0 而 `cps` 有值，就用 `cps`
        —— 有些老文件没扣本底，直接画 0 会是一条假基线。
        """
        rows = []
        with open(path, encoding='utf-8', errors='replace') as f:
            for ln in f:
                if not ln or ln.startswith('#'):
                    continue
                p = ln.rstrip('\r\n').split(',')
                if len(p) < 3:
                    continue
                try:
                    rows.append((float(p[0]), float(p[2]), float(p[1])))
                except (TypeError, ValueError):
                    continue          # 表头行 / 坏行
        if not rows:
            return []
        if all(abs(r[1]) < 1e-12 for r in rows):
            rows = [(r[0], r[2], r[2]) for r in rows]
        rows.sort(key=lambda r: r[0])
        return [(r[0], r[1]) for r in rows]

    def _cmp_toggle(self):
        """勾选 / 取消「对比上次」。★ 只影响画布，不碰任何数据与计算结果。"""
        if not self.var_cmp.get():
            self._cmp = {'pts': [], 'label': '', 'path': ''}
            self._curve_redraw('scan')
            return
        cur = getattr(self.scan_state, 'file', None)
        path = self._cmp_pick(cur)
        if not path:
            self.var_cmp.set(False)
            self.var_scan_state.set(u'对比上次：同目录没有别的扫描文件')
            return
        try:
            pts = self._cmp_read(path)
        except Exception as e:                   # noqa: BLE001
            self.var_cmp.set(False)
            self.var_scan_state.set(u'对比上次：读取失败（%s）' % (e,))
            return
        if len(pts) < 2:
            self.var_cmp.set(False)
            self.var_scan_state.set(u'对比上次：%s 没有可用数据点'
                                    % os.path.basename(path))
            return
        self._cmp = {'pts': pts,
                     'label': '%s（%s）' % (
                         os.path.basename(path),
                         time.strftime('%m-%d %H:%M',
                                       time.localtime(os.path.getmtime(path)))),
                     'path': path}
        self._curve_redraw('scan')

    def _curve_info(self, src='scan', L=None):
        """曲线下方那行：最近点 / 峰值 / 进度（+ 纵轴口径说明）。

        ★ rc51：放大时只报**视野内**的最近点/峰值/点数 —— 曲线显示的是
          400~500 nm，底部却报全谱峰值会让人以为看到的是全谱。
        """
        S = self._curve_src(src)
        if not S['pts']:
            return
        try:
            if L is None:
                L = self._curve_layout(src=src)
            pts = L.get('pts') or S['pts']
            S['info'].set(sp_curve.info_line(pts, S['xfmt'],
                                             sp_curve.y_window_note(L)))
        except Exception:                    # noqa: BLE001
            pass

    # ---------- 亮峰表（rc50）----------
    def _open_peak_table(self):
        """打开亮峰表（非模态；扫描中每 1.2 s 自动刷新）。

        为什么用一个小窗口而不是塞进扫描页：曲线是主视图，表格放在页内会
        再把曲线挤小；非模态窗口也不挡着看曲线。表格用**数据间距**（x 跨度
        0.5%）而不是像素间距，所以不随窗口宽度变。
        """
        win = getattr(self, '_peak_win', None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                    self._refresh_peak_table()
                    return
            except Exception:                # noqa: BLE001
                pass
            self._peak_win = None
        win = tk.Toplevel(self.root)
        self._peak_win = win
        self._peak_rows, self._peak_sel, self._peak_sig = [], None, None
        win.title(u'亮峰表')
        win.configure(bg=C_BG)
        win.transient(self.root)          # 不 grab_set：扫描时还要看主曲线
        try:
            win.geometry('560x420+%d+%d'
                         % (self.root.winfo_rootx() + 120,
                            self.root.winfo_rooty() + 80))
        except Exception:                    # noqa: BLE001
            pass
        frm = tk.Frame(win, bg=C_BG)
        frm.pack(fill='both', expand=True, padx=12, pady=10)
        # ui-note-long: 峰表弹窗的判据/上限说明 —— 弹窗无版面压力，藏进 tooltip 反而看不到
        tk.Label(frm, text=u'规则：局部最高、高度 ≥ 最高峰 10%；表格最多 20 个'
                          u'（图内只标前 5 个）。点一行在曲线上竖线高亮。',
                 bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
                 justify='left', anchor='w', wraplength=520).pack(
            anchor='w', pady=(0, 6))
        tf = tk.Frame(frm, bg=C_BG)
        tf.pack(fill='both', expand=True)
        self.txt_peaks = tk.Text(tf, height=12, wrap='none', font=F_MONO,
                                 bg=C_CARD, fg=C_TEXT, bd=1, relief='solid',
                                 state='disabled')
        sb = ttk.Scrollbar(tf, command=self.txt_peaks.yview)
        self.txt_peaks.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.txt_peaks.pack(side='left', fill='both', expand=True)
        self.txt_peaks.tag_configure('picked', background=C_HOVER)
        self.txt_peaks.bind('<Button-1>', self._peak_click)
        bar = tk.Frame(frm, bg=C_BG)
        bar.pack(fill='x', pady=(8, 0))
        self._btn(bar, u'复制', self._peak_copy)
        self._btn(bar, u'导出 CSV…', self._export_peak_csv)
        self._btn(bar, u'刷新', self._refresh_peak_table)
        self._btn(bar, u'关闭', self._close_peak_table)
        win.protocol('WM_DELETE_WINDOW', self._close_peak_table)
        self._refresh_peak_table()
        self._peak_tick()

    def _peak_tick(self):
        """扫描中自动刷新（内容不变时不重写，避免打断文字选择）。"""
        win = getattr(self, '_peak_win', None)
        if win is None:
            return
        try:
            if not win.winfo_exists():
                return
            self._refresh_peak_table()
            self._peak_after = win.after(1200, self._peak_tick)
        except Exception:                    # noqa: BLE001
            pass

    def _close_peak_table(self):
        win = getattr(self, '_peak_win', None)
        self._peak_win = None
        _a = getattr(self, '_peak_after', None)
        self._peak_after = None
        try:
            if win is not None:
                if _a:
                    win.after_cancel(_a)
                win.destroy()
        except Exception:                    # noqa: BLE001
            pass
        self._peak_rows, self._peak_sel, self._peak_sig = [], None, None
        self.txt_peaks = None

    def _refresh_peak_table(self):
        win = getattr(self, '_peak_win', None)
        txt = getattr(self, 'txt_peaks', None)
        if win is None or txt is None:
            return
        try:
            if not win.winfo_exists():
                return
        except Exception:                    # noqa: BLE001
            return
        st = self.scan_state
        _ids = getattr(st, 'seg_ids', []) or []
        # ★ 2026-11-09：分段扫描逐段判峰（段内等步长；跨段步长/空隙不同，
        #   合在一起算会把峰位和"占最高峰"都算错）。
        if _ids and len(_ids) == len(st.pts):
            rows = sp_curve.peak_table_segments(st.pts, _ids)
        else:
            rows = [(0,) + tuple(r) for r in sp_curve.peak_table(st.pts)]
        _sig = tuple((s, round(x, 4), round(v, 1))
                     for s, _r, x, v, _p in rows)
        if _sig == getattr(self, '_peak_sig', None):
            return                           # 内容没变：不动文本框（保住选择/滚动）
        _old_x = None
        if self._peak_sel is not None and 0 <= self._peak_sel < len(self._peak_rows):
            _old_x = self._peak_rows[self._peak_sel][2]
        self._peak_sig = _sig
        self._peak_rows = rows
        if rows:
            _lines = [u'%-5s  %-5s  %-10s  %-11s  %s'
                      % (u'段', u'序号', u'波长(nm)', u'计数(cps)',
                         u'占段最高')]
            for seg, rank, x, v, ratio in rows:
                _lines.append(u'%-5s  %-5d  %-10.2f  %-11.0f  %.1f%%'
                              % ((u'—' if not seg else str(seg)), rank, x, v,
                                 ratio))
            body = '\n'.join(_lines)
        else:
            body = u'（暂无亮峰：数据不足，或没有 ≥10% 最高峰的峰）'
        try:
            txt.configure(state='normal')
            txt.delete('1.0', 'end')
            txt.insert('1.0', body)
            txt.configure(state='disabled')
        except Exception:                    # noqa: BLE001
            return
        # 刷新后尽量保住原来选中的峰（按波长 ±0.2 nm 对齐）；找不到就清高亮。
        self._peak_sel = None
        if _old_x is not None:
            for i, (_s, _r, x, _v, _p) in enumerate(rows):
                if abs(x - _old_x) <= 0.2:
                    self._peak_sel = i
                    break
            if self._peak_sel is None:
                self.scan_state.highlight = None
                self._curve_redraw('scan')
        self._peak_tag()

    def _peak_tag(self):
        txt = getattr(self, 'txt_peaks', None)
        if txt is None:
            return
        try:
            # ⚠ 不要用 'sel'：那是 Tk Text 的**默认选择**标签，会把用户
            #   手动框选的高亮一起清掉。
            txt.tag_remove('picked', '1.0', 'end')
            if (self._peak_sel is not None
                    and 0 <= self._peak_sel < len(self._peak_rows)):
                _ln = self._peak_sel + 2        # 第 1 行是表头
                txt.tag_add('picked', '%d.0' % _ln, '%d.end' % _ln)
        except Exception:                    # noqa: BLE001
            pass

    def _peak_click(self, ev):
        txt = getattr(self, 'txt_peaks', None)
        if txt is None:
            return
        try:
            _ix = txt.index('@%d,%d' % (ev.x, ev.y))
            _line = int(str(_ix).split('.')[0])
        except Exception:                    # noqa: BLE001
            return
        row = _line - 2                         # 第 1 行是表头
        if 0 <= row < len(self._peak_rows):
            self._peak_select(row)

    def _peak_select(self, row):
        """选中/取消第 row 行 → 曲线上竖线 + 圈（再点一次取消）。"""
        if not (0 <= row < len(self._peak_rows)):
            return
        if self._peak_sel == row:
            self._peak_sel = None
            self.scan_state.highlight = None
        else:
            self._peak_sel = row
            _seg, _rank, x, v, _p = self._peak_rows[row]
            self.scan_state.highlight = (x, v)
            # 选中的峰在放大视野外 ⇒ 先回到全范围，否则高亮看不见。
            _v = getattr(self.scan_state, 'view', None)
            if _v and not (_v[0] - 1e-9 <= x <= _v[1] + 1e-9):
                self.scan_state.view = None
                self._curve_title_update('scan')
        self._peak_tag()
        self._curve_redraw('scan')

    def _peak_tsv(self):
        """亮峰表的制表符文本（复制到 Excel 用）。"""
        _lines = [u'段\t序号\t波长(nm)\t计数(cps)\t占段最高(%)']
        for seg, rank, x, v, ratio in self._peak_rows:
            _lines.append(u'%s\t%d\t%.2f\t%.0f\t%.1f'
                          % ((u'—' if not seg else seg), rank, x, v, ratio))
        return '\n'.join(_lines)

    def _peak_csv_text(self):
        """亮峰表 CSV 正文（屏幕与导出共用同一份格式）。"""
        _src = getattr(self.scan_state, 'file', None)
        _src_name = os.path.basename(_src) if _src else u'未落盘'
        _lines = [u'# 亮峰表  源=%s  规则=局部最高且高度>=所在段最高峰10%%  '
                  u'每段最多20个' % _src_name,
                  'segment,rank,wavelength_nm,cps,ratio_pct']
        for seg, rank, x, v, ratio in self._peak_rows:
            _lines.append('%s,%d,%.4f,%.1f,%.2f'
                          % ((seg or ''), rank, x, v, ratio))
        return '\n'.join(_lines) + '\n'

    def _peak_copy(self):
        if not self._peak_rows:
            self._log(u'亮峰表：暂无亮峰可复制', 'warn')
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self._peak_tsv())
            self._log(u'亮峰表已复制（%d 个峰，可直接粘到 Excel）'
                      % len(self._peak_rows), 'ok')
        except Exception as e:               # noqa: BLE001
            self._log(u'亮峰表复制失败：%r' % (e,), 'err')

    def _export_peak_csv(self):
        if not self._peak_rows:
            messagebox.showinfo('没有亮峰', u'当前扫描没有可导出的亮峰。')
            return
        _src = getattr(self.scan_state, 'file', None)
        _stem = (os.path.splitext(os.path.basename(_src))[0] if _src
                 else 'peak_table_%s' % time.strftime('%Y%m%d_%H%M%S'))
        path = filedialog.asksaveasfilename(
            title=u'导出亮峰表', defaultextension='.csv',
            initialfile='%s_peaks.csv' % _stem,
            initialdir=CSV_DIR if os.path.isdir(CSV_DIR) else BASE,
            filetypes=[('CSV', '*.csv'), ('全部', '*.*')])
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8', newline='') as f:
                f.write(self._peak_csv_text())
        except OSError as e:
            messagebox.showerror('导出失败', repr(e))
            return
        self._log(u'亮峰表已导出：%s（%d 个峰）'
                  % (path, len(self._peak_rows)), 'ok')

    def _curve_motion(self, ev, src='scan'):
        """鼠标悬停：找最近的数据点，画一根竖线 + 数值。"""
        # 框选拖动期间不画悬停十字线（否则和框一起闪）。
        _z = getattr(self, '_zoom', None)
        if _z and _z.get('src') == src:
            return
        S = self._curve_src(src)
        if not S['pts'] or S['cv'] is None:
            return
        L = self._curve_layout(src=src)
        # 放大后只在可见点里找最近点（不把视野外的点吸出来）。
        best = sp_curve.nearest_point(L['pts'], L, ev.x)
        if best is None:
            self._curve_hover_off(src)
            return
        cv = S['cv']
        x, y = L['sx'](best[0]), L['sy'](best[1])
        if not S['st'].hover_ids:
            ln = cv.create_line(x, L['y0'], x, L['y1'], fill=C_SUB, dash=(2, 3))
            tx = cv.create_text(x, y - 10, anchor='s', fill=C_TEXT, font=F_CAPTION,
                                text='')
            S['st'].hover_ids = (ln, tx)
        ln, tx = S['st'].hover_ids
        cv.coords(ln, x, L['y0'], x, L['y1'])
        cv.coords(tx, x, y - 10)
        cv.itemconfig(tx, text=(L['xfmt'] % best[0]) + '  %.0f cps' % best[1])

    def _curve_hover_off(self, src='scan'):
        S = self._curve_src(src)
        cv = S['cv']
        if cv is None or not S['st'].hover_ids:
            return
        for i in S['st'].hover_ids:
            cv.delete(i)
        S['st'].hover_ids = ()

    # ---------- 框选放大（rc51）----------
    def _zoom_press(self, ev, src='scan'):
        """左键按在绘图区内 → 起一个框选（只取横轴范围）。"""
        S = self._curve_src(src)
        if not S['pts'] or S['cv'] is None:
            return
        if getattr(self, '_zoom', None):
            self._zoom = None
        L = self._curve_layout(src=src)
        if not (L['x0'] <= ev.x <= L['x1'] and L['y0'] <= ev.y <= L['y1']):
            return
        self._zoom = {'src': src, 'x0': ev.x, 'x': ev.x,
                      'L': L, 'rect': None}
        self._curve_hover_off(src)

    def _zoom_drag(self, ev, src='scan'):
        z = getattr(self, '_zoom', None)
        if not z or z.get('src') != src:
            return
        L = z['L']
        S = self._curve_src(src)
        x = min(max(ev.x, L['x0']), L['x1'])
        z['x'] = x
        cv = S['cv']
        if z['rect']:
            cv.delete(z['rect'])
            z['rect'] = None
        if abs(x - z['x0']) < 3:
            return
        # 竖带而不是任意矩形：横轴放大，纵轴交给自适应
        z['rect'] = cv.create_rectangle(
            min(z['x0'], x), L['y0'], max(z['x0'], x), L['y1'],
            outline=C_WARN, dash=(4, 2), width=1)

    def _zoom_release(self, ev, src='scan'):
        z = getattr(self, '_zoom', None)
        self._zoom = None
        if not z or z.get('src') != src:
            return
        L = z['L']
        S = self._curve_src(src)
        cv = S['cv']
        if z['rect']:
            try:
                cv.delete(z['rect'])
            except Exception:                # noqa: BLE001
                pass
        xa, xb = sorted((z['x0'], z['x']))
        if xb - xa < 12:                     # 误触/太小：不放大
            return
        _px_span = float(L['x1'] - L['x0'])
        _d_span = float(L['nm1'] - L['nm0'])
        if _px_span <= 0:
            return
        a = L['nm0'] + (xa - L['x0']) / _px_span * _d_span
        b = L['nm0'] + (xb - L['x0']) / _px_span * _d_span
        lo, hi = min(a, b), max(a, b)
        st = self._curve_state(src)
        _n = sum(1 for _x, _v in st.pts if lo - 1e-9 <= _x <= hi + 1e-9)
        if _n < 3:
            self._log(u'框选范围太窄（不足 3 个点）—— 未放大', 'warn')
            return
        st.view = (lo, hi)
        self._curve_title_update(src)
        self._curve_redraw(src)

    def _zoom_reset(self, ev=None, src='scan'):
        """双击 / 右键 → 回到全范围。"""
        z = getattr(self, '_zoom', None)
        self._zoom = None
        if z and z.get('rect'):
            S = self._curve_src(z.get('src') or src)
            try:
                S['cv'].delete(z['rect'])
            except Exception:                # noqa: BLE001
                pass
        st = self._curve_state(src)
        if not getattr(st, 'view', None):
            return
        st.view = None
        self._curve_hover_off(src)
        self._curve_title_update(src)
        self._curve_redraw(src)

    def _curve_title_update(self, src='scan'):
        """分区标题：放大时写明范围 + 双击复位；复位后恢复原标题。"""
        base = getattr(self, '_curve_base_title', {}).get(src)
        _box = {'scan': getattr(self, 'curve_box', None),
                'tscan': getattr(self, 'tscan_box', None),
                'mon': getattr(self, 'mon_box', None)}.get(src)
        if not base or _box is None:
            return
        st = self._curve_state(src)
        _v = getattr(st, 'view', None)
        if _v:
            _unit = 'nm' if src == 'scan' else 's'
            _txt = ' %s · %.4g–%.4g %s（双击复位） ' % (
                base.strip(), _v[0], _v[1], _unit)
        else:
            _txt = base
        try:
            _box.config(text=_txt)
        except Exception:                    # noqa: BLE001
            pass

    def _curve_plot_svg(self, w=900, h=420, src='scan'):
        """把当前曲线画成独立 SVG（矢量，可直接插进报告 / 浏览器打印成 PDF）。

        ★ 用 _curve_layout 的**同一份几何**，所以导出的图和屏幕上看到的一致。
          颜色全部取 sp_style 常量，不写字面量（样式验收会查）。
        """
        L = self._curve_layout(w, h, src=src)
        o = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d">' % (w, h, w, h),
             '<rect x="0" y="0" width="%d" height="%d" fill="%s"/>' % (w, h, C_CARD)]
        # ★ 2026-10-20：刻度与折线都走 sp_curve —— 屏幕（Canvas）和导出（SVG）
        #   从此不可能再各算一份。
        for nm in sp_curve.x_ticks(L):
            x = L['sx'](nm)
            o.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                     'stroke-width="0.5"/>' % (x, L['y0'], x, L['y1'], C_LINE))
            o.append('<text x="%.1f" y="%.1f" font-size="11" fill="%s" '
                     'text-anchor="middle">%g</text>' % (x, L['y1'] + 14, C_SUB,
                                                         round(nm, 6)))
        # ★ 2026-10-13：y 刻度以 0 为锚向两侧展开（与屏幕一致，vbot 可能为负）。
        for v in sp_curve.y_ticks(L):
            y = L['sy'](v)
            _sw = '1' if abs(v) < 1e-9 else '0.5'      # 0 基线略粗
            o.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                     'stroke-width="%s"/>' % (L['x0'], y, L['x1'], y, C_LINE, _sw))
            o.append('<text x="%.1f" y="%.1f" font-size="11" fill="%s" '
                     'text-anchor="end">%g</text>' % (L['x0'] - 8, y + 4, C_SUB,
                                                      round(v, 6)))
        o.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                 'stroke-width="1"/>' % (L['x0'], L['y0'], L['x0'], L['y1'], C_TEXT))
        o.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                 'stroke-width="1"/>' % (L['x0'], L['y1'], L['x1'], L['y1'], C_TEXT))
        o.append('<text x="%.1f" y="%.1f" font-size="12" fill="%s" '
                 'text-anchor="end">%s</text>' % (L['x1'], L['y1'] + 16, C_SUB,
                                                  L['xlabel']))
        o.append('<text x="%.1f" y="%.1f" font-size="12" fill="%s" '
                 'text-anchor="end">%s</text>'
                 % (L['x0'] - 8, L['y0'] - 4, C_SUB,
                    ('cps·asinh' if L.get('ylog') else 'cps')))
        pts = L['pts']
        if pts:
            # ★ 2026-11-07：按段切开画多条 polyline（段间空隙不连线）。
            for _part in sp_curve.split_at(pts, L.get('breaks') or []):
                o.append('<polyline fill="none" stroke="%s" stroke-width="1.8" '
                         'points="%s"/>' % (C_DATA,
                                            sp_curve.polyline_points_svg(
                                                sp_curve.decimate_minmax(_part), L)))
            pnm, pv = sp_curve.peak_point(pts)
            x, y = L['sx'](pnm), L['sy'](pv)
            o.append('<circle cx="%.2f" cy="%.2f" r="4" fill="none" stroke="%s" '
                     'stroke-width="1.5"/>' % (x, y, C_ERR))
            o.append('<text x="%.1f" y="%.1f" font-size="12" fill="%s">'
                     '峰 %s / %.0f cps</text>'
                     % (x + 8, y - 8, C_ERR, L['xfmt'] % pnm, pv))
            # ★ rc49：与屏幕同一份亮峰规则（自动标注）
            for _px, _py, _ty, _txt, _anc in sp_curve.peak_labels(
                    pts, L, max_pt=(pnm, pv)):
                o.append('<circle cx="%.2f" cy="%.2f" r="2" fill="%s"/>'
                         % (_px, _py, C_ERR))
                _ta = {'s': 'middle', 'sw': 'start', 'se': 'end',
                       'n': 'middle', 'nw': 'start', 'ne': 'end'}[_anc]
                _yb = _ty + (8.0 if _anc in ('n', 'nw', 'ne') else 0.0)
                o.append('<text x="%.1f" y="%.1f" font-size="11" fill="%s" '
                         'text-anchor="%s">%s</text>'
                         % (_px, _yb, C_ERR, _ta, _txt))
            # ★ 2026-10-24：与屏幕同一口径 —— 被收顶挡在外面的尖峰画到顶三角
            for _cx, _cv in sp_curve.clipped_points(pts, L):
                o.append('<polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f" '
                         'fill="%s"/>' % (_cx, L['y0'], _cx - 5, L['y0'] + 10,
                                          _cx + 5, L['y0'] + 10, C_WARN))
        _note = sp_curve.y_window_note(L).lstrip(u'　|｜ ')
        if _note:
            o.append('<text x="%.1f" y="%.1f" font-size="11" fill="%s">%s</text>'
                     % (L['x0'] + 6, L['y0'] + 12, C_WARN, _note))
        o.append('</svg>')
        return '\n'.join(o)

    # ================= 数据导出 =================
    # ---------- 完成凭证 fallback（★ 2026-10-22 P2，方案 6.4）----------
    def _load_scan_points(self, path, with_segs=False):
        """从主 CSV 读 (wavelength, cps) 点序列 —— GUI 重启后重建曲线用。

        主 CSV = # 开头条件头 + 一行表头 + 数据（wavelength,cps,cps_bg_sub,…）。
        只取前两列，与凭证字段无关（凭证可能没写全）。
        ★ 2026-11-07：with_segs=True 时同时返回每点所属段号（按 `# [段 i/N]`
          段头推断）—— 重启后重建的多段曲线仍能在段间空隙断开。
        """
        pts, ids = [], []
        _seg = 1
        with open(path, 'r', encoding='utf-8-sig') as f:
            for line in f:
                if line.startswith('# [段 '):
                    _m = re.match(r'# \[段 (\d+)/', line)
                    if _m:
                        _seg = int(_m.group(1))
                    continue
                if line.startswith('#') or line.startswith('wavelength'):
                    continue
                parts = line.split(',')
                if len(parts) < 2:
                    continue
                try:
                    pts.append((float(parts[0]), float(parts[1])))
                    ids.append(_seg)
                except ValueError:
                    continue
        return (pts, ids) if with_segs else pts

    def _load_latest_done(self):
        """扫数据目录找最新的 `*_done.json`（overnight 场景：GUI 关着扫完）。

        返回 (csv_path, meta) 或 (None, {})。按 written_at 取最新；
        凭证里的 file 必须真实存在（可能被移走/删掉）。
        """
        best, best_key = None, ''
        for p in glob.glob(os.path.join(CSV_DIR, '*_done.json')):
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    d = json.load(f)
            except (OSError, ValueError):
                continue
            # ★ 2026-11-11：凭证有 kind 了（spectrum / timescan）。这里只认光谱 ——
            #   时间扫描的凭证没有"光谱点数 vs 波长"的可导出上下文，混进来会
            #   让「可导出」灯误亮、导出时按光谱解析它。
            if str(d.get('kind') or 'spectrum') != 'spectrum':
                continue
            fpath = d.get('file') or ''
            if not fpath or not os.path.exists(fpath):
                continue
            # ★ 2026-10-24（P1）：只认数据目录内的主文件。
            if not _is_within(fpath, CSV_DIR):
                continue
            key = str(d.get('written_at') or d.get('stamp') or '')
            if key > best_key:
                best_key, best = key, (fpath, d)
        return best or (None, {})

    def _refresh_data_avail(self):
        """启动时只查一次：有没有可导出的扫描数据（完成凭证 + 主文件都在）。

        ★ 120ms 渲染路径绝不读盘；这里只在启动时跑一次。
        ★ 只认 scan：tscan/mon 的数据在内存里，GUI 重启后无法重建导出上下文，
          所以不在这时声称"可导出"（宁可少报，不虚报）。
        """
        try:
            fpath, _meta = self._load_latest_done()
            self._data_avail['scan'] = bool(fpath and os.path.exists(fpath))
        except Exception:                      # noqa: BLE001
            self._data_avail['scan'] = False

    def _restore_scan_ctx(self):
        """_export_ctx 的 fallback：内存里没有本次扫描记录（GUI 重启过）时，
        用最近的完成凭证 + 主 CSV 重建 scan 源的 file/meta/pts。

        ★ 只补"缺的"：file 已有且存在就什么都不做（绝不覆盖当次扫描的记录）。
        ★ 任何失败都静默 False —— 调用方按"没有数据"处理即可（overnight 是
          增强项，不能因为它把正常路径搞坏）。
        """
        st = self.scan_state
        if st.file and os.path.exists(st.file):
            return True
        try:
            fpath, meta = self._load_latest_done()
            if not fpath:
                return False
            pts, _ids = self._load_scan_points(fpath, with_segs=True)
            if not pts:
                return False
            st.file = fpath
            # ★ 2026-10-23：补摘要参数（老凭证缺 step/nrec/bwth ⇒ 从文件名 +
            #   CSV 条件头补）。与 _ev_scan_done 走同一个 _meta_from_done。
            st.meta = self._meta_from_done(dict(meta), fpath)
            st.pts = pts
            st.seg_ids = _ids
            st.range = (pts[0][0], pts[-1][0])
            # ★ 2026-11-09：恢复段视图下拉（凭证里有逐段统计就用它）
            _ss = (st.meta or {}).get('seg_stats') or []
            if _ss:
                self._scan_segs = [{'start': x.get('start'),
                                    'stop': x.get('stop')} for x in _ss]
            self._scan_seg_refresh()
            self._log(u'已从完成凭证恢复最近一次扫描：%s（%d 点）'
                      % (os.path.basename(fpath), len(pts)), 'info')
            return True
        except Exception:                     # noqa: BLE001
            return False

    def _export_ctx(self, src='scan'):
        """导出上下文：一次取齐"该用哪份数据 / 哪个文件 / 哪个提示标签"。

        ★ 扫描页、时间扫描页、监测页共用导出代码，差别只在这张表里。
        ★ src='mon'：没有落盘文件（数据在 mon_rows 里现生成），rows 单独给出。
        ★ 2026-10-22 P2：src='scan' 且内存无记录时，先试完成凭证 fallback
          （GUI 重启后「导出全套」对 overnight 扫完的数据仍可执行）。
        """
        st = self._curve_state(src)
        if src == 'scan' and not (st.file and os.path.exists(st.file)):
            self._restore_scan_ctx()
        # ★ 2026-10-23（UI/UX S6）：三个 `lbl=...` 是随三页回执灯一起删掉的死参数
        #   （全库无人读 ctx['lbl']），一起清掉，免得后人以为还能点亮某个灯。
        if src == 'tscan':
            return dict(pts=st.pts, file=st.file,
                        meta=st.meta, src='tscan',
                        what='时间扫描数据')
        if src == 'mon':
            return dict(pts=st.pts, file=None, meta={}, src='mon',
                        rows=self.mon_rows,
                        what='监测数据')
        return dict(pts=st.pts, file=st.file,
                    meta=st.meta, src='scan',
                    what='扫描数据')

    def _need_data(self, src='scan'):
        if src == 'mon':
            # 监测没有"落盘文件"这个前提 —— 判据是"这次监测收到过读数"
            if not self.mon_rows:
                messagebox.showinfo('还没有数据',
                                    '先跑一次光路监测，曲线上有点了再导出。')
                return False
            return True
        f = self._export_ctx(src)['file']
        if not f or not os.path.exists(f):
            messagebox.showinfo('还没有数据',
                                '先完整跑一次%s，再来导出。'
                                % ('时间扫描' if src == 'tscan' else '扫描'))
            return False
        return True

    def _export_flash(self, src, text):
        """导出回执（★ 2026-10-21 P4）：只存事实 + 触发渲染。

        ★ 原来 3 处各自 configure 同一个提示标签。回执是**瞬时事实**，与扫描
          状态叠在同一个灯上：渲染表里回执优先显示，被下一次状态推进自然覆盖。
        """
        if src == 'tscan':
            self._exp_flash_tscan = text
        elif src == 'mon':
            self._exp_flash_mon = text
        else:
            self._exp_flash_scan = text
        self._render_export_region()

    def _curve_svg_name(self, src='scan'):
        """曲线图的默认文件名：**优先跟随主数据 stem**（同 stem 天然成组）。

        ★ 2026-10-22：部件后缀统一 `_曲线.svg`（sp_paths.DERIVED_SUFFIXES
          白名单成员；glob 排除靠它，禁自造）。mon 源跟后端回报的 _mon_csv；
          连它都没有（GUI 重启、后端没重发过）才退化成独立时间戳名。
        """
        ctx = self._export_ctx(src)
        if src == 'mon':
            base = os.path.basename(self._mon_csv) if self._mon_csv else ''
            if not base:
                base = 'monitor_%s' % time.strftime('%Y%m%d%H%M%S')
        else:
            base = os.path.splitext(os.path.basename(ctx['file'] or ''))[0]
            if not base:
                base = 'curve_%s' % time.strftime('%Y%m%d%H%M%S')
        return base + u'_曲线.svg'

    def do_export_svg(self, src='scan'):
        ctx = self._export_ctx(src)
        if not ctx['pts']:
            messagebox.showinfo('还没有曲线',
                                '先跑一次%s，曲线上有点了再导出。'
                                % ('时间扫描' if src == 'tscan'
                                   else ('光路监测' if src == 'mon' else '扫描')))
            return
        path = filedialog.asksaveasfilename(
            title='导出曲线图（SVG）', defaultextension='.svg',
            initialfile=self._curve_svg_name(src),
            initialdir=CSV_DIR if os.path.isdir(CSV_DIR) else BASE,
            filetypes=[('SVG 矢量图', '*.svg'), ('全部', '*.*')])
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(self._curve_plot_svg(src=src))
        except OSError as e:
            messagebox.showerror('导出失败', repr(e))
            return
        self._log('曲线图已导出：%s（矢量 SVG，可插进报告）' % path, 'ok')
        self._export_flash(src, u'已导出曲线图')

    def do_export_csv(self, src='scan'):
        ctx = self._export_ctx(src)
        if not self._need_data(src):
            return
        if src == 'mon':
            # ★ 监测没有后端 CSV 可复制 —— 用 mon_rows **现场生成**（与曲线同一
            #   份数据 ⇒ 看到的=导出的）。列名与后端 monitor_*.csv 一致，
            #   两份文件可以互相替代。后端那份逐点原始记录仍在输出目录里。
            _lines = ['elapsed_s,cps,total_counts,peak_bin_counts']
            for _el, _cps, _tot, _pb in ctx['rows']:
                _lines.append('%.1f,%d,%d,%d' % (_el, _cps, _tot, _pb))
            data = ('\n'.join(_lines) + '\n').encode('utf-8')
            # ★ rc68：派生件与主数据同 stem；CSV 副本按规范进 _excel ——
            #   以前用新戳另起 monitor_<戳>.csv，会被当成又一份主数据。
            _base = (os.path.basename(self._mon_csv) if self._mon_csv else
                     'monitor_%s' % time.strftime('%Y%m%d%H%M%S'))
            init_name = _base + '_excel.csv'
        else:
            init_name = os.path.basename(ctx['file'])
        path = filedialog.asksaveasfilename(
            title='另存数据', defaultextension='.csv',
            initialfile=init_name,
            initialdir=CSV_DIR if os.path.isdir(CSV_DIR) else BASE,
            filetypes=[('CSV', '*.csv'), ('全部', '*.*')])
        if not path:
            return
        try:
            if src != 'mon':
                _sz = os.path.getsize(ctx['file'])
                if _sz > 200 * 1024 * 1024:
                    raise OSError('文件 %.1f MB 超过 200 MB 导出上限'
                                  % (_sz / (1024.0 * 1024.0)))
                with open(ctx['file'], 'rb') as f:
                    data = f.read()
            if not data.startswith(b'\xef\xbb\xbf'):
                data = b'\xef\xbb\xbf' + data   # 补 BOM，Excel 双击不乱码
            with open(path, 'wb') as f:
                f.write(data)
        except OSError as e:
            messagebox.showerror('另存失败', repr(e))
            return
        self._log('数据已另存：%s（带 BOM，Excel 直接打开）' % path, 'ok')
        self._export_flash(src, u'已另存数据')

    def do_export_summary(self, src='scan'):
        ctx = self._export_ctx(src)
        if src == 'mon':
            if not ctx['rows']:
                messagebox.showinfo('还没有摘要', '先跑一次光路监测。')
                return
            body = self._mon_summary_text(ctx['rows'])
            # ★ rc68：摘要跟主数据同 stem（与曲线图/全套导出同一口径）
            _base = (os.path.basename(self._mon_csv) if self._mon_csv else
                     'monitor_%s' % time.strftime('%Y%m%d%H%M%S'))
            init_name = _base + '_摘要.txt'
        else:
            if not ctx['meta']:
                messagebox.showinfo('还没有摘要',
                                    '先完整跑一次%s。'
                                    % ('时间扫描' if src == 'tscan' else '扫描'))
                return
            body = (self._tscan_summary_text(ctx['meta']) if src == 'tscan'
                    else self._summary_text(ctx['meta']))
            init_name = (os.path.splitext(os.path.basename(ctx['file'] or 'scan'))[0]
                         + '_摘要.txt')
        path = filedialog.asksaveasfilename(
            title='导出摘要', defaultextension='.txt',
            initialfile=init_name,
            initialdir=CSV_DIR if os.path.isdir(CSV_DIR) else BASE,
            filetypes=[('文本', '*.txt'), ('全部', '*.*')])
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(body)
        except OSError as e:
            messagebox.showerror('导出失败', repr(e))
            return
        self._log('摘要已导出：%s（可直接贴进实验记录本）' % path, 'ok')
        self._export_flash(src, u'已导出摘要')

    # ---------- 导出全套（★ 2026-10-22，方案 6.1）----------
    _BUNDLE_WHAT = {'scan': u'扫描', 'tscan': u'时间扫描', 'mon': u'监测'}

    def do_export_bundle(self, src='scan', silent=False, target_dir=None,
                         kinds=None):
        """按勾选内容写导出件：`<stem>_曲线.svg` + `<stem>_摘要.txt` + `<stem>_excel.csv`。

        kinds=None → 三件全写（保持旧调用方语义）；否则只写集合内的件。
        target_dir=None → 落在主数据同目录；给定 → 落到该目录（同名同 stem）。

        ★ 与「另存为」的本质区别：**不弹对话框、不挑目录** —— 三件直接落在
          主数据同目录，与主 CSV 同 stem 天然聚成一套。
        ★ stem 直接取 daemon 落盘路径（ctx['file'] 去扩展名）—— GUI 不重新
          拼名，从机制上保证"GUI 导出的件与 daemon 落盘的件同名同 stem"；
          mon 源没有主文件，用后端回报的 _mon_csv 取同 stem。
        ★ 失败语义：各件各自 try；任一失败只记 issue 日志并说明哪几件成功，
          **已写出的保留**（数据无价，重点一次即可补，unique_path 不会覆盖），
          不回滚、不连环弹错误框。
        ★ silent=True 供「完成后自动导出」用：不弹消息框、不抢焦点，任何失败
          都只写日志 —— 绝不能影响或打断 _ev_scan_done 后面的状态推进。
        """
        if sp_paths is None:
            self._log('导出全套：命名模块 sp_paths 没加载上（发布包不完整？）',
                      'err')
            return
        ctx = self._export_ctx(src)
        kinds = ({'svg', 'txt', 'csv'} if kinds is None else set(kinds))
        if not kinds:
            self._log('保存：没有勾选任何内容，未写文件',
                      'info' if silent else 'warn')
            return
        # ---- ① 定位主数据 stem 与输出目录 ----
        if src == 'mon':
            if not ctx['rows']:
                self._log('导出全套：监测还没有读数，无可导出', 'warn')
                return
            if not self._mon_csv:
                self._log('导出全套：后端没回报监测文件名，无法与原始记录同 stem'
                          '（可先用「另存数据」手动导）', 'warn')
                return
            # ★ 2026-10-24（P1）：文件名来自后端事件，但目录一律钉在 CSV_DIR，
            #   只取 basename —— 事件里塞个 `..\..\Windows` 也写不出去。
            stem = os.path.join(CSV_DIR, os.path.basename(self._mon_csv))
            outdir = CSV_DIR
        else:
            f = ctx['file']
            if not f or not os.path.exists(f):
                self._log('导出全套：还没有完整跑完一次%s'
                          % self._BUNDLE_WHAT.get(src, u'扫描'), 'warn')
                return
            # ★ 2026-10-24（P1）：主文件必须落在数据目录内（凭证可能被伪造）。
            if not _is_within(f, CSV_DIR):
                self._log('导出全套：主数据不在数据目录内，已拒绝：%s' % f, 'err')
                return
            stem = os.path.splitext(f)[0]
            outdir = os.path.dirname(f)
        outdir = outdir or CSV_DIR
        if target_dir:
            outdir = target_dir
            stem = os.path.join(outdir, os.path.basename(stem))
        if not os.path.isdir(outdir):
            try:
                os.makedirs(outdir, exist_ok=True)
            except OSError as e:
                self._log('导出全套：建输出目录失败 %r' % (e,), 'err')
                return
        # ---- ② 三件各自独立写（unique_path 防撞，绝不覆盖已有数据）----
        ok, bad, skipped = self._bundle_write3(stem, src, ctx, kinds)
        # ---- ③ 回执（silent 时只写日志，不抢焦点）----
        if bad:
            self._log('保存：%d 件成功（%s）；%s 失败 —— 已写出的保留，'
                      '重点一次保存即可补（不会覆盖已有件）'
                      % (len(ok), '、'.join(ok) or u'无',
                         '；'.join('%s: %s' % b for b in bad)), 'issue')
            if not silent:
                self._export_flash(src, u'导出不全（见日志）')
            return
        # ★ rc67：内容没变的那几件不算"又存了一遍" —— 明确说出来，
        #   免得人以为目录里应该多出几件。
        _skip_txt = (u'；%d 件已存在且内容相同，未重复保存（%s）'
                     % (len(skipped), '、'.join(skipped))) if skipped else ''
        _dest = (u'已导出到 %s' % outdir) if target_dir else u'与主数据同目录同 stem'
        self._log('保存：%d 件新写（%s）%s（%s）'
                  % (len(ok), '、'.join(ok) or u'无', _skip_txt, _dest),
                  'ok' if ok else 'info')
        if not silent:
            if ok:
                _msg = ((u'已导出到指定目录（%d 件）' if target_dir
                         else u'已保存到默认目录（%d 件）') % len(ok))
            else:
                _msg = u'所选件都已在，无新增'
            self._export_flash(src, _msg)

    #: 派生件里的"生成时间"行 —— 比内容时要把它归一化掉（见 _derived_same）
    _GEN_TIME_RE = re.compile(u'生成时间：[^\\r\\n]*')

    @classmethod
    def _derived_same(cls, old, new):
        """两段派生件正文是否**同一份数据**（忽略"生成时间"那一行）。

        ★ rc67（fun：一套数据不要重复保存）：「生成时间」记的是导出时刻、
          不是数据本身 —— 不归一化的话，同一份数据每点一次导出都判成
          "内容不同"，于是被反复存成 _2/_3。
        ★ 换行也要归一：文本模式写盘在 Windows 上会把 \\n 变成 \\r\\n，
          读回来的字节与内存里的正文天然差这一层。
        """
        def _n(s):
            return cls._GEN_TIME_RE.sub(u'生成时间：*',
                                        s.replace(u'\r\n', u'\n'))
        return _n(old) == _n(new)

    def _write_derived(self, target, data):
        """写派生件：内容与已有件相同就不写（同一套数据不重复保存）。

        ★ rc67（fun）：以前每次「导出全套」都走 unique_path ⇒ 自动导出过的
          一套数据再点一次，就多出 _2/_3 三件 —— 同一份数据在目录里存好几遍。
          现在先比内容：一样就跳过；不一样（重采过 / 图样式改过）才另存 _2。
          两条都不违背"绝不覆盖已有数据"。
        返回 (状态, 实际路径)，状态 ∈ 'new'（新写）/ 'skip'（已存在且相同）/
        'new2'（已存在但不同 → 另存 _2）。
        """
        _is_bin = isinstance(data, bytes)
        path = target
        if os.path.exists(target):
            try:
                with open(target, 'rb') as fh:
                    cur = fh.read()
                new = data if _is_bin else data.encode('utf-8')
                if _is_bin:
                    same = cur == new
                else:
                    same = self._derived_same(cur.decode('utf-8', 'replace'),
                                              data)
                if same:
                    return 'skip', target
            except OSError:
                pass
            path = sp_paths.unique_path(target)
        if _is_bin:
            with open(path, 'wb') as fh:
                fh.write(data)
        else:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(data)
        return ('new' if path == target else 'new2'), path

    def _bundle_write3(self, stem, src, ctx, kinds=None):
        """写导出件（曲线 SVG / 摘要 TXT / Excel 副本 CSV），只写 kinds 内的件。

        kinds=None → 三件全写（保持旧调用方语义）；否则只写集合内的件。
        从 do_export_bundle 抽出（★ 2026-10-22 P3）：批量补导出要逐套复用
        同一套写入逻辑 —— "哪件缺补哪件、已有不碰、unique_path 防撞"的
        语义必须只有一份实现。

        ★ rc67：同一套数据**不重复保存** —— 已存在且内容相同的那件直接跳过
          （见 _write_derived），不再无脑生成 _2 副本。

        ctx = _export_ctx(src) 的返回值（pts / file / meta / rows）。
        返回 (ok_names, bad_list, skipped_names)；bad_list 元素为 (件名, 错误 repr)。
        """
        kinds = ({'svg', 'txt', 'csv'} if kinds is None else set(kinds))
        ok, bad, skipped = [], [], []
        # 曲线 SVG（与屏幕上同一份几何，走 _curve_plot_svg）
        if 'svg' in kinds:
            try:
                if not ctx['pts']:
                    raise ValueError(u'曲线上没有点')
                _st, p = self._write_derived(stem + u'_曲线.svg',
                                             self._curve_plot_svg(src=src))
                (skipped if _st == 'skip' else ok).append(os.path.basename(p))
            except Exception as e:                     # noqa: BLE001
                bad.append((u'曲线图', repr(e)))
        # 摘要 TXT（与手动「导出摘要」同一套文字）
        if 'txt' in kinds:
            try:
                if src == 'mon':
                    body = self._mon_summary_text(ctx['rows'])
                elif src == 'tscan':
                    if not ctx['meta']:
                        raise ValueError(u'没有摘要元信息（没跑完）')
                    body = self._tscan_summary_text(ctx['meta'])
                else:
                    if not ctx['meta']:
                        raise ValueError(u'没有摘要元信息（没跑完）')
                    body = self._summary_text(ctx['meta'])
                _st, p = self._write_derived(stem + u'_摘要.txt', body)
                (skipped if _st == 'skip' else ok).append(os.path.basename(p))
            except Exception as e:                     # noqa: BLE001
                bad.append((u'摘要', repr(e)))
        # Excel 副本 CSV（补 BOM，双击不乱码；列名/表头与主文件一致）
        if 'csv' in kinds:
            try:
                if src == 'mon':
                    _lines = ['elapsed_s,cps,total_counts,peak_bin_counts']
                    for _el, _cps, _tot, _pb in ctx['rows']:
                        _lines.append('%.1f,%d,%d,%d' % (_el, _cps, _tot, _pb))
                    data = ('\n'.join(_lines) + '\n').encode('utf-8')
                else:
                    # ★ 2026-10-24（P1）：路径收口 + 大小上限。
                    #   以前整份 read() 进内存 —— 指向一个几 GB 的文件就能把界面拖死。
                    if not _is_within(ctx['file'], CSV_DIR):
                        raise ValueError(u'主文件不在数据目录内')
                    _sz = os.path.getsize(ctx['file'])
                    if _sz > 200 * 1024 * 1024:
                        raise ValueError(u'主文件 %.0f MB，超过 200 MB 上限'
                                         u'（拒绝整份读入内存）' % (_sz / 1048576.0))
                    with open(ctx['file'], 'rb') as fh:
                        data = fh.read()
                if not data.startswith(b'\xef\xbb\xbf'):
                    data = b'\xef\xbb\xbf' + data
                _st, p = self._write_derived(stem + u'_excel.csv', data)
                (skipped if _st == 'skip' else ok).append(os.path.basename(p))
            except Exception as e:                     # noqa: BLE001
                bad.append((u'Excel 副本', repr(e)))
        return ok, bad, skipped

    # ---------- 批量补导出（★ 2026-10-22 P3）----------
    def _csv_head_fields(self, path):
        """读主 CSV 的 `#` 条件头 → {key: value}（摘要要用的 bwth/nrec/bg 从这里补）。

        头行形如：
          `# T_BIN=0.00032768s window=0.335544s nbins=1024 bg_mode=none bg_at_start=0.0 …`
        按空格切、只留含 `=` 的 token —— 中文说明文字里没有 `=`，不会混进来。
        读不到/读失败返回 {}（调用方有降级文案，不写假数）。
        """
        out = {}
        try:
            with open(path, 'r', encoding='utf-8-sig') as f:
                for line in f:
                    if not line.startswith('#'):
                        break
                    for tok in line.lstrip('#').split():
                        if '=' in tok:
                            k, v = tok.split('=', 1)
                            out[k.strip()] = v.strip()
        except OSError:
            pass
        return out

    def _meta_from_done(self, d, path):
        """完成凭证 + 文件名解析 + CSV 条件头 → 摘要用 meta。

        优先级：凭证 > 文件名 parse_name > CSV 条件头。都缺的字段留空，
        `_summary_text` 自己有「（未记录）」降级文案 —— 宁可留空不写假数。

        ★ 2026-10-23：补 `step` / `start` / `stop`（原来只补 bwth/nrec/bg）。
          起因：这五项是摘要要显示的参数，但来源长期只有"文件名"一条 ——
          老格式文件名（`spectrum_20261022_094925_gui094910.csv`）解不出
          step/bwth，人改过名的也解不出，于是 10-22 那两份扫描的摘要恒显示
          「步长 0 nm / nrec 未记录 / BWTH 未记录」。
          CSV 条件头是**每一次采集必写**的（`# … step=0.1000 nrec=1 … BWTH=14`），
          比文件名可靠 ⇒ 兜底一律落到条件头。
          同时后端 10-23 起已把 start/stop/step/nrec/bwth 直接写进 scan_done
          与完成凭证（那是权威来源），这里的兜底只为**老数据**服务。
        """
        m = dict(d or {})
        if sp_paths is not None:
            p = sp_paths.parse_name(path)
            if p:
                for k in ('step', 'nrec', 'bwth', 'start', 'stop', 'segs'):
                    if m.get(k) in (None, '') and p.get(k) is not None:
                        m[k] = p[k]
        head = self._csv_head_fields(path)
        # (meta 键, 条件头键, 目标类型)：只补缺的，解析失败就留空（不写假数）
        for k, hk, cv in (('bwth', 'BWTH', int), ('nrec', 'nrec', int),
                          ('step', 'step', float),
                          ('start', 'start', float), ('stop', 'stop', float)):
            if m.get(k) in (None, '') and head.get(hk):
                try:
                    m[k] = cv(float(head[hk]))
                except ValueError:
                    pass
        if m.get('bg') in (None, '') and head.get('bg_at_start'):
            try:
                m['bg'] = float(head['bg_at_start'])
            except ValueError:
                pass
        return m

    def do_backfill_exports(self):
        """批量补导出（★ 2026-10-22 P3）：扫数据目录，给缺件的主数据补 B 层三件。

        · 只扫 `spectrum_*.csv` 主文件（`is_derived` 排除 _excel/_bins 等派生件；
          老格式文件名同样认 —— 补导出按内容与 stem 走，不依赖新命名）。
        · 每套缺哪件补哪件：三件齐全的**整套跳过**（已有的一律不碰，
          unique_path 只是二次保险，正常路径下不会触发）。
        · meta 组装：同 stem `_done.json`（P2 凭证）→ 文件名 parse_name →
          CSV 条件头；曲线点从主 CSV 读。GUI 重启 / 夜里扫完都能补。
        · 中途把 self.scan_state 临时指向目标套（三件写入与屏幕上走同一份
          代码路径），finally 恢复 —— 绝不让补导出改掉当前扫描的显示状态。
        """
        if sp_paths is None:
            self._log('补导出：命名模块 sp_paths 没加载上（发布包不完整？）', 'err')
            return
        targets = []
        for p in sorted(glob.glob(os.path.join(CSV_DIR, 'spectrum_*.csv'))):
            if sp_paths.is_derived(p) or not os.path.exists(p):
                continue
            stem = os.path.splitext(p)[0]
            if all(os.path.exists(stem + s) for s in
                   (u'_曲线.svg', u'_摘要.txt', u'_excel.csv')):
                continue
            targets.append(p)
        if not targets:
            self._log(u'批量补导出：没有缺件的主数据（全部齐全，或目录里还没有数据）',
                      'ok')
            self._export_flash('scan', u'无需补导出')
            return
        self._log(u'批量补导出：%d 套主数据缺件，开始补…' % len(targets), 'scan')
        _bak = self.scan_state
        n_ok = n_bad = 0
        try:
            for p in targets:
                stem = os.path.splitext(p)[0]
                pts = self._load_scan_points(p)
                if not pts:
                    self._log(u'批量补导出：%s 读不出数据点，跳过'
                              % os.path.basename(p), 'warn')
                    n_bad += 1
                    continue
                d = {}
                dj = stem + '_done.json'
                if os.path.exists(dj):
                    try:
                        with open(dj, 'r', encoding='utf-8') as f:
                            d = json.load(f)
                    except (OSError, ValueError):
                        d = {}
                st = sp_curve.CurveState()
                st.file = p
                st.pts = pts
                st.range = (pts[0][0], pts[-1][0])
                st.meta = self._meta_from_done(d, p)
                self.scan_state = st
                ctx = self._export_ctx('scan')
                ok, bad, _skip = self._bundle_write3(stem, 'scan', ctx)
                if bad:
                    n_bad += 1
                    self._log(u'批量补导出：%s 有 %d 件失败（%s）—— 已写出的保留'
                              % (os.path.basename(p), len(bad),
                                 '；'.join('%s: %s' % b for b in bad)), 'issue')
                else:
                    n_ok += 1
        finally:
            self.scan_state = _bak
        self._log(u'批量补导出完成：补齐 %d 套，失败 %d 套（与主数据同目录同 stem）'
                  % (n_ok, n_bad), 'ok' if not n_bad else 'issue')
        self._export_flash('scan', u'补导出 %d 套' % n_ok)

    def _auto_export_changed(self):
        """「完成后自动导出」勾选变化 → 持久化到 gui_prefs.json。
        ★ 可编辑控件的值**不进渲染表**（UiState 铁律，P4 边界）—— 这里只做
          "落盘"，不碰任何显示。写失败只记 warn：偏好丢了下次用默认值（开），
          不影响采集。
        """
        d = prefs_load()
        d['auto_export'] = bool(self.var_auto_export.get())
        if prefs_save(d):
            self._log('自动导出偏好已保存：%s（%s）'
                      % (u'开' if d['auto_export'] else u'关', PREFS_PATH), 'info')
        else:
            self._log(u'⚠ 自动导出偏好写入失败（%s 不可写？）—— 本次会话仍生效，'
                      u'重启后回到默认值（开）' % PREFS_PATH, 'warn')

    def _mon_summary_text(self, rows):
        """光路监测摘要（★ 2026-10-21）：口径与时间扫描摘要一致 —— 关注
        稳定性（均值 / CV / 漂移 / 斜率），不报峰位。

        rows: [(elapsed_s, cps, total_counts, peak_bin_counts), …]
        统计算法（均值/CV/首末/斜率）与后端 tscan_done **同一套公式**，
        两处数字可以直接对比。
        """
        ys = [r[1] for r in rows]
        xs = [r[0] for r in rows]
        # ★ 2026-11-05：公式收到 sp_stats（与后端 tscan_done 共用一份，ddof=1）。
        _st = sp_stats.series_stats(xs, ys, ddof=1)
        nn, mean, std, cv = _st.n, _st.mean, _st.std, _st.cv
        first, last = _st.first, _st.last
        drift, drift_pct = _st.drift_cps, _st.drift_pct
        slope = _st.slope
        # 监测条件：模式/高压从盘上读（一次性，不在 120 ms 轮询里读文件）
        try:
            _tm, _hm = (sp_optics.acq_mode() if sp_optics is not None
                        else ('B', 'remote'))
        except Exception:                           # noqa: BLE001
            _tm, _hm = 'B', 'remote'
        if _hm == 'local':
            try:
                _hvm = sp_optics.get_hv_manual() if sp_optics is not None else None
            except Exception:                       # noqa: BLE001
                _hvm = None
            if _hvm is None:
                hv_txt = u'Local 手动增压，未登记实际高压（程序读不到，不可信）'
            elif not _hvm:
                hv_txt = u'Local 手动增压，登记值 0 V（未加高压）'
            else:
                hv_txt = u'Local 手动增压，登记值 %.0f V' % _hvm
        else:
            hv_txt = u'Remote 程序控压（SR430 AUX2 → PMT 高压）'
        # ★ 2026-10-23：时间轴那句按**实际触发方式**写 —— 模式 A 有物理零点，
        #   写死模式 B 会给出相反结论。
        _axis = _trig_axis_note(_tm)
        lines = [
            u'光路监测摘要',
            u'生成时间：%s' % time.strftime('%Y-%m-%d %H:%M:%S'),
            u'',
            u'— 监测条件 —',
            (u'波长    ：%.2f nm（监测期间单色仪不动）' % self._mon_wl)
            if self._mon_wl else u'波长    ：未知（后端未回报，见输出目录里的原始记录）',
            u'采集窗  ：BWTH=%d（窗 %.3f s，1024 × %.5f ms）'
            % (self.cur_bwth, self.rec_window, self.rec_window * 1000.0 / NBINS),
            u'触发    ：%s' % _trig_meta_text({'trig_mode': _tm}),
            u'高压    ：%s' % hv_txt,
            u'',
            u'— 稳定性结果 —',
            u'有效点数：%d' % nn,
            u'丢弃次数：%d（本点重试 %d 次）'
            % (getattr(self, '_mon_drops', 0), getattr(self, '_mon_retries', 0)),
            u'时间跨度：%.1f ~ %.1f s' % (xs[0], xs[-1]),
            u'均值    ：%.0f cps' % mean,
            u'标准差  ：%.0f cps（CV %.2f%%）' % (std, cv),
            u'范围    ：%.0f ~ %.0f cps' % (min(ys), max(ys)),
            u'首末    ：%.0f → %.0f cps（各取 3 点平均）' % (first, last),
            u'漂移    ：%+.0f cps（%+.2f%%）' % (drift, drift_pct),
            u'线性斜率：%+.3f cps/s' % slope,
            u'',
            u'— 口径说明 —',
            # ★ 2026-10-22：去掉 `**未扣暗本底**` 的 Markdown 星号 —— 摘要是
            #   纯文本（贴实验记录本），星号会原样显示；重点用「」标。
            u'· cps = 全部 1024 个 bin 之和 ÷ 活时间；「未扣暗本底」（原始计数率）。',
            u'· 活时间 = 1024 × T_BIN；BWTH=%d 时窗口 %.3f s。'
            % (self.cur_bwth, self.rec_window),
            *_axis,
            u'· 强度只在进光固定的前提下可跨次比较（光纤必须夹持，不能手持）。',
            u'· 本摘要由界面收到的读数现算生成，与曲线、导出的 CSV 完全一致；',
            u'  后端另有一份逐点原始记录 monitor_*.csv（在输出目录里）。',
            u'',
            u'— 数据 —',
            u'%d 点，首点 %.1f s，末点 %.1f s' % (nn, xs[0], xs[-1]),
        ]
        return '\n'.join(lines) + '\n'

    def _tscan_summary_text(self, m):
        """时间扫描摘要：关注稳定性指标（均值 / CV / 漂移 / 斜率），不是峰位。"""
        ab = '（已中止）' if m.get('aborted') else ''
        # ★ 2026-10-23：时间轴口径按**本次实际触发方式**写（模式 A / B 相反）。
        _axis = _trig_axis_note(m.get('trig_mode'))
        lines = [
            '单波长时间扫描摘要%s' % ab,
            '生成时间：%s' % time.strftime('%Y-%m-%d %H:%M:%S'),
            '',
            '— 扫描参数 —',
            '波长    ：%s nm（固定不动）' % (m.get('wl_nm') if m.get('wl_nm') else '?'),
            '有效点数：%s' % m.get('points', '?'),
            '用时    ：%s' % _fmt_dur(m.get('elapsed_s', 0) or 0),
            '暗本底  ：%.0f cps' % (m.get('bg') or 0),
            '高压    ：%s' % _hv_meta_text(m),
            '触发    ：%s' % _trig_meta_text(m),
            '',
            '— 稳定性结果 —',
            '均值    ：%.0f cps' % (m.get('mean') or 0),
            '标准差  ：%.0f cps（CV %.2f%%）' % (m.get('std') or 0, m.get('cv') or 0),
            '范围    ：%.0f ~ %.0f cps' % (m.get('min') or 0, m.get('max') or 0),
            '首末    ：%.0f → %.0f cps' % (m.get('first') or 0, m.get('last') or 0),
            '漂移    ：%+.0f cps（%+.2f%%）' % (m.get('drift_cps') or 0,
                                                m.get('drift_pct') or 0),
            '线性斜率：%+.3f cps/s' % (m.get('slope') or 0),
            '',
            '— 口径说明 —',
            '· cps = 全部 1024 个 bin 之和 ÷ 活时间；活时间 = 1024 × T_BIN。',
            '· 首末各取 3 点求平均再比较，避免单点噪声把漂移算大。',
            *_axis,
            '· 强度只在进光固定的前提下可跨次比较（光纤必须夹持，不能手持）。',
            '',
            '— 数据文件 —',
            '%s' % (m.get('file') or '（无）'),
        ]
        return '\n'.join(lines) + '\n'

    def _summary_text(self, m):
        """摘要正文：参数 + 结果 + 口径说明（数据来源要写清楚）。

        ★ 2026-10-23 三处口径修正（起因：摘要里「步长 0 nm / nrec 未记录 /
          BWTH 未记录」，以及「峰值（扣暗本底后）」在 bg_mode=none 下是假话）：
            ① 波长范围 / 步长 改从 meta 的 start / stop / step 取（本次采集的
               实际参数），不再用界面当前的 range —— 那两个输入框人会改，
               改完就与躺在盘上的这份数据不符了；
            ② 峰位带 ±半步长 的不确定度 —— 步长决定峰位能定多准，不是无限精确；
            ③ 「扣暗本底后」按 bg_mode / bg 实测值决定措辞 —— 没扣就写没扣，
               不写一个看起来更体面但假的口径（数据口径不能美化）。
        """
        nm0, nm1 = m.get('start'), m.get('stop')
        if nm0 is None or nm1 is None:
            nm0, nm1 = self.scan_state.range
        step = m.get('step') or 0
        try:
            _multi_n = int(m.get('segs') or 0)
        except (TypeError, ValueError):
            _multi_n = 0
        bwth = m.get('bwth')
        bg_mode = (m.get('bg_mode') or '').strip()
        bg = m.get('bg') or 0
        if bg_mode == 'none' or not bg:
            _pk = u'（未扣本底）'
            _bgline = u'暗本底  ：%s' % (u'未扣（bg_mode=none）'
                                        if bg_mode == 'none' else u'未记录')
        else:
            _pk = u'（扣暗本底后）'
            _bgline = u'暗本底  ：%.0f cps（bg_mode=%s）' % (bg, bg_mode or '?')
        # 采集条件：拿到什么写什么，缺项写"未记录"（不猜、不写假数）
        _hvline = _hv_meta_text(m)
        if (m.get('gr_switch') or 0) > 0:
            _grline = u'按波长自动换（分界 %.1f nm，本次切换 %s 次）' % (
                m['gr_switch'], m.get('gr_switches', 0))
        else:
            _grline = u'本次未换光栅'
        # ★ rc69：请求 nrec vs **实际**每点条数。仪器不接受 RSCN>1 时会按 1 条采，
        #   只写 nrec=8 会让人误以为信噪比真提升了；这里把事实写进摘要。
        _nr_req = m.get('nrec')
        try:
            _nr_req_i = int(_nr_req) if _nr_req else 0
        except (TypeError, ValueError):
            _nr_req_i = 0
        _nr_got = sorted(set(int(x) for x in (m.get('nrec_got') or [])
                             if str(x).strip().lstrip('-').isdigit()))
        _nr_got_txt = u'/'.join(str(x) for x in _nr_got)
        if _nr_req_i and _nr_got and _nr_got != [_nr_req_i]:
            _nrec_line = u'%d（实际每点 %s 条 —— 仪器未按请求累加）' % (
                _nr_req_i, _nr_got_txt)
        elif _nr_req_i:
            _nrec_line = str(_nr_req_i)
        else:
            _nrec_line = u'（未记录）'
        if _multi_n > 1:
            # ★ 2026-11-07：分段扫描的步长/nrec 逐段不同 —— 不写一个误导人的单值；
            #   权威值是 CSV 里的段头与 `nrec_req_by_seg`。
            _step_line = u'分段 %d 段（逐段步长/nrec 见 CSV 段头）' % _multi_n
            _nrec_line += u'（全局默认；逐段见 CSV）'
        else:
            _step_line = u'%g nm' % step if step else u'（未记录）'
        lines = [
            '波长扫描摘要',
            '生成时间：%s' % time.strftime('%Y-%m-%d %H:%M:%S'),
            '',
            '— 扫描参数 —',
            '波长范围：%g → %g nm' % (nm0, nm1),
            '步长    ：%s' % _step_line,
            '点数    ：%s' % m.get('points', '?'),
            'nrec    ：%s' % _nrec_line,
            'BWTH    ：%s' % (bwth if bwth else '（未记录）'),
            '',
            '— 采集条件 —',
            '高压    ：%s' % _hvline,
            '触发    ：%s' % _trig_meta_text(m),
            '光栅    ：%s' % _grline,
            '%s' % _bgline,
            '备注    ：%s' % (m.get('note') or '（无）'),
            '',
            '— 结果 —',
            '成功点数：%s' % m.get('points', '?'),
            '失败/跳过：%s / %s' % (m.get('fail', '?'), m.get('skip', '?')),
            '用时    ：%s' % _fmt_dur(m.get('elapsed_s', 0) or 0),
            '峰位    ：%s' % ((u'%.2f nm（分段扫描，步长逐段不同）'
                               % (m.get('peak_nm') or 0)) if _multi_n > 1 else
                              (u'%.2f ± %.2f nm（半步长）'
                               % (m.get('peak_nm') or 0, step / 2.0)
                               if step else u'%.2f nm' % (m.get('peak_nm') or 0))),
            '峰值    ：%.0f cps%s' % (m.get('peak_cps') or 0, _pk),
            '',
            '— 口径说明 —',
            u'· cps = 全部 1024 个 bin 之和 ÷ 活时间；活时间 = 1024 × T_BIN。',
        ]
        if _multi_n > 1:
            lines.append(u'· 分段扫描：段间空隙未测量，曲线/分析不得跨段连线。')
        # ★ 2026-11-09：逐段结果（窗口/点数/成功失败/段内峰位）。
        _ss = m.get('seg_stats') or []
        if _ss:
            lines.append('')
            lines.append('— 逐段结果 —')
            lines.append(u'段  窗口(nm)           点数  成功/失败  段内峰位(nm)  峰强(cps)')
            for _x in _ss:
                try:
                    _pk = ('%.2f' % _x['peak_nm']) if _x.get('peak_nm') else u'未检出'
                    _pv = ('%.0f' % _x.get('peak_cps', 0)
                           if _x.get('peak_nm') else u'—')
                    lines.append(u'%2s  %7.2f → %-7.2f  %4s  %4s/%-4s  %-12s  %s'
                                 % (_x.get('i', '?'), _x['start'], _x['stop'],
                                    _x.get('n', '?'), _x.get('ok', 0),
                                    _x.get('fail', 0), _pk, _pv))
                except (KeyError, TypeError, ValueError):
                    continue
        # ★ 2026-10-23：原文案写死「BWTH=14 时窗口 0.33554 s」—— 那只是默认档，
        #   而 BWTH 有 0~19 档且会在扫描里被自动选档改掉（本次是 14 纯属巧合）。
        #   改成按本次真实的 bwth 从 BWTH_WINDOW 查（与界面读数同一张表）。
        if bwth is not None:
            try:
                _bi = int(bwth)
                if 0 <= _bi < len(BWTH_WINDOW):
                    lines.append(u'· 本次 BWTH=%d ⇒ 单 bin %.5g s，采集窗口 %.5g s。'
                                 % (_bi, BWTH_WINDOW[_bi] / 1024.0,
                                    BWTH_WINDOW[_bi]))
            except (TypeError, ValueError):
                pass
        lines += [
            u'· 曲线与峰值均为「%s」的计数率。'
            % (u'扣暗本底后' if (bg_mode and bg_mode != 'none' and bg) else u'未扣本底'),
            *_trig_axis_note(m.get('trig_mode')),
            u'· 强度只在进光固定的前提下可跨次比较（光纤必须夹持，不能手持）。',
            u'· 单色仪无阶次滤光片：短波强线会在 λ×2、λ×3 处出现「高阶鬼峰」，'
            u'长波段的峰要先辨阶次再当谱线用。',
            '',
            '— 数据文件 —',
            '%s' % (self.scan_state.file or '（无）'),
        ]
        return '\n'.join(lines) + '\n'

    def do_open_outdir(self):
        d = CSV_DIR
        if not os.path.isdir(d):
            messagebox.showinfo('目录还不存在', '还没有扫描数据落盘：\n%s' % d)
            return
        try:
            os.startfile(d)                  # noqa: S606  （Windows 资源管理器）
        except Exception as e:               # noqa: BLE001
            messagebox.showerror('打不开目录', repr(e))

    # ---------- 顶部：全局状态 + 主读数 ----------
    def _build_topbar(self):
        """一条**常显**读数行：cps + 峰值/当前 nm + 高压。

        R2：原来状态灯单独占一行（27 px + 外边距），而工控机只有 678 px 高 ——
        合并成一行后省掉约 37 px。
        ★★ 2026-10-23（UI/UX S4）：顶栏从"4 盏状态灯 + 读数"改成**纯读数**。
          那 4 盏灯（服务 / SR430 / 单色仪 / 高压）与**阶段①灯同源**
          （都读 UiState 的 link_on / sr430_on / sham_on / hv_live），
          属同一事实两个出口 ⇒ 删。连接事实改由阶段①灯表达（文案更具体：
          含"还没连过"三态、USB 假死提示、指名哪个没连），高压值改为读数区的
          一项（它本来就是实时读数，不是"状态"）。
        ★★ 2026-10-24（T6）：再瘦身 + 新增「当前 nm」——
          · 删物理量小字行（CNTS / 单 bin 均峰 / 窗口 / 累计活时间）：那是
            "换算说明"不是读数，说明书 §5.5 与 CSV 数据头有，顶栏不复述；
          · 副行删"第 x/n 点 / 扫描中 / 采样 N 点 / 用时"：底部进度条与
            状态行早有（同一事实三处显示）；
          · 高压从第一位**挪到行尾**：它变得最慢，是背景信息；
          · 新增「当前 nm」：**仪器实际波长**（不是界面输入框的值）——
            波长扫描每点 / 时间扫描 sample.wl / 手动设波长 log / 2.5 s 轮询
            四路喂同一个 `_topbar_wl()` 收口；监测与单次读数不换波长，不喂
            （保持上次值即当前值）。
        """
        card = tk.Frame(self.root, bg=C_CARD, bd=1, relief='solid')
        card.pack(fill='x', padx=PAD_X, pady=(4, 2))
        row_cps = tk.Frame(card, bg=C_CARD)
        row_cps.pack(fill='x', padx=10, pady=4)

        # ① readout：仪器读数一律**等宽**（含这颗大数字）—— 非等宽时数字一跳，
        #   整行就在左右晃，读数反而更难读。
        self.lbl_cps = tk.Label(row_cps, text='— cps', fg=sem_fg('readout_big'),
                                bg=C_CARD, font=sem_font('readout_big'))
        self.lbl_cps.pack(side='left', padx=(4, 0))
        # ★ rc41：四组之间用 `|` 分隔（强度 → 峰值/峰位 → 当前位置 → 高压）。
        #   分隔符只做视觉分组，不承载读数；用 note 档语义样式，不新增裸色/字号。
        self._topbar_seps = []

        def _sep():
            lb = tk.Label(row_cps, text='|', fg=sem_fg('note'), bg=C_CARD,
                          font=sem_font('note'))
            self._topbar_seps.append(lb)
            return lb

        _sep().pack(side='left', padx=(10, 0), pady=(8, 0))
        # ② readout：副行两样 —— 信号质量（峰值 + 峰位）+ 位置（当前 nm）。
        #   峰值判饱和/强度；nm 判"扫到哪了、到没到目标线"。
        self.lbl_sub = tk.Label(row_cps, text=u'峰值 —', fg=C_MUTED, bg=C_CARD,
                                font=F_CAPTION)
        self.lbl_sub.pack(side='left', padx=(8, 0), pady=(8, 0))
        _sep().pack(side='left', padx=(10, 0), pady=(8, 0))
        self.lbl_wl = tk.Label(row_cps, text=u'当前 — nm', fg=C_MUTED, bg=C_CARD,
                               font=F_CAPTION)
        self.lbl_wl.pack(side='left', padx=(8, 0), pady=(8, 0))
        # ③ readout：高压挪到行尾（变化最慢）。
        #   ⚠ 高压三态判据（未开 / 工作点 / 偏离）在「连接与高压」页，这里只报数值。
        self.lbl_hv_read = tk.Label(row_cps, text=u'高压 —', fg=C_IDLE, bg=C_CARD,
                                    font=F_BODY)
        self.lbl_hv_read.pack(side='right', padx=(10, 0))
        # side='right' 先打包的在最右，后打包的贴到它左边 ⇒ 这条 | 落在高压前面。
        _sep().pack(side='right', padx=(10, 0), pady=(8, 0))

    # ---------- 标签页①：统一管理 ----------
    def _build_tab_conn(self):
        """连接 / 例行检查 / PMT 高压 —— 每类各用一个框架分开。

        ★ 2026-10-08：这是原「统一管理」页拆出来的两半之一。
          原页把三件事塞在一起：连接+高压（**改仪器状态**）与
          服务启停+配置备份（**搬数据**）—— 用途不同，分组后拆成两页：
          本页进「仪器模块」阶段，配置那半进「维护与说明」阶段。

        状态在顶部常显、进度在底部常显，所以本页只放「动作」，不放状态 —— 避免同一信息两处显示。
        """
        box = tk.Frame(self.tab_conn, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        # ① 连接 —— 本页主操作：只负责"连上"。
        # ★ 2026-10-23（UI/UX S1）：自检类动作全部收口到「测试」阶段 ——
        #   自检是"验证仪器对不对"，不是"连上"，两者混在一页正是当初分离测试阶段想拆开的东西。
        f1 = self._section(box, '连接')
        bar = self._row(f1, pady=(6, 0))
        # ★ 2026-10-09：下面这些动作都会动仪器（「连接/重连」还会重初始化设备）
        #   ⇒ 长任务跑着时置灰，免得点了只是排到后端队尾、却以为已生效。
        # ★ 2026-10-24（连接开关 P2）：原来的「连接 / 重连」按钮换成三态开关。
        #   开关的 ON/OFF 由后端 status 推导（不在本地存"意愿"），连接中/仪器忙
        #   由 _apply_busy_ui 统一置灰。
        self.var_instr_on = tk.BooleanVar(value=False)
        self.chk_instr = tk.Checkbutton(
            bar, text=u'仪器连接', variable=self.var_instr_on,
            command=self._on_instr_toggle,
            bg=C_CARD, fg=C_TEXT, activebackground=C_CARD,
            activeforeground=C_TEXT, selectcolor=C_CARD,
            disabledforeground=C_MUTED, font=F_BTN, bd=0,
            highlightthickness=0)
        self.chk_instr.pack(side='left', padx=(0, 10), pady=(2, 0))
        self.lbl_instr_state = tk.Label(bar, text=u'—', bg=C_CARD,
                                        fg=C_MUTED, font=F_CAPTION)
        self.lbl_instr_state.pack(side='left', pady=(2, 0))
        # ★ rc44：部分连接时只重连缺的那台（不动已连好的）
        self.btn_retry = self._btn(bar, u'重试缺失', self._on_retry_missing)
        self._reg_busy_btn(self.btn_retry, gate=lambda: not self._partial())
        self._reg_busy_btn(self.chk_instr,
                           gate=lambda: bool(self._stat_connecting))
        # 断开前高压提示：只在"双设备都未连接且手动断开过"时出现（渲染表决定）
        self.lbl_instr_hv_note = tk.Label(f1, text='', bg=C_BG, fg=C_BAD,
                                          font=F_CAPTION, wraplength=560,
                                          justify='left')
        self.lbl_instr_hv_note.pack(anchor='w', padx=SEC_PAD_X, pady=(2, 0))
        # ★ 2026-11-10（说明文字分层 P0）：原来这里是段底一行长句
        #   「关闭只释放连接，不改高压；断开前请确认面板高压。」
        #   —— 它讲的是"这个开关到底关了什么"（定义，永久有效），不是当前状态，
        #   所以改挂 tooltip：悬停即得，不占版面。文案唯一来源 = sp_uitext。
        self._tip(self.chk_instr, 'conn.close.help')
        # ★ rc52：连接时读回的设备指纹/部件在位（只读；不符会红/黄字点名）
        self.lbl_caps_summary = tk.Label(
            f1, text=u'设备能力：未读取（连接单色仪后自动读取）', bg=C_BG,
            fg=C_IDLE, font=sem_font('note'), justify='left', anchor='w',
            wraplength=560)
        self.lbl_caps_summary.pack(fill='x', padx=SEC_PAD_X, pady=(2, 0))
        bar2 = self._row(f1, pady=(ROW_GAP, 0))
        self.btn_once = self._btn(bar2, '单次读数', self.do_once)
        self._reg_busy_btn(self.btn_once, gate=self._need_sr430)
        self.btn_setup = self._btn(bar2, '恢复标准配置…', self.do_setup_menu)
        self._reg_busy_btn(self.btn_setup, gate=self._need_any)
        self._tip(self.btn_setup, 'conn.setup.help')

        # ② PMT 高压 —— 只放"改状态"的动作；状态在顶部常显
        f2 = self._section(box, 'PMT 高压')
        bar3 = self._row(f2, pady=(6, 0))
        # ★ 2026-10-08：登记为 Local（手动增压）时这两个按钮要**置灰** ——
        #   AUX2 在 Local 下不起作用，点了只是静默无效（防呆：不给人留假按钮）。
        # ★ 2026-10-20：同时登记进"仪器忙"置灰名单（扫描/监测/标定跑着时不许动）。
        self._hv_btns = []
        for text, cb in (('升到 −1000 V', lambda: self.do_hv(-1000)),
                         ('高压归零', lambda: self.do_hv(0))):
            _b = self._btn(bar3, text, cb)
            self._hv_btns.append(_b)
            self._reg_busy_btn(_b, gate=self._hv_gate)
        # ★ rc62：升压斜坡速率（归零始终立即，安全优先）
        self.var_hv_rate = tk.StringVar(value='100')
        _rate_lbl = tk.Label(bar3, text='升压速率 V/s', bg=C_BG, fg=C_TEXT,
                             font=F_BODY)
        _rate_lbl.pack(side='left', padx=(8, 2))
        tk.Entry(bar3, textvariable=self.var_hv_rate, width=5,
                 justify='center', font=F_BODY).pack(side='left')
        self._tip(_rate_lbl, 'hv.rate.help')
        for _b in self._hv_btns:
            self._tip(_b, 'hv.section.help')
        # ★ 2026-11-10（说明文字分层 P0）：本分区只留**一条** L2 状态行。
        #   原名 lbl_hv_warn（"警告"），但它装的是本区唯一的动态事实 ⇒ 改名
        #   lbl_hv_state（`_state` 后缀是 L2 容器的命名口径，守卫按它统计）。
        #   同时删掉 lbl_hv_mode：它说的"Local 下程序读不到高压 ⇒ 数据头 HV 不可信"
        #   与上面这条状态是**同一事实**两种说法（fun 说的"臃肿"就是这种重复）；
        #   定义部分已进 tooltip（hv.section.help），后果部分进说明页。
        self.lbl_hv_state = tk.Label(f2, text='', bg=C_BG, fg=C_BAD,
                                     font=sem_font('note'), justify='left',
                                     anchor='w', wraplength=560)
        self.lbl_hv_state.pack(anchor='w', padx=SEC_PAD_X, pady=(0, SEC_PAD_Y))
        self._sync_hv_mode(save=False)

        # ③ 暗本底测量 —— ★ 2026-10-23（UI/UX S2）：原先「波长扫描」「时间扫描」两页
        #   各摆一个「测定波长基线」，同一个动作两个入口；统一收口到本页一处。
        #   ⚠ 收口的是**"测基线"这个动作**；采集页"用哪条基线"是参数选择，留在原页不动。
        #   ★ 基线随高压/增益变，与高压同属仪器状态 ⇒ 放在高压区正下方。
        f3 = self._section(box, '暗本底测量')
        bar4 = self._row(f3, pady=(6, 0))
        self.btn_darkbase = self._btn(bar4, '测定波长基线', self.do_darkbase)
        self._reg_busy_btn(self.btn_darkbase, gate=self._need_sr430)
        self.btn_darkscan = self._btn(bar4, '测本波段基线', self.do_darkscan)
        self._reg_busy_btn(self.btn_darkscan, gate=self._need_both)
        # ★ 2026-11-10（下沉第二批）：原段底「换高压或换光源后重测。」改挂到两个按钮 ——
        #   它说的正是"什么时候该按这个键"。
        self._tip(self.btn_darkbase, 'conn.darkbase.help')
        self._tip(self.btn_darkscan, 'conn.darkbase.help')

    def _build_tab_maint(self):
        """常驻服务 + 配置备份 + 日志/版本 —— 都是维护动作，不碰仪器。"""
        box = tk.Frame(self.tab_maint, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        f_svc = self._section(box, '服务与配置')
        bar = self._row(f_svc, pady=(6, 0))
        self.btn_stop_svc = self._btn(bar, '停止服务', self.do_stop_daemon,
                                      danger=True)
        self.btn_exp_cfg = self._btn(bar, '导出配置…', self.do_export_config)
        self.btn_imp_cfg = self._btn(bar, '导入配置…', self.do_import_config)
        # ★ 2026-11-10（下沉第二批）：三条段底说明改挂到各自的键上 ——
        #   它们都是"按这个键之前/之后要知道的事"，跟着键比堆在段底更容易被读到；
        #   全文仍在说明页「维护与迁移」。
        self._tip(self.btn_stop_svc, 'maint.stop.help')
        self._tip(self.btn_exp_cfg, 'maint.export.help')
        self._tip(self.btn_imp_cfg, 'maint.import.help')

        # ---- 配置文件：把"导出/导入到底搬了什么"列清楚（白名单三个文件）----
        f_cfg = self._section(box, '配置文件（导出 / 导入只认这三个）')
        g_cfg = tk.Frame(f_cfg, bg=C_BG)
        g_cfg.pack(fill='x', padx=SEC_PAD_X, pady=(6, 0))
        for _i, (_name, _desc) in enumerate((
                ('光学条件.json', '触发 / 增压、实际高压、出口缝刻度'),
                ('暗本底基线.json', '定波长基线（30 点均值 / CV）'),
                ('暗本底扫描基线.csv', '逐波长基线（整段扫描）'))):
            tk.Label(g_cfg, text=_name, bg=C_BG, fg=sem_fg('reg'),
                     font=sem_font('readout'), anchor='w').grid(
                row=_i, column=0, sticky='w', pady=1)
            tk.Label(g_cfg, text=_desc, bg=C_BG, fg=sem_fg('note'),
                     font=sem_font('note'), anchor='w').grid(
                row=_i, column=1, sticky='w', padx=(14, 0), pady=1)
        # 导入的覆盖范围挂在「导入配置」键上（上面那三条段底说明已下沉）

        # ---- 日志与诊断：打开目录 / 看版本 / 清旧日志 ----
        f_log = self._section(box, '日志与诊断')
        bar2 = self._row(f_log, pady=(6, 0))
        self._btn(bar2, '打开日志目录',
                  lambda: self._open_dir(os.path.join(BASE, '日志'), '打开日志目录'))
        self.lbl_ver = tk.Label(bar2, text='', bg=C_BG, font=F_BODY_B,
                                justify='left')
        self.lbl_ver.pack(side='left', padx=(12, 0))
        self._refresh_ver()
        self.btn_prune = self._btn(bar2, '清 180 天前旧日志', self._prune_logs)
        self._tip(self.btn_prune, 'maint.log.help')

    # ---------- 阶段②：工作模式（接线方式登记）----------
    def _build_tab_mode(self):
        """登记这套仪器**现在是怎么接的线**：触发方式 + 增压方式。

        ★ 2026-10-08（fun）："线路连接有许多模式" —— 外部/内部触发、外部/手动增压。
          这不是分类标签，而是**决定数据能用范围的前提**：
            · 触发方式：模式 B（AUX1 内部自触发）的 t=0 由程序制造，**没有物理意义**
              ⇒ 只能看相对漂移，**不能据此下寿命结论**；模式 A 才有真实零点。
            · 增压方式：Remote 时高压经 AUX2 设定且可读回；Local（面板电位器）时
              程序既读不到也设不动 ⇒ 数据头里的 HV 只能来自人工登记（未登记就不写 HV）。
          两项程序都读不到（一个是时序内部选择、一个是机械拨杆）⇒ 只能人工登记，
          并写进每次采集的数据文件头（后端 sp_worker._meta_line 自动带上）。

        ★ 2026-11-11 S4 真机验收四条通过；2026-11-19 回写状态。
          已验证边界：正脉冲/上升沿、1 Hz、nrec≤10；负脉冲与更高频率未验，
          且 t=0 尚无真实放电同步 ⇒ 仍不可用于寿命结论。
        """
        box = tk.Frame(self.tab_mode, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        _t0, _h0 = (sp_optics.acq_mode() if sp_optics else ('B', 'remote'))
        self.var_trig = tk.StringVar(value=_t0)
        self.var_hvmode = tk.StringVar(value=_h0)
        try:
            _hz0 = sp_optics.get_trig_hz() if sp_optics is not None else 0.0
        except Exception:                        # noqa: BLE001
            _hz0 = 0.0
        self.var_trig_hz = tk.StringVar(value=('%g' % _hz0))

        # ★ 竖着省地方（2026-10-08）：说明文字**只显示当前选中那一项的**，
        #   不是每个选项下面都挂一段 —— 四个选项各写两行会让本页自然高度
        #   顶到 713 px（窗口只有 678），底部会被截掉（冒烟 2c 会报）。
        #   代价：看不到未选项的说明。可接受 —— 说明是"选了之后要不要紧"，
        #   选中即读，比摊开四段更容易看进去。

        # ---- 触发方式 ----
        f1 = self._section(box, '触发方式（决定时间轴能不能用）')
        # ★ 2026-11-11（S2）：标签不再硬编码，统一取 sp_optics.TRIG_MODES
        #   （模式名称唯一来源；此前 GUI 写「边沿触发」、模式表写「触发」，
        #    两处不一致，改文案时容易漏改一处）。
        for _i, (key, label) in enumerate(sp_optics.TRIG_MODES):
            _rb = tk.Radiobutton(f1, text=label, variable=self.var_trig, value=key,
                                 bg=C_BG, font=F_BTN, anchor='w',
                                 command=self._sync_hv_mode)
            _rb.pack(anchor='w', padx=SEC_PAD_X,
                     pady=(6 if _i == 0 else 2, SEC_PAD_Y if _i == 1 else 0))
            # L3：两种触发方式的差异与限制（定义，永久有效）→ tooltip
            self._tip(_rb, 'mode.trig.help')
        # ★ 2026-11-03：模式 A 的外部触发频率（Hz）。只用于 Tbusy 上限判断
        #   与耗时估算；模式 B 不用。0 = 未登记。
        # ★ 2026-11-10：行尾那句「Hz（模式 A 用；0 = 未登记）」属 L3 → 拆成
        #   单位 `Hz` + tooltip。控件行只留单位，不留句子（交接书 §2.1 L1）。
        r_hz = self._row(f1, pady=(ROW_GAP, 0))
        _hz_lbl = tk.Label(r_hz, text='外部触发频率', bg=C_BG, fg=C_TEXT,
                           font=F_BODY)
        _hz_lbl.pack(side='left', padx=(SEC_PAD_X, 2))
        _hz_ent = tk.Entry(r_hz, textvariable=self.var_trig_hz, width=8,
                           justify='center', font=F_BODY)
        _hz_ent.pack(side='left')
        tk.Label(r_hz, text=_ui_text('mode.hz.tail'), bg=C_BG,
                 fg=sem_fg('note'), font=sem_font('note')).pack(
            side='left', padx=(4, 6))
        self.btn_trig_hz = self._btn(r_hz, '确认频率', self._do_confirm_trig_hz)
        self._tip(_hz_ent, 'mode.hz.help')
        self._tip(_hz_lbl, 'mode.hz.help')

        # ---- 增压方式 ----
        f2 = self._section(box, '增压方式（决定高压读数可不可信）')
        for _i, (key, label) in enumerate(
                (('remote', 'Remote · 程序控压（AUX2）'),
                 ('local', 'Local · 面板电位器手动'))):
            _rb2 = tk.Radiobutton(f2, text=label, variable=self.var_hvmode,
                                  value=key, bg=C_BG, font=F_BTN, anchor='w',
                                  command=self._sync_hv_mode)
            _rb2.pack(anchor='w', padx=SEC_PAD_X,
                      pady=(6 if _i == 0 else 2, 0))
            self._tip(_rb2, 'mode.hv.help')

        # ---- Local 手动增压：面板实际高压登记（★ 2026-10-20 fun：弹框 → 界面控件）----
        #   值一直可见、改面板电位器就改这里、点「确认默认值」才落盘。
        # ★ 2026-10-23（UI/UX S5 ·M4）：这一行原来挤了五种元素（字段名 + 输入框 +
        #   单位说明 + 按钮 + 回显）⇒ 拆成"③ 参数行 / ① 动作行"两行，各归其类。
        _hv0 = ''
        try:
            _v0 = sp_optics.get_hv_manual() if sp_optics is not None else None
            _hv0 = ('%g' % _v0) if _v0 is not None else ''
        except Exception:                        # noqa: BLE001
            _hv0 = ''
        self.var_hv_manual = tk.StringVar(value=(_hv0 or '-1000'))
        try:
            self.var_hv_manual.trace_add('write',
                                         lambda *a: self._sync_hv_manual_ui())
        except Exception:                        # noqa: BLE001
            pass
        # 行1（③ 参数输入）：字段名 + Entry + 单位说明
        _, (self.ent_hv_manual,) = self._entry_row(
            f2, [('面板实际高压', self.var_hv_manual, 10,
                  'V（含符号，例 -1000）')], pady=(6, 0))
        # 行2（① 动作）：确认按钮独占一行（回显是② reg 状态，留在下面独立一行）
        _hvm_row = self._row(f2, pady=(ROW_GAP, 0))
        self.btn_hv_manual = self._btn(_hvm_row, '确认默认值',
                                       self._do_confirm_hv_manual)
        self.lbl_hv_manual = tk.Label(f2, text='', bg=C_BG,
                                      fg=sem_fg('reg'), font=sem_font('reg'),
                                      wraplength=560, justify='left')
        self.lbl_hv_manual.pack(anchor='w', padx=SEC_PAD_X, pady=(2, 0))
        # ★ 2026-11-10（说明文字分层 P0）：原段底长句「仅 Local 需要填：Remote 下
        #   高压由程序设定并读回，以实测为准（这里填了也不生效）。」
        #   是**定义**（什么时候该填、填了算不算数）⇒ tooltip；控件行不再留句子。
        self._tip(self.ent_hv_manual, 'hv.local.help')

        # ---- 当前登记 ----
        #   触发/增压都是**人选后登记的**（程序只能读回自己写进 json 的字，
        #   没法跟硬件核对）⇒ 归 reg 类，并显示「登记于 <时间>」。
        f3 = self._section(box, '当前登记')
        r_reg = self._row(f3, pady=(6, 0))
        self.lbl_mode_reg = tk.Label(r_reg, text='', bg=C_BG,
                                     fg=sem_fg('reg'), font=sem_font('reg'),
                                     wraplength=560, justify='left')
        self.lbl_mode_reg.pack(anchor='w')
        self.lbl_mode_note = tk.Label(r_reg, text='', bg=C_BG,
                                      fg=sem_fg('note'), font=sem_font('note'),
                                      wraplength=560, justify='left')
        self.lbl_mode_note.pack(anchor='w', pady=(4, 0))
        # ★ 2026-11-10：「改动即刻写入 光学条件.json…」是**机制说明**（永久有效、
        #   与当前状态无关）⇒ 挂到登记行上作 tooltip，不再占页尾一行。
        self._tip(self.lbl_mode_reg, 'mode.commit.help')
        self._sync_hv_mode(save=False)

    def _sync_wl_cal(self):
        """刷新「波长标定修正」状态行（2026-10-19，wl_cal 五点表）。

        三态：已启用（常态）/ 未启用（黄：设波长按标称原值下发）/ 读取失败（红）。

        ★ 2026-10-21（P2）：这段原来自己 configure。现在只负责"把读到的**事实**
          存进快照缓存，然后触发一次渲染" —— 口径在 sp_uistate._render_wl_cal。
          读盘只发生在这里（构建时、optics 下发后各一次），120 ms 轮询不读文件。
        """
        try:
            import wl_cal
            d = wl_cal.load()
            # 五点表缺键也按"读取失败"算 —— 与原来的 KeyError 被 except 抓成红字同行为
            _ = d['grating1'], d['grating2']
            self._wl_cal_state, self._wl_cal_err = d, ''
        except Exception as e:                       # noqa: BLE001
            self._wl_cal_state, self._wl_cal_err = None, repr(e)
        self._render_optics_region()

    def _refresh_reg_ts(self):
        """读一次盘，刷新「登记于 …」时间戳缓存。

        ★ 这个缓存被两个区共用（P1 的 lbl_mode_reg「登记于」和 P2 的
          lbl_exit_calc「上次登记」）—— 它们本来就是同一个字段
          （光学条件.json 的 updated）。
        ★ 只在**可能改盘的时刻**调：模式登记（_sync_hv_mode）、
          出口缝登记（save_exit_slit）、页构建。渲染路径绝不调（见 _ui_state 注释）。
        """
        try:
            self._mode_reg_ts = (sp_optics.load().get('updated') or ''
                                 if sp_optics is not None else '')
        except Exception:                        # noqa: BLE001
            pass

    def _do_confirm_trig_hz(self):
        """登记模式 A 的外部触发频率（Hz）。0 = 未登记；只影响上限判断/估算。"""
        if sp_optics is None:
            self._log(u'频率登记失败：sp_optics 没加载上', 'err')
            return
        try:
            ok, v, msgs = sp_optics.set_trig_hz(self.var_trig_hz.get())
        except Exception as e:                   # noqa: BLE001
            self._log(u'频率登记异常：%r' % (e,), 'err')
            return
        for m in msgs:
            self._log(m, 'info' if ok else 'issue')
        if ok:
            self.var_trig_hz.set('%g' % v)
            for _fn in ('_refresh_reg_ts', '_scan_refresh_estimate',
                        '_tscan_refresh_estimate'):
                try:
                    getattr(self, _fn)()
                except Exception:                # noqa: BLE001
                    pass
            try:
                self._sync_hv_mode(save=False)
            except Exception:                    # noqa: BLE001
                pass

    def _sync_hv_mode(self, save=True):
        """增压/触发方式改动 → 存盘 + 联动（Local 时置灰高压按钮）。

        ★ 联动的意义：Local 下点「升到 −1000 V」是**静默无效**的
          （AUX2 在 Local 模式中不起作用）—— 给人一个按不动的按钮就是假承诺。
        """
        # ★ 2026-10-20：控件还没建出来时（页构建顺序变化 / 测试注入），回退到
        #   **盘上登记值**，而不是硬编码 'B'/'remote' —— 老写法会让"盘上是 Local"
        #   与"按 Remote 逻辑处理"同时成立：Local 该置灰的高压按钮却亮着。
        try:
            _disk_t, _disk_h = sp_optics.acq_mode()
        except Exception:                        # noqa: BLE001
            _disk_t, _disk_h = 'B', 'remote'
        t = self.var_trig.get() if getattr(self, 'var_trig', None) else _disk_t
        h = self.var_hvmode.get() if getattr(self, 'var_hvmode', None) else _disk_h
        if save:
            # ★★ 2026-10-20（fun 要求）：切到 Local **必须**同时登记默认实际高压。
            #   两层填写（2026-10-20 起两层**都走界面**，不再弹框）：
            #     第一层 = 切到 Local 时，用界面文本框里的值登记为**默认值**（落盘）；
            #     第二层 = 每次采集启动时，再用文本框当前值（面板临时拧过就先改文本框）。
            #   文本框空且盘上也没有 ⇒ 不切过去，保持原模式 —— 绝不能留下
            #   "Local 但没登记高压"的半截状态（那种状态下数据头里的 HV 不可信）。
            _hv_reg = None
            if (h or '').strip().lower() == 'local':
                _okp, _v, _err = self._hv_manual_from_field()
                if not _okp:
                    # 文本框还没建好 / 被清空 ⇒ 退回盘上已登记值（例如测试注入、页面构建中）
                    try:
                        _d = sp_optics.get_hv_manual() if sp_optics else None
                    except Exception:            # noqa: BLE001
                        _d = None
                    if _d:
                        _okp, _v = True, ((-abs(float(_d))) if _d else 0.0)
                if _okp:
                    _hv_reg = _v
                    self._hv_manual_last = '%g' % _v
                else:
                    h = _disk_h if _disk_h else 'remote'
                    try:
                        self.var_hvmode.set(h)
                    except Exception:            # noqa: BLE001
                        pass
                    self._log(u'未登记实际高压（%s）→ 不切换到 Local，已保留原模式（%s）。'
                              u'请在「工作模式」页填面板实际高压后点「确认默认值」'
                              % (_err, h), 'issue')
            # ★ 2026-10-20：写入走**严格校验 + 回读核对**（原来是裸 save，
            #   写错值 / 被别的进程覆盖都无从发现）。
            try:
                _ok, t, h, _msgs = sp_optics.set_mode(t, h, hv_manual=_hv_reg)
            except Exception as e:               # noqa: BLE001
                _ok, _msgs = False, [u'模式写入失败：%r' % (e,)]
            for _m in _msgs:
                self._log(u'★ %s' % _m, 'err')
            if _ok:
                self._log(u'已登记并回读核对：触发=%s，增压=%s' % (t, h), 'ok')
            else:
                self._log(u'模式未生效 → 采集会被模式闸门拦下，请重新选择', 'err')

        # ★ 2026-10-20：置灰不再直接 configure（那样会被 _apply_busy_ui 刷回去，
        #   两个来源打架）。改成让 gate 判据决定，这里只强制重算一次。
        self._busy_ui_state = None
        self._apply_busy_ui()
        # ★ 2026-10-21：登记时间只在**模式可能变过的时刻**读一次盘并缓存。
        #   渲染每 120 ms 跑一次，绝不能在渲染里直接 sp_optics.load()（那等于每秒读 8 次文件）。
        self._refresh_reg_ts()
        # ★ 2026-10-21：增压方式变了 ⇒ 「面板实际高压」输入行、高压显示、登记行、
        #   说明行全部跟着变。口径统一由 sp_uistate.render_hv_mode_region 决定，
        #   这里只负责触发一次渲染（以前是四个地方各自 configure，口径会打架）。
        self._render_hv_region()

    def _build_tab_help(self):
        """说明页：只读、可滚；内容按现场流程分段，硬件档案由配置生成。"""
        box = tk.Frame(self.tab_help, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)
        f = self._section(box, '使用说明')
        r_dev = self._row(f, pady=(6, 0))
        self.var_help_dev = tk.BooleanVar(value=False)
        tk.Checkbutton(r_dev, text='显示工程备注（构建 / 调试细节）',
                       variable=self.var_help_dev,
                       command=self._toggle_help_dev,
                       bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                       selectcolor=C_CARD, font=F_BTN).pack(side='left')
        body = tk.Frame(f, bg=C_BG)
        body.pack(fill='both', expand=True, padx=SEC_PAD_X, pady=(6, SEC_PAD_Y))
        sb = ttk.Scrollbar(body, orient='vertical')
        self.txt_help = tk.Text(
            body, wrap='word', font=F_BODY, bg=C_CARD, bd=1, relief='solid',
            padx=10, pady=8, state='normal')
        sb.configure(command=self.txt_help.yview)
        self.txt_help.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.txt_help.pack(side='left', fill='both', expand=True)
        self.txt_help.tag_configure('h', font=F_EMPH_B, foreground=C_TEXT,
                                    spacing1=10, spacing3=4)
        self.txt_help.tag_configure('b', font=F_BODY, foreground=C_TEXT,
                                    spacing3=2, lmargin1=12, lmargin2=12)
        self.txt_help.tag_configure('dev', elide=True)
        self._help_marks = {}
        _secs = ([(t, ln, False) for t, ln in self._help_sections()]
                 + [(t, ln, True) for t, ln in DEV_SECTIONS])
        for _i, (_title, _lines, _dev) in enumerate(_secs):
            _mark = 'help_sec_%d' % _i
            self.txt_help.mark_set(_mark, 'insert')
            self.txt_help.mark_gravity(_mark, 'left')
            self._help_marks[_title] = _mark
            _ht = ('h', 'dev') if _dev else ('h',)
            _bt = ('b', 'dev') if _dev else ('b',)
            self.txt_help.insert('end', _title + '\n', *_ht)
            for _ln in _lines:
                self.txt_help.insert('end', u'· %s\n' % _ln, *_bt)
            self.txt_help.insert('end', '\n', *_bt)
        self.txt_help.configure(state='disabled')

    def _toggle_help_dev(self):
        """显示 / 隐藏工程备注（只切 Text 的 elide，不重建控件）。"""
        try:
            self.txt_help.tag_configure(
                'dev', elide=not self.var_help_dev.get())
        except Exception:                # noqa: BLE001  控件尚未建好
            pass

    def _help_sections(self):
        """静态文案 + 由 sp_optics 生成的本机硬件档案。"""
        return list(HELP_SECTIONS) + [
            (u'本机硬件档案（由配置生成）', self._help_hardware_lines())]

    def _open_help_for_current(self):
        """切到「说明」页，并滚到当前页对应的章节。"""
        _title = self._help_section_by_page.get(
            self._selected_page, u'怎么用这一页')
        for _i, _s in enumerate(STAGES):
            if _s[0] == 'maintain':
                self._switch_stage(_i)
                # ★ 2026-11-10：本阶段页序改为「维护 / 说明」，说明不再是 index 0 ——
                #   按页面名定位（写死 0 会切到维护页，见冒烟第 21 节后的定位用例）。
                _pages = [p[1] for p in _s[3]]
                self._select_page(_pages.index('tab_help')
                                  if 'tab_help' in _pages else 0)
                break
        self.root.update_idletasks()
        _mark = self._help_marks.get(_title)
        if _mark:
            self.txt_help.see(_mark)

    def _help_hardware_lines(self):
        """硬件档案不写死：换仪器只改 sp_optics，说明页跟着变。"""
        if sp_optics is None:
            return [u'（sp_optics 未载入，硬件档案不可用）']
        _b = sp_optics.GRATING_BLAZE
        return [
            u'光栅：1 = 闪耀 %g nm；2 = 闪耀 %g nm；效率分界约 %g nm'
            % (_b.get(1, 0), _b.get(2, 0), sp_optics.GRATING_CROSS_NM),
            u'滤光片轮：%d~%d 位' % (sp_optics.FILTER_MIN, sp_optics.FILTER_MAX),
            u'出口摆镜：1 = 侧出 → PMT；0 = 直通（光到不了 PMT）',
            u'出口手动狭缝：满量程 %d 小格（只登记刻度，不换算 µm）'
            % sp_optics.EXIT_SLOT_FULL_SCALE,
            u'PMT 响应上限：约 %g nm（超过只剩 1~3%% 灵敏度）'
            % sp_optics.PMT_RESP_MAX_NM,
            u'高压换算：HV = −AUX2 × %g；工作点 %.0f V'
            % (sp_optics.HV_SCALE, sp_optics.HV_WORK_V),
        ]

    def _open_dir(self, path, what):
        try:
            # ★ 2026-11-12：程序自有的目录（日志/数据）不存在时直接建出来再打开。
            #   以前只说「还不存在」就返回 —— 现场看到的是「找不到日志目录」，
            #   以为装坏了。目录本来就该由程序保证存在。
            if not os.path.isdir(path):
                os.makedirs(path, exist_ok=True)
                self._log('%s 原来不存在，已新建：%s' % (what, path), 'ok')
            os.startfile(path)                       # Windows 专用
        except Exception as e:                        # noqa: BLE001
            self._log('打不开%s（%s）：%s' % (what, e, path), 'warn')

    def _refresh_ver(self):
        ver = '未知'
        try:
            with open(os.path.join(BASE, 'VERSION'), encoding='utf-8') as f:
                ver = (f.readline() or '').strip() or '未知'
        except Exception:                             # noqa: BLE001
            pass
        if getattr(self, 'lbl_ver', None) is not None:
            try:
                self.lbl_ver.configure(text='版本 %s' % ver)
            except Exception:                         # noqa: BLE001
                pass

    def _prune_logs(self):
        if sp_log is None:
            self._log('日志模块没载入，无法清理', 'warn')
            return
        try:
            n_del, n_keep = sp_log.prune()
        except Exception as e:                        # noqa: BLE001
            self._log('清理日志失败：%s' % e, 'err')
            return
        self._log('日志清理：删除 %d 个超过 %d 天的旧日志（保留 %d 个）'
                  % (n_del, sp_log.KEEP_DAYS, n_keep),
                  'ok' if n_del else 'info')

    # ---------- 配置导出 / 导入（★ 2026-10-08 P2-15）----------
    # 为什么要它：光学条件.json、暗本底基线.json、暗本底扫描基线.csv 都是**实测产出的**
    # 本地状态 —— 重装系统、换工控机、或者只是把程序搬到另一个目录，这三份就没了，
    # 而暗本底得重新遮光测一遍（扫基线要十几分钟）。打包成一个文件就能随身带走。
    #
    # ⚠️ 只在 GUI 侧读写文件即可：GUI 与后端同机同文件系统，这三份都不是仪器状态，
    #    不需要经过 SR430/单色仪那条通路（走它会白占一次"仪器忙"的机会）。
    # 打包 / 校验 / 落盘的逻辑在 sp_config.py —— 放那儿是为了**能脱离 tkinter 自测**
    # （py32 里没有 tkinter，界面代码在 32 位环境下 import 不了）。

    def do_export_config(self):
        """把三份本地配置打包成一个 JSON（重装 / 换机前先导出）。"""
        if sp_config is None:
            messagebox.showerror('无法导出', 'sp_config.py 没加载成功（文件缺失？）')
            return
        found, bad = sp_config.collect(BASE)
        if bad:
            self._log('有文件读不出来，已跳过：%s' % ' '.join(bad), 'warn')
        if not found:
            messagebox.showinfo(
                '没有可导出的配置',
                '光学条件与两份暗本底基线都还不存在。\n\n'
                '· 光学条件：在「单色仪与光路」页登记一次\n'
                '· 暗本底基线：在「波长扫描」页点「测定波长基线」/「测本波段基线」')
            return
        path = filedialog.asksaveasfilename(
            title='导出配置（光学条件 + 暗本底基线）',
            defaultextension='.json',
            initialfile='光谱仪配置_%s.json' % time.strftime('%Y%m%d_%H%M%S'),
            initialdir=BASE,
            filetypes=[('配置包', '*.json'), ('全部', '*.*')])
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(sp_config.make_payload(found), f,
                          ensure_ascii=False, indent=1)
        except (OSError, TypeError, ValueError) as e:
            messagebox.showerror('导出失败', repr(e))
            return
        self._log('已导出 %d 个配置文件 → %s（建议和实验记录放一起）'
                  % (len(found), path), 'ok')

    def do_import_config(self):
        """从配置包恢复三份本地配置（覆盖前逐份备份为 .bak）。"""
        if sp_config is None:
            messagebox.showerror('无法导入', 'sp_config.py 没加载成功（文件缺失？）')
            return
        path = filedialog.askopenfilename(
            title='导入配置（光学条件 + 暗本底基线）', initialdir=BASE,
            filetypes=[('配置包', '*.json'), ('全部', '*.*')])
        if not path:
            return
        try:
            # ★ rc58：读之前先看大小 —— 外部 JSON 可能是几百 MB / 超深嵌套
            if os.path.getsize(path) > 8 * 1024 * 1024:
                messagebox.showerror('配置包太大', '超过 8 MB，拒绝读取')
                return
            with open(path, 'r', encoding='utf-8') as f:
                payload = json.load(f)
        except (OSError, UnicodeError, ValueError, RecursionError) as e:
            messagebox.showerror('这个文件读不成配置包', repr(e))
            return
        files, err = sp_config.parse_payload(payload)
        if err:
            # 白名单 / 结构 / 内容任一不合格 ⇒ 整个包拒绝，一个字节都不落盘
            messagebox.showerror('配置包不能用',
                                 '%s\n\n包里应该是：%s'
                                 % (err, '、'.join(sp_config.CONFIG_FILES)))
            return
        if not messagebox.askokcancel(
                '导入配置',
                '将用配置包里的 %d 个文件覆盖当前设置：\n\n  %s\n\n'
                '（导出于 %s）\n\n'
                '现有文件会先备份成同名 .bak 再覆盖。继续吗？'
                % (len(files), '\n  '.join(sorted(files)),
                   payload.get('exported', '未知时间'))):
            return
        ok, bad = sp_config.apply_files(BASE, files)
        if ok:
            self._log('已导入 %d 个配置：%s（原文件已备份为 .bak）'
                      % (len(ok), '、'.join(ok)), 'ok')
        if bad:
            self._log('有 %d 个没导入：%s' % (len(bad), ' '.join(bad)), 'issue')
        # 让扫描页的"暗本底基线测于何时 / 有没有"提示立刻跟上
        try:
            self._scan_refresh_estimate()
        except Exception:                     # noqa: BLE001
            pass

    # （原「仪器校准」页已在 R2b 并入「单色仪与光路」，实现见 _build_tab_optics）

    # ---------- 底部：进度 + 中止/终止 + 统一状态 ----------
    def _build_bottombar(self):
        # ★ rc56：底栏与内容之间加一条 1px 浅灰线 —— 白底上不靠大留白也能分层。
        #   总高度保持原来的 6 px（线 1 + 行上 2 + 底 3），不挤占页面。
        outer = tk.Frame(self.root, bg=C_BG)
        outer.pack(fill='x', padx=PAD_X, pady=(0, 3))
        tk.Frame(outer, bg=C_LINE, height=1).pack(fill='x')
        row3 = tk.Frame(outer, bg=C_BG)
        row3.pack(fill='x', pady=(2, 0))
        # ★ 2026-10-07（fun）：底部同时给「中止」和「终止」两个入口。
        #   中止 = 当前点采完即停、数据保留可续扫；终止 = 立即停、本次数据作废（文件删除）。
        #   这两个在任何长任务里都该能按，不只波长扫描页有。
        # ★ 2026-10-22（S2）：这里是**运行中控制的唯一入口**（方案第三章）——
        #   扫描页/时间扫描页的暂停/中止/终止已删除。三个按钮的态与文案由
        #   `_apply_task_controls` 按 `_acquirer()` 渲染（IDLE/预检/监测/辅助
        #   任务时全灰），复用 `_drain` 120ms 轮询，不靠事件分支手工开关。
        # ★ rc54：三键必须都登记成属性 —— 以前中止/终止是匿名创建，
        #   `_apply_task_controls` 按名字取不到 ⇒ 只有「暂停」会灰，
        #   另外两个没任务时也一直亮着（点了只写一条"没有任务"日志）。
        #   统一走 `_btn`（字号档 + 三态前景色一套），状态初值显式置灰。
        self.btn_task_pause = self._btn(
            row3, u'暂停', lambda: self._task_control('pause'),
            font=F_BTN_PRIMARY, width='fit')
        self.btn_task_cancel = self._btn(
            row3, u'中止（保留数据）', lambda: self._task_control('cancel'),
            font=F_BTN_PRIMARY, width='fit')
        # ★ rc56：终止是破坏性动作 ⇒ danger 色（浅红底 + 深红字）；
        #   空闲/不可用时在 _apply_task_controls 里退回普通按钮，避免"灰按钮还红底"。
        self.btn_task_terminate = self._btn(
            row3, u'终止（作废）', lambda: self._task_control('terminate'),
            font=F_BTN_PRIMARY, width='fit', danger=True)
        self.btn_task_terminate.pack_configure(padx=(0, 10))
        for _b in (self.btn_task_pause, self.btn_task_cancel,
                   self.btn_task_terminate):
            _b.config(state='disabled')
        # ★ rc56：自绘进度条（原生 ttk 在 Windows 上画绿色，改不动、与数据蓝冲突）。
        #   槽 = C_LINE，填充 = C_DATA；空闲时槽退回底色，不摆空条。
        self.pbar = tk.Canvas(row3, width=PBAR_W, height=PBAR_H, bg=C_BG,
                              highlightthickness=0, bd=0)
        self.pbar.pack(side='left', padx=(8, 10))
        self.pbar_fill = self.pbar.create_rectangle(
            0, 0, 0, PBAR_H, fill=C_DATA, width=0)
        self.pbar.bind('<Configure>',
                       lambda _e: self._prog_bar_set(self._bar_val,
                                                     self._bar_max))

        # ★ 统一状态行：波长扫描与时间扫描各有一条状态（var_scan_state /
        #   var_tscan_state），但它们画在各自页里，**切页就看不到另一边的状态**
        #   （fun 2026-10-07 指出）。这里加一条常驻的，按当前页签显示对应那条。
        #   ⚠️ 必须**并进row3**，不能另起一行 —— 界面自然高度已到 703 px，
        #   1366×768 窗口可用 678 px，另起一行会被截掉（冒烟测试 2c 会报）。
        # ★ rc54：**先 pack 右侧状态行**，让状态行优先占到宽度；
        #   进度文本最后 pack 并 expand，空间不够时被裁的是进度文本，
        #   不是"状态行整条消失"（1280 宽下原顺序会把状态挤出屏幕）。
        # ★ rc55：不再单列"波长扫描 / 时间扫描"模式名 —— 状态行本身已含
        #   "扫描中 / 时间扫描中"，页签也写着；再列一次是同一事实两处，
        #   而且 1280 宽下它正好占掉"剩余时间"最后一个数字的位置。
        #   var_bottom_mode 仍由渲染表写（页签归约/测试用），只是不再上屏。
        self.var_bottom_mode = tk.StringVar(value='波长扫描')
        # ⑥ note：常驻状态行，内容与各页状态行同源（_sync_bottom_state 只改文字）
        self.lbl_bottom_state = tk.Label(row3, text='', bg=C_BG, fg=sem_fg('note'),
                                         font=sem_font('note'))
        self.lbl_bottom_state.pack(side='right', padx=(6, 0))
        # ★ rc55：数字每秒刷新 ⇒ 等宽字体，避免「1:09 → 1:10」整行左右抖
        self.lbl_prog = tk.Label(row3, text='', bg=C_BG, fg=C_READOUT,
                                 font=F_READOUT, anchor='w')
        self.lbl_prog.pack(side='left', fill='x', expand=True)
        # 两个任务状态行任一变化，都同步到底部
        self.var_scan_state.trace_add('write', lambda *a: self._sync_bottom_state())
        self.var_tscan_state.trace_add('write', lambda *a: self._sync_bottom_state())

    def _sync_bottom_state(self):
        """按当前选中的页签，把对应模式的状态同步到底部状态行。

        ★ 2026-10-07（fun 指出"两种模式互换时底部状态没同步"）：
          波长扫描与时间扫描各有自己的状态行，画在各自页里。
          切到另一页时底部如果还留着上一页的字，就会误导——
          以为自己在看时间扫描，实际那行写的是波长扫描刚跑完的结果。
        ★ 2026-10-21（P3）：改为"触发一次渲染" —— 页签归约与兜底默认值
          的口径统一在 sp_uistate._render_bottom_state。trace（两条 state
          变量）与 <<NotebookTabChanged>> 的调用点都保持不变，轮询另有一路兜底。
        """
        self._render_status_region()

    # ---------- 运行中控制按钮的态与文案（★ 2026-10-22 S2，方案 3.2 迁移表）----------
    def _task_controls_spec(self):
        """底部三按钮渲染表 → {控件名: (文案, 可用)}。

        按 `_acquirer()` 一张表定生死：
          idle / pre / mon / aux ⇒ 三键全灰（没有"进程型"任务可停；
            预检 5 次约 6 s 自己结束、监测停止在监测页、辅助任务等 done）
          scan / tscan           ⇒ 三键全可用；「暂停」文案跟任务的 paused 态
             （暂停期间也允许中止/终止 —— 中止优先级高于继续，见 do_scan_pause）
        """
        who = self._acquirer()
        # ★ 2026-11-11（P1）：逐波长暗本底扫描（aux 里唯一"长任务"）也要能停。
        #   后端 do_darkscan 本来就判 aborted/terminated，界面却把三键全灰 ⇒
        #   101 点、几十分钟的基线测到一半想停只能干等。
        #   只开放中止/终止：暂停需要底部按钮"暂停↔继续"两态，而 darkscan 的
        #   暂停走的是扫描那套事件，混进来会让两个任务的按钮文案互相踩。
        _dark = (who == 'aux' and self.aux_task == '暗本底扫描基线')
        if who not in ('scan', 'tscan'):
            return {'btn_task_pause': (u'暂停', False),
                    'btn_task_cancel': (u'中止（保留数据）', _dark),
                    'btn_task_terminate': (u'终止（作废）', _dark)}
        paused = self.scan_paused if who == 'scan' else self.tscan_paused
        return {'btn_task_pause': (u'继续' if paused else u'暂停', True),
                'btn_task_cancel': (u'中止（保留数据）', True),
                'btn_task_terminate': (u'终止（作废）', True)}

    def _apply_task_controls(self):
        """把渲染表应用到三个按钮（差异缓存，只在翻转时动手）。

        ★ 与 `_apply_busy_ui` 同机制：挂在 `_drain` 的 120 ms 轮询上 ——
          不靠每个"任务开始/结束"分支手工开关按钮（那种写法一定会漏，
          本文件已吃过好几次亏）。IDLE 时三键全灰也顺带修掉了老问题：
          底部中止/终止原来**永远亮着**（没登记忙置灰），没任务点它
          后端只静默 abort_seq++，界面零反馈。
        """
        spec = self._task_controls_spec()
        sig = tuple(sorted((k, v[0], v[1]) for k, v in spec.items()))
        if sig == self._task_ctrl_state:
            return
        self._task_ctrl_state = sig
        for name, (txt, enabled) in spec.items():
            btn = getattr(self, name, None)
            if btn is None:
                continue
            try:
                kw = {'text': txt, 'state': 'normal' if enabled else 'disabled'}
                # ★ rc56：终止的危险红底只在**可执行**时出现；灰键退回普通底
                if name == 'btn_task_terminate':
                    kw['bg'] = C_DANGER_BG if enabled else C_CARD
                btn.config(**kw)
            except Exception:                # noqa: BLE001  控件已销毁等
                pass


    # ---------- 标签页③：单色仪与光路（原「单色仪配置」+「仪器校准」合并） ----------
    def _build_tab_optics(self):
        """三个框架：① 光学参数（要写进仪器的值）② 出口狭缝（手动登记）
        ③ 光路与校准（波长标定 / 恢复标准值 / 汞灯特征峰快检）。

        ★ 2026-10-23 P2：光路监测已拆到「采集任务 → 光路监测」独立页 ——
          它是采集任务，不是仪器配置；留在本页会与本页的配置项互相挤高度。
        """
        box = tk.Frame(self.tab_opt, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        opt = self._section(box, '单色仪光学参数')

        self.var_wl = tk.StringVar(value='500')
        self.var_slit = tk.StringVar(value='10')
        self.var_gr = tk.StringVar(value='1')
        self.var_fl = tk.StringVar(value='1')
        r_par = self._row(opt, pady=(6, 0))
        for label, var, wdt in (('波长 nm', self.var_wl, 8), ('入缝 µm', self.var_slit, 8)):
            tk.Label(r_par, text=label, bg=C_BG, font=F_BODY).pack(
                side='left', padx=(8, 2))
            tk.Entry(r_par, textvariable=var, width=wdt, font=F_BODY,
                     justify='center').pack(side='left')
        # ★ 光栅改成下拉（2026-09-27）：转塔只装了 2 片，下拉比填空更不容易填错；
        #   扫描页不再重复一套光栅选择 —— 光栅的物理归属就是这台单色仪的转塔。
        tk.Label(r_par, text='光栅', bg=C_BG, font=F_BODY).pack(side='left', padx=(8, 2))
        self.cbo_gr = ttk.Combobox(r_par, textvariable=self.var_gr, width=3,
                                   state='readonly', values=('1', '2'),
                                   font=F_BODY)
        self.cbo_gr.pack(side='left')
        self.cbo_gr.bind('<<ComboboxSelected>>', lambda _e: self._scan_refresh_estimate())
        tk.Label(r_par, text='滤光片位', bg=C_BG, font=F_BODY).pack(side='left', padx=(8, 2))
        # ★ 2026-10-14（fun）：滤光片轮由**自由填写**改为**只读下拉** —— 转塔只有 6 个
        #   物理位，手填 0 / 7 / 99 时后端 SDK 只返回一个错误码（还被丢掉），
        #   日志照样打"滤光片 → 99 位" ⇒ 界面像成功、仪器没动、数据头记下假位号。
        #   下拉只给合法位号（1~6，与后端 sp_optics 同源），从入口消除无效值；
        #   与光栅下拉同一模式（state='readonly'，防止手打）。
        self.cbo_fl = ttk.Combobox(r_par, textvariable=self.var_fl, width=5,
                                   state='readonly', values=FILTER_POSITIONS,
                                   font=F_BODY)
        self.cbo_fl.pack(side='left')
        self.cbo_fl.bind('<<ComboboxSelected>>', lambda _e: self._scan_refresh_estimate())
        # ⑥ note：轮子一共几位（为什么最多填到 6）；各位实际装什么镜片现场未拆查
        tk.Label(r_par, text='（轮共 6 位）', bg=C_BG, fg=sem_fg('note'),
                 font=sem_font('note')).pack(side='left', padx=(4, 0))
        # ★ 2026-11-02：出口摆镜（SDK 索引 2）—— 此前只能靠「应用标准配置」
        #   或停 daemon 跑 flipper_home.py 改，界面没有入口。掉电 / USB 重插后
        #   摆镜会回落到 0（直通），光到不了 PMT；扫描前置检查会硬拦，现场却
        #   无法就地恢复。现在与其它光学件同一入口（只读下拉 + 应用光学参数）。
        #   单独一行：第一行已有四个控件，再挤会把「轮共 6 位」顶出 636 px。
        r_flip = self._row(opt, pady=(3, 0))
        tk.Label(r_flip, text='出口摆镜', bg=C_BG, fg=C_TEXT, font=F_BODY).pack(
            side='left', padx=(8, 2))
        self.var_flip = tk.StringVar(value='1')
        self.cbo_flip = ttk.Combobox(r_flip, textvariable=self.var_flip, width=4,
                                     state='readonly', values=FLIPPER_POSITIONS,
                                     font=F_BODY)
        self.cbo_flip.pack(side='left')
        tk.Label(r_flip, text=_ui_text('optics.flip.tail'),
                 bg=C_BG, fg=sem_fg('note'), font=sem_font('note')).pack(
            side='left', padx=(4, 0))
        self._tip(self.cbo_flip, 'optics.flip.help')
        r_btn = self._row(opt, pady=(4, 0))
        self.btn_optics = self._btn(r_btn, '应用光学参数', self.do_optics,
                                    primary=True)
        self._reg_busy_btn(self.btn_optics, gate=self._need_mono)
        self._btn(r_btn, '填入常用值（不写仪器）', self.reset_optics)
        # ★ 2026-11-10（下沉第二批）：原段底「切光栅约 1 分钟。」挂到「应用光学参数」——
        #   换片耗时是按下这个键的后果（56~62 s，等待上限 ≥120 s）。
        self._tip(self.btn_optics, 'optics.grating.help')
        # ★ 2026-10-19：波长标定修正状态行（wl_cal 五点表）—— 是否启用、配置版本、
        #   两段 Δ 概要。三态行（已启用/未启用/读取失败），颜色按语义、不走 sem()。
        self.lbl_wl_cal = tk.Label(opt, text='', bg=C_BG, fg=C_TEXT,
                                   font=F_CAPTION, wraplength=560, justify='left')
        self.lbl_wl_cal.pack(anchor='w', padx=SEC_PAD_X, pady=(2, SEC_PAD_Y))
        self._sync_wl_cal()

        # 出口手动狭缝：程序读不到（无电机/无编码器），只能人工读刻度后登记
        opt2 = self._section(box, '出口狭缝（手动 · 程序读不到）')
        r_exit = self._row(opt2, pady=(6, 0))
        tk.Label(r_exit, text='螺旋刻度', bg=C_BG, font=F_BODY).pack(
            side='left', padx=(0, 4))
        self.var_exit = tk.StringVar(value='')
        self.ent_exit = tk.Entry(r_exit, textvariable=self.var_exit, width=10,
                                 justify='center')
        self.ent_exit.pack(side='left')
        self._btn(r_exit, '登记本次', self.save_exit_slit)
        # ② reg：出口手动狭缝是**人手读刻度登记的**，可能过时 ⇒ 归"登记"类（深色 + 登记时间），
        #   与下面"程序读不到…"的说明（note，灰小字）明确分开
        self.lbl_exit_calc = tk.Label(r_exit, text='', bg=C_BG,
                                      fg=sem_fg('reg'), font=sem_font('reg'))
        self.lbl_exit_calc.pack(side='left')
        # ★ 说明只留必要的操作信息：不讲换算历史，只讲"必须每次登记"这件事（⑥ note）
        # ★ 2026-11-10（下沉第二批）：这句改挂到登记框上（"程序读不到"是这一格的定义）。
        self._tip(self.ent_exit, 'optics.exitslit.help')
        if sp_optics is not None:
            try:
                self.var_exit.set(sp_optics.exit_slit_text())
            except Exception:
                pass
        self.var_exit.trace_add('write', lambda *a: self.update_exit_calc())
        # ★ 2026-10-21（P2）：登记时间戳缓存此刻可能还是空的（若本页构建早于
        #   「工作模式」页的 _sync_hv_mode），先读一次盘 ——
        #   否则 lbl_exit_calc 的"上次登记 …"在头 100 ms 内显示不出来。
        self._refresh_reg_ts()
        self.update_exit_calc()

        # ---- 校准（与「测试」阶段的系统测试分开：一个是改配置，一个是验光路）----
        cal = self._section(box, '校准')
        r_cal = self._row(cal, pady=(6, 0))
        self.btn_wlcal = self._btn(r_cal, '波长标定（Hg 253.65）',
                                   self.do_wlcal)
        self._reg_busy_btn(self.btn_wlcal, gate=self._need_both)
        # ★ 2026-10-23（UI/UX S3）：「恢复单色仪标准值」已从本页移除 ——
        #   三处标准配置入口（全套 / 只单色仪 / 只 SR430）收口到「连接与高压」页一个按钮。
        # ★ 2026-11-10（下沉第二批）：「波长标定会独占仪器」挂到按钮上。
        self._tip(self.btn_wlcal, 'optics.wlcal.help')
        # ★ 2026-10-24（测试分层 T3）：光路快检（= 系统测试）已收口到「测试」阶段 ——
        #   它是"真扫一遍验整条光路"，属**系统层测试**，不是仪器配置；
        #   档位选择 / 每档扫哪几条线 / 执行按钮 整体搬过去了。

    # ---------- 阶段③ · 光路监测（★ 2026-10-23 P2 从「单色仪与光路」拆出）----------
    def _build_tab_mon(self):
        """光路监测：连续采样 + 专用曲线 + 监测导出。

        ★ 为什么独立一页：监测是"设定单色仪后连续读值"的**采集任务**，
          不是仪器配置；留在「单色仪与光路」里既挤（本页自然高 1050 px）
          又让"看曲线"与"调光路"混在一起。
        ★ 曲线用**专用画布**（src='mon'），不与时间扫描共用 —— 监测连续不断，
          共用会出现"切页就看到另一边在画"。
        """
        box = tk.Frame(self.tab_mon, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        # ★ rc46：与另两页同构 —— 分区名统一为「启动与状态」，动作 + 状态行，
        #   导出入口不再在本页重复提示（顶部「导出数据」阶段已经是唯一入口）。
        f_run = self._section(box, '启动与状态')
        r_mon = self._row(f_run, pady=(6, 0))
        self.btn_mon = self._btn(r_mon, '▶ 光路监测', self.toggle_monitor,
                                 primary=True)
        # own='mon'：监测自己跑着时要保持可点（否则"停止监测"被自己灰掉，成死锁）
        self._reg_busy_btn(self.btn_mon, own='mon', gate=self._need_sr430)
        r_st = self._row(f_run, pady=(3, SEC_PAD_Y))
        # ★ 2026-11-10（说明文字分层）：原来这一行装了状态 + 操作指引 + 导出去向
        #   （32 字）。状态层只留"现在是什么"，其余进 tooltip。
        self.lbl_mon_state = tk.Label(
            r_st, text=_ui_text('mon.state.off'),
            bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
            justify='left', anchor='w', wraplength=560)
        self.lbl_mon_state.pack(anchor='w', fill='x')
        self._tip(self.lbl_mon_state, 'mon.help')

        self._build_curve(box, src='mon', title=' 光路监测曲线 ',
                          tip='暂无数据 —— 点「▶ 光路监测」后在此逐点绘制',
                          info0='最近点 —　峰值 —　进度 —　（曲线为原始计数率，未扣暗本底）')

    # ---------- 阶段 · 导出数据（★ 2026-10-23 P5 收拢三页导出入口）----------
    def _build_tab_export(self):
        """导出页：选数据类型 → 勾选保存内容 → 保存到默认目录 / 导出到指定目录。

        ★ 为什么要收拢：扫描 / 时间扫描 / 光路监测三页原来各有一整套导出
          按钮（各 130+ px），重复且把页面顶高（678 下曲线被挤没）。
        ★ 这里**不新增后端命令**：全部走现有 do_export_bundle / do_export_*，
          数据源仍是 _export_ctx 的三分支（scan / tscan / mon）。
        ★ 不提供"口径"单选：CSV 同时含 cps 与 cps_bg_sub，曲线用扣本底后；
          加一个切换控件只会让人以为能改文件内容 —— 说清楚事实即可。
        """
        box = tk.Frame(self.tab_export, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        # ---- 数据类型 ----
        f_type = self._section(box, '数据类型')
        self.var_export_src = tk.StringVar(value='scan')
        r_t = self._row(f_type, pady=(6, 2))
        for val, txt in (('scan', u'波长扫描'), ('tscan', u'时间扫描'),
                         ('mon', u'光路监测')):
            tk.Radiobutton(r_t, text=txt, value=val,
                           variable=self.var_export_src,
                           command=self._on_export_src,
                           bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                           selectcolor=C_CARD, font=F_BTN).pack(
                side='left', padx=(0, 14))
        # 选中类型的来源说明（渲染表写）+ 合并回执灯
        self.lbl_export_type_note = tk.Label(
            f_type, text='', bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
            justify='left', anchor='w', wraplength=560)
        self.lbl_export_type_note.pack(fill='x', padx=SEC_PAD_X, pady=(2, 2))
        self.lbl_export_hub = tk.Label(
            f_type, text=_ui_text('export.hub.empty'),
            bg=C_BG, fg=sem_fg('note'), font=sem_font('note'))
        self.lbl_export_hub.pack(anchor='w', padx=SEC_PAD_X, pady=(0, SEC_PAD_Y))
        self._tip(self.lbl_export_hub, 'export.hub.help')

        # ---- 保存内容（勾选才保存；没勾选的不写）----
        f_kind = self._section(box, '保存内容')
        r_k = self._row(f_kind, pady=(6, SEC_PAD_Y))
        self.var_exp_svg = tk.BooleanVar(value=True)
        self.var_exp_txt = tk.BooleanVar(value=True)
        self.var_exp_csv = tk.BooleanVar(value=True)
        for text, var in ((u'曲线图 (SVG)', self.var_exp_svg),
                          (u'摘要 (TXT)', self.var_exp_txt),
                          (u'数据副本 (CSV)', self.var_exp_csv)):
            tk.Checkbutton(r_k, text=text, variable=var, bg=C_BG, fg=C_TEXT,
                           activebackground=C_BG, selectcolor=C_CARD,
                           font=F_BTN).pack(side='left', padx=(0, 14))

        # ---- 保存 / 导出（两种形式）----
        f_act = self._section(box, '保存 / 导出')
        r_a = self._row(f_act, pady=(6, 3))
        self.btn_export_all = self._btn(r_a, u'保存到默认目录',
                                        self.do_export_bundle_sel,
                                        primary=True, width=20)
        self._tip(self.btn_export_all, 'export.fullset.help')
        self._btn(r_a, u'导出到指定目录…',
                  lambda: self.do_export_bundle_sel(target_dir='ask'))
        r_b = self._row(f_act, pady=(0, 2))
        self._btn(r_b, u'补导出缺件', self.do_backfill_exports)
        self._btn(r_b, u'打开输出目录', self.do_open_outdir)

        # 采集完成后自动导出：与导出动作同区，不再单开「偏好」分区。
        r_p = self._row(f_act, pady=(0, 0))
        # 可编辑控件 ⇒ 值不进渲染表（UiState 铁律）。
        self.var_auto_export = tk.BooleanVar(
            value=bool(prefs_load().get('auto_export', True)))
        tk.Checkbutton(r_p, text=u'采集完成后自动导出（曲线/摘要/Excel 三件）',
                       variable=self.var_auto_export,
                       command=self._auto_export_changed,
                       bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                       selectcolor=C_CARD, font=F_BTN).pack(side='left')
        # ★ 2026-11-10（下沉第二批）：这里原来还有一条「导出全套 = 曲线 + 摘要 + Excel，
        #   落主数据同目录。」—— 它说的就是主键做的事，已并进该键的 tooltip
        #   （export.fullset.help）；段底不再重复。
        self._render_export_region()

    def _export_src(self):
        """当前选中的导出数据类型（只认三个合法值；异常回落 scan）。"""
        try:
            v = (self.var_export_src.get() or '').strip()
        except Exception:                    # noqa: BLE001
            v = ''
        return v if v in ('scan', 'tscan', 'mon') else 'scan'

    def _on_export_src(self):
        """类型单选变化 → 刷新回执照（只做显示，不动后端/不读文件）。"""
        self._render_export_region()

    def _export_kinds(self, silent=False):
        """当前勾选的保存内容 → {'svg','txt','csv'}；空集 = 什么都没勾。

        ★ 只有**手动**保存才弹框提醒；silent（自动导出）不打断采集流程。
        """
        kinds = set()
        for var, key in ((getattr(self, 'var_exp_svg', None), 'svg'),
                         (getattr(self, 'var_exp_txt', None), 'txt'),
                         (getattr(self, 'var_exp_csv', None), 'csv')):
            try:
                if var is not None and var.get():
                    kinds.add(key)
            except Exception:                    # noqa: BLE001
                pass
        if not kinds and not silent:
            messagebox.showinfo(u'未勾选保存内容',
                                u'至少勾选一项（曲线图 / 摘要 / 数据副本）再保存。')
        return kinds

    def do_export_bundle_sel(self, target_dir=None):
        """导出页：按勾选内容保存；target_dir='ask' 时先选一个本地目录。"""
        kinds = self._export_kinds()
        if not kinds:
            return
        d = None
        if target_dir == 'ask':
            d = filedialog.askdirectory(
                title=u'选择导出目录',
                initialdir=CSV_DIR if os.path.isdir(CSV_DIR) else BASE)
            if not d:
                return
        self.do_export_bundle(self._export_src(), kinds=kinds, target_dir=d)

    # ---------- 右栏：日志 ----------
    def _build_log(self, parent):
        """分级着色 + 级别过滤 + 搜索 + 行数上限 + 导出。

        右栏只有 436 px 宽，所以工具条**必须分两行**：
          第 1 行 = 显示级别复选框；第 2 行 = 搜索 / 清空 / 导出 / 自动滚动。
        （试过挤一行：实测约需 630 px > 可用 ~420 px，必然被右边缘切掉。）
        """
        logbox = tk.LabelFrame(parent, text=' 日志 ', bg=C_BG, font=F_EMPH_B)
        logbox.pack(fill='both', expand=True)
        self.logbox = logbox

        # 工具条第 1 行：级别复选框（用该级别自己的颜色写，一眼知道勾的是哪一级）
        bar = tk.Frame(logbox, bg=C_BG)
        bar.pack(fill='x', padx=8, pady=(4, 2))
        # ⑥ note：这是"这一排控件是干什么的"的说明标签。⚠ 刻意不归 param ——
        #   它不是采集参数，不该长得像"要填/要改的数"。
        tk.Label(bar, text='显示', bg=C_BG, fg=sem_fg('note'),
                 font=sem_font('note')).pack(side='left', padx=(0, 4))
        self.log_filter = {}
        for lv, lname, lcolor, ldefault in LOG_LEVELS:
            lvar = tk.BooleanVar(value=ldefault)
            tk.Checkbutton(bar, text=lname, variable=lvar,
                           command=self._log_apply_filter,
                           bg=C_BG, fg=lcolor, font=F_BTN,
                           activebackground=C_BG, activeforeground=lcolor,
                           selectcolor=C_CARD, bd=0,
                           highlightthickness=0).pack(side='left', padx=(0, 2))
            self.log_filter[lv] = lvar

        # 工具条第 2 行：搜索 / 清空 / 导出 / 自动滚动
        bar2 = tk.Frame(logbox, bg=C_BG)
        bar2.pack(fill='x', padx=8, pady=(0, 2))
        tk.Label(bar2, text='搜索', bg=C_BG, fg=sem_fg('note'),
                 font=sem_font('note')).pack(side='left', padx=(0, 4))
        self.var_search = tk.StringVar()
        ent = tk.Entry(bar2, textvariable=self.var_search, width=12, font=F_BODY)
        ent.pack(side='left', padx=(0, 4))
        ent.bind('<KeyRelease>', lambda _e: self._log_search())
        tk.Button(bar2, text='导出', command=self._log_export, bg=C_CARD,
                  font=F_BTN).pack(side='left', padx=2)
        tk.Button(bar2, text='清空', command=self._log_clear, bg=C_CARD,
                  font=F_BTN).pack(side='left', padx=2)
        self.var_autoscroll = tk.BooleanVar(value=True)
        tk.Checkbutton(bar2, text='自动滚动', variable=self.var_autoscroll,
                       bg=C_BG, fg=C_TEXT, font=F_BTN,
                       activebackground=C_BG, selectcolor=C_CARD, bd=0,
                       highlightthickness=0).pack(side='left', padx=(8, 0))

        # 正文区
        logbody = tk.Frame(logbox, bg=C_BG)
        logbody.pack(fill='both', expand=True, padx=8, pady=(0, 6))
        # ★ 右栏只有 436 px 宽，必须 wrap='word'：原来的 wrap='none' 会把长报文
        #   横向切掉、又没有横向滚动条 ⇒ 内容直接看不见。
        self.text = tk.Text(logbody, height=12, font=F_MONO, wrap='word',
                            bd=1, relief='solid')
        sb = ttk.Scrollbar(logbody, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.text.pack(side='left', fill='both', expand=True)
        self.text.tag_config('ts', foreground=C_SUB)      # 时间戳：浅灰，与正文分开
        for _lv, _ln, _lc, _ld in LOG_LEVELS:
            self.text.tag_config(_lv, foreground=_lc)
        self.text.tag_config('hl', background=C_HL)       # 搜索命中高亮

    # ---------- worker ----------
    def _spawn_worker(self):
        """连接 32 位常驻服务；服务未运行时自动拉起它。

        服务一直握着仪器（心跳保活），所以界面打开即用、不必重新初始化单色仪。
        """
        self._connect_daemon()

    @staticmethod
    def _tcp_connect(timeout=3):
        """直连数字 IP：不用 create_connection/getaddrinfo，避免 idna 编解码依赖问题"""
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect((DAEMON_HOST, DAEMON_PORT))
        except OSError:
            try:
                s.close()
            except Exception:
                pass
            raise
        s.settimeout(None)
        # ★ 2026-10-24（P2）：只设**发送**超时（Windows 的 SO_SNDTIMEO，单位 ms）。
        #   不能用 settimeout —— 那根 socket 同时被接收线程做阻塞读，收到一半
        #   超时会误判断线。后端真卡住时 sendall 最多等 2 s 就抛错，界面不冻结。
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO,
                         (2000).to_bytes(4, 'little'))
        except OSError:
            pass
        return s

    def _connect_daemon(self):
        """连接/拉起常驻服务（重入保护：连接期间再次点按钮直接忽略）。"""
        if getattr(self, '_connecting', False):
            return
        self._connecting = True
        try:
            self._connect_daemon_inner()
        finally:
            self._connecting = False

    def _connect_daemon_inner(self):
        for attempt in (0, 1):
            try:
                self.sock = self._tcp_connect()
                break
            except OSError:
                if attempt:
                    break
                self._log('常驻服务未运行 → 正在拉起（py32/spectro_daemon.py）…')
                try:
                    env = dict(os.environ)
                    env['PYTHONIOENCODING'] = 'utf-8'
                    subprocess.Popen(
                        [PY32, '-u', os.path.join(BASE, 'py32', 'spectro_daemon.py')],
                        env=env, cwd=BASE,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                except Exception as e:
                    messagebox.showerror('启动失败', '无法启动常驻服务：%r' % e)
                    return
                t0 = time.time()
                while time.time() - t0 < 30:      # 首次启动要连仪器，给足时间
                    if self.closing:
                        return
                    # ★ 2026-10-24（P2）：等待期间泵一次 Tk 事件循环 ——
                    #   以前这里纯 sleep(0.5) 30 s，窗口白屏、看起来像卡死。
                    self.root.update()
                    time.sleep(0.1)
                    try:
                        self.sock = self._tcp_connect()
                        break
                    except OSError:
                        continue
        if self.sock is None:
            messagebox.showerror(
                '连接失败',
                '常驻服务未能启动。\n\n请手动运行：\n'
                'py32\\python.exe -u py32\\spectro_daemon.py\n\n'
                '看到"常驻服务启动"后再打开本程序。')
            return
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # ★ 2026-10-24（P3）：daemon 写了会话凭据就先发 `auth:<token>`。
        #   默认不强制（旧脚本兼容）；开了强制认证才必须。发送失败不拦连接 ——
        #   旧 daemon 不认 auth 也只是多一行"未知命令"，不影响后续命令。
        try:
            _sess_auth = sp_lock.read_session() if sp_lock else None
            if _sess_auth and _sess_auth.get('token'):
                self.sock.sendall(('auth:%s\n' % _sess_auth['token']).encode('utf-8'))
        except Exception:
            pass
        # ★ 2026-10-08：连接成功要把"失联"状态清干净，并留住接收线程句柄
        #   （_drain 靠它做兜底存活探测，见 _disconnected）。
        self._sock_lost = False
        self._send_warned = False
        self._reader_th = threading.Thread(target=self._reader, daemon=True)
        self._reader_th.start()
        self._set_link_state(True)
        self._log('已连接到常驻服务（仪器连接由「仪器连接」开关控制）')

    def _set_link_state(self, on, note=''):
        """常驻服务连接灯（★ 2026-10-08 新增）。

        ★ 2026-10-21（P4）：只存事实 + 触发渲染，不再自己 configure ——
          口径（含断开时仪器灯全部作废）在 sp_uistate.render_sr_state_region。
          `on=None` 表示"还没连过"（启动阶段），渲染表返回空表不动任何控件。
        """
        self._link_on = on
        self._link_note = note or ''
        if not on:
            # 服务断开：设备连接事实全部作废（否则按钮会按上次的状态继续可用）
            self._stat_sr430 = False
            self._stat_sham = False
            self._stat_connecting = False
            self._stat_connect_stage = None
            self._stat_sham_err = ''
            self._stat_sr430_err = None
            # rc52：服务断了 ⇒ 能力快照作废（不能拿旧快照说"部件在位"）
            self._mono_caps = None
            self._render_mono_caps()
        self._render_sr_state_region()
        # ★ 2026-10-23（UI/UX S4）：顶栏读数区随连接态一起走 —— 断开时整行退场
        #   （高压改报"服务已断开，实际值未知"），与阶段①灯同一个触发点。
        self._render_topbar_region()
        self._render_instr_switch()      # ★ P2：服务断了 → 开关显示"服务未连接"
        # ★ 2026-10-24（T6）：连上就拉起顶栏「当前 nm」轮询链（幂等）；
        #   断开时链在下一跳自检退出（_sock_lost），重连再自动拉起。
        if on:
            self._wl_poll_start()
        # 断线可能发生在接收线程里（不在 _drain 的批次内）⇒ 阶段灯要立刻作废，
        # 不能等下一次 120ms 轮询（否则仪器灯还停在"还没连过"/绿色）。
        self._render_stage_region()

    # ---------- 标签页②：SR430 配置面板 ----------
    def _build_sr430_panel(self, parent):
        """SR430 配置面板，分三个子模块：采集时序 / 触发与鉴别 / AUX 输出

        设计要点：
        · 每项都同时显示「仪器当前值」和「待写入值」，一眼看出是否一致
        · 任何编辑都会让状态灯转黄（有改动·未应用）；应用后后端会读回核对
        · AUX1（触发）与 AUX2（高压）单独成组并写明物理用途 —— 防呆核心

        R2：改为挂到「SR430 配置」标签页下（原来是直接挂在主窗口上，与别的区块抢垂直空间）。
        """
        box = tk.Frame(parent, bg=C_BG)
        box.pack(fill='both', expand=True, padx=PANE_PAD, pady=PANE_PAD)

        params = list(sp_optics.SR430_PARAMS)
        if not params:
            tk.Label(box, text='（sp_optics 未载入，参数表不可用）',
                     bg=C_BG, fg=C_BAD).pack(padx=10, pady=6)
            return
        table = dict((p[0], p) for p in params)
        aux_max = sp_optics.AUX2_MAX_V

        # 框架①：读取与状态（读回值 + 仪器状态 + 与面板对表）
        head = self._section(box, '读取与状态', pady=(0, SEC_GAP))
        r_head = self._row(head, pady=(6, 0))
        self.btn_sr_read = self._btn(r_head, '读取配置', self.do_sr430_read,
                                     primary=True)
        self._reg_busy_btn(self.btn_sr_read, gate=self._need_sr430)
        self.lbl_sr_state = tk.Label(r_head, text='● 未读取', fg=C_IDLE, bg=C_BG,
                                     font=F_BODY_B)
        self.lbl_sr_state.pack(side='left')
        # 仪器状态一行（原程序从来没读过这些字段）：
        #   SCAN? = 已累加记录条数（0 = 已清/未采）· LOCL? = 本地/远程 · ERRS? = 错误字节
        #   MCSS? = MCS 状态字节 · *STB? = 状态字；字段含义见 SR430_通信与参数实测.md
        self.var_dev = tk.StringVar(value='仪器状态：点「读取配置」刷新')
        tk.Label(r_head, textvariable=self.var_dev, bg=C_BG, fg=sem_fg('readout'),
                 font=sem_font('readout')).pack(side='left', padx=10)
        # ★ 2026-10-23（UI/UX S3）：「只恢复 SR430 标准值」按钮已从本页移除 ——
        #   三处标准配置入口收口到「连接与高压」页一个按钮 + 三选一弹窗。
        #   ⚠ 本页只有读（读取配置）与写单参数，**不写标准配置**，避免"该点哪个"的困惑。

        # 一行小字：列说明 + 「与 SR430 面板对表」的读数
        #   面板上 "Y = .. cnts" 就是光标那根柱子的计数；峰值那根按下 [PEAK] 后 Y 应等于我们的峰值
        row_hint = tk.Frame(head, bg=C_BG)
        row_hint.pack(fill='x', padx=SEC_PAD_X, pady=(2, SEC_PAD_Y))
        tk.Label(row_hint, text='仪器值 ｜ 待写入 ｜ 范围', bg=C_BG,
                 fg=sem_fg('note'), font=sem_font('note')).pack(side='left')
        self.var_panel = tk.StringVar(
            value='　｜　面板对表：Y = —　峰值 = —（采一次样后显示）')
        # ① readout：这一行是**从仪器读回来**跟面板对表的数 ⇒ 等宽 + 深色，
        #   与左边"每项：仪器值 ｜ 待写入 ｜ 范围"（说明文字）分开
        tk.Label(row_hint, textvariable=self.var_panel, bg=C_BG,
                 fg=sem_fg('readout'),
                 font=sem_font('readout')).pack(side='left')
        # ★ rc63：前面板显示/本地偏好（只读；同步按钮只写 GRID/CURS/KCLK/ALRM）
        self.lbl_display = tk.Label(head, text='面板显示：—', bg=C_BG,
                                    fg=sem_fg('note'), font=sem_font('note'),
                                    anchor='w')
        self.lbl_display.pack(fill='x', padx=SEC_PAD_X, pady=(0, SEC_PAD_Y))

        row = tk.Frame(box, bg=C_BG)
        row.pack(fill='x', padx=6)
        for gname, keys in (('采集时序', ['BWTH', 'BREC', 'RSCN', 'BCLK',
                                         'BOFF', 'ACMD', 'OUTP']),
                            ('触发与鉴别', ['TRLV', 'TRSL', 'DCLV', 'DCSL'])):
            g = tk.LabelFrame(row, text=' %s ' % gname, bg=C_BG,
                              font=F_BODY_B)
            g.pack(side='left', fill='both', expand=True, padx=3, pady=1)
            for k in keys:
                _k, cn, _typ, lo, hi, _note = table[k]
                line = tk.Frame(g, bg=C_BG)
                line.pack(fill='x', pady=1)
                tk.Label(line, text=cn, bg=C_BG, width=16, anchor='w',
                         font=F_BODY).pack(side='left', padx=(6, 2))
                # ① readout：仪器当前值 ⇒ **等宽 + 凹陷**，与右边的输入框（待写入）一眼分开。
                #   原来用 F_BODY，和输入框字号一样 ⇒ 容易把"仪器值"当成"我要写的值"。
                cur = tk.Label(line, text='—', bg=C_CARD, width=9, anchor='center',
                               relief='sunken', font=sem_font('readout'),
                               fg=sem_fg('readout'))
                cur.pack(side='left')
                var = tk.StringVar()
                # ★ rc58：OUTP/BCLK 是链路/口径固定项，界面只读 ——
                #   OUTP=0 会让 GPIB 失联、BCLK=1 会打乱 1024-bin 口径。
                _ro = k in sp_optics.SR430_READONLY
                e = tk.Entry(line, textvariable=var, width=9, justify='center',
                             font=F_BODY,
                             state='readonly' if _ro else 'normal',
                             readonlybackground=C_DISABLED)
                e.pack(side='left', padx=(6, 0))
                # ④ const：硬件规格范围（改不了）⇒ 灰小字，与"仪器值/待写入"都不同
                tk.Label(line, text='%g~%g' % (lo, hi), bg=C_BG, fg=sem_fg('const'),
                         font=sem_font('const')).pack(side='left', padx=(6, 0))
                if not _ro:
                    var.trace_add('write', lambda *a: self._sr_mark_dirty())
                # 只读项也保留 var（只用于显示回读值），do_sr430_set 会跳过
                self.sr_vars[k] = var
                self.sr_rows[k] = (cur, e)

        # ---- AUX 输出：AUX1（触发）与 AUX2（高压）必须分开标明 ----
        aux = self._section(box, 'AUX 输出：两路用途完全不同，改错会出事故',
                            pady=(2, 3), fg=C_ERR)

        r1 = tk.Frame(aux, bg=C_BG)
        r1.pack(fill='x', pady=1)
        tk.Label(r1, text='AUX1', bg=C_BG, width=6, anchor='w',
                 font=F_BODY_B).pack(side='left', padx=(6, 4))
        tk.Label(r1, text='触发同步输出 → 已接 trigger in', bg=C_BG,
                 font=F_BODY).pack(side='left')
        _e_aux1 = tk.Entry(r1, textvariable=self.var_aux1, width=10, justify='center',
                           state='readonly', readonlybackground=C_DISABLED,
                           font=F_BODY)
        _e_aux1.pack(side='left', padx=(10, 4))
        # ★ 2026-11-30：`V · 只读 · 采集时序内部使用`（10 个汉字）原是控件行常驻文字，
        #   按 §十三 它是**定义**（durable），不是"这一格填什么"⇒ 收进 sp_uitext 挂
        #   到这一格上，控件行只留单位。
        #   ⚠ 刷新分支（下方 _lb.config）原来也写了同一句字面量 —— 两处都改，
        #     否则一收到 auxstat 就被字面量盖回去（这类"同一句话两份"是本仓库老坑）。
        self._tip(_e_aux1, 'sr430.aux1.help')
        self.lbl_aux1_note = tk.Label(
            r1, text='V', bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
            anchor='w')
        self.lbl_aux1_note.pack(side='left')
        # ★ rc65：AUX 只读诊断（不写任何电平；异常时本行转红并给短因）
        self.btn_auxdiag = self._btn(
            r1, u'AUX 诊断…', self.do_aux_diag, width='fit', side='right')
        self._reg_busy_btn(self.btn_auxdiag, gate=self._need_sr430)

        tk.Frame(aux, bg=C_LINE, height=1).pack(fill='x', padx=6, pady=2)

        r2 = tk.Frame(aux, bg=C_BG)
        r2.pack(fill='x', pady=1)
        tk.Label(r2, text='AUX2', bg=C_BG, width=6, anchor='w',
                 font=F_BODY_B).pack(side='left', padx=(6, 4))
        tk.Label(r2, text='PMT 高压（×138.1）', bg=C_BG,
                 font=F_BODY).pack(side='left')
        # ① readout：AUX2 读回值 + 算出高压，都是仪器给的 ⇒ 等宽 + 凹陷
        self.lbl_aux2 = tk.Label(r2, text='—', bg=C_CARD, width=22, anchor='center',
                                 relief='sunken', font=sem_font('readout'),
                                 fg=sem_fg('readout'))
        self.lbl_aux2.pack(side='left', padx=(10, 6))
        tk.Entry(r2, textvariable=self.var_aux2, width=8, justify='center',
                 font=F_BODY).pack(side='left')
        tk.Label(r2, text='V（上限 ±%.2f）' % aux_max, bg=C_BG, fg=C_SUB,
                 font=F_BODY).pack(side='left', padx=(4, 8))
        tk.Button(r2, text='设定 AUX2', command=self.do_aux2, bg=C_DANGER_BG,
                  font=F_BTN).pack(side='left')

        # 框架④：写入（改动集中在这里提交，写后自动回读核对）
        foot = self._section(box, '写入', pady=(0, 2))
        r_foot = self._row(foot, pady=(6, 6))
        # ★ 2026-11-10：原行首一句「只写差异项，写后回读核对。」（13 字）挤在按钮行里
        #   ⇒ 改挂到提交键的 tooltip（它说的正是这个键的行为）。
        self.btn_discscan = self._btn(
            r_foot, u'鉴别器阈值扫描…', self.do_discscan, width='fit')
        self._reg_busy_btn(self.btn_discscan, gate=self._need_sr430)
        self.btn_dispsync = self._btn(
            r_foot, u'面板同步…', self.do_sr430_display, width='fit')
        self._reg_busy_btn(self.btn_dispsync, gate=self._need_sr430)
        self.btn_sr_apply = self._btn(
            r_foot, '应用修改（写后自动读回核对）', self.do_sr430_set,
            primary=True, side='right', width='fit')
        self._tip(self.btn_sr_apply, 'sr430.write.help')
        self._reg_busy_btn(self.btn_sr_apply, gate=self._need_sr430)

    def _sr_mark_dirty(self):
        """SR430 面板有改动（★ 2026-10-21 P4：只置位 + 触发渲染，文案在渲染表）。"""
        self.sr_dirty = True
        self._render_sr_state_region()

    def do_sr430_read(self):
        self.send('sr430:read')

    def do_discscan(self):
        """鉴别器阈值扫描：在小窗口里确认起止/步进，交给后端逐点改 DCLV。"""
        if self._need_sr430():
            self._log('SR430 未连接（或常驻服务断开）→ 不能做阈值扫描', 'issue')
            return
        busy, who = self._instr_busy()
        if busy:
            self._log('仪器忙（%s）→ 等它结束再做阈值扫描' % who, 'issue')
            return
        _ok_hv, _hvm = self._ask_hv_manual('本次鉴别器阈值扫描')
        if not _ok_hv:
            return
        _lo = _hi = None
        for _p in sp_optics.SR430_PARAMS:
            if _p[0] == 'DCLV':
                _lo, _hi = _p[3], _p[4]
                break
        if _lo is None:
            self._log('SR430 参数表缺少 DCLV → 无法扫描', 'issue')
            return
        win = tk.Toplevel(self.root)
        win.title('鉴别器阈值扫描')
        win.configure(bg=C_BG)
        win.transient(self.root)
        win.resizable(False, False)
        frm = tk.Frame(win, bg=C_BG)
        frm.pack(fill='both', expand=True, padx=14, pady=12)
        # ui-note-long: DCLV 扫描弹窗的操作须知 —— 执行前必须读到，不能藏
        tk.Label(frm, text='逐点改 DCLV，看计数率随阈值怎么变；结束后自动恢复原 DCLV。',
                 bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
                 justify='left').pack(anchor='w', pady=(0, 8))
        _vars = (tk.StringVar(value='-0.002'), tk.StringVar(value='-0.050'),
                 tk.StringVar(value='0.002'), tk.StringVar(value='3'))
        for _text, _var, _w in (('起始 V', _vars[0], 9),
                                ('终止 V', _vars[1], 9),
                                ('步进 V', _vars[2], 9),
                                ('每点条数', _vars[3], 5)):
            _r = tk.Frame(frm, bg=C_BG)
            _r.pack(fill='x', pady=2)
            tk.Label(_r, text=_text, bg=C_BG, fg=C_TEXT, font=F_BODY,
                     width=9, anchor='w').pack(side='left')
            tk.Entry(_r, textvariable=_var, width=_w, justify='center',
                     font=F_BODY).pack(side='left')
        tk.Label(frm, text='范围 %.3f ~ %.3f V；DCLV 分辨率 0.0002 V。\n'
                           '建议先用遮光/有光两种状态各扫一次，确认平台段。' % (_lo, _hi),
                 bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
                 justify='left').pack(anchor='w', pady=(8, 6))

        def _start():
            try:
                _s = float(_vars[0].get())
                _e = float(_vars[1].get())
                _st = abs(float(_vars[2].get()))
                _nr = int(float(_vars[3].get()))
            except (ValueError, tk.TclError):
                messagebox.showwarning('参数有误', '起止/步进/每点条数必须是数字', parent=win)
                return
            if not all(math.isfinite(x) for x in (_s, _e, _st)):
                messagebox.showwarning('参数有误', '起止/步进必须是有限数值', parent=win)
                return
            if not (_lo <= _s <= _hi and _lo <= _e <= _hi):
                messagebox.showwarning('参数有误', 'DCLV 起止必须在 %.3f~%.3f V 内'
                                       % (_lo, _hi), parent=win)
                return
            _min_step = sp_optics.SR430_STEPS.get('DCLV', 0.0002)
            if _st < _min_step:
                messagebox.showwarning('参数有误', '步进不能小于 %.4f V' % _min_step,
                                       parent=win)
                return
            _n = int(abs(_e - _s) / _st + 1e-9) + 1
            if _n < 2 or _n > 200:
                messagebox.showwarning('参数有误', '点数 %d 超出 2~200' % _n, parent=win)
                return
            if _nr < 1 or _nr > MAX_NREC_GUI:
                messagebox.showwarning('参数有误', '每点条数 1~%d' % MAX_NREC_GUI,
                                       parent=win)
                return
            # ★ 2026-11-20：改用与扫描同一个模型（A 档要按外部触发周期等）。
            _tg_d, _hz_d = self._trig_ctx()
            _per = self._point_seconds(_nr, self.cur_bwth, _tg_d, _hz_d)
            self.aux_task = u'鉴别器阈值扫描'
            self._apply_busy_ui()
            self._prog_start('discscan', _n * _per)
            self.var_scan_state.set('鉴别器阈值扫描中：DCLV %.4f→%.4f V，%d 点'
                                    % (_s, _e, _n))
            self._log('启动鉴别器阈值扫描：DCLV %g→%g / 步进 %g / 每点 %d 条'
                      % (_s, _e, _st, _nr), 'scan')
            win.destroy()
            self.send('discscan:start=%.6f,stop=%.6f,step=%.6f,nrec=%d,hv_manual=%g'
                      % (_s, _e, _st, _nr, _hvm))

        _bar = tk.Frame(frm, bg=C_BG)
        _bar.pack(fill='x', pady=(4, 0))
        self._btn(_bar, '开始扫描', _start, primary=True, side='right')
        self._btn(_bar, '取消', win.destroy, side='right')
        try:
            win.grab_set()
        except tk.TclError:
            pass

    def _ev_discscan_done(self, ev):
        """鉴别器阈值扫描结束：清忙态、恢复进度、给出摘要。"""
        self.aux_task = None
        self._prog_reset()
        self._apply_busy_ui()
        # ★ 2026-11-12（fun 定口径）：终止 = 数据作废、不保留落盘 ——
        #   后端已把文件删掉，这里不能再拿 rows 去算范围、也不能报"数据：?"。
        if ev.get('terminated'):
            _dn = ev.get('discarded_points') or len(ev.get('rows') or [])
            self.var_scan_state.set('鉴别器阈值扫描已终止：数据作废，未保留（%d 点）'
                                    % _dn)
            self._log('已终止：阈值扫描数据作废、文件已删除（%d 点未保留）；'
                      'DCLV 已尝试恢复原值' % _dn, 'issue')
            messagebox.showinfo(
                '鉴别器阈值扫描',
                '已终止：本次数据作废、未保留落盘（%d 个点已删除）。\n\n'
                'DCLV 已恢复原值。想留下已采点请用「中止」。' % _dn)
            return
        _rows = ev.get('rows') or []
        _file = ev.get('file') or '?'
        _st = ev.get('state') or ''
        if ev.get('terminated'):
            _end = '终止（结果不完整）'
        elif ev.get('aborted'):
            _end = '中止（结果不完整）'
        elif _st == 'incomplete':
            _end = '未完成（结果不完整）'
        elif _st.startswith('fail'):
            _end = '完成（%s 点读数失败）' % _st[4:]
        else:
            _end = '完成'
        if not _rows:
            self.var_scan_state.set('鉴别器阈值扫描%s：没有有效点' % _end)
            self._log('鉴别器阈值扫描%s：没有有效点；DCLV 已尝试恢复原值'
                      % _end, 'issue')
            messagebox.showwarning(
                '鉴别器阈值扫描',
                '没有采到有效点（%s）。\n\nDCLV 已恢复原值；请检查 SR430 触发/高压/进光。'
                % _end)
            return
        _cps = [r[1] for r in _rows if len(r) >= 2]
        _lo = min(_cps) if _cps else 0.0
        _hi = max(_cps) if _cps else 0.0
        self.var_scan_state.set('鉴别器阈值扫描%s：%d 点，cps %.0f~%.0f'
                                % (_end, len(_rows), _lo, _hi))
        self._log('鉴别器阈值扫描%s：%d 点，cps %.0f~%.0f；原 DCLV 已恢复；数据：%s'
                  % (_end, len(_rows), _lo, _hi, _file), 'ok')
        messagebox.showinfo(
            '鉴别器阈值扫描',
            'DCLV %.4f → %.4f V，共 %d 点（%s）。\n'
            '计数率范围：%.0f ~ %.0f cps。\n\n'
            '扫描前的 DCLV 已恢复。\n'
            '请打开 CSV 找“计数率随阈值变化平缓”的平台段；\n'
            '不要只选最低 cps —— 那可能只是没信号/没触发。\n\n'
            '数据：%s'
            % (ev.get('start', 0), ev.get('stop', 0), len(_rows), _end,
               _lo, _hi, _file))

    def do_sr430_display(self):
        """打开 SR430 前面板同步画面（只改显示/本地偏好，不改采集数据）。"""
        if self._need_sr430():
            self._log('SR430 未连接（或常驻服务断开）→ 不能同步面板显示', 'issue')
            return
        _old = getattr(self, '_panel_sync_win', None)
        try:
            if _old is not None and _old.winfo_exists():
                _old.lift()
                _old.focus_force()
                return
        except tk.TclError:
            pass
        vals = dict(getattr(self, '_sr_vals', {}) or {})

        def _onoff(_k, _def='0'):
            return (vals.get(_k) or _def).strip() == '1'

        win = tk.Toplevel(self.root)
        self._panel_sync_win = win
        win.title('SR430 面板显示同步')
        win.configure(bg=C_BG)
        win.transient(self.root)
        win.resizable(False, False)
        frm = tk.Frame(win, bg=C_BG)
        frm.pack(fill='both', expand=True, padx=14, pady=12)
        tk.Label(frm, text='把 SR430 前面板调成便于现场对照的状态（只影响显示，不改数据）',
                 bg=C_BG, fg=C_TEXT, font=F_BODY, anchor='w',
                 justify='left').pack(fill='x', pady=(0, 8))

        # 模拟面板小屏：当前读数（等宽，黑白高对比，但只占一小块）
        screen = tk.Label(frm, text='', bg=C_TEXT, fg=C_CARD, font=F_MONO,
                          justify='left', anchor='nw', padx=10, pady=8)
        screen.pack(fill='x', pady=(0, 8))
        self._panel_screen = screen

        self._panel_ro = tk.Label(frm, text='', bg=C_BG, fg=sem_fg('note'),
                                  font=sem_font('note'), anchor='w')
        self._panel_ro.pack(fill='x')

        box = tk.Frame(frm, bg=C_BG)
        box.pack(fill='x', pady=(8, 4))
        self._panel_vars = {}
        _items = (
            ('GRID', u'网格', True),
            ('CURS', u'光标', True),
            ('KCLK', u'按键音', False),
            ('ALRM', u'报警', True),
        )
        for i, (_k, _txt, _rec) in enumerate(_items):
            v = tk.BooleanVar(value=_onoff(_k, '1' if _rec else '0'))
            self._panel_vars[_k] = v
            tk.Checkbutton(box, text=_txt, variable=v, font=F_BTN,
                           bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                           selectcolor=C_CARD, anchor='w',
                           padx=2).grid(row=i // 2, column=i % 2,
                                        sticky='w', padx=(0, 26), pady=3)
        # ui-note-long: 参数显示同步弹窗的写入边界 —— 说明写什么、不写什么
        tk.Label(frm, text='只同步这四项；HSCL / VSCL / CURM 语义未确认，程序不写。',
                 bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
                 anchor='w', justify='left').pack(fill='x', pady=(2, 8))

        bar = tk.Frame(frm, bg=C_BG)
        bar.pack(fill='x')
        self._btn(bar, '读取当前', self._panel_read, side='left')
        self._btn(bar, '恢复推荐', lambda: self._panel_recommend(), side='left')
        self._btn(bar, '同步到仪器', self._panel_sync_send, primary=True,
                  side='right')
        self._btn(bar, '关闭', win.destroy, side='right')
        self._panel_refresh_vars = True
        self._update_panel_dialog(vals)
        try:
            win.grab_set()
        except tk.TclError:
            pass
        self.do_sr430_read()          # 打开时顺手刷新一次真实值

    def _panel_read(self):
        """显式读取：允许用仪器当前值覆盖画面里的勾选。"""
        self._panel_refresh_vars = True
        self.do_sr430_read()

    def _panel_recommend(self):
        """推荐：网格开、光标开、按键音关、报警开。"""
        for _k, _v in (('GRID', True), ('CURS', True),
                       ('KCLK', False), ('ALRM', True)):
            try:
                self._panel_vars[_k].set(_v)
            except (KeyError, tk.TclError):
                pass

    def _panel_sync_send(self):
        """把画面里的勾选状态发给后端（只写四项显示项）。"""
        try:
            _pairs = ','.join('%s=%d' % (_k, 1 if self._panel_vars[_k].get() else 0)
                              for _k in ('GRID', 'CURS', 'KCLK', 'ALRM'))
        except (KeyError, tk.TclError):
            return
        self.send('sr430:display:' + _pairs)
        self._log('已请求同步 SR430 面板显示：%s' % _pairs, 'info')

    def _update_panel_dialog(self, vals):
        """用一次 sr430cfg 快照刷新面板同步画面（幂等）。"""
        _w = getattr(self, '_panel_sync_win', None)
        if _w is None:
            return
        try:
            if not _w.winfo_exists():
                return
        except tk.TclError:
            return
        _onoff = {u'0': u'关', u'1': u'开'}
        _d = lambda _k: _onoff.get((vals.get(_k) or '').strip(), '—')
        _curw = (vals.get('CURW') or '—').strip()
        _screen = (
            u'SR430 前面板读数\n'
            u'────────────────\n'
            u'网格       %s\n'
            u'光标       %s   bin %s\n'
            u'按键音     %s\n'
            u'报警       %s\n'
            u'HSCL %s / VSCL %s'
            % (_d('GRID'), _d('CURS'), _curw, _d('KCLK'), _d('ALRM'),
               (vals.get('HSCL') or '—').strip(),
               (vals.get('VSCL') or '—').strip()))
        try:
            self._panel_screen.config(text=_screen)
            self._panel_ro.config(
                text=u'只读：HSCL %s · VSCL %s · 光标 bin %s · CURM %s'
                     % ((vals.get('HSCL') or '—').strip(),
                        (vals.get('VSCL') or '—').strip(), _curw,
                        (vals.get('CURM') or '—').strip()))
        except (tk.TclError, AttributeError):
            pass
        if getattr(self, '_panel_refresh_vars', False):
            self._panel_refresh_vars = False
            for _k in ('GRID', 'CURS', 'KCLK', 'ALRM'):
                try:
                    self._panel_vars[_k].set(
                        (vals.get(_k) or ('1' if _k != 'KCLK' else '0')).strip() == '1')
                except (KeyError, tk.TclError):
                    pass

    # ---------- AUX 只读诊断（★ rc65，方案 E）----------
    def do_aux_diag(self):
        """打开 AUX 诊断画面（只读：不写 AUX1/AUX2，也不改接线）。"""
        if self._need_sr430():
            self._log('SR430 未连接（或常驻服务断开）→ 不能读取 AUX 状态',
                      'issue')
            return
        _old = getattr(self, '_aux_diag_win', None)
        try:
            if _old is not None and _old.winfo_exists():
                _old.lift()
                _old.focus_force()
                return
        except tk.TclError:
            pass

        win = tk.Toplevel(self.root)
        self._aux_diag_win = win
        win.title('SR430 AUX 诊断（只读）')
        win.configure(bg=C_BG)
        win.transient(self.root)
        win.resizable(False, False)
        frm = tk.Frame(win, bg=C_BG)
        frm.pack(fill='both', expand=True, padx=14, pady=12)
        tk.Label(frm, text='只读：不会写 AUX1/AUX2，也不会改变接线。',
                 bg=C_BG, fg=C_TEXT, font=F_BODY, anchor='w').pack(
            fill='x', pady=(0, 4))
        # ui-note-long: AUX 诊断弹窗的接线对照 —— 诊断时就在手边看
        tk.Label(frm,
                 text='接线：AUX1 → TRIGGER（模式 B 回环）｜'
                      ' AUX2 → PMT Remote In',
                 bg=C_BG, fg=sem_fg('note'), font=sem_font('note'),
                 anchor='w').pack(fill='x')

        self._aux_diag_mode = tk.Label(frm, text='当前模式：—', bg=C_BG,
                                       fg=sem_fg('note'),
                                       font=sem_font('note'), anchor='w')
        self._aux_diag_mode.pack(fill='x', pady=(6, 2))
        self._aux_diag_status = tk.Label(frm, text='— 尚未读数', bg=C_BG,
                                         fg=sem_fg('note'), font=F_BODY_B,
                                         anchor='w')
        self._aux_diag_status.pack(fill='x', pady=(0, 8))

        self._aux_diag_rows = {}
        for _k in ('AUX1', 'AUX2'):
            block = tk.Frame(frm, bg=C_BG)
            block.pack(fill='x', pady=(0, 8))
            block.grid_columnconfigure(2, weight=1)
            tk.Label(block, text=_k, bg=C_BG, fg=C_TEXT, font=F_BODY_B,
                     width=6, anchor='w').grid(row=0, column=0, sticky='w')
            _actual = tk.Label(block, text='—', bg=C_CARD, width=22,
                               anchor='center', relief='sunken',
                               font=sem_font('readout'),
                               fg=sem_fg('readout'))
            _actual.grid(row=0, column=1, sticky='w', padx=(6, 10))
            _expected = tk.Label(block, text='', bg=C_BG, fg=sem_fg('note'),
                                 font=sem_font('note'), anchor='w',
                                 justify='left', wraplength=380)
            _expected.grid(row=0, column=2, sticky='w')
            _level = tk.Label(block, text='', bg=C_BG, fg=sem_fg('note'),
                              font=F_BODY_B, anchor='e')
            _level.grid(row=0, column=3, sticky='e', padx=(10, 0))
            _detail = tk.Label(block, text='', bg=C_BG, fg=sem_fg('note'),
                               font=sem_font('note'), anchor='w',
                               justify='left', wraplength=620)
            _detail.grid(row=1, column=0, columnspan=4, sticky='w',
                         pady=(2, 0))
            self._aux_diag_rows[_k] = (_actual, _expected, _level, _detail)

        tk.Frame(frm, bg=C_LINE, height=1).pack(fill='x', pady=(2, 8))
        bar = tk.Frame(frm, bg=C_BG)
        bar.pack(fill='x')
        self._btn(bar, '刷新（只读）', self.do_aux_diag_refresh, side='left')
        self._aux_diag_ts_lbl = tk.Label(bar, text='尚未读数', bg=C_BG,
                                         fg=sem_fg('note'),
                                         font=sem_font('note'), anchor='w')
        self._aux_diag_ts_lbl.pack(side='left', padx=(8, 0))
        self._btn(bar, '关闭', win.destroy, side='right')

        self._render_aux_dialog()
        # ★ rc66（修②）：采集进行中**也取一次** —— 后端就地答复（抢不到锁就给
        #   旧快照并标 stale），比"等任务结束再刷新"有用得多。
        self.do_aux_diag_refresh()

    def do_aux_diag_refresh(self):
        """AUX 诊断取数（只读命令 auxstat）。

        ★ rc66（修②）：仪器忙**也照发** —— 后端现在把 auxstat 就地执行
          （不进命令队列），忙时用缓存值 + busy=True 立刻答复。
          以前这里直接拒绝刷新，于是"快照可能滞后"的标记永远不亮，
          长任务里看到的 AUX 状态是几十分钟前的旧值，显示却一切正常。
        """
        if self._need_sr430():
            self._log('SR430 未连接 → 不能刷新 AUX 诊断', 'issue')
            return
        busy, who = self._instr_busy()
        try:
            self._aux_diag_ts_lbl.config(
                text=(u'读取中…（%s 进行中，答复可能是旧快照）' % who)
                if busy else u'读取中…')
        except (tk.TclError, AttributeError):
            pass
        self.send('auxstat')

    def _ev_auxstat(self, ev):
        """AUX 只读诊断回报 → 更新事实、AUX1 短提示与诊断画面。"""
        vals = dict(ev.get('vals') or {})
        self._aux_vals.update(vals)
        self._aux_diag_ts = time.strftime('%H:%M:%S')
        self._aux_diag_busy = bool(ev.get('busy'))
        self._aux_diag_stale = bool(ev.get('stale'))
        # ★ rc66（修②）："采集中"这个判据要同时看后端任务与界面自己的状态 ——
        #   AUX1 恰好停在门控电平（±5 V）时，只有在采集中才不算异常。
        _acq = self._aux_diag_busy or (self._acquirer() != 'idle')
        self._update_aux_diag(self._aux_vals,
                              trig=ev.get('trig_mode'),
                              hv=ev.get('hv_mode'),
                              acquiring=_acq)

    def _update_aux_diag(self, vals=None, trig=None, hv=None,
                         acquiring=None):
        """按最新读数重算 AUX 诊断，并同步 AUX1 行短提示 + 诊断画面。"""
        if sp_optics is None:
            return
        if vals is None:
            vals = self._aux_vals
        for _k in ('AUX1', 'AUX2'):
            if _k in vals:
                self._aux_vals[_k] = vals.get(_k)
        _t = (trig or (self.var_trig.get() if getattr(self, 'var_trig', None)
                       else '')).strip().upper()
        _h = (hv or (self.var_hvmode.get() if getattr(self, 'var_hvmode', None)
                     else '')).strip().lower()
        _reg = None
        if _h == 'local':
            try:
                _reg = sp_optics.get_hv_manual()
            except Exception:                    # noqa: BLE001
                _reg = None
        if acquiring is None:
            acquiring = self._acquirer() != 'idle'
        try:
            self._aux_diag = sp_optics.aux_diagnose(
                _t, _h, self._aux_vals.get('AUX1'),
                self._aux_vals.get('AUX2'), registered=_reg,
                acquiring=acquiring)
        except Exception:                        # noqa: BLE001
            self._aux_diag = None
        _row1 = None
        if self._aux_diag:
            for _r in self._aux_diag['rows']:
                if _r['key'] == 'AUX1':
                    _row1 = _r
                    break
        _lb = getattr(self, 'lbl_aux1_note', None)
        if _lb is not None:
            try:
                if _row1 is not None and _row1['level'] in ('bad', 'warn'):
                    _icon = u'✕' if _row1['level'] == 'bad' else u'⚠'
                    _lb.config(text=u'V · %s %s' % (_icon, _row1['short']),
                               fg=(C_ERR if _row1['level'] == 'bad'
                                   else C_WARN), font=F_BODY_B)
                elif _row1 is not None and _row1['level'] == 'unknown':
                    _lb.config(text=u'V · ⚠ %s' % _row1['short'],
                               fg=C_WARN, font=F_BODY_B)
                else:
                    _lb.config(text=u'V', fg=sem_fg('note'), font=sem_font('note'))
            except tk.TclError:
                pass
        self._render_aux_dialog()

    def _render_aux_dialog(self):
        """把当前 AUX 诊断快照画进诊断画面（幂等）。"""
        _w = getattr(self, '_aux_diag_win', None)
        if _w is None:
            return
        try:
            if not _w.winfo_exists():
                return
        except tk.TclError:
            return
        _d = self._aux_diag
        _lv = (_d or {}).get('level')
        _st_map = {
            'ok': (u'✅ AUX 状态正常', C_OK),
            'unknown': (u'⚠ 有读数不可用', C_WARN),
            'warn': (u'⚠ 有需要注意的项', C_WARN),
            'bad': (u'✕ 有异常，先排查再采集', C_ERR),
        }
        _st, _fg = _st_map.get(_lv, (u'— 尚未读数', sem_fg('note')))
        _lv_txt = {'ok': u'✅ 正常', 'warn': u'⚠ 注意',
                   'bad': u'✕ 异常', 'unknown': u'— 未读到'}
        try:
            if _d:
                self._aux_diag_mode.config(
                    text=u'当前模式：触发 %s ｜ 增压 %s'
                         % (sp_optics.trig_mode_label(_d['trig_mode']),
                            sp_optics.hv_mode_label(_d['hv_mode'])))
                self._aux_diag_status.config(text=_st, fg=_fg)
            else:
                self._aux_diag_mode.config(text=u'当前模式：—')
                self._aux_diag_status.config(text=_st, fg=_fg)
            for _row in (_d or {}).get('rows', []):
                _w4 = self._aux_diag_rows.get(_row['key'])
                if not _w4:
                    continue
                _a, _e, _l, _det = _w4
                _a.config(text=_row['actual_text'])
                _e.config(text=u'应为 ' + _row['expected'])
                _c = {'ok': C_OK, 'warn': C_WARN,
                      'bad': C_ERR}.get(_row['level'], sem_fg('note'))
                _l.config(text=_lv_txt.get(_row['level'], '—'), fg=_c)
                _det.config(text=_row['detail'], fg=_c)
            if not _d:
                for _a, _e, _l, _det in self._aux_diag_rows.values():
                    _a.config(text='—')
                    _e.config(text=u'应为 —')
                    _l.config(text='—', fg=sem_fg('note'))
                    _det.config(text=u'点「刷新（只读）」读取仪器当前值。',
                                fg=sem_fg('note'))
            if self._aux_diag_ts:
                _tail = (u'（后端任务进行中，快照可能滞后）'
                         if self._aux_diag_busy else '')
                if getattr(self, '_aux_diag_stale', False):
                    _tail += u'；本次用的是上一次的值'
                self._aux_diag_ts_lbl.config(
                    text=u'上次读数 %s%s' % (self._aux_diag_ts, _tail))
            else:
                self._aux_diag_ts_lbl.config(text=u'尚未读数')
        except (tk.TclError, AttributeError, KeyError):
            pass

    def do_sr430_set(self):
        parts = []
        for k, var in self.sr_vars.items():
            # ★ rc58：链路/口径固定项不参与写入（后端也会拒绝）
            if k in sp_optics.SR430_READONLY:
                continue
            v = var.get().strip()
            if not v or v == (self.sr_shown.get(k) or '').strip():
                continue                      # 空 或 与仪器一致 → 不用写
            # ★ 2026-10-24（P0）：输入框可以粘贴，值里可能带换行/逗号 ——
            #   换行会拼出**第二条命令**（可直接是 terminate/shutdown），
            #   逗号会拆出额外的 参数=值。这里先按"纯数字"挡住；
            #   数值范围不在这里重复判（单一来源 = 后端 SR430_PARAMS）。
            if not NUM_TEXT_RE.match(v):
                self._log(u'%s 的值 %r 不是纯数字 → 整批不写入（协议按行，'
                          u'换行/逗号会变成额外命令）' % (k, v), 'err')
                return
            parts.append('%s=%s' % (k, v))
        if not parts:
            self._log('没有需要写入的改动（各项与仪器当前值一致）')
            return
        self._log('写入配置：%s' % ', '.join(parts))
        self.send('sr430:set:' + ','.join(parts))

    def _hv_buttons_gated(self):
        """高压键是否该"永远置灰"：Local（面板手动增压）下 AUX2 不起作用。

        ★ 2026-10-20：抽成判据函数，同时供 `_reg_busy_btn(gate=...)` 与 `do_hv` 用。
          以前只有 _sync_hv_mode 里一段 configure 置灰，而按钮不在"仪器忙"名单里
          —— 补进门禁时两者会互相覆盖，所以统一成"gate 条件"。
        """
        return self._is_local_mode()

    def do_aux2(self):
        busy, who = self._instr_busy()
        if busy:
            self._log('仪器忙（%s）→ AUX2 电压未下发' % who, 'issue')
            return
        v = self.var_aux2.get().strip()
        lim = sp_optics.AUX2_MAX_V
        if not v:
            self._log('请先填 AUX2 电压（V），上限 ±%.2f' % lim, 'issue')
            return
        try:
            fv = float(v)
        except ValueError:
            self._log('AUX2 电压 %r 不是数字' % v, 'issue')
            return
        if not math.isfinite(fv):
            self._log('AUX2 电压 %r 不是有限数值（NaN/Inf），已拒绝' % v, 'issue')
            return
        # ★ rc58：Local 下面板电位器才是真实高压来源，与后端 do_hv/do_aux2 同口径
        if self._is_local_mode():
            self._log('增压方式 = Local（面板手动）：AUX2 不控制高压，已拒绝下发；'
                      '请直接调面板电位器并登记实际高压', 'issue')
            return
        if abs(fv) > lim:
            self._log('AUX2 %.3f V 超过上限 ±%.2f V（PMT 供电上限 1250 V），已拒绝'
                      % (fv, lim), 'issue')
            return
        hv = -abs(fv) * sp_optics.HV_SCALE
        if abs(hv) > 200 and not messagebox.askokcancel(
                '确认高压', '即将把 AUX2 设为 %.3f V → PMT 高压约 %.0f V。\n\n'
                            '确认继续？' % (fv, hv)):
            self._log('已取消 AUX2 设定')
            return
        self.send('aux2:%.3f' % fv)

    def _refresh_hv_warn(self, hv, local=False):
        """高压工作点提醒（★ 2026-07 fun 指出：自检全绿但高压没开的情况最容易被漏）。

        为什么必须常驻提醒：SR430 通信正常、参数都能读回来，但**没有高压时 PMT
        根本没有增益**——读数全是暗噪声，界面却看不出任何异常。
        所以这条警告不藏在日志里，直接摆在「连接与高压」页的「PMT 高压」框架下。

        ★ 2026-10-20：`local=True`（面板手动增压）时**不能按 AUX2 判工作点** ——
          那时 hv 是登记值而非实测，判"未开/偏离"都会是假结论。改为只报登记值
          （"面板拧过请到工作模式页改"这句操作指引 2026-11-10 移入 tooltip/说明页）。

        ★ 2026-10-21：口径已收敛到 `sp_uistate.render_hv_mode_region` ——
          这里只负责"把新读到的事实存进快照，然后触发一次渲染"。
          `local` 参数保留仅为兼容旧调用：口径现在一律由快照里的 `hv_mode` 决定，
          不再由调用方传进来 —— 那正是"两边各判一套"的根源。
        """
        self._sr_hv = hv
        self._render_hv_region()

    def _fill_sr430(self, ev):
        """用仪器读回值刷新面板"""
        vals = ev.get('vals') or {}
        self._sr_vals = dict(vals)
        for k, (cur, _e) in self.sr_rows.items():
            v = (vals.get(k) or '').strip()
            cur.config(text=v if v else '—')
            self.sr_shown[k] = v
            _var = self.sr_vars.get(k)
            if v and _var is not None and not _var.get().strip():
                _var.set(v)                   # 首次读取时回填输入框（只读项无 var）
        a1 = (vals.get('AUX1') or '').strip()
        if a1:
            self.var_aux1.set(a1)
        a2 = (vals.get('AUX2') or '').strip()
        # ★★ 2026-10-20：Local（面板电位器手动）下 **AUX2 与实际高压无关** ——
        #   照 AUX2 换算显示会把"面板其实在 −1000 V"显示成"高压 0 V"，并误报
        #   「高压未开，现在测到的全是暗噪声」；反过来 AUX2 有残留值时又会显示一个
        #   根本不存在的"高压"。⇒ Local 一律以**登记值**为准，并写明程序读不到实测。
        # ★ 2026-10-21：上面这条口径（连同 AUX2 显示、工作点告警）已收进
        #   sp_uistate.render_hv_mode_region。这里只把读回值存进快照、触发一次渲染 ——
        #   不再自己拼文本、自己 configure（那是"两边各判一套"的根源）。
        self._sr_aux2 = a2
        self._sr_hv = ev.get('hv')
        _onoff = {'0': u'关', '1': u'开'}
        _d = lambda _k: _onoff.get((vals.get(_k) or '').strip(), '—')
        try:
            self.lbl_display.config(
                text=u'面板显示：网格 %s · 光标 %s（bin %s）· 按键音 %s · 报警 %s'
                     u' · HSCL %s / VSCL %s'
                     % (_d('GRID'), _d('CURS'), (vals.get('CURW') or '—').strip(),
                        _d('KCLK'), _d('ALRM'),
                        (vals.get('HSCL') or '—').strip(),
                        (vals.get('VSCL') or '—').strip()))
        except (tk.TclError, AttributeError):
            pass
        self._update_panel_dialog(vals)
        # ★ rc65：SR430 配置读回里也带 AUX1/AUX2，顺手刷新只读诊断
        self._aux_diag_ts = time.strftime('%H:%M:%S')
        self._aux_diag_busy = False
        self._aux_diag_stale = False
        self._update_aux_diag(vals)
        self._render_hv_region()
        # 仪器状态行（点「读取配置」时刷新；字段含义见 SR430_通信与参数实测.md）
        scan = (vals.get('SCAN') or '').strip()
        locl = (vals.get('LOCL') or '').strip()
        errs = (vals.get('ERRS') or '').strip()
        mcss = (vals.get('MCSS') or '').strip()
        stb = (vals.get('STB') or '').strip()
        loc_txt = {'0': '本地', '1': '远程', '2': '本地锁定'}.get(locl, locl or '?')
        try:
            scan_n = int(float(scan))
            scan_txt = ('已清/未采（0 条）' if scan_n == 0 else '已累加 %d 条' % scan_n)
        except (TypeError, ValueError):
            scan_txt = '?'
        err_txt = '无错误' if errs in ('0', '') else '有错误(%s)' % errs
        self.var_dev.set('仪器状态：%s ｜ %s ｜ %s ｜ MCS %s ｜ 状态字 %s'
                         % (scan_txt, loc_txt, err_txt, mcss or '?', stb or '?'))
        if errs not in ('0', ''):
            self.var_dev.set(self.var_dev.get() + '   ⚠ 检查错误字节')
        # 面板对表：光标那根柱子的计数（= 面板此刻的 "Y = .. cnts"）
        curw = (vals.get('CURW') or '').strip()
        cb = ev.get('cursor_cnts')
        if curw:
            self.cursor_txt = ('bin #%s = %s cnts' % (curw, cb)) if cb is not None \
                else ('bin #%s（计数未采到）' % curw)
        self.var_panel.set('　｜　面板对表：Y(光标 bin) = %s　峰值 bin #%s = %d cnts'
                           % (self.cursor_txt,
                              self.last_peak_idx or '?', self.last_peak_bin))
        self.sr_dirty = False
        self._sr_synced = True        # 读过一轮 ⇒ 同步灯有资格显示"已与仪器同步"
        self._render_sr_state_region()

    def _reader(self):
        try:
            f = self.sock.makefile('r', encoding='utf-8', errors='replace')
            for line in f:
                if not line:
                    break
                try:
                    self.q.put(json.loads(line))
                except ValueError:
                    self.q.put({'t': 'log', 'msg': line.strip()})
        except (OSError, ValueError, AttributeError):
            pass
        # ⚠️ 这里**不能直接碰 tkinter**（本函数跑在接收线程里）——
        #   和其余事件一样走队列，由主线程的 _drain 统一处理。
        self.q.put({'t': '_link_lost', 'why': 'socket EOF'})

    def _disconnected(self, why=''):
        """与常驻服务失联 → 把界面真正切到"断开"状态（★ 2026-10-08）。

        为什么必须做这件事（fun 现场反馈："程序开着的时候把仪器程序关掉，
        一直没检测到、状态也不变"）：
          原来断开时只往日志里塞一行「(与服务断开) — 重开本程序即可重新连上」，
          **一个状态位都不改** —— 于是
            · 顶部照旧显示「● SR430 已连接 / ● 单色仪 已连接 / 高压 −1000 V」，
              而这些都是**服务最后一次推来的**历史值；
            · 「开始扫描」还亮着，点下去才弹一句"发送失败"；
            · 正在跑的扫描的界面状态永远停在"扫描中"。
          人看到的就是"服务早没了，界面还在装一切正常"。
        现在统一在这里收口：清 socket、灯变红、把任务态复位、把按钮复位。
        """
        if self._sock_lost or self.closing:
            return
        self._sock_lost = True
        # ★ 2026-10-20：先 close 再置 None。以前只把引用清掉 —— 每次"失联→重连"
        #   都泄漏一个 socket 句柄，而接收线程仍阻塞在 readline 上（永远不返回，
        #   因为没人 close 它）。close 之后阻塞的 recv 立刻抛错退出，线程自然收尾。
        try:
            if self.sock is not None:
                self.sock.close()
        except OSError:
            pass
        self.sock = None
        # ① 连接灯
        self._set_link_state(False, why or '服务已退出')
        # ★ 2026-10-24（T6）：停顶栏「当前 nm」轮询链（显式置位，不依赖下一跳
        #   自检 —— tick 可能正卡在 send 里；重连时 _set_link_state(True) 再拉起）。
        self._wl_poll_on = False
        # ② 仪器状态全部作废：不再显示服务最后推来的历史值（那是"上次连接时"的）
        #   ★ 2026-10-21（P4）：具体文案由 render_sr_state_region 的断开分支统一出。
        #   ★ 2026-10-23（UI/UX S4）：顶栏那 4 盏灯（服务/SR430/单色仪/高压）已删 ——
        #     它们与阶段①灯同源；现在断开由阶段①灯（+序号变红）+ 顶栏读数区整行退场表达。
        #     上面 _set_link_state(False) 已把 _link_on 置假并触发渲染，这里不再
        #     逐个 configure（那正是"两边各判一套"的根源）。
        try:
            self._prog_reset()
        except Exception:                    # noqa: BLE001
            pass
        # ③ 正在跑的任务：后端已经没了，界面不能继续装"在扫"
        if self.scan_active:
            self.scan_active = False
            try:
                self._scan_busy(False)
            except Exception:                # noqa: BLE001
                pass
            self.var_scan_state.set('★ 与常驻服务失联 —— 本次扫描的结局未知，'
                                    '请去看数据目录里那个 CSV 的实际行数')
            self._log('★ 扫描期间与常驻服务失联：后端已不在，本次扫描无法继续，'
                      '也不会再有完成事件。已落盘的点仍在 CSV 里。', 'err')
        if self.tscan_active:
            self.tscan_active = False
            try:
                self._tscan_busy(False)
            except Exception:                # noqa: BLE001
                pass
            self.var_tscan_state.set('★ 与常驻服务失联 —— 时间扫描已中断，结局未知')
            self._log('★ 时间扫描期间与常驻服务失联：后端已不在，已落盘的点仍在 CSV 里。',
                      'err')
        # ★ 2026-10-09：进光预检 / 光路监测 / 辅助任务此前**没有复位**，后果很具体：
        #   · 预检：pre['on'] 永远是 True ⇒ 之后每次点「进光预检」都只回一句
        #     "已在跑"（重启服务也还是），这个功能等于废掉；
        #   · 监测：按钮停在"■ 停止监测"（红），点它只会发送失败。
        if self.pre.get('on'):
            self.pre = {'on': False, 'left': 0, 'vals': []}
            self._log('★ 进光预检期间与常驻服务失联：预检作废（可重新预检）。', 'err')
        if self.monitoring:
            self.monitoring = False
            self._mon_pending = False
            self._mon_ui(False)
            self._log('★ 光路监测期间与常驻服务失联：监测已停止，已采到的点仍在 '
                      '监测 CSV（monitor_*.csv）里。', 'err')
        if self.aux_task:
            self._log('★ %s 期间与常驻服务失联：该任务已中断，结局未知。'
                      % self.aux_task, 'err')
            self.aux_task = None
        self._apply_busy_ui()
        self._log('★ 常驻服务已断开（%s）—— 顶部状态已全部置为"未连接"。'
                  '要恢复：双击 RUN_SPECTRO_GUI.bat 重开本程序（服务会自动拉起），'
                  '再在阶段①打开「仪器连接」开关。' % (why or '原因未明'), 'err')

    def send(self, cmd):
        if self.sock is None:
            # 只提醒一次 —— 断开后每点一个按钮都弹窗会把人逼疯
            if not self._send_warned:
                self._send_warned = True
                messagebox.showwarning(
                    '未连接',
                    '常驻服务已不在运行，命令没有发出去。\n\n'
                    '回阶段①「连接与高压」页打开「仪器连接」开关（会自动把服务拉起来），\n'
                    '或直接重开本程序。')
            self._log('命令未发出（常驻服务未连接）：%s' % cmd, 'warn')
            # ★ rc59：启动类命令是"先置忙再 send"；send 失败必须把忙态回滚，
            #   否则界面会永久停在"扫描中/仪器忙"，直到重开程序。
            if (self.scan_active or self.tscan_active or self.aux_task
                    or self.pre.get('on') or self.monitoring):
                self._disconnected('命令未发出（服务未连接）')
            return False
        # ★ 2026-10-24（P0）：协议是**一行一条命令**。命令里带换行 = 两条，
        #   第二条绕过本界面所有闸门（可直接是 terminate / shutdown）。
        #   这里兜底拒绝，避免任何输入框/粘贴把协议行拆开。
        if '\n' in cmd or '\r' in cmd:
            self._log(u'命令含换行，已拒绝发送（协议是单行命令）：%r' % cmd, 'err')
            return False
        # ★ P1-05：请求身份由界面分配；旧 daemon 没有 caps 时保持原协议。
        wire, rid = cmd, None
        if self._req_capable and not cmd.startswith(('req:', 'auth:')):
            rid = uuid.uuid4().hex[:8]
            wire = 'req:%s:%s' % (rid, cmd)
            self._own_reqs[rid] = cmd.split(':', 1)[0]
        try:
            self.sock.sendall((wire + '\n').encode('utf-8'))
            return True
        except Exception as e:
            if rid:
                self._own_reqs.pop(rid, None)
            self._disconnected('发送失败 %s' % type(e).__name__)
            return False

    def _drain(self):
        if self.closing:
            return
        # ★★ 2026-10-20：整段加 finally 续排 + 逐条 try。改之前是
        #    `try: while True: ev=q.get_nowait(); self._handle(ev) except queue.Empty`，
        #    _handle 里大量 `ev['msg']` / `ev['ok']` 直接下标 —— 任何一次
        #    KeyError/TypeError 都会**冲出 _drain**，而末尾的 after(120,…) 就不再
        #    注册：队列照收、没人消费，界面永久停在"扫描中"、按钮永久灰着，
        #    而 GUI 用 pythonw 启动没有控制台 ⇒ 一行报错都看不到。
        try:
            while True:
                try:
                    ev = self.q.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle(ev)
                except Exception as e:          # noqa: BLE001
                    try:
                        self._log('事件处理异常：%r（事件类型 %r）'
                                  % (e, ev.get('t') if isinstance(ev, dict) else ev), 'err')
                    except Exception:           # noqa: BLE001  日志控件本身不可用时也别死
                        pass
            # ★ 每轮顺带刷一次"仪器忙"按钮可用性（2026-10-09）——
            #   幂等 + 状态翻转才动手，所以放在这里最省心：任何任务开始/结束都不用
            #   记着去改按钮（那种写法一定会漏），见 _apply_busy_ui。
            self._apply_busy_ui()
            # ★ 2026-10-22（S2）：底部运行中控制三按钮的态与文案（同一套轮询机制，
            #   见 _apply_task_controls；迁移表在方案 3.2）。
            self._apply_task_controls()
            # ★ rc55：底部「已用 / 剩」每秒刷新（挂同一轮询，不另起 after）。
            self._prog_tick()
            # ★ 2026-10-21：同一套机制推广到「高压 + 工作模式」区 ——
            #   快照 → 渲染表 → 差异缓存，所以放这里最省心：任何事件改了事实，
            #   界面都会自己跟上，不用记着在哪个分支补一句刷新。见 _render_hv_region。
            self._render_hv_region()
            # ★ P2（2026-10-21）：同一套机制推广到「单色仪与光路」区 +
            #   扫描页光栅提示。这里修掉一个真漏刷：var_gr 没有 trace，
            #   换光栅后扫描页提示以前不更新（只有改扫描参数时才顺带刷）。
            self._render_optics_region()
            # ★ P3（2026-10-21）：状态区（暗本底提示 + 底部统一状态行）。
            #   底部行的页签归约（_sync_bottom_state）与 trace 都还在，这里是兜底。
            self._render_status_region()
            # ★ P4（2026-10-21）：SR430 同步灯 + 两页导出回执灯。
            #   断开时仪器灯作废、导出回执被状态推进覆盖，口径都在渲染表里。
            self._render_sr_state_region()
            # ★ 2026-10-23（UI/UX S4）：顶栏读数区（高压读数 + 断开时整行退场）
            self._render_topbar_region()
            # ★ 2026-10-24（P2）：仪器连接开关 + 状态行 + 断开高压提示
            self._render_instr_switch()
            self._render_export_region()
            # ★ 兜底存活探测（2026-10-08）：接收线程若因意外异常结束，
            #   EOF 那条路就走不到，界面会一直以为还连着。每 120 ms 查一次很便宜。
            if (self.sock is not None and not self._sock_lost
                    and self._reader_th is not None and not self._reader_th.is_alive()):
                self._disconnected('接收线程已结束')
        finally:
            # ★ 这条 after 链就是界面的"心跳"：断了之后所有事件都没人处理。
            #   任何路径（含 TclError、_apply_busy_ui 抛异常）都必须续排。
            try:
                self.root.after(120, self._drain)
            except tk.TclError:
                pass

    def _on_callback_exception(self, exc, val, tb):
        """tkinter 回调异常兜底（★ 2026-10-23）。

        pythonw.exe 启动时没有 stderr ⇒ tkinter 默认的"打到 stderr"等于
        蒸发 ⇒ 界面表现"点了没反应"、日志零记录。这里把异常写进界面
        日志 + 诊断日志 + 弹窗，三处都留痕。
        """
        import traceback as _tb_mod
        try:
            _txt = ''.join(_tb_mod.format_exception(exc, val, tb))
        except Exception:                           # noqa: BLE001
            _txt = '%r: %r' % (exc, val)
        _tail = _txt.strip().splitlines()[-1] if _txt.strip() else repr(val)
        try:
            self._log(u'界面回调异常：%s（详见诊断日志）' % _tail, 'err')
        except Exception:                           # noqa: BLE001
            pass
        try:
            if sp_log is not None:
                sp_log.write('gui', '===== 回调异常 =====\n%s' % _txt)
        except Exception:                           # noqa: BLE001
            pass
        try:
            from tkinter import messagebox as _mb
            _mb.showerror(u'界面回调异常',
                          u'刚才的操作没能完成：\n\n%s\n\n'
                          u'（已记入日志/日志/gui_*.log）' % _tail)
        except Exception:                           # noqa: BLE001
            pass

    def _session_log(self, ev):
        """把后端事件追加到诊断日志（<根>/日志/gui_YYYYMMDD.log，诊断用）

        ★ 2026-10-08：从 `现场验证_SR430快照\\gui_session_*.log` 改为走 `sp_log` ——
          与**测量数据**分目录，并带上保留策略（以前只增不减、失败还静默）。
        """
        if sp_log is None:
            return
        try:
            if not self._log_started:
                self._log_started = True
                sp_log.write('gui', '===== 会话开始 =====')
            # ★ 2026-10-24（P2）：sample / tick 是高频数据事件（监测 1 Hz、扫描每点），
            #   原始值已经在数据 CSV 里；再逐条同步写盘 = 整夜几万次 open/write/close。
            #   诊断日志只留"发生了什么"（连接 / 命令 / 告警 / 结果）。
            if ev.get('t') in ('sample', 'tick'):
                return
            sp_log.write('gui', json.dumps(ev, ensure_ascii=False))
        except Exception as e:          # json 里混进不可序列化对象时别让界面挂
            sp_log.write('gui', '日志序列化失败：%s' % type(e).__name__)

    # ---------- 事件分派表（★ 2026-10-20，审查第 16 条第一步）----------
    #   原来 _handle 是一条约 370 行的 if/elif 链：加一种事件要读懂整条链，
    #   也没法对单个事件做单测。现在每种事件一个 `_ev_*` 方法，这里只查表分发。
    #   ⚠ 未登记的事件类型 = **静默忽略**（与旧行为一致：旧链没有 else 分支）。
    #   ⚠ 新增事件时：① 写 _ev_xxx 方法 ② 在下面登记 ——
    #     用例 45 会拿"后端实际 emit 的事件集合"和这张表对账，漏登记会红。
    _EVENT_HANDLERS = {
        '_link_lost': '_ev__link_lost',
        'ready': '_ev_ready',
        'log': '_ev_log',
        'issue': '_ev_issue',
        'field': '_ev_field',
        'summary': '_ev_summary',
        'sr430cfg': '_ev_sr430cfg',
        # ★ rc65：AUX 只读诊断（与 sr430cfg 分开，刷新只要 5 条查询）
        'auxstat': '_ev_auxstat',
        'sample': '_ev_sample',
        'mon': '_ev_mon',
        'tick': '_ev_tick',
        'scan_paused': '_ev_scan_paused',
        'scan_resumed': '_ev_scan_resumed',
        'scan_done': '_ev_scan_done',
        'tscan_done': '_ev_tscan_done',
        'progress': '_ev_progress',
        'discscan_done': '_ev_discscan_done',
        'baseline': '_ev_baseline',
        'baseline_scan': '_ev_baseline_scan',
        'wlcal': '_ev_wlcal',
        # ★ 2026-10-23：汞灯特征峰快检（未登记的事件一律静默忽略，
        #   用例 45 会拿后端 emit 的集合来对账这张表）。
        'hgcheck': '_ev_hgcheck',
        # ★ 2026-10-24：L4 验收测试（开工前核对）
        'accept': '_ev_accept',
        # ★ 2026-10-24（T6）：wl:state 轮询回报 → 顶栏「当前 nm」
        'wl': '_ev_wl',
        'status': '_ev_status',
        'cmd_end': '_ev_cmd_end',
        # ★ 2026-12-10（审查 P1-18）：队列满被拒也必须走复位，
        #   否则界面已置忙、后端却没受理，永远等不到 cmd_end。
        'cmd_rejected': '_ev_cmd_rejected',
        # ★ 2026-12-15（B 阶段）：任务状态机事件（accepted/running/paused/终态）。
        #   GUI 的忙态复位/进度仍由 cmd_end / scan_paused 等现有事件驱动，
        #   这里登记 handler 只是记账（45c 对账要求每种后端事件都有接住的地方）。
        'task_state': '_ev_task_state',
        # ★ rc45（P1-01）：重连后的权威任务快照（restore 真实任务/监测状态）
        'task_snapshot': '_ev_task_snapshot',
        # ★ 2026-12-16（P1-06）：暂停/继续"请求已收到"，不是"任务已暂停"
        'control_state': '_ev_control_state',
        # ★ 2026-12-16（P0-01）：关闭阶段迁移（shutting_down/draining/...）。
        'shutdown_state': '_ev_shutdown_state',
        'mono': '_ev_mono',
        'mono_caps': '_ev_mono_caps',
        'done': '_ev_done',
    }

    def _handle(self, ev):
        """后端事件入口：查表分发到 _ev_*（见 _EVENT_HANDLERS 的说明）。"""
        self._session_log(ev)
        name = self._EVENT_HANDLERS.get(ev.get('t'))
        if name:
            getattr(self, name)(ev)

    def _ev__link_lost(self, ev):
        """接收线程发现连接没了（★ 2026-10-08，见 _disconnected 的说明）"""
        # 接收线程发现连接没了（★ 2026-10-08，见 _disconnected 的说明）
        self._disconnected(ev.get('why') or '')

    def _ev_ready(self, ev):
        """后端刚上线"""
        self._set_link_state(True)
        # 后端刚上线 ⇒ 之前"服务已断开"的提醒该重置了
        self._send_warned = False
        # ★ 2026-11-05：daemon 的 ready 带通道协议版本；不一致只告警、不拒连。
        try:
            _p = ev.get('proto')
            if _p is not None and int(_p) != sp_proto.PROTO:
                self._log('后端协议版本 %s，本界面 %s —— 建议一起更新'
                          '（仍按现有字段工作）' % (_p, sp_proto.PROTO), 'warn')
        except (TypeError, ValueError):
            pass
        if ev.get('app'):
            self._log('后端版本：%s' % ev.get('app'), 'dev')
        # P1-05：服务端声明 req_id 后才给命令加前缀（旧 daemon 不剥离前缀）。
        _caps = ev.get('caps') or {}
        self._req_capable = bool(_caps.get('req_id'))
        # ★ rc45（P1-01）：重连恢复 —— 声明 task_snapshot 能力位就向后端要一份
        #   权威任务快照（正在跑哪个任务/是否暂停/监测是否仍占用），不再只清零猜。
        if _caps.get('task_snapshot'):
            self.send('task:state')
        self._log('后端已就绪')

    def _ev_log(self, ev):
        """后端日志行"""
        msg = ev.get('msg', '')
        # ★ 2026-10-24（T6）：手动设波长的回报也喂顶栏「当前 nm」—— 不接这条，
        #   在「单色仪与光路」页改波长后，顶栏要等下一轮轮询才跟上（最多晚 2.5 s）。
        m = re.match(r'\s*波长 → ([\d.]+) nm', msg)
        if m:
            self._topbar_wl(m.group(1))
        self._log(msg)

    def _ev_shutdown_state(self, ev):
        """服务关闭阶段迁移（P0-01）：只显示阶段，不碰任何硬件状态。

        ★ 关闭的权威判定在 daemon（worker 返回的结构化结果）；GUI 这里
          只让操作者看得见"正在停 / 等任务 / 放仪器 / 未确认"，不自行推断。
        """
        state = ev.get('state') or '?'
        text = {'shutting_down': '停止接收新命令',
                'draining': '等待任务收尾',
                'releasing': '释放仪器',
                'stopped': '已停止',
                'shutdown_unconfirmed': '收尾未确认 —— 请核对面板高压与设备占用'
                }.get(state, state)
        if state == 'shutdown_unconfirmed':
            self._log('服务状态：%s' % text, 'issue')
        else:
            self._log('服务状态：%s' % text)

    def _ev_issue(self, ev):
        """后端告警行（★ 影响正确结果/有危险）"""
        # ★ 2026-11-05：事件可带 severity（见 docs/contract/事件协议约定.md）。
        #   老后端不带 ⇒ 沿用历史行为（所有 issue 红色）。
        #   severity=warn 也只在不含危险关键词时降为橙色 —— "危险优先"不变。
        _sev = ev.get('severity')
        if _sev == 'warn' and self._log_guess_level(ev['msg']) != 'err':
            self._log('⚠ ' + ev['msg'], 'warn')
        elif _sev == 'err':
            self._log('⚠ ' + ev['msg'], 'err')
        else:
            self._log('⚠ ' + ev['msg'], 'issue')

    def _ev_field(self, ev):
        """自检明细项（仪器参数逐项回报）"""
        name, val, ok = ev['name'], ev['value'], ev.get('ok', True)
        # ★ 2026-10-07（fun 指出"一键自检各项是灰色，链路自检各项是绿色"）：
        #   同一个界面里两种自检、两种颜色，看着像"一键自检没结果"。
        #   现在统一：**正常项=绿、异常项=红**，与链路自检一致。
        #   这些是仪器参数明细 → 仍归dev 级（默认隐藏，有异常时自动展开）。
        # ★ 2026-10-23：ok=None = 未判定（例如 Local 手动增压读不到高压、
        #   AUX2 读失败）—— 既不是绿也不是红，别把"不知道"说成"异常"。
        _mark = '✅' if ok is True else ('← 未判定' if ok is None else '← 异常')
        self._log('  %-8s %s  %s' % (name, val, _mark),
                  'dev' if ok is not False else 'issue')
        # 非 dev 级：把所有 field 的成败汇总成一行，绿/红一目了然
        if ok is False:
            self._chk_bad.append(name)
        elif ok is True:
            self._chk_ok.append(name)
        else:
            self._chk_unk.append(name)
        if self._health_active == 'check':
            try:
                self._chk_items.append(sp_uistate.check_item(
                    name, val, ok, state=ev.get('state')))
                if len(self._chk_items) > 200:
                    self._chk_items = self._chk_items[-200:]
            except Exception:                   # noqa: BLE001
                pass

    def _ev_summary(self, ev):
        """自检汇总（check / chain 共用同一事件，按 _health_active 区分）。

        ★ 2026-11-02：结果区已删，日志是唯一结果出口 ⇒ 三条信息必须齐：
          ① 这是哪一层（单元/集成，不能都写"单元测试"）；
          ② 异常原因（后端 summary.why，例如 MCS 忙碌/解压失败）；
          ③ 未判定项（ok=None 既不算通过也不算异常，单独点名）。

        ★ rc45（P1-01）：`summary` 事件现在有两种来源 —— 自检汇总（带 n）与
          业务结论 `business_summary`（kind='business'，可能没有 n）。旧实现把
          业务结论也按自检口径处理：失败分支直接读 ev['n'] 触发 KeyError，
          成功时还会误写成"自检全绿"。现在按来源分开处理。
        """
        if ev.get('kind') == 'business' or (
                self._health_active is None and 'n' not in ev):
            self._ev_business_summary(ev)
            return
        # ★ 2026-10-23：ok 是**三态**（True 通过 / False 异常 / None 未判定）。
        #   链路自检在模式 A（外部 TTL）下等不到外部触发时判**未判定** ——
        #   那是"没测到"，不是"测出坏"。bool(None)=False 会把它变成异常，
        #   于是界面报"发现 N 项问题"，用户去查错方向。
        _ok = ev.get('ok')
        _act = self._health_active
        _lab = {'check': u'单元测试', 'chain': u'集成测试'}.get(_act, u'自检')
        if _ok is None:
            self._log('⚠ %s未判定（%s）—— 不是"测出问题"，是"没测到"'
                      % (_lab, ev.get('why') or '见上方说明'), 'issue')
        elif _ok and not self._chk_unk:
            self._log('✅ %s全绿%s'
                      % (_lab, '（触发链路通）' if _act == 'chain'
                         else '（零件本身没问题），可以开工'), 'ok')
            # ★ 把正常项汇总成一行**绿字**：这样即使明细是dev 级（默认隐藏），
            #   也能一眼看到"哪些项通过了"，与链路自检的观感统一。
            if self._chk_ok:
                self._log('✅ 通过 %d 项：%s'
                          % (len(self._chk_ok),'、'.join(self._chk_ok)), 'ok')
        elif _ok:
            # 有未判定项 ⇒ 不写"全绿"（"没测到"不是"通过"）
            self._log('⚠ %s通过，但另有 %d 项未判定（不算通过）'
                      % (_lab, len(self._chk_unk)), 'warn')
            if self._chk_ok:
                self._log('✅ 通过 %d 项：%s'
                          % (len(self._chk_ok), '、'.join(self._chk_ok)), 'ok')
        else:
            # 异常项是 dev 级、默认隐藏 → 这里自动展开，否则用户只看到
            # "发现 N 项问题"却看不到是哪几项（见异常项就藏在明细里）。
            self._log_show_dev()
            self._log('⚠ %s发现 %d 项问题（见上方红字）'
                      % (_lab, int(ev.get('n') or 0)), 'issue')
            if ev.get('why'):
                self._log('   原因：%s' % ev['why'], 'issue')
            if self._chk_ok:
                self._log('✅ 通过 %d 项：%s'
                          % (len(self._chk_ok), '、'.join(self._chk_ok)), 'ok')
            if self._chk_bad:
                self._log('✗ 未通过 %d 项：%s'
                          % (len(self._chk_bad), '、'.join(self._chk_bad)), 'issue')
        if self._chk_unk:
            self._log('? %s未判定 %d 项：%s'
                      % (_lab, len(self._chk_unk), '、'.join(self._chk_unk)),
                      'warn')
        self._chk_ok, self._chk_bad, self._chk_unk = [], [], []
        # ★ P4：测试命令的汇总（check / chain 都走这里；用 _health_active 区分）
        _now = time.strftime('%Y-%m-%d %H:%M:%S')
        _done = None
        if self._health_active == 'check':
            self._health_ts['check'] = _now
            self._health_check = {'ok': _ok,
                                  'n': int(ev.get('n') or 0), 'ts': _now}
            _done = 'check'
        elif self._health_active == 'chain':
            # ★ 保留 None（未判定）—— bool() 会把它压成 False（异常）
            self._health_chain = {'ok': _ok,
                                  'n': int(ev.get('n') or 0),
                                  'why': ev.get('why') or '', 'ts': _now}
            self._health_ts['chain'] = _now
            _done = 'chain'
        if _done:
            self._health_active = None
        if self._health_active is None and self._health_queue:
            self._health_next()            # 跑前两层：接着跑集成测试
        self._render_health_region()
        self._render_stage_region()

    def _ev_sr430cfg(self, ev):
        """SR430 配置回报 → 填「SR430 配置」页"""
        self._fill_sr430(ev)

    def _ev_mon(self, ev):
        """监测状态确认（★ 2026-10-21）：后端对 mon:start / mon:stop 的明确回报。

        ★ 为什么必须有这个事件：daemon 的 runner 对**每条**命令都在 finally 发
          cmd_end ⇒ GUI 光看 cmd_end 分不清"启动失败"还是"启动成功后的正常收尾"。
          以前只能用 self.monitoring 猜，把 mon:start 成功后的 cmd_end 当失败
          ⇒ 假复位（后端线程还在跑、界面回到开始态）—— 就是"监测开了关不了"。
          现在以后端这个状态事件为准，cmd_end 只当"没等到确认"的兜底。

        ★ 停止确认**不走幂等早退**：点「■ 停止监测」时 GUI 已先把 monitoring
          置 False（按钮要立刻回应），后端的 on:False 到达时状态"没变"——
          但波长、导出灯这些收场信息仍然要收，否则摘要里没有波长、灯永远停在
          "监测中…"。
        """
        on = bool(ev.get('on'))
        self._mon_pending = False
        if on:
            # ★ 2026-10-22：收下后端本次监测的原始 CSV 路径，取 stem 供
            #   「导出全套」与它同 stem（GUI 三件与后端记录天然成组）。
            #   幂等确认（on=True 重复到达）也要重新收 —— 早退发生在下面，
            #   这里先收不会漏；老后端不带 csv 字段时置 None，导出侧走拼名退化。
            self._mon_csv = (os.path.splitext(ev['csv'])[0]
                             if ev.get('csv') else None)
            if not self.monitoring:
                self.monitoring = True
                self._mon_drops = 0
                self._mon_retries = 0
                self._mon_ui(True)
                self._exp_mon = 'run'
                self._exp_flash_mon = ''
                self._render_export_region()
            return
        # ---- 停止确认 ----
        if ev.get('wl') is not None:
            self._mon_wl = ev.get('wl')      # 停止时刻的波长（摘要用）
        # ★ 2026-11-05：丢弃/重试次数（老后端不带这两个字段 ⇒ 保持原值）
        if ev.get('drops') is not None:
            try:
                self._mon_drops = int(ev.get('drops') or 0)
                self._mon_retries = int(ev.get('retries') or 0)
            except (TypeError, ValueError):
                pass
        if self.monitoring or self._exp_mon == 'run':
            self.monitoring = False
            self._mon_ui(False)
            # 有数据才可导出；不足 3 点与时间扫描同口径
            self._exp_mon = 'ok' if len(self.mon_rows) >= 3 else 'insufficient'
            self._data_avail['mon'] = len(self.mon_rows) >= 3
            self._exp_flash_mon = ''
            self._render_export_region()

    def _mon_ui(self, on):
        """监测按钮文案/配色 —— 启动态 ↔ 停止态，**三处共用**。

        ★ 以前 toggle_monitor / _disconnected / _on_cmd_end 各自写一遍
          btn_mon.config(text=…, bg=…)，改一处漏两处就会"按钮是开始态、
          后端在监测"的分裂。现在口径只有这一处。
        """
        try:
            if on:
                self.btn_mon.config(text='■ 停止监测', bg=C_BAD,
                                    activebackground=C_BAD_DOWN)
            else:
                self.btn_mon.config(text='▶ 光路监测', bg=C_PRIMARY,
                                    activebackground=C_PRIMARY_DOWN)
        except Exception:                    # noqa: BLE001  控件未建好
            pass
        try:
            if getattr(self, 'lbl_mon_state', None) is not None:
                self.lbl_mon_state.config(
                    text=_ui_text('mon.state.on' if on else 'mon.state.off'))
        except Exception:                    # noqa: BLE001
            pass
        self._apply_busy_ui()

    def _ev_sample(self, ev):
        """单次/连续采样（含暗本底扫描、时间扫描、进光预检、监测的子类型）"""
        cps = ev.get('cps', 0)
        el = ev.get('elapsed', 0.0)
        # ★ 暗本底扫描：同步显示基线曲线（fun 2026-10-07 要求）。
        #   以前 darkscan 只发 tick 不画线，用户看不到基线长什么样——
        #   而"基线应该是平的"正是判断遮光是否有效的主要依据，必须画出来。
        if ev.get('kind') == 'darkscan':
            nm, raw = ev.get('nm'), ev.get('cps')
            if nm is not None and raw is not None:
                self._curve_add(nm, raw, src='darkscan')
                self._peak_update(raw, nm)
                # ★ 2026-10-24（T6）：暗本底也逐点喂顶栏「当前 nm」（sample 自带 nm）
                self._topbar_wl(nm)
                self.lbl_cps.config(text='%.0f cps' % raw,
                                    fg=C_BAD if raw > 1e7 else C_TEXT2)
                # 副行只留峰值 —— "测基线中 / 第 x/n 点"底部进度条与状态行早有
                self.lbl_sub.config(text=self._peak_text())
            self.var_scan_state.set('测暗本底基线：%s' % ev.get('msg', ''))
            return
        # ★ 时间扫描：后端每点发一个带 kind='tscan' 的 sample。
        #   它既画时间曲线，也充当心跳（客户端"静默 3 秒即认为命令结束"）。
        if ev.get('kind') == 'tscan':
            net = ev.get('cps_net')
            if net is None:
                net = cps
            self._curve_add(el, net, src='tscan')
            self._peak_update(cps, ev.get('wl'))
            # ★ 2026-10-24（T6）：时间扫描每点带 wl 字段 → 喂顶栏「当前 nm」
            self._topbar_wl(ev.get('wl'))
            self.lbl_cps.config(text='%.0f cps' % cps,
                                fg=C_BAD if cps > 1e7 else C_TEXT2)
            # 副行只留峰值（进度/状态在底部进度条与 var_tscan_state）
            self.lbl_sub.config(text=self._peak_text())
            # ★ rc55：点数/已用/留在底栏，状态行只回答"在不在扫"
            _i, _n = ev.get('i'), ev.get('n')
            if _i is not None and _n:
                self._prog_bar_set(_i, _n)
            if _i is not None:
                self._prog_update('tscan', _i, _n or None)
            self.var_tscan_state.set('时间扫描中')
            return
        # 进光预检：把单次读数依次喂进去（连采 N 次后出 CV 结论）
        if self.pre['on']:
            self._precheck_feed(cps)
        # ★ 2026-10-24（T4）：记下最近一次读数 —— 验收测试判"会不会饱和 /
        #   是不是太弱"要用它（没有就判"未判定"，不猜）。
        self._last_cps = cps
        self.samples.append((el, cps))
        # ★ rc41：监测/预检没有逐点 nm 字段 → 用最近一次已知波长（监测时波长固定）
        self._peak_update(cps, self._topbar_wl_val)
        if self.monitoring:
            # ★ 2026-10-21：监测曲线（x = 时间，视作"时间无限的时间扫描"）。
            #   mon_rows 与曲线是**同一份数据** —— 导出 CSV/摘要都从它生成，
            #   保证"屏幕上看到的 = 导出得到的"（后端那份 gui_monitor_*.csv
            #   是逐点原始记录，留在输出目录里备查）。
            self.mon_rows.append((el, cps, ev.get('total', 0),
                                  ev.get('peak_bin', 0)))
            # x 轴自适应：超出当前范围就放宽（首段 60 s，之后 max(1.25×, +30 s)）
            if el > self.mon_state.range[1]:
                self.mon_state.range = (0.0, max(el * 1.25, el + 30.0))
            self._curve_add(el, cps, src='mon')
        self.lbl_cps.config(text='%.0f cps' % cps,
                            fg=C_BAD if cps > 1e7 else (C_TEXT2))
        # ★ 2026-10-20：用后端带回的**真实档位**换算采集窗。
        #   以前界面焊死 BWTH=16（1.34218 s），而默认档是 14（0.33554 s）
        #   ⇒ "窗口 / 累计活时间"一律错 4 倍。老后端不带 bwth 时退回缺省档。
        _b = ev.get('bwth')
        try:
            if _b is not None and 0 <= int(_b) <= 19:
                self.cur_bwth = int(_b)
                self.rec_window = BWTH_WINDOW[self.cur_bwth]
        except (TypeError, ValueError):
            pass
        # 采样节奏：监测时看"间隔/采样率"（采集质量判据，别处没有，保留）；
        # 点数/用时删（底部进度条与监测页状态行早有）。
        if self.monitoring:
            if self.last_elapsed is not None and el > self.last_elapsed:
                self.intervals.append(el - self.last_elapsed)
            self.last_elapsed = el
            sub = self._peak_text()
            if self.intervals:
                iv = sum(self.intervals) / len(self.intervals)
                sub += u' · 间隔 %.1f s（%.2f 点/s）' % (iv, 1.0 / iv if iv else 0)
            self.lbl_sub.config(text=sub)
        else:
            self.lbl_sub.config(text=self._peak_text())
        self.last_peak_bin = ev.get('peak_bin', self.last_peak_bin)
        self.last_peak_idx = ev.get('peak_bin_idx', self.last_peak_idx)
        # ★ 2026-10-24（T6）：物理量小字行（CNTS/单 bin 均峰/窗口/累计活时间）已从
        #   顶栏删除 —— 它是"换算说明"不是读数，说明书 §5.5 与 CSV 数据头有。
        self.var_panel.set('　｜　面板对表：Y(光标 bin) = %s　峰值 bin #%s = %d cnts'
                           % (self.cursor_txt,
                              self.last_peak_idx or '?', self.last_peak_bin))

    def _ev_tick(self, ev):
        """波长扫描逐点心跳"""
        # 扫描逐点心跳。优先用结构化字段（2026-09-27 起后端会带）；
        # 老后端只有 msg（'12/51  622.00 nm  16901 cps'）→ 退回解析文本，
        # 这样界面不强依赖后端版本。
        # ★ 2026-10-07：暂停期间后端也发 tick（防客户端"静默 3 秒"误判断开），
        #   但那只是保活心跳，**不能画进曲线**，否则会出现一个假点 + 顶部 cps 跳 0。
        if ev.get('paused'):
            self.var_scan_state.set('已暂停')
            return
        nm, cps = ev.get('nm'), ev.get('cps_net')     # cps_net = 扣本底后（画曲线）
        raw = ev.get('cps')                            # 未扣本底（顶部显示，与单次读数同口径）
        if nm is None or cps is None:
            mt = re.match(r'\s*\d+/\d+\s+([\d.]+)\s+nm\s+(-?[\d.]+)\s+cps',
                          ev.get('msg', ''))
            if mt:
                nm, cps = float(mt.group(1)), float(mt.group(2))
                raw = cps
        if nm is not None and cps is not None:
            # ★ 2026-11-07：带上段号 —— 曲线在段间空隙断开（未测量区间不连线）。
            self._curve_add(nm, cps, seg=ev.get('seg'))
            # ★ 2026-11-09：分段扫描按 tick.seg 跟随当前段（勾选时）
            if ev.get('seg'):
                self._scan_seg_follow(ev.get('seg'))
            # ★ 顶部 cps 也要随扫描实时跳（R4 当时只画了曲线、忘了更新顶部，
            #   结果扫描全程顶部 cps 停在 0，只有曲线在动 —— 2026-09-27 现场发现）。
            show = raw if raw is not None else cps
            self._peak_update(show, nm)
            # ★ 2026-10-24（T6）：扫描每点 nm 喂顶栏「当前 nm」收口
            self._topbar_wl(nm)
            i, n = ev.get('i'), ev.get('n')
            if i is not None and n:
                # ★ rc55：逐点推进底栏（progress 每 10 点才来一次，太粗）
                self._prog_bar_set(i, n)
                self._prog_update('scan', i, n)
            self.lbl_cps.config(text='%.0f cps' % show,
                                fg=C_BAD if show > 1e7 else C_TEXT2)
            # 副行只留峰值（"扫描中 x/N"底部进度条与 var_scan_state 早有）
            self.lbl_sub.config(text=self._peak_text())
        # ★ rc55：正常扫描不再把 当前点/波长/cps 复述进状态行 —— 顶栏有 cps/当前 nm，
        #   底栏进度有 n/N 与已用/剩；状态行只回答"在不在扫"。
        self.var_scan_state.set('扫描中')

    def _ev_scan_paused(self, ev):
        """后端确认已暂停"""
        # ★ 2026-10-07：后端确认已停在某个点之前（按钮态以本地点击为准，这里只更新状态行）
        # ★ 2026-10-22（S2）：按钮（文案+置灰）已移到底部 _apply_task_controls ——
        #   这里只写状态行 + 兜底切 scan_paused 标志，**不碰任何按钮**。
        pos = ev.get('pos') or ''
        self._prog_pause()
        # ★ rc55：暂停细节（仪器不动/数据不丢）已在按钮文案与日志里，状态行从简 ——
        #   否则底栏一行放不下"长状态 + 进度"，必然有一边被裁。
        self.var_scan_state.set('已暂停')
        self._log('扫描已暂停：%s（可点底部「继续」接着跑）' % pos, 'warn')
        if not self.scan_paused:      # 后端先于界面切态时兜底
            self.scan_paused = True

    def _ev_scan_resumed(self, ev):
        """后端确认已继续"""
        self._prog_resume()
        self.var_scan_state.set('已继续')
        self._log('扫描已继续', 'scan')
        if self.scan_paused:
            self.scan_paused = False

    def _ev_scan_done(self, ev):
        """波长扫描结束"""
        self.scan_active = False
        self._scan_busy(False)
        # ★ rc58：事件里的路径来自 daemon（可被假服务端伪造）⇒ 必须限数据目录
        _f = ev.get('file')
        if _f and not _is_within(_f, CSV_DIR):
            self._log('扫描完成事件的文件路径不在数据目录内，已忽略：%s' % _f, 'issue')
            _f = None
        self.scan_state.file = _f
        # ★ 2026-10-23：scan_done 事件 10-23 起自带 start/stop/step/nrec/bwth；
        #   这里再过一遍 _meta_from_done 只为**老后端 / 老数据**兜底（缺的才补，
        #   已有的不会被覆盖）。摘要从此不会再出现「步长 0 nm / BWTH 未记录」。
        self.scan_state.meta = (self._meta_from_done(dict(ev), _f)
                                if _f else dict(ev))
        # ★ 2026-11-09：用逐段统计刷新段视图下拉（续扫/后端补发也能拿到）
        _ss = ev.get('seg_stats') or []
        if _ss:
            self._scan_segs = [{'start': x.get('start'), 'stop': x.get('stop')}
                               for x in _ss]
        self._scan_seg_refresh()
        try:                                   # P3：阶段灯的数据可用性
            if (ev.get('file') and os.path.exists(ev['file'])
                    and (ev.get('points') or 0) > 0):
                self._data_avail['scan'] = True
        except Exception:                      # noqa: BLE001
            pass
        # ★ 2026-10-07：把单色仪真实波长同步回「单色仪与光路」页的输入框。
        #   那个框是可编辑字段，扫描不会自动改它 —— 以前扫完 700 nm 它还显示 500 nm，
        #   导致时间扫描页「用当前波长」拿到过期值。
        # ★ 2026-10-13（fun：「两次扫描之间仪器是否先归到扫描设置的配置」自查）：
        #   「按波长自动换」的扫描结束后，转塔停在新片上，而本页光栅下拉还显示
        #   旧片号 ⇒ 下一次「不换光栅」扫描的"波段↔片号"匹配检查拿旧片号去比，
        #   该报警的可能不报（例：转塔实际在光栅 2、界面还写 1，扫 600~700 会
        #   误判"匹配"）。后端结束时会回读转塔实际位置，这里同步过来。
        # ★ 2026-10-21（P2）：两处各自 set 收敛到 _sync_mono_fields（返回实际
        #   变化了的字段，据此写日志；没变就安静）。
        try:
            _w = ev.get('wl_nm')
            _chg = self._sync_mono_fields(wl=(_w if _w else None),
                                          grating=ev.get('grating'))
        except (ValueError, tk.TclError, AttributeError):
            _chg = []
        if 'wl' in _chg:
            self._log('单色仪当前波长 → %.2f nm（已同步到「单色仪与光路」页）'
                      % float(ev.get('wl_nm')), 'scan')
        if 'grating' in _chg:
            self._log('单色仪转塔当前光栅 → %d（已同步到「单色仪与光路」页）'
                      % int(ev.get('grating')), 'scan')
        self._prog_reset()
        el = _fmt_dur(ev.get('elapsed_s', 0) or 0)
        # ★ 中止 vs 终止（2026-10-07）：文案必须让用户一眼看出数据能不能用
        # ★ 2026-11-12（fun 定口径）：终止 = 数据作废、不保留落盘 —— 文案写"作废"，
        #   不能再暗示"已采点还在文件里"。
        if ev.get('terminated'):
            ab = '（已终止 · 数据作废）'
        elif ev.get('aborted'):
            ab = '（已中止 · 数据保留）'
        else:
            ab = ''
        self._log('═' * 46, 'scan')
        self._log('扫描结束%s：成功 %s 点，失败 %s，跳过 %s，用时 %s'
                  % (ab, ev.get('points'), ev.get('fail'), ev.get('skip'), el),
                  'issue' if ev.get('discarded') else 'ok')
        if ev.get('peak_nm'):
            self._log('峰位 %.2f nm，峰值 %.0f cps（扣暗本底后）'
                      % (ev['peak_nm'], ev.get('peak_cps') or 0), 'ok')
        if ev.get('file'):
            self._log('数据：%s' % ev['file'], 'scan')
        elif ev.get('discarded'):
            self._log('本次数据已作废，未生成文件（不保留落盘）', 'issue')
        # ★ 2026-10-10：双光栅分段扫描要当场说清"这份数据混了两种条件"，
        #   否则后处理的人会把分界处的台阶当成谱线/仪器异常。
        if (ev.get('gr_switch') or 0) > 0:
            if ev.get('gr_switches'):
                self._log('本次为「双光栅分段」扫描（分界 %.1f nm）：文件里含两片光栅的数据，'
                          '以 # [光栅 N] 注释行分段；跨分界的曲线有台阶，'
                          '分界重叠点可用于两段归一化拼接。'
                          % ev['gr_switch'], 'warn')
            else:
                self._log('光栅策略：按波长自动换（分界 %.1f nm），本波段未跨分界，'
                          '全程只用一片。' % ev['gr_switch'], 'scan')
        if ev.get('terminated'):
            _dn = ev.get('discarded_points') or 0
            self._log('已终止：本次数据作废、不保留落盘（%d 点已删除）。'
                      '如果这次测的不代表你要的工况（参数填错/光路被碰/样品变了），'
                      '直接重测即可；想保留已采点请用「中止」。' % _dn, 'issue')
        elif ev.get('aborted'):
            self._log('已中止：文件里只有跑到一半的点。想接着跑就点「↻ 续扫」'
                      '（按文件头参数补测缺的点，写进同一个 CSV），不会丢已采到的数据。', 'warn')
        self._log('═' * 46, 'scan')
        if ev.get('discarded'):
            self.var_scan_state.set('扫描已终止：数据作废，未保留（用时 %s）' % el)
            self._exp_scan = 'insufficient'
        else:
            self.var_scan_state.set('扫描%s：%s 点，峰位 %.2f nm，用时 %s'
                                    % ('已中止' if ev.get('aborted') else '完成',
                                       ev.get('points'), ev.get('peak_nm') or 0, el))
            self._exp_scan = 'ok'
        self._exp_flash_scan = ''
        self._render_export_region()
        self._curve_redraw('scan')
        # ★ 2026-10-22（方案 6.2）：完成后自动导出 B 层三件（默认开；勾选在
        #   扫描页导出区，状态存 gui_prefs.json）。只导"完整跑完"的 ——
        #   中止/终止的数据不完整，导了反而是误导（中止后续扫的那份会有
        #   真正的完成事件，到时一样会触发）。
        #   silent 模式：不弹窗、不抢焦点，任何失败只写日志 —— 绝不能打断
        #   上面的状态推进；外层再兜一层 try 是防 stem 定位出意外。
        try:
            if (self.var_auto_export.get() and not ev.get('aborted')
                    and not ev.get('terminated')):
                self.do_export_bundle('scan', silent=True,
                                      kinds=self._export_kinds(silent=True))
        except Exception as e:                     # noqa: BLE001
            self._log(u'⚠ 自动导出异常（不影响本次扫描结果）：%r' % (e,), 'warn')

    def _ev_tscan_done(self, ev):
        """时间扫描结束"""
        self.tscan_active = False
        self._tscan_busy(False)
        self.tscan_state.meta = dict(ev)
        self._prog_reset()
        el = _fmt_dur(ev.get('elapsed_s', 0) or 0)
        # ★ 中止 vs 终止（2026-10-07）：文案必须让用户一眼看出数据能不能用
        # ★ 2026-11-12（fun 定口径）：终止 = 数据作废、不保留落盘。
        if ev.get('terminated'):
            ab = '（已终止 · 数据作废）'
        elif ev.get('aborted'):
            ab = '（已中止 · 数据保留）'
        else:
            ab = ''
        self._log('═' * 46, 'scan')
        if ev.get('discarded'):
            self.tscan_state.file = None
            self._data_avail['tscan'] = False
            if ev.get('terminated'):
                _dn = ev.get('discarded_points') or 0
                self._log('时间扫描已终止：数据作废、不保留落盘（%d 点已删除）' % _dn,
                          'issue')
                self.var_tscan_state.set('时间扫描已终止：数据作废，未保留')
            else:
                # 后端只在**一个点都没采到**时删文件 —— 说清"没落盘"，
                # 否则用户以为跑完了却找不到 CSV。
                self._log('时间扫描结束%s：一个点都没采到，未生成数据文件'
                          % ab, 'issue')
                self.var_tscan_state.set('时间扫描结束%s：一个点都没采到，未生成数据文件'
                                         % ab)
            self._exp_tscan = 'insufficient'
            self._exp_flash_tscan = ''
            self._render_export_region()
        else:
            # ★ rc58：同 scan_done，事件路径必须限数据目录
            _f = ev.get('file')
            if _f and not _is_within(_f, CSV_DIR):
                self._log('时间扫描完成事件的文件路径不在数据目录内，已忽略：%s'
                          % _f, 'issue')
                _f = None
            self.tscan_state.file = _f
            try:                               # P3：阶段灯的数据可用性
                if (_f and os.path.exists(_f)
                        and (ev.get('points') or 0) > 0):
                    self._data_avail['tscan'] = True
            except Exception:                  # noqa: BLE001
                pass
            self._log('时间扫描完成%s：有效 %s 点，用时 %s'
                      % (ab, ev.get('points'), el), 'ok')
            # ★ 2026-11-11：1~2 点不再删文件（以前直接丢），但必须说清"点太少、
            #   不足以做统计结论" —— 数据保留 ≠ 结论可靠。
            try:
                _np = int(ev.get('points') or 0)
            except (TypeError, ValueError):
                _np = 0
            if 0 < _np < 3 and not ev.get('aborted') and not ev.get('terminated'):
                self._log('只有 %d 点（<3）：数据已保留（文件名带 _incomplete），'
                          '但样本太少，不足以做均值/漂移结论 —— 要下结论请重测'
                          % _np, 'warn')
            self._log('均值 %.0f cps（CV %.2f%%）；首 %.0f → 末 %.0f cps，'
                      '漂移 %+.0f cps（%+.2f%%）；斜率 %+.3f cps/s'
                      % (ev.get('mean') or 0, ev.get('cv') or 0,
                         ev.get('first') or 0, ev.get('last') or 0,
                         ev.get('drift_cps') or 0, ev.get('drift_pct') or 0,
                         ev.get('slope') or 0), 'ok')
            self._log('数据：%s' % (_f or '?'), 'scan')
            self.var_tscan_state.set(
                '时间扫描完成%s：%s 点 · 均值 %.0f cps · CV %.2f%% · 漂移 %+.2f%% · 用时 %s'
                % (ab, ev.get('points'), ev.get('mean') or 0, ev.get('cv') or 0,
                   ev.get('drift_pct') or 0, el))
            self._exp_tscan = 'ok'
            self._exp_flash_tscan = ''
            self._render_export_region()
        # ★ 2026-10-23：这条提醒只在模式 B 下成立 —— 模式 A 的 t=0 有物理意义，
        #   无条件说"不可用于寿命/时间分辨"就是给模式 A 扣帽子。
        if (ev.get('trig_mode') or 'B').strip().upper() == 'B':
            self._log('⚠ 时间轴为模式 B 内部触发，不可用于寿命/时间分辨结论', 'warn')
        self._log('═' * 46, 'scan')
        self._curve_redraw('tscan')

    def _ev_progress(self, ev):
        """进度条（★ rc54：短任务名 n/N；★ rc55：已用 / 剩）。

        底栏一行要塞三键 + 进度条 + 状态行；后端 text（当前 nm/cps/扣本底）
        不塞进来 —— 这些细节在状态行或顶栏读数里已有，不重复。
        辅助任务（基线/标定/快检）没有启动估算 ⇒ 按已完成点的平均速率外推剩余。
        """
        done = ev.get('done', 0)
        # ★ rc57：total=0 是**合法的**（只按时长的时间扫描）——显示层保留 0，
        #   不能 max 成 1（否则出现「10/1」）；进度条改用"已用/估算总时长"。
        total = ev.get('total', 0) or 0
        _what = ev.get('what', '')
        if total > 0:
            self._prog_bar_set(done, total)
        elif (self._prog_t0 is not None and self._prog_what == _what
              and self._prog_est_s > 0):
            self._prog_bar_set(int(self._prog_elapsed()),
                               int(self._prog_est_s))
        self._prog_update(_what, done, total)

    def _ev_baseline(self, ev):
        """暗本底基线（固定波长）测完"""
        self.aux_task = None
        self._prog_reset()
        self._log('暗本底基线：%.0f ± %.0f cps（CV %.1f%%，%d 点）'
                  % (ev['mean'], ev['std'], ev['cv'], ev['n']), 'ok')
        messagebox.showinfo('暗本底基线',
                            '均值 %.0f cps\n标准差 %.0f（CV %.1f%%）\n点数 %d\n\n已存 %s，'
                            '并写入 暗本底基线.json'
                            % (ev['mean'], ev['std'], ev['cv'], ev['n'], ev['file']))
        self._refresh_bg_note(str(self.var_bg.get() or 'none'))

    def _ev_baseline_scan(self, ev):
        """暗本底扫描基线（逐波长）测完"""
        # ★ 2026-10-07 逐波长暗本底基线（fun 提的设计）
        self.aux_task = None
        self._prog_reset()
        if ev.get('terminated'):
            # ★ 2026-10-08：被「终止」时**没有写任何文件**（后端一个字节都没落盘），
            #   这里必须说清楚，否则用户以为基线更新了、继续拿旧基线扣减。
            self._log('暗本底扫描被「终止」：测到的 %d 点作废，'
                      '没有写 暗本底扫描基线.csv（现在文件里还是上一次的基线）'
                      % ev.get('n', 0), 'err')
            self.var_scan_state.set('暗本底扫描已终止：结果作废，'
                                    '暗本底扫描基线.csv 未被改动')
            return
        if ev.get('empty_stop'):
            # ★ 2026-11-03：后端因"连续整点空/连续没采到"停了，同样**一个字节都没写**。
            #   没有这一支的话，下面那段会照着"n 点、均值 X cps"报"已写入"，
            #   用户继续拿旧基线扣减，而以为基线刚更新过。
            self._log('暗本底扫描因连续空读数停止：%d 点作废，'
                      '没有写 暗本底扫描基线.csv（现在文件里还是上一次的基线）'
                      % ev.get('n', 0), 'err')
            self.var_scan_state.set('暗本底扫描停止：连续空读数，'
                                    '暗本底扫描基线.csv 未被改动')
            messagebox.showwarning(
                '暗本底扫描未生成基线',
                '连续几个点整点没有计数（窗口 %.4g s、BWTH=%s）。\n\n'
                '这不是"遮光很好"，而是「没采到」：\n'
                '  · 触发有没有被接受（日志里 ERRS? bit6 = Rate Error）\n'
                '  · MCS 有没有重新上膛（SCAN? 增长但 bin 全空）\n'
                '  · 高压 / 鉴别器阈值是不是在工作点\n'
                '  · AUX1（后面板）→ TRIGGER（前面板）那根 BNC 是否接好\n\n'
                '暗本底扫描基线.csv 保持上一次的内容未改动。'
                % (ev.get('rec_window', 0.0), ev.get('bwth', '?')))
            self._refresh_bg_note(str(self.var_bg.get() or 'none'))
            return
        self._log('暗本底扫描基线：%d 点（%.0f~%.0f nm），均值 %.0f cps'
                  % (ev['n'], ev['wl_min'], ev['wl_max'], ev['mean']),
                  'warn' if ev.get('aborted') else 'ok')
        self._log('已写入 暗本底扫描基线.csv；之后波长扫描把「暗本底」'
                  '选成「扣扫描基线」就会逐点扣它', 'ok')
        self.var_scan_state.set('暗本底扫描基线已就绪（%d 点，%.0f~%.0f nm）'
                                % (ev['n'], ev['wl_min'], ev['wl_max']))
        self._refresh_bg_note(str(self.var_bg.get() or 'none'))
        messagebox.showinfo('暗本底扫描基线',
                            '%d 点，覆盖 %.0f ~ %.0f nm\n均值 %.0f cps\n\n'
                            '已存 暗本底扫描基线.csv\n\n'
                            '之后在「波长扫描」页把「暗本底」选成\n'
                            '「扣扫描基线」，扫描就会按波长逐点扣减。'
                            % (ev['n'], ev['wl_min'], ev['wl_max'], ev['mean']))

    def _ev_hgcheck(self, ev):
        """汞灯特征峰快检结果（★ 2026-10-23）

        ★ 结果与界面**同一份口径**：指标全部由后端 sp_peaks 算好随事件带来，
          界面只负责排版 —— 不在这里重算一遍（重算必有两份口径，迟早对不上）。
        ★ 单独开一个窗口而不是塞进日志：这张表要拿去贴实验记录本，
          日志里会混进时间戳和别的事件，不适合直接抄。
        """
        self.aux_task = None
        self._prog_reset()
        _good = not ev.get('detail') and not ev.get('pre')
        _v = ev.get('verdict') or u'（无结论）'
        self._log(u'汞灯特征峰快检：%s' % _v, 'ok' if _good else 'issue')
        for _d in (ev.get('detail') or []):
            self._log(u'    · %s' % _d, 'warn')
        for _p in (ev.get('pre') or []):
            self._log(u'    · 前置条件 %s' % _p, 'warn')
        if ev.get('file'):
            self._log(u'快检数据：%s' % ev['file'], 'scan')
        if ev.get('report'):
            self._log(u'快检报告：%s（与数据同目录）' % ev['report'], 'scan')
        # ★ P4：把结果收进测试页（光路维度）—— 只存事件带来的事实，不重算
        try:
            _now = time.strftime('%Y-%m-%d %H:%M:%S')
            self._health_hg = dict(
                (k, ev.get(k)) for k in ('verdict', 'detail', 'pre', 'lines',
                                         'bwth', 'span', 'step', 'nrec',
                                         'file', 'report'))
            self._health_hg['ts'] = _now
            self._health_ts['hgcheck'] = _now
        except Exception:                       # noqa: BLE001
            pass
        self._render_health_region()
        self._render_stage_region()
        self._show_hgcheck(ev)

    def _show_hgcheck(self, ev):
        """快检结果窗口（表格 + 结论，等宽字体，可直接复制去记录本）。"""
        _f = lambda v, fmt=u'%s', na=u'—': (
            fmt % v) if v is not None else na      # noqa: E731
        _L = []
        _L.append(u'汞灯特征峰快检　%s' % (ev.get('verdict') or u''))
        _L.append(u'生成时间：%s' % time.strftime('%Y-%m-%d %H:%M:%S'))
        _L.append(u'')
        _L.append(u'%-11s %9s %8s %8s %8s %11s %8s %9s'
                  % (u'标称 nm', u'实测 nm', u'偏差 nm', u'FWHM', u'等效光阑',
                     u'净高 cps', u'SNR', u'显著性'))
        _L.append(u'-' * 82)
        _ar_noted = False
        for m in (ev.get('lines') or []):
            _L.append(u'%-11.2f %9s %8s %8s %8s %11s %8s %9s'
                      % (m.get('nominal') or 0.0,
                         _f(m.get('peak_nm'), u'%.3f'),
                         _f(m.get('delta'), u'%+0.3f'),
                         _f(m.get('fwhm_nm'), u'%.3f'),
                         _f(m.get('slit_um'), u'%.0f µm'),
                         _f(m.get('net'), u'%.0f'),
                         _f(m.get('snr'), u'%.0f'),
                         _f(m.get('signif'), u'%.0fσ')))
            for s in (m.get('issues') or []):
                _L.append(u'      ⚠ ' + s)
            if m.get('order'):
                _L.append(u'      ⓘ ' + m['order'])
            # ★ 2026-10-23：红外段参考线是 Ar I，不是 Hg —— 标称列不敢加后缀
            #   （会破等宽对齐），在这里补一条一次性说明。
            if m.get('band') == 'nir' and not _ar_noted:
                _ar_noted = True
                _L.append(u'      ⓘ 以上近红外段参考线为 Ar I，只在汞氩混合灯里'
                          u'存在；纯汞灯下未检出不算光路故障。')
                _L.append(u'        PMT(R928) 在此只剩 1~3% 灵敏度 ⇒ 强度只与'
                          u'同灯同时段比，不与紫外/可见段比。')
                _L.append(u'        本段鬼峰多（如 435.83×2 → 871.7 nm），'
                          u'另见的强峰先查阶次再当谱线。')
        _L.append(u'')
        if ev.get('pre'):
            _L.append(u'前置条件（不满足也没拦，结果按"这一项不可信"读）：')
            for p in ev['pre']:
                _L.append(u'  ⚠ ' + p)
            _L.append(u'')
        if ev.get('detail'):
            _L.append(u'不达标项：')
            for d in ev['detail']:
                _L.append(u'  · ' + d)
            _L.append(u'')
        _L.append(u'口径：σ = √(cps/窗口)（泊松）；'
                  u'显著性 = 净峰高/σ（峰是不是真的）；'
                  u'SNR = 净峰高/本底（比背景亮多少倍）。')
        _L.append(u'      等效光阑 = FWHM ÷ 倒线色散 → µm，'
                  u'它不等于出口缝的物理宽度，只便于横向比较。')
        _L.append(u'      峰位不确定度 = 半步长 ±%.3f nm。' % (ev.get('step', 0) / 2.0))
        if ev.get('file'):
            _L.append(u'')
            _L.append(u'数据 %s' % ev['file'])
        if ev.get('report'):
            _L.append(u'报告 %s（与数据同目录，纯文本可直接贴记录本）' % ev['report'])

        win = tk.Toplevel(self.root)
        win.title(u'汞灯特征峰快检')
        win.configure(bg=C_BG)
        try:
            win.transient(self.root)
        except Exception:                           # noqa: BLE001
            pass
        _good = not ev.get('detail') and not ev.get('pre')
        # 结论一眼可见：整块结论色 = 结果好坏（与日志色系一致：绿 ok / 红 err）
        tk.Label(win, text=ev.get('verdict') or u'',
                 bg=C_CARD, fg=(C_OK if _good else C_ERR),
                 font=F_BODY_B, wraplength=760, justify='left',
                 bd=1, relief='solid').pack(fill='x', padx=10, pady=(10, 6))
        body = tk.Frame(win, bg=C_BG)
        body.pack(fill='both', expand=True, padx=10)
        txt = tk.Text(body, width=96, height=22, font=F_MONO, bg=C_CARD,
                      fg=C_TEXT, relief='solid', bd=1, wrap='none')
        sb = ttk.Scrollbar(body, command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        txt.pack(side='left', fill='both', expand=True)
        txt.insert('1.0', u'\n'.join(_L))
        txt.configure(state='disabled')
        _bar = tk.Frame(win, bg=C_BG)
        _bar.pack(fill='x', padx=10, pady=(6, 10))
        tk.Button(_bar, text=u'复制全文', font=F_BTN, bg=C_CARD,
                  activebackground=C_HOVER,
                  command=lambda: self._copy_text(u'\n'.join(_L))).pack(
                      side='left')
        tk.Button(_bar, text=u'关闭', font=F_BTN, bg=C_CARD,
                  activebackground=C_HOVER,
                  command=win.destroy).pack(side='right')
        win.geometry('820x520')
        try:
            win.lift()
        except Exception:                           # noqa: BLE001
            pass

    def _copy_text(self, s):
        """把文本放进剪贴板（失败只提示，不炸）。"""
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(s)
            self._log(u'快检报告已复制到剪贴板', 'ok')
        except Exception as e:                      # noqa: BLE001
            self._log(u'复制失败：%r（可手动选中复制）' % (e,), 'warn')

    def _ev_wlcal(self, ev):
        """波长标定结果"""
        self.aux_task = None
        self._prog_reset()
        msg = ('标称 %.4f nm\n实测峰位 %.4f nm\n峰计数 %.0f cps（背景 %.0f）\n'
               '偏差 Δ = %+.4f nm\n\n修正：要测 %.2f nm 就设 %.2f nm\n\n数据 %s'
               % (ev['nominal'], ev['peak_nm'], ev['peak_cps'], ev['bg'],
                  ev['delta'], ev['nominal'], ev['nominal'] - ev['delta'], ev['file']))
        if not ev.get('trusted'):
            msg = '⚠ 峰位落在扫描边界，可信度低，建议加宽范围重扫\n\n' + msg
        self._log('波长标定：峰位 %.4f nm，Δ = %+.4f nm'
                  % (ev['peak_nm'], ev['delta']), 'ok' if ev.get('trusted') else 'issue')
        messagebox.showinfo('波长标定结果', msg)

    def _ev_status(self, ev):
        """连接/高压状态

        ★ 2026-10-21（P4）：只把事实存进快照 + 触发渲染，不再自己拼文案
          configure —— 口径（含单色仪 USB 假死单独一档、高压灯判据）
          在 sp_uistate.render_sr_state_region。
        """
        self._stat_sr430 = bool(ev.get('sr430'))
        _was_sham = self._stat_sham
        self._stat_sham = bool(ev.get('sham'))
        self._stat_sham_err = '' if ev.get('sham') else (ev.get('sham_err') or '')
        # ★ 2026-10-24（连接开关 P2）：连接中 / 断开前高压 / 是否手动断开
        self._stat_connecting = bool(ev.get('connecting'))
        self._stat_connect_stage = ev.get('connect_stage')
        self._stat_sr430_err = ev.get('sr430_err')
        # rc52：单色仪断了 ⇒ 能力快照作废（重连时会重新探测）
        if not self._stat_sham and self._mono_caps is not None:
            self._mono_caps = None
            self._render_mono_caps()
        self._stat_hv_at_disconnect = ev.get('hv_at_disconnect')
        self._stat_disconnected = bool(ev.get('disconnected'))
        # ★ 2026-10-22：hv 可能是 None（AUX2? 读失败）—— 原样存，不再默认 0；
        #   hv_known 置位表示"后端报告过高压状态"（读失败也是报告）。
        self._sr_hv = ev.get('hv')
        self._sr_hv_known = True
        self._render_sr_state_region()
        self._render_topbar_region()     # 高压读数/仪器断开退场随 status 立刻更新
        self._render_instr_switch()      # ★ P2：连接中/已连接/断开 + 高压提示
        # ★ 2026-11-02：单色仪刚连上 ⇒ 读一次实际状态回填「单色仪与光路」页。
        #   以前只有 mono_caps 摘要，四个输入框和摆镜下拉停在默认值；掉电/重插后
        #   实际摆镜可能已是 0，界面却显示 1（扫描前置检查再拒绝，看着像"没道理"）。
        if self._stat_sham and not _was_sham and not self.closing:
            self.root.after(300, lambda: self.send('mono:state'))
        # 连上后自动读一次 SR430 配置，让面板直接显示真实值（只做一次）
        if ev['sr430'] and not self.sr_shown and not self.closing:
            self.root.after(300, lambda: self.send('sr430:read'))

    def _own_req(self, ev):
        """事件是否属于本界面发出的请求；无 req_id 时沿用旧按命令名口径。"""
        rid = ev.get('req_id')
        if rid is None:
            return True
        return rid in self._own_reqs

    def _finish_own_req(self, ev, head=''):
        """本请求的终态：按请求身份复位忙态并清掉登记，别人的事件不碰。"""
        rid = ev.get('req_id')
        if rid is not None:
            head = self._own_reqs.pop(rid, head)
        _cmd = head or (ev.get('cmd') or '')
        self._consume_cmd_result(ev, _cmd)
        self._on_cmd_end(_cmd)

    def _consume_cmd_result(self, ev, cmd=''):
        """消费 daemon 的同一份命令结果（P0-03）。

        task_state 终态与 cmd_end 都带 result；谁先到谁消费，随后请求 ID
        已清除，另一条不会再重复处理。以前只看终态事件却丢掉 result，
        随后 cmd_end 又因 req_id 被清掉而忽略 → 业务结果在 GUI 侧丢失。
        """
        res = ev.get('result')
        if not isinstance(res, dict):
            return
        self._last_cmd_result = res
        _head = (cmd or '').split(':', 1)[0].strip().lower()
        _why = res.get('reason') or ((res.get('summary') or {}).get('why')
                                     if isinstance(res.get('summary'), dict) else '') or ''
        if res.get('stage') == 'exception' or res.get('succeeded') is False:
            self._log('✗ 命令未成功：%s%s'
                      % (_head or '?', ('（%s）' % _why) if _why else ''), 'warn')
        elif res.get('succeeded') is None:
            self._log('… 命令结果未判定：%s%s'
                      % (_head or '?', ('（%s）' % _why) if _why else ''), 'warn')

    def _ev_cmd_end(self, ev):
        """后端某条命令跑完（兜底复位，但先核对请求身份，P1-05）"""
        if not self._own_req(ev):
            return
        self._finish_own_req(ev)

    def _ev_cmd_rejected(self, ev):
        """命令未被受理（队列满 / 关闭中 / 发布不一致）→ 复位界面忙态。"""
        if not self._own_req(ev):
            return
        _c = ev.get('cmd') or ''
        self._log('✗ 命令未受理：%s（%s）→ 界面已复位，请稍后重试'
                  % (_c, ev.get('msg') or ev.get('reason') or ''), 'warn')
        self._finish_own_req(ev, _c)

    def _ev_task_state(self, ev):
        """任务状态迁移：本请求的终态才复位；暂停仍由 scan_paused 权威驱动。"""
        _st = ev.get('state')
        if _st not in ('accepted', 'running', 'paused', 'completed', 'failed',
                       'aborted', 'terminated', 'rejected'):
            return
        if not self._own_req(ev):
            return
        self._task_state = _st
        _tid = ev.get('task_id')
        if _st in ('accepted', 'running', 'paused'):
            if _tid is not None:
                self._active_task_id = _tid
        elif _tid is not None and _tid == getattr(self, '_active_task_id', None):
            self._active_task_id = None
        if _st in ('completed', 'failed', 'aborted', 'terminated', 'rejected'):
            self._finish_own_req(ev)

    def _ev_control_state(self, ev):
        """暂停/继续只是请求已收到；真正 paused 等 Worker 闸门事件。"""
        self._log('%s（等待任务到检查点）' % (ev.get('msg') or ev.get('control') or ''),
                  'dev')

    def _ev_business_summary(self, ev):
        """业务命令的结论（business_summary，rc45 P1-01）。不进自检汇总口径。

        业务失败 / 未判定 / 数据质量需复核照实写一行；完成的正常结果已有
        cmd_end 的 result 处理（_consume_cmd_result），这里不重复写"成功"。
        """
        _ok = ev.get('ok')
        _why = ev.get('why') or ''
        if _ok is False:
            self._log('✗ 业务结果：未成功%s'
                      % (('（%s）' % _why) if _why else ''), 'warn')
        elif _ok is None:
            self._log('… 业务结果未判定%s'
                      % (('（%s）' % _why) if _why else ''), 'warn')
        _qf = ev.get('quality_flags')
        if isinstance(_qf, dict) and _qf.get('quality_ok') is False:
            _parts = []
            if _qf.get('all_saturated'):
                _parts.append(u'全部测量点饱和')
            elif _qf.get('saturated_n'):
                _parts.append(u'饱和 %d 点' % int(_qf.get('saturated_n') or 0))
            if _qf.get('partial_nrec_n'):
                _parts.append(u'累计不足 %d 点' % int(_qf.get('partial_nrec_n') or 0))
            if _qf.get('all_zero'):
                _parts.append(u'全部零计数')
            if _qf.get('round_discarded'):
                _parts.append(u'本轮数据已作废')
            self._log(u'⚠ 数据质量需复核：%s —— 原始数据已保存，定量分析前请先筛选'
                      % (u'、'.join(_parts) or u'见质量标记'), 'warn')

    def _ev_task_snapshot(self, ev):
        """后端权威任务快照（rc45 P1-01 / rc46 P1 重连恢复）。

        恢复的不仅是布尔位：任务/暂停/监测态 + 实际进度（tick/progress 的 i/n）
        + 当前数据文件 + 辅助任务名（波长标定/暗本底/快检…）都按后端事实恢复。
        """
        _rid = ev.get('req_id')
        if _rid is not None:
            self._own_reqs.pop(_rid, None)
        _st = ev.get('state')
        _cmd = ev.get('cmd') or ''
        _verb = (_cmd.split(':', 1)[0] or '').strip().lower()
        _active = bool(ev.get('task_running')) or _st in ('accepted', 'running', 'paused')
        _progress = ev.get('progress') if isinstance(ev.get('progress'), dict) else None
        _data_file = ev.get('data_file')
        _extra = ''
        _pi = _pn = None
        if _progress:
            try:
                _pi = int(_progress.get('i')) if _progress.get('i') is not None else None
                _pn = int(_progress.get('n')) if _progress.get('n') is not None else None
            except (TypeError, ValueError):
                _pi = _pn = None
            if _pi is not None and _pn:
                _extra += u' %d/%d' % (_pi, _pn)
                if _progress.get('nm') is not None:
                    try:
                        _extra += u' %.2f nm' % float(_progress['nm'])
                    except (TypeError, ValueError):
                        pass
            elif _progress.get('done') is not None and _progress.get('total'):
                _extra += u' %s/%s' % (_progress.get('done'), _progress.get('total'))
        if _data_file:
            _extra += u'  文件：%s' % os.path.basename(str(_data_file))
        _AUX_MAP = {'wlcal': u'波长标定', 'darkbase': u'暗本底基线',
                    'darkscan': u'暗本底扫描基线', 'hgcheck': u'汞灯特征峰快检',
                    'discscan': u'鉴别器阈值扫描', 'accept': u'验收测试'}
        if _active:
            self._task_state = _st or 'running'
            if ev.get('task_id') is not None:
                self._active_task_id = ev.get('task_id')
            self._log('重连恢复：后端任务仍在进行（%s，task #%s%s）%s'
                      % (_verb or '?', ev.get('task_id'),
                         u'，已暂停' if ev.get('paused') else '', _extra), 'warn')
            if _verb == 'scan':
                if not self.scan_active:
                    self.scan_active = True
                    self.scan_paused = bool(ev.get('paused')) or _st == 'paused'
                    try:
                        self._scan_busy(True)
                    except Exception:            # noqa: BLE001
                        pass
                self.var_scan_state.set(
                    u'后端仍有扫描任务在跑（已按后端快照恢复状态）%s' % _extra)
                if _pi is not None and _pn:
                    try:
                        self._prog_start('scan', 0.0)
                        self._prog_update('scan', _pi, _pn)
                    except Exception:            # noqa: BLE001
                        pass
            elif _verb == 'tscan':
                if not self.tscan_active:
                    self.tscan_active = True
                    self.tscan_paused = bool(ev.get('paused')) or _st == 'paused'
                    try:
                        self._tscan_busy(True)
                    except Exception:            # noqa: BLE001
                        pass
                self.var_tscan_state.set(
                    u'后端仍有时间扫描任务在跑（已按后端快照恢复状态）%s' % _extra)
                if _pi is not None and _pn:
                    try:
                        self._prog_start('tscan', 0.0)
                        self._prog_update('tscan', _pi, _pn)
                    except Exception:            # noqa: BLE001
                        pass
            elif _verb in _AUX_MAP:
                self.aux_task = _AUX_MAP[_verb]
                self._log('重连恢复：后端「%s」任务仍在进行%s'
                          % (self.aux_task, _extra), 'warn')
        else:
            self._active_task_id = None
            # 后端没有活动任务：清掉可能残留的忙态（例如界面曾误以为在扫）
            if self.scan_active:
                self.scan_active = False
                self.scan_paused = False
                try:
                    self._scan_busy(False)
                except Exception:                # noqa: BLE001
                    pass
            if self.tscan_active:
                self.tscan_active = False
                self.tscan_paused = False
                try:
                    self._tscan_busy(False)
                except Exception:                # noqa: BLE001
                    pass
            if self.aux_task:
                self.aux_task = None
                try:
                    self._prog_reset()
                except Exception:                # noqa: BLE001
                    pass
        _mon = bool(ev.get('monitoring'))
        if _mon and not self.monitoring:
            self.monitoring = True
            self._mon_pending = False
            try:
                self._mon_ui(True)
            except Exception:                    # noqa: BLE001
                pass
            self._log('重连恢复：后端光路监测仍在运行', 'warn')
        elif not _mon and self.monitoring:
            self.monitoring = False
            self._mon_pending = False
            try:
                self._mon_ui(False)
            except Exception:                    # noqa: BLE001
                pass
        try:
            self._apply_busy_ui()
            self._apply_task_controls()
        except Exception:                        # noqa: BLE001
            pass

    def _ev_mono_caps(self, ev):
        """单色仪能力快照（rc52）：连接时后端只读探测一次。

        ★ 2026-11-02：快照里的出口摆镜 port 是**实测位置**，顺手同步到
          「单色仪与光路」页的下拉 —— 掉电回落 0 时用户一打开界面就能看见，
          不必先点一次「单色仪状态」。
        """
        self._mono_caps = ev.get('caps') or None
        self._render_mono_caps()
        try:
            _fo = ((self._mono_caps or {}).get('flippers') or {})
            _it = _fo.get('2') or _fo.get(2) or {}
            if _it.get('port') is not None:
                self._sync_mono_fields(flipper=_it.get('port'))
        except (AttributeError, TypeError, ValueError, tk.TclError):
            pass

    def _render_mono_caps(self):
        lb = getattr(self, 'lbl_caps_summary', None)
        if lb is None:
            return
        try:
            txt, fg = sp_uistate.render_mono_caps(self._mono_caps)
            lb.config(text=txt, fg=fg)
        except Exception:                    # noqa: BLE001  控件未建好/关窗中
            pass

    def _ev_mono(self, ev):
        """单色仪当前状态（`mono:state` 只读回报）→ 同步到「单色仪与光路」页的输入框。

        ★ 2026-10-20：这条事件**早就存在但界面一直没接**（分派表对账时发现的）——
          后端读回光栅/波长/滤光片/入缝/摆镜，GUI 只拿到那条人读日志行，
          「单色仪与光路」页的四个框不会被刷新。脚本/控制台发 mono:state 时，
          界面上的值就与仪器实际值脱节了（和 scan_done 同步 var_wl/var_gr 同一目的）。
        ★ 2026-10-21（P2）：四处各自 set 收敛到 _sync_mono_fields。
        """
        try:
            wl, gr = ev.get('wl'), ev.get('grating')
            fl, sl = ev.get('filter'), ev.get('slit')
            _f = ev.get('flipper')
            self._sync_mono_fields(wl=wl, grating=gr, filter=fl, slit=sl,
                                   flipper=_f)
            self._log('单色仪状态已同步到本页：光栅 %s ｜ %s nm ｜ 滤光片 %s ｜ 入缝 %s µm ｜ 摆镜 %s'
                      % (gr, wl, fl, sl, '—（读取失败）' if _f is None else _f),
                      'scan')
        except (TypeError, ValueError, tk.TclError, AttributeError):
            pass

    def _ev_done(self, ev):
        """后端进程级通知（目前只有 lock-busy）"""
        if ev.get('cmd') == 'lock-busy':
            self._log('后端因"已有实例在运行"退出 —— 关掉刚才那个窗口后再启动', 'issue')
            messagebox.showwarning(
                '仪器已被占用',
                '检测到另一个程序正在使用这台仪器。\n\n'
                '同一台仪器只能被一个程序连接，请：\n'
                '1. 先关闭另一个图形界面 / 控制台窗口\n'
                '2. 再重新启动本程序\n\n'
                '（另一个程序若已异常退出，直接重启本程序即可，失效锁会自动清理）')
    def _on_cmd_end(self, cmd):
        """后端某条命令跑完了 → 兜底复位界面忙碌态（★ 2026-10-08）。

        为什么必须有它（fun 现场反馈："点了终止没反应，界面像卡在扫描里"）：
          长任务有若干**提前 return 的分支不发 `*_done` 事件** —— 前置条件不满足、
          续扫文件被拒、准备阶段就被中止/终止、BWTH 设不进去、点数太少……
          这些分支只打日志就返回。而界面把"扫描中"这个状态**只挂在
          scan_done / tscan_done 上** ⇒ 命中这些分支后，界面永远停在
          「扫描中」：开始按钮灰着、点「终止」还会弹确认框但后端根本没有任务可终止。
          后端每条命令结束都会发 `cmd_end`（收尾的权威信号），用它兜底即可。

        ⚠️ 只在"还没等到完成事件"时才复位 —— 正常结束时 scan_done 先到，
           这里看到的 scan_active 已经是 False，不会重复动。
        """
        # ★ P4：测试命令如果没等到 summary（前置条件不满足直接 return），
        #   别让 _health_active 永远挂着；清掉并接着跑队列里的下一条。
        _head0 = (cmd or '').split(':', 1)[0].strip().lower()
        if self._health_active and _head0 == self._health_active:
            _k = self._health_active
            self._health_active = None
            self._health_ts[_k] = ''
            self._log(u'★ 测试命令「%s」结束但没有汇总事件 → 本次未完成'
                      u'（原因看日志里的红/橙提示）' % _k, 'warn')
            if self._health_queue:
                self._health_next()
            else:
                self._render_health_region()
            self._render_stage_region()
        head = (cmd.split(':', 1)[0] or '').strip().lower()
        if head == 'scan' and self.scan_active:
            self.scan_active = False
            self.scan_paused = False
            # ★ rc57：早退路径没有 *_done 事件，计时也必须在这里停 ——
            #   否则状态写「已复位」，底部还在每秒刷「用/剩」。
            self._prog_reset()
            try:
                self._scan_busy(False)
            except Exception:                # noqa: BLE001
                pass
            self.var_scan_state.set('后端已结束这条命令，但没有回报完成事件 → '
                                    '界面已复位（多半是前置条件不满足直接返回了）')
            self._log('★ 后端结束了扫描命令却没有完成事件 → 界面已从「扫描中」复位。'
                      '原因看后端最后那条红/橙提示（例如"需要 SR430 与单色仪都在线"）。',
                      'warn')
        elif head == 'tscan' and self.tscan_active:
            self.tscan_active = False
            self.tscan_paused = False
            self._prog_reset()               # ★ rc57：同 scan，早退也要停表
            try:
                self._tscan_busy(False)
            except Exception:                # noqa: BLE001
                pass
            self.var_tscan_state.set('后端已结束这条命令，但没有回报完成事件 → 界面已复位')
            self._log('★ 后端结束了时间扫描命令却没有完成事件 → 界面已复位。', 'warn')
        elif head in ('darkbase', 'darkscan', 'wlcal', 'hgcheck',
                      'discscan') and self.aux_task:
            # ★ 2026-10-09：辅助任务（暗本底基线 / 暗本底扫描 / 波长标定）同样会
            #   在前置条件不满足时**只打日志就 return**，不发 *_done 事件。
            #   界面若不复位，就会一直以为"正在测暗本底"，而且挡住后续所有启动。
            # ★ 2026-10-23 加 'hgcheck'：特征峰快检同样会在"监测在跑 / 仪器不在线 /
            #   参数格式错"时直接 return，那时一个事件都不会发过来。
            name = self.aux_task
            self.aux_task = None
            self._prog_reset()
            self.var_scan_state.set('后端已结束这条命令，但没有回报结果 → 界面已复位')
            self._log('★ 后端结束了「%s」却没有结果事件 → 界面已复位。'
                      '原因看后端最后那条红/橙提示（例如"需要 SR430 与单色仪都在线"）。'
                      % name, 'warn')
            self._apply_busy_ui()
        elif head == 'once' and self.pre.get('on'):
            # ★ 2026-10-21：once 的 cmd_end **不一定意味着失败**。成功路径上，
            #   第 N 次读数的 sample 事件会顺手发出第 N+1 次 once（_precheck_feed），
            #   而 daemon 单线程串行 ⇒ sample 排在 cmd_end 前面 ⇒ 老判据
            #   "pre['on'] 就复位"会在第 1 次读数后就把预检打断（只剩一次读数、
            #   永远算不出 CV，还报一句"没有结果事件"）。
            #   新判据：这次 cmd_end 之前**收到过读数**（_pre_live>0）就只是结账；
            #   没收过 ⇒ 这次 once 真的失败了（读数失败不发 sample）才复位。
            if self._pre_live > 0:
                self._pre_live -= 1
                return
            self.pre = {'on': False, 'left': 0, 'vals': []}
            self.var_scan_state.set('后端结束了「进光预检」却没有结果 → 界面已复位')
            self._log('★ 后端结束了「进光预检」却没有结果事件 → 界面已复位。'
                      '原因看后端最后那条红/橙提示（例如"读数失败"）。', 'warn')
            self._apply_busy_ui()
        elif head == 'mon' and self._mon_pending:
            # ★★ 2026-10-21（"监测开了关不了"的根因修法）：判据是
            #   **还没收到启动确认**（_mon_pending），不再是 self.monitoring ——
            #   mon:start 成功时 monitoring 也是 True，拿它当判据就会把
            #   "成功后的 cmd_end"当失败 ⇒ 假复位：后端线程还在跑、按钮却回到
            #   开始态，再点只会收到"监测已在运行"，扫描还被它挡着。
            #   正常路径上后端起线程后**先发 {'t':'mon'} 再发 cmd_end**（同一
            #   socket 顺序 emit），_ev_mon 会清掉 _mon_pending ⇒ 这里不触发。
            #   只有"启动失败"（或老后端不发 mon 事件）才走到这里 ⇒ 复位兜底。
            #   ★ `_mon_pending` 也必须一起清：它和 monitoring 是同一个不变式的
            #     两半（"没在监测 ⇔ 没有待确认的启动"）。只清一半会留下
            #     "monitoring=False 但 pending=True"的幽灵态 —— 下次点开始虽然
            #     会重新置位，但这期间任何以 _mon_pending 为判据的逻辑都会读错。
            self.monitoring = False
            self._mon_pending = False
            self._mon_ui(False)
            self._log('★ 后端结束了「光路监测」启动却没有确认事件 → 界面已复位。'
                      '原因看后端最后那条红/橙提示（例如"SR430 未连接"）。', 'warn')

    # ---------- 日志（分级 / 过滤 / 搜索 / 上限 / 导出）----------
    @staticmethod
    def _log_guess_level(msg):
        """按内容推断日志级别（★ 2026-10-07 fun 重整语义）。

        fun 定的三档语义（界面上只看颜色，必须一眼分清）：
          **绿 ok**   = 成功 / 正常完成
          **橙 warn** = 警告，但**不影响正常使用**（用户知道一下就行）
          **红 err**  = 影响正确结果、或有危险（数据不可信 / 会损坏仪器 / 判读会错）
        另有 info（普通信息，灰）/ scan（进度，蓝）/ dev（调试，浅灰）。

        ★ 修的 bug：原来先判 `⚠` 再判 `✗`/`失败`，于是像
          "★ 遮光基线**不平**…无法用于扣减" 这种既是警告又明确说
          "结果不可信" 的消息，会因为带 ⚠ 而被打成**橙色**——
          **危险信息被降级成了一般警告**。现在改成"危险关键词优先"。
        """
        # ---- 第 1 档：危险（红）—— 出现即说明数据/结论已不成立或仪器可能受损 ----
        # 这些词的共同点：**数据不可信** 或 **有硬件风险**。
        danger = (
            # 数据不可信 / 结论不成立
            '不可信', '不能信', '无法用于', '作废', '不能用', '不可用', '不可比',
            '会出错', '结果不成立', '拿它扣', '不可靠',
            # 丢数据
            '数据不足', '未生成', '已丢弃', '作废未落盘', '不会丢已采',
            # 硬件风险 / 超限
            '有危险', '损坏', '烧', '超限', '超过平台区', '超过上限', '上限',
            # 采集中断（拿不到数据）
            '读不到计数', '读数失败', '没有任务在跑',
        )
        if any(k in msg for k in danger):
            return 'err'
        # ✗ 是明确的失败标记，优先级高于 ⚠（"⚠ xxx ✗"这种混写要判红）
        if '✗' in msg:
            return 'err'
        # ---- 第 2 档：成功（绿）----
        if '✅' in msg:
            return 'ok'
        # ---- 第 3 档：一般警告（橙）—— ⚠ 是显式警告标记 ----
        #   ⚠ 要排在"失败/异常"**前面**：像"⚠ 单色仪保活失败"这种是
        #   运维提示（休眠风险），用户知道一下就行，不必当成数据不可信。
        if '⚠' in msg:
            return 'warn'
        # ---- 第 4 档：其余按用词推断 ----
        if '失败' in msg or '异常' in msg or '错误' in msg:
            return 'err'
        if '成功' in msg or '完成' in msg or '通过' in msg:
            return 'ok'
        # ★ 操作/运维提示一律橙：这些不影响判读，用户知道一下就行
        for k in ('建议', '注意', '请先', '确认', '当前没有', '小时前测',
                  '别同时', '等它结束'):
            if k in msg:
                return 'warn'
        if '▶' in msg or msg.startswith('  '):
            return 'scan'
        if '★' in msg:
            # 带 ★ 但没命中上面任何档：需要注意但不影响用 ⇒ 橙
            return 'warn'
        return 'info'

    def _log_pass(self, level):
        """该级别当前是否显示（控件尚未建好时默认放行）。"""
        lf = getattr(self, 'log_filter', None)
        if not lf or level not in lf:
            return True
        return bool(lf[level].get())

    def _log(self, msg, tag=None):
        """写一行日志，格式 `[HH:MM:SS] 消息`，时间戳单独浅灰着色。

        tag 兼容旧调用：'issue' → err；也可直接传级别名（info/ok/warn/err/scan/dev）。
        其它情况按内容自动分级。
        """
        if tag in LOG_LEVEL_NAMES:
            level = tag
        elif tag == 'issue':
            level = 'err'
        else:
            level = self._log_guess_level(msg)
        ts = time.strftime('%H:%M:%S')
        self.log_lines.append((ts, level, msg))
        if len(self.log_lines) > LOG_MAX_LINES:
            del self.log_lines[:len(self.log_lines) - LOG_MAX_LINES]
            self._log_render()            # 丢过行 → 整体重画
            return
        if not self._log_pass(level):
            return                        # 该级别被过滤：只留缓冲，不上屏
        self.text.insert('end', '[%s] ' % ts, ('ts',))
        self.text.insert('end', '%s\n' % msg, (level,))
        if self.var_search.get().strip():
            self._log_search()
        if self.var_autoscroll.get():
            self.text.see('end')

    def _log_render(self):
        """按当前过滤条件重画全部日志（级别勾选变化 / 丢行时调用）。"""
        self.text.delete('1.0', 'end')
        for ts, level, msg in self.log_lines:
            if not self._log_pass(level):
                continue
            self.text.insert('end', '[%s] ' % ts, ('ts',))
            self.text.insert('end', '%s\n' % msg, (level,))
        self._log_search()
        if self.var_autoscroll.get():
            self.text.see('end')

    def _log_apply_filter(self):
        """级别复选框变化 → 重画。"""
        self._log_render()

    def _log_show_dev(self):
        """把"细节"级临时展开（自检报错时用，否则异常明细被过滤掉看不见）。"""
        lf = getattr(self, 'log_filter', None)
        if lf and 'dev' in lf and not lf['dev'].get():
            lf['dev'].set(True)
            self._log_render()

    def _log_search(self):
        """关键字搜索：命中处加 'hl' 底色，并跳到第一个命中。"""
        self.text.tag_remove('hl', '1.0', 'end')
        kw = self.var_search.get().strip()
        if not kw:
            return
        pos, first = '1.0', None
        while True:
            pos = self.text.search(kw, pos, stopindex='end', nocase=True)
            if not pos:
                break
            end = '%s+%dc' % (pos, len(kw))
            self.text.tag_add('hl', pos, end)
            if first is None:
                first = pos
            pos = end
        if first:
            self.text.see(first)

    def _log_clear(self):
        """清空日志（内存缓冲一并清掉）。"""
        self.log_lines = []
        self.text.delete('1.0', 'end')

    def _log_export(self):
        """导出日志（UTF-8，含被过滤隐藏的级别，带级别标签）。"""
        # ★ 2026-10-20：秒级时间戳（分钟级在同一分钟内导出两次会撞名）
        default = 'spectro_log_%s.txt' % time.strftime('%Y%m%d_%H%M%S')
        path = filedialog.asksaveasfilename(
            title='导出日志', defaultextension='.txt', initialfile=default,
            filetypes=[('文本文件', '*.txt'), ('日志文件', '*.log'),
                       ('所有文件', '*.*')])
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write('# 光谱仪控制台日志\n')
                f.write('# 导出时间 %s\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
                f.write('# 共 %d 行（含当前被过滤隐藏的级别）\n\n'
                        % len(self.log_lines))
                for ts, level, msg in self.log_lines:
                    f.write('[%s] %-5s %s\n' % (ts, level, msg))
        except OSError as e:
            messagebox.showerror('导出失败', '%r' % e)
            return
        self._log('日志已导出：%s（%d 行）' % (path, len(self.log_lines)), 'ok')

    # ---------- 按钮回调 ----------
    def _on_instr_toggle(self):
        """仪器连接开关：ON → connect；OFF → disconnect（不动高压，先确认）。"""
        want = bool(self.var_instr_on.get())
        if want:
            self.do_connect()
            if self.sock is None:
                # 服务都没起来 ⇒ 开关不能停在"开"（实际没连上任何东西）
                self._sync_instr_switch()
            return
        # OFF：当前/断开前高压仍在时先确认 —— 只提示，不会归零（fun 定）
        _hv = getattr(self, '_sr_hv', None)
        if _hv is None or abs(_hv) <= 20:
            _hv = getattr(self, '_stat_hv_at_disconnect', None)
        if _hv is not None and abs(_hv) > 20:
            if not messagebox.askokcancel(
                    '断开仪器',
                    '本次只断开连接，不会归零高压。\n\n'
                    '当前/断开前高压约 %.0f V。断开后程序无法再归零，\n'
                    '请按面板确认并按需人工归零。\n\n继续断开？' % _hv):
                self._sync_instr_switch()
                return
        self.send('disconnect')

    def _on_retry_missing(self):
        """部分连接：只重连缺的那台，不动已连好的。"""
        if self._link_on is not True:
            self.do_connect()
            return
        if self._stat_sr430 and not self._stat_sham:
            self._log(u'只重连单色仪（SR430 保持连接）…', 'scan')
            self.send('connect:mono')
        elif self._stat_sham and not self._stat_sr430:
            self._log(u'只重连 SR430（单色仪保持连接）…', 'scan')
            self.send('connect:sr430')
        else:
            self._log(u'两台都已连接或都未连接 —— 不需要「重试缺失」', 'warn')

    def _sync_instr_switch(self):
        """把开关变量同步成**实际**连接态（连接失败/取消时纠偏）。"""
        _on = bool(getattr(self, '_stat_sr430', False)
                   or getattr(self, '_stat_sham', False)
                   or getattr(self, '_stat_connecting', False))
        try:
            self.var_instr_on.set(_on)
        except Exception:                       # noqa: BLE001
            pass

    def _render_instr_switch(self):
        """按快照刷新「仪器连接」开关 / 状态行 / 断开高压提示（幂等）。"""
        try:
            want = sp_uistate.render_instr_switch(self._ui_state())
        except Exception as e:                  # noqa: BLE001
            try:
                self._log(u'仪器连接开关渲染异常：%r' % (e,), 'err')
            except Exception:                   # noqa: BLE001
                pass
            return
        if not want:
            return
        _on = want.pop('var_instr_on', None)
        if _on is not None:
            try:
                if bool(self.var_instr_on.get()) != bool(_on):
                    self.var_instr_on.set(bool(_on))
            except Exception:                   # noqa: BLE001
                pass
        if want == self._instr_switch_state:
            return
        self._instr_switch_state = want
        self._paint_region(want, ('chk_instr', 'lbl_instr_state', 'lbl_instr_hv_note'))

    def do_connect(self):
        """连接仪器（「仪器连接」开关 ON；服务不在时顺手把它拉起来）。

        为什么：服务被关掉之后，开关打开时 socket 已经没了，只会弹一句
        "发送失败"，人以为开关坏了。现在先判连接，不在就先重新拉起常驻服务，
        再连仪器。
        """
        if self.sock is None:
            self._log('常驻服务未连接 → 正在重新拉起（py32/spectro_daemon.py）…', 'warn')
            self._connect_daemon()
            if self.sock is None:
                return
        self.send('connect')

    def do_check(self):
        self._health_start('check')

    def do_health_all(self):
        """跑前两层 = 单元测试（控制/光路静态）+ 集成测试（数据链路），串行发。

        ★ 2026-10-24：只跑前两层 —— 系统测试要 3~7 分钟且会动光栅，
          验收测试是开工前才跑，都不适合塞进"一键"。
        """
        self._health_start(['check', 'chain'])

    def _health_start(self, kinds):
        """开始一组测试命令（串行）。只重置本次涉及的维度，不擦别的结果。"""
        if isinstance(kinds, str):
            kinds = [kinds]
        self._health_queue = list(kinds)
        self._health_active = None
        # 逐项汇总缓冲按"本次测试"清零；check/chain 各跑各的，不能互为残留
        self._chk_ok, self._chk_bad, self._chk_unk = [], [], []
        if 'check' in kinds:
            self._chk_items = []
            self._health_ts['check'] = ''
            self._health_check = None
        if 'chain' in kinds:
            self._health_chain = None
            self._health_ts['chain'] = ''
        self._health_next()

    def _health_next(self):
        while self._health_queue:
            _k = self._health_queue.pop(0)
            if _k == 'check':
                self._health_active = 'check'
                self.send('check')
                return
            if _k == 'chain':
                self._health_active = 'chain'
                self._log('集成测试：读高压与触发参数，再采一次样看 SCAN? 是否增长',
                          'scan')
                self.send('chain')
                return
        self._health_active = None
        self._render_health_region()

    def do_setup_menu(self):
        """★ 2026-10-23（UI/UX S3）：标准配置的**唯一按钮入口** —— 弹窗选范围再下发。

        原先三个入口分散在三页（连接页「标准配置（全套）」、单色仪页「恢复单色仪
        标准值」、SR430 页「只恢复 SR430 标准值」），用户难以判断该点哪个。
        ⚠ 只收口**标准配置**；单色仪页的「填入常用值（不写仪器）」(reset_optics)
        改的是界面输入框、不写仪器，与这里不是同一件事，不在收口范围内。
        """
        scope = self._ask_setup_scope()
        if not scope:
            return
        self.do_setup(scope)

    def do_setup(self, scope='all'):
        """下发标准配置：`all`=SR430+单色仪（会动电机）、`mono`=只单色仪、`sr430`=只 SR430。"""
        self.send('setup' if scope == 'all' else 'setup:%s' % scope)

    def do_setup_sr430(self):
        """★ 只写 SR430 参数，**不碰单色仪**（独立配置 SR430 时不该有电机声响）。"""
        self.do_setup('sr430')

    def do_setup_mono(self):
        """只写单色仪（入缝 10 µm + 出口摆镜位置 1）—— 会有电机声响，属正常。"""
        self.do_setup('mono')

    def _ask_setup_scope(self):
        """小弹窗：恢复标准配置的范围（按已连接设备列出可执行项），
        返回 'all'/'mono'/'sr430'/None（取消）。

        ★ 2026-10-23（UI/UX S3）新增。字体/颜色一律走 sp_style 常量（check_gui_style 会查）。
        ★ rc44：部分连接时只列能执行的范围。
        """
        win = tk.Toplevel(self.root)
        win.title('恢复标准配置')
        win.configure(bg=C_BG)
        win.transient(self.root)
        win.resizable(False, False)
        frm = tk.Frame(win, bg=C_BG)
        frm.pack(fill='both', expand=True, padx=14, pady=12)
        tk.Label(frm, text='恢复到哪一层的标准值？', bg=C_BG, fg=C_TEXT,
                 font=F_BODY, anchor='w', justify='left').pack(anchor='w', pady=(0, 6))
        # ★ rc44：只列出**当前连着的设备**能执行的范围 —— 部分连接时给
        #   "全套 / 只单色仪"只会让人点了失败（能力门禁要贯穿到子弹窗）。
        _choices = []
        if self._stat_sr430 and self._stat_sham:
            _choices.append(('all', '全套（SR430 + 单色仪）'))
        if self._stat_sham:
            _choices.append(('mono', '只单色仪（入缝 10 µm + 摆镜位置 1）'))
        if self._stat_sr430:
            _choices.append(('sr430', '只 SR430（不碰单色仪）'))
        if not _choices:                      # 按钮本该已置灰，兜底不弹空窗
            self._log('没有已连接的设备 → 无法恢复标准配置', 'warn')
            win.destroy()
            return None
        var = tk.StringVar(value=_choices[0][0])
        for val, txt in _choices:
            tk.Radiobutton(frm, text=txt, value=val, variable=var,
                           bg=C_BG, fg=C_TEXT, activebackground=C_BG,
                           selectcolor=C_CARD, font=F_BTN, anchor='w',
                           justify='left').pack(fill='x', anchor='w')
        _notes = []
        if self._stat_sham:
            _notes.append('单色仪范围会动狭缝与摆镜，有电机声响属正常')
        if self._stat_sr430:
            _notes.append('只 SR430 不动任何电机')
        if not (self._stat_sr430 and self._stat_sham):
            _notes.append('另一台设备未连接 → 已略去需要它的范围')
        self._note(frm, '；'.join(_notes) + '。', wraplength=340)
        out = {'v': None}

        def _ok():
            out['v'] = var.get()
            win.destroy()

        def _cancel():
            out['v'] = None
            win.destroy()

        bar = tk.Frame(frm, bg=C_BG)
        bar.pack(anchor='e', pady=(10, 0))
        self._btn(bar, '取消', _cancel)
        self._btn(bar, '确定', _ok, primary=True)
        win.grab_set()
        win.focus_force()
        self.root.wait_window(win)
        return out['v']

    def do_chain_check(self):
        """集成测试（原"触发链路自检"）：判断"为什么一点计数都没有"。

        对应测试四层里的**集成**层：零件之间的接口（AUX1→TRIGGER 回环）通不通。
        """
        self._health_start('chain')

    def do_hv(self, v):
        """高压按钮的唯一入口（★ 2026-10-20 加门禁）。

        为什么必须拦：高压命令经 `apply_control` **就地生效**，不排在长任务后面
        （这是设计：中止/归零必须能立刻停）。也就是说扫描跑着点「归零」，
        下一个点就是"无增益"读数 —— 数据不报错、事后也看不出来。
        """
        busy, who = self._instr_busy()
        if busy:
            self._log('仪器忙（%s）→ 高压命令未发送（扫描中改高压会得到无增益的假数据）'
                      % who, 'issue')
            return
        if self._hv_buttons_gated():
            self._log('增压方式 = Local（面板手动）→ 程序不控 AUX2，高压命令未发送', 'issue')
            return
        if v == 0:
            # 归零是安全动作：不套斜坡，立即下发
            self._log('高压归零（立即）', 'warn')
            self.send('hv:0')
            return
        try:
            _rate = float(self.var_hv_rate.get())
        except (ValueError, tk.TclError):
            self._log('升压速率 %r 不是数字 → 高压命令未发送'
                      % self.var_hv_rate.get(), 'issue')
            return
        if not math.isfinite(_rate) or not (10 <= _rate <= 300):
            self._log('升压速率应在 10~300 V/s（现在 %r）→ 高压命令未发送'
                      % self.var_hv_rate.get(), 'issue')
            return
        self._log('高压慢升：目标 %s V，速率 %.0f V/s（约 %.1f s）'
                  % (v, _rate, abs(v) / _rate), 'scan')
        self.send('hv:%s,ramp=%g' % (v, _rate))

    def do_once(self):
        # ★ 2026-10-09：预检期间禁止插单次读数 —— sample 事件不带"是谁要的"标记，
        #   手动点一次会被 _precheck_feed 当成预检的第 N 次采样吃掉，CV 直接算歪。
        if self.pre.get('on'):
            self._log('进光预检进行中，别插单次读数（会顶掉预检的采样、把 CV 算歪）',
                      'warn')
            return
        self.send('once')

    def do_stop_daemon(self):
        """停止常驻服务（服务会自己归零高压、释放仪器连接后退出），并关闭本界面。

        需要在 LabVIEW 等程序里独占仪器时，先点这个。
        """
        # ★ 2026-10-09：有任务在跑时先劝一句 —— 服务退出会立刻归零高压、关掉设备
        #   句柄，而正在跑的扫描仍在用它（后端 runner 是独立线程，shutdown 不会
        #   叫停它）⇒ 后面所有点都是"无增益"的假数据，且不报错。
        busy, who = self._instr_busy()
        if busy and not messagebox.askokcancel(
                '有任务在跑',
                '当前有任务进行中（%s）。\n\n'
                '停止常驻服务会立刻归零高压并释放仪器连接 —— 正在跑的任务会拿到'
                '"无增益"的假数据。\n\n'
                '建议先在对应页面「终止」，再停服务。仍要现在停吗？' % who):
            self._log('已取消（有任务在跑，先不停常驻服务）', 'issue')
            return
        if not messagebox.askokcancel(
                '停止常驻服务',
                '将停止后台常驻服务，它会：\n'
                '  · 把高压归零\n'
                '  · 释放单色仪与 SR430 的连接\n'
                '  · 然后退出，本界面也随之关闭\n\n'
                '（需要让 LabVIEW 或其他程序独占仪器时，先做这一步）\n\n'
                '确定停止吗？'):
            return
        self._log('正在停止常驻服务（归零高压 → 释放仪器 → 退出）…', 'issue')
        self.closing = True
        try:
            if self.sock is not None:
                self.sock.sendall(b'shutdown\n')
        except Exception as e:
            self._log('发送停止请求失败：%r' % e, 'issue')
        # 给服务 3 秒做收尾（降高压 + 释放单色仪句柄 + 软复位，实测约 3 秒）
        self.root.after(3000, self._finish_stop)

    def _finish_stop(self):
        self._log('常驻服务已停止（仪器连接已释放）。下次双击 RUN_SPECTRO_GUI.bat 会自动重新拉起。')
        self.root.after(600, self.on_close)

    def do_wlcal(self):
        # ★ 2026-10-09：独占仪器的动作，先过统一门禁（原来一个检查都没有）。
        #   标定要扫 Hg 谱线，跑到一半被主扫描顶掉会直接毁掉标定结论。
        busy, who = self._instr_busy()
        if busy:
            self._log('仪器正忙（%s）—— 等它结束再做波长标定' % who, 'warn')
            return
        # ★ 2026-11-20：耗时按模型现算。命令是 wlcal:253.65,2.0,0.1
        #   ⇒ 点数 = 2×2.0/0.1 + 1 = 41（原来写死"约 2 分钟"）。
        _tg_d, _hz_d = self._trig_ctx()
        _est_d = 41 * self._point_seconds(1, self.cur_bwth, _tg_d, _hz_d)
        if not messagebox.askokcancel(
                '波长标定',
                '将用 Hg 灯 253.65 nm 谱线做波长标定，约 %s。\n\n'
                '开始前请确认：\n'
                '· Hg 灯已稳定点亮，光纤对准灯\n'
                '· 室内荧光灯已关闭（它有 253.7 nm 线，会干扰）\n'
                '· 高压已在 −1000 V、狭缝 10 µm、光栅 1\n\n'
                '继续？' % _fmt_dur(_est_d)):
            return
        # ★ 2026-10-19：Local 手动增压时登记本次面板实际高压（与波长扫描/暗本底
        #   共用同一个弹框 _ask_hv_manual；Remote 模式它直接放行、不弹窗）。
        #   不登记 → 后端拒绝启动（Local 下 AUX2 是假数，不能当前置判据）。
        ok, hvm = self._ask_hv_manual('本次波长标定')
        if not ok:
            return
        self._prog_start('wlcal', _est_d)
        self.aux_task = '波长标定'
        cmd = 'wlcal:253.65,2.0,0.1'
        if hvm:
            cmd += ',hv_manual=%g' % hvm
        self.send(cmd)

    def _on_hg_preset(self):
        """单选组切换 → 刷新明细区（逐条清单 + 将要下发的指令）。"""
        _p = self._hg_preset_by_key.get(self._hg_var.get())
        if not _p:
            return
        try:
            _txt = hgcheck_preset_detail(_p)
        except Exception as e:                   # noqa: BLE001
            _txt = u'档位明细渲染失败：%r' % e
        try:
            self.txt_hg_detail.configure(state='normal')
            self.txt_hg_detail.delete('1.0', 'end')
            self.txt_hg_detail.insert('1.0', _txt)
            self.txt_hg_detail.configure(state='disabled')
        except Exception:                       # noqa: BLE001
            pass
        # 按钮文案随档位走（执行对象一目了然）
        try:
            _n = len(_p.get('lines') or ())
            _what = u'Ar 线' if _p.get('group') == 'ar' else u'Hg 线'
            _bt = u'▶ 执行快检（%d 条 %s）' % (_n, _what)
            # 文案变了宽度也要跟着变 —— 固定 width 会把长文裁掉（"▶ 执"被切）
            self.btn_hgcheck.configure(
                text=_bt, width=max(BTN_W, _label_units(_bt) + 2))
        except Exception:                       # noqa: BLE001
            pass

    # ---------- 汞灯特征峰快检（★ 2026-10-23）----------
    # 与「波长标定」的分工：标定 = 只扫 1 条线、求 Δ 并把修正写回仪器行为；
    # 快检 = 扫若干条线、逐条出"峰位/宽度/强度/信噪比"，**不改任何配置**。
    # 用途是光路调试：灯亮不亮、进光被没被挡、缝宽合不合适、波长准不准，
    # 一次快检（3~7 分钟）全说出来，不用先花 3.5 小时扫全谱才能发现光路是歪的。
    def do_hgcheck(self):
        busy, who = self._instr_busy()
        if busy:
            self._log(u'仪器正忙（%s）—— 等它结束再做特征峰快检' % who, 'warn')
            return
        # ★ 2026-10-23：档位从单选组读（原来是从下拉框读）。
        #   读不到就**明确报错**，不再静默回落第 0 档 —— 静默回落会让人
        #   以为扫的是自己选的那档，其实扫的是别的（fun 报的"点了没反应"
        #   背后就有这条兜底在掩盖问题）。
        _key = self._hg_var.get()
        _p = self._hg_preset_by_key.get(_key)
        if not _p:
            self._log(u'没取到参考线组（键=%r）—— 请重新选一次' % _key, 'err')
            return
        _lines = ','.join(_p['lines'])
        _preset = _p['label']
        _group = _p.get('group') or 'hg'
        _n = len(_p['lines'])
        # 红外档全在 >700 nm ⇒ 必切一次光栅（575 nm 分界）；Hg 8 线档同理
        _gr = (u'8 线要换一次光栅' if _n >= 8 else u'不换光栅')
        if _group == 'ar':
            _gr = u'全在近红外，换一次光栅 2'
        _ar_note = u''
        if _group == 'ar':
            _ar_note = (
                u'\n⚠ 本档参考线是「氩线（Ar I）」，不是汞线：\n'
                u'· 只在汞氩混合灯里存在 —— 纯汞灯下这 %d 条测不到属正常，\n'
                u'  总判定不会因此报"光路异常"；\n'
                u'· 验的是光栅 2 闪耀区（850 nm）+ PMT 长波响应，\n'
                u'  强度只能与同灯同时段比（R928 在此只剩 1~3%% 灵敏度）；\n'
                u'· 红外段鬼峰多，另见的强峰先查阶次再当谱线。\n' % _n)
        # ★ 2026-11-20：耗时按模型现算（原来写死"3~7 分钟"）。
        #   每条线 ±0.80 nm / 步长 0.05 nm ⇒ 33 点（与 hgcheck_cmd 的默认一致）；
        #   跨 575 nm 分界的那一次换光栅另加 62 s。
        _n_per = int(round(2 * 0.8 / 0.05)) + 1
        _tg_d, _hz_d = self._trig_ctx()
        _est_h = (_n * _n_per
                  * self._point_seconds(1, self.cur_bwth, _tg_d, _hz_d))
        try:
            _cross = sp_optics.GRATING_CROSS_NM
            _wl_h = [float(x) for x in _p['lines']]
            _sw = sum(1 for i in range(1, len(_wl_h))
                      if (_wl_h[i] > _cross) != (_wl_h[i - 1] > _cross))
            _est_h += _sw * GRATING_SWITCH_S
        except Exception:                   # noqa: BLE001  线表异常只影响估时
            pass
        if not messagebox.askokcancel(
                u'汞灯特征峰快检',
                u'将逐条扫描 %d 条特征线（%s），给出每条线的\n'
                u'  峰位 / FWHM 宽度 / 等效光阑 / 强度 / 信噪比 / 显著性，\n'
                u'  最后给一句"光路是否正常"。\n\n'
                u'开始前请确认：\n'
                u'· Hg 标准灯已稳定点亮、收光端对准\n'
                u'· 入口缝 10 µm、出口摆镜位 1、光栅按波长自动换\n'
                u'· 高压已在 −1000 V 左右（不够也能跑，但强度不可作定量）\n'
                u'%s\n'
                u'预计约 %s（共 %d 点，%s）。继续？'
                % (_n, _preset, _ar_note, _fmt_dur(_est_h),
                   _n * _n_per, _gr)):
            return
        ok, hvm = self._ask_hv_manual(u'本次特征峰快检')
        if not ok:
            return
        self._prog_start('hgcheck', _est_h)
        self.aux_task = u'汞灯特征峰快检'
        # ★ 2026-10-23：lines 之间用**分号**。逗号会被 parse_kv 当 kv 分隔符
        #   吃掉后面的线（真机实测：命令写 8 条只扫 1 条，且无任何报错）。
        #   worker 的 parse_kv_listy 对两种写法都容忍，这里发分号图个稳。
        _cmd = hgcheck_cmd(_lines, hv_manual=hvm)
        self._log(u'特征峰快检：%s（%d 条）→ %s'
                  % (_preset, _n, _cmd), 'scan')
        self.send(_cmd)

    # ================= L4 验收测试（开工前核对）=================
    def _hg_fwhm_ref(self):
        """上次系统测试实测的典型线宽（FWHM 中位数，nm）；没有 → None。

        ★ 拿不到就不给（后端按标称 0.35 nm 判）—— 绝不写假数。
        """
        _h = getattr(self, '_health_hg', None) or {}
        _vals = sorted(float(m['fwhm_nm']) for m in (_h.get('lines') or [])
                       if m.get('fwhm_nm'))
        if not _vals:
            return None
        _n = len(_vals)
        return (_vals[_n // 2] if _n % 2
                else (_vals[_n // 2 - 1] + _vals[_n // 2]) / 2.0)

    def do_accept(self):
        """L4 验收测试：按**当前输入框**的设置，提前回答"这次能不能开工"。

        ★ 与其余三层测试的分工：单元/集成/系统回答"仪器好不好"，
          验收回答"这套设置能不能达到这次的目的"（波段 vs 光栅、步长 vs
          线宽、强度 vs 饱和、基线同不同条件、模式登没登记、标定有没有效）。
        ★ 只读、不动仪器；判据全在后端（Worker.do_accept），界面只发设置。
        """
        busy, who = self._instr_busy()
        if busy:
            self._log(u'仪器正忙（%s）—— 等它结束再验收' % who, 'warn')
            return

        def _f(var):
            try:
                return float(var.get())
            except (tk.TclError, AttributeError, ValueError):
                return None

        def _i(var, dflt):
            try:
                return int(float(var.get()))
            except (tk.TclError, AttributeError, ValueError):
                return dflt

        # 光栅策略：不换 = 0；按波长自动换 = 分界波长（与 _scan_params 同口径）
        gr_switch = 0.0
        try:
            if self.var_grswitch.get():
                gr_switch = float(self.var_grcross.get() or 0)
        except (tk.TclError, AttributeError, ValueError):
            gr_switch = 0.0
        _cmd = accept_cmd(_f(self.var_start), _f(self.var_stop),
                          _f(self.var_step), nrec=_i(self.var_nrec, 1),
                          bwth=_i(self.var_bwth, -1),
                          bg=str(self.var_bg.get() or 'none'),
                          gr_switch=gr_switch,
                          last_cps=getattr(self, '_last_cps', None),
                          fwhm_ref=self._hg_fwhm_ref())
        self._log(u'验收测试（按当前设置核对）→ %s' % _cmd, 'scan')
        self.send(_cmd)

    def _ev_accept(self, ev):
        """L4 验收测试结果（★ 2026-10-24）。

        ★ items 由后端判好（判据在 worker 里已有实现），这里只存 + 排版，
          不重算 —— 重算必有两套口径。
        ★ 2026-11-02：结果区删掉后，逐项结果必须写日志（原来只在页面报告里，
          日志只有一句 verdict）。格式与 _ev_field 一致：通过=dev、异常=err、
          未判定=dev；有异常/未判定时自动展开 dev。
        """
        _v = ev.get('verdict') or u'（无结论）'
        _n_bad = int(ev.get('n_bad') or 0)
        _n_unk = int(ev.get('n_unk') or 0)
        self._log(u'验收测试：%s' % _v,
                  'issue' if _n_bad else ('warn' if _n_unk else 'ok'))
        for _it in (ev.get('items') or []):
            _ok = _it.get('ok')
            _mk = ('✅' if _ok is True else
                   ('← 未判定' if _ok is None else '← 异常'))
            _ln = u'  %-10s 实测 %s' % (_it.get('name') or u'',
                                        _it.get('actual') or u'—')
            if _it.get('expect'):
                _ln += u'   期望 %s' % _it['expect']
            self._log(_ln + u'  %s' % _mk,
                      'dev' if _ok is not False else 'issue')
        if _n_bad or _n_unk:
            self._log_show_dev()          # 异常/未判定项默认被 dev 过滤掉
        _ts = ev.get('ts') or time.strftime('%Y-%m-%d %H:%M:%S')
        self._health_accept = {'verdict': _v, 'items': ev.get('items') or [],
                               'n_bad': _n_bad, 'n_unk': _n_unk, 'ts': _ts}
        self._health_ts['accept'] = _ts
        self._render_health_region()
        self._render_stage_region()

    def do_darkbase(self):
        # ★ 2026-10-09：独占仪器的动作，先过统一门禁（原来一个检查都没有）
        busy, who = self._instr_busy()
        if busy:
            self._log('仪器正忙（%s）—— 等它结束再测暗本底基线' % who, 'warn')
            return
        # ★ 2026-11-20：耗时按模型现算（原来写死"约 70 秒"，那是 10-20 提速前的
        #   2.4 s/点口径；现在同档实测约 0.96 s/点，写死会让人白等一倍）。
        _tg_d, _hz_d = self._trig_ctx()
        _per_d = self._point_seconds(1, self.cur_bwth, _tg_d, _hz_d,
                                     fixed=TSCAN_FIX_S,
                                     fixed_a=TSCAN_FIX_TRIGA_S)
        _est_d = 30 * _per_d
        if not messagebox.askokcancel(
                '暗本底基线',
                '将采 30 点（约 %s）暗本底。\n\n开始前请遮光：关灯、遮住光纤收光端。\n'
                '建议高压保持工作点 −1000 V，这样基线可与实测数据直接相减。\n\n继续？'
                % _fmt_dur(_est_d)):
            return
        # ★ 2026-10-10：Local 手动增压时登记本次实际高压 —— 基线也要跟着登记，
        #   否则 Local 下"基线与本次数据可不可相减"根本判不了（两边都是假数）。
        _ok_hv, _hvman = self._ask_hv_manual('本次暗本底采集')
        if not _ok_hv:
            return
        self._prog_start('darkbase', _est_d)
        self.aux_task = '暗本底基线'
        self.send('darkbase:n=30,hv_manual=%g' % _hvman)

    def do_darkscan(self):
        """逐波长暗本底基线（★ 2026-10-07，fun 提的设计）。

        与「暗本底基线（30 点）」的区别：
          那个 = 在当前这一个波长测 30 点取均值（一个数）
          这个 = 整段扫一遍，**每个波长一个暗值**
        为什么需要后者：暗计数本身随 λ 变（PMT 量子效率、滤光片透过率、
        光栅闪耀都随波长变），拿一个固定波长的数去扣整段，物理上是错的。
        """
        p, err = self._scan_params()
        if err:
            self._log('暗本底扫描基线被拒：%s' % err, 'issue')
            messagebox.showwarning('参数有误', err)
            return
        # ★ 2026-10-09：暗本底扫描独占仪器（逐波长、几分钟起）——原来这里
        #   **一个互斥检查都没有**：扫描跑着点它，命令只会排到后端队尾，
        #   但 _curve_reset 已经把手上的谱清空、状态行也改成了"正在测暗本底"。
        busy, who = self._instr_busy()
        if busy:
            self._log('仪器正忙（%s）—— 等它结束再测暗本底扫描基线' % who, 'warn')
            return
        # ★ 2026-11-20：改用统一模型（原来写死 2.4 s/点）。A 档下每点还要等
        #   外部触发，301 点会从 6 分钟变 10 分钟，写死会让人以为卡住了。
        _tg_d, _hz_d = self._trig_ctx()
        _est_d = p['n'] * self._point_seconds(p['nrec'], p['bwth'], _tg_d, _hz_d)
        if not messagebox.askokcancel(
                '暗本底扫描基线',
                '将按当前扫描范围遮光逐波长测暗本底：\n\n'
                '  %.0f → %.0f nm，步长 %.2f nm，共 %d 点，约 %s\n'
                '  档位 BWTH=%d（与正式扫描同档才能相减）\n\n'
                '开始前请遮光：关灯、遮住光纤收光端、关放电电源。\n'
                '★ 高压保持工作点 −1000 V 不变，否则基线与实测不可比。\n\n'
                '过程可暂停 / 中止。继续？'
                % (p['start'], p['stop'], p['step'], p['n'],
                   _fmt_dur(_est_d),
                   p['bwth'] if p['bwth'] >= 0 else DEFAULT_BWTH)):
            return
        # ★ 2026-10-10：Local 手动增压登记 —— 放在"清曲线 / 置任务态"之前，取消时不留痕迹
        _ok_hv, _hvman = self._ask_hv_manual('本次暗本底扫描')
        if not _ok_hv:
            return
        self._prog_start('darkscan', _est_d)
        # 曲线先清空，否则会和上一次扫描的谱混在一起（基线要能单独看）
        self._curve_reset(p['start'], p['stop'])
        self.peak = 0.0
        self.peak_nm = None
        self.aux_task = '暗本底扫描基线'     # ★ 计入"仪器忙"，跑完/被拒由事件与兜底复位
        self.send('darkscan:start=%g,stop=%g,step=%g,nrec=%d,bwth=%d,hv_manual=%g'
                  % (p['start'], p['stop'], p['step'], p['nrec'], p['bwth'], _hvman))
        self.var_scan_state.set('正在测暗本底扫描基线（遮光，勿动仪器）…')
        self._log('启动暗本底扫描基线：%.0f→%.0f nm / %.2f nm / %d 点'
                  % (p['start'], p['stop'], p['step'], p['n']), 'scan')

    def toggle_monitor(self):
        if not self.monitoring:
            # ★ 2026-10-09：启动监测前过统一门禁 —— 监测是"连续采样"，与扫描/
            #   预检/暗本底抢同一个 SR430 采样通道，必须双向互斥（原来双向都没查）。
            busy, who = self._instr_busy(exclude=('mon',))
            if busy:
                self._log('仪器正忙（%s）—— 等它结束再开光路监测' % who, 'warn')
                return
            self.peak = 0.0
            self.peak_nm = None
            self.samples = []
            self.mon_rows = []
            self._data_avail['mon'] = False
            self._mon_wl = None
            self._mon_csv = None         # 等本次 mon:start 回报新 stem
            self.last_elapsed = None        # 时间计数与采样间隔按"每次监测"重新计
            self.intervals = []
            # 曲线也按"每次监测"重新计（停止时不清，供停止后导出；这里清是防止
            # 两次监测的曲线混在一起）。x 轴回到初始 60 s。
            self._curve_reset(0.0, 60.0, src='mon')
            self.monitoring = True
            self._mon_pending = True        # 启动已发出，等后端 {'t':'mon'} 确认
            self._mon_ui(True)
            self.send('mon:start')
            self._exp_mon = 'run'
            self._exp_flash_mon = ''
            self._render_export_region()
            self._log('提示：想验证光路，用手电正对光纤纤芯照（不是照缝口），隔 5 秒连照 3 次')
        else:
            # 先本地置停止态再发命令：后端确认（{'t':'mon','on':False}）到达时
            # _ev_mon 发现状态没变，直接幂等返回，不会重复切按钮。
            self.monitoring = False
            self._mon_pending = False
            self._mon_ui(False)
            self.send('mon:stop')

    def _sync_mono_fields(self, wl=None, grating=None, filter=None, slit=None,
                          flipper=None):
        """把「仪器实际值 / 预设值」同步进「单色仪与光路」页的输入框。

        ★ 2026-10-21（P2）收口：以前有**四处各自 set**（_ev_mono 的后端回报、
          scan_done 的收尾回写、reset_optics 的预设、页构建），格式还各写各的
          （'%g' % float(x) / '%d' % x）—— 同一个动作四种写法，漏改一处就漂移。

        ★ 为什么这些**不进 120 ms 渲染表**：它们是用户可编辑的输入框，
          轮询覆盖会打断正在进行的输入（打一半被刷回旧值）。同步只发生在
          "仪器实际值回报"或"用户点预设"这样的**明确时刻**。

        参数给 None 的字段**不动**（后端老事件不带 grating 时不动界面下拉，
        向后兼容 —— gui_smoke ⑫ 钉着这条）。返回实际变化了的字段名列表，
        调用方据此写日志；没变化就安静返回。
        """
        changed = []

        def _set(var, raw, fmt):
            try:
                new = fmt(raw)
                cur = var.get()
            except Exception:                   # noqa: BLE001  控件未建好/值非法
                return False
            if str(cur) == str(new):
                return False                     # 没变 ⇒ 不写（免得无谓 trace）
            var.set(new)
            return True

        if wl is not None and _set(self.var_wl, wl, lambda v: '%g' % float(v)):
            changed.append('wl')
        if slit is not None and _set(self.var_slit, slit, lambda v: '%g' % float(v)):
            changed.append('slit')
        if filter is not None and _set(self.var_fl, filter, lambda v: '%g' % float(v)):
            changed.append('filter')
        if grating is not None:
            try:
                g = int(grating)
            except (TypeError, ValueError):
                g = 0
            if g in (1, 2) and _set(self.var_gr, g, lambda v: '%d' % v):
                changed.append('grating')
        if flipper is not None:
            try:
                fp = int(flipper)
            except (TypeError, ValueError):
                fp = -1
            if fp in (0, 1) and _set(self.var_flip, fp, lambda v: '%d' % v):
                changed.append('flipper')
        if changed:
            # var_gr 变了 ⇒ 扫描页的光栅匹配提示必须跟着变（该提示读 var_gr）
            self._render_optics_region()
        return changed

    def reset_optics(self):
        """恢复常用工作值。

        ★ 2026-09-27：光栅由 1 改为 **2** —— 常用波段（600~700 nm）在光栅 2
          （闪耀 850 nm）的高效区，用光栅 1（闪耀 300 nm）会白丢约一倍信号。
        ★ 2026-10-21（P2）：改走 _sync_mono_fields 收口（原来是裸 set 四行）。
        ★ 2026-11-02：出口摆镜一并回到标准位 1（侧出 → PMT）。
        """
        self._sync_mono_fields(wl=500, slit=10, grating=2, filter=1, flipper=1)

    def update_exit_calc(self):
        """登记框旁的提示。★ 只显示"刻度 / 满量程"与登记时间，**不显示 µm 换算** ——
        出口狭缝没有固定换算关系（fun 2026-10-07 明确），显示换算值会让人
        误以为刻度 = 缝宽 µm，进而拿它做跨次定量比较。

        2026-10-08 补：按 fun 给的现场规格（满量程 300 小格）做**刻度域校验**，
        填了超范围的值就红字提示"请核对旋钮读数"。判的始终是**刻度**，仍不换算。

        ★ 2026-10-21（P2）：改为"触发一次渲染" —— 口径在 sp_uistate._render_exit_calc。
          登记时间戳走 _mode_reg_ts 缓存（与「登记于 …」同一个盘上 updated 字段），
          不再每次读盘；写盘后由 save_exit_slit 调 _refresh_reg_ts 刷新缓存。
        """
        self._render_optics_region()

    def save_exit_slit(self):
        """登记出口手动狭缝的值。

        这只狭缝没有电机、没有编码器，Andor SDK 完全读不到——所以值只能人填。
        登记后：① 测试会把它列为核对项 ② 数据文件头会带上它（保证数据可追溯）。
        """
        if sp_optics is None:
            messagebox.showerror('不可用', '登记模块（sp_optics.py）未载入，'
                                           '请确认它和工作区根目录的 sp_gui.py 在一起')
            return
        v = self.var_exit.get().strip()
        # ★ rc58（安全加固）：这个值会写进每份 CSV 头 ⇒ 禁换行/等号/逗号，
        #   否则可伪造一条非注释的 `hv=...` 条件行。
        if sp_paths is None:
            messagebox.showerror('不可用', '路径/校验模块 sp_paths 没加载上（发布包不完整？）')
            return
        _ok_es, _es = sp_paths.valid_exit_slit(v)
        if not _ok_es:
            messagebox.showwarning('出口缝刻度不能用', _es)
            self._log('未登记出口缝刻度：%s' % _es, 'issue')
            return
        v = _es
        try:
            sp_optics.save(exit_slit_manual=v)
        except Exception as e:
            messagebox.showerror('保存失败', '%r' % e)
            return
        if v:
            self._log('已登记：出口手动狭缝螺旋刻度 = %s（登记时间 %s）'
                      % (v, sp_optics.load().get('updated') or '?'), 'ok')
            self._log('  → 测试会核对这一项；之后的数据文件头也会带上它')
        else:
            self._log('已清空出口手动狭缝的登记值（测试会提示"未登记"）', 'issue')
        # ★ 2026-10-21（P2）：写盘了 ⇒ 登记时间戳缓存作废，重读一次，
        #   顺带让出口缝提示行（lbl_exit_calc）立刻显示新时间。
        self._refresh_reg_ts()
        self._render_optics_region()

    def do_optics(self):
        """把「单色仪与光路」页的光学参数下发到仪器。

        ★ 2026-10-14（fun）：下发前**逐项校验**，非法值一个字节都不发。
          为什么必须在界面拦：后端 do_optics 有同源校验（sp_optics），但
          "波长填 abc"在后端只是一条 issue 日志，在界面是一句当场看不懂的
          报错 —— 在填写的当地把合法范围说清楚，成本最低。
          合法范围由 `sp_optics.describe_optics()` 生成（单一来源，后端共用）：
            波长 0~2000 nm｜入缝 10~2500 µm｜光栅 1 / 2 位｜滤光片 1~6 位｜
            出口摆镜 0 / 1 位
        """
        if sp_optics is None:
            messagebox.showerror('不可用', '校验模块（sp_optics.py）未载入，'
                                           '请确认它和工作区根目录的 sp_gui.py 在一起')
            return
        wl, sl = self.var_wl.get().strip(), self.var_slit.get().strip()
        gr, fl = self.var_gr.get().strip(), self.var_fl.get().strip()
        fp = self.var_flip.get().strip()
        vals, bad = {}, []
        for key, text, fn in (('wl', wl, sp_optics.wl_validate),
                              ('slit', sl, sp_optics.slit_validate),
                              ('grating', gr, sp_optics.grating_validate),
                              ('filter', fl, sp_optics.filter_validate),
                              ('flipper', fp, sp_optics.flipper_validate)):
            if not text:
                continue                      # 留空 = 该项不改（老行为）
            ok, v, why = fn(text)
            if ok:
                vals[key] = v
            else:
                bad.append('%s：%s' % ({'wl': '波长', 'slit': '入缝',
                                       'grating': '光栅', 'filter': '滤光片',
                                       'flipper': '出口摆镜'}[key], why))
        if bad:
            msg = '；'.join(bad)
            self._log('光学参数被拒（未下发）：%s' % msg, 'issue')
            # ★ 2026-10-20：合法范围行由 sp_optics.describe_optics_lines() 生成 ——
            #   装第 6 位滤光片 / 改狭缝量程时只改 OPTICS_SPECS 一张表，
            #   界面提示、控制台说明、发布包检查脚本全部跟着变（原来三处各写一遍）。
            messagebox.showwarning(
                '参数不合法',
                '以下项不合法，已阻止下发：\n\n%s\n\n合法范围：\n%s'
                % (msg, '\n'.join(sp_optics.describe_optics_lines())))
            return
        parts = []
        for key in ('wl', 'slit', 'grating', 'filter', 'flipper'):
            if key in vals:
                v = vals[key]
                parts.append('%s=%s' % (key, ('%g' % v) if isinstance(v, float) else v))
        if parts:
            self.send('optics:' + ','.join(parts))
            self._log('光学参数已下发：%s（波长已按五点标定自动修正 W−Δ）'
                      % ','.join(parts))
            self._sync_wl_cal()

    def on_close(self):
        """关窗即可 —— **常驻服务继续运行，仪器保持连接**，下次打开秒连。

        ★ 2026-10-09 修：原来**无条件**先发 `hv:0` 再断开。
          如果这会儿正在扫描 / 监测，`hv:0` 会把高压**当场归零** ⇒
          后面采到的点全是"无增益"的假数据，而界面已经关了、用户根本看不到 ——
          与 2026-09-23 那次"扫描中途高压被归零、出一批假数据"是同一个坑，
          只不过这次是用户点"关闭"自己踩出来的
          （daemon 的 watchdog 本来有"忙时不归零"的保护，这一行把它绕过去了）。
          ⇒ 忙的时候**先问一句**：让任务跑完 / 就此停掉，交给用户选，别由程序瞎猜。
        """
        self._close_peak_table()
        busy, who = self._instr_busy()
        _stop_it = False
        if busy:
            _ans = messagebox.askyesnocancel(
                '任务还在跑',
                '「%s」还在进行中。\n\n'
                '   【是】让它在后台跑完 —— 服务会继续采完并保存，'
                '高压保持不动\n'
                '        （关掉界面不影响它，下次打开还能接着看）\n'
                '   【否】立刻停止它，然后归零高压、关闭界面\n'
                '   【取消】不关了，回到界面\n\n'
                '⚠ 之所以要问：直接归零高压会让任务剩下的点变成"无增益"的假数据，'
                '而界面关了你看不到任何提示。' % who)
            if _ans is None:                  # 取消 → 不关
                return
            _stop_it = (_ans is False)        # 否 → 停止任务

        self.closing = True
        try:
            if self.sock is not None:
                try:
                    if _stop_it:
                        # 中止（不是终止）：当前点采完即停，已采到的点都保留
                        self.send('cancel')
                        time.sleep(0.5)
                    if not busy or _stop_it:
                        # ★ 只有"没任务在跑"或"用户明确要求停"才归零高压。
                        #   "让它跑完"的情形交给 watchdog —— 它知道忙时不该归零，
                        #   等任务结束、无客户端满 8 秒后自己会归。
                        self.sock.sendall(b'hv:0\n')
                        time.sleep(0.4)
                    self.sock.sendall(b'quit\n')    # 只断开本客户端，服务不退出
                    time.sleep(0.4)
                except Exception:
                    pass
                try:
                    self.sock.close()
                except Exception:
                    pass
        except Exception:
            pass
        self.root.destroy()


def main():
    if sp_log:
        # 启动清理：<根>/日志/ 只保留近 sp_log.KEEP_DAYS 天（以前只增不减）
        _del, _kept = sp_log.prune()
        if _del:
            sp_log.write('gui', '日志清理：删除 %d 个超过 %d 天的旧日志（保留 %d 个）'
                                % (_del, sp_log.KEEP_DAYS, _kept))
    # ★★ 2026-10-09 加：界面只许开一个。
    #   双击两次 bat（或以为没起来又开一次）就会有两个界面，而它们**都连着同一个
    #   常驻服务**。后果不是"多一个窗口"这么轻：
    #     · 「仪器占用」的互斥门禁（_instr_busy）是**同一个进程内**的，跨界面无效
    #       ⇒ 界面 B 点「开始扫描」不会被告知"仪器正忙"，命令只是排到队尾，
    #          B 却已经显示"扫描中"；
    #     · 更糟的是 B 点「停止」—— 控制命令是**就地生效**的（apply_control），
    #       会把**界面 A 正在跑的扫描**停掉，A 这边看到的是"扫描莫名中断"。
    #   ⚠ 不能用 daemon 那把锁（服务常驻、一直持着它）；这里是**界面自己的**一把。
    if sp_lock is not None:
        _ok_lk, _holder_lk = sp_lock.acquire('gui', name='gui')
        if not _ok_lk:
            _why = (_holder_lk.get('error')
                    or '已经有「一个界面在跑」（进程 %s，%s）。\n\n'
                       '两个界面会互相打架：这边点的「停止」会把那边正在跑的扫描停掉，\n'
                       '而"仪器占用"的互斥只管得住「同一个界面内」，管不到另一个。\n\n'
                       '请先用已经在跑的那个界面 —— 它就在任务栏里。'
                       % (_holder_lk.get('pid'), _holder_lk.get('owner', 'gui')))
            if _holder_lk.get('error'):
                _why += '\n\n仪器占用状态无法确认 —— 为避免两个界面同时抢仪器，本次不启动。'
            try:
                _r = tk.Tk()
                _r.withdraw()
                messagebox.showwarning('光谱仪控制台', _why)
                _r.destroy()
            except Exception:
                pass
            return 0
        # 进程退出时归还（on_close / 崩溃 / 控制台 Ctrl+C 都走得到）。
        # 硬杀（任务管理器结束）时残留的锁文件由 holder() 按 pid 存活自动清理。
        import atexit
        atexit.register(sp_lock.release, 'gui')
    try:
        root = tk.Tk()
        App(root)
        root.mainloop()
    except Exception:
        import traceback
        tb = traceback.format_exc()
        # ★ 2026-10-08：崩溃日志也统一到 <根>/日志/fatal_YYYYMMDD.log
        #   （以前写 现场验证_SR430快照\gui_fatal.log，且失败静默吞掉）
        if sp_log:
            sp_log.write('fatal', '启动失败：\n%s' % tb)
        try:
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror('光谱仪控制台启动失败',
                                 '程序出错了，详情已写入：\n'
                                 '日志\\fatal_%s.log\n\n' % time.strftime('%Y%m%d')
                                 + tb[-800:])
            r.destroy()
        except Exception:
            pass
        raise


if __name__ == '__main__':
    main()
