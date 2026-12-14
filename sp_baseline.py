# -*- coding: utf-8 -*-
"""暗本底基线的唯一解析与校验实现（纯标准库，32/64 位都能 import）

为什么单独一个模块（2026-12-10，外部审查 P1-09/P1-23/P1-24）：
    同一份基线在四个地方各有一套判断 ——
      · `sp_worker._load_baseline`      严格（有限性、正数、hv 归一）
      · `sp_gui._read_fixed_baseline`   只看 `mean` 的真值 ⇒ **负数均值能通过**
      · `sp_gui._read_scan_baseline`    只数行数与波长范围 ⇒ 强度非法也算有效行
      · `sp_config._validate_baseline`  另一套正则式检查
    结果是"界面认为基线可用、后端实际不采用"，或"导入成功、采集时才发现不可用"。

本模块只做**解析与合法性判定**，不决定扣不扣、扣哪个 —— 那是 `sp_worker.bg_at` 的事。

三条边界：
  1. **个别坏行跳过并记录**（不影响整份基线可用性）；
  2. **波长非严格递增 ⇒ 整份拒绝** —— `bg_at` 用二分搜索插值，无序数据会静默算错，
     这种错误不报错、只出错数，比"没有基线"危险；
  3. 任何数值都必须有限（JSON 允许 NaN/Infinity，`float('nan') > 0` 恒为 False，
     历史上 NaN 均值曾被放行、把整条谱扣成 NaN）。
"""
import math

FIXED_NAME = u'暗本底基线.json'
SCAN_NAME = u'暗本底扫描基线.csv'
SCAN_MAX_LINES = 200000
SELECT_FLOAT_KEYS = ('std', 'cv', 'min', 'max')


def age_h(ts):
    """时间戳（'%Y-%m-%d %H:%M:%S'）→ 几小时前；解析不了返回 None。"""
    import time
    try:
        t = time.mktime(time.strptime(ts, '%Y-%m-%d %H:%M:%S'))
    except (TypeError, ValueError):
        return None
    return (time.time() - t) / 3600.0


def _finite(v):
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def content_sha1(raw, n=8):
    """原始字节 → SHA1 前 n 位（与 sp_paths.file_sha1 同口径）。

    ★ 2026-12-14（第二轮审查 4.7）：基线溯源要**一次读字节、同一份字节**
      既算哈希又解析。原来 `_load_baseline` 读文件解析后，meta 阶段再
      `file_sha1()` 读一次磁盘 —— 两次读之间文件被换掉，哈希就指向
      "新文件"而数据用的是"旧内容"。这里提供按字节算的入口，供一次读用。
    """
    import hashlib
    if raw is None:
        return ''
    h = hashlib.sha1()
    h.update(raw if isinstance(raw, (bytes, bytearray)) else bytes(raw))
    return h.hexdigest()[:n]


# ---------------------------------------------------------------- 定波长基线

def parse_fixed(d, strict_hv=False):
    """定波长基线（JSON 对象）→ (out|None, reasons)。

    out 为规范化后的 dict（含 'kind'='fixed'），None 表示不可用；
    reasons 是人读原因/告警列表（失败时至少一条；成功时可能为空或含告警）。

    strict_hv=True 时 hv 必须是有限数值，否则整份拒绝 —— 给**配置导入**用：
    用户带进来的坏数据要拦在门外。运行时加载用默认（False）：旧文件里
    hv 是字符串就当"没记高压"，不因此让整份基线失效（rc58 口径）。
    """
    rs = []
    if not isinstance(d, dict):
        return None, [u'不是 JSON 对象']
    try:
        mean = float(d.get('mean'))
    except (TypeError, ValueError):
        return None, [u'缺少可解析的 mean']
    if not math.isfinite(mean):
        return None, [u'mean=%r 不是有限数值' % (d.get('mean'),)]
    if mean <= 0:
        return None, [u'mean=%.3f 必须 > 0' % mean]

    out = dict(d)
    out['mean'] = mean
    out['kind'] = 'fixed'

    if 'n' in out and out['n'] is not None:
        try:
            out['n'] = int(out['n'])
        except (TypeError, ValueError):
            return None, [u'n=%r 不是整数' % (out['n'],)]
        if out['n'] <= 0:
            return None, [u'n=%d 必须 > 0' % out['n']]

    for k in SELECT_FLOAT_KEYS:
        if k in out and out[k] is not None:
            if not _finite(out[k]):
                return None, [u'%s=%r 不是有限数值' % (k, out[k])]
            out[k] = float(out[k])

    # hv：运行时口径 = 不是有限数就当"没记高压"（rc58）；
    #     导入口径（strict_hv）= 拒绝整份（用例 28g 守着这条）。
    if 'hv' in out and out['hv'] is not None:
        try:
            hv = float(out['hv'])
        except (TypeError, ValueError):
            hv = None
        if hv is None or not math.isfinite(hv):
            if strict_hv:
                return None, [u'hv=%r 不是有限数值' % (out['hv'],)]
            out.pop('hv', None)
        else:
            out['hv'] = hv

    # True/False = 明确标过；None = 旧文件没有这个字段（按"未知"处理，不冤枉）
    out['hv_ok'] = d.get('hv_ok') if isinstance(d.get('hv_ok'), bool) else None

    ts = out.get('ts')
    if ts is not None and not isinstance(ts, str):
        return None, [u'ts 不是字符串']
    # ★ 2026-12-14（第二轮审查 4.6）：解析器判"可用"就必须满足**下游契约** ——
    #   `sp_worker.bg_at()` 直接取 `b['ts']` / `b['n']`，缺字段会在采集时抛
    #   KeyError（不是"少一行提示"，是整轮任务崩在写数据头之前）。
    #   这里补齐占位并**如实告警**，而不是让下游自己想办法。
    if not ts:
        out['ts'] = u'?'
        rs = list(rs) + [u'ts 缺失 → 记为 "?"（基线时间未知，数据头会照抄这个问号）']
    if 'n' not in out or out['n'] is None:
        out['n'] = 0
        rs = list(rs) + [u'n 缺失 → 记为 0（样本数未记录，统计口径不可复核）']
    return out, rs


# ---------------------------------------------------------- 扫描基线（CSV）

def is_monotonic(pts):
    """波长严格递增？→ (ok, msg)。重复波长同样判 False（插值会除零或跳变）。"""
    for i in range(1, len(pts)):
        if pts[i][0] <= pts[i - 1][0]:
            return False, (u'波长非严格递增：第 %d 点 %g 之后是 %g —— 插值会算错，'
                           u'整份基线不可用' % (i + 1, pts[i - 1][0], pts[i][0]))
    return True, ''


def parse_scan_text(text):
    """扫描基线 CSV 文本 → (out|None, reasons)。

    out = {'kind':'scan','pts':[(nm,cps)...],'n','ts','wl_min','wl_max',
           'hv','hv_ok','cond'}。
    个别坏行跳过并记入 reasons；波长无序 **整份拒绝**（见模块 docstring）。
    """
    rs = []
    if not isinstance(text, str):
        return None, [u'不是文本']
    if '\x00' in text:
        return None, [u'含 NUL 字节']
    lines = text.splitlines()
    if len(lines) > SCAN_MAX_LINES:
        return None, [u'行数 %d 超过上限 %d' % (len(lines), SCAN_MAX_LINES)]

    pts, hdr, head = [], {}, []
    _bad = 0
    for line in lines:
        if line.startswith('#'):
            s = line[1:].strip()
            head.append(s)
            k, _, v = s.partition('=')
            if k.strip() and ' ' not in k.strip():
                hdr[k.strip()] = v.strip()
            continue
        if not line.strip() or line.startswith('wavelength'):
            continue
        a = line.split(',')
        if len(a) < 2:
            _bad += 1
            continue
        try:
            w, c = float(a[0]), float(a[1])
        except ValueError:
            _bad += 1
            continue
        if not (math.isfinite(w) and math.isfinite(c)) or c < 0:
            _bad += 1
            continue
        pts.append((w, c))
    if _bad:
        rs.append(u'跳过 %d 行非法数据（非数值/非有限/负数）' % _bad)
    if len(pts) < 3:
        return None, rs + [u'有效点只有 %d 个（至少 3）' % len(pts)]

    ok, msg = is_monotonic(pts)
    if not ok:
        return None, rs + [msg]

    hv = hdr.get('hv')
    try:
        hv = float(hv)
        if not math.isfinite(hv):
            hv = None
    except (TypeError, ValueError):
        hv = None

    _hvok_raw = hdr.get('hv_ok')
    if _hvok_raw is None:
        hv_ok = None
    else:
        hv_ok = str(_hvok_raw).strip().lower() not in ('0', 'false', 'no', '')

    # 条件头**不在这里解析** —— `_parse_cond_text` 在 sp_worker 里，而本模块要被
    # 64 位侧（GUI）import，不能反向依赖后端。把原始头文本带回去，由后端加载时
    # 自行解析（条件口径仍只有 sp_worker 那一个实现）。
    cond = {}
    if hv is not None:
        cond['hv'] = hv

    return {'kind': 'scan', 'pts': pts, 'n': len(pts),
            'ts': hdr.get('ts', ''), 'wl_min': pts[0][0], 'wl_max': pts[-1][0],
            'hv': hv, 'hv_ok': hv_ok, 'cond': cond,
            'head': '  '.join(head)}, rs


def summary_fixed(out):
    """给界面用的一行摘要（不参与判定）。"""
    if not out:
        return u'无'
    return u'%.0f cps（%s，n=%d）' % (out['mean'], out.get('ts') or '?', out.get('n') or 0)


def summary_scan(out):
    """给界面用的一行摘要（不参与判定）。"""
    if not out:
        return u'无'
    return u'%d 点 %.1f–%.1f nm（%s）' % (out['n'], out['wl_min'], out['wl_max'],
                                          out.get('ts') or '?')
