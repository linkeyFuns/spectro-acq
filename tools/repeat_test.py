# -*- coding: utf-8 -*-
"""SR430 + Shamrock 重复性测试（诊断"峰强为何在不同扫描间差几倍"）

背景
----
2026-09-27 四档步长扫描（600-700 nm）发现：660 nm 主峰在 0.5 nm 扫描里只有
5496 cps，而在 1 nm 扫描里是 16901 cps（差 3.1 倍）；但同一对扫描里
673 nm（12581 vs 11355）和 687 nm（8674 vs 7230）只差 10%。

⇒ 不是"光源随时间漂移"（否则 673/687 也该变），而是**特定波长点的测量不可复现**。
   两种可能：① 光源/探测本身有慢波动；② 单色仪波长定位不可重复（峰很窄，偏 0.5 nm
   强度就差几倍）。本工具把这两者分开。

两个模式
--------
A（默认）固定波长重复：波长不动，连采 N 次。
    → 若 CV < 2%：计数链路（光源+PMT+SR430）稳定 ⇒ 问题在波长定位
    → 若 CV > 5%：计数链路本身不稳 ⇒ 先查光源/高压

B（--pingpong）往复定位：在 WL 与 WL2 之间来回移动，每次从远处"回到 WL"再测。
    → 若回到 WL 的值 CV 小：定位可重复
    → 若 CV 大：波长定位/机械回差有问题（这正是 660 nm 异常的最可能原因）

用法
----
    py32\\python.exe tools\\repeat_test.py                 （固定波长，默认 20 次）
    py32\\python.exe tools\\repeat_test.py 30              （30 次）
    py32\\python.exe tools\\repeat_test.py --wl=660        （先移到 660 再测）
    py32\\python.exe tools\\repeat_test.py --pingpong=650  （在 660 与 650 之间往复）

⚠️ 前提：常驻服务在跑、PMT 高压已在工作点、光路稳定。
"""
import argparse
import json
import os
import socket
import statistics
import sys
import time

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'py32'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sp_proto  # noqa: E402  通道 HOST/PORT 单源
import sp_lock  # noqa: E402  rc58：默认强制认证

HOST = sp_proto.HOST
PORT = sp_proto.PORT


class Client(object):
    def __init__(self, host=HOST, port=PORT):
        self.s = socket.create_connection((host, port), timeout=20)
        sp_lock.send_auth(self.s)              # rc58：默认强制认证
        self.s.settimeout(1.0)
        self.buf = bytearray()

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass

    def _read_line(self):
        while True:
            i = self.buf.find(b'\n')
            if i >= 0:
                line = bytes(self.buf[:i])
                del self.buf[:i + 1]
                return line.decode('utf-8', 'replace').strip()
            try:
                chunk = self.s.recv(4096)
            except socket.timeout:
                return None
            if not chunk:
                return None
            self.buf.extend(chunk)

    def cmd(self, text, hard_timeout=120.0):
        """发一条命令，收事件直到 cmd_end / timeout。返回事件列表。"""
        self.s.sendall((text + '\n').encode('utf-8'))
        evs, t0 = [], time.time()
        while time.time() - t0 < hard_timeout:
            line = self._read_line()
            if line is None:
                continue
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get('t') == 'cmd_end':
                break
            evs.append(ev)
        return evs


def once(client):
    """单次采集，返回 (cps, total, peak_bin) 或 None。"""
    for ev in client.cmd('once'):
        if ev.get('t') == 'sample':
            return (float(ev.get('cps', 0)), int(ev.get('total', 0)),
                    int(ev.get('peak_bin', 0)))
    return None


def move(client, wl):
    client.cmd('optics:wl=%.2f' % wl)
    time.sleep(1.2)          # 等机械稳定（实测 settle 0.9 s，这里留余量）


def stats(vals):
    n = len(vals)
    m = statistics.mean(vals)
    sd = statistics.pstdev(vals) if n > 1 else 0.0
    cv = (sd / m * 100.0) if m else 0.0
    return m, sd, cv, min(vals), max(vals)


def verdict(cv):
    if cv < 2.0:
        return '稳定（CV<2%，计数链路可复现）'
    if cv < 5.0:
        return '基本稳定（CV 2~5%，接近计数统计极限）'
    if cv < 15.0:
        return '偏大（CV 5~15%）→ 需关注'
    return '不稳定（CV>15%）→ 存在系统性问题'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('n', nargs='?', type=int, default=20, help='重复次数（默认 20）')
    ap.add_argument('--wl', type=float, default=None, help='先移动到该波长再测')
    ap.add_argument('--pingpong', type=float, default=None,
                    help='往复模式：在 --wl 与该波长之间来回移动')
    a = ap.parse_args()

    print('=' * 68)
    print(' SR430 + Shamrock 重复性测试   %s' % time.strftime('%Y-%m-%d %H:%M:%S'))
    print('=' * 68)

    c = Client()
    try:
        # 连接确认
        evs = c.cmd('status')
        st = next((e for e in evs if e.get('t') == 'status'), None)
        if st:
            print('  连接: SR430=%s 单色仪=%s 高压=%.0f V'
                  % (st.get('sr430'), st.get('sham'), st.get('hv', 0)))
        if a.wl is not None:
            print('  移到 %.1f nm …' % a.wl)
            move(c, a.wl)

        vals, raw = [], []
        if a.pingpong is not None:
            other = a.pingpong
            base = a.wl if a.wl is not None else other
            print('  模式 B（往复定位）：%.1f nm ←→ %.1f nm，%d 轮' % (base, other, a.n))
            print()
            print('  %-4s %10s %10s %10s' % ('轮', '回到基准(cps)', '远端(cps)', '基准/远端'))
            for i in range(a.n):
                move(c, other)
                far = once(c)
                move(c, base)
                near = once(c)
                if near and far:
                    vals.append(near[0])
                    raw.append((near[0], far[0]))
                    print('  %-4d %10.0f %10.0f %10.2f'
                          % (i + 1, near[0], far[0],
                             (near[0] / far[0]) if far[0] else 0))
                else:
                    print('  %-4d  读数失败' % (i + 1))
        else:
            print('  模式 A（固定波长重复）：连采 %d 次（波长不动）' % a.n)
            print()
            print('  %-4s %10s %10s' % ('次', 'cps', '总计数'))
            for i in range(a.n):
                r = once(c)
                if r:
                    vals.append(r[0])
                    print('  %-4d %10.0f %10d' % (i + 1, r[0], r[1]))
                else:
                    print('  %-4d  读数失败' % (i + 1))

        print()
        if len(vals) >= 2:
            m, sd, cv, lo, hi = stats(vals)
            print('-' * 68)
            print('  n=%d   均值 %.0f cps   标准差 %.0f   变异系数 CV %.2f%%'
                  % (len(vals), m, sd, cv))
            print('  最小 %.0f   最大 %.0f   极差/均值 %.1f%%'
                  % (lo, hi, (hi - lo) / m * 100 if m else 0))
            print('  判定：%s' % verdict(cv))
            print('-' * 68)
            if a.pingpong is None:
                print('  提示：模式 A 只测"计数链路"稳定性。若这里 CV 很小，')
                print('        而扫描时同一波长的峰强仍忽高忽低 ⇒ 问题在【波长定位】，')
                print('        请再跑一次 --pingpong 模式确认。')
            else:
                print('  提示：模式 B 测的是"从另一端回到基准波长"的复现性。')
                print('        CV 大 ⇒ 波长定位/机械回差，需要用更小步长或双向逼近修正。')
        else:
            print('  有效样本不足，无法统计。')
    finally:
        c.close()
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('\n已中断')
        sys.exit(1)
