# -*- coding: utf-8 -*-
"""波长扫描值守 + 安全收尾（scan_guard）

干什么（无人值守用）：
  1. 连上常驻 daemon（127.0.0.1:47653），**只被动收听**广播事件，
     不打断扫描；轮询当前波长/进度，按均速估算剩余时间；
  2. 等 scan_done —— 且必须"正常结束"（未被中止/终止）；
  3. 校验数据文件：完整到达终止波长（默认 1000 nm）、行数与报告一致、
     结尾未截断、成功点占比达标；
  4. **数据全部落实后**才按固定顺序收光路：
        ① 入口狭缝 → 10 µm（合法下限，经 daemon，带校验+回读）
        ② 停 daemon（它独占单色仪 USB，不停就无法驱动摆镜；
           停止时它自行把 AUX2 归零并释放仪器）
        ③ 出口摆镜 → port 0 直通（"归位"= 掉电自然回落位，
           光不去侧出口 ⇒ PMT 不受照；32 位脚本回读验证）
  5. 任一步异常都记录错误状态；扫描没正常结束 / 数据没校验过 →
     **一个硬件动作都不做**。

关于高压（重要）：本次扫描是 Local 手动增压（面板电位器决定真实高压），
程序只能归零 AUX2（cosmetic），**关不掉真实高压**。真正保护 PMT 的是
"狭缝关到下限 + 摆镜离开侧出口"这两步。明早需人工看面板高压表。

用法：
  py32\\python.exe -u py32\\scan_guard.py                 # 全自动值守+收尾
  py32\\python.exe -u py32\\scan_guard.py --dry-run       # 只值守+校验+出报告，不动硬件
  py32\\python.exe -u py32\\scan_guard.py --keep-daemon   # 只关狭缝，不停 daemon/不动摆镜
  其它：--port / --timeout / --silence / --end-wl / --min-ratio / --file

退出码：0=全部完成  10=数据校验未过(未动硬件)  11=硬件收尾部分失败
        12=值守失败(超时/掉线/未正常结束)  13=连不上 daemon
"""
import argparse
import datetime
import glob
import json
import os
import re
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if BASE not in sys.path:
    sys.path.insert(0, BASE)
import sp_proto  # noqa: E402  通道 HOST/PORT 单源
import sp_paths  # noqa: E402  命名规范/派生件白名单（newest_spectrum 排除用）
import sp_lock   # noqa: E402  会话 token（rc58 默认强制认证）
PY32_PY = os.path.join(HERE, 'python.exe')
FLIPPER_SCRIPT = os.path.join(HERE, 'flipper_home.py')
LOCK_FILE = os.path.join(BASE, '.spectro_lock.json')
LOG_DIR = os.path.join(BASE, '日志')
SNAP_DIR = os.path.join(BASE, '现场验证_SR430快照')
DAEMON_LOG_GLOB = os.path.join(LOG_DIR, 'daemon_*.log')

EXIT_OK = 0
EXIT_DATA_ERR = 10
EXIT_HW_PARTIAL = 11
EXIT_MONITOR_ERR = 12
EXIT_CONN_ERR = 13

KEY_LOG_WORDS = ('扫描', '光栅', '切换', '失败', '停止', '标定', '归位')


# ---------------------------------------------------------------- 日志
class Logger(object):
    def __init__(self, path):
        self.path = path
        self.f = open(path, 'a', encoding='utf-8', buffering=1)
        self.t0 = time.time()

    def __call__(self, msg, tag=''):
        ts = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        el = time.time() - self.t0
        line = '%s [%7.1fs] %s%s' % (ts, el, ('[%s] ' % tag) if tag else '', msg)
        try:
            print(line, flush=True)
        except Exception:
            pass
        try:
            self.f.write(line + '\n')
        except Exception:
            pass

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass


# ---------------------------------------------------------------- daemon 客户端
class Daemon(object):
    """只读为主的 JSON 行协议客户端（发送命令时才写）。"""

    def __init__(self, host, port, log):
        self.host = host
        self.port = port
        self.log = log
        self.sock = None
        self.buf = bytearray()

    def connect(self, retries=5, delay=3.0):
        for i in range(1, retries + 1):
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(5)
                s.connect((self.host, self.port))
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sp_lock.send_auth(s)          # rc58：默认强制认证
                s.settimeout(0.5)
                self.sock = s
                self.buf = bytearray()
                self.log('已连接 daemon %s:%d' % (self.host, self.port), '启动')
                return True
            except OSError as e:
                self.log('连接 daemon 失败（第 %d/%d 次）：%r'
                         % (i, retries, e), '错误')
                if i < retries:
                    time.sleep(delay)
        return False

    def reconnect(self, retries=5, delay=5.0):
        self.close()
        return self.connect(retries, delay)

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None
        self.buf = bytearray()

    def send(self, cmd):
        self.sock.sendall((cmd + '\n').encode('utf-8'))

    def read_event(self, timeout=0.5):
        """返回 dict / None（本轮无数据）/ 'CLOSED'（对端已关闭）。"""
        if self.sock is None:
            return 'CLOSED'
        self.sock.settimeout(timeout)
        while True:
            i = self.buf.find(b'\n')
            if i >= 0:
                line = bytes(self.buf[:i])
                del self.buf[:i + 1]
                try:
                    return json.loads(line.decode('utf-8', 'replace'))
                except ValueError:
                    return {'t': '_raw', 'raw': line.decode('utf-8', 'replace')}
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                return None
            except OSError:
                return 'CLOSED'
            if not chunk:
                return 'CLOSED'
            self.buf.extend(chunk)

    def drain(self, seconds=0.3):
        """把缓冲里残留的事件读掉（发命令前清场，避免旧事件干扰匹配）。"""
        t0 = time.time()
        while time.time() - t0 < seconds:
            ev = self.read_event(0.1)
            if ev == 'CLOSED':
                return False
        return True


def wait_cmd_end(daemon, prefix, timeout, log, tag=''):
    """等某条命令的 cmd_end。返回 (events, ok)。"""
    t0 = time.time()
    evs = []
    while time.time() - t0 < timeout:
        ev = daemon.read_event(0.5)
        if ev == 'CLOSED':
            return evs, False
        if ev is None:
            continue
        evs.append(ev)
        t = ev.get('t')
        if t == 'cmd_end' and str(ev.get('cmd', '')).startswith(prefix):
            return evs, True
        if t == 'issue':
            log('⚠ %s' % ev.get('msg', ''), tag or '事件')
        elif t == 'log' and any(k in ev.get('msg', '') for k in KEY_LOG_WORDS):
            log(ev.get('msg', ''), tag or '事件')
    return evs, False


def wait_event(daemon, tname, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        ev = daemon.read_event(0.5)
        if ev == 'CLOSED' or ev is None:
            continue
        if ev.get('t') == tname:
            return ev
    return None


# ---------------------------------------------------------------- 锁文件
def _pid_alive(pid):
    if not pid:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL('kernel32.dll')
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.WaitForSingleObject.restype = wintypes.DWORD
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x00100000, False, int(pid))
        if not h:
            return False
        try:
            return k.WaitForSingleObject(h, 0) == 258   # WAIT_TIMEOUT=还活着
        finally:
            k.CloseHandle(h)
    except Exception:
        return False


def read_lock():
    try:
        with open(LOCK_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def wait_lock_free(timeout, log):
    """仪器占用锁消失（或持有者已死）才算 daemon 真的放好了仪器。
    判据用锁文件而不是"端口不通+进程不在"——后者会误判。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        info = read_lock()
        if info is None:
            log('仪器锁已释放（耗时 %.1f s）' % (time.time() - t0), '摆镜')
            return True
        pid = int(info.get('pid', 0) or 0)
        if pid and not _pid_alive(pid):
            log('仪器锁持有者 pid=%d 已死亡（失效锁）→ 视为已释放' % pid, '摆镜')
            return True
        time.sleep(2)
    info = read_lock() or {}
    log('等待 %d s 后仪器锁仍未释放（持有者 pid=%s owner=%s）'
        % (timeout, info.get('pid'), info.get('owner')), '错误')
    return False


# ---------------------------------------------------------------- 值守
def monitor(daemon, args, log, st):
    """被动监听直到 scan_done / 命令队列排空。返回 dict。"""
    daemon.send('status')          # 兼作"队列排空标记"：没扫描时它立刻回 cmd_end
    t0 = time.time()
    last_ev = t0
    deadline = st.get('deadline') or (time.time() + args.timeout)
    st['deadline'] = deadline      # 绝对时限：重连不续期（防连接抖动无限续命）
    st.setdefault('last_log_t', t0)
    st.setdefault('last_log_i', 0)
    while True:
        now = time.time()
        if now > deadline:
            return {'scan_done': None, 'idle': False,
                    'error': '超过总时限 %d s（%.1f h）' % (args.timeout,
                                                          args.timeout / 3600.0)}
        ev = daemon.read_event(0.5)
        if ev == 'CLOSED':
            log('daemon 连接中断 → 尝试重连（扫描在 daemon 里继续跑，不受影响）', '警告')
            if daemon.reconnect(args.conn_retries, 5.0):
                daemon.send('status')
                t0 = time.time()
                last_ev = t0
                continue
            return {'scan_done': None, 'idle': False,
                    'error': 'daemon 连接断开且重连失败'}
        if ev is None:
            if now - last_ev > args.silence:
                return {'scan_done': None, 'idle': False,
                        'error': '连续 %d s 没有任何事件（扫描停滞或 daemon 无响应）'
                                 % args.silence}
            continue
        last_ev = now
        t = ev.get('t')

        if t == 'tick' or t == 'progress':
            i = ev.get('i') or ev.get('done') or st.get('i', 0)
            n = ev.get('n') or ev.get('total') or st.get('n', 0)
            nm = ev.get('nm')
            st['i'], st['n'], st['nm'] = i, n, nm
            if now - st['last_log_t'] >= 60 and i:
                di = i - st['last_log_i']
                dt = now - st['last_log_t']
                if st['last_log_i'] and di > 0 and dt > 1:
                    sp = dt / float(di)
                    remain = max(0, n - i) * sp
                    log('进度 %d/%d（%.2f nm）｜均速 %.2f s/点｜'
                        '预计剩余 %.0f 分钟（约 %s 结束）'
                        % (i, n, nm or 0.0, sp, remain / 60.0,
                           (datetime.datetime.now()
                            + datetime.timedelta(seconds=remain)).strftime('%H:%M')),
                        '进度')
                else:
                    # 第一条进度（或重连后第一条）：没有测速基线，只报位置
                    log('进度 %d/%d（%.2f nm）' % (i, n, nm or 0.0), '进度')
                st['last_log_t'] = now
                st['last_log_i'] = i

        elif t == 'issue':
            log('⚠ %s' % ev.get('msg', ''), '事件')

        elif t == 'log':
            msg = ev.get('msg', '')
            if any(k in msg for k in KEY_LOG_WORDS):
                log(msg, '事件')

        elif t == 'scan_done':
            log('═' * 60, '结束')
            log('收到 scan_done：成功 %d 点，失败 %d，跳过 %d，用时 %.1f 分钟'
                % (ev.get('points', 0), ev.get('fail', 0), ev.get('skip', 0),
                   ev.get('elapsed_s', 0) / 60.0), '结束')
            log('结束波长（单色仪回读）= %s nm｜数据文件 = %s'
                % (ev.get('wl_nm'), ev.get('file')), '结束')
            if ev.get('gr_switch'):
                log('注意：本次为双光栅分段扫描（分界 %.1f nm，切换 %d 次）'
                    '——两段效率口径不同，跨分界不可直接当一条连续谱'
                    % (ev.get('gr_switch', 0), ev.get('gr_switches', 0)), '结束')
            log('═' * 60, '结束')
            return {'scan_done': ev, 'idle': False, 'error': None}

        elif t == 'cmd_end':
            if str(ev.get('cmd', '')).startswith('status'):
                log('daemon 命令队列已排空、当前没有扫描在跑'
                    '（扫描在脚本启动前已结束，改按数据文件自校验）', '结束')
                return {'scan_done': None, 'idle': True, 'error': None}


# ---------------------------------------------------------------- 数据校验
def newest_spectrum():
    """目录里最新的**主数据** CSV。

    ★ 2026-10-22：命名规范后 `spectrum_*.csv` 会吞掉 GUI「导出全套」落的
      `spectrum_..._excel.csv`（Excel 副本）—— 按 mtime 取"最新"时很可能
      拿到派生件，把校验对象搞错。派生件后缀白名单唯一来源 =
      sp_paths.DERIVED_SUFFIXES（与 plot_spectrum.py 同一口径）。
    """
    files = [f for f in glob.glob(os.path.join(SNAP_DIR, 'spectrum_*.csv'))
             if not sp_paths.is_derived(f)]
    if not files:
        return None
    return max(files, key=os.path.getmtime)


def verify_export(path, sd, args, log):
    """校验扫描数据文件。返回 (ok, info)。所有问题都列出来，不隐瞒。"""
    info = {'path': path, 'ok': False, 'problems': [], 'notes': [],
            'rows': 0, 'last_wl': None, 'first_wl': None,
            'header': {}, 'trailer': {}, 'bins': None}
    P = info['problems']

    def bad(msg):
        P.append(msg)
        log('✗ %s' % msg, '校验')

    if not path:
        bad('没有指定数据文件（scan_done 未给出，目录里也没有 spectrum_*.csv）')
        return False, info
    if not os.path.isfile(path):
        bad('数据文件不存在：%s' % path)
        return False, info

    size = os.path.getsize(path)
    if size <= 0:
        bad('数据文件为空（0 字节）')
        return False, info
    try:
        with open(path, 'rb') as f:
            raw = f.read()
    except OSError as e:
        bad('数据文件读不了：%r' % (e,))
        return False, info
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        bad('数据文件不是有效 UTF-8 文本（可能损坏）')
        return False, info
    if not text.endswith('\n'):
        bad('文件末尾不是换行符 —— 最后一次写入可能被截断')
    else:
        info['notes'].append('结尾换行正常（未截断）')

    col_header = False
    rows = []
    bad_rows = 0
    for ln in text.split('\n'):
        s = ln.strip()
        if not s:
            continue
        if s.startswith('#'):
            m = re.search(r'start=([\d.]+)\s+stop=([\d.]+)\s+step=([\d.]+)', s)
            if m:
                info['header'] = {'start': float(m.group(1)),
                                  'stop': float(m.group(2)),
                                  'step': float(m.group(3))}
            if 'gr_switch=' in s:
                info['header']['gr_switch'] = True
            m = re.search(r'# ok=(\d+) fail=(\d+) skip=(\d+)\s+total_elapsed_s=([\d.]+)',
                          s)
            if m:
                info['trailer'] = {'ok': int(m.group(1)), 'fail': int(m.group(2)),
                                   'skip': int(m.group(3)),
                                   'elapsed_s': float(m.group(4))}
            m = re.search(r'peak_nm=([\d.]+)', s)
            if m:
                info['peak_nm'] = float(m.group(1))
            continue
        if not col_header:
            if s.startswith('wavelength_nm,'):
                col_header = True
                continue
            bad('列头行缺失（应有一行 wavelength_nm,cps,…）')
            col_header = True      # 不再重复报
            continue
        parts = s.split(',')
        if len(parts) != 9:
            bad_rows += 1
            continue
        try:
            rows.append(float(parts[0]))
        except ValueError:
            bad_rows += 1

    if bad_rows:
        bad('%d 个数据行格式不对（列数≠9 或波长不是数）' % bad_rows)
    info['rows'] = len(rows)
    if len(rows) < 2:
        bad('数据行太少（%d 行）' % len(rows))
        return False, info
    info['first_wl'] = rows[0]
    info['last_wl'] = rows[-1]

    hdr = info['header']
    step = hdr.get('step', 0.1) or 0.1
    tol = max(0.15, 1.5 * step)

    if 'stop' not in hdr:
        bad('文件头里找不到 start/stop/step（不是完整的波长扫描文件？）')
    else:
        info['notes'].append('文件计划：%.4f → %.4f nm，步长 %.4f'
                             % (hdr['start'], hdr['stop'], step))
        if abs(hdr['stop'] - args.end_wl) > tol:
            bad('文件计划的终止波长 %.4f nm ≠ 要求的 %.1f nm'
                % (hdr['stop'], args.end_wl))
        if abs(rows[-1] - args.end_wl) > tol:
            bad('最后一个数据点波长 = %.4f nm，未完整到达终止波长 %.1f nm'
                % (rows[-1], args.end_wl))
        else:
            info['notes'].append('✓ 已完整到达终止波长 %.4f nm' % rows[-1])
        if abs(rows[0] - hdr['start']) > tol:
            info['notes'].append('注：首点 %.4f 与计划起点 %.4f 不一致'
                                 % (rows[0], hdr['start']))

    # 点数账
    expected_total = None
    if 'stop' in hdr and 'start' in hdr and step:
        expected_total = int(round((hdr['stop'] - hdr['start']) / step)) + 1
        if hdr.get('gr_switch'):
            expected_total += 1        # 分界重叠点
        info['expected_total'] = expected_total

    ok_pts = total = None
    src = ''
    if sd:
        ok_pts = sd.get('points')
        total = sd.get('points_total')
        src = 'scan_done'
        if sd.get('aborted'):
            bad('扫描被「中止」（没跑完；如数据看起来齐了也应人工确认后再收光路）')
        if sd.get('terminated'):
            bad('扫描被「终止」（最后一点作废；数据不完整）')
    elif info['trailer']:
        ok_pts = info['trailer']['ok']
        total = expected_total
        src = '文件尾计数'
    else:
        ok_pts = len(rows)
        total = expected_total
        src = '文件行数（无 scan_done/尾计数，证据最弱）'
        info['notes'].append('警告：既没有 scan_done 也没有文件尾计数，'
                             '点数只按文件行数估计')

    if ok_pts is not None:
        info['ok_pts'] = ok_pts
        if len(rows) < ok_pts:
            bad('文件数据行数 %d < 报告成功点数 %d（%s）—— 数据丢了'
                % (len(rows), ok_pts, src))
        elif len(rows) > ok_pts:
            info['notes'].append('文件行数 %d > 本次成功点数 %d（可能是断点续扫的'
                                 '历史数据，已按行数继续核对）' % (len(rows), ok_pts))
    if total and ok_pts is not None:
        ratio = float(ok_pts) / float(total)
        info['ratio'] = ratio
        if ratio < args.min_ratio:
            bad('成功点占比 %.2f%%（%d/%d）低于门槛 %.0f%%'
                % (ratio * 100, ok_pts, total, args.min_ratio * 100))
        else:
            info['notes'].append('✓ 成功点占比 %.2f%%（%d/%d，含分界重叠点）'
                                 % (ratio * 100, ok_pts, total))
    if info['trailer'] and sd:
        tr = info['trailer']
        if (tr['ok'] != sd.get('points') or tr['fail'] != sd.get('fail')
                or tr['skip'] != sd.get('skip')):
            bad('文件尾计数（ok=%d fail=%d skip=%d）与 scan_done'
                '（ok=%s fail=%s skip=%s）不一致'
                % (tr['ok'], tr['fail'], tr['skip'],
                   sd.get('points'), sd.get('fail'), sd.get('skip')))
        else:
            info['notes'].append('✓ 文件尾计数与 scan_done 一致')
    if sd and sd.get('fail'):
        info['notes'].append('本次有 %d 个点读数失败（已跳过，不影响完整性判据）'
                             % sd['fail'])

    # 全 bin 文件（若本次开了 save_bins）
    bins_path = (sd or {}).get('bins_file')
    if bins_path:
        b = {'path': bins_path, 'ok': False}
        try:
            with open(bins_path, 'rb') as f:
                braw = f.read()
            btext = braw.decode('utf-8')
            brows = [l for l in btext.split('\n')
                     if l.strip() and not l.strip().startswith('#')
                     and not l.strip().startswith('wl_nm,')]
            b['rows'] = len(brows)
            b['ok'] = (len(braw) > 0 and btext.endswith('\n')
                       and (ok_pts is None or len(brows) >= ok_pts))
            if not b['ok']:
                bad('全 bin 文件不完整：%s（%d 行）' % (bins_path, len(brows)))
            else:
                info['notes'].append('✓ 全 bin 文件可读（%d 行）' % len(brows))
        except (OSError, UnicodeDecodeError) as e:
            bad('全 bin 文件读不了：%r' % (e,))
        info['bins'] = b

    info['ok'] = not P
    if info['ok']:
        log('数据校验通过：%d 行，终止波长 %.4f nm，文件 %s'
            % (len(rows), rows[-1], os.path.basename(path)), '校验')
    return info['ok'], info


# ---------------------------------------------------------------- 收尾
def run_flipper(args, log):
    cmd = [PY32_PY, '-u', FLIPPER_SCRIPT,
           '--port', str(args.flipper_port),
           '--slit', '%g' % args.slit_um,
           '--retries', '3']
    log('执行 32 位收尾脚本：%s' % ' '.join(cmd), '摆镜')
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=300)
    except Exception as e:
        log('摆镜脚本没跑起来：%r' % (e,), '错误')
        return {'ok': False, 'err': repr(e)}
    err = (p.stderr or b'').decode('utf-8', 'replace').strip()
    for ln in err.splitlines():
        log('  [flipper] %s' % ln, '摆镜')
    out = (p.stdout or b'').decode('utf-8', 'replace').strip()
    r = None
    for ln in reversed(out.splitlines()):
        try:
            r = json.loads(ln)
            break
        except ValueError:
            continue
    if r is None:
        log('摆镜脚本输出无法解析（rc=%d）：%r' % (p.returncode, out[-300:]), '错误')
        return {'ok': False, 'err': 'bad output', 'rc': p.returncode}
    r['rc'] = p.returncode
    if r.get('ok'):
        log('出口摆镜 → port %d（回读 %s）✅｜入口狭缝回读 %s µm'
            % (args.flipper_port, r.get('port_read'), r.get('slit_read_final',
                                                            r.get('slit_read'))),
            '摆镜')
    else:
        log('摆镜脚本报告失败：%s' % (r.get('err') or r), '错误')
    return r


def harvest_daemon_log(log):
    """从 daemon 日志里捞本次停止的收尾证据（AUX2 归零等）。"""
    keys = ('高压已归零', '连接已释放', '会话结束', '服务退出')
    found = []
    try:
        files = sorted(glob.glob(DAEMON_LOG_GLOB))
        if not files:
            return found
        with open(files[-1], 'rb') as f:
            try:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 200000))
            except OSError:
                f.seek(0)
            lines = f.read().decode('utf-8', 'replace').splitlines()
        for ln in lines[-400:]:
            for k in keys:
                if k in ln:
                    found.append(ln.strip())
                    break
    except Exception as e:
        log('读 daemon 日志失败：%r' % (e,), '警告')
    return found[-8:]


def safe_shutdown(daemon, args, log):
    """按 狭缝 → 停 daemon → 摆镜 的顺序收光路。返回结果 dict。"""
    res = {'slit': None, 'daemon_stopped': None, 'flipper': None,
           'pre_state': None, 'all_ok': False, 'daemon_log': []}
    alive = bool(daemon and daemon.sock)

    # ---- ① 入口狭缝（经 daemon：有参数校验 + 回读）----
    if alive:
        try:
            daemon.drain(0.3)
            daemon.send('optics:slit=%g' % args.slit_um)
            evs, ok = wait_cmd_end(daemon, 'optics', 120, log, '狭缝')
            slit_line = ''
            for e in evs:
                if e.get('t') == 'log' and '狭缝 →' in e.get('msg', ''):
                    slit_line = e['msg']
            daemon.drain(0.3)
            daemon.send('mono:state')
            mono = wait_event(daemon, 'mono', 60)
            if mono:
                res['pre_state'] = {k: mono.get(k) for k in
                                    ('grating', 'wl', 'filter', 'flipper', 'slit')}
                log('收尾前单色仪状态：光栅 %s｜%.1f nm｜滤光片 %s｜入缝 %.1f µm｜'
                    '出口摆镜 port %s'
                    % (mono.get('grating'), mono.get('wl') or 0.0,
                       mono.get('filter'), mono.get('slit') or 0.0,
                       mono.get('flipper')), '狭缝')
            m = re.search(r'狭缝 → ([\d.]+)', slit_line or '')
            read_back = float(m.group(1)) if m else (mono or {}).get('slit')
            ok_slit = (read_back is not None
                       and abs(float(read_back) - args.slit_um) <= 0.5)
            res['slit'] = {'set': args.slit_um, 'read': read_back,
                           'ok': bool(ok_slit), 'via': 'daemon',
                           'line': slit_line, 'cmd_ok': ok}
            if ok_slit:
                log('入口狭缝 → %.1f µm（回读 %.1f）✅' % (args.slit_um, read_back),
                    '狭缝')
            else:
                log('入口狭缝回读异常（%s）—— 稍后由 32 位脚本补做' % read_back, '错误')
        except Exception as e:
            log('狭缝步骤异常：%r' % (e,), '错误')
            res['slit'] = {'set': args.slit_um, 'read': None, 'ok': False,
                           'via': 'daemon', 'err': repr(e)}
    else:
        log('无 daemon 连接 → 狭缝关闭改由 32 位收尾脚本执行', '狭缝')

    # ---- ② 停 daemon（唯一能驱动摆镜的途径：它独占单色仪 USB）----
    if alive and not args.keep_daemon:
        try:
            daemon.drain(0.3)
            daemon.send('shutdown')
            log('已向 daemon 发送停止指令（它将归零 AUX2、释放单色仪后退出）', '摆镜')
            t0 = time.time()
            while time.time() - t0 < 60:
                ev = daemon.read_event(0.5)
                if ev == 'CLOSED':
                    break
                if ev is None:
                    continue
                if ev.get('t') == 'log':
                    log('daemon：%s' % ev.get('msg', ''), '事件')
        except Exception as e:
            log('发送停止指令异常：%r' % (e,), '警告')
    elif alive and args.keep_daemon:
        log('--keep-daemon：不停 daemon、不驱动摆镜', '摆镜')

    if args.keep_daemon:
        res['daemon_stopped'] = None
    else:
        res['daemon_stopped'] = wait_lock_free(args.lock_wait, log)
        if res['daemon_stopped']:
            res['daemon_log'] = harvest_daemon_log(log)
            for ln in res['daemon_log']:
                log('daemon 日志：%s' % ln, '事件')

    # ---- ③ 出口摆镜归位（32 位脚本；内部先补确认狭缝，再打摆镜）----
    if args.keep_daemon:
        log('按 --keep-daemon 跳过摆镜动作', '摆镜')
    elif res['daemon_stopped']:
        res['flipper'] = run_flipper(args, log)
    else:
        log('仪器锁未释放 → 不执行摆镜动作（避免与持锁程序冲突）', '错误')

    # ---- 汇总 ----
    slit_ok = bool(res['slit'] and res['slit'].get('ok'))
    if not slit_ok and res['flipper']:
        # 狭缝是 32 位脚本补做的：以它的回读为准
        sr = res['flipper'].get('slit_read_final', res['flipper'].get('slit_read'))
        if sr is not None and abs(float(sr) - args.slit_um) <= 0.5:
            slit_ok = True
            if res['slit'] is None:
                res['slit'] = {'set': args.slit_um, 'read': sr, 'ok': True,
                               'via': 'flipper_home.py'}
    flip_ok = bool(res['flipper'] and res['flipper'].get('ok'))
    res['all_ok'] = bool(slit_ok and flip_ok and res['daemon_stopped'])
    return res


# ---------------------------------------------------------------- 报告
def write_report(path, args, log, mon, ver, res, end_time, exit_code):
    sd = (mon or {}).get('scan_done') or {}
    L = []
    A = L.append
    A('# 波长扫描值守与安全收尾报告')
    A('')
    A('- 生成时间：%s' % datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    A('- 值守日志：`%s`' % os.path.relpath(log.path, BASE))
    verdict = {EXIT_OK: '✅ 数据完整，光路已按序安全关闭',
               EXIT_DATA_ERR: '❌ 数据校验未通过 —— 未执行任何硬件动作',
               EXIT_HW_PARTIAL: '⚠️ 数据完整，但收尾有步骤未成功（见下表）',
               EXIT_MONITOR_ERR: '❌ 值守失败（未等到正常结束）—— 未执行任何硬件动作',
               EXIT_CONN_ERR: '❌ 连不上 daemon —— 未执行任何硬件动作'}.get(
                   exit_code, '状态未知')
    A('- 结论：**%s**' % verdict)
    A('')
    A('## 一、扫描结束情况')
    A('')
    A('| 项 | 值 |')
    A('|---|---|')
    hdr = (ver or {}).get('header', {})
    if hdr:
        A('| 计划波段 | %.4f → %.4f nm，步长 %.4f |'
          % (hdr.get('start', 0), hdr.get('stop', 0), hdr.get('step', 0)))
    if sd:
        A('| 计划点数 / 成功 / 失败 / 跳过 | %s / %s / %s / %s |'
          % (sd.get('points_total'), sd.get('points'), sd.get('fail'),
             sd.get('skip')))
        A('| 扫描结束时间（本机） | %s |' % (end_time or '（未收到 scan_done）'))
        A('| 总用时 | %.1f 分钟 |' % ((sd.get('elapsed_s') or 0) / 60.0))
        A('| 结束时单色仪回读波长 | %s nm |' % sd.get('wl_nm'))
        if sd.get('gr_switch'):
            A('| 光栅 | 双光栅分段（分界 %.1f nm，切换 %d 次）'
              '——跨分界不可直接当一条连续谱 |'
              % (sd.get('gr_switch'), sd.get('gr_switches')))
        if (ver or {}).get('peak_nm'):
            A('| 峰位 | %.4f nm |' % ver['peak_nm'])
    A('')
    A('## 二、数据导出校验')
    A('')
    A('| 检查项 | 结果 |')
    A('|---|---|')
    A('| 文件 | `%s` |' % ((ver or {}).get('path') or '（无）'))
    A('| 数据行数 | %s |' % (ver or {}).get('rows'))
    A('| 最后一个数据点波长 | %s nm（要求 %.1f nm） |'
      % ((ver or {}).get('last_wl'), args.end_wl))
    A('| 成功点占比 | %s |'
      % (('%.2f%%' % (ver['ratio'] * 100)) if (ver or {}).get('ratio') else '—'))
    A('| 结尾换行 | %s |'
      % ('✓ 未截断' if any('结尾换行' in n for n in (ver or {}).get('notes', []))
         else '✗ 见问题清单'))
    for n in (ver or {}).get('notes', []):
        A('| 备注 | %s |' % n)
    for p in (ver or {}).get('problems', []):
        A('| **问题** | **%s** |' % p)
    A('')
    A('## 三、安全收尾动作（顺序：先关狭缝 → 后摆镜归位）')
    A('')
    A('| # | 步骤 | 回读 | 结果 |')
    A('|---|---|---|---|')
    if res:
        sl = res.get('slit') or {}
        A('| 1 | 入口狭缝 → %g µm（%s） | %s µm | %s |'
          % (args.slit_um, sl.get('via', '—'), sl.get('read'),
             '✅' if sl.get('ok') else '❌'))
        A('| 2 | 停 daemon（AUX2 归零、释放单色仪 USB） | 仪器锁%s | %s |'
          % ('已释放' if res.get('daemon_stopped') else '未释放',
             '✅' if res.get('daemon_stopped') else '❌'))
        fl = res.get('flipper') or {}
        A('| 3 | 出口摆镜 → port %d（直通=归位，光不去 PMT） | port %s | %s |'
          % (args.flipper_port, fl.get('port_read'),
             '✅' if fl.get('ok') else ('—' if not fl else '❌')))
    else:
        A('| — | 未执行（前置条件不满足） | — | — |')
    A('')
    A('## 四、最终状态与注意事项')
    A('')
    A('- **入口狭缝**：%s'
      % ('%.1f µm（合法下限，已关闭）'
         % ((res.get('slit') or {}).get('read') or args.slit_um)
         if res and (res.get('slit') or {}).get('ok') else '未确认关闭'))
    A('- **出口摆镜**：%s'
      % ('port 0 直通（归位）—— 侧出口无光，**PMT 不会受到直射光照射**；'
         '下次测量前需用「一键标准配置」打回位置 1（→PMT）'
         if res and (res.get('flipper') or {}).get('ok') else '未确认归位'))
    A('- **高压**：本次为 Local 手动增压（登记 −1005 V）。程序只能归零 AUX2'
      '（面板电位器决定的真实高压**不受程序控制**）——daemon 停止时 AUX2 已归零，'
      '**明早请人工确认面板高压表读数**。')
    A('- **daemon**：%s'
      % ('已按安全收尾流程停止（驱动摆镜需要独占单色仪 USB，这是唯一途径）。'
         '下次双击 RUN_SPECTRO_GUI.bat 会自动拉起，也可单独跑 '
         'START_SPECTRO_DAEMON.bat。'
         if res and res.get('daemon_stopped') else '未停止'))
    if res and res.get('daemon_log'):
        A('- daemon 收尾证据：')
        for ln in res['daemon_log']:
            A('  - `%s`' % ln)
    A('')
    A('## 五、明早待办')
    A('')
    A('1. 看面板高压表，确认高压状态（Local 模式程序管不到）。')
    A('2. 下次测量前：跑「一键标准配置」（狭缝 10 µm + 摆镜位 1）。')
    A('3. 数据文件：`%s`（双光栅分段数据，跨 575 nm 分界不可当一条连续谱用）。'
      % ((ver or {}).get('path') or ''))
    A('')
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(L))
        log('报告已写出：%s' % path, '完成')
    except OSError as e:
        log('报告写失败：%r' % (e,), '错误')


# ---------------------------------------------------------------- main
def parse_args():
    ap = argparse.ArgumentParser(description='波长扫描值守 + 安全收尾')
    ap.add_argument('--port', type=int, default=sp_proto.PORT)
    ap.add_argument('--timeout', type=float, default=16200,
                    help='值守总时限 s（默认 16200=4.5 h）')
    ap.add_argument('--silence', type=float, default=900,
                    help='连续多少秒无事件算停滞（默认 900）')
    ap.add_argument('--conn-retries', dest='conn_retries', type=int, default=5)
    ap.add_argument('--end-wl', dest='end_wl', type=float, default=1000.0,
                    help='要求的终止波长 nm（默认 1000）')
    ap.add_argument('--min-ratio', dest='min_ratio', type=float, default=0.99,
                    help='成功点占比门槛（默认 0.99）')
    ap.add_argument('--slit-um', dest='slit_um', type=float, default=10.0,
                    help='收尾时入口狭缝宽度 µm（默认 10=合法下限）')
    ap.add_argument('--flipper-port', dest='flipper_port', type=int, default=0,
                    help='收尾时出口摆镜端口（默认 0=直通/归位，保护 PMT）')
    ap.add_argument('--lock-wait', dest='lock_wait', type=float, default=120,
                    help='等仪器锁释放的最长秒数')
    ap.add_argument('--file', default='',
                    help='直接指定数据文件（默认用 scan_done 或目录里最新的）')
    ap.add_argument('--dry-run', dest='dry_run', action='store_true',
                    help='只值守+校验+出报告，不做任何硬件动作')
    ap.add_argument('--keep-daemon', dest='keep_daemon', action='store_true',
                    help='只关狭缝；不停 daemon、不驱动摆镜')
    return ap.parse_args()


def main():
    args = parse_args()
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    if not os.path.isdir(LOG_DIR):
        os.makedirs(LOG_DIR, exist_ok=True)
    log = Logger(os.path.join(LOG_DIR, 'scan_guard_%s.log' % stamp))
    report_path = os.path.join(BASE, '扫描收尾报告_%s.md' % stamp)
    exit_code = EXIT_OK

    log('═' * 60, '启动')
    log('scan_guard 启动：等 scan_done → 校验数据（终止波长 %.1f nm）→ '
        '按序收光路（狭缝 %g µm → 摆镜 port %d）' % (args.end_wl, args.slit_um,
                                                    args.flipper_port), '启动')
    log('参数：timeout=%.0f s｜silence=%.0f s｜min_ratio=%.2f｜dry_run=%s｜'
        'keep_daemon=%s' % (args.timeout, args.silence, args.min_ratio,
                            args.dry_run, args.keep_daemon), '启动')

    daemon = Daemon('127.0.0.1', args.port, log)
    connected = daemon.connect(args.conn_retries, 3.0)
    if not connected:
        log('连不上 daemon → 不做硬件动作；仍尝试按数据文件自校验出报告', '错误')

    sd = None
    mon_err = None
    path = args.file or None
    st = {}

    if connected:
        while True:
            mon = monitor(daemon, args, log, st)
            if mon['error']:
                mon_err = mon['error']
                break
            if mon['scan_done']:
                sd = mon['scan_done']
                path = sd.get('file') or path
                break
            # 队列排空、没有扫描在跑
            cand = args.file or newest_spectrum()
            if cand and (time.time() - os.path.getmtime(cand)) < 5.0:
                log('最新数据文件 %s 还在写入 → 可能扫描刚起步，继续监听'
                    % os.path.basename(cand), '监听')
                continue
            path = cand
            log('无扫描在跑；数据文件自校验对象：%s'
                % (path or '（未找到 spectrum_*.csv）'), '结束')
            break
    else:
        path = args.file or newest_spectrum()

    # ---- 校验 ----
    ver = None
    if mon_err:
        log('值守失败：%s' % mon_err, '错误')
        log('按约定：扫描未正常结束 → 不执行任何硬件动作', '错误')
        exit_code = EXIT_MONITOR_ERR
    else:
        if sd:
            time.sleep(2)          # 等文件句柄彻底关稳
            before = os.path.getsize(path) if path and os.path.isfile(path) else -1
            time.sleep(1.5)
            after = os.path.getsize(path) if path and os.path.isfile(path) else -1
            if before != after:
                log('警告：校验期间文件大小还在变（%d → %d）' % (before, after),
                    '警告')
        ok, ver = verify_export(path, sd, args, log)
        if not ok:
            log('数据校验未通过 → 按约定不执行任何硬件动作', '错误')
            exit_code = EXIT_DATA_ERR
        elif args.dry_run:
            log('--dry-run：数据已确认完整，但按要求不动硬件', '完成')
            exit_code = EXIT_OK
        else:
            # ---- 安全收尾 ----
            end_time = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            log('数据已落实 → 开始安全收尾（先狭缝、后摆镜）', '收尾')
            res = safe_shutdown(daemon, args, log)
            if res['all_ok']:
                log('✅ 全部完成：数据完整 + 入口狭缝已关 + 出口摆镜已归位'
                    '（PMT 不受照）', '完成')
            else:
                log('⚠️ 收尾未完全成功（狭缝 ok=%s，daemon stopped=%s，'
                    '摆镜 ok=%s）—— 详见报告'
                    % (bool((res.get('slit') or {}).get('ok')),
                       res.get('daemon_stopped'),
                       bool((res.get('flipper') or {}).get('ok'))), '错误')
                exit_code = EXIT_HW_PARTIAL
            daemon.close()
            write_report(report_path, args, log, {'scan_done': sd}, ver, res,
                         end_time if sd else None, exit_code)
            log.close()
            return exit_code

    # 错误/干跑路径：也出报告
    write_report(report_path, args, log, {'scan_done': sd}, ver, None,
                 None, exit_code)
    try:
        daemon.close()
    except Exception:
        pass
    log('scan_guard 结束，退出码 %d' % exit_code, '完成')
    log.close()
    return exit_code


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('(被中断)')
        sys.exit(130)
