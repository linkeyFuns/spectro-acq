# -*- coding: utf-8 -*-
"""界面入口：`python -m spectra_ui [--root 目录] [--port 0] [--app] [--tray]`。

只起一个进程：本地回环 HTTP + 静态页 + 可选托盘图标。关掉进程就全停。

桌面版（`bin\\RUN_APP.bat`）用 `pythonw.exe` 起，参数是
`--app --tray`。这两件事必须成对出现：
  - `--app` 用 Edge/Chrome 的无边框窗口，没有地址栏，观感接近原生应用；
  - `--tray` 提供"退出"入口。pythonw 没有控制台就没有 Ctrl+C，没有托盘
    用户只能去任务管理器结束进程——那样 `finally` 里的 `shutdown()` 不会
    执行，端口和输出目录会留在半截状态。

**所有输出都走 `_say()`，不要直接 `print`/`sys.stdout.flush()`。**
pythonw 下 `sys.stdout` 是 `None`：`print()` 静默通过，而 `.flush()` 抛
`AttributeError`——后者会让程序在开窗之前就死掉，用户看到的是"双击没反应"。
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import platform
import subprocess
import sys
import threading
import time
import traceback
import webbrowser

_PLATFORM = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PLATFORM not in sys.path:
    sys.path.insert(0, _PLATFORM)

from spectra_ui import userdata                              # noqa: E402
from spectra_ui.server import make_server, url_for           # noqa: E402
from spectra_ui.session import Session                       # noqa: E402

_HERE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(_HERE, 'assets', 'app.ico')


def _say(text=''):
    """唯一输出口。没有 stdout 时落盘，绝不抛异常。"""
    line = str(text)
    if sys.stdout is not None:
        try:
            sys.stdout.write(line + '\n')
            sys.stdout.flush()
            return
        except (OSError, ValueError):
            pass
    userdata.write_log('[out] ' + line)


def _install_crash_hook():
    """未捕获异常写进启动日志。

    桌面版闪退时用户手上什么都没有：没有控制台、没有弹窗、进程也没了。
    这一条把 traceback 落盘，出问题至少能让人把日志发过来。
    """
    def hook(exc_type, exc, tb):
        text = ''.join(traceback.format_exception(exc_type, exc, tb)).strip()
        userdata.write_log('[crash] ' + text.replace('\n', '\n        '))
        _say('程序出错，详情见：%s' % userdata.log_path())
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value,
                                          a.exc_traceback)


def _single_instance():
    """同一时间只允许一个实例。

    两个进程同时跑会各自起一个服务、分到不同端口，却写同一个输出目录——
    产物互相覆盖，而界面上看不出异常。返回句柄（要一直持有）或 None。
    """
    try:
        k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    except OSError:
        return True
    k32.CreateMutexW.restype = wt.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    handle = k32.CreateMutexW(None, True, u'Local\\SpectraPlatform.Main')
    if not handle:
        return True                      # 建不出锁就当没有限制，不要因此起不来
    if ctypes.get_last_error() == 183:   # ERROR_ALREADY_EXISTS
        return None
    return handle


def _browser_candidates():
    """按优先级列出浏览器可执行文件。

    除了 Program Files 的两处，还要看 `%LOCALAPPDATA%` 下的按用户安装位置——
    **非管理员安装的 Edge 只在那儿**，漏了就会退回带地址栏的普通浏览器页，
    而那个前缀是"这不是个软件"的直接证据。
    """
    local = os.environ.get('LOCALAPPDATA') or ''
    edge = [r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
            r'C:\Program Files\Microsoft\Edge\Application\msedge.exe']
    chrome = [r'C:\Program Files\Google\Chrome\Application\chrome.exe',
              r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe']
    if local:
        edge.insert(0, os.path.join(local, r'Microsoft\Edge\Application'
                                           r'\msedge.exe'))
        chrome.insert(0, os.path.join(local, r'Google\Chrome\Application'
                                             r'\chrome.exe'))
    return edge + chrome


def _open(url, app_mode=False):
    """打开界面。返回持有的浏览器进程（拿不到就 None）。"""
    if app_mode:
        for exe in _browser_candidates():
            if os.path.isfile(exe):
                try:
                    return subprocess.Popen(
                        [exe, '--app=%s' % url, '--window-size=1500,940',
                         '--no-first-run', '--no-default-browser-check'])
                except OSError:
                    continue
    try:
        webbrowser.open(url)
    except Exception:                                   # noqa: BLE001
        pass
    return None


def _watch_browser(proc, on_gone):
    """窗口关掉就退出。

    只在**确实持有浏览器进程**时有效：Edge/Chrome 若已有实例在跑，启动命令
    会立刻返回、窗口交给原实例，此时 proc 秒退。用 1.5 秒区分这两种情况——
    它没撑过 1.5 秒，就当作"已交给现有实例"，不跟踪。
    """
    def run():
        try:
            proc.wait(timeout=1.5)
            return
        except subprocess.TimeoutExpired:
            pass
        proc.wait()
        on_gone()
    threading.Thread(target=run, daemon=True).start()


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
    ap.add_argument('--tray', action='store_true',
                    help=u'显示托盘图标（桌面版必需：它提供"退出"入口）')
    ap.add_argument('--no-browser', action='store_true', help=u'不自动打开浏览器')
    ap.add_argument('--check', type=float, default=0,
                    help=u'自检用：起服务 N 秒后自动退出（0 = 一直跑）')
    ap.add_argument('--add', nargs='+', metavar='路径', default=None,
                    help=u'启动时直接加入这些文件/目录（可拖到启动脚本图标上）')
    ap.add_argument('--run', action='store_true',
                    help=u'配合 --add：加进来的文件立即开始跑')
    ap.add_argument('--recipe', default=None,
                    help=u'配合 --run：分析类型（默认 standard_single）')
    ap.add_argument('--verbose', action='store_true', help=u'打印每条 HTTP 请求')
    # 把文件拖到启动脚本图标上时，Windows 传进来的是**裸路径**（没有开关名）。
    # 所以这里不能用 parse_args：它会把第一个路径当成位置参数直接报错退出，
    # 而 pythonw 没有控制台，用户看到的就是"双击/拖进去都没反应"。
    # 用 parse_known_args 收下多余的参数，只认"存在的路径"，其余仍按错参处理。
    args, extra = ap.parse_known_args(argv)
    strays = [x for x in extra if not str(x).startswith('-')]
    unknown = [x for x in extra if str(x).startswith('-')]
    if unknown:
        ap.error(u'无法识别的参数：%s' % ' '.join(unknown))
    dropped = list(args.add or []) + strays
    autorun = bool(args.run or strays)

    _install_crash_hook()
    # `--check` 是"起一秒就退"的自检模式：不抢单实例锁。否则只要用户开着
    # 界面，包内自检就会以 rc=3 失败——失败原因（已有实例）和自检内容毫无
    # 关系，而且看起来像"桌面版起不来"。
    lock = True if args.check > 0 else _single_instance()
    if lock is None:
        _say(u'已经有一个实例在运行，这次不再启动。')
        _say(u'（关掉托盘图标里的"退出"，或到任务管理器结束 pythonw.exe）')
        # 桌面版没有控制台，只写日志等于"什么都没发生"。尤其是把文件拖到
        # 图标上的时候：用户以为文件进去了，实际进程直接退了。
        if sys.stdout is None:
            _message_box(u'已经有一个实例在运行。\n\n'
                         u'要处理新文件，请在已打开的窗口里用「文件 → 打开文件…」；\n'
                         u'要重新开始，先右键托盘图标退出。', u'光谱后处理')
        return 3

    root = os.path.abspath(args.root or os.getcwd())
    if not os.path.isdir(root):
        _say(u'[错误] 根目录不存在：%s' % root)
        return 2
    out = os.path.abspath(args.out or os.path.join(root, '_ui_out'))

    session = Session(root, outdir=out)
    stop = threading.Event()          # 菜单「退出」与托盘「退出」共用同一个开关
    try:
        httpd, token = make_server(session, host=args.host, port=args.port,
                                   verbose=args.verbose, on_quit=stop.set)
    except OSError as e:
        _say(u'[错误] 端口无法绑定：%s' % e)
        _say(u'       若为 WSAEACCES(10013)，说明该端口落在系统保留段内。'
             u'去掉 --port 用随机分配即可；')
        _say(u'       排查命令：netsh int ipv4 show excludedportrange protocol=tcp')
        return 2

    url = url_for(httpd, token, '127.0.0.1' if args.host in ('::1',) else args.host)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    _say('')
    _say(u'  光谱后处理平台 · 本地界面 %s' % session.version())
    _say(u'  ------------------------------------------')
    _say(u'  根目录：%s' % root)
    _say(u'  输出：  %s' % out)
    _say(u'  地址：  %s' % url)
    _say('')

    # 拖到启动脚本图标上的文件。Windows 把真实路径直接给到命令行，所以这条路
    # 不需要壳、不需要上传副本——产物照样写在源文件旁边，断点续跑照样按内容
    # 哈希跳过。（**窗口内**拖放是另一回事：浏览器给的 File 对象没有路径。）
    if dropped:
        res = session.add(dropped)
        _say(u'  拖入：加入 %d 个，跳过 %d 个，未找到 %d 个'
             % (len(res['added']), len(res['skipped']), len(res['missing'])))
        if autorun and res['added']:
            names = [r.name for r in session.registry.recipes]
            recipe = args.recipe or ('standard_single' if 'standard_single' in names
                                     else (names[0] if names else 'standard_single'))
            try:
                session.start_run(res['added'], recipe)
                _say(u'  已开始运行：%s（%d 个文件）' % (recipe, len(res['added'])))
            except Exception as e:                        # noqa: BLE001
                _say(u'  [警告] 没能自动开始：%s' % (e,))

    def request_stop():
        stop.set()

    def open_ui():
        _open(url, app_mode=True)

    tray = None
    if args.tray:
        from spectra_ui import tray as _tray
        try:
            tray = _tray.Tray(
                u'光谱后处理 %s' % session.version(), ICON,
                on_open=open_ui,
                on_outdir=lambda: _open_folder(out),
                on_about=lambda: _message_box(_about_text(session, out),
                                              u'关于 光谱后处理'),
                on_quit=request_stop)
        except Exception as e:                          # noqa: BLE001
            userdata.write_log('[tray] 创建失败：%r' % (e,))
            _say(u'[警告] 托盘图标不可用（%s），改用命令行停止。' % e)

    if tray is not None:
        threading.Thread(target=lambda: tray.run(), daemon=True).start()
    elif sys.stdout is not None:
        _say(u'  关掉本窗口即停止服务。')

    if args.check <= 0 and not args.no_browser:
        proc = _open(url, app_mode=args.app)
        if proc is not None and tray is None:
            _watch_browser(proc, request_stop)

    try:
        if args.check > 0:
            time.sleep(args.check)
        else:
            while not stop.is_set():
                stop.wait(0.5)
    except KeyboardInterrupt:
        _say(u'正在停止 ...')
    finally:
        if tray is not None:
            tray.stop()
        httpd.shutdown()
        httpd.server_close()
        userdata.write_log('[exit] 服务已停止')
    return 0


def _open_folder(path):
    try:
        os.makedirs(path, exist_ok=True)
        os.startfile(path)            # noqa: S606  Windows 资源管理器
    except OSError:
        pass


def _about_text(session, out):
    return (u'光谱后处理平台 %s\n\n'
            u'Python %s · %s %s\n\n'
            u'数据目录\n%s\n\n'
            u'启动日志\n%s\n\n'
            u'输出目录\n%s\n\n'
            u'第三方组件与许可见包内 THIRD_PARTY_NOTICES.md'
            % (session.version(), platform.python_version(),
               platform.system(), platform.release(),
               userdata.app_dir(), userdata.log_path(), out))


def _message_box(text, title=u'关于'):
    """托盘菜单里的「关于」用系统弹窗，不开浏览器。

    在托盘里点"关于"却弹出一个浏览器窗口，是把自己的实现细节摊给用户看。
    """
    try:
        u32 = ctypes.WinDLL('user32')
        u32.MessageBoxW.restype = ctypes.c_int
        u32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
        u32.MessageBoxW(None, text, title, 0x00000040)   # MB_ICONINFORMATION
    except (OSError, AttributeError):
        pass


if __name__ == '__main__':
    sys.exit(main())
