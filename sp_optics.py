# -*- coding: utf-8 -*-
"""人工登记的光学条件（程序读不到的项）

为什么需要：Shamrock 出口侧那只狭缝是**手动**的——没有电机、没有编码器，
Andor SDK 完全读不到它。但它是实验条件的一部分（和电动入口缝串联，
共同决定进入 PMT 的光通量），必须记录下来，否则不同日期的 cps 不可比。

本模块只做一件事：读写工作区根目录的 `光学条件.json`。
界面（64 位）和数据后端（32 位）都会 import 它，所以只依赖标准库。

用法：
    import sp_optics
    sp_optics.save(exit_slit_manual='10 µm（刻度 2.0）')
    sp_optics.exit_slit_text()      # → '10 µm（刻度 2.0）'
"""
import datetime
import json
import math
import os
import tempfile
import time

BASE = os.path.dirname(os.path.abspath(__file__))

# ============================================================
#  SR430 参数表（单一来源：32 位后端做校验、64 位界面做显示，共用此表）
# ============================================================

# AUX2 输出电压 → PMT 高压 的倍率（HV = −AUX2 × HV_SCALE）
HV_SCALE = 138.1
# Andor 官方规格：R928 供电上限 1250 V
PMT_V_MAX = 1250.0
# ⇒ AUX2 的安全上限
AUX2_MAX_V = PMT_V_MAX / HV_SCALE          # ≈ 9.05 V

# ============================================================
#  PMT 高压工作点判据（★ 2026-10-20 收敛成唯一来源）
#
#  为什么收敛：改之前"是否在工作点"这句话在三个文件里各写一遍，
#  而且容差还不一样 —— 界面 ±150 V、后端 ±120 V。实测 −880 V 时
#  界面打「高压在工作点 ✅」、后端判「偏离工作点」并在数据头标红，
#  用户按绿灯往下扫，出来的数据后端认为不可比。
#
#  分四档而不是简单二分，是因为不同场景要的是不同档：
#    off        未加高压（<20 V）—— 测到的基本是暗噪声/杂散光
#    low        未达工作点（<800 V）—— 提醒不拦；标定要硬拒
#    ok         在工作点（−1000 V ±120）
#    off_point  偏离工作点 —— 计数率与其他次不可比
#  ⚠ `low` 的 800 V 是**独立**的一条线（fun 2026-10-07 定），
#    不要和 ±120 容差混为一谈：它回答的是"PMT 有没有有效增益"。
# ============================================================
HV_WORK_V = -1000.0        # 工作点
HV_OFF_V = 20.0            # |HV| < 20 V 视为未加高压
HV_LOW_V = 800.0           # |HV| < 800 V 视为未达工作点
HV_WORK_TOL_V = 120.0      # 工作点容差


def hv_workpoint_state(hv):
    """高压 → (state, 文案)。state ∈ 'off' | 'low' | 'ok' | 'off_point'。

    ★ 界面（64 位）与后端（32 位）共用的唯一判据；文案可直接进日志/标签。
    """
    try:
        v = float(hv or 0.0)
    except (TypeError, ValueError):
        return 'off', '高压读数不可用（%r）' % (hv,)
    a = abs(v)
    if a < HV_OFF_V:
        return 'off', '高压未开（%.0f V）—— PMT 无增益，读数基本是暗噪声' % v
    if a < HV_LOW_V:
        return 'low', ('高压 %.0f V 未达工作点（<%.0f V）—— PMT 增益不足，'
                       '计数与其他次不可比' % (v, HV_LOW_V))
    if abs(a - abs(HV_WORK_V)) < HV_WORK_TOL_V:
        return 'ok', '高压在工作点 ✅（−1000 V）'
    return 'off_point', '高压 %.0f V 偏离工作点 −1000 V —— 计数率与其他次不可比' % v


# ============================================================
#  AUX 只读诊断（★ 2026-10-26 方案 E）
#
#  AUX1 已接 TRIGGER（模式 B 的回环触发源；模式 A 必须停在 0 V），
#  AUX2 已接 PMT Remote In。两路都不能当通用辅助 IO 自由改。
#  这里只根据"已经读回的值 + 当前模式"判断是否接错/残留，**不写任何寄存器**。
# ============================================================
AUX1_REST = 0.0          # 静止值
AUX1_GATE_ON = 5.0       # 采集开门
AUX1_GATE_OFF = -5.0     # 采集关门
AUX1_TOL_V = 0.05        # 判"停在 0 V"的容差
AUX_GATE_TOL_V = 0.2     # 判"停在 ±5 V 门控电平"的容差


def _aux_num(v):
    try:
        f = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _aux_row(key, val, actual, expected, level, short, detail):
    return {'key': key, 'name': key, 'actual': val, 'actual_text': actual,
            'expected': expected, 'level': level, 'short': short,
            'detail': detail}


def aux_diagnose(trig_mode, hv_mode, aux1, aux2, registered=None,
                 acquiring=False):
    """AUX1/AUX2 只读诊断 → dict(level, rows, trig_mode, hv_mode)。

    level ∈ 'ok' | 'unknown' | 'warn' | 'bad'。
    rows 每项：key / actual / actual_text / expected / level / short / detail。

    ★ 纯函数：不读仪器、不写寄存器。
    """
    t = (trig_mode or '').strip().upper()
    if t not in _TRIG_KEYS:
        t = TRIG_DEFAULT
    h = (hv_mode or '').strip().lower()
    if h not in _HV_KEYS:
        h = HV_DEFAULT
    a1 = _aux_num(aux1)
    a2 = _aux_num(aux2)
    rows = []

    exp1 = ('0.000 V（静止）' if t == 'A'
            else '0 V 静止；采集时 ±5 V')
    if a1 is None:
        rows.append(_aux_row('AUX1', None, '—（未读到）', exp1, 'unknown',
                             'AUX1 读数不可用',
                             'GPIB 没有返回 AUX1? —— 先确认 SR430 连接与地址。'))
    elif abs(a1 - AUX1_REST) <= AUX1_TOL_V:
        rows.append(_aux_row('AUX1', a1, '%.3f V' % a1, exp1, 'ok',
                             '静止位 0 V',
                             'AUX1 停在 0 V，不会与外部 TTL 抢线。'))
    elif t == 'A':
        rows.append(_aux_row('AUX1', a1, '%.3f V' % a1, exp1, 'bad',
                             '模式 A 下必须为 0 V',
                             '模式 A 用外部 TTL 触发；AUX1 有输出会与外部触发源'
                             '抢同一条 TRIGGER 线。'))
    else:
        at_gate = min(abs(a1 - AUX1_GATE_ON),
                      abs(a1 - AUX1_GATE_OFF)) <= AUX_GATE_TOL_V
        if at_gate and acquiring:
            rows.append(_aux_row('AUX1', a1, '%.3f V' % a1, exp1, 'ok',
                                 '采集中：门控电平',
                                 '任务进行中，AUX1 正在输出门控脉冲（+5 / −5 V），'
                                 '属正常。'))
        elif at_gate:
            rows.append(_aux_row('AUX1', a1, '%.3f V' % a1, exp1, 'warn',
                                 '停在 ±5 V 门控电平',
                                 '没有任务时 AUX1 应回 0 V；停在 ±5 V 说明上一次'
                                 '采集可能未收尾，再跑一次单次读数可复位。'))
        else:
            rows.append(_aux_row('AUX1', a1, '%.3f V' % a1, exp1, 'bad',
                                 'AUX1 电平异常',
                                 '既不是 0 V 也不是 ±5 V；检查是否有外部设备'
                                 '并接在 AUX1 / TRIGGER 线上。'))

    if h == 'local':
        exp2 = '0 V（Local 不参与高压）'
        try:
            _reg = float(registered) if registered not in (None, '') else None
        except (TypeError, ValueError):
            _reg = None
        if _reg is not None and not math.isfinite(_reg):
            _reg = None
        if _reg is None:
            _reg_txt = '尚未登记实际高压'
        elif not _reg:
            _reg_txt = '登记 0 V（未加高压）'
        else:
            _reg_txt = '实际高压按登记值 %.0f V' % _reg
        if a2 is None:
            rows.append(_aux_row('AUX2', None, '—（未读到）', exp2, 'ok',
                                 '读数不可用（不影响 Local）',
                                 'Local 用面板电位器；AUX2 读数不参与高压判定，'
                                 + _reg_txt + '。'))
        elif abs(a2) <= 0.01:
            rows.append(_aux_row('AUX2', a2, '%.3f V' % a2, exp2, 'ok',
                                 '0 V（Local 下无作用）',
                                 'AUX2 停在 0 V；当前高压由面板电位器决定，'
                                 + _reg_txt + '。'))
        else:
            _est = -abs(a2) * HV_SCALE
            rows.append(_aux_row('AUX2', a2, '%.3f V' % a2, exp2, 'warn',
                                 'Local 下有残留电平',
                                 '当前 Local 不受影响；但切回 Remote 会立刻按'
                                 ' %.3f V 加压（≈ −%.0f V），切换前先归零。'
                                 % (a2, abs(_est))))
    else:
        exp2 = '−%.3f V ≈ −1000 V' % (abs(HV_WORK_V) / HV_SCALE)
        if a2 is None:
            rows.append(_aux_row('AUX2', None, '—（未读到）', exp2, 'bad',
                                 'AUX2 读不到 ⇒ 高压未知',
                                 'Remote 下高压只能由 AUX2 换算；读不到不能当作'
                                 ' 0 V，先查 GPIB。'))
        elif abs(a2) > AUX2_MAX_V + 1e-9:
            rows.append(_aux_row('AUX2', a2, '%.3f V' % a2, exp2, 'bad',
                                 'AUX2 超过安全上限',
                                 '%.3f V 超过 ±%.2f V（PMT 1250 V 上限），'
                                 '必须立即降回。' % (a2, AUX2_MAX_V)))
        else:
            hv = -abs(a2) * HV_SCALE
            st, txt = hv_workpoint_state(hv)
            _lv = 'ok' if st == 'ok' else 'warn'
            _short = {'ok': '在工作点', 'off': '高压未开',
                      'low': '未达工作点',
                      'off_point': '偏离工作点'}.get(st, st)
            rows.append(_aux_row('AUX2', a2,
                                 '%.3f V → %.0f V' % (a2, hv), exp2, _lv,
                                 _short, txt))

    _rank = {'ok': 0, 'unknown': 1, 'warn': 2, 'bad': 3}
    _worst = max(rows, key=lambda r: _rank.get(r['level'], 1))['level']
    return {'level': _worst, 'rows': rows,
            'trig_mode': t, 'hv_mode': h,
            'aux1': a1, 'aux2': a2}


def hv_effective(hv_mode, aux2, registered):
    """按增压方式给出生效高压 → (V 或 None, 来源)。

    来源 ∈ 'remote_aux2' | 'remote_unreadable' | 'local_registered' | 'local_unregistered'

    ★ 这是"高压到底是多少"的唯一取数口径（2026-10-23 fun）：
      Remote → AUX2 在线换算；Local → 面板读数的人工登记值。
      Local 下 **AUX2 与实际高压无关**，绝不能拿它当高压用（会把面板 −1000 V
      显示成 0 V，或拿一个残留值当真实值）。读不到就返回 None —— "未知"≠"0 V"。
    """
    h = (hv_mode or '').strip().lower()
    if h == 'local':
        # ★ 2026-10-28：`registered` 的 None = 未登记（未知）；0.0 = 明确登记"未加高压"。
        #   两者必须分开 —— 旧实现把 0 也当"未登记"，于是显式登记 0 V 时数据头
        #   回退去读盘上的旧值，把"高压关着"写成 −1000 V。
        if registered in (None, ''):
            return (None, 'local_unregistered')
        try:
            v = float(registered)
        except (TypeError, ValueError):
            return (None, 'local_unregistered')
        if not math.isfinite(v) or abs(v) > PMT_V_MAX:
            return (None, 'local_unregistered')
        return ((-abs(v)) if v else 0.0, 'local_registered')
    try:
        a = float(aux2) if aux2 not in (None, '') else None
    except (TypeError, ValueError):
        a = None
    if a is not None and not math.isfinite(a):
        a = None
    if a is None:
        return (None, 'remote_unreadable')
    return (-abs(a) * HV_SCALE, 'remote_aux2')


# ============================================================
#  数据来源文案（唯一来源）
#
#  为什么要集中在这里：同一个事实（高压是多少、从哪来）会在**四处**出现 ——
#  数据头、界面摘要、测试报告、基线条件比对。以前各写各的，结果 Local 下
#  会出现"AUX2 在线读回"与"人工登记"两种说法并存，测试说人工、数据头说在线。
#  界面（64 位）与后端（32 位）都 import 本模块 ⇒ 一处改，两处生效。
#
#  纪律（fun 2026-10-23）：**来源必须写在界面上**；
#  **同一事实只用一套口径**（数据头与测试不得互相矛盾）。
# ============================================================
HV_SOURCE_TEXT = {
    'remote_aux2': u'AUX2 在线读回',
    'remote_unreadable': u'未知（AUX2 读失败 —— "读不到"≠"没高压"）',
    'local_registered': u'人工登记（Local 面板手动，非在线读取）',
    'local_unregistered': u'未知（Local 未登记实际高压 —— 程序读不到）',
}


def hv_source_text(source):
    """高压来源代码 → 人话。数据头 / 界面 / 测试共用这一句。"""
    return HV_SOURCE_TEXT.get(source or '', u'未知')


TRIG_SOURCE_TEXT = {
    'A': u'外部 TTL 边沿触发（外部源，t=0 有物理意义）',
    'B': u'内部 AUX1 自触发（t=0 无物理零点）',
}


def trig_source_text(mode):
    """触发方式代码 → 人话。"""
    return TRIG_SOURCE_TEXT.get((mode or '').strip().upper(), u'未知')


# 触发方式对"时间轴"的判据（数据头 / 摘要 / 手册共用一句话）
TRIG_TIME_AXIS_TEXT = {
    'A': u'模式 A 外部 TTL 触发：t=0 来自外部源，有物理意义',
    'B': u'模式 B 无物理零点（只能比较相对时间，不可作寿命结论）',
}

# CSV 头里的短标签（机器可解析，别写成人话）
TRIG_CSV_TEXT = {
    'A': '外部TTL(模式A)',
    'B': '内部AUX1(模式B)',
}


def trig_csv_text(mode):
    """触发方式代码 → CSV 头里的短标签。"""
    return TRIG_CSV_TEXT.get((mode or '').strip().upper(), '未知')


def trig_mode_label(mode):
    """触发方式代码 → 登记项标签（纯查表，不读盘；未知值返回"未知"）。

    ★ 与 trig_mode_text() 的区别：那个读盘取**当前登记值**，这个查**给定的值** ——
      报告/数据头要写的是"本次用的那个"，不是"现在盘上登记的是哪个"。
    """
    _m = (mode or '').strip().upper()
    for _k, _label in TRIG_MODES:
        if _k == _m:
            return _label
    return u'未知'


def hv_mode_label(mode):
    """增压方式代码 → 登记项标签（纯查表，不读盘；未知值返回"未知"）。"""
    _m = (mode or '').strip().lower()
    for _k, _label in HV_MODES:
        if _k == _m:
            return _label
    return u'未知'


# 可读写参数。依据 2026-09-22 GPIB 实测：下列查询形式均有响应。
# 实测无响应、不可加入的：GATE? CONF? DSPL? SCL? CRST? MSKD? NEWC? SSCN?(查询) AUXV?(全部形式)
# 字段：(命令, 中文名, 类型, 最小, 最大, 说明)
SR430_PARAMS = [
    ('BWTH', 'Bin 宽度档', int, 0, 19, '0=5ns … 19=10.486ms，档位非线性'),
    ('BREC', '记录长度(K bins)', int, 1, 16, '命令值 = K 数（1K~16K）；本程序固定 1K'),
    ('RSCN', '每轮记录数', int, 1, 65535, '0=无限；本程序固定 1（配合 1024-bin 读取）'),
    ('BCLK', 'Bin 时钟源', int, 0, 1, '0=内部 1=外部'),
    ('BOFF', '触发偏置(bins)', int, 0, 16320, '触发后延迟的 bin 数；步进 16'),
    ('ACMD', '累加模式', int, 0, 1, '0=累加 1=交替（2=外部累加：当前采集路径不支持）'),
    ('OUTP', '输出接口', int, 0, 1, '0=RS232 1=GPIB'),
    ('DCLV', '鉴别器阈值(V)', float, -0.300, 0.300, '脉冲幅度门槛，过低会抬高本底'),
    ('DCSL', '鉴别器沿', int, 0, 1, '斜率/沿选择'),
    ('TRLV', '触发电平(V)', float, -2.000, 2.000, '外触发比较电平；步进 1 mV'),
    ('TRSL', '触发沿', int, 0, 1, '斜率/沿选择'),
]

# 参数步进（★ rc61：与硬件手册对齐；界面上允许输入更细的值时，后端按此量化）
SR430_STEPS = {
    'TRLV': 0.001,      # 1 mV
    'DCLV': 0.0002,     # 0.2 mV
    'BOFF': 16,         # 16 bins
}

# 只读参数：物理上接了外部电路，改动会破坏采集时序或损伤器件 → 界面只读、后端拒绝写入
SR430_READONLY = {
    'AUX1': '触发同步输出（已接 trigger in）—— 采集时序内部使用，禁止手动更改',
    'AUX2': 'PMT 高压控制（HV = −AUX2 × 138.1）—— 请走高压通道，带上限校验',
    # ★ rc58（安全加固）：这两项会把程序自己的控制/读数链路改坏。
    #   OUTP=0 切到 RS232 ⇒ GPIB 失联，高压可能残留在 PMT 上；
    #   BCLK=1 外部时钟 ⇒ 与固定的 1024-bin/窗口口径不一致，谱会静默错位。
    'OUTP': '输出接口固定为 GPIB（0=RS232 会让程序失去控制链路）—— 禁止手动更改',
    'BCLK': 'Bin 时钟源固定为内部（外部时钟会打乱 1024-bin 口径）—— 禁止手动更改',
}
FILE = os.path.join(BASE, '光学条件.json')

# ============================================================
#  采集模式（接线方式）—— 人工登记，程序读不到
#
#  为什么必须登记：同一套仪器能接成好几种线，而**接法决定数据能怎么用**：
#
#    · 触发方式
#        模式 B = AUX1 内部自触发。t=0 由程序制造，**没有物理意义** ⇒
#                 只能看相对时间（秒~小时级漂移/稳定性），**不能据此下寿命结论**。
#        模式 A = 外部 TTL 边沿触发（如放电同步信号）。才有真实 t=0。
#        2026-10-20 起模式 A 已进采集路径（read_once/read_records 不发 AUX1
#        门控脉冲，改等外部边沿）；2026-11-11 S4 真机验收四条通过。
#        已验证边界：正脉冲/上升沿、1 Hz、nrec≤10；负脉冲与更高频率未验，
#        且 t=0 尚无真实放电同步（G1）⇒ 仍不可用于寿命结论。
#
#    · 增压方式
#        remote = Remote 控压：程序经 AUX2 设定并可读回（HV = −AUX2 × 138.1）。
#        local  = Local：靠电源面板电位器手动升压，程序**既读不到也设不动**，
#                 此时数据头里的 HV 只是 AUX2 的残留值，**不可信**。
#
#  不写进数据的后果：三个月后拿到 CSV，根本不知道当时是哪种接法 ——
#  而这个信息直接决定"这份数据能不能拿来做时间分辨"。
# ============================================================
TRIG_MODES = (
    ('B', '模式 B · 内部自触发（AUX1）'),
    ('A', '模式 A · 外部 TTL 触发'),
)
HV_MODES = (
    ('remote', 'Remote · 程序控压（AUX2）'),
    ('local', 'Local · 面板电位器手动'),
)
TRIG_DEFAULT = 'B'
HV_DEFAULT = 'remote'

DEFAULTS = {
    'exit_slit_manual': '',   # 出口手动狭缝：登记值（自由文本，可为 '全开' 等）
    'trig_mode': TRIG_DEFAULT,  # 触发方式（人工登记）
    'hv_mode': HV_DEFAULT,      # 增压方式（人工登记）
    # ★ 2026-10-20（fun）：Local 下"实际高压"登记一次就落盘，任务启动直接用它。
    #   空串 = 未登记（任务启动时会再问；Remote 下这个字段不参与任何判据）。
    'hv_manual': '',
    # ★ 2026-11-03：模式 A 外部触发频率（Hz，人工登记）。'' / 0 = 未登记。
    #   只用于 SR430 的 Tbusy 上限判断与每点耗时估算，不改变采集时序。
    'trig_hz': '',
    'updated': '',
    'note': '',
}


def _read_raw():
    """读并解析 `光学条件.json` 原始内容 → (dict|None, state, detail)。

    state ∈ 'ok' | 'missing' | 'unreadable' | 'corrupt' | 'not_dict'
    """
    try:
        with open(FILE, encoding='utf-8') as f:
            raw = f.read()
    except FileNotFoundError:
        return None, 'missing', u'文件不存在'
    except OSError as e:
        return None, 'unreadable', u'读取失败：%r' % (e,)
    try:
        got = json.loads(raw)
    except ValueError as e:
        return None, 'corrupt', u'JSON 损坏：%s' % (e,)
    if not isinstance(got, dict):
        return None, 'not_dict', u'顶层不是对象（实际 %s）' % type(got).__name__
    return got, 'ok', ''


def config_state():
    """只读判断 `光学条件.json` 是否可用 → (state, detail)。

    ★ rc45（P0-01 模式读取 fail-safe）：`load()` 为了显示/兼容，读不到时返回
      DEFAULTS（hv_mode='remote'）。但「文件坏了」与「文件里写了 remote」是两回事 ——
      判据路径必须能区分：没有可靠证据 ⇒ 模式状态 = 未知，不能当成已登记事实。
    """
    _got, st, detail = _read_raw()
    return st, detail


def load():
    d = dict(DEFAULTS)
    try:
        with open(FILE, encoding='utf-8') as f:
            got = json.load(f)
        if isinstance(got, dict):
            d.update(got)
    except (OSError, ValueError):
        pass
    return d


def atomic_write_text(path, text, encoding='utf-8', retries=3, retry_delay=0.05):
    """原子写文本：先写同目录临时文件，再 `os.replace` 覆盖。**唯一实现**。

    ★ 为什么需要（2026-10-20 审查结论）
      直接 `open(path, 'w')` 是"先截断、再慢慢写"：写到一半崩溃
      （掉电 / 进程被杀 / 磁盘满）⇒ 文件变成空的或半截的。
      而所有读侧都是 `except (OSError, ValueError): return None` 静默吞
      ⇒ 现场表现为"基线不扣了 / 配置回默认了，但没有任何报错"。
      `os.replace` 在同盘 NTFS 上是原子的：读者要么看到旧内容，
      要么看到新内容，永远看不到半个文件。
    """
    d = os.path.dirname(os.path.abspath(path)) or '.'
    # ★ rc59：随机临时名 + O_EXCL 创建（mkstemp），避免固定 `.tmp` 被
    #   预先放置符号链接/硬链接后跟随写入。
    fd, tmp = tempfile.mkstemp(prefix='.%s.' % os.path.basename(path),
                               suffix='.tmp', dir=d)
    try:
        with os.fdopen(fd, 'w', encoding=encoding, newline='') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        # ★★ 2026-11-11 真机（模式 A 首轮上线验证，N2）：Windows 上 `os.replace`
        #   会被外部进程**短暂**占用而抛 PermissionError(13, '拒绝访问') ——
        #   杀软实时扫描 / 搜索索引 / 另一个进程正持有目标文件句柄。
        #   现场表现极具误导性：`mode:trig=A` 只出一条橙字警告，采集闸门
        #   随后才拦，人很容易以为已经切档了（当天两次踩到）。
        #   ⇒ 有界重试：默认 3 次 × 50 ms，只重试 PermissionError，
        #     其余异常照旧立刻抛；总代价 ≤0.1 s，不会长阻塞。
        for _i in range(max(1, int(retries))):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if _i + 1 >= max(1, int(retries)):
                    raise
                time.sleep(retry_delay)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def save(**kw):
    """更新登记项（原子写：先写临时文件再替换，避免读到半个文件）"""
    d = load()
    d.update(kw)
    d['updated'] = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    atomic_write_text(FILE, json.dumps(d, ensure_ascii=False, indent=1))
    return d


def exit_slit_text():
    """返回登记的出口手动狭缝值（未登记返回空串）"""
    return (load().get('exit_slit_manual') or '').strip()


# ---- 出口手动狭缝：旋钮螺旋刻度 → 缝宽 ----
# ⚠⚠ 2026-10-07 fun 明确纠正：**没有固定的换算关系**。
#   之前这里假设 "1 小格 = 10 µm"（依据是 2026-09-22 的一次机械量测），
#   并据此在界面上显示"= xxx µm" —— 这个换算**不成立**，会让人误以为
#   登记了刻度就等于登记了缝宽 µm 值，进而拿它做跨次定量比较。
#   正确做法（fun 的要求）：**只登记螺旋刻度原值**，不做任何换算；
#   刻度是机械旋钮上的读数，它与实际缝宽的关系会随装配/磨损变化，
#   必须靠"同一刻度 + 同一组数据"才能自洽比较。
#   ⇒ 保留 slit_from_slots / slots_to_um 仅为兼容旧数据，**界面不再展示换算结果**。
SLOT_UM = 10.0            # 【已废弃】仅用于解读历史登记值，不要在界面上展示
SLOT_MAX = 300            # 满量程 300 小格（= EXIT_SLOT_FULL_SCALE 的历史别名，新代码别用）

# ---- 出口手动狭缝：螺旋刻度满量程（现场规格，**不是**缝宽换算）----
# ★ 2026-10-08（fun 现场提供，写入程序）：这把出口手动狭缝的螺旋刻度
#   满量程 = 300 小格；当天实测登记值 = 25 小格。
#   ⚠ 它只是**刻度域的边界**，唯一用途是校验人工登记值有没有填错。
#     **不是**刻度→缝宽的换算关系 —— 那条关系至今没有定论：手册里能查到的
#     只有 Andor 原厂**电动**狭缝组件（Shamrock 500i 用户指南 §4.6：
#     缝宽 10~2500 µm、步进 2.5 µm），而现场这只出口狭缝是**手动件、SDK 读不到**，
#     手册没有它的规格；刻度与缝宽的对应随装配深度变（2026-09-23 实测拧 33 小格
#     cps 不升，r=0.336）。⇒ 界面/数据/文档一律只登记刻度原值。
EXIT_SLOT_FULL_SCALE = 300


def exit_slot_validate(text):
    """校验人工登记的出口狭缝刻度 → (状态, 提示文本)。

    状态：'empty' 未登记 | 'ok' 在量程内 | 'out' 超量程 | 'text' 自由文本
    ★ 只判"刻度域"，**绝不换算 µm**（刻度与缝宽没有确定关系，fun 2026-10-07）。
    """
    s = (text or '').strip()
    if not s:
        return 'empty', '未登记'
    try:
        n = float(s)
    except (TypeError, ValueError):
        return 'text', '自由文本登记（非纯刻度值）'
    if not math.isfinite(n):
        return 'text', '自由文本登记（非纯刻度值）'
    if n < 0 or n > EXIT_SLOT_FULL_SCALE:
        return 'out', '刻度 %g 超出满量程 %d 格，请核对旋钮读数' % (n, EXIT_SLOT_FULL_SCALE)
    if abs(n - round(n)) > 1e-9:
        return 'ok', '刻度 %.1f / %d 格' % (n, EXIT_SLOT_FULL_SCALE)
    return 'ok', '刻度 %d / %d 格' % (int(round(n)), EXIT_SLOT_FULL_SCALE)


def slit_from_slots(slots):
    """小格数 → 出口缝宽 µm（超量程按满量程截断）"""
    return max(0.0, min(float(slots), SLOT_MAX)) * SLOT_UM


def slots_to_um(text):
    """登记值是「纯数字（小格数）」时返回缝宽 µm，否则 None"""
    try:
        n = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    if n < 0 or n > SLOT_MAX + 1:
        return None
    return slit_from_slots(n)


# ============================================================
#  Shamrock 光学件的合法取值表（★ 2026-10-14 fun：输入控件限值 + 滤光片轮改下拉）
#
#  为什么放在这个模块：界面（64 位）与后端（32 位）必须用**同一份口径**，
#    而两侧解释器不能互相 import（CONTRIBUTING 铁律 7）⇒ 放共用的 sp_optics。
#
#  依据（全部连机实读，不是抄手册）：
#    · 滤光片轮 **6 位**（Andor SDK 常量 SHAMROCK_FILTERMAX=6）；
#      2026-09-20 总检用 ShamrockGetFilterInfo 逐位读出名称 = Filter 1 ~ Filter 6
#      —— SDK 不返回自定义名称 ⇒ 没有"型号"可列，只能按**位号**限制；
#      本机当前在第 1 位。各位实际装什么镜片**现场未拆查**
#      （手册原话：现场拆看 / 查采购单）⇒ 换位前先确认该位装的是什么。
#    · 光栅转塔 **3 位**（SHAMROCK_TURRETMAX=3），本机只装 2 片
#      （闪耀 300 / 850 nm，第 3 位空置）⇒ 合法值只有 1 / 2。
#    · 电动入口狭缝宽度可设范围 **10~2500 µm**（Andor 用户指南 §4.6）。
#    · 波长 **0~2000 nm**（2026-09-20 总检读出侧出口软限 = 0~2000 nm）。
# ============================================================
# ============================================================
# 光栅闪耀波长 / 效率分界 / 切换耗时（★ 2026-10-20 收敛为唯一来源，审查第 17 条）
#   · 硬件实测：2026-09-17/18 用 ShamrockGetGratingInfo 连机读出
#   · 以前这三组值在 sp_gui 和 py32/sp_worker 各写一份（GRATING_SWITCH_S=62.0
#     两边都有、分界 575 一边由公式算一边写字面量）—— 与高压判据那条同类的
#     "同一个常数两处口径"，改一处漏一处就会静默不一致。现在两侧都从这里取。
# ============================================================
GRATING_BLAZE = {1: 300.0, 2: 850.0}          # 1200 l/mm，闪耀波长（nm）
GRATING_NAMES = {1: u'光栅 1（闪耀 300 nm）', 2: u'光栅 2（闪耀 850 nm）'}
GRATING_LABEL = {1: u'闪耀 300 nm', 2: u'闪耀 850 nm'}
# 转塔切换的机械耗时（2026-09-27 实测 56~62 s，取上界）。
# ⚠️ 只用于**耗时预估**：真实等待以 SDK 阻塞调用返回为准，不参与任何等待逻辑。
GRATING_SWITCH_S = 62.0

# ---- PMT 响应截止（★ 2026-10-24 验收测试 L4 判据）----
# 探测器是 Hamamatsu R928：响应截止 ≈900 nm。单色仪机械行程能到 1414 nm，
# 但**探测器到不了** —— 超过 900 nm 灵敏度只剩可见段的 1~3%，扫了也测不到。
# 选 Ar 参考线时定过同一条口径（≤870 nm 尾端仍有 1~3%，见 py32/sp_peaks.AR_LINES），
# 这里收敛成常量给验收测试用，不再在各处写第二遍。
PMT_RESP_MAX_NM = 900.0


def grating_cross_nm():
    """两片光栅效率相等的分界波长 = 两个闪耀波长的**算术中值**（= 575 nm）。

    推导（一级效率标量近似 η = sinc²(π(1 − λ_b/λ))，sinc² 是偶函数）：
        令 |1 − 300/λ| = |850/λ − 1|，在 300 < λ < 850 内两者同号 ⇒
        1 − 300/λ = 850/λ − 1 ⇒ λ = (300 + 850)/2 = 575 nm。
    ⚠️ 这是**模型估算**，真机效率还受镀层、刻槽形状、异常（Wood anomaly）影响 ——
       该用哪片最终要靠实测（见 docs/contract/核查_光栅闪耀波长与扫描波段匹配.md）。
    """
    return (GRATING_BLAZE[1] + GRATING_BLAZE[2]) / 2.0


# 波长扫描「按波长自动换光栅」的默认分界（规则固定，方向不可反：
# λ ≤ 分界 → 光栅 1；λ > 分界 → 光栅 2 —— 短波配 UV 闪耀片、长波配近红外片）。
GRATING_CROSS_NM = grating_cross_nm()

# ============================================================
# 暗本底统计（★ 2026-10-20 收敛为唯一实现，审查第 17 条）
#   · 以前 py32/sp_worker.do_darkbase 与 py32/spectro_console.do_darkbase 各写
#     一份 mean/std/cv —— 控制台少 min/max、worker 的 CV 有 mean==0 保护而
#     控制台是 `if mean else 0.0`（mean 为 0.0 时同样短路，但写法不同步）。
#   · 现在两侧都调这个函数；界面上显示的"均值 ± 标准差（CV）"也由它保证同口径。
# ============================================================
def darkbase_stats(vals):
    """一串 cps → {'n','mean','std','min','max','cv','ts'}（ts = 当前时间字符串）。

    vals 少于 1 个时 mean/std/cv 取 0.0、min/max 取 0.0（调用方先自己判点数）。
    """
    import statistics as _st
    n = len(vals)
    if n == 0:
        return {'n': 0, 'mean': 0.0, 'std': 0.0, 'min': 0.0, 'max': 0.0,
                'cv': 0.0, 'ts': time.strftime('%Y-%m-%d %H:%M:%S')}
    mean = _st.mean(vals)
    std = _st.pstdev(vals) if n > 1 else 0.0
    return {'n': n, 'mean': mean, 'std': std,
            'min': min(vals), 'max': max(vals),
            'cv': (std / mean * 100.0 if mean else 0.0),
            'ts': time.strftime('%Y-%m-%d %H:%M:%S')}

FILTER_MIN = 1
FILTER_MAX = 6
# 下拉用的位号（字符串：直接进 ttk.Combobox 的 values）
FILTER_POSITIONS = tuple(str(i) for i in range(FILTER_MIN, FILTER_MAX + 1))
FILTER_DEFAULT = '1'
# 光栅：本机 2 片（第 3 位空置）
GRATING_POSITIONS = ('1', '2')
# 出口摆镜（SDK 索引 2）：
#   0 = 直通（掉电自然回落位，光到不了 PMT）
#   1 = 侧出 → PMT（测量标准位）
# ★ 2026-11-02：摆镜此前只能在 setup:mono / flipper_home.py 里改，界面没有
#   入口，脚本发 `optics:flipper=` 还会被静默丢掉。这里补上与其它光学件
#   同一套合法值/校验/文案，界面与后端共用。
FLIPPER_MIN = 0
FLIPPER_MAX = 1
FLIPPER_POSITIONS = ('1', '0')     # 下拉顺序：标准位（侧出）在前
# 电动入口狭缝宽度量程（µm）
SLIT_UM_MIN = 10.0
SLIT_UM_MAX = 2500.0
# 波长量程（nm）
# ★★ 2026-11-10：上限由 2000 收紧到 **1414**（= 光栅机械限）。
#   2000 是 SDK 报的"侧出口软限"（GetCCDLimits(port=1)），但**光栅转不到**：
#   真机实测 GetWavelengthLimits(0, 1) = 0–1414.3、G2 = 0–1414.5（SR-2357）。
#   取 1414.0 作为两片的公共上限，留 0.3–0.5 nm 余量。
#   原来的后果：界面放过 1415–2000 的输入，直到 SDK 返回 20267(P2INVALID) 才失败 ——
#   "界面允许、仪器做不到"正是要消掉的那类假象（rc7 起这类错误也会直接说清原因）。
#   下限仍留 0（光栅能转到 0；实际工作段 200–800 由扫描页的起止校验另行约束）。
WL_MIN = 0.0
WL_MAX = 1414.0


def _num(text):
    """字符串 → float；不是数字（含空串 / None / NaN / Inf）返回 None。

    ★ 2026-10-24（P1）：`float('nan')` / `float('inf')` 能被 float() 接受，
      而所有范围比较对 NaN 都为 False ⇒ 校验器会"放行" NaN，随后
      int(round(nan)) 抛异常（界面回调直接崩）。这里统一挡掉。
    """
    try:
        v = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def filter_validate(text):
    """滤光片位号 → (ok, 值, 说明)。

    合法 = 1~6 的**整数**位号；0、7、-1、'abc'、'1.5' 一律拒绝 ——
    越界值下发到 SDK 只会静默失败（返回错误码），而界面还显示"成功"。
    """
    v = _num(text)
    if v is None:
        return False, None, '必须是数字位号（1~%d）' % FILTER_MAX
    if abs(v - round(v)) > 1e-9:
        return False, None, '必须是整数位号（1~%d），不支持小数' % FILTER_MAX
    i = int(round(v))
    if not (FILTER_MIN <= i <= FILTER_MAX):
        return False, None, ('位号 %d 超出滤光片轮量程 1~%d（该轮共 %d 位，'
                             '本机现用第 1 位）' % (i, FILTER_MAX, FILTER_MAX))
    return True, i, '第 %d 位' % i


def grating_validate(text):
    """光栅位号 → (ok, 值, 说明)。转塔 3 位只装 2 片 ⇒ 合法值 1 / 2。"""
    v = _num(text)
    if v is None:
        return False, None, '必须是数字位号（1 或 2）'
    if abs(v - round(v)) > 1e-9:
        return False, None, '必须是整数位号（1 或 2）'
    i = int(round(v))
    if i not in (1, 2):
        return False, None, ('位号 %d 不合法：转塔共 3 位，本机只装 2 片'
                             '（第 3 位空置）⇒ 只能选 1 或 2' % i)
    return True, i, '光栅 %d' % i


def flipper_validate(text):
    """出口摆镜端口 → (ok, 值, 说明)。

    SDK 里出口摆镜只有两个位置：
      0 = 直通（掉电自然回落位，光到不了 PMT）
      1 = 侧出 → PMT（测量标准位）
    非整数 / 越界（2、-1、'abc'、'0.5'）一律拒绝 —— 越界值下发只会拿到
    错误码，而日志还写"摆镜 → 位置 N"，人会以为仪器真的动了。
    """
    v = _num(text)
    if v is None:
        return False, None, '必须是数字端口（0 或 1）'
    if abs(v - round(v)) > 1e-9:
        return False, None, '必须是整数端口（0 或 1）'
    i = int(round(v))
    if i not in (FLIPPER_MIN, FLIPPER_MAX):
        return False, None, ('端口 %d 不合法：出口摆镜只有 0（直通/归位）'
                             '/ 1（侧出 → PMT）' % i)
    return True, i, ('1（侧出 → PMT）' if i == 1 else '0（直通/归位）')


def slit_validate(text):
    """电动入口狭缝宽度（µm）→ (ok, 值, 说明)。量程 10~2500 µm。"""
    v = _num(text)
    if v is None:
        return False, None, '必须是数字（µm）'
    if not (SLIT_UM_MIN - 1e-9 <= v <= SLIT_UM_MAX + 1e-9):
        return False, None, ('%.4g µm 超出可设范围 %g~%g µm'
                             % (v, SLIT_UM_MIN, SLIT_UM_MAX))
    return True, v, '%.4g µm' % v


def wl_validate(text):
    """波长（nm）→ (ok, 值, 说明)。量程 0~2000 nm（侧出口软限）。"""
    v = _num(text)
    if v is None:
        return False, None, '必须是数字（nm）'
    if not (WL_MIN - 1e-9 <= v <= WL_MAX + 1e-9):
        return False, None, ('%.4g nm 超出单色仪量程 %g~%g nm'
                             % (v, WL_MIN, WL_MAX))
    return True, v, '%.4g nm' % v


# ============================================================
# 光学件规格注册表（★ 2026-10-20，审查第 20 条）
#   · 装第 6 位滤光片、加第 3 片光栅、改狭缝量程 ⇒ **只改这一张表**。
#   · 校验器、界面文案、控制台说明、发布包里的检查脚本全部从它生成 ——
#     以前这三处各手写一遍"波长 0~2000｜入缝 10~2500｜光栅 1/2｜滤光片 1~6"
#     （`tools/grating_filter_check.py` 甚至写死 `range(1, 7)`），
#     改量程时漏一处的表现是"别处说的范围和我这不一样"，很难查。
#   · 取值仍以上面的 FILTER_MIN/MAX、SLIT_UM_MIN/MAX、WL_MIN/MAX 为准
#     （那些常量被大量引用），这里只做**汇总 + 派生文案**，不另存一份数字。
# ============================================================
OPTICS_SPECS = {
    'wl': {
        'name': u'波长', 'unit': u'nm', 'kind': 'range',
        'min': WL_MIN, 'max': WL_MAX,
        'note': u'侧出口软限',
        'validate': wl_validate,
    },
    'slit': {
        'name': u'入缝', 'unit': u'µm', 'kind': 'range',
        'min': SLIT_UM_MIN, 'max': SLIT_UM_MAX,
        'note': u'电动入口狭缝可设范围（Andor 用户指南 §4.6）',
        'validate': slit_validate,
    },
    'grating': {
        'name': u'光栅', 'unit': u'位', 'kind': 'enum',
        'choices': GRATING_POSITIONS,
        'note': u'转塔共 3 位，本机只装 2 片（第 3 位空置）',
        'validate': grating_validate,
    },
    'filter': {
        'name': u'滤光片', 'unit': u'位', 'kind': 'enum',
        'choices': FILTER_POSITIONS,
        'note': u'共 %d 位，本机现用第 1 位' % FILTER_MAX,
        'validate': filter_validate,
    },
    'flipper': {
        'name': u'出口摆镜', 'unit': u'位', 'kind': 'enum',
        'choices': FLIPPER_POSITIONS,
        'note': u'0 = 直通/归位（光到不了 PMT），1 = 侧出 → PMT',
        'validate': flipper_validate,
    },
}
# 界面 / 控制台 / 数据头里出现的顺序（也决定 describe_optics 的排列）
OPTICS_ORDER = ('wl', 'slit', 'grating', 'filter', 'flipper')


def _enum_text(choices):
    """位号列表 → 紧凑文案：连续 ≥3 项写成 `1~6`，否则 `1 / 2`。

    例：('1'..'6') → '1~6'；('1','2') → '1 / 2'；('1','0') → '0 / 1'
    （先排序再判断，下拉的排列顺序不影响文案）。
    """
    try:
        nums = sorted(int(c) for c in choices)
    except (TypeError, ValueError):
        return u' / '.join(str(c) for c in choices)
    if len(nums) >= 3 and all(b - a == 1 for a, b in zip(nums, nums[1:])):
        return u'%d~%d' % (nums[0], nums[-1])
    return u' / '.join(str(c) for c in nums)


def optics_limits_text(kind):
    """单个光学件的合法范围短语，如 '波长 0~2000 nm' / '滤光片 1~6 位'。

    给输入框旁边的提示、参数校验报错用 —— 报错时必须告诉用户**当前**合法范围，
    而这个范围会随 OPTICS_SPECS 变，所以不允许调用方自己拼字符串。
    """
    sp = OPTICS_SPECS[kind]
    if sp['kind'] == 'range':
        return u'%s %g~%g %s' % (sp['name'], sp['min'], sp['max'], sp['unit'])
    return u'%s %s 位' % (sp['name'], _enum_text(sp['choices']))


def describe_optics(kind=None):
    """光学件合法范围的人读文案。

    `kind=None` → 一整行（控制台 / 日志 / docstring 用）：
        波长 0~2000 nm｜入缝 10~2500 µm｜光栅 1 / 2 位｜滤光片 1~6 位｜出口摆镜 0 / 1 位
    `kind='wl'` → 单项（= optics_limits_text）。
    """
    if kind:
        return optics_limits_text(kind)
    return u'｜'.join(optics_limits_text(k) for k in OPTICS_ORDER)


def describe_optics_lines():
    """同上，但一行一项（弹窗 / 说明区用，前面带 '· '）。"""
    return [u'· %s' % optics_limits_text(k) for k in OPTICS_ORDER]


def validate_optics(kind, text):
    """统一校验入口：按 OPTICS_SPECS 查表调对应校验器 → (ok, 值, 说明)。

    kind 不在表里 → (False, None, '未知光学件 ...')（不静默放行）。
    """
    sp = OPTICS_SPECS.get(kind)
    if sp is None:
        return False, None, u'未知光学件 %r（合法：%s）' % (
            kind, u' / '.join(OPTICS_ORDER))
    return sp['validate'](text)


def _mode_label(table, key, default, unknown):
    for k, label in table:
        if k == key:
            return label
    for k, label in table:
        if k == default:
            return label
    return unknown


# ============================================================
#  模式校验（★ 2026-10-20 统一模式控制）
#
#  为什么原来不够用：旧 `acq_mode()` 遇到**看不懂的值就静默回退默认**。
#  这在"显示"路径上无所谓，但在**判据**路径上是事故源：
#    · json 里写成 "LOCAL" / "Remote " / "auto" → 一律静默当 remote；
#    · 若实际是面板控压，AUX2 那条判据立刻变成"拿假数下结论"
#      （面板已到 −1000 V 也可能被误拒，AUX2 残留 7.24 V 而面板在 −500 V 会被误过），
#      全程**没有任何提示**。
#  ⇒ 分两档：
#      acq_mode()        宽容：归一化后仍非法才回退默认 —— 给显示/兼容路径用；
#      acq_mode_strict() 严格：回退的同时把"哪一项非法、写的是什么"报出来 —— 给判据用。
# ============================================================
_TRIG_KEYS = tuple(k for k, _ in TRIG_MODES)
_HV_KEYS = tuple(k for k, _ in HV_MODES)


def mode_normalize(trig, hv):
    """归一化：触发方式去空白并转大写，增压方式去空白并转小写。

    只做"看起来就是这个意思"的归一（` local ` → `local`、`b` → `B`），
    **不猜**未知值 —— 猜错了比报错更危险（见上面注释）。
    """
    # ★ rc45：非字符串（json 里写成数字/数组）不再抛 AttributeError，按空值处理
    #   （= 未知，由 acq_mode_strict 报出来）。
    t = trig.strip().upper() if isinstance(trig, str) else ''
    h = hv.strip().lower() if isinstance(hv, str) else ''
    return t, h


def mode_validate(trig, hv):
    """校验一对模式 → (ok, trig, hv, 说明列表)。

    空值（旧文件没有该字段）**不算错**，取默认值；
    只有"写了但看不懂"才算错 —— 那说明人以为自己设了某个模式，
    而程序理解成了另一个，必须说出来。
    """
    t, h = mode_normalize(trig, hv)
    msgs = []
    if not t:
        t = TRIG_DEFAULT
    elif t not in _TRIG_KEYS:
        msgs.append('触发方式 %r 不是合法值（只能是 %s），本次按 %s 处理'
                    % (trig, ' / '.join(_TRIG_KEYS), TRIG_DEFAULT))
        t = TRIG_DEFAULT
    if not h:
        h = HV_DEFAULT
    elif h not in _HV_KEYS:
        msgs.append('增压方式 %r 不是合法值（只能是 %s），本次按 %s 处理'
                    % (hv, ' / '.join(_HV_KEYS), HV_DEFAULT))
        h = HV_DEFAULT
    return (not msgs), t, h, msgs


def acq_mode():
    """返回 (trig_mode, hv_mode)；读到非法值回退默认（旧文件没有这两个字段时也一样）。

    ⚠ 这是**宽容**口径，只适合显示与兼容。做判据请用 `acq_mode_strict()`。
    """
    d = load()
    _ok, t, h, _msgs = mode_validate(d.get('trig_mode'), d.get('hv_mode'))
    return t, h


def acq_mode_strict():
    """严格读取 → (trig, hv, 问题列表)。

    返回值永远是合法模式（不会让下游拿到野值），但**问题列表非空时 caller
    必须按「模式未知」处理** —— 静默吞掉就等于让用户在错的模式下采完一整轮。

    ★ rc45（P0-01）：读取失败不再静默回退默认 —— 配置文件缺失 / 损坏 /
      无法读取 / 缺少模式字段都算「模式状态 = 未知」：
        · 高压写入：`_hv_mode_strict()` 归 'unknown' → 非零写入一律拒绝；
        · 采集任务：`_task_mode_begin()` 拒绝启动，要求人工确认模式；
        · 单次读数 / 监测：不默认成模式 B（会去驱动 AUX1）→ 拒绝执行。
      展示路径仍用宽容的 `acq_mode()`（读不到就显示默认值）。
    """
    raw, st, detail = _read_raw()
    if st != 'ok' or raw is None:
        return (TRIG_DEFAULT, HV_DEFAULT,
                [u'光学条件.json 不可用（%s：%s）→ 采集模式状态=未知，'
                 u'不能把展示默认值 %s / %s 当作已登记的硬件事实'
                 % (st, detail, TRIG_DEFAULT, HV_DEFAULT)])
    msgs = []
    # ★ rc45：必须看**原始文件**里有没有这两个字段 —— 不能用 load()（它已把
    #   缺字段补成默认值，那就永远"看起来登记过"）。
    t_raw, h_raw = raw.get('trig_mode'), raw.get('hv_mode')
    if not (isinstance(t_raw, str) and t_raw.strip()):
        msgs.append(u'触发方式（trig_mode）未登记、缺失或类型非法 → 模式状态=未知')
    if not (isinstance(h_raw, str) and h_raw.strip()):
        msgs.append(u'增压方式（hv_mode）未登记、缺失或类型非法 → 模式状态=未知')
    _ok, t, h, m2 = mode_validate(t_raw, h_raw)
    msgs.extend(m2)
    return t, h, msgs


def get_hv_manual():
    """读取**登记的实际高压**（V，负值）→ float 或 None（未登记/非法）。

    ★ 2026-10-20（fun）：Local（面板手动增压）下程序既设不动也读不到高压，
      所以"实际高压"只能人工登记。以前是每次启动任务弹一次框 —— 一忙就忘、
      忘了数据头就不可信。现在改成**设定 Local 模式时登记一次**并落盘，
      后续所有任务直接用它（任务里仍可显式覆盖）。
    """
    raw = load().get('hv_manual')
    try:
        v = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    # ★ 2026-10-24（P1）：NaN/Inf 不是"登记过的真实高压"（旧实现会让 abs(nan)>1250
    #   为 False 而放行，数据头/基线从此写成 nan）。
    if not math.isfinite(v):
        return None
    if abs(v) > PMT_V_MAX:
        return None
    # ★ 2026-10-28：登记 0 V = 操作者明确"未加高压"，是**有效登记**，不是"未登记"。
    #   旧实现 `if not v: return None` 把两者混成一个值 ⇒ 显式登记 0 V 会被盘上的
    #   旧值（如 −1000）顶替，关着高压扫出来的数据头写成 −1000 V。
    if not v:
        return 0.0
    return -abs(v)


def set_hv_manual(v):
    """登记实际高压（V）→ (ok, 值 or None, 说明)。

    校验：必须是数字；|v| ≤ PMT_V_MAX（1250 V，R928 供电上限）。
    空 → 清除登记（返回 ok=True, 值 None）。
    ★ 2026-10-28：数字 0 = 登记"本次未加高压"，是有效登记（返回 ok=True, 值 0.0）；
      与"清除/未登记（None）"区分开 —— 否则关着高压扫出来的数据头会被盘上旧值顶替。
    """
    s = ('' if v is None else str(v)).strip()
    if not s:
        save(hv_manual='')
        return True, None, []
    try:
        f = float(s)
    except (TypeError, ValueError):
        return False, None, [u'实际高压 %r 不是数字（应写成 -1000）' % (v,)]
    if not math.isfinite(f):
        return False, None, [u'实际高压 %r 不是有限数字' % (v,)]
    if abs(f) > PMT_V_MAX:
        return False, None, [u'实际高压 %.0f V 超出 PMT 上限 %.0f V'
                             % (f, PMT_V_MAX)]
    f = -abs(f) if f else 0.0
    save(hv_manual='%g' % f)
    rb = get_hv_manual()
    if rb is None or abs(rb - f) > 1e-6:
        return False, rb, [u'登记后回读不一致（写了 %.0f，读回 %s）'
                           % (f, rb)]
    return True, f, []


def set_mode(trig=None, hv=None, hv_manual=None):
    """写入模式（先校验、再写盘、再回读核对）→ (ok, trig, hv, 说明列表)。

    ★ "写入后回读"是刻意的：json 可能被另一个进程（GUI 与 daemon 各自一份
      内存）覆盖，写完不回读就无从发现。回读不一致 → ok=False。

    ★ 2026-10-20：`hv_manual` 可选 —— 切到 Local 时**顺手把面板实际高压
      一起登记**（fun 要求），避免"模式对了但高压没记"。
    """
    cur_t, cur_h, _cur_bad = acq_mode_strict()
    if _cur_bad and (trig is None or hv is None):
        # ★ rc45（P0-01）：当前配置读不出/缺字段 ⇒ 只给半套模式时，另一半会
        #   落回展示默认值并写盘，等于把「未知」写成「已确认」→ 拒绝。
        return (False, TRIG_DEFAULT, HV_DEFAULT,
                [u'当前模式配置不可用（%s）→ 必须同时显式给出 trig 与 hv'
                 u'（例如 mode:trig=%s,hv=%s）'
                 % (u'；'.join(_cur_bad), TRIG_DEFAULT, HV_DEFAULT)])
    t, h = (trig if trig is not None else cur_t), (hv if hv is not None else cur_h)
    ok, t, h, msgs = mode_validate(t, h)
    if not ok:
        return False, t, h, msgs
    kw = {'trig_mode': t, 'hv_mode': h}
    if hv_manual is not None:
        _okv, _v, _m = set_hv_manual(hv_manual)
        if not _okv:
            return False, t, h, _m
        kw['hv_manual'] = ('' if _v is None else '%g' % _v)
    try:
        save(**kw)
    except (OSError, ValueError) as e:                  # noqa: BLE001
        return False, t, h, ['模式写入失败：%r' % e]
    rb_t, rb_h, _b2 = acq_mode_strict()
    if (rb_t, rb_h) != (t, h):
        msgs.append('写入后回读不一致（写了 %s/%s，读回 %s/%s）—— '
                    '配置可能被其它进程改动，请复查 光学条件.json'
                    % (t, h, rb_t, rb_h))
        return False, t, h, msgs
    if h == 'local':
        _v = get_hv_manual()
        if _v is None:
            _vtxt = u'（未登记，任务启动时会再问）'
        elif not _v:
            _vtxt = u'0 V（未加高压）'
        else:
            _vtxt = u'%.0f V' % _v
        msgs.append(u'增压方式 = Local：实际高压登记 %s' % _vtxt)
    return True, t, h, msgs


TRIG_HZ_MAX = 1e6


def get_trig_hz():
    """读取登记的外部触发频率（Hz）；未登记 / 非法一律返回 0.0。"""
    try:
        v = float(load().get('trig_hz') or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(v) or v < 0 or v > TRIG_HZ_MAX:
        return 0.0
    return v


def trig_hz_text():
    """给人看的触发频率：未登记 / '100 Hz'。"""
    v = get_trig_hz()
    return u'未登记' if v <= 0 else (u'%.6g Hz' % v)


def set_trig_hz(hz):
    """登记外部触发频率 → (ok, 值, 说明列表)。

    ★ 与 set_mode 同口径：校验 → 写盘 → 回读核对。0 表示"不登记/未知"，
      不把 0 当成"触发频率为零"的物理设定。
    """
    try:
        v = float(str(hz).strip() or 0)
    except (TypeError, ValueError):
        return False, 0.0, [u'触发频率必须是数字（Hz）']
    if not math.isfinite(v) or v < 0 or v > TRIG_HZ_MAX:
        return False, 0.0, [u'触发频率必须在 0~%g Hz（0 = 未登记）' % TRIG_HZ_MAX]
    try:
        save(trig_hz=('' if v <= 0 else '%g' % v))
    except (OSError, ValueError) as e:                  # noqa: BLE001
        return False, 0.0, [u'触发频率写入失败：%r' % e]
    rb = get_trig_hz()
    if abs(rb - v) > max(1e-9, abs(v) * 1e-6):
        return False, rb, [u'写入后回读不一致（写了 %g，读回 %g）—— '
                           u'配置可能被其它进程改动，请复查 光学条件.json' % (v, rb)]
    return True, rb, [u'外部触发频率 = %s' % (u'未登记' if rb <= 0 else u'%g Hz' % rb)]


def trig_mode_text():
    t, _h = acq_mode()
    return _mode_label(TRIG_MODES, t, TRIG_DEFAULT, '模式 B · 内部自触发（AUX1）')


def hv_mode_text():
    _t, h = acq_mode()
    return _mode_label(HV_MODES, h, HV_DEFAULT, 'Remote · 程序控压（AUX2）')


# ★ 2026-10-23：删掉 acq_mode_lines() / csv_header_lines()。
#   这两个函数**从没被任何地方调用** —— 真 CSV 头是后端
#   `Worker._meta_line()` 写的（它把触发/增压/时间轴/高压来源/出口缝刻度
#   一次性写进一行）。留着它们的后果是：用例测的是**没人用的那份**，
#   真数据头改坏了用例照样绿 —— 测错了对象，保护不了数据。
#   数据头的唯一权威 = Worker._meta_line（后端）+ 对应用例（tools/scan_dry_run.py）。
