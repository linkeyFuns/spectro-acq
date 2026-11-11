# -*- coding: utf-8 -*-
r"""谱线峰值指标的**唯一实现**（纯函数：只依赖标准库 + math，无 ctypes / 无硬件）。

为什么单独抽一个文件（★ 2026-10-23）
------------------------------------
以前这四样东西散在三处：
  · `find_peak` —— sp_wavelength_cal.py 有一份、sp_worker 里还抄了一份；
  · `fwhm_nm` / `rld_nm_per_mm` —— 只在 sp_wavelength_cal.py（32 位脚本）；
想做「Hg 特征峰快检」就必须用到它们，而 sp_wavelength_cal.py 是 **32 位专用**
（模块级就 `os.add_dll_directory` + ctypes，64 位 import 会炸），sp_worker 同样。
⇒ 抽成纯模块：两边都能 import，"峰位/FWHM/等效缝宽"的算法只有一份。

64 位 GUI 侧按文件路径加载（与 sp_bins / sp_paths 同一套路，见 sp_gui 顶部）。

口径（与项目其余部分一致，不要自己另立一套）
------------------------------------------
· cps      = 全部 1024 个 bin 之和 ÷ 活时间；活时间 = 1024 × T_BIN。
· 泊松 σ   = √(cps / 窗口)：N = cps×窗口，σ_counts = √N，σ_cps = √N/窗口。
· 显著性   = 净峰高 / σ —— 这才是"这个峰是不是真的"，与光强无关。
· SNR      = 净峰高 / 本底 —— 回答"信号比背景亮多少倍"，是另一件事。
  两个都要给：**强光下的弱峰照样没 SNR，暗处的强峰显著性照样高。**
· FWHM     = 半高全宽（线性插值），以采样最大值为 100% ⇒ 略偏小；
  步长取 FWHM 的 1/10 时误差约 1%。
· 等效光阑 = FWHM ÷ 倒线色散 RLD（nm/mm）→ mm → µm。
  ⚠ 它**不等于**出口缝的物理宽度 —— 只有当"限光的是某个狭缝/光阑"时它才等于
  那个东西的宽度；失焦、像差、光纤芯径同样会把 FWHM 撑大。叫"等效光阑"是
  因为它就是把"带宽 0.3 nm"翻译成"相当于多宽的一道缝"，便于横向比较。
"""
import math

# ---- 倒线色散 RLD（由光栅方程算出，绝对量）----
GROOVES = 1200.0        # l/mm（本机两块光栅都是 1200 l/mm）
FOCAL_MM = 500.0        # SR-500i 焦距 mm
DIFF_ORDER = 1

# ---- Hg 标准谱线（空气波长，nm）----
# 只收低压汞灯里**实际能测到**的线；tag 用于报告里点名，rel 是相对强度分档。
# 来源口径：Hg I 强线（s/m）用于快检，w/vw 只作"顺带看见"的备注，不作判据。
HG_LINES = (
    (253.652, u'强', 's'),
    (296.728, u'中', 'm'),
    (313.155, u'强', 's'),
    (334.148, u'中', 'm'),
    (365.015, u'强', 's'),
    (404.656, u'强', 's'),
    (435.833, u'强', 's'),
    (546.074, u'强', 's'),
    (576.960, u'中', 'm'),
    (579.066, u'中', 'm'),
)
# 用 λ 反查（浮点 key 有精度坑，改成线性扫描）
def hg_tag(nm, tol=0.30):
    """λ 命中 Hg 标准线 → (标准值, 强度档)；否则 None。"""
    for w, cn, en in HG_LINES:
        if abs(w - nm) <= tol:
            return (w, en)
    return None


# ---- Ar 标准谱线（近红外段，nm）----
# ★ 2026-10-23：hgcheck「红外扩展」档专用。这盏灯是**汞-氩混合灯**，
#   红外段能当参考线的只有 Ar 线（Hg 红外强线 1013.98 被两道墙挡着：
#   PMT R928 响应截止 ≈900 nm；且 253.652×4 = 1014.61 与它只差 0.63 nm，
#   无阶次滤光片时根本无法区分真线与四阶鬼峰）。
#   选线口径：① 昨晚全谱实测净高 ≥ 537 cps、≥12σ（数据可判）
#   ② 与任一 Hg 强线的整数倍相距 ≥ 2.2 nm（FWHM 仅 0.35 nm，鬼峰不串线）
#   ③ ≤ 870 nm（R928 响应尾端仍有 1~3%，配合 BWTH≥13 窗口够计数）
AR_LINES = (
    (763.511, u'Ar I', 'm'),
    (794.818, u'Ar I', 'm'),
    (811.531, u'Ar I', 'm'),
    (840.821, u'Ar I', 'm'),
)


def band_of(nm):
    """波长 → 波段档：'uv'（<400）/ 'vis'（400~700）/ 'nir'（≥700 nm）。

    红外档（nir）的判定口径另有一层：Ar 线只在**含氩的灯**里存在，
    纯汞灯下测不到属正常，不能算"光路异常"（见 overall()）。
    """
    try:
        w = float(nm)
    except (TypeError, ValueError):
        return ''
    if w < 400:
        return 'uv'
    if w < 700:
        return 'vis'
    return 'nir'


BAND_LABEL = {'uv': u'紫外', 'vis': u'可见', 'nir': u'近红外'}


# ---- 谱线的"名字与用途"（界面逐条列清单用）----
# nm → (来源, 中文名, 用途说明)。**只给人看**，不参与任何判定 ——
# 判定永远只看数字（见 TH 与 overall）。
LINE_DESC = {
    253.652: (u'Hg I', u'紫外主强线', u'波长标定基准线（永真的那一根）'),
    313.155: (u'Hg I', u'紫外强线', u'UV 段第二点，校 313 与 253 之间的非线性'),
    365.015: (u'Hg I', u'紫外强线', u'与 365.02 荧光线易混，注意关室内灯'),
    404.656: (u'Hg I', u'紫端强线', u'紫端第二点'),
    435.833: (u'Hg I', u'可见强线', u'可见段最强线（除 546 外）'),
    546.074: (u'Hg I', u'可见绿线', u'可见段最亮，最容易打出饱和'),
    576.960: (u'Hg I', u'红光双线', u'与 579.07 成对，分不开说明分辨率不够'),
    579.066: (u'Hg I', u'红光双线', u'与 576.96 成对，分不开说明分辨率不够'),
    763.511: (u'Ar I', u'近红外线', u'验光栅 2 闪耀区起点'),
    794.818: (u'Ar I', u'近红外线', u'验 PMT 长波响应'),
    811.531: (u'Ar I', u'近红外线', u'近红外段最强线之一'),
    840.821: (u'Ar I', u'近红外线', u'近红外段最强线（23σ）'),
}


def line_desc(nm, tol=0.30):
    """λ → (来源, 中文名, 用途)；查不到返回 ('', '', '')。"""
    for w, d in LINE_DESC.items():
        if abs(w - nm) <= tol:
            return d
    return (u'', u'', u'')


def rld_nm_per_mm(lam_nm, grooves=GROOVES, f_mm=FOCAL_MM, m=DIFF_ORDER):
    """倒线色散 dλ/dx（nm/mm）

    光栅方程：sinβ = m·λ·N（λ 用 nm、N 用 l/mm，故乘 1e-6）
    dλ/dx = 1e6 · cosβ / (m · N · f)
    例：N=1200、f=500 → 253.65 nm 处 ≈ 1.588 nm/mm；546.07 nm 处 ≈ 1.259 nm/mm。
    返回 None 表示该波长在此光栅/级次下无解（λ 大到 sinβ ≥ 1）。
    """
    s = m * lam_nm * grooves * 1e-6
    if s >= 1.0:
        return None
    cosb = (1.0 - s * s) ** 0.5
    return 1e6 * cosb / (m * grooves * f_mm)


def find_peak(wls, counts, bg=0.0):
    """三点抛物线插值找峰 → (峰位, 峰净高, 是否可信)

    顶点落在两端 ⇒ 不可信（真峰在扫描范围外）。
    """
    y = [c - bg for c in counts]
    if len(y) < 3:
        return None, None, False
    i = max(range(len(y)), key=lambda k: y[k])
    if i == 0 or i == len(y) - 1:
        return wls[i], y[i], False
    y0, y1, y2 = y[i - 1], y[i], y[i + 1]
    denom = (y0 - 2 * y1 + y2)
    if abs(denom) < 1e-9:
        return wls[i], y1, False
    delta = 0.5 * (y0 - y2) / denom      # 以步长为单位的偏移
    step = wls[1] - wls[0]
    return wls[i] + delta * step, y1, True


def fwhm_nm(wls, counts, bg=0.0):
    """半高全宽（线性插值）→ (fwhm_nm, 左半高点, 右半高点, 净峰高)

    任一翼未降到半高（扫描范围不够 / 峰被切在边界）⇒ 返回 None —— 宁可没有，
    不写一个偏小的假宽度。
    """
    y = [c - bg for c in counts]
    n = len(y)
    if n < 5:
        return None
    if (not all(math.isfinite(v) for v in y)
            or not all(math.isfinite(float(w)) for w in wls)):
        return None
    i = max(range(len(y)), key=lambda k: y[k])
    if i == 0 or i == n - 1:
        return None
    half = y[i] / 2.0
    if half <= 0:
        return None
    # 左翼
    j = i
    while j > 0 and y[j] > half:
        j -= 1
    if j == 0 and y[0] > half:
        return None
    if y[j] == half:
        wl_l = wls[j]
    else:
        t = (half - y[j]) / (y[j + 1] - y[j])
        wl_l = wls[j] + t * (wls[j + 1] - wls[j])
    # 右翼
    k = i
    while k < n - 1 and y[k] > half:
        k += 1
    if k == n - 1 and y[n - 1] > half:
        return None
    if y[k] == half:
        wl_r = wls[k]
    else:
        t = (half - y[k - 1]) / (y[k] - y[k - 1])
        wl_r = wls[k - 1] + t * (wls[k] - wls[k - 1])
    return (abs(wl_r - wl_l), wl_l, wl_r, y[i])


def wing_bg(counts, frac=0.25):
    """从扫描段**两侧翼**估本底（返回 None 表示点数不够）。

    取两侧各 frac 比例的点里的下四分位 —— 翼上可能还压着邻线/鬼峰的尾巴，
    用下四分位比用均值/中位数更抗污染。
    """
    n = len(counts)
    if n < 8:
        return None
    k = max(2, int(round(n * frac)))
    seg = sorted(list(counts[:k]) + list(counts[-k:]))
    return seg[max(0, len(seg) // 4)]


def flat_top(wls, counts, bg=0.0, th=None):
    """峰顶是不是"被削平"了（死时间/非线性饱和的**形状指纹**）→ dict。

    为什么不能只看 cps 阈值：饱和天花板的高度取决于链路死时间，会随
    波长、高压、BWTH 变 —— 2026-10-23 真机实测 253.65 nm 在 BWTH=14 下
    峰顶 5 个点的每窗计数全部钉在 955k~965k（相差 1.3%），而 cps 只有
    2.87 M，任何固定阈值都可能漏判。**形状**才是通用判据。

    真实谱线（高斯型）在峰高 90% 以上的区域跨度 ≈ 0.28×FWHM，两端与中心
    相差正好 10% ⇒ 只要点够密，"≥4 个点都在 90% 以上且彼此相差 <3%"
    只能是平的，不可能是真峰。噪声只会把 spread 做大，不会造假平坦。

    返回 {'flat': bool, 'n_top': int, 'spread': float, 'span_nm': float}。
    点不够 / 峰在边界 ⇒ n_top 仍如实回报（只是 flat=False，不妄下结论）。
    """
    th = th or TH
    out = {'flat': False, 'n_top': 0, 'spread': None, 'span_nm': None}
    y = [c - bg for c in counts]
    n = len(y)
    if n < 5:
        return out
    i = max(range(n), key=lambda k: y[k])
    if i == 0 or i == n - 1:
        return out
    pk = y[i]
    if pk <= 0:
        return out
    cut = 0.9 * pk
    # 从峰顶向两边扩展连续 ≥90% 的一段（别把另一侧的独立点算进来）
    lo = hi = i
    while lo - 1 >= 0 and y[lo - 1] >= cut:
        lo -= 1
    while hi + 1 < n and y[hi + 1] >= cut:
        hi += 1
    idx = list(range(lo, hi + 1))
    top = [y[k] for k in idx]
    span = abs(wls[hi] - wls[lo])
    spread = (max(top) - min(top)) / max(top) if max(top) > 0 else None
    out.update(n_top=len(idx), spread=spread, span_nm=span)
    if len(idx) < th['flat_nmin'] or spread is None:
        return out
    # ★ spread==0（完全一般高）是最厉害的削顶，必须算 flat —— 早期版本在这里
    #   写了 `spread <= 0 就 return`，等于把最严重的饱和放过去了。
    out['flat'] = bool(spread <= th['flat_spread'])
    return out


# ---- 判定阈值（唯一来源；改判定口径只改这里）----
TH = {
    'signif': 3.0,          # 净峰高 / σ ≥ 3 才算"检出"
    'delta_warn': 0.20,     # |实测−标准| nm：>0.20 提醒，>0.50 判异常
    'delta_bad': 0.50,
    'fwhm_min': 0.05,       # 窄于它 ⇒ 比物理可能还窄（步长太粗采不准 / 数据有问题）
    'fwhm_max': 1.20,       # 宽于它 ⇒ 缝太宽 / 失焦 / 有未分辨的伴线
    'snr_min': 3.0,         # 净峰高 / 本底 < 3 ⇒ 进光不足或杂散光太强；
                            # 2026-11-04 起**同时是检出闸门**（见"检出判定"段：
                            # 遮光时突发点能靠泊松 σ 混成 7σ，但净高不到本底 1 倍）
    'cps_sat': 2.0e6,       # cps 高于它 ⇒ 可能已进入计数堆积/非线性
    'cps_weak': 100.0,      # cps 低于它 ⇒ 泊松 σ 占比过大（弱信号段要加窗/累加）
    'fwhm_typical': 0.35,   # 本机典型谱线半高全宽 nm（2026-10-23 hgcheck 实测
                            #   0.314~0.372 取中值）—— 无实测值时按它判"步长够不够细"
    'flat_nmin': 4,         # 峰高 90% 以上至少要这么多点才谈得上"平顶"
    'flat_spread': 0.03,    # 平顶判据：这些点彼此相差 <3%（真峰该差 ~10%）
}


def line_metrics(wls, counts, bg=None, nominal=None, window_s=0.335544,
                 step=None, grooves=GROOVES, f_mm=FOCAL_MM):
    """一条谱线扫出来的全部指标 → dict（拿不到的一律 None，绝不写假数）。

    wls/counts : 等步长栅格上的 (波长 nm, 原始 cps)。
    bg         : 本底 cps。None ⇒ 用两翼下四分位自估；仍估不出 ⇒ 按 0 处理
                 并把 bg_est=False 记进结果（调用方据此知道 SNR 不可靠）。
    nominal    : 标准波长 nm（给了才算偏差）。
    window_s   : 本次采集窗长（秒）⇒ 泊松 σ = √(cps / 窗口)。

    返回字典里一定有的键：peak_nm / peak_cps / bg / net / sigma / signif /
    snr / fwhm_nm / rld / slit_um / integral / npts / trusted / detected /
    issues(列表) / order(高阶归属标记)。
    """
    n = len(wls)
    out = {'npts': n, 'nominal': nominal, 'bg': None, 'bg_est': False,
           'peak_nm': None, 'peak_cps': None, 'net': None, 'sigma': None,
           'signif': None, 'snr': None, 'fwhm_nm': None, 'rld': None,
           'slit_um': None, 'integral': None, 'trusted': False,
           'detected': False, 'issues': [], 'order': None, 'step': step,
           'clipped': False, 'n_top': None, 'flat_spread': None,
           'band': band_of(nominal if nominal is not None else
                           (wls[len(wls) // 2] if n else 0))}
    if n < 5:
        out['issues'].append(u'有效点不足（%d 点，至少要 5 点）' % n)
        return out
    # ★ 2026-10-24（P1）：NaN/Inf 一旦进来，所有大小比较都为 False，
    #   指标会"看起来算出来了"（FWHM=nan 既不判过宽也不判过窄）。
    #   宁可明确报不可计算，也不输出 nan。
    try:
        _finite = (all(math.isfinite(float(c)) for c in counts)
                   and all(math.isfinite(float(w)) for w in wls)
                   and (bg is None or math.isfinite(float(bg))))
    except (TypeError, ValueError):
        _finite = False
    if not _finite:
        out['issues'].append(u'输入含 NaN/Inf —— 指标不可计算（请检查采集链路）')
        return out
    if step is None:
        step = abs(wls[1] - wls[0]) if n > 1 else 0.0
        out['step'] = step
    # ---- 本底 ----
    if bg is None:
        bg = wing_bg(counts)
        out['bg_est'] = True
    if bg is None:
        bg = 0.0
        out['issues'].append(u'两翼点数不够，本底按 0 处理（SNR 不可用）')
    out['bg'] = bg
    # ---- 峰位 / 峰高 ----
    pk, pkv, trusted = find_peak(wls, counts, bg)
    if pk is None:
        out['issues'].append(u'峰位算不出来')
        return out
    out['peak_nm'] = pk
    out['peak_cps'] = max(counts)                 # 原始峰高（用于算 σ）
    out['net'] = pkv                              # 扣本底后的净峰高
    out['trusted'] = bool(trusted)
    # ---- 平顶（饱和的形状指纹）+ cps 阈值：都要在算 delta **之前**定案 ----
    #   否则"只有 cps 超阈值"那种饱和，delta 已经算完并写进结果了 ——
    #   2026-10-23 真机回放时就是这个顺序 bug：clipped=True 却带着 delta。
    ft = flat_top(wls, counts, bg)
    out['n_top'] = ft['n_top'] or None
    out['flat_spread'] = ft['spread']
    _sat_cps = bool(out['peak_cps'] and out['peak_cps'] > TH['cps_sat'])
    out['clipped'] = bool(ft['flat'] or _sat_cps)
    # ---- 泊松 σ 与显著性 ----
    if window_s and window_s > 0:
        out['sigma'] = math.sqrt(max(out['peak_cps'], 0.0) / window_s)
        if out['sigma'] > 0:
            out['signif'] = out['net'] / out['sigma']
    if bg > 0:
        out['snr'] = out['net'] / bg
    # ---- 宽度 ----
    fw = fwhm_nm(wls, counts, bg)
    if fw is not None:
        out['fwhm_nm'] = fw[0]
        r = rld_nm_per_mm(pk, grooves, f_mm)
        if r and r > 0:
            out['rld'] = r
            out['slit_um'] = fw[0] / r * 1000.0     # nm ÷ (nm/mm) = mm → µm
    # ---- 积分净强度（cps·nm）----
    if step:
        out['integral'] = sum(max(c - bg, 0.0) for c in counts) * step
    # ---- 检出判定 ----
    # ★ 2026-11-04：**两个条件都要过**。只看 signif 会把突发当谱线 ——
    #   signif 的分母是"峰自己的泊松 σ"，只有在**本底已知**时才对得上；
    #   这里 bg 是从同一条曲线自估的，而暗底的实测起伏是本底泊松的 ~2.5 倍
    #   （EMI 突发），于是遮光扫描里一个 1.5× 的突发点能算出 7σ，净高却只有
    #   本底的 0.5–0.8 倍 —— 今天 404/546 两个遮光窗口都被判成"有峰"。
    #   真谱线净高至少是本底的数倍（313 nm 弱线也有 14–30 倍），加 SNR 闸门
    #   不会误杀真峰，只砍掉"高出泊松但没高出本底"的假峰。
    _sig_ok = out['signif'] is not None and out['signif'] >= TH['signif']
    _snr_ok = out['snr'] is None or out['snr'] >= TH['snr_min']
    if _sig_ok and _snr_ok:
        out['detected'] = True
    elif not _sig_ok:
        out['issues'].append(
            u'未检出显著峰（净高 %.0f cps，σ %.0f ⇒ %.1fσ < %.0fσ）'
            % (out['net'] or 0.0, out['sigma'] or 0.0,
               out['signif'] or 0.0, TH['signif']))
    else:
        out['issues'].append(
            u'不算谱线：泊松上 %.1fσ，但净高只有本底的 %.1f 倍（<%.0f）'
            u'⇒ 本底起伏/突发，不是峰'
            % (out['signif'] or 0.0, out['snr'] or 0.0, TH['snr_min']))
    if not trusted:
        out['issues'].append(u'峰位落在扫描边界（真峰可能在范围外 ⇒ 加宽 span 重扫）')
    # ---- 峰位偏差（饱和时峰位是削顶削出来的假位置 ⇒ 不拿它判波长）----
    if nominal is not None and out['detected'] and not out['clipped']:
        d = pk - nominal
        out['delta'] = d
        if abs(d) > TH['delta_bad']:
            out['issues'].append(u'峰位偏差 %+.2f nm（>%.2f）⇒ 波长标定失效或机械回程差'
                                 % (d, TH['delta_bad']))
        elif abs(d) > TH['delta_warn']:
            out['issues'].append(u'峰位偏差 %+.2f nm（>%.2f）⇒ 波长准确性下降'
                                 % (d, TH['delta_warn']))
    # ---- 宽度 ----
    if out['fwhm_nm'] is not None:
        if out['fwhm_nm'] > TH['fwhm_max']:
            out['issues'].append(u'谱线过宽 FWHM %.3f nm（>%.2f）⇒ 缝太宽 / 失焦 / '
                                 u'有未分辨伴线' % (out['fwhm_nm'], TH['fwhm_max']))
        elif out['fwhm_nm'] < TH['fwhm_min']:
            out['issues'].append(u'谱线过窄 FWHM %.3f nm（<%.2f）⇒ 步长 %.3f nm 太粗，'
                                 u'采不准这么窄的峰' % (out['fwhm_nm'],
                                                    TH['fwhm_min'], step))
    # ---- 信噪比 / 饱和 ----
    if out['snr'] is not None and out['snr'] < TH['snr_min']:
        out['issues'].append(u'信噪比偏低 SNR %.1f（净高只比本底高 %.1f 倍 <%.0f）'
                             u'⇒ 进光不足或杂散光太强'
                             % (out['snr'], out['snr'], TH['snr_min']))
    # 饱和：形状判据（平顶）优先，cps 阈值兜底。两者任一命中 ⇒ 峰位/宽度/强度
    # **全部**不可作定量 —— 2026-10-23 真机踩过：平顶被当成真峰，报了个
    # +0.09 nm 的"峰位误差"，其实是削顶削出来的假位置。
    if out['clipped']:
        if ft['flat']:
            out['issues'].append(
                u'峰顶被削平（%d 个点都在峰高 90%% 以上、彼此仅差 %.1f%%，'
                u'跨 %.2f nm）⇒ 链路死时间/非线性饱和'
                % (ft['n_top'], 100.0 * (ft['spread'] or 0.0),
                   ft['span_nm'] or 0.0))
        else:
            out['issues'].append(
                u'计数率 %.0f cps 偏高（>%.0f）⇒ 可能进入计数堆积/非线性'
                % (out['peak_cps'], TH['cps_sat']))
        out['issues'].append(
            u'⇒ 强度已失真，峰位 / FWHM / 强度三者都不可作定量；'
            u'先降光再重扫：关小入口缝、加中性减光片，或降 PMT 高压')
    return out


def order_note(nm, tol=0.30):
    """这条线是不是"高阶鬼峰"（λ = 某条短波强线的 2 或 3 倍）→ 说明串。

    单色仪没有阶次滤光片时，短波强线会同时在 λ×2、λ×3 处被"看见"。
    返回 None 表示不是。
    """
    hits = []
    for w, cn, en in HG_LINES:
        if en != 's':
            continue
        for m in (2, 3):
            if abs(w * m - nm) <= tol:
                hits.append(u'%g nm 的 %d 阶（λ×%d）' % (w, m, m))
    if not hits:
        return None
    return u'疑似高阶鬼峰：' + u'、'.join(hits)


def _jsonable(m):
    """指标 dict → 可 JSON 传输的版本（去 None、浮点定长、issues 保留）。

    ★ 后端 emit 走 `json.dumps(ensure_ascii=True)`，所以**键名全 ASCII**、
      中文在**值**里（会被转义成 \\uXXXX，GUI 侧 loads 回来还原）。
    """
    def _f(v, nd=6):
        if v is None:
            return None
        try:
            return round(float(v), nd)
        except (TypeError, ValueError):
            return v
    out = {}
    for k in ('nominal', 'peak_nm', 'peak_cps', 'bg', 'net', 'sigma',
              'signif', 'snr', 'fwhm_nm', 'rld', 'slit_um', 'integral',
              'npts', 'step', 'delta', 'flat_spread'):
        out[k] = _f(m.get(k), 6 if k != 'integral' else 3)
    out['detected'] = bool(m.get('detected'))
    out['trusted'] = bool(m.get('trusted'))
    out['clipped'] = bool(m.get('clipped'))
    out['n_top'] = m.get('n_top')
    out['issues'] = list(m.get('issues') or [])
    out['band'] = m.get('band') or band_of(m.get('nominal') or 0.0)
    out['order'] = order_note(m.get('nominal') or 0.0)
    return out


def overall(lines):
    """整组线的总判定 → (结论串, 详情列表)。

    三问：① 线在不在（检出）② 位置对不对（波长）③ 宽窄对不对（分辨率）。
    任何一条不满足就点名是哪条线的哪一项 —— 让人一眼知道该动哪个旋钮。

    ★ 2026-10-23：饱和单独占一档。原来饱和只算"一项不达标"，结论写成
    「线都在，但有 1 项不达标」—— 听着像光路没问题，可实际上峰位和宽度
    同样是削顶削出来的假数，等于整套判据都失效了。必须分开说。
    ★ 2026-10-23：红外段（Ar 线）单独一档。Ar 线只在**含氩的灯**里存在，
    纯汞灯下整档测不到是灯的属性不是光路的故障，报"光路异常"就是误报。
    """
    if not lines:
        return u'没有有效数据', []
    got = [l for l in lines if l.get('detected')]
    miss = [l for l in lines if not l.get('detected')]
    nir_got = [l for l in got if l.get('band') == 'nir']
    nir_miss = [l for l in miss if l.get('band') == 'nir']
    other_miss = [l for l in miss if l.get('band') != 'nir']
    allissues = []
    for l in lines:
        for s in l.get('issues') or []:
            allissues.append(u'%.2f nm：%s' % (l.get('nominal') or 0.0, s))
    if not got:
        if miss and not other_miss:
            return (u'红外段（Ar 线）一条都没测到 —— 本灯若为纯汞灯属正常；'
                    u'若确是汞氩混合灯，则提示 PMT 长波响应衰减或光栅 2 '
                    u'效率异常（先确认灯型再下结论）'), allissues
        return (u'光路异常：%d 条目标线一条都没测到 —— 先查「灯亮不亮 / 进光被挡 / '
                u'高压在工作点 / 出口摆镜在 1」' % len(lines)), allissues
    sat = [l for l in got if l.get('clipped')]
    if sat:
        names = u'、'.join(u'%.2f' % (l.get('nominal') or 0.0) for l in sat)
        return (u'线能测到，但 %s 已饱和（峰顶被削平）⇒ 峰位/宽度/强度全部'
                u'不可作定量；先降光（关小入口缝 / 加中性减光片 / 降高压）再判'
                % names), allissues
    if other_miss:
        names = u'、'.join(u'%.2f' % (l.get('nominal') or 0.0) for l in other_miss)
        return (u'部分异常：%d/%d 条测到，缺 %s' % (len(got), len(lines), names)), \
            allissues
    if nir_miss:
        names = u'、'.join(u'%.2f' % (l.get('nominal') or 0.0) for l in nir_miss)
        return (u'UV/可见段正常，红外段（Ar 线）%s 未检出 —— 本灯若为纯汞灯'
                u'属正常；若确是汞氲混合灯，则提示 PMT 长波响应衰减或'
                u'光栅 2 效率异常' % names), allissues
    if allissues:
        return u'线都在，但有 %d 项不达标（见下表）' % len(allissues), allissues
    return (u'光路正常：%d 条目标谱线全部检出，峰位、宽度、信噪比均达标'
            % len(got)), []


# ============================================================
#  逐点质量标记（★ 2026-11-11 P0-B）
#
#  只**标记**，不参与任何计算：判峰、峰表、曲线、出图一律不看它。
#  为什么需要：低计数点的 cps 相对误差是 1/√N（N=100 时 10%），
#  孤立尖峰多半是宇宙线/电磁干扰 —— 光看数值分不出来，标记之后
#  后处理可以"跳过但不删"。
#
#  ★ 为什么尖峰判据不写在这里：它已经在 `sp_curve._isolated_spikes`
#    里实现（判据是"远高于中位数 + ±2 邻域无支撑"）。本函数只接受
#    它给出的下标集合，避免同一判据出现第二份。
# ============================================================
QC_LOW_COUNTS = 100.0        # total_counts 低于它 → 位 1
QC_FLAG_LOW = 1              # 低计数（统计不可信）
QC_FLAG_SPIKE = 2            # 孤立尖峰（疑似宇宙线/干扰）


def qc_flags(cps_list, totals, spike_idx=()):
    """逐点质量标记 → `[flags, ...]`（与输入等长；0 = 正常）。

    位 1 (1)：低计数 —— `total < QC_LOW_COUNTS`。N=100 时相对误差 10%，
              峰位/峰高都会被抖动带偏，标记出来供后处理取舍。
    位 2 (2)：孤立尖峰 —— 下标在 `spike_idx` 里（由 sp_curve 判）。

    ★ 不改输入、不参与判峰；调用方只把它写进汇总行与 scan_done。
    """
    out = []
    _spk = set(spike_idx or ())
    for i, (_c, _n) in enumerate(zip(cps_list, totals)):
        f = 0
        try:
            if float(_n) < QC_LOW_COUNTS:
                f |= QC_FLAG_LOW
        except (TypeError, ValueError):
            f |= QC_FLAG_LOW
        if i in _spk:
            f |= QC_FLAG_SPIKE
        out.append(f)
    return out


def qc_summary(cps_list, totals, spike_idx=()):
    """`qc_flags` 的聚合：返回 (flags 列表, {'n_low':…, 'n_spike':…})。"""
    fl = qc_flags(cps_list, totals, spike_idx)
    return fl, {'n_low': sum(1 for f in fl if f & QC_FLAG_LOW),
                'n_spike': sum(1 for f in fl if f & QC_FLAG_SPIKE)}
