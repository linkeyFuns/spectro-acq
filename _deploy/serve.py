# 开发机侧：在 192.168.1.10:8000 起一个只读 HTTP 服务，供工控机拉取。
# 只服务本目录（final.zip / deploy.ps1），并接收 POST /upload 回传结果。
import http.server, socketserver, os
from datetime import datetime

PORT = 8000
HOST = '192.168.1.10'
ROOT = os.path.dirname(os.path.abspath(__file__))
UP = os.path.join(ROOT, 'uploads')
os.makedirs(UP, exist_ok=True)


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def do_POST(self):
        if self.path == '/upload':
            ln = int(self.headers.get('Content-Length', 0))
            data = self.rfile.read(ln)
            ts = datetime.now().strftime('%Y%m%d_%H%M%S')
            with open(os.path.join(UP, 'upload_%s.txt' % ts), 'wb') as fh:
                fh.write(data)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'ok')
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


if __name__ == '__main__':
    print('serving %s on http://%s:%d  (Ctrl-C 停止)' % (ROOT, HOST, PORT))
    httpd = S((HOST, PORT), H)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('\nstopped')
