# -*- coding: utf-8 -*-
"""本地回环 HTTP 服务：路由查表 + token 校验 + 静态资源。

只绑 `127.0.0.1`，端口默认 0（系统分配）。为什么不用固定端口：本机 Hyper-V/WSL2
会动态保留端口段，固定端口 `bind()` 会抛 `WSAEACCES(10013)`；随机分配必然落在
保留段之外，启动成功率是 100%。

安全边界三条：
  1. token（每次启动随机）挡住本机其它网页/程序对本服务的调用；
  2. `--root` 子树 + realpath 校验挡住目录穿越；
  3. Host 头只认回环，挡 DNS rebinding。
"""
import csv
import hmac
import json
import mimetypes
import os
import secrets
import subprocess
import sys
import traceback
from urllib.parse import parse_qs, quote, urlparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import browse
from .session import Busy

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
MAX_BODY = 1 << 20
CSV_ROWS = 400

MIME = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.png': 'image/png',
    '.ico': 'image/x-icon',
    '.pdf': 'application/pdf',
    '.csv': 'text/csv; charset=utf-8',
    '.md': 'text/markdown; charset=utf-8',
    '.json': 'application/json; charset=utf-8',
    '.svg': 'image/svg+xml',
}


def _ctype(path):
    return MIME.get(os.path.splitext(path)[1].lower()) or \
        mimetypes.guess_type(path)[0] or 'application/octet-stream'


class Handler(BaseHTTPRequestHandler):
    server_version = 'spectra-ui'
    protocol_version = 'HTTP/1.1'
    session = None
    token = ''
    routes = {}
    verbose = False

    # ------------------------------------------------------------ 基础设施

    def log_message(self, fmt, *args):        # noqa: A003
        if self.verbose:
            sys.stderr.write('[ui] %s\n' % (fmt % args))

    def _authorized(self, qs):
        got = self.headers.get('X-Token') or (qs.get('t') or [''])[0]
        if not got:
            return False
        return hmac.compare_digest(str(got), self.token)

    def _host_ok(self):
        host = (self.headers.get('Host') or '').split(':')[0].strip('[]').lower()
        return host in ('127.0.0.1', 'localhost', '::1')

    def _body(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            return {}
        if n <= 0:
            return {}
        if n > MAX_BODY:
            raise ValueError('请求体过大')
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise ValueError('请求体不是合法 JSON')
        return data if isinstance(data, dict) else {}

    def _send(self, data, ctype, code=200, cache='no-store', extra=None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self._send(data, 'application/json; charset=utf-8', code)

    def _file(self, path, download=False):
        with open(path, 'rb') as f:
            data = f.read()
        extra = []
        if download:
            name = os.path.basename(path)
            ascii_name = name.encode('ascii', 'replace').decode('ascii')
            extra.append(('Content-Disposition',
                          "attachment; filename=\"%s\"; filename*=UTF-8''%s"
                          % (ascii_name.replace('"', ''), quote(name))))
        self._send(data, _ctype(path),
                   extra=extra,
                   cache='private, max-age=300' if not download else 'no-store')

    # ------------------------------------------------------------ 分发

    def do_GET(self):
        self._dispatch('GET')

    def do_POST(self):
        self._dispatch('POST')

    def _dispatch(self, method):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if not self._host_ok():
            return self._json({'error': 'host not allowed'}, 403)
        if not self._authorized(qs):
            # 不给前端留"页面上能看出为什么"的余地：token 错就是错
            return self._json({'error': 'bad or missing token'}, 403)
        fn = self.routes.get((method, parsed.path))
        if fn is None:
            return self._json({'error': 'not found', 'path': parsed.path}, 404)
        try:
            fn(self, qs)
        except Busy as e:
            self._json({'error': str(e), 'busy': True}, 409)
        except PermissionError as e:
            self._json({'error': str(e)}, 403)
        except FileNotFoundError as e:
            self._json({'error': str(e)}, 404)
        except (ValueError, KeyError) as e:
            self._json({'error': str(e)}, 400)
        except Exception as e:                      # noqa: BLE001
            traceback.print_exc()
            self._json({'error': '%s: %s' % (type(e).__name__, e)}, 500)


# ---------------------------------------------------------------- 路由实现

def _index(h, qs):
    path = os.path.join(STATIC_DIR, 'index.html')
    with open(path, 'r', encoding='utf-8') as f:
        html = f.read()
    html = html.replace('__TOKEN__', h.token).replace(
        '__VERSION__', h.session.version())
    h._send(html.encode('utf-8'), 'text/html; charset=utf-8')


def _static(name):
    def handler(h, qs):
        path = os.path.join(STATIC_DIR, name)
        if not os.path.isfile(path):
            raise FileNotFoundError('%s 缺失（发布包不完整）' % name)
        h._file(path)
    return handler


def _favicon(h, qs):
    """浏览器窗口的图标。

    没有这一条时，`--app` 打开的窗口在任务栏上显示的是 Edge 的图标——
    用户一眼就能看出"这是套了个壳的网页"。给了 favicon，Edge 会用它当
    窗口/任务栏图标，配合 exe 的 .ico 才是同一套视觉身份。
    """
    path = os.path.join(os.path.dirname(STATIC_DIR), 'assets', 'app.ico')
    if not os.path.isfile(path):
        raise FileNotFoundError('app.ico 缺失（发布包不完整）')
    h._file(path)


def _state(h, qs):
    h._json(h.session.snapshot())


def _about(h, qs):
    h._json(h.session.about())


def _log(h, qs):
    """日志全量。抽屉的「日志」页签按需拉，不进 2.5 秒轮询链。"""
    h._json({'entries': h.session.log_entries()})


def _pick(h, qs):
    """弹系统原生对话框，返回真实路径。

    这一条把"选文件"从"在网页里模拟一个文件管理器"换回"用系统对话框"。
    `session.add` 本来就认目录（递归展开），所以选文件夹只需要把目录交回去。

    三种无结果必须分开报（cancelled / unsupported / error）：界面能否正确
    回退到页内浏览，全看这三个字段分不分得清。
    """
    from . import winpick
    body = h._body()
    h._json(winpick.pick(
        kind=(body.get('kind') or 'file'),
        multi=body.get('multi', True) is not False,
        title=body.get('title') or None,
        initial=body.get('initial') or None))


def _quit(h, qs):
    """退出程序（菜单「文件 → 退出」）。

    先把响应写回去再停服务：反过来的话浏览器只能看到连接被断开，而界面上
    没有任何一行字告诉用户"程序已经退出了"。
    """
    fn = getattr(h.server, 'on_quit', None)
    h._json({'stopping': fn is not None})
    if fn is not None:
        fn()


def _browse(h, qs):
    target = (qs.get('dir') or [None])[0]
    show_all = (qs.get('all') or ['0'])[0] in ('1', 'true', 'yes')
    h._json(h.session.browse(target, show_all))


def _objects(h, qs):
    path = (qs.get('path') or [''])[0]
    if not path:
        raise ValueError('缺少 path')
    h._json(h.session.objects(path))


def _preview(h, qs):
    path = (qs.get('path') or [''])[0]
    if not path:
        raise ValueError('缺少 path')
    idx = int((qs.get('i') or ['0'])[0] or 0)
    style = (qs.get('style') or [None])[0]
    out = h.session.preview(path, idx, style)
    h._file(out)


def _allowed(session, path):
    real = os.path.realpath(path or '')
    if not real:
        return None
    if browse.inside(real, session.outdir):
        return real
    raise PermissionError('只允许访问输出目录内的产物')


def _csv(h, qs):
    path = _allowed(h.session, (qs.get('p') or [''])[0])
    if not path or not os.path.isfile(path):
        raise FileNotFoundError('文件不存在')
    with open(path, 'r', encoding='utf-8-sig', errors='replace', newline='') as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            raise ValueError('空表')
        rows, total = [], 0
        for row in reader:
            total += 1
            if len(rows) < CSV_ROWS:
                rows.append(row)
    width = max([len(header)] + [len(r) for r in rows]) if rows else len(header)
    header = header + [''] * (width - len(header))
    rows = [r + [''] * (width - len(r)) for r in rows]
    h._json({'columns': header, 'rows': rows, 'total': total,
             'truncated': total > len(rows)})


def _file_route(h, qs):
    path = _allowed(h.session, (qs.get('p') or [''])[0])
    if not path or not os.path.isfile(path):
        raise FileNotFoundError('文件不存在')
    h._file(path, download=(qs.get('dl') or ['0'])[0] in ('1', 'true'))


def _row(h, qs):
    h._json(h.session.row(int((qs.get('i') or ['0'])[0] or 0)))


def _reveal(h, qs):
    """在资源管理器里定位产物。只对本服务输出目录内的路径生效。"""
    body = h._body()
    path = _allowed(h.session, body.get('p'))
    if not path or not os.path.exists(path):
        raise FileNotFoundError('产物不存在')
    target = path if os.path.isdir(path) else os.path.dirname(path)
    try:
        if hasattr(os, 'startfile'):
            os.startfile(target)                    # noqa: S606  (Windows 本地应用)
        else:
            subprocess.Popen(['xdg-open', target])
    except OSError as e:
        raise ValueError('打不开资源管理器：%s' % e)
    h._json({'opened': target})


def _open_path(session, what):
    """把"打开某个东西"翻成 `(路径, 是不是目录)`。

    只认白名单里的几个名字，不接受前端传任意路径——`/api/reveal` 已经有
    "只许输出目录内"的限制，这里再开一个能打开任意文件的口子就没意义了。
    """
    if what == 'outdir':
        return session.outdir, True
    if what == 'root':
        return session.root, True
    if what == 'manual':
        here = os.path.dirname(STATIC_DIR)
        for name in ('START_HERE.md', os.path.join('docs', '快速上手.md')):
            p = os.path.join(os.path.dirname(here), name)
            if os.path.isfile(p):
                return p, False
        raise FileNotFoundError('手册文件不在包里（开发树里是 docs/快速上手.md）')
    if what == 'log':
        from . import userdata
        return userdata.log_path(), False
    if what == 'appdir':
        from . import userdata
        return userdata.app_dir(), True
    raise ValueError('不认识的打开目标：%s' % what)


def _open(h, qs):
    body = h._body()
    path, is_dir = _open_path(h.session, body.get('what'))
    try:
        if is_dir:
            os.makedirs(path, exist_ok=True)
        elif not os.path.exists(path):
            raise FileNotFoundError('文件不存在：%s' % path)
        if hasattr(os, 'startfile'):
            os.startfile(path)                    # noqa: S606  (Windows 本地应用)
        else:
            subprocess.Popen(['xdg-open', path])
    except OSError as e:
        raise ValueError('打不开：%s' % e)
    h._json({'opened': path})


def _add(h, qs):
    body = h._body()
    items = body.get('paths')
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, list) or not items:
        raise ValueError('缺少 paths')
    h._json(h.session.add(items[:2000]))


def _remove(h, qs):
    body = h._body()
    h._json(h.session.remove(body.get('path')))


def _clear(h, qs):
    h._json(h.session.clear())


def _run(h, qs):
    body = h._body()
    paths = body.get('paths')
    if not isinstance(paths, list) or not paths:
        raise ValueError('没有选中任何文件')
    job = h.session.start_run(
        paths,
        body.get('recipe') or 'standard_single',
        body.get('style'),
        workers=body.get('workers') or 1,
        plot=body.get('plot', True) is not False,
        measure=body.get('measure') or None)
    h._json({'job': job})


def _cancel(h, qs):
    h._json(h.session.cancel())


ROUTES = {
    ('GET', '/'): _index,
    ('GET', '/favicon.ico'): _favicon,
    ('GET', '/app.css'): _static('app.css'),
    ('GET', '/icons.js'): _static('icons.js'),
    ('GET', '/app.js'): _static('app.js'),
    ('GET', '/api/state'): _state,
    ('GET', '/api/about'): _about,
    ('GET', '/api/log'): _log,
    ('GET', '/api/browse'): _browse,
    ('GET', '/api/objects'): _objects,
    ('GET', '/api/preview'): _preview,
    ('GET', '/api/csv'): _csv,
    ('GET', '/api/row'): _row,
    ('GET', '/file'): _file_route,
    ('POST', '/api/add'): _add,
    ('POST', '/api/remove'): _remove,
    ('POST', '/api/clear'): _clear,
    ('POST', '/api/run'): _run,
    ('POST', '/api/cancel'): _cancel,
    ('POST', '/api/reveal'): _reveal,
    ('POST', '/api/pick'): _pick,
    ('POST', '/api/open'): _open,
    ('POST', '/api/quit'): _quit,
}


class _Server(ThreadingHTTPServer):
    daemon_threads = True


def make_server(session, host='127.0.0.1', port=0, verbose=False, on_quit=None):
    if host not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('只允许绑定回环地址；远程访问不在设计范围内')
    token = secrets.token_urlsafe(18)
    cls = type('BoundHandler', (Handler,), {
        'session': session, 'token': token, 'routes': ROUTES, 'verbose': verbose,
    })
    httpd = _Server((host, int(port)), cls)
    httpd.on_quit = on_quit
    return httpd, token


def url_for(httpd, token, host='127.0.0.1'):
    return 'http://%s:%d/?t=%s' % (host, httpd.server_address[1], token)
