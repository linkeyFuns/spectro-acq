# -*- coding: utf-8 -*-
"""`SP_NREC_GAP_S` 扫描：nrec>1 时每条记录之间的重武装余量，到底能压到多小。

背景：10 Hz / BWTH9 / nrec=10 实测 3.50 s/点，其中约 1.8 s 是
`NREC_RECORD_GAP_S=0.2` 的固定间隔。代码注释里有旧证据（50 ms 时
60 点里 24 点只采到 2 条），但那是 313 nm 弱线、1 Hz 条件下测的，
10 Hz 下没有重新验证过。

做法：对每个 gap 值 —— 停 daemon → 设环境变量 → 起 daemon → connect
→ 同一点测 nrec=10 与 nrec=1 → 比较 total_counts 比值（应 ≈10）。
比值明显低于 10 或日志出现「第 k/10 条记录没采到」= 该 gap 会丢条。

前置（人工）：
  1. 外部 TTL 已接 TRIGGER、AUX1 回环已拔、源输出 10 Hz
  2. 高压面板 Local（脚本不碰 AUX2）
  3. 汞灯亮、光路对准；**先关掉 GUI**（它会占用 daemon）
  4. 当前 daemon 可以是在跑的，脚本会自己停/起

用法：
  py32\\python.exe tools\\nrec_gap_sweep.py
  py32\\python.exe tools\\nrec_gap_sweep.py --gaps 0.2,0.1,0.05
  py32\\python.exe tools\\nrec_gap_sweep.py --wl 546.1 --nrec 10
"""
import argparse
import datetime
import io
import os
import socket
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, 'tools'))
sys.path.insert(0, os.path.join(BASE, 'py32'))

import sp_paths    # noqa: E402
import sp_proto    # noqa: E402
import trigA_bench as B  # noqa: E402  复用 Conn / 快照 / CSV 解析

PY = os.path.join(BASE, 'py32', 'python.exe')
DAEMON = os.path.join(BASE, 'py32', 'spectro_daemon.py')


def port_open(port, timeout=0.3):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        return s.connect_ex((sp_proto.HOST, port)) == 0
    finally:
        s.close()


def stop_daemon(port, conn=None, timeout=15.0):
    """发 quit 让 daemon 优雅退出，等端口关闭。conn=None 时自己连一个。"""
    own = False
    if conn is None:
        try:
            conn = B.Conn(sp_proto.HOST, port, echo=False)
            own = True
        except Exception:                        # noqa: BLE001
            conn = None
    if conn is not None:
        try:
            conn.run('quit', timeout=10)
        except Exception:                        # noqa: BLE001
            pass
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not port_open(port):
            break
        time.sleep(0.2)
    if own and conn is not None:
        conn.close()
    return not port_open(port)


def start_daemon(port, gap, timeout=40.0):
    env = os.environ.copy()
    env['SP_NREC_GAP_S'] = '%g' % gap
    logp = os.path.join(sp_paths.SNAP_DIR, 'nrec_gap_daemon_%g.log' % gap)
    log = io.open(logp, 'ab')
    try:
        p = subprocess.Popen([PY, '-u', DAEMON], cwd=BASE, env=env,
                             stdout=log, stderr=subprocess.STDOUT)
    finally:
        log.close()                              # 句柄已复制给子进程
    t0 = time.time()
    while time.time() - t0 < timeout:
        if port_open(port):
            return p
        if p.poll() is not None:
            raise RuntimeError('daemon 启动即退出（见 %s）' % logp)
        time.sleep(0.3)
    raise RuntimeError('daemon 在 %.0f s 内没有监听 %d' % (timeout, port))


def read_points_full(path):
    """(wl, cps, total_counts, elapsed)——比值要用 total，不能用 cps。

    cps 已经是「总计数 ÷ (条数 × 窗)」，nrec=10 与 nrec=1 的 cps 本来就该相同；
    要比「是否真累加了 10 条」，必须看 total_counts。
    """
    if not path or not os.path.isfile(path):
        return []
    rows, cols = [], None
    for line in io.open(path, encoding='utf-8', errors='replace'):
        if line.startswith('#'):
            continue
        parts = line.rstrip('\n').split(',')
        if cols is None:
            if parts and parts[0].strip() == 'wavelength_nm':
                cols = [p.strip() for p in parts]
            continue
        if len(parts) != len(cols):
            continue
        d = dict(zip(cols, parts))
        try:
            rows.append((float(d['wavelength_nm']), float(d['cps']),
                         int(d['total_counts']), float(d.get('elapsed_s') or 0)))
        except (KeyError, ValueError):
            continue
    return rows


def ensure_connected(conn):
    st = B.sr430_snapshot(conn)[0]
    if st:
        return st
    # 没连上 → 查 status 再 connect
    evs = conn.run('status', timeout=30)
    xs = [e for e in evs if e.get('t') == 'status']
    s = xs[-1] if xs else {}
    if not s.get('sr430'):
        print('    SR430 未连接 → connect（单色仪冷态可达 65 s）…')
        conn.run('connect', timeout=240)
    return B.sr430_snapshot(conn)[0]


def run_group(conn, nrec, start, stop, step, bwth, timeout=300):
    cmd = ('scan:start=%g,stop=%g,step=%g,nrec=%d,bwth=%d'
           % (start, stop, step, nrec, bwth))
    print('      %s' % cmd)
    evs = conn.run(cmd, timeout=timeout)
    done = B.scan_done(evs)
    if done is None:
        return None, evs
    return done, evs


def dropped(evs):
    """日志里有没有「第 k/N 条记录没采到」。"""
    for e in evs:
        if e.get('t') == 'log' and u'条记录没采到' in (e.get('msg') or ''):
            return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--gaps', default='0.2,0.1,0.05')
    ap.add_argument('--wl', type=float, default=546.1)
    ap.add_argument('--span', type=float, default=0.1)
    ap.add_argument('--step', type=float, default=0.1)
    ap.add_argument('--nrec', type=int, default=10)
    ap.add_argument('--bwth', type=int, default=9)
    ap.add_argument('--hz', type=float, default=10.0)
    ap.add_argument('--port', type=int, default=sp_proto.PORT)
    ap.add_argument('--keep-a', action='store_true',
                    help='结束后不切回 B（默认切回）')
    args = ap.parse_args()

    gaps = [float(x) for x in args.gaps.split(',') if x.strip()]
    stop = args.wl + args.span
    rows = []
    daemon = None

    print('=' * 66)
    print('  NREC gap 扫描：%s s' % gaps)
    print('  条件：%.3f–%.3f nm / 步长 %g / nrec=%d / BWTH=%d / %g Hz'
          % (args.wl, stop, args.step, args.nrec, args.bwth, args.hz))
    print('=' * 66)
    print('  人工前置：外部 TTL 已接 TRIGGER 且输出 %g Hz；AUX1 回环已拔；'
          '高压面板 Local；汞灯亮' % args.hz)
    try:
        input('  确认后按回车开始（Ctrl+C 中止）... ')
    except EOFError:
        pass

    for gap in gaps:
        print('\n' + '-' * 66)
        print('  gap = %g s' % gap)
        print('-' * 66)
        conn = None
        try:
            stop_daemon(args.port, None)
            time.sleep(0.8)                      # 端口/锁释放余量
            try:
                daemon = start_daemon(args.port, gap)
            except Exception:                    # noqa: BLE001
                time.sleep(1.5)                  # WSAEACCES/端口占用：再试一次
                daemon = start_daemon(args.port, gap)
            conn = B.Conn(sp_proto.HOST, args.port, echo=False)
            ensure_connected(conn)

            conn.run('sr430:set:TRLV=1.5,TRSL=0', timeout=60)
            conn.run('mode:trig=A,hv=local,trig_hz=%g' % args.hz, timeout=60)
            conn.run('optics:wl=%g' % args.wl, timeout=90)

            d10, e10 = run_group(conn, args.nrec, args.wl, stop, args.step,
                                 args.bwth)
            d1, e1 = run_group(conn, 1, args.wl, stop, args.step, args.bwth)
            if d10 is None or d1 is None:
                print('  [!] 有一组没跑成，跳过该 gap')
                rows.append((gap, None, None, None, None, '未跑成'))
                continue

            p10 = read_points_full(d10.get('file'))
            p1 = read_points_full(d1.get('file'))
            n10 = d10.get('points') or 0
            n1 = d1.get('points') or 0
            per10 = (d10.get('elapsed_s') or 0) / max(n10, 1)
            per1 = (d1.get('elapsed_s') or 0) / max(n1, 1)

            # 同波长逐点比 total_counts：nrec=10 应 ≈ nrec=1 的 10 倍
            ratios = []
            for w10, _c10, t10, _e10 in p10:
                for w1, _c1, t1, _e1 in p1:
                    if abs(w10 - w1) < 1e-6 and t1 > 0:
                        ratios.append(t10 / float(t1))
                        break
            ratio = (sum(ratios) / len(ratios)) if ratios else None
            lost = dropped(e10) or dropped(e1)
            ok = (ratio is not None and 0.9 * args.nrec <= ratio <= 1.1 * args.nrec
                  and not lost and n10 == n1)
            note = 'OK' if ok else ('丢条' if lost else
                                    ('比值偏低' if ratio and ratio < 0.9 * args.nrec
                                     else '点不全'))
            print('    nrec=%-2d: %.2f s/点  %d 点' % (args.nrec, per10, n10))
            print('    nrec=1 : %.2f s/点  %d 点' % (per1, n1))
            print('    total 比值：%s（应 ≈%d）' % (
                ('%.2f' % ratio) if ratio else '—', args.nrec))
            print('    判定：%s%s' % (note, '（日志有「没采到」）' if lost else ''))
            rows.append((gap, per10, per1, ratio, lost, note))

            # 该轮结束 → 切回 B，避免下轮 connect 时状态不明
            conn.run('sr430:set:TRLV=-0.2,TRSL=1', timeout=60)
            conn.run('mode:trig=B,hv=local', timeout=60)
        except Exception as e:                   # noqa: BLE001
            print('  [!] gap=%g 失败：%r' % (gap, e))
            rows.append((gap, None, None, None, None, '异常'))
        finally:
            if conn is not None:
                try:
                    stop_daemon(args.port, conn)
                except Exception:                # noqa: BLE001
                    pass
                conn.close()
            elif daemon is not None:
                try:
                    stop_daemon(args.port, None)
                except Exception:                # noqa: BLE001
                    pass

    # ---- 恢复：默认 gap 起回 daemon，切 B ----
    print('\n' + '=' * 66)
    print('  恢复：用默认 gap（不设环境变量）重启 daemon')
    print('=' * 66)
    try:
        stop_daemon(args.port, None)
        time.sleep(0.8)
        env = os.environ.copy()
        env.pop('SP_NREC_GAP_S', None)
        log = io.open(os.path.join(sp_paths.SNAP_DIR, 'nrec_gap_daemon_restore.log'), 'ab')
        subprocess.Popen([PY, '-u', DAEMON], cwd=BASE, env=env,
                         stdout=log, stderr=subprocess.STDOUT)
        t0 = time.time()
        while time.time() - t0 < 40 and not port_open(args.port):
            time.sleep(0.3)
        if port_open(args.port):
            c = B.Conn(sp_proto.HOST, args.port, echo=False)
            s = [e for e in c.run('status', timeout=30)
                 if e.get('t') == 'status']
            if not (s and s[-1].get('sr430')):
                c.run('connect', timeout=240)
            if not args.keep_a:
                c.run('sr430:set:TRLV=-0.2,TRSL=1', timeout=60)
                c.run('mode:trig=B,hv=local', timeout=60)
            c.close()
            print('  已恢复 daemon：端口 %d，模式 %s'
                  % (args.port, 'A（--keep-a）' if args.keep_a else 'B'))
        else:
            print('  [!] daemon 未恢复 —— 请双击 START_SPECTRO_DAEMON.bat')
    except Exception as e:                       # noqa: BLE001
        print('  [!] 恢复异常：%r' % (e,))

    # ---- 报告 ----
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    out = os.path.join(sp_paths.SNAP_DIR, 'nrec_gap_sweep_%s.md' % stamp)
    with io.open(out, 'w', encoding='utf-8') as f:
        f.write(u'# NREC gap 扫描 %s\n\n' % stamp)
        f.write(u'条件：%.3f–%.3f nm / 步长 %g / nrec=%d / BWTH=%d / %g Hz\n\n'
                % (args.wl, stop, args.step, args.nrec, args.bwth, args.hz))
        f.write(u'| gap (s) | nrec=%d s/点 | nrec=1 s/点 | total 比值 | 丢条 | 判定 |\n'
                % args.nrec)
        f.write(u'|---|---|---|---|---|---|\n')
        for r in rows:
            f.write(u'| %g | %s | %s | %s | %s | %s |\n'
                    % (r[0],
                       ('%.2f' % r[1]) if r[1] is not None else '—',
                       ('%.2f' % r[2]) if r[2] is not None else '—',
                       ('%.2f' % r[3]) if r[3] is not None else '—',
                       u'是' if r[4] else u'否', r[5]))
        f.write(u'\n判据：比值应在 %d×(%d%%~%d%%) 内，且日志无「第 k/N 条记录没采到」。\n'
                % (args.nrec, 90, 110))
        f.write(u'说明：每个 gap 都重启 daemon（环境变量只在启动时读取），'
                u'所以 s/点里含一次 connect 的时间，不能直接和正式扫描比。\n')
    print('\n  报告：%s' % out)

    print('\n  %-6s %12s %12s %10s  %s'
          % ('gap', 'nrec=%d s/点' % args.nrec, 'nrec=1 s/点', '比值', '判定'))
    for r in rows:
        print('  %-6g %12s %12s %10s  %s'
              % (r[0],
                 ('%.2f' % r[1]) if r[1] is not None else '—',
                 ('%.2f' % r[2]) if r[2] is not None else '—',
                 ('%.2f' % r[3]) if r[3] is not None else '—',
                 r[5]))


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\n已中止。daemon 可能处于停止状态，请双击 START_SPECTRO_DAEMON.bat')
        sys.exit(130)
