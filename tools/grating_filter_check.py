# -*- coding: utf-8 -*-
"""光栅 / 滤光片 两项验证（2026-09-27 光栅核查之后要做的实测）

背景
----
核查发现：过去所有 600→700 nm 扫描的数据头都是 `grating=1` —— 也就是跑在
**闪耀 300 nm** 的那片光栅上，而该波段效率最高的其实是**闪耀 850 nm** 的 G2。

按一级效率标量近似 η = sinc²(π(1−λb/λ))，两片效率在 **(300+850)/2 = 575 nm** 相等，
600~700 全段 G2 都更优（660 nm 处估算 2.26 倍）。**但那是模型估算，必须实测。**

本工具做两件事：

模式 A（--mode=grating）双光栅对比
    在指定波长（默认 660 nm）用 G1 / G2 各测 N 次，给出**实测增益**，并与模型估算对照。
    切换光栅要 56~62 s，而且 `SetGrating` 返回码不可信 ⇒ 每次都回读确认（mono:state）。

模式 B（--mode=filter）滤光片位识别
    滤光片轮拆不开、看不到标签，所以用**光学方法**判断每个位是什么片：
    同一位分别在紫外（默认 300 nm）与可见（默认 600 nm）各测一次，看比值。
        可见/紫外 ≫ 1  → 长波通（挡二级 UV，正是 600~700 nm 扫描需要的）
        两者相近       → 通带 / 中性片
        紫外/可见 ≫ 1  → 短波通 / UV 带通
    ⚠️ 300 与 600 nm 都在光栅 1（闪耀 300 nm）的可用范围内 ⇒ 本模式强制用 G1。

用法
----
    py32\\python.exe tools\\grating_filter_check.py --mode=grating
    py32\\python.exe tools\\grating_filter_check.py --mode=grating --wl=660 --n=3
    py32\\python.exe tools\\grating_filter_check.py --mode=filter
    py32\\python.exe tools\\grating_filter_check.py --mode=filter --uv=300 --vis=600 --n=2

两个模式都**先做前置计数检查**：连采若干次都测不到计数就直接停手，并自动跑
「触发链路自检」告诉你断在哪 —— 而不是切完光栅给你一份"两个 0 的对比"。
确实要强行跑，加 `--force`（结果自己负责）。

⚠️ 前提：常驻服务在跑；PMT 高压已在工作点（−1000 V）；光源稳定、光纤已固定。
⚠️ 会**驱动光栅/滤光片电机**（有声响属正常），结束时尽量恢复起始状态。
★ 跑之前一定先过**前置检查**：有信号才动手（见 preflight）。
"""
import argparse
import math
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 仓库根
from repeat_test import Client, once, stats          # noqa: E402
import sp_optics                                    # noqa: E402  光学件取值唯一来源

# ★ 2026-10-20（审查第 20 条）：闪耀波长从 sp_optics 取 —— 这个脚本**要进发布包**，
#   原来这里写死一份 {1:300, 2:850}，与 sp_gui / sp_worker 靠注释"同源"；
#   换光栅 / 修正标定值时，这里不会跟着变，而它产出的正是"实测增益 vs 模型"对照。
BLAZE = sp_optics.GRATING_BLAZE
GRATING_SWITCH_S = sp_optics.GRATING_SWITCH_S

# 前置检查门槛：连采若干次里最大 cps 低于这个值就判定"没有信号"，直接不干。
# 为什么是 1.0：真实工作点下 660 nm 有 1e4 量级；而"触发没被接受"时是**精确的 0**。
SIG_FLOOR = 1.0


def eff(lam, lb):
    """一级相对效率标量近似（与核查文档同一个模型，便于对照）。"""
    x = 1.0 - lb / lam
    if abs(x) < 1e-9:
        return 1.0
    s = math.sin(math.pi * x) / (math.pi * x)
    return s * s


def model_gain(lam):
    """该波长下 G2 相对 G1 的模型增益。"""
    a, b = eff(lam, BLAZE[1]), eff(lam, BLAZE[2])
    return (b / a) if a > 1e-9 else float('inf')


def mono_state(c):
    """读单色仪当前状态（只读）。返回 dict 或 None。"""
    for ev in c.cmd('mono:state'):
        if ev.get('t') == 'mono':
            return ev
        if ev.get('t') == 'issue':
            print('    ⚠ %s' % ev.get('msg'))
    return None


def set_and_verify(c, cmd, key, want, what, tries=3, settle=1.2):
    """发一条设置命令 → 回读确认真的生效（SetGrating 返回码不可信，必须回读）。"""
    for k in range(tries):
        c.cmd(cmd, hard_timeout=200.0)
        time.sleep(settle)
        st = mono_state(c)
        if st is not None and abs(st.get(key, -999) - want) < 0.05:
            return True
        print('    回读 %s = %s（期望 %s），重试 %d/%d'
              % (what, None if st is None else st.get(key), want, k + 1, tries))
    return False


def measure(c, n):
    """连采 n 次，返回 cps 列表（失败的点不计）。"""
    vals = []
    for _ in range(n):
        r = once(c)
        if r:
            vals.append(r[0])
        time.sleep(0.15)
    return vals


def run_chain(c):
    """跑后端「触发/计数链路自检」并把结论原样打出来（定位"为什么没有计数"）。"""
    print('   正在跑「触发链路自检」（不动单色仪、不改配置）…')
    for ev in c.cmd('chain', hard_timeout=400.0):
        t = ev.get('t')
        if t in ('log', 'issue') and ev.get('msg'):
            print('   %s %s' % ('⚠' if t == 'issue' else '·', ev['msg']))


def preflight(c, n, floor=SIG_FLOOR, force=False):
    """计数链路**前置检查** —— 没有计数的地方就没有可比性。

    为什么非有不可（2026-09-27 现场教训）：
    SR430 收不到触发（AUX1 后面板 → TRIGGER 前面板那根 BNC 短线的问题），
    G1 / G2 两次都测到 **0 cps**，工具却照样跑完两分钟、打印出"实测增益 ∞ 倍"，
    甚至按 0/0 的比较给出"与模型一致"的假结论。
    ⇒ **"测到 0" 与 "两片一模一样" 是两回事**；工具必须自己认出"这次没数据"。

    返回 True = 可以继续；False = 应中止（除非 --force）。
    """
    vals = measure(c, max(2, n))
    if vals and max(vals) >= floor:
        print('前置检查：连采 %d 次有信号（最大 %.0f cps）✅\n' % (len(vals), max(vals)))
        return True

    print('=' * 62)
    print('✗ 前置检查不通过：连采 %d 次都没有计数（%s）'
          % (len(vals), '采不到数据' if not vals else 'cps 全为 %s'
             % '/'.join('%.0f' % v for v in vals)))
    print('  现在去切光栅 / 滤光片，只会得到"两个 0"的对比 —— **结果必然无效**。')
    print('  先定位"为什么一点计数都没有"：\n')
    try:
        run_chain(c)
    except Exception as e:                       # noqa: BLE001
        print('   （链路自检没跑起来：%r）' % e)
    print('\n  ⇒ 按上面 ④ 的清单处理：AUX1（后面板）→ TRIGGER（前面板）那根 BNC 短线。')
    print('     实测确认有计数后，重跑本工具。')
    if force:
        print('\n  （--force：仍按你的要求继续 —— **本次结果不可信**）')
        print('=' * 62)
        return True
    print('=' * 62)
    return False


# ----------------------------------------------------------------------
def mode_grating(c, a):
    st0 = mono_state(c)
    if st0 is None:
        print('读不到单色仪状态 —— 先「连接 / 重连」')
        return 1
    g0, wl0 = int(st0['grating']), float(st0['wl'])
    print('起始状态：光栅 %d ｜ %.1f nm ｜ 滤光片第 %d 位 ｜ 入缝 %.1f µm'
          % (g0, wl0, int(st0['filter']), float(st0['slit'])))
    print('测量波长 %.1f nm，每片采 %d 次\n' % (a.wl, a.n))

    # ★ 先验证"链路是通的、有计数"，再去动光栅 —— 切一次要 56~62 s，不能白切两次
    if not preflight(c, a.n, force=a.force):
        return 2

    res = {}
    for g in (1, 2):
        print('—— 光栅 %d（闪耀 %g nm）——' % (g, BLAZE[g]))
        if int(st0['grating']) != g:
            print('   切光栅中…（需 56~62 s，请勿操作仪器）')
        ok = set_and_verify(c, 'optics:grating=%d' % g, 'grating', g, '光栅')
        if not ok:
            print('   ✗ 光栅回读始终不是 %d —— 该片可能不在转塔上，跳过' % g)
            continue
        # ★ 先切光栅、再设波长：光栅换了之后波长上下限会变
        set_and_verify(c, 'optics:wl=%.2f' % a.wl, 'wl', a.wl, '波长', tries=2, settle=1.0)
        time.sleep(0.5)
        vals = measure(c, a.n)
        if not vals or max(vals) < SIG_FLOOR:
            print('   ✗ 这片光栅**没有计数**（%s）—— 该条件无数据，不参与对比'
                  % ('采不到数据' if not vals else 'cps 全 0'))
            print('     链路可能中途掉了 → 先跑「触发链路自检」')
            print()
            continue
        m, sd, cv, lo, hi = stats(vals)
        res[g] = m
        print('   %d 次：均值 %.0f cps（标准差 %.0f，CV %.1f%%，范围 %.0f~%.0f）'
              % (len(vals), m, sd, cv, lo, hi))
        if max(vals) < 50:
            print('   ⚠ 信号很弱（峰值 %.0f cps）：本次对比的统计置信度低，'
                  '建议先把光调强或加大 n 再测' % max(vals))
        if cv > 5:
            print('   ⚠ CV > 5%：进光可能不稳（光纤要夹持固定），本次对比可信度降低')
        print()

    if len(res) < 2:
        print('只有 %d 片光栅测到数据，**无法对比**（不是"两片一样"）。' % len(res))
        print('先解决计数链路 / 光路，再重测。')
        return 1
    if res[1] < SIG_FLOOR or res[2] < SIG_FLOOR:
        print('=' * 62)
        print('✗ 本次结果**无效**：有光栅的计数低于 %.1f cps —— 没有信号就没有可比性。'
              % SIG_FLOOR)
        print('=' * 62)
        return 2

    meas = res[2] / res[1] if res[1] > 0 else float('inf')
    mod = model_gain(a.wl)
    print('=' * 62)
    print('结果（%.1f nm 处）' % a.wl)
    print('  光栅 1（闪耀 300 nm）：%8.0f cps' % res[1])
    print('  光栅 2（闪耀 850 nm）：%8.0f cps' % res[2])
    print('  ★ 实测增益 G2/G1 = %.2f 倍' % meas)
    print('    模型估算        = %.2f 倍（η=sinc² 近似）' % mod)
    ratio = (meas / mod) if mod > 0 else 0
    if 0.7 <= ratio <= 1.4:
        print('  ⇒ 实测与模型一致（偏差 %.0f%%），可以按模型规则选光栅' % ((ratio - 1) * 100))
    else:
        print('  ⇒ 实测与模型差 %.0f 倍关系（实测/模型 = %.2f）—— 以**实测**为准，'
              '并把实测值记进项目文档' % (abs(meas - mod), ratio))
    print('  建议：%.0f nm %s 光栅（分界 575 nm）'
          % (a.wl, '≥575 → 用光栅 2' if a.wl >= 575 else '<575 → 用光栅 1'))

    if a.restore and int(st0['grating']) in (1, 2):
        print('\n恢复起始光栅 %d …' % int(st0['grating']))
        set_and_verify(c, 'optics:grating=%d' % int(st0['grating']), 'grating',
                       int(st0['grating']), '光栅', tries=1)
    print('=' * 62)
    return 0


# ----------------------------------------------------------------------
def mode_filter(c, a):
    st0 = mono_state(c)
    if st0 is None:
        print('读不到单色仪状态 —— 先「连接 / 重连」')
        return 1
    g0, f0 = int(st0['grating']), int(st0['filter'])
    print('起始状态：光栅 %d ｜ 滤光片第 %d 位' % (g0, f0))
    print('策略：%g nm（紫外）与 %g nm（可见）各测 %d 次，看比值 —— '
          '两者都在光栅 1 的可用范围内，本模式强制光栅 1\n' % (a.uv, a.vis, a.n))
    if not preflight(c, a.n, force=a.force):
        return 2
    if not set_and_verify(c, 'optics:grating=1', 'grating', 1, '光栅'):
        print('✗ 切不到光栅 1，无法进行（本模式必须有 UV 段光栅）')
        return 1

    rows = []
    # ★ 2026-10-20（审查第 20 条）：位号从 sp_optics.OPTICS_SPECS 取 ——
    #   这里原来写死 range(1, 7)，而它**要进发布包**：装第 6 位以上滤光片时
    #   界面/后端都放行、这个脚本却只测前 6 位，且没有任何守卫会报错。
    for f in [int(x) for x in sp_optics.OPTICS_SPECS['filter']['choices']]:
        print('—— 滤光片第 %d 位 ——' % f)
        if not set_and_verify(c, 'optics:filter=%d' % f, 'filter', f,
                              '滤光片', tries=2, settle=0.8):
            print('   读不回这一位（可能是手动滤光片轮或空位），跳过\n')
            continue
        out = {}
        for tag, wl in (('uv', a.uv), ('vis', a.vis)):
            set_and_verify(c, 'optics:wl=%.2f' % wl, 'wl', wl, '波长',
                           tries=2, settle=1.0)
            vals = measure(c, a.n)
            out[tag] = statistics.mean(vals) if vals else 0.0
            print('   %s %5.0f nm：%8.0f cps' % (tag, wl, out[tag]))
        ratio = (out['vis'] / out['uv']) if out['uv'] > 1e-9 else float('inf')
        rows.append((f, out['uv'], out['vis'], ratio))
        print('   可见/紫外 = %s\n' % ('∞' if ratio == float('inf') else '%.2f' % ratio))

    if not rows:
        print('一个滤光片位都没读到。')
        return 1

    print('=' * 62)
    print('滤光片位识别汇总（%g nm 紫外 vs %g nm 可见）' % (a.uv, a.vis))
    print('  %-6s %12s %12s %10s   %s' % ('位', '紫外 cps', '可见 cps', '可见/紫外', '判读'))
    for f, uv, vis, r in rows:
        if uv < SIG_FLOOR and vis < SIG_FLOOR:
            tag = '**无数据**（两个波长都没计数 → 链路/光路问题，不是"不透光"）'
        elif uv < 20 and vis < 20:
            tag = '两段都几乎无光（不透光 / 空位？）'
        elif r >= 5:
            tag = '长波通（挡 UV 通可见）★ 600~700 nm 扫描要用这种'
        elif r <= 0.2:
            tag = '短波通 / UV 带通'
        else:
            tag = '中性 / 宽带（两段都通）'
        print('  %-6d %12.0f %12.0f %10s   %s'
              % (f, uv, vis, ('∞' if r == float('inf') else '%.2f' % r), tag))
    print('=' * 62)
    print('提示：600~700 nm 的一级 = 300~350 nm 的二级，必须有长波通挡；')
    print('      选定后把位号写进 sp_optics / 数据头，别再靠猜。')

    if a.restore:
        print('\n恢复起始滤光片位 %d …' % f0)
        set_and_verify(c, 'optics:filter=%d' % f0, 'filter', f0, '滤光片',
                       tries=1, settle=0.8)
    return 0


def main():
    ap = argparse.ArgumentParser(description='光栅 / 滤光片 验证')
    ap.add_argument('--mode', choices=('grating', 'filter'), default='grating')
    ap.add_argument('--wl', type=float, default=660.0, help='模式 grating：测量波长')
    ap.add_argument('--n', type=int, default=3, help='每个条件连采次数')
    ap.add_argument('--uv', type=float, default=300.0, help='模式 filter：紫外波长')
    ap.add_argument('--vis', type=float, default=600.0, help='模式 filter：可见波长')
    ap.add_argument('--restore', action='store_true', default=True,
                    help='结束时恢复起始光栅/滤光片位（默认开）')
    ap.add_argument('--no-restore', dest='restore', action='store_false')
    ap.add_argument('--force', action='store_true',
                    help='跳过前置计数检查（明知没有计数仍要跑时用 —— 结果不可信）')
    a = ap.parse_args()

    c = Client()
    try:
        print('=' * 62)
        print('光栅 / 滤光片验证   mode=%s' % a.mode)
        print('=' * 62)
        if a.mode == 'grating':
            return mode_grating(c, a)
        return mode_filter(c, a)
    finally:
        c.close()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('\n已中断')
        sys.exit(1)
