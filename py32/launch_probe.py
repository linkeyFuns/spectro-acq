# -*- coding: utf-8 -*-
"""启动一个程序，监测窗口出现与退出码，用于 A/B 对照。"""
import os, sys, time, ctypes, ctypes.wintypes as wt, subprocess

user32 = ctypes.windll.user32
WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowTextW.argtypes = [wt.HWND, ctypes.c_wchar_p, ctypes.c_int]


def windows():
    rows = []

    def cb(h, l):
        n = user32.GetWindowTextLengthW(h)
        if n > 0:
            b = ctypes.create_unicode_buffer(n + 2)
            user32.GetWindowTextW(h, b, n + 1)
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            rows.append((pid.value, bool(user32.IsWindowVisible(h)), b.value))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return rows


def probe(path, label, seconds=40):
    print('=' * 74, flush=True)
    print('[%s]' % label, flush=True)
    print('  path : %s' % path, flush=True)
    if not os.path.exists(path):
        print('  >> 文件不存在，跳过', flush=True)
        return None
    base = {w[2] for w in windows()}
    try:
        p = subprocess.Popen([path], cwd=os.path.dirname(path))
    except Exception as e:
        print('  >> 启动失败: %r' % e, flush=True)
        return None
    print('  PID  : %d' % p.pid, flush=True)
    seen = set()
    rc = None
    for t in range(0, seconds, 3):
        time.sleep(3)
        alive = p.poll() is None
        for pid, vis, s in windows():
            if s not in base and s.strip() and s not in seen:
                seen.add(s)
                print('    +%2ds  %s  %s' % (t + 3, '可见' if vis else '隐藏', s[:70]), flush=True)
        if not alive:
            rc = p.poll()
            print('    +%2ds  >> 进程退出，退出码 = %d  (0x%08X)' % (t + 3, rc, rc & 0xFFFFFFFF), flush=True)
            break
    else:
        print('    >> %ds 内一直存活（视为启动成功）' % seconds, flush=True)
        # 收尾：关掉它，避免占用仪器
        try:
            p.terminate()
            time.sleep(1)
            if p.poll() is None:
                p.kill()
            print('    >> 已关闭', flush=True)
        except Exception as e:
            print('    >> 关闭失败: %r' % e, flush=True)
    print('', flush=True)
    return rc


if __name__ == '__main__':
    targets = []
    E_COPY = r'E:\LAB\寿命测量应用程序新\应用程序.exe'
    OURS = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        '现场对照', '原版exe_积分版_20170406', '应用程序.exe')
    LVDEV = r'C:\LabVIEW2011\LabVIEW.exe'
    if len(sys.argv) > 1 and sys.argv[1] == 'e':
        targets = [(E_COPY, 'E盘原版（无附加文件）')]
    elif len(sys.argv) > 1 and sys.argv[1] == 'lv':
        targets = [(LVDEV, 'LabVIEW 2011 开发环境')]
    else:
        targets = [(E_COPY, 'A: E盘原版程序（data 无附加文件）'),
                   (LVDEV, 'B: LabVIEW 2011 开发环境')]
    for path, label in targets:
        probe(path, label)
