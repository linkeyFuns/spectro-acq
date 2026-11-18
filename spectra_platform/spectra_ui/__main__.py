# -*- coding: utf-8 -*-
"""界面入口：`python -m spectra_ui [--root 目录] [--port 0] [--app]`。

只起一个进程：本地回环 HTTP + 静态页。关掉这个窗口就全停。
"""
import argparse
import os
import subprocess
import sys
import threading
import time
import webbrowser

_PLATFORM = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PLATFORM not in sys.path:
    sys.path.insert(0, _PLATFORM)

from spectra_ui.server import make_server, url_for        # noqa: E402
from spectra_ui.session import Session                    # noqa: E402

_EDGE = [
    r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
    r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
]
_CHROME = [
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
]


def _open(url, app_mode=False):
    if app_mode:
        for exe in _EDGE + _CHROME:
            if os.path.isfile(exe):
                try:
                    subprocess.Popen([exe, '--app=%s' % url,
                                      '--window-size=1500,940',
                                      '--no-first-run', '--no-default-browser-check'])
                    return True
                except OSError:
                    pass
    try:
        return webbrowser.open(url)
    except Exception:                                   # noqa: BLE001
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(prog='spectra_ui', description=u'光谱后处理平台 · 本地界面')
    ap.add_argument('--root', default=None,
                    help=u'允许浏览的根目录（默认当前目录）')
    ap.add_argument('--out', default=None,
                    help=u'输出目录（默认 <root>/_ui_out）')
    ap.add_argument('--port', type=int, default=0,
                    help=u'端口（默认 0 = 系统分配；固定端口可能撞上系统保留段）')
    ap.add_argument('--host', default='127.0.0.1',
                    help=u'只允许回环地址')
    ap.add_argument('--app', action='store_true',
                    help=u'用 Edge/Chrome 的无边框窗口打开（观感接近原生应用）')
    ap.add_argument('--no-browser', action='store_true', help=u'不自动打开浏览器')
    ap.add_argument('--verbose', action='store_true', help=u'打印每条 HTTP 请求')
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root or os.getcwd())
    if not os.path.isdir(root):
        print(u'[错误] 根目录不存在：%s' % root)
        return 2
    out = os.path.abspath(args.out or os.path.join(root, '_ui_out'))

    session = Session(root, outdir=out)
    try:
        httpd, token = make_server(session, host=args.host, port=args.port,
                                   verbose=args.verbose)
    except OSError as e:
        print(u'[错误] 端口无法绑定：%s' % e)
        print(u'       若为 WSAEACCES(10013)，说明该端口落在系统保留段内。'
              u'去掉 --port 用随机分配即可；')
        print(u'       排查命令：netsh int ipv4 show excludedportrange protocol=tcp')
        return 2

    url = url_for(httpd, token, '127.0.0.1' if args.host in ('::1',) else args.host)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    print(u'')
    print(u'  光谱后处理平台 · 本地界面 %s' % session.version())
    print(u'  ------------------------------------------')
    print(u'  根目录：%s' % root)
    print(u'  输出：  %s' % out)
    print(u'  地址：  %s' % url)
    print(u'')
    print(u'  只监听回环地址；token 每次启动随机。关掉本窗口即停止服务。')
    print(u'')
    # 显式 flush：输出被重定向（启动器/日志）时也能立刻看到地址，
    # 否则块缓冲会把这一屏憋到进程结束——那就等于没有提示。
    sys.stdout.flush()
    if not args.no_browser:
        _open(url, app_mode=args.app)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print(u'正在停止 ...')
    finally:
        httpd.shutdown()
        httpd.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
