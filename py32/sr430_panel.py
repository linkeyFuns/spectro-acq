# -*- coding: utf-8 -*-
"""SR430 面板状态只读快照 —— 把仪器面板上能看到的东西整份读回来，并与标准配置比对。

**只读保证**：本模块发出的每一条命令都带 `?`（查询），
不写任何设置、不清数据、不触发采集、不动高压。可以随时安全调用。

用途（为什么要有它）：
  1. 面板状态 ≠ 我们的配置文件。实测过：参数文件写 `0.2V`、仪器里是 `-0.2V`；
     参数文件写 `5ns`、仪器里是 `1.28µs`。**不读回来就不知道仪器真实处在什么状态。**
  2. 面板上有一部分状态（本地/远程、扫描是否在跑、纵轴刻度、报警开关…）原程序从来没读过，
     一旦这几项不对，现象会很怪（例如"必须切 Local"、游标读数看不懂）。
  3. 开工前扫一眼差异，比事后排查便宜得多。

命令来源：SR430 手册远程命令集（`TRLV(?)` … `*STD?` 一栏），已在本机实测通过。
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_std  # noqa: E402  标准配置单源

# ---- Bin 宽度档位表（SR430 手册：BWTH 0→19，1-2-5 序列，无 10ns / 20ns 档）----
BIN_WIDTHS = [
    5e-9, 40e-9, 80e-9, 160e-9, 320e-9, 640e-9, 1.28e-6, 2.56e-6, 5.12e-6, 10.24e-6,
    20.48e-6, 40.96e-6, 81.92e-6, 163.84e-6, 327.68e-6, 655.36e-6,
    1.31072e-3, 2.62144e-3, 5.24288e-3, 10.48576e-3,
]


def fmt_seconds(x):
    if x is None:
        return '?'
    if x < 1e-6:
        return '%.0f ns' % (x * 1e9)
    if x < 1e-3:
        return '%.4g µs' % (x * 1e6)
    return '%.5g ms' % (x * 1e3)


def _num(v):
    """把仪器返回的字符串转成 int/float；转不动就原样返回。"""
    if v is None:
        return None
    s = str(v).strip()
    try:
        f = float(s)
    except ValueError:
        return s
    if f == int(f) and abs(f) < 1e15:
        return int(f)
    return f


def _decode_width(v):
    i = _num(v)
    if isinstance(i, int) and 0 <= i < len(BIN_WIDTHS):
        return '%d → %s' % (i, fmt_seconds(BIN_WIDTHS[i]))
    return v


def _decode_brec(v):
    i = _num(v)
    if isinstance(i, int) and i > 0:
        return '%d → %d bins' % (i, i * 1024)
    return v


def _decode_rscn(v):
    i = _num(v)
    if isinstance(i, int):
        if i == 0:
            return '0 → 无限累加（不停）'
        return '%d 条记录/轮' % i
    return v


def _decode_boff(v):
    i = _num(v)
    if isinstance(i, int):
        return '%d bins' % i
    return v


def _decode_vscl(v):
    i = _num(v)
    if isinstance(i, int):
        return '%d counts/Div' % i
    return v


def _decode_scan(v):
    i = _num(v)
    if isinstance(i, int):
        return {0: '已停止', 1: '扫描中…'}.get(i, '原值 %d' % i)
    return v


def _decode_loc(v):
    i = _num(v)
    if isinstance(i, int):
        return {0: '本地 Local（现场必须）', 1: '远程 Remote'}.get(i, '原值 %d' % i)
    return v


# (命令, 键, 显示名, 解码器)  —— 解码器为 None 则原样显示
SECTIONS = [
    ('识别 / 接口', [
        ('*IDN?', 'IDN', '仪器识别', None),
        ('OUTP?', 'OUTP', '输出接口', {1: 'GPIB', 0: 'RS232'}),
        ('LOCL?', 'LOCL', '本地 / 远程', _decode_loc),
    ]),
    ('电平（触发 / 鉴别）', [
        ('TRLV?', 'TRLV', '触发电平 (V)', None),
        ('TRSL?', 'TRSL', '触发沿', {0: '上升', 1: '下降'}),
        ('DCLV?', 'DCLV', '鉴别器电平 (V)', None),
        ('DCSL?', 'DCSL', '鉴别器沿', {0: '上升', 1: '下降'}),
    ]),
    ('采集时序（模式）', [
        ('BCLK?', 'BCLK', 'Bin 时钟源', {0: '内部', 1: '外部'}),
        ('BWTH?', 'BWTH', 'Bin 宽度档', _decode_width),
        ('BREC?', 'BREC', '记录长度', _decode_brec),
        ('RSCN?', 'RSCN', '每轮记录数', _decode_rscn),
        ('BOFF?', 'BOFF', '触发偏置', _decode_boff),
        ('ACMD?', 'ACMD', '累加模式', {0: '加', 1: '交替', 2: '外部'}),
        ('TCNT?', 'TCNT', '交替计数', None),
        ('PTOG?', 'PTOG', '交替时暂停', {0: '关', 1: '开'}),
        ('ROFF?', 'ROFF', '重取偏移', None),
    ]),
    ('辅助输出', [
        ('AUX1?', 'AUX1', 'AUX1 电平 (V) 触发同步', None),
        ('AUX2?', 'AUX2', 'AUX2 电平 (V) → PMT 高压', None),
    ]),
    ('面板显示（原程序从未读过）', [
        ('LEFT?', 'LEFT', '水平左端', None),
        ('BOTM?', 'BOTM', '底部刻度', {0: 'counts', 1: '数值'}),
        ('HSCL?', 'HSCL', '水平刻度', None),
        ('VSCL?', 'VSCL', '垂直刻度', _decode_vscl),
        ('CURS?', 'CURS', '光标显示', {0: '关', 1: '开'}),
        ('CURW?', 'CURW', '光标位置', None),
        ('CURM?', 'CURM', '光标模式', None),
        ('GRID?', 'GRID', '网格', {0: '关', 1: '开'}),
        ('THRS?', 'THRS', '显示阈值', None),
        ('KCLK?', 'KCLK', 'kHz 时钟显示', {0: '关', 1: '开'}),
        ('ALRM?', 'ALRM', '报警', {0: '关', 1: '开'}),
    ]),
    ('运行 / 错误状态', [
        ('SCAN?', 'SCAN', '扫描状态', _decode_scan),
        ('*STB?', 'STB', '状态字节', None),
        ('*ESR?', 'ESR', '标准事件寄存器', None),
        ('ERRS?', 'ERRS', '错误状态', None),
        ('ERRE?', 'ERRE', '错误使能', None),
        ('MCSS?', 'MCSS', 'MCS 状态', None),
        ('MCSE?', 'MCSE', 'MCS 使能', None),
    ]),
]

# ---- 与本程序「标准配置」一致的期望值（见 spectro_console.do_standard_setup）----
EXPECTED = {
    'OUTP': 1, 'TRLV': sp_std.TRIG_LEVEL_V, 'TRSL': sp_std.TRIG_SLOPE,
    'DCLV': sp_std.DISC_V, 'DCSL': sp_std.DISC_SLOPE,
    'BCLK': 0, 'BWTH': 16, 'BREC': 1, 'RSCN': 1, 'BOFF': 0, 'ACMD': 0, 'AUX1': 0.0,
}
# AUX2 与 PMT 高压联动（0 V = 高压 0），不参与比对。

_TOL = 1e-6


def read_all(qy):
    """按节读全部只读项 → {键: 原始字符串}。qy(cmd) 由调用方提供（一般是 worker.qy）。"""
    snap = {}
    for _grp, items in SECTIONS:
        for cmd, key, _label, _dec in items:
            try:
                snap[key] = qy(cmd)
            except Exception:
                snap[key] = None
    return snap


def decode(key, raw):
    for _grp, items in SECTIONS:
        for cmd, k, label, dec in items:
            if k == key:
                if dec is None:
                    return raw
                if isinstance(dec, dict):
                    return dec.get(_num(raw), raw)
                try:
                    return dec(raw)
                except Exception:
                    return raw
    return raw


def label_of(key):
    for _grp, items in SECTIONS:
        for _cmd, k, label, _dec in items:
            if k == key:
                return label
    return key


def diff(snap):
    """与标准配置比对 → [(键, 读回, 期望, 说明)]，只列不一致项。"""
    out = []
    for key, want in EXPECTED.items():
        got = _num(snap.get(key))
        if got is None:
            out.append((key, '（读不到）', want, '读取失败'))
            continue
        ok = (abs(got - want) <= _TOL) if isinstance(want, float) \
            else (got == want)
        if not ok:
            note = ''
            if key == 'RSCN':
                note = 'RSCN≠1 时本程序的 cps 会虚高 RSCN 倍'
            elif key == 'TRLV':
                note = '符号错了会让时间零点整体偏移（静默错误）'
            elif key == 'BWTH':
                note = '总窗口 = 1024×Bin 宽度，量级错了谱就没意义'
            out.append((key, got, want, note))
    return out


def format_text(snap, diffs=None, title='SR430 面板状态快照（只读）'):
    if diffs is None:
        diffs = diff(snap)
    L = []
    L.append('=' * 62)
    L.append('%s   %s' % (title, datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
    L.append('（全部为查询命令，未修改仪器任何设置/数据）')
    L.append('=' * 62)
    for grp, items in SECTIONS:
        L.append('[' + grp + ']')
        for _cmd, key, label, _dec in items:
            raw = snap.get(key)
            human = decode(key, raw)
            line = '  %-22s %s' % (label, '—' if raw is None else raw)
            if human is not None and str(human) != str(raw):
                line += '   （%s）' % human
            L.append(line)
        L.append('')
    if diffs:
        L.append('[与标准配置的差异]  %d 项' % len(diffs))
        for key, got, want, note in diffs:
            L.append('  ⚠ %-6s 读回 %-14s 期望 %-12s %s'
                     % (key, got, want, note))
    else:
        L.append('[与标准配置的差异]  0 项 ✅ 全部一致')
    L.append('')
    L.append('注：AUX2 与 PMT 高压联动，不参与比对。BWTH=16 → 每 bin 1.31072 ms，'
             '1024 bins → 窗口 1.34218 s（即 cps 的分母）。')
    return '\n'.join(L)


def _selftest():
    """离线自检：用 2026-09-20 的实测快照喂进去，看解码与差异判定是否正确。"""
    fake = {
        'IDN': 'Stanford_Research_Systems,SR430,s/n01108,ver111',
        'OUTP': '1', 'LOCL': '1',
        'TRLV': '+0.200000', 'TRSL': '1', 'DCLV': '-0.002000', 'DCSL': '1',
        'BCLK': '0', 'BWTH': '6', 'BREC': '1', 'RSCN': '1000',
        'BOFF': '0', 'ACMD': '0', 'TCNT': '1', 'PTOG': '0', 'ROFF': '0',
        'AUX1': '0.000000', 'AUX2': '0.000000',
        'LEFT': '0', 'BOTM': '0', 'HSCL': '0', 'VSCL': '1', 'CURS': '1',
        'CURW': '1', 'CURM': '0', 'GRID': '1', 'THRS': '0', 'KCLK': '1', 'ALRM': '1',
        'SCAN': '0', 'STB': '1', 'ESR': '0', 'ERRS': '0', 'ERRE': '0',
        'MCSS': '0', 'MCSE': '0',
    }
    txt = format_text(fake)
    print(txt)
    d = diff(fake)
    print('\n[自检] 差异项数 = %d（应为 4：TRLV / DCLV / BWTH / RSCN 不一致，OUTP 一致）' % len(d))
    assert len(d) == 4, d                      # TRLV / DCLV / BWTH / RSCN
    assert ('BWTH', 6, 16, '总窗口 = 1024×Bin 宽度，量级错了谱就没意义') in d
    # 标准鉴别器阈值 2026-11-04 起为 −10 mV；2026-09-20 的历史快照是 −2 mV ⇒ 应报差异
    assert ('DCLV', -0.002, sp_std.DISC_V, '') in d, d
    ok = dict(fake)
    ok.update({'TRLV': '%g' % sp_std.TRIG_LEVEL_V, 'BWTH': '16', 'RSCN': '1',
               'DCLV': sp_std.disc_v_str()})
    assert diff(ok) == [], diff(ok)
    print('[自检] 标准配置应当 0 差异 → 通过')
    print('[自检] 全部通过 ✅')


if __name__ == '__main__':
    _selftest()
