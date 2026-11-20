# -*- coding: utf-8 -*-
"""模式 A（外部 TTL）本机一键验证：可用性四条 + 性能矩阵。

前置（**人工**，脚本不代替）：
  1. 外部 TTL 源（函数发生器 / 放电同步）接 SR430 前面板 TRIGGER；
     **AUX1 → TRIGGER 的回环线必须拔掉**。
  2. 高压用面板 Local（本脚本只读/登记，**绝不写 AUX2**）。
  3. 汞灯或稳定连续灯已点亮，光路对准 PMT。
  4. 常驻服务已启动：START_SPECTRO_DAEMON.bat

用法（在仓库根目录）：
  py32\\python.exe tools\\trigA_bench.py
  py32\\python.exe tools\\trigA_bench.py --start 546.0 --stop 546.4 --step 0.1
  py32\\python.exe tools\\trigA_bench.py --hz 10          # 源能到 10 Hz 时
  py32\\python.exe tools\\trigA_bench.py --quick          # 只跑 P1/P2
  py32\\python.exe tools\\trigA_bench.py --with-b         # 加 A/B 量级对照（要换线）
  py32\\python.exe tools\\trigA_bench.py --no-restore     # 结束不切回 B 档

输出：
  · 屏幕：逐条判据 + 性能表
  · 文件：现场验证_SR430快照/trigA_bench_<时间戳>.md
  · 原始数据：daemon 按惯例落在同一目录的 spectrum_*.csv
"""
import argparse
import datetime
import io
import json
import os
import re
import socket
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, 'py32'))

import sp_paths    # noqa: E402  路径唯一来源
import sp_proto    # noqa: E402  通道唯一来源
import sp_std      # noqa: E402  档位表唯一来源

try:
    import sp_lock
except Exception:                                    # noqa: BLE001
    sp_lock = None


# ---------------------------------------------------------------- 通道
class Conn:
    """一行命令 / 一行 JSON 事件。与 sp_client 同协议，但不依赖子进程。"""

    def __init__(self, host, port, echo=True):
        self.echo = echo
        try:
            self.s = socket.create_connection((host, port), timeout=5)
        except OSError as e:
            raise SystemExit('无法连接常驻服务（%s:%d）：%r\n'
                             '先双击 START_SPECTRO_DAEMON.bat' % (host, port, e))
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if sp_lock is not None:
            try:
                sess = sp_lock.read_session()
            except Exception:                        # noqa: BLE001
                sess = None
            if sess and sess.get('token'):
                try:
                    self.s.sendall(('auth:%s\n' % sess['token']).encode('utf-8'))
                except OSError:
                    pass
        self.s.settimeout(0.5)
        self.buf = b''

    def _line(self):
        while True:
            i = self.buf.find(b'\n')
            if i >= 0:
                line = self.buf[:i]
                self.buf = self.buf[i + 1:]
                return line.decode('utf-8', 'replace')
            try:
                chunk = self.s.recv(4096)
            except socket.timeout:
                return ''
            except OSError:
                return None
            if not chunk:
                return None
            self.buf += chunk

    def run(self, cmd, timeout=180):
        """发一条命令，收到对应 cmd_end 为止。返回事件列表。"""
        cmd = cmd.strip()
        if not cmd or '\n' in cmd or '\r' in cmd:
            raise ValueError('命令为空或含换行：%r' % cmd)
        self.s.sendall((cmd + '\n').encode('utf-8'))
        t0 = time.time()
        evs = []
        while time.time() - t0 < timeout:
            line = self._line()
            if line is None:
                raise RuntimeError('连接被对端关闭（命令 %r）' % cmd)
            if line == '':
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            evs.append(ev)
            t = ev.get('t')
            if self.echo:
                if t == 'log':
                    print('      ' + (ev.get('msg') or ''))
                elif t == 'issue':
                    print('  [!] ' + (ev.get('msg') or ''))
                elif t == 'sample':
                    print('      → %.0f cps（%d cnts，bwth=%s）'
                          % (ev.get('cps') or 0, ev.get('total') or 0,
                             ev.get('bwth')))
            if t == 'cmd_end' and (ev.get('cmd') or '').strip() == cmd:
                return evs
        raise TimeoutError('命令 %r 超过 %g s 没结束' % (cmd, timeout))

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def fields(evs):
    return {e.get('name'): e.get('value') for e in evs if e.get('t') == 'field'}


# `sr430:read` 发的是 log（一张给人看的中文表），不是 field 事件。
# ★ 2026-11-20 现场：脚本原来用 fields() 去取，永远为空 ⇒ 误报
#   "SR430 没回应"，而同一时刻 sp_client sr430:read 明明正常。
_SR430_KEYS = (('TRLV', u'触发电平'), ('TRSL', u'触发沿'),
               ('BWTH', u'Bin 宽度档'), ('RSCN', u'每轮记录数'),
               ('AUX1', 'AUX1'), ('AUX2', 'AUX2'))
_NUM = re.compile(r'[-+]?\d+(?:\.\d+)?')


def sr430_snapshot(conn, timeout=60):
    """跑一次 sr430:read，取 {TRLV/TRSL/BWTH/RSCN/AUX1/AUX2}。

    ★ 2026-11-20：`sr430:read` 发的是 **`sr430cfg` 事件**（`vals` 字典），
      不是 field、也不是一堆 log。脚本最初两版都猜错了事件类型，
      表现是"参数全空 → 误报 SR430 没回应"。这里以 sr430cfg 为准，
      只在老 daemon（没有该事件）时退回解析日志表。
    """
    evs = conn.run('sr430:read', timeout=timeout)
    keys = ('TRLV', 'TRSL', 'BWTH', 'RSCN', 'AUX1', 'AUX2')
    for e in evs:
        if e.get('t') == 'sr430cfg':
            vals = e.get('vals') or {}
            return {k: vals[k] for k in keys if vals.get(k) is not None}, evs
    out = {}
    for e in evs:                              # 兜底：老 daemon 的日志表
        if e.get('t') != 'log':
            continue
        line = (e.get('msg') or '').strip()
        for key, pat in _SR430_KEYS:
            if line.startswith(pat):
                m = _NUM.search(line[len(pat):])
                if m:
                    out[key] = m.group(0)
                break
    return out, evs


def samples(evs):
    return [e for e in evs if e.get('t') == 'sample']


def issues(evs):
    return [e for e in evs if e.get('t') == 'issue']


def scan_done(evs):
    xs = [e for e in evs if e.get('t') == 'scan_done']
    return xs[-1] if xs else None


# ---------------------------------------------------------------- CSV
def read_points(path):
    """从主 CSV 读 (wl, cps, elapsed)。表头以 wavelength_nm 开头。"""
    if not path or not os.path.isfile(path):
        return []
    rows = []
    cols = None
    with io.open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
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
                             float(d.get('elapsed_s') or 0)))
            except (KeyError, ValueError):
                continue
    return rows


def stats(vals):
    if not vals:
        return None
    n = len(vals)
    m = sum(vals) / n
    if n < 2:
        return {'n': n, 'mean': m, 'cv': float('nan')}
    var = sum((v - m) ** 2 for v in vals) / (n - 1)
    sd = var ** 0.5
    return {'n': n, 'mean': m, 'cv': (100.0 * sd / m) if m else float('nan')}


# ---------------------------------------------------------------- 交互
def ask(msg):
    print()
    print('  >>> ' + msg)
    try:
        input('      完成后按回车继续（Ctrl+C 中止）... ')
    except EOFError:
        pass


def hr(title=''):
    print()
    print('=' * 68)
    if title:
        print('  ' + title)
        print('=' * 68)


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', type=float, default=546.0)
    ap.add_argument('--stop', type=float, default=546.4)
    ap.add_argument('--step', type=float, default=0.1)
    ap.add_argument('--hz', type=float, default=1.0)
    ap.add_argument('--trig-level', type=float, default=1.5)
    ap.add_argument('--slope', type=int, default=0, choices=(0, 1))
    ap.add_argument('--quick', action='store_true')
    ap.add_argument('--with-b', action='store_true')
    ap.add_argument('--no-restore', action='store_true')
    ap.add_argument('--park', type=float, default=None,
                    help='可用性①前把波长停在这里（默认 = --start）')
    ap.add_argument('--port', type=int, default=sp_proto.PORT)
    args = ap.parse_args()

    if args.step <= 0 or args.stop < args.start:
        raise SystemExit('波长区间不合法')

    wls = []
    w = args.start
    while w <= args.stop + 1e-9:
        wls.append(round(w, 4))
        w += args.step
    if len(wls) < 2:
        raise SystemExit('至少需要 2 个波长点')

    # ---- 按触发频率选矩阵 ----
    #   nrec>1 时要求触发周期 > Tbusy，否则第 2 条起被 SR430 静默丢弃
    #   （rc26 起后端会直接拒绝启动，不是事后告警）。
    #   BWTH14 上限 2.98 Hz ⇒ 1 Hz 用标准组；10 Hz 必须换窄档。
    def _tbusy(bwth):
        return 1024 * sp_std.BIN_WIDTH[bwth] + 1024 * 250e-9 + 150e-6

    _f14 = 1.0 / _tbusy(14)
    if args.hz > _f14:
        _matrix = 'HF'
        groups = [('H1', 11, 5, 5, 0),   # 5 条累加，验证 10 Hz 下不丢
                  ('H2', 11, 1, 5, 0),   # 单条吞吐
                  ('H3', 10, 10, 3, 0),  # 10 条累加
                  ('H4', 9, 10, 3, 1)]   # 时间轴 + λ×t
        print('  触发 %.1f Hz > BWTH14 上限 %.2f Hz → 用高频组 H1–H4'
              '（BWTH 11/11/10/9）' % (args.hz, _f14))
        print('  窄档的采集窗更短：cps 已按窗口归一、可比，但单点计数少、'
              '统计噪声更大')
    else:
        _matrix = 'STD'
        groups = [('P1', 14, 1, 5, 0), ('P2', 14, 5, 3, 0),
                  ('P3', 12, 1, 5, 0), ('P4', 9, 10, 2, 1)]
    if args.quick:
        groups = groups[:2]

    conn = Conn(sp_proto.HOST, args.port)
    report = []          # (组名, 每点s, 点数, 失败, 均值cps, CV, 备注)
    avail = {}           # 可用性结论
    st0 = {}

    try:
        # ---- 0.0 连接：daemon 启动后**不会自动连仪器** ----
        #   ★ 2026-11-20 现场：只启 daemon、不点「连接」，脚本第 0 步就报
        #   "SR430 没回应"，看起来像仪器没接上。这里补上自动 connect。
        def _status():
            evs = conn.run('status', timeout=30)
            xs = [e for e in evs if e.get('t') == 'status']
            return xs[-1] if xs else {}

        s0 = _status()
        if not s0.get('sr430'):
            print('  SR430 未连接 → 自动执行 connect'
                  '（单色仪冷态可达 65 s，请稍等）…')
            conn.run('connect', timeout=240)
            s0 = _status()
        if not s0.get('sr430'):
            raise SystemExit(
                'SR430 仍连不上：%s\n'
                '  查：GPIB-USB-HS 是否插好（设备管理器有 NI GPIB-USB-HS）、'
                '仪器是否上电、GPIB 地址是否为 8' % (s0.get('sr430_err') or '未知原因'))
        if not s0.get('sham'):
            print('  [!] 单色仪未连接（%s）—— 单次读数仍可做，扫描会失败'
                  % (s0.get('sham_err') or '未知'))

        hr('0. 当前状态（只读）')
        st0, _ev0 = sr430_snapshot(conn)
        for k in ('TRLV', 'TRSL', 'BWTH', 'RSCN', 'AUX1', 'AUX2'):
            if k in st0:
                print('    %-5s = %s' % (k, st0[k]))
        try:
            import sp_optics
            conf = sp_optics.load()
            print('    登记：触发=%s 增压=%s 实际高压=%s'
                  % (conf.get('trig_mode'), conf.get('hv_mode'),
                     conf.get('hv_manual') or '未登记'))
            if (conf.get('hv_mode') or '').lower() != 'local':
                print('  [!] 增压方式不是 local —— 本脚本不碰 AUX2，建议先人工确认高压')
        except Exception as e:                       # noqa: BLE001
            print('  [!] 读不到光学条件.json：%r' % (e,))

        if not st0:
            raise SystemExit('SR430 没回应 —— 检查 GPIB 适配器与仪器电源')

        # ---- 可选：B 档对照 ----
        cps_b = None
        if args.with_b:
            ask('插回 AUX1→TRIGGER 回环，断开外部 TTL 源，确认函数发生器输出关闭')
            conn.run('sr430:set:TRLV=-0.2,TRSL=1', timeout=60)
            conn.run('mode:trig=B,hv=local', timeout=60)
            bs = []
            for _ in range(3):
                e = conn.run('once', timeout=40)
                s = samples(e)
                if s:
                    bs.append(s[0]['cps'])
            cps_b = stats(bs)
            if cps_b:
                print('    B 档对照：%.0f cps（n=%d，CV %.1f%%）'
                      % (cps_b['mean'], cps_b['n'], cps_b['cv']))
            ask('拔掉回环、把外部 TTL 源接回 TRIGGER 并打开输出')

        # ---- 切 A 档 ----
        hr('1. 切到模式 A')
        ask('确认：外部 TTL 源已接 TRIGGER、AUX1 回环已拔、源输出已打开')
        conn.run('sr430:set:TRLV=%g,TRSL=%d' % (args.trig_level, args.slope),
                 timeout=60)
        conn.run('mode:trig=A,hv=local,trig_hz=%g' % args.hz, timeout=60)
        st, _ev1 = sr430_snapshot(conn)
        print('    TRLV=%s TRSL=%s（应为 %g / %d）'
              % (st.get('TRLV'), st.get('TRSL'), args.trig_level, args.slope))
        if str(st.get('TRSL')) not in (str(args.slope), str(float(args.slope))):
            print('  [!] TRSL 回读与设定不符 —— 先解决再继续')

        # ---- 可用性① 触发到达 ----
        hr('2. 可用性①：触发是否真的到达（连续 3 次 once）')
        # ★ 2026-11-20 现场：不设波长时 once 落在上一次扫描的残留位置（546.4，
        #   405 cps），会被误读成"信号很弱"。先停到 park（默认起点）。
        _park = args.park if args.park is not None else args.start
        if s0.get('sham'):
            print('    先把波长停到 %.4f nm（避免用上次残留位置判断有没有信号）'
                  % _park)
            conn.run('optics:wl=%g' % _park, timeout=90)
            time.sleep(0.8)
        ok1, cps_a = 0, []
        for i in range(3):
            e = conn.run('once', timeout=40)
            s = samples(e)
            if s:
                ok1 += 1
                cps_a.append(s[0]['cps'])
            else:
                print('  [!] 第 %d 次没采到：%s'
                      % (i + 1, '；'.join((x.get('msg') or '')[:80]
                                          for x in issues(e))))
        avail['1'] = (ok1 == 3)
        print('    结果：%d/3 成功%s'
              % (ok1, ('，cps %s' % ['%.0f' % v for v in cps_a]) if cps_a else ''))
        if cps_a and max(cps_a) < 10:
            print('  [!] 三次都接近 0 计数：查出口摆镜是否在侧出（port=1）、'
                  '高压、光源；这一步不通过，后面的性能数据没有意义')

        # ---- 可用性② 无触发判失败 ----
        hr('3. 可用性②：没有触发时必须判失败（不能出 cps=0）')
        ask('请关闭函数发生器输出（或拔掉 TRIGGER 线）')
        e2 = conn.run('once', timeout=40)
        s2 = samples(e2)
        # ★ 2026-11-20 现场：诊断文案是 **log**（"[触发诊断] … 触发未被接受"），
        #   issue 里只有一句"读数失败"。原来只查 issue，把"仪器行为正确"
        #   判成了未通过。两条流都看。
        msgs2 = [(x.get('msg') or '') for x in e2
                 if x.get('t') in ('issue', 'log')]
        good2 = (not s2) and any(('没等到触发' in m or '触发未被接受' in m)
                                 for m in msgs2)
        avail['2'] = good2
        print('    结果：%s（sample 事件 %d 个）' % ('通过' if good2 else '未通过',
                                                    len(s2)))
        if msgs2:
            print('    诊断：' + '；'.join(m[:120] for m in msgs2[-3:]))
        ask('请重新打开函数发生器输出')

        # ---- 可用性③ AUX1 归零 ----
        hr('4. 可用性③：采完 AUX1 必须回 0 V')
        st3, _ev3 = sr430_snapshot(conn)
        aux1 = st3.get('AUX1')
        try:
            good3 = abs(float(aux1)) < 0.005
        except (TypeError, ValueError):
            good3 = False
        avail['3'] = good3
        print('    AUX1 = %s → %s' % (aux1, '通过' if good3 else '未通过'))

        # ---- 可用性④ A/B 量级 ----
        if cps_b:
            a = stats(cps_a)
            ratio = (a['mean'] / cps_b['mean']) if (a and cps_b['mean']) else 0
            good4 = 0.5 <= ratio <= 2.0
            avail['4'] = good4
            print('    A/B = %.2f（A %.0f cps / B %.0f cps）→ %s'
                  % (ratio, a['mean'], cps_b['mean'],
                     '通过' if good4 else '未通过'))
        else:
            avail['4'] = None
            print('    未测（加 --with-b 并换线可测；也可手工比对）')

        # ---- 性能矩阵 ----
        hr('5. 性能矩阵（1 Hz 源；每点含等触发）')
        for name, bwth, nrec, npt, save_bins in groups:
            use = wls[:npt]
            cmd = ('scan:start=%g,stop=%g,step=%g,nrec=%d,bwth=%d'
                   % (use[0], use[-1], args.step, nrec, bwth))
            if save_bins:
                cmd += ',save_bins=1'
            print('\n  [%s] %s' % (name, cmd))
            t0 = time.time()
            try:
                e = conn.run(cmd, timeout=max(120, int(npt * (nrec / max(args.hz, 0.1)
                                                              + 4) + 60)))
            except TimeoutError as ex:
                print('  [!] %s' % ex)
                report.append((name, None, 0, 0, None, None, '超时'))
                continue
            done = scan_done(e)
            if done is None:
                why = '；'.join((x.get('msg') or '')[:80] for x in issues(e))
                print('  [!] 没有 scan_done：%s' % (why or '未知'))
                report.append((name, None, 0, 0, None, None, why or '未启动'))
                continue
            pts = read_points(done.get('file'))
            n_ok = done.get('points') or 0
            n_bad = (done.get('fail') or 0) + (done.get('skip') or 0)
            el = done.get('elapsed_s') or (time.time() - t0)
            if len(pts) >= 2 and pts[-1][2] > pts[0][2]:
                per = (pts[-1][2] - pts[0][2]) / (len(pts) - 1)
            else:
                per = el / max(n_ok + n_bad, 1)
            cps_vals = [p[1] for p in pts]
            stt = stats(cps_vals)
            note = ''
            if any('trig_rate_over_limit' == x.get('code') for x in issues(e)):
                note = '被 G4 拒绝'
            # ★ 2026-11-20 现场：H1 第一点因源晚开超时一次、重试后成功，
            #   报告只写「5/5 成功 0 失败」会把这段掩盖掉。重试次数进备注。
            _retry = sum(1 for x in e if x.get('t') == 'log'
                         and u'立即重试' in (x.get('msg') or ''))
            if _retry:
                note = (u'重试 %d' % _retry) + ((u'；' + note) if note else '')
            report.append((name, per, n_ok, n_bad,
                           stt['mean'] if stt else None,
                           stt['cv'] if stt else None, note))
            print('    → %d 点成功 / %d 失败，稳态 %.2f s/点，均值 %.0f cps'
                  % (n_ok, n_bad, per, stt['mean'] if stt else 0))

        # ---- 报告 ----
        hr('6. 汇总')
        print('    %-3s %10s %6s %6s %10s %6s  %s'
              % ('组', 's/点', '成功', '失败', 'cps均值', 'CV%', '备注'))
        for r in report:
            print('    %-3s %10s %6d %6d %10s %6s  %s'
                  % (r[0],
                     ('%.2f' % r[1]) if r[1] is not None else '—',
                     r[2], r[3],
                     ('%.0f' % r[4]) if r[4] is not None else '—',
                     ('%.1f' % r[5]) if r[5] is not None else '—',
                     r[6]))

        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        out = os.path.join(sp_paths.SNAP_DIR,
                           'trigA_bench_%s.md' % stamp)
        os.makedirs(sp_paths.SNAP_DIR, exist_ok=True)
        with io.open(out, 'w', encoding='utf-8') as f:
            f.write(u'# 模式 A 本机验证报告 %s\n\n' % stamp)
            f.write(u'## 环境\n\n')
            f.write(u'| 项 | 值 |\n|---|---|\n')
            f.write(u'| 波长区间 | %g–%g nm / 步长 %g |\n'
                    % (args.start, args.stop, args.step))
            f.write(u'| 触发频率（登记） | %g Hz |\n' % args.hz)
            f.write(u'| 性能矩阵 | %s |\n' % _matrix)
            f.write(u'| 触发电平 / 沿 | %g V / %s |\n'
                    % (args.trig_level, u'上升沿' if args.slope == 0 else u'下降沿'))
            for k in ('TRLV', 'TRSL', 'BWTH', 'RSCN', 'AUX1', 'AUX2'):
                f.write(u'| 起始 %s | %s |\n' % (k, st0.get(k, '—')))
            f.write(u'\n## 可用性\n\n| # | 判据 | 结果 |\n|---|---|---|\n')
            na = {None: u'未测', True: u'通过', False: u'未通过'}
            f.write(u'| ① | SCAN? 逐次增长（3 次 once） | %s |\n' % na[avail.get('1')])
            f.write(u'| ② | 无触发判失败、不出 cps=0 | %s |\n' % na[avail.get('2')])
            f.write(u'| ③ | 采完 AUX1 = 0 V | %s |\n' % na[avail.get('3')])
            f.write(u'| ④ | A/B 量级一致 | %s |\n' % na[avail.get('4')])
            f.write(u'\n## 性能\n\n')
            f.write(u'| 组 | BWTH | nrec | 点数 | s/点 | 成功 | 失败 | cps 均值 | 波动% |\n')
            f.write(u'|---|---|---|---|---|---|---|---|---|\n')
            meta = {g[0]: g for g in groups}
            for r in report:
                g = meta.get(r[0], ('', '', '', '', ''))
                f.write(u'| %s | %s | %s | %s | %s | %d | %d | %s | %s |\n'
                        % (r[0], g[1], g[2], g[3],
                           ('%.2f' % r[1]) if r[1] is not None else '—',
                           r[2], r[3],
                           ('%.0f' % r[4]) if r[4] is not None else '—',
                           ('%.1f' % r[5]) if r[5] is not None else '—'))
            f.write(u'\n## 备注\n\n')
            f.write(u'- s/点 = CSV elapsed_s 相邻差（不含首点准备开销）。\n')
            f.write(u'- 「波动%」= 该组各点 cps 的标准差/均值。**跨峰扫描时它主要'
                    u'反映波长差，不是重复性**；要看重复性，请在峰顶同一波长连测。\n')
            f.write(u'- 不同 BWTH 的 cps 已按各自采集窗归一，可直接比较；但窄档的'
                    u'单点计数少，统计噪声更大。\n')
            f.write(u'- 触发频率是**人工登记值**，程序读不到外部源实际频率；'
                    u'高频组要求源真的设在 %g Hz。\n' % args.hz)
            f.write(u'- A 档在 %g Hz 下每点至少要等 1/%g = %.2f s；'
                    u'想提速只能提高触发频率或减小 nrec。\n'
                    % (args.hz, args.hz, 1.0 / max(args.hz, 0.01)))
            f.write(u'- 本报告只证明软件链路与性能，不构成寿命/时间分辨结论。\n')
        print('\n    报告：%s' % out)

    finally:
        if not args.no_restore:
            hr('7. 收工恢复（B 档）')
            try:
                conn.run('sr430:set:TRLV=-0.2,TRSL=1', timeout=60)
                conn.run('mode:trig=B,hv=local', timeout=60)
                print('    已恢复 TRLV=-0.2 / TRSL=1 / 模式 B')
                print('    请手工插回 AUX1→TRIGGER 回环，并断开外部源')
            except Exception as e:                   # noqa: BLE001
                print('  [!] 自动恢复失败：%r' % (e,))
                print('      手工执行：py32\\python.exe py32\\sp_client.py '
                      'sr430:set:TRLV=-0.2,TRSL=1')
        conn.close()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\n已中止。注意：设备可能仍停在模式 A —— 手工恢复：')
        print('  py32\\python.exe py32\\sp_client.py sr430:set:TRLV=-0.2,TRSL=1')
        print('  py32\\python.exe py32\\sp_client.py mode:trig=B,hv=local')
        sys.exit(130)
