# -*- coding: utf-8 -*-
"""手动狭缝标定：分段计划 + 定时启动 + 连续记录 + 按段汇总

用法（必须 32 位 Python，标定期间不要开界面/控制台）：

  分段模式（推荐，能同时看"是否有响应"和"是否可逆"）：
    py32\\python.exe -u py32\\slit_cal_run.py --start-at 10:45:00 --hv -1000 ^
        --plan "基线:60,进1:30,进2:30,进3:30,进4:30,进5:30,进6:30,进7:30,进8:30,退回:30,复测:90"

  阶梯模式（每 N 秒一档）：
    py32\\python.exe -u py32\\slit_cal_run.py --start-at 10:45:00 --duration 620 ^
        --step-sec 30 --unit 大格 --hv -1000

设计要点：
· 按**墙钟时间**启动（两端各自看表，不需要喊口令），到点打印 GO
· 每点约 5.05 秒（采集时序 2.76 s + 读 1024 bin 2.29 s）
· 跳过每段开头 3 秒的过渡采样（避开拧旋钮的动作）
· --plan 用 "标签:秒数" 逗号分隔；记录 CSV 带 phase 列，结束按段汇总
· 连接/读取都做了防错位处理（清队列 + 重试），见 drain/qfloat/robust_open
"""
import argparse
import ctypes
import datetime
import io
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sp_worker as sw          # noqa: E402

OUTDIR = os.path.join(sw.BASE, '现场验证_SR430快照')
SKIP_HEAD = 3.0                 # 每段跳过开头多少秒（拧旋钮的过渡）


# ---------------- 连接与读取的稳健封装 ----------------

def drain(w, maxn=40):
    """清空 SR430 输出队列里的残留响应（被中断的事务会留下垃圾，
    症状是问 AUX2? 却返回 *IDN? 的字符串）"""
    g, ud = w.g, w.ud
    if g is None:
        return 0
    g.ibtmo.argtypes = [ctypes.c_int, ctypes.c_int]
    g.ibtmo(ud, 8)                          # 100 ms
    n = 0
    while n < maxn:
        b = ctypes.create_string_buffer(4096)
        g.ibrd(ud, b, 4095)
        if not b.value:
            break
        n += 1
    g.ibtmo(ud, 11)
    return n


def qfloat(w, cmd, tries=3):
    """读一个浮点量：先清队列再读；读到非数字也重试（防错位）"""
    for _ in range(tries):
        drain(w)
        v = w.qy(cmd)
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def robust_open(w):
    """先走 worker 的 open_gpib；失败则用最简路径兜底（ibdev + *IDN?）。

    2026-09-23 现场：被中断的采集会把 SR430 留在异常态，worker.open_gpib()
    里 ibclr 之后那步读不到 *IDN? 而返回 False；但纯 ibdev + *IDN? 是通的。
    兜底时先发 PAUS/CLRS/*CLS 把设备拉回已知状态，再把句柄交给 worker。
    """
    if w.open_gpib():
        return True
    import ctypes as C
    try:
        g = C.WinDLL(r'C:\Windows\SysWOW64\gpib-32.dll')
    except OSError:
        return False
    for fn in ('ThreadIbsta', 'ThreadIberr', 'ThreadIbcntl'):
        getattr(g, fn).restype = C.c_int
    g.ibdev.argtypes = [C.c_int] * 6
    g.ibdev.restype = C.c_int
    g.ibwrt.argtypes = [C.c_int, C.c_char_p, C.c_long]
    g.ibwrt.restype = C.c_int
    g.ibrd.argtypes = [C.c_int, C.c_char_p, C.c_long]
    g.ibrd.restype = C.c_int
    g.ibtmo.argtypes = [C.c_int, C.c_int]
    g.ibtmo.restype = C.c_int
    ud = g.ibdev(0, 8, 0, 11, 1, 0)
    if ud & 0x8000:
        return False
    g.ibtmo(ud, 12)
    for _ in range(10):                     # 先清掉残留响应
        _b = C.create_string_buffer(4096)
        g.ibrd(ud, _b, 4095)
        if not _b.value:
            break
    for cmd in (b'PAUS', b'CLRS', b'*CLS'):
        g.ibwrt(ud, cmd, len(cmd))
        time.sleep(0.3)
    b = C.create_string_buffer(512)
    g.ibwrt(ud, b'*IDN?', 5)
    g.ibrd(ud, b, 511)
    idn = b.value.decode('latin1').strip()
    if not idn:
        return False
    w.g, w.ud, w.gpib_ok = g, ud, True
    print('  （兜底路径连上：%s）' % idn)
    return True


# ---------------- 时间与计划 ----------------

def parse_start(s):
    """HH:MM:SS → 今天的 datetime（已过则顺延到明天）"""
    now = datetime.datetime.now()
    hh, mm, ss = [int(x) for x in s.split(':')]
    t = now.replace(hour=hh, minute=mm, second=ss, microsecond=0)
    if t < now:
        t += datetime.timedelta(days=1)
    return t


def parse_plan(s):
    """"基线:60,进1:30,..." → [(label, t0, t1), ...]"""
    phases, t = [], 0.0
    for part in s.split(','):
        part = part.strip()
        if not part:
            continue
        label, _, secs = part.rpartition(':')
        label = label.strip() or ('段%d' % (len(phases) + 1))
        dur = float(secs)
        phases.append((label, t, t + dur))
        t += dur
    return phases, t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start-at', default=None, help='HH:MM:SS（本地时间）；省略=立即开始')
    ap.add_argument('--duration', type=float, default=None, help='记录时长秒（阶梯模式用）')
    ap.add_argument('--step-sec', type=float, default=30.0, help='阶梯模式：每档秒数')
    ap.add_argument('--unit', default='档', help='步进单位名（小格/大格/档）')
    ap.add_argument('--plan', default=None, help='分段计划 "标签:秒数,标签:秒数,..."')
    ap.add_argument('--hv', type=float, default=None, help='开始前把高压设到该值（如 -1000）')
    ap.add_argument('--tag', default='slitcal', help='文件名标签')
    args = ap.parse_args()

    phases = None
    if args.plan:
        phases, total = parse_plan(args.plan)
        args.duration = total
    if args.duration is None:
        args.duration = 400.0

    sw.emit = lambda obj: None              # 静音，输出自己控制
    w = sw.Worker()
    if not robust_open(w):
        print('!! SR430 未连上，中止（试过 worker 路径与兜底路径）')
        sys.exit(1)
    print('SR430 已连接')
    _n = drain(w)
    if _n:
        print('  （清掉 %d 段残留响应，队列已同步）' % _n)

    # ---- 前置检查 ----
    a2 = qfloat(w, 'AUX2?')
    if a2 is None:
        print('  AUX2? 读不到有效值 → 发 PAUS/CLRS 复位后重试')
        w.wr('PAUS'); w.wr('CLRS'); w.wr('*CLS')
        time.sleep(1.0)
        a2 = qfloat(w, 'AUX2?')
    if a2 is None:
        print('!! 仍读不到高压，中止')
        sys.exit(1)
    hv_now = -abs(a2) * sw.HV_SCALE
    print('当前高压: %.0f V   (AUX2=%.6f)' % (hv_now, a2))
    if args.hv is not None:
        w.do_hv(args.hv)
        time.sleep(1.0)
        a2b = qfloat(w, 'AUX2?')
        hv_final = (-abs(a2b) * sw.HV_SCALE) if a2b is not None else args.hv
        print('已设高压: %.0f V (AUX2=%s)' % (hv_final, a2b))
    else:
        hv_final = hv_now
        if abs(hv_now) < 100:
            print('!! 警告：高压接近 0，PMT 无增益，测不到光 —— 请加 --hv -1000')

    drain(w)
    cfg = {}
    for k in ('BWTH', 'BREC', 'RSCN', 'DCLV', 'TRLV'):
        cfg[k] = (w.qy(k + '?') or '').strip()
    print('采集配置: ' + '  '.join('%s=%s' % kv for kv in cfg.items()))

    if phases:
        print('分段计划（共 %.0f 秒）:' % args.duration)
        for label, t0, t1 in phases:
            print('   %-8s %5.0f ~ %5.0f s' % (label, t0, t1))
    else:
        print('阶梯: 每 %.0f 秒 1 %s；记录 %.0f 秒 → 约 %.0f 档'
              % (args.step_sec, args.unit, args.duration,
                 args.duration / args.step_sec))

    # ---- 定到点 ----
    if args.start_at:
        t0 = parse_start(args.start_at)
        print('\n将于 %s 开始（现在 %s）'
              % (t0.strftime('%H:%M:%S'), datetime.datetime.now().strftime('%H:%M:%S')))
        while True:
            left = (t0 - datetime.datetime.now()).total_seconds()
            if left <= 0:
                break
            if left > 30:
                print('  还有 %.0f 分钟…' % (left / 60.0))
                time.sleep(min(left - 25, 60))
            else:
                print('  还有 %d 秒…' % left)
                time.sleep(max(1, min(left, 5)))
    else:
        t0 = datetime.datetime.now()

    # ---- 记录 ----
    os.makedirs(OUTDIR, exist_ok=True)
    path = os.path.join(OUTDIR, '%s_%s.csv' % (args.tag, t0.strftime('%Y%m%d_%H%M')))
    print('\n' + '=' * 62)
    print('  GO  ——  现在开始，请按计划操作')
    print('  记录文件: %s' % os.path.basename(path))
    print('=' * 62 + '\n')

    rows = []
    with io.open(path, 'w', encoding='utf-8') as f:
        f.write('# 手动狭缝标定  开始=%s  时长=%.0fs  BWTH=%s  HV=%.0fV\n'
                % (t0.strftime('%Y-%m-%d %H:%M:%S'), args.duration,
                   cfg.get('BWTH'), hv_final))
        if phases:
            f.write('# plan=' + ' '.join('%s:%.0f' % (l, t1 - t0_) for l, t0_, t1 in phases) + '\n')
        f.write('abs_time,elapsed_s,phase,cps,total\n')
        while True:
            el = (datetime.datetime.now() - t0).total_seconds()
            if el >= args.duration:
                break
            res = w.read_once()
            el = (datetime.datetime.now() - t0).total_seconds()
            if el >= args.duration:          # 越界采样直接丢弃（否则段标签会落空）
                break
            if res is None:
                print('%6.1fs  读数失败' % el)
                continue
            cps, tot = res
            if phases:
                tag = next((l for l, a, b in phases if a <= el < b), '?')
            else:
                tag = str(int(el // args.step_sec))
            rows.append((el, tag, cps, tot))
            f.write('%s,%.1f,%s,%.0f,%d\n'
                    % (datetime.datetime.now().strftime('%H:%M:%S'), el, tag, cps, tot))
            f.flush()
            if len(rows) % 5 == 0:
                print('%6.1fs  %-8s %.0f cps' % (el, tag, cps))
            time.sleep(0.1)

    # ---- 汇总 ----
    print('\n' + '=' * 62)
    print('  汇总（跳过每段开头 %.0f 秒的过渡采样，其余取均值）' % SKIP_HEAD)
    print('=' * 62)
    print('  %-10s %-6s %-9s %-9s %-8s %s'
          % ('段/档', '点数', '均值cps', 'std', '相对%', '范围'))
    groups = {}
    for el, tag, cps, tot in rows:
        if phases:
            ph = next(((a, b) for l, a, b in phases if l == tag), None)
            if ph is None:
                continue                       # 段标签异常，跳过
            if el - ph[0] < SKIP_HEAD:
                continue
        else:
            if (el - float(tag) * args.step_sec) < SKIP_HEAD and tag != '0':
                continue
        groups.setdefault(tag, []).append(cps)

    order = ([l for l, _a, _b in phases] if phases
             else [str(i) for i in range(len(groups))])
    summary = []
    for tag in order:
        v = groups.get(tag)
        if not v:
            continue
        mean = statistics.mean(v)
        std = statistics.pstdev(v) if len(v) > 1 else 0.0
        summary.append((tag, mean, std, len(v)))
        print('  %-10s %-6d %-9.0f %-9.0f %-8.1f %.0f~%.0f'
              % (tag, len(v), mean, std, 100 * std / mean if mean else 0,
                 min(v), max(v)))

    if len(summary) >= 2:
        t1, m1 = summary[0][0], summary[0][1]
        t2, m2 = summary[-1][0], summary[-1][1]
        print('\n  首段 %s = %.0f cps   末段 %s = %.0f cps   变化 %+.1f%%'
              % (t1, m1, t2, m2, 100 * (m2 - m1) / m1 if m1 else 0))
        if phases and len(summary) >= 3:
            mx = max(summary, key=lambda x: x[1])
            mn = min(summary[1:] or summary, key=lambda x: x[1])
            print('  最大段 %s = %.0f cps   最小段(除首段) %s = %.0f cps   峰谷比 %.2f'
                  % (mx[0], mx[1], mn[0], mn[1], mx[1] / mn[1] if mn[1] else 0))
    print('\n  数据文件: %s' % path)
    print('  判读提示：')
    print('   · 各段均值都落在彼此 std 范围内 → 该旋钮对光通量无影响')
    print('   · 随"进"单调变化、且"退回/复测"能回到首段值 → 确实控制光路且可逆')
    print('   · 只单向变、回不来 → 有滞后/空行程（机械间隙）')


if __name__ == '__main__':
    main()
