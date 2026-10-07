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
import os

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

# 可读写参数。依据 2026-09-22 GPIB 实测：下列查询形式均有响应。
# 实测无响应、不可加入的：GATE? CONF? DSPL? SCL? CRST? MSKD? NEWC? SSCN?(查询) AUXV?(全部形式)
# 字段：(命令, 中文名, 类型, 最小, 最大, 说明)
SR430_PARAMS = [
    ('BWTH', 'Bin 宽度档', int, 0, 19, '0=5ns … 19=10.486ms，档位非线性'),
    ('BREC', '记录长度(bins)', int, 1, 16384, '单条记录的 bin 数'),
    ('RSCN', '每轮记录数', int, 1, 16384, '一轮扫描的记录条数'),
    ('BCLK', 'Bin 时钟源', int, 0, 1, '0=内部 1=外部'),
    ('BOFF', '触发偏置(bins)', int, 0, 16384, '触发后延迟的 bin 数'),
    ('ACMD', '累加模式', int, 0, 1, '0=单次 1=累加'),
    ('OUTP', '输出接口', int, 0, 1, '0=RS232 1=GPIB'),
    ('DCLV', '鉴别器阈值(V)', float, -0.300, 0.300, '脉冲幅度门槛，过低会抬高本底'),
    ('DCSL', '鉴别器沿', int, 0, 1, '斜率/沿选择'),
    ('TRLV', '触发电平(V)', float, -0.300, 0.300, '外触发比较电平'),
    ('TRSL', '触发沿', int, 0, 1, '斜率/沿选择'),
]

# 只读参数：物理上接了外部电路，改动会破坏采集时序或损伤器件 → 界面只读、后端拒绝写入
SR430_READONLY = {
    'AUX1': '触发同步输出（已接 trigger in）—— 采集时序内部使用，禁止手动更改',
    'AUX2': 'PMT 高压控制（HV = −AUX2 × 138.1）—— 请走高压通道，带上限校验',
}
FILE = os.path.join(BASE, '光学条件.json')

DEFAULTS = {
    'exit_slit_manual': '',   # 出口手动狭缝：登记值（自由文本，可为 '全开' 等）
    'updated': '',
    'note': '',
}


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


def save(**kw):
    """更新登记项（原子写：先写临时文件再替换，避免读到半个文件）"""
    d = load()
    d.update(kw)
    d['updated'] = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    tmp = FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)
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
SLOT_MAX = 300            # 满量程 300 小格 = 3 mm（历史值）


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


def csv_header_lines():
    """给 CSV 注释头用的几行（记录人工条件，便于日后追溯）。

    ★ 2026-10-07：把**登记时间**也带上，且说明"刻度无固定换算"。
      这样每份数据都能回溯"当时旋钮刻度读到多少、什么时候读的"。
    """
    d = load()
    v = (d.get('exit_slit_manual') or '').strip()
    lines = ['# 出口手动狭缝螺旋刻度(人工登记): %s' % (v if v else '未登记'),
             '# 出口狭缝说明: 无固定换算关系，只登记刻度原值；跨次比较须同刻度']
    if d.get('updated'):
        lines.append('# 出口狭缝登记时间: %s' % d['updated'])
    return lines
