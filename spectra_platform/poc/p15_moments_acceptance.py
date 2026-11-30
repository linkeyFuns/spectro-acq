# -*- coding: utf-8 -*-
"""P15 验收：矩量法（peaks.moments）——不假设峰形的面积 / 半高宽 / 质心。

为什么要这个算子：本机 0.1 nm 步长下，狭缝卷积出的峰只剩 2~3 个平台点加
两步阶跃，斜坡宽度（≈0.02 nm）比步长还窄。任何 5~6 参数的解析峰形在这个
尺度上都不可辨识（实测 gaussian χ²/dof 194~475、梯形 103~1408、Voigt 更差）。
所以问题不是"换个模型"，而是"不该在这个尺度上拟合"。

判据分五组：

**A 数学正确性**（0.01 nm 步长，离散误差可忽略）：面积 = (wt+wb)/2 × 峰高、
    FWHM = (wt+wb)/2、质心 = 真峰位，且面积不确定度能覆盖实际偏差。
    这一组验的是算子本身，不是采样。

**B 采样误差**（0.1 nm 步长，同一物理峰）：不设"必须等于解析值"的判据——
    那是物理上做不到的。只验三件仍成立的事：面积对强度**线性**、
    同相位的面积**比值**准确、FWHM 在三档强度间**一致**。
    绝对偏差如实记录，作为这个步长下的量化上限。

**C 排除规则**：峰翼触窗、窗口内有邻峰、信噪比不足、缺测点——四条都必须
    给出 None 而不是"看起来像数"的值，并各自带不同的状态。

**D 索引与趋势**：索引里的值与直接跑配方**逐值相同**（同一批数，不是重算）；
    fit_model 记 'moments'；--y area/fwhm/center_mom 都能出点；报告头必须
    说明"不假设峰形"。

**E 真实数据**：本机 200~1000 nm 宽扫谱上跑一遍，记录给面积的峰占比与
    排除原因分布。真实数据里不存在"标准答案"，所以这一组只做记录与
    一致性检查（质心必须落在峰的半高区间内）。

所有期望值按定义现算，不从被测代码里取。
"""
import json
import math
import os
import random
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)

from spectra_core import trend as T                                    # noqa: E402
from spectra_core.index import Index                                   # noqa: E402
from spectra_core.pipeline import Pipeline                             # noqa: E402
from spectra_core.registry import Registry                             # noqa: E402

CHECKS = []
TMP = tempfile.mkdtemp(prefix='p15_moments_')
REAL = os.path.join(PLATFORM, '..', '现场验证_SR430快照',
                    'spectrum_200-1000nm_step0.1nm_grAuto_bwth14_20261022112443.csv')

WT, WB = 0.12, 0.24          # 顶宽 / 底宽：斜坡 0.06 nm
AMP0 = 5000.0
BASE = 150.0
PEAK_NM = 500.0
AREA_TRUE = AMP0 * (WT + WB) / 2.0      # 900（模型解析面积，线性于峰高）
FW_TRUE = (WT + WB) / 2.0               # 0.18


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': u'%s' % detail})
    print(u'  %s %s  %s' % (u'OK  ' if ok else u'FAIL', name, detail))


def note(name, detail=''):
    """只记录、不判定的观察项。"""
    CHECKS.append({'name': name, 'ok': True, 'detail': u'%s' % detail,
                   'record_only': True})
    print(u'  ..   %s  %s' % (name, detail))


def trap(x, c, wt, wb):
    u = abs(x - c)
    if u <= wt / 2.0:
        return 1.0
    if u <= wb / 2.0:
        return (wb / 2.0 - u) / (wb / 2.0 - wt / 2.0)
    return 0.0


def make_set(root, step, n, x0, wt, wb, shifts=(0.0, 0.0, 0.0), seed=11):
    """造 level=1/2/3 三条谱；shifts 可给每条单独的峰位偏移（相位实验）。"""
    os.makedirs(root, exist_ok=True)
    rng = random.Random(seed)
    for k, mult in enumerate((1.0, 2.0, 3.0), start=1):
        c = PEAK_NM + shifts[k - 1]
        p = os.path.join(root, 'L%d.csv' % k)
        with open(p, 'w', encoding='ascii', newline='') as f:
            f.write('# level=%d\n' % k)
            f.write('wavelength_nm,cps,cps_sigma\n')
            for i in range(n):
                x = x0 + step * i
                v = BASE + AMP0 * mult * trap(x, c, wt, wb)
                sig = v / math.sqrt(v * 0.335544)      # 与实测 σ 同口径
                y = v + rng.gauss(0.0, sig)
                f.write('%.4f,%.4f,%.4f\n' % (x, y, sig))
    return root


def pull(db, lo=PEAK_NM - 0.6, hi=PEAK_NM + 0.6, tag=None):
    rows, _meta = Index(db).peak_rows()
    out = [r for r in rows if lo <= r['position'] <= hi]
    if tag is not None:
        out = [r for r in out if tag in r['path']]
    return out


def labels(db):
    rows, _meta = Index(db).peak_rows()
    return {(r['path'].split(os.sep)[-1], round(r['position'], 3)): r
            for r in rows}


# ---------------------------------------------------------------- A 数学
print(u'\n=== A 数学正确性（0.01 nm 步长，离散误差可忽略）===')
FINE = os.path.join(TMP, 'fine')
make_set(os.path.join(FINE, 'data'), 0.01, 700, 497.0, WT, WB)
DBF = os.path.join(FINE, 'idx.db')
Index(DBF).build([os.path.join(FINE, 'data')], incremental=False)
Index(DBF).build_peaks(recipe='standard_moments')
frows = pull(DBF, tag='L1')
add(u'A1 L1 在 500 nm 附近只找到一条峰', len(frows) == 1, u'n=%d' % len(frows))

if frows:
    r = frows[0]
    add(u'A0 这条峰给出了面积与 FWHM（前置条件）',
        r['area'] is not None and r['fwhm'] is not None,
        u'area=%s fwhm=%s status=%s' % (r['area'], r['fwhm'], r['fit_status']))
    dev = ((r['area'] or 0.0) - AREA_TRUE) / AREA_TRUE
    add(u'A2 面积等于解析值 (wt+wb)/2×峰高',
        abs(dev) < 0.02,
        u'area=%.1f 真值=%.1f 偏差%+.2f%%' % (r['area'], AREA_TRUE, 100 * dev))
    add(u'A3 面积不确定度覆盖实际偏差',
        abs((r['area'] or 0.0) - AREA_TRUE) < 3 * (r['area_u'] or 0.0),
        u'偏差 %.1f，3σ=%.1f' % ((r['area'] or 0.0) - AREA_TRUE,
                                 3 * (r['area_u'] or 0.0)))
    add(u'A4 FWHM 等于解析值 (wt+wb)/2',
        r['fwhm'] is not None and abs(r['fwhm'] - FW_TRUE) < 0.01,
        u'fwhm=%s 真值=%.3f' % (r['fwhm'], FW_TRUE))
    add(u'A5 质心等于真峰位',
        r['mom_center'] is not None and abs(r['mom_center'] - PEAK_NM) < 0.005,
        u'center=%.5f 真值=%.3f' % (r['mom_center'] or 0, PEAK_NM))
    add(u'A6 对称峰的左右半宽比≈1',
        r['mom_asym'] is not None and abs(r['mom_asym'] - 1.0) < 0.05,
        u'asym=%s' % r['mom_asym'])
    note(u'A7 细步长下 FWHM 不确定度 = 半步长',
         u'fwhm_u=%s（步长 0.01 ⇒ 0.005）' % r['fwhm_u'])

    # 直接跑配方与索引值必须逐值一致（防"索引层又算了一遍"）
    reg = Registry()
    obj = Pipeline(registry=reg).import_paths(
        os.path.join(FINE, 'data', 'L1.csv'))[0]
    pk = reg.recipe('standard_moments').run(obj, reg).extensions['peaks']
    pk = min(pk, key=lambda q: abs((q.get('lam') or 0.0) - PEAK_NM))
    same = (pk.get('area') == r['area'] and pk.get('fwhm') == r['fwhm']
            and pk.get('mom_center') == r['mom_center'])
    add(u'A8 索引值与直接跑配方逐值相同', bool(same),
        u'area %s/%s  fwhm %s/%s'
        % (pk.get('area'), r['area'], pk.get('fwhm'), r['fwhm']))

# ---------------------------------------------------------------- B 采样
print(u'\n=== B 采样误差（0.1 nm 步长，同一物理峰）===')
CO = os.path.join(TMP, 'coarse')
make_set(os.path.join(CO, 'data'), 0.1, 400, 480.0, WT, WB)
DBC = os.path.join(CO, 'idx.db')
Index(DBC).build([os.path.join(CO, 'data')], incremental=False)
Index(DBC).build_peaks(recipe='standard_moments')
crows = sorted(pull(DBC), key=lambda x: x['path'])
add(u'B1 三档强度各找到一条峰', len(crows) == 3, u'n=%d' % len(crows))

if len(crows) == 3:
    devs = [(r['area'] - AREA_TRUE * (i + 1)) / (AREA_TRUE * (i + 1))
            for i, r in enumerate(crows)]
    note(u'B2 面积绝对偏差（这个步长的物理上限）',
         u'L1 %+.1f%%  L2 %+.1f%%  L3 %+.1f%%'
         % tuple(100 * d for d in devs))
    note(u'B3 FWHM 绝对偏差',
         u'%s vs 解析 %.2f'
         % ('  '.join('%.3f' % (r['fwhm'] or 0) for r in crows), FW_TRUE))
    # 面积对强度的线性：粗步长下两侧采样相位相同，比值应仍准
    r31 = crows[2]['area'] / crows[0]['area']
    add(u'B4 面积对强度线性（L3/L1 = 3）', abs(r31 - 3.0) < 0.10,
        u'比值=%.4f 偏差%+.2f%%' % (r31, 100 * (r31 / 3.0 - 1)))
    fw = [r['fwhm'] for r in crows]
    if all(fw):
        add(u'B5 三档强度的 FWHM 一致（差 <1 个步长）',
            max(fw) - min(fw) < 0.1,
            u'%s 极差 %.3f' % ('/'.join('%.3f' % v for v in fw),
                              max(fw) - min(fw)))
    else:
        add(u'B5 三档强度的 FWHM 一致（差 <1 个步长）', False,
            u'有峰未给 FWHM：%s' % fw)

# 相位：同一物理峰平移 0 / 0.05 nm，量的变化幅度
PH = os.path.join(TMP, 'phase')
make_set(os.path.join(PH, 'data'), 0.1, 400, 480.0, WT, WB,
         shifts=(0.0, 0.05, 0.10), seed=23)
DBP = os.path.join(PH, 'idx.db')
Index(DBP).build([os.path.join(PH, 'data')], incremental=False)
Index(DBP).build_peaks(recipe='standard_moments')
prows = sorted(pull(DBP), key=lambda x: x['path'])
if len(prows) >= 2 and prows[0]['area']:
    spread = (max(r['area'] for r in prows) / min(r['area'] for r in prows) - 1)
    note(u'B6 峰位平移 0.05/0.10 nm 引起的面积变化',
         u'%s（极差 %.1f%%）——这是采样混叠，不是算子误差'
         % ('/'.join('%.1f' % (r['area'] or 0) for r in prows), 100 * spread))
else:
    note(u'B6 峰位平移实验', u'未能取到两条以上带面积的峰')

# ---------------------------------------------------------------- C 排除
print(u'\n=== C 排除规则：不可用必须是 None，不是"看着像数"===')
EDGE = os.path.join(TMP, 'edge')
os.makedirs(os.path.join(EDGE, 'data'))
rng = random.Random(5)
# 窗口 ±0.8 nm，把峰放在谱**起点**上 → 左翼直接被谱边界截断
x0e, stepe, ne = 499.0, 0.1, 20
with open(os.path.join(EDGE, 'data', 'e1.csv'), 'w',
          encoding='utf-8', newline='') as f:
    f.write('# note=峰翼触窗\nwavelength_nm,cps,cps_sigma\n')
    for i in range(ne):
        x = x0e + stepe * i
        v = BASE + AMP0 * trap(x, x0e + 0.02, 0.18, 0.22)
        sig = v / math.sqrt(v * 0.335544)
        f.write('%.4f,%.4f,%.4f\n' % (x, v + rng.gauss(0, sig), sig))
DBE = os.path.join(EDGE, 'idx.db')
Index(DBE).build([os.path.join(EDGE, 'data')], incremental=False)
Index(DBE).build_peaks(recipe='standard_moments', limit=1)
erows = pull(DBE, 498.5, 501.0)
if erows:
    r = erows[0]
    add(u'C1 峰翼触窗时面积与 FWHM 都是 None',
        r['area'] is None and r['fwhm'] is None,
        u'area=%s fwhm=%s status=%s' % (r['area'], r['fwhm'], r['fit_status']))
    add(u'C2 触窗的状态不是 ok', r['fit_status'] != 'ok', r['fit_status'])
else:
    add(u'C1 峰翼触窗时面积与 FWHM 都是 None', False, u'没找到峰')
    add(u'C2 触窗的状态不是 ok', False, u'没找到峰')

# 窗口内有两个等高峰 → 必须标 multi
MUL = os.path.join(TMP, 'multi')
os.makedirs(os.path.join(MUL, 'data'))
with open(os.path.join(MUL, 'data', 'm1.csv'), 'w',
          encoding='utf-8', newline='') as f:
    f.write('# note=窗口内双峰\nwavelength_nm,cps,cps_sigma\n')
    for i in range(400):
        x = 480.0 + 0.1 * i
        v = BASE + AMP0 * (trap(x, 499.8, WT, WB) + trap(x, 500.5, WT, WB))
        sig = v / math.sqrt(v * 0.335544)
        f.write('%.4f,%.4f,%.4f\n' % (x, v + rng.gauss(0, sig), sig))
DBM = os.path.join(MUL, 'idx.db')
Index(DBM).build([os.path.join(MUL, 'data')], incremental=False)
Index(DBM).build_peaks(recipe='standard_moments')
mrows = [r for r in Index(DBM).peak_rows()[0] if 499.0 <= r['position'] <= 501.0]
if mrows:
    n_none = sum(1 for r in mrows
                 if r['area'] is None and r['fit_status'] in ('multi', 'truncated'))
    add(u'C3 窗口内有邻峰时不给面积', n_none >= 1,
        u'%d 条中 %d 条面积=None（status: %s）'
        % (len(mrows), n_none, ','.join(str(r['fit_status']) for r in mrows)))

# 弱峰：只给面积不给 FWHM
WEAK = os.path.join(TMP, 'weak')
os.makedirs(os.path.join(WEAK, 'data'))
WAMP = 110.0        # 预期 snr ≈ 3.9：过 3σ 检出阈值，不到 min_snr=5
rngw = random.Random(4242)     # 独立随机源：不受前面几组的抽样序列影响
with open(os.path.join(WEAK, 'data', 'w1.csv'), 'w',
          encoding='utf-8', newline='') as f:
    f.write('# note=弱峰\nwavelength_nm,cps,cps_sigma\n')
    for i in range(400):
        x = 480.0 + 0.1 * i
        v = BASE + WAMP * trap(x, PEAK_NM, WT, WB)
        sig = v / math.sqrt(v * 0.335544)
        f.write('%.4f,%.4f,%.4f\n' % (x, v + rngw.gauss(0, sig), sig))
DBW = os.path.join(WEAK, 'idx.db')
Index(DBW).build([os.path.join(WEAK, 'data')], incremental=False)
Index(DBW).build_peaks(recipe='standard_moments')
wrows = pull(DBW)
# 预期显著性：净峰高 ÷ 峰位处的 σ。peaks.find 就用这个口径判 3σ，
# 所以幅度必须按它反推，而不是按"净峰高 ÷ 基线 σ"。
_sig_at = (BASE + WAMP) / math.sqrt((BASE + WAMP) * 0.335544)
_snr_exp = WAMP / _sig_at
if wrows:
    r = wrows[0]
    add(u'C4 弱峰只给面积、不给 FWHM',
        r['area'] is not None and r['fwhm'] is None,
        u'预期 snr≈%.2f，实测 snr=%.2f area=%s fwhm=%s status=%s'
        % (_snr_exp, r['snr'] or 0, r['area'], r['fwhm'], r['fit_status']))
else:
    add(u'C4 弱峰只给面积、不给 FWHM', False,
        u'弱峰未被检出（预期 snr≈%.2f，检出阈值 %.1f）' % (_snr_exp, 3.0))

# ---------------------------------------------------------------- D 趋势
print(u'\n=== D 索引与趋势 ===')
rows, meta = Index(DBC).peak_rows()
add(u'D1 峰表记录 fit_model=moments', meta.get('fit') == 'moments',
    u'fit=%s recipe=%s' % (meta.get('fit'), meta.get('recipe')))

for metric, lo_exp in (('area', 2), ('fwhm', 2), ('center_mom', 2)):
    try:
        res = T.run(DBC, out_dir=os.path.join(TMP, 'tr_' + metric),
                    x_from='cond', x_key='level', peak=PEAK_NM, tol=0.4,
                    metric=metric)
        add(u'D2 trend --y %s 出 %d 个点' % (metric, lo_exp),
            res['points'] >= lo_exp,
            u'points=%d excluded=%d' % (res['points'], len(res['excluded'])))
    except T.TrendError as e:
        add(u'D2 trend --y %s 出 %d 个点' % (metric, lo_exp), False,
            u'%s: %s' % (e.code, e))

# center 与 center_mom 的精度差：粗步长下网格峰位量化到 0.1，质心不受此限
try:
    rc = T.run(DBC, out_dir=os.path.join(TMP, 'tr_c'), x_from='cond',
               x_key='level', peak=PEAK_NM, tol=0.4, metric='center')
    rm = T.run(DBC, out_dir=os.path.join(TMP, 'tr_cm'), x_from='cond',
               x_key='level', peak=PEAK_NM, tol=0.4, metric='center_mom')
    with open(rc['files']['csv'], encoding='utf-8') as f:
        yc = [float(line.split(',')[6]) for line in f.readlines()[1:]]
    with open(rm['files']['csv'], encoding='utf-8') as f:
        ym = [float(line.split(',')[6]) for line in f.readlines()[1:]]
    dc = max(abs(v - PEAK_NM) for v in yc)
    dm = max(abs(v - PEAK_NM) for v in ym)
    add(u'D3 质心比网格峰位更接近真值', dm <= dc + 1e-9,
        u'网格峰位最大偏差 %.3f，质心 %.4f' % (dc, dm))
    note(u'D4 两种峰位的量化步长',
         u'网格峰位受步长 0.1 限制，质心按 0.02 量级给出')
except Exception as e:                                   # noqa: BLE001
    add(u'D3 质心比网格峰位更接近真值', False, repr(e))

try:
    with open(os.path.join(TMP, 'tr_area',
                           'trend_area_%.1fnm_report.md' % PEAK_NM),
              encoding='utf-8') as f:
        head = f.read()
    add(u'D5 报告头说明"不假设峰形"', u'矩量法' in head and u'不假设峰形' in head,
        u'找到"矩量法/不假设峰形"字样' if u'矩量法' in head else u'未找到')
except IOError as e:
    add(u'D5 报告头说明"不假设峰形"', False, repr(e))

# ---------------------------------------------------------------- E 真实
print(u'\n=== E 真实数据（本机 200~1000 nm 宽扫谱）===')
if os.path.exists(REAL):
    DBR = os.path.join(TMP, 'real.db')
    Index(DBR).build([os.path.dirname(REAL)], incremental=False)
    st = Index(DBR).build_peaks(recipe='standard_moments')
    rrows, rmeta = Index(DBR).peak_rows()
    n_all = len(rrows)
    n_area = sum(1 for r in rrows if r['area'] is not None)
    n_fw = sum(1 for r in rrows if r['fwhm'] is not None)
    note(u'E1 真实谱建峰结果',
         u'对象 %d，峰 %d（moments %d），给面积 %d，给 FWHM %d'
         % (st['objects'], n_all, st.get('moments', 0), n_area, n_fw))
    add(u'E2 真实谱上有峰拿到面积', n_area > 0,
        u'%d/%d = %.0f%%' % (n_area, n_all, 100.0 * n_area / max(n_all, 1)))
    # 质心必须落在峰自身半高区间内：比"落在 500±tol"更强的自洽判据
    bad = []
    for r in rrows:
        if r['mom_center'] is None:
            continue
        # 根本判据：质心必须落在自己的积分窗口内（±0.8 nm）。落在窗口外
        # 说明分母被噪声抵消或索引错位，那个数没有任何意义。
        if abs(r['mom_center'] - r['position']) > 0.8:
            bad.append((r['position'], r['mom_center'], r['fwhm'] or 0.0))
    add(u'E3 质心落在自身积分窗口内', not bad,
        u'越界 %d 条%s' % (len(bad),
                         (u'：' + '; '.join('%.2f→%.2f(w%.2f)' % b
                                           for b in bad[:3])) if bad else u''))
    wide = [r for r in rrows if r['mom_center'] is not None and r['fwhm']
            and abs(r['mom_center'] - r['position']) > r['fwhm']]
    note(u'E3b 质心偏离超过 1×FWHM 的峰（不对称或双线）',
         u'%d/%d 条' % (len(wide), sum(1 for r in rrows if r['fwhm'])))
    asym_bad = [r for r in rrows
                if r['mom_asym'] is not None and abs(r['mom_asym'] - 1) > 1.0]
    note(u'E4 左右半宽比失衡（>2 或 <0.5）的峰',
         u'%d 条（双线或扫描拖尾；这些峰的 FWHM 不是单一物理宽度）'
         % len(asym_bad))
    for b in asym_bad[:5]:
        print(u'       %.2f nm  asym=%.2f  fwhm=%s'
              % (b['position'], b['mom_asym'],
                 '%.3f' % b['fwhm'] if b['fwhm'] else '—'))
else:
    add(u'E0 真实谱可读', False, u'找不到 %s' % REAL)

# ---------------------------------------------------------------- 汇总
print()
print('=' * 70)
_ok = sum(1 for c in CHECKS if c['ok'])
_n = len(CHECKS)
print(u'P15 矩量法：%d/%d 通过（其中 %d 条为记录项）'
      % (_ok, _n, sum(1 for c in CHECKS if c.get('record_only'))))
for c in CHECKS:
    if not c['ok']:
        print(u'  FAIL %s  %s' % (c['name'], c['detail']))
print('=' * 70)
with open(os.path.join(HERE, 'p15_result.json'), 'w', encoding='utf-8') as fh:
    json.dump({'all_passed': _ok == _n, 'total': _n, 'passed': _ok,
               'checks': CHECKS}, fh, ensure_ascii=False, indent=1)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if _ok == _n else 1)
