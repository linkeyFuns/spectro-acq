# -*- coding: utf-8 -*-
"""P16 验收：桌面化外壳（系统对话框 / 菜单 / 底部抽屉 / 退出）。

这一轮改的全是"界面上看得见、但自动化测试最容易漏"的东西：一个 `ctypes`
结构体、一张菜单、一条抽屉、一个退出动作。它们出错的方式高度一致——
**不抛异常，只是没反应**，所以判据必须打在"真的发生了"上：

**A 结构与纯函数**：`OPENFILENAMEW` / `BROWSEINFOW` 的字节数必须等于 SDK
    的已知值。少写一个字段时 `GetOpenFileNameW` 返回 0、`CommDlgExtendedError()`
    也返回 0，而 0 恰好表示"用户取消"——不验尺寸就永远发现不了。

**B 真弹**：开一个子线程调对话框，主线程枚举本进程的 `#32770` 顶层窗口，
    出现即证明 API 被正确调用；再 `WM_CLOSE` 掉，验返回值是 `cancelled`。
    不靠人点，也不需要看图。`--no-dialog` 可跳过这一组。

**C 路由**：`/api/log`、`/api/open`、`/api/quit` 的行为。其中 `/api/quit`
    用假事件验证"只置位、不真退"，避免把测试自己的服务停掉。

**D 前端静态对账**：`app.js` 里每一个 `$('#id')` 必须在 `index.html` 里存在。
    这条是补一次真实的翻车：改版面时把右栏的 `#job` 删了，`renderJob` 拿
    null 抛异常 → 整个 `render()` 中断 → 中间区和抽屉永远是空的，而页面上
    只有一个 6px 红点。静态对账能在一秒内指出是哪个 id。
    同时核对菜单动作表与 `data-act`、图标定义、零外链。

**E 版面不变量**：右栏 `#pane-result` 已并入抽屉，`#summary` / `#ledger`
    必须落在 `#drawer` 里——否则"预览区变大"这件事会悄悄回退。

用法：
    python poc/p16_desktop_acceptance.py            # 含真弹（会闪两个对话框）
    python poc/p16_desktop_acceptance.py --no-dialog
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PLATFORM = os.path.dirname(HERE)
sys.path.insert(0, PLATFORM)

from spectra_ui import winpick as W                            # noqa: E402
from spectra_ui.server import make_server, ROUTES              # noqa: E402
from spectra_ui.session import Session                         # noqa: E402

STATIC = os.path.join(PLATFORM, 'spectra_ui', 'static')
ROWS = []


def check(name, ok, detail=''):
    ROWS.append({'name': name, 'ok': bool(ok), 'detail': str(detail)[:400]})
    print(u'[%s] %-44s %s' % (u'PASS' if ok else u'FAIL', name, detail))
    return ok


def note(name, detail=''):
    ROWS.append({'name': name, 'ok': True, 'detail': str(detail)[:400],
                 'record_only': True})
    print(u'[ .. ] %-44s %s' % (name, detail))


# ---------------------------------------------------------------- A 结构与纯函数

def part_a():
    print(u'\n--- A 结构体与纯函数 ---')
    check(u'A1 对话框结构大小与 SDK 一致',
          (ctypes.sizeof(W._OPENFILENAMEW), ctypes.sizeof(W._BROWSEINFOW))
          == W._EXPECTED[ctypes.sizeof(ctypes.c_void_p)],
          u'OPENFILENAMEW=%d BROWSEINFOW=%d'
          % (ctypes.sizeof(W._OPENFILENAMEW), ctypes.sizeof(W._BROWSEINFOW)))
    try:
        W._check_sizes()
        check(u'A2 _check_sizes 不抛', True, u'指针宽度 %d'
              % ctypes.sizeof(ctypes.c_void_p))
    except Exception as e:                              # noqa: BLE001
        check(u'A2 _check_sizes 不抛', False, repr(e))

    cases = [
        (u'D:\\d\\a.csv', [u'D:\\d\\a.csv']),
        (u'D:\\d\x00a.csv\x00b.csv\x00', [u'D:\\d\\a.csv', u'D:\\d\\b.csv']),
        (u'\x00\x00', []),
        (u'', []),
        (u'D:\\d\x00', [u'D:\\d']),
    ]
    bad = [(r, W.parse_multi(r), e) for r, e in cases if W.parse_multi(r) != e]
    check(u'A3 多选缓冲解析（5 例）', not bad, repr(bad) if bad else u'单选/多选/空/尾随分隔符')
    check(u'A4 文件类型过滤串已正确终止',
          W.FILTER.endswith(u'\x00\x00') and W.FILTER.count(u'\x00') == 5,
          u'NUL 数 %d' % W.FILTER.count(u'\x00'))


# ---------------------------------------------------------------- B 真弹

def _enum_dialogs(pid):
    found = []
    u32 = ctypes.WinDLL('user32', use_last_error=True)
    u32.GetWindowThreadProcessId.restype = wt.DWORD
    u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    u32.GetClassNameW.restype = ctypes.c_int
    u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    u32.IsWindowVisible.restype = wt.BOOL
    u32.IsWindowVisible.argtypes = [wt.HWND]

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        p = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid:
            cls = ctypes.create_unicode_buffer(64)
            u32.GetClassNameW(hwnd, cls, 64)
            if cls.value == '#32770' and u32.IsWindowVisible(hwnd):
                found.append(int(hwnd))
        return True

    u32.EnumWindows(cb, 0)
    return found


def _pop_and_cancel(kind, title, timeout=8.0):
    """弹一次对话框，等它可见，再关掉。返回 (是否出现, 返回值)。"""
    box = {}
    pid = os.getpid()

    def work():
        box['r'] = W.pick(kind=kind, multi=True, title=title)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    deadline = time.time() + timeout
    hwnd = 0
    while time.time() < deadline:
        wins = _enum_dialogs(pid)
        if wins:
            hwnd = wins[0]
            break
        if not t.is_alive():
            break
        time.sleep(0.12)
    if not hwnd:
        t.join(timeout=1)
        return False, box.get('r')

    u32 = ctypes.WinDLL('user32', use_last_error=True)
    u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    time.sleep(0.35)
    u32.PostMessageW(hwnd, 0x0010, 0, 0)          # WM_CLOSE = 取消
    t.join(timeout=8)
    return True, box.get('r')


def part_b():
    print(u'\n--- B 真弹（会闪一下窗口，1 秒内自动关掉）---')
    if not W.IS_WIN:
        note(u'B 非 Windows，跳过', sys.platform)
        return
    for kind, title, label in ((u'file', 'P16-FILE', u'B1 文件对话框'),
                               (u'dir', 'P16-DIR', u'B2 文件夹对话框')):
        appeared, r = _pop_and_cancel(kind, title)
        ok = appeared and (r or {}).get('cancelled') is True \
            and (r or {}).get('paths') == [] and not (r or {}).get('error')
        check(label + u'弹出并正确报告取消', ok,
              u'窗口出现=%s 返回=%r' % (appeared, r))


# ---------------------------------------------------------------- C 路由

def _client(httpd, token):
    import http.client

    class C(object):
        def __init__(self):
            self.port = httpd.server_address[1]

        def req(self, method, path, body=None):
            conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
            headers = {'X-Token': token}
            data = None
            if body is not None:
                data = json.dumps(body).encode('utf-8')
                headers['Content-Type'] = 'application/json'
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            raw = r.read()
            conn.close()
            try:
                return r.status, json.loads(raw.decode('utf-8'))
            except ValueError:
                return r.status, raw

    return C()


def part_c():
    print(u'\n--- C 路由 ---')
    for path, method in (('/api/log', 'GET'), ('/api/open', 'POST'),
                         ('/api/quit', 'POST')):
        check(u'C0 路由已注册 %s' % path, (method, path) in ROUTES)

    quit_flag = []
    sess = Session(PLATFORM, outdir=os.path.join(HERE, '_p16_out'))
    sess.add([os.path.join(HERE, '_p16_这个文件不存在.csv')])   # 制造一条 err 日志
    httpd, token = make_server(sess, port=0, on_quit=lambda: quit_flag.append(1))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    c = _client(httpd, token)
    try:
        code, d = c.req('GET', '/api/log')
        ents = (d or {}).get('entries')
        ok = code == 200 and isinstance(ents, list) and ents \
            and all(k in ents[0] for k in ('t', 'level', 'text', 'seq', 'ts'))
        check(u'C1 /api/log 返回带 ts/seq 的日志', ok,
              u'HTTP %d，%d 条' % (code, len(ents or [])))

        code, d = c.req('POST', '/api/open', {'what': 'C:\\Windows'})
        check(u'C2 /api/open 白名单外目标被拒', code == 400, u'HTTP %d' % code)

        code, d = c.req('POST', '/api/open', {'what': 'manual'})
        ok = (code == 200 and (d or {}).get('opened')) or code == 404
        note(u'C3 /api/open manual 指向手册文件',
             u'HTTP %d %s' % (code, (d or {}).get('opened') or (d or {}).get('error')))

        code, d = c.req('POST', '/api/quit', {})
        check(u'C4 /api/quit 置位退出开关', code == 200 and bool(quit_flag),
              u'HTTP %d stopping=%r flag=%d'
              % (code, (d or {}).get('stopping'), len(quit_flag)))
        code2, _ = c.req('GET', '/api/state')
        check(u'C5 退出是按开关停的，不当场断连接', code2 == 200, u'HTTP %d' % code2)
    finally:
        httpd.shutdown()
        httpd.server_close()

    httpd2, token2 = make_server(Session(PLATFORM, outdir=os.path.join(HERE, '_p16_out')),
                                 port=0)
    threading.Thread(target=httpd2.serve_forever, daemon=True).start()
    try:
        code, d = _client(httpd2, token2).req('POST', '/api/quit', {})
        check(u'C6 未接退出回调时报 stopping=false', code == 200
              and (d or {}).get('stopping') is False, u'%r' % (d,))
    finally:
        httpd2.shutdown()
        httpd2.server_close()


# ---------------------------------------------------------------- D 前端静态

def _read(name):
    with open(os.path.join(STATIC, name), encoding='utf-8') as f:
        return f.read()


def _strip_js_comments(src):
    src = re.sub(r'/\*.*?\*/', '', src, flags=re.S)
    return re.sub(r'(?m)^\s*//.*$', '', src)


def _slice(src, head, tail):
    """截出 `head ... tail` 之间的片段。找不到就返回空串（判据自己会红）。"""
    i = src.find(head)
    if i < 0:
        return ''
    j = src.find(tail, i + len(head))
    return src[i:j] if j > 0 else src[i:]


def part_d():
    print(u'\n--- D 前端静态对账 ---')
    html = _read('index.html')
    js = _strip_js_comments(_read('app.js'))
    icons = _read('icons.js')

    ids = set(re.findall(r'id="([A-Za-z0-9_-]+)"', html))
    used = set(re.findall(r"\$\('#([A-Za-z0-9_-]+)'", js))
    # 运行时才建出来的元素，index.html 里本来就查不到
    dynamic = {'bye', 'csvbox', 'reveal', 'rowbody'}
    missing = sorted(i for i in used if i not in ids and i not in dynamic
                     and not i.endswith('-'))
    check(u'D1 app.js 引用的 id 都存在于页面', not missing,
          u'缺 %r' % (missing,) if missing else u'%d 个 id 全部对上' % len(used))

    acts_html = set(re.findall(r'data-act="([a-z0-9-]+)"', html))
    block = _slice(js, 'const ACTIONS = {', '};')
    acts_js = set(re.findall(r"(?m)^\s+'?([a-z0-9-]+)'?\s*:\s*", block))
    orphan = sorted(a for a in acts_html if a not in acts_js)
    check(u'D2 每个菜单动作都有实现', not orphan and len(acts_js) >= 10,
          u'未实现 %r' % (orphan,) if orphan
          else u'%d 个动作（表内 %d 项）' % (len(acts_html), len(acts_js)))

    defined = set(re.findall(r'^"([a-z0-9-]+)":', icons, re.M))
    used_icons = set(re.findall(r'data-icon="([a-z0-9-]+)"', html))
    used_icons |= set(re.findall(r"icon\('([a-z0-9-]+)'", js))
    undef = sorted(i for i in used_icons if i not in defined)
    check(u'D3 用到的图标都有定义', not undef,
          u'未定义 %r' % (undef,) if undef else u'%d 个图标' % len(used_icons))

    ext = re.findall(r'(?:src|href)="(https?://[^"]+)"', html + _read('app.css'))
    check(u'D4 零外链（离线可用）', not ext, u'；'.join(ext) or u'未发现外链')

    segs = set(re.findall(r'data-pane="([a-z]+)"', html))
    panes = set(re.findall(r'id="dpane-([a-z]+)"', html))
    check(u'D5 抽屉页签与面板一一对应',
          segs == panes == {'out', 'log', 'prob'}, u'%r / %r' % (sorted(segs), sorted(panes)))

    keys = set(re.findall(r"\['([^']+)', '([^']+)'\]",
                          _slice(js, 'const KEYS = [', '];')))
    check(u'D6 快捷键表非空且覆盖四类', len(keys) >= 8
          and any(v == 'Alt+O' for _k, v in keys)
          and any(v == 'F1' for _k, v in keys)
          and any(v == 'Esc' for _k, v in keys)
          and any(v.startswith('Ctrl') for _k, v in keys),
          u'%d 条' % len(keys))

    # 菜单上写着 Ctrl+O、实际绑的是 Alt+O —— 这种"标了却按不出来"是最难查的一类：
    # 用户以为程序坏了，而代码两边各自都对。判据只认一件事：页面上出现的每个键位，
    # 必须在快捷键表里有同名条目。
    kbds = sorted(set(re.findall(r'<kbd>([^<]+)</kbd>', html)))
    table = ' '.join(v for _k, v in keys)
    lying = [k for k in kbds if k not in table]
    check(u'D7 菜单标注的键位与快捷键表一致', kbds and not lying,
          u'表里没有 %r' % (lying,) if lying else u'%d 个键位' % len(kbds))

    # 表里写了还不够，handler 里必须有对应分支，否则还是"写给人看的"。
    want = set(m.lower() for m in re.findall(r'Alt\+(?:Shift\+)?([A-Za-z0-9])', table))
    body = _slice(js, "if (!alt) return;", 'matchMedia(')
    have = set(re.findall(r"key === '([a-z0-9])'", body))
    check(u'D8 快捷键表每一条都有按键分支', want and want <= have,
          u'没实现 %r' % (sorted(want - have),) if want - have else u'%d 个字母' % len(want))


# ---------------------------------------------------------------- E 版面不变量

def part_e():
    print(u'\n--- E 版面不变量 ---')
    html = _read('index.html')
    check(u'E1 右栏已并入抽屉（无 #pane-result）', 'id="pane-result"' not in html)
    i_drawer = html.find('id="drawer"')
    i_sum = html.find('id="summary"')
    i_led = html.find('id="ledger"')
    check(u'E2 摘要与结果行在抽屉内',
          0 < i_drawer < i_sum and i_drawer < i_led,
          u'drawer=%d summary=%d ledger=%d' % (i_drawer, i_sum, i_led))
    check(u'E3 抽屉可折叠（有把手与折叠按钮）',
          'id="drawer-grip"' in html and 'id="drawer-toggle"' in html)
    check(u'E4 菜单栏存在三个菜单',
          len(re.findall(r'class="menu-btn"', html)) == 3)


# ---------------------------------------------------------------- 汇总

def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    part_a()
    if '--no-dialog' in argv:
        note(u'B 已按参数跳过真弹', '--no-dialog')
    else:
        part_b()
    part_c()
    part_d()
    part_e()

    print()
    print('=' * 70)
    ok = sum(1 for c in ROWS if c['ok'])
    n = len(ROWS)
    print(u'P16 桌面外壳：%d/%d 通过（其中 %d 条为记录项）'
          % (ok, n, sum(1 for c in ROWS if c.get('record_only'))))
    for c in ROWS:
        if not c['ok']:
            print(u'  FAIL %s  %s' % (c['name'], c['detail']))
    print('=' * 70)
    with open(os.path.join(HERE, 'p16_result.json'), 'w', encoding='utf-8') as f:
        json.dump({'all_passed': ok == n, 'total': n, 'passed': ok,
                   'checks': ROWS}, f, ensure_ascii=False, indent=1)
    return 0 if ok == n else 1


if __name__ == '__main__':
    sys.exit(main())
