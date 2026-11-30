# -*- coding: utf-8 -*-
"""P14 验收：拟合指标入索引（fwhm / area 可做趋势）。

判据分六组：

**A 建表**：fit_peaks 建峰表后，宽度/面积/不确定度/拟合状态必须同时落库。
    宽度与面积对造数的解析真值做 3σ 检验——只验"非空"等于没验，
    列错位（fwhm 写成 area）也能过。

**B 没拟合的峰**：标准配方建的表整列 NULL，trend 必须报 TREND_NO_FIT 并指向
    fit_peaks，而不是画一条空曲线。拟合成败混合时，失败峰留 NULL 且 fit_status
    写明原因（undersampled / edge / merged），不能是 None 冒充"没跑过拟合"。

**C 趋势**：--y fwhm|area 的点数等于有该指标的峰数；y 与峰表逐值相同（同批数，
    不是重算）；y_sigma 等于对应的 _u 列；面积单位是复合单位（cps·nm），
    不是 cps 也不是 nm。

**D 老库**：没有拟合列的旧库打开时自动 ALTER，不搬数据、不改旧行。

**E CLI**：--y 的 choices 来自 trend.METRICS（加指标只改一处），
    非法值被 argparse 挡下且退出码非 0。

**F 与配方直算一致**：索引里的 fwhm 与直接跑同一个配方得到的 fits 逐值相同
    （容差 1e-9）。这一条防的是"索引层自己又算了一遍"——两套实现必然分叉，
    而分叉出来的仍是小数。

所有真值由本脚本按高斯解析式现算，不从被测代码里取。
"""
import json
import math
import os
import random
import shutil
import sqlite3
import subprocess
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
TMP = tempfile.mkdtemp(prefix='p14_fit_')
DATA = os.path.join(TMP, 'data')
DB = os.path.join(TMP, 'idx.db')


def add(name, ok, detail=''):
    CHECKS.append({'name': name, 'ok': bool(ok), 'detail': u'%s' % detail})
    print(u'  %s %s  %s' % (u'OK  ' if ok else u'FAIL', name, detail))


# ---------------------------------------------------------------- 造数
# 宽度随功率增大（Stark 展宽那类），信噪比足够让拟合的统计误差远小于
# 相邻两点之间的宽度差——否则判据会被噪声主导，测的是运气不是代码。
X0, STEP, N = 495.0, 0.02, 500
POWERS = [100, 150, 200, 250, 300, 350]
SIGMAS = [0.080, 0.088, 0.096, 0.104, 0.112, 0.120]
FWHM_K = 2.0 * math.sqrt(2.0 * math.log(2.0))
random.seed(23)
os.makedirs(DATA, exist_ok=True)

TRUTH = {}
for power, sg in zip(POWERS, SIGMAS):
    amp = 100.0 * power / 100.0
    lines = []
    for i in range(N):
        x = X0 + STEP * i
        v = 20.0
        t = (x - 500.0) / sg
        if abs(t) < 7:
            v += amp * math.exp(-0.5 * t * t)
        noise = random.gauss(0.0, math.sqrt(max(v, 1.0)))
        lines.append((x, round(v + noise, 4), round(math.sqrt(max(v, 1.0)), 4)))
    name = os.path.join(DATA, 'p14_%03dW.csv' % power)
    with open(name, 'w', encoding='ascii', newline='\n') as f:
        f.write('# p14 synthetic  power=%d W\n' % power)
        f.write('wavelength_nm,cps,cps_sigma\n')
        for x, y, s in lines:
            f.write('%.4f,%.4f,%.4f\n' % (x, y, s))
    TRUTH[power] = {
        'fwhm': FWHM_K * sg,
        'area': amp * sg * math.sqrt(2.0 * math.pi),
        'sigma': sg,
    }

print(u'[造数] %d 条谱，power=%s，宽度 %.3f→%.3f nm（真值）'
      % (len(POWERS), POWERS, TRUTH[POWERS[0]]['fwhm'],
         TRUTH[POWERS[-1]]['fwhm']))

idx = Index(DB)
idx.build([DATA], incremental=False)
stat = idx.build_peaks(recipe='fit_peaks')
print(u'[建表] %s' % stat)

# ---------------------------------------------------------------- A 建表
print()
print(u'A. 拟合指标入库')
rows = idx.db.execute(
    'SELECT o.path AS path, p.position, p.fwhm, p.fwhm_u, p.area, p.area_u, '
    'p.center_u, p.fit_status, p.fit_model, p.chi2_red '
    'FROM peaks p JOIN objects o ON o.id=p.object_id '
    'ORDER BY o.path, p.position').fetchall()
rows = [dict(r) for r in rows]
n_total = len(rows)
n_ok = sum(1 for r in rows if r['fit_status'] == 'ok')
add(u'A1 拟合成功的峰带齐四列',
    n_ok > 0 and all(r['fwhm'] is not None and r['fwhm_u'] is not None
                     and r['area'] is not None and r['area_u'] is not None
                     for r in rows if r['fit_status'] == 'ok'),
    u'峰 %d 行，其中 ok %d 行' % (n_total, n_ok))
add(u'A2 fit_status 全部有值（None 等于"不知道跑没跑过"）',
    all(r['fit_status'] for r in rows),
    u'缺失 %d 行' % sum(1 for r in rows if not r['fit_status']))
add(u'A3 拟合模型记进每一行',
    all(r['fit_model'] == 'gaussian' for r in rows),
    u'模型集合 %s' % sorted({r['fit_model'] for r in rows}))
add(u'A4 meta 记住这批峰来自拟合配方',
    idx.meta('peaks_fit') == 'gaussian', idx.meta('peaks_fit'))

# 每条谱取最靠近 500 nm 的 ok 峰，与解析真值比。
# 判据是 3σ 且用拟合自己的 fwhm_u——统计误差有多大就允许多大偏差，
# 不另设拍脑袋的百分比容差（那会把"精度差"和"算法错"混成一件事）。
worst_w, worst_a, pairs = 0.0, 0.0, 0
for power in POWERS:
    path = os.path.abspath(os.path.join(DATA, 'p14_%03dW.csv' % power))
    cand = [r for r in rows if r['path'] == path and r['fit_status'] == 'ok']
    if not cand:
        continue
    best = min(cand, key=lambda r: abs(r['position'] - 500.0))
    tw, ta = TRUTH[power]['fwhm'], TRUTH[power]['area']
    dw = abs(best['fwhm'] - tw) / (best['fwhm_u'] or 1e-9)
    da = abs(best['area'] - ta) / (best['area_u'] or 1e-9)
    worst_w, worst_a = max(worst_w, dw), max(worst_a, da)
    pairs += 1
add(u'A5 拟合宽度与解析真值一致（3σ）',
    pairs == len(POWERS) and worst_w <= 3.0,
    u'%d 条谱，最差 %.2fσ' % (pairs, worst_w))
add(u'A6 拟合面积与解析真值一致（3σ）',
    pairs == len(POWERS) and worst_a <= 3.0,
    u'%d 条谱，最差 %.2fσ' % (pairs, worst_a))
add(u'A7 χ²/dof 落在合理区间（0.5~2.0）',
    all(0.5 <= r['chi2_red'] <= 2.0
        for r in rows if r['fit_status'] == 'ok'),
    u'范围 %s' % sorted({round(r['chi2_red'], 2) for r in rows
                        if r['fit_status'] == 'ok'})[:6])
add(u'A8 峰位不确定度 center_u 有值',
    all(r['center_u'] is not None for r in rows if r['fit_status'] == 'ok'),
    u'缺失 %d 行' % sum(1 for r in rows if r['fit_status'] == 'ok'
                       and r['center_u'] is None))
_st = idx.stats()
add(u'A9 index stats 报出拟合状态分布',
    bool(_st.get('peaks_fit'))
    and sum(_st['peaks_fit'].values()) == n_total,
    u'%s（合计 %d / 峰 %d）'
    % (_st.get('peaks_fit'), sum((_st.get('peaks_fit') or {}).values()), n_total))

# ---------------------------------------------------------------- B 没拟合
print()
print(u'B. 没拟合 / 拟合失败的峰')
DB2 = os.path.join(TMP, 'idx_std.db')
idx2 = Index(DB2)
idx2.build([DATA], incremental=False)
stat2 = idx2.build_peaks(recipe='standard_single')
rows2 = [dict(r) for r in idx2.db.execute(
    'SELECT fwhm, fwhm_u, area, area_u, fit_status FROM peaks')]
add(u'B1 标准配方建的表：拟合列全 NULL',
    rows2 and all(r['fwhm'] is None and r['area'] is None
                  and r['fwhm_u'] is None for r in rows2),
    u'%d 行，非空 %d 行' % (len(rows2),
                           sum(1 for r in rows2 if r['fwhm'] is not None)))
add(u'B2 标准配方建的表：meta 里没有拟合模型',
    not idx2.meta('peaks_fit'), repr(idx2.meta('peaks_fit')))

prow2, pmeta2 = idx2.peak_rows()
try:
    T.collect(prow2, pmeta2, x_key='power', peak=500.0, tol=0.5,
              metric='fwhm')
    err2 = None
except T.TrendError as e:
    err2 = e
add(u'B3 对未拟合的峰表要 --y fwhm 被拒且指向 fit_peaks',
    err2 is not None and getattr(err2, 'code', '') == 'TREND_NO_FIT'
    and 'fit_peaks' in str(err2),
    (getattr(err2, 'code', u'抛出 %r' % err2)
     + u'｜' + str(err2)[:60]) if err2 else u'没有报错')

# 拟合成败混合：250W 那条宽峰被噪声打出多个局部极大，必然出现
# undersampled / merged 之类非 ok 状态。他们必须留 NULL 且状态可读。
bad = [r for r in rows if r['fit_status'] != 'ok']
add(u'B4 非 ok 的峰宽度/面积为 NULL（不硬给数）',
    all(r['fwhm'] is None and r['area'] is None for r in bad),
    u'非 ok %d 行，其中有宽度 %d 行'
    % (len(bad), sum(1 for r in bad if r['fwhm'] is not None)))
add(u'B5 非 ok 的峰状态是已知原因，不是 None',
    all(r['fit_status'] in ('undersampled', 'edge', 'flat_top', 'low_snr',
                            'no_width', 'merged', 'multipeak', 'poor_fit',
                            'boundary', 'degenerate', 'structure',
                            'window_short', 'sigma_loose')
        for r in bad),
    u'状态集合 %s' % sorted({r['fit_status'] for r in bad}))

# 洛伦兹峰用高斯模型拟合 = 模型不符（poor_fit）。这类峰在索引里**有**宽度
# ——报告要能列出它拟合出多少——但趋势不能当数据点：换 Voigt 就是另一个数。
# 真实谱里 poor_fit 占到四成以上（仪器函数不是纯高斯），这条不是造出来的边角。
LOR = os.path.join(TMP, 'lorentz')
os.makedirs(LOR, exist_ok=True)
_g = 0.06
_lines = []
for _i in range(N):
    _x = X0 + STEP * _i
    _v = 20.0 + 20000.0 * _g * _g / ((_x - 500.0) ** 2 + _g * _g)
    _lines.append((_x, round(_v + random.gauss(0.0, math.sqrt(_v)), 4),
                   round(math.sqrt(_v), 4)))
with open(os.path.join(LOR, 'p14_lor400W.csv'), 'w', encoding='ascii',
          newline='\n') as f:
    f.write('# p14 lorentz  power=400 W\n')
    f.write('wavelength_nm,cps,cps_sigma\n')
    for _x, _y, _s in _lines:
        f.write('%.4f,%.4f,%.4f\n' % (_x, _y, _s))

DB3 = os.path.join(TMP, 'idx_lor.db')
idx4 = Index(DB3)
idx4.build([LOR], incremental=False)
idx4.build_peaks(recipe='fit_peaks')
_lor = [dict(r) for r in idx4.db.execute(
    "SELECT position, fwhm, area, fit_status, chi2_red FROM peaks "
    "WHERE fit_status IN ('poor_fit','structure','multipeak') "
    "AND ABS(position-500.0) < 0.5")]
add(u'B6 洛伦兹峰用高斯拟合 → 非 ok，但索引仍存下宽度',
    bool(_lor) and all(r['fwhm'] is not None for r in _lor),
    u'%d 条非 ok，状态 %s，χ²=%s'
    % (len(_lor), sorted({r['fit_status'] for r in _lor}),
       [round(r['chi2_red'], 1) for r in _lor][:3]))

rows4, meta4 = idx4.peak_rows()
_err4, _ctx4 = None, None
try:
    _ctx4 = T.collect(rows4, meta4, x_key='power', peak=500.0, tol=0.02,
                      metric='fwhm')
except T.TrendError as e:
    _err4 = e
if _err4 is not None:
    _ok7 = getattr(_err4, 'code', '') == 'TREND_FIT_UNUSABLE'
    _d7 = getattr(_err4, 'code', u'?') + u'｜' + str(_err4)[:52]
else:
    _ok7 = (not _ctx4['points']
            and any(e['reason'] == 'fit_not_ok' for e in _ctx4['excluded']))
    _d7 = u'点 %d，排除原因 %s' % (
        len(_ctx4['points']),
        sorted({e['reason'] for e in _ctx4['excluded']}))
add(u'B7 模型不符的峰不进趋势（排除或报 TREND_FIT_UNUSABLE）', _ok7, _d7)

# ---------------------------------------------------------------- C 趋势
print()
print(u'C. 趋势取拟合指标')
prow, pmeta = idx.peak_rows()
ctx_w = T.collect(prow, pmeta, x_key='power', peak=500.0, tol=0.5,
                  metric='fwhm')
ctx_a = T.collect(prow, pmeta, x_key='power', peak=500.0, tol=0.5,
                  metric='area')

n_avail = 0
for power in POWERS:
    path = os.path.abspath(os.path.join(DATA, 'p14_%03dW.csv' % power))
    if any(r['path'] == path and r['fwhm'] is not None for r in rows):
        n_avail += 1
add(u'C1 fwhm 趋势点数 = 有宽度的谱数',
    len(ctx_w['points']) == n_avail,
    u'点 %d / 可用 %d / 排除 %d'
    % (len(ctx_w['points']), n_avail, len(ctx_w['excluded'])))
add(u'C2 宽度是 nm，不是强度单位',
    all(p['unit'] == 'nm' for p in ctx_w['points']),
    u'单位集合 %s' % sorted({p['unit'] for p in ctx_w['points']}))
add(u'C3 面积单位是复合单位 cps·nm',
    all(p['unit'] == u'cps\u00b7nm' for p in ctx_a['points']),
    u'单位集合 %s' % sorted({p['unit'] for p in ctx_a['points']}))

# y 与峰表逐值相同：索引存的与趋势取到的必须是同一批数
by_path = {}
for r in rows:
    if r['fit_status'] == 'ok' and r['fwhm'] is not None:
        by_path.setdefault(r['path'], []).append(r)
diff = []
for p in ctx_w['points']:
    cand = by_path.get(os.path.abspath(p['path'])) or []
    if not cand:
        diff.append(u'%s 在峰表里找不到' % p['name'])
        continue
    ref = min(cand, key=lambda r: abs(r['position'] - p['peak_nm']))
    if abs(ref['fwhm'] - p['y']) > 1e-12:
        diff.append(u'%s 峰表 %.9f ≠ 趋势 %.9f' % (p['name'], ref['fwhm'], p['y']))
    if abs((ref['fwhm_u'] or 0) - (p['y_sigma'] or 0)) > 1e-12:
        diff.append(u'%s σ 不一致' % p['name'])
add(u'C4 趋势 y / y_sigma 与峰表逐值相同', not diff,
    u'；'.join(diff[:2]) or u'%d 点全部一致' % len(ctx_w['points']))

# 趋势方向：宽度随功率单调不减（每个点都带误差棒，
# 相邻差值必须小于 1σ 才算"分不开"，这里只验方向）
ys = [p['y'] for p in sorted(ctx_w['points'], key=lambda q: q['x'])]
add(u'C5 宽度随功率单调不减',
    len(ys) >= 2 and all(ys[i] <= ys[i + 1] for i in range(len(ys) - 1)),
    u'%s' % [round(v, 4) for v in ys])
add(u'C6 每个点都有不确定度（无 no_sigma 标记）',
    all(p['y_sigma'] is not None for p in ctx_w['points'])
    and not any('no_sigma' in p['flags'] for p in ctx_w['points']),
    u'缺 σ %d 点' % sum(1 for p in ctx_w['points'] if p['y_sigma'] is None))

# ---------------------------------------------------------------- D 老库
print()
print(u'D. 老库就地升级')
OLD = os.path.join(TMP, 'old.db')
con = sqlite3.connect(OLD)
con.execute('CREATE TABLE peaks (object_id TEXT NOT NULL, position REAL NOT NULL,'
            ' height REAL, sigma REAL, pos_u REAL, snr REAL, label TEXT)')
con.execute("INSERT INTO peaks VALUES ('x', 500.0, 10.0, NULL, 0.05, 5.0, 'cps')")
con.commit()
con.close()
idx3 = Index(OLD)
cols = {r['name'] for r in idx3.db.execute('PRAGMA table_info(peaks)')}
need = {'fwhm', 'fwhm_u', 'area', 'area_u', 'center_u',
        'fit_status', 'fit_model', 'chi2_red'}
add(u'D1 旧库自动补 8 个拟合列', need <= cols,
    u'新增 %s' % sorted(need & cols))
old_row = dict(idx3.db.execute('SELECT * FROM peaks').fetchone())
add(u'D2 旧行原值不动、新列为 NULL',
    old_row['position'] == 500.0 and old_row['height'] == 10.0
    and old_row['fwhm'] is None,
    u'position=%s height=%s fwhm=%s'
    % (old_row['position'], old_row['height'], old_row['fwhm']))

# ---------------------------------------------------------------- E CLI
print()
print(u'E. 命令行参数')
env = dict(os.environ)
env['PYTHONIOENCODING'] = 'utf-8'
h = subprocess.run([sys.executable, '-m', 'spectra_core.cli', 'trend', '--help'],
                   cwd=PLATFORM, capture_output=True, text=True,
                   encoding='utf-8', errors='replace', env=env)
add(u'E1 --y 的 help 列出四个指标',
    all(k in h.stdout for k in ('height', 'center', 'fwhm', 'area')),
    u'退出码 %d' % h.returncode)
bad = subprocess.run([sys.executable, '-m', 'spectra_core.cli', 'trend',
                      '--peak', '500', '--y', 'bogus'],
                     cwd=PLATFORM, capture_output=True, text=True,
                     encoding='utf-8', errors='replace', env=env)
add(u'E2 非法 --y 被挡住且退出码非 0',
    bad.returncode != 0 and 'bogus' in (bad.stderr + bad.stdout),
    u'退出码 %d' % bad.returncode)

# ---------------------------------------------------------------- F 一致
print()
print(u'F. 索引值与配方直算一致')
pipe = Pipeline(registry=Registry())
reg = Registry()
rec = reg.recipe('fit_peaks')
sample = os.path.abspath(os.path.join(DATA, 'p14_200W.csv'))
objs = pipe.import_paths(sample)
out = rec.run(objs[0], reg)
fits = out.extensions.get('fits') or []
fit500 = [f for f in fits if f.get('lam_obs') is not None
          and abs(f['lam_obs'] - 500.0) < 1e-3 and f.get('status') == 'ok']
# 取**最靠近** 500 nm 的 ok 峰：窗口放宽到 ±1 nm 会抓到宽峰翼上的噪声峰，
# 那两条 fwhm 只差 1e-4 量级，配错了仍然"看着很接近"——必须按位置定死。
_cands = [r for r in rows if r['path'] == sample and r['fit_status'] == 'ok']
db500 = min(_cands, key=lambda r: abs(r['position'] - 500.0)) if _cands else None
add(u'F1 直算与索引各有一条 500 nm 的 ok 峰',
    len(fit500) == 1 and db500 is not None
    and abs(db500['position'] - 500.0) < 0.05,
    u'直算 %d 条，索引 %d 条，最近 %.4f nm'
    % (len(fit500), len(_cands),
       abs(db500['position'] - 500.0) if db500 else -1))
if fit500 and db500:
    f0 = fit500[0]
    d0 = db500
    add(u'F2 fwhm 逐值相同（<1e-9）',
        abs(f0['fwhm'] - d0['fwhm']) < 1e-9,
        u'直算 %.12f / 索引 %.12f' % (f0['fwhm'], d0['fwhm']))
    add(u'F3 area 逐值相同（<1e-9）',
        abs(f0['area'] - d0['area']) < 1e-9,
        u'直算 %.12f / 索引 %.12f' % (f0['area'], d0['area']))
    add(u'F4 fwhm_u 逐值相同（<1e-9）',
        abs(f0['fwhm_u'] - d0['fwhm_u']) < 1e-9,
        u'直算 %.12f / 索引 %.12f' % (f0['fwhm_u'], d0['fwhm_u']))
    # 这两个数**本来就不该相等**：position 是网格上的实测极大（分辨率 = 步长），
    # center 是拟合出的亚像素中心。差半步长以内说明配的是同一条线，
    # 要求相等等于要求拟合没有信息量。
    add(u'F5 峰位配对没错位（拟合中心与实测极大差 < 半步长）',
        abs(f0['center'] - d0['position']) < STEP / 2.0,
        u'center %.6f / position %.6f，差 %.6f nm（半步长 %.3f）'
        % (f0['center'], d0['position'],
           abs(f0['center'] - d0['position']), STEP / 2.0))

# ---------------------------------------------------------------- 汇总
print()
print('=' * 70)
_ok = sum(1 for c in CHECKS if c['ok'])
print(u'P14 拟合指标入索引：%d/%d 通过' % (_ok, len(CHECKS)))
for c in CHECKS:
    if not c['ok']:
        print(u'  FAIL %s  %s' % (c['name'], c['detail']))
print('=' * 70)
with open(os.path.join(HERE, 'p14_result.json'), 'w', encoding='utf-8') as fh:
    json.dump({'all_passed': _ok == len(CHECKS), 'total': len(CHECKS),
               'passed': _ok, 'checks': CHECKS}, fh,
              ensure_ascii=False, indent=1)
idx.close()
idx2.close()
idx3.close()
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(0 if _ok == len(CHECKS) else 1)
