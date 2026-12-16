# -*- coding: utf-8 -*-
"""常驻服务命令行客户端

用法：
    py32\\python.exe -u py32\\sp_client.py status
    py32\\python.exe -u py32\\sp_client.py connect
    py32\\python.exe -u py32\\sp_client.py hv:-1000
    py32\\python.exe -u py32\\sp_client.py check
    py32\\python.exe -u py32\\sp_client.py once
    py32\\python.exe -u py32\\sp_client.py mon:start     （Ctrl+C 退出）
    py32\\python.exe -u py32\\sp_client.py watch 30      （只看事件 30 秒）

  参数：--port 可换端口；--timeout 秒
        默认 120（短命令够用）。**长任务必须显式加大**，例如：
          scan （200→800 / 2nm，BWTH=14）≈ 12 分钟  → --timeout 3600
          scan （200→800 / 1nm / 3条）  ≈ 32 分钟  → --timeout 7200
        （★ 2026-09-26 提速后的每点成本：机械 0.35 + settle 0.9 + 固定等待 0.70
          + 采集窗口 0.336（BWTH=14，按 50000 cps 工作点预算）+ BINB? 读数 0.10
          ⇒ 约 2.4 s/点。提速前为 6.7 s/点、301 点约 33 分钟。）
        长命令的"静默阈值"已放宽到 60 秒，收尾以服务端 cmd_end 事件为准，
        所以不会在扫描中途被误判结束；timeout 仍是最后一道保险。
"""
import argparse
import json
import os
import socket
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_proto  # noqa: E402  通道 HOST/PORT 单源
import sp_lock  # noqa: E402  同目录：会话凭据（P3）

HOST = sp_proto.HOST
PORT = sp_proto.PORT

# ★ 2026-11-04：长命令的静默阈值表。
#   下面是**实测会超过 3 秒不吐事件**的命令：换栅 56~62 s、连单色仪最长 65 s、
#   sr430:read 要查十几个寄存器。以前只列了 scan/tscan/wlcal 等几条，漏掉的
#   （optics / connect / sr430 / mono:state / check）会让客户端在 3 秒后
#   以为"命令结束"主动断开 —— 后端其实还在跑，用户看不到结果就又发一遍，
#   同一条扫描于是被排队执行两三遍（现场 404 细扫跑了三遍、tscan 跑了两遍）。
LONG_CMDS = ('scan', 'tscan', 'wlcal', 'base', 'darkbase', 'darkscan',
             'hgcheck', 'accept', 'mon', 'monitor', 'setup', 'discscan',
             'optics', 'connect', 'check', 'sr430', 'mode', 'hv', 'instr',
             'aux2')
SILENCE_LONG_S = 180.0      # 换栅 + 慢 SDK 的余量（2026-09-23 rc69 定）
SILENCE_SHORT_S = 8.0       # 普通命令：够查十几个寄存器，又不至于真断线还挂着


def is_long_cmd(cmd):
    """这条命令是否按"长任务"给静默余量（含 `cmd arg` 的空格写法）。"""
    for c in LONG_CMDS:
        if cmd == c or cmd.startswith(c + ':') or cmd.startswith(c + ' '):
            return True
    return False

# 参数表来自共享模块（工作区根目录），用于把 sr430cfg 事件打印成可读表格
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    from sp_optics import SR430_PARAMS      # noqa: E402
except ImportError:
    SR430_PARAMS = []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', nargs='+')
    ap.add_argument('--port', type=int, default=PORT)
    ap.add_argument('--timeout', type=float, default=120)
    args = ap.parse_args()

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(5)
        s.connect((HOST, args.port))
        s.settimeout(None)
    except OSError as e:
        print('无法连接常驻服务（%s:%d）：%r' % (HOST, args.port, e))
        print('先启动：py32\\python.exe -u py32\\spectro_daemon.py')
        sys.exit(2)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    # ★ 2026-10-24（P3）：daemon 写了会话凭据就先发 auth（默认不强制）。
    try:
        _sess = sp_lock.read_session()
    except Exception:                              # noqa: BLE001
        _sess = None
    if _sess and _sess.get('token'):
        try:
            s.sendall(('auth:%s\n' % _sess['token']).encode('utf-8'))
        except OSError:
            pass
    s.settimeout(0.5)          # 带超时的读：这样"静默 3 秒即结束"才真的会生效
                              # （用 makefile + 永久阻塞的读，会在读完响应后一直挂住）

    _buf = bytearray()
    # ★ 2026-10-24（P1）：单行缓冲上限。服务端若被替换成一个"只发数据不发换行"
    #   的对端，旧实现会把内存吃光。1 MB 远超正常事件（最长的是 1024 bin 数值，
    #   实际按行分开，单行 < 10 KB）。
    _MAX_BUF = 1 << 20

    def read_line():
        """返回一行（不含换行）；'' 表示这 0.5 秒没有数据；None 表示连接已关闭。"""
        while True:
            i = _buf.find(b'\n')
            if i >= 0:
                line = bytes(_buf[:i])
                del _buf[:i + 1]
                return line.decode('utf-8', 'replace')

    # ★ 长任务保险（2026-09-23）：扫描每点约 2.6 秒，而进度事件每 10 点才发一次
    #   （约 26 秒）。客户端原来"静默 3 秒即认为命令结束"，会把扫描误判为完成
    #   并主动断开 —— 断开又会连锁触发服务的"无客户端"逻辑。
    #   服务端现在逐点发 {'t':'tick'} 心跳，这里收到就刷新 last，
    #   让"静默 3 秒"这条只对**真正静默**（命令跑完）的情况生效。
            try:
                chunk = s.recv(4096)
            except socket.timeout:
                return ''
            except OSError:
                return None
            if not chunk:
                return None
            _buf.extend(chunk)
            if len(_buf) > _MAX_BUF:
                print('✗ 服务端输出超过 1 MB 仍没有换行 → 协议异常，断开')
                return None

    cmd = ' '.join(args.cmd)
    # ★ 2026-10-24（P0）：协议一行一条命令 —— 带换行会被拆成两条，
    #   第二条绕过调用方本来的意图（可直接是 terminate / shutdown）。
    if '\n' in cmd or '\r' in cmd:
        print('命令含换行，已拒绝发送（协议是单行命令）')
        sys.exit(2)
    silent = False
    # ★ 2026-12-14（第二轮审查 4.5）：本次请求的身份。
    #   命令字符串相同不代表同一次请求（GUI 与 CLI 可能同时发 scan），带上 ID
    #   后 cmd_end 归属不再靠"命令名撞对了"。
    _req_id = uuid.uuid4().hex[:8]
    _use_req = False
    _use_state = False
    if cmd.startswith('watch'):
        parts = cmd.split()
        args.timeout = float(parts[1]) if len(parts) > 1 else 30
        silent = True
    else:
        # 先读 READY（daemon 连上必发一条）看能力位：旧 daemon 不剥离 `req:` 前缀，
        # 加了会让命令变成未知命令 —— 只有服务端声明支持时才用。
        try:
            s.settimeout(2.0)
            _hello = read_line()
        except OSError:
            _hello = ''
        if _hello:
            try:
                _hv = json.loads(_hello)
                if _hv.get('t') == 'ready':
                    _use_req = bool((_hv.get('caps') or {}).get('req_id'))
                    # ★ 2026-12-15（B 阶段）：task_state 能力位
                    _use_state = bool((_hv.get('caps') or {}).get('task_state'))
            except ValueError:
                pass
        s.settimeout(0.5)
        _wire = ('req:%s:%s' % (_req_id, cmd)) if _use_req else cmd
        s.sendall((_wire + '\n').encode('utf-8'))

    # ★ 长任务的静默阈值（2026-09-23 修）：扫描每点实测 6.7 秒，比原来的 3 秒长，
    #   所以按命令类型放宽，避免客户端在扫描中途误判"命令结束"而脱钩。
    #   真正的收尾依据是服务端的 cmd_end（以及 scan_done 等 *_done 事件）。
    #   ★ rc69 真机：换光栅是 SDK **阻塞调用 56~62 秒**，60 秒阈值会把正常换栅
    #     误判成掉线（实测跨 575 nm 扫描时客户端在换栅中途断开，daemon 仍在跑）。
    #     放宽到 180 秒，覆盖换栅 + 慢 SDK；--timeout 仍是最终上限。
    # ★ 2026-11-04：长命令表搬到模块级（LONG_CMDS），并补上漏掉的
    #   optics/connect/sr430/check 等 —— 见文件头注释。短命令阈值也从 3 s
    #   提到 8 s：3 s 连 mono:state / sr430:read 都等不完。
    silence_limit = SILENCE_LONG_S if is_long_cmd(cmd) else SILENCE_SHORT_S

    t0 = time.time()
    idle = 0.0
    last = t0
    got_end = False        # 是否收到权威的"命令结束"（cmd_end / scan_done / done）
    # _req_id / _use_req 已在发送前定义（见上）
    # ★ 2026-12-10（审查 P1-21）：退出码契约 —— 0 成功 / 1 执行失败 /
    #   2 连接或参数错误 / 3 超时未确认 / 4 被拒绝。自动化脚本靠它判断成败。
    rc = 0
    try:
        while time.time() - t0 < args.timeout:
            line = read_line()
            if line is None:
                break
            if line == '':
                # 没有新事件：静默超过阈值就认为命令已完成（长任务阈值 60 s）
                if not silent and time.time() - last > silence_limit:
                    break
                continue
            now = time.time()
            last = now
            try:
                ev = json.loads(line)
            except ValueError:
                print(line.rstrip())
                continue
            t = ev.get('t')
            if t == 'log':
                print('%6.1fs  %s' % (now - t0, ev.get('msg', '')))
            elif t == 'issue':
                print('%6.1fs  ⚠ %s' % (now - t0, ev.get('msg', '')))
            elif t == 'field':
                print('%6.1fs  %s %-14s %s'
                      % (now - t0, '  ' if ev.get('ok', True) else '! ',
                         ev.get('name', ''), ev.get('value', '')))
            elif t == 'status':
                # ★ rc69：刚重启 / 未连接时 hv 可能是 None（未知），
                #   以前直接 %.0f 会 TypeError 崩在打印上。未知就写"未知"。
                _hv = ev.get('hv')
                _hv_s = ('%.0f V' % _hv) if isinstance(_hv, (int, float)) else u'未知'
                print('%6.1fs  SR430=%s 单色仪=%s 高压=%s'
                      % (now - t0, ev.get('sr430'), ev.get('sham'), _hv_s))
            elif t == 'sample':
                extra = ''
                if 'total' in ev:
                    extra = '   %d cnts' % ev['total']
                if 'peak_bin' in ev:
                    extra += '   单bin峰 %d' % ev['peak_bin']
                print('%6.1fs  计数率 %.0f cps%s' % (now - t0, ev.get('cps', 0), extra))
            elif t == 'progress':
                print('%6.1fs  %s %d/%d %s' % (now - t0, ev.get('what'),
                                               ev.get('done', 0), ev.get('total', 0),
                                               ev.get('text', '')))
            elif t == 'baseline':
                print('%6.1fs  基线 %.0f ± %.0f cps (CV %.1f%%) → %s'
                      % (now - t0, ev['mean'], ev['std'], ev['cv'], ev['file']))
            elif t == 'baseline_scan':
                # ★ 2026-11-03：「终止」与「连续空读数停止」两种情况后端**没写文件**，
                #   事件里 mean/wl_* 是 None —— 直接送进 %.1f 会抛 TypeError
                #   （终止那条早就有这个坑）。先分支，再格式化。
                if ev.get('terminated') or ev.get('empty_stop'):
                    print('%6.1fs  暗本底扫描%s：%d 点作废，未写基线文件'
                          % (now - t0,
                             '被「终止」' if ev.get('terminated')
                             else '因连续空读数停止',
                             ev.get('n', 0)))
                    continue
                print('%6.1fs  暗本底扫描基线：%d 点 %.1f→%.1f nm，均值 %.1f cps'
                      '（中位 %.1f，min/max %.1f/%.1f）→ %s%s'
                      % (now - t0, ev.get('n', 0), ev.get('wl_min', 0),
                         ev.get('wl_max', 0), ev.get('mean', 0),
                         ev.get('median', 0), ev.get('min', 0),
                         ev.get('max', 0), ev.get('file', ''),
                         ('；归档 %s' % ev['arch']) if ev.get('arch') else ''))
            elif t == 'wlcal':
                print('%6.1fs  标定 峰位 %.4f nm  Δ=%+.4f nm → %s'
                      % (now - t0, ev['peak_nm'], ev['delta'], ev['file']))
            elif t == 'tick':
                # 长任务心跳：只在日志里以紧凑形式显示，避免刷屏
                print('%6.1fs  · %s' % (now - t0, ev.get('msg', '...')))
            elif t == 'scan_done':
                print('%6.1fs  扫描完成：%d 点（失败 %d，跳过 %d），用时 %.1f 分钟'
                      % (now - t0, ev.get('points', 0), ev.get('fail', 0),
                         ev.get('skip', 0), ev.get('elapsed_s', 0) / 60.0))
                if ev.get('peak_nm'):
                    print('            峰位 %.2f nm @ %.0f cps（扣本底 %.0f）'
                          % (ev['peak_nm'], ev.get('peak_cps', 0), ev.get('bg', 0)))
                print('            数据 → %s' % ev.get('file', ''))
                got_end = True
                break
            elif t == 'sr430cfg':
                v = ev.get('vals') or {}
                print('%6.1fs  SR430 配置:' % (now - t0))
                for k, cn, _ty, lo, hi, _no in SR430_PARAMS:
                    print('            %-18s %-12s (%g~%g)'
                          % (cn, (v.get(k) or '-').strip(), lo, hi))
                print('            %-18s %s   ← 只读·触发同步(trigger in)'
                      % ('AUX1', (v.get('AUX1') or '-').strip()))
                print('            %-18s %s → 高压 %.0f V（上限 %.2f V）'
                      % ('AUX2', (v.get('AUX2') or '-').strip(),
                         (u'未知' if ev.get('hv') is None else ev.get('hv')),
                         ev.get('aux2_max', 0)))
            elif t == 'auxstat':
                v = ev.get('vals') or {}
                # ★ 2026-12-10（审查 P1-22）：未知 ≠ 0。读不到就写"未知"，
                #   否则脚本会把"没读到"当成"高压为 0"。
                _hv = ev.get('hv')
                _hv_s = ('%.0f V' % _hv) if isinstance(_hv, (int, float)) else u'未知'
                _lag = '   [快照可能滞后]' if ev.get('busy') else ''
                print('%6.1fs  AUX 只读诊断: 触发 %s | 增压 %s | 高压 %s (%s)%s'
                      % (now - t0, ev.get('trig_mode', '?'),
                         ev.get('hv_mode', '?'), _hv_s, ev.get('hv_src', '?'),
                         _lag))
                print('            AUX1 %-11s  AUX2 %-11s  MCSS %-4s  SCAN %-4s  LOCL %s'
                      % ((v.get('AUX1') or '-').strip(),
                         (v.get('AUX2') or '-').strip(),
                         (v.get('MCSS') or '-').strip(),
                         (v.get('SCAN') or '-').strip(),
                         (v.get('LOCL') or '-').strip()))
            elif t == 'summary':
                print('%6.1fs  自检 %s' % (now - t0,
                                          '全绿 ✅' if ev.get('ok') else
                                          '%d 项告警' % ev.get('n', 0)))
            elif t == 'done':
                print('%6.1fs  完成' % (now - t0))
                got_end = True
                break
            elif t == 'task_state':
                # ★ 2026-12-15（B 阶段）：任务状态迁移（accepted/running/paused/终态）。
                #   只显示属于本请求的；旧服务端不发此事件。
                if not _use_state:
                    continue
                _rq = ev.get('req_id')
                if _rq is not None:
                    if _rq != _req_id:
                        continue          # 别人的任务状态
                elif ev.get('cmd') and cmd and not (
                        ev.get('cmd') == cmd or cmd.startswith(ev.get('cmd'))
                        or ev.get('cmd').startswith(cmd.split('=')[0])):
                    continue
                _st = ev.get('state')
                if _st in ('accepted', 'running', 'paused', 'completed',
                           'failed', 'aborted', 'terminated'):
                    print('%6.1fs  · 任务状态 %s（task %s）'
                          % (now - t0, _st, ev.get('task_id')))
                elif _st == 'rejected':
                    # 队满 / 重复合并：请求未被受理，与 cmd_rejected 同一退出码
                    _why = ev.get('reason') or 'rejected'
                    print('%6.1fs  ✗ 任务未受理：%s' % (now - t0, _why))
                    rc = 4
                    got_end = True
                    break
            elif t == 'cmd_rejected':
                # ★ 2026-12-10（审查 P1-18）：队列满被拒，必须有明确生命周期事件。
                _rq = ev.get('req_id')
                if _rq is not None:
                    if _rq != _req_id:
                        continue                 # 别人的拒绝事件
                else:
                    _c_rj = (ev.get('cmd') or '')
                    if _c_rj and cmd and not (_c_rj == cmd or cmd.startswith(_c_rj)
                                              or _c_rj.startswith(cmd.split('=')[0])):
                        continue
                print('%6.1fs  ✗ 命令被拒绝：%s' % (now - t0, ev.get('msg', '')))
                rc = 4
                got_end = True
                break
            elif t == 'cmd_end':
                # ★ 2026-12-10（审查 P0-09）：必须核对 cmd —— 事件是**广播**给所有
                #   客户端的，别条命令的结束不能当成本条完成。daemon 会带 ok 字段，
                #   ok=False 时退出码要反映失败（P1-21）。
                _rq = ev.get('req_id')
                if _rq is not None:
                    if _rq != _req_id:
                        continue                 # 别人的结束事件
                else:
                    _c_end = (ev.get('cmd') or '')
                    if _c_end and cmd and not (_c_end == cmd
                                               or cmd.startswith(_c_end)
                                               or _c_end.startswith(cmd.split('=')[0])):
                        continue
                # ★ 2026-12-14（审查 4.4）：`ok` 只表示"没抛异常"。业务是否成功看
                #   result.succeeded，数据能不能用看 result.data_valid。
                _res = ev.get('result') or {}
                _succ = _res.get('succeeded')
                _why = ((_res.get('summary') or {}).get('why') or '')
                if _succ is False:
                    rc = 1
                    print('%6.1fs  ✗ 执行完毕但业务未成功%s'
                          % (now - t0, ('：' + _why) if _why else ''))
                elif _succ is None:
                    rc = 3
                    print('%6.1fs  ⚠ 未判定%s' % (now - t0, ('：' + _why) if _why else ''))
                elif not ev.get('ok', True):
                    rc = 1
                _dv = _res.get('data_valid')
                if _dv is False:
                    print('%6.1fs  ⚠ 数据不可用（data_valid=false）—— 任务跑完，'
                          '但产出不能作为结论依据' % (now - t0))
                elif _dv == 'unknown':
                    print('%6.1fs  ⚠ 数据有效性未判定' % (now - t0))
                got_end = True
                break
            # 静默超过阈值且已收到过输出 → 认为命令结束（阈值见上方 silence_limit）
            if not silent and time.time() - last > silence_limit:
                break
    except KeyboardInterrupt:
        print('\n(中断)')
    finally:
        # ★ 2026-11-04：没等到 cmd_end 就断开时，明说"命令可能还在跑"。
        #   以前这里静默退出，用户以为命令没执行 ⇒ 再发一遍 ⇒ 后端把同一条
        #   任务又排进队列跑一遍（现场 404 细扫跑了三遍）。
        if not silent and not got_end:
            rc = 3 if rc == 0 else rc   # ★ P1-21：未确认不得当成功
            print('  先 `sp_client.py status` 看是否还在跑；要停用 `terminate`；')
            print('  不要直接重发（同一条长任务会被合并/排队）。')
        try:
            s.sendall(b'quit\n')
        except Exception:
            pass
        try:
            s.close()
        except Exception:
            pass
    return rc


if __name__ == '__main__':
    sys.exit(main())
