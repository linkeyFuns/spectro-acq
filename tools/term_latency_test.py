# -*- coding: utf-8 -*-
"""真机探针：长 nrec 单点内「终止」响应 + 长任务中 auxstat busy/stale。

用法（daemon/GUI 已连接、仪器处于标准状态）：
  py32\\python.exe -u tools\\term_latency_test.py
  py32\\python.exe -u tools\\term_latency_test.py --nrec 100 --wait 3

做什么：
  1. 开一个 2 点扫描（默认 404.6→404.8 nm / nrec=100），等第一个点开始；
  2. 在点中间发 auxstat，量它的响应时间和 busy/stale 标记；
  3. 发 terminate，量从发出到 scan_done 的时间；
  4. 检查落盘文件名是否带 _terminated、尾行是否写明 terminated。

只发 scan/auxstat/terminate，不改高压/光栅/狭缝；扫描会自行停止并保留数据。
"""
import argparse
import json
import os
import socket
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, 'py32'))
sys.path.insert(0, BASE)
import sp_proto  # noqa: E402  通道 HOST/PORT 单源
import sp_lock  # noqa: E402

HOST = '127.0.0.1'


def connect(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect((HOST, port))
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    try:
        sess = sp_lock.read_session()
    except Exception:                              # noqa: BLE001
        sess = None
    if sess and sess.get('token'):
        s.sendall(('auth:%s\n' % sess['token']).encode('utf-8'))
    s.settimeout(0.2)
    return s


def send(s, cmd):
    s.sendall((cmd + '\n').encode('utf-8'))


def wait_events(s, timeout, until=None):
    """收事件直到 until(ev) 为真或超时；返回 (events, matched)。"""
    end = time.time() + timeout
    buf = b''
    evs = []
    while time.time() < end:
        try:
            chunk = s.recv(4096)
        except socket.timeout:
            continue
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
        while b'\n' in buf:
            line, buf = buf.split(b'\n', 1)
            try:
                ev = json.loads(line.decode('utf-8', 'replace'))
            except ValueError:
                continue
            evs.append((time.time(), ev))
            if until is not None and until(ev):
                return evs, ev
    return evs, None


def main(argv=None):
    ap = argparse.ArgumentParser(description='长 nrec 终止响应 + auxstat 探针')
    ap.add_argument('--port', type=int, default=sp_proto.PORT)
    ap.add_argument('--start', default='404.6')
    ap.add_argument('--stop', default='404.8')
    ap.add_argument('--step', default='0.1')
    ap.add_argument('--nrec', type=int, default=100)
    ap.add_argument('--wait', type=float, default=3.0,
                    help='第一个点 tick 后等多久再发 auxstat/terminate')
    ap.add_argument('--timeout', type=float, default=120.0)
    args = ap.parse_args(argv)

    s_scan = connect(args.port)
    s_aux = connect(args.port)
    s_term = connect(args.port)
    cmd = ('scan:start=%s,stop=%s,step=%s,nrec=%d,bwth=14,grating=0,'
           'gr_switch=0,hv_manual=-1000,bg_sub=scan,save_bins=0,note=term-test'
           % (args.start, args.stop, args.step, args.nrec))
    print('[probe] %s' % cmd)
    send(s_scan, cmd)

    # 等扫描真的开始（第一个 tick 或 log）
    _, first = wait_events(s_scan, 15.0,
                           lambda ev: ev.get('t') in ('tick', 'log')
                           and ('波长扫描开始' in ev.get('msg', '')
                                or ev.get('t') == 'tick'))
    if first is None:
        print('[FAIL] 15 s 内没看到扫描开始（daemon 忙/参数被拒？）')
        return 2
    print('[probe] 扫描已开始，等 %.1f s' % args.wait)
    time.sleep(args.wait)
    _, _ = wait_events(s_scan, 0.1, lambda ev: False)   # 清掉积压，不阻塞

    # auxstat：长任务中应快速答复并标 busy/stale
    t0 = time.time()
    send(s_aux, 'auxstat')
    _, a = wait_events(s_aux, 3.0, lambda ev: ev.get('t') == 'auxstat')
    dt_aux = time.time() - t0
    if a is None:
        print('[FAIL] auxstat 3 s 内没有答复')
    else:
        print('[auxstat] %.3f s  busy=%s stale=%s vals=%s'
              % (dt_aux, a.get('busy'), a.get('stale'),
                 {k: (a.get('vals') or {}).get(k) for k in ('AUX1', 'AUX2')}))

    # terminate：记录发出到 scan_done 的时间
    t1 = time.time()
    send(s_term, 'terminate')
    evs, done = wait_events(s_scan, args.timeout,
                            lambda ev: ev.get('t') == 'scan_done')
    dt_term = (evs[-1][0] - t1) if evs else None
    if done is None:
        print('[FAIL] 发出 terminate 后 %.0f s 内没有 scan_done' % args.timeout)
        return 1
    print('[terminate] 发出后 %.3f s 收到 scan_done' % dt_term)
    print('[scan_done] points=%s terminated=%s state=%s file=%s'
          % (done.get('points'), done.get('terminated'), done.get('state'),
             os.path.basename(done.get('file') or '')))

    f = done.get('file') or ''
    ok_name = ('_terminated' in os.path.basename(f))
    tail = ''
    if f and os.path.exists(f):
        try:
            tail = open(f, encoding='utf-8').read().splitlines()[-1]
        except OSError:
            tail = ''
    print('[file] exists=%s name_has_terminated=%s tail=%s'
          % (bool(f and os.path.exists(f)), ok_name, tail[:80]))

    ok = (dt_term is not None and dt_term <= 2.0 and ok_name
          and done.get('terminated') is True)
    print('[%s] 终止响应 ≤2 s 且文件名/事件一致' % ('PASS' if ok else 'FAIL'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
