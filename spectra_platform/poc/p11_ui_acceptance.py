# -*- coding: utf-8 -*-
"""P11 界面层验收：核心隔离 / 离线静态 / token 与越权 / 运行与取消 / 口径一致。

判据全部可机读。**不联网**：只连 127.0.0.1 上本次启动的服务。
用法：python poc/p11_ui_acceptance.py [--json 路径]
"""
import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from spectra_core import plot_styles                      # noqa: E402
from spectra_core.batch import run_batch                   # noqa: E402
from spectra_core.registry import Registry                 # noqa: E402
from spectra_ui.server import make_server                  # noqa: E402
from spectra_ui.session import Session                     # noqa: E402

ROWS = []


def check(name, ok, detail=''):
    ROWS.append({'name': name, 'ok': bool(ok), 'detail': str(detail)[:400]})
    print(u'[%s] %-46s %s' % (u'PASS' if ok else u'FAIL', name, detail))
    return ok


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


def make_spectrum(path, peaks=((500.8, 0.15, 900.0), (501.8, 0.15, 600.0),
                               (502.9, 0.15, 400.0)), seed=1):
    rnd = random.Random(seed)
    xs = [500.0 + 0.02 * i for i in range(201)]
    lines = ['wavelength,cps']
    for x in xs:
        y = 100.0 + rnd.gauss(0, 4.0)
        for c, w, amp in peaks:
            y += amp * pow(2.718281828, -0.5 * ((x - c) / w) ** 2)
        lines.append('%.3f,%.3f' % (x, y))
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')
    return path


class Client:
    def __init__(self, base, token):
        self.base = base
        self.token = token

    def get(self, path, token=True, host=None):
        return self._req(path, None, 'GET', token, host)

    def post(self, path, body, token=True, host=None):
        return self._req(path, body, 'POST', token, host)

    def _req(self, path, body, method, token, host):
        url = self.base + path
        data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header('Content-Type', 'application/json')
        if token:
            req.add_header('X-Token', self.token)
        if host:
            req.add_header('Host', host)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def pjs(self, path, body, **kw):
        code, raw, _ = self.post(path, body, **kw)
        try:
            return code, json.loads(raw.decode('utf-8'))
        except ValueError:
            return code, None

    def js(self, path, **kw):
        code, body, _ = self.get(path, **kw)
        try:
            return code, json.loads(body.decode('utf-8'))
        except ValueError:
            return code, None


def wait_done(c, timeout=90):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        code, st = c.js('/api/state')
        if code != 200:
            return None, 'state HTTP %d' % code
        last = st
        if not st.get('busy'):
            return st, None
        time.sleep(0.2)
    return last, 'timeout'


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', default=os.path.join(HERE, 'p11_result.json'))
    ap.add_argument('--keep', action='store_true')
    args = ap.parse_args(argv)

    tmp = tempfile.mkdtemp(prefix='p11_')
    data_dir = os.path.join(tmp, 'data')
    out_dir = os.path.join(tmp, 'out')
    outside = os.path.join(tmp, 'outside')
    os.makedirs(data_dir)
    os.makedirs(outside)
    demo = make_spectrum(os.path.join(data_dir, 'demo_three_lines.csv'))
    other = make_spectrum(os.path.join(data_dir, 'demo_second.csv'), seed=7)
    open(os.path.join(outside, 'secret.csv'), 'w').write('a,b\n1,2\n')

    session = Session(data_dir, outdir=out_dir)
    httpd, token = make_server(session)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = 'http://127.0.0.1:%d' % httpd.server_address[1]
    c = Client(base, token)

    try:
        # ---------------------------------------------------- A 静态与离线
        static = os.path.join(ROOT, 'spectra_ui', 'static')
        names = ['index.html', 'app.css', 'app.js', 'icons.js']
        check('静态文件齐全', all(os.path.isfile(os.path.join(static, n)) for n in names),
              '、'.join(names))

        texts = {}
        for n in names:
            with open(os.path.join(static, n), 'r', encoding='utf-8') as f:
                texts[n] = f.read()
        ext = []
        for n, t in texts.items():
            t = t.replace('http://www.w3.org/', 'xmlns:')   # 命名空间标识，不发起请求
            for pat in ('http://', 'https://', '//cdn', 'cdn.'):
                if pat in t:
                    ext.append('%s:%s' % (n, pat))
        check('静态资源零外链（离线可用）', not ext, '；'.join(ext) or '未发现外链')

        icons = re.findall(r'"([a-z0-9-]+)":\s*"', texts['icons.js'])
        used = set(re.findall(r"icon\('([a-z0-9-]+)'", texts['app.js']))
        used |= set(re.findall(r'data-icon="([a-z0-9-]+)"', texts['index.html']))
        missing = sorted(used - set(icons))
        check('图标全部内联且被引用项都有定义',
              len(icons) >= 15 and not missing,
              '%d 个图标；缺：%s' % (len(icons), '、'.join(missing) or '无'))

        core_bad = []
        for name in sorted(os.listdir(os.path.join(ROOT, 'spectra_core'))):
            if not name.endswith('.py'):
                continue
            with open(os.path.join(ROOT, 'spectra_core', name), 'r', encoding='utf-8') as f:
                src = f.read()
            for pat in ('spectra_ui', 'http.server', 'import socket', 'tkinter', 'PySide'):
                if pat in src:
                    core_bad.append('%s:%s' % (name, pat))
        check('核心零 GUI/网络依赖（静态扫描）', not core_bad, '；'.join(core_bad) or '干净')

        # ---------------------------------------------------- B 服务与越权
        code, body, _ = c.get('/', token=False)
        check('首页无 token 拒绝', code == 403, 'HTTP %d' % code)

        code, body, _ = c.get('/')
        html = body.decode('utf-8')
        check('首页带 token 可打开', code == 200 and '__TOKEN__' not in html,
              'HTTP %d，%d 字节' % (code, len(body)))
        check('首页注入了随机 token', token in html, '长度 %d' % len(token))

        code, body, headers = c.get('/app.css', token=False)
        check('静态资源同样要 token', code == 403, 'HTTP %d' % code)
        code, body, headers = c.get('/app.css')
        check('样式表可读', code == 200 and 'text/css' in headers.get('Content-Type', ''),
              headers.get('Content-Type', ''))

        code, st = c.js('/api/state')
        base_ok = (code == 200 and isinstance(st, dict)
                   and {'version', 'paths', 'recipes', 'styles', 'job'} <= set(st))
        check('快照结构完整', base_ok, 'HTTP %d，键 %d 个' % (code, len(st or {})))
        version_file = open(os.path.join(ROOT, 'VERSION'), encoding='utf-8').readline().strip()
        check('快照版本与 VERSION 一致', (st or {}).get('version') == version_file,
              '%s / %s' % ((st or {}).get('version'), version_file))
        check('快照可 JSON 序列化且无 NaN',
              'NaN' not in json.dumps(st, ensure_ascii=False), 'ok')

        code, _ = c.js('/api/nope')
        check('未知路由 404', code == 404, 'HTTP %d' % code)
        code, _ = c.js('/api/state', host='evil.example.com')
        check('非回环 Host 被拒（DNS rebinding）', code == 403, 'HTTP %d' % code)

        code, br = c.js('/api/browse?dir=' + quote(outside))
        check('目录浏览越界 403', code == 403, 'HTTP %d' % code)
        code, br = c.js('/api/browse?dir=' + quote(data_dir))
        check('目录浏览正常', code == 200 and len(br.get('files') or []) == 2,
              '%d 文件 / %d 目录' % (len((br or {}).get('files') or []),
                                   len((br or {}).get('dirs') or [])))

        bad = quote(os.path.join(tmp, '..', '..', 'Windows', 'win.ini'))
        code, _ = c.js('/file?p=' + bad)
        check('产物路径穿越被挡', code in (403, 404), 'HTTP %d' % code)

        code, add = c.pjs('/api/add', {'paths': [demo, other]})
        check('加入文件', code == 200 and len(add['added']) == 2, 'HTTP %d' % code)
        code, add2 = c.pjs('/api/add', {'paths': [demo]})
        check('重复加入被识别', code == 200 and len(add2['skipped']) == 1,
              'skipped=%d' % len(add2['skipped']))
        code, add3 = c.pjs('/api/add', {'paths': [os.path.join(tmp, 'nope.csv')]})
        check('不存在的路径如实报缺失', code == 200 and len(add3['missing']) == 1,
              'missing=%d' % len(add3['missing']))

        code, objs = c.js('/api/objects?path=' + quote(demo))
        check('导入得到 1 条 F2 谱',
              code == 200 and objs.get('count') == 1
              and objs['objects'][0]['fidelity'] == 'F2',
              'F=%s σ=%s n=%s' % (objs['objects'][0]['fidelity'],
                                  objs['objects'][0]['sigma_origin'],
                                  objs['objects'][0]['n']))

        code, png, headers = c.get('/api/preview?path=%s&i=0&style=nature_1col'
                                   % quote(demo))
        check('预览图是 PNG', code == 200 and png[:8] == b'\x89PNG\r\n\x1a\n',
              '%d 字节' % len(png))

        # ---------------------------------------------------- C 运行
        code, err = c.pjs('/api/run', {'paths': []})
        check('空选择被拒', code == 400, 'HTTP %d' % code)

        many = []
        for i in range(10):
            many.append(make_spectrum(os.path.join(data_dir, 'batch_%02d.csv' % i),
                                      seed=100 + i))
        c.post('/api/add', {'paths': many})

        t0 = time.time()
        code, job = c.pjs('/api/run', {'paths': many, 'recipe': 'standard_single',
                                        'style': 'nature_1col', 'workers': 1})
        check('提交运行', code == 200 and (job or {}).get('job'), 'HTTP %d' % code)

        time.sleep(0.35)
        t1 = time.time()
        code, st2 = c.js('/api/state')
        dt = time.time() - t1
        check('运行中 state 不被阻塞（<0.8s）', code == 200 and dt < 0.8,
              '%.2fs，busy=%s' % (dt, (st2 or {}).get('busy')))
        check('运行中页面拿到进度', bool((st2 or {}).get('job')), 
              str((st2 or {}).get('job', {}).get('phase')))

        code, busy = c.pjs('/api/run', {'paths': many, 'recipe': 'standard_single'})
        check('并发提交被拒 409', code == 409, 'HTTP %d' % code)

        code, can = c.pjs('/api/cancel', {})
        check('取消请求被接受', code == 200 and can.get('cancelled') is True, str(can))
        st3, why = wait_done(c, timeout=90)
        check('取消后任务收尾', st3 is not None and not st3.get('busy'), why or '')
        job = (st3 or {}).get('job') or {}
        check('中止状态如实记录', job.get('phase') in ('cancelled', 'done'), job.get('phase'))
        if job.get('phase') == 'cancelled':
            rows = ((st3 or {}).get('run') or {}).get('rows') or []
            check('中止前已完成的文件保留产物',
                  any(r['status'] == 'ok' for r in rows), '%d 行' % len(rows))

        # 干净的单文件运行：用于口径对比
        c.post('/api/clear', {})
        c.post('/api/add', {'paths': [demo]})
        code, job = c.pjs('/api/run', {'paths': [demo], 'recipe': 'fit_peaks',
                                        'style': 'nature_1col', 'workers': 1})
        st4, why = wait_done(c, timeout=120)
        run = (st4 or {}).get('run') or {}
        rows = run.get('rows') or []
        ok_rows = [r for r in rows if r['status'] == 'ok']
        check('单文件运行成功', bool(ok_rows), '%d 行 ok' % len(ok_rows))

        code, row = c.js('/api/row?i=0')
        outs = [o for o in (row or {}).get('outputs') or []]
        kinds = {o['kind'] for o in outs}
        check('产物齐全（图 + 表）', 'image' in kinds and 'csv' in kinds,
              '、'.join(o['name'] for o in outs[:4]))

        peaks = next((o for o in outs if o['name'].endswith('.peaks.csv')), None)
        code, table = c.js('/api/csv?p=' + quote(peaks['path'])) if peaks else (0, None)
        has_unc = table and any(u'不确定度' in h for h in table['columns'])
        check('峰表带不确定度列', bool(has_unc),
              ('%d 列 × %d 行' % (len(table['columns']), table['total'])) if table else '无峰表')

        # 与 CLI 同口径：同一文件、同一配方，产物字节一致
        cli_out = os.path.join(tmp, 'cli_out')
        run_batch([demo], cli_out, 'fit_peaks', Registry(),
                  workers=1, plot=True, plot_style=plot_styles.resolve('nature_1col'))
        gui_peaks = peaks['path'] if peaks else None
        cli_peaks = None
        for name in os.listdir(cli_out):
            if name.endswith('.peaks.csv'):
                cli_peaks = os.path.join(cli_out, name)
        same = bool(gui_peaks and cli_peaks and sha256(gui_peaks) == sha256(cli_peaks))
        check('界面产物与 CLI 逐字节一致', same,
              'sha %s' % (sha256(gui_peaks)[:12] if gui_peaks else '-'))

        check('运行账落盘（可续跑）',
              os.path.isfile(os.path.join(out_dir, '_batch_state.json'))
              and os.path.isfile(os.path.join(out_dir, 'batch_report.md')),
              'state + report')

        code, clr = c.pjs('/api/clear', {})
        code, st5 = c.js('/api/state')
        check('清空只清列表', code == 200 and not st5['paths'] and clr.get('cleared') == 1,
              'cleared=%s' % clr.get('cleared'))

    finally:
        httpd.shutdown()
        httpd.server_close()

    passed = sum(1 for r in ROWS if r['ok'])
    result = {'total': len(ROWS), 'passed': passed,
              'failed': [r for r in ROWS if not r['ok']], 'checks': ROWS}
    with open(args.json, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(u'\n%d/%d 通过；结果 → %s' % (passed, len(ROWS), args.json))
    if not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0 if passed == len(ROWS) else 1


if __name__ == '__main__':
    sys.exit(main())
