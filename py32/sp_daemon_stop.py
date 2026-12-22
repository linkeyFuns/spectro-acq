# -*- coding: utf-8 -*-
r"""停止光谱仪常驻服务（py32\spectro_daemon.py）

用法：
    py32\python.exe -u py32\sp_daemon_stop.py          # 优雅停止（推荐）
    py32\python.exe -u py32\sp_daemon_stop.py --force  # 服务无响应时强杀

优雅停止流程：发 shutdown → 服务自己归零高压、释放仪器连接、释放锁 → 退出。
强杀仅在优雅停止超时后自动启用（会提示高压可能未归零）。
"""
import argparse
import ctypes
import ctypes.wintypes as w
import json
import os
import socket
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, 'py32'))
sys.path.insert(0, BASE)
import sp_proto  # noqa: E402  通道 HOST/PORT 单源
import sp_lock  # noqa: E402  rc59：会话 token 在用户私有目录
HOST = sp_proto.HOST
PORT = sp_proto.PORT
# ★ rc45（P1-05）：锁文件路径走 sp_lock 的唯一来源（用户级共享目录）——
#   不再在本文件里按程序目录拼一份（开发版/发布版会各指各的）。
LOCK = sp_lock.lock_path()


def out(msg):
    print(msg, flush=True)


def read_lock():
    try:
        with open(LOCK, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def port_alive(timeout=2):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((HOST, PORT))
        return True
    except OSError:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def pid_alive(pid):
    k = ctypes.WinDLL('kernel32.dll')
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    k.CloseHandle(h)
    return True


def process_image(pid):
    """PID → 可执行文件完整路径；查不到返回 None。"""
    k = ctypes.WinDLL('kernel32.dll')
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR,
                                             ctypes.POINTER(w.DWORD)]
    k.QueryFullProcessImageNameW.restype = w.BOOL
    k.CloseHandle.argtypes = [w.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = w.DWORD(len(buf))
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value
        return None
    finally:
        k.CloseHandle(h)


def kill_target_ok(pid, expected_exe):
    """杀之前确认 PID 身份（Windows 会复用 PID）→ True/False。

    有锁里记的 exe ⇒ 必须**完整路径一致**；
    老锁没有 exe ⇒ 退一步只接受 python*.exe（绝不杀 explorer / LabVIEW）；
    查不到映像 ⇒ 拒绝（宁可让用户去任务管理器，也不盲杀）。
    """
    img = process_image(pid)
    if not img:
        return False
    if expected_exe:
        return (os.path.normcase(os.path.abspath(img))
                == os.path.normcase(os.path.abspath(str(expected_exe))))
    return os.path.basename(img).lower().startswith('python')


def kill_pid(pid, expected_exe=None):
    # ★ 2026-10-24（P1）：强杀前先核对身份，不再盲杀锁文件里的 PID。
    if not kill_target_ok(pid, expected_exe):
        out('  ✗ 拒绝强杀：pid=%s 的映像与锁记录不一致（PID 可能已被系统复用）。'
            '请用任务管理器确认后再手动结束。' % pid)
        return False
    k = ctypes.WinDLL('kernel32.dll')
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    k.CloseHandle.argtypes = [w.HANDLE]
    h = k.OpenProcess(0x0001, False, pid)      # PROCESS_TERMINATE
    if not h:
        return False
    k.TerminateProcess(h, 0)
    k.CloseHandle(h)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--force', action='store_true', help='直接强杀（跳过优雅停止）')
    # ★ 2026-10-20：默认等待 25 s → 40 s。实测优雅停止（归零高压 → 单色仪 SDK
    #   Shutdown → 释放 USB）本身要 25~27 s，25 s 刚好卡在边上 ⇒ 服务明明已经
    #   "连接已释放"、脚本却报"超时→强杀"，并打出"高压可能未归零"的误导警告。
    ap.add_argument('--wait', type=float, default=40.0, help='优雅停止的等待秒数')
    args = ap.parse_args()

    lock = read_lock()
    pid = lock.get('pid') if lock else None
    owner = lock.get('owner') if lock else None
    _exe = lock.get('exe') if lock else None

    out('=' * 58)
    alive_port = port_alive()
    if not alive_port and not (pid and pid_alive(pid)):
        out('  常驻服务当前没有运行 —— 无需停止。')
        if lock:
            try:
                os.remove(LOCK)
                out('  （清理了一份残留的锁文件）')
            except OSError:
                pass
        out('  提示：双击 RUN_SPECTRO_GUI.bat 会按需自动拉起服务。')
        out('=' * 58)
        return 0

    out('  找到常驻服务：pid=%s（%s）' % (pid, owner or '未知'))
    out('=' * 58)

    if args.force:
        out('  --force：跳过优雅停止，直接强杀 pid=%s' % pid)
        if pid and kill_pid(pid, _exe):
            out('  已强杀。')
            out('  ⚠ 若之前挂着高压，可能未归零 —— 下次连上后请先「一键自检」确认。')
        try:
            os.remove(LOCK)
        except OSError:
            pass
        return 0

    # ---- 优雅停止 ----
    if not alive_port:
        out('  端口无响应，但进程还在 → 直接强杀 pid=%s' % pid)
        if pid and kill_pid(pid, _exe):
            out('  已强杀。')
        try:
            os.remove(LOCK)
        except OSError:
            pass
        return 0

    out('  正在请求服务优雅停止（归零高压 → 释放仪器 → 退出）…')
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(5)
        s.connect((HOST, PORT))
        # ★ 2026-10-24（P3）：若开了强制认证，shutdown 前必须先 auth。
        _sess_stop = sp_lock.read_session()
        if _sess_stop and _sess_stop.get('token'):
            s.sendall(('auth:%s\n' % _sess_stop['token']).encode('utf-8'))
        s.sendall(b'shutdown\n')
        s.settimeout(1.0)
        try:
            f = s.makefile('r', encoding='utf-8', errors='replace')
            f.readline()
        except Exception:
            pass
        try:
            s.close()
        except Exception:
            pass
    except OSError as e:
        out('  发送停止请求失败：%r → 改用强杀' % e)
        # ★ 2026-12-10（审查 P0-04）：强杀成功才算交接完成；失败必须**保留锁** ——
        #   否则新进程能拿到锁、而旧进程还握着仪器 ⇒ 两个进程同时访问硬件。
        if pid and kill_pid(pid, _exe):
            out('  已强杀 pid=%s' % pid)
            out('  ⚠ 高压可能未归零 —— 下次连上后请先「一键自检」确认。')
            try:
                os.remove(LOCK)
            except OSError:
                pass
            return 0
        out('  ✗ 强杀失败 —— 进程可能仍在运行并持有仪器')
        out('    锁已保留（%s）；请用任务管理器结束 python.exe (pid=%s) 后重跑本脚本'
            % (LOCK, pid))
        return 2

    t0 = time.time()
    while time.time() - t0 < args.wait:
        # ★ 2026-10-20：**锁文件消失 = 服务已经把仪器交出来了**，这是最可靠的信号。
        #   顺序在 spectro_daemon 的收尾里是死的：
        #     quit()（归零高压 → 释放单色仪）→ sp_lock.release() → srv.close() → 退出。
        #   所以"锁没了"必然意味着前两步已经做完，比探端口 / 探进程都稳
        #   （实测：服务已打印"已停止"并 os._exit，探进程/端口仍可能判"还活着"，
        #    于是白等满超时再强杀 —— 而强杀恰好可能打断释放过程，把 USB 留成 busy）。
        _lock_gone = not os.path.exists(LOCK)
        if _lock_gone or not (pid and pid_alive(pid)):
            out('  服务已优雅退出（耗时 %.1f 秒）✅' % (time.time() - t0))
            # ★ 2026-10-24（P0）：停止脚本看不到 daemon 的 AUX2 回读结果，
            #   不能替它宣称"已归零"（写失败时 daemon 会发 issue）。
            out('  仪器连接已释放；归零动作已执行 —— 高压以「面板表头」为准'
                '（Local 模式程序关不掉真实高压）。')
            # ★ 2026-12-10（审查 P0-05）：daemon 若在收尾时报警（任务未收尾 / quit 异常），
            #   会在根目录留一个标记文件；这里读一次并提醒。
            _warn = os.path.join(os.path.dirname(LOCK), '.spectro_exit_warn')
            if os.path.exists(_warn):
                try:
                    _txt = open(_warn, encoding='utf-8').read().strip()
                except (OSError, IOError):
                    _txt = ''
                out('  ⚠ 上次收尾有告警记录（%s）—— 请核对高压与数据尾'
                    % (_txt or '见日志'))
                try:
                    os.remove(_warn)
                except OSError:
                    pass
            try:
                os.remove(LOCK)
            except OSError:
                pass
            out('  现在可以安全地打开 LabVIEW 程序。')
            return 0
        time.sleep(1)
        if int(time.time() - t0) % 5 == 0:
            out('  等待中… %ds（进程还在收尾：归零高压 → 释放仪器）' % int(time.time() - t0))

    out('  优雅停止超时（%.0f 秒）→ 服务可能正卡在仪器访问上' % args.wait)
    if not os.path.exists(LOCK):
        # 锁已经没了 ⇒ 仪器其实已经交出来（见上面循环里的顺序说明），
        # 只是进程还没退干净。这时强杀的危害小，但不要说"高压可能未归零"吓人。
        out('  （但锁已释放 → 仪器连接已交出；归零动作已执行，仍请以面板表头为准）')
    if pid and kill_pid(pid, _exe):
        out('  已强杀 pid=%s' % pid)
        out('  ⚠ 高压可能未归零 —— 下次连上后请先「一键自检」确认。')
        try:
            os.remove(LOCK)
        except OSError:
            pass
        return 0
    # ★ 2026-12-10（审查 P0-04）：强杀失败 → 锁留着、退出码非零。
    out('  ✗ 强杀失败 —— 服务可能仍在运行并持有仪器')
    out('    锁已保留；请用任务管理器结束 python.exe (pid=%s)，'
        '确认退出后再重跑本脚本' % pid)
    return 2


if __name__ == '__main__':
    sys.exit(main())
