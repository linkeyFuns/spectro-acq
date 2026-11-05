# -*- coding: utf-8 -*-
"""
阶段 2 · PMT 暗计数测量（AUX1 自触发 + PMT → SR430 SIGNAL INPUT）

安全前提（由人执行，脚本无法代替）：
  G0 高压已关断 → G1 改接线（拔 TEST、接 PMT 输出 → SIGNAL INPUT）→ G2 入射口遮光
  → G3 记录并按原设定开高压 → 测完 → G6 先关高压再动线

用法：
  python sr430_darkcount.py 2A_HVoff        # 高压关，全暗
  python sr430_darkcount.py 2B_HVon         # 高压开，全暗
  python sr430_darkcount.py light_01        # 可选：受控弱光（仅在安全门 G5 满足时）
  python sr430_darkcount.py compare <a.json> <b.json>

结束时会自动把 SR430 还原到标准配置。
"""
import ctypes
import datetime
import json
import math
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_std  # noqa: E402  标准配置单源

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTDIR = os.path.join(BASE, '现场验证_SR430快照')
os.makedirs(OUTDIR, exist_ok=True)

# ---- 采集参数（刻意用大 bin：暗计数不关心时间结构，换取长开门时间）----
BWTH = 16                      # 16 -> 1.3107 ms
T_BIN = 1.3107e-3
NBINS = 1024                   # BREC=1
REC_WINDOW = NBINS * T_BIN     # 每条记录的真实开门时间 ≈ 1.342 s
TARGET_OPEN_S = 30.0           # 目标累计开门时间
DWELL_LOW = 0.05               # AUX1=0 保持（够输出复位）
DWELL_HIGH_PAD = 0.20          # AUX1=5 之后再等 T_busy + pad

# 标准配置（结束时还原）
STD = {'TRLV': '%g' % sp_std.TRIG_LEVEL_V, 'TRSL': str(sp_std.TRIG_SLOPE),
       'DCLV': sp_std.disc_v_str(), 'DCSL': str(sp_std.DISC_SLOPE),
       'AUX1': '0', 'AUX2': '0', 'BCLK': '0', 'BWTH': '6', 'BREC': '1',
       'RSCN': '1000', 'BOFF': '0', 'ACMD': '0', 'TCNT': '1', 'PTOG': '0'}

BWTH_TBL = {0: 5e-9, 1: 40e-9, 2: 80e-9, 3: 160e-9, 4: 320e-9, 5: 640e-9,
            6: 1.28e-6, 7: 2.56e-6, 8: 5.12e-6, 9: 10.24e-6, 10: 20.48e-6,
            11: 40.96e-6, 12: 81.92e-6, 13: 163.84e-6, 14: 327.68e-6,
            15: 655.36e-6, 16: 1.3107e-3, 17: 2.6214e-3, 18: 5.2429e-3,
            19: 10.486e-3}

g = ctypes.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
    getattr(g, fn).restype = ctypes.c_int
g.ibdev.argtypes = [ctypes.c_int] * 6
g.ibdev.restype = ctypes.c_int
g.ibwrt.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibwrt.restype = ctypes.c_int
g.ibrd.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_long]
g.ibrd.restype = ctypes.c_int

ERR = 0x8000
T1S, T10S = 11, 13
ud = g.ibdev(0, 8, 0, T1S, 1, 0)

_log = []


def w(m=''):
    print(m, flush=True)
    _log.append(m)


def wrt(c):
    return not (g.ibwrt(ud, c.encode('ascii'), len(c)) & ERR)


def qry(c, timeout=T1S):
    g.ibtmo(ud, timeout)
    if g.ibwrt(ud, c.encode('ascii'), len(c)) & ERR:
        g.ibtmo(ud, T1S)
        return None
    b = ctypes.create_string_buffer(4096)
    r = g.ibrd(ud, b, 4095)
    g.ibtmo(ud, T1S)
    if r & ERR:
        return None
    return b.value.decode('latin1').strip()


def num(c, d=None):
    v = qry(c)
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


SNAP_CMDS = ['*IDN?', 'OUTP?', 'TRLV?', 'TRSL?', 'DCLV?', 'DCSL?', 'AUX1?', 'AUX2?',
             'BCLK?', 'BWTH?', 'BREC?', 'RSCN?', 'BOFF?', 'ACMD?', 'TCNT?', 'PTOG?',
             '*STB?', 'MCSS?', 'ERRS?']


def read_record(nbins):
    """读回整条记录。

    ★ 实测（2026-09-21 诊断）：BINA? 返回**科学计数法浮点**（如 0.000000e+000），
      每值 14 字符 + 逗号分隔，末尾跟一个换行。单条 1024 bin 约 14337 字节，
      一次 ibrd 只拿得到 8191 字节（约 586 个值），**必须连读两次**。
      结束判据必须用「收到换行」——按逗号计数会提前退出，
      且未读完的残留数据会让后续所有查询错乱（曾导致 ERRS? 读出 -1）。

    返回 (vals, complete)：complete = 是否收到换行结束标记。
    """
    g.ibtmo(ud, T10S)
    if g.ibwrt(ud, b'BINA?', 5) & ERR:
        g.ibtmo(ud, T1S)
        return None
    chunks = []
    complete = False
    buf = ctypes.create_string_buffer(8192)
    for _ in range(60):
        r = g.ibrd(ud, buf, 8191)
        if r & ERR:
            break
        n = g.ThreadIbcntl()
        if n <= 0:
            break
        s = buf.raw[:n].decode('latin1')
        chunks.append(s)
        if '\n' in s:
            complete = True
            break
    g.ibtmo(ud, T1S)
    vals = []
    for tok in re.split(r'[,\r\n]+', ''.join(chunks)):
        tok = tok.strip()
        if tok:
            try:
                vals.append(int(round(float(tok))))
            except ValueError:
                pass
    return vals, complete


def restore():
    wrt('PAUS')
    time.sleep(0.2)
    wrt('*CLS')
    wrt('CLRS')
    time.sleep(0.2)
    for k, v in STD.items():
        wrt('%s %s' % (k, v))
    time.sleep(0.3)


# ================= compare 模式 =================
if len(sys.argv) > 1 and sys.argv[1] == 'compare':
    if len(sys.argv) < 4:
        print('用法: sr430_darkcount.py compare <a.json> <b.json>')
        sys.exit(1)
    a = json.load(open(sys.argv[2], encoding='utf-8'))
    b = json.load(open(sys.argv[3], encoding='utf-8'))
    print('=' * 74)
    print(' A: %s' % a.get('label'))
    print(' B: %s' % b.get('label'))
    print('=' * 74)
    for tag, d in (('A', a), ('B', b)):
        print('  %s: 记录 %d 条  开门 %.1f s  总计数 %d  cps = %.1f  方差/均值 = %.2f'
              % (tag, d['records'], d['open_seconds'], d['total_counts'],
                 d['cps'], d['var_over_mean']))
    ra, rb = a['cps'], b['cps']
    print()
    if ra <= 0:
        print('  B/A 比值无法计算（A 为 0）')
    else:
        print('  B/A 计数率比值 = %.1f' % (rb / ra))
    if rb > 2 * ra and rb > 5:
        print('  ✅ 高压开启后计数率显著上升 —— 探测器链（高压→PMT→判别器→计数）工作正常')
    elif rb <= 2 * ra:
        print('  ★ 两段计数率接近 —— 排查：高压是否真的上了？PMT 输出线是否接到 SIGNAL INPUT？')
    print()
    print('  平坦性：方差/均值 接近 1 表示符合泊松随机分布（暗计数应为随机）')
    sys.exit(0)

# ================= 测量模式 =================
LABEL = sys.argv[1] if len(sys.argv) > 1 else 'unnamed'
TS = datetime.datetime.now().strftime('%Y%m%d_%H%M')

w('=' * 78)
w(' 阶段 2 · PMT 暗计数测量      标签: %s' % LABEL)
w(' 时间: %s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
w('=' * 78)
w()

idn = qry('*IDN?')
w('[0] 设备: %s' % idn)
if not idn:
    w('    ✗ SR430 无响应')
    sys.exit(1)

w()
w('--- 1. 只读基线快照 ---')
base = {c: qry(c) for c in SNAP_CMDS}
for c in SNAP_CMDS:
    w('    %-8s = %s' % (c, base[c]))

w()
w('--- 2. 设参数 ---')
wrt('*CLS')
time.sleep(0.2)
wrt('CLRS')
time.sleep(0.2)
# ⚠ 本测量刻意用浅阈值 −2 mV + 上升沿（与标准工作点不同）：这里测的是
#   "全暗时 SR430 自己的底噪"，不接 PMT 信号；结束时由 STD 还原标准配置。
setup = [('OUTP', '1'), ('BCLK', '0'), ('BWTH', str(BWTH)), ('BREC', str(NBINS // 1024)),
         ('BOFF', '0'), ('ACMD', '0'), ('DCLV', '-0.002'), ('DCSL', '1'),
         ('TRLV', '0.5'), ('TRSL', '0'), ('RSCN', '0'), ('AUX1', '0')]
for k, v in setup:
    wrt('%s %s' % (k, v))
time.sleep(0.3)
ok = True
for k, v in setup:
    got = num('%s?' % k)
    good = got is not None and abs(got - float(v)) < 1e-6
    if not good:
        ok = False
    w('    %-5s 期望 %-8s 实读 %-12s %s' % (k, v, got, 'OK' if good else '★ 不符'))
if not ok:
    w('    ★ 参数未设全，中止')
    sys.exit(1)

n_rec_target = int(math.ceil(TARGET_OPEN_S / REC_WINDOW))
dwell_high = REC_WINDOW + DWELL_HIGH_PAD
w()
w('    bin 宽度      : BWTH %d = %.4f ms' % (BWTH, T_BIN * 1e3))
w('    每记录开门时间: %.3f s' % REC_WINDOW)
w('    目标开门时间  : %.0f s  →  需 %d 条记录' % (TARGET_OPEN_S, n_rec_target))
w('    触发周期      : %.2f s（%.0f ms 低 + %.2f s 高）'
  % (DWELL_LOW + dwell_high, DWELL_LOW * 1000, dwell_high))

w()
w('--- 3. 采集（AUX1 自触发，脚本不发任何其它命令）---')
w('    ⚠️ 若此刻计数率异常暴涨，请立即关高压')
wrt('AUX1 0')
time.sleep(0.2)
wrt('CLRS')
time.sleep(0.2)
wrt('SSCN')
time.sleep(0.5)

t0 = time.time()
accepted = 0
for i in range(n_rec_target * 4 + 10):
    wrt('AUX1 0')
    time.sleep(DWELL_LOW)
    wrt('AUX1 5')
    time.sleep(dwell_high)
    sc = num('SCAN?', -1)
    if i % 5 == 0 or (sc is not None and sc >= n_rec_target):
        w('    第%2d 轮  已累加 %s 条  (%.1f s)' % (i + 1, sc, time.time() - t0))
    if sc is not None and sc >= n_rec_target:
        accepted = int(sc)
        break
wrt('AUX1 0')
wrt('PAUS')
time.sleep(0.8)

sc = num('SCAN?', -1)
records = int(sc) if sc and sc > 0 else 0
w('    PAUS 后 SCAN? = %d   总耗时 %.1f s' % (records, time.time() - t0))

w()
w('--- 4. 读回与统计 ---')
res = read_record(NBINS)
if not res:
    w('    ✗ 未能读回数据')
    restore()
    sys.exit(1)
data, complete = res

n = len(data)
if n != NBINS or not complete:
    w('    ★★ 数据不完整：读回 %d / %d 个 bin，结束标记=%s'
      % (n, NBINS, '有' if complete else '无'))
    w('        （读数不完整会污染后续查询，本段结果仅作参考）')
else:
    w('    读回完整：%d / %d 个 bin，含结束标记 ✓' % (n, NBINS))
total = sum(data)
mean = total / n if n else 0
var = sum((v - mean) ** 2 for v in data) / (n - 1) if n > 1 else 0
vom = var / mean if mean > 0 else 0
open_s = records * REC_WINDOW
cps = total / open_s if open_s > 0 else 0
mx = max(data) if data else 0

w('    bin 数 = %d   总计数 = %d   均值/bin = %.3f   方差/均值 = %.3f'
  % (n, total, mean, vom))
w('    最大 bin = %d   累计开门时间 = %.2f s' % (mx, open_s))
w('    >>> 计数率(含全部 bin) = %.1f cps' % cps)

# ★ 稳健统计：识别并剔除严重离群 bin（族发干扰）
#   实测（2026-09-21）：一次偶发强脉冲可让相邻 bin 落 61+369 个计数，
#   把 30 s 平均从 ~15 cps 抬到 43 cps（3 倍）。不剔除会严重误导结论。
thr = max(20.0, 10.0 * mean)
outliers = [(i, v) for i, v in enumerate(data) if v > thr]
tot_rob = total - sum(v for _, v in outliers)
cps_rob = tot_rob / open_s if open_s > 0 else 0
if outliers:
    w('    ★ 检出离群 bin %d 个（判据 > %.0f 计数）:' % (len(outliers), thr))
    for i, v in outliers[:10]:
        w('        bin %4d = %d' % (i, v))
    w('    >>> 计数率(剔除离群) = %.1f cps   <-- 建议以此为准' % cps_rob)
else:
    w('    （无离群 bin，两种算法一致）')
w()
w('    平坦性（暗计数应服从泊松分布 → 方差/均值 ≈ 1）')
if mean > 0:
    expected_max = mean + 4 * math.sqrt(mean)
    w('      若为泊松分布，最大 bin 期望约 %.1f（均值 + 4σ）' % expected_max)
    w('      实测最大 bin = %d  →  %s' % (mx, '正常' if mx <= expected_max * 1.5 else '★ 有显著峰，可能存在周期性干扰'))

errs = num('ERRS?', -1)
w()
w('    ERRS? = %s' % errs)

out = {
    'label': LABEL, 'ts': TS, 'records': records, 'open_seconds': open_s,
    'total_counts': total, 'mean_per_bin': mean, 'var_over_mean': vom,
    'max_bin': mx, 'cps': cps, 'cps_robust': cps_rob,
    'outliers': outliers[:20], 'outlier_threshold': thr,
    'erres': errs, 'bwth': BWTH, 'n_bins': n, 'baseline_params': base,
}
jp = os.path.join(OUTDIR, 'dark_%s_%s.json' % (LABEL, TS))
cp = os.path.join(OUTDIR, 'dark_%s_%s.csv' % (LABEL, TS))
json.dump(out, open(jp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
with open(cp, 'w', encoding='utf-8') as f:
    f.write('bin,count\n')
    for i, v in enumerate(data):
        f.write('%d,%d\n' % (i, v))
w()
w('    已存: %s' % jp)
w('    已存: %s' % cp)

w()
w('--- 5. 还原到标准配置 ---')
restore()
for k in ['TRLV', 'TRSL', 'DCLV', 'DCSL', 'AUX1', 'BWTH', 'BREC', 'RSCN', 'ACMD']:
    w('    %-5s = %s' % (k, qry(k + '?')))

rp = os.path.join(BASE, '现场验证_PMT暗计数_%s_%s.txt' % (LABEL, TS))
open(rp, 'w', encoding='utf-8').write('\n'.join(_log))
w()
w('    报告: %s' % rp)
w('=' * 78)
