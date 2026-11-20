"""HTTP server for the review UI (127.0.0.1 only). Standard library only."""
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import store

STATIC = os.path.join(store.HERE, 'static')


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype='application/json', extra=None):
        if isinstance(body, (dict, list)) or body is None:
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split('?')[0]
        try:
            if path in ('/', '/index.html'):
                with open(os.path.join(STATIC, 'index.html'), 'rb') as f:
                    return self.send(200, f.read(), 'text/html; charset=utf-8')
            if path == '/api/apps':
                q = self.path.partition('?')[2]
                v = q.split('verdict=')[1].split('&')[0] if 'verdict=' in q else None
                return self.send(200, store.list_apps(v))
            m = re.fullmatch(r'/api/apps/([0-9a-f]{12})', path)
            if m:
                return self.send(200, store.get(m.group(1)))
            m = re.fullmatch(r'/apps/([0-9a-f]{12})/(page\.html|resume\.pdf)', path)
            if m:
                f = os.path.join(store._dir(m.group(1)), m.group(2))
                if not os.path.exists(f):
                    return self.send(404, {'error': 'not captured yet'})
                with open(f, 'rb') as fh:
                    data = fh.read()
                if m.group(2) == 'page.html':  # third-party HTML: no scripts, no network, no forms
                    return self.send(200, data, 'text/html; charset=utf-8', {
                        'Content-Security-Policy': "default-src 'none'; img-src data:; style-src 'unsafe-inline' data:; "
                                                   "font-src data:; media-src data:"})
                return self.send(200, data, 'application/pdf', {'Content-Disposition': 'inline'})
            return self.send(404, {'error': 'not found'})
        except store.Err as e:
            return self.send(404, {'error': str(e)})

    def do_POST(self):
        m = re.fullmatch(r'/api/apps/([0-9a-f]{12})', self.path.split('?')[0])
        if not m:
            return self.send(404, {'error': 'not found'})
        try:
            n = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(n) or b'{}')
            return self.send(200, store.set_review(m.group(1), body.get('verdict'), body.get('notes')))
        except (store.Err, ValueError) as e:
            return self.send(400, {'error': str(e)})


def make(port):
    return ThreadingHTTPServer(('127.0.0.1', port), H)


def serve(port=8765):
    store.sync()
    print(json.dumps({'serving': 'http://127.0.0.1:%d' % port}), flush=True)
    make(port).serve_forever()
