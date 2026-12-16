# -*- coding: utf-8 -*-
"""波长标定修正 —— 把 Hg-Ar 灯标定结果写进光谱程序，自动生效（2026-10-19 fun 要求）

标定结论（2026-10-19 五点实测，详见 docs/contract/仪器软硬件规格总表.md「波长标定」节）：

    Δ = 实测峰位 − 标称值；修正规则：**设 W → 设 (W − Δ)**

    光栅 1（λ ≤ 575 nm）：253.65 → −0.003｜365.02 → +0.016｜546.07 → +0.056
                          （三点分段线性插值；范围外钳到端点，不外推）
    光栅 2（λ > 575 nm）：576.96 → +0.091｜706.72 → +0.089（≈常数 +0.09）

    ⚠ 两段是各自光栅的机械零位，**跨 575 nm 分界不连续** —— 按当前光栅选段，
       不跨段插值（与 do_scan 自动换栅同一条分界规则）。

界面（64 位）与后端（32 位 daemon）共用本模块（与 sp_optics 同一模式）。
配置文件：<根>/波长标定.json；缺失/损坏时用内置默认表（DEFAULT），开箱即用。

★ 边界：wlcal 标定扫描**不应用**本修正 —— 它量的就是原始偏差，修正了还怎么标。
  本模块只服务"按标称值采谱"的路径（scan / tscan / darkscan / optics 设波长）。
"""
import io
import copy
import hashlib
import json
import math
import os
import time

import sp_optics  # noqa: E402  原子写唯一实现（同目录、纯标准库，见 atomic_write_text）

BASE = os.path.dirname(os.path.abspath(__file__))
WLCAL_FILE = os.path.join(BASE, '波长标定.json')
# ★ 2026-10-24（P1）：单个偏差点允许的绝对值上限。实测五点都在 0.1 nm 量级；
#   超过 5 nm 的点只可能是坏数据（手改/错列/单位错），保留它会把整段波长轴带偏。
MAX_DELTA_NM = 5.0

# 内置默认表 = 2026-10-19 五点首标结果（配置文件缺失/损坏时的兜底）
DEFAULT = {
    'enabled': True,
    'auto_update': True,          # wlcal 标定完是否自动回写配置
    'updated': '2026-10-19',
    'grating1': [[253.65, -0.003], [365.02, 0.016], [546.07, 0.056]],
    'grating2': [[576.96, 0.091], [706.72, 0.089]],
}

# 光栅分界（与 sp_worker.GRATING_CROSS_NM 同值；本模块不 import 后端，避免环依赖）
GRATING_CROSS_NM = 575.0

# 上一次 load() 发现的问题（坏点 / 文件读坏）。空列表 = 一切正常。
# ★ 调用方（尤其 do_wlcal 回写前）应当看一眼它，把话说出来 —— 静默回退默认表
#   是最难发现的一类错：扫描照跑、数据头照写 wlcal=，只是修正量不是你的标定值。
LAST_LOAD_BAD = []


def _parse_snapshot(raw, path, read_err=None, exists=True):
    """原始字节 → (解析后的配置 dict, 问题列表, 是否发生默认表回退)。

    解析与 load()/snapshot() 共用同一实现：保证"记录的哈希"就是
    "实际解析并用于波长修正的那份字节"。
    """
    bad = []
    fallback = False
    d = {}
    if raw is None:
        if exists and read_err is not None:
            bad.append('波长标定.json 读不了（%r）→ 已回退内置默认表' % (read_err,))
            fallback = True
        else:
            # 文件不存在：开箱即用内置默认表（正常路径）＋明确标记 fallback
            fallback = True
    else:
        try:
            d = json.loads(raw.decode('utf-8'))
            if not isinstance(d, dict):
                raise ValueError('顶层不是 JSON 对象')
        except (IOError, OSError, ValueError, TypeError, UnicodeError) as e:
            bad.append('波长标定.json 读不了（%r）→ 已回退内置默认表' % (e,))
            d = {}
            fallback = True
    for k in ('grating1', 'grating2'):
        pts = d.get(k)
        if pts is None:
            d[k] = [list(p) for p in DEFAULT[k]]
            fallback = True
            continue
        if not isinstance(pts, list):
            bad.append('%s 不是列表 → 整段用内置默认表' % k)
            d[k] = [list(p) for p in DEFAULT[k]]
            fallback = True
            continue
        good, dropped = [], 0
        for p in pts:
            try:
                if not isinstance(p, (list, tuple)) or len(p) < 2:
                    raise TypeError('点不是 [波长, Δ] 二元组')
                a, b = float(p[0]), float(p[1])
            except (TypeError, ValueError):
                dropped += 1
                continue
            # ★ 2026-10-24（P1）：JSON 允许 NaN/Infinity；一个 NaN 点会让整段
            #   插值结果变成 nan（随后 ShamrockSetWavelength(nan)），且不报错。
            if (not (math.isfinite(a) and math.isfinite(b))
                    or not (sp_optics.WL_MIN <= a <= sp_optics.WL_MAX)
                    or abs(b) > MAX_DELTA_NM):
                dropped += 1
                continue
            good.append([a, b])
        if not good:
            bad.append('%s %d 个点全部读不了 → 整段用内置默认表' % (k, len(pts)))
            good = [list(p) for p in DEFAULT[k]]
            fallback = True
        elif dropped:
            bad.append('%s 跳过 %d 个坏点（保留 %d 个）' % (k, dropped, len(good)))
        d[k] = sorted(good, key=lambda p: p[0])
    d.setdefault('enabled', True)
    d.setdefault('auto_update', True)
    d.setdefault('updated', DEFAULT['updated'])
    return d, bad, fallback


def read_snapshot(path=None):
    """读取**唯一一份**标定事实快照（P0-04）。

    顺序固定：读原始字节 → 算 SHA-256 → 解析/校验 → 冻结 data/issues/fallback。
    任务实际波长修正、CSV 头、meta、质量报告与 provenance 全部只认这一份，
    不再允许中途第二次 load() 或第二次算哈希。
    """
    global LAST_LOAD_BAD
    path = WLCAL_FILE if path is None else path
    raw, read_err = None, None
    exists = os.path.exists(path)
    try:
        with open(path, 'rb') as f:
            raw = f.read()
    except (IOError, OSError) as e:
        read_err = e
    d, bad, fallback = _parse_snapshot(raw, path, read_err, exists)
    LAST_LOAD_BAD = list(bad)
    sha = hashlib.sha256(raw).hexdigest() if raw is not None else None
    return {
        'schema': 'wlcal-snapshot/1',
        'source': path,
        'sha256': sha,
        'bytes': (len(raw) if raw is not None else 0),
        'data': d,
        'updated': d.get('updated'),
        'issues': list(bad),
        'fallback': bool(fallback),
        # 文件读坏/整段回退默认且有问题 → 不可靠；仅少数坏点被跳过仍可用，
        # 但 issues 会原样写进 meta，绝不静默。
        'reliable': not (bool(fallback) and bool(bad)),
        'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


def _as_data(snap):
    """兼容两种入参：数据 dict 或 read_snapshot() 的完整快照。"""
    if isinstance(snap, dict) and isinstance(snap.get('data'), dict):
        return snap['data']
    return snap


def load():
    """读配置 → dict。**逐点**降级：坏点跳过并记进 LAST_LOAD_BAD。

    现统一走 read_snapshot()：读字节、哈希、解析是同一次操作。
    """
    return read_snapshot()['data']


def save(d):
    """写配置（人可读的 JSON；enabled/auto_update/updated 一并保留）。

    ★ 2026-10-20：改成原子写（先写临时文件再 os.replace）。以前直接
      `open(WLCAL_FILE,'w')`，写到一半崩溃 ⇒ 半截 JSON ⇒ 下次 load() 静默
      回退默认表 —— 五点真机标定就这么悄悄丢了。
    """
    d = dict(d)
    d['updated'] = time.strftime('%Y-%m-%d %H:%M')
    for k in ('grating1', 'grating2'):
        clean = []
        for a, b in d.get(k, DEFAULT[k]):
            a, b = float(a), float(b)
            # ★ 2026-10-24（P1）：宁可在写盘前抛错（dispatch 会报"命令异常"），
            #   也不要把 nan 写进标定表 —— 读侧虽然也会挡，但现场很难看出是哪一步坏的。
            if not (math.isfinite(a) and math.isfinite(b)) or abs(b) > MAX_DELTA_NM:
                raise ValueError('标定点含非有限/超限值：%r' % ((a, b),))
            clean.append([a, b])
        d[k] = sorted(clean, key=lambda p: p[0])
    sp_optics.atomic_write_text(WLCAL_FILE, json.dumps(d, ensure_ascii=False, indent=1))
    return d


def grating_for(wl):
    """按波长推断光栅段（与 do_scan 自动换栅同规则：λ ≤ 575 → G1，否则 G2）。"""
    return 1 if float(wl) <= GRATING_CROSS_NM else 2


def _interp(points, wl):
    """分段线性插值；范围外**钳到端点**（不外推 —— 外推等于把未标定段当真值）。"""
    if wl <= points[0][0]:
        return points[0][1]
    if wl >= points[-1][0]:
        return points[-1][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= wl <= x1:
            if x1 == x0:
                return y0
            return y0 + (y1 - y0) * (wl - x0) / (x1 - x0)
    return points[-1][1]


def delta_for(wl, grating=None):
    """标称波长 wl 处的偏差 Δ（nm）。grating=None 时按波长推断段。

    enabled=False（配置里手动关闭）时返回 0.0 —— 一键回到"不修正"老行为。
    """
    d = load()
    if not d.get('enabled', True):
        return 0.0
    g = grating if grating in (1, 2) else grating_for(wl)
    pts = d['grating1'] if g == 1 else d['grating2']
    return _interp(pts, float(wl))


def coverage(d=None):
    """标定表覆盖范围 → {'enabled','updated','grating1':[lo,hi],'grating2':[lo,hi]}。

    ★ 2026-12-16（D 阶段）：以前 meta 只记 updated/哈希，读数据的人
    看不出"这段波长在不在标定覆盖内"。覆盖范围与外推状态一并写进 meta。
    """
    if d is None:
        d = load()
    d = _as_data(d)

    def _rng(pts):
        try:
            xs = [float(p[0]) for p in (pts or [])]
        except (TypeError, ValueError, IndexError):
            return None
        return [min(xs), max(xs)] if xs else None

    return {'enabled': bool(d.get('enabled', True)),
            'updated': d.get('updated'),
            'grating1': _rng(d.get('grating1')),
            'grating2': _rng(d.get('grating2'))}


# ★ 2026-12-16（P1-19）：**独立验证**区间 ≠ 锚点覆盖区间。
#   这是人工登记的实测事实：G1 四个锚点经细扫残差复核；G2 只有 576.96/579.066
#   双线复核，706.72 是同量外推、>580 nm 未逐段验证。改表时必须同步复核这里。
VALIDATED_ANCHORS = {
    'grating1': (313.155, 404.656, 435.84, 546.07),
    'grating2': (576.96, 579.066),
}
G2_UNVERIFIED_FROM_NM = 580.0


def regions(d=None):
    """区分锚点覆盖、独立验证、外推与未验证区域（P1-19）。

    字段名保持 additive：`coverage()` 的旧口径不动，新字段给读数据的人
    明确边界，避免把"有锚点但没独立复核"当成"已验证"。
    """
    d = _as_data(d if d is not None else load())
    cov = coverage(d)
    out = {'enabled': cov['enabled'], 'updated': cov['updated'],
           'grating1': {'anchor_coverage': cov['grating1'],
                        'validated': None, 'unverified_note': None},
           'grating2': {'anchor_coverage': cov['grating2'],
                        'validated': None, 'unverified_note': None},
           'discontinuity_nm': GRATING_CROSS_NM}
    for key in ('grating1', 'grating2'):
        anchors = VALIDATED_ANCHORS[key]
        out[key]['validated'] = [min(anchors), max(anchors)]
    out['grating2']['unverified_note'] = (
        '>%.1f nm 无独立验证；706.72 为同量外推' % G2_UNVERIFIED_FROM_NM)
    out['grating1']['unverified_note'] = '<%.3f nm 为外推（钳端点）'
    out['grating1']['unverified_note'] %= VALIDATED_ANCHORS['grating1'][0]
    return out


def classify(wl, grating=None, d=None):
    """把某个实测波长归类 → anchor_validated / anchor_unverified /
    extrapolated / unverified_gt_580 / grating_boundary（P1-19）。
    """
    d = _as_data(d if d is not None else load())
    g = grating if grating in (1, 2) else grating_for(wl)
    key = 'grating1' if g == 1 else 'grating2'
    x = float(wl)
    if abs(x - GRATING_CROSS_NM) < 1e-9:
        return 'grating_boundary'
    pts = d.get(key) or []
    try:
        xs = [float(p[0]) for p in pts]
    except (TypeError, ValueError, IndexError):
        return 'unknown'
    if not xs or x < min(xs) or x > max(xs):
        return 'extrapolated'
    if g == 2 and x > G2_UNVERIFIED_FROM_NM:
        return 'unverified_gt_580'
    lo, hi = (min(VALIDATED_ANCHORS[key]), max(VALIDATED_ANCHORS[key]))
    return 'anchor_validated' if lo <= x <= hi else 'anchor_unverified'


def extrapolated(wl, grating=None, d=None):
    """wl 是不是落在所用光栅段标定点范围之外（范围外 Δ 被钳到端点）。"""
    if d is None:
        d = load()
    d = _as_data(d)
    g = grating if grating in (1, 2) else grating_for(wl)
    pts = d.get('grating1' if g == 1 else 'grating2') or []
    try:
        xs = [float(p[0]) for p in pts]
        return not (min(xs) <= float(wl) <= max(xs))
    except (TypeError, ValueError, IndexError):
        return True


def snapshot():
    """读一份完整标定事实快照（P0-04）。

    返回 read_snapshot() 的完整对象：data + 原始字节 SHA-256 + issues/fallback。
    长任务开始时拍一次，之后实际波长修正、CSV 头、meta、质量报告全部共用。
    """
    return copy.deepcopy(read_snapshot())


def apply_snap(snap, wl, grating=None):
    """与 `apply()` 同语义，但用**传入的快照**，不读盘。

    兼容旧数据 dict 与 read_snapshot() 完整对象。
    """
    data = _as_data(snap)
    if not data.get('enabled', True):
        dl = 0.0
    else:
        g = grating if grating in (1, 2) else grating_for(wl)
        pts = data['grating1'] if g == 1 else data['grating2']
        dl = _interp(pts, float(wl))
    return float(wl) - dl, dl, grating_for(wl)


def apply(wl, grating=None):
    """标称 → 实际设定值。返回 (实际值, Δ, 段号)。

    例：apply(500) → (499.990, +0.010, 1)（G1 段 500 nm 处插值 Δ）。
    ⚠ 长任务内请用 apply_snap(snapshot(), ...)（见 snapshot 的说明）。
    """
    return apply_snap(snapshot(), wl, grating)


def update_from_wlcal(center, delta):
    """wlcal 标定完回写配置：更新/新增该标称线的 Δ（fun：全自动 + 自动回写）。

    策略：找与 center 差 <0.05 nm 的既有点 → 替换 Δ；否则插入并排序。
    只动这一段（center 所在光栅段）的一个点，其他点与 enabled/auto_update 不动。
    返回 (人读说明, 新配置 dict)。
    """
    d = load()
    g = 'grating1' if float(center) <= GRATING_CROSS_NM else 'grating2'
    pts = [list(p) for p in d[g]]
    hit = False
    for p in pts:
        if abs(p[0] - float(center)) < 0.05:
            p[1] = round(float(delta), 4)
            hit = True
            break
    if not hit:
        pts.append([round(float(center), 4), round(float(delta), 4)])
    d[g] = sorted(pts, key=lambda p: p[0])
    save(d)
    return (u'%s 段 %.2f nm → Δ=%+.4f nm（后续扫描自动按新值修正）'
            % ('G1' if g == 'grating1' else 'G2', float(center), float(delta))), d
