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
HOST = '127.0.0.1'
PORT = 47653
LOCK = os.path.join(BASE, '.spectro_lock.json')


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


def kill_pid(pid):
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
    ap.add_argument('--wait', type=float, default=25.0, help='优雅停止的等待秒数')
    args = ap.parse_args()

    lock = read_lock()
    pid = lock.get('pid') if lock else None
    owner = lock.get('owner') if lock else None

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
        if pid and kill_pid(pid):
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
        if pid and kill_pid(pid):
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
        if pid and kill_pid(pid):
            out('  已强杀 pid=%s' % pid)
        try:
            os.remove(LOCK)
        except OSError:
            pass
        return 0

    t0 = time.time()
    while time.time() - t0 < args.wait:
        if not port_alive(1) and not (pid and pid_alive(pid)):
            out('  服务已优雅退出（耗时 %.1f 秒）✅' % (time.time() - t0))
            out('  仪器连接已释放，高压已归零。')
            try:
                os.remove(LOCK)
            except OSError:
                pass
            out('  现在可以安全地打开 LabVIEW 程序。')
            return 0
        time.sleep(1)
        if int(time.time() - t0) % 5 == 0:
            out('  等待中… %ds' % int(time.time() - t0))

    out('  优雅停止超时（%.0f 秒）→ 服务可能正卡在仪器访问上' % args.wait)
    if pid and kill_pid(pid):
        out('  已强杀 pid=%s' % pid)
        out('  ⚠ 高压可能未归零 —— 下次连上后请先「一键自检」确认。')
    else:
        out('  强杀失败，请用任务管理器结束 python.exe（pid=%s）' % pid)
    try:
        os.remove(LOCK)
    except OSError:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
