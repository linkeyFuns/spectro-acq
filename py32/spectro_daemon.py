# -*- coding: utf-8 -*-
"""光谱仪常驻服务（32 位 Python 运行）

作用：**长期持有单色仪 + SR430 的连接**，让任何程序打开即用，不必重新初始化。

为什么需要：单色仪是 USB 设备，空闲数分钟会睡下去，唤醒不可靠（实测要 20~60 秒，
甚至挂起几分钟）。只要有一个常驻进程握着连接并周期性地轻触它，设备就一直是"热的"。

用法：
    py32\\python.exe -u py32\\spectro_daemon.py            # 前台运行（调试）
    py32\\python.exe -u py32\\spectro_daemon.py --detach   # 后台运行

客户端（界面/脚本）连 127.0.0.1:47653，协议与原来完全一致：发一行命令，收 JSON 行事件。
    connect / check / setup / once / hv:<V> / mon:start / mon:stop
    darkbase[:n] / wlcal:center,span,step / optics:... / status / ping / shutdown

安全默认：**最后一个客户端断开后 8 秒自动把高压归零**（防呆，避免高压一直挂着）。
"""
import argparse
import datetime
import hmac
import json
import os
import queue
import secrets
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, 'py32'))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE)                       # 根目录：sp_log（统一日志）

import sp_lock          # noqa: E402
import sp_log           # noqa: E402  统一日志落盘（<根>/日志/），见该文件头注释
import sp_paths         # noqa: E402  rc60：发布包清单核对
import sp_proto         # noqa: E402  本机通道的 HOST/PORT/PROTO 唯一来源
import sp_worker as sw  # noqa: E402

HOST = sp_proto.HOST
PORT = sp_proto.PORT
KEEPALIVE_S = 20          # 心跳间隔：20 秒（2026-10-22 从 60 降下来 —— 配合
                          # 连续 2 次失败即判掉线，发现时间 60~180s → 20~40s；
                          # 实测代价 = 每 20 s 一次毫秒级查询，采集期间整轮让路）
IDLE_HV_OFF_S = 8         # 无客户端后多久把高压归零
AUTO_ZERO_RETRY_S = 5.0   # AUX2 读失败后的重试间隔（避免每轮 watchdog 刷屏）

# ★ 2026-10-24（P1）：本机命令通道的硬上界。
#   `for line in makefile` 不限单行长度 ⇒ 一个客户端发一行 1 GB 的"命令"就能
#   把 daemon 内存撑爆（仪器服务一死，高压就没人看管了）。
# ★ 2026-12-14（第二轮审查 4.5）：可选请求 ID 前缀。
#   协议仍是单行文本；客户端若需要**精确归属**自己的完成事件，把命令写成
#   `req:<id>:<原命令>`。服务端剥离前缀后按原命令执行，并在 cmd_end /
#   cmd_rejected 里原样带回 req_id。旧客户端不带前缀，行为完全不变。
REQ_PREFIX = 'req:'


def split_req(cmd):
    """`req:<id>:<cmd>` → (req_id|None, cmd)。不是这个形式就原样返回。"""
    if not cmd.startswith(REQ_PREFIX):
        return None, cmd
    rest = cmd[len(REQ_PREFIX):]
    rid, sep, real = rest.partition(':')
    if not sep or not rid or not real:
        return None, cmd          # 形式不对就当普通命令，不猜
    return rid, real


MAX_CMD_LEN = 4096        # 现有最长命令（含参数）不到 500 字符
MAX_PENDING = 200         # 待执行命令上限（防单客户端刷屏把队列撑爆）
# ★ 2026-11-04：正在执行的命令**多久没有任何事件**就报警。
#   正常扫描每点都有 tick（2~3 s），换栅是 56~62 s 且只在开始/结束各一条事件，
#   所以门槛取 120 s —— 高于换栅、远低于"永久卡死"。
STUCK_SILENT_S = 120.0
# ★ rc46（P0-01）：命令的互斥/轮询/合并策略只在 sp_worker 的 @command 登记处
#   声明一次（command_policy）—— 本文件不再另抄命令名表。旧表把 `mon:start` /
#   `mon:stop` / `instr:on` / `instr:off` 按首段切分比较，永远匹配不上。
# ★ 2026-12-16（第三轮审查 P0-03）：这些纯查询命令本来就不发 summary。
#   除此之外"执行完但没给业务结论"一律记**未判定**，不再默认成功。
READONLY_NO_SUMMARY = ('status', 'ping', 'help', 'mono:state', 'wl:state',
                       'auxstat')
MAX_CONN = 16             # rc58：并发连接上限（每连接一个线程）
# ★ 2026-12-16（第三轮审查 P1-09）：emit 跑在采集线程里，绝不直接 sendall。
#   每个客户端一个**有界**发送队列 + 独立发送线程：慢客户端只堵自己的发送线程，
#   队列满了就摘掉它；采集线程只做一次 put_nowait，不会因为对端不读而卡住。
MAX_CLIENT_QUEUE = 64
# ★ 2026-12-16（第三轮审查 P1-27）：发布清单不一致时，只放行"读状态/控制/退出"
#   与无人值守安全动作；可能写仪器或采数据的命令一律拒绝，不让旧包碰硬件。
SAFE_WITH_DIST_MISMATCH = (
    'status', 'ping', 'help', 'auxstat', 'mono:state', 'wl:state',
    'sr430:read', 'version', 'shutdown', 'daemon:stop', 'stop',
    'abort', 'cancel', 'terminate', 'pause', 'resume', 'quit', 'exit',
    'task:state', 'task:snapshot',
)
AUTO_HV_CMD = 'safety:auto_hv0'   # 无人值守归零：执行时必须重新判前置条件

# ★ rc45（P0-04）/ rc46（P0-01）：命令按语义分类调度 —— 不再让所有硬件命令
#   无差别排队：
#   · exclusive（@command 登记）：忙时**直接拒绝**（不排到几小时后才执行）；
#   · poll（@command 登记 + daemon 内置 ping）：同一条已在队列就合并；在队列里
#     待太久（> POLL_TTL_S）取出时直接丢弃（结果只会是过期快照）；
#   · dedupe（@command 登记）：重复排队合并；
#   · 控制命令走 apply_control 就地生效、不进队列；
#   · 安全动作（AUTO_HV_CMD）插队首，执行时由 _safe_auto_zero 复核。
POLL_TTL_S = 10.0


def _cmd_policy(cmd):
    """命令调度策略 → dict（唯一来源 = sp_worker.COMMANDS 的 @command 元数据）。"""
    return sw.command_policy(cmd)


def _is_exclusive_cmd(cmd):
    """该命令是否独占仪器/改硬件状态（忙时必须拒绝，不许排队延后执行）。"""
    if not cmd or cmd == AUTO_HV_CMD:
        return False
    return bool(_cmd_policy(cmd).get('exclusive'))


def _is_poll_cmd(cmd):
    """轮询类只读查询（合并 + 过期丢弃）。ping 是 daemon 内置命令，单独认。"""
    if cmd == 'ping':
        return True
    return bool(_cmd_policy(cmd).get('poll'))


def _is_dedupe_cmd(cmd):
    return bool(_cmd_policy(cmd).get('dedupe'))


def _worker_monitor_busy(w):
    """监测是否占用仪器 —— 只认 Worker 的生命周期判据（含停止未确认）。"""
    try:
        if hasattr(w, '_monitor_busy'):
            return bool(w._monitor_busy())
    except Exception:                            # noqa: BLE001
        pass
    return bool(getattr(w, 'mon', {}).get('on', False))

# ★ 2026-12-16（第三轮审查 P0-01）：关闭生命周期有明确状态与单一资源所有者。
#   关闭一旦开始，队列里的旧命令不得再取得仪器执行权；任务卡在 SDK 时
#   不让关闭线程同时操作同一台仪器（宁可退出码 3 让人来核查）。
CLOSE_STATES = ('running', 'shutting_down', 'draining', 'releasing',
                'stopped', 'shutdown_unconfirmed')
EXIT_QUIT_WAIT_S = 10.0   # w.quit() 自己的上界；15 s 只约束前面的任务等待
EXIT_TASK_WAIT_S = 15.0   # 关闭时等活动命令/长任务到安全点的上界


def _quit_bounded(worker, timeout=EXIT_QUIT_WAIT_S):
    """在独立线程里执行 worker.quit()，主线程有界等待。

    返回 ``(结构化结果 | None, err | None)``；超时返回 ``(None, 'timeout')``。
    ★ 为什么单独起线程：quit 内部会触碰厂商 SDK，卡住时不能陪它无限等；
      主线程把上界管住，超时后尽快 os._exit 收掉整个进程。
    """
    box = {}

    def _run():
        try:
            box['res'] = worker.quit()
        except Exception as e:                   # noqa: BLE001
            box['err'] = e

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return None, 'timeout'
    return box.get('res'), box.get('err')


def _drain_and_quit(hub, w, drain_timeout=EXIT_TASK_WAIT_S):
    """排空活动命令后再 quit；任何未退出命令都让收尾按未确认处理。

    ★ rc43（P0-01）：判据从只看 `w.task_running` 扩成 **统一执行生命周期**：
      - runner 正在执行任何命令（包括 do_connect / do_optics 等非 long_task）；
      - client_thread 正在执行的 inline 命令（auxstat）。
    只有这些全部退出，才允许调用 Worker.quit()；超时则跳过 quit，
    避免关闭线程与卡在 SDK 里的命令并发操作同一台仪器。
    """
    _exit_ok = True
    _active0 = hub.active_commands()
    _task0 = bool(getattr(w, 'task_running', False))
    if _task0:
        w.abort_seq += 1
        w.terminate_seq += 1
    if _task0 or _active0:
        hub.emit({'t': 'issue', 'code': 'exit_with_task',
                  'msg': '服务退出时仍有命令/任务在跑 → 已请求中止/终止并等待安全点；'
                         '当前点可能未落盘，请核对数据文件（active=%s）'
                         % (', '.join(_active0) if _active0 else 'task_running')})
        hub.set_close_state('draining')
        _deadline = time.time() + float(drain_timeout)
        while (getattr(w, 'task_running', False) or hub.active_commands()) \
                and time.time() < _deadline:
            time.sleep(0.05)
        _left_cmds = hub.active_commands()
        _task_still_running = bool(getattr(w, 'task_running', False))
        if _task_still_running or _left_cmds:
            _exit_ok = False
            hub.emit({'t': 'issue', 'code': 'exit_task_timeout',
                      'msg': '服务退出：%.0f s 内仍有活动命令未收尾（task_running=%s，active=%s）'
                             '→ 不再调用 quit，避免与执行线程同时操作仪器；'
                             '本次收尾按未确认处理'
                             % (drain_timeout, _task_still_running,
                                ', '.join(_left_cmds) or 'none')})
            hub.emit({'t': 'issue', 'code': 'exit_cleanup_skipped',
                      'msg': '服务退出：跳过硬件归零（仍有命令/任务在运行）—— '
                             '请人工确认面板高压与设备状态'})
            return _exit_ok
    # ★ P0-02：Worker.quit() 返回结构化结果，daemon 按字段判定。
    hub.set_close_state('releasing')
    _shutdown, _quit_err = _quit_bounded(w)
    if _quit_err is not None:
        _exit_ok = False
        if _quit_err == 'timeout':
            hub.emit({'t': 'issue', 'code': 'exit_quit_timeout',
                      'msg': '服务退出：quit %.0f s 内未返回（SDK 卡住）'
                             '→ 按收尾未确认处理' % EXIT_QUIT_WAIT_S})
        else:
            hub.emit({'t': 'issue', 'code': 'exit_quit_failed',
                      'msg': '服务退出：释放仪器/归零时异常 %r —— 请人工确认面板高压'
                             % (_quit_err,)})
    if isinstance(_shutdown, dict):
        if not _shutdown.get('ok'):
            _exit_ok = False
            hub.emit({'t': 'issue', 'code': 'exit_cleanup_unconfirmed',
                      'msg': '服务退出：收尾未确认（%s）—— 请人工核对面板高压与设备占用'
                             % (', '.join(_shutdown.get('issues') or ['结果未确认']),),
                      'shutdown_result': _shutdown})
        else:
            hub.emit({'t': 'log',
                      'msg': '关闭结果已确认：AUX2=%s，PMT=%s，GPIB释放=%s，单色仪释放=%s'
                             % ('归零' if _shutdown.get('aux2_zero_confirmed') else '未操作',
                                _shutdown.get('pmt_hv_state'),
                                _shutdown.get('gpib_released'),
                                _shutdown.get('shamrock_released'))})
    elif _quit_err is None:
        _exit_ok = False
        hub.emit({'t': 'issue', 'code': 'exit_result_missing',
                  'msg': '服务退出：Worker 未给出结构化关闭结果，按收尾未确认处理'})
    return _exit_ok


def _read_app_version():
    """读 VERSION 第一行（只读，失败返回空串）。启动时算一次。"""
    try:
        with open(os.path.join(BASE, 'VERSION'), encoding='utf-8') as f:
            return f.readline().strip()
    except OSError:
        return ''


APP_VERSION = _read_app_version()
READY_EV = {'t': 'ready', 'proto': sp_proto.PROTO, 'app': APP_VERSION,
            # ★ 2026-12-14（审查 4.5）：能力声明。客户端据此决定要不要用
            #   `req:<id>:` 前缀 —— 旧 daemon 不会剥离前缀，加了反而执行失败。
            # ★ 2026-12-15（B 阶段）：新增 task_state 能力位（任务状态迁移事件）。
            'caps': {'req_id': 1, 'cmd_result': 1, 'task_state': 1,
                     'task_snapshot': 1}}


def _write_session(token, port, require):
    """写会话凭据（token/pid/port）→ True/False。token 本身不写日志。"""
    d = {'token': token, 'pid': os.getpid(), 'port': int(port),
         'require_token': bool(require),
         'started': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
    tmp = ''
    try:
        _d = os.path.dirname(sp_lock.SESSION)
        os.makedirs(_d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='.session.', suffix='.tmp', dir=_d)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, sp_lock.SESSION)
        return True
    except OSError:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


def _remove_session(token):
    """退出时只删**自己的**会话文件（不误删新 daemon 的）。"""
    try:
        d = sp_lock.read_session()
        if d and d.get('token') == token:
            os.remove(sp_lock.SESSION)
    except OSError:
        pass


class Hub:
    """事件广播 + 命令执行"""

    def __init__(self, w, token='', require_token=False):
        self.w = w
        self.token = token or ''
        self.require_token = bool(require_token) and bool(self.token)
        self.clients = []              # [sock, ...]
        self.lock = threading.Lock()
        # P1-09：发送队列与发送线程（按 socket 索引；reader 仍用原 socket 阻塞读）
        self.send_queues = {}          # {sock: queue.Queue}
        self.send_started = {}         # {sock: bool}
        # ★ rc43（复审 P0-01）：队列、关闭状态与执行中命令共用一把可重入锁。
        #   runner 的"检查关闭 + 取命令 + 标记 active"必须在同一临界区，否则
        #   检查通过后关闭线程插进来，旧命令仍会取得仪器执行权。
        self.q_lock = threading.RLock()
        self._exec_cond = threading.Condition(self.q_lock)
        self.cmd_q = threading.Semaphore(0)
        self.pending = []
        # ★ rc45（P0-04）：队列项的入队时刻（按 task_id）—— 轮询命令过期丢弃用
        self.pending_ts = {}
        self.last_client_gone = None
        self.client_count = 0
        self.conn_count = 0            # 含未认证连接（rc58 并发上限）
        self.shutdown_event = threading.Event()   # 收到 shutdown 命令时置位
        # ★ P0-01：关闭状态是**唯一权威**，push / runner 都先看它再碰仪器。
        self.close_state = 'running'
        self.close_lock = self.q_lock
        # ★ rc43（P0-01）：统一执行生命周期 —— runner 正在执行的命令 +
        #   不走队列的 inline 命令（auxstat）。关闭必须等它们全部退出。
        self.active_runner_cmd = None
        self.inline_active = {}          # {token: cmd}
        # ★ rc43（P0-03）：summary 归属按线程隔离，inline auxstat 的 summary
        #   不会被错记到正在跑的扫描任务上。
        self._task_tls = threading.local()
        # ★ 2026-11-04：长任务是否**真的活着**的判据。
        #   现场踩过（18:41）：`optics:grating=2` 进了 SDK 后一直不返回，
        #   队列里后面所有命令都排着，客户端 3 秒静默就断开 ⇒ 表现为
        #   "once / mono:state 全都没反应，只有连接时的 status 正常"，
        #   没有任何一条日志说明卡在哪条命令上。现在记录：
        #     cur_cmd/cur_t0 —— 正在执行哪条、何时开始
        #     last_event     —— 最近一次 emit 的时刻（扫描每点都有心跳）
        #   判决：正在执行且**超过 STUCK_SILENT_S 无任何事件** ⇒ 报一次 issue。
        self.cur_cmd = None
        self.cur_t0 = 0.0
        self.last_event = 0.0
        self.stuck_warned = False
        # ★ 2026-12-15（B 阶段）：任务状态机 —— task_id 在**受理**时分配（push），
        #   running/paused/终态都带同一个 task_id；状态集合见 sp_proto.TASK_STATES。
        self._rid = 0
        self.cur_rid = None
        self.cur_req_id = None
        self.cur_task_id = None
        # ★ P1-07：业务结果按任务上下文保存，不再用一个全局 last_summary
        #   让并发任务互相串台。last_summary 仅作旧测试/日志的兼容镜像。
        self.task_summaries = {}
        self.last_summary = None
        self.task_state = None
        # ★ rc46（P1）：活动任务的**实际进度**（只由任务线程的进度事件更新）与
        #   任务线程身份 —— 卡死判据不再看任意日志/通信事件；重连快照也给出进度。
        self.task_progress = None
        self.last_task_progress = 0.0
        self._runner_tid = None
        # ★ P1-27：发布完整性门禁（启动时算一次，只放行安全只读命令）
        self.dist_mismatch = False
        self.auto_zero_pending = False   # P1-10：读不到 AUX2 后保留待确认状态
        # ★ rc43（P1-01）：独立状态机 + 重试时刻；busy/重连/模式未知必须清状态
        self.auto_zero_state = 'idle'
        self.auto_zero_retry_at = 0.0

    def _task_state(self, state, task_id=None, cmd=None, req_id=None, **extra):
        """广播任务状态迁移（唯一出口）。状态集合见 sp_proto.TASK_STATES。

        ★ 2026-12-15（B 阶段，第二轮审查 §七 阶段 B）：把原来分散在
          受理（入队成功）、拒绝（队满/重复合并）、running（开始执行）、
          paused（暂停）、终态（cmd_end）几个地方的状态统一为一条 task_state 事件。
          **不另造并行任务系统**：cmd_end 仍在原处发，只是多带 state 字段；
          旧客户端忽略新事件即可。
        """
        ev = {'t': 'task_state', 'task_id': task_id, 'cmd': cmd,
              'req_id': req_id, 'state': state}
        if extra:
            ev.update(extra)
        # ★ rc45（真机验证发现）/ rc46（P1）：`self.task_state` 只记录**当前活动
        #   任务**（runner 正在执行、task_id == cur_rid）的权威状态 —— 排队请求
        #   的 accepted（如轮询）、拒绝事件、无主事件都不得覆盖它。
        if self.cur_rid is not None and task_id == self.cur_rid:
            self.task_state = ev
        self.emit(ev)

    def _closing(self):
        """是否已进入关闭流程（push / runner 在碰仪器前都必须先问）。"""
        with self.q_lock:
            return self.close_state != 'running'

    def set_close_state(self, state):
        """关闭阶段迁移的唯一出口；广播 `shutdown_state` 供 UI / 测试对账。"""
        if state not in CLOSE_STATES:
            raise ValueError('unknown close state: %s' % state)
        with self.q_lock:
            old = self.close_state
            self.close_state = state
            self._exec_cond.notify_all()
        if old != state:
            self.emit({'t': 'shutdown_state', 'state': state, 'prev': old})

    def request_shutdown(self, why='客户端请求'):
        """请服务优雅退出：先停止收命令 → 排空任务 → 单一所有者释放资源。"""
        with self.q_lock:
            if self.close_state != 'running':
                return
            self.close_state = 'shutting_down'
            self._exec_cond.notify_all()
        self.emit({'t': 'shutdown_state', 'state': 'shutting_down',
                   'prev': 'running', 'why': why})
        self.emit({'t': 'log', 'msg': '收到停止请求（%s）→ 不再接受新命令，'
                                      '正在等任务到安全点…' % why})
        self.shutdown_event.set()

    def active_commands(self):
        """当前正在执行的命令列表（runner + inline）。关闭必须等它们退出。"""
        with self.q_lock:
            out = []
            if self.active_runner_cmd:
                out.append(self.active_runner_cmd)
            out.extend(self.inline_active.values())
            return out

    def wait_commands_idle(self, timeout):
        """等所有活动命令退出；返回超时后仍未退出的命令列表。"""
        deadline = time.time() + max(0.0, float(timeout))
        with self.q_lock:
            while (self.active_runner_cmd or self.inline_active):
                left = deadline - time.time()
                if left <= 0:
                    break
                self._exec_cond.wait(left)
            out = []
            if self.active_runner_cmd:
                out.append(self.active_runner_cmd)
            out.extend(self.inline_active.values())
            return out

    def begin_inline(self, cmd):
        """原子取得 inline 命令执行权（auxstat）；关闭中返回 None。"""
        with self.q_lock:
            if self.close_state != 'running':
                return None
            tok = object()
            self.inline_active[tok] = cmd
            return tok

    def end_inline(self, token):
        with self.q_lock:
            self.inline_active.pop(token, None)
            self._exec_cond.notify_all()

    def reject_closing(self, cmd, req_id=None):
        """关闭中拒绝某条命令的统一事件出口（push 与 inline 共用）。"""
        self.emit({'t': 'issue', 'code': 'cmd_during_shutdown',
                   'severity': 'warn',
                   'msg': '服务正在关闭，命令不受理：%s' % cmd[:60]})
        self.emit({'t': 'cmd_rejected', 'cmd': cmd, 'req_id': req_id,
                   'reason': 'shutting_down',
                   'msg': '服务正在关闭，该命令未受理'})
        self._task_state('rejected', cmd=cmd, req_id=req_id,
                         reason='shutting_down')

    # ---- 事件广播 ----
    def _queue_for_locked(self, c, to_start):
        """拿到 c 的发送队列；首次见到的 socket 惰性建队列（测试可直接 append）。"""
        q = self.send_queues.get(c)
        if q is None:
            q = queue.Queue(maxsize=MAX_CLIENT_QUEUE)
            self.send_queues[c] = q
            self.send_started[c] = False
        if not self.send_started.get(c):
            self.send_started[c] = True
            to_start.append((c, q))
        return q

    def _sender_loop(self, c, q):
        """每个客户端一个发送线程：慢客户端只堵这里，堵不到采集线程。"""
        while True:
            try:
                line = q.get()
            except Exception:
                return
            if line is None:
                return
            try:
                # ★ 不在 emit 线程里 sendall：这里即使卡住，也只是这一个慢客户端。
                #   暂时不可写时**重试同一条**，不丢事件（旧版 select(0) 后直接
                #   continue 会把终态 cmd_end 丢掉，客户端永远等不到）。
                #   ⚠ 不再调用 _peer_gone()：select 判可读后、recv(MSG_PEEK) 前
                #   数据可能被 client_thread 抢先读走 ⇒ peek 阻塞，发送线程假死。
                #   对端关闭时 sendall 自己会抛异常，足够判定。
                while True:
                    _r, _w, _x = select.select([], [c], [], 0.05)
                    if _w:
                        c.sendall(line)
                        break
            except Exception:
                break
        with self.lock:
            if c in self.clients:
                self.clients.remove(c)
            self.send_queues.pop(c, None)
            self.send_started.pop(c, None)
        try:
            c.close()
        except Exception:
            pass

    def _stop_sender(self, c):
        q = None
        with self.lock:
            if c in self.clients:
                self.clients.remove(c)
            q = self.send_queues.pop(c, None)
            self.send_started.pop(c, None)
        if q is not None:
            try:
                q.put_nowait(None)
            except queue.Full:
                pass

    def emit(self, obj):
        """向所有客户端广播一个事件（采集线程只入队，绝不 sendall）。

        ★ 2026-12-16（第三轮审查 P1-09）：旧实现 select 判可写后**阻塞 sendall**
          仍在采集线程里 —— select 可写只保证能写一部分，慢客户端仍能把扫描拖死。
          现在每个 socket 一个有界队列 + 独立发送线程：队满即摘除该客户端，
          不影响采集，也不改一行 socket 协议。

        ★ 仍不能用 conn.settimeout()：这根 socket 同时被 client_thread 阻塞读。
        """
        if isinstance(obj, dict):
            # 任务自己的业务结论按 task_id 归档（P1-07）；★ rc43 改按线程身份，
            #   inline auxstat 的 summary 不会覆盖正在执行的扫描任务摘要。
            if obj.get('t') == 'summary':
                _tid = getattr(self._task_tls, 'task_id', None)
                if _tid is not None:
                    self.last_summary = obj
                    self.task_summaries[_tid] = obj
            # ★ P1-06：真正的暂停/恢复发生在 Worker 的闸门里，不是收到 pause 的瞬间。
            if self.cur_rid is not None:
                if obj.get('t') == 'scan_paused':
                    self._task_state('paused', task_id=self.cur_rid,
                                     cmd=self.cur_cmd, req_id=self.cur_req_id)
                elif obj.get('t') == 'scan_resumed':
                    self._task_state('running', task_id=self.cur_rid,
                                     cmd=self.cur_cmd, req_id=self.cur_req_id,
                                     reason='resume')
        line = (json.dumps(obj, ensure_ascii=False) + '\n').encode('utf-8')
        # ★ rc46（P1）：卡死判据只认**当前任务线程自己的事件**（任务实际进度）；
        #   其它线程的日志/状态/轮询/看门狗事件不算任务进度。
        if (isinstance(obj, dict) and self.cur_rid is not None
                and threading.get_ident() == self._runner_tid):
            self.last_task_progress = time.time()
            if obj.get('t') in ('tick', 'progress', 'sample'):
                _pg = dict(obj)
                _pg['ts'] = self.last_task_progress
                self.task_progress = _pg
        self.last_event = time.time()
        dead, to_start = [], []
        with self.lock:
            clients = list(self.clients)
            for c in clients:
                q = self._queue_for_locked(c, to_start)
                try:
                    q.put_nowait(line)
                except queue.Full:
                    dead.append(c)
            for d in dead:
                if d in self.clients:
                    self.clients.remove(d)
                self.send_queues.pop(d, None)
                self.send_started.pop(d, None)
        for c, q in to_start:
            threading.Thread(target=self._sender_loop, args=(c, q),
                             daemon=True).start()
        for d in dead:
            try:
                d.close()
            except Exception:
                pass
        # 广播绝不阻塞在日志 I/O 上；失败也静默（不能影响采集）
        try:
            self._log_line(line.decode('utf-8').strip())
        except Exception:
            pass

    @staticmethod
    def _peer_gone(c):
        """判断对端是否已关闭（不切换 blocking，避免与读线程抢模式）。

        ★ rc58：旧实现临时 setblocking(False)+recv(MSG_PEEK)，同一根 socket
          正被 client_thread 阻塞读 ⇒ 可能抛 BlockingIOError 被当成断线。
          现在用 select 判"可读"，可读时再 MSG_PEEK：
            读到 b'' = 对端关闭；读到命令字节 = 连接正常（不消费）。
        """
        try:
            _r, _w, _x = select.select([c], [], [], 0)
            if not _r:
                return False
            d = c.recv(1, socket.MSG_PEEK)
            return d == b''
        except Exception:
            return False

    def _log_line(self, line):
        # 同时输出到控制台，方便双击 bat 时看到进展
        try:
            print(line, flush=True)
        except Exception:
            pass
        # ★ 2026-10-08：统一到 <根>/日志/daemon_YYYYMMDD.log —— 与**测量数据**
        #   分目录（以前混在 现场验证_SR430快照\ 里），且写入失败不再静默。
        sp_log.write('daemon', line)

    # ---- 客户端 ----
    def add_client(self, conn, f):
        with self.lock:
            self.clients.append(conn)
        # ★ rc45（P1-04）：**先**清掉无人值守计时与待确认归零，再做状态查询 ——
        #   原来状态查询在前、清理在后，查询阻塞的那段时间里看门狗仍可能
        #   判定"无客户端"并排队归零，把刚连上来的客户端的高压打掉。
        self.last_client_gone = None
        # ★ rc43（P1-01）：客户端重连 → 取消所有待确认/待重试自动归零状态。
        self.auto_zero_pending = False
        self.auto_zero_state = 'idle'
        self.auto_zero_retry_at = 0.0
        self.emit({'t': 'log', 'msg': '客户端已连接（当前 %d 个）' % len(self.clients)})
        self.emit(READY_EV)
        self.status()

    def drop_client(self, conn, f):
        self._stop_sender(conn)
        with self.lock:
            n = len(self.clients)
        if n == 0:
            self.last_client_gone = time.time()
            self.auto_zero_pending = False
            self.auto_zero_state = 'idle'
            self.auto_zero_retry_at = 0.0
            self.emit({'t': 'log', 'msg': '客户端已断开（%d 秒后自动归零高压，'
                                          '新客户端连上则取消）' % IDLE_HV_OFF_S})

    def status(self):
        self.w.send_status()

    def task_snapshot(self, req_id=None):
        """当前任务状态的权威快照 → task_snapshot 事件（rc45 P1-01 重连恢复）。

        客户端（GUI）重连后在 ready 里看到 caps.task_snapshot 就请求 `task:state`：
        不是把界面布尔位清零去猜，而是按后端事实恢复（在跑哪个任务、是否暂停、
        监测是否仍在运行、队列里有几条）。
        """
        w = self.w
        _ts = self.task_state or {}
        _tid, _cmd, _st = self.cur_rid, self.cur_cmd, None
        if _tid is not None:
            if _ts.get('task_id') == _tid and _ts.get('state'):
                _st = _ts.get('state')
            else:
                _st = 'running' if getattr(w, 'task_running', False) else 'accepted'
        elif self.pending:
            # 跳过排队的无人值守安全动作（它不是用户任务）
            for _c, _r, _t in self.pending:
                if _c != AUTO_HV_CMD:
                    _tid, _cmd, _st = _t, _c, 'accepted'
                    break
        snap = {'t': 'task_snapshot', 'task_id': _tid, 'cmd': _cmd,
                'state': _st or ('running' if getattr(w, 'task_running', False)
                                 else 'idle'),
                'paused': bool(getattr(w, 'pause_req', False)),
                'task_running': bool(getattr(w, 'task_running', False)),
                'monitoring': bool(_worker_monitor_busy(w)),
                'pending': len(self.pending),
                'close_state': self.close_state,
                # ★ rc46（P1）：重连恢复补充实际进度与当前数据文件
                'progress': (self.task_progress
                             if self.cur_rid is not None else None),
                'data_file': (getattr(w, 'current_data_file', None)
                              if self.cur_rid is not None else None),
                'ts': time.time()}
        if req_id is not None:
            snap['req_id'] = req_id
        self.emit(snap)
        return snap

    # ---- 命令队列（唯一执行线程，保证串行） ----
    def _exclusive_busy(self, cmd):
        """互斥命令的忙判据 → 占用者描述 或 None（调用方需持有 q_lock）。

        ★ rc45（P0-04）：判据覆盖 ① 正在跑的长任务/互斥命令 ② 监测占用
        （含停止未确认）③ 队列里已排着另一条互斥命令。忙时**拒绝**新互斥命令，
        而不是让它排在队尾几小时后才执行（操作者那时早已换了实验条件）。
        """
        w = self.w
        _active = self.active_runner_cmd
        if getattr(w, 'task_running', False) or (_active and _is_exclusive_cmd(_active)):
            return 'task:%s' % ((_active or 'running')[:40])
        if _worker_monitor_busy(w) and cmd != 'mon:stop':
            return 'monitor'
        for c, _r, _t in self.pending:
            if _is_exclusive_cmd(c) and c != cmd:
                return 'queued:%s' % c[:40]
        return None

    def push(self, cmd, req_id=None):
        # ★ P0-01：关闭开始后不再受理任何命令（shutdown 本身走 client_thread，
        #   不进队列）。带身份的请求必须得到可判定的 rejected，不能无声丢弃。
        if self._closing():
            self.reject_closing(cmd, req_id)
            return
        # ★ 2026-12-16（P1-27）：发布包与清单不一致时，不允许这份代码碰硬件。
        #   只读查询、控制命令与退出仍放行，否则连停服务都做不到。
        if (self.dist_mismatch and cmd != AUTO_HV_CMD
                and cmd not in SAFE_WITH_DIST_MISMATCH
                and cmd.split(':', 1)[0] not in SAFE_WITH_DIST_MISMATCH):
            self.emit({'t': 'issue', 'code': 'dist_manifest_blocked',
                       'severity': 'warn',
                       'msg': '发布包与清单不一致 → 已阻止命令取得仪器：%s' % cmd[:60]})
            self.emit({'t': 'cmd_rejected', 'cmd': cmd, 'req_id': req_id,
                       'reason': 'dist_mismatch',
                       'msg': '发布包完整性未通过，硬件命令已禁用（只读查询可用）'})
            self._task_state('rejected', cmd=cmd, req_id=req_id,
                             reason='dist_mismatch')
            return
        # ★ 2026-10-24（P1）：队列有上限。客户端连刷命令时，参数是**串行**
        #   执行的 —— 无限排队等于把后面的操作拖到几小时后，而且占内存。
        # ★ 2026-11-04：同一条长任务还在队列里时，再收到一模一样的命令就合并。
        #   成因是客户端静默超时先断开、后端仍在跑，用户看不到结果又发一遍。
        # ★ 2026-12-14（审查 4.5）：队列元素改成 (cmd, req_id) —— 请求身份要
        #   一路带到 cmd_end，否则客户端仍只能靠"命令字符串相同"猜归属。
        #   去重比较只看 cmd（同一条物理命令重复发来仍应合并）。
        # ★ 2026-12-15（B 阶段）：队列元素再加 task_id；受理就发 accepted、
        #   拒绝就发 rejected（reason=queue_full / duplicate）。
        dup = _is_dedupe_cmd(cmd)
        merged = False
        poll_dup = False
        dropped = False
        busy_reason = None
        task_id = None
        _closed_race = False
        with self.q_lock:
            if self.close_state != 'running':
                _closed_race = True
            elif cmd == AUTO_HV_CMD:
                # ★ rc45（P0-04）：安全动作独立优先级 —— 插队首（执行时仍由
                #   _safe_auto_zero 复核条件）；已在排队则不重复排。
                if any(c == AUTO_HV_CMD for c, _r, _t in self.pending):
                    merged = True
                else:
                    self._rid += 1
                    task_id = self._rid
                    self.pending.insert(0, (cmd, req_id, task_id))
                    self.pending_ts[task_id] = time.time()
                    self._task_state('accepted', task_id=task_id, cmd=cmd, req_id=req_id)
                    self.cmd_q.release()
            else:
                # ★ 2026-11-04（现场复验抓到）：只查 pending 不够 —— 重复命令几乎
                #   总是"前一条**正在跑**时又发来一遍"，那时它已不在队列里。
                #   正在执行的那条也必须算进去，否则同一条扫描照样会跑两遍。
                _pend_cmds = [c for c, _r, _t in self.pending]
                _busy = None
                if dup and (cmd in _pend_cmds or cmd == self.cur_cmd):
                    merged = True
                elif _is_poll_cmd(cmd) and cmd in _pend_cmds:
                    # ★ rc45（P0-04）：轮询合并 —— 同一条只读查询已在排队，
                    #   下一跳会重来，不堆队列。
                    poll_dup = True
                elif _is_exclusive_cmd(cmd) and self._exclusive_busy(cmd):
                    _busy = self._exclusive_busy(cmd)
                    busy_reason = _busy or 'busy'
                elif len(self.pending) >= MAX_PENDING:
                    dropped = True
                else:
                    # ★ 2026-12-15（B 阶段）：task_id 在受理这一刻分配，且与入队同一个
                    #   临界区 —— accepted 事件与队列项一一对应。
                    self._rid += 1
                    task_id = self._rid
                    self.pending.append((cmd, req_id, task_id))
                    self.pending_ts[task_id] = time.time()
                    # ★ P1-01（第三轮审查）：accepted 必须在 release **之前**发出。
                    #   runner 拿到信号量后立刻发 running；原来在 lock 外补 accepted，
                    #   多客户端并发时会出现 running→accepted 倒序。
                    self._task_state('accepted', task_id=task_id, cmd=cmd, req_id=req_id)
                    self.cmd_q.release()
        if _closed_race:
            self.reject_closing(cmd, req_id)
            return
        if busy_reason is not None:
            # ★ rc45（P0-04）：忙时拒绝新互斥命令（不排进队列延后执行）。
            self.emit({'t': 'issue', 'code': 'cmd_busy_rejected', 'severity': 'warn',
                       'msg': u'仪器正忙（%s）→ 拒绝命令：%s'
                              u'（互斥硬件命令不再排队延后执行）'
                              % (busy_reason, cmd[:60])})
            self.emit({'t': 'cmd_rejected', 'cmd': cmd, 'req_id': req_id,
                       'reason': 'busy',
                       'msg': u'仪器正忙（%s）→ 该命令未受理' % busy_reason})
            self._task_state('rejected', cmd=cmd, req_id=req_id, reason='busy')
            return
        if poll_dup:
            if req_id is not None:
                self.emit({'t': 'cmd_rejected', 'cmd': cmd, 'req_id': req_id,
                           'reason': 'coalesced',
                           'msg': u'同一轮询已在队列中 → 本次请求合并（下一跳会重来）'})
                self._task_state('rejected', cmd=cmd, req_id=req_id,
                                 reason='coalesced')
            return
        if merged:
            self.emit({'t': 'log',
                       'msg': '重复命令已合并（同一条还在队列里，不会再跑一遍）：%s'
                              % cmd[:70]})
            self._task_state('rejected', cmd=cmd, req_id=req_id,
                             reason='duplicate')
        if dropped:
            # ★ 2026-11-02：轮询类命令（wl:state / status / ping）队列满时
            #   静默丢弃即可 —— 它们下一跳会重来，没必要每条都刷一条 issue。
            #   现场一次 48 分钟扫描里被 wl:state 刷了 953 条红字，把真正的
            #   告警淹掉了；用户动作类命令仍然必须报。
            _poll = (cmd == 'wl:state' or cmd in ('status', 'ping'))
            # ★ P1-08：带身份的请求必须得到可判定终态，轮询也不能静默吞掉。
            if not _poll or req_id is not None:
                self.emit({'t': 'issue', 'code': 'cmd_queue_full', 'severity': 'warn',
                           'msg': '命令队列已满（%d 条）→ 丢弃：%s'
                                  % (MAX_PENDING, cmd[:60])})
                # ★ 2026-12-10（审查 P1-18）：还要一条**针对该命令**的生命周期事件，
                #   否则客户端/界面会一直等一条永远不来的 cmd_end（GUI 已置忙却没人复位）。
                self.emit({'t': 'cmd_rejected', 'cmd': cmd, 'reason': 'queue_full',
                           'req_id': req_id,
                           'msg': '队列已满（%d 条）→ 该命令未受理' % MAX_PENDING})
                self._task_state('rejected', cmd=cmd, req_id=req_id,
                                 reason='queue_full')

    def runner(self):
        self._runner_tid = threading.get_ident()
        while True:
            self.cmd_q.acquire()
            # ★ rc43（复审 P0-01）：关闭检查、取命令与标记 active_runner_cmd
            #   必须在**同一把 q_lock** 临界区里。旧实现先 _closing() 再单独
            #   加锁 pop，中间窗口里关闭线程能把状态改成 shutting_down，
            #   命令却仍被取出并执行。
            _closed_old = None
            _stale_old = None
            with self.q_lock:
                if self.close_state != 'running':
                    _closed_old = (self.pending.pop(0)
                                   if self.pending else None)
                    if _closed_old is not None:
                        self.pending_ts.pop(_closed_old[2], None)
                else:
                    if not self.pending:
                        continue
                    cmd, _req_id, _rid = self.pending.pop(0)
                    _pts = self.pending_ts.pop(_rid, None)
                    # ★ rc45（P0-04）：轮询命令在队列里待太久（> POLL_TTL_S）
                    #   ⇒ 取出即丢弃，不执行（结果只会是过期快照 / 迟到状态）。
                    if (_is_poll_cmd(cmd) and _pts is not None
                            and (time.time() - _pts) > POLL_TTL_S):
                        _stale_old = (cmd, _req_id, _rid)
                    else:
                        # ★ 2026-11-04：记录"现在正在跑哪条、从什么时候开始"，
                        #   让看门狗能把"卡在 SDK 里的命令"点出来（见 _stuck_msg）。
                        # ★ 2026-12-10（审查 P1-17）：pop 与 cur_cmd 必须同一个临界区 ——
                        #   中间留窗口时重复命令既不在 pending 也不等于 cur_cmd，去重会漏。
                        # ★ 2026-12-15（B 阶段）：_rid 改在受理（push）时分配，这里只取用，
                        #   与 task_state 的 accepted/running/终态同一身份。
                        self.cur_cmd = cmd
                        self.cur_t0 = time.time()
                        self.cur_rid = _rid
                        self.cur_req_id = _req_id
                        self.active_runner_cmd = cmd
            if _stale_old is not None:
                _sc, _sr, _st = _stale_old
                self._task_state('rejected', task_id=_st, cmd=_sc,
                                 req_id=_sr, reason='stale')
                self.emit({'t': 'cmd_rejected', 'cmd': _sc, 'req_id': _sr,
                           'reason': 'stale',
                           'msg': u'轮询命令在队列里已过期（>%.0f s）→ 已丢弃'
                                  % POLL_TTL_S})
                continue
            if _closed_old is not None:
                _oc, _or, _ot = _closed_old
                self._task_state('rejected', task_id=_ot, cmd=_oc,
                                 req_id=_or, reason='shutting_down')
                self.emit({'t': 'cmd_rejected', 'cmd': _oc, 'req_id': _or,
                           'reason': 'shutting_down',
                           'msg': '服务正在关闭，队列中的命令未执行'})
                continue
            self.last_event = self.cur_t0
            self.last_task_progress = self.cur_t0
            self.task_progress = None
            self.stuck_warned = False
            _ok = True
            # ★ P1-07：业务结论按 task_id 存，不再让上一条命令的全局残留串台。
            self.cur_task_id = _rid
            self._task_tls.task_id = _rid
            self.last_summary = None
            # ★ 2026-12-15（B 阶段）：记下执行前的中止/终止序号 —— 收尾时据此
            #   判断终态是 aborted（保留数据）还是 terminated（数据作废）。
            _ab0 = getattr(self.w, 'abort_seq', 0)
            _tm0 = getattr(self.w, 'terminate_seq', 0)
            self._task_state('running', task_id=_rid, cmd=cmd, req_id=_req_id)
            try:
                if cmd == 'ping':
                    self.emit({'t': 'log', 'msg': 'pong'})
                elif cmd == AUTO_HV_CMD:
                    # ★ P1-10：无人值守归零在**真正执行时**再判一次前置条件，
                    #   与人工 hv:0 分开记录原因，避免队列等待期间条件已变。
                    self._safe_auto_zero()
                else:
                    sp_log.write('daemon', '执行命令：%s' % cmd[:120])
                    sw.dispatch(self.w, cmd)
            except Exception as e:
                _ok = False
                self.emit({'t': 'issue', 'code': 'cmd_exception',
                           'msg': '命令 %s 异常: %r' % (cmd, e)})
            finally:
                # ★ P1-07：只取**本任务**的 summary，取完即清，防止串台/内存增长。
                _task_sum = self.task_summaries.pop(_rid, None)
                if _task_sum is not None:
                    self.last_summary = _task_sum
                # ★ P0-03：执行完仍无业务结论 ⇒ 只读查询可判成功，其余只能
                #   "未判定"。绝不再用"没异常 = 业务成功"掩盖守卫提前 return。
                if self.last_summary is None:
                    _verb = cmd.split(':', 1)[0]
                    if cmd in READONLY_NO_SUMMARY or _verb in READONLY_NO_SUMMARY:
                        self.last_summary = {'t': 'summary', 'ok': True,
                                             'why': 'no_summary_readonly'}
                    else:
                        self.last_summary = {'t': 'summary', 'ok': None,
                                             'why': 'no_business_result'}
                self.cur_cmd = None
                self.cur_rid = None
                self.cur_req_id = None
                self.cur_task_id = None
                self.task_state = None
                self.task_progress = None
                # ★ 明确的"命令结束"信号（2026-09-23 加）：
                #   客户端原来是靠"静默 3 秒"猜命令结束的 —— 但长任务（扫描）
                #   每点 6.7 秒，第一次心跳就晚于 3 秒，客户端会在扫描中途误判完成
                #   并断开。有了 cmd_end，收尾有了权威依据，静默阈值退化为纯保险。
                # ★ 2026-12-10（审查 P0-09）：带 ok / rid —— 客户端据此判断
                #   "这条结束是不是我的、是成功还是失败"。原来只有 cmd，
                #   事件又是广播的，多客户端并发时会误判；"结束"与"成功"也混为一谈。
                # ★ rc43（复审 P0-03）：四层语义仍分开，且 **data_valid 不再由
                #   succeeded 推导** —— 任务没明确说数据是否有效就留 None。
                #     stage      completed / exception —— 执行过程是否走完
                #     succeeded  True/False/None —— 业务是否达标（None=未判定）
                #     data_valid True/False/None —— 产出的数据能不能用（不推导）
                _sum = getattr(self, 'last_summary', None)
                _sum_ok = None if _sum is None else _sum.get('ok')
                _sum_dv = None if _sum is None else _sum.get('data_valid')
                if not _ok:
                    _succeeded = False
                elif _sum_ok is None:
                    _succeeded = None        # 任务自己说"未判定"，或压根没给结论
                else:
                    _succeeded = bool(_sum_ok)
                _data_valid = _sum_dv          # 只认任务显式给出的值
                # ★ 2026-12-15（B 阶段）：终态判定（优先级 终止 > 中止 > 失败 > 完成）
                _aborted = getattr(self.w, 'abort_seq', _ab0) != _ab0
                _terminated = getattr(self.w, 'terminate_seq', _tm0) != _tm0
                if _terminated:
                    _state = 'terminated'
                elif _aborted:
                    _state = 'aborted'
                elif (not _ok) or (_sum_ok is False):
                    _state = 'failed'
                else:
                    _state = 'completed'
                _req_done = {'stage': 'completed' if _ok else 'exception',
                             'succeeded': _succeeded,
                             # ★ rc44：completed（计划是否完整跑完）独立上报，
                             #   不与 succeeded / data_valid 互相推导。
                             'completed': ((_sum or {}).get('completed')
                                           if isinstance(_sum, dict) else None),
                             'reason': (_sum or {}).get('why') if isinstance(_sum, dict) else None,
                             'summary': _sum,
                             'data_valid': _data_valid,
                             'artifacts': ((_sum or {}).get('artifacts')
                                           if isinstance(_sum, dict) else None)}
                self._task_state(_state, task_id=_rid, cmd=cmd, req_id=_req_id,
                                 result=_req_done)
                self.emit({'t': 'cmd_end', 'cmd': cmd, 'ok': _ok, 'rid': _rid,
                           'task_id': _rid, 'req_id': _req_id, 'state': _state,
                           'result': _req_done})
                # ★ rc43（P0-01）：命令真正结束才释放 active 标记并唤醒关闭等待。
                with self.q_lock:
                    self.active_runner_cmd = None
                    if hasattr(self._task_tls, 'task_id'):
                        del self._task_tls.task_id
                    self._exec_cond.notify_all()

    def _safe_auto_zero(self):
        """无人值守归零的**执行时**前置复核（P1-10）。

        看门狗只负责"看起来该归零"，真正碰 AUX2 前必须重新确认：
        客户端仍断开、没有任务/监测占用、没有进入关闭流程、高压模式可读。
        任一条件不成立就跳过；AUX2 读失败保留 auto_zero_pending，下一轮再试。
        """
        def _skip(code, msg):
            self.emit({'t': 'issue', 'code': code, 'severity': 'warn', 'msg': msg})
            self.emit({'t': 'summary', 'ok': False, 'why': code,
                       'data_valid': False})

        if self._closing():
            self.auto_zero_pending = False
            self.auto_zero_state = 'idle'
            self.auto_zero_retry_at = 0.0
            _skip('auto_zero_skipped', '自动归零：服务正在关闭，已跳过（由关闭流程统一收尾）')
            return
        busy = (getattr(self.w, 'task_running', False)
                or _worker_monitor_busy(self.w))
        if busy:
            # ★ rc43（P1-01）：任务占用时不仅重设计时起点，还必须清掉 pending；
            #   否则任务结束后的第一轮 watchdog 会立刻归零，绕过空闲等待。
            self.last_client_gone = time.time()
            self.auto_zero_pending = False
            self.auto_zero_state = 'idle'
            self.auto_zero_retry_at = 0.0
            _skip('auto_zero_skipped', '自动归零排队期间任务开始占用 → 已跳过，计时重新开始')
            return
        if self.last_client_gone is None:
            self.auto_zero_pending = False
            self.auto_zero_state = 'idle'
            self.auto_zero_retry_at = 0.0
            _skip('auto_zero_skipped', '自动归零排队期间客户端重连 → 已跳过')
            return
        try:
            mode = self.w._hv_mode_strict()
        except Exception:                            # noqa: BLE001
            mode = 'unknown'
        if mode == 'unknown':
            self.auto_zero_pending = False
            self.auto_zero_state = 'idle'
            self.auto_zero_retry_at = 0.0
            self.last_client_gone = time.time()
            _skip('auto_zero_mode_unknown',
                  '自动归零：高压模式无法确认 → 不执行写入，计时重新开始，请人工核对面板高压')
            return
        try:
            a = self.w.fv('AUX2?') if getattr(self.w, 'gpib_ok', False) else None
            if a is None:
                a = self.w.fv('AUX2?') if getattr(self.w, 'gpib_ok', False) else None
        except Exception:                            # noqa: BLE001
            a = None
        if a is None:
            self.auto_zero_pending = True
            self.auto_zero_state = 'aux2_unreadable'
            self.auto_zero_retry_at = time.time() + AUTO_ZERO_RETRY_S
            _skip('auto_zero_aux2_unreadable',
                  '自动归零：执行时仍读不到 AUX2 → 未写入，保留待确认，下轮重试')
            return
        self.auto_zero_pending = False
        self.auto_zero_state = 'zeroing'
        self.auto_zero_retry_at = 0.0
        self.emit({'t': 'log', 'msg': '无人值守自动归零（前置条件已复核，模式=%s）' % mode})
        # ★ rc44（复审 P0-02）：必须消费 do_hv 的**真实业务结果**，
        #   不能因为 dispatch 正常返回就宣称 confirmed。
        _frame = sw.summary_capture_begin()
        _exc = None
        try:
            sw.dispatch(self.w, 'hv:0')
        except Exception as e:                        # noqa: BLE001
            # ★ rc45（P1-03）：dispatch 抛异常时**不能**跳过待确认状态 ——
            #   归零结果未知 ⇒ 必须留在待重试状态，且不清空闲计时。
            _exc = e
        finally:
            _sums = sw.summary_capture_end(_frame)
        _sum = _sums[-1] if _sums else None
        if _exc is not None or not (_sum and _sum.get('ok') is True):
            # 写入/读回未确认 → 保持待重试，且绝不清空闲计时（否则不再重试）
            self.auto_zero_state = 'failed'
            self.auto_zero_pending = True
            self.auto_zero_retry_at = time.time() + AUTO_ZERO_RETRY_S
            self.emit({'t': 'issue', 'code': 'auto_zero_failed',
                       'msg': u'自动归零未确认（%s）→ 未标记成功，%.0f s 后重试；'
                              u'请同时人工确认面板高压'
                              % (((_sum or {}).get('why') or 'no_business_result')
                                 if _exc is None else repr(_exc),
                                 AUTO_ZERO_RETRY_S)})
            return
        if mode == 'remote':
            self.auto_zero_pending = False
            self.auto_zero_state = 'pmt_zero_confirmed'
            self.auto_zero_retry_at = 0.0
            self.last_client_gone = None
        else:
            # Local：AUX2 归零 ≠ PMT 断压 —— 只能记 AUX2 已归零，PMT 交人工确认。
            self.auto_zero_pending = False
            self.auto_zero_state = 'operator_action_required'
            self.auto_zero_retry_at = 0.0
            self.last_client_gone = None
            self.emit({'t': 'issue', 'code': 'auto_zero_local_operator_required',
                       'msg': u'自动归零：AUX2 已确认归零，但增压方式为 Local —— '
                              u'该通道不控制真实 PMT 高压，请人工确认面板高压已断'})

    def _stuck_msg(self, now=None):
        """正在执行的命令是否"静默卡死" → 人读提示或 None。

        判据不是"跑了多久"（扫描本来就几十分钟），而是**多久没有任何事件**：
        正常扫描每点都有 tick，换栅 60 s 内也有开始/结束两条；超过
        STUCK_SILENT_S 一条事件都没有，才判卡死。
        """
        now = time.time() if now is None else now
        if not self.cur_cmd or self.stuck_warned:
            return None
        silent = now - max(self.last_task_progress, self.cur_t0)
        if silent < STUCK_SILENT_S:
            return None
        self.stuck_warned = True
        return (u'命令「%s」已 %.0f s 没有任何事件 → 可能卡在仪器 SDK 里。'
                u'其它命令会排在它后面、看起来像"服务没反应"。'
                u'可发 terminate 让它收尾；若 terminate 也没反应，重启 daemon。'
                % (self.cur_cmd[:70], silent))

    # ---- 看门狗：心跳 + 无客户端归零 ----
    def idle_hv_due(self, now=None):
        """单次判断：客户端断开已超时、且当前没有任务占用 → 该归零。

        从 watchdog 里抽出来（审查 P1-34）：循环体没法离线跑，但这条判断
        决定"会不会把正在跑的扫描/监测的高压打掉"，必须能做行为测试。
        watchdog 只负责循环、发事件与执行归零，判定口径只有这一处。
        """
        if self.last_client_gone is None:
            return False
        now = time.time() if now is None else now
        if now - self.last_client_gone <= IDLE_HV_OFF_S:
            return False
        busy = (getattr(self.w, 'task_running', False)
                or _worker_monitor_busy(self.w))
        return not busy

    def watchdog(self):
        """⚠️ 归零高压是"无人值守安全默认"（防 PMT 高压空烧）。

        但它有个危险的副作用（2026-09-23 查实并修复）：
        **长任务（波长扫描）跑起来可能几小时，客户端一旦超时/重连/关窗断开，
        8 秒后就触发归零 —— 扫描却还在继续 → 后面所有点都是"无增益"的假数据，
        且完全不报错。**

        所以：长任务进行中（w.task_running）**绝不归零**，并把断连时间戳清掉，
        等任务结束后再重新计时。

        ★ 2026-10-08 补：**光路监测（w.mon['on']）也要让路**。
        监测是从 mon_start 起一个常驻线程在持续采集的，mon_start 本身立刻返回，
        所以它不属于"长任务"（task_running 覆盖不到它）——
        但"客户端断开后高压被归零"对它的伤害与扫描完全一样：
        监测曲线后半段会变成无增益的假数据，而且照样不报错。
        （`task_running` 的覆盖面这次一并由 `@long_task` 装饰器统一管，
          见 sp_worker.long_task 的注释与用例 21。）
        """
        while True:
            time.sleep(5)
            # ★ 2026-11-04：先查"命令卡死"（无事件超时）。放在最前面，
            #   免得下面的高压归零逻辑把提示淹掉。
            _stuck = self._stuck_msg()
            if _stuck:
                self.emit({'t': 'issue', 'code': 'cmd_stuck', 'msg': _stuck})
                sp_log.write('daemon', _stuck)
            # 无客户端超时 → 排队一个**带执行时复核**的安全动作。
            # ★ P1-10：看门狗这里不再直接读 AUX2/发 hv:0 —— 队列等待期间条件可能变，
            #   真正碰高压前由 _safe_auto_zero() 再判一次占用、连接、模式与回读。
            #   读失败保留 auto_zero_pending，下一轮继续重试，不把待确认状态清掉。
            # ★ rc43（P1-01）：pending 状态下只看 retry_at，不能再用旧的
            #   idle_hv_due 绕过重试间隔（否则 AUX2 读失败会每 5 s 刷一次队列）。
            if self.auto_zero_pending:
                _due = time.time() >= self.auto_zero_retry_at
            else:
                _due = self.idle_hv_due()
            if _due:
                busy_now = (getattr(self.w, 'task_running', False)
                            or _worker_monitor_busy(self.w))
                if busy_now:
                    # 长任务在跑：不归零，并且把计时起点往后推、清掉 pending，
                    # 免得任务结束时"积攒的超时/待确认"立刻把高压打掉。
                    self.last_client_gone = time.time()
                    self.auto_zero_pending = False
                    self.auto_zero_state = 'idle'
                    self.auto_zero_retry_at = 0.0
                    continue
                self.emit({'t': 'log', 'msg': '无客户端连接 → 排队自动归零（执行前复核条件）'})
                self.auto_zero_state = 'queued'
                self.auto_zero_retry_at = time.time() + AUTO_ZERO_RETRY_S
                self.push(AUTO_HV_CMD)


def client_thread(hub, conn):
    f = conn.makefile('r', encoding='utf-8', errors='replace')
    # ★ rc58：认证通过后才加入 client 列表 —— 未认证连接不能收到 status/log，
    #   也不能触发一次仪器状态读（以前 add_client 在 auth 之前）。
    authed = not hub.require_token
    added = False
    if hub.require_token:
        # ★ rc58：未认证连接最多占 15 秒，防止有人开满 16 个空连接把 GUI 挤掉。
        conn.settimeout(15.0)
    if authed:
        hub.add_client(conn, f)
        added = True
    try:
        while True:
            # ★ 2026-10-24（P1）：单行长度上限。超长行**整行丢弃**，不做截断后
            #   执行 —— 截断可能把一条恶意命令变成一条合法命令。
            raw = f.readline(MAX_CMD_LEN + 1)
            if not raw:
                break
            if len(raw) > MAX_CMD_LEN:
                hub.emit({'t': 'issue', 'code': 'cmd_too_long', 'severity': 'warn',
                          'msg': '客户端命令超过 %d 字符 → 已丢弃（本连接继续）'
                                 % MAX_CMD_LEN})
                while raw and not raw.endswith('\n'):
                    raw = f.readline(MAX_CMD_LEN + 1)
                continue
            # ★ P1-03：请求身份在协议入口统一解析。原来在 apply_control /
            #   auxstat 分流之后才拆 `req:` 前缀，带着 ID 的 pause/abort/auxstat
            #   会被当成未知控制命令或直接漏掉归属。
            _req_id, cmd = split_req(raw.strip())
            if not cmd:
                continue
            if cmd.startswith('auth:'):
                # ★ 非强制模式：忽略 auth 行（保持放行）—— 否则旧 daemon 的残留
                #   token 或写错的 token 会把本来不需要认证的客户端挡在外面。
                if hub.require_token:
                    _tok = cmd[5:].strip()
                    authed = bool(_tok) and bool(hub.token) and hmac.compare_digest(
                        _tok, hub.token)
                    if not authed:
                        hub.emit({'t': 'issue', 'code': 'auth_failed',
                                  'severity': 'warn',
                                  'msg': '客户端认证失败（token 不匹配）'})
                    elif not added:
                        conn.settimeout(None)      # 认证通过后恢复长任务静默
                        hub.add_client(conn, f)
                        added = True
                continue
            if not authed:
                hub.emit({'t': 'issue', 'code': 'auth_required', 'severity': 'warn',
                          'msg': '客户端未认证 → 命令已拒绝：%s' % cmd[:40]})
                continue
            if cmd in ('quit', 'exit'):
                break                      # 客户端主动断开（服务继续运行）
            if cmd in ('shutdown', 'daemon:stop', 'stop'):
                hub.request_shutdown()
                try:
                    conn.sendall((json.dumps(
                        {'t': 'log', 'msg': '服务正在退出，本连接稍后关闭'}) + '\n')
                        .encode('utf-8'))
                except Exception:
                    pass
                break
            # ★ rc45（P1-01）：任务状态快照（就地只读，重连恢复用）——
            #   进队列会被长任务堵在后面，拿到的就是过期状态。
            if cmd in ('task:state', 'task:snapshot'):
                _tok_ts = hub.begin_inline(cmd)
                if _tok_ts is None:
                    hub.reject_closing(cmd, _req_id)
                    continue
                try:
                    _snap_ts = hub.task_snapshot(req_id=_req_id)
                finally:
                    hub.end_inline(_tok_ts)
                if _req_id is not None:
                    hub.emit({'t': 'cmd_end', 'cmd': cmd, 'ok': True,
                              'req_id': _req_id,
                              'task_id': _snap_ts.get('task_id'),
                              'state': 'completed',
                              'result': {'stage': 'completed', 'succeeded': True,
                                         'reason': 'task_snapshot',
                                         'data_valid': None, 'artifacts': None}})
                continue
            # ★★ 2026-10-07 修：控制类命令（中止 / 暂停 / 终止）必须【就地】生效，
            #    绝不能 push 进命令队列 —— 队列只有一条串行执行线程，长任务
            #    （扫描几十分钟）占着它 ⇒ 这三个命令会一直排在队尾，
            #    GUI 的按钮点下去毫无反应（实测：只打一行日志就算回过了）。
            #    apply_control 只是改 Worker 上的计数器/布尔位，必须立刻做。
            # ★ rc43（P0-01）：inline 命令也必须在关闭后停止受理；
            #   apply_control / auxstat 以前绕过了 push 的关闭门禁。
            _tok_gate = hub.begin_inline(cmd)
            if _tok_gate is None:
                hub.reject_closing(cmd, _req_id)
                continue
            _is_ctrl = False
            _ctrl_no_task = False
            _ctrl_stale = False
            _ctl_action, _ctl_target = sw.parse_control(cmd)
            _cur_rid_at = None
            try:
                _cur_rid_at = hub.cur_rid
                _has_task = (_cur_rid_at is not None
                             or bool(getattr(hub.w, 'task_running', False)))
                # ★ rc46（P1）：带目标 task_id 的控制请求必须指向**当前活动任务**；
                #   指向已结束/不存在的任务 → 拒绝（不误控后续任务）。
                if _ctl_action is not None and _ctl_target is not None:
                    if _cur_rid_at is None or _ctl_target != _cur_rid_at:
                        _ctrl_stale = True
                # ★ rc45（P1-03）：pause/resume 只对**当前活动任务**有意义；
                #   没有任务时请求被忽略（不留下残留的暂停标志，也不伪装"收到"）。
                elif _ctl_action in ('pause', 'resume') and not _has_task:
                    _ctrl_no_task = True
                if not (_ctrl_stale or _ctrl_no_task):
                    _is_ctrl = sw.apply_control(hub.w, cmd)
            finally:
                hub.end_inline(_tok_gate)
            if _ctrl_stale:
                hub.emit({'t': 'cmd_rejected', 'cmd': cmd, 'req_id': _req_id,
                          'reason': 'stale_task',
                          'msg': u'控制请求指向的任务不是当前活动任务'
                                 u'（target=%s，当前=%s）→ 已拒绝（不会误控后续任务）'
                                 % (_ctl_target, _cur_rid_at)})
                continue
            if _ctrl_no_task:
                hub.emit({'t': 'log',
                          'msg': u'当前没有进行中的任务 → %s请求已忽略'
                                 % (u'暂停' if _ctl_action == 'pause' else u'继续')})
                if _req_id is not None:
                    hub.emit({'t': 'cmd_end', 'cmd': cmd, 'ok': True,
                              'req_id': _req_id, 'task_id': hub.cur_rid,
                              'state': 'completed',
                              'result': {'stage': 'completed', 'succeeded': True,
                                         'summary': {'ok': True,
                                                     'why': 'no_active_task'},
                                         'reason': 'no_active_task',
                                         'data_valid': None,
                                         'artifacts': None}})
                continue
            if _is_ctrl:
                # ★ P1-06：这里只是"收到暂停/继续请求"，不是任务已到暂停检查点。
                #   paused/running 的权威状态由 Worker.wait_if_paused() 发出的
                #   scan_paused / scan_resumed 事件转换，避免界面提前显示已暂停。
                if _ctl_action in ('pause', 'resume'):
                    hub.emit({'t': 'control_state', 'control': _ctl_action,
                              'state': 'requested', 'task_id': hub.cur_rid,
                              'req_id': _req_id,
                              'msg': ('收到暂停请求' if _ctl_action == 'pause'
                                      else '收到继续请求')})
                if _req_id is not None:
                    hub.emit({'t': 'cmd_end', 'cmd': cmd, 'ok': True,
                              'req_id': _req_id, 'task_id': hub.cur_rid,
                              'state': 'completed',
                              'result': {'stage': 'completed', 'succeeded': True,
                                         'summary': {'ok': True,
                                                     'why': 'control_applied'},
                                         'reason': 'control_applied',
                                         'data_valid': None,
                                         'artifacts': None}})
                continue
            # ★★ rc66（修②）：auxstat 必须**就地**执行，不能进命令队列。
            #   它是纯只读诊断（不写任何寄存器），代价只有 5 条查询；
            #   排队的话，扫描几十分钟里问它，答复要等到任务结束 ——
            #   那时界面拿到的是几十分钟前的旧值，却显示"一切正常"，
            #   "快照可能滞后"的标记也就永远不亮。
            #   执行期间只短暂抢 io_lock（AUX_STAT_WAIT_S），抢不到就用
            #   缓存值 + busy=True 答复，不会把长任务堵住。
            if cmd == 'auxstat':
                # ★ rc43（P0-01）：inline 也要登记为活动命令，关闭时等它退出；
                #  ★ P0-03：捕获真实 summary，异常不再报 succeeded=True。
                _tok = hub.begin_inline(cmd)
                if _tok is None:
                    hub.reject_closing(cmd, _req_id)
                    continue
                _frame = sw.summary_capture_begin()
                _exc = None
                try:
                    sw.dispatch(hub.w, cmd)
                except Exception as e:
                    _exc = e
                    hub.emit({'t': 'issue', 'code': 'auxstat_exception',
                              'msg': 'auxstat 执行异常：%r' % (e,)})
                finally:
                    _sums = sw.summary_capture_end(_frame)
                    hub.end_inline(_tok)
                if _sums:
                    _sum = _sums[-1]
                else:
                    _sum = {'t': 'summary', 'ok': False,
                            'why': ('auxstat_exception' if _exc
                                    else 'auxstat_no_result'),
                            'data_valid': False}
                    hub.emit(_sum)
                _exec_ok = _exc is None
                _sum_ok = _sum.get('ok')
                _succeeded = (False if not _exec_ok else
                              (None if _sum_ok is None else bool(_sum_ok)))
                _state = ('failed' if (not _exec_ok or _sum_ok is False)
                          else 'completed')
                hub.emit({'t': 'cmd_end', 'cmd': cmd, 'ok': _exec_ok,
                          'req_id': _req_id, 'state': _state,
                          'result': {
                              'stage': 'completed' if _exec_ok else 'exception',
                              'succeeded': _succeeded,
                              'reason': _sum.get('why'),
                              'summary': _sum,
                              'data_valid': _sum.get('data_valid'),
                              'artifacts': _sum.get('artifacts'),
                          }})
                continue
            hub.push(cmd, _req_id)
    except Exception as e:
        # ★ 2026-10-08：原来整段静默 —— 客户端"莫名掉线"时没有任何线索可查。
        sp_log.write('daemon', '客户端命令循环异常（本连接将关闭）：%s: %s'
                     % (type(e).__name__, e))
    finally:
        if added:
            hub.drop_client(conn, f)
        with hub.lock:
            hub.conn_count = max(0, hub.conn_count - 1)
        try:
            conn.close()
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=PORT)
    ap.add_argument('--detach', action='store_true')
    args = ap.parse_args()

    if args.detach and os.environ.get('SPECTRO_DAEMON_FG') != '1':
        env = dict(os.environ)
        env['SPECTRO_DAEMON_FG'] = '1'
        subprocess.Popen([sys.executable, '-u', os.path.abspath(__file__),
                          '--port', str(args.port)],
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                         close_fds=True, env=env, cwd=BASE)
        print('daemon 已在后台启动（端口 %d）' % args.port)
        return

    ok, holder = sp_lock.acquire('daemon')
    if not ok:
        print('=' * 58, flush=True)
        if holder.get('error'):
            print('⚠ %s' % holder['error'], flush=True)
            print('  仪器占用状态无法确认 —— 为避免两个程序同时抢仪器，本次不启动。', flush=True)
        else:
            print('已有常驻服务在运行：pid=%s（owner=%s）' % (holder.get('pid'), holder.get('owner')),
                  flush=True)
            print('不用再启动一个 —— 直接双击 RUN_SPECTRO_GUI.bat 打开界面即可。', flush=True)
        print('=' * 58, flush=True)
        time.sleep(3)
        sys.exit(3)

    # 启动时清理过期日志（<根>/日志/，默认保留 sp_log.KEEP_DAYS 天）
    _del, _kept = sp_log.prune()
    if _del:
        print('日志清理：删除 %d 个超过 %d 天的旧日志（保留 %d 个）'
              % (_del, sp_log.KEEP_DAYS, _kept), flush=True)

    # ★ rc58（安全加固）：会话 token（每次启动新生成）。**默认强制认证**；
    #   只有显式 SPECTRO_REQUIRE_TOKEN=0 才关闭。这样本机任意进程不能再直接
    #   发 aux2/hv/shutdown —— 自带客户端都会先读会话文件并 auth。
    _token = secrets.token_hex(16)
    _require = os.environ.get('SPECTRO_REQUIRE_TOKEN') != '0'
    hub = Hub(sw.Worker(), token=_token, require_token=_require)
    sw.emit = hub.emit        # worker 内部所有事件改为广播给客户端
    w = hub.w

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # ★ rc60：Windows 上用**独占端口**，防止本机别的进程用 SO_REUSEADDR
    #   绑同一端口来劫持/冒充服务（GUI 连上后会先发 auth）。
    #   非 Windows / 老 Python 退回 SO_REUSEADDR。
    if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind((HOST, args.port))
    except OSError as e:
        # ★ 2026-10-13：区分「被占用」与「被安全软件拦 listen」——两者处置完全相反。
        #   原来一律报"被占用 → 重启/换端口"，会把 fun 带去找残留进程、重启电脑（白费）。
        #   WSAEACCES(10013) = 权限不允许 = 本机火绒/AliPaladin 等过滤驱动拦了 listen；
        #   WSAEADDRINUSE(10048) = 端口真有别的进程在听（这才该查残留 / 换端口）。
        _we = getattr(e, 'winerror', None)
        if _we == 10013:
            _msg = ('端口 %d 无法监听（权限不允许 winerr=10013）。最常见成因：'
                    'WSL2/Hyper-V/Docker 运行时动态保留的一段端口恰好盖住了它。'
                    '先判别（管理员运行）：netsh int ipv4 show excludedportrange protocol=tcp，'
                    '看 %d 是否落在某段内（尤其带 * 的 Hyper-V 动态段）；是则重启可恢复，'
                    '或换一个冷门端口（改 spectro_daemon.py 的 PORT，并同步 sp_gui 的 DAEMON_PORT）。'
                    '少数情况才是安全软件（如火绒 HipsDaemon）拦截监听 —— 需在其联网控制放行 python.exe。'
                    % (args.port, args.port))
        elif _we == 10048:
            _msg = ('端口 %d 被占用（可能有残留进程）→ 换端口：--port 47654，或重启电脑。'
                    % args.port)
        else:
            _msg = '端口 %d 监听失败：%r' % (args.port, e)
        hub.emit({'t': 'issue', 'code': 'port_in_use', 'msg': _msg})
        print(_msg, flush=True)
        sp_lock.release()
        time.sleep(3)
        sys.exit(4)
    srv.listen(8)

    # ★ 2026-10-24（P3）：把会话凭据写下来（GUI/客户端连上后先发 auth）。
    #   token 本身**不进日志**；这里只说强制开关状态。
    if _write_session(_token, args.port, _require):
        hub.emit({'t': 'log', 'msg': '会话 token 已生成（强制认证=%s）'
                                     % ('开' if _require else '关')})
    elif _require:
        # ★ rc58：默认强制认证下，token 写不出来 = 客户端无法认证。
        #   宁可拒绝启动，也不能静默退回"无认证可控制仪器"。
        _msg = ('会话凭据写盘失败 —— 强制认证下客户端拿不到 token。'
                '为避免服务在无认证状态下运行，本次不启动。\n'
                '   检查程序目录写权限；确需关闭认证可设 SPECTRO_REQUIRE_TOKEN=0。')
        hub.emit({'t': 'issue', 'code': 'session_write_fail', 'msg': _msg})
        print(_msg, flush=True)
        try:
            srv.close()
        except OSError:
            pass
        sp_lock.release()
        time.sleep(3)
        sys.exit(5)
    else:
        hub.emit({'t': 'issue', 'code': 'session_write_fail',
                  'msg': '会话凭据写盘失败 —— 客户端无法自动认证（已显式关闭强制认证）'})

    # ★ rc60：清单核对（只告警；开发树没有清单就跳过）
    try:
        _mi = sp_paths.verify_manifest(BASE)
    except Exception as e:                            # noqa: BLE001
        _mi = ['清单核对异常：%r' % e]
    if _mi:
        # ★ P1-27：从"只告警"升级为"阻止硬件写入"。只读查询/控制/退出仍可用，
        #   但任何可能设置高压、采数据或改光学件的命令都不得取得仪器。
        hub.dist_mismatch = True
        hub.emit({'t': 'issue', 'code': 'dist_manifest_mismatch', 'severity': 'err',
                  'msg': '发布包完整性：%d 项与清单不一致 → 已禁用硬件写入命令；'
                         '只读查询与控制仍可用' % len(_mi)})
        for _s in _mi[:5]:
            hub.emit({'t': 'issue', 'msg': '  · %s' % _s})

    hub.emit(READY_EV)
    hub.emit({'t': 'log', 'msg': '常驻服务启动：%s 端口 %d（心跳 %d 秒）'
                                 % (HOST, args.port, KEEPALIVE_S)})
    # ★ 2026-09-26：记录本次**实际加载**的 sp_worker.py 版本（文件修改时间）。
    #   改了 py32\sp_worker.py 之后**必须重启本服务**才会生效 —— 这一行就是核对依据。
    #   踩过的坑（2026-09-26）：改了代码没重启服务，白跑两轮真机测试，耗时全是旧值。
    try:
        _wp = os.path.join(BASE, 'py32', 'sp_worker.py')
        _mt = datetime.datetime.fromtimestamp(os.stat(_wp).st_mtime)
        _age = (datetime.datetime.now() - _mt).total_seconds()
        hub.emit({'t': 'log', 'msg': '本次加载的 sp_worker.py 版本：%s（%s前）'
                                     % (_mt.strftime('%Y-%m-%d %H:%M:%S'),
                                        ('%.1f 分钟' % (_age / 60.0)) if _age < 3600
                                        else ('%.1f 小时' % (_age / 3600.0)))})
    except OSError:
        pass
    print('', flush=True)
    print('  常驻服务运行中 —— 这个窗口可以最小化，但不要关闭。', flush=True)
    print('  仪器连接由界面/客户端的「仪器连接」开关控制（默认关闭，不自动连）。', flush=True)
    print('  要停止：在本窗口按 Ctrl+C。', flush=True)
    print('', flush=True)

    threading.Thread(target=hub.runner, daemon=True).start()
    threading.Thread(target=hub.watchdog, daemon=True).start()

    # ★ 2026-10-24（连接开关 P1）：**不再自动连接仪器**。
    #   以前启动 0.5 s 后自动 push('connect')：仪器断电重启期间，这一轮连接
    #   会卡在探测/软复位里，人再点一次"重连"就叠成两轮，等得更久。
    #   现在默认 OFF，由客户端显式发 `connect` / `instr:on`（界面开关）决定
    #   "什么时候开始等"。daemon 仍常驻、仍持有仪器锁，只是不碰仪器。
    srv.settimeout(1.0)          # 每秒醒一次，检查是否有停止请求
    try:
        while not hub.shutdown_event.is_set():
            try:
                conn, addr = srv.accept()
            except (socket.timeout, TimeoutError):
                continue
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with hub.lock:
                if hub.conn_count >= MAX_CONN:
                    _over = True
                else:
                    hub.conn_count += 1
                    _over = False
            if _over:
                try:
                    conn.sendall(('{"t":"issue","msg":"连接数已达上限，请稍后重试"}' + chr(10)).encode('utf-8'))
                except Exception:
                    pass
                try:
                    conn.close()
                except Exception:
                    pass
                continue
            # ★★ 千万别在这里 conn.settimeout()（2026-09-23 踩到并回退）：
            #   这根 socket 同时被 client_thread 用于**阻塞读**命令。给它设超时后，
            #   客户端只要安静 5 秒（长任务本来就安静），读循环就抛 socket.timeout
            #   → 正常客户端被误判断开 → 扫描中途掉线（现象：客户端刚打印完
            #   "扫描开始"就退出，而扫描其实在后台正常跑）。
            #   发送侧的阻塞风险已由 emit() 的"非阻塞发送 + 判活"解决，足够了。
            threading.Thread(target=client_thread, args=(hub, conn), daemon=True).start()
    except KeyboardInterrupt:
        pass
    finally:
        hub.emit({'t': 'log', 'msg': '服务退出：停止收命令，准备释放连接'})
        _remove_session(_token)
        hub.set_close_state('shutting_down')
        # ★ rc43（P0-01）：统一排空所有活动命令（runner + inline）后才允许 quit。
        _exit_ok = _drain_and_quit(hub, w)
        hub.set_close_state('stopped' if _exit_ok else 'shutdown_unconfirmed')
        sp_lock.release()
        try:
            srv.close()
        except Exception:
            pass
        print('', flush=True)
        if _exit_ok:
            print('  常驻服务已停止（仪器连接已释放）。', flush=True)
        else:
            print('  ⚠ 常驻服务已退出，但收尾未完全确认（见上）—— 请核对高压与仪器状态。',
                  flush=True)
            try:
                with open(os.path.join(BASE, '.spectro_exit_warn'), 'w',
                          encoding='utf-8') as _fw:
                    _fw.write('%s  exit_ok=False' % time.strftime('%Y-%m-%d %H:%M:%S'))
            except OSError:
                pass
        print('  下次双击 RUN_SPECTRO_GUI.bat 时会重新自动拉起。', flush=True)
        print('', flush=True)
        time.sleep(1.5)
        # ★★ 2026-10-20：**强制退出**。实测（10:23 那次）：quit() 已经在 4 秒内
        #   把高压归零、仪器释放、锁释放、监听 socket 关闭并打印"已停止"，
        #   但进程仍活着继续接受客户端连接 ⇒ sp_daemon_stop.py 等满 25 s 判超时、
        #   强杀，还打出"高压可能未归零"的误导警告。
        #   这里所有资源都已显式释放（锁/仪器/socket/日志逐条 flush），
        #   再 os._exit() 只是保证"说停就停"，不再依赖解释器等后台线程收尾。
        # ★ 2026-12-14（第二轮审查 4.3）：**退出码要反映收尾结果** ——
        #   原来无论 `_exit_ok` 是什么都 `os._exit(0)`，"收尾未确认"和"干净
        #   停止"对调用方长得一模一样，停止脚本/自动化会把它当成功。
        #   约定：0 = 干净停止（仪器已释放且高压状态明确）；
        #         3 = 已退出但收尾未确认（任务超时未收尾 / quit 异常），
        #             调用方应核对编辑器里的数据尾与面板高压。
        os._exit(0 if _exit_ok else 3)


if __name__ == '__main__':
    main()
