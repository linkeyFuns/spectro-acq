# -*- coding: utf-8 -*-
"""开发机侧拉取服务：GET 发产物，POST /upload 收目标机报告。

只绑维护口地址 192.168.1.10:8000；防火墙规则已限定 RemoteAddress=192.168.1.2。
"""
import http.server
import os
import socketserver
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(ROOT, 'results')
ALLOW = {'boot.zip', 'update.zip', 'update.zip.sha256', 'update_helper.py',
         'run_update.ps1'}
BIND = ('192.168.1.10', 8000)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.lstrip('/').split('?')[0]
        if name not in ALLOW:
            self.send_error(404)
            return
        path = os.path.join(ROOT, name)
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        print('[GET] %s -> %s (%d B)' % (self.client_address[0], name, len(data)),
              flush=True)

    def do_POST(self):
        if self.path.split('?')[0] != '/upload':
            self.send_error(404)
            return
        n = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(n)
        os.makedirs(RESULTS, exist_ok=True)
        ts = time.strftime('%Y%m%d_%H%M%S')
        out = os.path.join(RESULTS, 'report_%s.txt' % ts)
        with open(out, 'wb') as f:
            f.write(body)
        self.send_response(200)
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'OK')
        print('[POST] %s -> %s (%d B)' % (self.client_address[0], out, len(body)),
              flush=True)
        try:
            print(body.decode('utf-8', 'replace')[-4000:], flush=True)
        except Exception:
            pass

    def log_message(self, fmt, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    """跳过 HTTPServer.server_bind 里的 socket.getfqdn()。

    维护口没有 DNS，getfqdn(192.168.1.10) 会做反向解析并阻塞到超时，
    表现为"服务起了但一直不监听"。这里直接用 IP 字面量当 server_name。
    """
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name = self.server_address[0]
        self.server_port = self.server_address[1]


if __name__ == '__main__':
    os.makedirs(RESULTS, exist_ok=True)
    print('binding %s:%d ...' % BIND, flush=True)
    srv = Server(BIND, Handler)
    print('serving on http://%s:%d  root=%s' % (BIND[0], BIND[1], ROOT),
          flush=True)
    srv.serve_forever()
