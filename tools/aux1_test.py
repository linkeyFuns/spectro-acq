# -*- coding: utf-8 -*-
"""AUX1 电平测试 —— 用万用表量 SR430 后面板 AUX1 有没有 ±5 V 跳变。

用途
----
排查"开了高压却一点计数都没有"时，判断触发源最后一环通不通：

    本机触发 = SR430 自己的 AUX1 输出（后面板）──BNC 短线──► TRIGGER（前面板），
    程序靠 AUX1 的电平跳变制造触发边沿。如果 SR430 收不到触发（SCAN? 一直是 0），
    就要回答一个问题：**AUX1 到底有没有真的输出跳变？**

    注意：软件读回的 `AUX1?` 只是"设定值"，**不代表物理输出**。所以本工具让
    AUX1 每 3 秒翻一次（+5 V ↔ −5 V），每个电平保持 3 秒，默认测 40 秒，
    给数字万用表足够的采样 / 自动量程时间。

用法
----
双击 RUN_AUX1_TEST.bat（默认 40 秒），或指定时长（秒）：

    py32\\python.exe -u tools\\aux1_test.py 60     （测 60 秒）

量法（万用表 DC 20 V 档）：
    黑笔 → AUX1 BNC 的外壳（地）
    红笔 → AUX1 BNC 的芯线（输出）

判读：
    表针随 ±5 V 跳  → AUX1 输出正常 ⇒ 问题在那根 BNC 短线 / TRIGGER 接口 / 多源并接
    表针一直不动    → AUX1 输出坏（或 SR430 没连上 / GPIB 没通）

前提：常驻服务在跑，**且已重启过**（`aux1test` 是 2026-09-27 新增命令，旧 daemon 不认）。
"""
import json
import os
import socket
import sys
import time

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'py32'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_proto  # noqa: E402  通道 HOST/PORT 单源
import sp_lock  # noqa: E402  rc58：默认强制认证

HOST = sp_proto.HOST
PORT = sp_proto.PORT


def main():
    secs = 40.0
    if len(sys.argv) > 1:
        try:
            secs = max(5.0, float(sys.argv[1]))
        except ValueError:
            secs = 40.0

    print('=' * 64)
    print('AUX1 电平测试（万用表量 SR430 后面板 AUX1，约 %.0f 秒）' % secs)
    print('=' * 64)
    print()
    print('先把万用表打到 DC 20 V 档：')
    print('   黑笔 → BNC 外壳（地）')
    print('   红笔 → BNC 芯线（AUX1 输出）')
    print()

    print('正在连接常驻服务…')
    try:
        s = socket.create_connection((HOST, PORT), timeout=5)
    except OSError as e:
        print('✗ 连不上常驻服务（%s:%d）：%r' % (HOST, PORT, e))
        print('  先双击 RUN_SPECTRO_GUI.bat 把服务拉起来。')
        return 2
    s.settimeout(1.0)
    sp_lock.send_auth(s)                       # rc58：默认强制认证
    s.sendall(('aux1test:%g\n' % secs).encode('utf-8'))
    print('已发 aux1test:%g 命令 —— AUX1 每 3 秒翻一次（+5 V ↔ −5 V），'
          '每个电平保持 3 秒。\n' % secs)

    buf = bytearray()
    t0 = time.time()
    deadline = t0 + secs + 30.0
    saw_unknown = False
    finished = False
    try:
        while time.time() < deadline and not finished:
            try:
                chunk = s.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            buf.extend(chunk)
            while True:
                i = buf.find(b'\n')
                if i < 0:
                    break
                line = bytes(buf[:i]).decode('utf-8', 'replace').strip()
                del buf[:i + 1]
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    print('   %s' % line)
                    continue
                t = ev.get('t')
                msg = ev.get('msg', '')
                if '未知命令' in msg:
                    saw_unknown = True
                if t == 'issue':
                    print('   ⚠ %s' % msg)
                elif t == 'log':
                    print('   %s' % msg)
                elif t == 'cmd_end':
                    finished = True
                    break
    except KeyboardInterrupt:
        print('\n(中断)')
    finally:
        try:
            s.sendall(b'quit\n')
        except Exception:
            pass
        s.close()

    print()
    if saw_unknown:
        print('=' * 64)
        print('✗ 服务端不认识 aux1test —— 说明常驻服务还是旧代码。')
        print('  先重启再跑：')
        print('    STOP_SPECTRO_DAEMON.bat   →   START_SPECTRO_DAEMON.bat')
        print('=' * 64)
        return 3

    print('=' * 64)
    print('判读（以万用表为准，屏幕上的"读回"只是设定值，不算数）：')
    print('  表针随 ±5 V 跳   → AUX1 输出正常，问题在那根 BNC 短线 / TRIGGER 接口')
    print('  表针一直不动     → AUX1 输出坏（或 SR430 没连上 / GPIB 没通）')
    print('=' * 64)
    return 0


if __name__ == '__main__':
    sys.exit(main())
